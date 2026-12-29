"""Reading a tradesperson's rough WhatsApp message into a quote, using Claude."""

import base64
import json
import re
import time
from contextvars import ContextVar
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import anthropic
from pydantic import BaseModel

import database
import diary
import expenses
import settings
from alerts import alert_james
from quotes import money, read_number, read_price_line, tidy_address, to_pence

AI_MODEL = "claude-sonnet-5-5"

# Which client the AI is working for right now, so each call's cost is logged
# against them. main.py sets it for every WhatsApp message.
current_client_id = ContextVar("current_client_id", default=None)
# Photos sent with the message being handled, as (type, bytes), so the AI can see them.
current_photos = ContextVar("current_photos", default=())

PHOTO_NOTE = (
    "\nThere may be photos of the job. Use them to describe the work, but never for a "
    "price, a quantity, a name, an address or a phone number: those only come from the words."
)

INSTRUCTIONS = """You read WhatsApp messages from a UK tradesperson who wants to quote a customer.
Pick out:
- customer_name: who the quote is for, as they wrote it.
- title: a short name for the job, like "Bathroom refit".
- job_code: 2 to 4 capital letters for the job, like BR for bathroom refit.
- price: the total price as a number only, with no £ sign, commas or words,
  like "1250" or "1250.50". It must be a number they wrote.
  Never work out, round or guess a price. Use null if there isn't one, if it's a
  range like "500-600", if they say they're not sure, or if they add extras with
  no price, like "plus parts".
- items: only when they don't give a total price. Things from their price list
  below that the job uses, with the name copied exactly from the list, and the
  quantity as a number they wrote ("3" for "3 days"). Use "1" only when they
  clearly mean one, like "a boiler service" or "a day". If they don't say how many
  days or hours ("some days", "a few hours"), leave items empty so we can ask.
  Never add a name that isn't on the list. Empty if they gave a total price.
- materials: the cost of materials as a number they wrote, or null.
- lines: each piece of work they mention, as short lines in their order.
If there's no customer name, use an empty string.

Their price list:
{price_list}"""


CHANGE_INSTRUCTIONS = """You update a UK tradesperson's draft quote.
You get the quote as JSON, then the change they want, in their own words.
Answer with the whole quote after the change, in the same fields:
- Keep everything they didn't ask to change exactly as it was.
- price: a number only, like "1250" or "1250.50". Keep the old price unless they
  give a new one. Never work out, round or guess a price: if they want a change
  that needs a new price but don't give one, keep the old price.
- lines: the full list of work after the change, in order."""


JOB_INSTRUCTIONS = """You read WhatsApp messages from a UK tradesperson logging a new job.
Pick out:
- customer_name: who the job is for, as they wrote it. Empty string if there isn't one.
- customer_phone: the customer's phone number exactly as written, or null.
- address: the job's address as written, with each part on a new line, or null.
- work: a short description of the work only, like "Leaking radiator in the kitchen".
  Leave out when it's booked for. Empty string if they don't say what the work is.
Never make up a phone number or address: use null if they didn't write one."""


ENQUIRY_INSTRUCTIONS = """You read WhatsApp messages a customer sent a UK tradesperson, which the
tradesperson has forwarded to you to save as a new job. The customer wrote them, so "I", "me"
and "my" mean the customer. Pick out:
- customer_name: the customer's name if they give it, like "Thanks, Sarah". Empty string if not.
- customer_phone: a phone number the customer wrote, exactly as written, or null.
- address: the address or postcode of the job as written, with each part on a new line, or null.
- work: a short description of the work they want, like "New tap in the kitchen".
  Empty string if they don't say.
Never make up a name, phone number or address: leave it empty or null if they didn't write one."""


BOOKING_INSTRUCTIONS = """You read when a UK tradesperson has booked a job in.
{today}
Answer with:
- date: the day the job starts, as YYYY-MM-DD. A weekday like "Friday" means the
  next time that day comes: today if today is that day and the time they give hasn't
  passed yet, otherwise that day next week. "Next Friday" means the Friday after that.
- time: the start time as HH:MM in 24-hour time, or null if they don't give one.
- end_date: the last day as YYYY-MM-DD for a job over several days ("Mon to Fri",
  "3 days"), or null for a one-day job.
- more_visits: only when they ask for the same job on separate days, like "tomorrow and again in
  2 weeks" or "every Monday for 3 weeks": each visit after the first, with its date and time
  (null if they don't give that visit its own time). Count "in 2 weeks" from the first visit,
  so it's the same weekday. Otherwise an empty list.
If they don't say a day at all, use null for date."""


ROUTER_INSTRUCTIONS = """A UK tradesperson has messaged their admin assistant, Jack, on WhatsApp.
Work out which one command they mean, and rewrite the message as that command.
Commands, with examples:
- LOG: save a new job or enquiry. "LOG Mrs Jones, 12 Elm Rd, leaking radiator"
- QUOTE: make a quote. "QUOTE Mr Smith boiler service 85"
- BOOK: book a job in. "BOOK Mrs Jones Tuesday 9am" or "BOOK J4 Tuesday 9am"
- MOVE: move a booked job. "MOVE J4 Thursday 2pm" or "MOVE Mrs Jones to Thursday 2pm"
- CANCEL: cancel a job. "CANCEL J4" or "CANCEL Mrs Jones"
- DONE: a job is finished. "DONE J4" or "DONE Mrs Jones"
- WEEK: what's booked this week, or on one day if they ask about one. "WEEK", "WEEK tomorrow", "WEEK thursday"
- OWED: who owes them money. "OWED"
- PAID: an invoice has been paid. "PAID INV-0244" or "PAID Mrs Jones"
- DEPOSIT: ask for a deposit on a quote, or a deposit (or part payment) has arrived, with PAID on the end.
  "DEPOSIT Q3 50", "DEPOSIT Mrs Jones 20%", "DEPOSIT Mrs Jones 50 PAID" ("Mrs Jones paid her 50 deposit"),
  or "DEPOSIT Mrs Jones OFF" to take it off. "DEPOSIT" on its own shows deposits still to come in.
- REMIND: text a customer who hasn't paid a reminder, or everyone overdue. "REMIND" or "REMIND Mrs Jones"
  ("Mrs Jones hasn't paid", "chase Mrs Jones for the money")
- CALL: get a customer's phone number to ring them. "CALL Q12" or "CALL Mrs Jones"
- PHONE: change a customer's phone number. "PHONE Mrs Jones 07700 900123"
- ADDRESS: change a customer's address. Put a colon after the name: "ADDRESS Mrs Jones: 12 Test Road, Liverpool"
- CUSTOMERS: show a customer's details, or list customers with no name. "CUSTOMERS Mrs Jones"
- JOB: change what an existing job is. Put a colon after the name: "JOB Emma Walsh: boiler service"
- NOTE: keep a note about a customer. Put a colon after the name: "NOTE Jack Copeland: key under the mat"
- SEND: text a final quote to the customer. "SEND Q12" or "SEND Mrs Jones"
- FINAL: finish a draft quote. "FINAL Q12" or "FINAL Mrs Jones"
- INVOICE: invoice a final quote. "INVOICE Q12" or "INVOICE Mrs Jones"
- CHANGE: change a quote. "CHANGE Q12 price is 1300"
- PRICE: save a standard price. "PRICE boiler service 85"
- PRICES: see saved prices. MARKUP: set materials markup. "MARKUP 15"
- EXPENSE: save something they bought for the business, with the shop, amount and what it's for.
  "EXPENSE Screwfix 42.50 materials" ("spent 42.50 at screwfix on materials")
- TAX: their money in and out for this tax quarter, or the last one. "TAX" or "TAX LAST"
- ACCOUNTANT: a private link to their records, to send to their accountant. "ACCOUNTANT" for this tax quarter,
  "ACCOUNTANT LAST" for last quarter, "ACCOUNTANT YEAR" for this tax year, "ACCOUNTANT LAST YEAR" for the one before.
- YEARLY: a job comes round every year, like a gas safety check, boiler service or EICR.
  "YEARLY J4 gas" or "YEARLY Mrs Jones boiler". Only add OK if they say the customer agreed to a reminder.
- DUE: which yearly checks are due soon. "DUE"
- REQUESTS: new job requests from their web page, or the page's link to give to customers.
  "REQUESTS", or "REQUESTS ON" or "REQUESTS OFF" only if they ask to turn the page on or off.
- UNDO: undo the last thing Jack did. PAGE: link to their web page. EXPORT: all their data.
Rules:
- command: the command word, or "NONE" if the message doesn't clearly ask for one of these.
- details: the rest of the command, using only their words, names and numbers. Never add a
  number, price, date or name they didn't write. Leave out greetings and filler."""


class RouteDraft(BaseModel):
    """The shape Claude must answer in when working out which command was meant."""

    command: str
    details: str


class VisitDraft(BaseModel):
    """One more visit for the same job, on another day."""

    date: str
    time: str | None


class BookingDraft(BaseModel):
    """The shape Claude must answer in when reading a booking."""

    date: str | None
    time: str | None
    end_date: str | None
    more_visits: list[VisitDraft] = []


# The most extra visits one message can book, so a misreading can't fill the diary.
MAX_MORE_VISITS = 5


class JobDraft(BaseModel):
    """The shape Claude must answer in when reading a new job."""

    customer_name: str
    customer_phone: str | None
    address: str | None
    work: str


class PricedItem(BaseModel):
    """One thing from the price list, and how many."""

    name: str
    quantity: str


class QuoteDraft(BaseModel):
    """The shape Claude must answer in."""

    customer_name: str
    title: str
    job_code: str
    price: str | None
    items: list[PricedItem]
    materials: str | None
    lines: list[str]


def prices_in(message):
    """Return every amount written in the message, in pence."""
    # A digit, then any more digits or commas, then maybe a decimal point and pence.
    amounts = re.findall(r"\d[\d,]*(?:\.\d+)?", message)
    return {to_pence(amount) for amount in amounts} - {None}


def ask_claude(message, system=INSTRUCTIONS, shape=None, photo_note=True):
    """Send the message to Claude and return its answer in shape, or None.

    shape is the Pydantic class to answer in: a QuoteDraft unless we say otherwise.
    photo_note adds the rule that photos never give prices; reading a price list turns it off.
    """
    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=30)
    started = time.perf_counter()
    response = client.beta.messages.parse(
        model=AI_MODEL,
        max_tokens=2000,
        system=system + (PHOTO_NOTE if photo_note and current_photos.get() else ""),
        messages=[{"role": "user", "content": with_photos(message)}],
        output_format=shape or QuoteDraft,
        # Picking out details is simple work, so Claude needn't think hard.
        output_config={"effort": "low"},
        # If Claude declines, another model tries instead of us getting nothing.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    record(system, shape, response, time.perf_counter() - started)
    # parsed_output is None if Claude refused or stopped early.
    return response.parsed_output


def with_photos(message):
    """Return the message for Claude, with any photos from this WhatsApp message first."""
    photos = current_photos.get()
    if not photos:
        return message
    pictures = [
        {"type": "image", "source": {"type": "base64", "media_type": kind, "data": base64.b64encode(data).decode()}}
        for kind, data in photos
    ]
    return [*pictures, {"type": "text", "text": message}]


def record(system, shape, response, seconds):
    """Log the call's cost details: tokens and time, never the message itself."""
    purpose = "change" if system == CHANGE_INSTRUCTIONS else (shape or QuoteDraft).__name__
    try:
        database.record_ai_call(
            current_client_id.get(),
            purpose,
            # The model that answered, which may be a fallback.
            response.model,
            response.usage.input_tokens,
            response.usage.output_tokens,
            round(seconds, 2),
        )
    except Exception as error:
        # A logging failure must never lose the tradesperson's quote.
        print(f"AI log failed: {type(error).__name__}", flush=True)


# Far more than a busy day's real use (20 to 40), so only something stuck or broken hits it.
MAX_AI_CALLS_PER_DAY = 150
# (client id, UK date) pairs James has already been told about, so he hears once a day.
limit_alerts_sent = set()


def over_daily_limit():
    """Return True if this message's client has used up today's AI calls, telling James the first time."""
    client_id = current_client_id.get()
    if client_id is None:
        return False
    used = database.count_ai_calls(client_id, database.now_utc() - timedelta(hours=24))
    if used < MAX_AI_CALLS_PER_DAY:
        return False
    # Blocked calls aren't logged, so the count sits at the limit: tell James once a day, not every message.
    today = (client_id, diary.uk_now(database.now_utc()).date())
    if today not in limit_alerts_sent:
        limit_alerts_sent.add(today)
        client = database.get_client(client_id)
        if client is not None:
            alert_james(client, f"hit the daily limit of {MAX_AI_CALLS_PER_DAY} AI calls. Check nothing's stuck.")
    return True


def safely_ask_claude(message, system=INSTRUCTIONS, shape=None, photo_note=True):
    """Return Claude's answer, or None if there's no key, the AI failed, or today's limit is reached."""
    if not settings.ANTHROPIC_API_KEY or over_daily_limit():
        return None
    try:
        return ask_claude(message, system, shape, photo_note)
    except anthropic.APIError as error:
        # Only the error's type: the message could include the customer's details.
        print(f"AI quote failed: {type(error).__name__}", flush=True)
        return None


RECEIPT_INSTRUCTIONS = """You read a photo of a receipt or bill a UK tradesperson paid for their business.
{today}
Pick out:
- is_receipt: false if the photo isn't a receipt or bill, or is too blurry to read.
- date: the date printed on it as YYYY-MM-DD, or null if you can't read one. UK receipts put
  the day first, so 03/04/26 is 3 April 2026.
- shop: who it's from, kept short, like "Screwfix" or "Shell". Empty string if you can't tell.
- total: the total paid, copied exactly as printed, like "42.50". Never add up the lines,
  round or guess it: null if the total isn't clear.
- vat: the VAT amount printed on it, copied exactly, like "7.08". Never work VAT out
  yourself: null if no VAT amount is printed.
- category: what the spending is mostly for, one of: {categories}.
  Pipes, fittings, cable, timber and other supplies are materials. Fuel, parking, tolls and
  van repairs are van. Workwear, boots and safety gear are clothing."""


class ReceiptDraft(BaseModel):
    """The shape Claude must answer in when reading a receipt."""

    is_receipt: bool
    date: str | None
    shop: str
    total: str | None
    vat: str | None
    category: str


def read_receipt(today):
    """Read a receipt from the photo sent with this message.

    Return a dict like expenses.read_typed_expense's, plus date_read (False if the date
    couldn't be read, so today was used), or None if it isn't a readable receipt.
    Nothing is saved until the tradesperson checks it and says YES.
    """
    draft = safely_ask_claude(
        "Read this receipt.",
        RECEIPT_INSTRUCTIONS.format(today=f"Today is {today:%Y-%m-%d}.", categories=", ".join(expenses.CATEGORIES)),
        ReceiptDraft,
        photo_note=False,
    )
    if draft is None or not draft.is_receipt:
        return None
    total = to_pence(draft.total or "")
    if total is None:
        return None
    vat = to_pence(draft.vat or "")
    # VAT can't be the whole total or more: leave it out rather than save something wrong.
    if vat is None or vat >= total:
        vat = 0
    spent_on = diary.parse_iso_date(draft.date)
    # A date in the future, or years back, is a misreading: use today and say so.
    date_read = spent_on is not None and today - timedelta(days=2 * 366) <= spent_on <= today
    return {
        "spent_on": spent_on if date_read else today,
        "shop": draft.shop.strip()[:60],
        "total_pence": total,
        "vat_pence": vat,
        "category": draft.category if draft.category in expenses.CATEGORIES else "other",
        "date_read": date_read,
    }


PRICE_LIST_INSTRUCTIONS = """You read a photo of a UK tradesperson's price list, or of a supplier's invoice or receipt.
List each item that has a price printed or written next to it.
- name: the item as written, kept short, like "22mm copper pipe 3m" or "Boiler service".
- price: the price for one of that item, copied exactly as shown, like "8.50" or "£85".
Never work a price out, round it or guess it. If a price isn't clear, leave that item out.
Leave out totals, subtotals, VAT, discounts, delivery charges and quantities.
If the photo isn't a list of prices, return no items."""

# More than this from one photo is probably a whole catalogue, not a price list to save.
MAX_PRICES_FROM_PHOTO = 50


class PriceListItem(BaseModel):
    name: str
    price: str


class PriceList(BaseModel):
    """The shape Claude answers in when reading a price list."""

    items: list[PriceListItem]


def read_price_list():
    """Read prices from the photo sent with this message. Return [(name, pence)], or None if the AI failed.

    Every price goes through the same check as typed ones, so anything that isn't a
    plain price is dropped. The tradesperson still checks the list before it's saved.
    """
    answer = safely_ask_claude(
        "Read the prices in this photo.", PRICE_LIST_INSTRUCTIONS, PriceList, photo_note=False
    )
    if answer is None:
        return None
    found = [read_price_line(f"{item.name} {item.price}") for item in answer.items[:MAX_PRICES_FROM_PHOTO]]
    return [price_for_one(*line) for line in found if line is not None]


# "radiator valve x2", "2 x radiator valve" or "radiator valve (x2)": a quantity printed with the item.
QUANTITY = re.compile(r"^(?:(?P<before>\d+)\s*x\s+(?P<rest>.+)|(?P<name>.+?)\s*\(?\s*x\s*(?P<after>\d+)\s*\)?)$")


def price_for_one(name, pence):
    """Return (name, pence) for ONE of an item, when an invoice line shows a quantity.

    "radiator valve x2" at £85 becomes "radiator valve" at £42.50. The dividing happens here,
    not in the AI, and only when it comes out to a whole penny; otherwise the line is kept as printed.
    """
    found = QUANTITY.match(name)
    if not found:
        return name, pence
    quantity = int(found["before"] or found["after"])
    item = (found["rest"] or found["name"]).strip()
    if quantity < 2 or pence % quantity or not item:
        return name, pence
    return item, pence // quantity


INVOICE_DETAILS_INSTRUCTIONS = """You read a photo of a UK tradesperson's own invoice or quote.
Pick out the details of the business SENDING it, never the customer it's addressed to.
- legal_name: the trader's name as printed, like "Dave Smith t/a Smith Plumbing", or their business name.
- address: the trader's postal address, one line each.
- bank_details: the bank name, account name, sort code and account number, exactly as printed, one per line.
- contact: the trader's phone number or email.
- payment_days: the number of days to pay, if it says, like 14 for "payment within 14 days".
- document_number: the invoice or quote number exactly as printed, like "INV-0243" or "243".
- is_quote: true if it's a quote or estimate, false if it's an invoice.
Copy everything exactly. Leave out anything you can't read clearly: never guess a number or a letter."""


class DetailsDraft(BaseModel):
    """The shape Claude answers in when reading a tradesperson's own invoice."""

    legal_name: str | None
    address: list[str]
    bank_details: list[str]
    contact: str | None
    payment_days: int | None
    document_number: str | None
    is_quote: bool


def read_invoice_details():
    """Read a tradesperson's own details from the photo sent with this message.

    Return a dict of what could be read (blank or missing parts left out), or None if the AI failed.
    The tradesperson checks it all before anything is saved.
    """
    draft = safely_ask_claude(
        "Read the sender's details from this invoice.", INVOICE_DETAILS_INSTRUCTIONS, DetailsDraft, photo_note=False
    )
    if draft is None:
        return None
    found = {
        "legal_name": (draft.legal_name or "").strip(),
        "address": "\n".join(line.strip() for line in draft.address if line.strip()),
        "bank_details": "\n".join(line.strip() for line in draft.bank_details if line.strip()),
        "contact": (draft.contact or "").strip(),
    }
    found = {name: value for name, value in found.items() if value}
    if draft.payment_days is not None and 0 < draft.payment_days <= 120:
        found["payment_days"] = draft.payment_days
    # "INV-0243" or "#243" is 243; anything else can't be carried on from, so it's left out.
    number = read_number(draft.document_number or "", ("INVOICE", "INV", "QUOTE", "Q"))
    if number is not None and number < 1_000_000:
        found["quote_number" if draft.is_quote else "invoice_number"] = number
    return found


def read_quote(message, typed=None, prices=(), markup_percent=0):
    """Turn a rough message into the same dict parse_quote makes, or None.

    typed is the part the tradesperson wrote, if message has more added to it.
    prices is their price list as (name, pence) pairs, and markup_percent goes on materials.
    """
    price_list = "\n".join(f"- {name}: {money(pence)}" for name, pence in prices) or "(none yet)"
    draft = safely_ask_claude(message, INSTRUCTIONS.format(price_list=price_list))
    # Every amount must be one the tradesperson wrote or saved, so the AI can't invent one.
    return tidy(draft, prices_in(typed or message), dict(prices), markup_percent)


def change_quote(quote, lines, change):
    """Apply a change in plain words to a saved quote. Return the new dict, or None."""
    current = {
        "customer_name": quote.customer_name,
        "title": quote.title,
        "job_code": quote.job_code,
        "price": f"{quote.total_pence / 100:.2f}",
        "lines": lines,
    }
    draft = safely_ask_claude(f"{json.dumps(current)}\nChange: {change}", CHANGE_INSTRUCTIONS)
    # The price can stay as it was, or be one they wrote in the change. Nothing else.
    return tidy(draft, prices_in(change) | {quote.total_pence})


def tidy(draft, allowed_prices, price_list=None, markup_percent=0):
    """Check Claude's QuoteDraft and return it as a quote dict, or None."""
    if draft is None or draft.customer_name.strip() == "":
        return None

    # The parts that make up the total, when Jack worked it out from their prices.
    breakdown = []
    if draft.price is not None:
        # A total they typed always wins, and has no parts to show.
        total_pence = to_pence(draft.price)
        if total_pence not in allowed_prices:
            return None
    elif not draft.items and draft.materials is None:
        # No price at all, like "Quote Mr Patel new tap": a draft with no price yet. The costs
        # are added later, on their page or with CHANGE, and it can't be made final until then.
        total_pence = 0
    else:
        added = add_up(draft, allowed_prices, price_list or {}, markup_percent)
        if added is None:
            return None
        total_pence, breakdown = added

    job_code = draft.job_code.strip().upper()[:4]
    if not (job_code.isalpha() and job_code.isascii()):
        job_code = "JOB"

    return {
        "customer_name": draft.customer_name.strip(),
        "title": draft.title.strip() or "Work",
        "job_code": job_code,
        "total_pence": total_pence,
        "lines": [line.strip() for line in draft.lines if line.strip()],
        "breakdown": breakdown,
    }


def add_up(draft, typed_amounts, price_list, markup_percent):
    """Work out the total from price list items and materials. Return (pence, parts), or None.

    The AI only says which items and how many; the adding up happens here. Each part is
    rounded to the penny and the total is the parts added up, so they always agree.
    parts is a list of {"item", "quantity", "unit_pence", "pence"}, to show on the quote if wanted.
    """
    if not draft.items and draft.materials is None:
        return None
    parts = []
    for item in draft.items:
        pence = price_list.get(item.name.strip().lower())
        quantity = to_pence(item.quantity)
        # The item must be on their list, and any quantity other than 1 must be one they typed.
        if pence is None or quantity is None or quantity > 100 * 100:
            return None
        if quantity != 100 and quantity not in typed_amounts:
            return None
        parts.append({
            "item": item.name.strip().lower(), "quantity": f"{Decimal(quantity) / 100:g}",
            "unit_pence": pence, "pence": to_penny(pence * Decimal(quantity) / 100),
        })
    if draft.materials is not None:
        materials = to_pence(draft.materials)
        if materials not in typed_amounts:
            return None
        # The markup is folded in: customers see what materials cost them, not the markup.
        parts.append({"item": "materials", "quantity": "", "unit_pence": None,
                      "pence": to_penny(materials * (1 + Decimal(markup_percent) / 100))})
    return sum(part["pence"] for part in parts), parts


def to_penny(amount):
    """Round an amount of pence to a whole penny, with halves going up, the way people expect."""
    return int(Decimal(amount).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def uk_mobile(number, message):
    """Return number as +447..., or None if it isn't a UK mobile written in message."""
    digits = "".join(c for c in number if c.isdigit())
    # The digits must be in what they typed, so the AI can't make a number up.
    if digits == "" or digits not in "".join(c for c in message if c.isdigit()):
        return None
    if digits.startswith("07") and len(digits) == 11:
        return "+44" + digits[1:]
    if digits.startswith("447") and len(digits) == 12:
        return "+" + digits
    return None


def tidy_name(name):
    """Give a name typed all in small letters capitals, like "test person" to "Test Person".

    A name with any capitals is left as typed, so "McDonald" and "de Souza" stay right.
    """
    name = name.strip()
    return name.title() if name == name.lower() else name


def read_job(message):
    """Turn a rough message about a new job into a dict for save_job, or None."""
    draft = safely_ask_claude(message, JOB_INSTRUCTIONS, JobDraft)
    if draft is None or draft.customer_name.strip() == "":
        return None
    address = (draft.address or "").strip()
    return {
        "customer_name": tidy_name(draft.customer_name),
        # "Book Mr Jones Friday 3pm" doesn't say what the work is, which the tradesperson can add later.
        "work": draft.work.strip() or "Job",
        "customer_phone": uk_mobile(draft.customer_phone or "", message),
        # An address must be one they wrote, at least in part, not one the AI made up.
        "address": tidy_address(address) if address and address.split()[0].lower() in message.lower() else None,
    }


def read_enquiry(message):
    """Read a customer's forwarded messages into a dict for save_job, or None if the AI failed.

    Unlike read_job, the name can be missing: Jack asks the tradesperson for it.
    """
    draft = safely_ask_claude(message, ENQUIRY_INSTRUCTIONS, JobDraft)
    if draft is None:
        return None
    address = (draft.address or "").strip()
    return {
        "customer_name": draft.customer_name.strip(),
        "work": draft.work.strip() or "Enquiry",
        "customer_phone": uk_mobile(draft.customer_phone or "", message),
        # The same check as read_job: only an address the customer really wrote.
        "address": tidy_address(address) if address and address.split()[0].lower() in message.lower() else None,
    }


def read_booking(message, now_uk):
    """Return (start, end date) for when a job is booked, or None if it's unclear.

    "Tomorrow 10am and again in 2 weeks" has more visits, which follow as their own
    (start, end date) pairs: (start, end date, (start, None)).
    now_uk is the time now in the UK, which Claude needs to work out "next Monday".
    """
    today = f"Today is {now_uk:%A} {now_uk:%Y-%m-%d}, and the time is {now_uk:%H:%M}."
    draft = safely_ask_claude(message, BOOKING_INSTRUCTIONS.format(today=today), BookingDraft)
    if draft is None:
        return None
    day = diary.parse_iso_date(draft.date)
    if day is None:
        return None
    # Claude reads the words, but the code checks the dates make sense.
    first_time = diary.parse_iso_time(draft.time)
    first = diary.check_booking(day, first_time, diary.parse_iso_date(draft.end_date), now_uk.date())
    if first is None or not draft.more_visits:
        return first
    more, days = [], {day}
    for visit in draft.more_visits:
        later = diary.parse_iso_date(visit.date)
        # Same time as the first visit unless they said otherwise.
        booked = later and later > day and later not in days and diary.check_booking(
            later, diary.parse_iso_time(visit.time) or first_time, None, now_uk.date())
        if not booked:
            # Better to ask again than to book some of the visits and not others.
            return None
        days.add(later)
        more.append(booked)
    return (*first, *more) if len(more) <= MAX_MORE_VISITS else None


# Commands a plain message can be turned into. Not ALERTS or MENU, which need exact words.
ROUTABLE = {
    "LOG", "QUOTE", "BOOK", "MOVE", "CANCEL", "DONE", "WEEK", "OWED", "PAID", "REMIND", "CALL", "PHONE", "ADDRESS", "CUSTOMERS", "JOB", "NOTE", "SEND",
    "FINAL", "INVOICE", "CHANGE", "PRICE", "PRICES", "MARKUP", "UNDO", "PAGE", "EXPORT", "EXPENSE", "TAX",
    "ACCOUNTANT", "YEARLY", "DUE", "REQUESTS", "DEPOSIT",
}


def numbers_in(text):
    """Return every run of digits in some text, like {"12", "0244"}."""
    return set(re.findall(r"\d+", text.replace(",", "")))


class WhyDraft(BaseModel):
    """The shape Claude must answer in when explaining Jack's last reply."""

    explanation: str


WHY_INSTRUCTIONS = """You are Jack, a UK tradesperson's admin assistant on WhatsApp. They have just
asked "why?" or "what do you mean?" about your last reply. Explain it like a helpful workmate:
- In 1 to 3 short sentences, plain words, no jargon or code names.
- Say why you answered that way, from their message and your reply only. Don't guess at things
  you can't see, like what's in their diary.
- If you didn't understand them or got it wrong, say so honestly and give one example of what
  to send instead, using the commands below. If you did something by mistake, say they can send UNDO.
- Never promise to do something; you're only explaining.

What Jack can do:
""" + ROUTER_INSTRUCTIONS.split("Commands, with examples:\n", 1)[1].split("\nRules:", 1)[0]


def explain_reply(message, reply):
    """Return a short explanation of why Jack gave that reply, or None if the AI can't."""
    draft = safely_ask_claude(f"Their message: {message}\n\nYour reply: {reply}", WHY_INSTRUCTIONS, WhyDraft)
    if draft is None or not draft.explanation.strip():
        return None
    return draft.explanation.strip()[:600]


class AnswerCheck(BaseModel):
    """The shape Claude must answer in when checking if a message answers Jack's question."""

    is_answer: bool


ANSWER_INSTRUCTIONS = """Jack, a UK tradesperson's admin assistant on WhatsApp, asked them a question.
Work out if their next message answers it, or if they've moved on to something else.
- is_answer: true if the message answers the question, however short, rough or misspelt, or if it
  says no, not now or not sure, or corrects what Jack asked about. False if it tells Jack about
  something else, like another customer, a payment, a finished job or a cost, or asks him to do
  or look up something else. If you can't tell, answer true."""


def is_answer(question, message):
    """Return False if a message has clearly moved on from Jack's question. True if the AI can't say."""
    draft = safely_ask_claude(f"Jack's question: {question}\n\nTheir message: {message}", ANSWER_INSTRUCTIONS, AnswerCheck)
    return True if draft is None else draft.is_answer


def route_message(message):
    """Return (command, details) for what a plain message means, or None if it's unclear.

    The command then runs with all its usual checks, so this only decides which one.
    """
    draft = safely_ask_claude(message, ROUTER_INSTRUCTIONS, RouteDraft)
    if draft is None:
        return None
    command = draft.command.strip().upper()
    details = draft.details.strip()
    if command not in ROUTABLE:
        return None
    # Every number must be one they wrote, so a misreading can't invent a price or a quote.
    if not numbers_in(details) <= numbers_in(message):
        return None
    return command, details
