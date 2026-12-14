"""FastAPI application for ScholarStudio AI PRO with JWT Auth, RBAC (Admin/User), Per-User API Keys & PostgreSQL/SQLite."""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, List, Optional

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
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
    save_user_settings,
    sync_sections_from_outline,
    touch_user_login,
    update_project,
    update_section_by_key,
    update_source,
    update_user_admin,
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
    allow_model_fallback: str = "false"
    connected_oauth_label: str | None = None
    account_tier_status: str | None = None
    gemini_api_key: str | None = None
    gemini_fast_model: str = "gemini-4-hydrogen"
    gemini_deep_model: str = "gemini-4-carbon"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_fast_model: str = "gpt-6.2-sol"
    openai_deep_model: str = "gpt-6.2-astra"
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
    openrouter_deep_model: str = "anthropic/claude-sonnet-5-5"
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
    if override:
        for k, v in override.items():
            if v is not None and v != "":
                merged[k] = v
    # Bắt buộc 100% mọi tài khoản sử dụng gói AI cá nhân đã kết nối của riêng họ (tắt hoàn toàn fallback key chung của hệ thống)
    merged["_allow_env_fallback"] = False
    return merged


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


# ==================== PER-USER AI SETTINGS & OAUTH ROUTES ====================
@app.get("/api/settings")
def api_get_settings(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    s = get_user_settings(user["id"])
    return {
        **s,
        "is_serverless": IS_SERVERLESS,
        "has_env_gemini_key": False,
        "has_env_openai_key": False,
        "has_personal_key": has_personal_ai_connection(s),
        "connected_providers": list_connected_providers(s),
    }


@app.post("/api/settings")
def api_save_settings(payload: SettingsPayload, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    saved = save_user_settings(user["id"], updates)
    return {
        "ok": True,
        "settings": saved,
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
            detail="Gói AI này chưa được kết nối trong tài khoản của bạn. Vui lòng gắn khóa hoặc đăng nhập OAuth trước.",
        )
    updates: dict[str, Any] = {"provider": candidate["provider"]}
    if payload.active_custom_id is not None:
        updates["active_custom_id"] = candidate["active_custom_id"]
    saved = save_user_settings(user["id"], updates)
    return {
        "ok": True,
        "settings": saved,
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
