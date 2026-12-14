"""Department 3: Deep Reading & Evidence Card Extractor (supports atomic per-source execution)."""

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


def build_source_batches(src: dict[str, Any], batch_char_limit: int = 28000) -> list[str]:
    """Splits ALL pages of a source document into serverless-safe batches with zero page truncation."""
    pages = src.get("pages") or []
    if not pages:
        return []

    batches: list[str] = []
    current_batch: list[str] = []
    char_count = 0

    for p in pages:
        page_num = p.get("page", 1)
        raw_txt = (p.get("text") or "").strip()
        if not raw_txt:
            continue
        # Nếu 1 trang đơn lẻ quá dài (> batch_char_limit), cắt thành các đoạn con giữ nguyên nhãn [Trang X]
        chunks = [raw_txt[i : i + batch_char_limit] for i in range(0, len(raw_txt), batch_char_limit)]
        for ch_txt in chunks:
            segment = f"--- [Trang {page_num}] ---\n{ch_txt}"
            if current_batch and (char_count + len(segment) > batch_char_limit):
                batches.append("\n\n".join(current_batch))
                current_batch = [segment]
                char_count = len(segment)
            else:
                current_batch.append(segment)
                char_count += len(segment)

    if current_batch:
        batches.append("\n\n".join(current_batch))
    return batches


def extract_evidence_single_batch(
    project: dict[str, Any],
    src: dict[str, Any],
    sections: list[dict[str, Any]],
    batch_idx_1based: int,
    total_batches: int,
    batch_text: str,
    llm: LLMGateway,
) -> int:
    """Extracts evidence cards from ONE batch (1 LLM call per serverless step -> zero timeout & zero page limit)."""
    project_id = project["id"]
    valid_keys = {s["section_key"] for s in sections}
    default_key = sections[0]["section_key"] if sections else "1.1"
    sections_guide = "\n".join(
        f"- Mã '{s['section_key']}': [{s['chapter_number']} - {s['chapter_title']}] {s['section_title']} "
        f"(Định hướng: {s['notes'][:180]})"
        for s in sections
    )

    prompt = f"""
ĐỀ TÀI BÁO CÁO / LUẬN VĂN: "{project['title']}"

DANH SÁCH CÁC MỤC TRONG SƯỜN BÀI (chỉ gán `section_key` nằm trong danh sách mã dưới đây):
{sections_guide}

TÀI LIỆU ĐANG ĐỌC: [{src['cite_key']}] "{src['title']}" ({', '.join(src.get('authors') or [])}, {src.get('year') or 'n.d.'})
NỘI DUNG VĂN BẢN (Phần {batch_idx_1based}/{total_batches} — Đọc toàn văn 100% số trang):
{batch_text}

NHIỆM VỤ:
Đọc kỹ nội dung tài liệu trên và trích xuất từ 2 đến 10 Thẻ bằng chứng (`cards`) có giá trị cao nhất phục vụ trực tiếp cho các mục trong sườn bài.
- Ưu tiên các định nghĩa chuẩn, kết quả nghiên cứu thực nghiệm, số liệu thống kê, bảng biểu và nhận định chuyên môn sâu.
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
            return len(normalized_cards)
    except Exception as exc:
        add_log(
            project_id,
            3,
            "Phòng Đọc hiểu & Phân tích",
            f"Lưu ý khi bóc tách [{src['cite_key']}] phần {batch_idx_1based}/{total_batches}: {exc}",
            level="warn",
        )
    return 0


def extract_evidence_for_source(
    project: dict[str, Any],
    src: dict[str, Any],
    sections: list[dict[str, Any]],
    llm: LLMGateway,
) -> int:
    """Extracts evidence cards across ALL pages of a source document."""
    project_id = project["id"]
    is_pro = str((getattr(llm, "settings", None) or {}).get("pro_unlimited_mode", "true")).lower() in ("true", "1", "yes")
    batch_char_limit = 28000 if is_pro else 12000
    batches = build_source_batches(src, batch_char_limit=batch_char_limit)
    if not batches:
        return 0

    src_cards_count = 0
    for b_idx, batch_text in enumerate(batches, start=1):
        src_cards_count += extract_evidence_single_batch(
            project=project,
            src=src,
            sections=sections,
            batch_idx_1based=b_idx,
            total_batches=len(batches),
            batch_text=batch_text,
            llm=llm,
        )

    add_log(
        project_id,
        3,
        "Phòng Đọc hiểu & Phân tích",
        f"Đã đọc toàn văn [{src['cite_key']}] ({src['title'][:65]}) → rút ra {src_cards_count} thẻ thông tin.",
    )
    return src_cards_count


def run_analyst_department(project_id: str, llm: LLMGateway) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    sections = list_sections(project_id)
    sources = [s for s in list_sources(project_id, include_pages=True) if s.get("include_in_references", True)]
    clear_evidence(project_id)

    if not sources:
        return []

    total_extracted = 0
    for src in sources:
        total_extracted += extract_evidence_for_source(project, src, sections, llm)

    add_log(
        project_id,
        3,
        "Phòng Đọc hiểu & Phân tích",
        f"Hoàn tất phân tích chuyên sâu! Đã trích xuất tổng cộng {total_extracted} thẻ bằng chứng gắn nguồn chính xác.",
        level="success",
    )
    return list_evidence_cards(project_id)
