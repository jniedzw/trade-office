import database
import setup_form
from setup_form import check_answers
from test_admin import admin_cookie
from test_main import JAMES, client, use_fakes

# A made-up customer's answers, with only the questions every form needs.
ANSWERS = {
    "your_name": "Sam Test",
    "business_name": "Sam's Sparks",
    "mobile": "07700 900789",
    "email": "sam@example.com",
    "network": "EE",
    "phone": "iPhone",
    "plan": "Pro",
    "id_address": "1 Test Street\nLiverpool\nL1 1AA",
    "public_page": "facebook.com/samssparks",
}


def test_good_answers_are_cleaned_up():
    problem, answers = check_answers({**ANSWERS, "notes": "  Hi  ", "extra": "ignored"})

    assert problem is None
    assert answers["mobile"] == "+447700900789"
    assert answers["notes"] == "Hi"
    assert "extra" not in answers


def test_bad_answers_are_turned_away():
    assert check_answers({**ANSWERS, "your_name": " "})[0] == "Please fill in: Your name."
    assert "UK number" in check_answers({**ANSWERS, "mobile": "12345"})[0]
    assert "email" in check_answers({**ANSWERS, "email": "sam"})[0]
    assert "plan" in check_answers({**ANSWERS, "plan": "Gold"})[0]
    assert "number" in check_answers({**ANSWERS, "last_invoice": "INV1"})[0]
    assert "https://" in check_answers({**ANSWERS, "review_link": "http://example.com"})[0]
    assert "too long" in check_answers({**ANSWERS, "notes": "x" * 1001})[0]
    assert check_answers(["not", "a", "form"])[0] is not None


def test_a_made_up_code_doesnt_work(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/setup-form/nope").status_code == 404
    assert client.post("/setup-form/nope", json=ANSWERS).status_code == 404


def test_a_customer_sends_their_form(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")

    assert client.get(f"/setup-form/{code}").json() == {"sent": False}
    response = client.post(f"/setup-form/{code}", json=ANSWERS)

    assert response.json() == {"ok": True}
    assert client.get(f"/setup-form/{code}").json() == {"sent": True}
    assert texted == [JAMES]
    assert "+447700900789" in database.get_setup_form(code).answers


def test_a_bad_form_says_what_to_fix(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")

    response = client.post(f"/setup-form/{code}", json={**ANSWERS, "email": ""})

    assert response.status_code == 400
    assert response.json() == {"error": "Please fill in: Email."}
    assert texted == []


def test_a_huge_form_is_turned_away(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")

    response = client.post(f"/setup-form/{code}", json={**ANSWERS, "notes": "x" * 30_000})

    assert response.status_code == 413


def test_only_askjack_uk_can_send_forms_from_a_browser():
    allowed = client.options("/setup-form/abc", headers={
        "Origin": "https://askjack.uk", "Access-Control-Request-Method": "POST",
    })
    other = client.options("/setup-form/abc", headers={
        "Origin": "https://example.com", "Access-Control-Request-Method": "POST",
    })

    assert allowed.headers["access-control-allow-origin"] == "https://askjack.uk"
    assert "access-control-allow-origin" not in other.headers


def test_setup_forms_need_an_admin_login(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.post("/admin/setup-forms", data={"label": "Sam"}).status_code == 401
    assert client.post("/admin/setup-forms/1/delete").status_code == 401
    assert client.get("/admin/setup-forms").status_code == 401


def test_james_makes_a_link_and_reads_the_answers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    text = client.post("/admin/setup-forms", data={"label": "Sam, electrician"}, headers=cookie).text
    code = text.split("askjack.uk/setup?code=")[1].split('"')[0]
    client.post(f"/setup-form/{code}", json={**ANSWERS, "notes": "Van is <b>white</b>"})
    page = client.get("/admin/setup-forms", headers=cookie).text

    assert "Sam, electrician" in page and "Sent" in page
    assert "Sam&#39;s Sparks" in page
    assert "&lt;b&gt;white&lt;/b&gt;" in page
    # The link is shown only once, when it's made.
    assert code not in page


def test_james_deletes_a_form(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    database.create_setup_form("Sam, electrician")
    form_id = database.all_setup_forms()[0].id

    response = client.post(f"/admin/setup-forms/{form_id}/delete", headers=cookie, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/admin/setup-forms"
    assert database.all_setup_forms() == []


def test_a_setup_form_needs_a_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = client.post("/admin/setup-forms", data={"label": " "}, headers=admin_cookie()).text

    assert "Say who the setup form is for" in text
    assert database.all_setup_forms() == []


def test_the_clients_page_says_when_a_form_comes_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    client.post(f"/setup-form/{code}", json=ANSWERS)

    text = client.get("/admin", headers=admin_cookie()).text

    assert "1 setup form sent back" in text


# A made-up Pro customer who filled in everything.
FULL = {
    **ANSWERS,
    "text_back": "Hi, Sam's Sparks here. Back to you soon!",
    "family_numbers": "Mum 07700 900501\nDad +44 7700 900502\nNan (ask her)",
    "legal_name": "Sam Test t/a Sam's Sparks",
    "address": "1 Test Street\nLiverpool",
    "customer_contact": "07700 900789",
    "bank_details": "Sort code 00-00-00\nAccount 00000000",
    "last_invoice": "41",
    "payment_days": "30",
    "review_link": "https://g.page/r/test",
    "prices": "Fuse board 450",
    "colour": "Navy",
}


def sent_form(answers):
    """Make a setup form, send the answers, and return the form's ID."""
    code = database.create_setup_form("Sam, electrician")
    client.post(f"/setup-form/{code}", json=answers)
    return database.get_setup_form(code).id


def test_ref_letters_come_from_the_business_name():
    assert setup_form.ref_letters_for("Dave's Plumbing") == "DP"
    assert setup_form.ref_letters_for("A1 Gas & Heating Ltd") == "AGHL"
    assert setup_form.ref_letters_for("Sparkies") == "SPA"


def test_family_numbers_are_read_one_a_line():
    found, unread = setup_form.family_numbers("Mum 07700 900111\nHome 0151 496 0000\n\nNan")

    assert found == ["+447700900111", "+441514960000"]
    assert unread == ["Nan"]


def test_a_form_becomes_a_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    form_id = sent_form(FULL)

    response = client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+44 7700 900999"},
                           headers=cookie, follow_redirects=False)

    new = database.get_client_by_number("+447700900999")
    assert response.headers["location"] == f"/admin/clients/{new.id}?saved=added"
    assert (new.business_name, new.owner_name, new.owner_mobile, new.plan) == ("Sam's Sparks", "Sam Test", "+447700900789", "pro")
    assert new.text_back_message == "Hi, Sam's Sparks here. Back to you soon!"
    assert database.skip_numbers(new.id) == ["+447700900501", "+447700900502"]
    details = database.get_business_details(new.id)
    assert (details.ref_letters, details.invoice_start, details.payment_days) == ("SS", 42, 30)
    page = client.get(f"/admin/clients/{new.id}", headers=cookie).text
    assert "Still to do from their setup form" in page
    assert "Fuse board 450" in page and "Nan (ask her)" in page
    # The invoice details were saved, so they aren't on the to-do list.
    assert "Sort code" not in page.split("Still to do")[1].split("</dl>")[0]


def test_a_starter_form_gets_the_usual_text_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form_id = sent_form({**ANSWERS, "plan": "Starter"})

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900999"}, headers=admin_cookie())

    new = database.get_client_by_number("+447700900999")
    assert new.plan == "starter"
    assert new.text_back_message.startswith("Hi, it's Sam's Sparks. Sorry we missed your call.")
    assert database.get_business_details(new.id) is None


def test_a_pro_plus_form_makes_a_pro_plus_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form_id = sent_form({**ANSWERS, "plan": "Pro Plus"})

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900999"}, headers=admin_cookie())

    assert database.get_client_by_number("+447700900999").plan == "plus"


def test_a_form_needs_a_proper_twilio_number(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form_id = sent_form(ANSWERS)

    text = client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "07700"}, headers=admin_cookie()).text

    assert "starting +44" in text
    assert database.get_setup_form_by_id(form_id).client_id is None


def test_a_form_is_only_added_once(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    form_id = sent_form(ANSWERS)
    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900998"}, headers=cookie)

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900999"}, headers=cookie)

    assert database.get_client_by_number("+447700900999") is None
    assert "1 setup form sent back" not in client.get("/admin", headers=cookie).text


def test_deleting_from_the_client_page_goes_back_there(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    form_id = sent_form(ANSWERS)

    response = client.post(f"/admin/setup-forms/{form_id}/delete", data={"back": "/admin/clients/1"},
                           headers=cookie, follow_redirects=False)
    elsewhere = client.post("/admin/setup-forms/99/delete", data={"back": "https://example.com"},
                            headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/admin/clients/1"
    assert elsewhere.headers["location"] == "/admin/setup-forms"


def test_adding_from_a_form_needs_an_admin_login(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form_id = sent_form(ANSWERS)

    assert client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900999"}).status_code == 401


# Paying online, then straight into the setup form.

PAID = "cs_test_a1B2c3D4e5F6g7H8"


class FakeStripe:
    """Stands in for Stripe's API, answering with one checkout and remembering what was asked."""

    def __init__(self, status="complete", name="Sam Test", code=200):
        self.answer = {"status": status, "customer_details": {"name": name, "email": "sam@example.com"}}
        self.code = code
        self.asked = []

    def get(self, url, auth, timeout):
        self.asked.append((url, auth))
        response = type("Response", (), {})()
        response.status_code = self.code
        response.json = lambda: self.answer
        return response


def use_stripe(monkeypatch, fake):
    monkeypatch.setattr(setup_form.settings, "STRIPE_SECRET_KEY", "rk_test_fake")
    monkeypatch.setattr(setup_form.requests, "get", fake.get)


def test_paying_goes_straight_to_a_setup_form(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripe()
    use_stripe(monkeypatch, stripe)

    response = client.get(f"/setup-form/start?plan=pro&session_id={PAID}", follow_redirects=False)

    assert response.status_code == 303
    code = response.headers["location"].split("askjack.uk/setup?code=")[1]
    assert client.get(f"/setup-form/{code}").json() == {"sent": False}
    assert database.all_setup_forms()[0].label == "Sam Test, Pro, paid online"
    assert stripe.asked == [(f"https://api.stripe.com/v1/checkout/sessions/{PAID}", ("rk_test_fake", ""))]
    assert texted == [JAMES]


def test_coming_back_gives_the_same_form_a_new_link(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    use_stripe(monkeypatch, FakeStripe())
    first = client.get(f"/setup-form/start?plan=pro&session_id={PAID}", follow_redirects=False)

    second = client.get(f"/setup-form/start?plan=pro&session_id={PAID}", follow_redirects=False)

    old_code = first.headers["location"].split("code=")[1]
    new_code = second.headers["location"].split("code=")[1]
    assert client.get(f"/setup-form/{old_code}").status_code == 404
    assert client.get(f"/setup-form/{new_code}").status_code == 200
    assert len(database.all_setup_forms()) == 1
    assert texted == [JAMES]


def test_an_unfinished_checkout_gets_no_form(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    use_stripe(monkeypatch, FakeStripe(status="open"))

    response = client.get(f"/setup-form/start?plan=pro&session_id={PAID}")

    assert "email you a link to your setup form" in response.text
    assert database.all_setup_forms() == []
    assert texted == []


def test_a_made_up_checkout_isnt_even_sent_to_stripe(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripe()
    use_stripe(monkeypatch, stripe)

    for session_id in ["", "nope", "cs_test_../../v1/customers", f"{PAID}?expand=x"]:
        response = client.get("/setup-form/start", params={"session_id": session_id})
        assert "email you a link" in response.text

    assert stripe.asked == []
    assert database.all_setup_forms() == []


def test_stripe_saying_no_gets_no_form(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    use_stripe(monkeypatch, FakeStripe(code=404))

    response = client.get(f"/setup-form/start?session_id={PAID}")

    assert "email you a link" in response.text
    assert database.all_setup_forms() == []


def test_stripe_being_down_gets_the_thank_you_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(setup_form.settings, "STRIPE_SECRET_KEY", "rk_test_fake")

    def down(*args, **kwargs):
        raise setup_form.requests.ConnectionError()

    monkeypatch.setattr(setup_form.requests, "get", down)

    assert "email you a link" in client.get(f"/setup-form/start?session_id={PAID}").text


def test_without_a_stripe_key_nobody_gets_a_form(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.get(f"/setup-form/start?plan=pro&session_id={PAID}")

    assert response.status_code == 200
    assert "Thanks for signing up" in response.text
    assert database.all_setup_forms() == []


def test_an_unknown_plan_is_still_labelled(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    use_stripe(monkeypatch, FakeStripe(name=""))

    client.get(f"/setup-form/start?plan=gold&session_id={PAID}", follow_redirects=False)

    assert database.all_setup_forms()[0].label == "New customer, plan not known, paid online"


def made_up_id_photo():
    """A tiny made-up JPEG, standing in for a photo of someone's driving licence."""
    return b"\xff\xd8\xff\xe0" + b"0" * 100


def test_the_page_link_is_tidied_and_checked():
    assert check_answers(ANSWERS)[1]["public_page"] == "https://facebook.com/samssparks"
    assert check_answers({**ANSWERS, "public_page": "https://www.checkatrade.com/trades/sams"})[1]["public_page"].startswith("https://www.check")
    assert "business page" in check_answers({**ANSWERS, "public_page": "my facebook"})[0]
    assert check_answers({**ANSWERS, "id_address": ""})[0] == "Please fill in: Home address (for their number)."


def test_a_form_needs_a_page_link_or_an_id_photo(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    no_page = {**ANSWERS, "public_page": ""}

    response = client.post(f"/setup-form/{code}", json=no_page)
    assert response.status_code == 400 and "photo of your ID" in response.json()["error"]

    sent = client.post(f"/setup-form/{code}/id", files={"photo": ("licence.jpg", made_up_id_photo(), "image/jpeg")})
    assert sent.json() == {"ok": True}
    assert client.post(f"/setup-form/{code}", json=no_page).json() == {"ok": True}


def test_only_real_photos_or_pdfs_of_id_are_taken(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")

    # The type comes from the file itself, so a renamed file is caught.
    fake = client.post(f"/setup-form/{code}/id", files={"photo": ("licence.jpg", b"<script>", "image/jpeg")})
    assert fake.status_code == 400
    huge = b"%PDF-" + b"0" * setup_form.MAX_ID_BYTES
    assert client.post(f"/setup-form/{code}/id", files={"photo": ("id.pdf", huge, "application/pdf")}).status_code == 413
    assert client.post("/setup-form/nope/id", files={"photo": ("id.jpg", made_up_id_photo(), "image/jpeg")}).status_code == 404
    assert database.get_setup_id(database.get_setup_form(code).id) is None


def test_james_sees_the_id_and_it_goes_when_he_adds_the_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    client.post(f"/setup-form/{code}/id", files={"photo": ("licence.jpg", made_up_id_photo(), "image/jpeg")})
    client.post(f"/setup-form/{code}", json={**ANSWERS, "public_page": ""})
    form_id = database.get_setup_form(code).id
    admin = admin_cookie()

    # Only James can see it, and the browser is told not to keep a copy.
    assert client.get(f"/admin/setup-forms/{form_id}/id", follow_redirects=False).status_code != 200
    photo = client.get(f"/admin/setup-forms/{form_id}/id", headers=admin)
    assert photo.content == made_up_id_photo() and photo.headers["cache-control"] == "no-store"
    assert f'href="/admin/setup-forms/{form_id}/id"' in client.get("/admin/setup-forms", headers=admin).text

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900997"}, headers=admin)

    assert database.get_setup_id(form_id) is None
    assert client.get(f"/admin/setup-forms/{form_id}/id", headers=admin, follow_redirects=False).status_code == 303


def test_james_can_delete_an_id_himself(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    client.post(f"/setup-form/{code}/id", files={"photo": ("id.png", b"\x89PNG\r\n\x1a\n" + b"0" * 50, "image/png")})
    form_id = database.get_setup_form(code).id
    assert database.get_setup_id(form_id).content_type == "image/png"

    # Without James's login, nothing is deleted.
    client.post(f"/admin/setup-forms/{form_id}/id/delete", follow_redirects=False)
    assert database.get_setup_id(form_id) is not None
    client.post(f"/admin/setup-forms/{form_id}/id/delete", headers=admin_cookie())
    assert database.get_setup_id(form_id) is None

    # Deleting the form takes any ID with it.
    client.post(f"/setup-form/{code}/id", files={"photo": ("id.png", b"\x89PNG\r\n\x1a\n" + b"0" * 50, "image/png")})
    database.delete_setup_form(form_id)
    assert database.get_setup_id(form_id) is None
