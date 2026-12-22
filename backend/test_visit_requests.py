"""Tests for the public "Request a visit" page, and what Jack and My page do with a request."""

import time
from datetime import UTC, datetime
from io import BytesIO

import pytest
from PIL import Image

import alerts
import create_button_templates
import database
import main
import request_page
import settings
import visit_requests
import whatsapp
from database import get_client, get_job_by_number, request_for_job
from test_main import OWNER, client as web, signed_call, use_fakes
from test_web import add_other_client, as_cookie, log_in

SARAH = "+447700900111"


@pytest.fixture
def page(monkeypatch, tmp_path):
    """A client with their page on. Returns its path, and page.texts collects every text sent."""
    class Page(str):
        texts = []

    use_fakes(monkeypatch, tmp_path)
    request_page.recent_senders.clear()
    texts = []
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append((to, body)) or "SM1")
    say("REQUESTS ON")
    path = Page("/r/" + get_client(1).request_code)
    path.texts = texts
    return path


def say(words, sender=OWNER):
    return whatsapp.whatsapp_reply(f"whatsapp:{sender}", words)[0]


def photo(size=(60, 40)):
    out = BytesIO()
    Image.new("RGB", size, "navy").save(out, "JPEG")
    return out.getvalue()


def filled_in(path, seconds_ago=60, **changes):
    """A filled-in form, opened a minute ago."""
    return {
        "opened": request_page.stamp(path.removeprefix("/r/"), int(time.time()) - seconds_ago),
        "name": "Sarah Jones", "phone": "07700 900111", "address": "12 Test Road, Liverpool", "postcode": "l1 0ah",
        "details": "The kitchen tap won't stop dripping. It's a mixer tap, about ten years old.",
        "days": ["Tue", "Thu"], "time": "morning", **changes,
    }


def send(path, photos=(), headers=None, **changes):
    files = [("photos", (f"{n}.jpg", data, "image/jpeg")) for n, data in enumerate(photos)] or [("photos", ("", b""))]
    return web.post(path, data=filled_in(path, **changes), files=files, headers=headers, follow_redirects=False)


# The page itself


def test_the_page_is_off_until_they_turn_it_on(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    assert "is off" in say("REQUESTS")
    # Even once it has an address.
    visit_requests.turn_on(1)
    path = "/r/" + get_client(1).request_code
    for response in (web.get(path), web.get(path + "/sent"), web.post(path, data=filled_in(path))):
        assert response.status_code == 404
    assert "available" in web.get(path).text
    assert web.get(path + "/logo.png").status_code == 404
    assert database.new_requests(1) == []


def test_turning_it_on_gives_the_link_and_off_then_on_keeps_it(page):
    link = visit_requests.page_link(get_client(1))
    assert link.startswith("https://example.test/r/test-plumbing-")
    assert "is off" in say("REQUESTS OFF")
    assert web.get(page).status_code == 404
    assert link in say("REQUESTS ON")
    assert web.get(page).status_code == 200


@pytest.mark.parametrize("change", [{"plan": "starter"}, {"active": False}])
def test_no_page_on_starter_or_when_paused(page, change):
    with database.Session(database.engine) as session:
        row = session.get(database.Client, 1)
        for name, value in change.items():
            setattr(row, name, value)
        session.add(row)
        session.commit()
    assert web.get(page).status_code == 404
    assert send(page).status_code == 404


def test_a_wrong_address_shows_the_same_as_a_page_thats_off(page):
    response = web.get("/r/nobody-here-abcd")
    assert response.status_code == 404 and "available" in response.text


def test_the_page_never_shows_the_owners_own_mobile_or_other_customers(page):
    database.save_job(1, "Mrs Secret", "Boiler", "+447700900555", "9 Hidden Road")
    text = web.get(page).text
    assert "Test Plumbing" in text and "Request a visit" in text
    for private in (OWNER, "07700 900789", "Secret", "Hidden Road"):
        assert private not in text


def test_make_code_is_tidy_and_never_the_same_twice():
    code = visit_requests.make_code("Dave's Plumbing & Heating Services Ltd")
    assert code.startswith("daves-plumbing-heating") and len(code) <= 29 and "--" not in code
    assert code != visit_requests.make_code("Dave's Plumbing & Heating Services Ltd")
    assert visit_requests.make_code("水道屋").startswith("visit-")


# Sending a request


def test_a_request_becomes_a_job_and_the_owner_is_told(page):
    response = send(page, photos=[photo(), photo()])

    assert response.status_code == 303 and response.headers["location"] == page + "/sent"
    assert "Nothing's booked until they confirm" in web.get(page + "/sent").text
    job = get_job_by_number(1, 1)
    assert (job.customer_name, job.customer_phone, job.address) == ("Sarah Jones", SARAH, "12 Test Road\nLiverpool\nL1 0AH")
    assert job.work == "The kitchen tap won't stop dripping" and job.status == "logged"
    asked = request_for_job(1, job.id)
    assert asked.details.endswith("about ten years old.") and asked.suits == "Tue or Thu, mornings"
    assert len(database.photos_for(1)) == 2
    # Only the owner is texted: the number on the form might not be the sender's.
    [(to, body)] = page.texts
    assert to == OWNER
    assert "Sarah Jones, L1 0AH: The kitchen tap won't stop dripping (2 photos on My page). When: Tue or Thu, mornings." in body
    assert "07700 900111" in body and "BOOK J1" in body


def test_the_whatsapp_template_is_used_once_its_set_up(page, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "WHATSAPP_REQUEST_TEMPLATE", "HX1")
    monkeypatch.setattr(visit_requests, "send_template", lambda to, template, values: sent.append((to, template, values)) or "SM9")
    database.set_whatsapp_alerts(1, True)
    send(page, days=[], time="", urgent="yes")
    assert sent == [(OWNER, "HX1", {"1": "Sarah Jones, L1 0AH", "2": "The kitchen tap won't stop dripping", "3": "as soon as possible", "4": "J1"})]
    assert page.texts == []
    # Every blank in the template has an example, which Meta needs.
    assert create_button_templates.request_template()["variables"].keys() == sent[0][2].keys()


def test_if_whatsapp_fails_the_owner_still_gets_a_text(page, monkeypatch):
    def broken(*args):
        raise RuntimeError
    monkeypatch.setattr(settings, "WHATSAPP_REQUEST_TEMPLATE", "HX1")
    monkeypatch.setattr(visit_requests, "send_template", broken)
    database.set_whatsapp_alerts(1, True)
    send(page)
    assert [to for to, body in page.texts] == [OWNER]


@pytest.mark.parametrize("field, value, message", [
    ("name", "", "Please give your name"),
    ("name", "Win £500 at bit.ly/abc", "use just your name"),
    ("name", "Free prizes.com", "use just your name"),
    ("name", "A" * 61, "use just your name"),
    ("phone", "12345", "UK phone number"),
    ("phone", "+33 6 12 34 56 78", "UK phone number"),
    ("address", " ", "address where the work is"),
    ("postcode", "Liverpool", "full postcode"),
    ("details", "tap", "what needs doing"),
    ("details", "x" * 1001, "under 1,000"),
])
def test_mistakes_are_explained_and_nothing_typed_is_lost(page, field, value, message):
    response = send(page, **{field: value})
    assert response.status_code == 400
    assert message in response.text and "Please check the box marked in red" in response.text
    if field != "postcode":
        assert 'value="l1 0ah"' in response.text
    assert 'value="Tue" checked' in response.text and 'value="morning" selected' in response.text
    assert database.new_requests(1) == [] and page.texts == []


def test_photos_lost_to_a_mistake_are_mentioned(page):
    assert "Your photos weren't kept" in send(page, photos=[photo()], name="").text
    assert "Your photos weren't kept" not in send(page, name="").text


@pytest.mark.parametrize("name", ["Siobhán O'Brien", "Mr. & Mrs. Lee", "Anne-Marie St. John", "José", "李小龍"])
def test_real_names_are_fine(page, name):
    assert send(page, name=name).status_code == 303
    assert get_job_by_number(1, 1).customer_name == name


def test_what_they_type_cant_run_code_in_the_page(page):
    nasty = '<script>alert("hi")</script>'
    assert nasty not in send(page, details=nasty, postcode="").text
    send(page, details=nasty, address=nasty)
    assert nasty not in web.get("/jobs/1", headers=as_cookie(log_in())).text


@pytest.mark.parametrize("change", [
    {"company_fax": "555"}, {"seconds_ago": 0}, {"opened": ""}, {"opened": "123.made-up"}, {"opened": "².x"},
])
def test_spam_programs_are_told_it_worked_but_nothing_is_saved(page, change):
    assert send(page, **change).status_code == 303
    assert database.new_requests(1) == [] and page.texts == []


def test_a_double_tap_is_one_job(page):
    for _ in range(2):
        assert send(page).status_code == 303
    assert len(database.new_requests(1)) == 1 and len(page.texts) == 1


def test_one_sender_is_slowed_down_but_others_arent(page):
    for number in range(5):
        assert send(page, details=f"Job number {number}", headers={"cf-connecting-ip": "192.0.2.1"}).status_code == 303
    stopped = send(page, details="One more job", headers={"cf-connecting-ip": "192.0.2.1"})
    assert stopped.status_code == 429 and "Please ring instead" in stopped.text and "One more job" in stopped.text
    assert send(page, details="Someone else's job", headers={"cf-connecting-ip": "192.0.2.2"}).status_code == 303


def test_the_daily_limit_holds_whoever_sends_them(page, monkeypatch):
    monkeypatch.setattr(request_page, "MAX_PER_DAY", 2)
    for number in range(3):
        last = send(page, details=f"Job number {number}", headers={"x-forwarded-for": f"192.0.2.{number}"})
    assert last.status_code == 429 and len(database.new_requests(1)) == 2
    # And they don't use up the owner's own limit for the day.
    assert database.count_jobs_today(1) == 0


def test_huge_uploads_are_refused_before_theyre_read(page):
    response = web.post(page, content=b"x", headers={"content-type": "multipart/form-data; boundary=a", "content-length": str(10**9)})
    assert response.status_code == 413


def test_only_four_photos_are_kept_and_files_that_arent_photos_are_dropped(page):
    send(page, photos=[b"not a photo"] + [photo()] * 5)
    assert len(database.photos_for(1)) == 3


def test_a_stranger_using_a_customers_name_doesnt_change_their_details(page):
    database.save_job(1, "Sarah Jones", "Boiler", "+447700900999", "1 Old Road\nBootle\nL20 1AA")
    send(page)
    assert get_job_by_number(1, 2).customer_name != "Sarah Jones"
    known = next(c for c in database.customers_for(1) if c["name"] == "Sarah Jones")
    assert known["phone"] == "+447700900999"


def test_a_customer_they_know_with_the_same_number_is_the_same_customer(page):
    database.save_job(1, "Sarah Jones", "Boiler", SARAH, "12 Test Road")
    send(page, name="sarah jones")
    assert get_job_by_number(1, 2).customer_name == "Sarah Jones"


def test_requests_only_go_to_the_business_they_were_sent_to(page):
    add_other_client()
    send(page)
    assert database.new_requests(2) == []
    assert "J1" not in say("REQUESTS", "+447700900790")


# Short descriptions


@pytest.mark.parametrize("details, short", [
    ("tap leaking", "Tap leaking"),
    ("Hi. My boiler has broken down and there's no hot water. Please help!", "Hi. My boiler has broken down and there's no hot water. Please help!"),
    ("Need a new radiator in the hall.\nIt's a small one.", "Need a new radiator in the hall"),
    ("Pipe is 1.5 inches and leaking", "Pipe is 1.5 inches and leaking"),
])
def test_short_work(details, short):
    assert visit_requests.short_work(details) == short


def test_long_descriptions_are_cut_between_words():
    short = visit_requests.short_work("the bathroom needs " + "completely redoing " * 20)
    assert len(short) <= 80 and short.endswith("...") and " completel..." not in short


@pytest.mark.parametrize("days, time_of_day, text", [
    ([], "", ""), (["Mon"], "", "Mon"), (["Fri", "Mon", "Wed"], "evening", "Mon, Wed or Fri, evenings"),
    (list(visit_requests.DAYS), "", ""), (list(visit_requests.DAYS), "morning", "mornings"), (["Someday"], "never", ""),
])
def test_suits_text(days, time_of_day, text):
    assert visit_requests.suits_text(days, time_of_day) == text


# What Jack does with one


def book(monkeypatch, start=datetime(2027, 1, 12, 9, tzinfo=UTC)):
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (start, None))


def test_requests_lists_whats_waiting(page):
    send(page)
    reply = say("REQUESTS")
    assert "J1 Sarah Jones, L1 0AH: The kitchen tap won't stop dripping. When: Tue or Thu, mornings." in reply and "BOOK J1" in reply
    assert "1 new job request waiting" in say("MENU")
    assert "07700 900111" in say("CALL J1") or SARAH in say("CALL J1")
    say("CANCEL J1")
    assert "No new job requests" in say("REQUESTS")


def test_booking_one_says_when_suits_then_asks_before_texting(page, monkeypatch):
    send(page)
    page.texts.clear()
    book(monkeypatch)

    assert "They said: Tue or Thu, mornings." in say("BOOK J1")
    reply = say("Tuesday 9am")
    assert "Shall I text Sarah Jones to confirm? Reply YES." in reply and page.texts == []
    assert "I've texted Sarah Jones" in say("YES")

    [(to, body)] = page.texts
    assert to == SARAH
    assert body == ("Hi Sarah Jones, Test Plumbing is booked to see you Tue 12 Jan, 9am. "
                    "Reply if you need to change it. Reply STOP to opt out.")


def test_anything_but_yes_doesnt_text_them(page, monkeypatch):
    send(page)
    page.texts.clear()
    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    assert "won't text" in say("NO")
    assert page.texts == []


def test_moving_it_says_moved(page, monkeypatch):
    send(page)
    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    say("YES")
    page.texts.clear()
    book(monkeypatch, datetime(2027, 1, 14, 14, tzinfo=UTC))
    assert "Shall I text" in say("MOVE J1 Thursday 2pm")
    say("YES")
    assert "has moved your visit to Thu 14 Jan, 2pm" in page.texts[0][1]


def test_cancelling_offers_to_let_them_know(page, monkeypatch):
    send(page)
    page.texts.clear()
    reply = say("CANCEL J1")
    assert "Shall I text Sarah Jones to say you can't do this one?" in reply
    # It was never booked, so there's no visit to cancel and nothing to take out of the diary.
    assert "turned that one down: Sarah Jones" in reply and "diary" not in reply
    say("YES")
    assert "can't take on the job you asked about" in page.texts[0][1]


def test_undoing_a_no_says_the_request_is_still_waiting(page):
    send(page)
    say("CANCEL J1")
    assert say("UNDO") == "Undone: Sarah Jones's request is still waiting. Send BOOK J1 to book it in."
    assert "J1 Sarah Jones, L1 0AH: The kitchen tap" in say("REQUESTS")


def test_a_booked_visit_is_cancelled_from_the_diary(page, monkeypatch):
    send(page)
    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    reply = say("CANCEL J1")
    assert reply.startswith("Cancelled: Sarah Jones") and "It's off your diary." in reply


def test_a_page_thats_off_can_be_turned_on_with_yes(page):
    say("REQUESTS OFF")
    assert "Reply YES" in say("REQUESTS")
    assert "is on:" in say("YES")
    say("REQUESTS OFF")
    say("REQUESTS")
    assert say("no") == "OK, I won't."
    assert not get_client(1).requests_on


@pytest.mark.parametrize("typed, tidied", [
    ("James smith", "James Smith"), ("sarah o'brien-jones", "Sarah O'Brien-Jones"), ("vincent van dyke", "Vincent van Dyke"),
    ("DJ McDonald", "DJ McDonald"), ("mrs jones", "Mrs Jones"), ("siân élan", "Siân Élan"), ("Dan & sue lee", "Dan & Sue Lee"),
])
def test_names_typed_in_a_hurry_get_their_capitals(typed, tidied):
    assert request_page.tidy_name(typed) == tidied


def test_people_who_said_stop_and_landlines_are_never_texted(page, monkeypatch):
    book(monkeypatch)
    send(page)
    database.opt_out(1, SARAH)
    assert "Shall I text" not in say("BOOK J1 Tuesday 9am")
    send(page, name="Mr Lee", phone="0151 496 0123", details="A different job")
    assert "Shall I text" not in say("BOOK J2 Tuesday 9am")
    assert not visit_requests.text_booked(get_client(1), [get_job_by_number(1, 1)])


def test_a_job_jack_saved_himself_is_never_offered(page, monkeypatch):
    # That customer hasn't been told to expect texts, so nothing changes for them.
    database.save_job(1, "Mrs Hale", "Boiler", "+447700900222")
    book(monkeypatch)
    assert "Shall I text" not in say("BOOK J1 Tuesday 9am")


def test_undoing_the_booking_before_yes_stops_the_text(page, monkeypatch):
    send(page)
    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    say("UNDO")
    page.texts.clear()
    say("YES")
    assert page.texts == []


# My page


def test_my_page_shows_requests_and_texts_them_when_asked(page, monkeypatch):
    send(page, urgent="yes")
    page.texts.clear()
    mine = as_cookie(log_in())
    today = web.get("/me", headers=mine).text
    assert "New requests" in today and "Urgent" in today and "/jobs/1" in today
    job_page = web.get("/jobs/1", headers=mine).text
    assert "about ten years old." in job_page and "Text them the time" not in job_page

    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    assert "Text them the time" in web.get("/jobs/1", headers=mine).text
    web.post("/jobs/1/tell", headers=mine)
    assert len(page.texts) == 1 and "booked to see you" in page.texts[0][1]
    after = web.get("/jobs/1", headers=mine).text
    assert "has been texted about this" in after and "Text them the time" not in after
    assert "New requests" not in web.get("/me", headers=mine).text


def test_booking_and_turning_down_from_my_page(page):
    send(page)
    page.texts.clear()
    mine = as_cookie(log_in())
    before = web.get("/jobs/1", headers=mine).text
    assert "Book it in" in before and "Job done</button>" not in before

    assert "problem=date" in web.post("/jobs/1/book", data={"day": "soon"}, headers=mine, follow_redirects=False).headers["location"]
    web.post("/jobs/1/book", data={"day": "2027-01-12", "at": "09:00"}, headers=mine)
    job = get_job_by_number(1, 1)
    assert job.status == "booked" and job.customer_phone == SARAH
    after = web.get("/jobs/1", headers=mine).text
    assert "Tue 12 Jan, 9am" in after and "Text them the time" in after and "Job done</button>" in after
    assert page.texts == []  # Not until they tap the button.

    web.post("/jobs/1/cancel", headers=mine)
    assert "Text them that it&#39;s off" in web.get("/jobs/1", headers=mine).text or "Text them that it's off" in web.get("/jobs/1", headers=mine).text
    web.post("/jobs/1/tell", headers=mine)
    assert "had to cancel your visit on Tue 12 Jan, 9am" in page.texts[0][1]


def test_telling_needs_a_login_and_your_own_job(page, monkeypatch):
    add_other_client()
    send(page)
    book(monkeypatch)
    say("BOOK J1 Tuesday 9am")
    page.texts.clear()
    web.post("/jobs/1/tell")
    web.post("/jobs/1/tell", headers=as_cookie(log_in("+447700900790")))
    assert page.texts == []


def test_settings_has_the_switch_the_link_and_the_button_code(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    mine = as_cookie(log_in())
    before = web.get("/settings", headers=mine).text
    assert "Job request page" in before and "Your request page" not in before and "missed-call texts" not in before
    database.set_switch(1, "requests", True)
    visit_requests.turn_on(1)
    after = web.get("/settings", headers=mine).text
    assert visit_requests.page_link(get_client(1)) in after and "Request a visit&lt;/a&gt;" in after
    assert "Request page in missed-call texts" in after


# Missed calls, exports and deleting


def test_the_missed_call_text_has_the_link_only_when_its_wanted(page):
    link = visit_requests.page_link(get_client(1))
    signed_call(SARAH)
    assert any(to == SARAH and body.endswith(f"missed your call. Tell us about the job: {link}") for to, body in page.texts)
    page.texts.clear()
    database.set_switch(1, "request_link", False)
    signed_call("+447700900112")
    assert page.texts and all(link not in body for to, body in page.texts)


def test_reply_stop_stays_at_the_end(page):
    row = get_client(1)
    row.text_back_message = "Sorry we missed you. Reply STOP to opt out."
    assert visit_requests.text_back_for(row).endswith("Reply STOP to opt out.")


def test_what_they_wrote_is_in_the_export_and_goes_with_the_job(page):
    send(page)
    job = get_job_by_number(1, 1)
    assert database.everything_for(1)["requests"] == {job.id: request_for_job(1, job.id).details}
    database.delete_job(1, job.id)
    assert database.everything_for(1)["requests"] == {}
