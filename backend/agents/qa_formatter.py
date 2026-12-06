"""Department 5: Citation Fact-Checker, Reference Compiler & Document Exporter."""

from __future__ import annotations

import re
from typing import Any

from backend.database import (
    EXPORTS_DIR,
    add_log,
    get_project,
    list_evidence_cards,
    list_sections,
    list_sources,
    update_project,
    update_section_by_key,
)
from backend.exporters.docx_builder import build_project_docx
from backend.exporters.pdf_builder import build_project_pdf

CITE_BRACKET_PATTERN = re.compile(r"\[([^\[\]]*SRC-\d+[^\[\]]*)\]")
SINGLE_SRC_PATTERN = re.compile(r"SRC-\d+")


def _short_author_apa(authors: list[str], is_vietnamese: bool = False) -> str:
    clean = [a.strip() for a in authors if a and a.strip()]
    if not clean:
        return "Tài liệu tham khảo"

    def _display(name: str) -> str:
        parts = name.split()
        if len(parts) <= 1:
            return name
        # Nếu là tên tiếng Việt có dấu (Họ đứng đầu) thì giữ nguyên Họ Tên để tránh gọi nhầm tên riêng
        if is_vietnamese or any(ord(ch) > 127 for ch in name):
            return name
        # Tên phương Tây "First Last" -> lấy "Last"
        if "," in name:
            return name.split(",")[0].strip()
        return parts[-1]

    if len(clean) == 1:
        return _display(clean[0])
    if len(clean) == 2:
        sep = " & "
        return f"{_display(clean[0])}{sep}{_display(clean[1])}"
    suffix = " và cs." if any(ord(c) > 127 for c in clean[0]) else " et al."
    return f"{_display(clean[0])}{suffix}"


def _format_reference_entry(
    src: dict[str, Any],
    style: str,
    number_idx: int,
) -> dict[str, Any]:
    authors = [a.strip() for a in (src.get("authors") or []) if a and a.strip()]
    authors_str = ", ".join(authors) if authors else (src.get("venue") or "Nguồn tài liệu")
    year = (src.get("year") or "n.d.").strip()
    title = (src.get("title") or src.get("filename") or "Tài liệu không tiêu đề").strip()
    venue = (src.get("venue") or "").strip()
    doi = (src.get("doi") or "").strip()
    url = (src.get("url") or "").strip()

    link_tail = ""
    if doi:
        link_tail = f" https://doi.org/{doi}"
    elif url:
        link_tail = f" {url}"

    if style == "ieee":
        formatted = f"[{number_idx}] {authors_str}, \"{title},\""
        if venue:
            formatted += f" {venue},"
        formatted += f" {year}.{link_tail}"
    elif style == "vn_moet":
        formatted = f"[{number_idx}] {authors_str} ({year}), {title}"
        if venue:
            formatted += f", {venue}"
        formatted += f".{link_tail}"
    else:  # apa7
        formatted = f"{authors_str} ({year}). {title}."
        if venue:
            formatted += f" {venue}."
        if link_tail:
            formatted += link_tail

    return {
        "number": number_idx,
        "cite_key": src["cite_key"],
        "authors": authors_str,
        "year": year,
        "title": title,
        "venue": venue,
        "doi": doi,
        "url": url,
        "formatted": formatted.strip(),
    }


def compile_citations_and_export(project_id: str, log_activity: bool = True) -> dict[str, Any]:
    """Audits all inline [SRC-xx] citations, compiles bibliography, and exports DOCX + PDF."""
    project = get_project(project_id)
    if not project:
        raise ValueError("Không tìm thấy dự án.")

    style = (project.get("citation_style") or "apa7").lower()
    sections = list_sections(project_id)
    sources_list = [s for s in list_sources(project_id, include_pages=False) if s.get("include_in_references", True)]
    sources_map = {s["cite_key"]: s for s in sources_list}
    evidence_cards = list_evidence_cards(project_id)

    if log_activity:
        add_log(
            project_id,
            5,
            "Phòng Kiểm duyệt (QA)",
            f"Đang đối chiếu trích dẫn toàn văn với {len(sources_map)} tài liệu gốc và {len(evidence_cards)} thẻ bằng chứng...",
        )

    appearance_order: list[str] = []
    invalid_tags_removed: list[str] = []
    total_valid_mentions = 0

    # Lượt 1: Quét thứ tự xuất hiện và phát hiện trích dẫn không hợp lệ
    for sec in sections:
        raw_md = sec.get("content_md") or ""
        for bracket_match in CITE_BRACKET_PATTERN.finditer(raw_md):
            inside = bracket_match.group(1)
            keys = SINGLE_SRC_PATTERN.findall(inside)
            for k in keys:
                if k in sources_map:
                    total_valid_mentions += 1
                    if k not in appearance_order:
                        appearance_order.append(k)
                else:
                    if k not in invalid_tags_removed:
                        invalid_tags_removed.append(k)

    # Sắp xếp danh mục Tài liệu tham khảo theo đúng chuẩn
    cited_sources = [sources_map[k] for k in appearance_order if k in sources_map]
    uncited_sources = [s for s in sources_list if s["cite_key"] not in appearance_order]
    # Đưa tất cả nguồn đã trích dẫn lên chính thức; nếu chưa có trích dẫn nào nhưng có tài liệu tham khảo thì liệt kê kho tham khảo
    bib_sources = cited_sources if cited_sources else uncited_sources

    if style == "ieee":
        ordered_bib_sources = bib_sources
    elif style == "vn_moet":
        # Chuẩn VN: Tiếng Việt xếp trước theo ABC, Tiếng Anh xếp sau theo ABC
        def _vn_sort_key(s: dict[str, Any]) -> tuple[int, str]:
            first_auth = (s.get("authors") or [s.get("title", "")])[0]
            is_vn = any(ord(ch) > 127 for ch in (first_auth + s.get("title", "")))
            return (0 if is_vn else 1, first_auth.lower())

        ordered_bib_sources = sorted(bib_sources, key=_vn_sort_key)
    else:  # apa7
        ordered_bib_sources = sorted(
            bib_sources,
            key=lambda s: ((s.get("authors") or [s.get("title", "")])[0]).lower(),
        )

    cite_key_to_num: dict[str, int] = {}
    bibliography: list[dict[str, Any]] = []
    for idx, src in enumerate(ordered_bib_sources, start=1):
        cite_key_to_num[src["cite_key"]] = idx
        bibliography.append(_format_reference_entry(src, style=style, number_idx=idx))

    # Lượt 2: Chuyển đổi [SRC-xx] trong từng mục sang chuẩn APA / IEEE / VN MOET
    def _replace_bracket(match: re.Match[str]) -> str:
        inside = match.group(1)
        keys = [k for k in SINGLE_SRC_PATTERN.findall(inside) if k in sources_map]
        if not keys:
            return ""
        # Khử trùng lặp trong cùng 1 ngoặc
        uniq_keys: list[str] = []
        for k in keys:
            if k not in uniq_keys:
                uniq_keys.append(k)

        if style in ("ieee", "vn_moet"):
            nums = sorted(cite_key_to_num[k] for k in uniq_keys if k in cite_key_to_num)
            if not nums:
                return ""
            return "[" + ", ".join(str(n) for n in nums) + "]"
        else:
            parts = []
            for k in uniq_keys:
                src = sources_map[k]
                yr = (src.get("year") or "n.d.").strip()
                parts.append(f"{_short_author_apa(src.get('authors') or [])}, {yr}")
            return "(" + "; ".join(parts) + ")"

    for sec in sections:
        raw_md = sec.get("content_md") or ""
        rendered = CITE_BRACKET_PATTERN.sub(_replace_bracket, raw_md)
        # Dọn khoảng trắng thừa trước dấu chấm/phẩy nếu có mã không hợp lệ bị lược bỏ
        rendered = re.sub(r"\s+([.,;:])", r"\1", rendered)
        wc = len(re.findall(r"\S+", rendered))
        update_section_by_key(
            project_id,
            sec["section_key"],
            rendered_md=rendered,
            word_count=wc,
            status="completed",
        )

    refreshed_sections = list_sections(project_id)
    total_words = sum(s["word_count"] for s in refreshed_sections)

    qa_report = {
        "total_words": total_words,
        "sections_count": len(refreshed_sections),
        "total_sources_available": len(sources_list),
        "unique_sources_cited": len(appearance_order),
        "verified_citation_mentions": total_valid_mentions,
        "evidence_cards_used": len(evidence_cards),
        "invalid_tags_blocked": invalid_tags_removed,
        "citation_style": style,
    }

    if invalid_tags_removed and log_activity:
        add_log(
            project_id,
            5,
            "Phòng Kiểm duyệt (QA)",
            f"Đã tự động chặn và loại bỏ {len(invalid_tags_removed)} mã trích dẫn không có trong kho gốc: {', '.join(invalid_tags_removed)}.",
            level="warn",
        )

    update_project(
        project_id,
        bibliography=bibliography,
        qa_report=qa_report,
    )

    if log_activity:
        add_log(
            project_id,
            5,
            "Phòng Chế bản & Xuất bản",
            "Đang dàn trang và kết xuất file Word (.docx) & PDF (.pdf) hoàn chỉnh...",
        )

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", project_id[:12])
    docx_out = EXPORTS_DIR / f"BaoCao_{safe_slug}.docx"
    pdf_out = EXPORTS_DIR / f"BaoCao_{safe_slug}.pdf"

    updated_project = get_project(project_id) or project
    build_project_docx(updated_project, refreshed_sections, bibliography, docx_out)
    build_project_pdf(updated_project, refreshed_sections, bibliography, pdf_out)

    update_project(
        project_id,
        docx_path=str(docx_out),
        pdf_path=str(pdf_out),
    )

    if log_activity:
        add_log(
            project_id,
            5,
            "Phòng Chế bản & Xuất bản",
            f"Hoàn tất kiểm duyệt ({total_valid_mentions} trích dẫn xác thực) & xuất bản thành công Word (.docx) và PDF (.pdf)!",
            level="success",
        )

    return get_project(project_id)  # type: ignore[return-value]
