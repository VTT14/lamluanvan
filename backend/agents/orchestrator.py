"""Serverless-compatible Company Workflow Orchestrator (atomic step state-machine + optional background runner)."""

from __future__ import annotations

import traceback
from typing import Any

from backend.agents.analyst_agent import build_source_batches, extract_evidence_single_batch
from backend.agents.pm_agent import find_sample_candidate, generate_project_outline
from backend.agents.qa_formatter import compile_citations_and_export
from backend.agents.researcher_agent import run_research_department
from backend.agents.writer_agent import write_single_section
from backend.database import (
    add_log,
    clear_evidence,
    get_project,
    list_evidence_cards,
    list_sections,
    list_sources,
    sync_sections_from_outline,
    update_project,
)
from backend.llm_gateway import LLMGateway


def is_project_running(project_id: str) -> bool:
    proj = get_project(project_id)
    if not proj:
        return False
    return proj.get("status") in (
        "analyzing_inputs",
        "generating_outline",
        "researching",
        "extracting_evidence",
        "writing",
        "qa_formatting",
    )


def prepare_sample_choice(
    project_id: str,
    use_sample: bool,
    include_sample_as_source: bool = False,
) -> dict[str, Any]:
    """Records the user's sample choice and transitions project to `generating_outline`."""
    choice_msg = (
        "Bạn đã chọn LÀM THEO SƯỜN BÀI MẪU."
        if use_sample
        else "Bạn đã chọn ĐỂ AI TỰ THIẾT KẾ SƯỜN BÀI MỚI."
    )
    add_log(project_id, 1, "Giám đốc Dự án", choice_msg)
    updated = update_project(
        project_id,
        use_sample_outline=use_sample,
        include_sample_as_source=include_sample_as_source,
        status="generating_outline",
        current_department=1,
        error_message="",
    )
    return updated or {}


def prepare_confirmed_outline(
    project_id: str,
    confirmed_outline: list[dict[str, Any]],
) -> dict[str, Any]:
    """Saves the confirmed outline and transitions project to Department 2 (`researching`)."""
    update_project(project_id, outline=confirmed_outline)
    sync_sections_from_outline(project_id, confirmed_outline)
    add_log(
        project_id,
        1,
        "Giám đốc Dự án",
        "Sườn bài đã được bạn XÁC NHẬN! Kích hoạt dây chuyền Phòng 2 → Phòng 3 → Phòng 4 → Phòng 5.",
        level="success",
    )
    updated = update_project(
        project_id,
        status="researching",
        current_department=2,
        error_message="",
        qa_report={"extracted_cite_keys": []},
    )
    return updated or {}


def prepare_retry(project_id: str) -> dict[str, Any]:
    """Resumes a paused/failed project from the exact department and section where it stopped."""
    proj = get_project(project_id)
    if not proj:
        raise ValueError("Không tìm thấy dự án.")

    dept = int(proj.get("current_department") or 1)
    if not proj.get("outline"):
        next_status = "generating_outline" if proj.get("use_sample_outline") is not None else "analyzing_inputs"
        dept = 1
    elif dept <= 2:
        next_status = "researching"
        dept = 2
    elif dept == 3:
        next_status = "extracting_evidence"
    elif dept == 4:
        next_status = "writing"
    else:
        next_status = "qa_formatting"

    add_log(project_id, dept, "Hệ thống", f"Tiếp tục chạy lại từ Phòng {dept}...")
    return update_project(project_id, status=next_status, current_department=dept, error_message="") or {}


def execute_next_step(
    project_id: str,
    settings_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Executes ONE atomic unit of work (< 15s) suitable for Vercel Serverless Functions.
    Returns `{"needs_more_steps": bool, "paused_for_user": bool}`.
    """
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    status = project["status"]
    dept = int(project.get("current_department") or 1)

    if status in ("awaiting_sample_choice", "awaiting_outline_confirm"):
        return {"needs_more_steps": False, "paused_for_user": True}
    if status in ("completed", "failed"):
        return {"needs_more_steps": False, "paused_for_user": False}

    try:
        # Chặng 1A: Kiểm tra tài liệu đầu vào xem có Bài mẫu không
        if status in ("created", "analyzing_inputs"):
            dept = 1
            update_project(project_id, status="analyzing_inputs", current_department=1, error_message="")
            add_log(project_id, 1, "Giám đốc Dự án", "Kiểm tra cấu trúc các tài liệu đầu vào...")

            sample = find_sample_candidate(project_id)
            if sample and project.get("use_sample_outline") is None:
                update_project(
                    project_id,
                    status="awaiting_sample_choice",
                    current_department=1,
                    detected_sample_source_id=sample["id"],
                )
                add_log(
                    project_id,
                    1,
                    "Giám đốc Dự án",
                    f"Phát hiện tài liệu '{sample['filename']}' có cấu trúc báo cáo mẫu ({sample['sample_reason']}). Đang chờ bạn chọn Có/Không.",
                    level="warn",
                )
                return {"needs_more_steps": False, "paused_for_user": True}

            update_project(project_id, status="generating_outline", current_department=1)
            status = "generating_outline"

        llm = LLMGateway(settings_override=settings_override)

        # Chặng 1B: Lập sườn bài
        if status == "generating_outline":
            dept = 1
            use_sample = bool(project.get("use_sample_outline", False))
            generate_project_outline(project_id, llm=llm, use_sample=use_sample)
            update_project(project_id, status="awaiting_outline_confirm", current_department=1)
            return {"needs_more_steps": False, "paused_for_user": True}

        # Chặng 2: Thu thập & Chuẩn hóa tài liệu
        if status == "researching":
            dept = 2
            update_project(project_id, current_department=2, error_message="")
            run_research_department(project_id, llm=llm)
            clear_evidence(project_id)
            update_project(
                project_id,
                status="extracting_evidence",
                current_department=3,
                qa_report={"extracted_cite_keys": []},
            )
            return {"needs_more_steps": True, "paused_for_user": False}

        # Chặng 3: Đọc sâu toàn văn 100% số trang của từng tài liệu (1 cụm trang / request -> không giới hạn độ dài PDF & không bao giờ dính timeout Vercel)
        if status == "extracting_evidence":
            dept = 3
            sources = [s for s in list_sources(project_id, include_pages=True) if s.get("include_in_references", True)]
            qa_rep = dict(project.get("qa_report") or {})
            done_keys = list(qa_rep.get("extracted_cite_keys") or [])
            batch_cursors: dict[str, int] = dict(qa_rep.get("extract_batch_cursors") or {})
            remaining = [s for s in sources if s["cite_key"] not in done_keys]

            if not remaining:
                cards = list_evidence_cards(project_id)
                add_log(
                    project_id,
                    3,
                    "Phòng Đọc hiểu & Phân tích",
                    f"Hoàn tất phân tích chuyên sâu toàn văn! Đã trích xuất tổng cộng {len(cards)} thẻ bằng chứng.",
                    level="success",
                )
                update_project(project_id, status="writing", current_department=4)
                return {"needs_more_steps": True, "paused_for_user": False}

            if not done_keys and not batch_cursors:
                total_pages_all = sum(len(s.get("pages") or []) for s in sources)
                add_log(
                    project_id,
                    3,
                    "Phòng Đọc hiểu & Phân tích",
                    f"Bắt đầu đọc sâu toàn văn {len(sources)} tài liệu ({total_pages_all} trang/phần, không giới hạn trang) để bóc tách luận điểm & số liệu...",
                )

            next_src = remaining[0]
            ck = next_src["cite_key"]
            is_pro = str((getattr(llm, "settings", None) or {}).get("pro_unlimited_mode", "true")).lower() in ("true", "1", "yes")
            batches = build_source_batches(next_src, batch_char_limit=28000 if is_pro else 12000)

            if not batches:
                done_keys.append(ck)
                batch_cursors.pop(ck, None)
            else:
                cur_b = int(batch_cursors.get(ck, 0))
                if cur_b >= len(batches):
                    cur_b = len(batches) - 1
                sections = list_sections(project_id)
                extract_evidence_single_batch(
                    project=project,
                    src=next_src,
                    sections=sections,
                    batch_idx_1based=cur_b + 1,
                    total_batches=len(batches),
                    batch_text=batches[cur_b],
                    llm=llm,
                )
                if cur_b + 1 >= len(batches):
                    done_keys.append(ck)
                    batch_cursors.pop(ck, None)
                    src_cards = [c for c in list_evidence_cards(project_id) if c["cite_key"] == ck]
                    add_log(
                        project_id,
                        3,
                        "Phòng Đọc hiểu & Phân tích",
                        f"Đã đọc trọn vẹn 100% [{ck}] ({next_src['title'][:65]}, {len(next_src.get('pages') or [])} trang) → {len(src_cards)} thẻ bằng chứng.",
                    )
                else:
                    batch_cursors[ck] = cur_b + 1
                    add_log(
                        project_id,
                        3,
                        "Phòng Đọc hiểu & Phân tích",
                        f"Đang đọc sâu [{ck}] — hoàn thành phần {cur_b + 1}/{len(batches)}...",
                    )

            still_remaining = [s for s in sources if s["cite_key"] not in done_keys]
            next_qa_rep = {"extracted_cite_keys": done_keys, "extract_batch_cursors": batch_cursors}
            if not still_remaining:
                cards = list_evidence_cards(project_id)
                add_log(
                    project_id,
                    3,
                    "Phòng Đọc hiểu & Phân tích",
                    f"Hoàn tất phân tích chuyên sâu! Đã trích xuất tổng cộng {len(cards)} thẻ bằng chứng gắn nguồn chính xác.",
                    level="success",
                )
                update_project(
                    project_id,
                    status="writing",
                    current_department=4,
                    qa_report=next_qa_rep,
                )
            else:
                update_project(project_id, qa_report=next_qa_rep)
            return {"needs_more_steps": True, "paused_for_user": False}

        # Chặng 4: Biên tập viết từng mục một (1 mục / request -> không bao giờ dính timeout Vercel)
        if status == "writing":
            dept = 4
            sections = list_sections(project_id)
            pending_indices = [
                i for i, s in enumerate(sections) if s["status"] not in ("written", "completed")
            ]
            if not pending_indices:
                update_project(project_id, status="qa_formatting", current_department=5)
                return {"needs_more_steps": True, "paused_for_user": False}

            target_idx = pending_indices[0]
            if target_idx == 0:
                add_log(
                    project_id,
                    4,
                    "Phòng Biên tập Nội dung",
                    f"Bắt đầu viết chuyên sâu từng mục ({len(sections)} mục) dựa trên kho thẻ bằng chứng...",
                )

            prev_summary = ""
            if target_idx > 0:
                prev_md = sections[target_idx - 1].get("content_md") or ""
                prev_summary = prev_md[-1200:] if len(prev_md) > 1200 else prev_md

            all_cards = list_evidence_cards(project_id)
            sources_map = {
                s["cite_key"]: s
                for s in list_sources(project_id, include_pages=False)
                if s.get("include_in_references", True)
            }
            write_single_section(
                project=project,
                sec=sections[target_idx],
                sec_index_1based=target_idx + 1,
                sections=sections,
                all_cards=all_cards,
                sources=sources_map,
                previous_summary=prev_summary,
                llm=llm,
            )

            if len(pending_indices) == 1:
                refreshed = list_sections(project_id)
                total_words = sum(s["word_count"] for s in refreshed)
                add_log(
                    project_id,
                    4,
                    "Tổng Biên tập (Lead Editor)",
                    f"Đã hoàn thành bản thảo toàn bộ {len(refreshed)} mục với tổng cộng {total_words:,} từ!",
                    level="success",
                )
                update_project(project_id, status="qa_formatting", current_department=5)

            return {"needs_more_steps": True, "paused_for_user": False}

        # Chặng 5: Kiểm duyệt trích dẫn & Chế bản Word (.docx) + PDF (.pdf)
        if status == "qa_formatting":
            dept = 5
            compile_citations_and_export(project_id, log_activity=True)
            update_project(project_id, status="completed", current_department=5)
            add_log(
                project_id,
                5,
                "Giám đốc Dự án",
                "HOÀN THÀNH TOÀN BỘ DỰ ÁN! Bạn có thể xem trước, chỉnh sửa câu chữ trực tiếp và tải file Word (.docx) hoặc PDF ngay bây giờ.",
                level="success",
            )
            return {"needs_more_steps": False, "paused_for_user": False}

        return {"needs_more_steps": False, "paused_for_user": False}

    except Exception as exc:
        traceback.print_exc()
        update_project(project_id, status="failed", current_department=dept, error_message=str(exc))
        add_log(project_id, dept, "Hệ thống", f"Tạm dừng do lỗi: {exc}", level="error")
        return {"needs_more_steps": False, "paused_for_user": False}
