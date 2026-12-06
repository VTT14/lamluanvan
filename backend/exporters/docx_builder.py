"""Generates formatted academic/administrative Word (.docx) files with cover page, TOC, tables, and references."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

import docx
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor

DOC_TYPE_TITLES = {
    "thesis": "LUẬN VĂN / TIỂU LUẬN NGHIÊN CỨU",
    "research_report": "BÁO CÁO NGHIÊN CỨU KHOA HỌC",
    "business_report": "BÁO CÁO PHÂN TÍCH CHUYÊN ĐỀ",
}


def _set_run_font(run: Any, font_name: str, size_pt: float, bold: bool = False, italic: bool = False, color: RGBColor | None = None) -> None:
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.bold = bold
    run.italic = italic
    if color:
        run.font.color.rgb = color
    rPr = run._element.get_or_add_rPr()
    rFonts = rPr.get_or_add_rFonts()
    rFonts.set(qn("w:eastAsia"), font_name)
    rFonts.set(qn("w:ascii"), font_name)
    rFonts.set(qn("w:hAnsi"), font_name)


def _add_inline_formatted_runs(
    para: Any,
    text: str,
    font_name: str,
    size_pt: float,
    base_bold: bool = False,
    base_italic: bool = False,
) -> None:
    """Parses **bold** and *italic* segments in markdown text into Word runs."""
    tokens = re.split(r"(\*\*[^*]+\*\*|\*[^*]+\*)", text)
    for tok in tokens:
        if not tok:
            continue
        if tok.startswith("**") and tok.endswith("**") and len(tok) > 4:
            r = para.add_run(tok[2:-2])
            _set_run_font(r, font_name, size_pt, bold=True, italic=base_italic)
        elif tok.startswith("*") and tok.endswith("*") and len(tok) > 2:
            r = para.add_run(tok[1:-1])
            _set_run_font(r, font_name, size_pt, bold=base_bold, italic=True)
        else:
            r = para.add_run(tok)
            _set_run_font(r, font_name, size_pt, bold=base_bold, italic=base_italic)


def _add_page_number_footer(section: Any, font_name: str) -> None:
    footer = section.footer
    p = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_pre = p.add_run("Trang ")
    _set_run_font(run_pre, font_name, 11, color=RGBColor(90, 90, 90))

    fldSimple = OxmlElement("w:fldSimple")
    fldSimple.set(qn("w:instr"), "PAGE")
    p._p.append(fldSimple)


def _shade_cell(cell: Any, hex_color: str) -> None:
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shading)


def _render_markdown_table(doc: Any, table_lines: list[str], font_name: str, body_size: float) -> None:
    rows_data: list[list[str]] = []
    for ln in table_lines:
        stripped = ln.strip().strip("|")
        cells = [c.strip() for c in stripped.split("|")]
        if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c != ""):
            continue
        if any(cells):
            rows_data.append(cells)

    if not rows_data:
        return

    col_count = max(len(r) for r in rows_data)
    table = doc.add_table(rows=len(rows_data), cols=col_count)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER

    for r_idx, row_vals in enumerate(rows_data):
        for c_idx in range(col_count):
            val = row_vals[c_idx] if c_idx < len(row_vals) else ""
            cell = table.cell(r_idx, c_idx)
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(3)
            if r_idx == 0:
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                _shade_cell(cell, "1E3A5F")
                r = p.add_run(re.sub(r"\*+", "", val))
                _set_run_font(r, font_name, max(body_size - 1, 11), bold=True, color=RGBColor(255, 255, 255))
            else:
                p.alignment = WD_ALIGN_PARAGRAPH.LEFT
                if r_idx % 2 == 0:
                    _shade_cell(cell, "F4F7FA")
                _add_inline_formatted_runs(p, val, font_name, max(body_size - 1, 11))

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(4)


def _render_markdown_body(doc: Any, md_text: str, font_name: str, body_size: float) -> None:
    lines = (md_text or "").splitlines()
    idx = 0
    while idx < len(lines):
        raw_line = lines[idx]
        stripped = raw_line.strip()

        if not stripped:
            idx += 1
            continue

        # Bảng Markdown
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            tbl_buf: list[str] = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                tbl_buf.append(lines[idx])
                idx += 1
            _render_markdown_table(doc, tbl_buf, font_name, body_size)
            continue

        # Tiểu mục cấp 3 (### ...)
        m_h = re.match(r"^(#{2,4})\s+(.+)$", stripped)
        if m_h:
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.keep_with_next = True
            _add_inline_formatted_runs(p, m_h.group(2).strip(), font_name, body_size, base_bold=True, base_italic=True)
            idx += 1
            continue

        # Danh sách gạch đầu dòng
        m_bul = re.match(r"^[-*•]\s+(.+)$", stripped)
        if m_bul:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.left_indent = Cm(0.8)
            p.paragraph_format.first_line_indent = Cm(-0.4)
            p.paragraph_format.line_spacing = 1.35
            p.paragraph_format.space_after = Pt(4)
            r_dot = p.add_run("•  ")
            _set_run_font(r_dot, font_name, body_size, bold=True)
            _add_inline_formatted_runs(p, m_bul.group(1).strip(), font_name, body_size)
            idx += 1
            continue

        # Danh sách đánh số
        m_num = re.match(r"^(\d+[.)])\s+(.+)$", stripped)
        if m_num:
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.left_indent = Cm(0.8)
            p.paragraph_format.first_line_indent = Cm(-0.5)
            p.paragraph_format.line_spacing = 1.35
            p.paragraph_format.space_after = Pt(4)
            r_n = p.add_run(f"{m_num.group(1)} ")
            _set_run_font(r_n, font_name, body_size, bold=True)
            _add_inline_formatted_runs(p, m_num.group(2).strip(), font_name, body_size)
            idx += 1
            continue

        # Đoạn văn xuôi học thuật chuẩn (căn đều 2 bên, thụt đầu dòng 1.0 cm)
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.first_line_indent = Cm(1.0)
        p.paragraph_format.line_spacing = 1.35
        p.paragraph_format.space_after = Pt(6)
        _add_inline_formatted_runs(p, stripped, font_name, body_size)
        idx += 1


def build_project_docx(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    bibliography: list[dict[str, Any]],
    output_path: str | Path,
) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    style_cfg = project.get("template_style") or {}
    font_name = style_cfg.get("font_name") or "Times New Roman"
    body_size = float(style_cfg.get("font_size_pt") or 13.0)

    doc = docx.Document()

    # Thiết lập khổ giấy A4 & căn lề chuẩn luận văn Việt Nam (hoặc theo bài mẫu)
    page_sec = doc.sections[0]
    page_sec.page_width = Cm(21.0)
    page_sec.page_height = Cm(29.7)
    page_sec.top_margin = Cm(float(style_cfg.get("margin_top_cm") or 2.0))
    page_sec.bottom_margin = Cm(float(style_cfg.get("margin_bottom_cm") or 2.0))
    page_sec.left_margin = Cm(float(style_cfg.get("margin_left_cm") or 3.0))
    page_sec.right_margin = Cm(float(style_cfg.get("margin_right_cm") or 2.0))
    page_sec.different_first_page_header_footer = True
    _add_page_number_footer(page_sec, font_name)

    # ================= TRANG BÌA =================
    inst = (project.get("institution") or "BÁO CÁO NGHIÊN CỨU & TỔNG HỢP HỌC THUẬT").upper()
    p_inst = doc.add_paragraph()
    p_inst.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_inst.paragraph_format.space_before = Pt(18)
    p_inst.paragraph_format.space_after = Pt(6)
    _set_run_font(p_inst.add_run(inst), font_name, 13, bold=True)

    p_line = doc.add_paragraph()
    p_line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_line.paragraph_format.space_after = Pt(48)
    _set_run_font(p_line.add_run("───────────────────────────"), font_name, 12, color=RGBColor(30, 58, 95))

    doc_type_str = DOC_TYPE_TITLES.get(project.get("doc_type", "thesis"), DOC_TYPE_TITLES["thesis"])
    p_type = doc.add_paragraph()
    p_type.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_type.paragraph_format.space_before = Pt(36)
    p_type.paragraph_format.space_after = Pt(18)
    _set_run_font(p_type.add_run(doc_type_str), font_name, 14, bold=True, color=RGBColor(30, 58, 95))

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(12)
    p_title.paragraph_format.space_after = Pt(72)
    p_title.paragraph_format.line_spacing = 1.3
    _set_run_font(p_title.add_run(project["title"].upper()), font_name, 18, bold=True)

    meta_lines = []
    if project.get("author_name"):
        meta_lines.append(f"Người thực hiện: {project['author_name']}")
    style_labels = {"apa7": "APA 7th Edition", "ieee": "IEEE", "vn_moet": "Chuẩn Bộ GD&ĐT Việt Nam"}
    meta_lines.append(f"Chuẩn trích dẫn: {style_labels.get(project.get('citation_style', 'apa7'), 'APA 7')}")
    meta_lines.append(f"Năm thực hiện: {datetime.now().year}")

    for ml in meta_lines:
        pm = doc.add_paragraph()
        pm.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pm.paragraph_format.space_after = Pt(6)
        _set_run_font(pm.add_run(ml), font_name, 13, italic=True)

    doc.add_page_break()

    # ================= TRANG MỤC LỤC =================
    p_toc_hdr = doc.add_paragraph()
    p_toc_hdr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_toc_hdr.paragraph_format.space_before = Pt(6)
    p_toc_hdr.paragraph_format.space_after = Pt(16)
    _set_run_font(p_toc_hdr.add_run("MỤC LỤC"), font_name, 15, bold=True, color=RGBColor(30, 58, 95))

    seen_chapters_toc: set[str] = set()
    for sec in sections:
        ch_full = f"{sec['chapter_number']}: {sec['chapter_title']}".strip(": ")
        if ch_full and ch_full not in seen_chapters_toc:
            seen_chapters_toc.add(ch_full)
            pt = doc.add_paragraph()
            pt.paragraph_format.space_before = Pt(6)
            pt.paragraph_format.space_after = Pt(3)
            _set_run_font(pt.add_run(ch_full.upper()), font_name, 13, bold=True)

        if sec["level"] == 2 and sec["section_title"].strip().lower() != sec["chapter_title"].strip().lower():
            ps = doc.add_paragraph()
            ps.paragraph_format.left_indent = Cm(0.8)
            ps.paragraph_format.space_after = Pt(2)
            _set_run_font(ps.add_run(f"{sec['section_key']}. {sec['section_title']}"), font_name, 12.5)

    if bibliography:
        pr_toc = doc.add_paragraph()
        pr_toc.paragraph_format.space_before = Pt(8)
        _set_run_font(pr_toc.add_run("TÀI LIỆU THAM KHẢO"), font_name, 13, bold=True)

    doc.add_page_break()

    # ================= NỘI DUNG CÁC CHƯƠNG & MỤC =================
    emitted_chapters: set[str] = set()
    for s_idx, sec in enumerate(sections):
        ch_num = (sec.get("chapter_number") or "").strip()
        ch_title = (sec.get("chapter_title") or "").strip()
        ch_key = f"{ch_num}|{ch_title}"

        if ch_key not in emitted_chapters:
            if s_idx > 0:
                doc.add_page_break()
            emitted_chapters.add(ch_key)
            if ch_num and ch_num.upper() != ch_title.upper():
                ch_display = f"{ch_num.upper()}: {ch_title.upper()}"
            else:
                ch_display = (ch_title or ch_num).upper()

            p_ch = doc.add_paragraph(style="Heading 1")
            p_ch.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p_ch.paragraph_format.space_before = Pt(6)
            p_ch.paragraph_format.space_after = Pt(14)
            p_ch.paragraph_format.keep_with_next = True
            for r in p_ch.runs:
                r.text = ""
            r_ch = p_ch.add_run(ch_display)
            _set_run_font(r_ch, font_name, body_size + 2, bold=True, color=RGBColor(20, 45, 76))

        # Chèn tiêu đề mục con nếu là cấp 2
        if sec["level"] == 2 and sec["section_title"].strip().lower() != ch_title.lower():
            p_sec = doc.add_paragraph(style="Heading 2")
            p_sec.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p_sec.paragraph_format.space_before = Pt(12)
            p_sec.paragraph_format.space_after = Pt(6)
            p_sec.paragraph_format.keep_with_next = True
            r_sec = p_sec.add_run(f"{sec['section_key']}. {sec['section_title']}")
            _set_run_font(r_sec, font_name, body_size + 0.5, bold=True, color=RGBColor(30, 58, 95))

        body_md = sec.get("rendered_md") or sec.get("content_md") or ""
        _render_markdown_body(doc, body_md, font_name, body_size)

    # ================= DANH MỤC TÀI LIỆU THAM KHẢO =================
    if bibliography:
        doc.add_page_break()
        p_bib = doc.add_paragraph(style="Heading 1")
        p_bib.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p_bib.paragraph_format.space_before = Pt(6)
        p_bib.paragraph_format.space_after = Pt(16)
        r_bib = p_bib.add_run("TÀI LIỆU THAM KHẢO")
        _set_run_font(r_bib, font_name, body_size + 2, bold=True, color=RGBColor(20, 45, 76))

        for entry in bibliography:
            pb = doc.add_paragraph()
            pb.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            pb.paragraph_format.left_indent = Cm(1.0)
            pb.paragraph_format.first_line_indent = Cm(-1.0)
            pb.paragraph_format.line_spacing = 1.3
            pb.paragraph_format.space_after = Pt(6)
            rb = pb.add_run(entry["formatted"])
            _set_run_font(rb, font_name, body_size)

    doc.save(str(out))
    return out
