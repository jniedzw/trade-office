"""Yearly checks, like gas safety checks: marking jobs, consent, and each client only seeing their own."""

from datetime import date

import database
from test_main import use_fakes


def second_client():
    """Add another tradesperson, with made-up numbers, and return their ID."""
    return database.add_client("Other Heating", "+447700900222", "+447700900333", "Sorry we missed you.", plan="plus")


def test_a_job_can_be_marked_yearly(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")

    check_id = database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    check = database.yearly_for_job(1, job_id)
    assert check.id == check_id and (check.kind, check.what, check.due_on) == ("gas", "gas safety check", date(2027, 12, 14))
    assert check.customer_ok is False and database.yearly_consent(check) == ""


def test_marking_it_again_changes_it_rather_than_adding_another(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Boiler service")
    first = database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    second = database.set_yearly(1, job_id, "boiler", "boiler service", date(2027, 12, 15))

    assert first == second
    assert database.yearly_for_job(1, job_id).kind == "boiler"


def test_the_trades_word_records_consent_and_when_and_isnt_taken_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")

    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14), customer_ok=True)
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    check = database.yearly_for_job(1, job_id)
    assert check.customer_ok is True and check.consent_at is not None
    assert database.yearly_consent(check) == "trade"


def test_a_tick_on_the_quote_counts_as_consent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    quote_id = database.save_quote(1, "Mrs Jones", "Gas safety check", "GS", 6500, job_id=job_id)
    database.finish_quote(1, quote_id)
    database.accept_quote(quote_id, yearly_ok=True)

    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.yearly_consent(database.yearly_for_job(1, job_id)) == "quote"


def test_another_clients_job_cant_be_marked_or_seen(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    their_job = database.save_job(other, "Mr Smith", "Boiler service")

    assert database.set_yearly(1, their_job, "boiler", "boiler service", date(2027, 12, 14)) is None
    theirs = database.set_yearly(other, their_job, "boiler", "boiler service", date(2027, 12, 14))
    assert database.yearly_for_job(1, their_job) is None
    assert database.get_yearly(1, theirs) is None
    assert database.remove_yearly(1, their_job) is False
    assert database.yearly_due(1, date(2027, 1, 1), date(2028, 1, 1)) == []


def test_due_checks_are_found_by_date_until_sent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    soon = database.set_yearly(1, database.save_job(1, "Mrs Jones", "Gas"), "gas", "gas safety check", date(2027, 1, 10))
    later = database.set_yearly(1, database.save_job(1, "Mr Ali", "Boiler"), "boiler", "boiler service", date(2027, 6, 1))

    assert [c.id for c in database.yearly_due(1, date(2027, 1, 1), date(2027, 2, 1))] == [soon]
    assert [c.id for c in database.yearly_to_ask(date(2027, 1, 1), date(2027, 2, 1))] == [soon]

    database.mark_yearly(soon, "asked_at")
    assert database.yearly_to_ask(date(2027, 1, 1), date(2027, 2, 1)) == []
    database.mark_yearly(soon, "sent_at")
    assert database.yearly_due(1, date(2027, 1, 1), date(2027, 2, 1)) == []
    assert [c.id for c in database.yearly_due(1, date(2027, 1, 1), date(2028, 1, 1))] == [later]


def test_deleting_the_job_deletes_its_yearly_check(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.delete_job(1, job_id) is True

    assert database.yearly_for_job(1, job_id) is None


def test_removing_a_yearly_check(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.remove_yearly(1, job_id) is True
    assert database.yearly_for_job(1, job_id) is None


# yearly.py: reading YEARLY, due dates, and the rules for texting a customer.

from datetime import datetime, timedelta, timezone  # noqa: E402

import alerts  # noqa: E402
import settings  # noqa: E402
import yearly  # noqa: E402
from test_main import OUR_NUMBER  # noqa: E402

CUSTOMER = "+447700900123"


def test_kind_is_spotted_from_the_jobs_words():
    assert yearly.kind_for("Gas safety check (CP12)") == "gas"
    assert yearly.kind_for("landlord gas cert") == "gas"
    assert yearly.kind_for("Annual boiler service") == "boiler"
    assert yearly.kind_for("EICR for rental flat") == "eicr"
    assert yearly.kind_for("New bathroom") is None


def test_due_a_year_after_the_job_was_done():
    job = database.Job(client_id=1, customer_name="Mrs Jones", work="Gas",
                       done_at=datetime(2026, 12, 14, 10, tzinfo=timezone.utc))
    assert yearly.due_date(job, date(2026, 12, 16)) == date(2027, 12, 14)
    leap = database.Job(client_id=1, customer_name="Mr Ali", work="Gas",
                        done_at=datetime(2028, 2, 29, 10, tzinfo=timezone.utc))
    assert yearly.due_date(leap, date(2028, 3, 1)) == date(2029, 2, 28)
    not_done = database.Job(client_id=1, customer_name="Mr Ali", work="Gas")
    assert yearly.due_date(not_done, date(2026, 12, 16)) == date(2027, 12, 16)


def test_yearly_details_are_read():
    assert yearly.read_yearly("J4 gas OK") == {"ref": "J4", "kind": "gas", "what": "", "ok": True, "off": False}
    assert yearly.read_yearly("Mrs Jones boiler") == {"ref": "Mrs Jones", "kind": "boiler", "what": "", "ok": False, "off": False}
    assert yearly.read_yearly("J4 other: smoke alarm test ok") == {
        "ref": "J4", "kind": "other", "what": "smoke alarm test", "ok": True, "off": False}
    assert yearly.read_yearly("J4 off")["off"] is True
    assert yearly.read_yearly("Mrs Jones")["kind"] is None
    assert yearly.read_yearly("gas") is None


def test_the_reminder_text_is_plain_with_a_way_out():
    text = yearly.reminder_text("Test Plumbing", "Mrs Jones (Bootle)", "gas safety check", date(2027, 12, 14))

    assert text == ("Hi Mrs Jones, it's Test Plumbing. Your gas safety check is due on 14 December 2027. "
                    "Reply to this text if you'd like to book it in.\nReply STOP to opt out.")


def yearly_job(customer_ok=True, phone=CUSTOMER, plan="plus"):
    """Save a done gas safety check for Mrs Jones, marked yearly, and return (client, check)."""
    database.set_plan(1, plan)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check", customer_phone=phone)
    database.mark_job_done(job_id)
    check_id = database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14), customer_ok=customer_ok)
    return database.get_client(1), database.get_yearly(1, check_id)


def catch_texts(monkeypatch):
    """Return a list that collects (to, words) for each text "sent"."""
    texts = []

    def fake_send_sms(to, body, from_number):
        assert from_number == OUR_NUMBER
        texts.append((to, body))

    monkeypatch.setattr(alerts, "send_sms", fake_send_sms)
    return texts


def test_a_reminder_goes_once_and_never_again(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    client, check = yearly_job()

    assert yearly.send_reminder(client, check) == ""
    assert yearly.send_reminder(client, database.get_yearly(1, check.id)) == "already reminded"

    [(to, body)] = texts
    assert to == CUSTOMER and "gas safety check is due on 14 December 2027" in body


def test_no_reminder_without_the_customers_consent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    client, check = yearly_job(customer_ok=False)

    assert "hasn't agreed" in yearly.send_reminder(client, check)
    assert texts == []


def test_no_reminder_after_stop(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    client, check = yearly_job()
    database.opt_out(1, CUSTOMER)

    assert yearly.send_reminder(client, check) == "replied STOP to texts"
    assert texts == []


def test_no_reminder_without_a_mobile_or_on_pro(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    client, check = yearly_job(phone=None)
    assert yearly.send_reminder(client, check) == "no mobile saved"

    database.set_plan(1, "pro")
    assert "Pro Plus" in yearly.send_reminder(database.get_client(1), check)
    assert texts == []


def test_a_failed_text_isnt_marked_sent_so_it_can_be_tried_again(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path, failing=(CUSTOMER,))
    client, check = yearly_job()

    assert "didn't send" in yearly.send_reminder(client, check)
    assert database.get_yearly(1, check.id).sent_at is None


def run_ask_at(monkeypatch, moment):
    """Run the hourly question as if it were this moment (UTC), and return the templates "sent"."""
    sent = []
    monkeypatch.setattr(settings, "WHATSAPP_YEARLY_TEMPLATE", "HX_YEARLY")
    monkeypatch.setattr(yearly.database, "now_utc", lambda: moment)
    monkeypatch.setattr(yearly, "send_template", lambda to, sid, gaps: sent.append((to, sid, gaps)) or "SM_YEARLY")
    yearly.ask_about_yearly()
    return sent


def test_jack_asks_the_trade_a_month_before_and_only_once(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_whatsapp_alerts(1, True)
    client, check = yearly_job()

    # Too early: more than a month before 14 December 2027.
    assert run_ask_at(monkeypatch, datetime(2027, 11, 1, 11, tzinfo=timezone.utc)) == []
    first = run_ask_at(monkeypatch, datetime(2027, 11, 20, 11, tzinfo=timezone.utc))
    again = run_ask_at(monkeypatch, datetime(2027, 11, 20, 12, tzinfo=timezone.utc))

    [(to, sid, gaps)] = first
    assert sid == "HX_YEARLY" and gaps == {"1": "Mrs Jones", "2": "gas safety check", "3": "on 14 December 2027", "4": str(check.id)}
    assert again == []


def test_jack_doesnt_ask_at_night_or_when_no_text_could_go(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_whatsapp_alerts(1, True)
    yearly_job(customer_ok=False)

    assert run_ask_at(monkeypatch, datetime(2027, 11, 20, 23, tzinfo=timezone.utc)) == []
    # In the day, but the customer never agreed, so there's nothing to ask.
    assert run_ask_at(monkeypatch, datetime(2027, 11, 20, 11, tzinfo=timezone.utc)) == []


def test_jack_only_asks_about_each_clients_own_customers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_whatsapp_alerts(1, True)
    yearly_job()
    other = second_client()
    database.set_whatsapp_alerts(other, True)
    their_job = database.save_job(other, "Mr Smith", "Boiler service", customer_phone="+447700900444")
    database.set_yearly(other, their_job, "boiler", "boiler service", date(2027, 12, 10), customer_ok=True)

    sent = run_ask_at(monkeypatch, datetime(2027, 11, 20, 11, tzinfo=timezone.utc))

    assert sorted((to, gaps["1"]) for to, _, gaps in sent) == sorted(
        [(database.get_client(1).owner_mobile, "Mrs Jones"), ("+447700900222", "Mr Smith")])


# On WhatsApp: YEARLY, DUE, the hint after DONE and the morning briefing.

import whatsapp  # noqa: E402
from quotes import uk_date  # noqa: E402
from test_main import OWNER  # noqa: E402


def say(text):
    """Send Jack a WhatsApp message from the test client and return his words."""
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", text).text


def done_gas_job(name="Mrs Jones", phone=CUSTOMER):
    """Save and finish a gas safety check for a customer, and return the job's ID."""
    job_id = database.save_job(1, name, "Gas safety check", customer_phone=phone)
    database.mark_job_done(job_id)
    return job_id


def test_yearly_and_due_are_pro_plus_only(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "pro")
    done_gas_job()

    assert say("YEARLY J1 gas") == yearly.PLUS_ONLY
    assert say("DUE") == yearly.PLUS_ONLY


def test_yearly_marks_a_done_job_with_the_trades_word_for_consent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    job_id = done_gas_job()

    reply = say("YEARLY J1 gas OK")

    check = database.yearly_for_job(1, job_id)
    assert check.kind == "gas" and check.customer_ok is True
    assert reply.startswith(f"Saved: Mrs Jones's gas safety check (J1) is yearly, next due {uk_date(check.due_on)}. ")
    assert "Mrs Jones has agreed to a reminder text." in reply


def test_yearly_by_name_without_ok_says_how_to_record_consent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    done_gas_job()

    reply = say("YEARLY Mrs Jones")

    assert "gas safety check (J1) is yearly" in reply
    assert "once they have, send YEARLY J1 OK" in reply


def test_yearly_off_stops_it(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    job_id = done_gas_job()
    say("YEARLY J1 gas")

    assert say("YEARLY J1 OFF") == "OK, no yearly reminder for Mrs Jones (J1)."
    assert database.yearly_for_job(1, job_id) is None


def test_yearly_without_a_job_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    assert say("YEARLY") == yearly.YEARLY_HELP
    assert say("YEARLY J9 gas") == "There's no job J9 for Test Plumbing."


def test_done_offers_yearly_for_a_gas_safety_check(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    database.save_job(1, "Mrs Jones", "Gas safety check", customer_phone=CUSTOMER)

    reply = say("DONE J1")

    assert "Gas safety checks come round every year: send YEARLY J1" in reply
    database.set_plan(1, "pro")
    database.save_job(1, "Mr Ali", "Gas safety check", customer_phone=CUSTOMER)
    assert "YEARLY" not in say("DONE J2")


def due_in(days, name="Mrs Jones", ok=True, phone=CUSTOMER):
    """Mark a done gas job yearly, due this many days from today (UK), and return the check's ID."""
    job_id = done_gas_job(name, phone)
    today = whatsapp.uk_now(database.now_utc()).date()
    return database.set_yearly(1, job_id, "gas", "gas safety check", today + timedelta(days=days), customer_ok=ok)


def test_due_lists_whats_coming_and_texts_the_ones_picked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    database.set_plan(1, "plus")
    due_in(20, "Mrs Jones")
    due_in(25, "Mr Ali", ok=False)
    due_in(30, "Ms Khan", phone="+447700900555")
    due_in(200, "Far Away")

    listing = say("DUE")

    assert listing.startswith("Yearly checks due soon:\n1. Mrs Jones, gas safety check, due ")
    assert "2. Mr Ali, gas safety check" in listing and "hasn't agreed to reminder texts" in listing
    assert "Far Away" not in listing
    assert listing.endswith("Reply with the numbers to text a reminder, like 1 3, or ALL.")

    reply = say("1 2")

    assert reply.startswith("Reminder texted to Mrs Jones.\nNot texted:\nMr Ali: hasn't agreed")
    assert [to for to, _ in texts] == [CUSTOMER]


def test_due_all_and_never_twice(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    database.set_plan(1, "plus")
    due_in(20, "Mrs Jones")
    due_in(30, "Ms Khan", phone="+447700900555")
    say("DUE")

    assert say("all") == "Reminder texted to Mrs Jones, Ms Khan."
    # Both sent, so they're off the list.
    assert say("DUE").startswith("Nothing yearly is due")
    assert len(texts) == 2


def test_the_button_sends_one_but_not_another_clients(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    database.set_plan(1, "plus")
    mine = due_in(20)
    other = second_client()
    theirs = database.set_yearly(other, database.save_job(other, "Mr Smith", "Boiler", customer_phone="+447700900444"),
                                 "boiler", "boiler service", date(2027, 1, 1), customer_ok=True)

    assert say(f"DUE SEND {theirs}") == "I couldn't find that yearly check. Send DUE to see what's due."
    assert say(f"DUE SEND {mine}") == "Reminder texted to Mrs Jones."
    assert say(f"DUE SEND {mine}") == "Not texted:\nMrs Jones: already reminded"
    assert [to for to, _ in texts] == [CUSTOMER]


def test_an_answer_that_isnt_numbers_texts_nobody(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    database.set_plan(1, "plus")
    due_in(20)
    say("DUE")

    assert say("not yet thanks") == "OK, I won't text anyone. Send DUE to see the list again."
    assert texts == []


def test_the_briefing_mentions_yearly_checks_due(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    due_in(20)

    assert "1 yearly check due soon, like gas safety checks. Send DUE to see." in say("hi")


def test_a_routed_yearly_is_checked_first(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    job_id = done_gas_job()
    monkeypatch.setattr(whatsapp, "route_message", lambda message: ("YEARLY", "Mrs Jones gas OK"))

    question = say("mrs jones gas check is every year, she's happy for a text")

    assert question == "Just to check, you'd like me to set up a yearly reminder: Mrs Jones gas OK? Reply YES and I'll do it."
    assert database.yearly_for_job(1, job_id) is None
    say("yes")
    assert database.yearly_for_job(1, job_id).customer_ok is True


# On the web: the tick on the customer's quote page, and the job page on My page.

import quotes  # noqa: E402
from test_web import add_other_client, as_cookie, client as web, log_in  # noqa: E402


def gas_quote_link(monkeypatch, plan="plus", title="Gas safety check"):
    """Save and finish a quote for Mrs Jones's job, and return the path of her quote page."""
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.set_plan(1, plan)
    job_id = database.save_job(1, "Mrs Jones", title, customer_phone=CUSTOMER)
    quote_id = database.save_quote(1, "Mrs Jones", title, "GS", 6500, ["Check appliances"], job_id=job_id)
    database.finish_quote(1, quote_id)
    return quotes.customer_quote_link(quote_id, database.now_utc()).removeprefix(settings.PUBLIC_URL)


def test_the_customer_is_asked_about_a_reminder_for_a_yearly_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    path = gas_quote_link(monkeypatch)

    page = web.get(path).text

    assert "Remind me when my next gas safety check is due?" in page
    # Unticked: the customer has to choose it.
    assert 'name="yearly_ok" value="yes"' in page.split("<main>")[1] and " checked" not in page.split("<main>")[1]


def test_ticking_it_is_consent_and_not_ticking_isnt(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    path = gas_quote_link(monkeypatch)

    web.post(path, data={"yearly_ok": "yes"})

    assert database.get_quote(1).yearly_ok is True
    database.set_yearly(1, 1, "gas", "gas safety check", date(2027, 12, 14))
    assert database.yearly_consent(database.yearly_for_job(1, 1)) == "quote"


def test_no_reminder_box_for_other_jobs_or_on_pro(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    bathroom = gas_quote_link(monkeypatch, title="Bathroom refit")
    assert "Remind me" not in web.get(bathroom).text
    # A tick sent anyway, without the box being shown, doesn't count.
    web.post(bathroom, data={"yearly_ok": "yes"})
    assert database.get_quote(1).yearly_ok is False

    database.set_plan(1, "pro")
    assert "Remind me" not in web.get(gas_quote_link(monkeypatch, plan="pro")).text


def test_the_job_page_marks_a_job_yearly_with_the_trades_word(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    job_id = done_gas_job()
    cookie = as_cookie(log_in())

    page = web.get("/jobs/1", headers=cookie).text
    assert "Yearly reminder" in page and '<option value="gas" selected>' in page

    response = web.post("/jobs/1/yearly", data={"kind": "gas", "agreed": "yes"}, headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/jobs/1?did=yearly_saved&n=0"
    check = database.yearly_for_job(1, job_id)
    assert check.kind == "gas" and database.yearly_consent(check) == "trade"
    assert "you told Jack on" in web.get("/jobs/1", headers=cookie).text


def test_the_job_page_can_turn_it_off_or_use_its_own_words(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    job_id = done_gas_job()
    cookie = as_cookie(log_in())

    web.post("/jobs/1/yearly", data={"kind": "other", "what": "Smoke alarm test"}, headers=cookie)
    assert database.yearly_for_job(1, job_id).what == "smoke alarm test"
    web.post("/jobs/1/yearly", data={"kind": ""}, headers=cookie)
    assert database.yearly_for_job(1, job_id) is None


def test_the_job_page_has_no_yearly_part_on_pro_and_never_reaches_another_clients_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    done_gas_job()
    cookie = as_cookie(log_in())
    database.set_plan(1, "pro")
    assert "Yearly reminder" not in web.get("/jobs/1", headers=cookie).text
    web.post("/jobs/1/yearly", data={"kind": "gas"}, headers=cookie)
    assert database.yearly_for_job(1, 1) is None

    database.set_plan(1, "plus")
    add_other_client()
    their_job = database.save_job(2, "Their Customer", "Gas safety check")
    # Client 2's first job is also J1 to them, but client 1's J1 is their own.
    web.post("/jobs/1/yearly", data={"kind": "gas"}, headers=cookie)
    assert database.yearly_for_job(2, their_job) is None
    assert web.post("/jobs/1/yearly", data={"kind": "gas"}).status_code == 401


def test_done_keeps_eicr_in_capitals(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    database.save_job(1, "Mr Ali", "EICR for rental flat", customer_phone=CUSTOMER)

    assert "EICRs come round every year" in say("DONE J1")
