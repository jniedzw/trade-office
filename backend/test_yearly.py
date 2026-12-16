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
