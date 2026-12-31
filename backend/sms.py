import json
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import time

import requests

from twilio.rest import Client

import settings

client = Client(
    settings.TWILIO_API_KEY_SID,
    settings.TWILIO_API_KEY_SECRET,
    settings.TWILIO_ACCOUNT_SID,
)


def send_sms(to: str, body: str, from_number: str) -> str:
    """Send a text from one of our Twilio numbers and return Twilio's message ID."""
    message = client.messages.create(
        to=to,
        from_=from_number,
        body=body,
    )
    return message.sid


def send_whatsapp_alert(to: str, who: str, status: str) -> str:
    """Send the missed-call template and return Twilio's message ID."""
    # WhatsApp only lets us message someone first with a template Meta has approved.
    message = client.messages.create(
        to=f"whatsapp:{to}",
        from_=f"whatsapp:{settings.WHATSAPP_NUMBER}",
        content_sid=settings.WHATSAPP_ALERT_TEMPLATE,
        content_variables=json.dumps({"1": who, "2": status}),
        status_callback=f"{settings.PUBLIC_URL}/whatsapp-status",
    )
    return message.sid


def send_whatsapp(to: str, body: str = "", media_url: str | None = None) -> str:
    """Send a WhatsApp message, maybe with a file, and return Twilio's message ID."""
    # Only allowed inside the 24-hour window, which a reply always is.
    message = client.messages.create(
        to=to,
        from_=f"whatsapp:{settings.WHATSAPP_NUMBER}",
        body=body,
        media_url=[media_url] if media_url else None,
    )
    return message.sid


# Twilio statuses that mean WhatsApp has the message, or never will.
SETTLED = {"sent", "delivered", "read", "failed", "undelivered"}


def wait_until_sent(message_sid: str, seconds: float = 5) -> None:
    """Wait until WhatsApp has a message, or give up after a few seconds.

    Twilio doesn't promise to deliver separate messages in the order they were sent,
    so the next message waits until this one has gone.
    """
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if client.messages(message_sid).fetch().status in SETTLED:
            return
        time.sleep(0.3)


def send_whatsapp_buttons(to: str, template: str, variables: dict) -> str:
    """Send a button template, filling its gaps, and return Twilio's message ID."""
    message = client.messages.create(
        to=to,
        from_=f"whatsapp:{settings.WHATSAPP_NUMBER}",
        content_sid=template,
        content_variables=json.dumps(variables),
    )
    return message.sid


def send_weekly_update(to: str, jobs: str, owed: str) -> str:
    """Send the Sunday week-ahead template and return Twilio's message ID."""
    # Jack messages first here, so it has to be a template Meta has approved.
    message = client.messages.create(
        to=f"whatsapp:{to}",
        from_=f"whatsapp:{settings.WHATSAPP_NUMBER}",
        content_sid=settings.WHATSAPP_WEEKLY_TEMPLATE,
        content_variables=json.dumps({"1": jobs, "2": owed}),
        status_callback=f"{settings.PUBLIC_URL}/whatsapp-status",
    )
    return message.sid


def send_template(to: str, content_sid: str, variables: dict) -> str:
    """Send an approved WhatsApp template, so Jack can message first. Return Twilio's message ID."""
    message = client.messages.create(
        to=f"whatsapp:{to}",
        from_=f"whatsapp:{settings.WHATSAPP_NUMBER}",
        content_sid=content_sid,
        content_variables=json.dumps(variables),
        # Delivery updates come here, so a message WhatsApp doesn't deliver goes by SMS.
        status_callback=f"{settings.PUBLIC_URL}/whatsapp-status",
    )
    return message.sid


# Claude reads photos up to this size.
MAX_PHOTO_BYTES = 5 * 1024 * 1024


def download_media(url: str, max_bytes: int = MAX_PHOTO_BYTES) -> bytes | None:
    """Download a photo or voice note sent to us on WhatsApp, or None if it's too big or fails."""
    # Twilio only hands media over to us, so we prove who we are with our API key.
    response = requests.get(
        url, auth=(settings.TWILIO_API_KEY_SID, settings.TWILIO_API_KEY_SECRET), timeout=20
    )
    if response.status_code != 200 or len(response.content) > max_bytes:
        return None
    return response.content


# A photo's address at Twilio, which says which message it came with.
MEDIA_LINK = re.compile(r"/Messages/([A-Z]{2}[0-9a-f]{32})/Media/(ME[0-9a-f]{32})$")


def delete_media(url: str) -> bool:
    """Delete Twilio's own copy of a photo someone sent us. Return True if it's gone."""
    found = MEDIA_LINK.search(url)
    if not found:
        return False
    message_sid, media_sid = found.groups()
    try:
        return client.messages(message_sid).media(media_sid).delete()
    except Exception as error:
        # Only the type: the message could hold the photo's address.
        print(f"Twilio kept a photo: {type(error).__name__}", flush=True)
        return False


# Twilio keeps its own copy of every text, WhatsApp and call. Our privacy page promises
# they go after 12 months, so the nightly cleanup deletes them here.
TWILIO_KEEP_DAYS = 365
# At most this many deletions a night, so the job stays short; the rest go the next night.
TWILIO_DELETE_LIMIT = 500


def delete_old_twilio_records(cutoff, limit: int = TWILIO_DELETE_LIMIT) -> tuple[int, int]:
    """Delete Twilio's messages and calls from before cutoff, and return how many of each went."""
    # A safety rail: deleting is permanent, so a wrong date must never reach recent records.
    if cutoff > datetime.now(timezone.utc) - timedelta(days=TWILIO_KEEP_DAYS):
        raise ValueError("Refusing to delete Twilio records less than a year old")
    messages = _delete_each(client.messages, client.messages.stream(date_sent_before=cutoff, limit=limit))
    # Twilio reads a limit of 0 as "no limit", so calls are only looked at if there's room left.
    room = limit - messages
    calls = _delete_each(client.calls, client.calls.stream(start_time_before=cutoff, limit=room)) if room > 0 else 0
    return messages, calls


def _delete_each(records, found) -> int:
    """Delete every record in found, and return how many went."""
    deleted = 0
    for record in found:
        # One record Twilio won't delete mustn't stop the rest; it's tried again tomorrow.
        try:
            if records(record.sid).delete():
                deleted += 1
        except Exception as error:
            print(f"Cleanup: Twilio kept {record.sid}: {error}", flush=True)
    return deleted


# How long a Twilio balance is remembered, so the admin page doesn't ask Twilio every time.
BALANCE_CACHE_SECONDS = 600
_balance_cache = {"at": 0.0, "value": None}


def account_balance():
    """Return the Twilio balance as (amount, currency), like (Decimal("12.34"), "GBP"), or None.

    None means Twilio didn't answer. It's only for the admin page, so it never raises.
    """
    if time.monotonic() - _balance_cache["at"] < BALANCE_CACHE_SECONDS and _balance_cache["value"]:
        return _balance_cache["value"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{settings.TWILIO_ACCOUNT_SID}/Balance.json"
    try:
        response = requests.get(url, auth=(settings.TWILIO_API_KEY_SID, settings.TWILIO_API_KEY_SECRET), timeout=5)
        data = response.json()
        value = (Decimal(data["balance"]), data["currency"])
    except Exception:
        return None
    _balance_cache.update(at=time.monotonic(), value=value)
    return value
