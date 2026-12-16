"""Yearly checks, like gas safety checks and boiler services (Pro Plus).

A job marked as yearly is due again a year after it was done. About a month before, Jack asks
the tradesperson whether to text the customer a reminder. The customer is only texted after
the tradesperson says YES, only if the customer agreed to reminders, never after a STOP, and
only once for each due date.
"""

import re
from datetime import date, timedelta

import database
import settings
from alerts import try_send
from diary import to_uk, uk_now
from followups import daytime, phone_for
from plans import plan_includes
from quotes import shown_name, uk_date
from sms import send_template

# The kinds of yearly job, and what each is called in messages. "other" uses the job's own words.
KINDS = {"gas": "gas safety check", "boiler": "boiler service", "eicr": "EICR", "other": ""}

# Words in a job's description that mean it's one of the yearly kinds.
KIND_PATTERNS = [
    ("gas", r"gas safety|\bcp12\b|\blgsr\b|landlord'?s? gas"),
    ("boiler", r"boiler serv|annual serv"),
    ("eicr", r"\beicr\b|electrical installation condition|periodic inspection"),
]

# Jack asks the tradesperson this many days before a check is due.
ASK_DAYS_BEFORE = 31
# DUE lists checks due this far ahead, and ones this many days overdue that nobody's been texted about.
LIST_DAYS_AHEAD = 62
OVERDUE_DAYS = 31

PLUS_ONLY = "Yearly reminders, like gas safety checks, are part of Pro Plus. To upgrade, email hello@askjack.uk."

YEARLY_HELP = (
    "To have me remind you when a yearly job is next due, send YEARLY, the job and what it is, like:\n"
    "YEARLY J4 gas\nYEARLY Mrs Jones boiler\nYEARLY J4 other: smoke alarm test\n"
    "Add OK if the customer's happy to get a reminder text, like YEARLY J4 gas OK. "
    "Send YEARLY J4 OFF to stop."
)


def kind_for(text):
    """Return the yearly kind a job's words suggest, like "gas" for "Gas safety check (CP12)", or None."""
    text = text.lower()
    return next((kind for kind, pattern in KIND_PATTERNS if re.search(pattern, text)), None)


def a_year_after(day):
    """Return the same day a year later. 29 February becomes 28 February."""
    try:
        return day.replace(year=day.year + 1)
    except ValueError:
        return day.replace(year=day.year + 1, day=28)


def due_date(job, today):
    """Return when a job is next due: a year after it was done, or booked for, or today if neither."""
    if job.done_at:
        return a_year_after(to_uk(job.done_at).date())
    if job.starts_at:
        return a_year_after(to_uk(job.starts_at).date())
    return a_year_after(today)


def read_yearly(details):
    """Read "J4 gas OK" or "Mrs Jones other: alarm test" into a dict, or None if there's no job given.

    The dict has ref (the job number or customer's name), kind (None if not given), what (for
    "other"), ok (the customer agreed) and off (stop it).
    """
    words, _, description = details.partition(":")
    tokens = words.split()
    upper = [token.upper().strip(".,!") for token in tokens]
    ok = bool(upper) and upper[-1] in ("OK", "AGREED")
    off = bool(upper) and upper[-1] == "OFF"
    if ok or off:
        tokens, upper = tokens[:-1], upper[:-1]
    description = description.strip()
    if description.upper().endswith(" OK"):
        ok, description = True, description[:-3].strip()
    kind = None
    if upper and upper[-1].lower() in KINDS:
        kind, tokens = upper[-1].lower(), tokens[:-1]
    ref = " ".join(tokens).strip()
    if not ref:
        return None
    return {"ref": ref, "kind": kind, "what": description, "ok": ok, "off": off}


def name_for(kind, what, job):
    """Return what a yearly check is called in messages, like "gas safety check"."""
    if kind != "other":
        return KINDS[kind]
    return (what or job.work).strip().lower() or "yearly check"


def customer_phone(client_id, job):
    """Return the customer's mobile: the one saved on their page first, then the job's or a quote's."""
    key = database.name_key(job.customer_name)
    saved = next((c["phone"] for c in database.customers_for(client_id) if database.name_key(c["name"]) == key), None)
    return saved or phone_for(job)


def why_not(client, check, job):
    """Return why this customer can't be texted a reminder, or "" if they can."""
    if check.sent_at:
        return "already reminded"
    if not database.yearly_consent(check):
        return "hasn't agreed to reminder texts, so give them a ring"
    phone = customer_phone(client.id, job)
    if not phone:
        return "no mobile saved"
    if database.is_opted_out(client.id, phone):
        return "replied STOP to texts"
    return ""


def reminder_text(business_name, customer_name, what, due_on):
    """Return the text to the customer: their own job only, plain, with a way to opt out."""
    return (
        f"Hi {shown_name(customer_name)}, it's {business_name}. Your {what} is due on {uk_date(due_on)}. "
        "Reply to this text if you'd like to book it in.\nReply STOP to opt out."
    )


def send_reminder(client, check):
    """Text the customer their yearly reminder, if every rule allows it. Return "" if it went, or why not."""
    job = database.get_job(check.job_id)
    if job is None or job.client_id != client.id:
        return "that job's gone"
    if not (client.active and plan_includes(client.plan, "plus")):
        return "yearly reminders are part of Pro Plus"
    problem = why_not(client, check, job)
    if problem:
        return problem
    text = reminder_text(client.business_name, job.customer_name, check.what, check.due_on)
    if not try_send(customer_phone(client.id, job), text, client.twilio_number):
        return "the text didn't send, so try again later"
    # Only once it's gone: one text per due date, never repeated.
    database.mark_yearly(check.id, "sent_at")
    return ""


def due_soon(client_id, today):
    """Return this client's yearly checks to show in DUE: overdue a little, or due in the next two months."""
    return database.yearly_due(
        client_id, today - timedelta(days=OVERDUE_DAYS), today + timedelta(days=LIST_DAYS_AHEAD)
    )


def when_due(due_on, today):
    """Return "on 14 December 2027", or "since 14 December 2027" if it's overdue, for Jack's question."""
    if due_on < today:
        return f"since {uk_date(due_on)}"
    return f"on {uk_date(due_on)}"


def ask_about_yearly():
    """Ask owners whether to remind customers whose yearly check is due soon. Runs hourly; asks once each.

    Jack messages first here, so it needs the approved template. Until then, DUE and the
    morning briefing show what's due.
    """
    now = database.now_utc()
    if not (daytime(now) and settings.WHATSAPP_NUMBER and settings.WHATSAPP_YEARLY_TEMPLATE):
        return
    today = uk_now(now).date()
    for check in database.yearly_to_ask(today - timedelta(days=OVERDUE_DAYS), today + timedelta(days=ASK_DAYS_BEFORE)):
        client = database.get_client(check.client_id)
        # Mark it asked whatever happens, so Jack never asks about the same check twice.
        database.mark_yearly(check.id, "asked_at")
        if not (client and client.active and plan_includes(client.plan, "plus") and database.whatsapp_alerts_on(client.id)):
            continue
        job = database.get_job(check.job_id)
        # Only worth asking if a text could go: they agreed, there's a mobile and no STOP.
        if job is None or why_not(client, check, job):
            continue
        due = when_due(check.due_on, today)
        backup = (f"{job.customer_name}'s {check.what} is due {due}. "
                  "Send DUE to Jack on WhatsApp to text them a reminder.")
        try:
            message_sid = send_template(
                client.owner_mobile, settings.WHATSAPP_YEARLY_TEMPLATE,
                {"1": job.customer_name, "2": check.what, "3": due, "4": str(check.id)},
            )
            # Like the other alerts: if WhatsApp doesn't deliver it, a text goes instead.
            database.save_pending_alert(message_sid, client.id, backup)
        except Exception as error:
            print(f"Yearly question failed: {type(error).__name__}", flush=True)
