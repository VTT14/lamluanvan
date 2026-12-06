"""Extracts text pages, headings, sample-report signals, and formatting styles from uploaded files."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import docx
from pypdf import PdfReader

HEADING_PATTERNS = [
    # CHƯƠNG 1: ... / PHẦN I. ... / CHAPTER 1 ...
    (1, re.compile(r"^\s*(?:CHƯƠNG|PHẦN|CHAPTER|PART)\s+([IVXLCDM\d]+)\s*[:.\-–]?\s*(.+)$", re.IGNORECASE)),
    # LỜI MỞ ĐẦU / MỞ ĐẦU / KẾT LUẬN / TÀI LIỆU THAM KHẢO / TÓM TẮT
    (
        1,
        re.compile(
            r"^\s*(LỜI MỞ ĐẦU|MỞ ĐẦU|GIỚI THIỆU|TỔNG QUAN|KẾT LUẬN(?: VÀ KIẾN NGHỊ)?|"
            r"KIẾN NGHỊ|TÀI LIỆU THAM KHẢO|DANH MỤC TÀI LIỆU THAM KHẢO|"
            r"ABSTRACT|INTRODUCTION|CONCLUSION|REFERENCES)\s*$",
            re.IGNORECASE,
        ),
    ),
    # 1.1.1 Tiêu đề cấp 3
    (3, re.compile(r"^\s*(\d+\.\d+\.\d+)\.?\s+([^\d].{2,140})$")),
    # 1.1 Tiêu đề cấp 2
    (2, re.compile(r"^\s*(\d+\.\d+)\.?\s+([^\d].{2,140})$")),
    # I. / II. / III. Tiêu đề lớn
    (1, re.compile(r"^\s*([IVX]{1,5})\.\s+(.{3,140})$")),
    # 1. Tiêu đề cấp 1 (chỉ nhận khi viết hoa chữ cái đầu và không kết thúc bằng dấu chấm câu dài)
    (1, re.compile(r"^\s*(\d{1,2})\.\s+([A-ZÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ].{3,110})$")),
]

TOC_DOT_LEADER = re.compile(r"\.{4,}\s*\d+\s*$")


def _clean_heading_line(line: str) -> str:
    cleaned = TOC_DOT_LEADER.sub("", line).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def detect_headings_from_lines(lines: list[str]) -> list[dict[str, Any]]:
    headings: list[dict[str, Any]] = []
    seen: set[str] = set()

    for raw_line in lines:
        line = _clean_heading_line(raw_line)
        if not line or len(line) > 160:
            continue
        # Bỏ qua câu văn thông thường có dấu chấm ở cuối
        if line.endswith((".", ";", ",")) and not line.upper().startswith(("CHƯƠNG", "PHẦN")):
            continue

        for level, pattern in HEADING_PATTERNS:
            m = pattern.match(line)
            if not m:
                continue
            groups = m.groups()
            if len(groups) == 2:
                num, title = groups[0].strip(), groups[1].strip()
            else:
                num, title = "", groups[0].strip()

            norm_key = f"{level}:{num}:{title.lower()}"
            if norm_key not in seen and len(title) >= 3:
                seen.add(norm_key)
                headings.append(
                    {
                        "level": level,
                        "number": num,
                        "title": title,
                        "raw": line,
                    }
                )
            break

    return headings


def evaluate_sample_report_candidate(
    filename: str,
    headings: list[dict[str, Any]],
    full_text_preview: str,
) -> tuple[bool, str]:
    """Determines if an uploaded document looks like a structured sample report/thesis."""
    reasons: list[str] = []
    fname_lower = filename.lower()
    preview_lower = full_text_preview[:15000].lower()

    filename_hints = ("mẫu", "mau", "template", "sample", "luận văn", "luan van", "báo cáo", "bao cao", "tiểu luận")
    has_name_hint = any(k in fname_lower for k in filename_hints)

    lvl1_count = sum(1 for h in headings if h["level"] == 1)
    lvl2_count = sum(1 for h in headings if h["level"] == 2)
    has_toc = "mục lục" in preview_lower or "table of contents" in preview_lower
    has_chapters = any(
        k in preview_lower for k in ("chương 1", "chương i", "phần 1", "lời mở đầu", "kết luận")
    )
    has_refs_section = "tài liệu tham khảo" in preview_lower or "references" in preview_lower

    score = 0
    if len(headings) >= 5 and (lvl1_count >= 2 or lvl2_count >= 3):
        score += 3
        reasons.append(f"có hệ thống {len(headings)} đề mục phân cấp rõ ràng")
    elif len(headings) >= 3:
        score += 1

    if has_toc:
        score += 2
        reasons.append("có phần Mục lục")
    if has_chapters:
        score += 2
        reasons.append("có bố cục Mở đầu / Chương / Kết luận")
    if has_refs_section:
        score += 1
        reasons.append("có mục Tài liệu tham khảo")
    if has_name_hint and len(headings) >= 3:
        score += 2
        reasons.append("tên file gợi ý tài liệu báo cáo/mẫu")

    is_candidate = score >= 4
    reason_str = "; ".join(reasons).capitalize() if reasons else ""
    return is_candidate, reason_str


def _parse_docx(path: Path) -> dict[str, Any]:
    doc = docx.Document(str(path))
    style_meta: dict[str, Any] = {}

    # Trích xuất thông số định dạng trang & font từ file DOCX mẫu
    try:
        if doc.sections:
            sec = doc.sections[0]
            if sec.top_margin:
                style_meta["margin_top_cm"] = round(sec.top_margin.cm, 2)
            if sec.bottom_margin:
                style_meta["margin_bottom_cm"] = round(sec.bottom_margin.cm, 2)
            if sec.left_margin:
                style_meta["margin_left_cm"] = round(sec.left_margin.cm, 2)
            if sec.right_margin:
                style_meta["margin_right_cm"] = round(sec.right_margin.cm, 2)
        normal_style = doc.styles["Normal"]
        if normal_style and normal_style.font:
            if normal_style.font.name:
                style_meta["font_name"] = normal_style.font.name
            if normal_style.font.size:
                style_meta["font_size_pt"] = round(normal_style.font.size.pt, 1)
    except Exception:
        pass

    blocks: list[str] = []
    explicit_headings: list[dict[str, Any]] = []
    all_lines: list[str] = []

    for para in doc.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        all_lines.append(txt)
        blocks.append(txt)
        sname = (para.style.name if para.style else "").lower()
        if sname.startswith("heading"):
            m_lvl = re.search(r"(\d+)", sname)
            lvl = int(m_lvl.group(1)) if m_lvl else 1
            if lvl <= 3:
                cleaned = _clean_heading_line(txt)
                m_num = re.match(r"^([IVXLCDM\d]+(?:\.\d+)*)\.?\s+(.+)$", cleaned)
                if m_num:
                    explicit_headings.append(
                        {"level": lvl, "number": m_num.group(1), "title": m_num.group(2), "raw": cleaned}
                    )
                else:
                    explicit_headings.append(
                        {"level": lvl, "number": "", "title": cleaned, "raw": cleaned}
                    )

    # Đọc bảng biểu chuyển sang Markdown để giữ số liệu
    for t_idx, table in enumerate(doc.tables, start=1):
        md_rows: list[str] = []
        for r_idx, row in enumerate(table.rows):
            cells = [re.sub(r"\s+", " ", c.text.strip()).replace("|", "/") for c in row.cells]
            if any(cells):
                md_rows.append("| " + " | ".join(cells) + " |")
                if r_idx == 0:
                    md_rows.append("| " + " | ".join(["---"] * len(cells)) + " |")
        if md_rows:
            blocks.append(f"\n[Bảng {t_idx}]\n" + "\n".join(md_rows))

    # Chia thành các trang logic (~2600 ký tự/phần) để đánh chiếu vị trí
    pages: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_len = 0
    page_no = 1
    for b in blocks:
        buf.append(b)
        buf_len += len(b)
        if buf_len >= 2600:
            pages.append({"page": page_no, "text": "\n\n".join(buf)})
            page_no += 1
            buf = []
            buf_len = 0
    if buf:
        pages.append({"page": page_no, "text": "\n\n".join(buf)})

    regex_headings = detect_headings_from_lines(all_lines)
    headings = explicit_headings if len(explicit_headings) >= len(regex_headings) else regex_headings

    title = path.stem
    try:
        if doc.core_properties.title and len(doc.core_properties.title.strip()) > 3:
            title = doc.core_properties.title.strip()
        elif all_lines:
            for line in all_lines[:8]:
                if 10 <= len(line) <= 180 and not line.upper().startswith(("BỘ ", "TRƯỜNG ", "CỘNG HÒA")):
                    title = line
                    break
    except Exception:
        pass

    authors = [doc.core_properties.author.strip()] if getattr(doc.core_properties, "author", "") else []
    full_preview = "\n".join(p["text"] for p in pages[:6])
    is_sample, sample_reason = evaluate_sample_report_candidate(path.name, headings, full_preview)

    return {
        "title": title,
        "authors": [a for a in authors if a],
        "year": "",
        "pages": pages,
        "headings": headings,
        "style_meta": style_meta,
        "is_sample_candidate": is_sample,
        "sample_reason": sample_reason,
    }


def _parse_pdf(path: Path) -> dict[str, Any]:
    reader = PdfReader(str(path))
    pages: list[dict[str, Any]] = []
    all_lines: list[str] = []

    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = (page.extract_text() or "").strip()
        except Exception:
            txt = ""
        if txt:
            pages.append({"page": idx, "text": txt})
            all_lines.extend(line.strip() for line in txt.splitlines() if line.strip())

    headings = detect_headings_from_lines(all_lines)
    meta = reader.metadata or {}
    title = ""
    authors: list[str] = []
    year = ""

    if getattr(meta, "title", None) and len(str(meta.title).strip()) > 4:
        title = str(meta.title).strip()
    if getattr(meta, "author", None) and len(str(meta.author).strip()) > 2:
        authors = [str(meta.author).strip()]
    if getattr(meta, "creation_date", None):
        m_yr = re.search(r"(19|20)\d{2}", str(meta.creation_date))
        if m_yr:
            year = m_yr.group(0)

    if not title:
        for line in all_lines[:10]:
            if 10 <= len(line) <= 180 and not line.upper().startswith(("BỘ ", "TRƯỜNG ", "CỘNG HÒA")):
                title = line
                break
    if not title:
        title = path.stem

    if not year and pages:
        m_yr = re.search(r"\b(20[0-2]\d|199\d)\b", pages[0]["text"][:1500])
        if m_yr:
            year = m_yr.group(1)

    full_preview = "\n".join(p["text"] for p in pages[:8])
    is_sample, sample_reason = evaluate_sample_report_candidate(path.name, headings, full_preview)

    return {
        "title": title,
        "authors": authors,
        "year": year,
        "pages": pages,
        "headings": headings,
        "style_meta": {},
        "is_sample_candidate": is_sample,
        "sample_reason": sample_reason,
    }


def _parse_text_or_md(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = [ln.rstrip() for ln in raw.splitlines()]
    md_headings: list[dict[str, Any]] = []
    for ln in lines:
        m = re.match(r"^(#{1,3})\s+(.+)$", ln.strip())
        if m:
            md_headings.append(
                {"level": len(m.group(1)), "number": "", "title": m.group(2).strip(), "raw": ln.strip()}
            )
    headings = md_headings if md_headings else detect_headings_from_lines(lines)

    pages: list[dict[str, Any]] = []
    chunk_size = 2800
    for i in range(0, max(len(raw), 1), chunk_size):
        chunk = raw[i : i + chunk_size].strip()
        if chunk:
            pages.append({"page": len(pages) + 1, "text": chunk})

    title = md_headings[0]["title"] if md_headings else path.stem
    is_sample, sample_reason = evaluate_sample_report_candidate(path.name, headings, raw[:12000])

    return {
        "title": title,
        "authors": [],
        "year": "",
        "pages": pages,
        "headings": headings,
        "style_meta": {},
        "is_sample_candidate": is_sample,
        "sample_reason": sample_reason,
    }


def parse_uploaded_file(file_path: str | Path, explicit_is_sample: bool = False) -> dict[str, Any]:
    path = Path(file_path)
    ext = path.suffix.lower()

    if ext == ".docx":
        parsed = _parse_docx(path)
    elif ext == ".pdf":
        parsed = _parse_pdf(path)
    else:
        parsed = _parse_text_or_md(path)

    if explicit_is_sample:
        parsed["is_sample_candidate"] = True
        if not parsed["sample_reason"]:
            parsed["sample_reason"] = "Được người dùng đánh dấu là bài báo cáo mẫu"

    return parsed
