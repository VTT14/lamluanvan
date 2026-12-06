"""Generates publication-ready Vietnamese Unicode PDF files using ReportLab + Windows TrueType fonts."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from backend.exporters.docx_builder import DOC_TYPE_TITLES

_FONT_REGISTERED = False
_FONT_FAMILY = "Helvetica"


def _ensure_vietnamese_fonts() -> str:
    global _FONT_REGISTERED, _FONT_FAMILY
    if _FONT_REGISTERED:
        return _FONT_FAMILY

    bundled_fonts = Path(__file__).resolve().parent.parent / "fonts"
    if (bundled_fonts / "Tinos-Regular.ttf").exists() and (bundled_fonts / "Tinos-Bold.ttf").exists():
        family = "VN_Tinos"
        pdfmetrics.registerFont(TTFont(family, str(bundled_fonts / "Tinos-Regular.ttf")))
        pdfmetrics.registerFont(TTFont(f"{family}-Bold", str(bundled_fonts / "Tinos-Bold.ttf")))
        pdfmetrics.registerFont(
            TTFont(
                f"{family}-Italic",
                str(bundled_fonts / ("Tinos-Italic.ttf" if (bundled_fonts / "Tinos-Italic.ttf").exists() else "Tinos-Regular.ttf")),
            )
        )
        pdfmetrics.registerFont(
            TTFont(
                f"{family}-BoldItalic",
                str(bundled_fonts / ("Tinos-BoldItalic.ttf" if (bundled_fonts / "Tinos-BoldItalic.ttf").exists() else "Tinos-Bold.ttf")),
            )
        )
        pdfmetrics.registerFontFamily(
            family,
            normal=family,
            bold=f"{family}-Bold",
            italic=f"{family}-Italic",
            boldItalic=f"{family}-BoldItalic",
        )
        _FONT_REGISTERED = True
        _FONT_FAMILY = family
        return _FONT_FAMILY

    win_fonts = Path("C:/Windows/Fonts")
    candidates = [
        ("VN_Times", "times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
        ("VN_Arial", "arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
    ]
    for family, reg, bd, it, bi in candidates:
        if (win_fonts / reg).exists() and (win_fonts / bd).exists():
            pdfmetrics.registerFont(TTFont(family, str(win_fonts / reg)))
            pdfmetrics.registerFont(TTFont(f"{family}-Bold", str(win_fonts / bd)))
            pdfmetrics.registerFont(
                TTFont(f"{family}-Italic", str(win_fonts / (it if (win_fonts / it).exists() else reg)))
            )
            pdfmetrics.registerFont(
                TTFont(f"{family}-BoldItalic", str(win_fonts / (bi if (win_fonts / bi).exists() else bd)))
            )
            pdfmetrics.registerFontFamily(
                family,
                normal=family,
                bold=f"{family}-Bold",
                italic=f"{family}-Italic",
                boldItalic=f"{family}-BoldItalic",
            )
            _FONT_REGISTERED = True
            _FONT_FAMILY = family
            return _FONT_FAMILY

    _FONT_REGISTERED = True
    return _FONT_FAMILY


def _md_inline_to_rl_xml(text: str) -> str:
    safe = xml_escape(text or "")
    safe = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", safe)
    safe = re.sub(r"\*([^*]+)\*", r"<i>\1</i>", safe)
    return safe


def _append_md_flowables(
    story: list[Any],
    md_text: str,
    styles: dict[str, ParagraphStyle],
    font_family: str,
) -> None:
    lines = (md_text or "").splitlines()
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped:
            idx += 1
            continue

        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            tbl_lines: list[str] = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                tbl_lines.append(lines[idx])
                idx += 1
            rows_raw: list[list[str]] = []
            for tl in tbl_lines:
                cells = [c.strip() for c in tl.strip().strip("|").split("|")]
                if all(re.match(r"^:?-{2,}:?$", c) for c in cells if c != ""):
                    continue
                if any(cells):
                    rows_raw.append(cells)
            if rows_raw:
                col_count = max(len(r) for r in rows_raw)
                avail_w = 16.0 * cm
                col_w = avail_w / col_count
                data_flow: list[list[Any]] = []
                for r_i, r_vals in enumerate(rows_raw):
                    row_cells = []
                    for c_i in range(col_count):
                        txt = r_vals[c_i] if c_i < len(r_vals) else ""
                        st = styles["tbl_hdr"] if r_i == 0 else styles["tbl_cell"]
                        row_cells.append(Paragraph(_md_inline_to_rl_xml(re.sub(r"\*+", "", txt) if r_i == 0 else txt), st))
                    data_flow.append(row_cells)
                tbl = Table(data_flow, colWidths=[col_w] * col_count, repeatRows=1)
                tbl.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A5F")),
                            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 5),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                        ]
                    )
                )
                story.append(Spacer(1, 4))
                story.append(tbl)
                story.append(Spacer(1, 8))
            continue

        m_h = re.match(r"^(#{2,4})\s+(.+)$", stripped)
        if m_h:
            story.append(Paragraph(_md_inline_to_rl_xml(m_h.group(2).strip()), styles["h3"]))
            idx += 1
            continue

        m_bul = re.match(r"^[-*•]\s+(.+)$", stripped)
        if m_bul:
            story.append(Paragraph(f"•  {_md_inline_to_rl_xml(m_bul.group(1).strip())}", styles["bullet"]))
            idx += 1
            continue

        m_num = re.match(r"^(\d+[.)])\s+(.+)$", stripped)
        if m_num:
            story.append(
                Paragraph(f"<b>{xml_escape(m_num.group(1))}</b> {_md_inline_to_rl_xml(m_num.group(2).strip())}", styles["bullet"])
            )
            idx += 1
            continue

        story.append(Paragraph(_md_inline_to_rl_xml(stripped), styles["body"]))
        idx += 1


def build_project_pdf(
    project: dict[str, Any],
    sections: list[dict[str, Any]],
    bibliography: list[dict[str, Any]],
    output_path: str | Path,
) -> Path:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    font_family = _ensure_vietnamese_fonts()

    style_cfg = project.get("template_style") or {}
    body_pt = float(style_cfg.get("font_size_pt") or 13.0)

    doc = SimpleDocTemplate(
        str(out),
        pagesize=A4,
        leftMargin=float(style_cfg.get("margin_left_cm") or 3.0) * cm,
        rightMargin=float(style_cfg.get("margin_right_cm") or 2.0) * cm,
        topMargin=float(style_cfg.get("margin_top_cm") or 2.0) * cm,
        bottomMargin=float(style_cfg.get("margin_bottom_cm") or 2.0) * cm,
        title=project["title"],
    )

    base = getSampleStyleSheet()["Normal"]
    styles = {
        "cover_inst": ParagraphStyle(
            "cover_inst", parent=base, fontName=f"{font_family}-Bold", fontSize=13, leading=18, alignment=TA_CENTER
        ),
        "cover_type": ParagraphStyle(
            "cover_type",
            parent=base,
            fontName=f"{font_family}-Bold",
            fontSize=14,
            leading=20,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#1E3A5F"),
        ),
        "cover_title": ParagraphStyle(
            "cover_title", parent=base, fontName=f"{font_family}-Bold", fontSize=18, leading=26, alignment=TA_CENTER
        ),
        "cover_meta": ParagraphStyle(
            "cover_meta", parent=base, fontName=f"{font_family}-Italic", fontSize=12.5, leading=18, alignment=TA_CENTER
        ),
        "h1": ParagraphStyle(
            "h1",
            parent=base,
            fontName=f"{font_family}-Bold",
            fontSize=body_pt + 2,
            leading=body_pt + 8,
            alignment=TA_CENTER,
            spaceBefore=6,
            spaceAfter=14,
            textColor=colors.HexColor("#142D4C"),
            keepWithNext=True,
        ),
        "h2": ParagraphStyle(
            "h2",
            parent=base,
            fontName=f"{font_family}-Bold",
            fontSize=body_pt + 0.5,
            leading=body_pt + 6,
            alignment=TA_LEFT,
            spaceBefore=12,
            spaceAfter=6,
            textColor=colors.HexColor("#1E3A5F"),
            keepWithNext=True,
        ),
        "h3": ParagraphStyle(
            "h3",
            parent=base,
            fontName=f"{font_family}-BoldItalic",
            fontSize=body_pt,
            leading=body_pt + 5,
            alignment=TA_LEFT,
            spaceBefore=8,
            spaceAfter=4,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "body",
            parent=base,
            fontName=font_family,
            fontSize=body_pt,
            leading=body_pt * 1.45,
            alignment=TA_JUSTIFY,
            firstLineIndent=1.0 * cm,
            spaceAfter=6,
        ),
        "bullet": ParagraphStyle(
            "bullet",
            parent=base,
            fontName=font_family,
            fontSize=body_pt,
            leading=body_pt * 1.4,
            alignment=TA_JUSTIFY,
            leftIndent=0.7 * cm,
            spaceAfter=4,
        ),
        "toc_ch": ParagraphStyle(
            "toc_ch", parent=base, fontName=f"{font_family}-Bold", fontSize=12.5, leading=18, spaceBefore=5, spaceAfter=2
        ),
        "toc_sec": ParagraphStyle(
            "toc_sec", parent=base, fontName=font_family, fontSize=12, leading=16, leftIndent=0.8 * cm, spaceAfter=2
        ),
        "bib": ParagraphStyle(
            "bib",
            parent=base,
            fontName=font_family,
            fontSize=body_pt - 0.5,
            leading=(body_pt - 0.5) * 1.4,
            alignment=TA_JUSTIFY,
            leftIndent=1.0 * cm,
            firstLineIndent=-1.0 * cm,
            spaceAfter=6,
        ),
        "tbl_hdr": ParagraphStyle(
            "tbl_hdr",
            parent=base,
            fontName=f"{font_family}-Bold",
            fontSize=11,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.white,
        ),
        "tbl_cell": ParagraphStyle(
            "tbl_cell", parent=base, fontName=font_family, fontSize=11, leading=14, alignment=TA_LEFT
        ),
    }

    story: list[Any] = []

    # Trang bìa
    inst = (project.get("institution") or "BÁO CÁO NGHIÊN CỨU & TỔNG HỢP HỌC THUẬT").upper()
    story.append(Spacer(1, 1.2 * cm))
    story.append(Paragraph(xml_escape(inst), styles["cover_inst"]))
    story.append(Spacer(1, 2.5 * cm))
    doc_type_str = DOC_TYPE_TITLES.get(project.get("doc_type", "thesis"), DOC_TYPE_TITLES["thesis"])
    story.append(Paragraph(xml_escape(doc_type_str), styles["cover_type"]))
    story.append(Spacer(1, 0.8 * cm))
    story.append(Paragraph(xml_escape(project["title"].upper()), styles["cover_title"]))
    story.append(Spacer(1, 4.0 * cm))

    if project.get("author_name"):
        story.append(Paragraph(xml_escape(f"Người thực hiện: {project['author_name']}"), styles["cover_meta"]))
    style_labels = {"apa7": "APA 7th Edition", "ieee": "IEEE", "vn_moet": "Chuẩn Bộ GD&ĐT Việt Nam"}
    story.append(
        Paragraph(
            xml_escape(f"Chuẩn trích dẫn: {style_labels.get(project.get('citation_style', 'apa7'), 'APA 7')}"),
            styles["cover_meta"],
        )
    )
    story.append(Paragraph(xml_escape(f"Năm thực hiện: {datetime.now().year}"), styles["cover_meta"]))
    story.append(PageBreak())

    # Mục lục
    story.append(Paragraph("MỤC LỤC", styles["h1"]))
    seen_ch: set[str] = set()
    for sec in sections:
        ch_full = f"{sec['chapter_number']}: {sec['chapter_title']}".strip(": ")
        if ch_full and ch_full not in seen_ch:
            seen_ch.add(ch_full)
            story.append(Paragraph(xml_escape(ch_full.upper()), styles["toc_ch"]))
        if sec["level"] == 2 and sec["section_title"].strip().lower() != sec["chapter_title"].strip().lower():
            story.append(Paragraph(xml_escape(f"{sec['section_key']}. {sec['section_title']}"), styles["toc_sec"]))
    if bibliography:
        story.append(Paragraph("TÀI LIỆU THAM KHẢO", styles["toc_ch"]))
    story.append(PageBreak())

    # Nội dung chính
    emitted_ch: set[str] = set()
    for s_idx, sec in enumerate(sections):
        ch_num = (sec.get("chapter_number") or "").strip()
        ch_title = (sec.get("chapter_title") or "").strip()
        ch_key = f"{ch_num}|{ch_title}"
        if ch_key not in emitted_ch:
            if s_idx > 0:
                story.append(PageBreak())
            emitted_ch.add(ch_key)
            ch_display = (
                f"{ch_num.upper()}: {ch_title.upper()}"
                if (ch_num and ch_num.upper() != ch_title.upper())
                else (ch_title or ch_num).upper()
            )
            story.append(Paragraph(xml_escape(ch_display), styles["h1"]))

        if sec["level"] == 2 and sec["section_title"].strip().lower() != ch_title.lower():
            story.append(Paragraph(xml_escape(f"{sec['section_key']}. {sec['section_title']}"), styles["h2"]))

        body_md = sec.get("rendered_md") or sec.get("content_md") or ""
        _append_md_flowables(story, body_md, styles, font_family)

    # Tài liệu tham khảo
    if bibliography:
        story.append(PageBreak())
        story.append(Paragraph("TÀI LIỆU THAM KHẢO", styles["h1"]))
        for entry in bibliography:
            story.append(Paragraph(xml_escape(entry["formatted"]), styles["bib"]))

    def _draw_page_num(canvas: Any, doc_obj: Any) -> None:
        if canvas.getPageNumber() <= 1:
            return
        canvas.saveState()
        canvas.setFont(font_family, 10.5)
        canvas.setFillColor(colors.HexColor("#555555"))
        canvas.drawCentredString(A4[0] / 2.0, 1.1 * cm, f"Trang {canvas.getPageNumber() - 1}")
        canvas.restoreState()

    doc.build(story, onLaterPages=_draw_page_num)
    return out
