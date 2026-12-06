"""FastAPI application serving the AI Report & Thesis Company REST + SSE API and Web Dashboard."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, List

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.agents.orchestrator import (
    answer_sample_choice_and_generate_outline,
    confirm_outline_and_run_company,
    is_project_running,
    start_phase1_intake_and_outline,
)
from backend.agents.pm_agent import refine_outline_with_feedback
from backend.agents.qa_formatter import compile_citations_and_export
from backend.database import (
    UPLOADS_DIR,
    add_log,
    add_source,
    create_project,
    delete_project,
    get_logs,
    get_project,
    get_settings,
    get_source,
    init_db,
    list_evidence_cards,
    list_projects,
    list_sections,
    list_sources,
    save_settings,
    sync_sections_from_outline,
    update_project,
    update_section_by_key,
)
from backend.llm_gateway import LLMGateway
from backend.parsers.doc_parser import parse_uploaded_file

STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="ScholarStudio — Công ty AI Viết Báo Cáo & Luận Văn",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _on_startup() -> None:
    init_db()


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


class SectionEditPayload(BaseModel):
    section_key: str
    content_md: str


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    s = get_settings()
    import os

    return {
        **s,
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
    merged = get_settings()
    for k, v in payload.model_dump(exclude_none=True).items():
        merged[k] = v
    try:
        gw = LLMGateway(settings_override=merged)
        res = gw.test_connection()
        return res
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/projects")
def api_list_projects() -> dict[str, Any]:
    return {"projects": list_projects()}


@app.post("/api/projects")
async def api_create_project(
    title: str = Form(...),
    doc_type: str = Form("thesis"),
    description: str = Form(""),
    author_name: str = Form(""),
    institution: str = Form(""),
    citation_style: str = Form("apa7"),
    target_length: str = Form("medium"),
    auto_search: bool = Form(True),
    explicit_sample_names: str = Form("[]"),
    files: List[UploadFile] = File(default=[]),
) -> dict[str, Any]:
    if not title.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên chủ đề / đề tài báo cáo.")

    project_id = uuid.uuid4().hex[:12]
    proj = create_project(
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

    proj_upload_dir = UPLOADS_DIR / project_id
    proj_upload_dir.mkdir(parents=True, exist_ok=True)

    for uf in files:
        if not uf.filename:
            continue
        safe_name = Path(uf.filename).name
        dest = proj_upload_dir / safe_name
        with dest.open("wb") as f_out:
            shutil.copyfileobj(uf.file, f_out)

        is_explicit_sample = safe_name in explicit_samples
        try:
            parsed = parse_uploaded_file(dest, explicit_is_sample=is_explicit_sample)
            add_source(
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
        except Exception as exc:
            add_log(
                project_id,
                1,
                "Bộ phận Tiếp nhận",
                f"Không thể đọc file '{safe_name}': {exc}",
                level="warn",
            )

    start_phase1_intake_and_outline(project_id)
    return {"project": get_project(project_id)}


@app.get("/api/projects/{project_id}")
def api_get_project_bundle(project_id: str) -> dict[str, Any]:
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
    }


@app.get("/api/projects/{project_id}/stream")
async def api_stream_project(project_id: str, last_log_id: int = 0) -> StreamingResponse:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    async def _event_gen():
        cursor = last_log_id
        last_sig = ""
        idle_ticks = 0
        while idle_ticks < 3600:
            current_proj = get_project(project_id)
            if not current_proj:
                break
            new_logs = get_logs(project_id, after_id=cursor)
            if new_logs:
                cursor = new_logs[-1]["id"]

            secs = list_sections(project_id)
            done_secs = sum(1 for s in secs if s["status"] in ("written", "completed"))
            sig = f"{current_proj['status']}|{current_proj['current_department']}|{done_secs}|{current_proj['updated_at']}"

            if new_logs or sig != last_sig:
                last_sig = sig
                payload = {
                    "project": current_proj,
                    "new_logs": new_logs,
                    "sections_done": done_secs,
                    "sections_total": len(secs),
                    "is_running": is_project_running(project_id),
                }
                yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
                idle_ticks = 0
            else:
                idle_ticks += 1
                if idle_ticks % 10 == 0:
                    yield ": keep-alive\n\n"

            await asyncio.sleep(1.0)

    return StreamingResponse(_event_gen(), media_type="text/event-stream")


@app.post("/api/projects/{project_id}/sample-choice")
def api_sample_choice(project_id: str, payload: SampleChoicePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    answer_sample_choice_and_generate_outline(
        project_id=project_id,
        use_sample=payload.use_sample,
        include_sample_as_source=payload.include_sample_as_source,
    )
    return {"ok": True}


@app.put("/api/projects/{project_id}/outline")
def api_save_outline(project_id: str, payload: OutlineSavePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    updated = update_project(project_id, outline=payload.outline)
    sections = sync_sections_from_outline(project_id, payload.outline)
    return {"project": updated, "sections": sections}


@app.post("/api/projects/{project_id}/outline/refine")
def api_refine_outline(project_id: str, payload: OutlineRefinePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if not payload.feedback.strip():
        raise HTTPException(status_code=400, detail="Vui lòng nhập yêu cầu chỉnh sửa sườn bài.")
    try:
        llm = LLMGateway()
        new_outline = refine_outline_with_feedback(
            project_id=project_id,
            current_outline=payload.outline,
            feedback=payload.feedback.strip(),
            llm=llm,
        )
        return {
            "project": get_project(project_id),
            "outline": new_outline,
            "sections": list_sections(project_id),
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/projects/{project_id}/confirm-outline")
def api_confirm_outline(project_id: str, payload: OutlineSavePayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if not payload.outline:
        raise HTTPException(status_code=400, detail="Sườn bài chưa có chương/mục nào.")

    confirm_outline_and_run_company(project_id=project_id, confirmed_outline=payload.outline)
    return {"ok": True}


@app.post("/api/projects/{project_id}/retry")
def api_retry_project(project_id: str) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    if not proj.get("outline"):
        start_phase1_intake_and_outline(project_id)
    else:
        confirm_outline_and_run_company(project_id=project_id, confirmed_outline=proj["outline"])
    return {"ok": True}


@app.put("/api/projects/{project_id}/section")
def api_update_section_text(project_id: str, payload: SectionEditPayload) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    update_section_by_key(project_id, payload.section_key, content_md=payload.content_md)
    updated_proj = compile_citations_and_export(project_id, log_activity=False)
    add_log(
        project_id,
        5,
        "Phòng Chế bản & Xuất bản",
        f"Đã lưu chỉnh sửa mục '{payload.section_key}' và cập nhật lại file Word & PDF.",
        level="success",
    )
    return {
        "project": updated_proj,
        "sections": list_sections(project_id),
    }


@app.post("/api/projects/{project_id}/rebuild-exports")
def api_rebuild_exports(project_id: str, citation_style: str | None = None) -> dict[str, Any]:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")
    if citation_style in ("apa7", "ieee", "vn_moet"):
        update_project(project_id, citation_style=citation_style)
    updated = compile_citations_and_export(project_id, log_activity=True)
    return {
        "project": updated,
        "sections": list_sections(project_id),
    }


@app.get("/api/projects/{project_id}/download/{fmt}")
def api_download_export(project_id: str, fmt: str) -> FileResponse:
    proj = get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Không tìm thấy dự án.")

    fmt_clean = fmt.lower().strip()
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
        # Thử tạo lại nếu bản thảo đã có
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
def serve_index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h3>Đang khởi tạo giao diện...</h3>")
    return HTMLResponse(index_file.read_text(encoding="utf-8"))
