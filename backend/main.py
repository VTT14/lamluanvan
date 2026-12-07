"""FastAPI application serving the AI Report & Thesis Company (Local + Vercel Serverless ready)."""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, List

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.agents.orchestrator import (
    execute_next_step,
    is_project_running,
    prepare_confirmed_outline,
    prepare_retry,
    prepare_sample_choice,
)
from backend.agents.pm_agent import refine_outline_with_feedback
from backend.agents.qa_formatter import compile_citations_and_export
from backend.database import (
    IS_SERVERLESS,
    UPLOADS_DIR,
    add_log,
    add_source,
    create_project,
    delete_project,
    delete_source,
    export_project_snapshot,
    get_db_info,
    get_logs,
    get_project,
    get_settings,
    get_source,
    get_workspace_stats,
    init_db,
    list_evidence_cards,
    list_projects,
    list_sections,
    list_sources,
    restore_project_snapshot,
    save_settings,
    sync_sections_from_outline,
    update_project,
    update_section_by_key,
    update_source,
)
from backend.llm_gateway import LLMGateway
from backend.parsers.doc_parser import parse_uploaded_file

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

# Ensure SQLite tables exist even if ASGI startup lifecycle is skipped in serverless environments
init_db()

app = FastAPI(
    title="ScholarStudio — Công ty AI Viết Báo Cáo & Luận Văn",
    version="1.1.0",
    redirect_slashes=False,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SettingsPayload(BaseModel):
    provider: str = "gemini"
    gemini_api_key: str | None = None
    gemini_fast_model: str = "gemini-3.5-flash-lite"
    gemini_deep_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_fast_model: str = "gpt-4o-mini"
    openai_deep_model: str = "gpt-4o"
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "qwen2.5:14b"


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


class SourceUpdatePayload(BaseModel):
    title: str | None = None
    authors: list[str] | None = None
    year: str | None = None
    venue: str | None = None
    include_in_references: bool | None = None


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


def _merge_runtime_settings(override: dict[str, Any] | None) -> dict[str, Any]:
    merged = get_settings()
    if override:
        for k, v in override.items():
            if v is not None and v != "":
                merged[k] = v
    return merged


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    s = get_settings()
    return {
        **s,
        "is_serverless": IS_SERVERLESS,
        "has_env_gemini_key": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
        "has_env_openai_key": bool(os.environ.get("OPENAI_API_KEY")),
    }


@app.post("/api/settings")
def api_save_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    saved = save_settings(updates)
    return {"ok": True, "settings": saved}


@app.post("/api/settings/test")
def api_test_settings(payload: SettingsPayload) -> dict[str, Any]:
    merged = _merge_runtime_settings(payload.model_dump(exclude_none=True))
    try:
        gw = LLMGateway(settings_override=merged)
        return gw.test_connection()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    return {
        "ok": True,
        "db": get_db_info(),
        "is_serverless": IS_SERVERLESS,
        "stats": get_workspace_stats(),
    }


@app.get("/api/projects")
def api_list_projects() -> dict[str, Any]:
    return {
        "projects": list_projects(),
        "is_serverless": IS_SERVERLESS,
        "db": get_db_info(),
        "stats": get_workspace_stats(),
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
    explicit_sample_names: str = Form("[]"),
    defer_start: bool = Form(False),
    files: List[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    if not title.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên chủ đề / đề tài báo cáo.")

    project_id = uuid.uuid4().hex[:12]
    create_project(
        {
            "id": project_id,
            "title": title.strip(),
            "doc_type": doc_type,
            "description": description.strip(),
            "author_name": author_name.strip(),
            "institution": institution.strip(),
            "citation_style": citation_style,
            "target_length": target_length,
            "auto_search": auto_search,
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
        execute_next_step(project_id)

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
) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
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
def api_restore_project(snapshot: dict[str, Any] = Body(...)) -> dict[str, Any]:
    restored = restore_project_snapshot(snapshot)
    if not restored:
        raise HTTPException(status_code=400, detail="Dữ liệu khôi phục không hợp lệ.")
    return _build_bundle(restored["id"])


@app.get("/api/projects/{project_id}")
def api_get_project_bundle(project_id: str) -> dict[str, Any]:
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/run-step")
def api_run_next_step(project_id: str, payload: StepPayload | None = None) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    merged_settings = _merge_runtime_settings(payload.settings_override if payload else None)
    step_info = execute_next_step(project_id, settings_override=merged_settings)
    bundle = _build_bundle(project_id)
    return {
        **step_info,
        **bundle,
    }


@app.post("/api/projects/{project_id}/sample-choice")
def api_sample_choice(project_id: str, payload: SampleChoicePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    prepare_sample_choice(
        project_id=project_id,
        use_sample=payload.use_sample,
        include_sample_as_source=payload.include_sample_as_source,
    )
    return _build_bundle(project_id)


@app.put("/api/projects/{project_id}/outline")
def api_save_outline(project_id: str, payload: OutlineSavePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    update_project(project_id, outline=payload.outline)
    sync_sections_from_outline(project_id, payload.outline)
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/outline/refine")
def api_refine_outline(project_id: str, payload: OutlineRefinePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if not payload.feedback.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập yêu cầu chỉnh sửa sườn bài.")
    try:
        merged = _merge_runtime_settings(payload.settings_override)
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
def api_confirm_outline(project_id: str, payload: OutlineSavePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if not payload.outline:
        raise HTTPException(status_code=400, detail="Sườn bài chưa có chương/mục nào.")

    prepare_confirmed_outline(project_id=project_id, confirmed_outline=payload.outline)
    return _build_bundle(project_id)


@app.post("/api/projects/{project_id}/retry")
def api_retry_project(project_id: str) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    prepare_retry(project_id)
    return _build_bundle(project_id)


@app.put("/api/projects/{project_id}/section")
def api_update_section_text(project_id: str, payload: SectionEditPayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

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


@app.post("/api/projects/{project_id}/rebuild-exports")
def api_rebuild_exports(project_id: str, citation_style: str | None = None) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if citation_style in ("apa7", "ieee", "vn_moet"):
        update_project(project_id, citation_style=citation_style)
    compile_citations_and_export(project_id, log_activity=True)
    return _build_bundle(project_id)


@app.patch("/api/projects/{project_id}/sources/{source_id}")
def api_update_source(project_id: str, source_id: int, payload: SourceUpdatePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    src = get_source(source_id, include_pages=False)
    if not src or src["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu.")

    updates = payload.model_dump(exclude_none=True)
    if updates:
        update_source(source_id, **updates)
    return _build_bundle(project_id)


@app.delete("/api/projects/{project_id}/sources/{source_id}")
def api_delete_source(project_id: str, source_id: int) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    src = get_source(source_id, include_pages=False)
    if not src or src["project_id"] != project_id:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài liệu.")
    delete_source(source_id)
    return _build_bundle(project_id)


@app.get("/api/projects/{project_id}/download/{fmt}")
def api_download_export(project_id: str, fmt: str) -> Response:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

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
        md_bytes = "\n".join(parts).encode("utf-8")
        return Response(
            content=md_bytes,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{slug_title}.md"'},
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
        raise HTTPException(status_code=400, detail="Định dạng tải về không hợp lệ (chỉ hỗ trợ docx hoặc pdf).")

    if not path_str or not Path(path_str).exists():
        proj = compile_citations_and_export(project_id, log_activity=False)
        path_str = proj.get("docx_path" if ext == "docx" else "pdf_path") or ""

    fpath = Path(path_str)
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="Chưa có file xuất bản cho dự án này.")

    slug_title = re.sub(r'[\\/*?:"<>|]+', "", proj["title"])[:65].strip() or "Bao_Cao"
    return FileResponse(
        path=str(fpath),
        media_type=media,
        filename=f"{slug_title}.{ext}",
    )


@app.delete("/api/projects/{project_id}")
def api_delete_project(project_id: str) -> dict[str, Any]:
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
