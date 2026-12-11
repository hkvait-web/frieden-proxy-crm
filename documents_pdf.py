"""Shared Frieden Proxy business-document layout.

Quotations, invoices, purchase orders and repair bills all use the layout from
the supplied quotation design: logo and company block, orange rule, document
title, boxed "Bill TO" and details panels, a four-column item table, a boxed
TOTAL and the Terms & Conditions list.
"""
from __future__ import annotations

import html
import os
from decimal import Decimal
from io import BytesIO

ORANGE = "#FF3300"        # titles and table headings in the supplied design
RULE = "#E97132"          # rule under the company header
FOOT_RULE = "#B53612"     # rule above the footer
HEAD_BG = "#EDF1F2"       # item-table heading background
INK = "#111111"

COMPANY_LINES = (
    "FRIEDEN PROXY (PVT) LTD",
    "No: 54/B, Ihala Bomiriya,",
    "Kaduwela.",
)
DEFAULT_BANK_LINE = "DFCC Bank | A/C No: 101001520548"

DEFAULT_TERMS = (
    ("Payment", "60% advance; balance as agreed."),
    ("Bank Details", DEFAULT_BANK_LINE),
    ("Invoice Disputes", "To be notified within 7 days."),
    ("Warranty", "Subject to manufacturer's terms."),
    ("Exclusions", "Physical damage, misuse and unauthorized modifications are not covered."),
    ("Additional Work", "Outside the agreed scope will be charged separately."),
)


def fmt_money(value) -> str:
    return f"{Decimal(str(value or 0)):,.2f}"


def fmt_qty(value) -> str:
    number = Decimal(str(value or 0))
    return f"{number:,.0f}" if number == number.to_integral_value() else f"{number:,.2f}"


def fmt_date(value) -> str:
    return value.strftime("%d-%b-%y") if value else ""


def render_document(*, title, doc_label, left_title, left_rows, right_rows, columns, items,
                    summary_rows, total, after_total_rows=(), terms=DEFAULT_TERMS,
                    extra_note=None, min_body_mm=92, static_dir=None):
    """Render one document and return the PDF bytes.

    left_rows  - up to three (label, value) pairs for the Bill TO box
    right_rows - up to four (label, value) pairs for the details box
    items      - rows of (description, qty, rate, amount) strings
    summary_rows / after_total_rows - (label, value) pairs
    total      - (label, value) shown in the boxed TOTAL
    """
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, KeepTogether, Paragraph, SimpleDocTemplate,
                                    Spacer, Table, TableStyle)

    static_dir = static_dir or os.path.join(os.path.dirname(__file__), "static")
    content_w = 182 * mm
    margin = 14 * mm
    black = colors.HexColor(INK)
    orange = colors.HexColor(ORANGE)

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=margin, rightMargin=margin, topMargin=10 * mm, bottomMargin=17 * mm,
        title=title, author="FRIEDEN PROXY (PVT) LTD",
    )
    base = getSampleStyleSheet()["Normal"]

    def style(name, **kw):
        defaults = dict(parent=base, fontName="Helvetica", fontSize=9, leading=11.2, textColor=black)
        defaults.update(kw)
        return ParagraphStyle(name=name, **defaults)

    s_body = style("body")
    s_bold = style("bold", fontName="Helvetica-Bold")
    s_company = style("company", fontSize=10, leading=12.6)
    s_title = style("title", fontName="Helvetica-Bold", fontSize=19, leading=22, textColor=orange, alignment=TA_RIGHT)
    s_box_head = style("boxhead", fontName="Helvetica-Bold", textColor=orange, alignment=TA_CENTER)
    s_head = style("thead", fontName="Helvetica-Bold", textColor=orange, alignment=TA_CENTER)
    s_right = style("right", alignment=TA_RIGHT)
    s_right_bold = style("rightbold", fontName="Helvetica-Bold", alignment=TA_RIGHT)
    s_total = style("total", fontName="Helvetica-Bold", fontSize=13, leading=15, textColor=orange, alignment=TA_CENTER)
    s_total_val = style("totalval", fontName="Helvetica-Bold", fontSize=11, leading=14, alignment=TA_RIGHT)
    s_terms_head = style("termshead", fontName="Helvetica-Bold", textColor=orange)
    s_term = style("term", fontSize=9, leading=13.2)

    def esc(value):
        return html.escape(str(value if value not in (None, "") else "")).replace("\n", "<br/>")

    def p(value, st=s_body):
        return Paragraph(esc(value), st)

    story = []

    # ---- company header -------------------------------------------------
    logo_path = os.path.join(static_dir, "frieden_proxy_doc_logo.png")
    logo = (Image(logo_path, width=60 * mm, height=27.5 * mm, hAlign="LEFT")
            if os.path.exists(logo_path) else p("FRIEDEN PROXY", s_bold))
    company = Paragraph(
        "<br/>".join(esc(line) for line in COMPANY_LINES)
        + "<br/><b>Reg.No:</b> PV 00381054<br/><b>Web:</b> friedenproxy.com<br/><b>Email:</b> info@friedenproxy.com",
        s_company,
    )
    header = Table([[logo, company]], colWidths=[108 * mm, 74 * mm])
    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LINEBELOW", (0, 0), (-1, -1), 1.4, colors.HexColor(RULE)),
    ]))
    story += [header, Spacer(1, 2 * mm), Paragraph(esc(doc_label), s_title), Spacer(1, 3 * mm)]

    # ---- Bill TO / details boxes ----------------------------------------
    def box(rows, head=None, label_w=26 * mm, value_w=None, bold_values=False, width=88 * mm):
        value_w = value_w or (width - label_w)
        data = []
        if head is not None:
            data.append([Paragraph(esc(head), s_box_head), ""])
        else:
            data.append(["", ""])
        for label, value in rows:
            data.append([p(label), p(value, s_bold if bold_values else s_body)])
        while len(data) < 5:
            data.append(["", ""])
        t = Table(data, colWidths=[label_w, value_w])
        cmds = [
            ("BOX", (0, 0), (-1, -1), 1.4, black), ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 1.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.2),
            ("SPAN", (0, 0), (1, 0)),
        ]
        t.setStyle(TableStyle(cmds))
        return t

    left_box = box(left_rows, head=left_title, label_w=27 * mm)
    right_box = box(right_rows, head=None, label_w=24 * mm, bold_values=True)
    meta = Table([[left_box, right_box]], colWidths=[93 * mm, 89 * mm])
    meta.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (0, 0), 5 * mm), ("RIGHTPADDING", (1, 0), (1, 0), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
    ]))
    story += [meta, Spacer(1, 6 * mm)]

    # ---- item table ------------------------------------------------------
    col_w = [88 * mm, 22 * mm, 32 * mm, 40 * mm]
    head_row = [Paragraph(esc(name), s_head) for name in columns]
    body = []
    for description, qty, rate, amount in items:
        body.append([p(description), p(qty, s_right), p(rate, s_right), p(amount, s_right)])
    sum_rows = [[ "", "", p(label, s_right), p(value, s_right_bold)] for label, value in summary_rows]

    def build_table(pad_height=None):
        rows = [head_row] + body
        heights = [None] * len(rows)
        if pad_height:
            rows.append(["", "", "", ""])
            heights.append(pad_height)
        first_sum = len(rows)
        rows += sum_rows
        heights += [None] * len(sum_rows)
        t = Table(rows, colWidths=col_w, rowHeights=heights, repeatRows=1)
        cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(HEAD_BG)),
            ("BOX", (0, 0), (-1, -1), 1.4, black), ("LINEBELOW", (0, 0), (-1, 0), 1.0, black),
            ("LINEAFTER", (0, 0), (2, -1), 1.4, black),
            ("VALIGN", (0, 0), (-1, -1), "TOP"), ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, 0), 4), ("BOTTOMPADDING", (0, 0), (-1, 0), 4),
        ]
        if sum_rows:
            cmds.append(("LINEABOVE", (0, first_sum), (-1, first_sum), 1.0, black))
        t.setStyle(TableStyle(cmds))
        return t

    table = build_table()
    _, natural_h = table.wrap(content_w, 10_000 * mm)
    target = min_body_mm * mm
    if natural_h < target:
        table = build_table(pad_height=target - natural_h)
    story.append(table)
    story.append(Spacer(1, 2 * mm))

    # ---- TOTAL box + after-total rows -----------------------------------
    closing = []
    total_box = Table([[Paragraph(esc(total[0]), s_total), p(total[1], s_total_val)]], colWidths=[40 * mm, 60 * mm], hAlign="RIGHT")
    total_box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.4, black), ("LINEAFTER", (0, 0), (0, 0), 1.4, black),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (1, 0), (1, 0), 6),
    ]))
    closing.append(total_box)
    if after_total_rows:
        rows = [[p(label, s_right), p(value, s_right_bold)] for label, value in after_total_rows]
        after = Table(rows, colWidths=[40 * mm, 60 * mm], hAlign="RIGHT")
        after.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 1.0, black), ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ]))
        closing += [Spacer(1, 1 * mm), after]
    closing += [Spacer(1, 3 * mm), Paragraph("TERMS &amp; CONDITIONS", s_terms_head), Spacer(1, 1.5 * mm)]
    for label, text in terms:
        closing.append(Paragraph(f"&nbsp;&nbsp;&nbsp;* <b>{esc(label)}:</b> {esc(text)}", s_term))
    if extra_note:
        closing += [Spacer(1, 1.5 * mm), Paragraph(esc(extra_note), s_term)]
    story.append(KeepTogether(closing))

    def decorate(canvas, _doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor(FOOT_RULE))
        canvas.setLineWidth(0.8)
        canvas.line(margin, 12.5 * mm, A4[0] - margin, 12.5 * mm)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.setFillColor(colors.HexColor("#E8420F"))
        canvas.drawCentredString(A4[0] / 2, 8 * mm, "FRIEDEN PROXY (PVT) LTD   |   friedenproxy.com   |   info@friedenproxy.com")
        canvas.restoreState()

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return buffer.getvalue()
