"""FastAPI application for ScholarStudio AI PRO with JWT Auth, RBAC (Admin/User), Per-User API Keys & PostgreSQL/SQLite."""

from __future__ import annotations

import json
import os
import queue
import re
import secrets
import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator, List, Optional

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.agents.humanizer_agent import humanize_section_text
from backend.agents.orchestrator import (
    execute_next_step,
    is_project_running,
    prepare_confirmed_outline,
    prepare_retry,
    prepare_sample_choice,
)
from backend.agents.pm_agent import refine_outline_with_feedback
from backend.agents.qa_formatter import compile_citations_and_export
from backend.auth import create_access_token, decode_access_token, hash_password, verify_password
from backend.database import (
    IS_SERVERLESS,
    UPLOADS_DIR,
    add_log,
    add_source,
    count_users,
    create_project,
    create_user,
    delete_project,
    delete_source,
    delete_user_by_id,
    export_project_snapshot,
    get_db_info,
    get_global_admin_stats,
    get_logs,
    get_project,
    get_source,
    get_user_by_email,
    get_user_by_id,
    get_user_settings,
    get_workspace_stats,
    init_db,
    list_all_users_with_stats,
    list_evidence_cards,
    list_projects,
    list_sections,
    list_sources,
    restore_project_snapshot,
    save_settings,
    save_user_settings,
    sync_sections_from_outline,
    touch_user_login,
    update_project,
    update_section_by_key,
    update_source,
    update_user_admin,
)
from backend.google_oauth import (
    build_google_authorize_url,
    discover_user_google_ai_projects,
    ensure_gemini_service_enabled,
    exchange_google_code,
    fetch_google_userinfo,
    get_google_client_config,
    refresh_google_access_token,
)
from backend.llm_gateway import (
    LLMGateway,
    exchange_openrouter_oauth_code,
    has_personal_ai_connection,
    list_connected_providers,
)
from backend.parsers.doc_parser import parse_uploaded_file

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

init_db()

app = FastAPI(
    title="ScholarStudio PRO — Hệ thống Đa Tác tử Viết Báo Cáo & Luận Văn",
    version="2.0.0",
    redirect_slashes=False,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_stale_cache_middleware(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path
    if p == "/" or p.startswith("/static/") or p.startswith("/api/"):
        if "Cache-Control" not in response.headers or p == "/" or p.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"
    return response


# ==================== SCHEMAS ====================
class RegisterPayload(BaseModel):
    email: str
    full_name: str
    password: str


class LoginPayload(BaseModel):
    email: str
    password: str


class AdminUserUpdatePayload(BaseModel):
    role: Optional[str] = None
    is_active: Optional[bool] = None


class SettingsPayload(BaseModel):
    provider: str = "gemini"
    pro_unlimited_mode: str = "true"
    max_output_tokens: str = "0"
    thinking_level: str = "medium"
    allow_model_fallback: str = "false"
    connected_oauth_label: str | None = None
    account_tier_status: str | None = None
    google_user_project_id: str | None = None
    gemini_api_key: str | None = None
    gemini_fast_model: str = "gemini-4-hydrogen"
    gemini_deep_model: str = "gemini-4-carbon"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_fast_model: str = "gpt-6.2-sol"
    openai_deep_model: str = "gpt-6.3-astra"
    claude_api_key: str | None = None
    claude_fast_model: str = "claude-sonnet-5-5"
    claude_deep_model: str = "claude-opus-5-5"
    deepseek_api_key: str | None = None
    deepseek_fast_model: str = "deepseek-flash"
    deepseek_deep_model: str = "deepseek-v4-pro"
    groq_api_key: str | None = None
    groq_fast_model: str = "openai/gpt-oss-20b"
    groq_deep_model: str = "openai/gpt-oss-120b"
    openrouter_api_key: str | None = None
    openrouter_fast_model: str = "google/gemini-4-hydrogen"
    openrouter_deep_model: str = "anthropic/claude-opus-5-5"
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "qwen3.8:27b"
    custom_providers_json: str | None = None
    active_custom_id: str | None = None


class OpenRouterOAuthExchangePayload(BaseModel):
    code: str
    code_verifier: str
    code_challenge_method: str = "S256"


class SwitchProviderPayload(BaseModel):
    provider: str
    active_custom_id: str | None = None


class GoogleOAuthConfigPayload(BaseModel):
    client_id: str
    client_secret: str = ""


class GoogleTokenLoginPayload(BaseModel):
    access_token: str
    expires_in: int = 3500


class SampleChoicePayload(BaseModel):
    use_sample: bool
    include_sample_as_source: bool = False


class OutlineSavePayload(BaseModel):
    outline: list[dict[str, Any]]


class OutlineRefinePayload(BaseModel):
    outline: list[dict[str, Any]]
    feedback: str
    settings_override: dict[str, Any] | None = None


class StepPayload(BaseModel):
    settings_override: dict[str, Any] | None = None


class SectionEditPayload(BaseModel):
    section_key: str
    content_md: str


class SectionHumanizePayload(BaseModel):
    section_key: str
    settings_override: dict[str, Any] | None = None


class SourceUpdatePayload(BaseModel):
    title: str | None = None
    authors: list[str] | None = None
    year: str | None = None
    venue: str | None = None
    include_in_references: bool | None = None


# ==================== AUTH & RBAC DEPENDENCIES ====================
def _extract_bearer_token(request: Request) -> str:
    auth_hdr = (request.headers.get("authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    q_tok = (request.query_params.get("token") or "").strip()
    if q_tok:
        return q_tok
    return ""


def get_current_user(request: Request) -> dict[str, Any]:
    token = _extract_bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập để sử dụng hệ thống.")
    payload = decode_access_token(token)
    if not payload or not payload.get("sub"):
        raise HTTPException(status_code=401, detail="Phiên đăng nhập không hợp lệ hoặc đã hết hạn. Vui lòng đăng nhập lại.")
    user = get_user_by_id(str(payload["sub"]))
    if not user:
        raise HTTPException(status_code=401, detail="Tài khoản không tồn tại.")
    if not user.get("is_active", True):
        raise HTTPException(status_code=403, detail="Tài khoản của bạn đã bị Quản trị viên tạm khóa.")
    return user


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền Quản trị viên (Admin) để thực hiện thao tác này.")
    return user


def _assert_project_access(project_id: str, user: dict[str, Any]) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    owner_id = proj.get("user_id") or ""
    if owner_id != user["id"] and user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Bạn không có quyền truy cập dự án của tài khoản khác.")
    return proj


def _build_bundle(project_id: str) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    sources = list_sources(project_id, include_pages=False)
    sections = list_sections(project_id)
    evidence = list_evidence_cards(project_id)
    logs = get_logs(project_id, after_id=0)

    sample_source = None
    if proj.get("detected_sample_source_id"):
        sample_source = get_source(int(proj["detected_sample_source_id"]), include_pages=False)

    return {
        "project": proj,
        "sources": sources,
        "sections": sections,
        "evidence": evidence,
        "sample_source": sample_source,
        "logs": logs,
        "is_running": is_project_running(project_id),
        "snapshot": export_project_snapshot(project_id),
    }


def _merge_user_runtime_settings(user: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    merged = get_user_settings(user["id"])
    protected_oauth_keys = {
        "google_oauth_access_token",
        "google_oauth_refresh_token",
        "google_oauth_expires_at",
    }
    if override:
        for k, v in override.items():
            if k in protected_oauth_keys:
                continue
            if v is not None and v != "":
                merged[k] = v
    merged["_user_id"] = user["id"]
    merged["_allow_env_fallback"] = False
    return merged


def _resolve_request_origin(request: Request) -> str:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    return f"{proto}://{host}"


def _finalize_google_login_and_ai_sync(
    g_info: dict[str, Any],
    access_token: str,
    refresh_token: str,
    expires_at: int,
    link_user_id: str = "",
) -> tuple[dict[str, Any], str, list[dict[str, Any]]]:
    """Resolves or creates the ScholarStudio user for this Google account and auto-connects their paid Google AI project."""
    email = g_info["email"]
    full_name = g_info["name"]

    user = get_user_by_id(link_user_id) if link_user_id else None
    if not user:
        user = get_user_by_email(email)
    if user:
        if not user.get("is_active", True):
            raise HTTPException(status_code=403, detail="Tài khoản của bạn đã bị Quản trị viên tạm khóa.")
        touch_user_login(user["id"])
    else:
        admin_email_env = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
        is_first = count_users() == 0
        role = "admin" if (is_first or (admin_email_env and email == admin_email_env)) else "user"
        user = create_user(
            user_id=uuid.uuid4().hex[:14],
            email=email,
            full_name=full_name,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            role=role,
        )

    projects = discover_user_google_ai_projects(access_token)
    existing_s = get_user_settings(user["id"])
    prev_proj = str(existing_s.get("google_user_project_id") or "").strip()
    matched_prev = next((p for p in projects if p["project_id"] == prev_proj), None)
    chosen = matched_prev or (projects[0] if projects else None)

    best_proj_id = chosen["project_id"] if chosen else ""
    best_billing = bool(chosen.get("billing_enabled")) if chosen else False

    settings_updates: dict[str, Any] = {
        "provider": "gemini",
        "pro_unlimited_mode": "true",
        "max_output_tokens": "0",
        "google_oauth_email": email,
        "google_oauth_access_token": access_token,
        "google_oauth_expires_at": str(expires_at),
        "google_user_project_id": best_proj_id,
        "google_projects_json": json.dumps(projects, ensure_ascii=False),
        "google_billing_enabled": "true" if best_billing else "false",
        "account_tier_status": "paid" if best_billing else ("no_project_warning" if not best_proj_id else "free_warning"),
    }
    if refresh_token:
        settings_updates["google_oauth_refresh_token"] = refresh_token

    save_user_settings(user["id"], settings_updates)
    jwt_tok = create_access_token(user["id"], user["email"], user["role"])
    return user, jwt_tok, projects


# ==================== PUBLIC HEALTH & AUTH ROUTES ====================
@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {
        "ok": True,
        "db": get_db_info(),
        "is_serverless": IS_SERVERLESS,
    }


@app.post("/api/auth/register")
def api_register(payload: RegisterPayload) -> dict[str, Any]:
    email = payload.email.strip().lower()
    full_name = payload.full_name.strip()
    password = payload.password or ""

    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(status_code=400, detail="Địa chỉ email không hợp lệ.")
    if len(full_name) < 2:
        raise HTTPException(status_code=400, detail="Vui lòng nhập họ tên đầy đủ (tối thiểu 2 ký tự).")
    if len(password) < 6:
        raise HTTPException(status_code=400, detail="Mật khẩu phải có ít nhất 6 ký tự.")
    if get_user_by_email(email):
        raise HTTPException(status_code=409, detail="Email này đã được đăng ký. Vui lòng chuyển sang tab Đăng nhập.")

    admin_email_env = (os.environ.get("ADMIN_EMAIL") or "").strip().lower()
    is_first = count_users() == 0
    role = "admin" if (is_first or (admin_email_env and email == admin_email_env)) else "user"

    user_id = uuid.uuid4().hex[:14]
    user = create_user(
        user_id=user_id,
        email=email,
        full_name=full_name,
        password_hash=hash_password(password),
        role=role,
    )
    token = create_access_token(user["id"], user["email"], user["role"])
    return {"token": token, "user": user, "db": get_db_info()}


@app.post("/api/auth/login")
def api_login(payload: LoginPayload) -> dict[str, Any]:
    email = payload.email.strip().lower()
    user_with_hash = get_user_by_email(email, include_hash=True)
    if not user_with_hash or not verify_password(payload.password or "", user_with_hash.get("password_hash", "")):
        raise HTTPException(status_code=401, detail="Email hoặc mật khẩu không chính xác.")
    if not user_with_hash.get("is_active", True):
        raise HTTPException(status_code=403, detail="Tài khoản của bạn đã bị Quản trị viên tạm khóa.")

    touch_user_login(user_with_hash["id"])
    user = get_user_by_id(user_with_hash["id"]) or user_with_hash
    user.pop("password_hash", None)
    token = create_access_token(user["id"], user["email"], user["role"])
    return {"token": token, "user": user, "db": get_db_info()}


@app.get("/api/auth/me")
def api_me(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"user": user, "db": get_db_info(), "is_serverless": IS_SERVERLESS}


# ==================== GOOGLE SIGN-IN (SSO + USER-BILLED GOOGLE AI) ====================
@app.get("/api/auth/google/config")
def api_google_oauth_config(request: Request) -> dict[str, Any]:
    cfg = get_google_client_config()
    origin = _resolve_request_origin(request)
    return {
        "configured": cfg["configured"],
        "client_id": cfg["client_id"],
        "has_secret": cfg["has_secret"],
        "scopes": cfg["scopes"],
        "origin": origin,
        "redirect_uri": f"{origin}/api/auth/google/callback",
    }


@app.post("/api/auth/google/config")
def api_save_google_oauth_config(payload: GoogleOAuthConfigPayload, request: Request) -> dict[str, Any]:
    cfg = get_google_client_config()
    if cfg["configured"]:
        tok = _extract_bearer_token(request)
        decoded = decode_access_token(tok) if tok else None
        caller = get_user_by_id(str(decoded["sub"])) if (decoded and decoded.get("sub")) else None
        if not caller or caller.get("role") != "admin":
            raise HTTPException(
                status_code=403,
                detail="Chỉ Quản trị viên (Admin) mới được phép thay đổi cấu hình Google OAuth của hệ thống.",
            )

    cid = payload.client_id.strip()
    csec = payload.client_secret.strip()
    if not cid or ".apps.googleusercontent.com" not in cid:
        raise HTTPException(
            status_code=400,
            detail="Google Client ID không hợp lệ (phải có đuôi .apps.googleusercontent.com).",
        )
    updates: dict[str, Any] = {"google_oauth_client_id": cid}
    if csec:
        updates["google_oauth_client_secret"] = csec
    save_settings(updates)
    new_cfg = get_google_client_config()
    return {
        "ok": True,
        "configured": new_cfg["configured"],
        "client_id": new_cfg["client_id"],
        "has_secret": new_cfg["has_secret"],
    }


@app.get("/api/auth/google/login")
def api_google_oauth_login(request: Request, link_token: str = "") -> Response:
    cfg = get_google_client_config()
    if not cfg["configured"] or not cfg["has_secret"]:
        return RedirectResponse(url="/?google_setup_needed=1")

    link_uid = ""
    if link_token.strip():
        decoded = decode_access_token(link_token.strip())
        if decoded and decoded.get("sub"):
            link_uid = str(decoded["sub"])

    redirect_uri = f"{_resolve_request_origin(request)}/api/auth/google/callback"
    state_jwt = create_access_token(
        user_id=link_uid or "anon",
        email="google_oauth_state",
        role="oauth_state",
        expires_seconds=900,
    )
    auth_url = build_google_authorize_url(redirect_uri=redirect_uri, state_token=state_jwt)
    return RedirectResponse(url=auth_url)


@app.get("/api/auth/google/callback")
def api_google_oauth_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = "",
) -> HTMLResponse:
    if error:
        return HTMLResponse(
            f"<script>alert('Đăng nhập Google bị hủy hoặc từ chối: {error}'); window.location.replace('/');</script>"
        )
    state_payload = decode_access_token(state) if state else None
    if not code or not state_payload or state_payload.get("role") != "oauth_state":
        return HTMLResponse(
            "<script>alert('Phiên xác thực Google không hợp lệ hoặc đã hết hạn. Vui lòng thử lại.'); window.location.replace('/');</script>"
        )

    link_uid = str(state_payload.get("sub") or "")
    if link_uid == "anon":
        link_uid = ""

    try:
        redirect_uri = f"{_resolve_request_origin(request)}/api/auth/google/callback"
        tok_data = exchange_google_code(code=code, redirect_uri=redirect_uri)
        g_info = fetch_google_userinfo(tok_data["access_token"])
        _, jwt_tok, _ = _finalize_google_login_and_ai_sync(
            g_info=g_info,
            access_token=tok_data["access_token"],
            refresh_token=tok_data["refresh_token"],
            expires_at=tok_data["expires_at"],
            link_user_id=link_uid,
        )
        safe_jwt_json = json.dumps(jwt_tok)
        return HTMLResponse(
            f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Đang đăng nhập Google...</title></head>
            <body><script>
              localStorage.setItem("scholarstudio_jwt_v1", {safe_jwt_json});
              window.location.replace("/?google_connected=1");
            </script></body></html>"""
        )
    except Exception as exc:
        err_json = json.dumps(f"Lỗi kết nối Google OAuth: {exc}")
        return HTMLResponse(
            f"<script>alert({err_json}); window.location.replace('/');</script>"
        )


@app.post("/api/auth/google/token")
def api_google_token_login(payload: GoogleTokenLoginPayload, request: Request) -> dict[str, Any]:
    """Handles Client-ID-only Google Identity Services popup sign-in & AI project auto-discovery."""
    existing_jwt = _extract_bearer_token(request)
    decoded = decode_access_token(existing_jwt) if existing_jwt else None
    link_uid = str(decoded["sub"]) if (decoded and decoded.get("sub")) else ""

    try:
        g_info = fetch_google_userinfo(payload.access_token.strip())
        expires_at = int(time.time() + max(300, int(payload.expires_in or 3500)))
        user, jwt_tok, projects = _finalize_google_login_and_ai_sync(
            g_info=g_info,
            access_token=payload.access_token.strip(),
            refresh_token="",
            expires_at=expires_at,
            link_user_id=link_uid,
        )
        return {
            "ok": True,
            "token": jwt_tok,
            "user": user,
            "projects": projects,
            "db": get_db_info(),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ==================== ADMIN ROUTES ====================
@app.get("/api/admin/overview")
def api_admin_overview(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return {
        "stats": get_global_admin_stats(),
        "users": list_all_users_with_stats(),
        "db": get_db_info(),
    }


@app.patch("/api/admin/users/{target_user_id}")
def api_admin_update_user(
    target_user_id: str,
    payload: AdminUserUpdatePayload,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    target = get_user_by_id(target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    if target_user_id == admin["id"]:
        if payload.is_active is False:
            raise HTTPException(status_code=400, detail="Bạn không thể tự khóa tài khoản Admin của chính mình.")
        if payload.role and payload.role != "admin":
            raise HTTPException(status_code=400, detail="Bạn không thể tự hạ quyền Admin của chính mình.")

    updated = update_user_admin(target_user_id, role=payload.role, is_active=payload.is_active)
    return {"ok": True, "user": updated}


@app.delete("/api/admin/users/{target_user_id}")
def api_admin_delete_user(
    target_user_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    if target_user_id == admin["id"]:
        raise HTTPException(status_code=400, detail="Bạn không thể tự xóa tài khoản Admin của chính mình.")
    target = get_user_by_id(target_user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    delete_user_by_id(target_user_id)
    return {"ok": True}


def _sanitize_settings_for_client(s: dict[str, Any]) -> dict[str, Any]:
    out = dict(s)
    has_g_tok = bool(
        str(out.pop("google_oauth_access_token", "") or "").strip()
        or str(out.pop("google_oauth_refresh_token", "") or "").strip()
    )
    out.pop("google_oauth_client_secret", None)
    try:
        g_projects = json.loads(out.get("google_projects_json") or "[]")
    except Exception:
        g_projects = []
    out["google_oauth_connected"] = has_g_tok
    out["google_projects"] = g_projects
    return out


# ==================== PER-USER AI SETTINGS & OAUTH ROUTES ====================
@app.get("/api/settings")
def api_get_settings(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    s = get_user_settings(user["id"])
    clean = _sanitize_settings_for_client(s)
    return {
        **clean,
        "is_serverless": IS_SERVERLESS,
        "has_env_gemini_key": False,
        "has_env_openai_key": False,
        "has_personal_key": has_personal_ai_connection(s),
        "connected_providers": list_connected_providers(s),
    }


@app.post("/api/settings")
def api_save_settings(payload: SettingsPayload, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    if updates.get("google_user_project_id"):
        cur = get_user_settings(user["id"])
        try:
            projs = json.loads(cur.get("google_projects_json") or "[]")
        except Exception:
            projs = []
        picked = next((p for p in projs if p.get("project_id") == updates["google_user_project_id"]), None)
        if picked is not None:
            updates["google_billing_enabled"] = "true" if picked.get("billing_enabled") else "false"
            updates["account_tier_status"] = "paid" if picked.get("billing_enabled") else "free_warning"
        if cur.get("google_oauth_access_token"):
            ensure_gemini_service_enabled(cur["google_oauth_access_token"], updates["google_user_project_id"])
    saved = save_user_settings(user["id"], updates)
    return {
        "ok": True,
        "settings": _sanitize_settings_for_client(saved),
        "has_personal_key": has_personal_ai_connection(saved),
        "connected_providers": list_connected_providers(saved),
    }


@app.post("/api/settings/google/sync-projects")
def api_sync_google_projects(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    s = get_user_settings(user["id"])
    access_tok = str(s.get("google_oauth_access_token") or "").strip()
    refresh_tok = str(s.get("google_oauth_refresh_token") or "").strip()
    if not access_tok and not refresh_tok:
        raise HTTPException(status_code=400, detail="Bạn chưa đăng nhập liên kết Tài khoản Google.")
    try:
        expires_at = int(float(s.get("google_oauth_expires_at") or 0))
    except Exception:
        expires_at = 0
    try:
        if refresh_tok and (not access_tok or (expires_at > 0 and time.time() >= expires_at - 120)):
            ref = refresh_google_access_token(refresh_tok)
            access_tok = ref["access_token"]
            save_user_settings(
                user["id"],
                {"google_oauth_access_token": access_tok, "google_oauth_expires_at": str(ref["expires_at"])},
            )
        projects = discover_user_google_ai_projects(access_tok)
        prev_proj = str(s.get("google_user_project_id") or "").strip()
        chosen = next((p for p in projects if p["project_id"] == prev_proj), None) or (projects[0] if projects else None)
        best_id = chosen["project_id"] if chosen else ""
        best_bill = bool(chosen.get("billing_enabled")) if chosen else False
        saved = save_user_settings(
            user["id"],
            {
                "google_user_project_id": best_id,
                "google_projects_json": json.dumps(projects, ensure_ascii=False),
                "google_billing_enabled": "true" if best_bill else "false",
                "account_tier_status": "paid" if best_bill else ("no_project_warning" if not best_id else "free_warning"),
            },
        )
        return {
            "ok": True,
            "projects": projects,
            "settings": _sanitize_settings_for_client(saved),
            "has_personal_key": has_personal_ai_connection(saved),
            "connected_providers": list_connected_providers(saved),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/settings/google/disconnect")
def api_disconnect_google_oauth(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    saved = save_user_settings(
        user["id"],
        {
            "google_oauth_email": "",
            "google_oauth_access_token": "",
            "google_oauth_refresh_token": "",
            "google_oauth_expires_at": "0",
            "google_user_project_id": "",
            "google_projects_json": "[]",
            "google_billing_enabled": "false",
        },
    )
    return {
        "ok": True,
        "settings": _sanitize_settings_for_client(saved),
        "has_personal_key": has_personal_ai_connection(saved),
        "connected_providers": list_connected_providers(saved),
    }


@app.post("/api/settings/switch-provider")
def api_switch_provider(payload: SwitchProviderPayload, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    current = get_user_settings(user["id"])
    candidate = dict(current)
    candidate["provider"] = payload.provider.strip().lower()
    if payload.active_custom_id is not None:
        candidate["active_custom_id"] = payload.active_custom_id.strip()
    if not has_personal_ai_connection(candidate):
        raise HTTPException(
            status_code=400,
            detail="Gói AI này chưa được kết nối trong tài khoản của bạn. Vui lòng đăng nhập Google hoặc gắn khóa trước.",
        )
    updates: dict[str, Any] = {"provider": candidate["provider"]}
    if payload.active_custom_id is not None:
        updates["active_custom_id"] = candidate["active_custom_id"]
    saved = save_user_settings(user["id"], updates)
    return {
        "ok": True,
        "settings": _sanitize_settings_for_client(saved),
        "has_personal_key": has_personal_ai_connection(saved),
        "connected_providers": list_connected_providers(saved),
    }


@app.post("/api/settings/oauth/openrouter/exchange")
def api_oauth_openrouter_exchange(
    payload: OpenRouterOAuthExchangePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        exchanged = exchange_openrouter_oauth_code(
            code=payload.code,
            code_verifier=payload.code_verifier,
            code_challenge_method=payload.code_challenge_method,
        )
        tier_info = exchanged["tier_info"]
        saved = save_user_settings(
            user["id"],
            {
                "provider": "openrouter",
                "openrouter_api_key": exchanged["api_key"],
                "pro_unlimited_mode": "true",
                "max_output_tokens": "0",
                "connected_oauth_label": tier_info.get("label") or "OAuth 1-Chạm",
                "account_tier_status": tier_info.get("tier") or "paid",
            },
        )
        return {
            "ok": True,
            "tier_info": tier_info,
            "settings": saved,
            "has_personal_key": has_personal_ai_connection(saved),
            "connected_providers": list_connected_providers(saved),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/settings/test")
def api_test_settings(payload: SettingsPayload, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    merged = _merge_user_runtime_settings(user, payload.model_dump(exclude_none=True))
    try:
        gw = LLMGateway(settings_override=merged)
        res = gw.test_connection()
        tier_status = (res.get("tier_info") or {}).get("tier") or "paid"
        save_user_settings(user["id"], {"account_tier_status": tier_status})
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/settings/discover-models")
def api_discover_models(payload: SettingsPayload, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    merged = _merge_user_runtime_settings(user, payload.model_dump(exclude_none=True))
    try:
        gw = LLMGateway(settings_override=merged)
        models = gw.discover_models()
        return {"ok": True, "provider": gw.provider, "models": models}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ==================== PROJECT ROUTES (USER-SCOPED) ====================
@app.get("/api/projects")
def api_list_projects(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "projects": list_projects(user_id=user["id"]),
        "is_serverless": IS_SERVERLESS,
        "db": get_db_info(),
        "stats": get_workspace_stats(user_id=user["id"]),
    }


@app.post("/api/projects")
async def api_create_project(
    title: str = Form(...),
    doc_type: str = Form("thesis"),
    description: str = Form(""),
    author_name: str = Form(""),
    institution: str = Form(""),
    citation_style: str = Form("vn_moet"),
    target_length: str = Form("medium"),
    auto_search: bool = Form(True),
    humanize_enabled: bool = Form(True),
    explicit_sample_names: str = Form("[]"),
    defer_start: bool = Form(False),
    files: List[UploadFile] = File(default=[]),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not title.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên chủ đề / đề tài báo cáo.")

    project_id = uuid.uuid4().hex[:12]
    create_project(
        {
            "id": project_id,
            "user_id": user["id"],
            "title": title.strip(),
            "doc_type": doc_type,
            "description": description.strip(),
            "author_name": author_name.strip() or user.get("full_name", ""),
            "institution": institution.strip(),
            "citation_style": citation_style,
            "target_length": target_length,
            "auto_search": auto_search,
            "humanize_enabled": humanize_enabled,
        }
    )

    try:
        explicit_samples = set(json.loads(explicit_sample_names or "[]"))
    except Exception:
        explicit_samples = set()

    if files:
        proj_upload_dir = UPLOADS_DIR / project_id
        proj_upload_dir.mkdir(parents=True, exist_ok=True)
        for uf in files:
            if not uf.filename:
                continue
            safe_name = Path(uf.filename).name
            dest = proj_upload_dir / safe_name
            with dest.open("wb") as f_out:
                shutil.copyfileobj(uf.file, f_out)
            _ingest_uploaded_file(project_id, dest, safe_name in explicit_samples)

    if not defer_start:
        execute_next_step(project_id, settings_override=_merge_user_runtime_settings(user, None))

    return _build_bundle(project_id)


def _ingest_uploaded_file(project_id: str, dest: Path, is_explicit_sample: bool) -> dict[str, Any] | None:
    safe_name = dest.name
    try:
        parsed = parse_uploaded_file(dest, explicit_is_sample=is_explicit_sample)
        saved = add_source(
            project_id,
            {
                "source_type": "uploaded_file",
                "filename": safe_name,
                "file_path": str(dest),
                "title": parsed["title"],
                "authors": parsed["authors"],
                "year": parsed["year"],
                "pages": parsed["pages"],
                "headings": parsed["headings"],
                "style_meta": parsed["style_meta"],
                "is_sample_candidate": parsed["is_sample_candidate"],
                "sample_reason": parsed["sample_reason"],
                "include_in_references": True,
            },
        )
        add_log(
            project_id,
            1,
            "Bộ phận Tiếp nhận",
            f"Đã nạp tài liệu '{safe_name}' ({len(parsed['pages'])} trang/phần).",
        )
        return saved
    except Exception as exc:
        add_log(
            project_id,
            1,
            "Bộ phận Tiếp nhận",
            f"Không thể đọc file '{safe_name}': {exc}",
            level="warn",
        )
        return None


@app.post("/api/projects/{project_id}/upload")
async def api_upload_single_file(
    project_id: str,
    is_sample: bool = Form(False),
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    if not file.filename:
        raise HTTPException(status_code=400, detail="Tên file không hợp lệ.")

    proj_upload_dir = UPLOADS_DIR / project_id
    proj_upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename).name
    dest = proj_upload_dir / safe_name
    with dest.open("wb") as f_out:
        shutil.copyfileobj(file.file, f_out)

    saved = _ingest_uploaded_file(project_id, dest, is_sample)
    return {"ok": True, "source": saved}


@app.post("/api/projects/restore")
def api_restore_project(
    snapshot: dict[str, Any] = Body(...),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    restored = restore_project_snapshot(snapshot, owner_user_id=user["id"])
    if not restored:
        raise HTTPException(status_code=400, detail="Dữ liệu khôi phục không hợp lệ.")
    _assert_project_access(restored["id"], user)
    return _build_bundle(restored["id"])


@app.get("/api/projects/{project_id}")
def api_get_project_bundle(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/run-step")
def api_run_next_step(
    project_id: str,
    payload: StepPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    merged_settings = _merge_user_runtime_settings(user, payload.settings_override if payload else None)
    step_info = execute_next_step(project_id, settings_override=merged_settings)
    bundle = _build_bundle(project_id)
    return {
        **step_info,
        **bundle,
    }


@app.post("/api/projects/{project_id}/run-step-stream")
def api_run_next_step_stream(
    project_id: str,
    payload: StepPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """
    Streams Server-Sent Events (SSE) with immediate 5ms TTFB and 3.5s keepalive heartbeats
    so Vercel Edge, proxies, and browsers never time out even during deep frontier reasoning.
    """
    _assert_project_access(project_id, user)
    merged_settings = _merge_user_runtime_settings(user, payload.settings_override if payload else None)

    def _event_gen() -> Iterator[str]:
        t0 = time.monotonic()
        yield ": ping\n\n"
        yield f"data: {json.dumps({'type': 'started'}, ensure_ascii=False)}\n\n"

        result_q: queue.Queue[tuple[bool, Any]] = queue.Queue()

        def _worker() -> None:
            try:
                info = execute_next_step(project_id, settings_override=merged_settings)
                bundle = _build_bundle(project_id)
                result_q.put((True, {**info, **bundle}))
            except Exception as exc:
                result_q.put((False, str(exc)))

        th = threading.Thread(target=_worker, daemon=True)
        th.start()

        while True:
            try:
                ok, val = result_q.get(timeout=2.5)
                if ok:
                    yield f"data: {json.dumps({'type': 'done', 'result': val}, ensure_ascii=False)}\n\n"
                else:
                    yield f"data: {json.dumps({'type': 'error', 'detail': val}, ensure_ascii=False)}\n\n"
                break
            except queue.Empty:
                elapsed = int(time.monotonic() - t0)
                recent_logs = get_logs(project_id, after_id=0)
                latest_msg = recent_logs[-1]["message"] if recent_logs else "Đang suy luận & xử lý..."
                proj_now = get_project(project_id) or {}
                cards_cnt = len(list_evidence_cards(project_id)) if proj_now.get("status") == "extracting_evidence" else None
                hb = {
                    "type": "heartbeat",
                    "elapsed": elapsed,
                    "latest_log": latest_msg,
                    "status": proj_now.get("status"),
                    "qa_report": proj_now.get("qa_report") or {},
                    "cards_count": cards_cnt,
                }
                yield f"data: {json.dumps(hb, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream; charset=utf-8",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/projects/{project_id}/sample-choice")
def api_sample_choice(
    project_id: str,
    payload: SampleChoicePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    prepare_sample_choice(
        project_id=project_id,
        use_sample=payload.use_sample,
        include_sample_as_source=payload.include_sample_as_source,
    )
    return _build_bundle(project_id)


@app.put("/api/projects/{project_id}/outline")
def api_save_outline(
    project_id: str,
    payload: OutlineSavePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    update_project(project_id, outline=payload.outline)
    sync_sections_from_outline(project_id, payload.outline)
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/outline/refine")
def api_refine_outline(
    project_id: str,
    payload: OutlineRefinePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    if not payload.feedback.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập yêu cầu chỉnh sửa sườn bài.")
    try:
        merged = _merge_user_runtime_settings(user, payload.settings_override)
        llm = LLMGateway(settings_override=merged)
        new_outline = refine_outline_with_feedback(
            project_id=project_id,
            current_outline=payload.outline,
            feedback=payload.feedback.strip(),
            llm=llm,
        )
        bundle = _build_bundle(project_id)
        bundle["outline"] = new_outline
        return bundle
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/confirm-outline")
def api_confirm_outline(
    project_id: str,
    payload: OutlineSavePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    if not payload.outline:
        raise HTTPException(status_code=400, detail="Sườn bài chưa có chương/mục nào.")

    prepare_confirmed_outline(project_id=project_id, confirmed_outline=payload.outline)
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/retry")
def api_retry_project(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    prepare_retry(project_id)
    return _build_bundle(project_id)


@app.put("/api/projects/{project_id}/section")
def api_update_section_text(
    project_id: str,
    payload: SectionEditPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    update_section_by_key(project_id, payload.section_key, content_md=payload.content_md)
    compile_citations_and_export(project_id, log_activity=False)
    add_log(
        project_id,
        5,
        "Phòng Chế bản & Xuất bản",
        f"Đã lưu chỉnh sửa mục '{payload.section_key}' và cập nhật lại file Word & PDF.",
        level="success",
    )
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/section/humanize")
def api_humanize_section(
    project_id: str,
    payload: SectionHumanizePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    proj = _assert_project_access(project_id, user)
    sections = list_sections(project_id)
    target = next((s for s in sections if s["section_key"] == payload.section_key), None)
    if not target or not (target.get("content_md") or "").strip():
        raise HTTPException(status_code=404, detail="Không tìm thấy nội dung mục cần khử văn AI.")

    try:
        merged = _merge_user_runtime_settings(user, payload.settings_override)
        llm = LLMGateway(settings_override=merged)
        rewritten, stats = humanize_section_text(
            content_md=target["content_md"],
            section_title=target["section_title"],
            project_title=proj["title"],
            llm=llm,
        )
        update_section_by_key(project_id, payload.section_key, content_md=rewritten)
        compile_citations_and_export(project_id, log_activity=False)
        before_n = stats["before"]["total_tells"]
        after_n = stats["after"]["total_tells"]
        add_log(
            project_id,
            4,
            "Humanizer (Khử văn AI)",
            f"Đã khử văn phong AI cho mục '{payload.section_key}' (dấu hiệu AI: {before_n} → {after_n}) và cập nhật lại Word & PDF.",
            level="success",
        )
        bundle = _build_bundle(project_id)
        bundle["humanize_stats"] = stats
        return bundle
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/rebuild-exports")
def api_rebuild_exports(
    project_id: str,
    citation_style: str | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    if citation_style in ("apa7", "ieee", "vn_moet"):
        update_project(project_id, citation_style=citation_style)
    compile_citations_and_export(project_id, log_activity=True)
    return _build_bundle(project_id)


@app.patch("/api/projects/{project_id}/sources/{source_id}")
def api_update_source(
    project_id: str,
    source_id: int,
    payload: SourceUpdatePayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    src = get_source(source_id, include_pages=False)
    if not src or src["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu.")

    updates = payload.model_dump(exclude_none=True)
    if updates:
        update_source(source_id, **updates)
    return _build_bundle(project_id)


@app.delete("/api/projects/{project_id}/sources/{source_id}")
def api_delete_source(
    project_id: str,
    source_id: int,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    src = get_source(source_id, include_pages=False)
    if not src or src["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu.")
    delete_source(source_id)
    return _build_bundle(project_id)


@app.get("/api/projects/{project_id}/download/{fmt}")
def api_download_export(
    project_id: str,
    fmt: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    proj = _assert_project_access(project_id, user)

    fmt_clean = fmt.lower().strip()
    slug_title = re.sub(r'[\\/*?:"<>|]+', "", proj["title"])[:65].strip() or "Bao_Cao"

    if fmt_clean == "md":
        sections = list_sections(project_id)
        bib = proj.get("bibliography") or []
        parts = [f"# {proj['title'].upper()}\n"]
        seen_ch: set[str] = set()
        for sec in sections:
            ch_key = f"{sec['chapter_number']}|{sec['chapter_title']}"
            if ch_key not in seen_ch:
                seen_ch.add(ch_key)
                ch_hdr = (
                    f"{sec['chapter_number']}: {sec['chapter_title']}"
                    if sec["chapter_number"] and sec["chapter_number"].upper() != sec["chapter_title"].upper()
                    else (sec["chapter_title"] or sec["chapter_number"])
                )
                parts.append(f"\n## {ch_hdr}\n")
            if sec["level"] == 2 and sec["section_title"].strip().lower() != sec["chapter_title"].strip().lower():
                parts.append(f"\n### {sec['section_key']}. {sec['section_title']}\n")
            parts.append((sec.get("rendered_md") or sec.get("content_md") or "") + "\n")
        if bib:
            parts.append("\n## TÀI LIỆU THAM KHẢO\n")
            for b in bib:
                parts.append(f"- {b['formatted']}\n")
        from urllib.parse import quote

        md_bytes = "\n".join(parts).encode("utf-8")
        return Response(
            content=md_bytes,
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f"attachment; filename=\"Bao_Cao.md\"; filename*=UTF-8''{quote(f'{slug_title}.md')}"
            },
        )

    if fmt_clean == "docx":
        path_str = proj.get("docx_path") or ""
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ext = "docx"
    elif fmt_clean == "pdf":
        path_str = proj.get("pdf_path") or ""
        media = "application/pdf"
        ext = "pdf"
    else:
        raise HTTPException(status_code=400, detail="Định dạng tải về không hợp lệ (chỉ hỗ trợ docx, pdf hoặc md).")

    if not path_str or not Path(path_str).exists():
        proj = compile_citations_and_export(project_id, log_activity=False)
        path_str = proj.get("docx_path" if ext == "docx" else "pdf_path") or ""

    fpath = Path(path_str)
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Chưa có file xuất bản cho dự án này.")

    return FileResponse(
        path=str(fpath),
        media_type=media,
        filename=f"{slug_title}.{ext}",
    )


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _assert_project_access(project_id, user)
    delete_project(project_id)
    shutil.rmtree(UPLOADS_DIR / project_id, ignore_errors=True)
    return {"ok": True}


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
@app.get("/api/index", response_class=HTMLResponse)
@app.get("/api/index.py", response_class=HTMLResponse)
def serve_index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h3>Đang khởi tạo giao diện...</h3>")
    return HTMLResponse(index_file.read_text(encoding="utf-8"))
