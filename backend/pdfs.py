"""Quote and invoice PDFs in a trade's own colours, in a bold or a clean style.

Bold: a coloured header band and total box. Clean: a white page, light on printer ink.
Every colour goes through pdf_look, which makes sure text is always readable.
"""

import json
from datetime import timedelta
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from diary import due_day, to_uk
from quotes import (
    CUSTOMER_LINK_DAYS,
    deposit_asked,
    deposit_paid,
    invoice_label,
    left_to_pay,
    money,
    quote_label,
    reference,
    shown_name,
    uk_date,
)

DARK = colors.HexColor("#1a1a1a")
GREY = colors.HexColor("#666666")
# Used when a client hasn't chosen their own colour.
DEFAULT_ACCENT = "#b8975a"
# The bold style's header and total box, unless they choose their own colour.
DEFAULT_HEADER = "#1a1a1a"
# Quotes say how long they're valid: the same as the link the customer accepts them on.
QUOTE_VALID_DAYS = CUSTOMER_LINK_DAYS
PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 20 * mm
# reportlab keeps 6 points of padding inside the margins, so tables this wide line up with the text.
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN - 12
HEADER_HEIGHT = 42 * mm
# A logo's size at the top left of the header, and the white space round it.
LOGO_HEIGHT = 22 * mm
LOGO_MAX_WIDTH = 60 * mm
LOGO_PADDING = 3 * mm
# Kept clear on the right of the header for QUOTATION or INVOICE, the date and the reference.
HEADING_ROOM = 50 * mm

BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=10, leading=15, textColor=DARK)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=9, leading=13, textColor=GREY)
TITLE = ParagraphStyle("title", parent=BODY, fontName="Helvetica-Bold", fontSize=15, leading=20)


def luminance(colour):
    """Return how light a colour looks, from 0 (black) to 1 (white), the way screens measure it."""
    def channel(value):
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(colour.red) + 0.7152 * channel(colour.green) + 0.0722 * channel(colour.blue)


def contrast(first, second):
    """Return how well two colours stand apart: 1 is identical, 21 is black on white."""
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def mix(colour, other, amount):
    """Return colour moved amount of the way (0 to 1) towards other."""
    return colors.Color(*(a + (b - a) * amount for a, b in zip(
        (colour.red, colour.green, colour.blue), (other.red, other.green, other.blue))))


def readable_on(colour, background, minimum=3.0):
    """Return colour, darkened or lightened just enough to read on background.

    3 is the standard minimum for big, bold text like headings, so a pale yellow chosen
    as a brand colour still prints as readable text.
    """
    towards = colors.black if luminance(background) > 0.18 else colors.white
    for step in range(11):
        adjusted = mix(colour, towards, step / 10)
        if contrast(adjusted, background) >= minimum:
            return adjusted
    return towards


def pdf_look(details):
    """Return every colour a document uses, worked out from the trade's style and colours."""
    accent = colors.HexColor(details.brand_colour if details else DEFAULT_ACCENT)
    style = details.pdf_style if details else "bold"
    look = {"style": style, "accent": readable_on(accent, colors.white)}
    if style == "clean":
        tint = mix(accent, colors.white, 0.9)
        look.update(header=colors.white, on_header=DARK, name=look["accent"], heading=look["accent"],
                    box=tint, box_label=readable_on(accent, tint), box_text=DARK)
    else:
        header = colors.HexColor(details.header_colour if details else DEFAULT_HEADER)
        # White writing on a dark header, dark writing on a light one.
        on_header = colors.white if luminance(header) < 0.4 else DARK
        named = readable_on(accent, header)
        look.update(header=header, on_header=on_header, name=named, heading=named,
                    box=header, box_label=named, box_text=on_header)
    return look


def lines_of(text):
    """Return text with its new lines kept, safe for reportlab."""
    # escape() stops a name like "Smith & Sons" breaking reportlab's markup.
    return escape(text).replace("\n", "<br/>")


def fit_name(canvas, name, room):
    """Return the business name as one or two lines that fit in room, and the font size to use."""
    def fits(text, size):
        return canvas.stringWidth(text, "Helvetica-Bold", size) <= room

    for size in range(22, 15, -1):
        if fits(name, size):
            return [name], size
    words = name.split()
    # The split that makes the longer of the two lines as short as possible.
    best = min(
        ([" ".join(words[:i]), " ".join(words[i:])] for i in range(1, len(words))),
        key=lambda pair: max(canvas.stringWidth(line, "Helvetica-Bold", 10) for line in pair),
        default=[name],
    )
    for size in range(16, 9, -1):
        if all(fits(line, size) for line in best):
            return best, size
    return best, 10


def draw_page(canvas, doc, page):
    """Draw the header, the footer and, on drafts, a DRAFT mark."""
    top = PAGE_HEIGHT - HEADER_HEIGHT
    right = PAGE_WIDTH - MARGIN
    canvas.saveState()

    look = page["look"]
    if look["style"] == "clean":
        # A thin line in their colour under the header, instead of a block of ink.
        canvas.setStrokeColor(look["accent"])
        canvas.setLineWidth(1.5)
        canvas.line(MARGIN, top + 3 * mm, right, top + 3 * mm)
        canvas.setLineWidth(1)
    else:
        canvas.setFillColor(look["header"])
        canvas.rect(0, top, PAGE_WIDTH, HEADER_HEIGHT, stroke=0, fill=1)
    left = MARGIN
    if page.get("logo"):
        # The panel takes the logo's shape: wide for a wide logo, square for a square one.
        logo = ImageReader(BytesIO(page["logo"]))
        logo_width, logo_height = logo.getSize()
        height = LOGO_HEIGHT
        width = min(LOGO_MAX_WIDTH, height * logo_width / logo_height)
        if look["style"] != "clean":
            # On a white panel, so a dark logo still shows on a coloured header.
            canvas.setFillColor(colors.white)
            canvas.roundRect(MARGIN, top + 7 * mm, width + 2 * LOGO_PADDING, height + 2 * LOGO_PADDING,
                             2 * mm, stroke=0, fill=1)
        canvas.drawImage(logo, MARGIN + LOGO_PADDING, top + 7 * mm + LOGO_PADDING, width=width, height=height,
                         preserveAspectRatio=True, anchor="c", mask="auto")
        left = MARGIN + width + 2 * LOGO_PADDING + 6 * mm
    canvas.setFillColor(look["name"])
    # Long names shrink, then wrap onto two lines, so they never run into the heading on the right.
    room = right - HEADING_ROOM - left
    lines, size = fit_name(canvas, page["business_name"], room)
    canvas.setFont("Helvetica-Bold", size)
    if len(lines) == 1:
        canvas.drawString(left, top + 22 * mm, lines[0])
    else:
        canvas.drawString(left, top + 25 * mm, lines[0])
        canvas.drawString(left, top + 25 * mm - size * 1.15, lines[1])
    legal_size = 8
    while legal_size > 6 and canvas.stringWidth(page["legal_name"], "Helvetica", legal_size) > room:
        legal_size -= 0.5
    canvas.setFont("Helvetica", legal_size)
    canvas.drawString(left, top + (14 if len(lines) == 1 else 11) * mm, page["legal_name"])

    canvas.setFont("Helvetica-Bold", 12)
    canvas.setFillColor(look["heading"])
    canvas.drawRightString(right, top + 25 * mm, page["heading"])
    canvas.setFillColor(look["on_header"])
    canvas.setFont("Helvetica", 8.5)
    for number, line in enumerate(page["lines"]):
        canvas.drawRightString(right, top + (18 - number * 5) * mm, line)

    canvas.setStrokeColor(look["accent"])
    canvas.line(MARGIN, 18 * mm, right, 18 * mm)
    canvas.setFillColor(GREY)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(MARGIN, 13 * mm, page["business_name"])
    canvas.drawRightString(right, 13 * mm, f"Page {doc.page}")

    if page["draft"]:
        # Big, pale and tilted, so a draft can't be mistaken for the real thing.
        canvas.setFillColor(colors.HexColor("#e6e6e6"))
        canvas.setFont("Helvetica-Bold", 90)
        canvas.translate(PAGE_WIDTH / 2, PAGE_HEIGHT / 2 - 30 * mm)
        canvas.rotate(35)
        canvas.drawCentredString(0, 0, "DRAFT")
    canvas.restoreState()


def from_text(details):
    """Return who a document is from: name, address and, if there is one, contact."""
    text = f"{details.legal_name}\n{details.address}"
    return f"{text}\n{details.contact}" if details.contact else text


def section(heading, items, accent, style=BODY):
    """Return a heading in the accent colour with a paragraph for each item."""
    heading_style = ParagraphStyle("section", parent=BODY, fontName="Helvetica-Bold", textColor=accent)
    parts = [Paragraph(heading, heading_style), Spacer(1, 2 * mm)]
    for item in items:
        parts += [Paragraph(lines_of(item), style), Spacer(1, 1.5 * mm)]
    parts.append(Spacer(1, 3 * mm))
    return parts


def scope(heading, items, accent):
    """Return the work as a bulleted list under its heading."""
    bullet = ParagraphStyle("bullet", parent=BODY, leftIndent=5 * mm, bulletIndent=0)
    heading_style = ParagraphStyle("section", parent=BODY, fontName="Helvetica-Bold", textColor=accent)
    parts = [Paragraph(heading, heading_style), Spacer(1, 2 * mm)]
    for item in items:
        parts += [Paragraph(lines_of(item), bullet, bulletText="\u2022"), Spacer(1, 1 * mm)]
    parts.append(Spacer(1, 4 * mm))
    return parts


def breakdown_table(parts, accent):
    """Return the price of each part, as a table: item, quantity, price each and amount."""
    width = CONTENT_WIDTH
    head = ParagraphStyle("head", parent=SMALL, fontName="Helvetica-Bold", textColor=accent)
    right = ParagraphStyle("right", parent=BODY, alignment=2)
    right_head = ParagraphStyle("right_head", parent=head, alignment=2)
    rows = [[Paragraph("ITEM", head), Paragraph("QTY", right_head), Paragraph("PRICE", right_head),
             Paragraph("AMOUNT", right_head)]]
    for part in parts:
        rows.append([
            Paragraph(escape(part["item"].capitalize()), BODY),
            Paragraph(escape(part["quantity"]), right),
            Paragraph(money(part["unit_pence"]) if part["unit_pence"] is not None else "", right),
            Paragraph(money(part["pence"]), right),
        ])
    table = Table(rows, colWidths=[width * 0.52, width * 0.12, width * 0.18, width * 0.18])
    table.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, accent),
        ("LINEBELOW", (0, 1), (-1, -1), 0.3, colors.HexColor("#dddddd")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return [table, Spacer(1, 5 * mm)]


def sums_table(rows):
    """Return the sums that lead to the amount due, like the total and the deposit taken off it."""
    right = ParagraphStyle("right", parent=BODY, alignment=2)
    table = Table(
        [[Paragraph(escape(label), BODY), Paragraph(money(pence) if pence >= 0 else f"-{money(-pence)}", right)] for label, pence in rows],
        colWidths=[CONTENT_WIDTH * 0.75, CONTENT_WIDTH * 0.25],
    )
    table.setStyle(TableStyle([
        ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return [table, Spacer(1, 3 * mm)]


def price_parts(quote, details):
    """Return the parts of a quote's price to show, or [] if the trade only shows the total."""
    if not (details and details.show_breakdown and quote.breakdown):
        return []
    return json.loads(quote.breakdown)


def total_box(label, pence, note, look):
    """Return the box that shows the total: solid in the bold style, a light tint in the clean one."""
    width = CONTENT_WIDTH
    label_style = ParagraphStyle("label", parent=BODY, fontName="Helvetica-Bold", fontSize=11,
                                 textColor=look["box_label"])
    total_style = ParagraphStyle("total", parent=BODY, fontName="Helvetica-Bold", fontSize=20, leading=24,
                                 textColor=look["box_text"], alignment=2)  # 2 means right-aligned
    note_style = ParagraphStyle("note", parent=BODY, fontSize=9, textColor=look["box_text"])
    box = Table(
        [[Paragraph(label, label_style), Paragraph(money(pence), total_style)],
         [Paragraph(escape(note), note_style), ""]],
        colWidths=[width * 0.65, width * 0.35],
    )
    box.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), look["box"]),
        # In the clean style, a bar of their colour down the left edge.
        *([("LINEBEFORE", (0, 0), (0, -1), 4, look["accent"])] if look["style"] == "clean" else []),
        ("SPAN", (1, 0), (1, 1)),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8 * mm),
        ("TOPPADDING", (0, 0), (-1, 0), 5 * mm),
        ("BOTTOMPADDING", (0, 1), (-1, 1), 5 * mm),
    ]))
    return box


def make_quote_pdf(quote, business_name, lines=(), details=None):
    """Return the quote as a PDF, as bytes ready to send.

    details is the client's BusinessDetails, or None if they haven't been added.
    """
    look = pdf_look(details)
    accent = look["accent"]
    ref = quote_reference(quote, details.ref_letters if details else "Q")
    page = {
        "look": look,
        "business_name": business_name,
        "legal_name": details.legal_name if details else "",
        "heading": "QUOTATION",
        "logo": details.logo if details else None,
        "lines": [uk_date(quote.time), f"Ref: {ref}"],
        "draft": quote.status == "draft",
    }

    content = [Paragraph(escape(quote.title.upper()), TITLE), Spacer(1, 2 * mm)]
    content += [Paragraph(f"For {escape(shown_name(quote.customer_name))}", SMALL), Spacer(1, 6 * mm)]
    if lines:
        content += scope("SCOPE OF WORKS", lines, accent)
    if parts := price_parts(quote, details):
        content += breakdown_table(parts, accent)
    content += [total_box("TOTAL QUOTATION", quote.total_pence, "", look), Spacer(1, 7 * mm)]
    if details:
        content += section("FROM", [from_text(details)], accent, SMALL)
    valid_until = uk_date(quote.time + timedelta(days=QUOTE_VALID_DAYS))
    terms = [f"This quote is valid for {QUOTE_VALID_DAYS} days, until {valid_until}."]
    asked = deposit_asked(quote)
    if asked:
        terms.append(f"A deposit of {money(asked)} is due when you accept. "
                     f"The other {money(quote.total_pence - asked)} goes on the invoice.")
    elif deposit_paid(quote):
        terms.append(f"Your deposit of {money(deposit_paid(quote))} was received on {uk_date(to_uk(quote.deposit_paid_at))}. "
                     f"The other {money(left_to_pay(quote))} goes on the invoice.")
    if details:
        terms.append(f"Payment due within {details.payment_days} days of the invoice.")
    content += section("TERMS", terms, accent, SMALL)
    if asked and details and quote.status == "final":
        # Only on a finished quote, so nobody pays a deposit on a draft.
        content += section("PAYING THE DEPOSIT", [
            details.bank_details, f"Please use {quote_label(quote.number)} as the payment reference."], accent, SMALL)

    return build(f"Quote {ref}", page, content)


def build(title, page, content):
    """Return the PDF made from content, with page drawn on every page."""
    # Built in memory, not saved: the server's disk is no place for customer files.
    buffer = BytesIO()
    document = SimpleDocTemplate(
        buffer, pagesize=A4, title=title,
        leftMargin=MARGIN, rightMargin=MARGIN,
        topMargin=HEADER_HEIGHT + 10 * mm, bottomMargin=24 * mm,
    )
    # reportlab calls draw_page for every page, so long documents keep the header.
    document.build(
        content,
        onFirstPage=lambda canvas, doc: draw_page(canvas, doc, page),
        onLaterPages=lambda canvas, doc: draw_page(canvas, doc, page),
    )
    return buffer.getvalue()


def quote_reference(quote, letters):
    """Return a quote's reference, like DPL-BR-041126-7."""
    # The quote's number (Q7 is 7) on the end keeps two jobs on the same day apart.
    return f"{reference(letters, quote.job_code, quote.time)}-{quote.number or quote.id}"


def make_invoice_pdf(invoice, quote, business_name, lines, details):
    """Return the invoice for a final quote as a PDF, as bytes ready to send.

    Unlike a quote, an invoice always needs details, for the bank details.
    """
    look = pdf_look(details)
    accent = look["accent"]
    # The same label Jack uses on WhatsApp, so the tradesperson and customer see one number.
    number = invoice_label(invoice.number)
    # UK dates, so an invoice made just after midnight in summer isn't dated the day before.
    made = uk_date(to_uk(invoice.time))
    due = uk_date(due_day(invoice.time, details.payment_days))
    page = {
        "look": look,
        "business_name": business_name,
        "legal_name": details.legal_name,
        "heading": "INVOICE",
        "logo": details.logo,
        "lines": [made, f"No: {number}", f"Due: {due}"],
        "draft": False,
    }

    content = [Paragraph(escape(quote.title.upper()), TITLE), Spacer(1, 4 * mm)]
    content += section("INVOICE TO", [f"{shown_name(quote.customer_name)}\n{invoice.customer_address}"], accent)
    content += section("FROM", [from_text(details)], accent)
    # Invoices must show when the work was done. For now we assume it was finished
    # the day it's invoiced, which is when tradespeople usually send them.
    content += scope("WORK CARRIED OUT", lines or [quote.title], accent)
    content += [Paragraph(f"Date of work: {made}", SMALL), Spacer(1, 4 * mm)]
    if parts := price_parts(quote, details):
        content += breakdown_table(parts, accent)
    if deposit_paid(quote):
        content += sums_table([
            ("Total", quote.total_pence),
            (f"Less your deposit, paid {uk_date(to_uk(quote.deposit_paid_at))}", -deposit_paid(quote)),
        ])
    content += [total_box("AMOUNT DUE", left_to_pay(quote), "", look), Spacer(1, 7 * mm)]
    payment = [
        f"Please pay by {due}.",
        details.bank_details,
        f"Please use {number} as the payment reference.",
        f"Quote ref: {quote_reference(quote, details.ref_letters)}",
    ]
    content += section("PAYMENT", payment, accent, SMALL)
    return build(f"Invoice {number}", page, content)
