"""Google OAuth 2.0 Single Sign-On (SSO) & User-Billed Google AI / Cloud Project Discovery."""

from __future__ import annotations

import os
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.database import get_settings

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v3/userinfo"

# Scopes cho phép đăng nhập tài khoản bằng Google VÀ gọi Gemini / Vertex AI trừ trực tiếp vào gói đã thanh toán trên tài khoản Google của chính người dùng
GOOGLE_OAUTH_SCOPES = " ".join(
    [
        "openid",
        "email",
        "profile",
        "https://www.googleapis.com/auth/cloud-platform",
        "https://www.googleapis.com/auth/generative-language.retriever",
    ]
)


class GoogleOAuthError(RuntimeError):
    """Raised when Google OAuth configuration, code exchange, or userinfo verification fails."""


def get_google_client_config() -> dict[str, Any]:
    """Reads Google OAuth Web Client ID & Secret from env vars or global persistent DB settings."""
    sys_s = get_settings()
    client_id = (
        os.environ.get("GOOGLE_CLIENT_ID")
        or sys_s.get("google_oauth_client_id")
        or ""
    ).strip()
    client_secret = (
        os.environ.get("GOOGLE_CLIENT_SECRET")
        or sys_s.get("google_oauth_client_secret")
        or ""
    ).strip()
    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "configured": bool(client_id),
        "has_secret": bool(client_secret),
        "scopes": GOOGLE_OAUTH_SCOPES,
    }


def build_google_authorize_url(redirect_uri: str, state_token: str) -> str:
    cfg = get_google_client_config()
    if not cfg["client_id"]:
        raise GoogleOAuthError("Hệ thống chưa cấu hình Google OAuth Client ID.")
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": GOOGLE_OAUTH_SCOPES,
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent select_account",
        "state": state_token,
    }
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


def exchange_google_code(code: str, redirect_uri: str) -> dict[str, Any]:
    cfg = get_google_client_config()
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise GoogleOAuthError("Cần cả Google Client ID và Client Secret để đổi mã OAuth Authorization Code.")
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_ENDPOINT,
            data={
                "code": code.strip(),
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if resp.status_code >= 400:
            raise GoogleOAuthError(f"Đổi mã đăng nhập Google thất bại (HTTP {resp.status_code}): {resp.text[:220]}")
        data = resp.json()
        access_token = str(data.get("access_token") or "").strip()
        if not access_token:
            raise GoogleOAuthError("Google OAuth không trả về access_token hợp lệ.")
        expires_in = int(data.get("expires_in") or 3500)
        return {
            "access_token": access_token,
            "refresh_token": str(data.get("refresh_token") or "").strip(),
            "expires_at": int(time.time() + expires_in),
            "scope": str(data.get("scope") or ""),
        }


def refresh_google_access_token(refresh_token: str) -> dict[str, Any]:
    cfg = get_google_client_config()
    if not refresh_token.strip():
        raise GoogleOAuthError("Không có refresh_token để làm mới phiên Google.")
    if not cfg["client_id"] or not cfg["client_secret"]:
        raise GoogleOAuthError("Thiếu Google Client ID / Secret để gia hạn phiên Google OAuth.")
    with httpx.Client(timeout=12.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_ENDPOINT,
            data={
                "refresh_token": refresh_token.strip(),
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code >= 400:
            raise GoogleOAuthError(
                f"Phiên đăng nhập Google đã hết hạn hoặc bị thu hồi (HTTP {resp.status_code}). Vui lòng bấm 'Đăng nhập bằng Google' lại."
            )
        data = resp.json()
        access_token = str(data.get("access_token") or "").strip()
        if not access_token:
            raise GoogleOAuthError("Không nhận được access_token mới từ Google.")
        expires_in = int(data.get("expires_in") or 3500)
        return {
            "access_token": access_token,
            "expires_at": int(time.time() + expires_in),
        }


def fetch_google_userinfo(access_token: str) -> dict[str, Any]:
    with httpx.Client(timeout=12.0) as client:
        resp = client.get(
            GOOGLE_USERINFO_ENDPOINT,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code >= 400:
            raise GoogleOAuthError(f"Không thể xác thực thông tin tài khoản Google (HTTP {resp.status_code}).")
        info = resp.json()
        email = str(info.get("email") or "").strip().lower()
        if not email:
            raise GoogleOAuthError("Tài khoản Google không cung cấp địa chỉ Email hợp lệ.")
        return {
            "sub": str(info.get("sub") or ""),
            "email": email,
            "name": str(info.get("name") or email.split("@")[0]).strip(),
            "picture": str(info.get("picture") or ""),
        }


def ensure_gemini_service_enabled(access_token: str, project_id: str) -> None:
    """Best-effort enables generativelanguage.googleapis.com on the user's selected GCP project."""
    if not project_id:
        return
    try:
        with httpx.Client(timeout=6.0) as client:
            client.post(
                f"https://serviceusage.googleapis.com/v1/projects/{project_id}/services/generativelanguage.googleapis.com:enable",
                headers={"Authorization": f"Bearer {access_token}"},
                json={},
            )
    except Exception:
        pass


def discover_user_google_ai_projects(access_token: str) -> list[dict[str, Any]]:
    """
    Lists the authenticated user's own active Google Cloud / AI Studio projects
    and checks which ones have Paid Billing / Google AI Pro Credits enabled.
    """
    hdrs = {"Authorization": f"Bearer {access_token}"}
    raw_projects: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=10.0) as client:
            r = client.get(
                "https://cloudresourcemanager.googleapis.com/v1/projects",
                params={"filter": "lifecycleState:ACTIVE", "pageSize": 15},
                headers=hdrs,
            )
            if r.status_code == 200:
                raw_projects = r.json().get("projects") or []

            enriched: list[dict[str, Any]] = []
            for p in raw_projects[:12]:
                pid = str(p.get("projectId") or "").strip()
                if not pid:
                    continue
                pname = str(p.get("name") or pid).strip()
                billing_enabled = False
                try:
                    rb = client.get(
                        f"https://cloudbilling.googleapis.com/v1/projects/{pid}/billingInfo",
                        headers=hdrs,
                        timeout=4.0,
                    )
                    if rb.status_code == 200:
                        billing_enabled = bool(rb.json().get("billingEnabled", False))
                except Exception:
                    billing_enabled = False

                is_genai_named = any(
                    kw in f"{pid} {pname}".lower()
                    for kw in ("gen-lang", "gemini", "aistudio", "ai-studio", "vertex")
                )
                enriched.append(
                    {
                        "project_id": pid,
                        "name": pname,
                        "billing_enabled": billing_enabled,
                        "is_genai_named": is_genai_named,
                    }
                )

            enriched.sort(
                key=lambda x: (
                    1 if x["billing_enabled"] else 0,
                    1 if x["is_genai_named"] else 0,
                ),
                reverse=True,
            )
            if enriched:
                ensure_gemini_service_enabled(access_token, enriched[0]["project_id"])
            return enriched
    except Exception:
        return []
