"""Customers' WhatsApp messages, forwarded to Jack by the tradesperson, saved as a new job."""

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

import ai
import database
import main
import settings
import whatsapp
from test_main import OWNER, OUR_NUMBER, sent_whatsapp, use_fakes
from test_web import made_up_photo
from test_whatsapp import CONTACT_CARD

client = TestClient(main.app)
CARD = [("https://api.twilio.com/card", "text/vcard")]


def forward(body="", media=()):
    """Forward a message to Jack, as the tradesperson, and return his Reply."""
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", body, media, forwarded=True)


def ai_reads(monkeypatch, name="", phone=None, address=None, work="Dripping kitchen tap"):
    """Make the AI read the forwarded words as this job, and return the words it was given."""
    seen = []

    def fake_read_enquiry(words):
        seen.append((words, len(ai.current_photos.get())))
        return {"customer_name": name, "work": work, "customer_phone": phone, "address": address}

    monkeypatch.setattr(whatsapp, "read_enquiry", fake_read_enquiry)
    return seen


def only_job():
    [job] = database.jobs_for_customer(1, database.get_job(1).customer_name)
    return job


def test_a_forwarded_message_becomes_a_job_with_everything_found(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch, name="Sarah", phone="+447700900123", address="SW1A 1AA")

    text, link, buttons = forward("Hi, my kitchen tap keeps dripping. Sarah, SW1A 1AA, 07700 900123")

    assert text.startswith("Saved their enquiry as a job: Sarah, Dripping kitchen tap (J1).")
    assert "Address: SW1A 1AA" in text and "Phone: +447700900123" in text
    # Nothing's missing, so Jack doesn't ask anything.
    assert "Who's it from?" not in text and database.pop_question(1) is None
    job = only_job()
    assert (job.customer_name, job.customer_phone) == ("Sarah", "+447700900123")


def test_several_forwards_and_photos_make_one_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    seen = ai_reads(monkeypatch, name="Sarah")
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: made_up_photo())

    # Each forward arrives on its own. While the first waits, the photo turns up, so the first stays quiet.
    def photo_arrives(seconds):
        # Only during the first wait: the photo arrives once.
        if len(database.held_forwards(1, database.now_utc())) == 1:
            database.hold_forward(1, link="https://api.twilio.com/media/ME1", kind="image/jpeg")

    monkeypatch.setattr(whatsapp.time, "sleep", photo_arrives)
    assert forward("Hi, it's Sarah").text == ""
    # The last one to arrive reads them all.
    text = forward("The tap in the kitchen won't stop dripping").text

    assert seen == [("Hi, it's Sarah\nThe tap in the kitchen won't stop dripping", 1)]
    assert "1 photo added to the job." in text
    assert len(database.job_photo_ids(1)) == 1
    assert database.held_forwards(1, database.now_utc()) == []


def test_jack_asks_who_its_from_and_a_shared_contact_answers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch)

    text = forward("Can you fix a dripping tap?").text
    assert "New enquiry" in text and text.endswith("Who's it from? Share their contact, or type their name and mobile.")

    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: CONTACT_CARD)
    text = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", CARD).text

    assert text == "Done: J1 is for Mrs Jones, +447700900456."
    job = database.get_job(1)
    assert (job.customer_name, job.customer_phone) == ("Mrs Jones", "+447700900456")


def test_a_typed_name_and_mobile_answer_too_one_at_a_time(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch)
    forward("Can you fix a dripping tap?")

    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "07700 900123").text == "Thanks. What's their name?"
    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Mr Khan").text == "Done: J1 is for Mr Khan, +447700900123."
    assert "didn't catch" not in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "hello").text


def test_an_answer_with_nothing_useful_asks_again(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch, name="Sarah")
    forward("Hi it's Sarah, can you fix a tap?")

    assert "didn't catch that" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Sarah").text
    assert database.pop_question(1) is not None


def test_photos_alone_wait_for_the_message(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    seen = ai_reads(monkeypatch)
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: made_up_photo())

    assert forward("", [("https://api.twilio.com/media/ME1", "image/jpeg")]).text == whatsapp.FORWARDED_PHOTOS_ONLY
    forward("Can you fix this tap?")

    # The photo was kept, so the message forwarded next still has it.
    assert seen == [("Can you fix this tap?", 1)]


def test_forwarded_voice_notes_and_ai_failures_say_what_to_do(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert forward("", [("https://api.twilio.com/media/ME9", "audio/ogg")]).text == whatsapp.FORWARDED_VOICE
    # use_fakes makes the AI give up.
    assert forward("Can you fix a tap?").text == whatsapp.FORWARD_HELP
    assert database.get_job(1) is None


def test_starter_clients_dont_get_forwarded_enquiries(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch)
    database.set_plan(1, "starter")

    assert forward("Can you fix a tap?").text == whatsapp.STARTER_TEXT
    assert database.get_job(1) is None


def test_the_webhook_passes_on_that_a_message_was_forwarded(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    ai_reads(monkeypatch, name="Sarah", phone="+447700900123")
    form = {"From": f"whatsapp:{OWNER}", "To": f"whatsapp:{OUR_NUMBER}", "Body": "Tap's dripping, Sarah 07700 900123",
            "Forwarded": "true"}
    signature = RequestValidator(settings.TWILIO_AUTH_TOKEN).compute_signature(settings.PUBLIC_URL + "/whatsapp", form)

    client.post("/whatsapp", data=form, headers={"X-Twilio-Signature": signature})

    assert sent_whatsapp[-1][0].startswith("Saved their enquiry as a job: Sarah")


def test_a_forwarded_enquiry_from_a_name_already_used_asks_if_its_the_same_person(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Sarah", "Boiler service", "+447700900111", None)
    ai_reads(monkeypatch, name="Sarah", phone="+447700900123")

    text, link, buttons = forward("Hi, my tap is dripping. Sarah 07700 900123")

    assert "You already have someone called Sarah at 07700 900111. Is this the same person?" in text
    reply = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NEW", ())
    assert reply.text.startswith("Saved as a new customer: Sarah (2).")
