"""Job requests: a tradesperson's own "Request a visit" page, for their customers.

This file has the rules and the texts. request_page.py is the public page itself, and
whatsapp.py and web.py use this to show new requests and let the customer know.

Nothing is booked by the customer: a request becomes a saved job, and the tradesperson
decides. Jack only texts the customer about it when the tradesperson says YES (or taps
the button on My page), and only from a request, where the page told them to expect it.
"""

import re
import secrets

import settings
from alerts import try_send
from database import (
    get_client,
    is_opted_out,
    mark_request_told,
    request_for_job,
    save_pending_alert,
    set_request_code,
    whatsapp_alerts_on,
)
from diary import when
from plans import plan_includes
from quotes import POSTCODE_AT_END, job_label, shown_name
from sms import send_template

# The days as the form shows them, in order.
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
# The times as the form shows them, and how they read in "Tue or Thu, mornings".
TIMES = {"morning": "mornings", "afternoon": "afternoons", "evening": "evenings"}
# The most a job's short description runs to, so Jack's messages stay readable.
SHORT_WORK = 80
# No letters or numbers that look alike, so a link can be read out over the phone.
CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"


def page_is_on(client):
    """True if this client's request page should be showing. It's part of Pro: Starter has no jobs."""
    return bool(client and client.active and client.requests_on and client.request_code and plan_includes(client.plan, "pro"))


def make_code(business_name):
    """Make the end of a page's address from the business name, like "daves-plumbing-k7m2"."""
    words = re.findall(r"[a-z0-9]+", business_name.lower().replace("'", "").replace("’", ""))
    # The random end stops two businesses with one name clashing, and anyone guessing who uses Ask Jack.
    ending = "".join(secrets.choice(CODE_LETTERS) for _ in range(4))
    return "-".join(["-".join(words)[:24].strip("-") or "visit", ending])


def page_link(client):
    """Return the address of the client's request page, making it the first time."""
    code = client.request_code or set_request_code(client.id, make_code(client.business_name))
    return f"{settings.PUBLIC_URL}/r/{code}"


def text_back_for(client):
    """Return the text a missed caller gets, with the page's link on the end if they want it there."""
    if not (page_is_on(client) and client.request_link_on):
        return client.text_back_message
    # Kept short, so most still fit in the price of one text. Any "Reply STOP..." stays at the end.
    message, stop, rest = client.text_back_message.strip().partition("Reply STOP")
    return " ".join(filter(None, [message.strip(), f"Tell us about the job: {page_link(client)}", stop + rest]))


def short_work(details):
    """Shorten what the customer wrote to one line for the job, without cutting a word in half."""
    line = " ".join(details.split())
    # Just the first sentence, if that says enough.
    first = re.split(r"(?<=[a-z0-9)])[.!?]\s", line, maxsplit=1)[0].rstrip(".!?")
    line = first if len(first) >= 10 else line.rstrip(".")
    if len(line) > SHORT_WORK:
        line = line[:SHORT_WORK - 3].rsplit(" ", 1)[0].rstrip(",;:-") + "..."
    return line[:1].upper() + line[1:]


def suits_text(days, time_of_day):
    """Say when suits the customer, like "Tue or Thu, mornings", or "" if they didn't choose."""
    picked = [day for day in DAYS if day in days]
    # Every day is the same as not minding.
    names = "" if len(picked) in (0, len(DAYS)) else " or ".join(filter(None, [", ".join(picked[:-1]), picked[-1]]))
    return ", ".join(filter(None, [names, TIMES.get(time_of_day, "")]))


def when_suits(request):
    """What to tell the tradesperson about when: always something, since a template can't have a blank."""
    if request.urgent:
        return "as soon as possible" + (f" ({request.suits})" if request.suits else "")
    return request.suits or "any time"


def who_and_where(job):
    """Who asked, and their postcode, so the tradesperson can see how far it is: "Mrs Jones, L1 0AH"."""
    last_line = (job.address or "").strip().splitlines()[-1:]
    return ", ".join([job.customer_name, *(line for line in last_line if POSTCODE_AT_END.fullmatch(line))])


def tell_owner(client, job, request, phone, photos=0):
    """Tell the owner about a new request, on WhatsApp if we can, otherwise by text."""
    label = job_label(job.number)
    pictures = f" ({photos} photo{'s' if photos > 1 else ''} on My page)" if photos else ""
    who, work = who_and_where(job), job.work + pictures
    text = (
        f"New job request from {who}: {work}. When: {when_suits(request)}. "
        f"Ring them on {phone}, or send BOOK {label} to Jack to book it in."
    )
    if settings.WHATSAPP_NUMBER and settings.WHATSAPP_REQUEST_TEMPLATE and whatsapp_alerts_on(client.id):
        try:
            message_sid = send_template(
                client.owner_mobile, settings.WHATSAPP_REQUEST_TEMPLATE,
                {"1": who, "2": work, "3": when_suits(request), "4": label},
            )
            # Like missed-call alerts: if WhatsApp doesn't deliver it, the text goes instead.
            save_pending_alert(message_sid, client.id, text)
            return
        except Exception as error:
            print(f"WhatsApp request alert failed: {type(error).__name__}", flush=True)
    try_send(client.owner_mobile, text, client.twilio_number)


def can_tell(client, job):
    """Return the customer's request if they can be texted about this job, or None.

    Only a customer who asked through the page, on a mobile, who hasn't replied STOP.
    """
    request = request_for_job(client.id, job.id)
    if request is None or not (job.customer_phone or "").startswith("+447") or is_opted_out(client.id, job.customer_phone):
        return None
    return request


def booked_text(client, jobs, moved=False):
    """The text that tells a customer when their visit is. jobs is more than one for repeat visits."""
    times = " and ".join(when(job.starts_at, job.ends_on) for job in jobs)
    what = "has moved your visit to" if moved else "is booked to see you"
    return (
        f"Hi {shown_name(jobs[0].customer_name)}, {client.business_name} {what} {times}. "
        "Reply if you need to change it. Reply STOP to opt out."
    )


def cant_do_text(client, job):
    """The text that tells a customer their job can't be done, or that their visit is off."""
    if job.starts_at:
        what = f"sorry, {client.business_name} has had to cancel your visit on {when(job.starts_at, job.ends_on)}. Reply to rearrange."
    else:
        what = f"sorry, {client.business_name} can't take on the job you asked about. Thanks for getting in touch."
    return f"Hi {shown_name(job.customer_name)}, {what} Reply STOP to opt out."


def text_booked(client, jobs):
    """Text the customer their visit times. Return True if it went."""
    request = can_tell(client, jobs[0])
    if request is None or not all(job.starts_at and job.status == "booked" for job in jobs):
        return False
    if not try_send(jobs[0].customer_phone, booked_text(client, jobs, moved=request.told_time is not None), client.twilio_number):
        return False
    for job in jobs:
        mark_request_told(job.id, job.starts_at)
    return True


def text_cant_do(client, job):
    """Text the customer that their job is off. Return True if it went."""
    if job.status != "cancelled" or can_tell(client, job) is None:
        return False
    if not try_send(job.customer_phone, cant_do_text(client, job), client.twilio_number):
        return False
    mark_request_told(job.id)
    return True


def turn_on(client_id):
    """Make sure a page being turned on has its address."""
    page_link(get_client(client_id))
