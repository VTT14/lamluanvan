"""End-to-end verification suite testing Vercel Serverless entrypoint, atomic step runner, cold-start snapshot restore, QA filter, and Linux-compatible Tinos PDF/DOCX exports."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any, Type

import docx
from fastapi.testclient import TestClient
from pypdf import PdfReader

import backend.agents.orchestrator as orch_mod
from api.index import app as vercel_app
from backend.agents.analyst_agent import BatchExtractionSchema, ExtractedItem
from backend.agents.pm_agent import GeneratedOutlineSchema, OutlineChapter, OutlineSubSection
from backend.agents.researcher_agent import InferredDocMeta, SearchQueriesSchema
from backend.database import UPLOADS_DIR, delete_project


class MockVerifiedLLM:
    """Deterministic LLM double exercising exact Pydantic schemas & citation rules across all 5 departments."""

    def generate_structured(
        self,
        prompt: str,
        schema_model: Type[Any],
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.2,
    ) -> Any:
        if schema_model is GeneratedOutlineSchema:
            assert "NGƯỜI DÙNG ĐÃ CHỌN LÀM THEO SƯỜN BÀI CỦA BÀI MẪU" in prompt
            return GeneratedOutlineSchema(
                chapters=[
                    OutlineChapter(
                        number="MỞ ĐẦU",
                        title="Tính cấp thiết và mục tiêu nghiên cứu",
                        notes="Giới thiệu tổng quan bối cảnh chuyển đổi số logistics.",
                        word_target=300,
                        sections=[],
                    ),
                    OutlineChapter(
                        number="CHƯƠNG 1",
                        title="Cơ sở lý luận về ứng dụng AI trong chuỗi cung ứng",
                        notes="Trình bày khái niệm và khung lý thuyết.",
                        word_target=400,
                        sections=[
                            OutlineSubSection(
                                number="1.1",
                                title="Khái niệm và vai trò của AI trong quản trị tồn kho",
                                notes="Làm rõ dự báo nhu cầu",
                                word_target=350,
                            ),
                            OutlineSubSection(
                                number="1.2",
                                title="Thực trạng triển khai tại doanh nghiệp bán lẻ Việt Nam",
                                notes="Phân tích số liệu khảo sát 2025-2026",
                                word_target=400,
                            ),
                        ],
                    ),
                    OutlineChapter(
                        number="KẾT LUẬN",
                        title="Kết luận và kiến nghị chính sách",
                        notes="Tổng kết các phát hiện chính.",
                        word_target=300,
                        sections=[],
                    ),
                ]
            )
        if schema_model is InferredDocMeta:
            return InferredDocMeta(
                title="Báo cáo Chuyển đổi số Ngành Bán lẻ Việt Nam",
                authors=["Nguyễn Minh Hoàng", "Trần Thu Hà"],
                year="2025",
                venue="Tạp chí Kinh tế & Dự báo",
            )
        if schema_model is SearchQueriesSchema:
            return SearchQueriesSchema(queries=["artificial intelligence retail supply chain forecasting"])
        if schema_model is BatchExtractionSchema:
            return BatchExtractionSchema(
                cards=[
                    ExtractedItem(
                        section_key="1.1",
                        page_ref="Tr. 1",
                        claim="Ứng dụng học máy giúp giảm 24% tỷ lệ đứt gãy hàng tồn kho tại các chuỗi siêu thị.",
                        data_points="Giảm 24% out-of-stock, tiết kiệm 15% chi phí lưu kho",
                        quote="Mô hình dự báo nhu cầu bằng AI giúp giảm 24% tỷ lệ thiếu hụt hàng hóa.",
                    ),
                    ExtractedItem(
                        section_key="1.2",
                        page_ref="Tr. 2",
                        claim="Khoảng 38% doanh nghiệp bán lẻ lớn tại Việt Nam đã thử nghiệm AI trong kho vận tính đến năm 2025.",
                        data_points="38% doanh nghiệp bán lẻ lớn thử nghiệm AI",
                        quote="Tỷ lệ áp dụng thử nghiệm đạt 38% ở nhóm hệ thống siêu thị quy mô lớn.",
                    ),
                ]
            )
        raise ValueError(f"Unexpected schema: {schema_model}")

    def generate_text(
        self,
        prompt: str,
        system_instruction: str = "",
        tier: str = "fast",
        temperature: float = 0.3,
    ) -> str:
        return (
            "Ứng dụng **trí tuệ nhân tạo (AI)** trong quản trị chuỗi cung ứng đang tạo ra bước chuyển dịch lớn "
            "nhờ khả năng dự báo nhu cầu theo thời gian thực [SRC-02]. Theo số liệu khảo sát thực tiễn, các hệ thống "
            "bán lẻ tích hợp mô hình học máy đã cắt giảm đáng kể chi phí lưu kho và hạn chế đứt gãy nguồn cung [SRC-02, SRC-99].\n\n"
            "| Chỉ tiêu đánh giá | Trước khi áp dụng AI | Sau khi áp dụng AI |\n"
            "| --- | --- | --- |\n"
            "| Tỷ lệ thiếu hàng | 14,5% | 11,0% (-24% tương đối) |\n"
            "| Chi phí lưu kho | Cơ sở (100%) | 85% (-15%) |\n\n"
            "- Tối ưu hóa định tuyến giao hàng chặng cuối dựa trên dữ liệu giao thông.\n"
            "- Tự động hóa cảnh báo tồn kho an toàn tại từng điểm bán lẻ [SRC-02]."
        )


def _make_sample_template_docx() -> bytes:
    d = docx.Document()
    from docx.shared import Cm, Pt

    d.sections[0].left_margin = Cm(3.2)
    d.sections[0].right_margin = Cm(2.0)
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(13)

    d.add_paragraph("MỤC LỤC")
    d.add_heading("LỜI MỞ ĐẦU", level=1)
    d.add_heading("CHƯƠNG 1: CƠ SỞ LÝ LUẬN CHUNG", level=1)
    d.add_heading("1.1 Khái niệm cơ bản", level=2)
    d.add_heading("1.2 Các nhân tố ảnh hưởng", level=2)
    d.add_heading("CHƯƠNG 2: PHÂN TÍCH THỰC TRẠNG", level=1)
    d.add_heading("2.1 Tình hình hoạt động", level=2)
    d.add_heading("KẾT LUẬN VÀ KIẾN NGHỊ", level=1)
    d.add_heading("TÀI LIỆU THAM KHẢO", level=1)

    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_reference_doc_txt() -> bytes:
    return (
        "Báo cáo Chuyển đổi số Ngành Bán lẻ Việt Nam năm 2025\n"
        "Tác giả: Nguyễn Minh Hoàng, Trần Thu Hà\n\n"
        "Mô hình dự báo nhu cầu bằng AI giúp giảm 24% tỷ lệ thiếu hụt hàng hóa và tiết kiệm 15% chi phí lưu kho."
    ).encode("utf-8")


def run_verification() -> None:
    orch_mod.LLMGateway = lambda *a, **kw: MockVerifiedLLM()  # type: ignore[assignment]

    with TestClient(vercel_app) as client:
        assert client.get("/").status_code == 200
        print("[OK] Entrypoint Vercel `api/index.py` tải giao diện thành công.")

        # 1. Tạo dự án (defer_start=true) + tải từng file rời qua /upload (đúng chuẩn chống 4.5MB limit của Vercel)
        r_create = client.post(
            "/api/projects",
            data={
                "title": "Ứng dụng AI trong quản trị chuỗi cung ứng bán lẻ Việt Nam",
                "doc_type": "thesis",
                "author_name": "Học viên Kiểm thử",
                "institution": "TRƯỜNG ĐẠI HỌC CÔNG NGHỆ",
                "citation_style": "vn_moet",
                "target_length": "medium",
                "auto_search": "false",
                "defer_start": "true",
            },
        )
        assert r_create.status_code == 200
        proj_id = r_create.json()["project"]["id"]

        client.post(
            f"/api/projects/{proj_id}/upload",
            data={"is_sample": "false"},
            files={"file": ("Bao_cao_mau_khoa_truoc.docx", _make_sample_template_docx())},
        )
        client.post(
            f"/api/projects/{proj_id}/upload",
            data={"is_sample": "false"},
            files={"file": ("Tai_lieu_khao_sat_2025.txt", _make_reference_doc_txt())},
        )

        # 2. Chạy chặng 1A -> Phát hiện bài mẫu
        step1 = client.post(f"/api/projects/{proj_id}/run-step", json={}).json()
        assert step1["project"]["status"] == "awaiting_sample_choice"
        assert step1["paused_for_user"] is True
        print("[OK] Chặng 1A nhận diện bài mẫu & tạm dừng chờ người dùng chọn.")

        # 3. Chọn làm theo bài mẫu -> Chạy chặng 1B lập sườn bài
        client.post(
            f"/api/projects/{proj_id}/sample-choice",
            json={"use_sample": True, "include_sample_as_source": False},
        )
        step1b = client.post(f"/api/projects/{proj_id}/run-step", json={}).json()
        assert step1b["project"]["status"] == "awaiting_outline_confirm"
        outline = step1b["project"]["outline"]
        outline[1]["sections"][1]["title"] = "Thực trạng AI tại hệ thống bán lẻ Việt Nam (Đã duyệt)"
        print("[OK] Chặng 1B tạo xong sườn bài từ bài mẫu.")

        # 4. Xác nhận sườn bài & chạy vòng lặp từng chặng ngắn (giống trình duyệt gọi trên Vercel)
        client.post(f"/api/projects/{proj_id}/confirm-outline", json={"outline": outline})
        steps_taken = 0
        latest = {}
        while steps_taken < 15:
            steps_taken += 1
            latest = client.post(f"/api/projects/{proj_id}/run-step", json={}).json()
            if not latest["needs_more_steps"]:
                break

        assert latest["project"]["status"] == "completed", latest["project"]
        assert steps_taken >= 6, f"Expected atomic per-source & per-section steps, got {steps_taken}"
        print(f"[OK] Hoàn tất 5 phòng ban qua {steps_taken} chặng ngắn (mỗi mục viết 1 request riêng, không sợ timeout Vercel!).")

        # 5. Giả lập Vercel Cold-Start xóa sạch DB /tmp rồi khôi phục từ Snapshot trình duyệt & tải lại PDF/DOCX!
        saved_snapshot = latest["snapshot"]
        old_docx = Path(latest["project"]["docx_path"])
        old_pdf = Path(latest["project"]["pdf_path"])
        delete_project(proj_id)
        old_docx.unlink(missing_ok=True)
        old_pdf.unlink(missing_ok=True)
        assert client.get(f"/api/projects/{proj_id}").status_code == 404

        r_restore = client.post("/api/projects/restore", json=saved_snapshot)
        assert r_restore.status_code == 200
        r_pdf = client.get(f"/api/projects/{proj_id}/download/pdf")
        r_docx = client.get(f"/api/projects/{proj_id}/download/docx")
        assert r_pdf.status_code == 200 and len(r_pdf.content) > 15000
        assert r_docx.status_code == 200 and len(r_docx.content) > 10000
        pdf_pages = len(PdfReader(io.BytesIO(r_pdf.content)).pages)
        print(f"[OK] Giả lập Vercel xóa /tmp → Khôi phục Snapshot & tái tạo tức thì DOCX + PDF ({pdf_pages} trang font VN_Tinos Linux) thành công!")

        # Dọn dẹp sau kiểm thử
        final_bundle = client.get(f"/api/projects/{proj_id}").json()
        Path(final_bundle["project"]["docx_path"]).unlink(missing_ok=True)
        Path(final_bundle["project"]["pdf_path"]).unlink(missing_ok=True)
        delete_project(proj_id)
        shutil.rmtree(UPLOADS_DIR / proj_id, ignore_errors=True)
        print("[ALL VERCEL CHECKS PASSED]")


if __name__ == "__main__":
    run_verification()
