import database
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
