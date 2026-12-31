"""The tradesperson's own web pages, logged into from a one-time WhatsApp link."""

import json
from decimal import Decimal
import re
from urllib.parse import urlencode
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

import database
import expenses
import yearly
import settings
import ai
from ai import to_penny
from alerts import try_send, warn_bank_change
from database import (
    open_quotes,
    name_clash,
    accept_quote,
    get_client,
    get_quote,
    get_quote_lines,
    save_pending_alert,
    whatsapp_alerts_on,
    SWITCHES,
    set_switch,
    set_whatsapp_alerts,
    quotes_to_book,
    quotes_to_invoice,
    COOKIE_DAYS,
    booked_jobs,
    missed_calls_since,
    client_for_session,
    customers_for,
    get_customer,
    book_job,
    get_job,
    get_job_by_number,
    save_job,
    can_delete_job,
    add_job_photo,
    delete_job_photo,
    get_job_photo,
    job_photo_ids,
    delete_customer,
    delete_quote,
    delete_job,
    quotes_for_job,
    update_job,
    get_invoice,
    save_customer_details,
    save_customer_notes,
    end_web_session,
    everything_for,
    get_business_details,
    upcoming_numbers,
    get_prices,
    set_price,
    delete_price,
    set_markup,
    save_business_details,
    set_logo,
    now_utc,
    start_web_session,
    unpaid_invoices,
    use_login_link,
)
from details_form import check_details
from diary import NO_TIME, calendar_days, day_name, days_late, due_day, open_job_groups, start_time, to_uk, uk_now, week_days, when
from export import XLSX, make_bundle, make_export
from logos import MAX_UPLOAD_BYTES, clean_logo
import photos as job_photos
from icons import icon
from models import Quote
from pdfs import DEFAULT_ACCENT, DEFAULT_HEADER, make_invoice_pdf, make_quote_pdf
from plans import plan_includes
from sms import send_template
import deposits
import visit_requests
import whatsapp
from quotes import (
    deposit_asked,
    deposit_paid,
    left_to_pay,
    shown_name,
    invoice_label, job_label, link_is_valid, money, quote_label, read_number, read_price_line, signed_link,
    uk_phone,
    shown_address, short_address, tidy_address, to_pence,
)

router = APIRouter()
# Found next to this file, whichever folder the server is started from.
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
# Every page can draw the same icons: {{ icon("phone") }}.
templates.env.globals["icon"] = icon


def pdf_link(file, name):
    """Return the address of the viewer for one of our PDFs, like /view?file=/my/invoices/3.pdf."""
    return "/view?" + urlencode({"file": file, "name": name})


templates.env.globals["pdf_link"] = pdf_link
templates.env.filters["shown"] = shown_name
templates.env.globals["quote_label"] = quote_label
# So every page works out deposits, and what's left to pay, the same way.
templates.env.globals.update(deposit_asked=deposit_asked, deposit_paid=deposit_paid, left_to_pay=left_to_pay)
templates.env.globals["invoice_label"] = invoice_label
# Messages after a button that say something went wrong. They stay on screen until closed.
PROBLEM_FLASHES = frozenset({
    "need_name", "bad_phone", "same_name", "job_limit", "cost_bad", "no_price", "quote_failed", "quote_limit", "no_mobile",
    "not_sent", "customer_not_told", "deposit_bad", "deposit_kept", "invoice_no_mobile", "reminded_recently", "no_address", "no_details", "nothing", "bad_day", "has_invoices", "photo_bad", "photos_full",
    "accountant_failed", "no_room", "no_names", "receipt_bad", "reminder_failed",
})
templates.env.globals["PROBLEM_FLASHES"] = PROBLEM_FLASHES

COOKIE = "session"


def page(request, name, status_code=200, **values):
    """Return one of the HTML templates, filled in with values."""
    values.setdefault("flash", flash_for(request))
    return templates.TemplateResponse(request, name, values, status_code=status_code)


def flash_for(request):
    """Return the green bar after a button was tapped, like "J4 marked done.", or None.

    Only a word and a number come in the address, never a name, so nothing personal
    ends up in web addresses or logs.
    """
    did, number = request.query_params.get("did"), request.query_params.get("n", "")
    number = int(number) if number.isdigit() else 0
    return {
        "done": f"{job_label(number)} marked done.",
        "paid": f"{invoice_label(number)} marked as paid.",
        "cancelled": f"{job_label(number)} cancelled.",
        "saved": f"{job_label(number)} saved.",
        "deleted": f"{job_label(number)} deleted.",
        "quote_deleted": "Quote deleted.",
        "photos_added": f"{number} photo{'' if number == 1 else 's'} added.",
        "photo_deleted": "Photo deleted.",
        "expense_deleted": "Expense deleted.",
        "accountant_link": "Your link is ready. Send it to your accountant below.",
        "accountant_off": "That link is off. It won't open any more.",
        "accountant_gone": "Done. Your accountant can't see your records any more.",
        "accountant_failed": "There's nothing to share for those dates yet, or links aren't working right now.",
        "yearly_saved": "Yearly reminder saved. Jack will ask you about a month before it's due.",
        "yearly_off": "No yearly reminder for this job.",
        "photo_bad": "That photo didn't work. Try a JPG or PNG from your camera.",
        "photos_full": f"A job can have {job_photos.MAX_PER_JOB} photos. Delete one to add another.",
        "customer_deleted": "Customer deleted, with their jobs and quotes.",
        "has_invoices": "They have invoices or a deposit paid, which you need to keep for your records, so they can't be deleted.",
        "details": "Your details are saved.",
        "clients_added": f"{number} client{'' if number == 1 else 's'} added. Send each one their link below.",
        "no_room": "That's more clients than you have room for, so none were added.",
        "no_names": "Type at least one name.",
        "receipt_saved": "Saved, and marked as checked.",
        "receipt_bad": "Nothing was saved. It needs a real date and a total like 42.50, and the VAT has to be less than the total.",
        "receipt_deleted": "Receipt deleted.",
        "reminder_sent": "Reminder sent.",
        "reminder_failed": "That reminder didn't send. Try giving them a ring.",
        "new_link": "New link made. The old one has stopped working.",
        "client_deleted": "Client deleted, with their receipts.",
        "firm_saved": "Saved.",
        "firm_added": "Accountant added. Now tell them how to log in.",
        "firm_paused": "Paused. They're logged out, and their clients can't send receipts.",
        "firm_on": "Turned back on. They can log in again.",
        "firm_deleted": "Accountant deleted.",
        "logo": "Your logo is saved.",
        "logo_removed": "Your logo is removed.",
        "alerts_on": "Missed-call alerts will come on WhatsApp.",
        "alerts_off": "Missed-call alerts will come by text.",
        "reminders_on": "Customers will get a reminder the day before their job.",
        "reminders_off": "Day-before reminders to customers are off.",
        "text_back_on": "Callers you miss will get a text back again.",
        "text_back_off": "Text-back is paused. You'll still hear about missed calls.",
        "nudges_on": "Jack will ask you about chasing quotes nobody's answered.",
        "nudges_off": "Jack won't ask about chasing quotes.",
        "reviews_on": "Customers who said yes will be asked for a review.",
        "reviews_off": "Review requests are off.",
        "chasing_on": "Jack will text one reminder when an invoice is a week overdue.",
        "chasing_off": "Jack won't chase invoices by himself. You can still tap Send reminder.",
        "requests_on": "Your request page is on. Share the link below.",
        "requests_off": "Your request page is off.",
        "request_link_on": "Missed callers will get the link to your request page.",
        "request_link_off": "The link won't be in your missed-call texts.",
        "customer_told": "Texted the customer.",
        "customer_not_told": "That text didn't go through, or they've replied STOP. Best to give them a ring.",
        "deposit_asked": "The quote now asks for that deposit.",
        "deposit_paid": "Deposit recorded. It'll come off the invoice.",
        "deposit_off": "Deposit taken off.",
        "deposit_bad": "That deposit doesn't work: it needs to be an amount like 50 or 20%, and less than the price.",
        "deposit_kept": "A deposit's been paid on this, which you need to keep for your records. Take the deposit off first if it's wrong.",
        "price": "Price saved.",
        "added": f"{number} price{'' if number == 1 else 's'} saved.",
        "price_deleted": "Price deleted.",
        "markup": "Markup saved.",
        "drafted": "Quote started. Add or check the costs, then tap Finish quote.",
        "cost_added": "Cost added.",
        "need_name": "Say who it's for and what the job is.",
        "bad_phone": "That doesn't look like a UK phone number, like 07700 900123.",
        "same_name": "You already have a customer with that name but a different phone or address. If it's someone "
                     "else, add something to tell them apart, like Mrs Jones (Bootle). If it's the same person, "
                     "change their details on their page first.",
        "job_limit": "That's the most jobs for one day. Try again tomorrow.",
        "job_added": f"{job_label(number)} saved. Book it in below when you know the day.",
        "job_booked": f"{job_label(number)} saved and booked in.",
        "bad_day": "That day or time doesn't look right. Nothing was saved.",
        "cost_removed": "Cost removed.",
        "work_saved": "Saved.",
        "cost_bad": "Type what it's for and an amount, like: Labour, 90.",
        "no_price": "Add a cost first. A quote needs a price before it's final.",
        "quote_failed": "Sorry, I couldn't work out a quote from that. Say the work and the price, like: Bathroom refit, 3 days, 650 materials.",
        "quote_limit": "That's the most quotes for one day. Try again tomorrow.",
        "final": "Quote finished. Send it to the customer, or make the invoice when the job's done.",
        "sent": f"{quote_label(number)} texted to the customer. Jack will tell you if they accept.",
        "no_mobile": "Add their mobile under Phone and address, then tap Send again.",
        "not_sent": "That text didn't go through, or they've replied STOP. Forward the PDF yourself.",
        "invoiced": f"{invoice_label(number)} made. Tap Send invoice to text it to them.",
        "invoice_sent": f"{invoice_label(number)} texted to the customer.",
        "reminded": f"Reminder about {invoice_label(number)} texted to the customer.",
        "reminded_recently": "They had a reminder in the last week. Best to give them a ring.",
        "invoice_no_mobile": "Add their mobile under Phone and address on their page, then try again.",
        "no_address": "Add their address under Phone and address, then tap Make invoice again.",
        "no_details": "Your invoice details aren't set up yet. Fill them in on Settings first.",
        "undone": "Undone.",
        "nothing": "There was nothing to undo.",
    }.get(did)


def logged_out(request):
    """The page anyone sees who isn't logged in."""
    return page(
        request, "message.html", status_code=401,
        heading="Log in from WhatsApp",
        text="Message Jack on WhatsApp and tap My page. Jack will send you a link to log in.",
    )


def customer_quote(request, quote_id, expires, sig):
    """Return the customer's quote, its client and details, or None if the link isn't right."""
    if not link_is_valid("customer", quote_id, expires, sig, now_utc()):
        return None
    quote = get_quote(quote_id)
    client = get_client(quote.client_id) if quote else None
    # A paused client's quotes can't be accepted, and drafts were never sent.
    if client is None or not client.active or quote.status != "final":
        return None
    return quote, client


def quote_page(request, quote, client):
    """The customer's quote page."""
    details = get_business_details(client.id)
    return page(
        request, "customer_quote.html", quote=quote, business_name=client.business_name,
        label=quote_label(quote.number), lines=get_quote_lines(quote.id), total=money(quote.total_pence),
        pdf_link=signed_link("quote", quote.id, now_utc()), contact=details.contact if details else "",
        # Only ask about a review if the business has somewhere to leave one.
        asks_for_reviews=bool(details and details.review_link),
        yearly_what=yearly_question(quote, client), money=money,
        bank_details=details.bank_details if details and deposit_asked(quote) else "",
    )


def yearly_question(quote, client):
    """Return what a quote's yearly job is called, like "gas safety check", if the customer can be
    asked about a reminder for it, or "" if not.

    Pro Plus only, and only for a job that comes round every year: spotted from the quote's
    words, or a job the tradesperson already marked as yearly.
    """
    if not plan_includes(client.plan, "plus"):
        return ""
    check = database.yearly_for_job(client.id, quote.job_id) if quote.job_id else None
    if check is not None:
        return check.what
    words = " ".join([quote.title, *get_quote_lines(quote.id)])
    kind = yearly.kind_for(words)
    return yearly.KINDS[kind] if kind else ""


def link_gone(request):
    """What a customer sees when their quote link is old or wrong."""
    return page(
        request, "message.html", status_code=403, heading="This link has expired",
        text="Please ask the tradesperson who sent it for a new one.",
    )


@router.get("/q/{quote_id}", response_class=HTMLResponse)
def see_quote(request: Request, quote_id: int, expires: int = 0, sig: str = ""):
    found = customer_quote(request, quote_id, expires, sig)
    return quote_page(request, *found) if found else link_gone(request)


@router.post("/q/{quote_id}", response_class=HTMLResponse)
def accept(request: Request, quote_id: int, expires: int = 0, sig: str = "", review_ok: str = Form(""),
           yearly_ok: str = Form("")):
    found = customer_quote(request, quote_id, expires, sig)
    if not found:
        return link_gone(request)
    quote, client = found
    # A yearly tick only counts if the box was really shown to them.
    yearly_ok = yearly_ok == "yes" and bool(yearly_question(quote, client))
    # Only the first press tells the tradesperson, however many times it's pressed.
    if accept_quote(quote.id, review_ok=review_ok == "yes", yearly_ok=yearly_ok):
        tell_owner_accepted(client, quote)
    return quote_page(request, get_quote(quote.id), client)


def tell_owner_accepted(client, quote):
    """Tell the owner a customer accepted, on WhatsApp if we can, otherwise by text."""
    label, total = quote_label(quote.number), money(quote.total_pence)
    text = f"Good news: {quote.customer_name} accepted quote {label} for {total}. Send BOOK {label} to Jack to book it in."
    if deposit_asked(quote):
        text += f" They've been asked for the {money(deposit_asked(quote))} deposit: send DEPOSIT {label} PAID when it arrives."
    phone = whatsapp.customer_mobile(quote) or whatsapp.saved_phone(client.id, quote.customer_name)
    if phone:
        text += f" Their number: {whatsapp.spaced_phone(phone)}"
    if settings.WHATSAPP_NUMBER and settings.WHATSAPP_ACCEPTED_TEMPLATE and whatsapp_alerts_on(client.id):
        try:
            message_sid = send_template(
                client.owner_mobile, settings.WHATSAPP_ACCEPTED_TEMPLATE,
                {"1": quote.customer_name, "2": label, "3": total},
            )
            # Like missed-call alerts: if WhatsApp doesn't deliver it, the text goes instead.
            save_pending_alert(message_sid, client.id, text)
            return
        except Exception as error:
            print(f"WhatsApp accepted alert failed: {type(error).__name__}", flush=True)
    try_send(client.owner_mobile, text, client.twilio_number)


@router.get("/login/{token}", response_class=HTMLResponse)
def login_page(request: Request, token: str):
    # Only shows a button. Opening the link mustn't log in, or a link preview could use it up.
    return page(request, "login.html")


@router.post("/login/{token}")
def log_in(request: Request, token: str):
    client_id = use_login_link(token)
    if client_id is None:
        return page(
            request, "message.html", status_code=403,
            heading="That link has expired",
            text="Login links work once, for 15 minutes. Tap My page on WhatsApp for a new one.",
        )
    # 303 tells the browser to open /me next, so a refresh won't send the form again.
    response = RedirectResponse("/me", status_code=303)
    response.set_cookie(
        COOKIE,
        start_web_session(client_id),
        max_age=COOKIE_DAYS * 24 * 60 * 60,
        # httponly: page scripts can't read it. secure: only sent over https.
        # samesite: other websites can't send it with their own forms.
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


# What a phone needs to put My page on the home screen like an app: its name, icon and colours.
APP_MANIFEST = {
    "id": "/me",
    "name": "Ask Jack",
    "short_name": "Ask Jack",
    "start_url": "/me",
    "scope": "/",
    "display": "standalone",
    "background_color": "#F8FAFC",
    "theme_color": "#0F1B2D",
    "icons": [
        {"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}


@router.get("/manifest.webmanifest")
def app_manifest():
    return JSONResponse(APP_MANIFEST, media_type="application/manifest+json")


@router.get("/me", response_class=HTMLResponse)
def me(request: Request):
    """The Today page: today's jobs, the money that matters, and what needs doing. The rest is in the tabs."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    now = uk_now(now_utc())
    today = now.date()
    week = calendar_days(booked_jobs(client.id, now_utc()), today)
    figures = money_figures(client)
    to_finish, _, _ = open_job_groups([job for job in figures["jobs"] if job.status in JOB_GROUPS["open"][1]], today)
    # Each job once, on the first day it shows: a three-day job isn't listed three times.
    upcoming, seen = [], {job.id for _, job in week[0][1]}
    for day, jobs in week[1:]:
        new = [(at, job) for at, job in jobs if job.id not in seen]
        seen.update(job.id for _, job in new)
        if new:
            upcoming.append((day, new))
    return page(
        request, "me.html", client=client, today=today, todays=week[0][1], upcoming=upcoming, tab="today",
        missed=missed_calls(client, now), withheld=is_withheld,
        hello="Morning" if now.hour < 12 else "Afternoon" if now.hour < 17 else "Evening",
        figures=figures, money=money, to_finish=to_finish,
        # The same quotes as Money's Quotes list, but only the ones a customer has.
        waiting=[(quote, days_ago(quote.sent_at, today)) for quote in database.open_quotes(client.id) if quote.sent_at],
        to_book=[(quote, book_link(client, quote)) for quote in quotes_to_book(client.id)],
        requests=[(request_, job, visit_requests.when_suits(request_)) for request_, job in database.new_requests(client.id)],
        quote_label=quote_label, day_name=day_name, long_day=lambda day: f"{day:%A} {day.day} {day:%B}",
    )


def days_ago(moment, today):
    """Return how long ago a time was, in UK days: "today", "yesterday" or "5 days ago"."""
    days = (today - to_uk(moment).date()).days
    return "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"


def is_withheld(caller):
    """True for a caller who hid their number: Twilio sends "anonymous", or +266696687 (ANONYMOUS on a keypad)."""
    return not caller.startswith("+") or caller == "+266696687"


def missed_calls(client, now):
    """Return the last 24 hours' missed calls for Today, each with the customer's name if we know the number."""
    names = {customer["phone"]: customer["name"] for customer in customers_for(client.id) if customer["phone"]}
    calls = missed_calls_since(client.id, now_utc() - timedelta(hours=24))
    for call in calls:
        call["name"] = names.get(call["caller"])
        at = to_uk(call["last"])
        call["when"] = at.strftime("%-I:%M%p").lower() if at.date() == now.date() else f"Yesterday {at.strftime('%-I:%M%p').lower()}"
    return calls


def money_figures(client):
    """Return the money numbers for Today and Money, worked out one way so both pages always agree.

    Overdue means past the due date printed on the invoice. Each unpaid invoice gets its
    due date and how many days late it is, so every page shows the same.
    """
    days_to_pay = payment_days(client)
    now = now_utc()
    unpaid = unpaid_invoices(client.id)
    for invoice in unpaid:
        invoice["due"] = due_day(invoice["time"], days_to_pay)
        invoice["days_late"] = days_late(invoice["time"], days_to_pay, now)
    overdue = [invoice for invoice in unpaid if invoice["days_late"] > 0]
    # This month in UK time, so payments on the 1st just after midnight count.
    this_month = uk_now(now).strftime("%Y-%m")
    data = everything_for(client.id)
    invoices = data["invoices"]

    def is_this_month(moment):
        return moment is not None and to_uk(moment).strftime("%Y-%m") == this_month

    # Each payment counts in the month it arrived: deposits, then the rest when the invoice is paid.
    deposits_in = [quote for quote in data["quotes"] if quote.deposit_paid_at]
    return {
        "days_to_pay": days_to_pay,
        "unpaid": unpaid,
        "overdue": overdue,
        "owed_pence": sum(invoice["owed_pence"] for invoice in unpaid),
        "overdue_pence": sum(invoice["owed_pence"] for invoice in overdue),
        "paid_this_month_pence": sum(left_to_pay(quote) for invoice, quote in invoices if is_this_month(invoice.paid_at))
        + sum(quote.deposit_pence for quote in deposits_in if is_this_month(quote.deposit_paid_at)),
        "deposits_in": deposits_in,
        "deposits_waiting": database.deposits_waiting(client.id),
        "invoiced_this_month_pence": sum(
            quote.total_pence for invoice, quote in invoices if to_uk(invoice.time).strftime("%Y-%m") == this_month
        ),
        "invoices": invoices,
        "jobs": data["jobs"],
    }


def book_link(client, quote):
    """Where to book an accepted quote in: its job's page, or else the customer's page."""
    if quote.job_id:
        job = get_job(quote.job_id)
        if job and job.number:
            return f"/jobs/{job.number}"
    customer_id = customer_id_for(client, quote.customer_name)
    return f"/customers/{customer_id}" if customer_id else f"/quote/{quote.number}"


# How far the calendar goes back or forward, in weeks.
CALENDAR_WEEKS = 52


def week_range(first, last):
    """Return the days a week covers, like "7 – 13 Dec 2026" or "28 Dec 2026 – 3 Jan 2027"."""
    if (first.year, first.month) == (last.year, last.month):
        return f"{first.day} – {last.day} {last:%b %Y}"
    if first.year == last.year:
        return f"{first.day} {first:%b} – {last.day} {last:%b %Y}"
    return f"{first.day} {first:%b %Y} – {last.day} {last:%b %Y}"


def uk_day_name(day):
    """Return "Mon 9 Nov" for a date, or for a time from the database, which is in UTC."""
    return day_name(to_uk(day) if isinstance(day, datetime) else day)


def calendar_label(at, job, day):
    """Return what goes above a job on a Calendar day: its start time and how long it runs, or that it carries on."""
    start = to_uk(job.starts_at).date()
    if start != day:
        return "Carries on"
    parts = [at] if at else []
    if job.ends_on and job.ends_on != start:
        parts.append(f"until {day_name(job.ends_on)}")
    label = " · ".join(parts)
    return label[:1].upper() + label[1:]


@router.get("/calendar", response_class=HTMLResponse)
def calendar_page(request: Request, week: int = 0):
    """Seven days from today with every booked job on its days. week moves it a week back or forward."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    week = max(-CALENDAR_WEEKS, min(CALENDAR_WEEKS, week))
    today = uk_now(now_utc()).date()
    first = today + timedelta(weeks=week)
    since = datetime.combine(first, time(0), tzinfo=timezone.utc)
    days = calendar_days(booked_jobs(client.id, since), first)
    jobs = everything_for(client.id)["jobs"]
    days = [(day, [(calendar_label(at, job, day), job) for at, job in todays]) for day, todays in days]
    return page(
        request, "calendar.html", client=client, tab="calendar", days=days, week=week, today=today,
        first=first, last=first + timedelta(days=6), day_name=uk_day_name, week_range=week_range(first, first + timedelta(days=6)),
        not_booked=open_job_groups([job for job in jobs if job.status in JOB_GROUPS["open"][1]], today)[2],
        when=when,
        booked_count=len({job.id for _, todays in days for _, job in todays}),
    )


def payment_days(client):
    """Return how many days this client gives customers to pay."""
    details = get_business_details(client.id)
    return details.payment_days if details else 14


def logged_in_client(request):
    """Return the client this browser is logged in as, or None."""
    return client_for_session(request.cookies.get(COOKIE))


@router.get("/customers", response_class=HTMLResponse)
def customers(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    everyone = customers_for(client.id)
    return page(
        request, "customers.html", client=client, customers=everyone, tab="customers", money=money, short_date=short_date,
        more=customer_extras(everyone, money_figures(client)),
    )


def customer_extras(everyone, figures):
    """Return what each customer owes and when they were last visited, by customer ID.

    A visit is the day a job was finished, or the day it was booked for once that's come. This is
    worked out for showing only: Jack's own "last seen" also counts quotes and enquiries.
    """
    today = uk_now(now_utc()).date()
    visits, owed, overdue = {}, {}, {}
    for job in figures["jobs"]:
        moment = job.done_at or job.starts_at
        if moment and job.status != "cancelled" and (day := to_uk(moment).date()) <= today:
            key = database.name_key(job.customer_name)
            visits[key] = max(day, visits.get(key, day))
    for invoice in figures["unpaid"]:
        key = database.name_key(invoice["customer_name"])
        owed[key] = owed.get(key, 0) + invoice["owed_pence"]
        if invoice["days_late"] > 0:
            overdue[key] = overdue.get(key, 0) + invoice["owed_pence"]
    extras = {}
    for customer in everyone:
        key = database.name_key(customer["name"])
        extras[customer["id"]] = {
            "last_visit": visits.get(key), "owed_pence": owed.get(key, 0),
            "overdue": key in overdue, "overdue_pence": overdue.get(key, 0),
        }
    return extras


def payments_from(customer):
    """Return what this customer has paid, newest first: each deposit, then the rest when its invoice was paid."""
    payments = [
        {"what": invoice_label(invoice.number), "pence": left_to_pay(quote), "at": invoice.paid_at}
        for invoice, quote in customer["invoice_list"] if invoice.paid_at
    ] + [
        {"what": f"Deposit, {quote.title}", "pence": quote.deposit_pence, "at": quote.deposit_paid_at}
        for quote in customer["quote_list"] if quote.deposit_paid_at
    ]
    return sorted(payments, key=lambda payment: payment["at"], reverse=True)


# Long enough for gate codes and parking, short enough to stay a note.
NOTES_MAX = 2000


def pretty_phone(phone):
    """Return a UK number the way people write it, like +447700900123 -> 07700 900123.

    Anything that isn't a +44 number comes back as it is.
    """
    if not phone or not phone.startswith("+44") or len(phone) != 13:
        return phone or ""
    number = "0" + phone[3:]
    if number.startswith("02"):  # London, Cardiff, Belfast: 020 7946 0018
        return f"{number[:3]} {number[3:7]} {number[7:]}"
    if number.startswith(("011", "03")) or (number.startswith("01") and number[3] == "1"):  # 0151 496 0000
        return f"{number[:4]} {number[4:7]} {number[7:]}"
    return f"{number[:5]} {number[5:]}"  # mobiles and most landlines: 07700 900123, 01632 960000


templates.env.filters["phone"] = pretty_phone
# How an address looks on a page: all of it, or the first line and the postcode.
templates.env.filters["tidy_shown"] = lambda address: ", ".join(shown_address(address))
# \u00a0 is a space that a line can't break at, so a postcode is never split in two.
templates.env.filters["short_address"] = lambda address: re.sub(r" (?=\d[A-Z]{2}$)", "\u00a0", short_address(address))


@router.get("/customers/{customer_id}", response_class=HTMLResponse)
def customer_page(request: Request, customer_id: int, saved: str = "", problem: str = ""):
    """One customer: their details, notes, and every job, quote and invoice."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    customer = get_customer(client.id, customer_id)
    if customer is None:
        return page(request, "message.html", status_code=404, client=client,
                    heading="Customer not found", text="They may have been removed.",
                        link=("/customers", "See all customers"))
    # Overdue and due dates the same way as on Money and the PDF.
    figures = money_figures(client)
    late = {invoice["id"]: invoice["days_late"] for invoice in figures["overdue"]}
    return page(
        request, "customer.html", client=client, customer=customer, tab="customers",
        saved=saved, problem=problem, money=money, quote_label=quote_label, late=late,
        about=customer_extras([customer], figures)[customer_id], payments=payments_from(customer),
        invoice_label=invoice_label, day_name=lambda moment: day_name(to_uk(moment)),
        short_date=lambda day: short_date(to_uk(day) if isinstance(day, datetime) else day),
        due=lambda invoice: short_date(due_day(invoice.time, figures["days_to_pay"])),
    )


@router.post("/customers/{customer_id}/notes")
def customer_notes(request: Request, customer_id: int, notes: str = Form("")):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    save_customer_notes(client.id, customer_id, notes.strip()[:NOTES_MAX])
    return RedirectResponse(f"/customers/{customer_id}?saved=notes", status_code=303)


@router.post("/customers/{customer_id}/details")
def customer_details(request: Request, customer_id: int, phone: str = Form(""), address: str = Form("")):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    number = uk_phone(phone)
    if number is None:
        return RedirectResponse(f"/customers/{customer_id}?problem=phone", status_code=303)
    # Blank lines dropped, so the address is the same shape as one sent on WhatsApp.
    save_customer_details(client.id, customer_id, number or None, tidy_address(address) or None)
    return RedirectResponse(f"/customers/{customer_id}?saved=details", status_code=303)


# Quotes and invoices from a customer's page. Each does the same as its WhatsApp command,
# so the checks, the texts and UNDO all work the same way.

def make_quote(client, customer_name, words, job=None):
    """Make a draft quote for a customer from the work and price in their own words.

    Return (its number, None), or (None, what went wrong for the green bar).
    """
    if not words.strip():
        return None, "quote_failed"
    if whatsapp.count_quotes_today(client.id) >= whatsapp.MAX_QUOTES_PER_DAY:
        whatsapp.alert_james(client, "hit the daily quote limit.")
        return None, "quote_limit"
    text = f"{customer_name}: {words.strip()[:2000]}"
    quote = whatsapp.parse_quote(text) or whatsapp.read_quote(
        text, prices=whatsapp.get_prices(client.id), markup_percent=client.markup_percent
    )
    if quote is None:
        return None, "quote_failed"
    # Always this customer, so the quote shows on their page whatever the AI made of the name.
    quote["customer_name"] = customer_name
    quote_id = whatsapp.save_quote(client.id, **quote, job_id=job.id if job else None)
    return get_quote(quote_id).number, None


@router.post("/customers/{customer_id}/quote")
def customer_new_quote(request: Request, customer_id: int, job: str = Form("")):
    """Make a draft quote for this customer from the work and price, in their own words."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    customer = get_customer(client.id, customer_id)
    if customer is None:
        return back_to(f"/customers/{customer_id}", "quote_failed")
    number, problem = make_quote(client, customer["name"], job)
    if problem:
        return back_to(f"/customers/{customer_id}", problem)
    return back_to(f"/quote/{number}", "drafted", number)


@router.get("/new/invoice", response_class=HTMLResponse)
def new_invoice_page(request: Request):
    """Create invoice: the final quotes with no invoice yet, accepted ones first, each a tap from an invoice.

    An invoice is always made from a final quote, so the price and the work match what the customer agreed.
    """
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    ids = {database.name_key(customer["name"]): customer["id"] for customer in customers_for(client.id)}
    ready = [(quote, ids.get(database.name_key(quote.customer_name))) for quote in quotes_to_invoice(client.id)]
    return page(
        request, "new_invoice.html", client=client, tab="money", ready=ready, money=money, quote_label=quote_label,
        day_name=lambda moment: day_name(to_uk(moment)),
    )


# Starting a quote or a job from the web, from Today's shortcuts or a customer's or job's page.

NAME_MAX = 80


def known_customer(client, customer_id):
    """Return this client's customer with this id, or None. Ids from the address are checked here."""
    return get_customer(client.id, customer_id) if customer_id else None


@router.get("/new/quote", response_class=HTMLResponse)
def new_quote_page(request: Request, customer: int = 0, job: int = 0):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    their_job = get_job_by_number(client.id, job) if job else None
    who = known_customer(client, customer)
    name = who["name"] if who else their_job.customer_name if their_job else ""
    return page(request, "new_quote.html", client=client, tab="today", customers=customers_for(client.id),
                who_for=name, job=their_job)


@router.post("/new/quote")
def new_quote(request: Request, customer_name: str = Form(""), words: str = Form(""), job: int = Form(0)):
    """Make a draft quote, for a logged job if there is one, then open it to add the costs."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    their_job = get_job_by_number(client.id, job) if job else None
    # A quote for a job is always for that job's customer.
    name = their_job.customer_name if their_job else " ".join(customer_name.split())[:NAME_MAX]
    if not name:
        return back_to("/new/quote", "need_name")
    number, problem = make_quote(client, name, words, their_job)
    if problem:
        return back_to("/new/quote", problem)
    return back_to(f"/quote/{number}", "drafted", number)


@router.get("/new/job", response_class=HTMLResponse)
def new_job_page(request: Request, customer: int = 0, new: str = "", day: str = ""):
    """The New job form. From + then New customer it's the same form, headed New customer:
    a customer is added with their first job. day fills in the date, from a free day on the Calendar."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    who = known_customer(client, customer)
    adding = new == "customer" and who is None
    try:
        day = date.fromisoformat(day).isoformat()
    except ValueError:
        day = ""
    return page(request, "new_job.html", client=client, tab="customers" if adding or who else "calendar",
                customers=customers_for(client.id), who=who, adding=adding, day=day)


@router.post("/new/job")
def new_job(request: Request, customer_name: str = Form(""), work: str = Form(""), phone: str = Form(""),
            address: str = Form(""), day: str = Form(""), at: str = Form("")):
    """Log a new job, the same as LOG on WhatsApp but typed into boxes, so no AI is needed.

    With a day (and maybe a time) it's booked in straight away, the same as on the job's own page.
    """
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    name = " ".join(customer_name.split())[:NAME_MAX]
    work = " ".join(work.split())[:200]
    if not name or not work:
        return back_to("/new/job", "need_name")
    number = uk_phone(phone)
    if number is None:
        return back_to("/new/job", "bad_phone")
    booking = read_booking_fields(day, at, "")
    if booking is None:
        return back_to("/new/job", "bad_day")
    if whatsapp.too_many_jobs(client):
        return back_to("/new/job", "job_limit")
    # Two people with one name would become one customer, and texts could go to the wrong one.
    if name_clash(client.id, name, number, tidy_address(address)):
        return back_to("/new/job", "same_name")
    job_id = save_job(client.id, name, work, number or None, tidy_address(address) or None)
    starts_at, ends_on = booking
    if starts_at:
        book_job(job_id, starts_at, ends_on)
    job_number = get_job(job_id).number
    return back_to(f"/jobs/{job_number}", "job_booked" if starts_at else "job_added", job_number)


def customers_quote(client, customer_id, number):
    """Return this customer and one of their quotes by number, or (None, None)."""
    customer = get_customer(client.id, customer_id)
    if customer is None:
        return None, None
    # Only one of this customer's own quotes, so nobody can reach another's.
    quote = next((quote for quote in customer["quote_list"] if quote.number == number), None)
    return (customer, quote) if quote else (None, None)


@router.post("/customers/{customer_id}/quotes/{number}/final")
def customer_quote_final(request: Request, customer_id: int, number: int):
    """The Make final button: the same as sending FINAL Q3."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    customer, quote = customers_quote(client, customer_id, number)
    if quote is not None and quote.total_pence == 0:
        return back_to(f"/customers/{customer_id}", "no_price")
    if quote is not None and quote.status == "draft":
        whatsapp.final_reply(client, quote_label(number))
    return back_to(f"/customers/{customer_id}", "final", number)


@router.post("/customers/{customer_id}/quotes/{number}/send")
def customer_quote_send(request: Request, customer_id: int, number: int):
    """The Send to customer button: texts them a link to the quote, like SEND Q3."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    back = f"/customers/{customer_id}"
    customer, quote = customers_quote(client, customer_id, number)
    if quote is None or quote.status != "final":
        return back_to(back, "not_sent")
    phone = whatsapp.customer_mobile(quote) or whatsapp.uk_mobile(customer["phone"] or "", customer["phone"] or "")
    if phone is None:
        return back_to(back, "no_mobile")
    reply = whatsapp.send_quote_to(client, quote, phone)
    return back_to(back, "sent" if reply.text.startswith("Sent") else "not_sent", number)


@router.post("/customers/{customer_id}/quotes/{number}/invoice")
def customer_quote_invoice(request: Request, customer_id: int, number: int):
    """The Make invoice button: the same as INVOICE Q3, with the address from their details."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    back = f"/customers/{customer_id}"
    customer, quote = customers_quote(client, customer_id, number)
    if quote is None or quote.status != "final":
        return back_to(back, "none")
    if get_business_details(client.id) is None:
        return back_to(back, "no_details")
    job = whatsapp.get_job(quote.job_id) if quote.job_id else None
    address = customer["address"] or (job.address if job else "") or ""
    if not address:
        return back_to(back, "no_address")
    whatsapp.invoice_for(client, quote, address)
    invoice = whatsapp.get_invoice_for_quote(quote.id)
    return back_to(back, "invoiced", invoice.number if invoice else 0)


# One quote's own page: change the work, add and remove costs, and make it final.

COST_KINDS = ("labour", "materials", "other")
COST_NAME_MAX = 80
COST_MAX_PENCE = 10_000_000


def editable_quote(client, number):
    """Return this client's quote with this number, if it can still change. Invoiced ones can't."""
    quote = whatsapp.get_quote_by_number(client.id, number)
    if quote is None or whatsapp.get_invoice_for_quote(quote.id) is not None:
        return None
    return quote


def quote_costs(quote):
    """Return the costs that make up a quote's price.

    A price given in one go, like "1250", becomes one cost, so adding another keeps it.
    """
    if quote.breakdown:
        return json.loads(quote.breakdown)
    if quote.total_pence:
        return [{"item": "Price as quoted", "quantity": "", "unit_pence": None, "pence": quote.total_pence}]
    return []


def save_quote_changes(client, quote, what, title=None, lines=None, costs=None):
    """Save a change to a quote from its page, so UNDO can put it back. It's a draft again after."""
    whatsapp.remember(client, what, ("quote", quote.id, ["title", "total_pence", "status", "breakdown"]))
    costs = quote_costs(quote) if costs is None else costs
    whatsapp.update_quote(
        quote.id, quote.customer_name, quote.title if title is None else title, quote.job_code,
        sum(part["pence"] for part in costs), get_quote_lines(quote.id) if lines is None else lines, costs,
    )


def customer_id_for(client, name):
    """Return the id of this client's customer with this name, for the back link, or None."""
    key = database.name_key(name)
    return next((customer["id"] for customer in customers_for(client.id) if database.name_key(customer["name"]) == key), None)


@router.get("/quote/{number}", response_class=HTMLResponse)
def quote_edit_page(request: Request, number: int):
    """One quote: its work and costs, to change before it's final."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return page(request, "message.html", status_code=404, client=client, heading="Quote not found",
                    text="It may have been invoiced already. Invoiced quotes can't change.",
                    link=("/money?show=quotes", "See open quotes"))
    return page(
        request, "quote_edit.html", client=client, quote=quote, tab="customers", label=quote_label(number),
        costs=quote_costs(quote), lines=get_quote_lines(quote.id), money=money, prices=get_prices(client.id),
        customer_id=customer_id_for(client, quote.customer_name),
    )


@router.post("/quote/{number}/costs")
def quote_add_cost(request: Request, number: int, item: str = Form(""), amount: str = Form(""),
                   kind: str = Form("labour"), saved: str = Form(""), quantity: str = Form("1")):
    """Add one cost: one of their saved prices times a quantity, or one they type,
    like "Labour, 90" or "Tap, 45" as materials, which get the markup."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return back_to("/me", "none")
    back = f"/quote/{number}"
    if saved:
        # The price comes from their own saved list, never from the form.
        unit = dict(get_prices(client.id)).get(saved)
        hundredths = to_pence(quantity)
        if unit is None or hundredths is None or hundredths > 100 * 100:
            return back_to(back, "cost_bad")
        part = {"item": saved, "quantity": f"{Decimal(hundredths) / 100:g}", "unit_pence": unit,
                "pence": to_penny(unit * Decimal(hundredths) / 100)}
        save_quote_changes(client, quote, f"the cost added to quote {quote_label(number)}",
                           costs=quote_costs(quote) + [part])
        return back_to(back, "cost_added")
    item = " ".join(item.split())[:COST_NAME_MAX]
    pence = to_pence(amount)
    if not item or pence is None or pence > COST_MAX_PENCE or kind not in COST_KINDS:
        return back_to(back, "cost_bad")
    if kind == "materials" and client.markup_percent:
        # The markup is folded in, so the customer sees what the materials cost them.
        pence = to_penny(pence * (1 + Decimal(client.markup_percent) / 100))
    costs = quote_costs(quote) + [{"item": item, "quantity": "", "unit_pence": None, "pence": pence}]
    save_quote_changes(client, quote, f"the cost added to quote {quote_label(number)}", costs=costs)
    return back_to(back, "cost_added")


@router.post("/quote/{number}/costs/{index}/remove")
def quote_remove_cost(request: Request, number: int, index: int):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return back_to("/me", "none")
    costs = quote_costs(quote)
    if 0 <= index < len(costs):
        del costs[index]
        save_quote_changes(client, quote, f"the cost removed from quote {quote_label(number)}", costs=costs)
    return back_to(f"/quote/{number}", "cost_removed")


@router.post("/quote/{number}/work")
def quote_save_work(request: Request, number: int, title: str = Form(""), work: str = Form("")):
    """Change the job's name and the list of work."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return back_to("/me", "none")
    title = " ".join(title.split())[:COST_NAME_MAX] or quote.title
    lines = [" ".join(line.lstrip("-•").split())[:200] for line in work.splitlines()]
    lines = [line for line in lines if line][:40]
    save_quote_changes(client, quote, f"the change to quote {quote_label(number)}", title=title, lines=lines)
    return back_to(f"/quote/{number}", "work_saved")


@router.post("/quote/{number}/deposit")
def quote_deposit(request: Request, number: int, action: str = Form("ask"), amount: str = Form("")):
    """Ask for a deposit on a quote, record that it's arrived, or take it off. The same rules as DEPOSIT on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return back_to("/me", "none")
    here = f"/quote/{number}"
    if action == "off":
        whatsapp.deposit_off(client, quote)
        return back_to(here, "deposit_off")
    pence = deposits.amount_from(amount, quote.total_pence) if amount.strip() else deposit_asked(quote)
    if quote.deposit_paid_at or deposits.problem_with(quote, pence):
        return back_to(here, "deposit_bad")
    deposits.save(client.id, quote, pence, paid=action == "paid")
    return back_to(here, "deposit_paid" if action == "paid" else "deposit_asked")


@router.post("/quote/{number}/final")
def quote_make_final(request: Request, number: int):
    """The Make final button: the same as FINAL Q3, and only once it has a price."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is None:
        return back_to("/me", "none")
    if quote.total_pence == 0:
        return back_to(f"/quote/{number}", "no_price")
    if quote.status == "draft":
        whatsapp.final_reply(client, quote_label(number))
    return back_to(f"/quote/{number}", "final", number)


@router.post("/quote/{number}/delete")
def quote_delete(request: Request, number: int, confirm: str = Form("")):
    """Delete an open quote for good, after a yes. Invoiced quotes can't be deleted."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = editable_quote(client, number)
    if quote is not None and quote.deposit_paid_at:
        return back_to(f"/quote/{number}", "deposit_kept")
    if quote is None or confirm != "yes" or not delete_quote(client.id, quote.id):
        return RedirectResponse(f"/quote/{number}", status_code=303)
    return back_to("/money?show=quotes", "quote_deleted", number)


@router.post("/customers/{customer_id}/delete")
def customer_delete(request: Request, customer_id: int, confirm: str = Form("")):
    """Delete a customer with their jobs and quotes, after a yes. Not once they have invoices."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    if get_customer(client.id, customer_id) is None:
        return RedirectResponse("/customers", status_code=303)
    if confirm != "yes":
        return RedirectResponse(f"/customers/{customer_id}", status_code=303)
    if not delete_customer(client.id, customer_id):
        return back_to(f"/customers/{customer_id}", "has_invoices")
    return back_to("/customers", "customer_deleted")


# The Money tab's lists, in the order of their filter chips.
# Overdue invoices are part of "Unpaid", at the top in red. ?show=overdue still works for old links.
MONEY_VIEWS = {"outstanding": "Unpaid", "paid": "Paid", "quotes": "Quotes"}


def short_date(day):
    """Return a date like 14 Dec 2026, for lists."""
    return f"{day.day} {day:%b %Y}"


@router.get("/money", response_class=HTMLResponse)
def money_page(request: Request, show: str = "outstanding"):
    """Money: what's owed, then one list at a time (unpaid, paid or open quotes)."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    # Expenses are Pro Plus, so only Pro Plus clients get their list.
    plus = plan_includes(client.plan, "plus")
    views = {**MONEY_VIEWS, "expenses": "Expenses"} if plus else MONEY_VIEWS
    show = show if show in views or show == "overdue" else "outstanding"
    figures = money_figures(client)
    # Each customer's page, matched by name the same way the Customers tab matches them.
    customer_ids = {database.name_key(customer["name"]): customer["id"] for customer in customers_for(client.id)}

    def customer_id(name):
        return customer_ids.get(database.name_key(name))

    # Oldest first, which is also the most overdue first.
    unpaid = [
        {
            "id": invoice["id"], "number": invoice["number"], "customer_name": invoice["customer_name"],
            "customer_id": customer_id(invoice["customer_name"]), "pence": invoice["owed_pence"],
            "sent": invoice["sent_at"] is not None, "reminded_at": invoice["reminded_at"],
            "due": short_date(invoice["due"]), "overdue": invoice["days_late"] > 0, "days_late": invoice["days_late"],
        }
        for invoice in figures["unpaid"]
    ]
    # The most recently paid first.
    paid = [
        {
            "id": invoice.id, "number": invoice.number, "customer_name": quote.customer_name,
            "customer_id": customer_id(quote.customer_name), "pence": left_to_pay(quote),
            "paid": short_date(to_uk(invoice.paid_at)), "at": invoice.paid_at, "deposit": False,
        }
        for invoice, quote in figures["invoices"] if invoice.paid_at
    ] + [
        {
            "id": quote.id, "number": quote.number, "customer_name": quote.customer_name,
            "customer_id": customer_id(quote.customer_name), "pence": quote.deposit_pence,
            "paid": short_date(to_uk(quote.deposit_paid_at)), "at": quote.deposit_paid_at, "deposit": True,
        }
        for quote in figures["deposits_in"]
    ]
    paid.sort(key=lambda row: row["at"], reverse=True)
    quotes = [(quote, customer_id(quote.customer_name)) for quote in open_quotes(client.id)]
    lists = {"outstanding": unpaid, "overdue": [row for row in unpaid if row["overdue"]], "paid": paid}
    counts = {"outstanding": len(unpaid), "overdue": len(lists["overdue"]), "paid": len(paid), "quotes": len(quotes)}
    spending = expense_rows(client) if plus else None
    if spending:
        counts["expenses"] = len(spending["rows"])
    return page(
        request, "money.html", client=client, tab="money", show=show, views=views, counts=counts,
        rows=lists.get(show, []), quotes=quotes, figures=figures, back=f"/money?show={show}", spending=spending,
        money=money, invoice_label=invoice_label, quote_label=quote_label,
        day_name=lambda moment: day_name(to_uk(moment)),
    )


def expense_rows(client):
    """Return the Expenses list for Money, newest first, and this tax quarter's figures."""
    data = everything_for(client.id)
    rows = [
        {"id": expense.id, "day": short_date(expense.spent_on), "shop": expense.shop or "No shop given",
         "category": expenses.CATEGORIES.get(expense.category, "Other"), "pence": expense.total_pence,
         "vat_pence": expense.vat_pence, "photo": expense.id in data["receipt_ids"]}
        for expense in reversed(data["expenses"])
    ]
    start, end = expenses.quarter_for(uk_now(now_utc()).date())
    return {
        "rows": rows, "quarter": expenses.quarter_name(start), "quarter_dates": f"{short_date(start)} to {short_date(end - timedelta(days=1))}",
        "figures": expenses.quarter_figures(client.id, start, end), "not_hmrc": expenses.NOT_HMRC,
        "keep": "Download all my data gives you every expense and receipt photo. " + expenses.KEEP_A_COPY,
    }


@router.get("/expenses/{expense_id}/photo.jpg")
def receipt_photo(request: Request, expense_id: int):
    """A receipt photo, only for the tradesperson it belongs to."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    photo = database.receipt_photo_for(client.id, expense_id)
    if photo is None:
        return Response(status_code=404)
    return Response(photo, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/expenses/{expense_id}/delete")
def delete_expense(request: Request, expense_id: int):
    """Delete an expense saved by mistake, with its photo. Only the client's own."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    database.delete_expense(client.id, expense_id)
    return back_to("/money?show=expenses", "expense_deleted")


# How the Jobs tab splits jobs up, by their status.
JOB_GROUPS = {
    "open": ("Open", ("logged", "quoted", "booked")),
    "done": ("Done", ("done", "invoiced", "paid")),
    "cancelled": ("Cancelled", ("cancelled",)),
}


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(request: Request, show: str = "open"):
    """Every job: open ones in groups by what to do next, or the finished or cancelled ones, newest first."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    show = show if show in JOB_GROUPS else "open"
    every_job = list(reversed(everything_for(client.id)["jobs"]))
    jobs = [job for job in every_job if job.status in JOB_GROUPS[show][1]]
    counts = {key: sum(1 for job in every_job if job.status in statuses) for key, (_, statuses) in JOB_GROUPS.items()}
    if show == "open":
        needs_finishing, coming_up, not_booked = open_job_groups(jobs, uk_now(now_utc()).date())
        # Each as (its place on the page, title, a line about it, which buttons its jobs get, the jobs).
        sections = [
            ("needs-finishing", "Needs finishing", "The day they were booked for has gone.", "finish", needs_finishing),
            ("coming-up", "Coming up", "", "", coming_up),
            ("not-booked", "Not booked yet", "", "book", not_booked),
        ]
    else:
        sections = [("", "", "", "", jobs)]
    return page(
        request, "jobs.html", client=client, tab="calendar", jobs=jobs, show=show, groups=JOB_GROUPS, counts=counts,
        sections=sections, to_invoice=invoices_to_make(client) if show == "open" else {},
        when=when, day_name=uk_day_name,
    )


def invoices_to_make(client):
    """Return what each job's Create invoice button needs, by job ID, for jobs with a final quote and no invoice yet."""
    customer_ids = {database.name_key(customer["name"]): customer["id"] for customer in customers_for(client.id)}
    ready = {}
    # Reversed, so if a job has two, the one that comes first in the list wins.
    for quote in reversed(database.quotes_to_invoice(client.id)):
        customer_id = customer_ids.get(database.name_key(quote.customer_name))
        if quote.job_id and customer_id:
            ready[quote.job_id] = {"customer_id": customer_id, "quote": quote.number, "amount": money(left_to_pay(quote))}
    return ready


@router.get("/jobs/{number}", response_class=HTMLResponse)
def job_page(request: Request, number: int, problem: str = ""):
    """One job: its details to edit, its quotes, and buttons to finish, cancel or delete it."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None:
        return page(request, "message.html", status_code=404, client=client,
                    heading="Job not found", text="It may have been deleted.", link=("/jobs", "See all jobs"))
    start = to_uk(job.starts_at) if job.starts_at else None
    return page(
        request, "job_page.html", client=client, tab="calendar", job=job, problem=problem,
        quotes=quotes_for_job(job.id), can_delete=can_delete_job(job.id), photo_ids=job_photo_ids(job.id),
        max_photos=job_photos.MAX_PER_JOB,
        customer_id=customer_id_for(client, job.customer_name),
        booked_day=start.date().isoformat() if start else "",
        booked_time=start.strftime("%H:%M") if start and start.time() != NO_TIME else "",
        when=when, money=money, quote_label=quote_label, yearly=yearly_for_page(client, job),
        asked=request_for_page(client, job), today=uk_now(now_utc()).date().isoformat(),
    )


def request_for_page(client, job):
    """Return what the job page shows about the customer's request, or None if it didn't come from one."""
    asked = database.request_for_job(client.id, job.id)
    if asked is None:
        return None
    tell = ""
    if visit_requests.can_tell(client, job):
        # "booked" or "cancelled" if the customer hasn't been told about it yet.
        if job.status == "booked" and job.starts_at and asked.told_time != job.starts_at:
            tell = "booked"
        elif job.status == "cancelled" and asked.told_no_at is None:
            tell = "cancelled"
    told = (job.status == "booked" and asked.told_time is not None and asked.told_time == job.starts_at) or (
        job.status == "cancelled" and asked.told_no_at is not None)
    return {"details": asked.details, "when": visit_requests.when_suits(asked), "urgent": asked.urgent,
            "sent": short_date(to_uk(asked.time)), "tell": tell, "told": told}


@router.post("/jobs/{number}/book")
def book_request(request: Request, number: int, day: str = Form(""), at: str = Form("")):
    """Book in a request from its own card. The customer is only texted after another tap."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None or job.status not in JOB_GROUPS["open"][1]:
        return back_to("/jobs", "nothing")
    booking = read_booking_fields(day, at, "")
    if booking is None or booking[0] is None:
        return RedirectResponse(f"/jobs/{number}?problem=date", status_code=303)
    whatsapp.remember(client, f"{job_label(number)} booked", ("job", job.id, ["starts_at", "ends_on", "status"]))
    update_job(job.id, job.work, job.customer_phone, job.address, *booking)
    return back_to(f"/jobs/{number}", "saved", number)


@router.post("/jobs/{number}/tell")
def tell_customer(request: Request, number: int):
    """Text a customer who asked for a visit when it's booked for, or that it can't be done."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None:
        return back_to("/jobs", "nothing")
    told = visit_requests.text_cant_do(client, job) if job.status == "cancelled" else visit_requests.text_booked(client, [job])
    return back_to(f"/jobs/{number}", "customer_told" if told else "customer_not_told")


def yearly_for_page(client, job):
    """Return what the job page shows about yearly reminders, or None if their plan doesn't have them."""
    if not plan_includes(client.plan, "plus"):
        return None
    check = database.yearly_for_job(client.id, job.id)
    consent = database.yearly_consent(check) if check else ""
    return {
        "check": check, "kinds": yearly.KINDS, "suggested": yearly.kind_for(job.work) or "",
        "due": short_date(check.due_on) if check else "",
        "consent": {"trade": f"you told Jack on {short_date(to_uk(check.consent_at))}" if check and check.consent_at else "",
                    "quote": "they ticked the box when they accepted their quote"}.get(consent, ""),
        "sent": short_date(to_uk(check.sent_at)) if check and check.sent_at else "",
    }


@router.post("/jobs/{number}/yearly")
def job_yearly(request: Request, number: int, kind: str = Form(""), what: str = Form(""), agreed: str = Form("")):
    """Make a job yearly (or not), and record that the customer agreed to a reminder text."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None or not plan_includes(client.plan, "plus"):
        return back_to("/jobs", "nothing")
    if kind not in yearly.KINDS:
        database.remove_yearly(client.id, job.id)
        return back_to(f"/jobs/{number}", "yearly_off")
    due_on = yearly.due_date(job, uk_now(now_utc()).date())
    database.set_yearly(client.id, job.id, kind, yearly.name_for(kind, what[:60], job), due_on, customer_ok=agreed == "yes")
    return back_to(f"/jobs/{number}", "yearly_saved")


def read_booking_fields(day, at, last_day):
    """Return (starts_at, ends_on) from the form's date and time boxes, or None if they don't make sense.

    No day means not booked: (None, None).
    """
    if day.strip() == "":
        return None, None
    try:
        start_day = date.fromisoformat(day)
        start_at = time.fromisoformat(at) if at.strip() else None
        end_day = date.fromisoformat(last_day) if last_day.strip() else None
    except ValueError:
        return None
    if end_day is not None and end_day < start_day:
        return None
    return start_time(start_day, start_at), (end_day if end_day != start_day else None)


@router.post("/jobs/{number}/edit")
def edit_job(
    request: Request, number: int, work: str = Form(""), phone: str = Form(""), address: str = Form(""),
    day: str = Form(""), at: str = Form(""), last_day: str = Form(""),
):
    """Save a job's details. Like any change Jack makes, UNDO puts it back."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None:
        return RedirectResponse("/jobs", status_code=303)
    number_typed = uk_phone(phone)
    booking = read_booking_fields(day, at, last_day)
    if work.strip() == "" or number_typed is None or booking is None:
        problem = "work" if work.strip() == "" else "phone" if number_typed is None else "date"
        return RedirectResponse(f"/jobs/{number}?problem={problem}", status_code=303)
    whatsapp.remember(
        client, f"{job_label(number)} edited",
        ("job", job.id, ["work", "customer_phone", "address", "starts_at", "ends_on", "status"]),
    )
    update_job(job.id, work.strip(), number_typed or None, tidy_address(address) or None, *booking)
    return back_to(f"/jobs/{number}", "saved", number)


@router.post("/jobs/{number}/cancel")
def cancel_job_button(request: Request, number: int):
    """The Cancel job button: the same as sending CANCEL J4 on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is not None and job.status in JOB_GROUPS["open"][1]:
        whatsapp.cancel_reply(client, job_label(number), ask=False)
    return back_to(f"/jobs/{number}", "cancelled", number)


@router.post("/jobs/{number}/delete")
def delete_job_button(request: Request, number: int, confirm: str = Form("")):
    """Delete a job for good. Only jobs with no quotes, and only after a second tap to confirm."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None or confirm != "yes" or not delete_job(client.id, job.id):
        return RedirectResponse(f"/jobs/{number}", status_code=303)
    return back_to("/jobs", "deleted", number)


@router.post("/jobs/{number}/photos")
async def add_photos(request: Request, number: int, photos: list[UploadFile] = File(...)):
    """Add photos to a job, straight from the camera or the phone's photos."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is None:
        return RedirectResponse("/jobs", status_code=303)
    added = 0
    for upload in photos:
        cleaned = job_photos.clean_photo(await upload.read(job_photos.MAX_UPLOAD_BYTES + 1))
        if cleaned is None:
            return back_to(f"/jobs/{number}", "photo_bad")
        if not add_job_photo(client.id, job.id, cleaned):
            return back_to(f"/jobs/{number}", "photos_full")
        added += 1
    return back_to(f"/jobs/{number}", "photos_added", added)


@router.get("/jobs/{number}/photos/{photo_id}.jpg")
def job_photo(request: Request, number: int, photo_id: int):
    """One photo, only for the tradesperson it belongs to."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    photo = get_job_photo(client.id, job.id, photo_id) if job else None
    if photo is None:
        return Response(status_code=404)
    # private: only this phone keeps a copy, never a shared cache along the way.
    return Response(photo.data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/jobs/{number}/photos/{photo_id}/delete")
def delete_photo(request: Request, number: int, photo_id: int):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    if job is not None:
        delete_job_photo(client.id, job.id, photo_id)
    return back_to(f"/jobs/{number}", "photo_deleted")


# The details fields, in the order the Settings page shows them.
DETAIL_FIELDS = ("legal_name", "address", "ref_letters", "payment_days", "bank_details", "contact",
                 "brand_colour", "invoice_start", "quote_start", "review_link", "show_breakdown",
                 "pdf_style", "header_colour")

def settings_page(request, client, form=None, problem=""):
    """The Settings page: the details on their quotes and invoices, their logo, and a link to their prices."""
    details = get_business_details(client.id)
    if form is None:
        form = {name: getattr(details, name) if details else "" for name in DETAIL_FIELDS}
        if details is None:
            form.update(payment_days=14, brand_colour=DEFAULT_ACCENT, invoice_start=1, quote_start=1,
                        show_breakdown=False, pdf_style="bold", header_colour=DEFAULT_HEADER)
    next_invoice, next_quote = upcoming_numbers(client.id)
    return page(
        request, "settings.html", client=client, tab="settings", form=form, problem=problem,
        has_details=details is not None, has_logo=bool(details and details.logo),
        next_invoice=invoice_label(next_invoice), next_quote=quote_label(next_quote),
        # Shown hidden until Change is tapped, but never after a mistake, so they can see what they typed.
        bank_ending="" if problem else bank_ending(form["bank_details"]),
        alerts_on=whatsapp_alerts_on(client.id), features=features_for(client),
        request_link=visit_requests.page_link(client) if visit_requests.page_is_on(client) else "",
    )


# The "What Jack does for you" list on Settings: (switch name, title, what it does, the plan it needs).
# Starter is missed calls only, so it only sees the first one; the texts Jack sends by himself are Pro Plus.
FEATURES = [
    ("text_back", "Missed-call text-back",
     "When you miss a call, Jack texts the caller from your business so they don't ring someone else.", "starter"),
    ("reminders", "Day-before reminders",
     "Jack texts customers the day before a booked job, saying when you're coming.", "plus"),
    ("nudges", "Quote follow-ups",
     "If a customer hasn't answered a quote after 3 days, Jack asks if you'd like him to chase it.", "plus"),
    ("reviews", "Review requests",
     "The day after a job's done, Jack asks for a Google review, only if the customer said yes on their quote.", "plus"),
    ("chasing", "Payment reminders",
     "When an invoice you've sent is a week overdue, Jack texts the customer one polite reminder. Off until you turn it on.", "plus"),
    ("requests", "Job request page",
     "A page where customers tell you about a job and when suits them. Jack sends each one straight to you. Off until you turn it on.", "pro"),
    ("request_link", "Request page in missed-call texts",
     "Adds your request page's link to the text missed callers get, so they can tell you about the job straight away.", "pro"),
]


def features_for(client):
    """Return the switches this client's plan has, each with whether it's on."""
    return [
        {"name": name, "title": title, "what": what, "on": getattr(client, SWITCHES[name])}
        for name, title, what, plan in FEATURES
        # The link has nowhere to go until the page itself is on.
        if plan_includes(client.plan, plan) and (name != "request_link" or client.requests_on)
    ]


def bank_ending(bank_details):
    """Return the last 4 digits in the bank details, to show them hidden like •••• 5678, or "" if there aren't 4."""
    digits = re.sub(r"\D", "", bank_details or "")
    return digits[-4:] if len(digits) >= 4 else ""


@router.post("/settings/preferences")
def save_preferences(request: Request, setting: str = Form(""), on: str = Form("")):
    """The switches on Settings. Alerts and reminders match ALERTS ON/OFF and REMINDERS ON/OFF on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    turn_on = on == "yes"
    if setting == "alerts":
        set_whatsapp_alerts(client.id, turn_on)
    # Only a switch their plan shows, so nobody can turn on a feature their plan doesn't have.
    elif setting in {feature["name"] for feature in features_for(client)}:
        if setting == "requests" and turn_on:
            visit_requests.turn_on(client.id)
        set_switch(client.id, setting, turn_on)
    else:
        return back_to("/settings", "none")
    return back_to("/settings", f"{setting}_{'on' if turn_on else 'off'}")


def start_from(last_typed, current):
    """Return where numbering starts: one after the last number they typed, or as it was if left blank."""
    digits = last_typed.strip().lstrip("#")
    # "INV-0243" and "Q87" work as well as plain numbers.
    number = read_number(digits, ("INVOICE", "INV", "QUOTE", "Q"))
    return str(number + 1) if number is not None else str(current)


@router.get("/settings", response_class=HTMLResponse)
def settings_screen(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    return settings_page(request, client)


@router.post("/settings/details", response_class=HTMLResponse)
def save_settings(
    request: Request, legal_name: str = Form(""), address: str = Form(""), ref_letters: str = Form(""),
    payment_days: str = Form("14"), bank_details: str = Form(""), contact: str = Form(""),
    brand_colour: str = Form(DEFAULT_ACCENT), last_invoice: str = Form(""), last_quote: str = Form(""),
    review_link: str = Form(""), show_breakdown: str = Form(""), pdf_style: str = Form("bold"),
    header_colour: str = Form(DEFAULT_HEADER),
):
    """Save the tradesperson's own details. If the bank details change, they and James are told."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    old = get_business_details(client.id)
    form = {
        "legal_name": legal_name, "address": address, "ref_letters": ref_letters, "payment_days": payment_days,
        "bank_details": bank_details, "contact": contact, "brand_colour": brand_colour,
        # They type their LAST number, which they can read off their last invoice; Jack starts one after.
        "invoice_start": start_from(last_invoice, old.invoice_start if old else 1),
        "quote_start": start_from(last_quote, old.quote_start if old else 1),
        "review_link": review_link, "show_breakdown": show_breakdown, "pdf_style": pdf_style,
        "header_colour": header_colour,
    }
    problem, details = check_details(form)
    if problem:
        # Shown again with what they typed, so nothing has to be typed twice.
        return settings_page(request, client, form=form, problem=problem)
    save_business_details(client.id, **details)
    if old is not None and old.bank_details != details["bank_details"]:
        warn_bank_change(client)
    return back_to("/settings", "details")


# A made-up quote, so a tradesperson can see their style without a real customer.
SAMPLE_LINES = ["Remove the old bathroom suite", "Fit new basin, toilet and shower", "Tile walls and floor"]
SAMPLE_PARTS = [
    {"item": "day rate", "quantity": "3", "unit_pence": 25000, "pence": 75000},
    {"item": "materials", "quantity": "", "unit_pence": None, "pence": 74750},
]


def sample_quote_pdf(client):
    """Return a sample quote in the client's own style, details and logo. Nothing is saved."""
    details = get_business_details(client.id)
    quote = Quote(
        id=0, number=details.quote_start if details else 1, client_id=client.id,
        customer_name="A. Customer (example)", title="Example bathroom refit", job_code="EX",
        total_pence=sum(part["pence"] for part in SAMPLE_PARTS), status="final",
        breakdown=json.dumps(SAMPLE_PARTS), time=now_utc(),
    )
    return make_quote_pdf(quote, client.business_name, SAMPLE_LINES, details)


@router.get("/settings/preview.pdf")
def preview_my_quote(request: Request):
    """A sample quote, so they can see what customers will see."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    return pdf_response(sample_quote_pdf(client), "example-quote.pdf")


@router.post("/settings/logo")
async def upload_my_logo(request: Request, logo: UploadFile = File(...)):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    cleaned = clean_logo(await logo.read(MAX_UPLOAD_BYTES + 1))
    if cleaned is None:
        return settings_page(request, client, problem="That logo didn't work: use a PNG or JPG picture under 2MB.")
    if not set_logo(client.id, cleaned):
        return settings_page(request, client, problem="Save your details first, then add your logo.")
    return back_to("/settings", "logo")


@router.post("/settings/logo/remove")
def remove_my_logo(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    set_logo(client.id, None)
    return back_to("/settings", "logo_removed")


@router.get("/settings/logo.png")
def my_logo(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    details = get_business_details(client.id)
    if details is None or details.logo is None:
        return Response(status_code=404)
    return Response(content=details.logo, media_type="image/png")


# How many lines one paste can hold, so a pasted spreadsheet can't flood the database.
PASTE_MAX_LINES = 200


def prices_page(request, client, problem="", pasted="", skipped=(), found=0):
    """The Prices page: every saved price, a box to paste a list, and the materials markup.

    found is how many prices were just read from photos, waiting in the paste box to be checked.
    """
    return page(
        request, "prices.html", client=client, tab="settings", prices=get_prices(client.id), money=money,
        problem=problem, pasted=pasted, skipped=skipped, found=found, photos_max=PRICE_PHOTOS_MAX,
    )


# More photos than this at once is more than one price list, and costs more to read.
PRICE_PHOTOS_MAX = 5


@router.post("/prices/photos", response_class=HTMLResponse)
def prices_from_photos(request: Request, photos: list[UploadFile] = File(...)):
    """Read prices off photos of a price list, supplier invoices or receipts.

    Nothing is saved here. Photos can be misread, so the prices fill the Paste a list box
    for the tradesperson to check, and Save the list saves them, the same as a typed list.
    A plain def, not async: FastAPI runs it on its own thread, so the photos set for the AI
    below are still there when the AI reads them.
    """
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    if len(photos) > PRICE_PHOTOS_MAX:
        return prices_page(request, client, problem=f"Choose up to {PRICE_PHOTOS_MAX} photos at a time.")
    cleaned = []
    for upload in photos:
        data = job_photos.clean_photo(upload.file.read(job_photos.MAX_UPLOAD_BYTES + 1))
        if data is None:
            return prices_page(request, client, problem="That photo didn't work. Try a JPG or PNG from your camera.")
        cleaned.append(("image/jpeg", data))
    # The photos go to the AI with the request, like a WhatsApp photo. They're never saved.
    ai.current_photos.set(tuple(cleaned))
    found = ai.read_price_list()
    if found is None:
        return prices_page(request, client, problem="Sorry, I couldn't read those just now. Try again in a minute.")
    if not found:
        return prices_page(request, client, problem="I couldn't find any clear prices there. "
                           "Try a closer, brighter photo, or type them in the box below.")
    listing = "\n".join(f"{name} {pence / 100:.2f}" for name, pence in found)
    return prices_page(request, client, pasted=listing, found=len(found))


@router.get("/prices", response_class=HTMLResponse)
def prices_screen(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    return prices_page(request, client)


@router.post("/prices/save", response_class=HTMLResponse)
def save_one_price(request: Request, name: str = Form(""), price: str = Form("")):
    """Add a price, or change one: saving a name that's already there replaces its price."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    found = read_price_line(f"{name.strip()} {price.strip()}")
    if found is None:
        return prices_page(request, client, problem="Give the item a name and a price, like boiler service and 85.")
    set_price(client.id, *found)
    return back_to("/prices", "price")


@router.post("/prices/paste", response_class=HTMLResponse)
def paste_prices(request: Request, prices: str = Form("")):
    """Save a whole list at once, one price a line. Lines that can't be read are shown back, not lost."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    lines = [line for line in prices.splitlines() if line.strip()]
    if len(lines) > PASTE_MAX_LINES:
        return prices_page(request, client, problem=f"That's more than {PASTE_MAX_LINES} lines. Paste them in smaller batches.",
                           pasted=prices)
    saved, skipped = 0, []
    for line in lines:
        found = read_price_line(line)
        if found is None:
            skipped.append(line.strip())
        else:
            set_price(client.id, *found)
            saved += 1
    if skipped:
        problem = f"Saved {saved}. These lines didn't have a price at the end, so they weren't saved:"
        return prices_page(request, client, problem=problem, pasted="\n".join(skipped), skipped=skipped)
    return back_to("/prices", "added", saved)


@router.post("/prices/delete")
def delete_one_price(request: Request, name: str = Form("")):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    delete_price(client.id, name)
    return back_to("/prices", "price_deleted")


@router.post("/prices/markup", response_class=HTMLResponse)
def save_markup(request: Request, markup: str = Form("")):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    percent = markup.strip().removesuffix("%").strip()
    if not percent.isdigit() or int(percent) > 100:
        return prices_page(request, client, problem="The markup must be a whole number from 0 to 100, like 15.")
    set_markup(client.id, int(percent))
    return back_to("/prices", "markup")


def quote_pdf_for(quote):
    """Return a quote's PDF, made the same way wherever it's opened from."""
    business_name = get_client(quote.client_id).business_name
    details = get_business_details(quote.client_id)
    return make_quote_pdf(quote, business_name, get_quote_lines(quote.id), details)


def invoice_pdf_for(invoice):
    """Return an invoice's PDF, made the same way wherever it's opened from."""
    quote = get_quote(invoice.quote_id)
    business_name = get_client(invoice.client_id).business_name
    details = get_business_details(invoice.client_id)
    return make_invoice_pdf(invoice, quote, business_name, get_quote_lines(quote.id), details)


def pdf_response(pdf, filename):
    """Return a PDF that opens in the browser, with a sensible name if it's saved."""
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{filename}"'})


# What the viewer will show: only the logged-in tradesperson's own PDFs and job photos,
# which check the login themselves.
VIEWABLE_PDF = re.compile(r"/(my/(quotes|invoices)/\d+|settings/preview)\.pdf|/jobs/\d+/photos/\d+\.jpg|/expenses/\d+/photo\.jpg")


@router.get("/view", response_class=HTMLResponse)
def view_pdf(request: Request, file: str = "", name: str = "", back: str = "/money"):
    """Show a PDF with a Close button, for the home-screen app, which has no Back button."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    if not VIEWABLE_PDF.fullmatch(file):
        return page(request, "message.html", status_code=404, client=client,
                    heading="Not found", text="That file isn't here.", link=("/money", "Go to Money"))
    # Only our own pages to go back to, never another website.
    back = back if back.startswith("/") and not back.startswith("//") else "/money"
    # Shown at the top and used if they save it. Only safe characters, like "INV-0244".
    name = re.sub(r"[^A-Za-z0-9 -]", "", name)[:40].strip() or "PDF"
    return page(request, "pdf_view.html", client=client, file=file, back=back, title=name)


@router.get("/my/quotes/{quote_id}.pdf")
def my_quote_pdf(request: Request, quote_id: int):
    """A quote's PDF for the logged-in tradesperson. No signed link needed: the login is the check."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    quote = get_quote(quote_id)
    # Someone else's quote gets the same answer as one that doesn't exist.
    if quote is None or quote.client_id != client.id:
        return page(request, "message.html", status_code=404, client=client,
                    heading="Quote not found", text="It may have been removed.",
                        link=("/money?show=quotes", "See open quotes"))
    return pdf_response(quote_pdf_for(quote), f"{quote_label(quote.number)}.pdf")


@router.get("/my/invoices/{invoice_id}.pdf")
def my_invoice_pdf(request: Request, invoice_id: int):
    """An invoice's PDF for the logged-in tradesperson."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    invoice = get_invoice(invoice_id)
    if invoice is None or invoice.client_id != client.id:
        return page(request, "message.html", status_code=404, client=client,
                    heading="Invoice not found", text="It may have been removed.", link=("/money", "Go to Money"))
    return pdf_response(invoice_pdf_for(invoice), f"{invoice_label(invoice.number)}.pdf")


def back_to(where, did, number=0):
    """Return a redirect to the page the button was on, saying what happened.

    where comes from the form, so only our own pages are allowed: anything else goes
    to Today, so a link elsewhere can't use this to send someone to another site.
    """
    if not (
        where in ("/me", "/money", "/jobs", "/customers", "/settings", "/prices", "/new/quote", "/new/job", "/new/invoice")
        or re.fullmatch(r"/(customers|jobs|quote)/\d+", where)
        or re.fullmatch(r"/money\?show=(outstanding|overdue|paid|quotes|expenses)", where)
    ):
        where = "/me"
    joiner = "&" if "?" in where else "?"
    return RedirectResponse(f"{where}{joiner}did={did}&n={number}", status_code=303)


@router.post("/jobs/{number}/done")
def job_done(request: Request, number: int, back: str = Form("/me")):
    """The Job done button: the same as sending DONE J4 on WhatsApp, so UNDO works too."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    job = get_job_by_number(client.id, number)
    # Looked up by this client's own number, so nobody can finish someone else's job.
    if job is not None and job.done_at is None:
        whatsapp.done_reply(client, job_label(number))
    return back_to(back, "done", number)


@router.post("/invoices/{number}/paid")
def invoice_paid(request: Request, number: int, back: str = Form("/money")):
    """The Mark as paid button: the same as sending PAID INV-0244 on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    whatsapp.paid_reply(client, invoice_label(number))
    return back_to(back, "paid", number)


@router.post("/invoices/{number}/send")
def invoice_send(request: Request, number: int, back: str = Form("/money")):
    """The Send to customer button for an invoice: the same as SEND INV-0244 on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    invoice = whatsapp.get_invoice_by_number(client.id, number)
    # Looked up by this client's own number, so nobody can send someone else's invoice.
    if invoice is None or invoice.paid_at is not None:
        return back_to(back, "none")
    quote = get_quote(invoice.quote_id)
    # Their mobile from the quote or job, or else from their customer details, if it's a mobile.
    phone = whatsapp.mobile_for(client.id, quote)
    if phone is None:
        return back_to(back, "invoice_no_mobile")
    reply = whatsapp.send_invoice_to(client, invoice, quote, phone)
    return back_to(back, "invoice_sent" if reply.text.startswith("Sent") else "not_sent", number)


# What the green bar says after Send reminder, for each way remind_one can end.
REMINDED = {"sent": "reminded", "recent": "reminded_recently", "no_mobile": "invoice_no_mobile",
            "stop": "not_sent", "failed": "not_sent"}


@router.post("/invoices/{number}/remind")
def invoice_remind(request: Request, number: int, back: str = Form("/money")):
    """The Send reminder button: the same as REMIND INV-0244 on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    # Only this client's unpaid invoices, so nobody can chase someone else's customer.
    invoice = next((row for row in whatsapp.unpaid_invoices(client.id) if row["number"] == number), None)
    if invoice is None:
        return back_to(back, "none")
    return back_to(back, REMINDED[whatsapp.remind_one(client, invoice)], number)


@router.post("/undo")
def undo(request: Request, back: str = Form("/me")):
    """Put back the last change, the same as sending UNDO on WhatsApp."""
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    reply = whatsapp.undo_reply(client)
    return back_to(back, "undone" if reply.text.startswith("Undone") else "nothing")


@router.get("/download")
def download(request: Request):
    client = logged_in_client(request)
    if client is None:
        return logged_out(request)
    data = everything_for(client.id)
    spreadsheet = make_export(data, client.markup_percent)
    name = f"ask-jack-{uk_now(now_utc()):%Y-%m-%d}"
    photos = database.photos_for(client.id)
    receipts = database.receipt_photos_for(client.id)
    if photos or receipts:
        # Job and receipt photos are theirs too, so they come in a zip alongside the spreadsheet.
        content = make_bundle(spreadsheet, f"{name}.xlsx", data["jobs"], photos, receipts)
        media_type, filename = "application/zip", f"{name}.zip"
    else:
        content, media_type, filename = spreadsheet, XLSX, f"{name}.xlsx"
    # attachment tells the browser to save the file rather than try to show it.
    return Response(
        content=content, media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/logout")
def log_out(request: Request):
    end_web_session(request.cookies.get(COOKIE))
    response = RedirectResponse("/me", status_code=303)
    response.delete_cookie(COOKIE)
    return response
