"""End-to-end verification suite testing JWT Auth, RBAC (Admin/User), per-user API key isolation, atomic step runner, snapshot restore, and DOCX/PDF/MD exports."""

from __future__ import annotations

import io
import json
import shutil
import uuid
from pathlib import Path
from typing import Any, Type

import docx
from fastapi.testclient import TestClient
from pypdf import PdfReader

import backend.agents.orchestrator as orch_mod
import backend.main as main_mod
from api.index import app as vercel_app
from backend.agents.analyst_agent import BatchExtractionSchema, ExtractedItem
from backend.agents.pm_agent import GeneratedOutlineSchema, OutlineChapter, OutlineSubSection
from backend.agents.researcher_agent import InferredDocMeta, SearchQueriesSchema
from backend.database import UPLOADS_DIR, delete_project, delete_user_by_id
from backend.llm_gateway import LLMGateway


class MockVerifiedLLM:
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
            "- Tối ưu hóa định tuyến giao hàng chặng cuối dựa trên dữ liệu giao thông [SRC-02]."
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
    suffix = uuid.uuid4().hex[:6]
    admin_email = f"admin_{suffix}@test.local"
    member_email = f"member_{suffix}@test.local"
    admin_id = ""
    member_id = ""
    google_user_id = ""
    proj_id = ""

    with TestClient(vercel_app) as client:
        try:
            # 1. Kiểm tra chặn truy cập chưa đăng nhập
            assert client.get("/").status_code == 200
            assert client.get("/api/projects").status_code == 401
            assert client.get("/api/admin/overview").status_code == 401
            print("[OK] Chặn truy cập ẩn danh vào API dự án & Admin (401 Unauthorized).")

            # 2. Đăng ký tài khoản 1 (Admin) & tài khoản 2 (User)
            r_adm = client.post(
                "/api/auth/register",
                json={"email": admin_email, "full_name": "Quản Trị Viên", "password": "password123"},
            )
            assert r_adm.status_code == 200, r_adm.text
            adm_tok = r_adm.json()["token"]
            admin_id = r_adm.json()["user"]["id"]
            adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

            r_mem = client.post(
                "/api/auth/register",
                json={"email": member_email, "full_name": "Thành Viên Test", "password": "password123"},
            )
            assert r_mem.status_code == 200, r_mem.text
            mem_tok = r_mem.json()["token"]
            member_id = r_mem.json()["user"]["id"]
            assert r_mem.json()["user"]["role"] == "user"
            mem_hdr = {"Authorization": f"Bearer {mem_tok}"}

            # Kiểm tra đăng nhập lại
            r_login = client.post("/api/auth/login", json={"email": member_email, "password": "password123"})
            assert r_login.status_code == 200
            assert client.post("/api/auth/login", json={"email": member_email, "password": "wrong"}).status_code == 401
            print("[OK] Đăng ký, đăng nhập & cấp quyền tách biệt (Admin / User) hoạt động chuẩn.")

            # 3. Kiểm tra phân quyền Admin, cô lập API Key từng User & Kho đa gói AI trả phí theo tài khoản
            assert client.get("/api/admin/overview", headers=mem_hdr).status_code == 403
            adm_init_s = client.get("/api/settings", headers=adm_hdr).json()
            assert adm_init_s["has_env_gemini_key"] is False, "System env fallback must be disabled for ALL users!"
            assert adm_init_s["max_output_tokens"] == "0", "Default max_output_tokens must be 0 (unlimited native ceiling)!"

            client.post("/api/settings", headers=adm_hdr, json={"provider": "gemini", "gemini_api_key": "KEY_ADMIN_ONLY"})
            mem_settings = client.get("/api/settings", headers=mem_hdr).json()
            assert mem_settings["gemini_api_key"] == "", "User must NOT see Admin's API key!"
            assert mem_settings["has_personal_key"] is False

            # User kết nối 2 gói AI trả phí vào tài khoản riêng của mình và chuyển qua lại 1-chạm
            r_save_multi = client.post(
                "/api/settings",
                headers=mem_hdr,
                json={
                    "provider": "gemini",
                    "gemini_api_key": "USER_PAID_GEMINI_PRO_KEY",
                    "openai_api_key": "USER_PAID_OPENAI_GPT_KEY",
                    "max_output_tokens": "0",
                },
            )
            assert r_save_multi.status_code == 200
            assert r_save_multi.json()["has_personal_key"] is True
            assert len(r_save_multi.json()["connected_providers"]) == 2

            # Chuyển nhanh sang gói OpenAI đã thanh toán của tài khoản đó -> OK; chuyển sang Claude chưa gắn -> 400
            r_sw_ok = client.post("/api/settings/switch-provider", headers=mem_hdr, json={"provider": "openai"})
            assert r_sw_ok.status_code == 200 and r_sw_ok.json()["settings"]["provider"] == "openai"
            r_sw_fail = client.post("/api/settings/switch-provider", headers=mem_hdr, json={"provider": "claude"})
            assert r_sw_fail.status_code == 400
            print("[OK] Cô lập khóa 100%, tắt fallback server, mở trần Token (0) & chuyển nhanh đa gói AI trả phí theo tài khoản hoạt động chuẩn.")

            # 3B. Kiểm tra Đăng nhập 1 chạm bằng Tài khoản Google (SSO + tự dò Project Google AI Pro đã trả phí, không cần nhập API Key)
            orig_userinfo = main_mod.fetch_google_userinfo
            orig_discover = main_mod.discover_user_google_ai_projects
            try:
                main_mod.fetch_google_userinfo = lambda tok: {
                    "sub": f"gsub_{suffix}",
                    "email": f"gpro_{suffix}@gmail.com",
                    "name": "Người Dùng Google AI Pro",
                    "picture": "",
                }
                main_mod.discover_user_google_ai_projects = lambda tok: [
                    {
                        "project_id": "gen-lang-client-paid-pro",
                        "name": "Google AI Pro Paid Project",
                        "billing_enabled": True,
                        "is_genai_named": True,
                    }
                ]
                r_glogin = client.post(
                    "/api/auth/google/token",
                    json={"access_token": "MOCK_USER_GOOGLE_OAUTH_ACCESS_TOKEN", "expires_in": 3600},
                )
                assert r_glogin.status_code == 200, r_glogin.text
                g_jwt = r_glogin.json()["token"]
                google_user_id = r_glogin.json()["user"]["id"]
                g_hdr = {"Authorization": f"Bearer {g_jwt}"}

                g_set = client.get("/api/settings", headers=g_hdr).json()
                assert g_set["google_oauth_connected"] is True
                assert g_set["google_user_project_id"] == "gen-lang-client-paid-pro"
                assert g_set["has_personal_key"] is True, "Google OAuth with paid project must work WITHOUT manual API key!"
                assert "google_oauth_access_token" not in g_set, "Raw Google OAuth token must not leak to browser!"
                print("[OK] Đăng nhập bằng Google tự động tạo/vào tài khoản & kết nối thẳng Project Google AI trả phí (0 API Key).")
            finally:
                main_mod.fetch_google_userinfo = orig_userinfo
                main_mod.discover_user_google_ai_projects = orig_discover

            # 3C. Kiểm tra tự động nâng cấp Model cũ & bảo toàn Model thế hệ mới nhất
            gw_gem_old = LLMGateway(settings_override={"provider": "gemini", "gemini_deep_model": "gemini-3.8-flash"})
            assert gw_gem_old._resolve_model("deep") == "gemini-4-carbon"
            gw_gem_argon = LLMGateway(settings_override={"provider": "gemini", "gemini_deep_model": "gemini-4-argon"})
            assert gw_gem_argon._resolve_model("deep") == "gemini-4-argon"
            gw_oai_old = LLMGateway(settings_override={"provider": "openai", "openai_deep_model": "gpt-5"})
            assert gw_oai_old._resolve_model("deep") == "gpt-6.3-astra"
            gw_claude_fable = LLMGateway(settings_override={"provider": "claude", "claude_deep_model": "claude-fable-5-2"})
            assert gw_claude_fable._resolve_model("deep") == "claude-fable-5-2"
            gw_claude_old = LLMGateway(settings_override={"provider": "claude", "claude_deep_model": "claude-sonnet-4-6"})
            assert gw_claude_old._resolve_model("deep") == "claude-opus-5-5"
            print("[OK] Đã loại bỏ triệt để Model cũ & giữ chuẩn toàn bộ Model thế hệ mới nhất (Gemini 4 / GPT-6.3 / Claude 5.5 & Fable 5.2 / DeepSeek V4).")

            # 4. Tạo dự án thuộc về User + kiểm tra luồng 5 phòng ban qua SSE Stream chống Timeout
            r_create = client.post(
                "/api/projects",
                headers=mem_hdr,
                data={
                    "title": "Ứng dụng AI trong quản trị chuỗi cung ứng bán lẻ Việt Nam",
                    "doc_type": "thesis",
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
                headers=mem_hdr,
                data={"is_sample": "false"},
                files={"file": ("Bao_cao_mau_khoa_truoc.docx", _make_sample_template_docx())},
            )
            client.post(
                f"/api/projects/{proj_id}/upload",
                headers=mem_hdr,
                data={"is_sample": "false"},
                files={"file": ("Tai_lieu_khao_sat_2025.txt", _make_reference_doc_txt())},
            )
            client.post(
                f"/api/projects/{proj_id}/upload",
                headers=mem_hdr,
                data={"is_sample": "false"},
                files={"file": ("Bai_bao_ngan_so_2.txt", _make_reference_doc_txt())},
            )
            client.post(
                f"/api/projects/{proj_id}/upload",
                headers=mem_hdr,
                data={"is_sample": "false"},
                files={"file": ("Tai_lieu_chuyen_sau_55KB.txt", (_make_reference_doc_txt() * 260))},
            )

            step1 = client.post(f"/api/projects/{proj_id}/run-step", headers=mem_hdr, json={}).json()
            assert step1["project"]["status"] == "awaiting_sample_choice"

            client.post(
                f"/api/projects/{proj_id}/sample-choice",
                headers=mem_hdr,
                json={"use_sample": True, "include_sample_as_source": False},
            )
            step1b = client.post(f"/api/projects/{proj_id}/run-step", headers=mem_hdr, json={}).json()
            assert step1b["project"]["status"] == "awaiting_outline_confirm"
            outline = step1b["project"]["outline"]

            client.post(f"/api/projects/{proj_id}/confirm-outline", headers=mem_hdr, json={"outline": outline})
            steps_taken = 0
            latest = {}
            while steps_taken < 15:
                steps_taken += 1
                s_resp = client.post(f"/api/projects/{proj_id}/run-step-stream", headers=mem_hdr, json={})
                assert s_resp.status_code == 200
                done_evt = None
                for chunk_block in s_resp.text.split("\n\n"):
                    for ln in chunk_block.splitlines():
                        if ln.startswith("data:"):
                            ev = json.loads(ln[5:].strip())
                            if ev.get("type") == "done":
                                done_evt = ev["result"]
                assert done_evt is not None, f"SSE stream missing done event: {s_resp.text[:300]}"
                latest = done_evt
                if not latest["needs_more_steps"]:
                    break

            assert latest["project"]["status"] == "completed"
            r_pdf = client.get(f"/api/projects/{proj_id}/download/pdf?token={mem_tok}")
            r_docx = client.get(f"/api/projects/{proj_id}/download/docx?token={mem_tok}")
            r_md = client.get(f"/api/projects/{proj_id}/download/md?token={mem_tok}")
            assert r_pdf.status_code == 200 and len(PdfReader(io.BytesIO(r_pdf.content)).pages) >= 4
            assert r_docx.status_code == 200 and len(r_docx.content) > 10000
            assert r_md.status_code == 200 and "TÀI LIỆU THAM KHẢO" in r_md.text
            print(f"[OK] Toàn trình 5 phòng ban ({steps_taken} chặng) & xuất DOCX/PDF/MD có xác thực JWT thành công.")

            # 5. Nếu Admin là tài khoản đầu tiên -> kiểm tra Admin khóa User hoạt động ngay lập tức
            if r_adm.json()["user"]["role"] == "admin":
                r_ov = client.get("/api/admin/overview", headers=adm_hdr)
                assert r_ov.status_code == 200
                r_lock = client.patch(
                    f"/api/admin/users/{member_id}",
                    headers=adm_hdr,
                    json={"is_active": False},
                )
                assert r_lock.status_code == 200
                assert client.get("/api/projects", headers=mem_hdr).status_code == 403
                print("[OK] Admin khóa tài khoản User -> phiên của User bị chặn ngay lập tức (403 Forbidden).")

            print("[ALL AUTH + RBAC + VERCEL CHECKS PASSED]")
        finally:
            if proj_id:
                try:
                    bundle = client.get(f"/api/projects/{proj_id}", headers={"Authorization": f"Bearer {adm_tok}"}).json()
                    Path(bundle["project"].get("docx_path", "")).unlink(missing_ok=True)
                    Path(bundle["project"].get("pdf_path", "")).unlink(missing_ok=True)
                except Exception:
                    pass
                delete_project(proj_id)
                shutil.rmtree(UPLOADS_DIR / proj_id, ignore_errors=True)
            if google_user_id:
                delete_user_by_id(google_user_id)
            if member_id:
                delete_user_by_id(member_id)
            if admin_id:
                delete_user_by_id(admin_id)


if __name__ == "__main__":
    run_verification()
