import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import settings
import sms

CUTOFF = datetime(2025, 10, 30, tzinfo=timezone.utc)


class FakeRecords:
    """Stands in for client.messages or client.calls: finds old records and deletes them."""

    def __init__(self, sids, refuse=()):
        self.sids, self.refuse, self.deleted, self.filters = list(sids), set(refuse), [], {}

    def stream(self, limit=None, **filters):
        self.filters = {**filters, "limit": limit}
        return [SimpleNamespace(sid=sid) for sid in self.sids[:limit]]

    def __call__(self, sid):
        def delete():
            if sid in self.refuse:
                raise RuntimeError("Twilio said no")
            self.deleted.append(sid)
            return True

        return SimpleNamespace(delete=delete)


def fake_twilio(monkeypatch, messages, calls):
    monkeypatch.setattr(sms, "client", SimpleNamespace(messages=messages, calls=calls))


def test_delete_old_twilio_records_deletes_messages_and_calls(monkeypatch):
    messages, calls = FakeRecords(["SM1", "SM2"]), FakeRecords(["CA1"])
    fake_twilio(monkeypatch, messages, calls)

    assert sms.delete_old_twilio_records(CUTOFF) == (2, 1)
    assert messages.deleted == ["SM1", "SM2"] and calls.deleted == ["CA1"]
    # Only records from before the cutoff are asked for.
    assert messages.filters["date_sent_before"] == CUTOFF
    assert calls.filters["start_time_before"] == CUTOFF


def test_delete_old_twilio_records_refuses_a_recent_cutoff(monkeypatch):
    messages, calls = FakeRecords(["SM1"]), FakeRecords(["CA1"])
    fake_twilio(monkeypatch, messages, calls)
    last_month = datetime.now(timezone.utc) - timedelta(days=30)

    with pytest.raises(ValueError):
        sms.delete_old_twilio_records(last_month)
    assert messages.deleted == [] and calls.deleted == []


def test_delete_old_twilio_records_stops_at_the_limit(monkeypatch):
    messages, calls = FakeRecords(["SM1", "SM2", "SM3"]), FakeRecords(["CA1"])
    fake_twilio(monkeypatch, messages, calls)

    assert sms.delete_old_twilio_records(CUTOFF, limit=2) == (2, 0)
    # Calls aren't even looked at when the night's limit is used up.
    assert calls.filters == {}


def test_delete_old_twilio_records_carries_on_past_a_refusal(monkeypatch):
    messages, calls = FakeRecords(["SM1", "SM2"], refuse={"SM1"}), FakeRecords([])
    fake_twilio(monkeypatch, messages, calls)

    assert sms.delete_old_twilio_records(CUTOFF) == (1, 0)
    assert messages.deleted == ["SM2"]


def test_send_whatsapp_alert_uses_the_template(monkeypatch):
    sent = {}

    def fake_create(**kwargs):
        sent.update(kwargs)
        return SimpleNamespace(sid="SM1")

    fake_client = SimpleNamespace(messages=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(sms, "client", fake_client)
    monkeypatch.setattr(settings, "WHATSAPP_NUMBER", "+447700900001")
    monkeypatch.setattr(settings, "WHATSAPP_ALERT_TEMPLATE", "HX_FAKE")

    assert sms.send_whatsapp_alert("+447700900002", "+447700900003", "ok") == "SM1"
    assert sent["to"] == "whatsapp:+447700900002"
    assert sent["from_"] == "whatsapp:+447700900001"
    assert sent["content_sid"] == "HX_FAKE"
    assert json.loads(sent["content_variables"]) == {"1": "+447700900003", "2": "ok"}
    assert sent["status_callback"].endswith("/whatsapp-status")


def test_wait_until_sent_stops_once_whatsapp_has_it(monkeypatch):
    statuses = iter(["queued", "queued", "sent"])
    checks = []

    class FakeMessage:
        def fetch(self):
            checks.append(1)
            return type("Message", (), {"status": next(statuses)})()

    # The real client's messages can't be replaced, so swap in a stand-in client.
    monkeypatch.setattr(sms, "client", SimpleNamespace(messages=lambda sid: FakeMessage()))
    monkeypatch.setattr(sms.time, "sleep", lambda seconds: None)

    sms.wait_until_sent("SM1")

    assert len(checks) == 3


def test_delete_media_deletes_just_that_photo(monkeypatch):
    deleted = []

    class Media:
        def __init__(self, message, sid):
            self.path = (message, sid)

        def delete(self):
            deleted.append(self.path)
            return True

    class Message:
        def __init__(self, sid):
            self.media = lambda media_sid: Media(sid, media_sid)

    monkeypatch.setattr(sms, "client", type("Twilio", (), {"messages": staticmethod(Message)}))
    message, media = "MM" + "a" * 32, "ME" + "b" * 32
    base = "https://api.twilio.com/2010-04-01/Accounts/AC1/Messages/"
    assert sms.delete_media(f"{base}{message}/Media/{media}") is True
    assert deleted == [(message, media)]
    # Anything that isn't one of Twilio's photo addresses is left alone.
    assert sms.delete_media("https://example.test/photo") is False
    assert sms.delete_media(f"{base}{message}") is False
    assert len(deleted) == 1


def test_delete_media_never_stops_the_reply(monkeypatch):
    monkeypatch.setattr(sms, "client", None)
    assert sms.delete_media(f"https://api.twilio.com/Messages/MM{'a' * 32}/Media/ME{'b' * 32}") is False
