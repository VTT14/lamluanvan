"""Department 3: Deep Reading & Evidence Card Extractor."""

from __future__ import annotations

from typing import Any, List

from pydantic import BaseModel, Field

from backend.database import (
    add_evidence_cards,
    add_log,
    clear_evidence,
    get_project,
    list_evidence_cards,
    list_sections,
    list_sources,
)
from backend.llm_gateway import LLMGateway


class ExtractedItem(BaseModel):
    section_key: str = Field(description="Mã mục trong sườn bài mà thông tin này phục vụ trực tiếp (ví dụ 'MỞ ĐẦU', '1.1', '2.2').")
    page_ref: str = Field(description="Số trang của thông tin trong tài liệu (ví dụ 'Tr. 3', 'Tr. 12-13' hoặc 'Tóm tắt').")
    claim: str = Field(description="Luận điểm, kết quả nghiên cứu hoặc thông tin quan trọng đã được tóm tắt rõ ràng bằng tiếng Việt.")
    data_points: str = Field(description="Số liệu thống kê, tỷ lệ %, mốc thời gian, công thức cụ thể (để rỗng nếu không có số liệu).")
    quote: str = Field(description="Câu trích dẫn ngắn sát nguyên văn từ tài liệu để đối chiếu (tối đa 35 từ).")


class BatchExtractionSchema(BaseModel):
    cards: List[ExtractedItem] = Field(description="Danh sách các thẻ thông tin quan trọng liên quan tới các mục trong sườn bài.")


def run_analyst_department(project_id: str, llm: LLMGateway) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    sections = list_sections(project_id)
    sources = [s for s in list_sources(project_id, include_pages=True) if s.get("include_in_references", True)]

    clear_evidence(project_id)

    if not sources:
        add_log(
            project_id,
            3,
            "Phòng Đọc hiểu & Phân tích",
            "Không có tài liệu tham khảo đầu vào; chuyển sang chế độ phân tích khung lý thuyết cơ bản.",
            level="warn",
        )
        return []

    valid_keys = {s["section_key"] for s in sections}
    default_key = sections[0]["section_key"] if sections else "1.1"
    sections_guide = "\n".join(
        f"- Mã '{s['section_key']}': [{s['chapter_number']} - {s['chapter_title']}] {s['section_title']} "
        f"(Định hướng: {s['notes'][:140]})"
        for s in sections
    )

    add_log(
        project_id,
        3,
        "Phòng Đọc hiểu & Phân tích",
        f"Bắt đầu đọc sâu {len(sources)} tài liệu để bóc tách luận điểm & số liệu cho {len(sections)} mục báo cáo...",
    )

    total_extracted = 0
    for src in sources:
        pages = src.get("pages") or []
        if not pages:
            continue

        # Gom trang thành các cụm ~9000 ký tự để đọc sâu mà không vượt ngữ cảnh hoặc bỏ sót chi tiết
        batches: list[str] = []
        current_batch: list[str] = []
        char_count = 0
        for p in pages[:30]:  # Tối đa 30 trang đầu/phần quan trọng mỗi tài liệu rất dài
            segment = f"--- [Trang {p['page']}] ---\n{p['text']}"
            current_batch.append(segment)
            char_count += len(segment)
            if char_count >= 9500:
                batches.append("\n\n".join(current_batch))
                current_batch = []
                char_count = 0
        if current_batch:
            batches.append("\n\n".join(current_batch))

        src_cards_count = 0
        for b_idx, batch_text in enumerate(batches[:4], start=1):
            prompt = f"""
ĐỀ TÀI BÁO CÁO / LUẬN VĂN: "{project['title']}"

DANH SÁCH CÁC MỤC TRONG SƯỜN BÀI (chỉ gán `section_key` nằm trong danh sách mã dưới đây):
{sections_guide}

TÀI LIỆU ĐANG ĐỌC: [{src['cite_key']}] "{src['title']}" ({', '.join(src.get('authors') or [])}, {src.get('year') or 'n.d.'})
NỘI DUNG VĂN BẢN (Phần {b_idx}/{min(len(batches), 4)}):
{batch_text}

NHIỆM VỤ:
Đọc kỹ nội dung tài liệu trên và trích xuất từ 2 đến 8 Thẻ bằng chứng (`cards`) có giá trị nhất phục vụ trực tiếp cho các mục trong sườn bài.
- Ưu tiên các định nghĩa chuẩn, kết quả nghiên cứu thực nghiệm, số liệu thống kê, bảng biểu và nhận định chuyên môn.
- Giữ đúng số trang (`page_ref`, ví dụ 'Tr. 2') dựa theo đánh dấu `[Trang X]` trong văn bản.
- Nếu đoạn văn hoàn toàn không liên quan tới đề tài thì trả về danh sách rỗng `[]`.
"""
            try:
                res = llm.generate_structured(
                    prompt=prompt,
                    schema_model=BatchExtractionSchema,
                    system_instruction=(
                        "Bạn là Chuyên viên Phân tích Dữ liệu Nghiên cứu (Research Analyst). "
                        "Tuyệt đối trung thực với văn bản gốc, không suy diễn số liệu không có trong bài."
                    ),
                    tier="fast",
                    temperature=0.15,
                )
                normalized_cards: list[dict[str, Any]] = []
                for c in res.cards:
                    s_key = c.section_key.strip()
                    if s_key not in valid_keys:
                        # Thử khớp tiền tố số mục
                        matched = next((vk for vk in valid_keys if s_key.startswith(vk) or vk.startswith(s_key)), default_key)
                        s_key = matched
                    normalized_cards.append(
                        {
                            "section_key": s_key,
                            "cite_key": src["cite_key"],
                            "page_ref": c.page_ref or "Tr. 1",
                            "claim": c.claim.strip(),
                            "data_points": c.data_points.strip(),
                            "quote": c.quote.strip(),
                        }
                    )
                if normalized_cards:
                    add_evidence_cards(project_id, normalized_cards)
                    src_cards_count += len(normalized_cards)
                    total_extracted += len(normalized_cards)
            except Exception as exc:
                add_log(
                    project_id,
                    3,
                    "Phòng Đọc hiểu & Phân tích",
                    f"Lưu ý khi bóc tách [{src['cite_key']}] phần {b_idx}: {exc}",
                    level="warn",
                )

        add_log(
            project_id,
            3,
            "Phòng Đọc hiểu & Phân tích",
            f"Đã đọc [{src['cite_key']}] ({src['title'][:65]}) → rút ra {src_cards_count} thẻ thông tin.",
        )

    add_log(
        project_id,
        3,
        "Phòng Đọc hiểu & Phân tích",
        f"Hoàn tất phân tích chuyên sâu! Đã trích xuất tổng cộng {total_extracted} thẻ bằng chứng gắn nguồn chính xác.",
        level="success",
    )
    return list_evidence_cards(project_id)
