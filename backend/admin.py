"""James's admin pages: every client in one place, instead of the Render Shell.

Logged into from a one-time link Jack sends when James messages ADMIN from his alert mobile.
"""

import json
from datetime import timedelta, timezone

from fastapi import APIRouter, File, Form, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from ai import uk_mobile
from ai_costs import POUNDS_PER_DOLLAR, cost_in_dollars
import billing
import firms
from plans import plan_includes
from setup_form import PLANS as FORM_PLANS
import sms
from database import (
    misunderstood_messages,
    last_backup_at,
    record_backup,
    recent_problems,
    upcoming_numbers,
    set_logo,
    month_stats,
    PLANS,
    set_plan,
    backup_bytes,
    ADMIN_SESSION_HOURS,
    add_client,
    add_skip_number,
    all_setup_forms,
    get_setup_form_by_id,
    link_setup_form,
    new_setup_link,
    setup_form_for_client,
    create_setup_form,
    delete_setup_form,
    delete_setup_id,
    get_setup_id,
    ai_calls_since,
    all_clients,
    delete_client,
    everything_for,
    get_business_details,
    get_client,
    is_admin,
    now_utc,
    remove_skip_number,
    save_business_details,
    set_live,
    set_active,
    set_owner_name,
    set_subscription,
    skip_numbers,
    start_admin_session,
    update_client,
)
from details_form import check_details
from diary import to_uk, uk_now
from logos import MAX_UPLOAD_BYTES, clean_logo
from setup_form import FIELDS, FORM_PAGE, default_text_back, details_from, family_numbers, setup_slot, still_to_do
from sample_data import replace_with_samples
from summary import month_range
import settings
from quotes import invoice_label, money, quote_label, uk_phone
from web import bank_ending, page, pretty_phone, pdf_response, sample_quote_pdf

router = APIRouter(prefix="/admin")

COOKIE = "admin"


def admin_only(request):
    """Return None if this browser is logged in as admin, or the page to show instead."""
    if is_admin(request.cookies.get(COOKIE)):
        return None
    return page(
        request, "message.html", status_code=401, heading="Admin login",
        text="Send ADMIN to Jack on WhatsApp from your alert mobile for a login link.",
    )


def back_to(path):
    """Go back to a page after saving, so a refresh won't send the form again."""
    return RedirectResponse(path, status_code=303)


@router.get("/login/{token}", response_class=HTMLResponse)
def login_page(request: Request, token: str):
    # A button, so WhatsApp's link previews can't use the link up.
    return page(request, "login.html")


@router.post("/login/{token}")
def log_in(request: Request, token: str):
    session_token = start_admin_session(token)
    if session_token is None:
        return page(
            request, "message.html", status_code=403, heading="That link has expired",
            text="Send ADMIN to Jack again for a new one.",
        )
    response = back_to("/admin")
    response.set_cookie(
        COOKIE, session_token, max_age=ADMIN_SESSION_HOURS * 60 * 60,
        # strict: the cookie is never sent from another site, even by following a link.
        httponly=True, secure=True, samesite="strict",
    )
    return response


def client_rows():
    """Every client with their numbers: this month's calls and quotes, all-time totals, AI cost."""
    costs = {}
    for call in ai_calls_since(now_utc() - timedelta(days=30)):
        costs[call.client_id] = costs.get(call.client_id, 0) + cost_in_dollars(call)
    today = uk_now(now_utc())
    month_start, _ = month_range(today.year, today.month)
    rows = []
    for client in all_clients():
        data = everything_for(client.id)
        rows.append({
            "client": client, "jobs": len(data["jobs"]), "quotes": len(data["quotes"]),
            "invoices": len(data["invoices"]), "ai_cost": in_pounds(costs.get(client.id, 0)),
            "month": month_stats(client.id, month_start, now_utc()),
            "seen": ago(client.last_seen_at) if client.last_seen_at else "",
        })
    return rows, in_pounds(sum(costs.values()))


# When the admin page starts nagging.
BACKUP_DAYS = 7
LOW_BALANCE = 10
QUIET_DAYS = 14
CURRENCY_SIGNS = {"GBP": "£", "USD": "$", "EUR": "€"}


def days_since(moment):
    """Return how many whole days ago a time was. The database gives times back without a zone."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return (now_utc() - moment).days


def ago(moment):
    """Say how long ago, like "today", "yesterday" or "9 days ago"."""
    days = days_since(moment)
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


def twilio_balance():
    """Return the Twilio balance as (text like "£12.34", True if it's low), or None if Twilio didn't answer."""
    balance = sms.account_balance()
    if balance is None:
        return None
    amount, currency = balance
    return f"{CURRENCY_SIGNS.get(currency, currency + ' ')}{amount:.2f}", amount < LOW_BALANCE


def checks(rows):
    """What the Needs you box should mention, besides setup forms and paused clients."""
    backup = last_backup_at()
    names = {row["client"].id: row["client"].business_name for row in rows}
    return {
        "backup": "never" if backup is None else ago(backup) if days_since(backup) >= BACKUP_DAYS else None,
        "balance": twilio_balance(),
        "problems": [{"text": problem.text, "who": names.get(problem.client_id, ""), "when": ago(problem.at)}
                     for problem in recent_problems()],
        "quiet": [row["client"] for row in rows if row["client"].active and plan_includes(row["client"].plan, "pro")
                  and row["client"].last_seen_at and days_since(row["client"].last_seen_at) >= QUIET_DAYS],
    }


def in_pounds(dollars):
    """Show an AI cost in pounds. The AI company bills in dollars, so it's roughly right, not exact."""
    return f"£{dollars * POUNDS_PER_DOLLAR:.2f}"


@router.get("", response_class=HTMLResponse)
def clients_page(request: Request, error: str = ""):
    """The main admin page: anything that needs me, then the list of clients."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    rows, _ = client_rows()
    forms_sent = sum(1 for form in all_setup_forms() if form.sent_at and form.client_id is None)
    return page(request, "admin.html", tab="clients", rows=rows, error=error, plans=PLANS, forms_sent=forms_sent,
                checks=checks(rows), quiet_days=QUIET_DAYS)


@router.get("/stats", response_class=HTMLResponse)
def stats_page(request: Request):
    """All the numbers in one place: totals, then a table with a row for each client."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    rows, ai_cost = client_rows()
    totals = {
        "active": sum(1 for row in rows if row["client"].active),
        "paused": sum(1 for row in rows if not row["client"].active),
        "pro": sum(1 for row in rows if plan_includes(row["client"].plan, "pro") and row["client"].active),
        "calls": sum(row["month"]["calls"] for row in rows),
        "texted": sum(row["month"]["texted"] for row in rows),
        "quotes_sent": sum(row["month"]["quotes_sent"] for row in rows),
        "accepted": sum(row["month"]["accepted"] for row in rows),
        "paid": money(sum(row["month"]["paid_pence"] for row in rows)),
        "ai_cost": ai_cost,
    }
    return page(request, "admin_stats.html", tab="stats", rows=rows, totals=totals, plans=PLANS, money=money,
                balance=twilio_balance(), income=billing.monthly_income(),
                misunderstood=misunderstood_messages())


def show_setup_forms(request, error="", new_link=""):
    """The setup forms page. new_link is a link just made, shown only this once."""
    forms = [setup_view(form) for form in all_setup_forms()]
    return page(request, "admin_setup_forms.html", tab="setup", setup_forms=forms, error=error, new_link=new_link)


def setup_view(form):
    """A setup form ready for the admin page: its answers as (question, answer) pairs."""
    answers = json.loads(form.answers) if form.answers else {}
    slot = setup_slot(answers)
    # The day and time are one answer to read, at the top.
    pairs = [("Setup they asked for", slot)] if slot else []
    pairs += [(label, answers[key]) for key, label, _, _ in FIELDS if answers.get(key) and key not in ("setup_day", "setup_time")]
    return {"form": form, "answers": pairs, "slot": slot, "created": to_uk(form.created_at), "has_id": get_setup_id(form.id) is not None}


def form_answers(form):
    """A sent setup form's answers as a dict, with every question there (blank if skipped)."""
    answers = json.loads(form.answers) if form.answers else {}
    return {key: answers.get(key, "") for key, _, _, _ in FIELDS}


@router.get("/setup-forms", response_class=HTMLResponse)
def setup_forms_page(request: Request):
    if (blocked := admin_only(request)) is not None:
        return blocked
    return show_setup_forms(request)


@router.post("/setup-forms")
def new_setup_form(request: Request, label: str = Form("")):
    """Make a private setup form link for a new customer."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    if not label.strip():
        return show_setup_forms(request, error="Say who the setup form is for, like: Dave, plumber.")
    code = create_setup_form(label.strip()[:80])
    # Shown on the page, never put in a redirect address, so it stays out of history and logs.
    return show_setup_forms(request, new_link=f"{FORM_PAGE}?code={code}")


@router.post("/setup-forms/{form_id}/link")
def new_link_for_form(request: Request, form_id: int):
    """Make a fresh link for a form not filled in yet, like for someone who lost theirs. The old link stops."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    form = get_setup_form_by_id(form_id)
    if form is None or form.sent_at or form.client_id:
        return back_to("/admin/setup-forms")
    code = new_setup_link(form_id)
    return show_setup_forms(request, new_link=f"{FORM_PAGE}?code={code}")


@router.post("/setup-forms/{form_id}/client")
def client_from_setup_form(request: Request, form_id: int, twilio_number: str = Form("")):
    """Add a client from a sent setup form: only their Twilio number needs typing.

    Their name, mobile, plan, text-back, family numbers and (if all there) invoice details
    are filled in. Anything that can't be, like prices, shows on their page to do by hand.
    """
    if (blocked := admin_only(request)) is not None:
        return blocked
    form = get_setup_form_by_id(form_id)
    if form is None or form.sent_at is None or form.client_id is not None:
        return back_to("/admin/setup-forms")
    answers = form_answers(form)
    number = twilio_number.replace(" ", "")
    if not (number.startswith("+44") and number[1:].isdigit()):
        return show_setup_forms(request, error="Type their Twilio number, starting +44.")
    name = answers["business_name"]
    message = answers["text_back"] or default_text_back(name)
    client_id = add_client(name, answers["mobile"], number, message, FORM_PLANS[answers["plan"]])
    if client_id is None:
        return show_setup_forms(request, error="That Twilio number already belongs to a client.")
    set_owner_name(client_id, answers["your_name"])
    if form.stripe_subscription:
        set_subscription(client_id, form.stripe_subscription)
    numbers, _ = family_numbers(answers["family_numbers"])
    for phone in numbers:
        add_skip_number(client_id, phone)
    details = details_from(answers)
    if details is not None:
        problem, checked = check_details(details)
        if problem is None:
            save_business_details(client_id, **checked)
    link_setup_form(form_id, client_id)
    # Their number is bought by now, so Twilio has approved it: the ID photo isn't needed any more.
    delete_setup_id(form_id)
    return back_to(f"/admin/clients/{client_id}?saved=added")


@router.get("/setup-forms/{form_id}/id")
def setup_id_photo(request: Request, form_id: int):
    """The photo of ID a customer sent, to upload to Twilio when registering their number."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    photo = get_setup_id(form_id)
    if photo is None:
        return back_to("/admin/setup-forms")
    extension = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}[photo.content_type]
    # no-store: the browser mustn't keep a copy, so it's gone when it's deleted here.
    return Response(content=photo.data, media_type=photo.content_type, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'inline; filename="id-{form_id}.{extension}"',
    })


@router.post("/setup-forms/{form_id}/id/delete")
def remove_setup_id(request: Request, form_id: int):
    """Delete a customer's ID photo now, like once Twilio has approved their number."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    delete_setup_id(form_id)
    return back_to("/admin/setup-forms")


@router.post("/setup-forms/{form_id}/delete")
def remove_setup_form(request: Request, form_id: int, back: str = Form("")):
    """Delete a setup form and its answers, once they're copied into the client."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    delete_setup_form(form_id)
    # Only ever back to an admin page, never somewhere a form could send us.
    return back_to(back if back.startswith("/admin/clients/") and back[15:].isdigit() else "/admin/setup-forms")


@router.get("/backup")
def backup(request: Request):
    """A copy of the whole database, to keep somewhere other than Render."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    filename = f"ask-jack-backup-{now_utc():%Y-%m-%d}.db"
    record_backup()
    return Response(
        content=backup_bytes(), media_type="application/vnd.sqlite3",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/clients")
def new_client(
    request: Request,
    business_name: str = Form(""),
    owner_mobile: str = Form(""),
    twilio_number: str = Form(""),
    plan: str = Form("pro"),
):
    if (blocked := admin_only(request)) is not None:
        return blocked
    mobile = uk_mobile(owner_mobile, owner_mobile)
    number = twilio_number.replace(" ", "")
    if plan not in PLANS:
        return clients_page(request, error="Please pick a plan.")
    if not business_name.strip() or mobile is None or not (number.startswith("+44") and number[1:].isdigit()):
        return clients_page(request, error="Please give a business name, a UK mobile, and a +44 Twilio number.")
    client_id = add_client(business_name.strip(), mobile, number, default_text_back(business_name.strip()), plan)
    if client_id is None:
        return clients_page(request, error="That Twilio number already belongs to a client.")
    return back_to(f"/admin/clients/{client_id}")


@router.get("/clients/{client_id}", response_class=HTMLResponse)
def client_page(request: Request, client_id: int, error: str = "", saved: str = ""):
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    if client is None:
        return back_to("/admin")
    today = uk_now(now_utc())
    month_start, _ = month_range(today.year, today.month)
    details = get_business_details(client_id)
    return page(
        request, "admin_client.html", tab="clients", client_row=client, details=details,
        # Bank details show only their last four digits until Change is tapped, unless something needs fixing.
        bank_ending="" if error or details is None else bank_ending(details.bank_details),
        plans=PLANS, next_numbers=upcoming_numbers(client_id), invoice_label=invoice_label, quote_label=quote_label,
        skip=skip_numbers(client_id), error=error, saved=saved, month=month_stats(client_id, month_start, now_utc()),
        from_form=from_form(client_id),
        test_account=is_my_test_account(client),
        billing_dates=billing_dates(client),
    )


def billing_dates(client):
    """Return (the day they went live, the day of their first payment) like "8 Dec 2026", or None if not live yet."""
    if client.live_since is None:
        return None
    live = to_uk(client.live_since)
    first_payment = live + timedelta(days=billing.FREE_DAYS)
    return live.strftime("%-d %b %Y"), first_payment.strftime("%-d %b %Y")


@router.post("/clients/{client_id}/go-live")
def go_live(request: Request, client_id: int, subscription: str = Form("")):
    """Start a client's free month in Stripe from today, now they're set up and working.

    They paid through a payment link, which started the free month when they signed up.
    Moving its end to 30 days from now means they get a full month of Jack actually working.
    """
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    if client is None:
        return back_to("/admin")
    if client.live_since is not None:
        return client_page(request, client_id, error="They're already live.")
    subscription = subscription.strip()
    now = now_utc()
    problem = billing.start_free_month(subscription, now)
    if problem:
        return client_page(request, client_id, error=problem)
    set_live(client_id, subscription, now)
    return back_to(f"/admin/clients/{client_id}?saved=live")


@router.post("/clients/{client_id}/subscription")
def returning_customer(request: Request, client_id: int, subscription: str = Form("")):
    """Turn a returning customer back on with the new subscription they signed up with.

    Signing up again starts a new subscription with a free month, but they've had theirs,
    so it ends straight away and Stripe takes their first payment now. The webhooks then
    follow the new subscription.
    """
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    if client is None:
        return back_to("/admin")
    if client.live_since is None:
        return client_page(request, client_id, error="They're not live yet: use Go live instead.")
    subscription = subscription.strip()
    if subscription == client.stripe_subscription:
        return client_page(request, client_id, error="That's already their subscription.")
    problem = billing.end_free_month(subscription)
    if problem:
        return client_page(request, client_id, error=problem)
    set_subscription(client_id, subscription)
    set_active(client_id, True)
    return back_to(f"/admin/clients/{client_id}?saved=returned")


def from_form(client_id):
    """What's left to do by hand from the setup form this client was made from, or None."""
    form = setup_form_for_client(client_id)
    if form is None:
        return None
    answers = form_answers(form)
    _, unread = family_numbers(answers["family_numbers"])
    return {"form": form, "to_do": still_to_do(answers, get_business_details(client_id) is not None, unread)}


@router.post("/clients/{client_id}")
def save_client(
    request: Request,
    client_id: int,
    business_name: str = Form(""),
    owner_mobile: str = Form(""),
    text_back_message: str = Form(""),
    active: str = Form(""),
    owner_name: str = Form(""),
    plan: str = Form(""),
):
    if (blocked := admin_only(request)) is not None:
        return blocked
    mobile = uk_mobile(owner_mobile, owner_mobile)
    # No plan sent means keep the one they're on.
    if plan and plan not in PLANS:
        return client_page(request, client_id, error="Please pick a plan.")
    if not business_name.strip() or mobile is None or not text_back_message.strip():
        return client_page(request, client_id, error="Please give a business name, a UK mobile and a message.")
    update_client(client_id, business_name.strip(), mobile, text_back_message.strip(), active == "yes")
    set_owner_name(client_id, owner_name)
    if plan:
        set_plan(client_id, plan)
    return back_to(f"/admin/clients/{client_id}?saved=client")


@router.post("/clients/{client_id}/details")
def save_details(
    request: Request,
    client_id: int,
    legal_name: str = Form(""),
    address: str = Form(""),
    ref_letters: str = Form(""),
    payment_days: str = Form("14"),
    bank_details: str = Form(""),
    contact: str = Form(""),
    brand_colour: str = Form("#b8975a"),
    invoice_start: str = Form("1"),
    quote_start: str = Form("1"),
    review_link: str = Form(""),
    show_breakdown: str = Form(""),
    pdf_style: str = Form("bold"),
    header_colour: str = Form("#1a1a1a"),
):
    if (blocked := admin_only(request)) is not None:
        return blocked
    problem, details = check_details({
        "legal_name": legal_name, "address": address, "ref_letters": ref_letters, "payment_days": payment_days,
        "bank_details": bank_details, "contact": contact, "brand_colour": brand_colour,
        "invoice_start": invoice_start, "quote_start": quote_start, "review_link": review_link,
        "show_breakdown": show_breakdown, "pdf_style": pdf_style, "header_colour": header_colour,
    })
    if problem:
        return client_page(request, client_id, error=problem)
    save_business_details(client_id, **details)
    return back_to(f"/admin/clients/{client_id}?saved=details")


@router.post("/clients/{client_id}/logo")
async def upload_logo(request: Request, client_id: int, logo: UploadFile = File(...)):
    """Save a client's logo for their PDFs, after checking it's a picture we can use."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    # Read one byte more than allowed, so a file that's too big is caught without reading it all.
    cleaned = clean_logo(await logo.read(MAX_UPLOAD_BYTES + 1))
    if cleaned is None:
        return client_page(request, client_id, error="That logo didn't work: use a PNG or JPG picture under 2MB.")
    if not set_logo(client_id, cleaned):
        return client_page(request, client_id, error="Save their quote and invoice details first, then add the logo.")
    return back_to(f"/admin/clients/{client_id}?saved=logo")


@router.post("/clients/{client_id}/logo/remove")
def remove_logo(request: Request, client_id: int):
    if (blocked := admin_only(request)) is not None:
        return blocked
    set_logo(client_id, None)
    return back_to(f"/admin/clients/{client_id}?saved=logo")


@router.get("/clients/{client_id}/preview.pdf")
def preview_quote(request: Request, client_id: int):
    """A sample quote in this client's style, to check before their customers see one."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    if client is None:
        return Response(status_code=404)
    return pdf_response(sample_quote_pdf(client), "example-quote.pdf")


@router.get("/clients/{client_id}/logo.png")
def logo_image(request: Request, client_id: int):
    """The logo, for the preview on the admin page."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    details = get_business_details(client_id)
    if details is None or details.logo is None:
        return Response(status_code=404)
    return Response(content=details.logo, media_type="image/png")


@router.post("/clients/{client_id}/skip")
def add_skip(request: Request, client_id: int, number: str = Form("")):
    if (blocked := admin_only(request)) is not None:
        return blocked
    phone = uk_mobile(number, number) or (number.replace(" ", "") if number.replace(" ", "").startswith("+44") else None)
    if phone is None:
        return client_page(request, client_id, error="Use a UK number, like 07700 900123 or +441514960000.")
    add_skip_number(client_id, phone)
    return back_to(f"/admin/clients/{client_id}?saved=family")


@router.post("/clients/{client_id}/skip/remove")
def remove_skip(request: Request, client_id: int, number: str = Form("")):
    if (blocked := admin_only(request)) is not None:
        return blocked
    remove_skip_number(client_id, number)
    return back_to(f"/admin/clients/{client_id}?saved=family")


def is_my_test_account(client):
    """True only for James's own account (his mobile), the one place made-up customers are allowed."""
    return bool(settings.ALERT_MOBILE) and client.owner_mobile == settings.ALERT_MOBILE


@router.post("/clients/{client_id}/sample-data")
def sample_data(request: Request, client_id: int, confirm: str = Form("")):
    """Swap James's own customers for 15 made-up ones, to try things out. Never a real client's."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    if client is None or not is_my_test_account(client):
        return back_to("/admin")
    if confirm.strip().upper() != "REPLACE":
        return client_page(request, client_id, error="To replace the customers, type REPLACE.")
    replace_with_samples(client_id)
    return back_to(f"/admin/clients/{client_id}?saved=samples")


@router.post("/clients/{client_id}/delete")
def delete(request: Request, client_id: int, confirm: str = Form("")):
    if (blocked := admin_only(request)) is not None:
        return blocked
    client = get_client(client_id)
    # Typing the name makes it hard to delete the wrong client by accident.
    if client is None or confirm.strip() != client.business_name:
        return client_page(request, client_id, error="To delete, type the business name exactly.")
    delete_client(client_id)
    return back_to("/admin")


# Accountants, who have their own pages at /firm (firm_page.py)


# How many clients the website says an accountant can try it with, for 60 days.
FREE_TO_TRY = 3


def firm_row(firm):
    """Return what the admin pages show about a firm."""
    counts = firms.numbers(firm)
    package = billing.firm_package(firm)
    return {"firm": firm, "status": firms.firm_status(firm, counts), "pays": package.pence if package else 0, **counts}


@router.get("/accountants", response_class=HTMLResponse)
def accountants(request: Request):
    if (blocked := admin_only(request)) is not None:
        return blocked
    return accountants_page(request)


def accountants_page(request, error="", typed=None):
    return page(
        request, "admin_accountants.html", tab="accountants", rows=[firm_row(firm) for firm in firms.all_firms()],
        # What was typed, so a mistake doesn't mean typing it all again.
        error=error, typed=typed or {"free_seats": FREE_TO_TRY},
        can_remind=bool(settings.WHATSAPP_RECEIPTS_TEMPLATE), enquiries=firms.enquiries(),
        due=firms.due_to_go(uk_now(now_utc()).date()),
    )


@router.post("/accountants/enquiries/{enquiry_id}")
def answer_enquiry(request: Request, enquiry_id: int, add: str = Form("")):
    """Add someone who filled in the form on askjack.uk, with a free trial, or take them off the list."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    asked = firms.get_enquiry(enquiry_id)
    if asked is None:
        return back_to("/admin/accountants")
    if add != "yes":
        firms.delete_enquiry(asked.id)
        return back_to("/admin/accountants?did=enquiry_gone")
    if problem := firm_problem(asked.firm_name, asked.mobile, FREE_TO_TRY):
        return accountants_page(request, error=problem)
    firm = firms.add_firm(**firm_details(asked.firm_name, asked.contact_name, asked.mobile, FREE_TO_TRY))
    firms.delete_enquiry(asked.id)
    return back_to(f"/admin/accountants/{firm.id}?did=firm_added")


@router.get("/accountants/{firm_id}", response_class=HTMLResponse)
def accountant(request: Request, firm_id: int):
    if (blocked := admin_only(request)) is not None:
        return blocked
    return accountant_page(request, firm_id)


def accountant_page(request, firm_id, error="", typed=None):
    """One firm: how they're doing, the message to send them, their details and Delete."""
    firm = firms.get_firm(firm_id)
    if firm is None:
        return back_to("/admin/accountants")
    hello = (
        f"Hi{' ' + firm.contact_name if firm.contact_name else ''}, your Ask Jack login is ready. "
        f"Go to {settings.PUBLIC_URL}/firm and type in your mobile, {pretty_phone(firm.mobile)}. We'll text you a code."
    )
    return page(
        request, "admin_accountant.html", tab="accountants", hello=hello, error=error,
        typed=typed or firm.model_dump(), added=to_uk(firm.time).strftime("%-d %b %Y"),
        free_until=to_uk(firms.free_until(firm)) if firm.terms_agreed_at else None, free_over=firms.trial_over(firm),
        leaves=firms.delete_on(firm), can_go=bool(firms.delete_on(firm) and firms.delete_on(firm) <= uk_now(now_utc()).date()),
        **firm_row(firm),
    )


def firm_problem(name, mobile, free_seats, firm_id=None):
    """Return what's wrong with a firm's details, or "" if they can be saved."""
    if not name.strip():
        return "Type the firm's name."
    number = uk_phone(mobile) or ""
    if not number.startswith("+447"):
        return "Use a UK mobile, like 07700 900123. We text their login codes to it."
    taken = firms.firm_by_mobile(number)
    if taken and taken.id != firm_id:
        return f"{taken.name} already logs in with that mobile."
    if not 0 <= free_seats <= 500:
        return "Free clients has to be a number from 0 to 500."
    return ""


def firm_details(name, contact_name, mobile, free_seats):
    return {"name": name.strip()[:80], "contact_name": contact_name.strip()[:60], "mobile": uk_phone(mobile), "free_seats": free_seats}


@router.post("/accountants")
def add_accountant(
    request: Request, name: str = Form(""), contact_name: str = Form(""), mobile: str = Form(""), free_seats: int = Form(0)
):
    if (blocked := admin_only(request)) is not None:
        return blocked
    if problem := firm_problem(name, mobile, free_seats):
        typed = {"name": name, "contact_name": contact_name, "mobile": mobile, "free_seats": free_seats}
        return accountants_page(request, error=problem, typed=typed)
    firm = firms.add_firm(**firm_details(name, contact_name, mobile, free_seats))
    return back_to(f"/admin/accountants/{firm.id}?did=firm_added")


@router.post("/accountants/{firm_id}")
def change_accountant(
    request: Request, firm_id: int, name: str = Form(""), contact_name: str = Form(""), mobile: str = Form(""),
    free_seats: int = Form(0),
):
    if (blocked := admin_only(request)) is not None:
        return blocked
    if problem := firm_problem(name, mobile, free_seats, firm_id):
        typed = {"name": name, "contact_name": contact_name, "mobile": mobile, "free_seats": free_seats}
        return accountant_page(request, firm_id, error=problem, typed=typed)
    firms.change_firm(firm_id, **firm_details(name, contact_name, mobile, free_seats))
    return back_to(f"/admin/accountants/{firm_id}?did=firm_saved")


@router.post("/accountants/{firm_id}/active")
def pause_accountant(request: Request, firm_id: int, active: str = Form("")):
    """Pause a firm, which logs them out and stops their clients sending receipts, or turn them back on."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    firms.change_firm(firm_id, active=active == "yes")
    return back_to(f"/admin/accountants/{firm_id}?did={'firm_on' if active == 'yes' else 'firm_paused'}")


@router.post("/accountants/{firm_id}/leaving")
def accountant_leaving(request: Request, firm_id: int, leaving: str = Form("")):
    """Mark a firm as leaving: no more receipts, 30 days to download, then Jack reminds James to delete them."""
    if (blocked := admin_only(request)) is not None:
        return blocked
    firm = firms.get_firm(firm_id)
    if firm is None:
        return back_to("/admin/accountants")
    if leaving != "yes":
        firms.change_firm(firm_id, leaving_at=None)
        return back_to(f"/admin/accountants/{firm_id}?did=firm_staying")
    if firm.stripe_subscription:
        return accountant_page(request, firm_id, error="They're still paying. Cancel their package in Stripe, and do this once it's ended.")
    if firm.leaving_at is None:
        firms.change_firm(firm_id, leaving_at=now_utc())
    return back_to(f"/admin/accountants/{firm_id}?did=firm_leaving")


@router.post("/accountants/{firm_id}/delete")
def delete_accountant(request: Request, firm_id: int, confirm: str = Form("")):
    if (blocked := admin_only(request)) is not None:
        return blocked
    firm = firms.get_firm(firm_id)
    if firm is None:
        return back_to("/admin/accountants")
    if confirm.strip() != firm.name:
        return accountant_page(request, firm_id, error="Nothing was deleted. Type the firm's name exactly as it's written here.")
    firms.delete_firm(firm_id)
    return back_to("/admin/accountants?did=firm_deleted")
