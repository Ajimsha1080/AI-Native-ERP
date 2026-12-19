"""Minimal pure-Python PDF 1.4 generator for invoices."""

from typing import Iterable, Tuple


def _escape_pdf_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
        .encode("latin-1", errors="replace")
        .decode("latin-1")
    )


def render_text_pdf(lines: Iterable[str]) -> bytes:
    """Render plain text lines onto a single-page US Letter PDF."""
    content_ops = ["BT", "/F1 11 Tf", "50 750 Td", "16 TL"]
    for idx, line in enumerate(lines):
        escaped = _escape_pdf_text(line)
        if idx == 0:
            content_ops.append(f"({escaped}) Tj")
        else:
            content_ops.append(f"T* ({escaped}) Tj")
    content_ops.append("ET")
    stream = "\n".join(content_ops).encode("latin-1")

    objects: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1")
        + stream
        + b"\nendstream endobj\n",
    ]

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    pdf.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(pdf)


def build_invoice_pdf(invoice, customer_name: str = "") -> bytes:
    """Build a PDF document for an Invoice ORM instance."""
    curr = (getattr(invoice, "currency", None) or "USD").upper()
    lines = [
        f"INVOICE {invoice.invoice_number}",
        f"Status: {getattr(invoice.status, 'value', invoice.status)}",
        f"Customer: {customer_name or str(invoice.customer_id or 'N/A')}",
        f"Issue Date: {invoice.issue_date}   Due Date: {invoice.due_date}",
        "-" * 72,
    ]
    for item in getattr(invoice, "lines", []) or []:
        lines.append(
            f"{item.description[:40]} | Qty: {item.quantity} | Price: {curr} {item.unit_price} | Tax: {item.tax_rate}% | Line: {curr} {item.line_total}"
        )
    lines.extend([
        "-" * 72,
        f"Tax Amount: {curr} {invoice.tax_amount}",
        f"Total Amount: {curr} {invoice.total_amount}",
    ])
    return render_text_pdf(lines)
