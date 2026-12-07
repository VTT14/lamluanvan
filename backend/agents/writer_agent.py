"""Department 4: Academic Section Writer & Lead Synthesis Editor (supports atomic single-section execution)."""

from __future__ import annotations

import re
from typing import Any

from backend.agents.humanizer_agent import HUMANIZER_WRITING_RULES, humanize_section_text
from backend.database import (
    add_log,
    get_project,
    list_evidence_cards,
    list_sections,
    list_sources,
    update_section_by_key,
)
from backend.llm_gateway import LLMGateway


def _count_words(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def _strip_leading_duplicate_heading(text: str, section_title: str, section_key: str) -> str:
    lines = (text or "").strip().splitlines()
    if not lines:
        return ""
    first = lines[0].strip()
    if first.startswith("#"):
        cleaned = re.sub(r"^#+\s*", "", first).strip().lower()
        if section_title.lower() in cleaned or section_key.lower() in cleaned:
            return "\n".join(lines[1:]).strip()
    return "\n".join(lines).strip()


def write_single_section(
    project: dict[str, Any],
    sec: dict[str, Any],
    sec_index_1based: int,
    sections: list[dict[str, Any]],
    all_cards: list[dict[str, Any]],
    sources: dict[str, dict[str, Any]],
    previous_summary: str,
    llm: LLMGateway,
) -> str:
    project_id = project["id"]
    sec_key = sec["section_key"]
    sec_title = sec["section_title"]
    ch_prefix = sec["chapter_number"]

    outline_overview = "\n".join(
        f"- {s['section_key']} ({s['chapter_number']} - {s['chapter_title']}): {s['section_title']}"
        for s in sections
    )

    valid_cite_list = "\n".join(
        f"- [{ck}] {src['title']} ({', '.join(src.get('authors') or ['N.A.'])}, {src.get('year') or 'n.d.'})"
        for ck, src in sources.items()
    )

    direct_cards = [c for c in all_cards if c["section_key"] == sec_key]
    if len(direct_cards) < 2 and ch_prefix:
        ch_num_digits = re.findall(r"\d+", ch_prefix)
        prefix_match = f"{ch_num_digits[0]}." if ch_num_digits else ch_prefix
        sibling_cards = [
            c
            for c in all_cards
            if c["section_key"] != sec_key and c["section_key"].startswith(prefix_match)
        ]
        direct_cards = (direct_cards + sibling_cards[:4])[:8]

    is_intro_or_concl = any(
        kw in f"{ch_prefix} {sec_title}".upper()
        for kw in ("MỞ ĐẦU", "GIỚI THIỆU", "KẾT LUẬN", "KIẾN NGHỊ")
    )
    if is_intro_or_concl and len(direct_cards) < 4:
        direct_cards = (direct_cards + all_cards[:8])[:10]

    if direct_cards:
        evidence_block = "\n".join(
            f"  * [{c['cite_key']}] ({c['page_ref']}): {c['claim']}"
            + (f" | Số liệu: {c['data_points']}" if c.get("data_points") else "")
            + (f" | Trích gốc: \"{c['quote']}\"" if c.get("quote") else "")
            for c in direct_cards
        )
    else:
        evidence_block = "  (Mục này chưa có thẻ số liệu riêng — hãy phân tích lập luận học thuật chặt chẽ và chỉ trích dẫn mã [SRC-xx] nếu khớp với danh sách nguồn hợp lệ bên dưới)."

    add_log(
        project_id,
        4,
        "Phòng Biên tập Nội dung",
        f"Đang viết mục ({sec_index_1based}/{len(sections)}): {sec_key} - {sec_title}...",
    )
    update_section_by_key(project_id, sec_key, status="writing")

    prompt = f"""
ĐỀ TÀI BÁO CÁO / LUẬN VĂN: "{project['title']}"
BỐI CẢNH ĐỀ CƯƠNG TOÀN BÀI (để không viết trùng lặp sang mục khác):
{outline_overview}

MỤC HIỆN TẠI CẦN VIẾT:
- Chương/Phần: {sec['chapter_number']} - {sec['chapter_title']}
- Mã & Tiêu đề mục: {sec_key} - {sec_title}
- Chỉ dẫn nội dung cần đạt: {sec['notes'] or 'Phân tích sâu sắc, mạch lạc, có dẫn chứng rõ ràng.'}
- Độ dài mục tiêu: khoảng {sec['word_target']} từ.

{f'TÓM TẮT MẠCH VĂN MỤC LIỀN TRƯỚC (để chuyển ý mượt mà):\n{previous_summary}\n' if previous_summary else ''}
THẺ BẰNG CHỨNG & DỮ LIỆU ĐÃ BÓC TÁCH CHO MỤC NÀY:
{evidence_block}

DANH SÁCH MÃ TÀI LIỆU HỢP LỆ DUY NHẤT ĐƯỢC PHÉP TRÍCH DẪN:
{valid_cite_list or '(Không có nguồn tham khảo)'}

QUY TẮC BẮT BUỘC KHI VIẾT:
1. KHÔNG viết lại dòng tiêu đề của mục '{sec_key} {sec_title}' ở đầu bài (hệ thống chế bản sẽ tự động chèn tiêu đề chuẩn). Có thể dùng tiểu mục cấp 3 (`### ...`), danh sách gạch đầu dòng hoặc bảng Markdown (`| Cột 1 | Cột 2 |`) nếu giúp trình bày số liệu sáng sủa hơn.
2. Văn phong học thuật tiếng Việt chuẩn mực, khách quan, lập luận sắc bén, chia đoạn hợp lý, chuyển đoạn tự nhiên.
3. KHI TRÍCH DẪN NGUỒN: BẮT BUỘC đặt mã định danh chính xác dạng `[SRC-01]` hoặc `[SRC-01, SRC-02]` ngay cuối mệnh đề/câu sử dụng thông tin đó (trước dấu chấm câu).
4. TUYỆT ĐỐI KHÔNG tự bịa tên tác giả, năm xuất bản hay mã `[SRC-xx]` nằm ngoài danh sách hợp lệ ở trên.
{HUMANIZER_WRITING_RULES if project.get('humanize_enabled', True) else ''}
"""
    draft = llm.generate_text(
        prompt=prompt,
        system_instruction=(
            "Bạn là Chuyên gia Biên tập Luận văn & Báo cáo Nghiên cứu cấp cao. "
            "Bạn viết sâu sắc, mạch lạc, tự nhiên như học giả thật (không mang văn phong AI khuôn mẫu) "
            "và tuân thủ tuyệt đối kỷ luật trích dẫn nguồn [SRC-xx]."
        ),
        tier="deep",
        temperature=0.35,
    )

    cleaned_draft = _strip_leading_duplicate_heading(draft, sec_title, sec_key)
    if project.get("humanize_enabled", True):
        cleaned_draft, h_meta = humanize_section_text(
            content_md=cleaned_draft,
            section_title=sec_title,
            project_title=project["title"],
            llm=llm,
        )
        reduced = max(0, h_meta["before"]["total_tells"] - h_meta["after"]["total_tells"])
        if reduced > 0 and not h_meta.get("fallback_used"):
            add_log(
                project_id,
                4,
                "Humanizer (Khử văn AI)",
                f"Đã tinh chỉnh tự nhiên hóa mục {sec_key} (giảm {reduced} mẫu câu khuôn mẫu AI, bảo toàn 100% trích dẫn).",
            )

    wc = _count_words(cleaned_draft)
    update_section_by_key(
        project_id,
        sec_key,
        content_md=cleaned_draft,
        word_count=wc,
        status="written",
    )
    return cleaned_draft


def run_writer_department(project_id: str, llm: LLMGateway) -> list[dict[str, Any]]:
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    sections = list_sections(project_id)
    all_cards = list_evidence_cards(project_id)
    sources = {
        s["cite_key"]: s
        for s in list_sources(project_id, include_pages=False)
        if s.get("include_in_references", True)
    }

    add_log(
        project_id,
        4,
        "Phòng Biên tập Nội dung",
        f"Bắt đầu viết chuyên sâu từng mục ({len(sections)} mục) dựa trên kho thẻ bằng chứng...",
    )

    previous_summary = ""
    for idx, sec in enumerate(sections, start=1):
        cleaned = write_single_section(
            project=project,
            sec=sec,
            sec_index_1based=idx,
            sections=sections,
            all_cards=all_cards,
            sources=sources,
            previous_summary=previous_summary,
            llm=llm,
        )
        previous_summary = cleaned[-380:] if len(cleaned) > 380 else cleaned

    updated_sections = list_sections(project_id)
    total_words = sum(s["word_count"] for s in updated_sections)
    add_log(
        project_id,
        4,
        "Tổng Biên tập (Lead Editor)",
        f"Đã hoàn thành bản thảo toàn bộ {len(updated_sections)} mục với tổng cộng {total_words:,} từ!",
        level="success",
    )
    return updated_sections
