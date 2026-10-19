"""Professional invoice PDF generation with reportlab."""
from __future__ import annotations

import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer, Table,
                                TableStyle)
from xml.sax.saxutils import escape as _esc

from backend import config


def _p(s) -> str:
    """Escape user-controlled text for reportlab Paragraph markup."""
    return _esc(str(s or ""))


def render_invoice_pdf(invoice: dict) -> bytes:
    """invoice: db.get_invoice() dict. Returns PDF bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm)
    styles = getSampleStyleSheet()
    title = styles["Title"]
    normal = styles["Normal"]
    small = styles["Normal"].clone("small")
    small.fontSize = 9
    small.leading = 12

    cust = invoice.get("customer") or {}
    elems = []

    # Header
    elems.append(Paragraph(_p(config.BUSINESS_NAME), title))
    elems.append(Paragraph(
        f"{_p(config.BUSINESS_ADDRESS)}<br/>{_p(config.BUSINESS_PHONE)} &nbsp; {_p(config.BUSINESS_EMAIL)}",
        small))
    elems.append(Spacer(1, 8 * mm))

    meta = [
        ["Invoice", _p(invoice["number"])],
        ["Date", _p((invoice.get("created_at") or "")[:10])],
        ["Bill to", _p(cust.get("name") or "WhatsApp customer")],
        ["Phone", _p(cust.get("phone") or invoice.get("wa_id", ""))],
    ]
    t = Table(meta, colWidths=[35 * mm, 120 * mm])
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elems.append(t)
    elems.append(Spacer(1, 6 * mm))

    # Line items
    data = [["#", "Description", "Qty", "Unit price", "Amount"]]
    cur = invoice.get("currency", "INR")
    for i, it in enumerate(invoice.get("items", []), 1):
        data.append([
            str(i),
            Paragraph(_p(it["description"]), normal),
            f'{it["qty"]:g}',
            f'{cur} {it["unit_price"]:,.2f}',
            f'{cur} {it["amount"]:,.2f}',
        ])
    data.append(["", "", "", "Subtotal",
                 f'{cur} {invoice.get("subtotal", 0):,.2f}'])
    data.append(["", "", "", "Total",
                 f'{cur} {invoice.get("total", 0):,.2f}'])
    lt = Table(data, colWidths=[10 * mm, 80 * mm, 18 * mm, 32 * mm, 35 * mm])
    lt.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (3, -2), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
        ("GRID", (0, 0), (-1, -2), 0.5, colors.grey),
        ("LINEABOVE", (3, -2), (-1, -1), 1, colors.black),
        ("ALIGN", (2, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    elems.append(lt)
    elems.append(Spacer(1, 10 * mm))
    elems.append(Paragraph(
        "Thank you for your business. Reply on WhatsApp for any changes.",
        small))
    elems.append(Paragraph(
        f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')} · WhatsApp Chat-to-Invoice",
        small))

    doc.build(elems)
    return buf.getvalue()
