"""Following up with customers: a nudge about a quote, and a reminder the day before a job.

Both only text customers about their own quote or job, and only once each.
"""

from datetime import timedelta

import settings
from alerts import try_send
from database import (
    bookings_to_remind,
    get_client,
    is_opted_out,
    mark_quote,
    mark_reminder_sent,
    now_utc,
    quotes_for_job,
    quotes_to_chase,
    save_pending_alert,
    whatsapp_alerts_on,
)
from diary import to_uk, uk_now, when
from plans import plan_includes
from quotes import customer_quote_link, quote_label, shown_name
from sms import send_template

# Only text customers during the day, UK time: from 10am, and not after 7pm.
FIRST_HOUR, LAST_HOUR = 10, 19


def nudge_text(business_name, customer_name, title, link):
    """Return the one friendly follow-up a customer gets about a quote."""
    return (
        f"Hi {shown_name(customer_name)}, just checking you got your quote from {business_name} for {title}: "
        f"{link}\nAny questions, just reply. Reply STOP to opt out."
    )


def reminder_text(business_name, booked_for):
    """Return the day-before reminder. Kept under 160 characters, so it costs one text."""
    return (
        f"Reminder: {business_name} is booked to see you {booked_for}. "
        "Reply if you need to change it. Reply STOP to opt out."
    )


def daytime(now):
    """Return True during the hours Jack texts customers."""
    return FIRST_HOUR <= uk_now(now).hour < LAST_HOUR


def send_nudge(client, quote, phone):
    """Text the customer a nudge about their quote. Return True if it went."""
    link = customer_quote_link(quote.id, now_utc())
    if not try_send(phone, nudge_text(client.business_name, quote.customer_name, quote.title, link), client.twilio_number):
        return False
    mark_quote(quote.id, "nudged_at")
    return True


def ask_about_chasing():
    """Ask owners whether to chase quotes nobody's answered. Runs every hour; asks once per quote.

    Jack messages first here, so it needs the approved nudge template. Until that's set,
    owners can still send NUDGE Q12 themselves.
    """
    now = now_utc()
    if not (daytime(now) and settings.WHATSAPP_NUMBER and settings.WHATSAPP_NUDGE_TEMPLATE):
        return
    for quote in quotes_to_chase(now):
        client = get_client(quote.client_id)
        # Mark it asked whatever happens, so Jack never asks about the same quote twice.
        mark_quote(quote.id, "nudge_asked_at")
        # nudges_on: the owner can turn these questions off on My page Settings.
        if not (client and client.active and plan_includes(client.plan, "plus") and client.nudges_on and whatsapp_alerts_on(client.id)):
            continue
        if quote.customer_phone and is_opted_out(client.id, quote.customer_phone):
            continue
        label = quote_label(quote.number)
        backup = f"{quote.customer_name} hasn't replied to quote {label} yet. Send NUDGE {label} to Jack to chase them."
        try:
            message_sid = send_template(
                client.owner_mobile, settings.WHATSAPP_NUDGE_TEMPLATE, {"1": quote.customer_name, "2": label}
            )
            # Like missed-call alerts: if WhatsApp doesn't deliver it, a text goes instead.
            save_pending_alert(message_sid, client.id, backup)
        except Exception as error:
            print(f"Nudge question failed: {type(error).__name__}", flush=True)


def phone_for(job):
    """Return the customer's mobile for a job, from the job or a quote sent for it, or None."""
    if job.customer_phone:
        return job.customer_phone
    return next((quote.customer_phone for quote in quotes_for_job(job.id) if quote.customer_phone), None)


def send_appointment_reminders():
    """Text customers booked in for tomorrow a reminder. Runs every hour; once per booking."""
    now = now_utc()
    if not daytime(now):
        return
    tomorrow = uk_now(now).date() + timedelta(days=1)
    for job in bookings_to_remind(now):
        if to_uk(job.starts_at).date() != tomorrow:
            continue
        client = get_client(job.client_id)
        phone = phone_for(job)
        # Mark it sent whatever happens, so a missing number or a STOP never means trying every hour.
        mark_reminder_sent(job.id)
        if not (client and client.active and plan_includes(client.plan, "plus") and client.reminders_on and phone):
            continue
        if is_opted_out(client.id, phone):
            continue
        text = reminder_text(client.business_name, when(job.starts_at, job.ends_on))
        if not try_send(phone, text, client.twilio_number):
            print("Appointment reminder failed to send", flush=True)
