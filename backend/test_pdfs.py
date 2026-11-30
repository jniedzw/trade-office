from datetime import datetime, timezone

from database import BusinessDetails, Invoice, Quote
from pdfs import make_invoice_pdf, make_quote_pdf


def test_make_quote_pdf_returns_a_pdf():
    quote = Quote(
        id=1,
        client_id=1,
        customer_name="Smith & Sons",
        title="Boiler service",
        job_code="BS",
        total_pence=8500,
        time=datetime(2026, 11, 4, tzinfo=timezone.utc),
    )

    pdf = make_quote_pdf(quote, "Test Plumbing")

    # Every PDF file starts with these bytes.
    assert pdf.startswith(b"%PDF-")


def test_make_quote_pdf_with_a_scope_of_works():
    quote = Quote(
        id=1,
        client_id=1,
        customer_name="Mrs Jones",
        title="Bathroom refit",
        job_code="BR",
        total_pence=125050,
        time=datetime(2026, 11, 4, tzinfo=timezone.utc),
    )

    pdf = make_quote_pdf(quote, "Test Plumbing", ["Remove <old> suite", "Fit basin"])

    assert pdf.startswith(b"%PDF-")


def test_make_quote_pdf_with_business_details():
    quote = Quote(
        id=7,
        client_id=1,
        customer_name="Mrs Jones",
        title="Bathroom refit",
        job_code="BR",
        total_pence=125050,
        time=datetime(2026, 11, 4, tzinfo=timezone.utc),
    )
    details = BusinessDetails(
        client_id=1,
        legal_name="Test Person t/a Test & Co",
        address="1 Test Street\nLiverpool",
        ref_letters="TP",
        bank_details="Test Bank",
    )

    assert make_quote_pdf(quote, "Test & Co", ["Fit basin"], details).startswith(b"%PDF-")


def test_make_invoice_pdf():
    quote = Quote(
        id=7,
        client_id=1,
        customer_name="Mrs Jones",
        title="Bathroom refit",
        job_code="BR",
        total_pence=125050,
        status="final",
        time=datetime(2026, 11, 4, tzinfo=timezone.utc),
    )
    invoice = Invoice(
        id=1,
        client_id=1,
        quote_id=7,
        number=1,
        customer_address="12 Test Road\nLiverpool",
        time=datetime(2026, 11, 20, tzinfo=timezone.utc),
    )
    details = BusinessDetails(
        client_id=1,
        legal_name="Test Person t/a Test & Co",
        address="1 Test Street\nLiverpool",
        ref_letters="TP",
        bank_details="Test Bank\nSort code 00-00-00",
        contact="07700 900000",
    )

    pdf = make_invoice_pdf(invoice, quote, "Test & Co", ["Fit basin"], details)

    assert pdf.startswith(b"%PDF-")


def test_the_price_of_each_part_only_shows_when_the_trade_wants_it():
    import json

    from pdfs import price_parts
    parts = [{"item": "day rate", "quantity": "3", "unit_pence": 25000, "pence": 75000}]
    quote = Quote(id=7, client_id=1, customer_name="Mrs Jones", title="Bathroom", job_code="BR", total_pence=75000,
                  breakdown=json.dumps(parts), time=datetime(2026, 11, 29, tzinfo=timezone.utc))
    details = BusinessDetails(client_id=1, legal_name="Test", address="1 Test Street", ref_letters="TP",
                              bank_details="Test Bank")

    assert price_parts(quote, details) == []
    assert price_parts(quote, None) == []
    details.show_breakdown = True
    assert price_parts(quote, details) == parts
    assert make_quote_pdf(quote, "Test & Co", ["Fit basin"], details).startswith(b"%PDF-")
    quote.breakdown = ""
    assert price_parts(quote, details) == []


def test_colour_contrast_is_measured_like_screens_do():
    from reportlab.lib import colors

    from pdfs import contrast, luminance
    assert luminance(colors.black) == 0 and round(luminance(colors.white), 3) == 1
    assert round(contrast(colors.black, colors.white)) == 21
    assert contrast(colors.white, colors.white) == 1


def test_any_colour_is_made_readable_on_white():
    from reportlab.lib import colors

    from pdfs import contrast, readable_on
    pale_yellow = colors.HexColor("#fde047")
    assert contrast(pale_yellow, colors.white) < 3
    assert contrast(readable_on(pale_yellow, colors.white), colors.white) >= 3
    # A colour that's already readable is left exactly as chosen.
    navy = colors.HexColor("#0f2a4a")
    assert readable_on(navy, colors.white) == navy


def test_the_look_follows_the_style_and_colours():
    from reportlab.lib import colors

    from pdfs import contrast, pdf_look
    details = BusinessDetails(client_id=1, legal_name="Test", address="1 Test Street", ref_letters="TP",
                              bank_details="Test Bank", brand_colour="#f97316", header_colour="#0f2a4a")
    bold = pdf_look(details)
    assert bold["header"] == colors.HexColor("#0f2a4a") and bold["on_header"] == colors.white
    assert contrast(bold["name"], bold["header"]) >= 3

    details.header_colour = "#ffffff"
    assert pdf_look(details)["on_header"] != colors.white  # dark writing on a light header

    details.pdf_style = "clean"
    clean = pdf_look(details)
    assert clean["header"] == colors.white and contrast(clean["box_label"], clean["box"]) >= 3


def test_quotes_and_invoices_build_in_both_styles():
    from database import Invoice
    from pdfs import make_invoice_pdf
    quote = Quote(id=7, number=2, client_id=1, customer_name="Mrs Jones", title="Bathroom", job_code="BR",
                  total_pence=125050, time=datetime(2026, 11, 29, tzinfo=timezone.utc))
    invoice = Invoice(id=1, client_id=1, quote_id=7, number=244, customer_address="12 Test Road",
                      time=datetime(2026, 11, 29, tzinfo=timezone.utc))
    for style in ("bold", "clean"):
        details = BusinessDetails(client_id=1, legal_name="Test", address="1 Test Street", ref_letters="TP",
                                  bank_details="Test Bank", pdf_style=style, brand_colour="#fde047")
        assert make_quote_pdf(quote, "Test & Co", ["Fit basin"], details).startswith(b"%PDF-")
        assert make_invoice_pdf(invoice, quote, "Test & Co", ["Fit basin"], details).startswith(b"%PDF-")
