import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

from openpyxl import load_workbook
from sqlmodel import Session, select

import ai
import alerts
import database
import diary
import export
import quotes
import settings
import web
import whatsapp
from database import Client, LoginLink
from test_main import OWNER, client, use_fakes

OTHER_OWNER = "+447700900790"


def add_other_client():
    """Add client 2, Other Plumbing, alongside the test client."""
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=OTHER_OWNER,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()


def login_path(sender=OWNER):
    """Ask Jack for a login link on WhatsApp, and return its path."""
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{sender}", "My page")
    return "/login/" + text.split("/login/")[1].split()[0]


def log_in(sender=OWNER):
    """Log in through the link and return the session cookie's value."""
    response = client.post(login_path(sender), follow_redirects=False)
    assert response.status_code == 303
    # The test client only sends secure cookies over https, so we pass it on by hand.
    return response.cookies["session"]


def as_cookie(cookie):
    """Return the header a browser sends with this session cookie."""
    return {"cookie": f"session={cookie}"}


def test_opening_the_link_doesnt_log_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    path = login_path()

    response = client.get(path)

    # Just a button, so a WhatsApp link preview can't use the link up.
    assert "<form method=\"post\">" in response.text
    assert client.post(path, follow_redirects=False).status_code == 303


def test_logging_in_shows_your_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = log_in()

    response = client.get("/me", headers=as_cookie(cookie))

    assert response.status_code == 200
    assert "Test Plumbing" in response.text
    assert "Nothing booked today" in response.text


def test_the_cookie_is_private(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post(login_path(), follow_redirects=False)

    header = response.headers["set-cookie"].lower()
    assert "httponly" in header and "secure" in header and "samesite=lax" in header
    assert "max-age=31536000" in header


def set_login_expiry(when):
    """Move the one saved login's expiry, as if time had passed."""
    with Session(database.engine) as session:
        row = session.exec(select(database.WebSession)).first()
        row.expires_at = when
        session.add(row)
        session.commit()
        return row.id


def login_expiry():
    with Session(database.engine) as session:
        return database.as_utc(session.exec(select(database.WebSession)).first().expires_at)


def test_a_login_lasts_30_days_from_its_last_use(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    # Last used 20 days ago: 10 days left.
    set_login_expiry(database.now_utc() + timedelta(days=10))

    assert client.get("/me", headers=cookie).status_code == 200
    assert login_expiry() > database.now_utc() + timedelta(days=29)


def test_a_login_not_used_for_30_days_runs_out(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    set_login_expiry(database.now_utc() - timedelta(minutes=1))

    assert client.get("/me", headers=cookie).status_code == 401


def test_a_login_link_only_works_once(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    path = login_path()
    client.post(path, follow_redirects=False)

    response = client.post(path, follow_redirects=False)

    assert response.status_code == 403
    assert "That link has expired" in response.text


def test_an_old_login_link_doesnt_work(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    path = login_path()
    with Session(database.engine) as session:
        link = session.exec(select(LoginLink)).first()
        link.expires_at = database.now_utc() - timedelta(minutes=1)
        session.add(link)
        session.commit()

    assert client.post(path, follow_redirects=False).status_code == 403


def test_only_a_hash_of_the_token_is_stored(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    token = login_path().removeprefix("/login/")

    with Session(database.engine) as session:
        link = session.exec(select(LoginLink)).first()

    assert link.token_hash != token
    assert link.token_hash == database.hash_token(token)


def test_no_page_without_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    for cookie in [None, "made-up-cookie"]:
        response = client.get("/me", headers=as_cookie(cookie) if cookie else {})
        assert response.status_code == 401
        assert "Test Plumbing" not in response.text


def test_each_client_only_sees_their_own_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()

    mine = client.get("/me", headers=as_cookie(log_in(OWNER)))
    theirs = client.get("/me", headers=as_cookie(log_in(OTHER_OWNER)))

    assert "Test Plumbing" in mine.text and "Other Plumbing" not in mine.text
    assert "Other Plumbing" in theirs.text and "Test Plumbing" not in theirs.text


def test_a_paused_client_cant_use_their_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = log_in()
    database.update_client(1, "Test Plumbing", OWNER, "Hi", active=False)

    assert client.get("/me", headers=as_cookie(cookie)).status_code == 401


def test_logging_out_ends_the_session(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = log_in()

    client.post("/logout", headers=as_cookie(cookie), follow_redirects=False)

    assert client.get("/me", headers=as_cookie(cookie)).status_code == 401


def book_today(client_id, name, work, address=None, phone=None, hour=14):
    """Save and book a job for today at hour o'clock, UK time."""
    today = diary.uk_now(database.now_utc()).date()
    job_id = database.save_job(client_id, name, work, customer_phone=phone, address=address)
    database.book_job(job_id, datetime(today.year, today.month, today.day, hour, tzinfo=diary.UK))
    return job_id


def test_today_shows_todays_jobs_with_map_and_phone_links(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    book_today(1, "Mrs Jones", "Leaking radiator", address="12 Test Road\nLiverpool", phone="+447700900123")

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert "<strong>Mrs Jones</strong>" in text and '<span class="what">Leaking radiator</span>' in text
    assert "maps/search/?api=1&query=12%20Test%20Road%2C%20Liverpool" in text
    assert 'href="tel:+447700900123"' in text
    # Tapping the name and the work opens the job.
    assert '<a class="job-link" href="/jobs/1">' in text


def test_today_shows_only_the_essentials(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_owner_name(1, "Dave")
    book_today(1, "Mrs Jones", "Leaking radiator")
    sent = database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)
    database.mark_quote_sent(sent, "+447700900123")
    accepted = database.save_quote(1, "Ms Brown", "New tap", "NT", 9000)
    database.mark_quote_sent(accepted, "+447700900124")
    database.accept_quote(accepted)

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert "Morning, Dave</h1>" in text or "Afternoon, Dave</h1>" in text or "Evening, Dave</h1>" in text
    assert "Mrs Jones" in text and "Owed to you" in text
    # The job counts went: the lists underneath already show them.
    assert "Jobs today" not in text and "Next 7 days" not in text
    # An accepted quote needs booking in. One the customer hasn't answered shows apart from it, further down.
    assert "<strong>Ms Brown</strong> said yes" in text
    waiting = text[text.index("Waiting for an answer"):]
    assert "<strong>Mr Smith</strong>" in waiting and "Boiler service · sent today" in waiting and "Ms Brown" not in waiting
    # New job and New quote are in the + menu on every page, not big buttons on Today.
    assert text.count('href="/new/quote"') == 1
    assert 'href="/me" aria-current="page"' in text


def age_invoice(invoice_id, days):
    """Make an invoice look as if it was made days ago."""
    with Session(database.engine) as session:
        invoice = session.get(database.Invoice, invoice_id)
        invoice.time = database.now_utc() - timedelta(days=days)
        session.add(invoice)
        session.commit()


def test_today_shows_the_money_and_a_banner_only_when_something_is_overdue(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    late = database.save_invoice(1, database.save_quote(1, "Mrs Jones", "Boiler", "BS", 125050), "12 Test Road")
    database.save_invoice(1, database.save_quote(1, "Mr Smith", "Tap", "TP", 8500), "4 Test Lane")
    cookie = as_cookie(log_in())

    text = client.get("/me", headers=cookie).text
    assert 'Owed to you</span><span class="value">£1,335.50</span>' in text and "2 unpaid invoices</span>" in text
    assert 'class="banner" href="/money"' not in text

    # 14 days to pay, so 15 days old is overdue. Paying the other one moves it to "Paid this month".
    age_invoice(late.id, 15)
    database.mark_paid(1, 2)
    text = client.get("/me", headers=cookie).text
    assert 'class="banner" href="/money"' in text and "1 invoice overdue</strong>" in text
    assert 'Owed to you</span><span class="value">£1,250.50</span>' in text and "1 unpaid invoice</span>" in text
    assert 'Paid this month</span><span class="value">£85.00</span>' in text


def test_today_with_nothing_booked_offers_to_schedule_a_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    today = diary.uk_now(database.now_utc()).date()

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert "Nothing booked today" in text and f'href="/new/job?day={today.isoformat()}"' in text
    assert "Nothing else in the next 7 days" in text
    # Parts with nothing in them are left out.
    shown = text[text.index("<main>"):]
    for part in ("to finish off", "Waiting for an answer", "To book in", "Missed calls", "New requests"):
        assert part not in shown


def test_today_counts_jobs_to_finish_off(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    today = diary.uk_now(database.now_utc())
    for name, days_ago, last_day in [("Mrs Late", 2, None), ("Mrs Still On", 2, today.date()), ("Mrs Today", 0, None)]:
        database.book_job(database.save_job(1, name, "New tap"), today - timedelta(days=days_ago), last_day)
    done = database.save_job(1, "Mr Done", "New tap")
    database.book_job(done, today - timedelta(days=3))
    database.mark_job_done(done)

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert "1 job to finish off" in text and 'href="/jobs#needs-finishing"' in text


def test_coming_up_shows_a_long_job_once_with_its_last_day(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    start = diary.uk_now(database.now_utc()).date() + timedelta(days=1)
    job_id = database.save_job(1, "Mrs Patel", "Bathroom refit")
    database.book_job(job_id, datetime(start.year, start.month, start.day, 8, tzinfo=diary.UK), start + timedelta(days=2))

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert text.count("Bathroom refit") == 1 and "Until " in text


def test_customer_details_cant_run_code_in_the_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    book_today(1, "<script>alert(1)</script>", "Tap")

    text = client.get("/me", headers=as_cookie(log_in())).text

    # Jinja2 escapes it, so it shows as text instead of running.
    assert "<script>alert(1)</script>" not in text
    assert "&lt;script&gt;" in text


def test_customers_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator", address="12 Test Road")
    database.save_job(1, "mrs jones", "Boiler")
    database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)

    text = client.get("/customers", headers=as_cookie(log_in())).text

    assert "Mrs Jones</strong>" in text and "2 jobs" in text
    assert "Mr Smith</strong>" in text and "0 jobs" in text


def customer_id(name="Mrs Jones", client_id=1):
    """Return the id of this client's customer with this name."""
    return next(c["id"] for c in database.customers_for(client_id) if c["name"] == name)


def test_customer_page_shows_everything_for_that_customer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Leaking radiator", customer_phone="+447700900123")
    quote_id = database.save_quote(1, "mrs jones", "New radiator", "NR", 42000)
    database.save_invoice(1, quote_id, "12 Test Road")
    database.save_job(1, "Mr Smith", "Boiler")

    text = client.get(f"/customers/{customer_id()}", headers=as_cookie(log_in())).text

    assert "Leaking radiator" in text and "New radiator" in text and "£420.00" in text
    assert "INV-0001" in text and 'href="tel:+447700900123"' in text
    assert "Boiler" not in text


def test_customer_list_links_to_each_customer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")

    text = client.get("/customers", headers=as_cookie(log_in())).text

    assert f'href="/customers/{customer_id()}"' in text


def test_notes_are_saved_and_shown(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"

    response = client.post(f"{path}/notes", data={"notes": " Side gate, dog in garden "}, headers=cookie,
                           follow_redirects=False)

    assert response.status_code == 303
    assert "Side gate, dog in garden</textarea>" in client.get(path, headers=cookie).text
    assert "Side gate, dog in garden" in client.get("/customers", headers=cookie).text


def test_changing_details_updates_open_jobs_but_not_finished_ones(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    old = database.save_job(1, "Mrs Jones", "Old job", customer_phone="+447700900111")
    database.mark_job_done(old)
    open_job = database.save_job(1, "Mrs Jones", "New job", customer_phone="+447700900111")
    cookie = as_cookie(log_in())

    client.post(f"/customers/{customer_id()}/details", headers=cookie,
                data={"phone": "07700 900999", "address": "12 Test Road\n\nLiverpool "})

    assert database.get_job(open_job).customer_phone == "+447700900999"
    assert database.get_job(open_job).address == "12 Test Road\nLiverpool"
    assert database.get_job(old).customer_phone == "+447700900111"
    assert database.customers_for(1)[0]["phone"] == "+447700900999"


def test_a_bad_phone_number_changes_nothing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900111")
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"

    response = client.post(f"{path}/details", headers=cookie, data={"phone": "12345", "address": ""},
                           follow_redirects=False)

    assert "doesn't look like a UK phone number" in client.get(response.headers["location"], headers=cookie).text
    assert database.get_job(job_id).customer_phone == "+447700900111"


def test_uk_phone():
    assert web.uk_phone("07700 900123") == "+447700900123"
    assert web.uk_phone("+44 151 496 0000") == "+441514960000"
    assert web.uk_phone("0151 496 0000") == "+441514960000"
    for way in ("7700900123", "7700 900123", "447700900123", "0044 7700 900123", "+44 (0)7700 900123"):
        assert web.uk_phone(way) == "+447700900123", way
    assert web.uk_phone("  ") == ""
    for bad in ["12345", "0800 123 4567", "+1 212 555 0100"]:
        assert web.uk_phone(bad) is None, bad


def test_pretty_phone():
    assert web.pretty_phone("+447700900123") == "07700 900123"
    assert web.pretty_phone("+441514960000") == "0151 496 0000"
    assert web.pretty_phone("+442079460018") == "020 7946 0018"
    assert web.pretty_phone("+441134960000") == "0113 496 0000"
    assert web.pretty_phone("+441632960000") == "01632 960000"
    assert web.pretty_phone("+443001234567") == "0300 123 4567"
    # Anything else is shown as it was saved.
    assert web.pretty_phone("+12125550100") == "+12125550100" and web.pretty_phone(None) == ""


def test_customer_cards_have_call_directions_history_and_new_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900123", address="12 Test Road\nL18 2AB")
    database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)

    text = client.get("/customers", headers=as_cookie(log_in())).text
    cards = {card.split("<strong>")[1].split("<")[0]: card for card in text.split('<div class="cust"')[1:]}
    jones, smith = cards["Mrs Jones"], cards["Mr Smith"]
    number = customer_id()

    assert "12 Test Road, L18\u00a02AB" in jones and "Not visited yet · 1 job</span>" in jones
    assert 'href="tel:+447700900123"' in jones and "query=12%20Test%20Road%2C%20L18%202AB" in jones
    assert f'href="/customers/{number}#history" aria-label="History for Mrs Jones"' in jones
    assert f'href="/new/job?customer={number}"' in jones
    # Search finds them however the number or postcode is typed, so both ways are in what it searches.
    assert "+447700900123 07700 900123" in jones.split(">")[0]
    # No phone or address: Call and Directions are greyed out in their places, and don't do anything.
    assert smith.count('<span class="off">') == 2 and '<span class="off">' not in jones
    assert "tel:" not in smith and "maps" not in smith and "History for Mr Smith" in smith
    assert 'href="/new/job?new=customer"' in text


def test_a_customer_shows_what_they_owe_and_their_last_visit(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    now = database.now_utc()
    for name, days in [("Mrs Late", -20), ("Mrs Soon", 3), ("Mr Off", -5)]:
        job_id = database.save_job(1, name, "New tap", address="4 test lane\nengland\nl17 4aa")
        database.book_job(job_id, now + timedelta(days=days))
    database.cancel_job(job_id)
    for days_ago in (30, 1):
        quote_id = database.save_quote(1, "mrs late", "New tap", "NT", 9000)
        age_invoice(database.save_invoice(1, quote_id, "4 test lane").id, days_ago)
    paid = database.save_quote(1, "Mrs Late", "Old tap", "OT", 5000)
    database.mark_paid(1, database.save_invoice(1, paid, "4 test lane").number)
    cookie = as_cookie(log_in())

    cards = {card.split("<strong>")[1].split("<")[0]: card for card in client.get("/customers", headers=cookie).text.split('<div class="cust"')[1:]}
    late = next(card for name, card in cards.items() if name.lower() == "mrs late")
    visited = web.short_date(diary.to_uk(now - timedelta(days=20)).date())

    assert "Owes £180.00" in late and "badge overdue" in late and f"Last visit {visited}" in late
    # A day still to come, or a cancelled job, isn't a visit.
    assert "Not visited yet" in cards["Mrs Soon"] and "Owes" not in cards["Mrs Soon"] and "Not visited yet" in cards["Mr Off"]

    number = late.split('href="/customers/')[1].split('"')[0]
    text = client.get(f"/customers/{number}", headers=cookie).text
    assert "Owes you" in text and "£90.00 of it is overdue" in text
    assert "£50.00 so far" in text.split('id="payments"')[1]
    # Tidied where it shows, but the box to change it has what they typed.
    assert "4 Test Lane, L17 4AA" in text and "4 test lane\nengland\nl17 4aa</textarea>" in text


def test_no_customers_yet(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = client.get("/customers", headers=as_cookie(log_in())).text

    assert "No customers yet" in text and 'id="find"' not in text


def test_new_customer_is_the_new_job_form_headed_new_customer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    adding = client.get("/new/job?new=customer", headers=cookie).text
    assert "<h1>New customer</h1>" in adding and 'action="/new/job"' in adding
    assert 'href="/customers" aria-current="page"' in adding
    assert "<h1>New job</h1>" in client.get("/new/job", headers=cookie).text


def test_customer_page_has_their_buttons_at_the_top_and_asks_before_mark_as_paid(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900123", address="12 Test Road")
    invoice = database.save_invoice(1, database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000), "12 Test Road")
    age_invoice(invoice.id, 20)
    database.save_job(1, "Mr Smith", "Boiler")
    cookie = as_cookie(log_in())

    text = client.get(f"/customers/{customer_id()}", headers=cookie).text
    top = text.split('class="profile-lists"')[0]
    assert "07700 900123" in top and 'href="tel:+447700900123"' in top and "query=12%20Test%20Road" in top
    assert f'href="/new/job?customer={customer_id()}"' in top and f'href="/new/quote?customer={customer_id()}"' in top
    assert "6 days overdue" in text and "Not sent yet" in text
    assert '''action="/invoices/1/paid" data-confirm="Mark INV-0001 as paid? That's £420.00 from Mrs Jones."''' in text

    # Nothing to call or find yet: a link to add them instead.
    smith = client.get(f"/customers/{customer_id('Mr Smith')}", headers=cookie).text
    assert "Add a phone number" in smith and "Add an address" in smith and "tel:" not in smith


def test_not_found_pages_offer_a_way_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    for path, button in [("/jobs/99", 'href="/jobs">See all jobs'), ("/customers/99", 'href="/customers">See all customers'),
                         ("/quote/99", 'href="/money?show=quotes">See open quotes'),
                         ("/my/quotes/99.pdf", 'href="/money?show=quotes">See open quotes'),
                         ("/my/invoices/99.pdf", 'href="/money">Go to Money')]:
        response = client.get(path, headers=cookie)
        assert response.status_code == 404 and button in response.text, path


def test_nobody_can_open_or_change_another_clients_customer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    database.save_job(2, "Their Customer", "Their job", customer_phone="+447700900222")
    theirs = customer_id("Their Customer", client_id=2)
    cookie = as_cookie(log_in(OWNER))

    response = client.get(f"/customers/{theirs}", headers=cookie)
    for kind, data in [("notes", {"notes": "hacked"}), ("details", {"phone": "07700900999", "address": ""})]:
        client.post(f"/customers/{theirs}/{kind}", data=data, headers=cookie, follow_redirects=False)

    assert response.status_code == 404 and "Their Customer" not in response.text
    assert database.customers_for(2)[0]["notes"] == ""
    assert database.customers_for(2)[0]["phone"] == "+447700900222"


def test_a_logged_in_owner_can_open_their_quote_and_invoice_pdfs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000)
    invoice_id = database.save_invoice(1, quote_id, "12 Test Road").id
    cookie = as_cookie(log_in())

    for path in [f"/my/quotes/{quote_id}.pdf", f"/my/invoices/{invoice_id}.pdf"]:
        response = client.get(path, headers=cookie)
        assert response.status_code == 200, path
        assert response.content.startswith(b"%PDF"), path


def test_nobody_can_open_another_clients_pdfs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    database.save_business_details(2, legal_name="Them", address="2 Test Street", ref_letters="TH", bank_details="Bank")
    quote_id = database.save_quote(2, "Their Customer", "Their work", "TW", 31337)
    invoice_id = database.save_invoice(2, quote_id, "Their Road").id
    cookie = as_cookie(log_in(OWNER))

    for path in [f"/my/quotes/{quote_id}.pdf", f"/my/invoices/{invoice_id}.pdf"]:
        response = client.get(path, headers=cookie)
        assert response.status_code == 404 and not response.content.startswith(b"%PDF"), path
        assert client.get(path).status_code == 401, path


def test_job_done_button_marks_the_job_done_and_undo_puts_it_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = book_today(1, "Mrs Jones", "Leaking radiator")
    cookie = as_cookie(log_in())
    assert 'action="/jobs/1/done"' in client.get("/me", headers=cookie).text

    response = client.post("/jobs/1/done", data={"back": "/me"}, headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/me?did=done&n=1"
    assert database.get_job(job_id).status == "done"
    page = client.get(response.headers["location"], headers=cookie).text
    assert "J1 marked done." in page and 'action="/undo"' in page
    assert 'action="/jobs/1/done"' not in page

    client.post("/undo", data={"back": "/me"}, headers=cookie, follow_redirects=False)
    assert database.get_job(job_id).status == "booked"


def test_mark_as_paid_button(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000)
    database.save_invoice(1, quote_id, "12 Test Road")
    cookie = as_cookie(log_in())
    assert 'action="/invoices/1/paid"' in client.get("/money", headers=cookie).text

    response = client.post("/invoices/1/paid", data={"back": "/money"}, headers=cookie, follow_redirects=False)

    assert database.unpaid_invoices(1) == []
    assert "INV-0001 marked as paid." in client.get(response.headers["location"], headers=cookie).text


def test_buttons_only_go_back_to_our_own_pages(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    book_today(1, "Mrs Jones", "Leaking radiator")
    cookie = as_cookie(log_in())

    for where in ["https://example.com", "//example.com", "/customers/1/../../evil"]:
        response = client.post("/jobs/1/done", data={"back": where}, headers=cookie, follow_redirects=False)
        assert response.headers["location"].startswith("/me?"), where


def test_nobody_can_finish_or_mark_paid_another_clients_work(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    job_id = book_today(2, "Their Customer", "Their job")
    quote_id = database.save_quote(2, "Their Customer", "Their work", "TW", 31337)
    database.save_invoice(2, quote_id, "Their Road")
    cookie = as_cookie(log_in(OWNER))

    client.post("/jobs/1/done", headers=cookie, follow_redirects=False)
    client.post("/invoices/1/paid", headers=cookie, follow_redirects=False)

    assert database.get_job(job_id).status == "booked"
    assert len(database.unpaid_invoices(2)) == 1


def test_jobs_tab_splits_open_done_and_cancelled(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Open job")
    database.mark_job_done(database.save_job(1, "Mr Smith", "Done job"))
    database.cancel_job(database.save_job(1, "Ms Brown", "Cancelled job"))
    cookie = as_cookie(log_in())

    open_jobs = client.get("/jobs", headers=cookie).text
    done = client.get("/jobs?show=done", headers=cookie).text
    cancelled = client.get("/jobs?show=cancelled", headers=cookie).text

    assert "Open job" in open_jobs and "Done job" not in open_jobs and 'href="/jobs/1"' in open_jobs
    assert "Done job" in done and "Open job" not in done
    assert "Cancelled job" in cancelled and "Open job" not in cancelled


def edit(number, cookie, **fields):
    """Post the job page's form, with sensible values for anything not given."""
    data = {"work": "Leaking radiator", "phone": "", "address": "", "day": "", "at": "", "last_day": ""} | fields
    return client.post(f"/jobs/{number}/edit", data=data, headers=cookie, follow_redirects=False)


def test_editing_a_job_saves_its_details_and_booking(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())

    response = edit(1, cookie, work="New radiator", phone="07700 900123", address="12 Test Road\nLiverpool",
                    day="2026-12-03", at="09:30")

    job = database.get_job(job_id)
    assert response.headers["location"] == "/jobs/1?did=saved&n=1"
    assert (job.work, job.customer_phone, job.address) == ("New radiator", "+447700900123", "12 Test Road\nLiverpool")
    assert job.status == "booked" and diary.to_uk(job.starts_at).strftime("%Y-%m-%d %H:%M") == "2026-12-03 09:30"
    page = client.get("/jobs/1", headers=cookie).text
    assert 'value="2026-12-03"' in page and 'value="09:30"' in page


def test_a_blank_date_takes_a_job_out_of_the_diary(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = book_today(1, "Mrs Jones", "Leaking radiator")

    edit(1, as_cookie(log_in()))

    job = database.get_job(job_id)
    assert job.starts_at is None and job.status == "logged"


def test_undo_puts_back_an_edited_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = book_today(1, "Mrs Jones", "Leaking radiator", phone="+447700900111")
    cookie = as_cookie(log_in())

    edit(1, cookie, work="Something else", phone="07700900999")
    client.post("/undo", data={"back": "/jobs/1"}, headers=cookie, follow_redirects=False)

    job = database.get_job(job_id)
    assert (job.work, job.customer_phone, job.status) == ("Leaking radiator", "+447700900111", "booked")


def test_bad_job_edits_change_nothing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())

    for fields, problem in [({"work": " "}, "work"), ({"phone": "123"}, "phone"),
                            ({"day": "2026-12-03", "last_day": "2026-12-01"}, "date"), ({"day": "soon"}, "date")]:
        response = edit(1, cookie, **fields)
        assert response.headers["location"] == f"/jobs/1?problem={problem}", fields
    assert database.get_job(job_id).work == "Radiator"


def test_cancel_button_cancels_and_undo_brings_it_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = book_today(1, "Mrs Jones", "Leaking radiator")
    cookie = as_cookie(log_in())

    response = client.post("/jobs/1/cancel", headers=cookie, follow_redirects=False)

    assert database.get_job(job_id).status == "cancelled"
    assert "J1 cancelled." in client.get(response.headers["location"], headers=cookie).text
    client.post("/undo", data={"back": "/jobs/1"}, headers=cookie, follow_redirects=False)
    assert database.get_job(job_id).status == "booked"


def test_a_job_with_no_quote_can_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Test job")
    cookie = as_cookie(log_in())
    # An earlier change to it, so UNDO afterwards has a deleted job to cope with.
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CANCEL J1")

    client.post("/jobs/1/delete", headers=cookie, follow_redirects=False)
    assert database.get_job(job_id) is not None, "needs the confirm"
    response = client.post("/jobs/1/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    assert database.get_job(job_id) is None
    assert response.headers["location"] == "/jobs?did=deleted&n=1"
    client.post("/undo", headers=cookie, follow_redirects=False)
    assert client.get("/jobs/1", headers=cookie).status_code == 404


def test_a_job_with_a_quote_cant_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=job_id)
    cookie = as_cookie(log_in())

    page = client.get("/jobs/1", headers=cookie).text
    client.post("/jobs/1/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    assert 'action="/jobs/1/delete"' not in page
    assert database.get_job(job_id) is not None


def test_nobody_can_see_or_change_another_clients_jobs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    job_id = book_today(2, "Their Customer", "Their job")
    cookie = as_cookie(log_in(OWNER))

    assert client.get("/jobs/1", headers=cookie).status_code == 404
    assert "Their Customer" not in client.get("/jobs", headers=cookie).text
    edit(1, cookie, work="hacked")
    client.post("/jobs/1/cancel", headers=cookie, follow_redirects=False)
    client.post("/jobs/1/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    job = database.get_job(job_id)
    assert (job.work, job.status) == ("Their job", "booked")


def test_money_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    for name, pence in [("Mrs Jones", 125050), ("Mr Smith", 8500)]:
        quote_id = database.save_quote(1, name, "Work", "WK", pence)
        database.save_invoice(1, quote_id, "12 Test Road")
    database.mark_paid(1, 2)
    cookie = as_cookie(log_in())

    text = client.get("/money", headers=cookie).text
    assert '<span class="big num">£1,250.50</span>' in text and "1 invoice</span>" in text
    assert "of it is overdue" not in text
    assert '<span class="big num in">£85.00</span>' in text.split("Paid this month")[1]
    assert 'href="/money?show=outstanding" aria-current="page">Unpaid <span class="count">1</span>' in text
    assert "INV-0001" in text and "Not paid yet" in text and "INV-0002" not in text

    paid = client.get("/money?show=paid", headers=cookie).text
    assert "INV-0002" in paid and ">Mr Smith</a>" in paid and "Paid</span>" in paid and "INV-0001" not in paid
    # Invoiced quotes are done with, so there are no open quotes until a new one.
    assert "No open quotes" in client.get("/money?show=quotes", headers=cookie).text
    database.save_quote(1, "Mr Khan", "New boiler", "BLR", 220000)
    quotes = client.get("/money?show=quotes", headers=cookie).text
    assert "New boiler" in quotes and "Not finished</span>" in quotes and 'href="/quote/3"' in quotes
    # Anything else in the address just shows the outstanding list.
    assert 'href="/money?show=outstanding" aria-current="page"' in client.get("/money?show=nonsense", headers=cookie).text


def test_money_puts_the_most_overdue_first_with_its_due_date(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    for name, days_old in [("Mrs Jones", 20), ("Mr Smith", 40), ("Ms Brown", 3)]:
        invoice = database.save_invoice(1, database.save_quote(1, name, "Work", "WK", 10000), "12 Test Road")
        age_invoice(invoice.id, days_old)
    cookie = as_cookie(log_in())

    text = client.get("/money", headers=cookie).text

    # Overdue ones sit at the top of "Unpaid", most overdue first, and the summary says how much.
    assert "£200.00 of it is overdue" in text and "3 invoices</span>" in text
    assert text.index("Mr Smith") < text.index("Mrs Jones") < text.index("Ms Brown")
    # Old links to ?show=overdue still work and show only the overdue ones.
    assert "Ms Brown" not in client.get("/money?show=overdue", headers=cookie).text
    assert "26 days overdue" in text and "6 days overdue" in text
    # The same due date as the PDF: the invoice date plus 14 days to pay.
    due = database.get_invoice_by_number(1, 2).time + timedelta(days=14)
    assert f"Due {due.day} {due:%b %Y}" in text


def test_money_says_once_when_everything_is_overdue(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    for name in ("Mrs Jones", "Mr Smith"):
        invoice = database.save_invoice(1, database.save_quote(1, name, "Work", "WK", 10000), "12 Test Road")
        age_invoice(invoice.id, 20)

    text = client.get("/money", headers=as_cookie(log_in())).text

    assert "All of it is overdue" in text and "£200.00 of it is overdue" not in text
    # One tag each, not "Overdue" and the days as well.
    for row in text.split('<li class="inv">')[1:3]:
        assert row.count("overdue</span>") == 1 and "6 days overdue" in row


def test_settings_show_how_many_prices_are_saved(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    assert "None saved yet" in client.get("/settings", headers=cookie).text
    client.post("/prices/save", data={"name": "Boiler service", "price": "85"}, headers=cookie)
    assert "1 saved" in client.get("/settings", headers=cookie).text


def test_money_has_one_main_button_per_invoice(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, database.save_quote(1, "Mrs Jones", "Work", "WK", 10000), "12 Test Road")
    sent = database.save_invoice(1, database.save_quote(1, "Mr Smith", "Work", "WK", 8500), "4 Test Lane")
    with Session(database.engine) as session:
        invoice = session.get(database.Invoice, sent.id)
        invoice.sent_at = database.now_utc()
        session.add(invoice)
        session.commit()
    cookie = as_cookie(log_in())

    text = client.get("/money?show=outstanding", headers=cookie).text

    # Not sent yet: Send is the main button. Sent: Mark as paid, which asks first.
    first, second = text.split('<li class="inv">')[1:3]
    assert 'action="/invoices/1/send"' in first and "Not sent yet" in first
    assert 'action="/invoices/2/paid" data-confirm="Mark INV-0002 as paid? That&#39;s £85.00 from Mr Smith."' in second
    assert "/invoices/2/send" not in second and 'value="/money?show=outstanding"' in second
    # The button brings them back to the same list.
    response = client.post("/invoices/2/paid", data={"back": "/money?show=overdue"}, headers=cookie, follow_redirects=False)
    assert response.headers["location"] == "/money?show=overdue&did=paid&n=2"


def test_download_gives_a_spreadsheet_file(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.get("/download", headers=as_cookie(log_in()))

    assert response.headers["content-type"] == export.XLSX
    assert response.headers["content-disposition"].startswith('attachment; filename="ask-jack-')


def test_download_brings_job_photos_in_a_zip(monkeypatch, tmp_path):
    from zipfile import ZipFile

    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Leaking radiator", "+447700900111", "12 Test Road")
    other = database.save_job(1, "Mr O'Brien/Smith", "Tap", "+447700900222", "4 Test Lane")
    for job in (job_id, job_id, other):
        database.add_job_photo(1, job, made_up_photo((40, 30)))
    add_other_client()
    database.add_job_photo(2, database.save_job(2, "Their Customer", "Their job", "+447700900333", "Their Road"), made_up_photo((40, 30)))

    response = client.get("/download", headers=as_cookie(log_in()))

    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].endswith('.zip"')
    names = ZipFile(BytesIO(response.content)).namelist()
    assert sorted(name for name in names if name.endswith(".jpg")) == [
        "Job photos/J1 Mrs Jones/1.jpg", "Job photos/J1 Mrs Jones/2.jpg", "Job photos/J2 Mr O'Brien Smith/1.jpg",
    ]
    sheet_name = next(name for name in names if name.endswith(".xlsx"))
    jobs = load_workbook(BytesIO(ZipFile(BytesIO(response.content)).read(sheet_name)))["Jobs"]
    assert [row[-2] for row in jobs.iter_rows(values_only=True)] == ["Photos", 2, 1]


def test_download_brings_receipt_photos_but_never_another_clients(monkeypatch, tmp_path):
    from datetime import date
    from zipfile import ZipFile

    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials",
                          photo_id=database.hold_receipt_photo(1, made_up_photo((40, 30))))
    add_other_client()
    database.save_expense(2, date(2026, 12, 14), "Their Shop", 31337, "materials",
                          photo_id=database.hold_receipt_photo(2, made_up_photo((40, 30))))

    response = client.get("/download", headers=as_cookie(log_in()))

    bundle = ZipFile(BytesIO(response.content))
    assert [name for name in bundle.namelist() if name.endswith(".jpg")] == ["Receipts/2026-12-14 Screwfix 1.jpg"]
    sheet_name = next(name for name in bundle.namelist() if name.endswith(".xlsx"))
    expenses = load_workbook(BytesIO(bundle.read(sheet_name)))["Expenses"]
    assert [row[1] for row in expenses.iter_rows(values_only=True)] == ["Shop", "Screwfix"]


def test_no_page_shows_another_clients_data(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    book_today(2, "Their Customer", "Their job")
    # An amount that can't turn up anywhere else on the page by chance.
    quote_id = database.save_quote(2, "Their Customer", "Their work", "TW", 31337)
    database.save_invoice(2, quote_id, "Their Road")
    cookie = log_in(OWNER)

    for path in ["/me", "/jobs", "/jobs?show=done", "/customers", "/money"]:
        text = client.get(path, headers=as_cookie(cookie)).text
        assert "Their Customer" not in text and "313.37" not in text, path
    rows = load_workbook(BytesIO(client.get("/download", headers=as_cookie(cookie)).content))
    assert all(sheet.max_row == 1 for sheet in rows if sheet.title != "Prices")


def test_every_page_needs_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    for path in ["/me", "/jobs", "/jobs/1", "/customers", "/customers/1", "/money", "/download"]:
        assert client.get(path).status_code == 401, path
    for path in ["/customers/1/notes", "/customers/1/details", "/jobs/1/done", "/invoices/1/paid", "/undo",
                 "/jobs/1/edit", "/jobs/1/cancel", "/jobs/1/delete"]:
        assert client.post(path).status_code == 401, path


def sent_quote(monkeypatch, tmp_path, status="final", review_link="https://g.page/r/test/review"):
    """Save quote 1 for Mrs Jones, and return the path of her quote page."""
    use_fakes(monkeypatch, tmp_path)
    database.save_business_details(
        1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank", review_link=review_link
    )
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    quote_id = database.save_quote(1, "Mrs Jones", "Bathroom refit", "BR", 125050, ["Fit basin"])
    if status == "final":
        database.finish_quote(1, quote_id)
    return quotes.customer_quote_link(quote_id, database.now_utc()).removeprefix(settings.PUBLIC_URL)


def test_the_customer_sees_their_quote(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)

    text = client.get(path).text

    assert "Bathroom refit" in text and "£1,250.50" in text and "Fit basin" in text
    assert "Accept quote" in text
    assert "Test Plumbing" in text


def test_accepting_tells_the_tradesperson_once(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)
    texts = []
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append((to, body)))

    first = client.post(path).text
    client.post(path)

    assert "you've accepted this quote" in first
    assert database.get_quote(1).accepted_at is not None
    assert texts == [(OWNER, "Good news: Mrs Jones accepted quote Q1 for £1,250.50. Send BOOK Q1 to Jack to book it in.")]


def test_a_changed_or_old_customer_link_doesnt_work(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)

    assert client.get(path.replace("/q/1", "/q/2")).status_code == 403
    assert client.get(path.split("&sig=")[0] + "&sig=made-up").status_code == 403


def test_a_draft_has_no_customer_page(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path, status="draft")

    assert client.get(path).status_code == 403


def test_accepting_tells_the_tradesperson_on_whatsapp_when_alerts_are_on(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WHATSAPP_ACCEPTED_TEMPLATE", "HX_ACCEPTED")
    database.set_whatsapp_alerts(1, True)
    sent, texts = [], []
    monkeypatch.setattr(web, "send_template", lambda to, sid, variables: sent.append((to, sid, variables)) or "SM_1")
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append(body))

    client.post(path)

    assert sent == [(OWNER, "HX_ACCEPTED", {"1": "Mrs Jones", "2": "Q1", "3": "£1,250.50"})]
    assert texts == []
    # Kept, so it goes by text if WhatsApp doesn't deliver it.
    assert "accepted quote Q1" in database.pop_pending_alert("SM_1")[1]


def test_accepting_texts_the_tradesperson_if_whatsapp_fails(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WHATSAPP_ACCEPTED_TEMPLATE", "HX_ACCEPTED")
    database.set_whatsapp_alerts(1, True)
    texts = []

    def broken(to, sid, variables):
        raise RuntimeError("Twilio is down")

    monkeypatch.setattr(web, "send_template", broken)
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append(body))

    client.post(path)

    assert texts == ["Good news: Mrs Jones accepted quote Q1 for £1,250.50. Send BOOK Q1 to Jack to book it in."]


def test_ticking_the_review_box_records_consent(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: None)

    client.post(path, data={"review_ok": "yes"})

    assert database.get_quote(1).review_ok is True


def test_no_review_box_if_the_business_has_no_review_link(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path, review_link="")

    assert 'name="review_ok"' not in client.get(path).text


def test_the_review_box_starts_unticked(monkeypatch, tmp_path):
    path = sent_quote(monkeypatch, tmp_path)
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: None)

    page = client.get(path).text
    client.post(path)

    assert 'name="review_ok" value="yes"' in page.split("<main>")[1] and " checked" not in page.split("<main>")[1]
    assert database.get_quote(1).review_ok is False


def details_form(**changes):
    """A filled-in Settings form, with any fields changed."""
    return {"legal_name": "Test Person t/a Test Plumbing", "address": "1 Test Street\r\nLiverpool",
            "ref_letters": "tp", "payment_days": "14", "bank_details": "Test Bank\r\n00-00-00 12345678",
            "contact": "07700 900123", "brand_colour": "#2563eb", "last_invoice": "243",
            "last_quote": "87", "review_link": ""} | changes


def test_a_tradesperson_fills_in_their_own_details(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    assert "Your details" in client.get("/settings", headers=cookie).text

    response = client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/settings?did=details&n=0"
    details = database.get_business_details(1)
    assert (details.ref_letters, details.invoice_start, details.quote_start) == ("TP", 244, 88)
    assert details.address == "1 Test Street\nLiverpool"
    assert "Your details are saved." in client.get(response.headers["location"], headers=cookie).text


def test_a_mistake_in_the_details_keeps_what_was_typed(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post("/settings/details", data=details_form(ref_letters="TOOLONG"),
                           headers=as_cookie(log_in()))

    assert "Use 2 to 4 reference letters" in response.text
    assert "Test Person t/a Test Plumbing" in response.text
    assert database.get_business_details(1) is None


def test_a_review_link_must_be_a_proper_web_address(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post("/settings/details", data=details_form(review_link="javascript:alert(1)"),
                           headers=as_cookie(log_in()))

    assert "must start with https://" in response.text


def test_changing_bank_details_texts_the_owner_and_james(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)
    assert texted == []  # filling them in the first time isn't a change

    client.post("/settings/details", data=details_form(contact="07700 900999"), headers=cookie, follow_redirects=False)
    assert texted == []  # nor is changing something else

    client.post("/settings/details", data=details_form(bank_details="Other Bank\n11-11-11 87654321"),
                headers=cookie, follow_redirects=False)
    assert texted == [OWNER, "+447700900321"]


def test_settings_hide_the_bank_details_until_change_is_tapped(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    # Nothing saved yet: every section is open to fill in, and the bank box is there to type in.
    first = client.get("/settings", headers=cookie).text
    assert 'class="save-bar dirty"' in first and "Not saved yet" in first
    assert first.count('<details class="fold stack" open>') == 5 and "•••• " not in first
    assert '<textarea id="bank_details" name="bank_details" rows="4" required>' in first

    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)
    text = client.get("/settings", headers=cookie).text
    # Saved: the sections fold away, the bank details show only their last 4 digits until Change is tapped,
    # and they're still sent with the form so saving something else keeps them.
    assert '<details class="fold stack" open>' not in text and text.count('<details class="fold stack">') == 5
    assert "•••• 5678" in text and "Account ending 5678" in text and "data-reveal" in text
    assert 'required hidden>Test Bank\r\n00-00-00 12345678</textarea>' in text or 'required hidden>Test Bank\n00-00-00 12345678</textarea>' in text
    assert 'class="save-bar"' in text and "Save changes" in text


def test_settings_show_a_mistake_with_everything_open_and_unhidden(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    text = client.post("/settings/details", data=details_form(ref_letters="X"), headers=cookie).text

    assert 'class="problem"' in text and text.count('<details class="fold stack" open>') == 5 and "•••• " not in text


def test_notification_switches(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    database.set_plan(1, "plus")

    text = client.get("/settings", headers=cookie).text
    assert "By text message" in text and "Use WhatsApp" in text and 'aria-checked="true" aria-labelledby="reminders-title"' in text

    alerts = flash_after(client.post("/settings/preferences", data={"setting": "alerts", "on": "yes"},
                                     headers=cookie, follow_redirects=False), cookie)
    assert database.whatsapp_alerts_on(1) and "Missed-call alerts will come on WhatsApp" in alerts and "Use texts instead" in alerts
    reminders = flash_after(client.post("/settings/preferences", data={"setting": "reminders", "on": "no"},
                                        headers=cookie, follow_redirects=False), cookie)
    assert database.get_client(1).reminders_on is False and "reminders to customers are off" in reminders and 'aria-checked="false" aria-labelledby="reminders-title"' in reminders
    for name, flash in (("text_back", "Text-back is paused"), ("nudges", "ask about chasing quotes."),
                        ("reviews", "Review requests are off")):
        text = flash_after(client.post("/settings/preferences", data={"setting": name, "on": "no"},
                                       headers=cookie, follow_redirects=False), cookie)
        assert flash in text
    saved = database.get_client(1)
    assert not (saved.text_back_on or saved.nudges_on or saved.reviews_on)
    # Anything else changes nothing, and it needs logging in.
    client.post("/settings/preferences", data={"setting": "plan", "on": "yes"}, headers=cookie)
    assert client.post("/settings/preferences", data={"setting": "alerts", "on": "no"}, follow_redirects=False).status_code in (302, 303, 401)
    assert database.whatsapp_alerts_on(1)


def test_starter_only_sees_and_switches_missed_calls(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    database.set_plan(1, "starter")

    text = client.get("/settings", headers=cookie).text
    assert "Missed-call text-back" in text and "Day-before reminders" not in text and "Review requests" not in text

    client.post("/settings/preferences", data={"setting": "reviews", "on": "no"}, headers=cookie)
    client.post("/settings/preferences", data={"setting": "text_back", "on": "no"}, headers=cookie)
    assert database.get_client(1).reviews_on is True and database.get_client(1).text_back_on is False


def test_pro_sees_text_back_but_not_the_pro_plus_switches(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    text = client.get("/settings", headers=cookie).text
    assert "Missed-call text-back" in text and "Day-before reminders" not in text and "Quote follow-ups" not in text

    client.post("/settings/preferences", data={"setting": "reminders", "on": "no"}, headers=cookie)
    assert database.get_client(1).reminders_on is True


def test_settings_has_the_account_buttons(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = client.get("/settings", headers=as_cookie(log_in())).text

    assert 'href="/download"' in text and 'action="/logout"' in text and 'href="/prices"' in text


def test_a_tradesperson_adds_their_own_logo(monkeypatch, tmp_path):
    from test_logos import picture
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    client.post("/settings/logo", headers=cookie, follow_redirects=False,
                files={"logo": ("logo.png", picture(), "image/png")})

    assert database.get_business_details(1).logo.startswith(b"\x89PNG")
    assert client.get("/settings/logo.png", headers=cookie).content.startswith(b"\x89PNG")


def test_settings_only_ever_touch_your_own_details(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    database.save_business_details(2, legal_name="Their Business", address="2 Test Street", ref_letters="TH",
                                   bank_details="Their Bank")
    cookie = as_cookie(log_in(OWNER))

    assert "Their Bank" not in client.get("/settings", headers=cookie).text
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    assert database.get_business_details(2).bank_details == "Their Bank"
    assert client.get("/settings").status_code == 401


def test_prices_can_be_added_changed_and_deleted_on_the_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    client.post("/prices/save", data={"name": "Boiler Service", "price": "85"}, headers=cookie, follow_redirects=False)
    client.post("/prices/save", data={"name": "boiler service", "price": "£90.50"}, headers=cookie, follow_redirects=False)
    assert database.get_prices(1) == [("boiler service", 9050)]
    assert 'value="90.50"' in client.get("/prices", headers=cookie).text

    client.post("/prices/delete", data={"name": "boiler service"}, headers=cookie, follow_redirects=False)
    assert database.get_prices(1) == []


def test_a_pasted_list_saves_every_line_it_can_read(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    response = client.post("/prices/paste", headers=cookie, data={
        "prices": "Boiler service 85\r\n\r\nDay rate: £250\r\ncall out charge\r\nRadiator valve - 12.50"})

    assert database.get_prices(1) == [("boiler service", 8500), ("day rate", 25000), ("radiator valve", 1250)]
    # The line it couldn't read comes back to fix, rather than being lost.
    assert "Saved 3." in response.text and "call out charge</textarea>" in response.text


def test_a_clean_paste_says_how_many_were_saved(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    response = client.post("/prices/paste", data={"prices": "tap 10\nvalve 5"}, headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/prices?did=added&n=2"
    assert "2 prices saved." in client.get(response.headers["location"], headers=cookie).text


def test_markup_is_saved_and_checked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    client.post("/prices/markup", data={"markup": "15%"}, headers=cookie, follow_redirects=False)
    bad = client.post("/prices/markup", data={"markup": "lots"}, headers=cookie)

    assert database.get_client(1).markup_percent == 15
    assert "whole number from 0 to 100" in bad.text


def test_prices_are_only_ever_your_own(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    database.set_price(2, "their secret price", 99900)
    cookie = as_cookie(log_in(OWNER))

    assert "their secret price" not in client.get("/prices", headers=cookie).text
    client.post("/prices/delete", data={"name": "their secret price"}, headers=cookie, follow_redirects=False)

    assert database.get_prices(2) == [("their secret price", 99900)]
    for path in ["/prices/save", "/prices/paste", "/prices/delete", "/prices/markup", "/settings/details"]:
        assert client.post(path).status_code == 401, path


def test_the_show_each_part_box_is_saved(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    client.post("/settings/details", data=details_form(show_breakdown="yes"), headers=cookie, follow_redirects=False)
    assert database.get_business_details(1).show_breakdown is True
    assert 'name="show_breakdown" value="yes" checked' in client.get("/settings", headers=cookie).text

    # An unticked box sends nothing at all.
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)
    assert database.get_business_details(1).show_breakdown is False


def test_the_style_and_second_colour_are_saved_and_checked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    client.post("/settings/details", data=details_form(pdf_style="clean", header_colour="#0F2A4A"),
                headers=cookie, follow_redirects=False)
    details = database.get_business_details(1)
    assert (details.pdf_style, details.header_colour) == ("clean", "#0F2A4A")

    bad = client.post("/settings/details", data=details_form(pdf_style="sparkly"), headers=cookie)
    assert "Pick the Bold or Clean style" in bad.text
    assert database.get_business_details(1).pdf_style == "clean"


def test_preview_my_quote_shows_a_sample_in_their_style(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    response = client.get("/settings/preview.pdf", headers=cookie)

    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-disposition"] == 'inline; filename="example-quote.pdf"'
    # Nothing's saved: it's only a sample.
    assert database.everything_for(1)["quotes"] == []
    assert client.get("/settings/preview.pdf").status_code == 401


def test_settings_shows_the_real_next_numbers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    assert "Your next invoice will be <strong>INV-0001</strong>, and your next quote <strong>Q1</strong>" in \
        client.get("/settings", headers=cookie).text

    client.post("/settings/details", data=details_form(last_invoice="INV-0243", last_quote="Q87"),
                headers=cookie, follow_redirects=False)
    assert "<strong>INV-0244</strong>, and your next quote <strong>Q88</strong>" in client.get("/settings", headers=cookie).text

    # After Jack has made some, it shows what really comes next, not where numbering started.
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000)
    database.save_invoice(1, quote_id, "12 Test Road")
    assert "<strong>INV-0245</strong>, and your next quote <strong>Q89</strong>" in client.get("/settings", headers=cookie).text


def test_leaving_the_last_numbers_blank_keeps_them(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    client.post("/settings/details", data=details_form(), headers=cookie, follow_redirects=False)

    client.post("/settings/details", data=details_form(last_invoice="", last_quote=""), headers=cookie,
                follow_redirects=False)

    details = database.get_business_details(1)
    assert (details.invoice_start, details.quote_start) == (244, 88)


# Quotes and invoices from a customer's page.

def flash_after(response, cookie):
    """Follow a button's redirect and return the page it lands on."""
    assert response.status_code == 303
    return client.get(response.headers["location"], headers=cookie).text


def test_a_new_quote_from_the_customer_page(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")
    asked = []

    def fake_read_quote(words, prices, markup_percent):
        asked.append(words)
        # The AI got the name slightly wrong: the quote still goes to this customer.
        return {"customer_name": "Jones", "title": "Bathroom refit", "job_code": "BR", "total_pence": 125000, "lines": []}

    monkeypatch.setattr(whatsapp, "read_quote", fake_read_quote)
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"

    text = flash_after(client.post(f"{path}/quote", data={"job": "Bathroom refit, 1250"}, headers=cookie,
                                   follow_redirects=False), cookie)

    assert asked == ["Mrs Jones: Bathroom refit, 1250"]
    assert database.get_quote(1).customer_name == "Mrs Jones"
    assert "Quote started" in text and "Bathroom refit" in text and "Finish quote" in text


def test_a_quote_the_ai_cant_read_says_how(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")
    monkeypatch.setattr(whatsapp, "read_quote", lambda *args, **kwargs: None)
    cookie = as_cookie(log_in())

    text = flash_after(client.post(f"/customers/{customer_id()}/quote", data={"job": "erm"}, headers=cookie,
                                   follow_redirects=False), cookie)

    assert "couldn&#39;t work out a quote" in text
    assert database.get_quote(1) is None


def test_final_send_and_invoice_from_the_customer_page(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    job_id = database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900123", address="12 Test Road")
    database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000, job_id=job_id)
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"

    final = flash_after(client.post(f"{path}/quotes/1/final", headers=cookie, follow_redirects=False), cookie)
    assert database.get_quote(1).status == "final"
    assert "Quote finished" in final and "Send quote" in final and "Make invoice" in final

    sent = flash_after(client.post(f"{path}/quotes/1/send", headers=cookie, follow_redirects=False), cookie)
    assert texted == ["+447700900123"]
    assert "Q1 texted to the customer" in sent and "Send quote" not in sent

    invoiced = flash_after(client.post(f"{path}/quotes/1/invoice", headers=cookie, follow_redirects=False), cookie)
    assert "INV-0001 made" in invoiced and "Make invoice" not in invoiced
    assert database.get_invoice_for_quote(1).customer_address == "12 Test Road"


def test_send_and_invoice_say_what_detail_is_missing(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    quote_id = database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000)
    database.finish_quote(1, quote_id)
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"

    sent = flash_after(client.post(f"{path}/quotes/1/send", headers=cookie, follow_redirects=False), cookie)
    invoiced = flash_after(client.post(f"{path}/quotes/1/invoice", headers=cookie, follow_redirects=False), cookie)

    assert "Add their mobile" in sent and texted == []
    assert "Add their address" in invoiced and database.get_invoice_for_quote(quote_id) is None


def test_nobody_can_quote_for_another_clients_customer(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    add_other_client()
    job_id = database.save_job(2, "Their Customer", "Their job", customer_phone="+447700900222")
    quote_id = database.save_quote(2, "Their Customer", "Their quote", "TQ", 1000, job_id=job_id)
    theirs = customer_id("Their Customer", client_id=2)
    cookie = as_cookie(log_in(OWNER))

    for action in ["final", "send", "invoice"]:
        client.post(f"/customers/{theirs}/quotes/1/{action}", headers=cookie, follow_redirects=False)
    client.post(f"/customers/{theirs}/quote", data={"job": "Boiler | 100"}, headers=cookie, follow_redirects=False)

    assert database.get_quote(quote_id).status == "draft"
    assert texted == []
    assert len(database.open_quotes(1)) == 0


# A quote's own page: costs added one at a time.

def test_a_quote_is_built_up_from_costs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Patel", "New tap", "NT", 0)
    with Session(database.engine) as session:
        owner = session.get(Client, 1)
        owner.markup_percent = 10
        session.add(owner)
        session.commit()
    cookie = as_cookie(log_in())

    empty = client.get("/quote/1", headers=cookie).text
    assert "No price yet" in empty and "/quote/1/final" not in empty
    for item, amount, kind in [("Labour, 2 hours", "90", "labour"), ("Bristan tap", "45", "materials"), ("Parking", "8", "other")]:
        client.post("/quote/1/costs", data={"item": item, "amount": amount, "kind": kind}, headers=cookie)

    quote = database.get_quote(1)
    # The tap gets the 10% markup: £49.50.
    assert quote.total_pence == 9000 + 4950 + 800
    page_text = client.get("/quote/1", headers=cookie).text
    assert "Bristan tap" in page_text and "£147.50" in page_text

    client.post("/quote/1/costs/2/remove", headers=cookie)
    assert database.get_quote(1).total_pence == 13950


def test_a_typed_price_is_kept_when_a_cost_is_added(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Patel", "New tap", "NT", 12000)
    cookie = as_cookie(log_in())

    client.post("/quote/1/costs", data={"item": "Skip", "amount": "150", "kind": "other"}, headers=cookie)

    assert database.get_quote(1).total_pence == 27000
    assert "Price as quoted" in client.get("/quote/1", headers=cookie).text


def test_a_bad_cost_is_turned_away(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Patel", "New tap", "NT", 0)
    cookie = as_cookie(log_in())

    for data in [{"item": "", "amount": "10"}, {"item": "Tap", "amount": "ten"}, {"item": "Tap", "amount": "-5"},
                 {"item": "Tap", "amount": "10", "kind": "bribe"}]:
        response = client.post("/quote/1/costs", data=data, headers=cookie, follow_redirects=False)
        assert response.headers["location"] == "/quote/1?did=cost_bad&n=0"

    assert database.get_quote(1).total_pence == 0


def test_a_quote_with_no_price_cant_be_made_final(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Patel", "New tap", "NT", 0)
    cookie = as_cookie(log_in())

    client.post("/quote/1/final", headers=cookie)
    client.post(f"/customers/{customer_id('Mr Patel')}/quotes/1/final", headers=cookie)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "FINAL Q1")

    assert database.get_quote(1).status == "draft"
    assert text.startswith("Mr Patel's quote has no price yet (Q1).")


def test_changing_the_work_and_undoing_it(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    quote_id = database.save_quote(1, "Mr Patel", "New tap", "NT", 12000, lines=["Fit tap"])
    database.finish_quote(1, quote_id)
    cookie = as_cookie(log_in())

    client.post("/quote/1/work", data={"title": " Kitchen  tap ", "work": "- Take old tap off\n\n• Fit new tap"}, headers=cookie)

    quote = database.get_quote(1)
    assert (quote.title, quote.status) == ("Kitchen tap", "draft")
    assert database.get_quote_lines(1) == ["Take old tap off", "Fit new tap"]
    client.post("/undo", data={"back": "/quote/1"}, headers=cookie)
    assert database.get_quote(1).title == "New tap"


def test_an_invoiced_or_someone_elses_quote_cant_be_changed(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    database.save_quote(2, "Their Customer", "Their quote", "TQ", 1000)
    mine = database.save_quote(1, "Mr Patel", "New tap", "NT", 12000)
    database.save_invoice(1, mine, "1 Test Road")
    cookie = as_cookie(log_in())

    # Quote 2 for client 1 doesn't exist: the other client's is their own Q1.
    assert client.get("/quote/2", headers=cookie).status_code == 404
    assert client.get("/quote/1", headers=cookie).status_code == 404
    client.post("/quote/1/costs", data={"item": "Extra", "amount": "50", "kind": "other"}, headers=cookie)

    assert database.get_quote(mine).total_pence == 12000


def test_whatsapp_can_start_a_quote_with_no_price(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_quote", lambda *args, **kwargs: {
        "customer_name": "Mr Patel", "title": "New tap", "job_code": "NT", "total_pence": 0, "lines": [], "breakdown": [],
    })

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Quote Mr Patel new tap")

    assert text.startswith("Quote for Mr Patel started (Q1): New tap, no price yet. Add the costs on My page")
    assert link is None and buttons is None


def test_a_saved_price_is_added_with_a_quantity(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_price(1, "day rate", 25000)
    database.save_quote(1, "Mr Patel", "Bathroom", "BA", 0)
    cookie = as_cookie(log_in())

    assert "Day rate" in client.get("/quote/1", headers=cookie).text
    client.post("/quote/1/costs", data={"saved": "day rate", "quantity": "2.5"}, headers=cookie)

    quote = database.get_quote(1)
    assert quote.total_pence == 62500
    assert json.loads(quote.breakdown) == [{"item": "day rate", "quantity": "2.5", "unit_pence": 25000, "pence": 62500}]


def test_a_saved_price_must_be_theirs_and_the_quantity_sensible(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_price(1, "day rate", 25000)
    database.save_quote(1, "Mr Patel", "Bathroom", "BA", 0)
    cookie = as_cookie(log_in())

    for data in [{"saved": "gold tap", "quantity": "1"}, {"saved": "day rate", "quantity": "0"},
                 {"saved": "day rate", "quantity": "lots"}, {"saved": "day rate", "quantity": "1000"}]:
        response = client.post("/quote/1/costs", data=data, headers=cookie, follow_redirects=False)
        assert response.headers["location"] == "/quote/1?did=cost_bad&n=0"

    assert database.get_quote(1).total_pence == 0


def test_every_page_has_a_plain_title(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")
    database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000)
    cookie = as_cookie(log_in())

    for path in ["/me", "/jobs", "/jobs/1", "/customers", f"/customers/{customer_id()}", "/money", "/settings",
                 "/prices", "/quote/1", "/new/quote", "/new/job", "/new/quote?job=1", "/calendar",
                 "/new/invoice"]:
        title = client.get(path, headers=cookie).text.split("<title>")[1].split("</title>")[0]
        # Only words: a form or heading in here would mean a block went in the wrong place.
        assert "<" not in title and len(title) < 100, path


def test_send_an_invoice_from_the_customer_page(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    job_id = database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900123", address="12 Test Road")
    quote_id = database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000, job_id=job_id)
    database.save_invoice(1, quote_id, "12 Test Road")
    cookie = as_cookie(log_in())
    path = f"/customers/{customer_id()}"
    assert "/invoices/1/send" in client.get(path, headers=cookie).text

    response = client.post("/invoices/1/send", data={"back": path}, headers=cookie, follow_redirects=False)

    page_text = client.get(response.headers["location"], headers=cookie).text
    assert texted == ["+447700900123"]
    assert "INV-0001 texted to the customer" in page_text and "/invoices/1/send" not in page_text


def test_an_invoice_needs_a_mobile_to_send(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    quote_id = database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000)
    database.save_invoice(1, quote_id, "12 Test Road")
    cookie = as_cookie(log_in())

    response = client.post("/invoices/1/send", data={"back": "/money"}, headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/money?did=invoice_no_mobile&n=0"
    assert texted == []


def test_nobody_can_send_another_clients_invoice(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    add_other_client()
    job_id = database.save_job(2, "Their Customer", "Their job", customer_phone="+447700900222")
    quote_id = database.save_quote(2, "Their Customer", "Their quote", "TQ", 1000, job_id=job_id)
    database.save_invoice(2, quote_id, "1 Their Road")

    client.post("/invoices/1/send", data={"back": "/money"}, headers=as_cookie(log_in(OWNER)))

    assert texted == []


def test_a_new_quote_from_the_today_shortcut(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_quote", lambda *args, **kwargs: {
        "customer_name": "Someone", "title": "New tap", "job_code": "NT", "total_pence": 0, "lines": []})
    cookie = as_cookie(log_in())
    assert 'action="/new/quote"' in client.get("/new/quote", headers=cookie).text

    text = flash_after(client.post("/new/quote", data={"customer_name": "  Mr   Green ", "words": "New tap"},
                                   headers=cookie, follow_redirects=False), cookie)

    assert database.get_quote(1).customer_name == "Mr Green"
    assert "Quote started" in text and "Add a cost" in text


def test_a_new_quote_for_a_job_links_to_it(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    monkeypatch.setattr(whatsapp, "read_quote", lambda *args, **kwargs: {
        "customer_name": "Jones", "title": "Radiator", "job_code": "RA", "total_pence": 20000, "lines": []})
    cookie = as_cookie(log_in())
    assert "For <strong>Mrs Jones</strong>" in client.get("/new/quote?job=1", headers=cookie).text

    response = client.post("/new/quote", data={"customer_name": "Someone else", "words": "Radiator, 200", "job": "1"},
                           headers=cookie, follow_redirects=False)

    assert response.headers["location"].startswith("/quote/1")
    quote = database.get_quote(1)
    assert quote.customer_name == "Mrs Jones" and quote.job_id == job_id


def test_a_new_quote_needs_a_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    text = flash_after(client.post("/new/quote", data={"customer_name": " ", "words": "New tap"},
                                   headers=cookie, follow_redirects=False), cookie)

    assert "Say who it" in text
    assert database.get_quote(1) is None


def test_a_new_job_from_the_web(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    text = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": "Leaking tap",
                                                     "phone": "07700 900123", "address": "1 Test Road"},
                                   headers=cookie, follow_redirects=False), cookie)

    job = database.get_job_by_number(1, 1)
    assert job.customer_name == "Mr Green" and job.customer_phone == "+447700900123"
    assert "J1 saved" in text and "Quote it" in text and "Job done" in text


def test_a_new_job_without_a_phone_is_fine(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    client.post("/new/job", data={"customer_name": "Mr Green", "work": "Leaking tap"}, headers=cookie)

    assert database.get_job_by_number(1, 1).customer_phone is None


def test_a_new_job_checks_the_boxes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    bad_phone = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": "Tap", "phone": "123"},
                                        headers=cookie, follow_redirects=False), cookie)
    no_work = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": " "},
                                      headers=cookie, follow_redirects=False), cookie)

    assert "UK phone number" in bad_phone and "Say who it" in no_work
    assert database.get_job_by_number(1, 1) is None


def test_a_new_job_with_a_day_is_booked_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    day = diary.uk_now(database.now_utc()).date() + timedelta(days=2)

    form = client.get(f"/new/job?day={day.isoformat()}", headers=cookie).text
    assert f'name="day" type="date" value="{day.isoformat()}"' in form
    assert 'name="day" type="date" value=""' in client.get("/new/job?day=not-a-date", headers=cookie).text

    text = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": "Leaking tap",
                                                     "day": day.isoformat(), "at": "09:30"},
                                   headers=cookie, follow_redirects=False), cookie)
    job = database.get_job_by_number(1, 1)
    assert "J1 saved and booked in" in text and job.status == "booked"
    assert diary.to_uk(job.starts_at) == datetime(day.year, day.month, day.day, 9, 30, tzinfo=diary.UK)
    # It's on the Calendar that day.
    assert "Leaking tap" in client.get("/calendar", headers=cookie).text.split("Not booked yet")[0]


def test_a_new_job_with_a_bad_day_isnt_saved(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    text = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": "Leaking tap",
                                                     "day": "2026-02-31"}, headers=cookie, follow_redirects=False), cookie)

    assert "That day or time doesn" in text and "problem-toast" in text and database.get_job_by_number(1, 1) is None


def test_new_pages_need_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/new/invoice", follow_redirects=False).status_code in (302, 303, 401)
    for path in ["/new/quote", "/new/job"]:
        assert client.get(path, follow_redirects=False).status_code in (302, 303, 401), path
        assert client.post(path, data={"customer_name": "X", "words": "Y", "work": "Y"},
                           follow_redirects=False).status_code in (302, 303, 401), path
    assert database.get_job_by_number(1, 1) is None and database.get_quote(1) is None


def test_create_invoice_lists_final_quotes_one_tap_from_an_invoice(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    cookie = as_cookie(log_in())

    empty = client.get("/new/invoice", headers=cookie).text
    assert "No quotes ready to invoice" in empty and "Create a quote" in empty

    job_id = database.save_job(1, "Mrs Jones", "Radiator", address="12 Test Road")
    ready = database.save_quote(1, "Mrs Jones", "New radiator", "NR", 42000, job_id=job_id)
    database.finish_quote(1, ready)
    database.save_quote(1, "Mr Smith", "New tap", "NT", 9000)  # still a draft, so not ready
    text = client.get("/new/invoice", headers=cookie).text
    action = f"/customers/{customer_id()}/quotes/1/invoice"
    assert f'action="{action}"' in text and "New radiator" in text and "New tap" not in text

    client.post(action, headers=cookie)
    assert database.get_invoice_for_quote(ready).number == 1
    assert "No quotes ready to invoice" in client.get("/new/invoice", headers=cookie).text


def test_the_customer_page_starts_new_quotes_and_jobs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())
    who = customer_id()

    assert f"/new/quote?customer={who}" in client.get(f"/customers/{who}", headers=cookie).text
    form = client.get(f"/new/job?customer={who}", headers=cookie).text
    assert 'value="Mrs Jones" placeholder' in form
    # Someone else's customer id fills in nothing.
    assert 'value="Mrs Jones" placeholder' not in client.get("/new/job?customer=999", headers=cookie).text


def test_the_calendar_shows_this_week_with_free_days(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    book_today(1, "Mrs Jones", "Leaking radiator", address="12 Test Road\nLiverpool", hour=9)
    database.save_job(1, "Mr Green", "New tap")
    cookie = as_cookie(log_in())

    text = client.get("/calendar", headers=cookie).text

    today = diary.uk_now(database.now_utc()).date()
    last = today + timedelta(days=6)
    assert f'<span class="dow">{today:%a}</span> {today.day} {today:%b}</span>' in text
    assert '<span class="who">Mrs Jones</span>' in text and "Leaking radiator" in text and "12 Test Road" in text
    assert '<span class="when">9am</span>' in text
    # Seven days from today, with the empty ones marked free. Tapping a free day starts a job on it.
    assert text.count('class="cal-day ') == 7 and text.count(">Free<") == 6
    assert text.count('<section class="cal-day booked today"') == 1
    assert f'href="/new/job?day={(today + timedelta(days=1)).isoformat()}"' in text
    assert "<span>1 job</span>" in text and f"{last.day} {last:%b %Y}</strong>" in text
    # A logged job with no day yet is listed to book in.
    assert "<strong>Mr Green</strong>" in text.split("Not booked yet")[1] and 'href="/jobs/2#book"' in text
    assert 'href="/calendar" aria-current="page"' in text


def test_the_calendar_moves_a_week_at_a_time(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    today = diary.uk_now(database.now_utc()).date()
    job_id = database.save_job(1, "Mrs Jones", "Bathroom refit")
    start = today + timedelta(days=7)
    database.book_job(job_id, datetime(start.year, start.month, start.day, 8, tzinfo=diary.UK),
                      ends_on=start + timedelta(days=2))
    cookie = as_cookie(log_in())

    this_week = client.get("/calendar", headers=cookie).text
    next_week = client.get("/calendar?week=1", headers=cookie).text

    assert "Bathroom refit" not in this_week.split("Not booked yet")[0]
    assert "1 job · 1 week ahead" in next_week
    # A job over three days shows on each of them: when it starts, then that it carries on.
    assert next_week.count("Bathroom refit") == 3
    assert f"8am · until {diary.day_name(start + timedelta(days=2))}" in next_week
    assert next_week.count('<span class="when">Carries on</span>') == 2
    assert 'href="/calendar?week=2"' in next_week and 'href="/calendar"' in next_week
    # Silly numbers in the address are kept to a year either way.
    assert client.get("/calendar?week=99999", headers=cookie).status_code == 200


def test_all_jobs_groups_open_ones_by_what_to_do_next(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    today = diary.uk_now(database.now_utc())
    for name, days in [("Mrs Late", -1), ("Mr Invoice", -2), ("Mrs Soon", 1), ("Mr Waiting", None)]:
        job_id = database.save_job(1, name, "New tap", "+447700900123", "4 test lane\nliverpool\nl17 4aa")
        if days is not None:
            database.book_job(job_id, today + timedelta(days=days))
        if name == "Mr Invoice":
            quote_id = database.save_quote(1, name, "New tap", "NT", 9000)
            database.link_quote_to_job(quote_id, job_id)
            database.finish_quote(1, quote_id)
    cookie = as_cookie(log_in())

    text = client.get("/jobs", headers=cookie).text

    page = text[text.index('id="job-list"'):]
    late, rest = page[page.index('id="needs-finishing"'):].split('id="coming-up"')
    coming_up, not_booked = rest.split('id="not-booked"')
    assert late.index("Mr Invoice") < late.index("Mrs Late")  # booked for the earlier day
    assert late.count("Mark as done</button>") == 2 and 'action="/jobs/1/done"' in late and 'href="/jobs/1#book"' in late
    # Only a job with a finished quote and no invoice can have one made.
    assert late.count("Create invoice</button>") == 1 and "/quotes/1/invoice" in late and "£90.00" in late
    assert "Mrs Soon" in coming_up and "</button>" not in coming_up
    assert "Mr Waiting" in not_booked and 'href="/jobs/4#book"' in not_booked
    # The address is tidied where it shows, and what they typed is still there to search.
    assert "4 Test Lane, L17\u00a04AA" in late and "4 test lane\nliverpool\nl17 4aa" in late
    # The link those buttons use opens the part of the job's page with the date in it.
    assert '<details class="fold" id="book">' in client.get("/jobs/1", headers=cookie).text

    done = client.post("/jobs/1/done", data={"back": "/jobs"}, headers=cookie)
    assert "J1 marked done." in done.text and "Undo" in done.text


def test_the_calendar_needs_logging_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert client.get("/calendar", follow_redirects=False).status_code in (302, 303, 401)


# On the home screen: My page can be added like an app.
def test_my_page_can_go_on_the_home_screen(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    manifest = client.get("/manifest.webmanifest")
    icon = client.get("/static/icon-192.png")
    text = client.get("/me", headers=as_cookie(log_in(OWNER))).text

    assert manifest.headers["content-type"].startswith("application/manifest+json")
    assert manifest.json()["start_url"] == "/me" and manifest.json()["display"] == "standalone"
    assert icon.status_code == 200 and icon.headers["content-type"] == "image/png"
    assert '<link rel="manifest" href="/manifest.webmanifest">' in text
    assert "Add to Home Screen" in client.get("/settings", headers=as_cookie(log_in(OWNER))).text


def test_only_my_page_offers_the_home_screen(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    # Logged out: no app to add, and nothing outside static/ is served from it.
    assert 'rel="manifest"' not in client.get("/me").text
    assert client.get("/static/../.env").status_code == 404


# Deleting: open quotes, and customers with no invoices.
def test_an_open_quote_can_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, lines=["Fit radiator"], job_id=job_id)
    cookie = as_cookie(log_in())

    assert 'action="/quote/1/delete"' in client.get("/money?show=quotes", headers=cookie).text
    client.post("/quote/1/delete", headers=cookie, follow_redirects=False)
    assert database.get_quote_by_number(1, 1) is not None, "needs the confirm"
    response = client.post("/quote/1/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    assert database.get_quote_by_number(1, 1) is None and database.get_quote_lines(quote_id) == []
    assert response.headers["location"] == "/money?show=quotes&did=quote_deleted&n=1"
    # Its job stays, ready for a new quote.
    assert database.get_job(job_id).status == "logged"


def test_an_invoiced_quote_cant_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, database.save_quote(1, "Mrs Jones", "Boiler", "BS", 125050), "12 Test Road")

    client.post("/quote/1/delete", data={"confirm": "yes"}, headers=as_cookie(log_in()), follow_redirects=False)

    assert database.get_quote_by_number(1, 1) is not None


def test_a_customer_with_no_invoices_can_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=database.save_job(1, "Mrs Jones", "Radiator"))
    database.save_job(1, "Mr Jones", "Tap")
    cookie = as_cookie(log_in())
    jones = customer_id("Mrs Jones")

    client.post(f"/customers/{jones}/delete", headers=cookie, follow_redirects=False)
    assert client.get(f"/customers/{jones}", headers=cookie).status_code == 200, "needs the confirm"
    response = client.post(f"/customers/{jones}/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/customers?did=customer_deleted&n=0"
    assert [customer["name"] for customer in database.customers_for(1)] == ["Mr Jones"]
    assert database.get_quote_by_number(1, 1) is None


def test_a_customer_with_invoices_cant_be_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, database.save_quote(1, "Mrs Jones", "Boiler", "BS", 125050), "12 Test Road")
    cookie = as_cookie(log_in())
    jones = customer_id("Mrs Jones")

    page = client.get(f"/customers/{jones}", headers=cookie).text
    response = client.post(f"/customers/{jones}/delete", data={"confirm": "yes"}, headers=cookie, follow_redirects=False)

    assert f'action="/customers/{jones}/delete"' not in page and "HMRC" in page
    assert response.headers["location"] == f"/customers/{jones}?did=has_invoices&n=0"
    assert database.get_quote_by_number(1, 1) is not None


# Missed calls on Today, to ring back.
def test_today_lists_missed_calls_to_ring_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Radiator", customer_phone="+447700900123")
    database.log_call(1, "+447700900123", True)
    database.log_call(1, "+447700900123", True)
    database.log_call(1, "+447700900999", True)
    database.log_call(1, "anonymous", False)

    text = client.get("/me", headers=as_cookie(log_in())).text

    # A known number shows their name; ringing twice is one row.
    assert "<strong>Mrs Jones</strong>" in text and "Rang 2 times" in text
    assert text.count('href="tel:+447700900123"') >= 1 and 'href="tel:+447700900999"' in text
    # A withheld number can't be rung back.
    assert "Number withheld" in text and 'href="tel:anonymous"' not in text


def test_family_calls_and_old_calls_arent_on_today(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.add_skip_number(1, "+447700900555")
    database.log_call(1, "+447700900555", False)
    with Session(database.engine) as session:
        session.add(database.Call(client_id=1, caller="+447700900666", texted=True,
                                  time=database.now_utc() - timedelta(hours=25)))
        session.commit()

    text = client.get("/me", headers=as_cookie(log_in())).text

    assert "<h2>Missed calls" not in text


# Photos on jobs.
def made_up_photo(size=(2400, 1800), exif=None):
    """Return a made-up JPEG, like one straight off a phone camera."""
    from PIL import Image

    out = BytesIO()
    Image.new("RGB", size, (200, 120, 40)).save(out, "JPEG", exif=exif or b"")
    return out.getvalue()


def test_photos_can_be_added_seen_and_deleted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())

    response = client.post("/jobs/1/photos", headers=cookie, follow_redirects=False,
                           files=[("photos", ("a.jpg", made_up_photo(), "image/jpeg")), ("photos", ("b.jpg", made_up_photo(), "image/jpeg"))])
    photo_ids = database.job_photo_ids(job_id)
    page = client.get("/jobs/1", headers=cookie).text
    photo = client.get(f"/jobs/1/photos/{photo_ids[0]}.jpg", headers=cookie)

    assert response.headers["location"] == "/jobs/1?did=photos_added&n=2"
    assert len(photo_ids) == 2 and f'src="/jobs/1/photos/{photo_ids[0]}.jpg"' in page
    assert photo.headers["content-type"] == "image/jpeg" and "private" in photo.headers["cache-control"]
    # Made smaller to keep.
    from PIL import Image
    assert max(Image.open(BytesIO(photo.content)).size) == 1600
    client.post(f"/jobs/1/photos/{photo_ids[0]}/delete", headers=cookie, follow_redirects=False)
    assert database.job_photo_ids(job_id) == [photo_ids[1]]


def test_photos_lose_their_hidden_location(monkeypatch, tmp_path):
    from PIL import Image

    exif = Image.Exif()
    exif[0x8825] = {2: (53.0, 24.0, 0.0)}  # GPS: a made-up latitude
    exif[0x0112] = 6  # saved sideways, with a note saying which way is up
    cleaned = __import__("photos").clean_photo(made_up_photo((400, 300), exif.tobytes()))

    with Image.open(BytesIO(cleaned)) as image:
        assert image.size == (300, 400), "turned the right way up"
        assert 0x8825 not in image.getexif()


def test_only_pictures_and_only_so_many(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr("photos.MAX_PER_JOB", 1)
    database.save_job(1, "Mrs Jones", "Radiator")
    cookie = as_cookie(log_in())

    bad = client.post("/jobs/1/photos", headers=cookie, follow_redirects=False,
                      files=[("photos", ("a.jpg", b"not a picture", "image/jpeg"))])
    client.post("/jobs/1/photos", headers=cookie, files=[("photos", ("a.jpg", made_up_photo(), "image/jpeg"))])
    full = client.post("/jobs/1/photos", headers=cookie, follow_redirects=False,
                       files=[("photos", ("b.jpg", made_up_photo(), "image/jpeg"))])

    assert bad.headers["location"] == "/jobs/1?did=photo_bad&n=0"
    assert full.headers["location"] == "/jobs/1?did=photos_full&n=0"


def test_nobody_else_can_see_a_jobs_photos(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    database.add_job_photo(1, job_id, made_up_photo())
    photo_id = database.job_photo_ids(job_id)[0]

    assert client.get(f"/jobs/1/photos/{photo_id}.jpg").status_code == 401


def test_deleting_a_job_deletes_its_photos(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Radiator")
    database.add_job_photo(1, job_id, made_up_photo())

    database.delete_job(1, job_id)

    assert database.job_photo_ids(job_id) == []


def unpaid_invoice_with_mobile(days_ago=3):
    """Save Mr Smith's invoice, dated days_ago days back, with his mobile on the job. Return its number."""
    job_id = database.save_job(1, "Mr Smith", "Radiator", customer_phone="+447700900456")
    quote_id = database.save_quote(1, "Mr Smith", "Radiator", "RAD", 45000, job_id=job_id)
    database.finish_quote(1, quote_id)
    invoice = database.save_invoice(1, quote_id, "12 Test Road")
    with Session(database.engine) as session:
        row = session.get(database.Invoice, invoice.id)
        row.time = database.now_utc() - timedelta(days=days_ago)
        session.add(row)
        session.commit()
    return invoice.number


def test_send_reminder_button_texts_the_customer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    texts = []
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append((to, body)))
    number = unpaid_invoice_with_mobile()
    cookie = as_cookie(log_in())

    response = client.post(f"/invoices/{number}/remind", data={"back": "/money"}, headers=cookie,
                           follow_redirects=False)
    again = client.post(f"/invoices/{number}/remind", data={"back": "/money"}, headers=cookie,
                        follow_redirects=False)

    assert response.headers["location"] == f"/money?did=reminded&n={number}"
    # A second tap the same week doesn't text them again.
    assert again.headers["location"].startswith("/money?did=reminded_recently")
    [(to, body)] = texts
    assert to == "+447700900456" and "reminder from" in body
    assert client.post(f"/invoices/{number}/remind").status_code == 401


def test_nobody_can_send_a_reminder_for_another_clients_invoice(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = []
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append(body))
    add_other_client()
    job_id = database.save_job(2, "Their Customer", "Their work", customer_phone="+447700900222")
    quote_id = database.save_quote(2, "Their Customer", "Their work", "TW", 31337, job_id=job_id)
    number = database.save_invoice(2, quote_id, "Their Road").number

    response = client.post(f"/invoices/{number}/remind", headers=as_cookie(log_in(OWNER)), follow_redirects=False)

    assert "did=none" in response.headers["location"] and texts == []


def test_pdfs_open_in_a_viewer_with_a_close_button(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    response = client.get("/view", params={"file": "/my/invoices/3.pdf", "name": "INV-0003"}, headers=cookie)

    assert response.status_code == 200
    assert "✕ Close" in response.text and '<iframe src="/my/invoices/3.pdf"' in response.text
    assert 'download="INV-0003.pdf"' in response.text
    assert client.get("/view", params={"file": "/my/invoices/3.pdf"}).status_code == 401


def test_the_viewer_only_shows_our_own_files(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    for file in ["https://example.com/x.pdf", "//example.com/x.pdf", "/my/invoices/3.pdf?x=1", "/admin/stats"]:
        response = client.get("/view", params={"file": file}, headers=cookie)
        assert response.status_code == 404 and "<iframe" not in response.text, file
    # Close only ever goes back to one of our own pages.
    response = client.get("/view", params={"file": "/my/quotes/1.pdf", "back": "//example.com"}, headers=cookie)
    assert 'href="/money" id="close"' in response.text


def test_money_page_links_to_the_viewer_not_a_bare_pdf(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    number = unpaid_invoice_with_mobile(days_ago=30)
    invoice = database.get_invoice_by_number(1, number)
    database.mark_invoice_sent(invoice.id, "+447700900456")

    text = client.get("/money", headers=as_cookie(log_in())).text

    assert "/view?file=%2Fmy%2Finvoices%2F" in text and 'target="_blank"' not in text
    assert "/remind" in text and "Send reminder" in text


def test_prices_read_from_photos_wait_in_the_box_to_be_checked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    seen = []

    def fake_read():
        seen.append(len(ai.current_photos.get()))
        return [("boiler service", 8500), ("radiator valve", 1250)]

    monkeypatch.setattr(ai, "read_price_list", fake_read)
    photos = [("photos", (f"list{n}.jpg", made_up_photo((400, 300)), "image/jpeg")) for n in range(2)]

    response = client.post("/prices/photos", files=photos, headers=cookie)

    assert seen == [2]  # both photos read together
    assert "Jack read 2 prices from your photos." in response.text
    assert "boiler service 85.00\nradiator valve 12.50</textarea>" in response.text
    # Nothing saved until they check the list and tap Save the list.
    assert database.get_prices(1) == []


def test_prices_from_photos_say_what_went_wrong(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    photo = [("photos", ("list.jpg", made_up_photo((400, 300)), "image/jpeg"))]

    monkeypatch.setattr(ai, "read_price_list", lambda: [])
    assert "find any clear prices" in client.post("/prices/photos", files=photo, headers=cookie).text
    monkeypatch.setattr(ai, "read_price_list", lambda: None)
    assert "read those just now" in client.post("/prices/photos", files=photo, headers=cookie).text

    bad = [("photos", ("list.jpg", b"not a photo", "image/jpeg"))]
    assert "That photo didn&#39;t work" in client.post("/prices/photos", files=bad, headers=cookie).text
    too_many = photo * 6
    assert "up to 5 photos" in client.post("/prices/photos", files=too_many, headers=cookie).text
    assert client.post("/prices/photos", files=photo).status_code == 401


def test_payment_reminders_switch_is_pro_plus_and_starts_off(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    assert "Payment reminders" not in client.get("/settings", headers=cookie).text  # Pro
    database.set_plan(1, "plus")
    assert "Payment reminders" in client.get("/settings", headers=cookie).text
    assert database.get_client(1).chase_payments_on is False

    text = flash_after(client.post("/settings/preferences", data={"setting": "chasing", "on": "yes"},
                                   headers=cookie, follow_redirects=False), cookie)

    assert database.get_client(1).chase_payments_on is True
    assert "Jack will text one reminder when an invoice is a week overdue." in text


def test_a_new_job_with_a_name_already_used_for_someone_else(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())
    database.save_job(1, "Mr Green", "Boiler service", "+447700900111", "1 Test Road")

    text = flash_after(client.post("/new/job", data={"customer_name": "Mr Green", "work": "Leaking tap",
                                                     "phone": "07700 900222"},
                                   headers=cookie, follow_redirects=False), cookie)

    assert "already have a customer with that name" in text
    assert database.get_job_by_number(1, 2) is None


def test_every_place_counts_overdue_days_the_same_and_by_the_date(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    invoice = database.save_invoice(1, database.save_quote(1, "Mrs Jones", "Boiler", "BS", 27500), "12 Test Road")
    # Made at 3pm on 8 November with 14 days to pay, so it's due on 22 November.
    with Session(database.engine) as session:
        row = session.get(database.Invoice, invoice.id)
        row.time = datetime(2026, 11, 8, 15, 0, tzinfo=timezone.utc)
        session.add(row)
        session.commit()
    cookie = as_cookie(log_in())

    def at(*moment):
        now = datetime(*moment, tzinfo=timezone.utc)
        monkeypatch.setattr(web, "now_utc", lambda: now)
        monkeypatch.setattr(whatsapp, "now_utc", lambda: now)

    # On the morning of 31 December it's 39 days late, not 38.
    at(2026, 12, 31, 9, 0)
    page = client.get("/money", headers=cookie).text
    assert "Due 22 Nov 2026" in page and "39 days overdue" in page
    assert "39 days overdue" in client.get(f"/customers/{customer_id()}", headers=cookie).text
    assert "39 days overdue" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "OWED")[0]

    # Not overdue on the day it's due, and a day overdue from first thing the next morning.
    at(2026, 11, 22, 20, 0)
    assert "of it is overdue" not in client.get("/money", headers=cookie).text
    at(2026, 11, 23, 8, 0)
    assert "1 day overdue" in client.get("/money", headers=cookie).text
    assert "1 day overdue" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "OWED")[0]
