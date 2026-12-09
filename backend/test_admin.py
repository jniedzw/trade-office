import sqlite3
from datetime import timedelta
from decimal import Decimal

from sqlmodel import Session

import alerts

import database
import whatsapp
from test_main import JAMES, OUR_NUMBER, OWNER, client, use_fakes
from test_web import log_in


def admin_cookie():
    """Ask Jack for an admin link from James's mobile, log in, and return the cookie header."""
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{JAMES}", "admin")
    path = "/admin/login/" + text.split("/admin/login/")[1].split()[0]
    response = client.post(path, follow_redirects=False)
    assert response.status_code == 303
    return {"cookie": f"admin={response.cookies['admin']}"}


def test_only_james_gets_an_admin_link(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "ADMIN")

    assert "admin/login" not in text


def test_the_admin_cookie_is_strict(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{JAMES}", "ADMIN")
    path = "/admin/login/" + text.split("/admin/login/")[1].split()[0]

    header = client.post(path, follow_redirects=False).headers["set-cookie"].lower()

    assert "httponly" in header and "secure" in header and "samesite=strict" in header


def test_every_admin_page_needs_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/admin").status_code == 401
    assert client.get("/admin/clients/1").status_code == 401
    for path in ["/admin/clients", "/admin/clients/1", "/admin/clients/1/details",
                 "/admin/clients/1/skip", "/admin/clients/1/delete"]:
        assert client.post(path, data={"confirm": "Test Plumbing"}).status_code == 401, path
    assert database.get_client(1) is not None


def test_a_client_login_isnt_an_admin_login(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = log_in(OWNER)

    assert client.get("/admin", headers={"cookie": f"admin={cookie}"}).status_code == 401


def test_admin_lists_clients(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = client.get("/admin", headers=admin_cookie()).text

    assert "Test Plumbing" in text


def test_admin_adds_a_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    response = client.post(
        "/admin/clients", headers=cookie, follow_redirects=False,
        data={"business_name": "New Plumbing", "owner_mobile": "07700 900555", "twilio_number": "+447700900458"},
    )

    assert response.status_code == 303
    new = database.get_client_by_number("+447700900458")
    assert (new.business_name, new.owner_mobile) == ("New Plumbing", "+447700900555")


def test_admin_wont_reuse_a_twilio_number(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = client.post(
        "/admin/clients", headers=admin_cookie(),
        data={"business_name": "Copy", "owner_mobile": "07700 900555", "twilio_number": "+447700900456"},
    ).text

    assert "already belongs to a client" in text


def test_admin_saves_business_details_and_checks_them(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    good = {"legal_name": "Test t/a Test Plumbing", "address": "1 Test Street\r\nLiverpool", "ref_letters": "tp",
            "payment_days": "14", "bank_details": "Test Bank", "brand_colour": "#b8975a", "invoice_start": "244"}

    bad = client.post("/admin/clients/1/details", headers=cookie, data=good | {"ref_letters": "T-P"}).text
    client.post("/admin/clients/1/details", headers=cookie, data=good)

    assert "Use 2 to 4 reference letters" in bad
    details = database.get_business_details(1)
    assert (details.ref_letters, details.invoice_start, details.address) == ("TP", 244, "1 Test Street\nLiverpool")


def test_admin_hides_bank_details_until_change_is_tapped(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    client.post("/admin/clients/1/details", headers=cookie, data={
        "legal_name": "Test Plumbing", "address": "1 Test Street", "ref_letters": "TP", "payment_days": "14",
        "bank_details": "Test Bank 12-34-56 12345678", "brand_colour": "#b8975a", "invoice_start": "1"})

    text = client.get("/admin/clients/1", headers=cookie).text

    assert "•••• 5678" in text
    # Still in the form, just hidden, so saving without tapping Change keeps them.
    assert 'rows="4" hidden>Test Bank 12-34-56 12345678</textarea>' in text


def test_admin_pauses_a_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    client.post("/admin/clients/1", headers=admin_cookie(), data={
        "business_name": "Test Plumbing", "owner_mobile": OWNER, "text_back_message": "Hi",
    })

    assert database.get_client(1).active is False


def test_admin_edits_the_family_list(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    client.post("/admin/clients/1/skip", headers=cookie, data={"number": "07700 900111"})
    assert database.skip_numbers(1) == ["+447700900111"]

    client.post("/admin/clients/1/skip/remove", headers=cookie, data={"number": "+447700900111"})
    assert database.skip_numbers(1) == []


def test_admin_delete_needs_the_exact_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    client.post("/admin/clients/1/delete", headers=cookie, data={"confirm": "test plumbing"})
    assert database.get_client(1) is not None

    client.post("/admin/clients/1/delete", headers=cookie, data={"confirm": "Test Plumbing"})
    assert database.get_client(1) is None


def test_admin_saves_the_owners_first_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    client.post("/admin/clients/1", headers=admin_cookie(), data={
        "business_name": "Test Plumbing", "owner_mobile": OWNER, "text_back_message": "Hi",
        "active": "yes", "owner_name": " Dave ",
    })

    assert database.get_client(1).owner_name == "Dave"


def test_admin_can_download_a_backup_of_the_whole_database(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")

    response = client.get("/admin/backup", headers=admin_cookie())

    assert response.headers["content-disposition"].startswith('attachment; filename="ask-jack-backup-')
    assert response.content.startswith(b"SQLite format 3")
    copy = tmp_path / "copy.db"
    copy.write_bytes(response.content)
    with sqlite3.connect(copy) as connection:
        assert connection.execute("SELECT customer_name FROM job").fetchall() == [("Mrs Jones",)]


def test_only_admin_can_download_a_backup(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.get("/admin/backup")

    assert response.status_code == 401
    assert not response.content.startswith(b"SQLite")


def test_admin_adds_a_starter_client_and_moves_them_to_pro(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    client.post("/admin/clients", headers=cookie, follow_redirects=False, data={
        "business_name": "Test Electrics", "owner_mobile": "07700 900333",
        "twilio_number": "+447700900444", "plan": "starter"})
    new = [c for c in database.all_clients() if c.business_name == "Test Electrics"][0]
    assert new.plan == "starter"

    client.post(f"/admin/clients/{new.id}", headers=cookie, follow_redirects=False, data={
        "business_name": "Test Electrics", "owner_mobile": "07700 900333",
        "text_back_message": "Sorry we missed you", "active": "yes", "plan": "pro"})
    assert database.get_client(new.id).plan == "pro"


def test_admin_refuses_a_made_up_plan(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post("/admin/clients", headers=admin_cookie(), data={
        "business_name": "Test Electrics", "owner_mobile": "07700 900333",
        "twilio_number": "+447700900444", "plan": "gold"})

    assert "Please pick a plan." in response.text
    assert len(database.all_clients()) == 1


def test_admin_cards_show_this_months_missed_calls(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.log_call(1, "+447700900123", True)

    text = client.get("/admin", headers=admin_cookie()).text

    assert "<strong>1</strong> missed call<" in text


def test_the_stats_page_adds_up_every_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.log_call(1, "+447700900123", True)
    database.log_call(1, "+447700900124", False)

    text = client.get("/admin/stats", headers=admin_cookie()).text

    assert 'Missed calls</span><span class="value">2</span>' in text and "1 texted back" in text
    assert "Test Plumbing" in text


def test_the_stats_page_needs_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/admin/stats").status_code == 401


def test_admin_can_preview_a_clients_quote_style(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/admin/clients/1/preview.pdf", headers=admin_cookie()).content.startswith(b"%PDF-")
    assert client.get("/admin/clients/1/preview.pdf").status_code == 401


def test_a_clients_page_opens_the_part_just_saved(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    response = client.post("/admin/clients/1/skip", data={"number": "07700 900999"}, headers=cookie, follow_redirects=False)
    text = client.get(response.headers["location"], headers=cookie).text

    assert response.headers["location"] == "/admin/clients/1?saved=family"
    assert '<details class="fold stack" id="family" open>' in text
    assert "1 number<" in text
    # Only the part just saved is open.
    assert '<details class="fold stack" id="client">' in text


# The Needs you box: backups, the Twilio balance, problems and quiet clients.

def test_needs_you_asks_for_a_backup_until_one_is_taken(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()

    assert 'Backup</span>\n    <span class="value">None yet' in client.get("/admin", headers=cookie).text
    client.get("/admin/backup", headers=cookie)

    assert 'Backup</span>\n    <span class="value">Up to date' in client.get("/admin", headers=cookie).text


def test_a_low_twilio_balance_is_flagged(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr("sms.account_balance", lambda: (Decimal("6.2"), "GBP"))
    cookie = admin_cookie()

    assert "Twilio balance is £6.20" in client.get("/admin", headers=cookie).text
    assert "£6.20" in client.get("/admin/stats", headers=cookie).text

    monkeypatch.setattr("sms.account_balance", lambda: (Decimal("40"), "USD"))
    assert "Twilio balance is" not in client.get("/admin", headers=cookie).text
    assert "$40.00" in client.get("/admin/stats", headers=cookie).text


def test_problems_show_on_the_admin_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path, failing=("+447700900999",))
    alerts.alert_james(database.get_client(1), "hit the daily quote limit.")
    alerts.try_send("+447700900999", "Hi", OUR_NUMBER)

    text = client.get("/admin", headers=admin_cookie()).text

    assert "problems this week" in text
    assert "hit the daily quote limit." in text and "A text didn&#39;t send" in text
    # Nothing about who the text was to.
    assert "900999" not in text


def test_a_quiet_client_is_flagged(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "hi")
    cookie = admin_cookie()
    assert "on WhatsApp today" in client.get("/admin", headers=cookie).text
    assert "hasn't messaged Jack" not in client.get("/admin", headers=cookie).text

    with Session(database.engine) as session:
        owner = session.get(database.Client, 1)
        owner.last_seen_at = database.now_utc() - timedelta(days=20)
        session.add(owner)
        session.commit()

    assert "hasn't messaged Jack for 14+ days" in client.get("/admin", headers=cookie).text


def test_admin_home_starts_with_a_summary(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    client.post("/admin/clients", data={"business_name": "Test Sparks", "owner_mobile": "07700 900111",
                                        "twilio_number": "+447700900222", "plan": "starter"}, headers=cookie)

    text = client.get("/admin", headers=cookie).text

    summary = text.split('class="page-head"')[1].split('id="client-list"')[0]
    assert "Missed calls" in summary and "Twilio balance" in summary and 'href="#backup"' in summary
    assert 'href="/admin/backup"' in text
    assert text.index("Missed calls") < text.index("Test Sparks")
    assert 'id="add-client"' in text and 'action="/admin/clients"' in text


# Test data: made-up customers, only ever on James's own account.
def test_my_own_account_can_swap_in_made_up_customers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    # Client 1 stands in for James's own account.
    monkeypatch.setattr("settings.ALERT_MOBILE", database.get_client(1).owner_mobile)
    database.save_job(1, "Mrs Real", "A real job")

    page = client.get("/admin/clients/1", headers=cookie).text
    client.post("/admin/clients/1/sample-data", headers=cookie, data={"confirm": "nope"})
    assert any(customer["name"] == "Mrs Real" for customer in database.customers_for(1)), "needs REPLACE"
    response = client.post("/admin/clients/1/sample-data", headers=cookie, data={"confirm": "replace"}, follow_redirects=False)

    names = [customer["name"] for customer in database.customers_for(1)]
    assert 'action="/admin/clients/1/sample-data"' in page
    assert response.headers["location"] == "/admin/clients/1?saved=samples"
    assert len(names) == 15 and "Mrs Real" not in names
    # Only numbers kept for TV and films, and no reminder texts to them.
    jobs = database.everything_for(1)["jobs"]
    assert all(job.customer_phone.startswith("+447700900") for job in jobs)
    assert all(job.reminder_sent_at is not None for job in jobs)


def test_a_real_clients_customers_can_never_be_swapped(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    database.save_job(1, "Mrs Real", "A real job")

    page = client.get("/admin/clients/1", headers=cookie).text
    client.post("/admin/clients/1/sample-data", headers=cookie, data={"confirm": "REPLACE"})

    assert "sample-data" not in page
    assert [customer["name"] for customer in database.customers_for(1)] == ["Mrs Real"]


def test_the_stats_page_lists_what_jack_didnt_understand(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_misunderstood(1, "can u do the thing for dan")

    text = client.get("/admin/stats", headers=admin_cookie()).text

    assert "What Jack didn" in text and "can u do the thing for dan" in text
