"""Pure-Python, zero-dependency PDF 1.4 report generator.

Produces clean, printable A4 reports locally without external libraries or
network access, using standard Type1 Helvetica / Helvetica-Bold fonts.
"""

from datetime import date
from typing import Any, Optional

from services import format_duration

PAGE_WIDTH = 595.28   # A4 points
PAGE_HEIGHT = 841.89  # A4 points
MARGIN_X = 40.0
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN_X

# Brand palette (0..1 RGB) matching the black-white-royal-gold theme
BLACK = (0.067, 0.067, 0.067)
GOLD = (0.788, 0.643, 0.298)
GOLD_LIGHT = (0.969, 0.949, 0.894)
SURFACE = (0.961, 0.957, 0.941)
BORDER = (0.855, 0.843, 0.808)
TEXT_DARK = (0.08, 0.08, 0.08)
TEXT_MUTED = (0.42, 0.41, 0.38)
CRIMSON = (0.647, 0.114, 0.208)
SUCCESS = (0.149, 0.451, 0.302)
WHITE = (1.0, 1.0, 1.0)

_REPLACEMENTS = {
    "\u2014": "-",
    "\u2013": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2022": "*",
    "\u2026": "...",
    "\u00b7": "-",
}


def _pdf_text(text: Any) -> str:
    """Normalize and escape a string for safe inclusion in a PDF literal string."""
    s = str(text if text is not None else "")
    for src, dst in _REPLACEMENTS.items():
        s = s.replace(src, dst)
    s = s.encode("latin-1", errors="replace").decode("latin-1")
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _truncate(text: str, max_chars: int) -> str:
    clean = " ".join(str(text or "").split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 3)] + "..."


class _SimplePDFBuilder:
    """Minimal multi-page PDF 1.4 canvas using Helvetica and Helvetica-Bold."""

    def __init__(self) -> None:
        self.pages: list[list[str]] = []
        self._current: list[str] = []
        self.y = PAGE_HEIGHT - 40.0

    def new_page(self) -> None:
        self._current = []
        self.pages.append(self._current)
        self.y = PAGE_HEIGHT - 40.0

    def _rgb_fill(self, color: tuple[float, float, float]) -> None:
        self._current.append(f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} rg")

    def _rgb_stroke(self, color: tuple[float, float, float]) -> None:
        self._current.append(f"{color[0]:.3f} {color[1]:.3f} {color[2]:.3f} RG")

    def rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        fill: Optional[tuple[float, float, float]] = None,
        stroke: Optional[tuple[float, float, float]] = None,
        line_width: float = 0.6,
    ) -> None:
        self._current.append(f"{line_width:.2f} w")
        if fill is not None:
            self._rgb_fill(fill)
        if stroke is not None:
            self._rgb_stroke(stroke)
        op = "B" if (fill is not None and stroke is not None) else ("f" if fill is not None else "S")
        self._current.append(f"{x:.2f} {y:.2f} {w:.2f} {h:.2f} re {op}")

    def line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        color: tuple[float, float, float] = BORDER,
        line_width: float = 0.6,
    ) -> None:
        self._current.append(f"{line_width:.2f} w")
        self._rgb_stroke(color)
        self._current.append(f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def text(
        self,
        x: float,
        y: float,
        value: Any,
        size: float = 9.0,
        bold: bool = False,
        color: tuple[float, float, float] = TEXT_DARK,
    ) -> None:
        font = "/F2" if bold else "/F1"
        self._rgb_fill(color)
        self._current.append(
            f"BT {font} {size:.1f} Tf {x:.2f} {y:.2f} Td ({_pdf_text(value)}) Tj ET"
        )

    def finalize_bytes(self, footer_left: str) -> bytes:
        total_pages = len(self.pages)
        for idx, ops in enumerate(self.pages, start=1):
            self._current = ops
            self.line(MARGIN_X, 34.0, PAGE_WIDTH - MARGIN_X, 34.0, BORDER, 0.5)
            self.text(MARGIN_X, 22.0, footer_left, size=7.5, color=TEXT_MUTED)
            page_label = f"Page {idx} of {total_pages}"
            self.text(PAGE_WIDTH - MARGIN_X - len(page_label) * 4.0, 22.0, page_label, size=7.5, color=TEXT_MUTED)

        # Build numbered PDF objects:
        # 1 Catalog, 2 Pages, 3 F1 Helvetica, 4 F2 Helvetica-Bold, then (Page, Content) pairs
        objects: list[bytes] = []
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")

        page_obj_nums = [5 + i * 2 for i in range(total_pages)]
        kids = " ".join(f"{n} 0 R" for n in page_obj_nums)
        objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {total_pages} >>".encode("ascii"))
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

        for i, ops in enumerate(self.pages):
            content_num = 6 + i * 2
            stream = "\n".join(ops).encode("latin-1", errors="replace")
            page_dict = (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_WIDTH:.2f} {PAGE_HEIGHT:.2f}] "
                f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                f"/Contents {content_num} 0 R >>"
            ).encode("ascii")
            objects.append(page_dict)
            content_obj = (
                f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
                + stream
                + b"\nendstream"
            )
            objects.append(content_obj)

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for num, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out.extend(f"{num} 0 obj\n".encode("ascii"))
            out.extend(body)
            out.extend(b"\nendobj\n")

        xref_offset = len(out)
        out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
        out.extend(b"0000000000 65535 f \n")
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(out)


def generate_assignment_report_pdf(
    student_name: str,
    student_email: str,
    report_title: str,
    subject_filter_label: str,
    subjects_summary: list[dict[str, Any]],
    assignments: list[dict[str, Any]],
    stats: dict[str, Any],
    generated_on: Optional[date] = None,
) -> bytes:
    """Generate a multi-page A4 assignment report PDF and return raw bytes."""
    if generated_on is None:
        generated_on = date.today()
    today_str = generated_on.isoformat()

    pdf = _SimplePDFBuilder()

    def draw_header() -> None:
        pdf.new_page()
        # Black banner with royal gold bottom accent
        pdf.rect(0, PAGE_HEIGHT - 88, PAGE_WIDTH, 88, fill=BLACK)
        pdf.rect(0, PAGE_HEIGHT - 92, PAGE_WIDTH, 4, fill=GOLD)
        pdf.text(MARGIN_X, PAGE_HEIGHT - 36, "STUDENT ASSIGNMENT TRACKER", size=10, bold=True, color=GOLD)
        pdf.text(MARGIN_X, PAGE_HEIGHT - 58, _truncate(report_title, 58), size=17, bold=True, color=WHITE)
        pdf.text(
            MARGIN_X,
            PAGE_HEIGHT - 76,
            f"Generated on {today_str}  |  Scope: {_truncate(subject_filter_label, 52)}",
            size=8.5,
            color=(0.80, 0.79, 0.75),
        )
        pdf.y = PAGE_HEIGHT - 114

    def draw_assignment_table_header() -> None:
        pdf.rect(MARGIN_X, pdf.y - 20, CONTENT_WIDTH, 20, fill=BLACK)
        pdf.text(MARGIN_X + 6, pdf.y - 13.5, "Assignment Title", size=8, bold=True, color=WHITE)
        pdf.text(MARGIN_X + 206, pdf.y - 13.5, "Subject", size=8, bold=True, color=WHITE)
        pdf.text(MARGIN_X + 314, pdf.y - 13.5, "Due Date", size=8, bold=True, color=WHITE)
        pdf.text(MARGIN_X + 374, pdf.y - 13.5, "Priority", size=8, bold=True, color=WHITE)
        pdf.text(MARGIN_X + 424, pdf.y - 13.5, "Status", size=8, bold=True, color=WHITE)
        pdf.text(MARGIN_X + 478, pdf.y - 13.5, "Est.", size=8, bold=True, color=WHITE)
        pdf.y -= 20

    draw_header()

    # Student metadata box
    pdf.rect(MARGIN_X, pdf.y - 38, CONTENT_WIDTH, 38, fill=SURFACE, stroke=BORDER)
    pdf.text(MARGIN_X + 12, pdf.y - 15, "Student Name", size=7.5, bold=True, color=TEXT_MUTED)
    pdf.text(MARGIN_X + 12, pdf.y - 28, _truncate(student_name, 40), size=10, bold=True, color=TEXT_DARK)
    pdf.text(MARGIN_X + 260, pdf.y - 15, "Email Address", size=7.5, bold=True, color=TEXT_MUTED)
    pdf.text(MARGIN_X + 260, pdf.y - 28, _truncate(student_email, 42), size=9.5, color=TEXT_DARK)
    pdf.y -= 52

    # Summary KPI cards
    cards = [
        ("TOTAL", str(stats.get("total", 0)), TEXT_DARK),
        ("PENDING", str(stats.get("pending", 0)), TEXT_MUTED),
        ("IN PROGRESS", str(stats.get("in_progress", 0)), GOLD),
        ("COMPLETED", str(stats.get("completed", 0)), SUCCESS),
        ("OVERDUE", str(stats.get("overdue", 0)), CRIMSON),
    ]
    gap = 8.0
    card_w = (CONTENT_WIDTH - gap * 4) / 5.0
    card_h = 46.0
    for i, (label, val, accent) in enumerate(cards):
        cx = MARGIN_X + i * (card_w + gap)
        pdf.rect(cx, pdf.y - card_h, card_w, card_h, fill=WHITE, stroke=BORDER)
        pdf.rect(cx, pdf.y - 3.5, card_w, 3.5, fill=accent)
        pdf.text(cx + 8, pdf.y - 16, label, size=6.8, bold=True, color=TEXT_MUTED)
        pdf.text(cx + 8, pdf.y - 36, val, size=16, bold=True, color=accent if label in {"COMPLETED", "OVERDUE"} else TEXT_DARK)
    pdf.y -= card_h + 14

    # Completion progress bar
    pct = int(stats.get("completion_pct", 0))
    pdf.text(
        MARGIN_X,
        pdf.y,
        f"Overall Completion: {stats.get('completed', 0)} of {stats.get('total', 0)} assignments ({pct}%)",
        size=9,
        bold=True,
        color=TEXT_DARK,
    )
    focus_label = stats.get("focus_label", "0m")
    pdf.text(
        MARGIN_X + 340,
        pdf.y,
        f"Study Focus Logged: {focus_label}",
        size=8.5,
        color=TEXT_MUTED,
    )
    pdf.y -= 10
    pdf.rect(MARGIN_X, pdf.y - 7, CONTENT_WIDTH, 7, fill=SURFACE, stroke=BORDER)
    fill_w = max(0.0, min(CONTENT_WIDTH, CONTENT_WIDTH * pct / 100.0))
    if fill_w > 0:
        pdf.rect(MARGIN_X, pdf.y - 7, fill_w, 7, fill=SUCCESS)
    pdf.y -= 24

    # Subject-wise summary section
    if subjects_summary:
        pdf.text(MARGIN_X, pdf.y, "Subject-Wise Completion Summary", size=11, bold=True, color=TEXT_DARK)
        pdf.y -= 8
        pdf.rect(MARGIN_X, pdf.y - 18, CONTENT_WIDTH, 18, fill=SURFACE, stroke=BORDER)
        pdf.text(MARGIN_X + 6, pdf.y - 12, "Subject", size=8, bold=True, color=TEXT_MUTED)
        pdf.text(MARGIN_X + 230, pdf.y - 12, "Code", size=8, bold=True, color=TEXT_MUTED)
        pdf.text(MARGIN_X + 295, pdf.y - 12, "Total", size=8, bold=True, color=TEXT_MUTED)
        pdf.text(MARGIN_X + 345, pdf.y - 12, "Done", size=8, bold=True, color=TEXT_MUTED)
        pdf.text(MARGIN_X + 395, pdf.y - 12, "Overdue", size=8, bold=True, color=TEXT_MUTED)
        pdf.text(MARGIN_X + 455, pdf.y - 12, "Rate", size=8, bold=True, color=TEXT_MUTED)
        pdf.y -= 18

        for idx, s in enumerate(subjects_summary):
            if pdf.y < 80:
                draw_header()
            row_h = 17.0
            bg = WHITE if idx % 2 == 0 else (0.985, 0.984, 0.978)
            pdf.rect(MARGIN_X, pdf.y - row_h, CONTENT_WIDTH, row_h, fill=bg, stroke=BORDER, line_width=0.3)
            pdf.text(MARGIN_X + 6, pdf.y - 11.5, _truncate(s["subject_name"], 38), size=8.2)
            pdf.text(MARGIN_X + 230, pdf.y - 11.5, _truncate(s.get("subject_code") or "-", 12), size=8, color=TEXT_MUTED)
            pdf.text(MARGIN_X + 295, pdf.y - 11.5, str(s["total"]), size=8.2)
            pdf.text(MARGIN_X + 345, pdf.y - 11.5, str(s["completed"]), size=8.2, color=SUCCESS)
            ov = int(s.get("overdue", 0))
            pdf.text(MARGIN_X + 395, pdf.y - 11.5, str(ov), size=8.2, color=CRIMSON if ov > 0 else TEXT_MUTED)
            pdf.text(MARGIN_X + 455, pdf.y - 11.5, f"{s['completion_pct']}%", size=8.2, bold=True)
            pdf.y -= row_h
        pdf.y -= 18

    # Assignments detail table
    if pdf.y < 120:
        draw_header()
    pdf.text(MARGIN_X, pdf.y, f"Assignments ({len(assignments)})", size=11, bold=True, color=TEXT_DARK)
    pdf.y -= 8
    draw_assignment_table_header()

    if not assignments:
        pdf.rect(MARGIN_X, pdf.y - 26, CONTENT_WIDTH, 26, fill=WHITE, stroke=BORDER, line_width=0.4)
        pdf.text(MARGIN_X + 10, pdf.y - 16, "No assignments found for the selected report scope.", size=8.5, color=TEXT_MUTED)
        pdf.y -= 26
    else:
        for idx, item in enumerate(assignments):
            if pdf.y < 68:
                draw_header()
                draw_assignment_table_header()

            row_h = 19.0
            is_overdue = bool(item.get("is_overdue"))
            bg = (0.992, 0.949, 0.957) if is_overdue else (WHITE if idx % 2 == 0 else (0.985, 0.984, 0.978))
            pdf.rect(MARGIN_X, pdf.y - row_h, CONTENT_WIDTH, row_h, fill=bg, stroke=BORDER, line_width=0.3)

            title_color = CRIMSON if is_overdue else TEXT_DARK
            status_text = item["status"]
            status_color = SUCCESS if status_text == "Completed" else (CRIMSON if is_overdue else TEXT_DARK)
            prio_text = item["priority"]
            prio_color = CRIMSON if prio_text == "High" else (GOLD if prio_text == "Medium" else TEXT_MUTED)

            pdf.text(MARGIN_X + 6, pdf.y - 12.5, _truncate(item["title"], 34), size=8.0, bold=is_overdue, color=title_color)
            pdf.text(MARGIN_X + 206, pdf.y - 12.5, _truncate(item["subject_name"], 19), size=7.8, color=TEXT_MUTED)
            pdf.text(MARGIN_X + 314, pdf.y - 12.5, item["due_date"], size=7.8, color=CRIMSON if is_overdue else TEXT_DARK)
            pdf.text(MARGIN_X + 374, pdf.y - 12.5, prio_text, size=7.8, bold=True, color=prio_color)
            status_label = "Overdue" if is_overdue and status_text != "Completed" else status_text
            pdf.text(MARGIN_X + 424, pdf.y - 12.5, _truncate(status_label, 12), size=7.8, color=status_color)
            pdf.text(MARGIN_X + 478, pdf.y - 12.5, format_duration(item.get("estimated_minutes", 0)), size=7.8, color=TEXT_MUTED)
            pdf.y -= row_h

    return pdf.finalize_bytes("Student Assignment Tracker  |  Offline Local Report")
