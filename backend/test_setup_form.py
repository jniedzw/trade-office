from datetime import date, datetime, timezone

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
    assert "UK number" in check_answers({**ANSWERS, "mobile": "0151 496 0000"})[0]
    # An iPhone can fill it in without the +44.
    assert check_answers({**ANSWERS, "mobile": "7700900789"})[1]["mobile"] == "+447700900789"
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

    assert client.get(f"/setup-form/{code}").json()["sent"] is False
    response = client.post(f"/setup-form/{code}", json=ANSWERS)

    assert response.json() == {"ok": True}
    assert client.get(f"/setup-form/{code}").json()["sent"] is True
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
    assert client.get(f"/setup-form/{code}").json()["sent"] is False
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


def add_id_photo(form_id):
    """Put a made-up ID photo with a form, as if it was sent back when the form asked for one."""
    with database.Session(database.engine) as session:
        session.add(database.SetupFormId(form_id=form_id, data=b"\xff\xd8\xff\xe0" + b"0" * 100, content_type="image/jpeg"))
        session.commit()


def test_the_form_doesnt_ask_for_id(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")

    # Answers from the old page still work, but the address and page link aren't kept.
    old_page = {**ANSWERS, "id_address": "1 Test Street", "public_page": "facebook.com/samssparks"}
    assert client.post(f"/setup-form/{code}", json=old_page).json() == {"ok": True}
    saved = database.get_setup_form(code).answers
    assert "1 Test Street" not in saved and "samssparks" not in saved

    photo = {"photo": ("licence.jpg", b"\xff\xd8\xff", "image/jpeg")}
    assert client.post(f"/setup-form/{code}/id", files=photo).status_code == 404
    assert database.get_setup_id(database.get_setup_form(code).id) is None


def test_an_id_sent_before_goes_when_james_adds_the_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    client.post(f"/setup-form/{code}", json=ANSWERS)
    form_id = database.get_setup_form(code).id
    add_id_photo(form_id)
    admin = admin_cookie()

    # Only James can see it, and the browser is told not to keep a copy.
    assert client.get(f"/admin/setup-forms/{form_id}/id", follow_redirects=False).status_code != 200
    photo = client.get(f"/admin/setup-forms/{form_id}/id", headers=admin)
    assert photo.status_code == 200 and photo.headers["cache-control"] == "no-store"
    assert f'href="/admin/setup-forms/{form_id}/id"' in client.get("/admin/setup-forms", headers=admin).text

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900997"}, headers=admin)

    assert database.get_setup_id(form_id) is None


def test_james_can_delete_an_id_himself(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    code = database.create_setup_form("Sam, electrician")
    form_id = database.get_setup_form(code).id
    add_id_photo(form_id)

    # Without James's login, nothing is deleted.
    client.post(f"/admin/setup-forms/{form_id}/id/delete", follow_redirects=False)
    assert database.get_setup_id(form_id) is not None
    client.post(f"/admin/setup-forms/{form_id}/id/delete", headers=admin_cookie())
    assert database.get_setup_id(form_id) is None

    # Deleting the form takes any ID with it.
    add_id_photo(form_id)
    database.delete_setup_form(form_id)
    assert database.get_setup_id(form_id) is None


# Choosing a day to be set up. Wednesday 30 December 2026, so the first day is the Friday.

def on(monkeypatch, *when):
    moment = datetime(*when, tzinfo=timezone.utc)
    monkeypatch.setattr(setup_form, "now_utc", lambda: moment)


def test_the_first_setup_day_is_two_working_days_away():
    first, last = setup_form.setup_days(date(2026, 12, 30))
    assert first == date(2027, 1, 1) and (last - first).days == 27
    # A Friday, Saturday or Sunday doesn't count the weekend.
    assert setup_form.setup_days(date(2027, 1, 8))[0] == date(2027, 1, 12)
    assert setup_form.setup_days(date(2027, 1, 9))[0] == date(2027, 1, 12)


def test_a_customer_asks_for_a_setup_day(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    on(monkeypatch, 2026, 12, 30, 12)
    texts = []
    monkeypatch.setattr(setup_form, "try_send", lambda to, body, number: texts.append(body) or True)
    code = database.create_setup_form("Sam, electrician")
    days = client.get(f"/setup-form/{code}").json()
    assert days == {"sent": False, "first_day": "2027-01-01", "last_day": "2027-01-28"}

    response = client.post(f"/setup-form/{code}", json={**ANSWERS, "setup_day": "2027-01-05", "setup_time": "Evening"})

    assert response.json() == {"ok": True}
    assert "They'd like setting up on Tuesday 5 January, evening, so message them to confirm." in texts[0]
    page = client.get("/admin/setup-forms", headers=admin_cookie()).text
    assert "Setup they asked for" in page and "Tuesday 5 January, evening" in page and "2027-01-05" not in page
    # Once they're a client it's on their page, first in the list of things to do.
    answers = setup_form.check_answers({**ANSWERS, "setup_day": "2027-01-05", "setup_time": "Evening"})[1]
    assert setup_form.still_to_do(answers, True, [])[0] == ("Setup they asked for", "Tuesday 5 January, evening")


def test_the_setup_day_can_be_left_for_later(monkeypatch, tmp_path):
    on(monkeypatch, 2026, 12, 30, 12)
    problem, answers = check_answers({**ANSWERS, "setup_day": "", "setup_time": "Evening"})
    assert problem is None and answers["setup_time"] == "" and setup_form.setup_slot(answers) == ""


def test_a_setup_day_has_to_be_one_we_offered(monkeypatch, tmp_path):
    on(monkeypatch, 2026, 12, 30, 12)
    for day in ("2026-12-31", "2027-01-29", "soon", "2027-02-31"):
        problem, _ = check_answers({**ANSWERS, "setup_day": day, "setup_time": "Morning"})
        assert "from Friday 1 January" in problem
    assert "morning, afternoon or evening" in check_answers({**ANSWERS, "setup_day": "2027-01-05"})[0]


def test_setup_days_go_by_the_date_in_the_uk(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    # Half past midnight in London on Thursday 1 July, still 30 June in UTC: Friday, then Monday.
    on(monkeypatch, 2027, 6, 30, 23, 30)
    code = database.create_setup_form("Sam, electrician")
    assert client.get(f"/setup-form/{code}").json()["first_day"] == "2027-07-05"
