"""Auto-generate printable/fillable PDF Official Application Forms from drive fields."""

from __future__ import annotations

from fpdf import FPDF


def _ascii_safe(text: str) -> str:
    """Normalize text cleanly for standard Helvetica PDF fonts."""
    if not text:
        return ""
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u20b9": "Rs.",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode("latin-1", errors="replace").decode("latin-1")


class SocietyFormPDF(FPDF):
    def header(self):
        self.set_fill_color(24, 22, 22)
        self.rect(0, 0, 210, 28, "F")
        self.set_fill_color(250, 32, 68)
        self.rect(0, 28, 210, 1.8, "F")

        self.set_y(5.5)
        self.set_font("Helvetica", "B", 15)
        self.set_text_color(255, 255, 255)
        self.cell(0, 7, "TEACHER'S CO-OPERATIVE SOCIETY", ln=True, align="C")

        self.set_font("Helvetica", "", 9.5)
        self.set_text_color(230, 230, 230)
        self.cell(
            0,
            5.5,
            "Tq : Chikkanayakanahalli, Dist : Tumakuru, PIN : 572214  |  Official Member Application Form",
            ln=True,
            align="C",
        )
        self.ln(8)

    def footer(self):
        self.set_y(-13)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110, 110, 110)
        self.cell(
            0,
            6,
            f"Teacher's Co-operative Society, Chikkanayakanahalli - 572214   |   Page {self.page_no()}",
            align="C",
        )


def generate_application_pdf(drive: dict, fields: list[dict]) -> bytes:
    pdf = SocietyFormPDF(orientation="P", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    # Title & Drive Metadata Box
    pdf.set_y(34)
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_text_color(24, 22, 22)
    pdf.multi_cell(0, 7, _ascii_safe(drive.get("title", "Official Society Application")))

    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(70, 70, 70)
    meta_line = (
        f"Category: {_ascii_safe(drive.get('category', ''))}   |   "
        f"Deadline: {_ascii_safe(drive.get('deadline', ''))}   |   "
        f"Status: {_ascii_safe(drive.get('status', 'open').upper())}"
    )
    pdf.cell(0, 6, meta_line, ln=True)
    pdf.multi_cell(0, 5, f"Eligibility: {_ascii_safe(drive.get('eligibility', ''))}")
    pdf.ln(3)

    # Instructions banner
    pdf.set_fill_color(248, 248, 248)
    pdf.set_draw_color(210, 210, 210)
    pdf.set_font("Helvetica", "I", 8.5)
    pdf.set_text_color(60, 60, 60)
    pdf.multi_cell(
        0,
        5,
        "Instructions: Fill all fields below clearly in BLOCK LETTERS (or digitally), sign with Surety & Headmaster endorsement, and upload the completed scan on the website.",
        border=1,
        fill=True,
    )
    pdf.ln(4)

    # Fields & Placeholder Boxes
    for idx, f in enumerate(fields, start=1):
        label = _ascii_safe(f.get("label", f"Field {idx}"))
        req_mark = " *" if f.get("required", True) else ""
        placeholder = _ascii_safe(f.get("placeholder", ""))
        ftype = f.get("type", "text")
        options = f.get("options") or []
        if options and not placeholder:
            placeholder = "Options: " + " / ".join(_ascii_safe(str(o)) for o in options)

        box_h = 17 if ftype == "textarea" else 10
        needed = 6 + box_h + 4
        if pdf.get_y() + needed > 272:
            pdf.add_page()
            pdf.set_y(34)

        pdf.set_font("Helvetica", "B", 9.5)
        pdf.set_text_color(30, 30, 30)
        pdf.cell(0, 5.5, f"{idx}. {label}{req_mark}", ln=True)

        x = pdf.get_x()
        y = pdf.get_y()
        pdf.set_draw_color(160, 160, 160)
        pdf.set_fill_color(255, 255, 255)
        pdf.rect(x, y, 190, box_h)

        if placeholder:
            pdf.set_xy(x + 2.5, y + 1.5)
            pdf.set_font("Helvetica", "I", 8)
            pdf.set_text_color(155, 155, 155)
            pdf.multi_cell(185, 4, f"Hint: {placeholder}")

        pdf.set_xy(x, y + box_h + 3)

    # Declaration & Signatures
    if pdf.get_y() + 44 > 275:
        pdf.add_page()
        pdf.set_y(34)

    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.set_text_color(24, 22, 22)
    pdf.cell(0, 5.5, "Declaration by Applicant", ln=True)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(60, 60, 60)
    pdf.multi_cell(
        0,
        4.5,
        "I hereby declare that the particulars furnished above are true and correct to the best of my knowledge, and I agree to abide by the by-laws of the Teacher's Co-operative Society, Chikkanayakanahalli.",
    )
    pdf.ln(10)

    sig_y = pdf.get_y()
    pdf.set_draw_color(120, 120, 120)
    pdf.line(12, sig_y, 66, sig_y)
    pdf.line(78, sig_y, 134, sig_y)
    pdf.line(146, sig_y, 198, sig_y)

    pdf.set_font("Helvetica", "B", 8)
    pdf.set_text_color(40, 40, 40)
    pdf.set_xy(12, sig_y + 1.5)
    pdf.cell(54, 4, "Applicant Signature & Date", align="C")
    pdf.set_xy(78, sig_y + 1.5)
    pdf.cell(56, 4, "Surety Teacher Signature & KGID", align="C")
    pdf.set_xy(146, sig_y + 1.5)
    pdf.cell(52, 4, "Headmaster Seal & Signature", align="C")

    raw = pdf.output()
    return bytes(raw)
