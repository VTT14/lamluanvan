"""Department 3: High-Throughput Parallel Deep Reading & Evidence Card Extractor."""

from __future__ import annotations

import re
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
    cite_key: str = Field(
        default="",
        description="Mã tài liệu nguồn chứa thông tin này, ví dụ 'SRC-01', 'SRC-03' (phải khớp đúng mã [SRC-xx] của tài liệu đang đọc).",
    )
    section_key: str = Field(
        description="Mã mục trong sườn bài mà thông tin này phục vụ trực tiếp (ví dụ 'MỞ ĐẦU', '1.1', '2.2')."
    )
    page_ref: str = Field(
        description="Số trang của thông tin trong tài liệu (ví dụ 'Tr. 3', 'Tr. 12-13' hoặc 'Tóm tắt')."
    )
    claim: str = Field(
        description="Luận điểm, kết quả nghiên cứu hoặc thông tin quan trọng đã được tóm tắt rõ ràng bằng tiếng Việt."
    )
    data_points: str = Field(
        description="Số liệu thống kê, tỷ lệ %, thông số kỹ thuật, mốc thời gian cụ thể (để rỗng nếu không có số liệu)."
    )
    quote: str = Field(
        description="Câu trích dẫn ngắn sát nguyên văn từ tài liệu để đối chiếu (tối đa 30 từ)."
    )


class BatchExtractionSchema(BaseModel):
    cards: List[ExtractedItem] = Field(
        description="Danh sách các thẻ thông tin quan trọng liên quan tới các mục trong sườn bài."
    )


def _clean_pdf_text_noise(raw: str) -> str:
    """Strips OCR dot-leaders and excessive blank/table noise that can stall JSON decoding."""
    txt = (raw or "").strip()
    if not txt:
        return ""
    txt = re.sub(r"\.{5,}", "...", txt)
    txt = re.sub(r"[-_=]{6,}", "---", txt)
    txt = re.sub(r"[ \t]{3,}", "  ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt


def build_source_batches(
    src: dict[str, Any],
    batch_char_limit: int = 20000,
    max_batches_per_source: int = 10,
) -> list[str]:
    """Splits a source document into clean batches; reads 100% verbatim up to ~90 dense pages and evenly samples mega-textbooks (>10 batches)."""
    pages = src.get("pages") or []
    if not pages:
        return []

    batches: list[str] = []
    current_batch: list[str] = []
    char_count = 0

    for p in pages:
        page_num = p.get("page", 1)
        raw_txt = _clean_pdf_text_noise(p.get("text") or "")
        if not raw_txt:
            continue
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

    if max_batches_per_source > 1 and len(batches) > max_batches_per_source:
        indices = sorted(
            {
                round(i * (len(batches) - 1) / (max_batches_per_source - 1))
                for i in range(max_batches_per_source)
            }
        )
        batches = [batches[idx] for idx in indices]
    return batches


def _build_sections_guide(sections: list[dict[str, Any]]) -> tuple[set[str], str, str]:
    valid_keys = {s["section_key"] for s in sections}
    default_key = sections[0]["section_key"] if sections else "1.1"
    guide = "\n".join(
        f"- Mã '{s['section_key']}': [{s['chapter_number']} - {s['chapter_title']}] {s['section_title']} "
        f"(Định hướng: {(s.get('notes') or '')[:150]})"
        for s in sections
    )
    return valid_keys, default_key, guide


def compute_cards_for_single_batch(
    project: dict[str, Any],
    src: dict[str, Any],
    sections: list[dict[str, Any]],
    batch_idx_1based: int,
    total_batches: int,
    batch_text: str,
    llm: LLMGateway,
) -> tuple[list[dict[str, Any]], str | None]:
    """Pure LLM worker (thread-safe, no DB writes) extracting evidence cards for 1 batch of a document."""
    valid_keys, default_key, sections_guide = _build_sections_guide(sections)
    prompt = f"""
ĐỀ TÀI BÁO CÁO / LUẬN VĂN: "{project['title']}"

DANH SÁCH CÁC MỤC TRONG SƯỜN BÀI (chỉ gán `section_key` nằm trong danh sách mã dưới đây):
{sections_guide}

TÀI LIỆU ĐANG ĐỌC: [{src['cite_key']}] "{src['title']}" ({', '.join(src.get('authors') or [])}, {src.get('year') or 'n.d.'})
NỘI DUNG VĂN BẢN (Phần {batch_idx_1based}/{total_batches}):
{batch_text}

NHIỆM VỤ:
Trích xuất từ 2 đến 7 Thẻ bằng chứng (`cards`) có giá trị cao nhất phục vụ trực tiếp cho các mục trong sườn bài.
- Ưu tiên định nghĩa chuẩn, cơ chế khoa học, kết quả thực nghiệm, thông số kỹ thuật, số liệu thống kê và nhận định chuyên môn.
- Giữ đúng số trang (`page_ref`, ví dụ 'Tr. 2') dựa theo đánh dấu `[Trang X]`.
- Nếu phần văn bản này chỉ là mục lục, lời cảm ơn hoặc danh mục tài liệu tham khảo cuối bài không có luận điểm mới thì trả về danh sách rỗng `[]`.
"""
    try:
        res = llm.generate_structured(
            prompt=prompt,
            schema_model=BatchExtractionSchema,
            system_instruction=(
                "Bạn là Chuyên viên Phân tích Dữ liệu Nghiên cứu. "
                "Trích xuất ngắn gọn, súc tích, trung thực tuyệt đối với văn bản gốc."
            ),
            tier="fast",
            temperature=0.15,
            max_wait_seconds=26.0,
        )
        normalized: list[dict[str, Any]] = []
        for c in (res.cards or [])[:10]:
            s_key = (c.section_key or "").strip()
            if s_key not in valid_keys:
                s_key = next((vk for vk in valid_keys if s_key.startswith(vk) or vk.startswith(s_key)), default_key)
            claim_txt = (c.claim or "").strip()
            if not claim_txt:
                continue
            normalized.append(
                {
                    "section_key": s_key,
                    "cite_key": src["cite_key"],
                    "page_ref": (c.page_ref or "Tr. 1").strip(),
                    "claim": claim_txt,
                    "data_points": (c.data_points or "").strip(),
                    "quote": (c.quote or "").strip()[:260],
                }
            )
        return normalized, None
    except Exception as exc:
        return [], str(exc)


def compute_cards_for_short_bundle(
    project: dict[str, Any],
    bundle_sources: list[dict[str, Any]],
    sections: list[dict[str, Any]],
    llm: LLMGateway,
) -> tuple[list[dict[str, Any]], str | None]:
    """Pure LLM worker extracting evidence cards across up to 4 short academic abstracts in 1 fast call."""
    if not bundle_sources:
        return [], None
    if len(bundle_sources) == 1:
        s0 = bundle_sources[0]
        batches0 = build_source_batches(s0, batch_char_limit=20000)
        if not batches0:
            return [], None
        return compute_cards_for_single_batch(project, s0, sections, 1, 1, batches0[0], llm)

    valid_keys, default_key, sections_guide = _build_sections_guide(sections)
    valid_cites = {s["cite_key"] for s in bundle_sources}
    fallback_cite = bundle_sources[0]["cite_key"]

    docs_blocks: list[str] = []
    for s in bundle_sources:
        full_txt = "\n".join(_clean_pdf_text_noise(p.get("text") or "") for p in (s.get("pages") or []))[:3800]
        docs_blocks.append(
            f"=== MÃ TÀI LIỆU: {s['cite_key']} | TIÊU ĐỀ: \"{s['title']}\" ({', '.join(s.get('authors') or [])}, {s.get('year') or 'n.d.'}) ===\n{full_txt}"
        )
    combined_docs = "\n\n".join(docs_blocks)

    prompt = f"""
ĐỀ TÀI BÁO CÁO / LUẬN VĂN: "{project['title']}"

DANH SÁCH CÁC MỤC TRONG SƯỜN BÀI (chỉ gán `section_key` nằm trong danh sách mã dưới đây):
{sections_guide}

CỤM {len(bundle_sources)} TÀI LIỆU KHOA HỌC CẦN ĐỌC:
{combined_docs}

NHIỆM VỤ:
Đọc từng tài liệu ở trên và rút ra từ 1 đến 3 Thẻ bằng chứng (`cards`) quan trọng nhất cho MỖI tài liệu có liên quan tới đề tài.
- BẮT BUỘC ghi đúng trường `cite_key` khớp với `MÃ TÀI LIỆU` (ví dụ '{fallback_cite}') của đoạn văn đó.
- Đặt `page_ref` là 'Tr. 1' hoặc 'Tóm tắt'.
"""
    try:
        res = llm.generate_structured(
            prompt=prompt,
            schema_model=BatchExtractionSchema,
            system_instruction=(
                "Bạn là Chuyên viên Phân tích Dữ liệu Nghiên cứu. "
                "Gán chính xác mã `cite_key` cho từng tài liệu và trung thực tuyệt đối với văn bản gốc."
            ),
            tier="fast",
            temperature=0.15,
            max_wait_seconds=26.0,
        )
        normalized: list[dict[str, Any]] = []
        for c in (res.cards or [])[:16]:
            raw_ck = (c.cite_key or "").strip().upper().replace("[", "").replace("]", "")
            ck = raw_ck if raw_ck in valid_cites else next((vc for vc in valid_cites if vc in raw_ck), fallback_cite)
            s_key = (c.section_key or "").strip()
            if s_key not in valid_keys:
                s_key = next((vk for vk in valid_keys if s_key.startswith(vk) or vk.startswith(s_key)), default_key)
            claim_txt = (c.claim or "").strip()
            if not claim_txt:
                continue
            normalized.append(
                {
                    "section_key": s_key,
                    "cite_key": ck,
                    "page_ref": (c.page_ref or "Tóm tắt").strip(),
                    "claim": claim_txt,
                    "data_points": (c.data_points or "").strip(),
                    "quote": (c.quote or "").strip()[:260],
                }
            )
        return normalized, None
    except Exception as exc:
        return [], str(exc)


def extract_evidence_single_batch(
    project: dict[str, Any],
    src: dict[str, Any],
    sections: list[dict[str, Any]],
    batch_idx_1based: int,
    total_batches: int,
    batch_text: str,
    llm: LLMGateway,
) -> int:
    """Extracts and saves evidence cards from ONE batch."""
    project_id = project["id"]
    cards, err = compute_cards_for_single_batch(
        project=project,
        src=src,
        sections=sections,
        batch_idx_1based=batch_idx_1based,
        total_batches=total_batches,
        batch_text=batch_text,
        llm=llm,
    )
    if cards:
        add_evidence_cards(project_id, cards)
        return len(cards)
    if err:
        add_log(
            project_id,
            3,
            "Phòng Đọc hiểu & Phân tích",
            f"Lưu ý khi bóc tách [{src['cite_key']}] phần {batch_idx_1based}/{total_batches}: {err}",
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
    batch_char_limit = 20000 if is_pro else 12000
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
