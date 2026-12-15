"""Multi-provider & BYO-AI Pro LLM Gateway (Gemini, OpenAI, Claude, DeepSeek, Groq, OpenRouter, Ollama & User Custom AI Profiles)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Type, TypeVar

import httpx
from google import genai
from google.oauth2.credentials import Credentials as GoogleOAuthCredentials
from openai import OpenAI
from pydantic import BaseModel

from backend.database import IS_SERVERLESS, get_settings, save_user_settings
from backend.google_oauth import (
    discover_user_google_ai_projects,
    ensure_gemini_service_enabled,
    refresh_google_access_token,
)

T = TypeVar("T", bound=BaseModel)

OPENAI_COMPAT_PROVIDERS = {
    "openai": ("openai_api_key", "https://api.openai.com/v1", "OpenAI"),
    "deepseek": ("deepseek_api_key", "https://api.deepseek.com/v1", "DeepSeek"),
    "groq": ("groq_api_key", "https://api.groq.com/openai/v1", "Groq"),
    "openrouter": ("openrouter_api_key", "https://openrouter.ai/api/v1", "OpenRouter"),
    "ollama": ("", "http://localhost:11434/v1", "Ollama Local"),
}


class LLMConfigurationError(RuntimeError):
    """Raised when API credentials or provider settings are missing or invalid."""


class _GoogleUserOAuth(httpx.Auth):
    """Injects the logged-in user's Google OAuth Bearer token and billing project header (`x-goog-user-project`)."""

    def __init__(self, access_token: str, user_project_id: str = "") -> None:
        self.access_token = access_token
        self.user_project_id = user_project_id

    def auth_flow(self, request: httpx.Request):
        request.headers.pop("x-goog-api-key", None)
        request.headers["Authorization"] = f"Bearer {self.access_token}"
        if self.user_project_id:
            request.headers["x-goog-user-project"] = self.user_project_id
        yield request


PROVIDER_CATALOG: list[tuple[str, str, str, str]] = [
    ("gemini", "gemini_api_key", "Google Gemini Paid", "✨"),
    ("openai", "openai_api_key", "OpenAI GPT Paid", "🤖"),
    ("claude", "claude_api_key", "Anthropic Claude Paid", "🧠"),
    ("deepseek", "deepseek_api_key", "DeepSeek Paid", "🐋"),
    ("groq", "groq_api_key", "Groq Cloud Dev", "⚡"),
    ("openrouter", "openrouter_api_key", "OpenRouter Paid", "🌐"),
]


def _has_google_oauth_ai_ready(s: dict[str, Any]) -> bool:
    has_tok = bool(str(s.get("google_oauth_access_token") or "").strip() or str(s.get("google_oauth_refresh_token") or "").strip())
    has_proj = bool(str(s.get("google_user_project_id") or "").strip())
    return has_tok and has_proj


def list_connected_providers(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """Returns every paid AI provider or Google OAuth subscription connected to this user's account."""
    s = settings or {}
    active_prov = str(s.get("provider") or "gemini").strip().lower()
    active_cus_id = str(s.get("active_custom_id") or "").strip()
    connected: list[dict[str, Any]] = []

    google_oauth_ready = _has_google_oauth_ai_ready(s)
    gemini_key = str(s.get("gemini_api_key") or "").strip()
    if google_oauth_ready or gemini_key:
        g_email = str(s.get("google_oauth_email") or "").strip()
        g_proj = str(s.get("google_user_project_id") or "").strip()
        if google_oauth_ready and not gemini_key:
            g_label = f"Google AI ({g_email or g_proj})"
            g_icon = "🔵"
        else:
            g_label = "Google Gemini Paid"
            g_icon = "✨"
        connected.append(
            {
                "provider": "gemini",
                "custom_id": "",
                "label": g_label,
                "icon": g_icon,
                "is_active": active_prov == "gemini",
            }
        )

    for pid, key_field, label, icon in PROVIDER_CATALOG:
        if pid == "gemini":
            continue
        key_val = str(s.get(key_field) or "").strip()
        if key_val:
            connected.append(
                {
                    "provider": pid,
                    "custom_id": "",
                    "label": label,
                    "icon": icon,
                    "is_active": active_prov == pid,
                }
            )

    raw_custom = s.get("custom_providers_json") or "[]"
    try:
        profiles = json.loads(raw_custom) if isinstance(raw_custom, str) else list(raw_custom)
    except Exception:
        profiles = []
    for prof in profiles:
        if not isinstance(prof, dict):
            continue
        c_key = str(prof.get("api_key") or "").strip()
        c_url = str(prof.get("base_url") or "").strip()
        if c_key or ("localhost" in c_url or "127.0.0.1" in c_url):
            cid = str(prof.get("id") or "")
            connected.append(
                {
                    "provider": "custom",
                    "custom_id": cid,
                    "label": str(prof.get("name") or "Gói AI Cá nhân"),
                    "icon": "➕",
                    "is_active": active_prov == "custom" and (cid == active_cus_id or not active_cus_id),
                }
            )

    ollama_url = str(s.get("ollama_base_url") or "").strip()
    if active_prov == "ollama" and ollama_url and (not IS_SERVERLESS or ("localhost" not in ollama_url and "127.0.0.1" not in ollama_url)):
        connected.append(
            {
                "provider": "ollama",
                "custom_id": "",
                "label": "Ollama GPU Server",
                "icon": "💻",
                "is_active": True,
            }
        )

    return connected


def has_personal_ai_connection(settings: dict[str, Any]) -> bool:
    """Checks if the user's currently selected AI package has a personal credential configured."""
    s = settings or {}
    prov = str(s.get("provider") or "gemini").strip().lower()
    if prov == "ollama":
        ollama_url = str(s.get("ollama_base_url") or "").strip()
        if IS_SERVERLESS and ("localhost" in ollama_url or "127.0.0.1" in ollama_url):
            return False
        return bool(ollama_url)
    if prov == "custom":
        raw_custom = s.get("custom_providers_json") or "[]"
        try:
            profiles = json.loads(raw_custom) if isinstance(raw_custom, str) else list(raw_custom)
        except Exception:
            profiles = []
        active_id = str(s.get("active_custom_id") or "").strip()
        target = next((p for p in profiles if isinstance(p, dict) and str(p.get("id")) == active_id), None)
        if target is None and profiles and isinstance(profiles[0], dict):
            target = profiles[0]
        if not target:
            return False
        c_key = str(target.get("api_key") or "").strip()
        c_url = str(target.get("base_url") or "").strip()
        return bool(c_key or ("localhost" in c_url or "127.0.0.1" in c_url))

    if prov == "gemini":
        if str(s.get("gemini_api_key") or "").strip():
            return True
        return _has_google_oauth_ai_ready(s)

    key_map = {
        "openai": "openai_api_key",
        "claude": "claude_api_key",
        "deepseek": "deepseek_api_key",
        "groq": "groq_api_key",
        "openrouter": "openrouter_api_key",
    }
    kf = key_map.get(prov)
    return bool(kf and str(s.get(kf) or "").strip())


def exchange_openrouter_oauth_code(
    code: str,
    code_verifier: str,
    code_challenge_method: str = "S256",
) -> dict[str, Any]:
    """Exchanges an OpenRouter OAuth PKCE authorization code for the user's personal API key and inspects their paid tier."""
    if not code.strip() or not code_verifier.strip():
        raise LLMConfigurationError("Thiếu mã xác thực OAuth (code / code_verifier).")
    with httpx.Client(timeout=15.0) as client:
        resp = client.post(
            "https://openrouter.ai/api/v1/auth/keys",
            json={
                "code": code.strip(),
                "code_verifier": code_verifier.strip(),
                "code_challenge_method": code_challenge_method or "S256",
            },
        )
        if resp.status_code >= 400:
            raise LLMConfigurationError(
                f"Không thể hoàn tất đăng nhập OAuth OpenRouter (HTTP {resp.status_code}): {resp.text[:200]}"
            )
        payload = resp.json()
        api_key = str(payload.get("key") or "").strip()
        if not api_key:
            raise LLMConfigurationError("Máy chủ OAuth không trả về khóa kết nối hợp lệ.")

    gw = LLMGateway(
        settings_override={
            "provider": "openrouter",
            "openrouter_api_key": api_key,
            "pro_unlimited_mode": "true",
            "max_output_tokens": "0",
        }
    )
    tier_info = gw.inspect_paid_tier()
    return {
        "api_key": api_key,
        "tier_info": tier_info,
    }


def _strip_json_fences(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.IGNORECASE).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start_brace = text.find("{")
    start_bracket = text.find("[")
    candidates = [i for i in (start_brace, start_bracket) if i != -1]
    if candidates:
        first = min(candidates)
        if first > 0:
            text = text[first:]
    end_brace = text.rfind("}")
    end_bracket = text.rfind("]")
    end_candidates = [i for i in (end_brace, end_bracket) if i != -1]
    if end_candidates:
        last = max(end_candidates)
        text = text[: last + 1]
    return text.strip()


def _repair_truncated_json(raw: str) -> str:
    text = _strip_json_fences(raw)
    if not text:
        return "{}"
    in_str = False
    escaped = False
    stack: list[str] = []
    for ch in text:
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_str:
            escaped = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch in "{[":
                stack.append("}" if ch == "{" else "]")
            elif ch in "}]" and stack and stack[-1] == ch:
                stack.pop()
    repaired = text
    if in_str:
        repaired += '"'
    repaired = re.sub(r",\s*$", "", repaired)
    if stack:
        repaired += "".join(reversed(stack))
    return repaired


class LLMGateway:
    """Unified BYO-AI Pro interface supporting built-in providers and user-defined Custom AI profiles without artificial token caps."""

    def __init__(self, settings_override: dict[str, Any] | None = None) -> None:
        self.settings = dict(settings_override or get_settings())
        self.raw_provider = (self.settings.get("provider") or "gemini").strip().lower()
        self.custom_profile: dict[str, Any] | None = None

        if self.raw_provider == "custom":
            self.custom_profile = self._resolve_active_custom_profile()
            self.provider = (self.custom_profile.get("protocol") or "openai").strip().lower()
        else:
            self.provider = self.raw_provider

        self._oauth_lock = threading.Lock()
        self.is_pro_unlimited = str(self.settings.get("pro_unlimited_mode", "true")).lower() in ("true", "1", "yes")
        self.allow_fallback = str(self.settings.get("allow_model_fallback", "false")).lower() in ("true", "1", "yes")
        raw_think = str(self.settings.get("thinking_level") or "medium").strip().lower()
        self.thinking_level = raw_think if raw_think in ("minimal", "low", "medium", "high", "xhigh") else "medium"
        raw_max_tok = self.settings.get("max_output_tokens")
        try:
            self.max_output_tokens = int(raw_max_tok) if raw_max_tok not in (None, "") else 0
        except Exception:
            self.max_output_tokens = 0

    def _resolve_active_custom_profile(self) -> dict[str, Any]:
        raw_list = self.settings.get("custom_providers_json") or "[]"
        try:
            profiles = json.loads(raw_list) if isinstance(raw_list, str) else list(raw_list)
        except Exception:
            profiles = []
        active_id = (self.settings.get("active_custom_id") or "").strip()
        for p in profiles:
            if isinstance(p, dict) and str(p.get("id")) == active_id:
                return p
        if profiles and isinstance(profiles[0], dict):
            return profiles[0]
        raise LLMConfigurationError(
            "Bạn đang chọn 'Gói AI Tùy chỉnh' nhưng chưa tạo hoặc chọn hồ sơ AI nào. Vui lòng mở 'Cấu hình Nguồn AI' để thêm gói AI của bạn."
        )

    def _resolve_model(self, tier: str = "fast") -> str:
        is_deep = tier == "deep"
        if self.custom_profile is not None:
            m = (
                self.custom_profile.get("deep_model")
                if is_deep
                else self.custom_profile.get("fast_model")
            ) or self.custom_profile.get("fast_model") or self.custom_profile.get("deep_model")
            if not m:
                raise LLMConfigurationError("Hồ sơ AI tùy chỉnh của bạn chưa nhập tên Model.")
            return str(m).strip()

        if self.provider == "gemini":
            model = (
                self.settings.get("gemini_deep_model")
                if is_deep
                else self.settings.get("gemini_fast_model")
            ) or ("gemini-4-carbon" if is_deep else "gemini-4-hydrogen")
            old_gem_prefixes = (
                "gemini-1.",
                "gemini-2.",
                "gemini-3.0",
                "gemini-3.1",
                "gemini-3.8",
                "gemini-pro",
                "gemini-flash",
            )
            if any(model.startswith(dep) for dep in old_gem_prefixes):
                model = "gemini-4-carbon" if is_deep else "gemini-4-hydrogen"
            # Ở Phòng 1-3 (tier='fast' đọc lọc JSON số lượng lớn), tự động dùng Gemini 4 Hydrogen (thinking_level='low') tốc độ cao thay vì Carbon/Neon
            if not is_deep and model in ("gemini-4-carbon", "gemini-4-neon"):
                model = "gemini-4-hydrogen"
            return model
        if self.provider == "openai":
            model = (
                self.settings.get("openai_deep_model") if is_deep else self.settings.get("openai_fast_model")
            ) or ("gpt-6.3-astra" if is_deep else "gpt-6.2-sol")
            old_oai_prefixes = ("gpt-3.5", "gpt-4", "gpt-5", "o1", "o3", "o4", "chatgpt-4o")
            if any(model.startswith(dep) for dep in old_oai_prefixes):
                model = "gpt-6.3-astra" if is_deep else "gpt-6.2-sol"
            if not is_deep and model in ("gpt-6.3-astra", "gpt-6.2-astra"):
                model = "gpt-6.2-sol"
            return model
        if self.provider == "claude":
            model = (
                self.settings.get("claude_deep_model") if is_deep else self.settings.get("claude_fast_model")
            ) or ("claude-opus-5-5" if is_deep else "claude-sonnet-5-5")
            old_claude_prefixes = (
                "claude-2",
                "claude-3",
                "claude-instant",
                "claude-sonnet-4",
                "claude-opus-4",
                "claude-haiku-4",
            )
            if any(model.startswith(dep) for dep in old_claude_prefixes):
                model = "claude-opus-5-5" if is_deep else "claude-sonnet-5-5"
            if not is_deep and model in ("claude-fable-5-2", "claude-opus-5-5"):
                model = "claude-sonnet-5-5"
            return model
        if self.provider == "deepseek":
            model = (
                self.settings.get("deepseek_deep_model") if is_deep else self.settings.get("deepseek_fast_model")
            ) or ("deepseek-v4-pro" if is_deep else "deepseek-flash")
            if model in ("deepseek-chat", "deepseek-reasoner") or model.startswith(("deepseek-v2", "deepseek-v3", "deepseek-r1", "deepseek-v4-flash")):
                model = "deepseek-v4-pro" if is_deep else "deepseek-flash"
            return model
        if self.provider == "groq":
            model = (
                self.settings.get("groq_deep_model") if is_deep else self.settings.get("groq_fast_model")
            ) or ("openai/gpt-oss-120b" if is_deep else "openai/gpt-oss-20b")
            if model.startswith(("llama-", "mixtral-", "gemma-", "gemma2-", "qwen-2", "deepseek-r1")):
                model = "openai/gpt-oss-120b" if is_deep else "openai/gpt-oss-20b"
            return model
        if self.provider == "openrouter":
            return (
                self.settings.get("openrouter_deep_model") if is_deep else self.settings.get("openrouter_fast_model")
            ) or ("anthropic/claude-opus-5-5" if is_deep else "google/gemini-4-hydrogen")
        if self.provider == "ollama":
            m_oll = self.settings.get("ollama_model") or "qwen3.8:27b"
            if m_oll.startswith(("qwen2.5", "llama3")):
                m_oll = "qwen3.8:27b"
            return m_oll
        return "mock-model"

    def _resolve_google_oauth_session(self) -> tuple[str, str] | None:
        """Returns (fresh_access_token, user_gcp_project_id) if the user logged in via Google OAuth."""
        if self.custom_profile is not None:
            return None
        with self._oauth_lock:
            access_tok = str(self.settings.get("google_oauth_access_token") or "").strip()
            refresh_tok = str(self.settings.get("google_oauth_refresh_token") or "").strip()
            if not access_tok and not refresh_tok:
                return None

            try:
                expires_at = int(float(self.settings.get("google_oauth_expires_at") or 0))
            except Exception:
                expires_at = 0

            uid = str(self.settings.get("_user_id") or "").strip()
            if refresh_tok and (not access_tok or (expires_at > 0 and time.time() >= expires_at - 120)):
                refreshed = refresh_google_access_token(refresh_tok)
                access_tok = refreshed["access_token"]
                new_exp = str(refreshed["expires_at"])
                self.settings["google_oauth_access_token"] = access_tok
                self.settings["google_oauth_expires_at"] = new_exp
                if uid:
                    save_user_settings(
                        uid,
                        {
                            "google_oauth_access_token": access_tok,
                            "google_oauth_expires_at": new_exp,
                        },
                    )

            if not access_tok:
                return None

            proj_id = str(self.settings.get("google_user_project_id") or "").strip()
            if not proj_id:
                discovered = discover_user_google_ai_projects(access_tok)
                if discovered:
                    proj_id = discovered[0]["project_id"]
                    has_bill = "true" if discovered[0].get("billing_enabled") else "false"
                    self.settings["google_user_project_id"] = proj_id
                    if uid:
                        save_user_settings(
                            uid,
                            {
                                "google_user_project_id": proj_id,
                                "google_projects_json": json.dumps(discovered, ensure_ascii=False),
                                "google_billing_enabled": has_bill,
                            },
                        )
            if not proj_id:
                raise LLMConfigurationError(
                    "Tài khoản Google của bạn chưa có Project kích hoạt Google AI / Cloud Credit. "
                    "Hãy mở https://aistudio.google.com bằng đúng tài khoản Gmail này để nhận $10/tháng Credit của gói Google AI Pro (hoặc tạo 1 Project), sau đó bấm 'Đồng bộ lại từ Google'."
                )
            return access_tok, proj_id

    def _get_gemini_key(self) -> str:
        if self.custom_profile is not None:
            key = str(self.custom_profile.get("api_key") or "").strip()
        else:
            allow_env = bool(self.settings.get("_allow_env_fallback", False))
            key = (self.settings.get("gemini_api_key") or "").strip()
            if not key and allow_env:
                key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
        if not key:
            raise LLMConfigurationError(
                "Tài khoản của bạn chưa đăng nhập kết nối Google AI hoặc chưa nhập khóa Gemini. Vui lòng bấm 'Đăng nhập bằng Google' để dùng gói Google AI của bạn."
            )
        return key

    def _get_gemini_client(self, force_vertex: bool = False, timeout_ms: int = 210000) -> genai.Client:
        # Tắt vòng lặp retry ngầm 5 lần (max_retries=4) bên trong google-genai SDK để kiểm soát chính xác thời gian phản hồi
        read_sec = max(12.0, timeout_ms / 1000.0)
        has_manual_key = (
            bool(str(self.custom_profile.get("api_key") or "").strip())
            if self.custom_profile is not None
            else bool((self.settings.get("gemini_api_key") or "").strip())
        )
        if not has_manual_key:
            oauth_sess = self._resolve_google_oauth_session()
            if oauth_sess is not None:
                access_tok, proj_id = oauth_sess
                if force_vertex:
                    creds = GoogleOAuthCredentials(token=access_tok, quota_project_id=proj_id)
                    return genai.Client(
                        vertexai=True,
                        project=proj_id,
                        location="global",
                        credentials=creds,
                        http_options={"timeout": timeout_ms, "retry_options": {"attempts": 1}},
                    )
                ensure_gemini_service_enabled(access_tok, proj_id)
                hc = httpx.Client(
                    auth=_GoogleUserOAuth(access_tok, proj_id),
                    timeout=httpx.Timeout(connect=10.0, read=read_sec, write=20.0, pool=10.0),
                )
                return genai.Client(
                    api_key="GOOGLE_OAUTH_SESSION",
                    http_options={"httpx_client": hc, "timeout": timeout_ms, "retry_options": {"attempts": 1}},
                )
        return genai.Client(
            api_key=self._get_gemini_key(),
            http_options={"timeout": timeout_ms, "retry_options": {"attempts": 1}},
        )

    def _get_claude_key_and_url(self) -> tuple[str, str]:
        if self.custom_profile is not None:
            api_key = str(self.custom_profile.get("api_key") or "").strip()
            base = str(self.custom_profile.get("base_url") or "https://api.anthropic.com").strip().rstrip("/")
        else:
            allow_env = bool(self.settings.get("_allow_env_fallback", False))
            api_key = (self.settings.get("claude_api_key") or "").strip()
            if not api_key and allow_env:
                api_key = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
            base = "https://api.anthropic.com"
        if not api_key:
            raise LLMConfigurationError(
                "Chưa nhập khóa API Anthropic Claude. Vui lòng mở 'Cấu hình Gói AI của bạn' để nhập khóa riêng."
            )
        msg_url = base if base.endswith("/messages") else (f"{base}/messages" if base.endswith("/v1") else f"{base}/v1/messages")
        return api_key, msg_url

    def _get_openai_compat_creds(self) -> tuple[str, str, dict[str, str]]:
        if self.custom_profile is not None:
            api_key = str(self.custom_profile.get("api_key") or "custom-key").strip()
            base_url = str(self.custom_profile.get("base_url") or "https://api.openai.com/v1").strip()
            if not str(self.custom_profile.get("api_key") or "").strip() and "localhost" not in base_url and "127.0.0.1" not in base_url:
                raise LLMConfigurationError(
                    f"Hồ sơ AI '{self.custom_profile.get('name', 'Tùy chỉnh')}' chưa nhập API Key."
                )
            return api_key, base_url, {}

        if self.provider == "ollama":
            base_url = (self.settings.get("ollama_base_url") or "http://localhost:11434/v1").strip()
            return "ollama", base_url, {}

        key_field, default_base, label = OPENAI_COMPAT_PROVIDERS[self.provider]
        allow_env = bool(self.settings.get("_allow_env_fallback", False))
        api_key = (self.settings.get(key_field) or "").strip()
        if not api_key and allow_env and self.provider == "openai":
            api_key = (os.environ.get("OPENAI_API_KEY") or "").strip()
        if not api_key:
            raise LLMConfigurationError(
                f"Tài khoản của bạn chưa gắn khóa API {label}. Vui lòng mở 'Cấu hình Gói AI của bạn' để thêm khóa riêng."
            )
        base_url = (
            (self.settings.get("openai_base_url") or default_base).strip()
            if self.provider == "openai"
            else default_base
        )
        headers: dict[str, str] = {}
        if self.provider == "openrouter":
            headers = {"HTTP-Referer": "https://lamluanvan.vercel.app", "X-Title": "ScholarStudio AI"}
        return api_key, base_url, headers

    def _get_openai_compat_client(self) -> OpenAI:
        api_key, base_url, default_headers = self._get_openai_compat_creds()
        return OpenAI(
            api_key=api_key,
            base_url=base_url,
            default_headers=default_headers or None,
            timeout=httpx.Timeout(connect=15.0, read=210.0, write=30.0, pool=15.0),
            max_retries=0,
        )

    def _gemini_fallback_chain(self, primary_model: str, tier: str = "fast") -> list[str]:
        if not self.allow_fallback and self.is_pro_unlimited:
            return [primary_model]
        candidates = [primary_model, "gemini-4-argon", "gemini-4-hydrogen", "gemini-3.5-flash-lite"]
        chain: list[str] = []
        for m in candidates:
            if m and m not in chain:
                chain.append(m)
        return chain

    def _groq_fallback_chain(self, primary_model: str, tier: str = "fast") -> list[str]:
        if not self.allow_fallback and self.is_pro_unlimited:
            return [primary_model]
        if tier == "deep":
            candidates = [primary_model, "qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
        else:
            candidates = [primary_model, "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"]
        chain: list[str] = []
        for m in candidates:
            if m and m not in chain:
                chain.append(m)
        return chain

    @staticmethod
    def _parse_retry_after_seconds(exc: Exception) -> float | None:
        msg = str(exc)
        m_ms = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*ms", msg, flags=re.IGNORECASE)
        if m_ms:
            return max(0.5, float(m_ms.group(1)) / 1000.0 + 0.35)
        m_s = re.search(r"try again in\s+(\d+(?:\.\d+)?)\s*s", msg, flags=re.IGNORECASE)
        if m_s:
            return min(12.0, float(m_s.group(1)) + 0.5)
        if "429" in msg or "rate limit" in msg.lower():
            return 2.0
        return None

    @staticmethod
    def _is_transient_overload(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            token in msg
            for token in (
                "502",
                "503",
                "429",
                "no longer available",
                "unavailable",
                "high demand",
                "overloaded",
                "resource_exhausted",
            )
        )

    def _build_gemini_gen_config(
        self,
        candidate_model: str,
        tier: str,
        temperature: float,
        structured_json_cap: int = 0,
    ) -> dict[str, Any]:
        """Builds Interactions API generation_config strictly following official Gemini 4 & 3.5 parameter rules."""
        cfg: dict[str, Any] = {}
        is_gem4 = candidate_model.startswith("gemini-4")
        is_gem3_modern = candidate_model.startswith(("gemini-3.5", "gemini-3.6", "gemini-3.8", "gemini-3.1-flash-lite"))

        if is_gem4:
            # Trên Gemini 4: input + thinking + output dùng chung cửa sổ token, tài liệu chính thức yêu cầu max_output_tokens >= 32768
            # và thinking_level hợp lệ là ('low', 'medium', 'high') [+ 'xhigh' cho hydrogen/neon]; TUYỆT ĐỐI không gửi 'minimal' hay 'temperature'.
            if structured_json_cap > 0:
                cfg["max_output_tokens"] = max(structured_json_cap, 32768)
            elif self.max_output_tokens > 0:
                cfg["max_output_tokens"] = max(self.max_output_tokens, 32768)

            if structured_json_cap > 0 or tier == "fast":
                cfg["thinking_level"] = "low"
            else:
                supports_xhigh = candidate_model.startswith(("gemini-4-hydrogen", "gemini-4-neon"))
                tl = self.thinking_level
                if tl == "minimal":
                    tl = "low"
                elif tl == "xhigh" and not supports_xhigh:
                    tl = "high"
                cfg["thinking_level"] = tl
        elif is_gem3_modern:
            if structured_json_cap > 0:
                cfg["max_output_tokens"] = max(structured_json_cap, 8192)
            elif self.max_output_tokens > 0:
                cfg["max_output_tokens"] = self.max_output_tokens

            supports_minimal = not candidate_model.startswith("gemini-3.8")
            if structured_json_cap > 0 or tier == "fast":
                cfg["thinking_level"] = "minimal" if supports_minimal else "low"
            else:
                tl = self.thinking_level if self.thinking_level != "xhigh" else "high"
                if tl == "minimal" and not supports_minimal:
                    tl = "low"
                cfg["thinking_level"] = tl
        else:
            if structured_json_cap > 0:
                cfg["max_output_tokens"] = structured_json_cap
            elif self.max_output_tokens > 0:
                cfg["max_output_tokens"] = self.max_output_tokens
            cfg["temperature"] = temperature
        return cfg

    def _openai_compat_chat_with_retry(
        self,
        client: OpenAI,
        primary_model: str,
        tier: str,
        messages: list[dict[str, str]],
        temperature: float,
        want_json: bool = False,
        max_wait_seconds: float | None = None,
    ) -> str:
        models_to_try = (
            self._groq_fallback_chain(primary_model, tier=tier)
            if (self.raw_provider == "groq")
            else [primary_model]
        )
        last_exc: Exception | None = None
        budget = max_wait_seconds if max_wait_seconds is not None else (55.0 if want_json else 240.0)
        deadline = time.monotonic() + budget

        for mdl in models_to_try:
            for attempt in range(1 if (max_wait_seconds is not None and max_wait_seconds <= 32.0) else 2):
                remaining = deadline - time.monotonic()
                if remaining <= 4.0:
                    break
                use_stream = not want_json
                kwargs_oai: dict[str, Any] = {
                    "model": mdl,
                    "messages": messages,
                    "timeout": min(budget - 1.0 if want_json else 210.0, remaining),
                }
                if use_stream:
                    kwargs_oai["stream"] = True
                if want_json:
                    kwargs_oai["max_tokens"] = 4096
                elif self.max_output_tokens > 0:
                    kwargs_oai["max_tokens"] = self.max_output_tokens
                kwargs_oai["temperature"] = temperature
                if want_json and self.provider in ("openai", "deepseek", "groq", "ollama"):
                    kwargs_oai["response_format"] = {"type": "json_object"}
                try:
                    if use_stream:
                        stream_resp = client.chat.completions.create(**kwargs_oai)
                        pieces: list[str] = []
                        for chunk in stream_resp:
                            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                                pieces.append(chunk.choices[0].delta.content)
                        return "".join(pieces).strip()
                    resp = client.chat.completions.create(**kwargs_oai)
                    return (resp.choices[0].message.content or "").strip()
                except Exception as exc:
                    last_exc = exc
                    msg_l = str(exc).lower()
                    if ("max_tokens" in msg_l or "response_format" in msg_l or "temperature" in msg_l or "stream" in msg_l or "400" in msg_l):
                        kwargs_oai.pop("stream", None)
                        if "max_tokens" in msg_l:
                            kwargs_oai.pop("max_tokens", None)
                        if "temperature" in msg_l:
                            kwargs_oai.pop("temperature", None)
                        if "json" in msg_l or "response_format" in msg_l:
                            kwargs_oai.pop("response_format", None)
                        try:
                            resp = client.chat.completions.create(**kwargs_oai)
                            return (resp.choices[0].message.content or "").strip()
                        except Exception as exc2:
                            last_exc = exc2
                            exc = exc2
                    wait_s = self._parse_retry_after_seconds(exc)
                    if wait_s is not None:
                        if wait_s <= 8.0 and attempt == 0 and (deadline - time.monotonic()) > wait_s + 15.0:
                            time.sleep(wait_s)
                            continue
                        break
                    raise
        raise last_exc or TimeoutError("Hết thời gian chờ phản hồi từ API AI.")

    def _call_claude_messages(
        self,
        model: str,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.3,
        use_stream: bool = True,
        read_timeout: float = 210.0,
    ) -> str:
        api_key, msg_url = self._get_claude_key_and_url()
        claude_max = self.max_output_tokens if self.max_output_tokens > 0 else (4096 if not use_stream else 32000)
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": min(max(claude_max, 2048), 32000),
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system_instruction:
            body["system"] = system_instruction

        hdrs = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        t_cfg = httpx.Timeout(connect=12.0, read=read_timeout, write=25.0, pool=12.0)

        with httpx.Client(timeout=t_cfg) as client:
            if use_stream:
                stream_body = {**body, "stream": True}
                with client.stream("POST", msg_url, headers=hdrs, json=stream_body) as sresp:
                    if sresp.status_code == 400:
                        err_txt = sresp.read().decode("utf-8", errors="ignore")
                        if "max_tokens" in err_txt.lower() and body["max_tokens"] > 8192:
                            body["max_tokens"] = 8192
                        # Rơi xuống nhánh gọi thường bên dưới với max_tokens đã hạ
                    elif sresp.status_code >= 400:
                        err_txt = sresp.read().decode("utf-8", errors="ignore")
                        raise RuntimeError(f"Claude API ({sresp.status_code}): {err_txt[:260]}")
                    else:
                        chunks: list[str] = []
                        for line in sresp.iter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str or data_str == "[DONE]":
                                continue
                            try:
                                ev = json.loads(data_str)
                                if ev.get("type") == "content_block_delta":
                                    txt = (ev.get("delta") or {}).get("text") or ""
                                    if txt:
                                        chunks.append(txt)
                            except Exception:
                                pass
                        return "".join(chunks).strip()

            resp = client.post(msg_url, headers=hdrs, json=body)
            if resp.status_code == 400 and "max_tokens" in resp.text.lower() and body["max_tokens"] > 8192:
                body["max_tokens"] = 8192
                resp = client.post(msg_url, headers=hdrs, json=body)
            if resp.status_code >= 400:
                try:
                    err_detail = resp.json().get("error", {}).get("message") or resp.text
                except Exception:
                    err_detail = resp.text
                raise RuntimeError(f"Claude API ({resp.status_code}): {err_detail}")
            data = resp.json()
            parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
            return "\n".join(parts).strip()

    @staticmethod
    def _consume_gemini_stream_or_unary(client: genai.Client, kwargs: dict[str, Any]) -> str:
        """Streams Gemini Interactions events to prevent idle socket timeouts, falling back cleanly if needed."""
        chunks: list[str] = []
        stream_iter = client.interactions.create(**kwargs, stream=True)
        for event in stream_iter:
            ev_type = getattr(event, "event_type", "")
            if ev_type == "step.delta":
                delta = getattr(event, "delta", None)
                if getattr(delta, "type", "") == "text":
                    txt = getattr(delta, "text", "")
                    if txt:
                        chunks.append(txt)
            elif ev_type == "interaction.completed":
                inter = getattr(event, "interaction", None)
                if not chunks and inter and getattr(inter, "output_text", ""):
                    chunks.append(inter.output_text)
        return "".join(chunks).strip()

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.3,
    ) -> str:
        model = self._resolve_model(tier=tier)

        if self.provider == "gemini":
            client = self._get_gemini_client()
            last_exc: Exception | None = None
            deadline = time.monotonic() + 240.0

            models_chain = self._gemini_fallback_chain(model, tier=tier)
            for candidate_model in models_chain:
                gen_cfg = self._build_gemini_gen_config(candidate_model, tier=tier, temperature=temperature)
                for attempt in range(2 if len(models_chain) == 1 else 1):
                    remaining = deadline - time.monotonic()
                    if remaining <= 8.0:
                        break
                    kwargs: dict[str, Any] = {
                        "model": candidate_model,
                        "input": prompt,
                        "store": False,
                        "generation_config": gen_cfg,
                        "timeout": min(210.0, remaining),
                    }
                    if system_instruction:
                        kwargs["system_instruction"] = system_instruction
                    try:
                        return self._consume_gemini_stream_or_unary(client, kwargs)
                    except Exception as exc:
                        last_exc = exc
                        err_s = str(exc)
                        if "thinking_level" in err_s.lower() and "thinking_level" in gen_cfg:
                            if gen_cfg.get("thinking_level") != "low":
                                gen_cfg["thinking_level"] = "low"
                            else:
                                gen_cfg.pop("thinking_level", None)
                            try:
                                return self._consume_gemini_stream_or_unary(client, kwargs)
                            except Exception as exc_tl:
                                last_exc = exc_tl
                                exc = exc_tl
                                err_s = str(exc)
                        if ("SERVICE_DISABLED" in err_s or "generativelanguage.googleapis.com" in err_s) and not (self.settings.get("gemini_api_key") or "").strip():
                            try:
                                v_client = self._get_gemini_client(force_vertex=True)
                                return self._consume_gemini_stream_or_unary(v_client, kwargs)
                            except Exception as v_exc:
                                last_exc = v_exc
                        if self._is_transient_overload(exc):
                            time.sleep(1.2)
                            continue
                        raise
            raise last_exc or TimeoutError("Hết thời gian chờ phản hồi từ Gemini API.")

        if self.provider == "claude":
            return self._call_claude_messages(
                model=model,
                prompt=prompt,
                system_instruction=system_instruction,
                temperature=temperature,
            )

        if self.provider in OPENAI_COMPAT_PROVIDERS or self.provider == "openai":
            client = self._get_openai_compat_client()
            messages: list[dict[str, str]] = []
            if system_instruction:
                messages.append({"role": "system", "content": system_instruction})
            messages.append({"role": "user", "content": prompt})
            raw_out = self._openai_compat_chat_with_retry(
                client=client,
                primary_model=model,
                tier=tier,
                messages=messages,
                temperature=temperature,
                want_json=False,
            )
            return re.sub(r"<think>[\s\S]*?</think>", "", raw_out, flags=re.IGNORECASE).strip()

        raise LLMConfigurationError(f"Nguồn AI không hợp lệ: {self.provider}")

    def generate_structured(
        self,
        prompt: str,
        schema_model: Type[T],
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.2,
        max_wait_seconds: float = 65.0,
    ) -> T:
        model = self._resolve_model(tier=tier)
        json_schema = schema_model.model_json_schema()

        if self.provider == "gemini":
            per_call_timeout = min(max_wait_seconds - 2.0, 42.0) if max_wait_seconds > 10.0 else max_wait_seconds
            client = self._get_gemini_client(timeout_ms=int(max(12.0, per_call_timeout) * 1000))
            last_exc: Exception | None = None
            deadline = time.monotonic() + max_wait_seconds

            models_chain = self._gemini_fallback_chain(model, tier=tier)
            max_attempts = 1 if max_wait_seconds <= 32.0 else (2 if len(models_chain) == 1 else 1)

            for candidate_model in models_chain:
                gen_cfg = self._build_gemini_gen_config(
                    candidate_model,
                    tier=tier,
                    temperature=temperature,
                    structured_json_cap=32768 if candidate_model.startswith("gemini-4") else 8192,
                )
                for attempt in range(max_attempts):
                    remaining = deadline - time.monotonic()
                    if remaining <= 4.0:
                        break
                    kwargs: dict[str, Any] = {
                        "model": candidate_model,
                        "input": prompt,
                        "store": False,
                        "generation_config": gen_cfg,
                        "timeout": min(per_call_timeout, remaining),
                        "automatic_continuation": False,
                        "response_format": {
                            "type": "text",
                            "mime_type": "application/json",
                            "schema": json_schema,
                        },
                    }
                    if system_instruction:
                        kwargs["system_instruction"] = system_instruction
                    try:
                        interaction = client.interactions.create(**kwargs)
                        raw_txt = interaction.output_text or ""
                        if not raw_txt and getattr(interaction, "steps", None):
                            text_parts = []
                            for st in interaction.steps:
                                if getattr(st, "type", "") == "model_output":
                                    for blk in (getattr(st, "content", None) or []):
                                        if getattr(blk, "text", ""):
                                            text_parts.append(blk.text)
                            raw_txt = "".join(text_parts)
                        raw_json = _strip_json_fences(raw_txt or "{}")
                        try:
                            return schema_model.model_validate_json(raw_json)
                        except Exception:
                            return schema_model.model_validate_json(_repair_truncated_json(raw_txt or "{}"))
                    except Exception as exc:
                        last_exc = exc
                        err_s = str(exc)
                        if "thinking_level" in err_s.lower() and "thinking_level" in gen_cfg:
                            if gen_cfg.get("thinking_level") != "low":
                                gen_cfg["thinking_level"] = "low"
                            else:
                                gen_cfg.pop("thinking_level", None)
                            try:
                                interaction = client.interactions.create(**kwargs)
                                raw_json = _strip_json_fences(interaction.output_text or "{}")
                                return schema_model.model_validate_json(raw_json)
                            except Exception as exc_tl:
                                last_exc = exc_tl
                                exc = exc_tl
                                err_s = str(exc)
                        if ("SERVICE_DISABLED" in err_s or "generativelanguage.googleapis.com" in err_s) and not (self.settings.get("gemini_api_key") or "").strip():
                            try:
                                v_client = self._get_gemini_client(
                                    force_vertex=True,
                                    timeout_ms=int(max(12.0, per_call_timeout) * 1000),
                                )
                                interaction = v_client.interactions.create(**kwargs)
                                raw_json = _strip_json_fences(interaction.output_text or "{}")
                                return schema_model.model_validate_json(raw_json)
                            except Exception as v_exc:
                                last_exc = v_exc
                        if self._is_transient_overload(exc) and (deadline - time.monotonic()) > 10.0:
                            time.sleep(1.0)
                            continue
                        raise
            raise last_exc or TimeoutError("Hết thời gian chờ bóc tách dữ liệu từ Gemini API.")

        schema_prompt = (
            f"{prompt}\n\n"
            "BẮT BUỘC trả về duy nhất một chuỗi JSON hợp lệ khớp chính xác với JSON Schema sau "
            "(không thêm markdown ``` hay giải thích ngoài JSON):\n"
            f"{json.dumps(json_schema, ensure_ascii=False)}"
        )

        if self.provider == "claude":
            raw = self._call_claude_messages(
                model=model,
                prompt=schema_prompt,
                system_instruction=system_instruction,
                temperature=temperature,
                use_stream=False,
                read_timeout=min(max_wait_seconds, 65.0),
            )
            for candidate_json in (_strip_json_fences(raw), _repair_truncated_json(raw)):
                try:
                    return schema_model.model_validate_json(candidate_json)
                except Exception:
                    pass
            return schema_model.model_validate_json(_repair_truncated_json(raw))

        if self.provider in OPENAI_COMPAT_PROVIDERS or self.provider == "openai":
            client = self._get_openai_compat_client()
            last_err: Exception | None = None
            attempts_cnt = 1 if max_wait_seconds <= 32.0 else 2
            for attempt in range(attempts_cnt):
                extra_hint = (
                    "\nLƯU Ý: Hãy viết nội dung các trường `notes` thật ngắn gọn (dưới 15 từ mỗi mục) để JSON hoàn chỉnh."
                    if attempt == 1
                    else ""
                )
                messages: list[dict[str, str]] = []
                if system_instruction:
                    messages.append({"role": "system", "content": system_instruction})
                messages.append({"role": "user", "content": schema_prompt + extra_hint})
                raw_text = self._openai_compat_chat_with_retry(
                    client=client,
                    primary_model=model,
                    tier=tier,
                    messages=messages,
                    temperature=temperature,
                    want_json=True,
                    max_wait_seconds=max_wait_seconds,
                )
                for candidate_json in (_strip_json_fences(raw_text), _repair_truncated_json(raw_text)):
                    try:
                        return schema_model.model_validate_json(candidate_json)
                    except Exception as val_err:
                        last_err = val_err
            raise last_err  # type: ignore[misc]

        raise LLMConfigurationError(f"Nguồn AI không hợp lệ: {self.provider}")

    def discover_models(self) -> list[str]:
        """Queries the user's own API endpoint directly to list all text/chat models unlocked by their account."""
        excluded_tokens = (
            "embed",
            "tts",
            "whisper",
            "orpheus",
            "moderation",
            "guard",
            "safeguard",
            "dall-e",
            "imagen",
            "audio",
            "transcribe",
            "veo",
            "lyria",
            "banana",
            "robotics",
            "gemini-1.",
            "gemini-2.",
            "gemini-3.0",
            "gemini-3.1",
            "gpt-3.5",
            "gpt-4-",
            "gpt-4o",
            "gpt-5",
            "claude-2",
            "claude-3",
            "deepseek-chat",
            "deepseek-reasoner",
            "llama-3.1",
            "llama-3.3",
        )

        if self.provider == "gemini":
            has_manual_key = (
                bool(str(self.custom_profile.get("api_key") or "").strip())
                if self.custom_profile is not None
                else bool((self.settings.get("gemini_api_key") or "").strip())
            )
            hdrs_gem: dict[str, str] = {}
            if not has_manual_key:
                oauth_sess = self._resolve_google_oauth_session()
                if oauth_sess is not None:
                    access_tok, proj_id = oauth_sess
                    hdrs_gem = {"Authorization": f"Bearer {access_tok}"}
                    if proj_id:
                        hdrs_gem["x-goog-user-project"] = proj_id
            if not hdrs_gem:
                hdrs_gem = {"x-goog-api-key": self._get_gemini_key()}

            with httpx.Client(timeout=12.0) as client:
                r = client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers=hdrs_gem,
                )
                if r.status_code >= 400:
                    raise RuntimeError(f"Không thể quét danh sách model Gemini (HTTP {r.status_code}): {r.text[:160]}")
                models: list[str] = []
                for item in r.json().get("models", []):
                    mid = str(item.get("name", "")).replace("models/", "").strip()
                    if not mid or any(tok in mid.lower() for tok in excluded_tokens):
                        continue
                    models.append(mid)
                return sorted(set(models), reverse=True)

        if self.provider == "claude":
            api_key, msg_url = self._get_claude_key_and_url()
            models_url = msg_url.rsplit("/messages", 1)[0] + "/models"
            with httpx.Client(timeout=12.0) as client:
                r = client.get(
                    models_url,
                    headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                )
                if r.status_code >= 400:
                    raise RuntimeError(f"Không thể quét danh sách model Claude (HTTP {r.status_code}): {r.text[:160]}")
                models = [str(m.get("id", "")).strip() for m in r.json().get("data", []) if m.get("id")]
                return [m for m in models if not any(tok in m.lower() for tok in excluded_tokens)]

        api_key, base_url, extra_headers = self._get_openai_compat_creds()
        models_url = base_url.rstrip("/") + "/models"
        hdrs = {"Authorization": f"Bearer {api_key}", **extra_headers}
        with httpx.Client(timeout=12.0) as client:
            r = client.get(models_url, headers=hdrs)
            if r.status_code >= 400:
                raise RuntimeError(f"Không thể quét danh sách model từ {models_url} (HTTP {r.status_code}): {r.text[:160]}")
            payload = r.json()
            items = payload.get("data") if isinstance(payload, dict) else None
            if items is None and isinstance(payload, dict):
                items = payload.get("models", [])
            models = []
            for it in items or []:
                mid = str(it.get("id") or it.get("name") or "").strip()
                if not mid or any(tok in mid.lower() for tok in excluded_tokens):
                    continue
                if self.is_pro_unlimited and mid.lower().endswith(":free"):
                    continue
                models.append(mid)
            return sorted(set(models))

    def inspect_paid_tier(self) -> dict[str, Any]:
        """Checks the user's connected AI account billing/credit tier where supported by the provider."""
        if self.provider == "openrouter" and self.custom_profile is None:
            api_key, _, _ = self._get_openai_compat_creds()
            with httpx.Client(timeout=10.0) as client:
                r = client.get(
                    "https://openrouter.ai/api/v1/key",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if r.status_code == 200:
                    data = r.json().get("data") or {}
                    is_free = bool(data.get("is_free_tier", False))
                    limit_rem = data.get("limit_remaining")
                    usage = data.get("usage")
                    label = str(data.get("label") or "").strip()
                    if is_free:
                        summary = "⚠️ Tài khoản chưa nạp Credit (Free Tier — bị giới hạn request). Hãy nạp Credit tại openrouter.ai/credits để mở khóa không giới hạn token."
                    else:
                        bal_txt = f"Còn lại: ${limit_rem:.2f}" if isinstance(limit_rem, (int, float)) else "Không giới hạn trần khóa (Paid Credits)"
                        used_txt = f" • Đã dùng: ${usage:.2f}" if isinstance(usage, (int, float)) else ""
                        summary = f"✓ Tài khoản Đã Thanh Toán (Paid Tier — {bal_txt}{used_txt})"
                    return {
                        "tier": "free_warning" if is_free else "paid",
                        "is_paid": not is_free,
                        "label": label,
                        "usage_usd": usage,
                        "limit_remaining_usd": limit_rem,
                        "summary": summary,
                    }

        if self.provider == "deepseek" and self.custom_profile is None:
            api_key, _, _ = self._get_openai_compat_creds()
            with httpx.Client(timeout=10.0) as client:
                r = client.get(
                    "https://api.deepseek.com/user/balance",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if r.status_code == 200:
                    bdata = r.json()
                    avail = bool(bdata.get("is_available", False))
                    infos = bdata.get("balance_infos") or []
                    bal_str = ", ".join(f"{i.get('total_balance')} {i.get('currency')}" for i in infos if isinstance(i, dict))
                    return {
                        "tier": "paid" if avail else "free_warning",
                        "is_paid": avail,
                        "label": bal_str,
                        "summary": f"✓ Ví DeepSeek Paid ({bal_str})" if avail else "⚠️ Số dư ví DeepSeek đã hết — vui lòng nạp thêm để chạy không giới hạn.",
                    }

        if self.provider == "gemini" and self.custom_profile is None and not (self.settings.get("gemini_api_key") or "").strip():
            g_email = str(self.settings.get("google_oauth_email") or "").strip()
            g_proj = str(self.settings.get("google_user_project_id") or "").strip()
            g_bill = str(self.settings.get("google_billing_enabled") or "false").lower() == "true"
            return {
                "tier": "paid" if g_bill else "free_warning",
                "is_paid": g_bill,
                "label": f"{g_email} ({g_proj})",
                "summary": (
                    f"✓ Đang chạy trực tiếp trên Gói Google AI Trả phí của {g_email} (Project: {g_proj} — Paid Billing kích hoạt)"
                    if g_bill
                    else f"⚠️ Project '{g_proj}' của {g_email} chưa bật Paid Billing / $10 Google AI Pro Credit — hãy bật trên Google AI Studio để không bị giới hạn."
                ),
            }

        return {
            "tier": "paid",
            "is_paid": True,
            "label": "",
            "summary": "✓ Khóa cá nhân hoạt động trực tiếp trên hạn mức gói AI của bạn (Không áp trần token).",
        }

    def test_connection(self) -> dict[str, Any]:
        model = self._resolve_model("fast")
        reply = self.generate_text(
            prompt="Trả lời đúng 2 từ: SẴN SÀNG",
            system_instruction="Bạn là trợ lý kiểm tra kết nối.",
            tier="fast",
            temperature=0.0,
        )
        tier_info = self.inspect_paid_tier()
        display_provider = (
            f"custom ({self.custom_profile.get('name', self.provider)})"
            if self.custom_profile is not None
            else self.provider
        )
        return {
            "ok": True,
            "provider": display_provider,
            "model": model,
            "reply": reply[:80],
            "tier_info": tier_info,
        }
