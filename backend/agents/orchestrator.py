"""Company Workflow Orchestrator managing background execution and human-in-the-loop checkpoints."""

from __future__ import annotations

import threading
import traceback
from typing import Any

from backend.agents.analyst_agent import run_analyst_department
from backend.agents.pm_agent import find_sample_candidate, generate_project_outline
from backend.agents.qa_formatter import compile_citations_and_export
from backend.agents.researcher_agent import run_research_department
from backend.agents.writer_agent import run_writer_department
from backend.database import (
    add_log,
    get_project,
    sync_sections_from_outline,
    update_project,
)
from backend.llm_gateway import LLMGateway

_active_jobs: dict[str, threading.Thread] = {}
_jobs_lock = threading.Lock()


def is_project_running(project_id: str) -> bool:
    with _jobs_lock:
        th = _active_jobs.get(project_id)
        return bool(th and th.is_alive())


def _launch_thread(project_id: str, target_fn: Any, *args: Any) -> None:
    with _jobs_lock:
        existing = _active_jobs.get(project_id)
        if existing and existing.is_alive():
            return
        th = threading.Thread(target=target_fn, args=args, daemon=True)
        _active_jobs[project_id] = th
        th.start()


def start_phase1_intake_and_outline(project_id: str) -> None:
    """Runs Department 1: checks for sample report first; if none, generates outline directly."""

    def _worker() -> None:
        try:
            update_project(project_id, status="analyzing_inputs", current_department=1, error_message="")
            add_log(project_id, 1, "Giám đốc Dự án", "Tiếp nhận đề tài và kiểm tra cấu trúc các tài liệu đầu vào...")

            project = get_project(project_id)
            if not project:
                return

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
                    f"Phát hiện tài liệu '{sample['filename']}' có cấu trúc báo cáo mẫu ({sample['sample_reason']}). Đang chờ bạn xác nhận có làm theo sườn bài mẫu không.",
                    level="warn",
                )
                return

            update_project(project_id, status="generating_outline", current_department=1)
            llm = LLMGateway()
            use_sample = bool(project.get("use_sample_outline", False))
            generate_project_outline(project_id, llm=llm, use_sample=use_sample)
            update_project(project_id, status="awaiting_outline_confirm", current_department=1)

        except Exception as exc:
            traceback.print_exc()
            update_project(project_id, status="failed", error_message=str(exc))
            add_log(project_id, 1, "Hệ thống", f"Tạm dừng do lỗi: {exc}", level="error")

    _launch_thread(project_id, _worker)


def answer_sample_choice_and_generate_outline(
    project_id: str,
    use_sample: bool,
    include_sample_as_source: bool = False,
) -> None:
    """Called when the user answers Yes/No on the Sample Report prompt."""

    def _worker() -> None:
        try:
            update_project(
                project_id,
                use_sample_outline=use_sample,
                include_sample_as_source=include_sample_as_source,
                status="generating_outline",
                current_department=1,
                error_message="",
            )
            choice_msg = (
                "Bạn đã chọn LÀM THEO SƯỜN BÀI MẪU."
                if use_sample
                else "Bạn đã chọn ĐỂ AI TỰ THIẾT KẾ SƯỜN BÀI MỚI."
            )
            add_log(project_id, 1, "Giám đốc Dự án", choice_msg)

            llm = LLMGateway()
            generate_project_outline(project_id, llm=llm, use_sample=use_sample)
            update_project(project_id, status="awaiting_outline_confirm", current_department=1)
        except Exception as exc:
            traceback.print_exc()
            update_project(project_id, status="failed", error_message=str(exc))
            add_log(project_id, 1, "Hệ thống", f"Tạm dừng do lỗi: {exc}", level="error")

    _launch_thread(project_id, _worker)


def confirm_outline_and_run_company(
    project_id: str,
    confirmed_outline: list[dict[str, Any]] | None = None,
) -> None:
    """Runs Departments 2 -> 3 -> 4 -> 5 sequentially after the user confirms the Outline."""

    def _worker() -> None:
        proj = get_project(project_id)
        if not proj:
            return
        dept = 2
        try:
            if confirmed_outline is not None:
                update_project(project_id, outline=confirmed_outline)
                sync_sections_from_outline(project_id, confirmed_outline)

            add_log(
                project_id,
                1,
                "Giám đốc Dự án",
                "Sườn bài đã được bạn XÁC NHẬN! Bắt đầu kích hoạt dây chuyền Phòng 2 → Phòng 3 → Phòng 4 → Phòng 5.",
                level="success",
            )
            llm = LLMGateway()

            # Phòng 2: Thu thập & Chuẩn hóa tài liệu
            dept = 2
            update_project(project_id, status="researching", current_department=2, error_message="")
            run_research_department(project_id, llm=llm)

            # Phòng 3: Đọc hiểu & Bóc tách thẻ bằng chứng
            dept = 3
            update_project(project_id, status="extracting_evidence", current_department=3)
            run_analyst_department(project_id, llm=llm)

            # Phòng 4: Biên tập viết từng mục & tổng hợp
            dept = 4
            update_project(project_id, status="writing", current_department=4)
            run_writer_department(project_id, llm=llm)

            # Phòng 5: Kiểm duyệt trích dẫn & Xuất Word/PDF
            dept = 5
            update_project(project_id, status="qa_formatting", current_department=5)
            compile_citations_and_export(project_id, log_activity=True)

            update_project(project_id, status="completed", current_department=5)
            add_log(
                project_id,
                5,
                "Giám đốc Dự án",
                "HOÀN THÀNH TOÀN BỘ DỰ ÁN! Bạn có thể xem trước, chỉnh sửa câu chữ trực tiếp và tải file Word (.docx) hoặc PDF ngay bây giờ.",
                level="success",
            )
        except Exception as exc:
            traceback.print_exc()
            update_project(project_id, status="failed", current_department=dept, error_message=str(exc))
            add_log(project_id, dept, "Hệ thống", f"Quá trình tạm dừng do lỗi: {exc}", level="error")

    _launch_thread(project_id, _worker)
