"""Sending texts safely, and telling James when something goes wrong."""

import settings
from sms import send_sms


def note_problem(client_id, text):
    """Keep the problem for the admin page. Never lets a database error stop the real work."""
    try:
        from database import save_problem  # here, not at the top, so texting never depends on the database
        save_problem(client_id, text)
    except Exception as error:
        print(f"Couldn't save a problem: {type(error).__name__}", flush=True)


def try_send(to, body, from_number):
    """Send a text and return True, or False if it failed.

    A failed text must never crash the call, so this catches every error.
    """
    try:
        send_sms(to, body, from_number)
        return True
    except Exception as error:
        # Only the error's type and code: its message can include a customer's number.
        code = getattr(error, "code", "no code")
        print(f"Text failed: {type(error).__name__} ({code})", flush=True)
        note_problem(None, f"A text didn't send (Twilio error {code}).")
        return False


def alert_james(client, problem, detail=""):
    """Tell James something failed: always in the logs, and by text if we can."""
    # detail can hold a customer's number, so it goes in the text but not the logs.
    print(f"Problem for {client.business_name}: {problem}", flush=True)
    note_problem(client.id, problem)
    if settings.ALERT_MOBILE:
        message = f"Ask Jack problem, {client.business_name}: {problem} {detail}"
        try_send(settings.ALERT_MOBILE, message.strip(), client.twilio_number)


BANK_CHANGED = (
    "Ask Jack: the bank details on your invoices were just changed. "
    "If that wasn't you, tell us straight away at hello@askjack.uk."
)


def warn_bank_change(client):
    """Text the owner, and James, that a client's bank details changed.

    Someone who got into a client's page or WhatsApp could put their own bank details
    on the invoices. A text to both means that can't happen without anyone noticing.
    """
    try_send(client.owner_mobile, BANK_CHANGED, client.twilio_number)
    alert_james(client, "bank details were changed.")


def alert_by_sms(client, alert):
    """Text the owner an alert, and tell James if that fails."""
    if not try_send(client.owner_mobile, alert, client.twilio_number):
        alert_james(client, "couldn't alert the owner.", alert)
