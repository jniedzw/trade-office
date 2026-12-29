"""Records for a tradesperson's accountant: the periods, the files, and who can open the link."""

from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from sqlmodel import Session, select

import accountant
import database
import settings
import whatsapp
from database import AccountantShare, Client, Invoice, Quote
from expenses import quarter_text
from test_expenses import second_client
from test_main import OWNER, client, use_fakes
from test_web import as_cookie, log_in

# Fixed, so the tests give the same answer whatever day they run.
NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
TODAY = NOW.date()
Q3 = accountant.make_period(date(2026, 10, 6), date(2027, 1, 6))
YEAR = accountant.make_period(date(2026, 4, 6), date(2027, 4, 6))


@pytest.fixture
def plus(monkeypatch, tmp_path):
    """The test client on Pro Plus, on 28 December 2026."""
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    set_now(monkeypatch, NOW)
    database.set_plan(1, "plus")
    return monkeypatch


def set_now(monkeypatch, moment):
    for module in (database, whatsapp):
        monkeypatch.setattr(module, "now_utc", lambda: moment)


def add_paid(client_id, customer, pence, paid_at, deposit=0, deposit_at=None, number=1):
    """Save an invoice that's been paid, with a deposit if there was one."""
    with Session(database.engine) as session:
        quote = Quote(client_id=client_id, customer_name=customer, title="Secret title", job_code="BR", total_pence=pence,
                      status="final", number=number, customer_phone="+447700900555", deposit_pence=deposit, deposit_paid_at=deposit_at)
        session.add(quote)
        session.flush()
        session.add(Invoice(client_id=client_id, quote_id=quote.id, number=number, customer_address="12 Private Road", paid_at=paid_at))
        session.commit()


def add_records():
    """One payment and two expenses in Q3, one of them with a photo."""
    add_paid(1, "Mrs Jones", 50000, datetime(2026, 11, 25, tzinfo=timezone.utc))
    photo = database.hold_receipt_photo(1, b"jpeg-bytes")
    database.save_expense(1, date(2026, 11, 14), "Screwfix", 4250, "materials", vat_pence=708, photo_id=photo)
    database.save_expense(1, date(2026, 12, 1), "Shell", 6000, "van")


def link_path(share):
    """Return a share's link without the website's name, to open with the test client."""
    parts = urlsplit(accountant.share_link(share))
    return f"{parts.path}?{parts.query}"


def file_path(share, kind):
    parts = urlsplit(accountant.share_link(share))
    return f"{parts.path}/records.{kind}?{parts.query}"


def sheets(content):
    return {sheet.title: list(sheet.iter_rows(values_only=True)) for sheet in load_workbook(BytesIO(content))}


# The periods


def test_the_quarters_and_years_on_offer():
    assert [p.name for p in accountant.quarters(TODAY)] == [
        "Q3 of the 2026-27 tax year", "Q2 of the 2026-27 tax year", "Q1 of the 2026-27 tax year",
        "Q4 of the 2025-26 tax year", "Q3 of the 2025-26 tax year",
    ]
    assert [p.dates for p in accountant.years(TODAY)] == ["6 April 2026 to 5 April 2027", "6 April 2025 to 5 April 2026"]


def test_the_tax_year_changes_on_6_april():
    assert accountant.tax_year_for(date(2027, 4, 5)) == (date(2026, 4, 6), date(2027, 4, 6))
    assert accountant.tax_year_for(date(2027, 4, 6)) == (date(2027, 4, 6), date(2028, 4, 6))


def test_a_made_up_period_means_this_quarter():
    for key in ("", "quarter-1999-04-06", "year-2010", "<script>"):
        assert accountant.find_period(key, TODAY) == Q3
    assert accountant.find_period("year-2026", TODAY) == YEAR


@pytest.mark.parametrize("words, key", [
    ("", "quarter-2026-10-06"), ("LAST", "quarter-2026-07-06"), ("last quarter", "quarter-2026-07-06"),
    ("YEAR", "year-2026"), ("LAST YEAR", "year-2025"), ("last tax year's", "year-2025"),
])
def test_periods_can_be_asked_for_in_words(words, key):
    assert accountant.period_from_words(words, TODAY).key == key


def test_other_words_arent_a_period():
    assert accountant.period_from_words("fees 200", TODAY) is None


# What the accountant gets


def test_the_records_only_cover_the_period(plus):
    add_records()
    # The last moment of Q2 and the first of Q4, in UK time.
    add_paid(1, "Too Early", 100, datetime(2026, 10, 5, 22, 59, tzinfo=timezone.utc), number=2)
    add_paid(1, "Too Late", 100, datetime(2027, 1, 6, 0, 0, tzinfo=timezone.utc), number=3)
    database.save_expense(1, date(2026, 10, 5), "Early Shop", 100, "tools")
    database.save_expense(1, date(2027, 1, 6), "Late Shop", 100, "tools")

    records = accountant.records_for(database.get_client(1), Q3)

    assert [row["customer"] for row in records["payments"]] == ["Mrs Jones"]
    assert [expense.shop for expense in records["expenses"]] == ["Screwfix", "Shell"]


def test_the_rows_add_up_to_the_totals_with_deposits(plus):
    # The deposit was in Q2, so only the rest of that job is in Q3.
    add_paid(1, "Mrs Hale", 30000, datetime(2026, 10, 20, tzinfo=timezone.utc), deposit=10000,
             deposit_at=datetime(2026, 9, 1, tzinfo=timezone.utc))
    # Paid in full up front: the invoice for nothing isn't a payment.
    add_paid(1, "Mr Lee", 5000, datetime(2026, 11, 2, tzinfo=timezone.utc), deposit=5000,
             deposit_at=datetime(2026, 11, 1, tzinfo=timezone.utc), number=2)

    for period, expected in ((Q3, 25000), (YEAR, 35000)):
        records = accountant.records_for(database.get_client(1), period)
        assert sum(row["pence"] for row in records["payments"]) == records["figures"]["income_pence"] == expected


def test_the_spreadsheet_leaves_out_private_details(plus):
    add_records()
    database.save_customer_notes(1, database.customers_for(1)[0]["id"], "Key under the mat")
    share = accountant.share_for(1, YEAR)

    book = sheets(client.get(file_path(share, "xlsx")).content)

    assert list(book) == ["Summary", "Money in", "Money out", "Tax quarters"]
    everything = str(book)
    assert "Mrs Jones" in everything
    for private in ("900555", "Private Road", "Key under", "Secret title"):
        assert private not in everything
    assert book["Money in"][1][1:5] == ("Invoice", "INV-0001", "Mrs Jones", 500)
    assert book["Money out"][1][1:] == ("Screwfix", "Materials", 42.5, 7.08, "Receipts/2026-11-14 Screwfix 1.jpg")
    assert ("Expenses with no receipt photo", 1) in book["Summary"]


def test_a_years_quarters_add_up_to_the_year(plus):
    add_records()
    add_paid(1, "Mr Lee", 7000, datetime(2026, 5, 1, tzinfo=timezone.utc), number=2)

    rows = sheets(client.get(file_path(accountant.share_for(1, YEAR), "xlsx")).content)["Tax quarters"]

    assert [row[3] for row in rows[1:]] == [70, 0, 500, 0]
    assert [row[4] for row in rows[1:]] == [0, 0, 102.5, 0]


def test_words_starting_with_equals_never_become_formulas(plus):
    add_paid(1, '=HYPERLINK("https://example.test","Mrs Jones")', 100, datetime(2026, 11, 25, tzinfo=timezone.utc))

    content = client.get(file_path(accountant.share_for(1, Q3), "xlsx")).content

    cell = load_workbook(BytesIO(content))["Money in"]["D2"]
    assert cell.value.startswith("=HYPERLINK") and cell.data_type == "s"


def test_the_zip_has_the_spreadsheet_and_only_this_periods_photos(plus):
    add_records()
    old = database.hold_receipt_photo(1, b"old")
    database.save_expense(1, date(2026, 7, 10), "Old Shop", 100, "tools", photo_id=old)

    response = client.get(file_path(accountant.share_for(1, Q3), "zip"))

    bundle = ZipFile(BytesIO(response.content))
    assert int(response.headers["content-length"]) == len(response.content)
    assert bundle.namelist() == ["Test-Plumbing-2026-10-06-to-2027-01-05.xlsx", "Receipts/2026-11-14 Screwfix 1.jpg"]
    assert bundle.read("Receipts/2026-11-14 Screwfix 1.jpg") == b"jpeg-bytes"


def test_a_business_name_with_odd_characters_still_downloads(plus):
    add_records()
    with Session(database.engine) as session:
        row = session.get(Client, 1)
        row.business_name = 'Zoë’s "Best" Plumbing 🔧\r\n'
        session.add(row)
        session.commit()

    response = client.get(file_path(accountant.share_for(1, Q3), "xlsx"))

    assert response.status_code == 200
    assert 'filename="Zo-s-Best-Plumbing-2026-10-06-to-2027-01-05.xlsx"' in response.headers["content-disposition"]


# The link


def test_the_link_opens_without_a_login(plus):
    add_records()

    response = client.get(link_path(accountant.share_for(1, Q3)))

    assert response.status_code == 200
    assert "Records from Test Plumbing" in response.text and "£500.00" in response.text and "£102.50" in response.text
    # Nothing to log in to or move around, and nothing kept or passed on.
    assert "<nav" not in response.text
    assert response.headers["cache-control"] == "no-store" and response.headers["referrer-policy"] == "no-referrer"


def test_a_changed_link_doesnt_open(plus):
    add_records()
    share = accountant.share_for(1, Q3)
    parts = urlsplit(accountant.share_link(share))
    query = {key: value[0] for key, value in parse_qs(parts.query).items()}
    later = int(query["expires"]) + 86400

    for path in (
        parts.path,
        f"{parts.path}?expires={later}&sig={query['sig']}",
        f"{parts.path}?expires={query['expires']}&sig={'0' * 64}",
        f"/a/{share.id}?expires={query['expires']}&sig={query['sig']}",
        f"{parts.path}/records.xlsx?expires={later}&sig={query['sig']}",
        f"{parts.path}/records.zip",
        f"{parts.path}/records.exe?{parts.query}",
    ):
        response = client.get(path)
        assert response.status_code == 404 and "stopped working" in response.text


def test_a_link_stops_after_30_days(plus):
    add_records()
    share = accountant.share_for(1, Q3)

    set_now(plus, NOW + timedelta(days=30, minutes=1))

    assert client.get(link_path(share)).status_code == 404
    assert client.get(file_path(share, "xlsx")).status_code == 404
    assert database.delete_expired(database.now_utc())["accountantshare"] == 1


def test_turning_a_link_off_stops_it_and_an_old_link_never_opens_a_new_share(plus):
    add_records()
    old = accountant.share_for(1, Q3)
    headers = as_cookie(log_in())

    response = client.post(f"/accountant/{old.id}/off", headers=headers, follow_redirects=False)

    assert "did=accountant_off" in response.headers["location"]
    assert client.get(link_path(old)).status_code == 404
    # SQLite gives the next row the same id, which is why the address uses a random code.
    other = second_client()
    database.save_expense(other, date(2026, 12, 1), "Their Shop", 31337, "tools")
    new = accountant.share_for(other, Q3)
    assert new.id == old.id
    assert client.get(link_path(old)).status_code == 404


def test_nobody_can_turn_off_or_see_another_clients_link(plus):
    other = second_client()
    database.save_expense(other, date(2026, 12, 1), "Their Shop", 31337, "tools")
    theirs = accountant.share_for(other, Q3)
    headers = as_cookie(log_in())

    client.post(f"/accountant/{theirs.id}/off", headers=headers)

    assert client.get(link_path(theirs)).status_code == 200
    text = client.get("/accountant", headers=headers).text
    assert theirs.code not in text and "313.37" not in text


@pytest.mark.parametrize("change", [lambda: database.set_plan(1, "pro"), lambda: database.set_active(1, False)])
def test_the_link_stops_if_they_leave_pro_plus_or_pause(plus, change):
    add_records()
    share = accountant.share_for(1, Q3)
    change()

    assert client.get(link_path(share)).status_code == 404
    assert client.get(file_path(share, "zip")).status_code == 404


def test_deleting_a_client_deletes_their_links(plus):
    add_records()
    share = accountant.share_for(1, Q3)

    assert database.delete_client(1)["accountantshare"] == 1
    assert client.get(link_path(share)).status_code == 404


def test_sharing_again_gives_the_same_link_until_its_last_week(plus):
    first = accountant.share_for(1, Q3)
    assert accountant.share_for(1, Q3).code == first.code
    assert accountant.share_for(1, YEAR).code != first.code

    set_now(plus, NOW + timedelta(days=24))
    assert accountant.share_for(1, Q3).code != first.code


# The tradesperson's page


def test_the_page_makes_a_link_and_shows_when_its_downloaded(plus):
    add_records()
    headers = as_cookie(log_in())

    response = client.post("/accountant/share", data={"period": Q3.key}, headers=headers, follow_redirects=False)
    assert "did=accountant_link" in response.headers["location"]

    with Session(database.engine) as session:
        share = session.exec(select(AccountantShare)).one()
    # Opening the page isn't a download: WhatsApp does that for its preview.
    client.get(link_path(share))
    text = client.get("/accountant", headers=headers).text
    assert f"/a/{share.code}?" in text and "Works until 27 January 2027" in text and "Not downloaded yet" in text

    client.get(file_path(share, "xlsx"))
    assert "Last downloaded on 28 December 2026" in client.get("/accountant", headers=headers).text


def test_a_period_with_nothing_in_it_cant_be_shared(plus):
    headers = as_cookie(log_in())

    assert "Nothing saved for these dates" in client.get("/accountant", headers=headers).text
    response = client.post("/accountant/share", data={"period": Q3.key}, headers=headers, follow_redirects=False)

    assert "did=accountant_failed" in response.headers["location"]
    assert database.accountant_shares(1, NOW) == []


def test_the_page_works_with_no_link_secret(plus):
    add_records()
    plus.setattr(settings, "QUOTE_LINK_SECRET", "")
    headers = as_cookie(log_in())

    assert client.get("/accountant", headers=headers).status_code == 200
    response = client.post("/accountant/share", data={"period": Q3.key}, headers=headers, follow_redirects=False)
    assert "did=accountant_failed" in response.headers["location"]


def test_their_own_downloads_match_what_the_accountant_gets(plus):
    add_records()
    headers = as_cookie(log_in())

    mine = client.get(f"/accountant/records.xlsx?period={Q3.key}", headers=headers)
    theirs = client.get(file_path(accountant.share_for(1, Q3), "xlsx"))

    assert sheets(mine.content) == sheets(theirs.content)


def test_it_needs_a_login_and_pro_plus(plus):
    for path in ("/accountant", "/accountant/records.xlsx", "/accountant/records.zip"):
        assert client.get(path).status_code == 401
    assert client.post("/accountant/share").status_code == 401
    assert client.post("/accountant/1/off").status_code == 401

    headers = as_cookie(log_in())
    assert 'href="/accountant"' in client.get("/money", headers=headers).text
    assert client.get("/money?show=expenses", headers=headers).text.count('href="/accountant"') == 1
    database.set_plan(1, "pro")
    assert 'href="/accountant"' not in client.get("/money", headers=headers).text
    assert client.get("/accountant", headers=headers, follow_redirects=False).headers["location"] == "/money"


# On WhatsApp


def say(words):
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", words)[0]


def test_accountant_on_whatsapp_gives_a_link_that_works(plus):
    add_records()

    reply = say("accountant")

    link = next(word for word in reply.split() if "/a/" in word)
    assert "£500.00 in, £102.50 out, and 1 receipt photo" in reply and "27 January 2027" in reply
    parts = urlsplit(link)
    assert client.get(f"{parts.path}?{parts.query}").status_code == 200


def test_accountant_with_nothing_saved_or_other_words_makes_no_link(plus):
    assert "no money in or out" in say("ACCOUNTANT LAST")
    add_records()
    assert "send ACCOUNTANT for this tax quarter" in say("accountant fees 200")
    assert database.accountant_shares(1, NOW) == []


def test_accountant_is_pro_plus_only(plus):
    add_records()
    database.set_plan(1, "pro")

    assert say("ACCOUNTANT") == whatsapp.PLUS_ONLY_RECEIPTS


def test_a_plain_message_can_ask_for_the_accountant_link(plus):
    add_records()
    plus.setattr(whatsapp, "route_message", lambda message: ("ACCOUNTANT", "YEAR"))

    assert "/a/" in say("can you send my stuff to my accountant")


def test_tax_points_to_the_accountant_link_not_the_full_export(plus):
    text = quarter_text(1, "", TODAY)

    assert "ACCOUNTANT" in text and "EXPORT" not in text
