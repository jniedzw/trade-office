import time
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, select
from twilio.request_validator import RequestValidator

import alerts
import database
import main
import quotes
import settings
import whatsapp
from database import Call, Client

client = TestClient(main.app)

# Ofcom's fictional numbers: reserved for testing, never belong to anyone
MOBILE_CALLER = "+447700900123"
OUR_NUMBER = "+447700900456"
OWNER = "+447700900789"
JAMES = "+447700900321"


# Every WhatsApp message Jack "sent" in the current test, as (words, link to a file or None).
sent_whatsapp = []


def fake_send_whatsapp(to, body="", media_url=None):
    sent_whatsapp.append((body, media_url))
    return "SM_REPLY"


def last_reply():
    """Return the words of the last WhatsApp message Jack sent."""
    return sent_whatsapp[-1][0]


def use_fakes(monkeypatch, tmp_path, active=True, failing=()):
    """Stop real texts, use a temporary database with one test client,
    and keep the call log in a temporary folder.

    Texts to any number in failing raise an error, like Twilio does when it can't
    send. Returns a list that collects every number we "texted".
    """
    texted_numbers = []

    def fake_send_sms(to, body, from_number):
        # Every text must come from the client's own Twilio number
        assert from_number == OUR_NUMBER
        if to in failing:
            raise RuntimeError("Twilio is unhappy")
        texted_numbers.append(to)
        return "SM_FAKE"

    monkeypatch.setattr(alerts, "send_sms", fake_send_sms)
    monkeypatch.setattr(settings, "ALERT_MOBILE", JAMES)
    monkeypatch.setattr(settings, "WHATSAPP_NUMBER", OUR_NUMBER)
    monkeypatch.setattr(settings, "WHATSAPP_ALERT_TEMPLATE", "HX_FAKE")
    # Off unless a test turns it on, whatever the real .env says.
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", None)
    # Tests must never reach the real AI, which costs money.
    monkeypatch.setattr(whatsapp, "read_quote", lambda details, **kwargs: None)
    monkeypatch.setattr(whatsapp, "read_job", lambda details: None)
    monkeypatch.setattr(whatsapp, "read_enquiry", lambda words: None)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: None)
    monkeypatch.setattr(whatsapp, "route_message", lambda message: None)
    monkeypatch.setattr(whatsapp, "is_answer", lambda question, message: True)
    monkeypatch.setattr(whatsapp, "explain_reply", lambda message, reply: None)
    monkeypatch.setattr(whatsapp, "read_price_list", lambda: None)
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: None)
    monkeypatch.setattr(whatsapp, "read_receipt", lambda today: None)
    # Batches of photos don't need a real wait in tests.
    monkeypatch.setattr(whatsapp, "HOLD_WAIT_SECONDS", 0)
    monkeypatch.setattr(whatsapp, "change_quote", lambda quote, lines, change: None)
    monkeypatch.setattr(settings, "WHATSAPP_DRAFT_BUTTONS", None)
    monkeypatch.setattr(settings, "WHATSAPP_FINAL_BUTTONS", None)
    monkeypatch.setattr(settings, "WHATSAPP_INVOICE_BUTTONS", None)
    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", None)
    # Never ask the real Twilio for the balance in a test.
    monkeypatch.setattr("sms.account_balance", lambda: None)
    monkeypatch.setattr(settings, "WHATSAPP_MENU", None)
    monkeypatch.setattr(settings, "WHATSAPP_JOB_BUTTONS", None)
    monkeypatch.setattr(settings, "WHATSAPP_OWED_BUTTONS", None)
    monkeypatch.setattr(settings, "WHATSAPP_ACCEPTED_TEMPLATE", None)
    monkeypatch.setattr(settings, "WHATSAPP_MONTHLY_TEMPLATE", None)
    monkeypatch.setattr(settings, "WHATSAPP_NUDGE_TEMPLATE", None)
    monkeypatch.setattr(settings, "WHATSAPP_YEARLY_TEMPLATE", None)
    monkeypatch.setattr(settings, "WHATSAPP_REQUEST_TEMPLATE", None)
    for group in ("JOBS", "MONEY", "MORE"):
        monkeypatch.setattr(settings, f"WHATSAPP_{group}_MENU", None)
    # WhatsApp replies are kept in sent_whatsapp instead of going to Twilio.
    sent_whatsapp.clear()
    monkeypatch.setattr(whatsapp, "send_whatsapp", fake_send_whatsapp)
    monkeypatch.setattr(whatsapp, "wait_until_sent", lambda message_sid: None)
    # Photos are "downloaded" without reaching Twilio.
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: b"photo-bytes")
    # Voice notes are never really sent to AssemblyAI from a test.
    monkeypatch.setattr(whatsapp, "transcribe", lambda audio, kind: None)
    # The cleanup job must never reach the real Twilio account from a test.
    monkeypatch.setattr(main, "delete_old_twilio_records", lambda cutoff: (0, 0))

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setattr(database, "engine", engine)
    database.create_tables()
    with Session(engine) as session:
        session.add(
            Client(
                business_name="Test Plumbing",
                owner_mobile=OWNER,
                twilio_number=OUR_NUMBER,
                text_back_message="Hi, it's Test Plumbing. Sorry we missed your call.",
                active=active,
            )
        )
        session.commit()

    return texted_numbers


def signed_call(caller):
    """Send /voice a fake call, signed the same way Twilio signs real ones."""
    form = {"From": caller, "To": OUR_NUMBER}
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(settings.PUBLIC_URL + "/voice", form)
    return client.post("/voice", data=form, headers={"X-Twilio-Signature": signature})


def test_twilio_can_use_either_of_the_apps_addresses(monkeypatch, tmp_path):
    # Links use the app's own address, but Twilio's webhooks still point at the one Render gave it.
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "RENDER_URL", "https://first.example.test")
    form = {"From": "+447700900123", "To": OUR_NUMBER}

    def call(address):
        signature = RequestValidator(settings.TWILIO_AUTH_TOKEN).compute_signature(address + "/voice", form)
        return client.post("/voice", data=form, headers={"X-Twilio-Signature": signature}).status_code

    assert call(settings.PUBLIC_URL) == 200 and call("https://first.example.test") == 200
    assert call("https://someone-else.example.test") == 403


def signed_text(sender, body):
    """Send /sms a fake text message, signed the same way Twilio signs real ones."""
    form = {"From": sender, "To": OUR_NUMBER, "Body": body}
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(settings.PUBLIC_URL + "/sms", form)
    return client.post("/sms", data=form, headers={"X-Twilio-Signature": signature})


def read_log():
    """Return every call saved in the test database, oldest first."""
    with Session(database.engine) as session:
        return session.exec(select(Call).order_by(Call.id)).all()


def test_root():
    response = client.get("/")
    assert response.status_code == 200
    assert response.json() == {"message": "Trade Office is running"}


def test_can_text():
    assert main.can_text("+447700900123") is True
    assert main.can_text("anonymous") is False
    assert main.can_text("+266696687") is False
    assert main.can_text("+441514960000") is False
    assert main.can_text("+12025550123") is False


def test_test_sms_is_gone():
    assert client.post("/test-sms").status_code == 404


def test_voice_rejects_missing_signature(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = client.post("/voice", data={"From": MOBILE_CALLER, "To": OUR_NUMBER})

    assert response.status_code == 403
    assert texted_numbers == []
    assert read_log() == []


def test_voice_rejects_wrong_signature(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = client.post(
        "/voice",
        data={"From": MOBILE_CALLER, "To": OUR_NUMBER},
        headers={"X-Twilio-Signature": "fake"},
    )

    assert response.status_code == 403
    assert texted_numbers == []


def test_voice_texts_back_a_mobile_caller(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/xml"
    assert "We'll text you now" in response.text
    assert "<Hangup />" in response.text
    # The caller gets the text-back, then the owner gets the alert
    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_voice_does_not_text_a_withheld_caller(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_call("anonymous")

    assert response.status_code == 200
    assert "Please try again later" in response.text
    # Only the owner is alerted; there's no one to text back
    assert texted_numbers == [OWNER]


def test_owner_alert():
    assert main.owner_alert(MOBILE_CALLER, True) == (
        f"Missed call from {MOBILE_CALLER}. We've texted them back."
    )
    assert main.owner_alert("+441514960000", False) == (
        "Missed call from +441514960000. We couldn't text them, so please ring back."
    )
    assert main.owner_alert("anonymous", False) == "Missed call from a withheld number."
    assert (
        main.owner_alert("+266696687", False) == "Missed call from a withheld number."
    )


def test_voice_logs_each_call(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    signed_call(MOBILE_CALLER)
    signed_call("anonymous")

    rows = read_log()
    assert len(rows) == 2
    assert rows[0].caller == MOBILE_CALLER
    assert rows[0].client_id == 1  # linked to the test client
    assert rows[0].texted is True
    assert rows[0].time is not None
    assert rows[1].caller == "anonymous"
    assert rows[1].texted is False


def test_forward_message():
    assert main.forward_message(MOBILE_CALLER, "Need a boiler looked at") == (
        f"From {MOBILE_CALLER}: Need a boiler looked at"
    )
    assert "picture or empty message" in main.forward_message(MOBILE_CALLER, "  ")


def test_sms_forwards_a_customer_reply_to_the_owner(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_text(MOBILE_CALLER, "Need a boiler looked at")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/xml"
    assert "<Response />" in response.text
    assert texted_numbers == [OWNER]


def test_sms_does_not_forward_the_owners_own_texts(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_text(OWNER, "booked Dave Monday 9am")

    assert response.status_code == 200
    assert texted_numbers == []


def test_sms_rejects_missing_signature(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = client.post(
        "/sms", data={"From": MOBILE_CALLER, "To": OUR_NUMBER, "Body": "spam"}
    )

    assert response.status_code == 403
    assert texted_numbers == []


def test_voice_does_not_text_family_and_friends(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    database.add_skip_number(1, MOBILE_CALLER)  # client 1 is the test client

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert "Please try again later" in response.text
    # The caller is skipped, but the owner still hears about the missed call
    assert texted_numbers == [OWNER]
    assert read_log()[0].texted is False


def test_owner_alert_for_family_and_friends():
    assert main.owner_alert(MOBILE_CALLER, False, skipped=True) == (
        f"Missed call from {MOBILE_CALLER} (family and friends, so no text was sent)."
    )


def test_voice_uses_the_clients_business_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = signed_call(MOBILE_CALLER)

    assert "Sorry, Test Plumbing can't take your call" in response.text


def test_voice_for_a_number_with_no_client(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    form = {"From": MOBILE_CALLER, "To": "+447700900999"}
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(settings.PUBLIC_URL + "/voice", form)

    response = client.post(
        "/voice", data=form, headers={"X-Twilio-Signature": signature}
    )

    assert response.status_code == 200
    assert "isn't available right now" in response.text
    assert texted_numbers == []


def test_voice_for_a_paused_client(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, active=False)

    response = signed_call(MOBILE_CALLER)

    assert "isn't available right now" in response.text
    assert texted_numbers == []


def test_sms_to_a_paused_client_is_not_forwarded(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, active=False)

    response = signed_text(MOBILE_CALLER, "Hello?")

    assert response.status_code == 200
    assert texted_numbers == []


def test_calls_to_an_unknown_number_are_not_logged(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form = {"From": MOBILE_CALLER, "To": "+447700900999"}
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(settings.PUBLIC_URL + "/voice", form)

    client.post("/voice", data=form, headers={"X-Twilio-Signature": signature})

    assert read_log() == []


def test_stop_opts_out_and_confirms(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_text(MOBILE_CALLER, " stop ")

    assert response.status_code == 200
    # One confirmation to the customer, and the owner sees the message
    assert texted_numbers == [MOBILE_CALLER, OWNER]
    assert database.is_opted_out(1, MOBILE_CALLER) is True


def test_voice_does_not_text_someone_who_opted_out(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    database.opt_out(1, MOBILE_CALLER)

    response = signed_call(MOBILE_CALLER)

    assert "Please try again later" in response.text
    assert texted_numbers == [OWNER]
    assert read_log()[0].texted is False


def test_start_opts_back_in(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.opt_out(1, MOBILE_CALLER)

    signed_text(MOBILE_CALLER, "START")

    assert database.is_opted_out(1, MOBILE_CALLER) is False


def test_a_normal_reply_does_not_opt_out(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    signed_text(MOBILE_CALLER, "Please stop by on Monday")

    assert database.is_opted_out(1, MOBILE_CALLER) is False


def test_cleanup_runs_when_the_app_starts(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    old = database.now_utc() - timedelta(days=366)
    with Session(database.engine) as session:
        session.add(Call(client_id=1, caller=MOBILE_CALLER, texted=True, time=old))
        session.commit()

    # Using "with" runs the startup and shutdown code, which is what starts the job.
    with TestClient(main.app):
        for _ in range(50):  # It runs in the background, so give it up to 5 seconds
            if read_log() == []:
                break
            time.sleep(0.1)

    assert read_log() == []


def test_voice_when_the_customer_text_fails(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, failing=[MOBILE_CALLER])

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    # The caller isn't promised a text that never came
    assert "Please try again later" in response.text
    assert texted_numbers == [JAMES, OWNER]
    assert read_log()[0].texted is False


def test_owner_is_told_to_ring_back_when_the_customer_text_fails(monkeypatch, tmp_path):
    sent = []
    use_fakes(monkeypatch, tmp_path)

    def fail_for_caller(to, body, from_number):
        if to == MOBILE_CALLER:
            raise RuntimeError("Twilio is unhappy")
        sent.append(body)

    monkeypatch.setattr(alerts, "send_sms", fail_for_caller)

    signed_call(MOBILE_CALLER)

    # sent[0] is my alert; sent[1] is what the owner gets
    assert "please ring back" in sent[1]


def test_voice_when_the_owner_alert_fails(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, failing=[OWNER])

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert "We'll text you now" in response.text
    assert texted_numbers == [MOBILE_CALLER, JAMES]
    assert len(read_log()) == 1


def test_voice_when_every_text_fails(monkeypatch, tmp_path):
    texted_numbers = use_fakes(
        monkeypatch, tmp_path, failing=[MOBILE_CALLER, OWNER, JAMES]
    )

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert texted_numbers == []
    assert read_log()[0].texted is False


def test_voice_when_the_call_cant_be_logged(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    def broken_log(client_id, caller, texted):
        raise RuntimeError("database is unhappy")

    monkeypatch.setattr(main, "log_call", broken_log)

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert texted_numbers == [MOBILE_CALLER, OWNER, JAMES]


def test_sms_when_the_forward_fails(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, failing=[OWNER])

    response = signed_text(MOBILE_CALLER, "Need a boiler looked at")

    assert response.status_code == 200
    assert texted_numbers == [JAMES]


def test_a_failed_stop_confirmation_still_opts_out(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, failing=[MOBILE_CALLER])

    response = signed_text(MOBILE_CALLER, "STOP")

    assert response.status_code == 200
    assert database.is_opted_out(1, MOBILE_CALLER) is True
    assert texted_numbers == [JAMES, OWNER]


def test_no_alert_text_when_alert_mobile_is_not_set(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path, failing=[OWNER])
    monkeypatch.setattr(settings, "ALERT_MOBILE", None)

    response = signed_call(MOBILE_CALLER)

    assert response.status_code == 200
    assert texted_numbers == [MOBILE_CALLER]


def test_logs_never_include_the_callers_number(monkeypatch, tmp_path, capsys):
    use_fakes(monkeypatch, tmp_path, failing=[MOBILE_CALLER, OWNER, JAMES])

    signed_call(MOBILE_CALLER)

    assert MOBILE_CALLER not in capsys.readouterr().out


def add_call(caller, hours_ago, texted=True):
    """Save a past call, for tests that care about when it happened."""
    time = database.now_utc() - timedelta(hours=hours_ago)
    with Session(database.engine) as session:
        session.add(Call(client_id=1, caller=caller, texted=texted, time=time))
        session.commit()


def test_a_repeat_caller_only_gets_one_text(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    signed_call(MOBILE_CALLER)
    response = signed_call(MOBILE_CALLER)

    assert "Please try again later" in response.text
    # The caller once, and the owner hears about both calls
    assert texted_numbers == [MOBILE_CALLER, OWNER, OWNER]
    assert [row.texted for row in read_log()] == [True, False]


def test_a_caller_can_be_texted_again_after_24_hours(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    add_call(MOBILE_CALLER, hours_ago=25)

    signed_call(MOBILE_CALLER)

    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_a_failed_text_is_retried_on_the_next_call(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    add_call(MOBILE_CALLER, hours_ago=1, texted=False)

    signed_call(MOBILE_CALLER)

    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_owner_alerts_stop_after_three_calls(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    for _ in range(6):
        response = signed_call(MOBILE_CALLER)
        assert response.status_code == 200

    # One text-back, and the owner hears about the first three calls only
    assert texted_numbers == [MOBILE_CALLER, OWNER, OWNER, OWNER]
    assert len(read_log()) == 6  # every call is still logged


def test_family_and_friends_alerts_never_stop(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    database.add_skip_number(1, MOBILE_CALLER)

    for _ in range(6):
        signed_call(MOBILE_CALLER)

    assert texted_numbers == [OWNER] * 6


def test_withheld_alerts_never_stop(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    for _ in range(6):
        signed_call("anonymous")

    assert texted_numbers == [OWNER] * 6


def test_owner_alert_for_a_repeat_caller():
    assert main.owner_alert(MOBILE_CALLER, False, repeat=True) == (
        f"Missed call from {MOBILE_CALLER} again. We texted them in the last 24 hours."
    )


def signed_whatsapp(sender, body="Hi", button=None, list_id=None):
    """Send /whatsapp a fake message, signed the same way Twilio signs real ones."""
    form = {"From": f"whatsapp:{sender}", "To": f"whatsapp:{OUR_NUMBER}", "Body": body}
    if button:
        form["ButtonPayload"] = button
    if list_id:
        form["ListId"] = list_id
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(settings.PUBLIC_URL + "/whatsapp", form)
    return client.post(
        "/whatsapp", data=form, headers={"X-Twilio-Signature": signature}
    )


def test_whatsapp_recognises_a_client(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)

    response = signed_whatsapp(OWNER)

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/xml"
    # Twilio gets an empty answer at once, and the reply follows on WhatsApp.
    assert "<Message>" not in response.text
    assert "Just tell me what you need" in last_reply()
    assert texted_numbers == []  # on WhatsApp, not by SMS


def test_whatsapp_for_someone_who_is_not_a_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    signed_whatsapp(MOBILE_CALLER)

    assert "askjack.uk" in last_reply()
    assert "Test Plumbing" not in last_reply()


def test_whatsapp_for_a_paused_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path, active=False)

    signed_whatsapp(OWNER)

    assert "Test Plumbing" not in last_reply()


def test_whatsapp_rejects_missing_signature(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post("/whatsapp", data={"From": f"whatsapp:{OWNER}"})

    assert response.status_code == 403


def use_whatsapp_alerts(monkeypatch, failing=False):
    """Opt the test client in, and return a list of WhatsApp alerts "sent"."""
    sent = []

    def fake_send_whatsapp_alert(to, who, status):
        if failing:
            raise RuntimeError("Twilio is unhappy")
        sent.append((to, who, status))
        return f"SM_WHATSAPP_{len(sent)}"

    monkeypatch.setattr(main, "send_whatsapp_alert", fake_send_whatsapp_alert)
    database.set_whatsapp_alerts(1, True)
    return sent


def signed_status(message_sid, status):
    """Send /whatsapp-status a delivery update, signed like Twilio's."""
    form = {"MessageSid": message_sid, "MessageStatus": status}
    validator = RequestValidator(settings.TWILIO_AUTH_TOKEN)
    signature = validator.compute_signature(
        settings.PUBLIC_URL + "/whatsapp-status", form
    )
    return client.post(
        "/whatsapp-status", data=form, headers={"X-Twilio-Signature": signature}
    )


def test_alerts_stay_on_sms_until_the_owner_opts_in(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    sent = use_whatsapp_alerts(monkeypatch)
    database.set_whatsapp_alerts(1, False)

    signed_call(MOBILE_CALLER)

    assert sent == []
    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_alerts_stay_on_sms_until_the_template_is_set(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    sent = use_whatsapp_alerts(monkeypatch)
    monkeypatch.setattr(settings, "WHATSAPP_ALERT_TEMPLATE", None)

    signed_call(MOBILE_CALLER)

    assert sent == []
    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_opted_in_owner_gets_a_whatsapp_alert(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    sent = use_whatsapp_alerts(monkeypatch)

    signed_call(MOBILE_CALLER)

    assert sent == [(OWNER, MOBILE_CALLER, "we texted them back")]
    assert texted_numbers == [MOBILE_CALLER]  # no SMS alert as well


def test_a_rejected_whatsapp_alert_goes_by_sms_straight_away(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch, failing=True)

    signed_call(MOBILE_CALLER)

    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_a_delivered_alert_needs_no_sms(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch)
    signed_call(MOBILE_CALLER)

    response = signed_status("SM_WHATSAPP_1", "delivered")
    signed_status("SM_WHATSAPP_1", "failed")  # a late update mustn't send an SMS

    assert response.status_code == 204
    assert texted_numbers == [MOBILE_CALLER]
    assert database.pop_pending_alert("SM_WHATSAPP_1") is None


def test_a_failed_alert_goes_by_sms_once(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch)
    signed_call(MOBILE_CALLER)

    signed_status("SM_WHATSAPP_1", "failed")
    signed_status("SM_WHATSAPP_1", "undelivered")

    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_sent_is_not_treated_as_delivered(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch)
    signed_call(MOBILE_CALLER)

    signed_status("SM_WHATSAPP_1", "sent")

    assert database.overdue_alert_sids() == []  # still waiting, not forgotten
    assert database.pop_pending_alert("SM_WHATSAPP_1") is not None


def test_an_overdue_alert_goes_by_sms(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch)
    signed_call(MOBILE_CALLER)
    with Session(database.engine) as session:
        row = session.exec(select(database.PendingAlert)).first()
        row.time = database.now_utc() - timedelta(minutes=3)
        session.add(row)
        session.commit()

    main.send_overdue_alerts()
    main.send_overdue_alerts()

    assert texted_numbers == [MOBILE_CALLER, OWNER]


def test_a_recent_alert_is_left_alone(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    use_whatsapp_alerts(monkeypatch)
    signed_call(MOBILE_CALLER)

    main.send_overdue_alerts()

    assert texted_numbers == [MOBILE_CALLER]


def test_whatsapp_status_rejects_missing_signature(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.post(
        "/whatsapp-status", data={"MessageSid": "SM1", "MessageStatus": "failed"}
    )

    assert response.status_code == 403


def test_whatsapp_alert_details():
    assert main.whatsapp_alert_details("anonymous", False, False, False) == (
        "a withheld number",
        "no number to text",
    )
    assert main.whatsapp_alert_details("+266696687", False, False, False)[0] == (
        "a withheld number"
    )
    assert main.whatsapp_alert_details(MOBILE_CALLER, False, False, True) == (
        MOBILE_CALLER,
        "we texted them in the last 24 hours",
    )
    assert "ring back" in main.whatsapp_alert_details(
        "+441514960000", False, False, False
    )[1]


def use_quote_links(monkeypatch, tmp_path):
    """Set a test secret and save one draft quote, ID 1."""
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.save_quote(1, "Mrs Jones", "Bathroom refit", "BR", 125050)


def path_of(link):
    """Return the link without PUBLIC_URL, which is how TestClient wants it."""
    return link.removeprefix(settings.PUBLIC_URL)


def test_a_signed_link_downloads_the_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    link = quotes.signed_link("quote", 1, database.now_utc())

    response = client.get(path_of(link))

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF-")


def test_a_link_cant_be_changed_to_another_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)
    link = quotes.signed_link("quote", 1, database.now_utc())

    response = client.get(path_of(link).replace("/quotes/1.pdf", "/quotes/2.pdf"))

    assert response.status_code == 403


def test_an_old_link_stops_working(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    eight_days_ago = database.now_utc() - timedelta(days=8)
    link = quotes.signed_link("quote", 1, eight_days_ago)

    assert client.get(path_of(link)).status_code == 403


def test_a_link_without_a_signature_is_refused(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    assert client.get("/quotes/1.pdf").status_code == 403


def test_no_links_work_without_a_secret(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    link = quotes.signed_link("quote", 1, database.now_utc())
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", None)

    assert client.get(path_of(link)).status_code == 403


def test_whatsapp_reply_attaches_the_pdf(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")

    signed_whatsapp(OWNER, "QUOTE Mrs Jones | Bathroom refit | BR | 1250")

    words, link = sent_whatsapp[-1]
    assert link.startswith(settings.PUBLIC_URL + "/quotes/1.pdf")


def test_a_tapped_button_runs_its_command(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    # The button's title is "Make final", but its hidden ID is the command.
    signed_whatsapp(OWNER, body="Make final", button="FINAL 1")

    assert "quote is finished (Q1)" in last_reply()
    assert database.get_quote(1).status == "final"


def test_if_working_out_a_reply_fails_jack_says_sorry_and_tells_james(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)

    def broken(sender, body="", media=()):
        raise RuntimeError("something broke")

    monkeypatch.setattr(whatsapp, "whatsapp_reply", broken)

    response = signed_whatsapp(OWNER, "WEEK")

    assert response.status_code == 200
    assert last_reply() == whatsapp.SOMETHING_WENT_WRONG
    assert JAMES in texted


def test_a_list_choice_arrives_as_list_id(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    # The ID is the command, whatever the title says.
    signed_whatsapp(OWNER, body="Something else", list_id="PRICES")
    assert "haven't saved any prices" in last_reply()


def test_health_check_says_ok_when_the_database_answers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    response = client.get("/health")

    assert response.status_code == 200 and response.json() == {"ok": True}


def test_health_check_fails_when_the_database_doesnt(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(main, "database_ok", lambda: False)

    assert client.get("/health").status_code == 503


def test_voice_with_text_back_paused(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    database.set_switch(1, "text_back", False)

    response = signed_call(MOBILE_CALLER)

    # The caller isn't texted, but the owner hears about it, and the call is logged.
    assert "Please try again later" in response.text
    assert texted_numbers == [OWNER]
    assert read_log()[0].texted is False


def test_owner_alert_while_text_back_is_paused():
    assert main.owner_alert(MOBILE_CALLER, False, paused=True) == (
        f"Missed call from {MOBILE_CALLER}. Text-back is paused, so please ring them back."
    )
    # A withheld number still says so: there'd be no one to text anyway.
    assert main.owner_alert("anonymous", False, paused=True) == "Missed call from a withheld number."
    assert main.whatsapp_alert_details(MOBILE_CALLER, False, False, False, paused=True)[1] == (
        "text-back is paused, so please ring back"
    )
