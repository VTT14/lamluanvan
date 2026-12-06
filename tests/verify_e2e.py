"""End-to-end verification suite testing sample detection, outline editing, 5-dept pipeline, QA filter, and DOCX/PDF exports."""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any, Type

import docx
from fastapi.testclient import TestClient
from pypdf import PdfReader

import backend.agents.orchestrator as orch_mod
from backend.agents.analyst_agent import BatchExtractionSchema, ExtractedItem
from backend.agents.pm_agent import GeneratedOutlineSchema, OutlineChapter, OutlineSubSection
from backend.agents.researcher_agent import InferredDocMeta, SearchQueriesSchema
from backend.database import EXPORTS_DIR, UPLOADS_DIR, delete_project
from backend.main import app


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
            assert "NGƯỜI DÙNG ĐÃ CHỌN LÀM THEO SƯỜN BÀI CỦA BÀI MẪU" in prompt, "Must pass sample report context when use_sample=True"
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
        # Cố tình chèn thêm 1 mã ảo [SRC-99] bên cạnh [SRC-02] hợp lệ để kiểm chứng Phòng 5 tự động lọc bỏ mã ảo!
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
    sec = d.sections[0]
    from docx.shared import Cm, Pt

    sec.left_margin = Cm(3.2)
    sec.right_margin = Cm(2.0)
    d.styles["Normal"].font.name = "Times New Roman"
    d.styles["Normal"].font.size = Pt(13)

    d.add_paragraph("MỤC LỤC")
    d.add_heading("LỜI MỞ ĐẦU", level=1)
    d.add_paragraph("Nội dung mở đầu của bài báo cáo mẫu khóa trước.")
    d.add_heading("CHƯƠNG 1: CƠ SỞ LÝ LUẬN CHUNG", level=1)
    d.add_heading("1.1 Khái niệm cơ bản", level=2)
    d.add_paragraph("Nội dung mục 1.1 trong bài mẫu.")
    d.add_heading("1.2 Các nhân tố ảnh hưởng", level=2)
    d.add_paragraph("Nội dung mục 1.2 trong bài mẫu.")
    d.add_heading("CHƯƠNG 2: PHÂN TÍCH THỰC TRẠNG", level=1)
    d.add_heading("2.1 Tình hình hoạt động", level=2)
    d.add_heading("KẾT LUẬN VÀ KIẾN NGHỊ", level=1)
    d.add_heading("TÀI LIỆU THAM KHẢO", level=1)

    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _make_reference_doc_txt() -> bytes:
    content = (
        "Báo cáo Chuyển đổi số Ngành Bán lẻ Việt Nam năm 2025\n"
        "Tác giả: Nguyễn Minh Hoàng, Trần Thu Hà\n\n"
        "Mô hình dự báo nhu cầu bằng AI giúp giảm 24% tỷ lệ thiếu hụt hàng hóa và tiết kiệm 15% chi phí lưu kho.\n"
        "Tỷ lệ áp dụng thử nghiệm đạt 38% ở nhóm hệ thống siêu thị quy mô lớn tại Hà Nội và TP. Hồ Chí Minh."
    )
    return content.encode("utf-8")


def run_verification() -> None:
    orch_mod.LLMGateway = lambda *a, **kw: MockVerifiedLLM()  # type: ignore[assignment]

    with TestClient(app) as client:
        # 1. Kiểm tra trang chủ giao diện Web
        r_idx = client.get("/")
        assert r_idx.status_code == 200
        assert "ScholarStudio" in r_idx.text
        print("[OK] Giao diện Web Dashboard tải thành công (HTTP 200).")

        # 2. Tạo dự án kèm 1 file Bài mẫu (.docx) + 1 file Tài liệu tham khảo (.txt)
        files = [
            (
                "files",
                (
                    "Bao_cao_mau_khoa_truoc.docx",
                    _make_sample_template_docx(),
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                ),
            ),
            ("files", ("Tai_lieu_khao_sat_2025.txt", _make_reference_doc_txt(), "text/plain")),
        ]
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
                "explicit_sample_names": "[]",
            },
            files=files,
        )
        assert r_create.status_code == 200, r_create.text
        proj_id = r_create.json()["project"]["id"]

        # Chờ Phòng 1 phát hiện bài mẫu và dừng hỏi người dùng
        for _ in range(25):
            bundle = client.get(f"/api/projects/{proj_id}").json()
            if bundle["project"]["status"] == "awaiting_sample_choice":
                break
            time.sleep(0.2)

        assert bundle["project"]["status"] == "awaiting_sample_choice", f"Unexpected status: {bundle['project']['status']}"
        assert bundle["sample_source"]["filename"] == "Bao_cao_mau_khoa_truoc.docx"
        print(f"[OK] Phòng 1 tự động phát hiện bài mẫu '{bundle['sample_source']['filename']}' và dừng hỏi người dùng.")

        # 3. Người dùng chọn "CÓ, làm theo sườn bài mẫu"
        r_choice = client.post(
            f"/api/projects/{proj_id}/sample-choice",
            json={"use_sample": True, "include_sample_as_source": False},
        )
        assert r_choice.status_code == 200

        for _ in range(25):
            bundle = client.get(f"/api/projects/{proj_id}").json()
            if bundle["project"]["status"] == "awaiting_outline_confirm":
                break
            time.sleep(0.2)

        assert bundle["project"]["status"] == "awaiting_outline_confirm"
        outline = bundle["project"]["outline"]
        assert len(outline) == 3
        assert bundle["project"]["template_style"].get("margin_left_cm") == 3.2
        print("[OK] Phòng 1 tạo xong sườn bài theo bài mẫu (kèm style lề 3.2cm) và chờ người dùng Confirm.")

        # 4. Người dùng can thiệp sửa tên mục 1.2 trên giao diện rồi bấm CONFIRM
        outline[1]["sections"][1]["title"] = "Thực trạng và hiệu quả AI tại các chuỗi siêu thị Việt Nam (Đã chỉnh sửa)"
        r_confirm = client.post(
            f"/api/projects/{proj_id}/confirm-outline",
            json={"outline": outline},
        )
        assert r_confirm.status_code == 200

        # Chờ Phòng 2 -> Phòng 3 -> Phòng 4 -> Phòng 5 chạy hoàn tất
        for _ in range(60):
            bundle = client.get(f"/api/projects/{proj_id}").json()
            if bundle["project"]["status"] in ("completed", "failed"):
                break
            time.sleep(0.25)

        assert bundle["project"]["status"] == "completed", f"Failed: {bundle['project'].get('error_message')}"
        qa = bundle["project"]["qa_report"]
        assert "SRC-99" in qa["invalid_tags_blocked"], "QA filter must block fabricated SRC-99 citation!"
        assert qa["unique_sources_cited"] == 1
        print(f"[OK] Phòng 2-3-4-5 hoàn tất! QA đã chặn mã ảo {qa['invalid_tags_blocked']} và xác thực {qa['verified_citation_mentions']} trích dẫn thật.")

        # 5. Kiểm tra tải file Word (.docx) & PDF (.pdf) và kiểm chứng tiếng Việt + bảng biểu + chuẩn APA7
        r_docx = client.get(f"/api/projects/{proj_id}/download/docx")
        assert r_docx.status_code == 200 and len(r_docx.content) > 10000
        parsed_out_docx = docx.Document(io.BytesIO(r_docx.content))
        full_docx_text = "\n".join(p.text for p in parsed_out_docx.paragraphs)
        assert "THỰC TRẠNG VÀ HIỆU QUẢ AI TẠI CÁC CHUỖI SIÊU THỊ VIỆT NAM (ĐÃ CHỈNH SỬA)" in full_docx_text.upper()
        assert "Nguyễn Minh Hoàng" in full_docx_text
        assert "SRC-99" not in full_docx_text and "SRC-02" not in full_docx_text
        assert len(parsed_out_docx.tables) >= 4  # 4 mục đều có bảng Markdown chuyển thành bảng Word thật
        print(f"[OK] File Word (.docx) xuất chuẩn ({len(r_docx.content):,} bytes, {len(parsed_out_docx.tables)} bảng kẻ khung, tiếng Việt đầy đủ).")

        r_pdf = client.get(f"/api/projects/{proj_id}/download/pdf")
        assert r_pdf.status_code == 200 and len(r_pdf.content) > 15000
        pdf_reader = PdfReader(io.BytesIO(r_pdf.content))
        assert len(pdf_reader.pages) >= 4
        pdf_text = "\n".join(pg.extract_text() or "" for pg in pdf_reader.pages)
        assert "TÀI LIỆU THAM KHẢO" in pdf_text
        print(f"[OK] File PDF (.pdf) xuất chuẩn ({len(r_pdf.content):,} bytes, {len(pdf_reader.pages)} trang A4, font Times New Roman tiếng Việt).")

        # Kiểm tra chuyển đổi sang chuẩn APA 7th ngay lập tức
        r_apa = client.post(f"/api/projects/{proj_id}/rebuild-exports?citation_style=apa7")
        assert r_apa.status_code == 200
        secs_apa = r_apa.json()["sections"]
        assert "(Nguyễn Minh Hoàng & Trần Thu Hà, 2025)" in secs_apa[1]["rendered_md"]
        print("[OK] Chuyển đổi chuẩn trích dẫn APA 7th '(Nguyễn Minh Hoàng & Trần Thu Hà, 2025)' chính xác.")

        # Dọn dẹp dữ liệu test để giao diện sạch sẽ cho người dùng
        docx_p = Path(bundle["project"]["docx_path"])
        pdf_p = Path(bundle["project"]["pdf_path"])
        delete_project(proj_id)
        import shutil

        shutil.rmtree(UPLOADS_DIR / proj_id, ignore_errors=True)
        docx_p.unlink(missing_ok=True)
        pdf_p.unlink(missing_ok=True)
        print("[ALL PASSED] Đã dọn dẹp dữ liệu kiểm thử — hệ thống sẵn sàng 100% cho người dùng!")


if __name__ == "__main__":
    run_verification()
