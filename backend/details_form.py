"""Checking a client's quote and invoice details, typed on the admin page or on their own Settings page.

Both pages use this, so the rules are the same wherever the details are typed.
"""

from pdfs import DEFAULT_HEADER
from set_business_details import is_colour, is_ref_letters

# The looks a quote or invoice can have.
PDF_STYLES = ("bold", "clean")


def lines(text):
    """Return typed text with Windows line endings made plain, and spaces off the ends."""
    return text.strip().replace("\r\n", "\n")


def check_details(form):
    """Return (problem, None) if something's wrong, or (None, the details ready to save).

    form is a dict of the fields as typed: legal_name, address, ref_letters, payment_days,
    bank_details, contact, brand_colour, invoice_start, quote_start, review_link, and
    show_breakdown ("yes" if the box is ticked; a checkbox sends nothing when it isn't),
    pdf_style and header_colour (both optional, so older forms still work).
    """
    letters = form["ref_letters"].strip().upper()
    colour = form["brand_colour"].strip()
    numbers = [form[name].strip() for name in ("payment_days", "invoice_start", "quote_start")]
    review_link = form["review_link"].strip()
    style = form.get("pdf_style") or "bold"
    header = (form.get("header_colour") or DEFAULT_HEADER).strip()
    if not (form["legal_name"].strip() and form["address"].strip() and form["bank_details"].strip()):
        return "Legal name, address and bank details are all needed.", None
    if not is_ref_letters(letters) or not is_colour(colour):
        return "Use 2 to 4 reference letters, and a colour like #b8975a.", None
    if style not in PDF_STYLES or not is_colour(header):
        return "Pick the Bold or Clean style, and a header colour like #1a1a1a.", None
    if not all(number.isdigit() for number in numbers):
        return "Days to pay and the next invoice and quote numbers must be numbers.", None
    # It's texted to customers, so only a proper web address will do.
    if review_link and not review_link.startswith("https://"):
        return "The review link must start with https://, like the one Google gives you.", None
    payment_days, invoice_start, quote_start = (int(number) for number in numbers)
    return None, {
        "legal_name": form["legal_name"].strip(), "address": lines(form["address"]),
        "ref_letters": letters, "payment_days": payment_days, "bank_details": lines(form["bank_details"]),
        "contact": form["contact"].strip(), "brand_colour": colour,
        "invoice_start": max(invoice_start, 1), "quote_start": max(quote_start, 1), "review_link": review_link,
        "show_breakdown": form.get("show_breakdown") == "yes",
        "pdf_style": style, "header_colour": header,
    }
