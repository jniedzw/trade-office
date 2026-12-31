"""Accountants' own pages, the tradespeople who connect to them, and their clients who send receipts."""

import re
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from PIL import Image
from sqlmodel import Session, select

import accountant
import ai
import billing
import create_button_templates
import database
import firm_chat
import firms
import request_page
import settings
import stripe_webhooks
import whatsapp
from database import FirmClient, FirmLogin, FirmReceipt
from test_accountant import add_records
from test_expenses import second_client
from test_main import OUR_NUMBER, OWNER, client, use_fakes

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
FIRM_MOBILE, OTHER_MOBILE = "+447700900601", "+447700900602"
DAN, SAM = "+447700900701", "+447700900702"
QUARTER = "quarter-2026-10-06"


@pytest.fixture
def setup(monkeypatch, tmp_path):
    """Two firms on 30 December 2026, and the texts sent to them."""
    use_fakes(monkeypatch, tmp_path)
    set_now(monkeypatch, NOW)
    monkeypatch.setattr(settings, "WHATSAPP_RECEIPTS_TEMPLATE", None)
    database.set_plan(1, "plus")
    texts = []
    monkeypatch.setattr("firm_page.try_send", lambda to, body, number: texts.append((to, body)) or True)
    monkeypatch.texts = texts
    monkeypatch.firm = firms.add_firm("Bright Books", "Asha", FIRM_MOBILE, free_seats=3)
    monkeypatch.other = firms.add_firm("Other Accounts", "Lee", OTHER_MOBILE, free_seats=3)
    for firm in firms.all_firms():
        firms.change_firm(firm.id, terms_agreed_at=NOW)
    return monkeypatch


def set_now(monkeypatch, moment):
    for module in (database, whatsapp):
        monkeypatch.setattr(module, "now_utc", lambda: moment)


def say(mobile, body="", media=()):
    return whatsapp.whatsapp_reply(f"whatsapp:{mobile}", body, media).text


def cookie_for(firm):
    """Log a firm in, and return the header its browser sends."""
    token = firms.use_login_code(firm.mobile, firms.make_login_code(firm))
    return {"cookie": f"firm={token}"}


def get(path, firm):
    return client.get(path, headers=cookie_for(firm), follow_redirects=False)


def post(path, firm, **data):
    return client.post(path, headers=cookie_for(firm), data=data, follow_redirects=False)


def join(firm, name="Webb Joinery", mobile=DAN):
    """Add a client who's tapped the link and said YES."""
    added = firms.add_firm_client(firm, name)
    say(mobile, f"JOIN {added.code}")
    say(mobile, "yes")
    return firms.get_firm_client(firm.id, added.id)


def send_photo(monkeypatch, mobile, read):
    """Send a receipt photo that the AI reads as `read`."""
    picture = BytesIO()
    Image.new("RGB", (40, 60), "white").save(picture, "JPEG")
    monkeypatch.setattr(firm_chat, "download_media", lambda link: picture.getvalue())
    monkeypatch.setattr(ai, "read_receipt", lambda today: dict(read) if read else None)
    return say(mobile, media=[("https://example.test/photo", "image/jpeg")])


SCREWFIX = {"spent_on": date(2026, 12, 14), "shop": "Screwfix", "total_pence": 4250, "vat_pence": 708, "category": "materials", "date_read": True}


# Logging in


def test_logging_in_with_a_texted_code(setup):
    asked = client.post("/firm/login", data={"mobile": "07700 900601"}, follow_redirects=False)
    # On to a page that can be refreshed without sending another code. No mobile in the address.
    assert asked.headers["location"] == "/firm/login?step=sent"
    page = client.get("/firm/login?step=sent", headers={"cookie": f"firm_mobile={asked.cookies['firm_mobile']}"})
    assert "07700 900601" in page.text and "Check your texts" in page.text
    to, body = setup.texts[0]
    code = re.match(r"\d{6}", body)[0]
    response = client.post("/firm/login/code", data={"mobile": "07700 900601", "code": code}, follow_redirects=False)

    assert len(setup.texts) == 1 and to == FIRM_MOBILE
    assert response.headers["location"] == "/firm"
    assert all(word in response.headers["set-cookie"] for word in ("HttpOnly", "Secure", "SameSite=strict", "Path=/firm"))
    assert "Bright Books" in client.get("/firm", headers={"cookie": f"firm={response.cookies['firm']}"}).text
    # A code works once, and only hashes are saved.
    again = client.post("/firm/login/code", data={"mobile": "07700 900601", "code": code}, follow_redirects=False)
    assert again.headers["location"] == "/firm/login?step=wrong" and "firm" not in again.cookies
    with Session(database.engine) as session:
        assert all(code not in row.token_hash and len(row.token_hash) == 64 for row in session.exec(select(FirmLogin)))


def test_a_double_tap_on_log_in_still_logs_them_in(setup):
    code = firms.make_login_code(setup.firm)
    tap = {"data": {"mobile": "07700 900601", "code": code}, "follow_redirects": False}
    first = client.post("/firm/login/code", **tap)
    # The browser follows the second tap's answer, but by then it has the cookie from the first.
    second = client.post("/firm/login/code", **tap)
    then = client.get(second.headers["location"], headers={"cookie": f"firm={first.cookies['firm']}"}, follow_redirects=False)
    assert then.headers["location"] == "/firm"


def test_a_code_on_whatsapp_when_the_text_doesnt_come(setup):
    page = client.get("/firm/login?step=sent", headers={"cookie": f'firm_mobile="{FIRM_MOBILE}"'}).text
    assert "Get my code on WhatsApp" in page and "?text=LOGIN%20CODE" in page
    # It logs in just like a texted one, and nothing is texted.
    code = re.match(r"\d{6}", say(FIRM_MOBILE, "Login code"))[0]
    assert firms.use_login_code(FIRM_MOBILE, code) and setup.texts == []
    # Only a firm's own mobile gets one, and it only opens that firm.
    assert "login code" not in say(DAN, "LOGIN CODE")
    code = re.match(r"\d{6}", say(OTHER_MOBILE, "LOGIN CODE"))[0]
    assert firms.use_login_code(FIRM_MOBILE, code) is None
    firms.change_firm(setup.other.id, active=False)
    assert "login code" not in say(OTHER_MOBILE, "LOGIN CODE")


def test_a_firm_that_also_uses_jack_still_gets_its_code(setup):
    trade = database.add_client("Bright Books", FIRM_MOBILE, "+447700900799", "Hi")
    assert "is your Ask Jack login code" in say(FIRM_MOBILE, "LOGIN CODE")
    # The code isn't kept with their chat.
    assert not database.get_client(trade).last_reply
    # Ten a day, texted or not.
    while "is your Ask Jack login code" in (answer := say(FIRM_MOBILE, "LOGIN CODE")):
        pass
    assert "a lot of codes today" in answer


def test_the_login_page_says_what_happened(setup):
    def show(step="", mobile="+447700900601", **headers):
        cookie = f"firm_mobile={mobile}" if mobile else "x=1"
        return client.get(f"/firm/login?step={step}", headers={"cookie": cookie, **headers}).text

    assert "code didn't work" in show("wrong") and "code didn't work" not in show("sent")
    assert "Either one works" in show("again")
    assert "Text me a code" in show("new") and "Text me a code" in show("wrong", mobile="")
    # Something odd in the cookie is ignored.
    assert "Text me a code" in show("sent", mobile="<script>")
    # A link in an email or WhatsApp Web arrives without the login cookie, so the page loads once more.
    again = 'location.replace("/firm")'
    assert again in show(**{"sec-fetch-site": "cross-site"}) and again not in show(**{"sec-fetch-site": "same-origin"})
    # An iPhone can fill in their mobile without the +44.
    assert client.post("/firm/login", data={"mobile": "7700900699"}, follow_redirects=False).cookies["firm_mobile"].strip('"') == "+447700900699"
    bad = client.post("/firm/login", data={"mobile": "0770"})
    assert "look like a UK mobile" in bad.text and 'value="0770"' in bad.text and setup.texts == []


def test_an_unknown_mobile_gets_the_same_page_and_no_text(setup):
    answers = []
    for mobile in ("07700 900601", "07700 900699"):
        asked = client.post("/firm/login", data={"mobile": mobile}, follow_redirects=False)
        shown = client.get(asked.headers["location"], headers={"cookie": f"firm_mobile={asked.cookies['firm_mobile']}"})
        answers.append((asked.headers["location"], shown.text.replace(mobile[-6:], "X")))

    assert len(setup.texts) == 1
    assert answers[0] == answers[1]


def test_asking_again_straight_away_sends_one_text(setup):
    ask = lambda: client.post("/firm/login", data={"mobile": "07700 900601"}, follow_redirects=False)
    ask()
    ask()
    assert len(setup.texts) == 1
    set_now(setup, NOW + timedelta(seconds=30))
    ask()
    assert len(setup.texts) == 2
    # Once a code's used, there's no wait for the next.
    assert firms.use_login_code(FIRM_MOBILE, setup.texts[1][1][:6])
    ask()
    assert len(setup.texts) == 3


def test_a_code_cant_be_guessed(setup):
    code = firms.make_login_code(setup.firm)
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(firms.MAX_TRIES):
        assert firms.use_login_code(FIRM_MOBILE, wrong) is None

    assert firms.use_login_code(FIRM_MOBILE, code) is None
    # Nor by asking for new ones over and over.
    assert len([1 for _ in range(30) if firms.make_login_code(setup.firm)]) == firms.MAX_CODES_A_DAY - 1


def test_more_codes_dont_mean_more_guesses(setup):
    codes = {firms.make_login_code(setup.firm) for _ in range(3)}
    wrong = next(guess for guess in ("000000", "111111", "222222", "333333") if guess not in codes)
    for _ in range(firms.MAX_TRIES):
        assert firms.use_login_code(FIRM_MOBILE, wrong) is None
    assert not any(firms.use_login_code(FIRM_MOBILE, code) for code in codes)


def test_a_text_that_arrives_late_still_works_but_only_once(setup):
    first, second = firms.make_login_code(setup.firm), firms.make_login_code(setup.firm)
    assert firms.use_login_code(FIRM_MOBILE, first)
    # Logging in uses up every code they had.
    assert firms.use_login_code(FIRM_MOBILE, first) is None and firms.use_login_code(FIRM_MOBILE, second) is None


def test_old_codes_and_other_firms_codes_dont_work(setup):
    code = firms.make_login_code(setup.firm)
    assert firms.use_login_code(OTHER_MOBILE, code) is None
    set_now(setup, NOW + timedelta(minutes=11))
    assert firms.use_login_code(FIRM_MOBILE, code) is None


def test_a_session_ends_when_paused_logged_out_or_old(setup):
    cookie = cookie_for(setup.firm)
    assert client.get("/firm", headers=cookie, follow_redirects=False).status_code == 200
    client.post("/firm/logout", headers=cookie)
    assert client.get("/firm", headers=cookie, follow_redirects=False).headers["location"] == "/firm/login"

    cookie = cookie_for(setup.firm)
    firms.change_firm(setup.firm.id, active=False)
    firms.change_firm(setup.firm.id, active=True)
    assert client.get("/firm", headers=cookie, follow_redirects=False).status_code == 303

    cookie = cookie_for(setup.firm)
    set_now(setup, NOW + timedelta(days=8))
    assert client.get("/firm", headers=cookie, follow_redirects=False).status_code == 303


def test_nothing_opens_before_the_terms_are_agreed(setup):
    firms.change_firm(setup.firm.id, terms_agreed_at=None)
    cookie = cookie_for(setup.firm)
    assert client.get("/firm", headers=cookie, follow_redirects=False).headers["location"] == "/firm/terms"
    client.post("/firm/terms", headers=cookie, data={})
    assert client.get("/firm", headers=cookie, follow_redirects=False).status_code == 303
    client.post("/firm/terms", headers=cookie, data={"agree": "yes"})
    assert client.get("/firm", headers=cookie, follow_redirects=False).status_code == 200


# Tradespeople who connect


def test_a_tradesperson_connects_only_by_saying_yes(setup):
    asked = say(OWNER, f"connect {setup.firm.code.lower()}")
    assert "Bright Books" in asked and "won't see customers' phone numbers" in asked
    assert firms.trades_of(setup.firm.id) == []
    say(OWNER, "no")
    assert firms.trades_of(setup.firm.id) == []

    say(OWNER, f"CONNECT {setup.firm.code}")
    assert "can see your records now" in say(OWNER, "Yes")
    assert [trade.id for trade in firms.trades_of(setup.firm.id)] == [1]
    assert firms.trades_of(setup.other.id) == []


def test_connecting_to_another_accountant_replaces_the_first(setup):
    firms.connect_trade(setup.firm.id, 1)
    assert "instead of Bright Books" in say(OWNER, f"CONNECT {setup.other.code}")
    say(OWNER, "yes")
    assert firms.trades_of(setup.firm.id) == [] and len(firms.trades_of(setup.other.id)) == 1


def test_jobs_that_start_with_connect_are_still_jobs(setup):
    asked = []
    setup.setattr(whatsapp, "route_message", lambda message: asked.append(message))
    for message in ("Connect the cooker at Mrs Jones's", "Connect cooker", "Disconnect the old boiler"):
        say(OWNER, message)
    assert len(asked) == 3


def test_only_pro_plus_can_connect(setup):
    database.set_plan(1, "pro")
    assert say(OWNER, f"CONNECT {setup.firm.code}") == whatsapp.PLUS_ONLY_RECEIPTS


@pytest.mark.parametrize("stop", ["message", "page", "pause", "plan"])
def test_a_tradesperson_disappears_straight_away(setup, stop):
    firms.connect_trade(setup.firm.id, 1)
    assert get("/firm/trades/1", setup.firm).status_code == 200
    if stop == "message":
        assert "Bright Books can't see" in say(OWNER, "Disconnect accountant")
    elif stop == "page":
        from test_web import as_cookie, log_in
        client.post("/accountant/disconnect", headers=as_cookie(log_in()))
    elif stop == "pause":
        database.set_active(1, False)
    else:
        database.set_plan(1, "pro")
    assert get("/firm/trades/1", setup.firm).status_code == 404
    assert get(f"/firm/trades/1/records.zip?period={QUARTER}", setup.firm).status_code == 404


def test_what_the_firm_sees_of_a_tradesperson(setup):
    add_records()
    firms.connect_trade(setup.firm.id, 1)
    page = get(f"/firm/trades/1?period={QUARTER}", setup.firm).text
    assert "£500.00" in page and "£102.50" in page
    for private in ("+447700900555", "07700 900555", "12 Private Road"):
        assert private not in page
    files = get(f"/firm/trades/1/records.zip?period={QUARTER}", setup.firm)
    assert len(ZipFile(BytesIO(files.content)).namelist()) == 2
    # One of the two expenses has no photo.
    assert "1 missing a photo" in get(f"/firm?period={QUARTER}", setup.firm).text


# The firm's own clients


def test_joining_needs_a_yes(setup):
    added = firms.add_firm_client(setup.firm, "Webb Joinery")
    asked = say(DAN, f"Join {added.code.lower()}")
    assert "Bright Books" in asked and "Reply YES to agree" in asked and "AI reads them" in asked
    assert "I need a YES" in say(DAN, "Screwfix 42.50 materials")
    assert firms.receipts_of(added.id) == []

    assert "all set" in say(DAN, "Yes")
    joined = firms.get_firm_client(setup.firm.id, added.id)
    assert (joined.status, joined.mobile, joined.asked_mobile) == ("joined", DAN, None)
    # The link only works for one phone.
    assert "isn't working" in say(SAM, f"JOIN {added.code}")


def test_saying_no_or_nothing_forgets_the_mobile(setup):
    added = firms.add_firm_client(setup.firm, "Webb Joinery")
    say(DAN, f"JOIN {added.code}")
    say(DAN, "No thanks")
    assert say(DAN, "yes") == whatsapp.WHATSAPP_NOT_A_CLIENT

    say(DAN, f"JOIN {added.code}")
    set_now(setup, NOW + timedelta(days=2))
    assert say(DAN, "yes") == whatsapp.WHATSAPP_NOT_A_CLIENT
    assert firms.forget_unanswered() == 1
    assert firms.get_firm_client(setup.firm.id, added.id).asked_mobile is None


def test_yes_goes_to_the_last_link_tapped(setup):
    newer = firms.add_firm_client(setup.firm, "First")
    last_tapped = newer
    second = firms.add_firm_client(setup.other, "Second")
    say(DAN, f"JOIN {second.code}")
    say(DAN, f"JOIN {last_tapped.code}")
    say(DAN, "yes")
    assert firms.client_by_mobile(DAN).id == last_tapped.id


def test_someone_with_one_accountant_must_leave_before_joining_another(setup):
    join(setup.firm)
    other = firms.add_firm_client(setup.other, "Webb Joinery")
    assert "send LEAVE first" in say(DAN, f"JOIN {other.code}")
    say(DAN, "LEAVE")
    say(DAN, f"JOIN {other.code}")
    say(DAN, "yes")
    assert firms.client_by_mobile(DAN).firm_id == setup.other.id


def test_an_ask_jack_client_isnt_mixed_up_with_a_firms_client(setup):
    added = firms.add_firm_client(setup.firm, "Test")
    assert "already use Jack" in say(OWNER, f"JOIN {added.code}")
    assert firms.get_firm_client(setup.firm.id, added.id).asked_mobile is None


def test_a_photo_is_saved_straight_away(setup):
    dan = join(setup.firm)
    assert send_photo(setup, DAN, SCREWFIX) == "Saved: 14 Dec, Screwfix, £42.50, Materials."
    [receipt] = firms.receipts_of(dan.id)
    assert (receipt.total_pence, receipt.vat_pence, receipt.check) == (4250, 708, "")
    assert firms.receipt_photo(dan.id, receipt.id).startswith(b"\xff\xd8")


def test_photos_that_need_checking_are_kept_and_flagged(setup):
    dan = join(setup.firm)
    send_photo(setup, DAN, SCREWFIX)
    assert "already sent" in send_photo(setup, DAN, SCREWFIX)
    send_photo(setup, DAN, {**SCREWFIX, "shop": "Shell", "date_read": False})
    assert "couldn't read" in send_photo(setup, DAN, None)
    assert [r.check for r in sorted(firms.receipts_of(dan.id), key=lambda r: r.id)] == [
        "", "Might be a duplicate", "Couldn't read the date", "Couldn't read it"]
    # Never mistaken for £0, in the list or the spreadsheet.
    page = get(f"/firm/clients/{dan.id}", setup.firm).text
    assert "No total" in page and "3 to check" in get("/firm", setup.firm).text
    book = load_workbook(BytesIO(get(f"/firm/clients/{dan.id}/records.xlsx?period={QUARTER}", setup.firm).content))
    assert None in [cell.value for cell in book["Receipts"]["D"]]


def test_typed_receipts_undo_and_chat(setup):
    dan = join(setup.firm)
    assert "Saved: 30 Dec, Shell, £60.00, Van" in say(DAN, "Shell 60 fuel")
    for chat in ("see you at 5", "thanks", "can you ring me on 07700 900123"):
        assert "Send me a photo" in say(DAN, chat)
    assert len(firms.receipts_of(dan.id)) == 1
    assert "deleted Shell, £60.00" in say(DAN, "undo")
    assert firms.receipts_of(dan.id) == []


def test_leaving_stops_everything(setup):
    dan = join(setup.firm)
    say(DAN, "Shell 60 fuel")
    say(DAN, "leave")
    assert say(DAN, "Shell 70 fuel") == whatsapp.WHATSAPP_NOT_A_CLIENT
    left = firms.get_firm_client(setup.firm.id, dan.id)
    assert (left.status, left.mobile) == ("left", None) and len(firms.receipts_of(dan.id)) == 1


def test_one_person_cant_run_up_a_bill(setup):
    dan = join(setup.firm)
    setup.setattr(firm_chat, "MAX_A_DAY", 2)
    for shop in ("A", "B", "C"):
        last = send_photo(setup, DAN, {**SCREWFIX, "shop": shop})
    assert "rest tomorrow" in last and len(firms.receipts_of(dan.id)) == 2


# One firm never sees another's


def test_a_firm_cant_open_anything_of_another_firms(setup):
    second_client()
    database.set_plan(2, "plus")
    firms.connect_trade(setup.firm.id, 1)
    dan = join(setup.firm)
    send_photo(setup, DAN, SCREWFIX)
    [receipt] = firms.receipts_of(dan.id)
    mine = f"/firm/clients/{dan.id}"
    # One login each, because a firm can only have 10 codes a day.
    cookies = {firm.id: cookie_for(firm) for firm in (setup.firm, setup.other)}

    def get(path, firm):
        return client.get(path, headers=cookies[firm.id], follow_redirects=False)

    def post(path, firm, **data):
        return client.post(path, headers=cookies[firm.id], data=data, follow_redirects=False)

    for path in ("/firm/trades/1", "/firm/trades/1/records.xlsx", mine, f"{mine}/records.zip", f"{mine}/receipts/{receipt.id}.jpg"):
        assert get(path, setup.firm).status_code == 200, path
        assert get(path, setup.other).status_code == 404, path
        assert client.get(path, follow_redirects=False).headers["location"] == "/firm/login", path
    # A tradesperson who never connected.
    assert get("/firm/trades/2", setup.firm).status_code == 404
    for path in (f"{mine}/delete", f"{mine}/name", f"{mine}/invite", f"{mine}/remind", f"{mine}/receipts/{receipt.id}", f"{mine}/receipts/{receipt.id}/delete"):
        assert post(path, setup.other, name="Mine now", spent_on="2026-12-01", total="1.00", category="other").status_code == 404, path
    # Nor their receipt through a client of their own.
    sam = join(setup.other, "Sam Reed", SAM)
    assert get(f"/firm/clients/{sam.id}/receipts/{receipt.id}.jpg", setup.other).status_code == 404
    post(f"/firm/clients/{sam.id}/receipts/{receipt.id}/delete", setup.other)
    assert firms.receipts_of(dan.id) == [receipt]
    assert "Webb Joinery" not in get("/firm", setup.other).text
    everyone = ZipFile(BytesIO(get(f"/firm/everyone.zip?period={QUARTER}", setup.other).content))
    assert everyone.namelist() == []


def test_every_firm_page_is_private(setup):
    dan = join(setup.firm)
    for path in ("/firm", f"/firm/clients/{dan.id}", "/firm/everyone.zip", "/firm/login"):
        assert get(path, setup.firm).headers["cache-control"] == "no-store"


# The page's buttons


def test_adding_a_pasted_list_is_all_or_nothing(setup):
    assert "no_room" in post("/firm/clients", setup.firm, names="A\nB\nC\nD").headers["location"]
    assert firms.clients_of(setup.firm.id) == []
    assert "clients_added&n=3" in post("/firm/clients", setup.firm, names="A\n\n B  Ltd \nC").headers["location"]
    assert [c.name for c in firms.clients_of(setup.firm.id)] == ["A", "B Ltd", "C"]
    assert len({c.code for c in firms.clients_of(setup.firm.id)}) == 3


def test_checking_a_receipt(setup):
    dan = join(setup.firm)
    send_photo(setup, DAN, None)
    [receipt] = firms.receipts_of(dan.id)
    path = f"/firm/clients/{dan.id}/receipts/{receipt.id}"
    good = {"spent_on": "2026-11-02", "shop": "Toolstation", "total": "£12.00", "vat": "2", "category": "tools"}
    for bad in ({"total": ""}, {"total": "nope"}, {"vat": "12"}, {"spent_on": "soon"}, {"category": "cash"}):
        assert "receipt_bad" in post(path, setup.firm, **{**good, **bad}).headers["location"]
    assert firms.receipts_of(dan.id)[0].check
    post(path, setup.firm, **good)
    [saved] = firms.receipts_of(dan.id)
    assert (saved.spent_on, saved.shop, saved.total_pence, saved.vat_pence, saved.category, saved.check) == (
        date(2026, 11, 2), "Toolstation", 1200, 200, "tools", "")


def test_everyone_in_one_zip_with_safe_folders(setup):
    firms.connect_trade(setup.firm.id, 1)
    add_records()
    for name, mobile in (("../../Sam: Reed", SAM), ("sam reed", DAN)):
        join(setup.firm, name, mobile)
        send_photo(setup, mobile, SCREWFIX)
    names = ZipFile(BytesIO(get(f"/firm/everyone.zip?period={QUARTER}", setup.firm).content)).namelist()
    folders = {name.split("/")[0] for name in names}
    assert len(folders) == 3 and len(names) == len(set(names)) == 6
    assert not any(part in ("..", ".", "") for name in names for part in name.split("/"))


def test_a_new_link_or_deleting(setup):
    dan = join(setup.firm)
    say(DAN, "Shell 60 fuel")
    post(f"/firm/clients/{dan.id}/invite", setup.firm)
    fresh = firms.get_firm_client(setup.firm.id, dan.id)
    assert fresh.code != dan.code and (fresh.status, fresh.mobile) == ("invited", None) and len(firms.receipts_of(dan.id)) == 1
    post(f"/firm/clients/{dan.id}/delete", setup.firm)
    with Session(database.engine) as session:
        assert session.exec(select(FirmClient)).all() == [] and session.exec(select(FirmReceipt)).all() == []


def test_names_are_escaped_on_the_page(setup):
    added = firms.add_firm_client(setup.firm, "<script>alert(1)</script>")
    assert "<script>alert(1)" not in get("/firm", setup.firm).text + get(f"/firm/clients/{added.id}", setup.firm).text


# Reminders


@pytest.fixture
def reminding(setup):
    sent = []
    setup.setattr(settings, "WHATSAPP_RECEIPTS_TEMPLATE", "HX_RECEIPTS")
    # A paying firm, as these go on for longer than the free trial.
    firms.change_firm(setup.firm.id, stripe_subscription="sub_firm12345", paid_seats=5)
    setup.setattr(firm_chat, "send_template", lambda to, sid, gaps: sent.append((to, gaps["1"])))
    setup.sent = sent
    return setup


def run_days(monkeypatch, days):
    """Run the hourly job once a day at midday, for this many days."""
    for day in days:
        set_now(monkeypatch, NOW + timedelta(days=day))
        firm_chat.send_receipt_reminders()


def test_jack_reminds_twice_then_stops(reminding):
    join(reminding.firm)
    run_days(reminding, range(1, 14))
    assert reminding.sent == []
    run_days(reminding, range(14, 90))
    assert reminding.sent == [(DAN, "Bright Books")] * 2
    say(DAN, "Shell 60 fuel")
    run_days(reminding, range(90, 105))
    assert len(reminding.sent) == 3


def test_nobody_who_shouldnt_be_reminded_is(reminding):
    firms.add_firm_client(reminding.firm, "Never joined")
    join(reminding.firm, "Dan", DAN)
    say(DAN, "Reminders off")
    join(reminding.firm, "Sam", SAM)
    say(SAM, "LEAVE")
    run_days(reminding, range(1, 60))
    assert reminding.sent == []


def test_no_reminders_once_they_use_ask_jack_themselves(reminding):
    join(reminding.firm)
    database.add_client("Webb Joinery", DAN, "+447700900799", "Hi")
    run_days(reminding, range(1, 60))
    assert reminding.sent == []


def test_everything_sent_means_a_month_of_quiet(reminding):
    join(reminding.firm)
    assert "that's everything" in say(DAN, "That's everything!")
    run_days(reminding, range(1, 30))
    assert reminding.sent == []
    run_days(reminding, [30])
    assert len(reminding.sent) == 1


def test_no_reminders_at_night_or_without_the_template(reminding):
    join(reminding.firm)
    set_now(reminding, NOW + timedelta(days=20, hours=10))
    firm_chat.send_receipt_reminders()
    reminding.setattr(settings, "WHATSAPP_RECEIPTS_TEMPLATE", None)
    run_days(reminding, [20])
    assert reminding.sent == []


def test_the_remind_button_cant_be_used_to_pester(reminding):
    dan = join(reminding.firm)
    for _ in range(3):
        post(f"/firm/clients/{dan.id}/remind", reminding.firm)
    assert len(reminding.sent) == 1


# Paying


def subscription(price, **values):
    """What Stripe sends for a subscription at this price, in pence."""
    return {"id": "sub_firm12345", "items": {"data": [{"quantity": 1, "price": {"currency": "gbp", "unit_amount": price}}]}, **values}


@pytest.fixture
def paying(setup):
    told = []
    setup.setattr(stripe_webhooks, "tell_james", lambda text, client_id=None, problem=False: told.append(text))
    setup.setattr(billing, "get_subscription", lambda subscription_id: subscription(2500))
    setup.told = told
    return setup


def checkout(firm_id, subscription_id="sub_firm12345"):
    return {"id": f"cs_{subscription_id}", "mode": "subscription", "subscription": subscription_id, "client_reference_id": f"firm-{firm_id}"}


def test_paying_gives_room_for_clients_and_never_a_setup_form(paying):
    for _ in range(2):  # Stripe can send an event twice.
        stripe_webhooks.checkout_completed(checkout(paying.firm.id), {})
    assert firms.seats(firms.get_firm(paying.firm.id)) == 10
    assert paying.told == ["Bright Books is now paying for 10 clients."]
    assert database.all_setup_forms() == []


def test_each_package_gives_the_room_it_says():
    paid_for = {price: billing.firm_clients_paid_for(subscription(price)) for price in (1500, 2500, 5900, 9900, 16900)}
    assert paid_for == {1500: 5, 2500: 10, 5900: 25, 9900: 50, 16900: 100}
    # The webhook tells an accountant from a tradesperson by the price, so the two can't share one.
    assert all(billing.firm_clients_paid_for(subscription(price)) is None for price in billing.PLAN_BY_PRICE)
    assert len({package.link for package in billing.FIRM_PACKAGES}) == 5


def test_changing_package_and_stopping(paying):
    stripe_webhooks.checkout_completed(checkout(paying.firm.id), {})
    stripe_webhooks.subscription_updated(subscription(5900), {"items": {}})
    assert firms.get_firm(paying.firm.id).paid_seats == 25
    assert paying.told[-1] == "Bright Books now pays for 25 clients, was 10."
    stripe_webhooks.subscription_updated(subscription(1500), {"items": {}})
    assert firms.get_firm(paying.firm.id).paid_seats == 5
    # A price we don't know changes nothing, and James hears about it.
    stripe_webhooks.subscription_updated(subscription(4900), {"items": {}})
    assert firms.get_firm(paying.firm.id).paid_seats == 5 and "a price the app doesn't know" in paying.told[-1]
    stripe_webhooks.subscription_updated(subscription(1500, cancel_at=1800000000), {"cancel_at": None})
    assert "cancelled" in paying.told[-1]
    stripe_webhooks.subscription_deleted(subscription(1500), {})
    firm = firms.get_firm(paying.firm.id)
    assert (firm.paid_seats, firm.stripe_subscription, firm.active) == (0, "", True)


def test_james_hears_about_odd_payments(paying):
    stripe_webhooks.checkout_completed({**checkout(999)}, {})
    stripe_webhooks.checkout_completed({**checkout(1, "sub_noreference"), "client_reference_id": None}, {})
    assert all("can't tell which one" in text for text in paying.told) and len(paying.told) == 2
    stripe_webhooks.checkout_completed(checkout(paying.firm.id), {})
    stripe_webhooks.checkout_completed(checkout(paying.firm.id, "sub_second12345"), {})
    assert "paid twice" in paying.told[-1]
    assert database.all_setup_forms() == []


def test_a_tradesperson_paying_still_gets_a_setup_form(paying):
    paying.setattr(billing, "get_subscription", lambda subscription_id: subscription(6500))
    stripe_webhooks.checkout_completed({"id": "cs_trade", "mode": "subscription", "subscription": "sub_trade12345"}, {})
    assert len(database.all_setup_forms()) == 1


def test_clients_over_the_limit_are_paused_newest_first(setup):
    first, second = join(setup.firm, "First", DAN), join(setup.firm, "Second", SAM)
    firms.change_firm(setup.firm.id, free_seats=1)
    assert "Saved" in say(DAN, "Shell 60 fuel")
    assert "hasn't got this switched on" in say(SAM, "Shell 60 fuel")
    assert firms.receipts_of(second.id) == []
    assert "Over your limit" in get("/firm", setup.firm).text
    # They can always stop, whether or not anyone's paying.
    assert "Reminders are off" in say(SAM, "STOP")


def test_the_packages_say_which_firm_until_theyre_paying(setup):
    text = get("/firm", setup.firm).text
    for package in billing.FIRM_PACKAGES:
        assert f"{package.link}?client_reference_id=firm-{setup.firm.id}" in text
    assert "Up to 25 clients" in text and "£59 a month" in text and billing.FIRM_PORTAL not in text
    # Once they pay, they change it in Stripe. Another payment link would charge them twice.
    firms.change_firm(setup.firm.id, stripe_subscription="sub_firm12345", paid_seats=10)
    text = get("/firm", setup.firm).text
    assert billing.FIRM_PORTAL in text and "£25 a month" in text and "buy.stripe.com" not in text


def test_a_full_firm_is_shown_the_packages(setup):
    firms.change_firm(setup.firm.id, free_seats=1)
    join(setup.firm)
    text = get("/firm", setup.firm).text
    assert "You&#39;ve used all 1. Choose a package below" in text or "You've used all 1. Choose a package below" in text


def test_the_terms_give_the_prices(setup):
    text = client.get("/firm/terms").text
    assert "from £15 for up to 5 clients to £169 for up to 100" in text


# Admin, and the template


def test_admin_adds_changes_and_deletes_an_accountant(setup):
    admin = {"cookie": f"admin={database.start_admin_session(database.create_admin_link())}"}

    def send(path, **data):
        return client.post(f"/admin/accountants{path}", headers=admin, data=data, follow_redirects=False).headers["location"]

    def refused(path, **data):
        response = client.post(f"/admin/accountants{path}", headers=admin, data=data, follow_redirects=False)
        assert response.status_code == 200
        return response.text

    added = send("", name="New & Co", contact_name="Jo", mobile="07700 900603", free_seats="5")
    new = firms.firm_by_mobile("+447700900603")
    assert added == f"/admin/accountants/{new.id}?did=firm_added"
    assert "New &amp; Co" in client.get("/admin/accountants", headers=admin).text
    # A landline can't get codes, and two firms can't share a login. What was typed is still there to put right.
    problem = refused("", name="Typed Once", mobile="0151 496 0123")
    assert "Use a UK mobile" in problem and 'value="Typed Once"' in problem
    assert "Bright Books already logs in" in refused("", name="X", mobile="07700 900601")
    assert "Bright Books already logs in" in refused(f"/{new.id}", name="X", mobile="07700 900601")
    assert "Type the firm" in refused("", name=" ", mobile="07700 900604")
    assert "from 0 to 500" in refused("", name="X", mobile="07700 900604", free_seats="501")
    assert len(firms.all_firms()) == 3 and firms.get_firm(new.id).name == "New & Co"
    assert "firm_paused" in send(f"/{new.id}/active")
    assert firms.get_firm(new.id).active is False
    # Saving their details doesn't turn a paused firm back on.
    assert "firm_saved" in send(f"/{new.id}", name="New & Co", mobile="07700 900603", free_seats="1")
    assert firms.get_firm(new.id).active is False and firms.get_firm(new.id).free_seats == 1
    assert "firm_on" in send(f"/{new.id}/active", active="yes")
    assert firms.get_firm(new.id).active is True
    join(setup.firm)
    say(DAN, "Shell 60 fuel")
    assert "Type the firm&#39;s name exactly" in refused(f"/{setup.firm.id}/delete", confirm="wrong")
    assert firms.get_firm(setup.firm.id) is not None
    assert "firm_deleted" in send(f"/{setup.firm.id}/delete", confirm="Bright Books")
    with Session(database.engine) as session:
        assert session.exec(select(FirmReceipt)).all() == [] and session.exec(select(FirmClient)).all() == []
    assert database.get_client(1) is not None


def test_admin_shows_how_each_accountant_is_doing(setup):
    admin = {"cookie": f"admin={database.start_admin_session(database.create_admin_link())}"}

    def show(path=""):
        return client.get(f"/admin/accountants{path}", headers=admin, follow_redirects=False)

    one = f"/{setup.firm.id}"
    # Not started yet: the message to send, ready to open in WhatsApp.
    firms.change_firm(setup.firm.id, terms_agreed_at=None)
    text = show(one).text
    assert "Not started yet" in text and "Hi Asha, your Ask Jack login is ready" in text
    assert "https://wa.me/447700900601?text=Hi%20Asha" in text
    firms.change_firm(setup.firm.id, terms_agreed_at=NOW, paid_seats=5)
    text = show(one).text
    assert "help them add a client" in text and "login is ready" not in text
    join(setup.firm)
    say(DAN, "Shell 60 fuel")
    counts = firms.numbers(firms.get_firm(setup.firm.id))
    assert counts == {"trades": 0, "used": 1, "seats": 5, "receipts": 1, "joined": 1}
    text = show(one).text
    assert "Up and running" in text and "Next:" not in text and "£15" in text
    # The admin pages count a firm's clients, but never name them.
    name = firms.clients_of(setup.firm.id)[0].name
    assert name not in text and name not in show().text
    # What isn't switched on yet is listed until it is.
    assert "Not switched on yet" in show().text
    setup.setattr(settings, "WHATSAPP_RECEIPTS_TEMPLATE", "HXtest")
    assert "Not switched on yet" not in show().text
    firms.change_firm(setup.firm.id, active=False)
    assert "Turn Bright Books back on" in show(one).text
    assert show("/999").headers["location"] == "/admin/accountants"
    for firm in firms.all_firms():
        firms.delete_firm(firm.id)
    assert "No accountants yet" in show().text


def test_admin_accountants_needs_admin(setup):
    assert client.get("/admin/accountants").status_code == 401
    assert client.get(f"/admin/accountants/{setup.firm.id}").status_code == 401
    assert client.post(f"/admin/accountants/{setup.firm.id}", data={"name": "X", "mobile": "07700 900609"}).status_code == 401
    assert client.post(f"/admin/accountants/{setup.firm.id}/active").status_code == 401
    assert client.post("/admin/accountants", data={"name": "X", "mobile": "07700 900609"}).status_code == 401
    assert client.post(f"/admin/accountants/{setup.firm.id}/delete", data={"confirm": "Bright Books"}).status_code == 401
    assert len(firms.all_firms()) == 2


def test_the_reminder_template_starts_and_ends_with_words():
    body = create_button_templates.RECEIPTS["body"]
    assert not body.startswith("{{") and not body.rstrip(".?!").endswith("}}")
    # Each button sends something Jack understands.
    words = {firm_chat.words_of(button["id"]) for button in create_button_templates.RECEIPTS["actions"]}
    assert words <= firm_chat.DONE | firm_chat.STOP


def test_the_home_page_says_how_many_to_look_at_and_finds_people_once_there_are_many(setup):
    join(setup.firm)
    text = get("/firm", setup.firm).text
    # They've joined but not sent anything, so they need a look.
    assert "1 of 1 to look at" in text and 'id="find"' not in text
    firms.change_firm(setup.other.id, free_seats=9)
    other = next(firm for firm in firms.all_firms() if firm.id == setup.other.id)
    for number in range(9):
        firms.add_firm_client(other, f"Client {number}")
    assert 'id="find"' in get("/firm", setup.other).text


# Deleting Twilio's copy of a photo


TWILIO_PHOTO = f"https://api.twilio.com/2010-04-01/Accounts/AC{'1' * 32}/Messages/MM{'a' * 32}/Media/ME{'b' * 32}"


def test_twilios_copy_of_a_photo_goes_once_its_dealt_with(setup):
    dan = join(setup.firm)
    gone = []
    setup.setattr(firm_chat, "delete_media", lambda link: gone.append((link, len(firms.receipts_of(dan.id)))) or True)
    send_photo(setup, DAN, SCREWFIX)
    # Only after ours was saved, so a photo is never lost.
    assert gone == [("https://example.test/photo", 1)]
    # One Jack won't save goes too: not a photo, or sent before saying YES.
    say(DAN, media=[("https://example.test/file", "application/pdf")])
    other = firms.add_firm_client(setup.firm, "Sam")
    say(SAM, f"JOIN {other.code}")
    say(SAM, media=[("https://example.test/early", "image/jpeg")])
    assert [link for link, _ in gone[1:]] == ["https://example.test/file", "https://example.test/early"]
    # A stranger's isn't touched here.
    say("+447700900799", media=[("https://example.test/stranger", "image/jpeg")])
    assert len(gone) == 3


def test_a_photo_that_cant_be_saved_stays_at_twilio(setup):
    join(setup.firm)
    gone = []
    setup.setattr(firm_chat, "delete_media", lambda link: gone.append(link) or True)
    setup.setattr(firms, "add_receipt", lambda *args, **values: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        send_photo(setup, DAN, SCREWFIX)
    assert gone == []


def test_james_hears_if_twilio_keeps_a_photo(setup):
    join(setup.firm)
    problems = []
    setup.setattr(firm_chat, "note_problem", lambda client_id, text: problems.append(text))
    setup.setattr(firm_chat, "delete_media", lambda link: False)
    assert "Saved" in send_photo(setup, DAN, SCREWFIX)
    assert len(problems) == 1 and "12 months" in problems[0]


# An accountant who leaves


def admin_headers():
    return {"cookie": f"admin={database.start_admin_session(database.create_admin_link())}"}


def test_a_leaving_firm_can_download_for_30_days_then_james_is_reminded(setup):
    texts = []
    setup.setattr(stripe_webhooks, "tell_james", lambda text, client_id=None, problem=False: texts.append(text))
    setup.setattr(stripe_webhooks, "now_utc", lambda: database.now_utc())
    setup.setattr("admin.now_utc", lambda: database.now_utc())
    admin, path = admin_headers(), f"/admin/accountants/{setup.firm.id}"
    join(setup.firm)
    say(DAN, "Shell 60 fuel")
    # Not while Stripe is still charging them.
    firms.change_firm(setup.firm.id, stripe_subscription="sub_1", paid_seats=5)
    assert "still paying" in client.post(f"{path}/leaving", headers=admin, data={"leaving": "yes"}).text
    assert firms.get_firm(setup.firm.id).leaving_at is None
    firms.change_firm(setup.firm.id, stripe_subscription="", paid_seats=0)
    client.post(f"{path}/leaving", headers=admin, data={"leaving": "yes"})
    # Nothing more comes in, but what's there can still be downloaded.
    assert "hasn't got this switched on" in say(DAN, "Shell 70 fuel")
    home = get("/firm", setup.firm).text
    assert "by 29 January 2027" in home and "Stopped" in home and "Over your limit" not in home and "Packages" not in home
    assert get("/firm/everyone.zip", setup.firm).status_code == 200
    assert "until 29 January 2027" in client.get(path, headers=admin).text

    def reminded(days):
        set_now(setup, NOW + timedelta(days=days))
        texts.clear()
        stripe_webhooks.remind_to_delete_firms()
        return len(texts)

    assert [day for day in range(46) if reminded(day)] == [30, 37, 44]
    admin = admin_headers()
    assert "Next: delete them" in client.get(path, headers=admin).text
    assert "Delete Bright Books." in client.get("/admin/accountants", headers=admin).text
    # Changing their mind puts it all back, once they're paying.
    firms.change_firm(setup.firm.id, paid_seats=3)
    client.post(f"{path}/leaving", headers=admin)
    assert firms.seats(firms.get_firm(setup.firm.id)) == 3 and reminded(51) == 0


def test_paying_again_means_theyre_not_leaving(paying):
    firms.change_firm(paying.firm.id, leaving_at=NOW)
    stripe_webhooks.checkout_completed(checkout(paying.firm.id), {})
    assert firms.get_firm(paying.firm.id).leaving_at is None


# Asking to try it, from the form on askjack.uk


ENQUIRY = {"firm": "New Books", "name": "jo", "mobile": "07700 900650"}


@pytest.fixture
def asking(setup):
    texts = []
    request_page.recent_senders.clear()
    setup.setattr(settings, "ALERT_MOBILE", "+447700900199")
    setup.setattr(settings, "WHATSAPP_NUMBER", OUR_NUMBER)
    setup.setattr("firm_enquiry.try_send", lambda to, body, number: texts.append((to, body)) or True)
    setup.james = texts
    return setup


def ask(sender="192.0.2.1", **changes):
    return client.post("/accountant-enquiry", json={**ENQUIRY, **changes}, headers={"cf-connecting-ip": sender})


def test_asking_to_try_it_only_tells_james(asking):
    assert ask().json() == {"ok": True}
    [asked] = firms.enquiries()
    assert (asked.firm_name, asked.contact_name, asked.mobile) == ("New Books", "Jo", "+447700900650")
    # James is told. They aren't texted, and they can't log in until he adds them.
    assert len(asking.james) == 1 and "New Books" in asking.james[0][1] and "0650" not in asking.james[0][1]
    # The link opens the page with the Add button.
    assert asking.james[0][1].endswith(f"{settings.PUBLIC_URL}/admin/accountants")
    client.post("/firm/login", data={"mobile": "07700 900650"})
    assert asking.texts == []
    # Sending it twice, or already having a login, gets the same answer but nothing new.
    assert ask().json() == ask(mobile="07700 900601").json() == {"ok": True}
    assert len(firms.enquiries()) == 1 and len(asking.james) == 1


@pytest.mark.parametrize("changes", [{"firm": " "}, {"name": ""}, {"mobile": "0151 496 0123"}, {"mobile": "hello"}, {"mobile": None}, {"firm": ["x"], "name": 5, "mobile": {}}])
def test_a_form_with_something_missing_isnt_saved(asking, changes):
    response = ask(**changes)
    assert response.status_code == 400 and response.json()["error"].startswith("Please")
    assert firms.enquiries() == [] and asking.james == []


def test_the_form_cant_be_flooded(asking):
    assert ask(company_fax="spam").json() == {"ok": True} and firms.enquiries() == []
    assert client.post("/accountant-enquiry", content="x" * 6000).status_code == 413
    assert client.post("/accountant-enquiry", content="[1]").status_code == 400
    codes = [ask(mobile=f"07700 9006{number}").status_code for number in range(50, 56)]
    assert codes == [200] * 5 + [429]
    asking.setattr("firm_enquiry.MAX_WAITING", 6)
    assert ask(sender="192.0.2.2", mobile="07700 900660").status_code == 200
    assert ask(sender="192.0.2.3", mobile="07700 900661").status_code == 503
    assert len(firms.enquiries()) == len(asking.james) == 6


def test_admin_adds_or_removes_someone_who_asked(asking):
    ask(firm="<b>Books</b>")
    ask(firm="Unknown Ltd", mobile="07700 900651")
    first, second = firms.enquiries()
    assert client.post(f"/admin/accountants/enquiries/{first.id}", data={"add": "yes"}).status_code == 401
    admin = admin_headers()

    def tap(asked, add):
        return client.post(f"/admin/accountants/enquiries/{asked.id}", headers=admin, data={"add": add}, follow_redirects=False).headers["location"]

    listed = client.get("/admin/accountants", headers=admin).text
    assert "&lt;b&gt;Books" in listed and "<b>Books" not in listed and "Unknown Ltd" in listed
    added = tap(first, "yes")
    new = firms.firm_by_mobile("+447700900650")
    assert added == f"/admin/accountants/{new.id}?did=firm_added" and new.free_seats == 3
    assert "enquiry_gone" in tap(second, "no")
    assert firms.enquiries() == [] and firms.firm_by_mobile("+447700900651") is None
    assert tap(second, "yes") == "/admin/accountants"


def test_an_old_enquiry_is_forgotten(asking):
    ask()
    database.delete_expired(NOW + timedelta(days=89))
    assert len(firms.enquiries()) == 1
    database.delete_expired(NOW + timedelta(days=91))
    assert firms.enquiries() == []


def test_the_terms_match_what_happens(setup):
    text = client.get("/firm/terms").text
    assert "49 Jamaica Street" in text and "no VAT to add" in text and "Twilio's copy of each photo" in text
    assert firms.LEAVING_DAYS == 30 and "you have 30 days to download" in text


# The free trial


def test_the_free_trial_ends_60_days_after_they_start(setup):
    texts = []
    setup.setattr(stripe_webhooks, "tell_james", lambda text, client_id=None, problem=False: texts.append(text))
    setup.setattr(stripe_webhooks, "now_utc", lambda: database.now_utc())
    firms.delete_firm(setup.other.id)
    # It doesn't start until they've logged in and agreed, however long that takes.
    firms.change_firm(setup.firm.id, terms_agreed_at=None)
    set_now(setup, NOW - timedelta(days=1))
    assert firms.seats(firms.get_firm(setup.firm.id)) == 3 and firms.free_until(firms.get_firm(setup.firm.id)) is None
    firms.change_firm(setup.firm.id, terms_agreed_at=NOW)
    set_now(setup, NOW)
    dan = join(setup.firm)
    assert "Your free trial runs until" in get("/firm", setup.firm).text and "28 February 2027" in get("/firm", setup.firm).text

    told = []
    for day in range(60):
        set_now(setup, NOW + timedelta(days=day))
        texts.clear()
        stripe_webhooks.check_on_firms()
        told += [(day, text) for text in texts]
    # James hears once, three days before.
    assert [day for day, _ in told] == [57] and "ends on 28 February" in told[0][1]
    assert "Saved" in say(DAN, "Shell 60 fuel")

    set_now(setup, NOW + timedelta(days=60))
    assert "hasn't got this switched on" in say(DAN, "Shell 70 fuel")
    home = get("/firm", setup.firm).text
    assert "Your free trial has finished" in home and "Stopped" in home and "Over your limit" not in home and "buy.stripe.com" in home
    # What was sent is still theirs to download.
    assert len(firms.receipts_of(dan.id)) == 1 and get("/firm/everyone.zip", setup.firm).status_code == 200
    admin = admin_headers()
    assert "Free trial over" in client.get("/admin/accountants", headers=admin).text
    assert "ask if they&#39;d like to carry on" in client.get(f"/admin/accountants/{setup.firm.id}", headers=admin).text.replace("they'd", "they&#39;d")
    # Paying switches everyone back on.
    firms.change_firm(setup.firm.id, stripe_subscription="sub_firm12345", paid_seats=5)
    assert "Saved" in say(DAN, "Shell 70 fuel") and "free trial" not in get("/firm", setup.firm).text


def test_a_package_replaces_the_free_clients(setup):
    firms.change_firm(setup.firm.id, stripe_subscription="sub_firm12345", paid_seats=5)
    assert firms.seats(firms.get_firm(setup.firm.id)) == 5
    # When the app couldn't read what they paid for, the room James gives them doesn't run out.
    firms.change_firm(setup.firm.id, paid_seats=0, free_seats=25)
    set_now(setup, NOW + timedelta(days=200))
    assert firms.seats(firms.get_firm(setup.firm.id)) == 25
    assert "free for 60 days with up to 3 clients" in client.get("/firm/terms").text
