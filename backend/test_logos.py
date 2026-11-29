from datetime import datetime, timezone
from io import BytesIO

from PIL import Image

import database
import logos
from database import BusinessDetails, Quote
from pdfs import make_quote_pdf
from test_admin import admin_cookie
from test_main import client, use_fakes


def picture(size=(1200, 400), kind="PNG", colour=(234, 88, 12)):
    """Return a made-up logo as file bytes."""
    out = BytesIO()
    Image.new("RGB", size, colour).save(out, kind)
    return out.getvalue()


def test_a_logo_is_kept_as_a_small_png():
    cleaned = logos.clean_logo(picture(kind="JPEG"))

    image = Image.open(BytesIO(cleaned))
    assert image.format == "PNG"
    assert image.width <= 800 and image.height <= 300


def test_things_that_arent_logos_are_refused():
    assert logos.clean_logo(b"") is None
    assert logos.clean_logo(b"not a picture at all") is None
    assert logos.clean_logo(b"x" * (logos.MAX_UPLOAD_BYTES + 1)) is None


def test_a_picture_too_big_to_open_safely_is_refused(monkeypatch):
    monkeypatch.setattr(logos, "MAX_PIXELS", 100)

    assert logos.clean_logo(picture(size=(20, 20))) is None


def test_the_quote_pdf_has_the_logo():
    quote = Quote(id=7, client_id=1, customer_name="Mrs Jones", title="Bathroom refit", job_code="BR",
                  total_pence=125050, time=datetime(2026, 11, 4, tzinfo=timezone.utc))
    details = BusinessDetails(client_id=1, legal_name="Test Person t/a Test & Co", address="1 Test Street",
                              ref_letters="TP", bank_details="Test Bank")
    without = make_quote_pdf(quote, "Test & Co", [], details)

    details.logo = logos.clean_logo(picture())
    with_logo = make_quote_pdf(quote, "Test & Co", [], details)

    # Pictures sit in a PDF as an "XObject"; the plain header uses none.
    assert b"/XObject" in with_logo and b"/XObject" not in without


def save_details():
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")


def upload(cookie, data, name="logo.png"):
    return client.post("/admin/clients/1/logo", headers=cookie, follow_redirects=False,
                       files={"logo": (name, data, "image/png")})


def test_admin_uploads_previews_and_removes_a_logo(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    save_details()
    cookie = admin_cookie()

    response = upload(cookie, picture())

    assert response.status_code == 303
    assert database.get_business_details(1).logo.startswith(b"\x89PNG")
    assert client.get("/admin/clients/1/logo.png", headers=cookie).content.startswith(b"\x89PNG")
    client.post("/admin/clients/1/logo/remove", headers=cookie, follow_redirects=False)
    assert database.get_business_details(1).logo is None


def test_a_bad_logo_is_refused_with_a_message(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    save_details()

    response = upload(admin_cookie(), b"not a picture", name="logo.exe")

    assert "That logo didn" in response.text
    assert database.get_business_details(1).logo is None


def test_a_logo_needs_business_details_first(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = upload(admin_cookie(), picture())

    assert "Save their quote and invoice details first" in response.text


def test_only_admin_can_upload_or_see_a_logo(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    save_details()
    database.set_logo(1, logos.clean_logo(picture()))

    assert upload({}, picture()).status_code == 401
    assert client.get("/admin/clients/1/logo.png").status_code == 401


def test_a_long_business_name_wraps_instead_of_running_into_the_heading():
    from reportlab.pdfgen.canvas import Canvas

    from pdfs import fit_name
    from reportlab.lib.units import mm
    canvas = Canvas(BytesIO())

    assert fit_name(canvas, "Test Plumbing", 70 * mm) == (["Test Plumbing"], 22)
    lines, size = fit_name(canvas, "Test Plumbing and Heating Services", 70 * mm)
    assert lines == ["Test Plumbing and", "Heating Services"]
    assert all(canvas.stringWidth(line, "Helvetica-Bold", size) <= 70 * mm for line in lines)
