"""The accountants' own web pages, at /firm. firms.py has the rules.

They log in with their mobile and a code sent by text, since most will be at a computer. Every
page looks people up by firm as well as by id, so one firm can never open another's clients
by changing the number in the address.
"""

from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

import accountant
import billing
import database
import expenses
import firm_chat
import firms
import settings
from accountant_page import private, record_parts, records_file, spreadsheet_file, today, zip_file
from alerts import note_problem, try_send
from diary import parse_iso_date, to_uk
from export import make_firm_client_export, receipt_file, safe_name
from quotes import money, to_pence, uk_date, uk_phone
from web import page

router = APIRouter(prefix="/firm")

COOKIE = "firm"
# The mobile we've just texted a code to, so the page that asks for the code can be refreshed.
MOBILE_COOKIE = "firm_mobile"
# A pasted list of clients can be this long at once.
MAX_NAMES = 200


def firm_only(request):
    """Return (firm, None) if this browser is logged in as a firm, or (None, where to send them instead)."""
    firm = firms.firm_for_session(request.cookies.get(COOKIE))
    if firm is None:
        return None, RedirectResponse("/firm/login", status_code=303)
    if firm.terms_agreed_at is None:
        return None, RedirectResponse("/firm/terms", status_code=303)
    return firm, None


def go_to(path, did="", number=0, period=""):
    """Go back to a page after a button, with a word for the message to show. Never a name."""
    parts = [f"period={period}"] * bool(period) + [f"did={did}"] * bool(did) + [f"n={number}"] * bool(number)
    return RedirectResponse(f"{path}?{'&'.join(parts)}" if parts else path, status_code=303)


def not_found(request):
    return private(page(
        request, "message.html", status_code=404, heading="Not found", link=("/firm", "Back to your clients"),
        text="They may have disconnected or been deleted.",
    ))


# Logging in


def send_code(mobile):
    """Text a login code, if a firm uses this mobile."""
    firm = firms.firm_by_mobile(mobile)
    if firm is None or not firm.active or not settings.WHATSAPP_NUMBER or firms.code_just_sent(firm):
        return
    code = firms.make_login_code(firm)
    if code is None:
        note_problem(None, f"{firm.name} asked for too many login codes today.")
        return
    text = f"{code} is your Ask Jack login code. It works for 10 minutes. Don't share it with anyone."
    if not try_send(mobile, text, settings.WHATSAPP_NUMBER):
        note_problem(None, f"A login code to {firm.name} didn't send.")


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, step: str = ""):
    """Ask for their mobile, then for the code we texted. step says what just happened: sent, again, wrong or new."""
    if firms.firm_for_session(request.cookies.get(COOKIE)):
        # Already in, like after a double tap on Log in: the first one worked.
        return private(RedirectResponse("/firm", status_code=303))
    mobile = "" if step == "new" else uk_phone(request.cookies.get(MOBILE_COOKIE) or "") or ""
    return private(page(
        request, "firm_login.html", mobile=mobile, step=step, error="",
        # Following a link from another site leaves the login cookie behind. Loading once more brings it.
        from_elsewhere=request.headers.get("sec-fetch-site") == "cross-site",
        whatsapp_code=whatsapp_link(firm_chat.LOGIN_WORDS) if settings.WHATSAPP_NUMBER else "",
    ))


@router.post("/login", response_class=HTMLResponse)
def ask_for_code(request: Request, background: BackgroundTasks, mobile: str = Form(""), again: str = Form("")):
    """Send a code. The answer's the same whether or not we know the mobile, so nobody can find out who uses Ask Jack."""
    number = uk_phone(mobile)
    if not number:
        return private(page(
            request, "firm_login.html", mobile="", step="", typed=mobile, error="That doesn't look like a UK mobile, like 07700 900123.",
        ))
    # In the background, so a mobile we know doesn't take longer to answer.
    background.add_task(send_code, number)
    # On to a page of its own, so refreshing it doesn't send another code.
    response = RedirectResponse(f"/firm/login?step={'again' if again else 'sent'}", status_code=303)
    response.set_cookie(MOBILE_COOKIE, number, max_age=int(firms.LOGIN_CODE_LASTS.total_seconds()), path="/firm/login",
                        httponly=True, secure=True, samesite="strict")
    return response


@router.post("/login/code", response_class=HTMLResponse)
def log_in(request: Request, mobile: str = Form(""), code: str = Form("")):
    number = uk_phone(mobile) or ""
    token = firms.use_login_code(number, code.replace(" ", ""))
    if token is None:
        return RedirectResponse("/firm/login?step=wrong", status_code=303)
    response = RedirectResponse("/firm", status_code=303)
    # strict: never sent from another site, even by following a link, as this opens many people's records.
    response.set_cookie(COOKIE, token, max_age=int(firms.SESSION_LASTS.total_seconds()), path="/firm",
                        httponly=True, secure=True, samesite="strict")
    response.delete_cookie(MOBILE_COOKIE, path="/firm/login")
    return response


@router.post("/logout")
def log_out(request: Request):
    firms.end_firm_session(request.cookies.get(COOKIE) or "")
    response = RedirectResponse("/firm/login", status_code=303)
    response.delete_cookie(COOKIE, path="/firm")
    return response


@router.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    """The terms and data protection contract. Anyone can read them; a logged-in firm can agree."""
    firm = firms.firm_for_session(request.cookies.get(COOKIE))
    return private(page(request, "firm_terms.html", firm=firm, packages=billing.FIRM_PACKAGES, free_days=firms.FREE_DAYS, agreed=bool(firm and firm.terms_agreed_at)))


@router.post("/terms")
def agree_to_terms(request: Request, agree: str = Form("")):
    firm = firms.firm_for_session(request.cookies.get(COOKIE))
    if firm is None:
        return RedirectResponse("/firm/login", status_code=303)
    if agree == "yes" and firm.terms_agreed_at is None:
        firms.change_firm(firm.id, terms_agreed_at=database.now_utc())
    return RedirectResponse("/firm", status_code=303)


# Everyone they can see


def whatsapp_link(words):
    """Return a link that opens WhatsApp with a message to Jack ready to send."""
    return f"https://wa.me/{(settings.WHATSAPP_NUMBER or '').lstrip('+')}?text={quote(words)}"


def invite_link(client):
    return whatsapp_link(f"JOIN {client.code}")


def connect_link(firm):
    return whatsapp_link(f"CONNECT {firm.code}")


def trade_row(client, period):
    records = accountant.records_for(client, period)
    saved = [expense.time for expense in database.expenses_for(client.id)]
    status, colour, needs_you = firms.trade_status(records, max(saved, default=None), today())
    return {
        "name": client.business_name, "path": f"/firm/trades/{client.id}", "status": status, "colour": colour, "needs_you": needs_you,
        "line": f"{money(records['figures']['income_pence'])} in, {money(records['figures']['spent_pence'])} out",
    }


def client_row(client, period, covered, stopped=False):
    everything = firms.receipts_of(client.id)
    receipts = [r for r in everything if period.start <= r.spent_on < period.end]
    status, colour, needs_you = firms.client_status(client, receipts, sum(bool(r.check) for r in everything))
    if client.status != "left" and not covered:
        # When the firm is leaving or its free trial is over, everyone has stopped: the page says why at the top.
        status, colour, needs_you = ("Stopped", "draft", False) if stopped else ("Over your limit", "overdue", True)
    return {
        "name": client.name, "path": f"/firm/clients/{client.id}", "status": status, "colour": colour, "needs_you": needs_you,
        "line": f"{expenses.plural(len(receipts), 'receipt')}, {money(sum(r.total_pence or 0 for r in receipts))}" if receipts else "",
    }


def periods_for(key):
    """Return what every page with a date picker needs."""
    day = today()
    chosen = accountant.find_period(key, day)
    return {"chosen": chosen, "quarters": accountant.quarters(day), "years": accountant.years(day), "so_far": chosen.end > day}


@router.get("", response_class=HTMLResponse)
def home(request: Request, period: str = ""):
    """Everyone they can see and how each is doing, the ones needing something first."""
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    dates = periods_for(period)
    trades = [trade_row(client, dates["chosen"]) for client in firms.trades_of(firm.id)]
    people = firms.clients_of(firm.id)
    clients = [client_row(client, dates["chosen"], firms.covered(client), firms.seats(firm) == 0) for client in people]
    # sort() keeps the order of equals, so each half stays in order of name.
    for rows in (trades, clients):
        rows.sort(key=lambda row: not row["needs_you"])
    return private(page(
        request, "firm_home.html", firm=firm, leaves=firms.delete_on(firm),
        free_until=to_uk(firms.free_until(firm)), free_over=firms.trial_over(firm), trades=trades, clients=clients, connect=connect_link(firm),
        seats=firms.seats(firm), used=len(firms.using_seats(people)),
        # Someone already paying changes package in Stripe. Another payment link would charge them twice.
        packages=[] if firm.stripe_subscription else [(package, billing.firm_pay_link(firm, package)) for package in billing.FIRM_PACKAGES],
        package=billing.firm_package(firm), portal=billing.FIRM_PORTAL if firm.stripe_subscription else "", **dates,
    ))


def client_parts(client, period, folder=""):
    """Yield the files in one client's zip as (name, bytes): the spreadsheet, then each receipt photo."""
    receipts = firms.receipts_of(client.id, period.start, period.end)
    with_photo = firms.receipts_with_photos(client.id)
    yield f"{folder}{client_file_name(client, period)}.xlsx", make_firm_client_export(client.name, period, receipts, with_photo)
    for receipt in receipts:
        data = firms.receipt_photo(client.id, receipt.id) if receipt.id in with_photo else None
        if data:
            yield folder + receipt_file(receipt), data


def client_file_name(client, period):
    # Plain letters only, because a header can't hold every character a name can.
    name = "".join(letter if letter.isascii() and letter.isalnum() else "-" for letter in client.name).strip("-")
    return f"{name or 'Client'}-{period.start}-to-{period.last_day}"


@router.get("/everyone.zip")
def everyone(request: Request, period: str = ""):
    """Everything for a period in one zip, with a folder for each person."""
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    chosen = accountant.find_period(period, today())
    trades, clients = firms.trades_of(firm.id), firms.clients_of(firm.id)

    def parts():
        used = set()

        def folder(name):
            # Dots at the ends go too: a folder called ".." would unzip somewhere it shouldn't.
            base = tidy = safe_name(name).strip(" .") or "Client"
            count = 1
            while tidy.lower() in used:
                count += 1
                tidy = f"{base} ({count})"
            used.add(tidy.lower())
            return tidy + "/"

        for trade in trades:
            yield from record_parts(trade, chosen, folder(trade.business_name))
        for client in clients:
            if firms.receipts_of(client.id, chosen.start, chosen.end):
                yield from client_parts(client, chosen, folder(client.name))

    return zip_file(f"Everyone-{chosen.start}-to-{chosen.last_day}", parts())


# One connected tradesperson


@router.get("/trades/{client_id}", response_class=HTMLResponse)
def trade_page(request: Request, client_id: int, period: str = ""):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    trade = firms.trade_of(firm.id, client_id)
    if trade is None:
        return not_found(request)
    dates = periods_for(period)
    records = accountant.records_for(trade, dates["chosen"])
    return private(page(
        request, "firm_trade.html", firm=firm, trade=trade, figures=records["figures"], photos=len(records["photo_ids"]),
        missing=len(records["expenses"]) - len(records["photo_ids"]), anything=accountant.has_records(records),
        money=money, not_hmrc="Jack doesn't send anything to HMRC.", **dates,
    ))


@router.get("/trades/{client_id}/records.{kind}")
def trade_records(request: Request, client_id: int, kind: str, period: str = ""):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    trade = firms.trade_of(firm.id, client_id)
    if trade is None or kind not in ("xlsx", "zip"):
        return not_found(request)
    return records_file(trade, accountant.find_period(period, today()), kind)


# Their own clients, who send Jack receipts


@router.post("/clients")
def add_clients(request: Request, names: str = Form("")):
    """Add clients, one name a line, so a whole list can be pasted in."""
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    wanted = [" ".join(line.split())[:80] for line in names.splitlines() if line.strip()]
    if not wanted:
        return go_to("/firm", "no_names")
    # All or none, so they never have to work out which ones went in.
    if len(wanted) > MAX_NAMES or len(firms.using_seats(firms.clients_of(firm.id))) + len(wanted) > firms.seats(firm):
        return go_to("/firm", "no_room")
    added = [client for name in wanted if (client := firms.add_firm_client(firm, name))]
    if len(added) == 1:
        return go_to(f"/firm/clients/{added[0].id}", "clients_added", 1)
    return go_to("/firm", "clients_added", len(added))


@router.get("/clients/{client_id}", response_class=HTMLResponse)
def client_page(request: Request, client_id: int, period: str = ""):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    if client is None:
        return not_found(request)
    dates = periods_for(period)
    everything = firms.receipts_of(client.id)
    receipts = [r for r in everything if dates["chosen"].start <= r.spent_on < dates["chosen"].end]
    heard = firms.last_heard(client)
    totals = [(label, sum(r.total_pence or 0 for r in receipts if r.category == key)) for key, label in expenses.CATEGORIES.items()]
    return private(page(
        request, "firm_client.html", firm=firm, person=client, invite=invite_link(client),
        # Ones to check come first, whatever their date: a date Jack couldn't read may be the thing to check.
        to_check=[r for r in everything if r.check], receipts=[r for r in reversed(receipts) if not r.check], count=len(receipts),
        photos=firms.receipts_with_photos(client.id), total=sum(r.total_pence or 0 for r in receipts), vat=sum(r.vat_pence for r in receipts),
        totals=[(label, pence) for label, pence in totals if pence], heard=uk_date(to_uk(heard)) if heard else "",
        why_not_remind=firm_chat.why_not_remind(client, database.now_utc()),
        reminded=uk_date(to_uk(client.reminded_at)) if client.reminded_at else "",
        categories=expenses.CATEGORIES, money=money, uk_date=uk_date, **dates,
    ))


@router.get("/clients/{client_id}/records.{kind}")
def client_records(request: Request, client_id: int, kind: str, period: str = ""):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    if client is None or kind not in ("xlsx", "zip"):
        return not_found(request)
    chosen = accountant.find_period(period, today())
    name = client_file_name(client, chosen)
    if kind == "zip":
        return zip_file(name, client_parts(client, chosen))
    receipts = firms.receipts_of(client.id, chosen.start, chosen.end)
    return spreadsheet_file(name, make_firm_client_export(client.name, chosen, receipts, firms.receipts_with_photos(client.id)))


@router.get("/clients/{client_id}/receipts/{receipt_id}.jpg")
def client_photo(request: Request, client_id: int, receipt_id: int):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    photo = firms.receipt_photo(client.id, receipt_id) if client else None
    if not photo:
        return not_found(request)
    return private(Response(photo, media_type="image/jpeg"))


@router.post("/clients/{client_id}/receipts/{receipt_id}")
def save_receipt(
    request: Request, client_id: int, receipt_id: int, spent_on: str = Form(""), shop: str = Form(""),
    total: str = Form(""), vat: str = Form(""), category: str = Form(""), period: str = Form(""),
):
    """The firm has checked a receipt against its photo, and maybe put something right."""
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    if client is None:
        return not_found(request)
    period = accountant.find_period(period, today()).key
    path, day, total_pence = f"/firm/clients/{client.id}", parse_iso_date(spent_on), to_pence(total)
    vat_pence = to_pence(vat) if vat.strip() not in ("", "0", "0.00") else 0
    if day is None or total_pence is None or vat_pence is None or vat_pence >= total_pence or category not in expenses.CATEGORIES:
        return go_to(path, "receipt_bad", period=period)
    saved = firms.change_receipt(client.id, receipt_id, spent_on=day, shop=" ".join(shop.split())[:60], total_pence=total_pence,
                                 vat_pence=vat_pence, category=category, check="")
    return go_to(path, "receipt_saved" if saved else "nothing", period=period)


@router.post("/clients/{client_id}/receipts/{receipt_id}/delete")
def remove_receipt(request: Request, client_id: int, receipt_id: int, period: str = Form("")):
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    if client is None:
        return not_found(request)
    gone = firms.delete_receipt(client.id, receipt_id)
    return go_to(f"/firm/clients/{client.id}", "receipt_deleted" if gone else "nothing",
                 period=accountant.find_period(period, today()).key)


@router.post("/clients/{client_id}/{action}")
def do_to_client(request: Request, client_id: int, action: str, name: str = Form("")):
    """The buttons on a client's page: rename, remind, a new invite link, or delete."""
    firm, elsewhere = firm_only(request)
    if firm is None:
        return elsewhere
    client = firms.get_firm_client(firm.id, client_id)
    if client is None:
        return not_found(request)
    path = f"/firm/clients/{client.id}"
    if action == "name":
        if not name.strip():
            return go_to(path, "no_names")
        firms.change_firm_client(client.id, name=" ".join(name.split())[:80])
        return go_to(path, "firm_saved")
    if action == "remind":
        # Checked again here, as the page may have been open for days.
        sent = not firm_chat.why_not_remind(client, database.now_utc()) and firm_chat.remind(client)
        return go_to(path, "reminder_sent" if sent else "reminder_failed")
    if action == "invite":
        # Someone who left counts towards the limit again once they're invited back.
        if client.status == "left" and len(firms.using_seats(firms.clients_of(firm.id))) >= firms.seats(firm):
            return go_to(path, "no_room")
        firms.new_invite(client.id)
        return go_to(path, "new_link")
    if action == "delete":
        firms.delete_firm_client(firm.id, client.id)
        return go_to("/firm", "client_deleted")
    return not_found(request)
