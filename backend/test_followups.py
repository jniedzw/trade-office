from datetime import datetime, timedelta

import alerts
import database
import followups
import settings
import whatsapp
from diary import UK
from test_main import OUR_NUMBER, OWNER, use_fakes

CUSTOMER = "+447700900123"
# A Monday in the UK, mid-morning, when Jack texts customers.
MONDAY_11AM = datetime(2026, 11, 23, 11, 0, tzinfo=UK)


def catch_texts(monkeypatch):
    """Return a list that collects every (to, body) text "sent"."""
    texts = []

    def fake_send_sms(to, body, from_number):
        assert from_number == OUR_NUMBER
        texts.append((to, body))
        return "SM_FAKE"

    monkeypatch.setattr(alerts, "send_sms", fake_send_sms)
    return texts


def at(monkeypatch, moment):
    """Make Jack think it's this moment, for the database and the daytime check."""
    monkeypatch.setattr(followups, "now_utc", lambda: moment.astimezone(database.timezone.utc))


# Quote nudges


def sent_quote(days_ago=4, accepted=False):
    """Save a final quote texted to the customer days_ago days back, and return its ID."""
    quote_id = database.save_quote(1, "Mrs Patel", "Bathroom", "BR", 149750)
    database.finish_quote(1, quote_id)
    database.mark_quote_sent(quote_id, CUSTOMER)
    with database.Session(database.engine) as session:
        quote = session.get(database.Quote, quote_id)
        quote.sent_at = MONDAY_11AM.astimezone(database.timezone.utc) - timedelta(days=days_ago)
        session.add(quote)
        session.commit()
    if accepted:
        database.accept_quote(quote_id)
    return quote_id


def use_nudge_template(monkeypatch):
    """Turn the nudge template on, and return a list of questions "sent" to owners."""
    # Jack only asks about chasing quotes on Pro Plus.
    database.set_plan(1, "plus")
    asked = []
    monkeypatch.setattr(settings, "WHATSAPP_NUDGE_TEMPLATE", "HX_NUDGE")
    monkeypatch.setattr(
        followups, "send_template", lambda to, sid, variables: asked.append((to, variables)) or "SM_NUDGE"
    )
    database.set_whatsapp_alerts(1, True)
    return asked


def test_jack_asks_once_about_a_quote_nobodys_answered(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    asked = use_nudge_template(monkeypatch)
    sent_quote()
    at(monkeypatch, MONDAY_11AM)

    followups.ask_about_chasing()
    followups.ask_about_chasing()

    assert asked == [(OWNER, {"1": "Mrs Patel", "2": "Q1"})]


def test_no_question_when_quote_follow_ups_are_off(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    asked = use_nudge_template(monkeypatch)
    database.set_switch(1, "nudges", False)
    sent_quote()
    at(monkeypatch, MONDAY_11AM)

    followups.ask_about_chasing()

    assert asked == []


def test_no_question_too_soon_after_sending_or_once_accepted(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    asked = use_nudge_template(monkeypatch)
    sent_quote(days_ago=1)
    sent_quote(accepted=True)
    sent_quote(days_ago=30)
    at(monkeypatch, MONDAY_11AM)

    followups.ask_about_chasing()

    assert asked == []


def test_no_question_at_night_or_without_the_template(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    sent_quote()
    at(monkeypatch, MONDAY_11AM)
    followups.ask_about_chasing()

    asked = use_nudge_template(monkeypatch)
    at(monkeypatch, MONDAY_11AM.replace(hour=22))
    followups.ask_about_chasing()

    assert asked == []


def test_nudge_texts_the_customer_once(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    texts = catch_texts(monkeypatch)
    sent_quote()

    first = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Q1")
    second = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Q1")

    assert first.text.startswith("Done. I've sent Mrs Patel a friendly follow-up")
    assert "already sent" in second.text
    [(to, body)] = texts
    assert to == CUSTOMER
    assert "just checking you got your quote" in body and "/q/" in body and "Reply STOP to opt out." in body


def test_no_nudge_for_an_unsent_or_accepted_quote(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    unsent = database.save_quote(1, "Mr Smith", "Radiator", "RAD", 8500)
    database.finish_quote(1, unsent)
    sent_quote(accepted=True)

    assert "hasn't been sent yet" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Q1").text
    assert "already accepted" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Q2").text
    assert texts == []


def test_no_nudge_after_stop(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    sent_quote()
    database.opt_out(1, CUSTOMER)

    assert "replied STOP" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Q1").text
    assert texts == []


# Appointment reminders


def booked_job(starts_at, phone=CUSTOMER):
    """Save a job booked for starts_at, and return its ID. Reminders are Pro Plus, so the client's on it."""
    database.set_plan(1, "plus")
    job_id = database.save_job(1, "Mrs Jones", "Boiler service", customer_phone=phone)
    database.book_job(job_id, starts_at)
    return job_id


def test_a_customer_booked_tomorrow_gets_one_reminder(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    booked_job(MONDAY_11AM.replace(hour=9) + timedelta(days=1))
    at(monkeypatch, MONDAY_11AM)

    followups.send_appointment_reminders()
    followups.send_appointment_reminders()

    [(to, body)] = texts
    assert to == CUSTOMER
    assert body.startswith("Reminder: Test Plumbing is booked to see you Tue 24 Nov, 9am.")
    assert body.endswith("Reply STOP to opt out.")


def test_the_reminder_fits_in_one_text():
    long_name = "Northern Heating and Plumbing Services"
    assert len(followups.reminder_text(long_name, "Wed 25 Nov to Fri 27 Nov")) <= 160


def test_no_reminder_for_today_or_later_in_the_week(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    booked_job(MONDAY_11AM.replace(hour=15))
    booked_job(MONDAY_11AM + timedelta(days=2))
    at(monkeypatch, MONDAY_11AM)

    followups.send_appointment_reminders()

    assert texts == []


def test_moving_a_job_means_a_new_reminder(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    job_id = booked_job(MONDAY_11AM + timedelta(days=1))
    at(monkeypatch, MONDAY_11AM)
    followups.send_appointment_reminders()

    database.book_job(job_id, MONDAY_11AM.replace(hour=14) + timedelta(days=1))
    followups.send_appointment_reminders()

    assert len(texts) == 2
    assert "2pm" in texts[1][1]


def test_no_reminder_when_off_at_night_or_after_stop(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    booked_job(MONDAY_11AM + timedelta(days=1))

    at(monkeypatch, MONDAY_11AM.replace(hour=22))
    followups.send_appointment_reminders()

    database.opt_out(1, CUSTOMER)
    at(monkeypatch, MONDAY_11AM)
    followups.send_appointment_reminders()

    database.set_reminders(1, False)
    booked_job(MONDAY_11AM + timedelta(days=1), phone="+447700900321")
    followups.send_appointment_reminders()

    assert texts == []


def test_pro_without_plus_gets_no_reminders_or_nudge_questions(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    texts = catch_texts(monkeypatch)
    asked = use_nudge_template(monkeypatch)
    sent_quote()
    booked_job(MONDAY_11AM + timedelta(days=1))
    database.set_plan(1, "pro")
    at(monkeypatch, MONDAY_11AM)

    followups.ask_about_chasing()
    followups.send_appointment_reminders()

    assert asked == [] and texts == []


def test_reminders_on_and_off_by_whatsapp(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert "Reminders are on" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMINDERS").text
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMINDERS OFF")
    assert database.get_client(1).reminders_on is False
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "reminders on")
    assert database.get_client(1).reminders_on is True
