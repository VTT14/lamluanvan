"""Department 1: Project Manager & Sample Report Template Detector."""

from __future__ import annotations

from typing import Any, List

from pydantic import BaseModel, Field

from backend.database import (
    add_log,
    get_project,
    get_source,
    list_sources,
    sync_sections_from_outline,
    update_project,
    update_source,
)
from backend.llm_gateway import LLMGateway


class OutlineSubSection(BaseModel):
    number: str = Field(description="Số thứ tự mục con, ví dụ '1.1', '1.2', '2.1'.")
    title: str = Field(description="Tiêu đề mục con rõ ràng, mang tính học thuật/chuyên môn.")
    notes: str = Field(description="Hướng dẫn chi tiết các ý chính, số liệu hoặc luận điểm cần phân tích trong mục này.")
    word_target: int = Field(description="Số từ mục tiêu cho mục con này (ví dụ 350 đến 800).")


class OutlineChapter(BaseModel):
    number: str = Field(description="Mã chương hoặc phần lớn, ví dụ 'MỞ ĐẦU', 'CHƯƠNG 1', 'CHƯƠNG 2', 'KẾT LUẬN'.")
    title: str = Field(description="Tên chương/phần (không lặp lại chữ CHƯƠNG 1 nếu đã có ở trường number).")
    notes: str = Field(description="Mục tiêu tổng quát của chương này.")
    word_target: int = Field(description="Số từ mục tiêu nếu chương không chia mục con (mặc định 450).")
    sections: List[OutlineSubSection] = Field(
        default_factory=list,
        description="Danh sách các mục con trong chương. Mở đầu và Kết luận có thể để danh sách rỗng hoặc chia mục nhỏ tùy bố cục.",
    )


class GeneratedOutlineSchema(BaseModel):
    chapters: List[OutlineChapter] = Field(description="Danh sách tuần tự các phần/chương của báo cáo hoặc luận văn.")


LENGTH_CONFIG = {
    "short": ("Ngắn gọn (~2.000 - 3.500 từ)", 3, 400),
    "medium": ("Tiêu chuẩn (~4.500 - 7.000 từ)", 3, 600),
    "long": ("Chuyên sâu / Luận văn (~8.000 - 12.000 từ)", 4, 850),
    "unlimited": ("Luận văn Lớn / Không giới hạn độ dài (15.000+ từ, phân tích tối đa)", 5, 1300),
}

DOC_TYPE_LABELS = {
    "thesis": "Luận văn / Tiểu luận học thuật",
    "research_report": "Báo cáo nghiên cứu khoa học / Tổng quan tài liệu",
    "business_report": "Báo cáo phân tích chuyên đề / Doanh nghiệp",
}


def find_sample_candidate(project_id: str) -> dict[str, Any] | None:
    sources = list_sources(project_id, include_pages=False)
    for src in sources:
        if src.get("is_sample_candidate"):
            return src
    return None


def generate_project_outline(
    project_id: str,
    llm: LLMGateway,
    use_sample: bool = False,
    custom_instruction: str = "",
) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    length_desc, rec_chapters, default_words = LENGTH_CONFIG.get(
        project["target_length"], LENGTH_CONFIG["medium"]
    )
    doc_label = DOC_TYPE_LABELS.get(project["doc_type"], DOC_TYPE_LABELS["thesis"])
    sources = list_sources(project_id, include_pages=True)

    system_prompt = (
        "Bạn là Giám đốc Dự án & Trưởng ban Đề cương (Project Manager) của một công ty nghiên cứu học thuật. "
        "Nhiệm vụ của bạn là thiết kế sườn bài (Outline) logic, chặt chẽ, đúng chuẩn thể thức báo cáo/luận văn tiếng Việt."
    )

    sample_src = None
    if use_sample and project.get("detected_sample_source_id"):
        sample_src = get_source(int(project["detected_sample_source_id"]), include_pages=True)

    if use_sample and sample_src:
        add_log(
            project_id,
            1,
            "Trưởng phòng Đề cương",
            f"Đang trích xuất sườn bài mẫu từ '{sample_src['filename']}' và chuyển hóa sang đề tài mới...",
        )
        headings_text = "\n".join(
            f"- [Cấp {h.get('level', 1)}] {h.get('number', '')} {h.get('title', '')}".strip()
            for h in (sample_src.get("headings") or [])[:60]
        )
        first_pages = "\n\n".join(p["text"][:2000] for p in (sample_src.get("pages") or [])[:3])

        # Lưu style_meta của bài mẫu vào dự án nếu có
        if sample_src.get("style_meta"):
            update_project(project_id, template_style=sample_src["style_meta"])

        # Nếu người dùng không yêu cầu lấy nội dung bài mẫu làm nguồn tham khảo thì tắt include_in_references
        update_source(
            sample_src["id"],
            include_in_references=bool(project.get("include_sample_as_source", False)),
        )

        prompt = f"""
ĐỀ TÀI MỚI CỦA NGƯỜI DÙNG: "{project['title']}"
LOẠI TÀI LIỆU: {doc_label}
MÔ TẢ / YÊU CẦU CHI TIẾT: {project['description'] or 'Không có ghi chú thêm'}
QUY MÔ MỤC TIÊU: {length_desc} (mỗi mục nhỏ khoảng {default_words} từ)

NGƯỜI DÙNG ĐÃ CHỌN LÀM THEO SƯỜN BÀI CỦA BÀI MẪU: "{sample_src['filename']}"
Các tiêu đề phát hiện trong bài mẫu:
{headings_text or '(Xem nội dung trích xuất bên dưới)'}

Nội dung đầu bài mẫu (để tham chiếu bố cục/mục lục):
{first_pages[:4500]}

NHIỆM VỤ:
1. Giữ ĐÚNG khung bố cục, số lượng chương/phần và phong cách chia mục của bài mẫu trên (không sao chép mục Tài liệu tham khảo hay Phụ lục vào danh sách chương viết nội dung).
2. Chuyển hóa tên từng chương và từng mục con sang nội dung của ĐỀ TÀI MỚI ("{project['title']}"), đảm bảo tự nhiên, chuẩn xác.
3. Ở trường `notes` của mỗi mục, ghi rõ định hướng các ý cụ thể cần phân tích cho đề tài mới.
{f'YÊU CẦU BỔ SUNG TỪ NGƯỜI DÙNG: {custom_instruction}' if custom_instruction else ''}
"""
    else:
        add_log(
            project_id,
            1,
            "Trưởng phòng Đề cương",
            f"Đang thiết kế sườn bài chuẩn cho đề tài '{project['title']}' ({length_desc})...",
        )
        uploaded_summaries = []
        for s in sources:
            if s.get("is_sample_candidate") and not project.get("include_sample_as_source"):
                continue
            snippet = (s.get("pages") or [{"text": ""}])[0]["text"][:600].replace("\n", " ")
            uploaded_summaries.append(f"- [{s['cite_key']}] {s['title']} ({s['filename']}): {snippet}")
        docs_context = "\n".join(uploaded_summaries) if uploaded_summaries else "Chưa có tài liệu tải lên (sẽ tự động thu thập ở Phòng 2)."

        prompt = f"""
ĐỀ TÀI: "{project['title']}"
LOẠI TÀI LIỆU: {doc_label}
YÊU CẦU CHI TIẾT: {project['description'] or 'Trình bày toàn diện cơ sở lý luận, phân tích thực trạng/nội dung trọng tâm và giải pháp/kết luận.'}
QUY MÔ MỤC TIÊU: {length_desc} (khoảng {rec_chapters} chương nội dung chính + Mở đầu + Kết luận, mỗi mục con khoảng {default_words} từ).

TỔNG QUAN TÀI LIỆU HIỆN CÓ:
{docs_context}

NHIỆM VỤ:
Thiết kế một sườn bài (Outline) chuẩn mực gồm:
- Phần MỞ ĐẦU (number="MỞ ĐẦU", title="Lý do chọn đề tài, mục tiêu và phạm vi nghiên cứu", có thể không chia mục con hoặc chia 2 mục ngắn).
- Khoảng {rec_chapters} chương nội dung chính (number="CHƯƠNG 1", "CHƯƠNG 2"...), mỗi chương có từ 2 đến 4 mục con đánh số '1.1', '1.2'... (KHÔNG tạo chương Tài liệu tham khảo vì Phòng 5 sẽ tự động trích xuất ở cuối báo cáo).
- Phần KẾT LUẬN (number="KẾT LUẬN", title="Kết luận và kiến nghị", để `sections` rỗng để viết tổng kết mạch lạc).
{f'YÊU CẦU CHỈNH SỬA THÊM: {custom_instruction}' if custom_instruction else ''}
"""

    result = llm.generate_structured(
        prompt=prompt,
        schema_model=GeneratedOutlineSchema,
        system_instruction=system_prompt,
        tier="fast",
        temperature=0.25,
    )

    outline_dicts = [ch.model_dump() for ch in result.chapters]
    update_project(project_id, outline=outline_dicts)
    sync_sections_from_outline(project_id, outline_dicts)

    total_secs = sum(max(len(ch.get("sections") or []), 1) for ch in outline_dicts)
    add_log(
        project_id,
        1,
        "Trưởng phòng Đề cương",
        f"Đã hoàn thành dự thảo sườn bài gồm {len(outline_dicts)} phần lớn ({total_secs} mục viết). Đang chờ bạn xem và bấm Xác nhận!",
        level="success",
    )
    return outline_dicts


def refine_outline_with_feedback(
    project_id: str,
    current_outline: list[dict[str, Any]],
    feedback: str,
    llm: LLMGateway,
) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    add_log(
        project_id,
        1,
        "Trưởng phòng Đề cương",
        f"Đang điều chỉnh sườn bài theo yêu cầu: '{feedback}'...",
    )
    import json

    prompt = f"""
ĐỀ TÀI: "{project['title']}"
SƯỜN BÀI HIỆN TẠI (JSON):
{json.dumps(current_outline, ensure_ascii=False, indent=2)}

YÊU CẦU CHỈNH SỬA CỦA NGƯỜI DÙNG:
"{feedback}"

Hãy cập nhật lại sườn bài đúng theo yêu cầu của người dùng, giữ nguyên các phần tốt không bị yêu cầu đổi, đánh số lại các mục cho chuẩn xác. Không đưa mục Tài liệu tham khảo vào sườn bài.
"""
    result = llm.generate_structured(
        prompt=prompt,
        schema_model=GeneratedOutlineSchema,
        system_instruction="Bạn là Trưởng phòng Đề cương học thuật. Hãy chỉnh sửa sườn bài chính xác theo chỉ đạo của người dùng.",
        tier="fast",
        temperature=0.2,
    )
    outline_dicts = [ch.model_dump() for ch in result.chapters]
    update_project(project_id, outline=outline_dicts)
    sync_sections_from_outline(project_id, outline_dicts)
    add_log(
        project_id,
        1,
        "Trưởng phòng Đề cương",
        "Đã cập nhật sườn bài mới theo yêu cầu của bạn.",
        level="success",
    )
    return outline_dicts
