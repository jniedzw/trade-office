"""Jack on WhatsApp: the commands a tradesperson sends, and Jack's replies.

main.py receives each message and hands it to whatsapp_reply here.
"""

import json
import difflib
import re
import time
from datetime import date, timedelta
from typing import NamedTuple

import accountant
import ai
import firm_chat
import firms
import expenses
import export
import yearly
import deposits
import settings
import visit_requests
from ai import (
    change_quote, read_booking, read_enquiry, read_invoice_details, read_job, read_price_list, read_quote,
    read_receipt, explain_reply, is_answer, route_message, uk_mobile,
)
from alerts import alert_james, note_problem, try_send, warn_bank_change
from database import (
    LOGIN_LINK_MINUTES,
    SESSION_DAYS,
    create_admin_link,
    customers_for,
    name_key,
    photos_for,
    quotes_for_job,
    open_quotes,
    quotes_to_book,
    quotes_to_invoice,
    mark_reminded,
    is_opted_out,
    mark_quote_sent,
    cancel_job,
    as_utc,
    reopen_job,
    get_invoice,
    get_invoice_by_number,
    remember_change,
    snapshot,
    undo_last_change,
    final_quote_for_job,
    link_quote_to_job,
    jobs_for_customer,
    mark_job_done,
    get_job_by_number,
    get_quote_by_number,
    quotes_for_customer,
    same_customer,
    create_login_link,
    ask_question,
    book_job,
    booked_jobs,
    count_jobs_today,
    count_quotes_today,
    delete_price,
    finish_quote,
    get_business_details,
    forget_held_photos,
    held_photos,
    hold_photo,
    add_job_photo,
    forget_forwards,
    held_forwards,
    hold_forward,
    set_job_customer,
    save_business_details,
    get_client_by_owner,
    get_invoice_for_quote,
    get_invoice,
    get_invoice_by_number,
    mark_client_seen,
    mark_invoice_sent,
    get_job,
    get_prices,
    get_quote,
    get_quote_lines,
    mark_paid,
    now_utc,
    pop_question,
    save_invoice,
    save_job,
    save_quote,
    set_markup,
    set_price,
    set_reminders,
    set_whatsapp_alerts,
    unpaid_invoices,
    update_quote,
    active_clients,
    save_misunderstood,
    set_customer_address,
    set_job_work,
    update_job,
    new_requests,
    request_for_job,
    deposits_waiting,
    set_deposit,
    set_switch,
    name_clash,
    set_job_customer_name,
    set_quote_customer,
    remember_exchange,
    recent_exchange,
    latest_open_job,
    remember_customer,
    recent_customer,
    save_customer_notes,
    set_customer_phone,
    get_expense,
    expenses_for,
    save_expense,
    forget_receipt_photo,
    hold_receipt_photo,
    remove_yearly,
    set_yearly,
    yearly_for_job,
    get_yearly,
    yearly_consent,
)
from details_form import check_details
from photos import clean_photo
from followups import daytime, send_nudge
from diary import calendar_days, day_name, days_late, due_day, to_uk, uk_now, week_ahead, week_days, when
from menu import HELP_TEXT, MENU_GROUPS, command_for_title, group_text
from quotes import (
    deposit_asked,
    deposit_paid,
    left_to_pay,
    CUSTOMER_LINK_DAYS,
    shown_name,
    QUOTE_FORMAT_HELP,
    QUOTE_HELP,
    customer_quote_link,
    invoice_label,
    job_label,
    money,
    parse_job,
    parse_quote,
    quote_label,
    read_number,
    read_price_line,
    signed_link,
    tidy_address,
    to_pence,
    uk_date,
    uk_phone,
)
from plans import plan_includes
from pdfs import DEFAULT_ACCENT
from sms import download_media, send_whatsapp, send_whatsapp_buttons, wait_until_sent
from summary import month_reply_text
from voice import from_the_command, transcribe

# Far more quotes than a tradesperson makes in a day, so only a fault or misuse hits it.
MAX_QUOTES_PER_DAY = 50

WHATSAPP_NOT_A_CLIENT = "Hi, this is Ask Jack, admin for UK tradespeople. See askjack.uk or email hello@askjack.uk."


class Reply(NamedTuple):
    """What Jack sends back: words, maybe a PDF link, and maybe buttons."""

    text: str
    link: str | None = None
    # A button template's ID, and what fills its gaps besides the words in {{1}}.
    buttons: tuple[str, dict] | None = None


def buttons_for(template, number):
    """Return buttons for a quote or job, or None if that template isn't set up."""
    return (template, {"2": str(number)}) if template else None


def briefing(client):
    """Return the owner's day at a glance: a greeting, today's jobs, and what's owed."""
    now = uk_now(now_utc())
    hello = "Morning" if now.hour < 12 else "Afternoon" if now.hour < 17 else "Evening"
    lines = [f"{hello} {client.owner_name}.".replace(" .", ".")]

    week = week_days(booked_jobs(client.id, now_utc()), now.date())
    todays = week[0][1] if week and week[0][0] == now.date() else []
    if todays:
        lines.append("Today:")
        for at, job in todays[:4]:
            where = f" ({job.address.splitlines()[0]})" if job.address else ""
            lines.append(f"{at + ' ' if at else ''}{job.customer_name}: {job.work}{where}")
        if len(todays) > 4:
            lines.append(f"...and {len(todays) - 4} more. Send WEEK for all of them.")
    elif week:
        day, jobs = week[0]
        at, job = jobs[0]
        lines.append(f"Nothing booked today. Next: {day_name(day)}{', ' + at if at else ''}, {job.customer_name}.")
    else:
        lines.append("Nothing booked this week.")

    requests = new_requests(client.id)
    if requests:
        lines.append(f"{len(requests)} new job request{'s' if len(requests) > 1 else ''} waiting. Send REQUESTS to see.")
    invoices = unpaid_invoices(client.id)
    if invoices:
        late = sum(1 for invoice in invoices if days_overdue(client, invoice) > 0)
        total = money(sum(invoice["owed_pence"] for invoice in invoices))
        lines.append(f"{total} owed to you" + (f", {late} overdue." if late else "."))
    waiting = deposits_waiting(client.id)
    if waiting:
        total = money(sum(quote.deposit_pence for quote in waiting))
        lines.append(f"{len(waiting)} deposit{'s' if len(waiting) > 1 else ''} still to come in ({total}). Send DEPOSIT to see.")
    if plan_includes(client.plan, "plus"):
        due = yearly.due_soon(client.id, now.date())
        if due:
            lines.append(f"{len(due)} yearly check{'s' if len(due) > 1 else ''} due soon, like gas safety checks. Send DUE to see.")
    return "\n".join(lines)


def menu_reply(client):
    """Return the owner's briefing and the main menu (Jobs, Money, More).

    Without the menu template, the briefing and plain help instead.
    """
    if not settings.WHATSAPP_MENU:
        return Reply(briefing(client) + "\n\n" + HELP_TEXT)
    return Reply(briefing(client), None, (settings.WHATSAPP_MENU, {}))


# Each group's template, by the group's name in menu.py.
GROUP_TEMPLATES = {
    "JOBS": lambda: settings.WHATSAPP_JOBS_MENU,
    "MONEY": lambda: settings.WHATSAPP_MONEY_MENU,
    "MORE": lambda: settings.WHATSAPP_MORE_MENU,
}


def group_reply(client, details):
    """Open one of the menu's groups, like Jobs, or the main menu if none is named."""
    group = details.strip().upper()
    if group not in MENU_GROUPS:
        return menu_reply(client)
    template = GROUP_TEMPLATES[group]()
    if not template:
        return Reply(group_text(group))
    return Reply(f"{MENU_GROUPS[group][0]}: what would you like?", None, (template, {}))


def quote_reply(client, details):
    """Save a draft quote and return our reply and a link to its PDF (or None).

    With no details, as when the tradesperson taps New quote, Jack asks about the job.
    """
    if details.strip() == "":
        # 0 because there's no quote yet for the question to be about.
        ask_question(client.id, "new_quote", 0)
        return Reply("Tell me about the job: who it's for, the work, and the price.")
    # "QUOTE J4", or "QUOTE JOB 4" as sent by the Quote it button under a logged job.
    job_number = read_number(details, ("JOB", "J"), need_prefix=True)
    if job_number is not None:
        return quote_job_reply(client, job_number)
    # A cap, so a fault or misuse can't run up a big AI bill.
    if count_quotes_today(client.id) >= MAX_QUOTES_PER_DAY:
        alert_james(client, "hit the daily quote limit.")
        return Reply(f"That's {MAX_QUOTES_PER_DAY} quotes today, the daily limit. Try again tomorrow.")
    # A deposit in the same message is taken out first, so the AI can't read it as the price.
    details, deposit = deposits.take_mention(details)
    # The exact typed format first: it's free and can't be misread. Then the AI.
    quote = parse_quote(details) or read_quote(
        details, prices=get_prices(client.id), markup_percent=client.markup_percent
    )
    if quote is None:
        return Reply(QUOTE_HELP if settings.ANTHROPIC_API_KEY else QUOTE_FORMAT_HELP)
    return draft_reply(save_quote(client.id, **quote), quote, deposit)


def quote_job_reply(client, number):
    """Ask for the price and work for a logged job, so it can be quoted."""
    job = get_job_by_number(client.id, number)
    if job is None:
        return Reply(f"There's no job {job_label(number)} for {client.business_name}.")
    ask_question(client.id, "quote_job", job.id)
    return Reply(f"What's the price for {job.customer_name}'s job ({job.work}), and the work to list?")


def quote_from_job(client, job_id, answer):
    """Make a draft quote for a logged job from the tradesperson's answer, and return a Reply."""
    if count_quotes_today(client.id) >= MAX_QUOTES_PER_DAY:
        return Reply(f"That's {MAX_QUOTES_PER_DAY} quotes today, the daily limit. Try again tomorrow.")
    job = get_job(job_id)
    answer, deposit = deposits.take_mention(answer)
    # Start with the job's details, so the tradesperson only has to add the price and the work.
    # Only his answer counts for the price, not numbers in the job like "3 radiators".
    quote = read_quote(
        f"For {job.customer_name}: {job.work}. {answer}",
        typed=answer,
        prices=get_prices(client.id),
        markup_percent=client.markup_percent,
    )
    if quote is None:
        return Reply("Sorry, I couldn't make that quote. Make sure it has a price, like: 450, fit new radiator")
    # The customer is the job's customer, whatever the AI read.
    quote["customer_name"] = job.customer_name
    return draft_reply(save_quote(client.id, **quote, job_id=job.id), quote, deposit)


def no_price_yet(label, name):
    """What Jack says about a quote that has no price yet."""
    return (
        f"Add the costs on My page (tap {name} under Customers, then the quote), "
        f"or tell me the price, like: Change {label} price is 120"
    )


def draft_reply(quote_id, quote, deposit=""):
    """Return the reply for a newly saved draft quote, with its PDF and buttons.

    deposit is one they mentioned with the job, like "50" or "20%", or "".
    """
    saved = get_quote(quote_id)
    number = saved.number
    asked_for = ""
    if deposit:
        pence = deposits.amount_from(deposit, saved.total_pence)
        problem = deposits.problem_with(saved, pence)
        if not problem:
            set_deposit(quote_id, pence, paid=False)
        asked_for = f"I left the {deposit} deposit off: {problem} " if problem else f"It asks for a {money(pence)} deposit. "
    if quote["total_pence"] == 0:
        # Nothing to check yet, so no PDF and no Finish quote button.
        label = quote_label(number)
        return Reply(
            f"Quote for {quote['customer_name']} started ({label}): {quote['title']}, no price yet. "
            + no_price_yet(label, quote["customer_name"]) + "."
            + (f" Then tell me the deposit, like: DEPOSIT {label} {deposit}" if deposit else "")
        )
    count = len(quote["lines"])
    lines = "1 line" if count == 1 else f"{count} lines"
    text = (
        f"Quote for {quote['customer_name']} ready to check ({quote_label(number)}): {quote['title']}, "
        f"{money(quote['total_pence'])}, {lines} of work. {asked_for}"
        f"Check it, then tap Finish quote (or send FINAL {quote_label(number)})."
    )
    return with_pdf(text, "quote", quote_id, buttons_for(settings.WHATSAPP_DRAFT_BUTTONS, number))


def find_quote(client, ref, status):
    """Find a client's quote from what they typed: a number like Q12, or a customer's name.

    Return (quote, None), or (None, a Reply saying what's wrong), or (None, None) if
    they typed nothing. A name only matches quotes with this status, like "final".
    """
    ref = ref.strip()
    if ref == "":
        return None, None
    number = read_number(ref, ("Q",))
    if number is not None:
        quote = get_quote_by_number(client.id, number)
        if quote is None:
            return None, Reply(f"There's no quote {quote_label(number)} for {client.business_name}.")
        return quote, None
    quotes = [quote for quote in quotes_for_customer(client.id, ref) if quote.status == status]
    if not quotes:
        return None, Reply(f"There's no {status} quote for {ref}.")
    if len(quotes) > 1:
        # More than one match: list them and let the tradesperson pick, rather than guess.
        choices = ", ".join(
            f"{quote_label(quote.number)} ({quote.title}, {money(quote.total_pence)})" for quote in quotes[:5]
        )
        return None, Reply(f"{ref} has more than one {status} quote: {choices}. Which one? Send its number.")
    return quotes[0], None


def with_pdf(text, kind, item_id, buttons=None):
    """Return our reply with a link to the PDF, if links can work."""
    # Without the secret no link would work, so send the words on their own.
    if not settings.QUOTE_LINK_SECRET:
        return Reply(text, None, buttons)
    return Reply(text, signed_link(kind, item_id, now_utc()), buttons)


def final_reply(client, ref):
    """Make a quote final and return our reply and a link to the clean PDF."""
    quote, problem = find_quote(client, ref, "draft")
    if problem:
        return problem
    if quote is None:
        return Reply("To finish a quote, send FINAL and its number or the customer's name, like FINAL Q3.")
    if quote.total_pence == 0:
        # A quote with no price must never reach a customer.
        label = quote_label(quote.number)
        return Reply(f"{quote.customer_name}'s quote has no price yet ({label}). " + no_price_yet(label, quote.customer_name) + ".")
    remember(client, f"finishing {quote.customer_name}'s quote", ("quote", quote.id, ["status"]))
    finish_quote(client.id, quote.id)
    return with_pdf(
        f"{quote.customer_name}'s quote is finished ({quote_label(quote.number)}). Tap Send to customer "
        "to text it to them, or forward this PDF yourself.",
        "quote",
        quote.id,
        buttons_for(settings.WHATSAPP_FINAL_BUTTONS, quote.number),
    )


INVOICE_HELP = (
    "Tell me which quote to invoice, by its number or the customer's name. "
    "If I don't have their address, put it on the next lines, like:\nInvoice Q3\n12 Elm Road\nLiverpool L1 0AA"
)


def address_from(lines):
    """Return an address as one part per line, however it was typed (see tidy_address)."""
    return tidy_address("\n".join(lines))


def invoice_reply(client, details):
    """Make an invoice from a final quote and return our reply.

    With no address, as when the tradesperson taps Make invoice, Jack asks for one.
    """
    first_line, *address_lines = details.strip().splitlines() or [""]
    if all(word in NOT_A_QUOTE for word in first_line.upper().split()):
        return invoice_choices(client)
    quote, problem = find_quote(client, first_line, "final")
    if problem:
        return problem
    if quote is None:
        return Reply(INVOICE_HELP)
    return invoice_for(client, quote, address_from(address_lines))


def invoice_choices(client):
    """Offer the final quotes with no invoice yet, accepted ones first, so nothing needs remembering."""
    ready = quotes_to_invoice(client.id)[:MAX_LISTED]
    if not ready:
        return Reply("No quotes are ready to invoice. Send QUOTES to see your quotes.")
    ask_question(client.id, "invoice_choice", 0)
    lines = [
        f"{place}. {quote_line(quote)}{', accepted' if quote.accepted_at else ''}"
        for place, quote in enumerate(ready, start=1)
    ]
    return Reply("Which quote shall I make an invoice for?\n" + "\n".join(lines) + "\nReply with its number.")


def invoice_choice_answer(client, answer):
    """Invoice the quote picked from the INVOICE list by its place, like "2", or treat the answer as INVOICE."""
    ready = quotes_to_invoice(client.id)[:MAX_LISTED]
    picked = answer.strip()
    if picked.isdigit() and 1 <= int(picked) <= len(ready):
        return invoice_for(client, ready[int(picked) - 1], "")
    return invoice_reply(client, answer)


def invoice_for(client, quote, address):
    """Make the invoice for one of the client's quotes, asking for the address if needed."""
    label = quote_label(quote.number)
    if quote.status != "final":
        return Reply(f"{quote.customer_name}'s quote isn't finished yet. Send FINAL {label} first.")
    # Bank details come from here, and an invoice without them can't be paid.
    if get_business_details(client.id) is None:
        alert_james(client, "tried to invoice without business details.")
        return Reply("Your invoice details aren't set up yet. We've been told and will sort it.")
    # A quote from a logged job already knows the address, so Jack needn't ask.
    job = get_job(quote.job_id) if quote.job_id else None
    if address == "" and job is not None and job.address:
        address = job.address
    if address == "" and get_invoice_for_quote(quote.id) is None:
        ask_question(client.id, "invoice_address", quote.id)
        return Reply(
            f"What's {quote.customer_name}'s address? Send it however you like, "
            "like 12 Example Road, Liverpool, L1 2AB."
        )

    # Sending INVOICE twice for one quote gives the same invoice, not a second one.
    invoice = get_invoice_for_quote(quote.id) or save_invoice(client.id, quote.id, address)
    label = invoice_label(invoice.number)
    text = (
        f"Invoice {label} saved for {quote.customer_name}, {money(left_to_pay(quote))}"
        f"{f' after their {money(deposit_paid(quote))} deposit' if deposit_paid(quote) else ''}. "
        f"Reply SEND {label} and I'll text it to them, or forward this PDF yourself."
    )
    return with_pdf(text, "invoice", invoice.id)


# The first words of every command, as lists so they compare with split()[:1].
def is_new_command(command):
    """Return True if a message is clearly a new command, not an answer to Jack.

    Answers often start with words like "change" or "price" ("change the price
    to 1300"), so only messages that can't be an answer count as commands.
    """
    words = command.split()
    if command in ("QUOTES", "INVOICE", "ALERTS ON", "ALERTS OFF", "PRICES", "HELP", "OWED", "PAID", "WEEK", "EXPORT", "PAGE", "DONE", "UNDO", "REMIND", "MONTH", "MONTH LAST", "SETUP", "TAX", "TAX LAST", "DUE", "ACCOUNTANT", "ACCOUNTANT LAST", "ACCOUNTANT YEAR", "ACCOUNTANT LAST YEAR"):
        return True
    if words[:1] == ["MENU"]:
        return True
    if words[:1] in (["QUOTE"], ["LOG"], ["BOOK"], ["PRICES"], ["CALL"], ["PHONE"], ["ADDRESS"], ["CUSTOMERS"], ["NOTE"], ["EXPENSE"], ["RECEIPT"], ["YEARLY"], ["DUE"], ["REQUESTS"], ["DEPOSIT"]):
        return True
    # FINAL Q6, INVOICE Q6, CHANGE Q6 and PAID INV-0244 need a number straight after.
    # A name ("final price 1300") could be part of an answer, so only numbers count here.
    if words[:1] in (["FINAL"], ["INVOICE"], ["CHANGE"], ["PAID"], ["SEND"], ["REMIND"]) and len(words) > 1:
        return read_number(words[1], ("INVOICE", "INV", "Q")) is not None
    if words[:1] in (["DONE"], ["MOVE"], ["CANCEL"]) and len(words) > 1:
        return read_number(words[1], ("JOB", "J"), need_prefix=True) is not None
    return False

PRICE_HELP = (
    "To save a price, send PRICE, the job and the price, like:\nPRICE boiler service 85\n"
    "Rates work the same way, like PRICE day rate 250\n"
    "To remove one: PRICE boiler service DELETE\nTo see them all: PRICES\n"
    "To save a whole list: PRICES, then one price a line, or send a photo of your price list or an old invoice with the caption PRICES"
)


def price_reply(client, details):
    """Save, change or delete one of the client's standard prices. Several lines save a whole list."""
    if "\n" in details.strip():
        return save_price_list(client, details.splitlines())
    name, _, last_word = details.strip().rpartition(" ")
    if name.strip() == "":
        return Reply(PRICE_HELP)
    if last_word.upper() == "DELETE":
        if delete_price(client.id, name):
            return Reply(f"Deleted the price for {name.strip().lower()}.")
        return Reply(f"There's no price for {name.strip().lower()}. Send PRICES to see them.")
    pence = to_pence(last_word)
    if pence is None:
        return Reply(PRICE_HELP)
    set_price(client.id, name, pence)
    return Reply(f"Saved: {name.strip().lower()}, {money(pence)}.")


def save_price_list(client, lines):
    """Save every price in a list, one a line, and say which lines couldn't be read."""
    saved, skipped = [], []
    for line in (line.strip() for line in lines if line.strip()):
        found = read_price_line(line)
        if found is None:
            skipped.append(line)
        else:
            set_price(client.id, *found)
            saved.append(found)
    text = f"Saved {len(saved)} price{'' if len(saved) == 1 else 's'}:\n" + "\n".join(
        f"{name}: {money(pence)}" for name, pence in saved)
    if skipped:
        text += "\n\nThese need a price at the end, like boiler service 85:\n" + "\n".join(skipped)
    return Reply(text if saved else text.split("\n\n", 1)[-1])


def prices_from_photo(client):
    """Read a price list from a photo, show it, and only save it when the tradesperson says YES."""
    found = read_price_list()
    if found is None:
        return Reply("Sorry, I couldn't read that photo just now. Try again, or type them: PRICES, then one price a line.")
    if not found:
        return Reply("I couldn't find any clear prices in that photo. Try a closer, brighter photo, or type them: "
                     "PRICES, then one price a line.")
    # The list is kept as a typed PRICES message, so YES runs exactly what a typed list would.
    listing = "\n".join(f"{name} {pence / 100:.2f}" for name, pence in found)
    ask_question(client.id, "confirm:PRICES\n" + listing, 0)
    shown = "\n".join(f"{name}: {money(pence)}" for name, pence in found)
    return Reply(
        f"I read {len(found)} price{'' if len(found) == 1 else 's'} from your photo:\n{shown}\n\n"
        "Photos can be misread, so check them. Reply YES to save them all, "
        "or send PRICES with the list corrected."
    )


SETUP_HELP = (
    "Send a photo of one of your old invoices with the caption SETUP, and I'll read your details "
    "off it: your name, address, bank details and invoice number. Or fill them in yourself: send PAGE, then tap Settings."
)


def ref_letters_for(business_name):
    """Return reference letters from a business name, like SP for Smith Plumbing, for a first setup."""
    words = [word for word in business_name.upper().split() if word[:1].isascii() and word[:1].isalpha()]
    letters = "".join(word[0] for word in words)[:4]
    if len(letters) < 2:
        letters = "".join(c for c in business_name.upper() if c.isascii() and c.isalpha())[:2]
    return letters if len(letters) >= 2 else "AJ"


def details_from_photo(client, found):
    """Fill in a tradesperson's details from what was read off their invoice, keeping anything not read."""
    old = get_business_details(client.id)
    form = {
        "legal_name": old.legal_name if old else "", "address": old.address if old else "",
        "bank_details": old.bank_details if old else "", "contact": old.contact if old else "",
        "payment_days": str(old.payment_days if old else 14),
        "ref_letters": old.ref_letters if old else ref_letters_for(client.business_name),
        "brand_colour": old.brand_colour if old else DEFAULT_ACCENT,
        "invoice_start": str(old.invoice_start if old else 1), "quote_start": str(old.quote_start if old else 1),
        "review_link": old.review_link if old else "",
        "show_breakdown": "yes" if old and old.show_breakdown else "",
    }
    for name in ("legal_name", "address", "bank_details", "contact"):
        form[name] = found.get(name) or form[name]
    if "payment_days" in found:
        form["payment_days"] = str(found["payment_days"])
    # Carry on from the number on the photo: their last invoice was 243, so Jack's first is 244.
    if "invoice_number" in found:
        form["invoice_start"] = str(found["invoice_number"] + 1)
    if "quote_number" in found:
        form["quote_start"] = str(found["quote_number"] + 1)
    return form


def setup_reply(client, details):
    """Read a tradesperson's details off a photo of their old invoice, and save them only after YES."""
    if not ai.current_photos.get():
        return Reply(SETUP_HELP)
    found = read_invoice_details()
    if found is None:
        return Reply("Sorry, I couldn't read that photo just now. Try again, or send PAGE and fill in Settings.")
    form = details_from_photo(client, found)
    missing = [label for name, label in (("legal_name", "your name"), ("address", "your address"),
                                         ("bank_details", "your bank details")) if not form[name].strip()]
    if missing:
        return Reply(f"I couldn't read {' or '.join(missing)} from that photo. Try a closer, brighter photo, "
                     "or send PAGE and type them in Settings.")
    problem, cleaned = check_details(form)
    if problem:
        return Reply(f"Something on that photo didn't look right: {problem} Send PAGE and check it in Settings.")
    ask_question(client.id, "setup_details:" + json.dumps(cleaned), 0)
    shown = [
        f"Name: {cleaned['legal_name']}",
        f"Address: {cleaned['address'].replace(chr(10), ', ')}",
        f"Bank: {cleaned['bank_details'].replace(chr(10), ', ')}",
    ]
    if cleaned["contact"]:
        shown.append(f"Contact: {cleaned['contact']}")
    shown += [f"Days to pay: {cleaned['payment_days']}",
              f"Your next invoice: {invoice_label(cleaned['invoice_start'])}",
              f"Your next quote: {quote_label(cleaned['quote_start'])}"]
    return Reply(
        "I read these from your photo:\n" + "\n".join(shown) + "\n\n"
        "Check every detail, especially the bank details: they go on your invoices. "
        "Reply YES to save them, or send PAGE to change anything in Settings."
    )


def save_setup(client, payload, answer):
    """Save the details read off a photo, once the tradesperson has said YES."""
    if answer.strip().upper().strip(".!") not in YES:
        return Reply("OK, nothing's changed.")
    details = json.loads(payload)
    old = get_business_details(client.id)
    save_business_details(client.id, **details)
    if old is not None and old.bank_details != details["bank_details"]:
        warn_bank_change(client)
    return Reply(f"Saved. Your next invoice will be {invoice_label(details['invoice_start'])}. "
                 "Send PAGE to add your logo or change anything in Settings.")


def prices_reply(client, details=""):
    """List the client's standard prices. With a list typed after it, or a photo, save prices instead."""
    if details.strip():
        return save_price_list(client, details.splitlines())
    if ai.current_photos.get():
        return prices_from_photo(client)
    prices = get_prices(client.id)
    if not prices:
        return Reply("You haven't saved any prices yet.\n" + PRICE_HELP)
    lines = [f"{name}: {money(pence)}" for name, pence in prices]
    lines.append(f"Materials markup: {client.markup_percent}%")
    return Reply("Your prices:\n" + "\n".join(lines))


def markup_reply(client, details):
    """Save the percentage the client adds to materials."""
    percent = details.strip().removesuffix("%").strip()
    if not percent.isdigit() or int(percent) > 100:
        return Reply("To set your materials markup, send MARKUP and a percentage, like MARKUP 15.")
    set_markup(client.id, int(percent))
    return Reply(f"Saved: {percent}% added to materials on your quotes.")


CHANGE_HELP = "Tell me which quote and what to change, like:\nChange Q3 price is 1300"


def change_reply(client, details):
    """Change a quote using what the tradesperson wrote, and return a new draft Reply.

    With nothing to change, as when the tradesperson taps Change, Jack asks what to change.
    """
    ref, _, change = details.strip().partition(" ")
    number = read_number(ref, ("Q",))
    if number is None:
        return Reply(CHANGE_HELP)
    quote = get_quote_by_number(client.id, number)
    if quote is None:
        return Reply(f"There's no quote {quote_label(number)} for {client.business_name}.")
    return change_for(client, quote, change)


def change_for(client, quote, change):
    """Change one of the client's quotes, or ask what to change if they didn't say."""
    label = quote_label(quote.number)
    # The invoice is made from the quote, so changing it would change the invoice.
    if get_invoice_for_quote(quote.id) is not None:
        return Reply(f"Quote {label} has been invoiced, so it can't change. Send a new QUOTE instead.")
    if change.strip() == "":
        ask_question(client.id, "change", quote.id)
        return Reply(f"What needs changing on {quote.customer_name}'s quote ({label})?")

    # "Add a 50 deposit" isn't a change to the price or the work.
    rest, deposit = deposits.take_mention(change)
    if deposit and all(word.upper().strip(".,!") in deposits.FILLER for word in rest.split()):
        return deposit_for(client, quote, deposit, paid=False)

    changed = change_quote(quote, get_quote_lines(quote.id), change)
    if changed is None:
        return Reply(
            f"Sorry, I couldn't make that change. If it's a new price, include it, "
            f"like: CHANGE {label} price is 1300"
        )
    # A change that keeps the price keeps the costs that make it up, as added on their page.
    if not changed.get("breakdown") and changed["total_pence"] == quote.total_pence and quote.breakdown:
        changed["breakdown"] = json.loads(quote.breakdown)
    remember(
        client, f"the change to quote {label}",
        ("quote", quote.id, ["customer_name", "title", "job_code", "total_pence", "status", "breakdown"]),
    )
    update_quote(quote.id, **changed)
    count = len(changed["lines"])
    lines = "1 line" if count == 1 else f"{count} lines"
    price = money(changed["total_pence"]) if changed["total_pence"] else "no price yet"
    text = (
        f"{changed['customer_name']}'s quote changed ({label}): {changed['title']}, "
        f"{price}, {lines} of work."
    )
    return with_pdf(text, "quote", quote.id, buttons_for(settings.WHATSAPP_DRAFT_BUTTONS, quote.number))


def answer_question(client, question, answer, card_name=""):
    """Handle the reply to a question Jack asked, and return our Reply.

    card_name is the name on a contact they shared, if they shared one.
    """
    asked, quote_id = question
    # The question remembers the quote's own ID, not the number the tradesperson sees.
    if asked == "invoice_address":
        return invoice_for(client, get_quote(quote_id), address_from(answer.splitlines()))
    if asked == "change":
        return change_for(client, get_quote(quote_id), answer)
    if asked in ("deposit", "deposit_paid"):
        return deposit_answer(client, quote_id, answer, paid=asked == "deposit_paid")
    if asked == "new_quote":
        return quote_reply(client, answer)
    if asked == "new_job":
        return log_reply(client, answer)
    if asked == "quote_job":
        return quote_from_job(client, quote_id, answer)
    if asked == "mark_paid":
        return paid_reply(client, answer)
    if asked == "book_job":
        return book_from_answer(client, quote_id, answer)
    if asked.startswith("book_which:"):
        return book_which_answer(client, asked.removeprefix("book_which:"), answer)
    if asked.startswith("text_booking:"):
        return text_booking_answer(client, json.loads(asked.removeprefix("text_booking:")), answer)
    if asked == "text_cancel":
        return text_cancel_answer(client, get_job(quote_id), answer)
    if asked == "new_booking":
        return book_reply(client, answer)
    if asked == "book_choice":
        return book_choice_answer(client, answer)
    if asked == "send_choice":
        return send_choice_answer(client, answer)
    if asked == "invoice_choice":
        return invoice_choice_answer(client, answer)
    if asked == "job_done":
        return done_reply(client, answer)
    if asked == "job_work":
        return save_work(client, get_job(quote_id), answer)
    if asked == "same_customer":
        return same_customer_answer(client, get_job(quote_id), answer)
    if asked == "quote_same_customer":
        return quote_same_customer_answer(client, get_quote(quote_id), answer)
    if asked == "customer_mobile":
        return mobile_answer(client, quote_id, answer)
    if asked == "invoice_mobile":
        # Here the question remembers the invoice's ID.
        return invoice_mobile_answer(client, quote_id, answer)
    if asked == "enquiry_contact":
        # And here the job's ID.
        return enquiry_contact_answer(client, quote_id, f"{card_name} {answer}".strip())
    if asked.startswith("yearly_send:"):
        return due_answer(client, asked.removeprefix("yearly_send:"), answer)
    if asked.startswith("expense:"):
        return expense_answer(client, asked.removeprefix("expense:"), answer)
    if asked.startswith("setup_details:"):
        return save_setup(client, asked.removeprefix("setup_details:"), answer)
    if asked == "connect":
        return connect_answer(client, quote_id, answer)
    if asked.startswith("confirm:"):
        meant = asked.removeprefix("confirm:")
        if answer.strip().upper().strip(".!") not in YES:
            return Reply("OK, I won't.")
        command = meant.split()[0]
        return COMMANDS[command](client, meant[len(command):])
    return Reply("Sorry, I lost track of that. Please start again.")


LOG_HELP = (
    "Sorry, I couldn't make out the job. Tell me who it's for and the work, "
    "with their address and number if you have them, like:\n"
    "Log Mrs Jones, 12 Elm Road, 07700 900123, leaking radiator in the kitchen"
)


def too_many_jobs(client):
    """Return True, and tell James, if the client has hit the daily job limit."""
    # The same cap as quotes, since reading a job uses the AI too.
    if count_jobs_today(client.id) >= MAX_QUOTES_PER_DAY:
        alert_james(client, "hit the daily job limit.")
        return True
    return False


def log_reply(client, details):
    """Save a new job from what the client wrote, and return our Reply.

    With no details, as when the tradesperson taps Log a job, Jack asks about the job.
    """
    if details.strip() == "":
        ask_question(client.id, "new_job", 0)
        return Reply("Tell me about the job: who it's for, their address and number if you have them, and the work.")
    if too_many_jobs(client):
        return Reply(f"That's {MAX_QUOTES_PER_DAY} jobs today, the daily limit. Try again tomorrow.")
    job = parse_job(details) or read_job(details)
    if job:
        job["customer_name"] = full_name(client.id, details, job["customer_name"])
    if job is None:
        return Reply(LOG_HELP)
    job_id = save_job(client.id, **job)
    number = get_job(job_id).number
    remember_customer(client.id, job["customer_name"])
    lines = [f"Job saved: {job['customer_name']}, {job['work']} ({job_label(number)})."]
    if job.get("address"):
        lines.append("Address: " + job["address"].replace("\n", ", "))
    if job.get("customer_phone"):
        lines.append(f"Phone: {job['customer_phone']}")
    clash = clash_question(client, get_job(job_id))
    if clash:
        lines.append(clash)
    elif job["work"] == NO_WORK:
        lines.append(ask_work(client, get_job(job_id)))
    return Reply("\n".join(lines), None, buttons_for(settings.WHATSAPP_JOB_BUTTONS, number))


def days_to_pay(client):
    """Return how many days this client gives customers to pay."""
    details = get_business_details(client.id)
    return details.payment_days if details else 14


def days_overdue(client, invoice):
    """Return how many days past its due date an unpaid invoice is (0 or less if it isn't due)."""
    return days_late(invoice["time"], days_to_pay(client), now_utc())


def owed_reply(client):
    """List who owes the client money, oldest first, with how overdue each is."""
    invoices = unpaid_invoices(client.id)
    if not invoices:
        return Reply("Nobody owes you anything. Nice one.")
    lines = []
    for invoice in invoices:
        overdue = days_overdue(client, invoice)
        late = f", {overdue} day{'s' if overdue > 1 else ''} overdue" if overdue > 0 else ""
        lines.append(
            f"{invoice_label(invoice['number'])}: {invoice['customer_name']}, "
            f"{money(invoice['owed_pence'])}{late}"
        )
    total = sum(invoice["owed_pence"] for invoice in invoices)
    text = "Who owes you:\n" + "\n".join(lines) + f"\nTotal: {money(total)}"
    overdue = [invoice for invoice in invoices if days_overdue(client, invoice) > 0]
    if not overdue:
        return Reply(text)
    # Something's overdue, so offer to chase it. The example is one of theirs, oldest first.
    example = invoice_label(overdue[0]["number"])
    text += f"\n\nTap Send reminders to text everyone overdue a polite reminder, or send REMIND {example} for one."
    buttons = (settings.WHATSAPP_OWED_BUTTONS, {}) if settings.WHATSAPP_OWED_BUTTONS else None
    return Reply(text, None, buttons)


# A customer isn't reminded about the same invoice more often than this.
REMIND_EVERY_DAYS = 7


def customer_mobile(quote):
    """Return the customer's mobile for a quote, from the quote or its job, or None."""
    job = get_job(quote.job_id) if quote.job_id else None
    return quote.customer_phone or (job.customer_phone if job else None)


def saved_phone(client_id, customer_name):
    """Return the phone the tradesperson saved on this customer's page, or None."""
    key = name_key(customer_name)
    return next((customer["phone"] for customer in customers_for(client_id)
                 if name_key(customer["name"]) == key), None)


def mobile_for(client_id, quote):
    """Return the customer's mobile to text: the one on their page first, since a changed
    number goes there, or else the one on the quote or its job."""
    saved = saved_phone(client_id, quote.customer_name) or ""
    return uk_mobile(saved, saved) or customer_mobile(quote)


# Why a reminder wasn't sent, as the tradesperson reads it.
NOT_REMINDED = {
    "recent": "reminded in the last week",
    "no_mobile": "no mobile saved",
    "stop": "replied STOP",
    "failed": "the text didn't go through",
}


def remind_one(client, invoice):
    """Text one customer a reminder about an unpaid invoice.

    Return "sent", or why not: "recent", "no_mobile", "stop" or "failed".
    """
    if invoice["reminded_at"] and invoice["reminded_at"] > now_utc() - timedelta(days=REMIND_EVERY_DAYS):
        return "recent"
    phone = mobile_for(client.id, get_quote(invoice["quote_id"]))
    if phone is None:
        return "no_mobile"
    if is_opted_out(client.id, phone):
        return "stop"
    if not try_send(phone, reminder_text(client, invoice), client.twilio_number):
        alert_james(client, "couldn't text a payment reminder.")
        return "failed"
    mark_reminded(invoice["id"])
    return "sent"


def remind_reply(client, details):
    """Text customers a polite reminder to pay.

    On its own, REMIND chases everyone overdue. With a name or number it chases that
    customer, even before the due date: the tradesperson has asked for them by name.
    """
    ref = details.strip()
    unpaid = unpaid_invoices(client.id)
    if ref:
        number = read_number(ref, ("INVOICE", "INV"))
        chosen = [
            invoice for invoice in unpaid
            if invoice["number"] == number or (number is None and same_customer(invoice["customer_name"], ref))
        ]
        if not chosen:
            return Reply(f"I can't find an unpaid invoice for {ref}. Send OWED to see who owes you.")
    else:
        chosen = [invoice for invoice in unpaid if days_overdue(client, invoice) > 0]
        if not chosen:
            return Reply("Nothing's overdue, so there's no one to remind. "
                         "To chase one before it's due, send REMIND and their name.")

    sent, skipped = [], []
    for invoice in chosen:
        label = f"{invoice['customer_name']} ({invoice_label(invoice['number'])})"
        result = remind_one(client, invoice)
        if result == "sent":
            sent.append(label)
        else:
            skipped.append(f"{label}: {NOT_REMINDED[result]}")

    lines = []
    if sent:
        lines.append("Reminders sent to " + ", ".join(sent) + ".")
    if skipped:
        lines.append("Not sent, so chase these yourself:\n" + "\n".join(skipped))
    if any(NOT_REMINDED["no_mobile"] in line for line in skipped):
        lines.append("To add a mobile, send PAGE, open the customer and fill in Phone and address. Then try again.")
    return Reply("\n".join(lines))


def reminder_text(client, invoice):
    """Return the polite reminder a customer gets about an unpaid invoice."""
    link = signed_link("invoice", invoice["id"], now_utc(), lasts=timedelta(days=CUSTOMER_LINK_DAYS))
    due = due_day(invoice["time"], days_to_pay(client))
    when = "is now due" if days_overdue(client, invoice) > 0 else f"is due by {due.day} {due:%b}"
    return (
        f"Hi {shown_name(invoice['customer_name'])}, a quick reminder from {client.business_name} that invoice "
        f"{invoice_label(invoice['number'])} for {money(invoice['owed_pence'])} {when}. "
        f"You can see it here: {link}\nIf you've already paid, thank you, and please ignore this."
    )


def spaced_phone(phone):
    """Return a UK number the way people write it, like 07700 900123."""
    if phone.startswith("+447") and len(phone) == 13:
        return f"0{phone[3:7]} {phone[7:]}"
    return phone


PHONE_HELP = "To change a customer's number, send PHONE, their name and the number, like:\nPHONE Dan Murphy 07700 900123"
# The number at the end of a PHONE message, spaces allowed: "07700 900123".
TRAILING_NUMBER = re.compile(r"(\+?\d[\d ]{8,}\d)\s*$")
# Words people put between the name and the number: "Dan Murphy's new number is".
NUMBER_WORDS = re.compile(r"(?:['’]s)?\s*(?:new\s+)?(?:number|mobile|phone(?:\s+number)?)?\s*(?:is|to|:)?\s*$", re.IGNORECASE)


def phone_reply(client, details):
    """Change a customer's phone number, the same as Phone and address on their page."""
    text = details.strip()
    found = TRAILING_NUMBER.search(text)
    if not found:
        return Reply(PHONE_HELP)
    number = uk_phone(found[1])
    if not number:
        return Reply("That doesn't look like a UK phone number, like 07700 900123.")
    name = NUMBER_WORDS.sub("", text[:found.start()]).strip(" ,-")
    if not name:
        return Reply(PHONE_HELP)
    matches = [customer for customer in customers_for(client.id) if same_customer(customer["name"], name)]
    if not matches:
        return Reply(f"I can't find a customer called {name}. Check the name on your Customers page.")
    if len(matches) > 1:
        names = ", ".join(customer["name"] for customer in matches[:5])
        return Reply(f"{name} could be {names}. Send PHONE with their full name.")
    customer = matches[0]
    set_customer_phone(client.id, customer["id"], number)
    return Reply(f"Saved: {customer['name']}'s number is now {spaced_phone(number)}.")


# Jack chases an unpaid invoice by himself once it's this many days overdue, and only once.
AUTO_CHASE_AFTER_DAYS = 7


def chase_overdue_invoices():
    """Text one reminder about each invoice a week overdue. Runs every hour, during the day.

    Only for Pro Plus clients who turned it on, only invoices they've sent, and only if
    nobody's reminded the customer yet: a reminder they sent themselves counts.
    """
    if not daytime(now_utc()):
        return
    for client in active_clients():
        if not (plan_includes(client.plan, "plus") and client.chase_payments_on):
            continue
        for invoice in unpaid_invoices(client.id):
            if invoice["sent_at"] is None or invoice["reminded_at"] is not None:
                continue
            if days_overdue(client, invoice) < AUTO_CHASE_AFTER_DAYS:
                continue
            # A failed text is marked too, so James is told once, not every hour.
            if remind_one(client, invoice) == "failed":
                mark_reminded(invoice["id"])


def matching_customers(client_id, name):
    """Return this client's customers whose name matches what was typed: "Emma" finds Emma Walsh.

    Customers come from jobs as well as quotes, so someone only booked in is found too.
    """
    customers = customers_for(client_id)
    key = name_key(name)
    # "Mrs Jones" also finds "Mrs Jones (Bootle)", so Jack asks which rather than guessing.
    exact = [c for c in customers if name_key(c["name"]) == key or name_key(c["name"]).startswith(key + " (")]
    return exact or [customer for customer in customers if same_customer(customer["name"], name)]


def one_customer(client, name, command):
    """Return (the one customer called name, None), or (None, a Reply saying what's wrong)."""
    matches = matching_customers(client.id, name)
    if not matches:
        # A typo like "Emma Walsch" gets the name it's closest to, the way a co-worker would guess.
        names = {name_key(customer["name"]): customer["name"] for customer in customers_for(client.id)}
        close = difflib.get_close_matches(name_key(name), list(names), n=1, cutoff=0.75)
        if close:
            return None, Reply(f"I can't find {name}. Did you mean {names[close[0]]}? Send it again with that name.")
        return None, Reply(f"I can't find a customer called {name}. Check the name on your Customers page.")
    if len(matches) > 1:
        names = ", ".join(customer["name"] for customer in matches[:5])
        return None, Reply(f"{name} could be {names}. Send {command} with their full name.")
    remember_customer(client.id, matches[0]["name"])
    return matches[0], None


def call_reply(client, details):
    """Give the tradesperson a customer's number to tap and call, by quote number or name."""
    ref = details.strip()
    if not ref:
        return Reply("Send CALL and the quote number or their name, like CALL Q12.")
    number = read_number(ref, ("Q",))
    if number is not None:
        quote = get_quote_by_number(client.id, number)
        if quote is None:
            return Reply(f"I can't find {quote_label(number)}.")
        name = quote.customer_name
        phone = saved_phone(client.id, name) or customer_mobile(quote)
    elif read_number(ref, ("JOB", "J"), need_prefix=True) is not None:
        job, problem = find_job(client, ref)
        if problem:
            return problem
        name = job.customer_name
        phone = job.customer_phone or saved_phone(client.id, name)
    else:
        customer, problem = one_customer(client, ref, "CALL")
        if problem:
            return problem
        name, phone = customer["name"], customer["phone"]
    if phone is None:
        return Reply(f"I don't have a number for {name}. Send PHONE, their name and number, "
                     f"like PHONE {name} 07700 900123")
    return Reply(f"{name}: {spaced_phone(phone)}\nTap the number to call them.")


ADDRESS_HELP = ("To change a customer's address, send ADDRESS, their name and the address, like:\n"
                "ADDRESS Dan Murphy 15 Canal Side, Liverpool L3 7HJ")
# Words people put between the name and the address: "Dan Murphy's new address is".
ADDRESS_WORDS = re.compile(r"(?:['’]s)?\s+(?:new\s+)?address\s*(?:is|to)?\s*:?\s+", re.IGNORECASE)


def split_name_and_address(client_id, text):
    """Return (name, address) from "Dan Murphy 15 Canal Side", or (None, None) if it can't tell.

    A colon or "address is" marks where the name ends. Without them, the name must be a
    customer's full name, so a house name can't be read as part of the customer's.
    """
    if ":" in text:
        name, _, address = text.partition(":")
        return name.strip(), address.strip()
    found = ADDRESS_WORDS.search(text)
    if found:
        return text[:found.start()].strip(), text[found.end():].strip()
    lowered = text.lower()
    names = sorted((customer["name"] for customer in customers_for(client_id)), key=len, reverse=True)
    for name in names:
        if lowered.startswith(name_key(name) + " "):
            return name, text[len(name):].strip(" ,")
    # Just part of a name, like "Jack the key is under the mat": the first words that point
    # to one customer only are the name, and the rest is what to save.
    words = text.split()
    for count in (3, 2, 1):
        if len(words) > count and len(matching_customers(client_id, " ".join(words[:count]))) == 1:
            return " ".join(words[:count]), " ".join(words[count:]).strip(" ,")
    return None, None


def address_reply(client, details):
    """Change a customer's address, the same as Phone and address on their page."""
    # "Address for Dan Murphy: 15 Canal Side" reads the same as "ADDRESS Dan Murphy: 15 Canal Side".
    text = re.sub(r"^(?:for|of)\s+", "", details.strip(), flags=re.IGNORECASE)
    name, address = split_name_and_address(client.id, text)
    if not name or not address:
        return Reply(ADDRESS_HELP)
    customer, problem = one_customer(client, name, "ADDRESS")
    if problem:
        return problem
    tidy = tidy_address(address)
    set_customer_address(client.id, customer["id"], tidy)
    return Reply(f"Saved: {customer['name']}'s address is now {tidy.replace(chr(10), ', ')}.")


# What a job's work is saved as when nobody said: "Book Emma Walsh Wednesday".
NO_WORK = "Job"


def ask_work(client, job):
    """Ask what a job is, and return the question to add to Jack's reply."""
    ask_question(client.id, "job_work", job.id)
    return f"What's the job for {job.customer_name}? A few words will do."


def save_work(client, job, answer):
    """Save what a job is, from the answer to "What's the job?"."""
    work = answer.strip()
    if job is None or job.client_id != client.id:
        return Reply("Sorry, I lost track of that job. Send JOB, their name and the work, like JOB Emma Walsh: boiler service.")
    if work.upper() in ("SKIP", "NO", "LATER", "DUNNO"):
        return Reply(f"OK, I'll leave it. Send JOB {job.customer_name}: and the work any time.")
    work = (work[:1].upper() + work[1:])[:200]
    set_job_work(client.id, job.id, work)
    return Reply(f"Got it: {job.customer_name}, {work} ({job_label(job.number)}).")


def clearly_job_command(rest):
    """True for "JOB Emma Walsh: boiler service" or "JOB J4 boiler service", not "job 4 is done"."""
    first, _, work = rest.strip().partition(" ")
    return ":" in rest or (read_number(first, ("JOB", "J"), need_prefix=True) is not None and bool(work.strip()))


JOB_HELP = "To change what a job is, send JOB, their name and the work, like:\nJOB Emma Walsh: boiler service"
# "Emma's job is a boiler service" or "the job for Emma is ...": the name, then the work.
JOB_WORDS = re.compile(r"(?:['’]s)?\s+job\s+(?:is\s+)?(?:(?:an?|the)\s+)?|\s+(?:is|needs)\s+(?:an?\s+)?", re.IGNORECASE)


def job_reply(client, details):
    """Change what a customer's open job is: "JOB Emma Walsh: boiler service" or "JOB J4 boiler service"."""
    text = details.strip()
    first, _, rest = text.partition(" ")
    if read_number(first, ("JOB", "J"), need_prefix=True) is not None:
        job = get_job_by_number(client.id, read_number(first, ("JOB", "J"), need_prefix=True))
        if job is None:
            return Reply(f"There's no job {first.upper()} for {client.business_name}.")
        return save_work(client, job, rest) if rest.strip() else Reply(JOB_HELP)
    if ":" in text:
        name, _, work = text.partition(":")
    else:
        found = JOB_WORDS.search(text)
        if not found:
            return Reply(JOB_HELP)
        name, work = text[:found.start()], text[found.end():]
    name, work = name.strip(), work.strip(" .")
    if not name or not work:
        return Reply(JOB_HELP)
    customer, problem = one_customer(client, name, "JOB")
    if problem:
        return problem
    job = latest_open_job(client.id, customer["name"])
    if job is None:
        return Reply(f"{customer['name']} has no open job to change. To add one: LOG {customer['name']}, {work}")
    return save_work(client, job, work)


NOTE_HELP = "To keep a note about a customer, send NOTE, their name and the note, like:\nNOTE Jack Copeland: key under the mat"


def note_reply(client, details):
    """Add a note to a customer's page: "NOTE Jack Copeland: key under the mat"."""
    text = re.sub(r"^(?:for|on|about|to)\s+", "", details.strip(), flags=re.IGNORECASE)
    if ":" in text:
        name, _, note = text.partition(":")
    else:
        name, note = split_name_and_address(client.id, text)
    name, note = (name or "").strip(), (note or "").strip()
    if not name or not note:
        return Reply(NOTE_HELP)
    customer, problem = one_customer(client, name, "NOTE")
    if problem:
        return problem
    # Added under what's there, so an older note is never lost.
    notes = f"{customer['notes']}\n{note}" if customer.get("notes") else note
    save_customer_notes(client.id, customer["id"], notes[:2000])
    return Reply(f"Noted for {customer['name']}: {note}\nIt's on their page too.")


# Words that point back at someone: "and her address?", "what's his number".
FOLLOW_ON_WORDS = re.compile(r"\b(her|him|his|she|he|them|their|they|theirs)\b", re.IGNORECASE)


def with_follow_on(client, body):
    """Tell the AI who "her" or "him" means, if the last half hour was about one customer."""
    name = recent_customer(client)
    if not name or not FOLLOW_ON_WORDS.search(body):
        return body
    return f"{body}\n\n(Their last messages were about {name}, so her, him, his or their means {name}.)"


def clash_question(client, job):
    """If this new job's name is a customer already, with a different phone or address, ask.

    Return the question to add to Jack's reply, or None if there's nothing to ask.
    """
    clash = name_clash(client.id, job.customer_name, job.customer_phone, job.address, leave_out_job=job.id)
    if clash is None:
        return None
    ask_question(client.id, "same_customer", job.id)
    known = clash["address"].splitlines()[0] if clash["address"] else spaced_phone(clash["phone"])
    return (f"You already have someone called {clash['name']} at {known}. Is this the same person? "
            f"Reply YES, or NEW if it's someone else.")


def distinct_name(client_id, name, address):
    """A name to tell a second customer apart: "Mrs Jones (Bootle)", from their town, or "Mrs Jones (2)".

    The part in brackets is only for the tradesperson: quotes and texts say "Mrs Jones"."""
    taken = {name_key(customer["name"]) for customer in customers_for(client_id)}
    lines = [line for line in (address or "").splitlines() if line.strip() and not POSTCODE_ONLY.fullmatch(line.strip())]
    if lines:
        candidate = f"{name} ({lines[-1].strip()})"
        if name_key(candidate) not in taken:
            return candidate
    number = 2
    while name_key(f"{name} ({number})") in taken:
        number += 1
    return f"{name} ({number})"


# A line that's only a postcode, like "L3 7HJ", which doesn't tell people apart as well as a town.
POSTCODE_ONLY = re.compile(r"[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}", re.IGNORECASE)


def same_customer_answer(client, job, answer):
    """YES: it's the same person, so their details are updated. NEW: they're saved apart."""
    if job is None or job.client_id != client.id:
        return Reply("Sorry, I lost track of that job. Please check it on your Customers page.")
    word = answer.strip().upper().rstrip(".!")
    if word in YES or word in ("SAME", "SAME PERSON"):
        customer = next((c for c in customers_for(client.id) if name_key(c["name"]) == name_key(job.customer_name)), None)
        if customer:
            # The same person with a new number or address: the new one is right from now on.
            if job.customer_phone:
                set_customer_phone(client.id, customer["id"], job.customer_phone)
            if job.address:
                set_customer_address(client.id, customer["id"], job.address)
        text = f"OK, same {job.customer_name}. I've updated their details."
    elif word in ("NEW", "NO", "N", "NOPE", "DIFFERENT", "SOMEONE ELSE"):
        name = distinct_name(client.id, job.customer_name, job.address)
        set_job_customer_name(client.id, job.id, name)
        remember_customer(client.id, name)
        text = f"Saved as a new customer: {name}. Use that name for them, so nothing goes to the other {job.customer_name}."
        job = get_job(job.id)
    else:
        ask_question(client.id, "same_customer", job.id)
        return Reply(f"Is this the same {job.customer_name} you already have? Reply YES, or NEW if it's someone else.")
    if job.work == NO_WORK:
        text += "\n" + ask_work(client, job)
    return Reply(text)


# How many customers the CUSTOMERS list shows; the rest are on My page.
CUSTOMERS_SHOWN = 10


def customer_card(customer):
    """Return one customer's details as Jack sends them."""
    jobs = customer["jobs"]
    lines = [
        customer["name"],
        f"Phone: {spaced_phone(customer['phone'])}" if customer["phone"] else "Phone: not saved yet",
        f"Address: {customer['address'].replace(chr(10), ', ')}" if customer["address"] else "Address: not saved yet",
        f"{jobs} job{'' if jobs == 1 else 's'}",
    ]
    if customer.get("notes"):
        lines.append("Notes: " + customer["notes"].replace("\n", " / "))
    lines.append(f"\nTo change them: PHONE {customer['name']} and the number, or ADDRESS {customer['name']} and the address.")
    return "\n".join(lines)


def customers_reply(client, details):
    """One customer's details, by name, or the most recent customers."""
    name = details.strip()
    if name:
        customer, problem = one_customer(client, name, "CUSTOMER")
        return problem or Reply(customer_card(customer))
    customers = customers_for(client.id)
    if not customers:
        return Reply("You don't have any customers yet. They appear here when you log or quote a job.")
    lines = [f"{c['name']}: {spaced_phone(c['phone']) if c['phone'] else 'no number yet'}" for c in customers[:CUSTOMERS_SHOWN]]
    more = len(customers) - CUSTOMERS_SHOWN
    footer = f"\n...and {more} more. Send PAGE to see them all." if more > 0 else ""
    return Reply("Your customers, most recent first:\n" + "\n".join(lines) + footer +
                 "\n\nSend a customer's name to see their details.")


def name_card_reply(client, body):
    """A message that's just a customer's name gets their details, or None if it isn't one."""
    text = body.strip()
    if not text or len(text.split()) > 4 or any(ch.isdigit() for ch in text):
        return None
    # Only the name, or part of it: "mrs jones has paid" is a message about Mrs Jones, not her name.
    key = name_key(text)
    customers = customers_for(client.id)
    matches = [c for c in customers if name_key(c["name"]) == key or name_key(c["name"]).startswith(key + " (")] or [
        c for c in customers if f" {key} " in f" {name_key(c['name'])} "]
    if len(matches) != 1:
        return None
    remember_customer(client.id, matches[0]["name"])
    return Reply(customer_card(matches[0]))


DEPOSIT_HELP = (
    "To ask for a deposit on a quote: DEPOSIT Q3 50, or DEPOSIT Q3 20%\n"
    "When it arrives: DEPOSIT Q3 PAID\nTo take it off: DEPOSIT Q3 OFF"
)


def deposit_reply(client, details):
    """Ask for a deposit on a quote, record one that's arrived, or take one off."""
    who, amount, paid, off = deposits.read_command(details)
    if who == "":
        waiting = deposits_waiting(client.id)
        lines = [f"{quote_label(quote.number)} {quote.customer_name}: {money(quote.deposit_pence)}" for quote in waiting[:MAX_LISTED]]
        heading = "Deposits still to come in:\n" + "\n".join(lines) + "\n\n" if lines else ""
        return Reply(("Which quote is that deposit for?\n\n" if amount or paid or off else "") + heading + DEPOSIT_HELP)
    quote, problem = quote_for_deposit(client, who, paid, " ".join(filter(None, [amount, "PAID" if paid else "OFF" if off else ""])))
    if problem:
        return problem
    if off:
        return deposit_off(client, quote)
    return deposit_for(client, quote, amount, paid)


def quote_for_deposit(client, who, paid, rest):
    """Find the quote a deposit is for, from its number, its invoice's number or a customer's name."""
    invoice_number = read_number(who, ("INVOICE", "INV"), need_prefix=True)
    if invoice_number is not None:
        invoice = get_invoice_by_number(client.id, invoice_number)
        if invoice is None:
            return None, Reply(f"There's no invoice {invoice_label(invoice_number)} for {client.business_name}.")
        return get_quote(invoice.quote_id), None
    if read_number(who, ("Q",)) is not None:
        return find_quote(client, who, "final")

    def is_settled(quote):
        invoice = get_invoice_for_quote(quote.id)
        return invoice is not None and invoice.paid_at is not None

    quotes = [quote for quote in quotes_for_customer(client.id, who) if quote.total_pence and not is_settled(quote)]
    if not quotes:
        return None, Reply(f"There's no open quote for {who}. A deposit goes on a quote, so send QUOTE and the job first.")
    # The likeliest first: when it's arrived, one that asked for a deposit. Then ones they've accepted.
    for likely in ([lambda q: deposit_asked(q) > 0] if paid else []) + [lambda q: q.deposit_paid_at is None, lambda q: q.accepted_at is not None]:
        quotes = [quote for quote in quotes if likely(quote)] or quotes
    if len(quotes) > 1:
        choices = "\n".join(quote_line(quote) for quote in quotes[:MAX_LISTED])
        return None, Reply(f"{who} has more than one quote:\n{choices}\nWhich one? Send it like: "
                           f"DEPOSIT {quote_label(quotes[0].number)} {rest}".rstrip())
    return quotes[0], None


def deposit_off(client, quote):
    """Take a deposit off a quote, whether it was asked for or paid."""
    label = quote_label(quote.number)
    if not quote.deposit_pence:
        return Reply(f"There's no deposit on {quote.customer_name}'s quote ({label}).")
    was_paid = quote.deposit_paid_at is not None
    deposits.save(client.id, quote, 0, paid=False)
    return Reply(f"Taken off: the {money(quote.deposit_pence)} deposit {'paid ' if was_paid else ''}on {quote.customer_name}'s quote ({label}). "
                 "Send UNDO if that was a mistake.")


def deposit_for(client, quote, amount, paid):
    """Save a deposit on a quote: asked for, or arrived if paid is True. Asks how much if they didn't say."""
    label, name = quote_label(quote.number), quote.customer_name
    invoice = get_invoice_for_quote(quote.id)
    if invoice is not None and invoice.paid_at is not None:
        return Reply(f"{name}'s invoice ({invoice_label(invoice.number)}) is already paid, so there's no deposit to add.")
    if quote.deposit_paid_at is not None:
        return Reply(f"{name} already paid a {money(quote.deposit_pence)} deposit on {label}. "
                     f"To change it, send DEPOSIT {label} OFF first.")
    if invoice is not None and not paid:
        return Reply(f"{name}'s quote has been invoiced ({invoice_label(invoice.number)}), so it's too late to ask for a deposit. "
                     f"If they've paid part of it, send DEPOSIT {label} and the amount, then PAID.")
    if amount == "" and not (paid and deposit_asked(quote)):
        ask_question(client.id, "deposit_paid" if paid else "deposit", quote.id)
        return Reply(f"How much {'did they pay' if paid else 'deposit'} for {name}'s quote ({label}, {money(quote.total_pence)})? "
                     + ("Like 50." if paid else "Like 50, or 20%."))
    pence = deposits.amount_from(amount, quote.total_pence) if amount else quote.deposit_pence
    problem = deposits.problem_with(quote, pence)
    if problem:
        return Reply(problem)
    deposits.save(client.id, quote, pence, paid)
    quote = get_quote(quote.id)
    if not paid:
        next_step = (f"Send it with SEND {label}." if quote.status == "final" and quote.sent_at is None
                     else f"Send FINAL {label} once you've checked it." if quote.status == "draft"
                     else "It shows on the quote they already have.")
        pay = "" if get_business_details(client.id) else " Your bank details aren't set up yet, so tell them how to pay it."
        return Reply(f"{name}'s quote ({label}) now asks for a {money(pence)} deposit. {next_step}{pay} "
                     f"When it arrives, send DEPOSIT {label} PAID.")
    text = f"Got it: {money(pence)} deposit from {name} ({label}). {deposits.left_words(quote)}"
    if invoice is not None:
        return with_pdf(f"{text}, and I've taken it off invoice {invoice_label(invoice.number)}. Here's the new one.", "invoice", invoice.id)
    text += ", and I'll take it off the invoice."
    if any(waiting.id == quote.id for waiting in quotes_to_book(client.id)):
        text += f" Send BOOK {label} to book it in."
    return Reply(text)


def deposit_answer(client, quote_id, answer, paid):
    """Use the amount Jack asked for, like "50" or "£50 please"."""
    quote = get_quote(quote_id)
    _, amount, _, _ = deposits.read_command(answer)
    if amount == "":
        return Reply("I couldn't read an amount in that. " + DEPOSIT_HELP.replace("Q3", quote_label(quote.number)))
    return deposit_for(client, quote, amount, paid)


def paid_reply(client, details):
    """Mark an invoice as paid, by its number or the customer's name.

    With neither, list what's owed and ask which.
    """
    ref = details.strip()
    # "PAID Mrs Hale 50 deposit" is a deposit: marking the whole invoice paid would be wrong.
    if re.search(r"\bdeposit\b", ref, re.IGNORECASE):
        return deposit_reply(client, f"{ref} PAID")
    if ref == "":
        owed = owed_reply(client)
        if not unpaid_invoices(client.id):
            return owed
        ask_question(client.id, "mark_paid", 0)
        return Reply(owed.text + "\n\nWhich invoice has been paid? Send its number or the customer's name.")
    number = read_number(ref, ("INVOICE", "INV"))
    if number is None:
        # A name: find their unpaid invoice, and ask if there's more than one.
        theirs = [invoice for invoice in unpaid_invoices(client.id) if same_customer(invoice["customer_name"], ref)]
        if not theirs:
            return Reply(f"There's no unpaid invoice for {ref}.")
        if len(theirs) > 1:
            choices = ", ".join(
                f"{invoice_label(invoice['number'])} ({money(invoice['owed_pence'])})" for invoice in theirs
            )
            return Reply(f"{ref} has more than one unpaid invoice: {choices}. Which one? Send PAID and its number.")
        number = theirs[0]["number"]
    label = invoice_label(number)
    invoice = get_invoice_by_number(client.id, number)
    if invoice is not None and invoice.paid_at is None:
        rows = [("invoice", invoice.id, ["paid_at"])]
        job_id = get_quote(invoice.quote_id).job_id
        if job_id is not None:
            rows.append(("job", job_id, ["status"]))
        remember(client, f"{label} marked as paid", *rows)
    result = mark_paid(client.id, number)
    if result is None:
        return Reply(f"There's no invoice {label} for {client.business_name}.")
    if result == "already paid":
        return Reply(f"{label} was already marked as paid.")
    return Reply(f"{label} marked as paid.")


BOOK_HELP = "Tell me the job and when, like:\nBook Mrs Jones, leaking radiator, Monday 9am"


def book_reply(client, details):
    """Book a logged job in ("BOOK J4"), or log and book a new one in one go."""
    job_number = read_number(details, ("JOB", "J"), need_prefix=True)
    if job_number is not None:
        job = get_job_by_number(client.id, job_number)
        if job is None:
            return Reply(f"There's no job {job_label(job_number)} for {client.business_name}.")
        ask_question(client.id, "book_job", job.id)
        request = request_for_job(client.id, job.id)
        # A request says when suits the customer, so nobody has to look it up.
        suits = f" They said: {visit_requests.when_suits(request)}." if request else ""
        return Reply(f"When's {job.customer_name}'s job?{suits} Like: Monday 9am, or Mon to Fri for a longer job.")
    # The job's number and the time together, like "BOOK J4 Tuesday 9am". No space inside the
    # number, so "job 2 bed flat" isn't read as job 2.
    numbered = re.match(r"\s*(?:JOB|J)#?(\d+)\s+(\S.*)", details, re.IGNORECASE | re.DOTALL)
    if numbered:
        job = get_job_by_number(client.id, int(numbered[1]))
        if job is None:
            return Reply(f"There's no job {job_label(int(numbered[1]))} for {client.business_name}.")
        return book_from_answer(client, job.id, numbered[2])
    # A quote's number, like "BOOK Q3" from the Book it in button, maybe with the time after it.
    first, _, when_text = details.strip().partition(" ")
    if read_number(first, ("Q",), need_prefix=True) is not None:
        return book_quote(client, first, when_text)
    if details.strip() == "":
        return book_choices(client)

    # A new job and its time in one message, like "Mrs Jones, leaking rad, Monday 9am".
    if too_many_jobs(client):
        return Reply(f"That's {MAX_QUOTES_PER_DAY} jobs today, the daily limit. Try again tomorrow.")
    job = read_job(details)
    if job is None:
        return Reply(BOOK_HELP)
    job["customer_name"] = full_name(client.id, details, job["customer_name"])
    # "Book Mrs Jones Tuesday 9am" means the job already saved for her, not a second one.
    # A quote with no job yet, like "quote Mrs Hale flat move 280", counts too: it becomes the job.
    waiting = jobs_waiting(client, job)
    quoted = quotes_waiting_to_book(client, job)
    if len(waiting) + len(quoted) > 1:
        ask_question(client.id, f"book_which:{details}", 0)
        choices = [f"{job_label(each.number)}: {each.customer_name}, {each.work}" for each in waiting]
        choices += [f"{quote_label(each.number)}: {each.customer_name}, {each.title} (quoted)" for each in quoted]
        return Reply(f"There's more than one job for {job['customer_name']} to book in:\n" + "\n".join(choices[:MAX_BOOK_CHOICES])
                     + "\nWhich one? Send its number, or NEW for a new job.")
    if waiting or quoted:
        saved = waiting[0] if waiting else get_job(job_from_quote(client, quoted[0]))
        add_details(client, saved, job)
        return book_from_answer(client, saved.id, details)
    return book_from_answer(client, save_job(client.id, **job), details)


# Words that don't help tell one job's work from another's.
SMALL_WORDS = {"a", "an", "and", "at", "for", "her", "his", "in", "job", "of", "on", "the", "their", "to"}


def same_work(saved, said):
    """True if two descriptions could be one job, like "leaking tap" and "Leaking tap in the kitchen"."""
    saved, said = (set(re.findall(r"[a-z0-9]+", work.lower())) - SMALL_WORDS for work in (saved, said))
    # Nothing left means nobody said what the work was, so it could be any of their jobs.
    return saved <= said or said <= saved


def jobs_waiting(client, booking):
    """Return the customer's saved jobs that aren't in the diary yet and could be what's being booked."""
    name = booking["customer_name"]
    jobs = [job for job in jobs_for_customer(client.id, name) if name_key(job.customer_name) == name_key(name)]
    if not jobs:
        jobs = jobs_by_surname(client, name)
    # A different phone or address could be a different person with the same name.
    if any(name_clash(client.id, job.customer_name, booking["customer_phone"], booking["address"]) for job in jobs):
        return []
    return [job for job in jobs if job.starts_at is None and same_work(job.work, booking["work"])]


# A quote older than this many days isn't assumed to be what's being booked.
QUOTE_BOOK_DAYS = 90


def quotes_waiting_to_book(client, booking):
    """Return the customer's recent quotes with no job yet that could be what's being booked."""
    name = booking["customer_name"]
    since = now_utc() - timedelta(days=QUOTE_BOOK_DAYS)
    quotes = [
        quote for quote in quotes_for_customer(client.id, name)
        if quote.job_id is None and as_utc(quote.time) > since and get_invoice_for_quote(quote.id) is None
    ]
    exact = [quote for quote in quotes if name_key(quote.customer_name) == name_key(name)]
    # "Hale" is Mrs Hale, the same as for jobs.
    quotes = exact or [quote for quote in quotes if surname_of(quote.customer_name) == name.strip().lower()]
    if any(name_clash(client.id, quote.customer_name, booking["customer_phone"], booking["address"]) for quote in quotes):
        return []
    return [quote for quote in quotes if same_work(quote.title, booking["work"])]


def job_from_quote(client, quote):
    """Make the job for a quote that hasn't got one, and return its ID."""
    job_id = save_job(client.id, quote.customer_name, quote.title, customer_phone=quote.customer_phone)
    link_quote_to_job(quote.id, job_id)
    return job_id


def add_details(client, job, booking):
    """Add anything new the booking said to a saved job, keeping what the job already has."""
    work = booking["work"] if job.work == NO_WORK else job.work
    phone, address = job.customer_phone or booking["customer_phone"], job.address or booking["address"]
    if (work, phone, address) != (job.work, job.customer_phone, job.address):
        update_job(job.id, work, phone, address, None, None)


def book_which_answer(client, details, answer):
    """Book the job picked by its number for the time already given, or NEW to make another."""
    if answer.strip().upper().strip(".!") == "NEW":
        job = read_job(details)
        if job is None:
            return Reply(BOOK_HELP)
        job["customer_name"] = full_name(client.id, details, job["customer_name"])
        return book_from_answer(client, save_job(client.id, **job), details)
    quote_number = read_number(answer, ("QUOTE", "Q"), need_prefix=True)
    if quote_number is not None and get_quote_by_number(client.id, quote_number) is not None:
        quote = get_quote_by_number(client.id, quote_number)
        return book_from_answer(client, quote.job_id or job_from_quote(client, quote), details)
    number = read_number(answer, ("JOB", "J"))
    if number is None:
        # Not a number, so they've moved on to something else.
        return new_message_reply(client, answer)
    job = get_job_by_number(client.id, number)
    if job is None:
        ask_question(client.id, f"book_which:{details}", 0)
        return Reply(f"There's no job {job_label(number)}. Which one? Send its number, or NEW for a new job.")
    return book_from_answer(client, job.id, details)


# How many accepted quotes BOOK offers to choose from.
MAX_BOOK_CHOICES = 5


def book_choices(client):
    """For a bare BOOK, offer the accepted quotes that aren't booked yet, so nothing needs remembering."""
    waiting = quotes_to_book(client.id)
    if len(waiting) == 1:
        return book_quote(client, quote_label(waiting[0].number), "")
    if not waiting:
        ask_question(client.id, "new_booking", 0)
        return Reply("Tell me the job and when: who it's for, the work, and the day and time.")
    ask_question(client.id, "book_choice", 0)
    lines = [
        f"{place}. {quote.customer_name}, {quote.title} ({quote_label(quote.number)})"
        for place, quote in enumerate(waiting[:MAX_BOOK_CHOICES], start=1)
    ]
    return Reply("Which job do you want to book in?\n" + "\n".join(lines) + "\nReply with its number, or tell me a new job and when.")


def book_choice_answer(client, answer):
    """Book the quote picked from the BOOK list by its place, like "2", or treat the answer as a booking."""
    waiting = quotes_to_book(client.id)[:MAX_BOOK_CHOICES]
    first, _, when_text = answer.strip().partition(" ")
    if first.isdigit() and 1 <= int(first) <= len(waiting):
        return book_quote(client, quote_label(waiting[int(first) - 1].number), when_text)
    return book_reply(client, answer)


def book_quote(client, ref, when_text):
    """Book in the job for a quote, making the job from the quote if it hasn't got one."""
    quote, problem = find_quote(client, ref, "final")
    if problem:
        return problem
    job_id = quote.job_id
    if job_id is None:
        job_id = job_from_quote(client, quote)
    if when_text.strip():
        return book_from_answer(client, job_id, when_text)
    ask_question(client.id, "book_job", job_id)
    return Reply(f"When's {quote.customer_name}'s job? Like: Monday 9am, or Mon to Fri for a longer job.")


def new_visit(client, job, number):
    """Save another visit for a job, like "Wasp nest (visit 2)", and return its ID.

    It starts out cancelled, and is only reopened once it's booked, so UNDO takes it off again.
    """
    visit_id = save_job(client.id, job.customer_name, f"{job.work} (visit {number})", job.customer_phone, job.address)
    cancel_job(visit_id)
    return visit_id


def book_from_answer(client, job_id, answer):
    """Book a job for the time in the tradesperson's answer, or ask again if it's unclear."""
    job = get_job(job_id)
    booking = read_booking(answer, uk_now(now_utc()))
    if booking is None:
        ask_question(client.id, "book_job", job.id)
        return Reply(f"When's {job.customer_name}'s job? I couldn't tell from that. Like: Monday 9am.")
    starts_at, ends_on, *more_visits = booking
    # Moving a job that was already booked, or booking it for the first time.
    verb = "Moved" if job.starts_at else "Booked"
    visits = [new_visit(client, job, number) for number, _ in enumerate(more_visits, start=2)]
    remember(
        client, f"{job.customer_name}'s job {verb.lower()} to {when(starts_at, ends_on)}",
        ("job", job.id, ["starts_at", "ends_on", "status"]),
        *(("job", visit_id, ["starts_at", "ends_on", "status"]) for visit_id in visits),
    )
    book_job(job.id, starts_at, ends_on)
    for visit_id, (visit_start, _) in zip(visits, more_visits):
        reopen_job(visit_id)
        book_job(visit_id, visit_start)
    remember_customer(client.id, job.customer_name)
    text = f"{verb}: {job.customer_name}, {job.work}, {when(starts_at, ends_on)}."
    if more_visits:
        text += " Then again: " + "; ".join(when(start, None) for start, _ in more_visits) + "."
    clash = clash_question(client, job) if verb == "Booked" else None
    if clash:
        text += "\n" + clash
    elif job.work == NO_WORK:
        # "Book Emma Walsh Wednesday" doesn't say what the job is, so ask, like a workmate would.
        text += "\n" + ask_work(client, job)
    elif visit_requests.can_tell(client, job):
        # They asked through the request page, so they're waiting to hear.
        ask_question(client.id, "text_booking:" + json.dumps([job.id, *visits]), 0)
        text += f"\nShall I text {job.customer_name} to confirm? Reply YES."
    return Reply(text)


def text_booking_answer(client, job_ids, answer):
    """YES: text the customer who asked for a visit when it's booked for."""
    jobs = [job for job in (get_job(job_id) for job_id in job_ids) if job and job.client_id == client.id]
    if not jobs:
        return Reply("Sorry, I lost track of that job.")
    name = jobs[0].customer_name
    if answer.strip().upper().strip(".!") not in YES:
        return Reply(f"OK, I won't text {name}. They're still in your diary.")
    if visit_requests.text_booked(client, jobs):
        return Reply(f"Done. I've texted {name} to say when you're coming.")
    return Reply(f"Sorry, I couldn't text {name}. Best to give them a ring.")


def text_cancel_answer(client, job, answer):
    """YES: text the customer who asked for a visit that it's not going ahead."""
    if job is None or job.client_id != client.id:
        return Reply("Sorry, I lost track of that job.")
    if answer.strip().upper().strip(".!") not in YES:
        return Reply(f"OK, I won't text {job.customer_name}.")
    if visit_requests.text_cant_do(client, job):
        return Reply(f"Done. I've let {job.customer_name} know.")
    return Reply(f"Sorry, I couldn't text {job.customer_name}. Best to give them a ring.")


def requests_reply(client, details):
    """Show new job requests and the link to their page, or turn the page on or off."""
    choice = details.strip().upper()
    if choice in ("ON", "OFF"):
        if choice == "ON":
            visit_requests.turn_on(client.id)
        set_switch(client.id, "requests", choice == "ON")
        client = get_client_by_owner(client.owner_mobile)
    if choice == "OFF":
        return Reply("Done. Your job request page is off. Send REQUESTS ON to put it back, at the same link.")
    if not client.requests_on:
        ask_question(client.id, "confirm:REQUESTS ON", 0)
        return Reply("Your job request page is off. It's a link where customers tell you about a job and when suits them, "
                     "and I send it straight to you. Shall I turn it on? Reply YES.")
    link = visit_requests.page_link(client)
    if choice == "ON":
        extra = " I'll add it to your missed-call texts too: you can change that in Settings on My page." if client.request_link_on else ""
        return Reply(f"Done. Your job request page is on:\n{link}\nPut it on your website, Google profile or Facebook.{extra}")
    waiting = new_requests(client.id)
    if not waiting:
        return Reply(f"No new job requests. Your page is:\n{link}")
    lines = [f"{job_label(job.number)} {visit_requests.who_and_where(job)}: {job.work}. When: {visit_requests.when_suits(request)}."
             for request, job in waiting[:MAX_LISTED]]
    if len(waiting) > MAX_LISTED:
        lines.append(f"...and {len(waiting) - MAX_LISTED} more on My page.")
    example = job_label(waiting[0][1].number)
    return Reply("New job requests:\n" + "\n".join(lines)
                 + f"\n\nSend BOOK {example} to book one in, CALL {example} for their number, or CANCEL {example} if it's not for you.")


MOVE_HELP = "Tell me the job and the new time, like:\nMove J4 to Thursday 2pm\nMove Mrs Jones to Thursday 2pm"


def move_reply(client, details):
    """Move a booked job to a new time: "MOVE J4 Thursday 2pm" or "MOVE Mrs Jones to Thursday"."""
    text = details.strip()
    first, _, rest = text.partition(" ")
    if read_number(first, ("JOB", "J"), need_prefix=True) is not None:
        ref, new_time = first, rest
    else:
        # With a name, " to " splits who from when: "Mrs Jones to Thursday 2pm".
        ref, found, new_time = text.rpartition(" to ")
        if not found:
            return Reply(MOVE_HELP)
    job, problem = find_job(client, ref)
    if problem:
        return problem
    if job is None:
        return Reply(MOVE_HELP)
    if new_time.strip() == "":
        ask_question(client.id, "book_job", job.id)
        return Reply(f"When should {job.customer_name}'s job move to? Like: Thursday 2pm.")
    return book_from_answer(client, job.id, new_time)


def cancel_reply(client, details, ask=True):
    """Cancel a job: it's kept, but comes out of the diary.

    ask is False from My page, which has its own button for letting the customer know.
    """
    job, problem = find_job(client, details)
    if problem:
        return problem
    if job is None:
        return Reply("To cancel a job, send CANCEL and its number, like CANCEL J4, or the customer's name.")
    label = job_label(job.number)
    # A request that was never booked hasn't got a visit to cancel, or a place in the diary.
    request = None if job.starts_at else request_for_job(client.id, job.id)
    undone = (f"{job.customer_name}'s request is still waiting. Send BOOK {label} to book it in" if request
              else f"cancelling {job.customer_name}'s job")
    remember(client, undone, ("job", job.id, ["status"]))
    cancel_job(job.id)
    said = "OK, I've turned that one down" if request else "Cancelled"
    diary = " It's off your diary." if job.starts_at else ""
    text = f"{said}: {job.customer_name}, {job.work} ({label}).{diary} Send UNDO if that was a mistake."
    if ask and visit_requests.can_tell(client, job):
        ask_question(client.id, "text_cancel", job.id)
        what = "their visit's off" if job.starts_at else "you can't do this one"
        text += f"\nShall I text {job.customer_name} to say {what}? Reply YES."
    return Reply(text)


# How many quotes a list shows in each part.
MAX_LISTED = 5


def quote_line(quote):
    """Return one quote as a line for a list, like "Q3 Mrs Patel, Bathroom, £1,497.50"."""
    return f"{quote_label(quote.number)} {quote.customer_name}, {quote.title}, {money(quote.total_pence)}"


def quotes_reply(client):
    """List the client's open quotes: drafts to check, ones ready to send, and ones waiting for a reply."""
    quotes = open_quotes(client.id)
    parts = [
        ("Drafts to check (FINAL)", [q for q in quotes if q.status == "draft"]),
        ("Ready to send (SEND)", [q for q in quotes if q.status == "final" and q.sent_at is None]),
        ("Waiting for a reply (NUDGE)", [q for q in quotes if q.sent_at is not None]),
    ]
    lines = []
    for heading, listed in parts:
        if listed:
            lines += ["", f"{heading}:"] + [quote_line(quote) for quote in listed[:MAX_LISTED]]
            if len(listed) > MAX_LISTED:
                lines.append(f"...and {len(listed) - MAX_LISTED} more")
    if not lines:
        return Reply("No open quotes. Send QUOTE and the job to make one.")
    return Reply("Your open quotes:\n" + "\n".join(lines) + "\n\nSend the word and the number, like SEND Q3.")


# Words that don't say which quote, so "send quote" or "send a quote" means "which one?".
NOT_A_QUOTE = {"A", "THE", "QUOTE", "QUOTES", "MY", "IT"}


def send_choices(client):
    """Offer the final quotes not sent yet, so nothing needs remembering. Texting needs a pick, even for one."""
    ready = [q for q in open_quotes(client.id) if q.status == "final" and q.sent_at is None][:MAX_LISTED]
    if not ready:
        return Reply("No quotes are ready to send. Send QUOTES to see your drafts.")
    ask_question(client.id, "send_choice", 0)
    lines = [f"{place}. {quote_line(quote)}" for place, quote in enumerate(ready, start=1)]
    return Reply("Which quote shall I text to the customer?\n" + "\n".join(lines) + "\nReply with its number.")


def send_choice_answer(client, answer):
    """Send the quote picked from the SEND list by its place, like "2", or treat the answer as SEND."""
    ready = [q for q in open_quotes(client.id) if q.status == "final" and q.sent_at is None][:MAX_LISTED]
    picked = answer.strip()
    if picked.isdigit() and 1 <= int(picked) <= len(ready):
        return send_reply(client, quote_label(ready[int(picked) - 1].number))
    return send_reply(client, answer)


def send_reply(client, details):
    """Text a final quote, or an invoice like SEND INV-0003, to the customer.

    Jack asks for their mobile if he doesn't have it.
    """
    invoice_number = read_number(details, ("INVOICE", "INV"), need_prefix=True)
    if invoice_number is not None:
        return send_invoice_reply(client, invoice_number)
    if all(word in NOT_A_QUOTE for word in details.upper().split()):
        return send_choices(client)
    quote, problem = find_quote(client, details, "final")
    if problem:
        return problem
    if quote is None:
        return Reply("To text a quote to the customer, send SEND and its number, like SEND Q12.")
    label = quote_label(quote.number)
    if quote.status != "final":
        return Reply(f"{quote.customer_name}'s quote isn't finished yet. Send FINAL {label} first, so you've checked it.")
    phone = customer_mobile(quote)
    if phone is None:
        ask_question(client.id, "customer_mobile", quote.id)
        return Reply(f"What's {quote.customer_name}'s mobile number? Type it or share their contact, and I'll text them the quote.")
    return send_quote_to(client, quote, phone)


def send_quote_to(client, quote, phone):
    """Text the customer a link to their quote, from the tradesperson's own number."""
    if is_opted_out(client.id, phone):
        return Reply(
            f"{quote.customer_name} replied STOP to your texts, so I can't text them. "
            "Forward the PDF yourself instead."
        )
    link = customer_quote_link(quote.id, now_utc())
    text = (
        f"Hi {shown_name(quote.customer_name)}, here's your quote from {client.business_name} for "
        f"{quote.title}, {money(quote.total_pence)}: {link}\nAny questions, just reply to this text."
    )
    if not try_send(phone, text, client.twilio_number):
        alert_james(client, "couldn't text a quote to a customer.")
        return Reply("Sorry, that text didn't go through. We've been told. Forward the PDF yourself for now.")
    mark_quote_sent(quote.id, phone)
    return Reply(
        f"Sent {quote.customer_name} their quote ({phone}). "
        "I'll text you if they accept."
    )


def send_invoice_reply(client, number):
    """Text one of the client's invoices to the customer, by its number."""
    invoice = get_invoice_by_number(client.id, number)
    label = invoice_label(number)
    if invoice is None:
        return Reply(f"There's no invoice {label} for {client.business_name}.")
    if invoice.paid_at is not None:
        return Reply(f"Invoice {label} is already paid, so there's nothing to send.")
    quote = get_quote(invoice.quote_id)
    phone = customer_mobile(quote)
    if phone is None:
        ask_question(client.id, "invoice_mobile", invoice.id)
        return Reply(f"What's {quote.customer_name}'s mobile number? Type it or share their contact, and I'll text them the invoice.")
    return send_invoice_to(client, invoice, quote, phone)


def invoice_text(client, invoice, quote):
    """The text a customer gets with their invoice. Bank details stay on the invoice itself."""
    link = signed_link("invoice", invoice.id, now_utc(), lasts=timedelta(days=CUSTOMER_LINK_DAYS))
    return (
        f"Hi {shown_name(quote.customer_name)}, here's your invoice from {client.business_name} for {quote.title}, "
        f"{money(left_to_pay(quote))}{' after your deposit' if deposit_paid(quote) else ''}: {link}\nHow to pay is on the invoice. Any questions, just reply to this text."
    )


def send_invoice_to(client, invoice, quote, phone):
    """Text the customer a link to their invoice, from the tradesperson's own number."""
    label = invoice_label(invoice.number)
    if is_opted_out(client.id, phone):
        return Reply(f"{quote.customer_name} replied STOP to your texts, so I can't text them. Forward the PDF yourself instead.")
    if not try_send(phone, invoice_text(client, invoice, quote), client.twilio_number):
        alert_james(client, "couldn't text an invoice to a customer.")
        return Reply("Sorry, that text didn't go through. We've been told. Forward the PDF yourself for now.")
    mark_invoice_sent(invoice.id, phone)
    return Reply(f"Sent invoice {label} to {quote.customer_name} ({phone}).")


def invoice_mobile_answer(client, invoice_id, answer):
    """Use the customer's mobile Jack asked for, to text them their invoice."""
    invoice = get_invoice(invoice_id)
    quote = get_quote(invoice.quote_id)
    phone = uk_mobile(answer, answer)
    if phone is None:
        ask_question(client.id, "invoice_mobile", invoice_id)
        return Reply(f"That doesn't look like a UK mobile. What's {quote.customer_name}'s mobile, like 07700 900123?")
    return send_invoice_to(client, invoice, quote, phone)


def mobile_answer(client, quote_id, answer):
    """Use the customer's mobile Jack asked for, or ask again if it isn't one."""
    phone = uk_mobile(answer, answer)
    quote = get_quote(quote_id)
    if phone is None:
        ask_question(client.id, "customer_mobile", quote_id)
        return Reply(f"That doesn't look like a UK mobile. What's {quote.customer_name}'s mobile, like 07700 900123?")
    # A Mrs Jones we already have, with a different number, might be someone else: ask first,
    # or her invoice and reminders would later go to the other Mrs Jones's phone.
    clash = name_clash(client.id, quote.customer_name, phone, None)
    if clash and clash["phone"]:
        set_quote_customer(client.id, quote.id, phone=phone)
        ask_question(client.id, "quote_same_customer", quote.id)
        return Reply(f"You already have someone called {clash['name']} on {spaced_phone(clash['phone'])}. Is this the same person? "
                     "Reply YES, or NEW if it's someone else, and I'll send the quote.")
    return send_quote_to(client, quote, phone)


def quote_same_customer_answer(client, quote, answer):
    """YES: the same person with a new number. NEW: someone else, kept apart. Then send the quote."""
    if quote is None or quote.client_id != client.id or not quote.customer_phone:
        return Reply("Sorry, I lost track of that quote. Send SEND and its number to try again.")
    word = answer.strip().upper().rstrip(".!")
    if word in YES or word in ("SAME", "SAME PERSON"):
        customer = next((c for c in customers_for(client.id) if name_key(c["name"]) == name_key(quote.customer_name)), None)
        if customer:
            set_customer_phone(client.id, customer["id"], quote.customer_phone)
    elif word in ("NEW", "NO", "N", "NOPE", "DIFFERENT", "SOMEONE ELSE"):
        name = distinct_name(client.id, quote.customer_name, None)
        set_quote_customer(client.id, quote.id, name=name)
        remember_customer(client.id, name)
    else:
        ask_question(client.id, "quote_same_customer", quote.id)
        return Reply(f"Is this the same {quote.customer_name} you already have? Reply YES, or NEW if it's someone else.")
    quote = get_quote(quote.id)
    return send_quote_to(client, quote, quote.customer_phone)


def undo_reply(client):
    """Put back the last change Jack made."""
    description = undo_last_change(client.id)
    if description is None:
        return Reply("There's nothing to undo. I can undo the last change from the past 24 hours.")
    return Reply(f"Undone: {description}.")


def remember(client, description, *rows):
    """Keep rows as they are now, before a change, so UNDO can put them back.

    Each row is (table, its ID, the fields that will change).
    """
    remember_change(client.id, description, [snapshot(table, row_id, fields) for table, row_id, fields in rows])


DAY_NAMES = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def day_from_words(text, today):
    """Return the day a message asks about, like "tomorrow" or "thursday", or None for the whole week."""
    words = re.sub(r"[^a-z ]", " ", text.lower()).split()
    if "today" in words or "tonight" in words:
        return today
    if any(word in ("tomorrow", "tomorow", "tmrw", "tmw", "tomoz") for word in words):
        return today + timedelta(days=1)
    for word in words:
        for place, name in enumerate(DAY_NAMES):
            if len(word) >= 3 and name.lower().startswith(word):
                return today + timedelta(days=(place - today.weekday()) % 7)
    return None


def week_reply(client, details=""):
    """Return the client's booked jobs for the next 7 days, or for one day if they named it."""
    today = uk_now(now_utc()).date()
    jobs = booked_jobs(client.id, now_utc())
    day = day_from_words(details, today)
    if day is None:
        week = week_ahead(jobs, today)
        return Reply(f"Your week:\n{week}" if week else "Nothing booked for the next 7 days.")
    label = "Today" if day == today else "Tomorrow" if day == today + timedelta(days=1) else day_name(day)
    (_, todays), = calendar_days(jobs, day, 1)
    if not todays:
        return Reply(f"Nothing booked {label.lower() if label in ('Today', 'Tomorrow') else 'on ' + label}.")
    lines = [f"{label}{'' if label == day_name(day) else ' (' + day_name(day) + ')'}:"]
    for at, job in todays:
        where = f" ({job.address.splitlines()[0]})" if job.address else ""
        lines.append(f"  {at + ' ' if at else ''}{job.customer_name}: {job.work}{where}")
    return Reply("\n".join(lines))


def page_reply(client):
    """Send the client a one-time link to log in to their page."""
    token = create_login_link(client.id)
    return Reply(
        f"Here's your page: {settings.PUBLIC_URL}/login/{token}\n"
        f"Tap it within {LOGIN_LINK_MINUTES} minutes and you'll stay logged in for {SESSION_DAYS} days "
        "on that phone. Don't forward it: it logs in as you."
    )


def export_reply(client):
    """Send the client all their data as a spreadsheet."""
    if not settings.QUOTE_LINK_SECRET:
        alert_james(client, "couldn't export: QUOTE_LINK_SECRET isn't set.")
        return Reply("Sorry, exports aren't working right now. We've been told.")
    link = signed_link("export", client.id, now_utc(), lasts=export.LINK_LASTS, extension="xlsx")
    text = "Here's all your data: jobs, quotes, invoices and prices."
    if photos_for(client.id):
        text += " Your job photos come with Download my data, in Settings on My page."
    if expenses_for(client.id):
        text += " " + KEEP_YOUR_RECORDS
    return Reply(text, link)


KEEP_YOUR_RECORDS = (
    "Your expenses are in it too, and your receipt photos come with Download my data on My page. " + expenses.KEEP_A_COPY
)


# Receipts and expenses (Pro Plus). expenses.py reads them and adds them up.

PLUS_ONLY_RECEIPTS = "Saving receipts and tax summaries is part of Pro Plus. To upgrade, email hello@askjack.uk."


def expense_reply(client, details):
    """Save an expense the tradesperson typed, like EXPENSE Screwfix 42.50 materials."""
    if not plan_includes(client.plan, "plus"):
        return Reply(PLUS_ONLY_RECEIPTS)
    if ai.current_photos.get():
        # A photo captioned EXPENSE is a receipt to read, like RECEIPT.
        return receipt_reply(client, details)
    read = expenses.read_typed_expense(details, uk_now(now_utc()).date())
    if isinstance(read, str):
        return Reply(read)
    if read["category"] is None:
        return ask_category(client, read)
    return save_expense_from(client, read)


RECEIPT_HELP = (
    "Send me a photo of the receipt with the caption RECEIPT, one receipt at a time. "
    "No photo? Type it, like: EXPENSE Screwfix 42.50 materials"
)
RECEIPT_UNREADABLE = (
    "Sorry, I couldn't read that receipt. Try a closer, brighter photo, or type it, like: EXPENSE Screwfix 42.50 materials"
)


def receipt_reply(client, details):
    """Read a receipt off a photo and show it, saving it only once the tradesperson says YES."""
    if not plan_includes(client.plan, "plus"):
        return Reply(PLUS_ONLY_RECEIPTS)
    photos = ai.current_photos.get()
    if len(photos) != 1:
        return Reply(RECEIPT_HELP)
    read = read_receipt(uk_now(now_utc()).date())
    if read is None:
        return Reply(RECEIPT_UNREADABLE)
    # Kept like job photos: smaller, with hidden details like where it was taken removed.
    cleaned = clean_photo(photos[0][1])
    photo_id = hold_receipt_photo(client.id, cleaned) if cleaned else None
    date_read = read.pop("date_read")
    ask_question(client.id, expense_payload(read, photo_id), 0)
    shown = [
        f"Date: {uk_date(read['spent_on'])}" + ("" if date_read else " (I couldn't read it, so I've put today)"),
        f"Shop: {read['shop'] or 'not clear'}",
        f"Total: {money(read['total_pence'])}",
        f"VAT: {money(read['vat_pence'])}" if read["vat_pence"] else "VAT: none shown",
        f"For: {expenses.CATEGORIES[read['category']]}",
    ]
    return Reply(
        "I read this receipt:\n" + "\n".join(shown) + "\n\n"
        "Photos can be misread, so check it. Reply YES to save it, or a number to save it as something else:\n"
        + expenses.category_list()
    )


def expense_payload(read, photo_id=None):
    """Return an expense waiting for an answer as text, for the question Jack remembers."""
    return "expense:" + json.dumps({**read, "spent_on": read["spent_on"].isoformat(), "photo_id": photo_id})


def ask_category(client, read, photo_id=None):
    """Ask what an expense was for, remembering it until they answer."""
    ask_question(client.id, expense_payload(read, photo_id), 0)
    shop = f" at {read['shop']}" if read["shop"] else ""
    return Reply(f"What was the {money(read['total_pence'])}{shop} for? Reply with a number:\n" + expenses.category_list())


def save_expense_from(client, read, photo_id=None):
    """Save an expense the tradesperson has typed or said YES to, and say what was saved."""
    expense_id = save_expense(
        client.id, read["spent_on"], read["shop"], read["total_pence"], read["category"],
        vat_pence=read["vat_pence"], photo_id=photo_id,
    )
    line = expenses.expense_line(get_expense(client.id, expense_id))
    return Reply(f"Saved: {line}. Send TAX for this quarter so far. Wrong? Delete it on My page, under Money.")


def expense_answer(client, payload, answer):
    """Handle the answer about an expense: which category it is, or YES to what was read off a photo."""
    read = json.loads(payload)
    read["spent_on"] = date.fromisoformat(read["spent_on"])
    photo_id = read.pop("photo_id")
    category = expenses.category_from_answer(answer)
    if read["category"] is None:
        # Jack asked which category, so only a category will do.
        if category is None:
            ask_question(client.id, expense_payload(read, photo_id), 0)
            return Reply(f"Please reply with a number from 1 to {len(expenses.CATEGORIES)}:\n" + expenses.category_list())
        return save_expense_from(client, {**read, "category": category}, photo_id)
    if answer.strip().upper().strip(".!") in YES:
        return save_expense_from(client, read, photo_id)
    if category is not None:
        # A different category counts as YES with that change.
        return save_expense_from(client, {**read, "category": category}, photo_id)
    if photo_id:
        forget_receipt_photo(client.id, photo_id)
    return Reply("OK, I haven't saved it. You can type it instead, like: EXPENSE Screwfix 42.50 materials")


def tax_reply(client, details):
    """Show this tax quarter's money in and out, or last quarter's with TAX LAST."""
    if not plan_includes(client.plan, "plus"):
        return Reply(PLUS_ONLY_RECEIPTS)
    return Reply(expenses.quarter_text(client.id, details, uk_now(now_utc()).date()))


ACCOUNTANT_HELP = (
    "For a private link to send your accountant, send ACCOUNTANT for this tax quarter, ACCOUNTANT LAST for last quarter, "
    "ACCOUNTANT YEAR for this tax year, or ACCOUNTANT LAST YEAR for the one before."
)


def accountant_reply(client, details):
    """Give them a private link to send their accountant, for a tax quarter or year."""
    if not plan_includes(client.plan, "plus"):
        return Reply(PLUS_ONLY_RECEIPTS)
    today = uk_now(now_utc()).date()
    period = accountant.period_from_words(details, today)
    if period is None:
        return Reply(ACCOUNTANT_HELP)
    records = accountant.records_for(client, period)
    if not accountant.has_records(records):
        return Reply(f"There's no money in or out saved for {period.dates} yet.\n\n{ACCOUNTANT_HELP}")
    if not settings.QUOTE_LINK_SECRET:
        alert_james(client, "couldn't share with their accountant: QUOTE_LINK_SECRET isn't set.")
        return Reply("Sorry, links aren't working right now. We've been told.")
    share, figures = accountant.share_for(client.id, period), records["figures"]
    so_far = ", so far" if period.end > today else ""
    return Reply(
        f"Forward this link to your accountant:\n{accountant.share_link(share)}\n\n"
        f"It's your {period.name}{so_far}: {money(figures['income_pence'])} in, {money(figures['spent_pence'])} out, "
        f"and {expenses.plural(len(records['photo_ids']), 'receipt photo')}. They don't need a login, and they won't see your "
        f"customers' phone numbers, addresses or your notes.\n\n"
        f"It works until {uk_date(to_uk(share.expires_at))}. To turn it off sooner, send PAGE, then tap Money and For your accountant."
    )


def connect_reply(client, body):
    """Handle CONNECT and an accountant's code, or DISCONNECT ACCOUNTANT. Return None for anything else.

    Only exactly those, so "Connect the cooker at Mrs Jones's" is still a job.
    """
    words = body.upper().strip(" .!").split()
    if words == ["DISCONNECT", "ACCOUNTANT"]:
        firm = firms.firm_of_trade(client.id)
        firms.disconnect_trade(client.id)
        if firm is None:
            return Reply("You're not connected to an accountant.")
        return Reply(f"Done. {firm.name} can't see your records any more. They keep anything they've already downloaded.")
    if len(words) != 2 or words[0] != "CONNECT":
        return None
    firm = firms.firm_by_code(words[1])
    if firm is None:
        # A code always looks like one. Anything else is probably a job, like "connect cooker".
        if len(words[1]) == 6 and any(letter.isdigit() for letter in words[1]):
            return Reply("That code isn't working. Please ask your accountant to send their link again.")
        return None
    if not plan_includes(client.plan, "plus"):
        return Reply(PLUS_ONLY_RECEIPTS)
    now_with = firms.firm_of_trade(client.id)
    if now_with and now_with.id == firm.id:
        return Reply(f"You're already connected to {firm.name}. To stop, send DISCONNECT ACCOUNTANT.")
    ask_question(client.id, "connect", firm.id)
    instead = f" instead of {now_with.name}" if now_with else ""
    return Reply(
        f"Connect to {firm.name}{instead}?\n\nThey'll see your money in, money out and receipts, now and from now on, "
        "with your customers' names and what they paid. They won't see customers' phone numbers, addresses or your notes.\n\n"
        "You can stop any time. Reply YES to connect."
    )


def connect_answer(client, firm_id, answer):
    """Connect them to their accountant, only if they said YES."""
    firm = firms.get_firm(firm_id)
    if answer.strip().upper().strip(".!") not in YES:
        return Reply("OK, I haven't connected you.")
    if firm is None or not firm.active or not plan_includes(client.plan, "plus"):
        return Reply("Sorry, I couldn't connect you. Please ask your accountant to send their link again.")
    firms.connect_trade(firm.id, client.id)
    return Reply(f"Done, {firm.name} can see your records now. To stop, send DISCONNECT ACCOUNTANT.")


# Yearly checks (Pro Plus), like gas safety checks. yearly.py has the rules.

# Every job but a cancelled one can be a yearly one: usually it's already done.
NOT_CANCELLED = ("logged", "quoted", "booked", "done", "invoiced", "paid")


def find_yearly_job(client, ref, kind):
    """Find the job YEARLY means: by number, or the customer's newest job, one of that kind if there is one."""
    number = read_number(ref, ("JOB", "J"))
    if number is not None:
        job = get_job_by_number(client.id, number)
        return job, (None if job else Reply(f"There's no job {job_label(number)} for {client.business_name}."))
    jobs = jobs_for_customer(client.id, ref, statuses=NOT_CANCELLED)
    if not jobs:
        return None, Reply(f"There's no job for {ref}.")
    matching = [job for job in jobs if kind and yearly.kind_for(job.work) == kind]
    return (matching or jobs)[0], None


def yearly_reply(client, details):
    """Mark a job as one that comes round every year, like YEARLY J4 gas OK, or stop it with OFF."""
    if not plan_includes(client.plan, "plus"):
        return Reply(yearly.PLUS_ONLY)
    read = yearly.read_yearly(details)
    if read is None:
        return Reply(yearly.YEARLY_HELP)
    job, problem = find_yearly_job(client, read["ref"], read["kind"])
    if problem:
        return problem
    label = job_label(job.number)
    if read["off"]:
        removed = remove_yearly(client.id, job.id)
        return Reply(f"OK, no yearly reminder for {job.customer_name} ({label})." if removed
                     else f"{job.customer_name}'s job ({label}) isn't a yearly one.")
    kind = read["kind"] or yearly.kind_for(job.work) or "other"
    what = yearly.name_for(kind, read["what"], job)
    due_on = yearly.due_date(job, uk_now(now_utc()).date())
    check = get_yearly(client.id, set_yearly(client.id, job.id, kind, what, due_on, customer_ok=read["ok"]))
    text = (f"Saved: {job.customer_name}'s {what} ({label}) is yearly, next due {uk_date(due_on)}. "
            f"I'll ask you about texting them a reminder about a month before.")
    if yearly_consent(check):
        return Reply(text + f" {job.customer_name} has agreed to a reminder text.")
    return Reply(text + f" I'll only text {job.customer_name} if they agree: once they have, send YEARLY {label} OK.")


def due_line(client, number, check, today):
    """Return one yearly check for the DUE list, like "1. Mrs Jones, gas safety check, due 14 Jan 2028"."""
    job = get_job(check.job_id)
    problem = yearly.why_not(client, check, job) if job else "that job's gone"
    due = f"{check.due_on.day} {check.due_on:%b %Y}"
    late = " (overdue)" if check.due_on < today else ""
    return f"{number}. {job.customer_name if job else 'Unknown'}, {check.what}, due {due}{late}" + (f": {problem}" if problem else "")


def due_reply(client, details):
    """List the yearly checks due soon, to pick which customers to text. DUE SEND 7 texts one (the button)."""
    if not plan_includes(client.plan, "plus"):
        return Reply(yearly.PLUS_ONLY)
    words = details.split()
    if len(words) == 2 and words[0].upper() == "SEND" and words[1].isdigit():
        check = get_yearly(client.id, int(words[1]))
        if check is None:
            return Reply("I couldn't find that yearly check. Send DUE to see what's due.")
        return send_yearly_replies(client, [check])
    today = uk_now(now_utc()).date()
    checks = yearly.due_soon(client.id, today)
    if not checks:
        return Reply("Nothing yearly is due in the next two months. " + yearly.YEARLY_HELP.split("\n")[0])
    lines = [due_line(client, number, check, today) for number, check in enumerate(checks, start=1)]
    text = "Yearly checks due soon:\n" + "\n".join(lines)
    can_text = [check for check in checks if get_job(check.job_id) and not yearly.why_not(client, check, get_job(check.job_id))]
    if not can_text:
        return Reply(text)
    ask_question(client.id, "yearly_send:" + json.dumps([check.id for check in checks]), 0)
    return Reply(text + "\n\nReply with the numbers to text a reminder, like 1 3, or ALL.")


def due_answer(client, payload, answer):
    """Text reminders to the customers picked from the DUE list, by number or ALL."""
    checks = [check for check in (get_yearly(client.id, check_id) for check_id in json.loads(payload)) if check]
    words = answer.upper().replace(",", " ").split()
    if words == ["ALL"]:
        picked = checks
    elif words and all(word.isdigit() and 1 <= int(word) <= len(checks) for word in words):
        picked = [checks[int(word) - 1] for word in dict.fromkeys(words)]
    else:
        return Reply("OK, I won't text anyone. Send DUE to see the list again.")
    return send_yearly_replies(client, picked)


def send_yearly_replies(client, checks):
    """Text each picked customer their yearly reminder, and say who was and wasn't texted."""
    sent, not_sent = [], []
    for check in checks:
        job = get_job(check.job_id)
        name = job.customer_name if job else "Unknown"
        problem = yearly.send_reminder(client, check)
        if problem:
            not_sent.append(f"{name}: {problem}")
        else:
            sent.append(name)
    lines = []
    if sent:
        lines.append(f"Reminder texted to {', '.join(sent)}.")
    if not_sent:
        lines.append("Not texted:\n" + "\n".join(not_sent))
    return Reply("\n".join(lines))


def surname_of(name):
    """The last word of a customer's name, in small letters: "hale" for "Mrs Hale (Bootle)"."""
    return (shown_name(name).lower().split() or [""])[-1]


def jobs_by_surname(client, word):
    """Return open jobs for customers with this surname, however it's said: "Hale", "Hale's" or "the Patels"."""
    word = word.strip().lower().replace("’", "'")
    if not word or " " in word:
        return []
    for surname in dict.fromkeys((word, word.removesuffix("'s"), word.rstrip("'").removesuffix("s"))):
        jobs = [job for job in jobs_for_customer(client.id, surname)
                if surname_of(job.customer_name) == surname]
        if jobs:
            return jobs
    return []


def find_job(client, ref):
    """Find a client's open job from what they typed: a number like J4, or a customer's name.

    Return (job, None), (None, a Reply saying what's wrong), or (None, None) for nothing typed.
    """
    ref = ref.strip()
    if ref == "":
        return None, None
    number = read_number(ref, ("JOB", "J"))
    if number is not None:
        job = get_job_by_number(client.id, number)
        if job is None:
            return None, Reply(f"There's no job {job_label(number)} for {client.business_name}.")
        return job, None
    jobs = jobs_for_customer(client.id, ref)
    if not jobs and ref.lower().startswith("the "):
        # "The Hale move" or "the Patels": the word after "the" is the surname.
        jobs = jobs_by_surname(client, ref.split()[1])
    if not jobs:
        return None, Reply(f"There's no open job for {ref}.")
    if len(jobs) > 1:
        choices = ", ".join(f"{job_label(job.number)} ({job.work})" for job in jobs[:5])
        return None, Reply(f"{ref} has more than one open job: {choices}. Which one? Send its number.")
    return jobs[0], None


def done_reply(client, details):
    """Mark a job as finished, and offer to invoice it if it has a final quote."""
    job, problem = find_job(client, details)
    if problem:
        return problem
    if job is None:
        ask_question(client.id, "job_done", 0)
        return Reply("Which job's done? Send its number, like J4, or the customer's name.")
    remember(client, f"marking {job.customer_name}'s job done", ("job", job.id, ["status", "done_at"]))
    mark_job_done(job.id)
    text = f"Done: {job.customer_name}, {job.work}. Nice one."
    # Gas safety checks, boiler services and EICRs come round every year: offer to remember it.
    kind = yearly.kind_for(job.work)
    if kind and plan_includes(client.plan, "plus") and yearly_for_job(client.id, job.id) is None:
        name = yearly.KINDS[kind]
        text += (f" {name[:1].upper() + name[1:]}s come round every year: send YEARLY {job_label(job.number)} "
                 f"and I'll ask you about reminding {job.customer_name} next time (add OK if they're happy to get a text).")
    details = get_business_details(client.id)
    if details and details.review_link and any(q.review_ok for q in quotes_for_job(job.id)):
        text += f" {job.customer_name} said yes to a review request, so I'll text them tomorrow."
    quote = quote_to_invoice(client, job)
    if quote is not None and quote.status == "final":
        # Invoicing is what comes next. Only the Make invoice button: the quote's long been sent.
        label = quote_label(quote.number)
        if settings.WHATSAPP_INVOICE_BUTTONS:
            text += f" Tap Make invoice to bill {job.customer_name}."
            return Reply(text, None, buttons_for(settings.WHATSAPP_INVOICE_BUTTONS, quote.number))
        text += f" Send INVOICE {label} to bill {job.customer_name} for it."
        return Reply(text)
    if quote is not None:
        label = quote_label(quote.number)
        text += f" Their quote isn't finished yet. Send FINAL {label}, then you can invoice it."
    return Reply(text)


def quote_to_invoice(client, job):
    """Return the quote to invoice for a job, or None if there's nothing to invoice.

    Usually that's the job's own final quote. A quote made with QUOTE rather than
    from the job isn't linked to it, so then it's the customer's newest quote that
    has no job and no invoice yet, which gets linked to this job. It may be a draft.
    """
    quote = final_quote_for_job(job.id)
    if quote is not None:
        return quote if get_invoice_for_quote(quote.id) is None else None
    loose = [
        quote for quote in quotes_for_customer(client.id, job.customer_name)
        if quote.job_id is None and get_invoice_for_quote(quote.id) is None
    ]
    if not loose:
        return None
    # Newest first, but a final quote beats a newer draft: that's the one they agreed.
    quote = next((quote for quote in loose if quote.status == "final"), loose[0])
    if quote.status == "final":
        link_quote_to_job(quote.id, job.id)
    return quote


STARTER_TEXT = (
    "You're on Ask Jack Starter: I text back callers you miss and tell you who rang. "
    "Jobs, quotes, invoices and the rest are part of Pro. To upgrade to Pro, email hello@askjack.uk.\n"
    "Send ALERTS ON for missed-call alerts here on WhatsApp, or ALERTS OFF for texts."
)


def starter_reply(client, body):
    """Answer a Starter client: alerts can be switched, everything else is part of Pro."""
    words = body.strip()
    first_word = words.upper().split()[:1]
    if first_word == ["ALERTS"]:
        return alerts_reply(client, words[len("ALERTS"):])
    # The round-up covers missed calls too, so Starter clients can see theirs.
    if first_word == ["MONTH"]:
        return Reply(month_reply_text(client, words[len("MONTH"):], now_utc()))
    return Reply(STARTER_TEXT)


def nudge_reply(client, details):
    """Text a customer one friendly follow-up about a quote they haven't accepted."""
    quote, problem = find_quote(client, details, "final")
    if problem:
        return problem
    if quote is None:
        return Reply("To chase a quote, send NUDGE and its number, like NUDGE Q12.")
    label = quote_label(quote.number)
    if quote.accepted_at is not None:
        # Already accepted, so the chasing left is for the money.
        invoice = get_invoice_for_quote(quote.id)
        if invoice is None:
            return Reply(f"{quote.customer_name} has already accepted your quote. "
                         f"When the job's done, send INVOICE {label} to bill them.")
        if invoice.paid_at is not None:
            return Reply(f"{quote.customer_name} has already paid {invoice_label(invoice.number)}.")
        return remind_reply(client, invoice_label(invoice.number))
    if quote.sent_at is None:
        return Reply(f"{quote.customer_name}'s quote hasn't been sent yet. Send SEND {label} to text it to them.")
    # Once is friendly; more than that starts to feel like pestering.
    if quote.nudged_at is not None:
        return Reply(f"I've already sent {quote.customer_name} a follow-up about their quote. Best to give them a ring.")
    phone = customer_mobile(quote)
    if is_opted_out(client.id, phone):
        return Reply(f"{quote.customer_name} replied STOP to your texts, so I can't text them.")
    if not send_nudge(client, quote, phone):
        alert_james(client, "couldn't text a quote follow-up to a customer.")
        return Reply("Sorry, that text didn't go through. We've been told.")
    return Reply(f"Done. I've sent {quote.customer_name} a friendly follow-up about quote {label}.")


def reminders_reply(client, details):
    """Turn the day-before reminders to customers on or off."""
    choice = details.strip().upper()
    if choice in ("ON", "OFF"):
        set_reminders(client.id, choice == "ON")
    if choice == "ON":
        return Reply("Done. I'll text customers a reminder the day before their job.")
    if choice == "OFF":
        return Reply("Done. No more reminders to customers. Send REMINDERS ON to start again.")
    state = "on" if client.reminders_on else "off"
    return Reply(
        f"Reminders are {state}: the day before a job, I text the customer when you're booked to see them. "
        "Send REMINDERS ON or REMINDERS OFF."
    )


def alerts_reply(client, details):
    """Turn WhatsApp alerts on or off."""
    if details.strip().upper() == "ON":
        set_whatsapp_alerts(client.id, True)
        return Reply("Done. Missed-call alerts will come here. Send ALERTS OFF for texts.")
    if details.strip().upper() == "OFF":
        set_whatsapp_alerts(client.id, False)
        return Reply("Done. Missed-call alerts will come by text.")
    return Reply("Send ALERTS ON for alerts here, or ALERTS OFF for texts.")


# Every command, by its first word. Each handler gets the client and the rest of the message.
COMMANDS = {
    "LOG": lambda client, rest: log_reply(client, rest),
    "QUOTE": lambda client, rest: quote_reply(client, rest),
    "CHANGE": lambda client, rest: change_reply(client, rest),
    "FINAL": lambda client, rest: final_reply(client, rest),
    "INVOICE": lambda client, rest: invoice_reply(client, rest),
    "PRICE": lambda client, rest: price_reply(client, rest),
    "PRICES": lambda client, rest: prices_reply(client, rest),
    "MARKUP": lambda client, rest: markup_reply(client, rest),
    "HELP": lambda client, rest: Reply(HELP_TEXT),
    "ALERTS": lambda client, rest: alerts_reply(client, rest),
    "NUDGE": lambda client, rest: nudge_reply(client, rest),
    "REMINDERS": lambda client, rest: reminders_reply(client, rest),
    "PAID": lambda client, rest: paid_reply(client, rest),
    "OWED": lambda client, rest: owed_reply(client),
    "BOOK": lambda client, rest: book_reply(client, rest),
    "WEEK": lambda client, rest: week_reply(client, rest),
    "JOB": lambda client, rest: job_reply(client, rest),
    "NOTE": lambda client, rest: note_reply(client, rest),
    "EXPORT": lambda client, rest: export_reply(client),
    "PAGE": lambda client, rest: page_reply(client),
    "DONE": lambda client, rest: done_reply(client, rest),
    "MOVE": lambda client, rest: move_reply(client, rest),
    "CANCEL": lambda client, rest: cancel_reply(client, rest),
    "UNDO": lambda client, rest: undo_reply(client),
    "SEND": lambda client, rest: send_reply(client, rest),
    "QUOTES": lambda client, rest: quotes_reply(client),
    "REMIND": lambda client, rest: remind_reply(client, rest),
    "CALL": lambda client, rest: call_reply(client, rest),
    "PHONE": lambda client, rest: phone_reply(client, rest),
    "ADDRESS": lambda client, rest: address_reply(client, rest),
    "CUSTOMERS": lambda client, rest: customers_reply(client, rest),
    "MENU": lambda client, rest: group_reply(client, rest),
    "MONTH": lambda client, rest: Reply(month_reply_text(client, rest, now_utc())),
    "SETUP": lambda client, rest: setup_reply(client, rest),
    "EXPENSE": lambda client, rest: expense_reply(client, rest),
    "RECEIPT": lambda client, rest: receipt_reply(client, rest),
    "TAX": lambda client, rest: tax_reply(client, rest),
    "ACCOUNTANT": lambda client, rest: accountant_reply(client, rest),
    "YEARLY": lambda client, rest: yearly_reply(client, rest),
    "DUE": lambda client, rest: due_reply(client, rest),
    "REQUESTS": lambda client, rest: requests_reply(client, rest),
    "DEPOSIT": lambda client, rest: deposit_reply(client, rest),
}


# Photo types Claude can read.
PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
# A contact shared on WhatsApp arrives as a small vCard file.
CONTACT_TYPES = {"text/vcard", "text/x-vcard"}
MAX_CARD_BYTES = 100 * 1024
CARD_NO_MOBILE = "I couldn't find a UK mobile in that contact. Please type the number, like 07700 900123."
CARD_NOT_ASKED = (
    "Thanks, but I wasn't asking for a number just then. Share the contact when I ask for a "
    "customer's mobile, or type it with the job, like: LOG Mrs Jones, leaking tap, 07700 900123"
)


def name_from_card(card):
    """Return the name on a vCard, from its "FN:Mrs Jones" line, or ""."""
    if not card:
        return ""
    for line in card.decode("utf-8", errors="ignore").splitlines():
        name, _, value = line.partition(":")
        if name.split(";")[0].upper() == "FN":
            return value.strip()
    return ""


def mobile_from_card(card):
    """Return the first UK mobile in a vCard, as +447..., or None.

    Phone lines look like "TEL;TYPE=CELL:+44 7700 900123", sometimes with "item1." in front.
    """
    if not card:
        return None
    for line in card.decode("utf-8", errors="ignore").splitlines():
        name, _, value = line.partition(":")
        if name.split(".")[-1].upper().startswith("TEL"):
            mobile = uk_mobile(value, value)
            if mobile is not None:
                return mobile
    return None

# Commands that can use photos sent just before them without a caption.
USES_HELD_PHOTOS = {"PRICES", "PRICE", "SETUP", "QUOTE", "LOG", "RECEIPT", "EXPENSE"}
# How long to wait for the rest of a batch of photos, which arrive as separate messages.
HOLD_WAIT_SECONDS = 4


def held_reply(client, held_ids):
    """Answer a batch of captionless photos once, from the last of them to arrive.

    Each photo is its own message, handled at the same time as the others. Each waits a
    moment, then only the one that's newest replies; the rest send nothing.
    """
    time.sleep(HOLD_WAIT_SECONDS)
    held = held_photos(client.id, now_utc())
    if not held or held[-1][0] not in held_ids:
        return Reply("")
    count = len(held)
    them = "them" if count > 1 else "it"
    receipt = "\nRECEIPT to save a receipt for your tax records" if count == 1 and plan_includes(client.plan, "plus") else ""
    return Reply(
        f"Got {count} photo{'s' if count > 1 else ''}. What {'are they' if count > 1 else 'is it'}? Reply:\n"
        f"PRICES to save the prices on {them}\n"
        "SETUP if it's one of your own invoices\n"
        f"QUOTE and the job, to quote from {them}{receipt}"
    )


# Forwarded customer enquiries

# A job saved from forwarded messages is called this until Jack knows who it's from.
NEW_ENQUIRY = "New enquiry"
FORWARDED_VOICE = (
    "I can't listen to forwarded voice notes yet. Type what they said, starting with LOG, "
    "like: LOG Mrs Jones, leaking tap, SW1A 1AA"
)
FORWARDED_PHOTOS_ONLY = "Got the photos. Forward their message too, so I know what the job is."
FORWARD_HELP = (
    "Sorry, I couldn't make out the job from that. Tell me about it with LOG, "
    "like: LOG Mrs Jones, leaking tap, SW1A 1AA"
)


def forwarded_reply(client, body, media):
    """Hold a forwarded message or photo, and answer once the last of a batch arrives.

    Tradespeople forward a customer's messages, often several at once with photos, and
    WhatsApp sends each as its own message. Like captionless photos, each waits a moment,
    then only the newest reads the whole batch as one enquiry.
    """
    if any(kind.startswith("audio/") for _, kind in media):
        return Reply(FORWARDED_VOICE)
    mine = []
    if body.strip():
        mine.append(hold_forward(client.id, text=body.strip()))
    for link, kind in media:
        if kind in PHOTO_TYPES:
            mine.append(hold_forward(client.id, link=link, kind=kind))
    if not mine:
        return Reply(OTHER_FILES)
    time.sleep(HOLD_WAIT_SECONDS)
    held = held_forwards(client.id, now_utc())
    if not held or held[-1].id not in mine:
        return Reply("")
    return enquiry_reply(client, held)


def enquiry_reply(client, held):
    """Save a batch of forwarded messages and photos as one new job, and say what Jack found."""
    words = "\n".join(row.text for row in held if row.text)
    if not words:
        # Kept, so the message forwarded next still picks up these photos.
        return Reply(FORWARDED_PHOTOS_ONLY)
    forget_forwards(client.id)
    if too_many_jobs(client):
        return Reply(f"That's {MAX_QUOTES_PER_DAY} jobs today, the daily limit. Try again tomorrow.")
    # The photos help the AI see what the job is, and are kept on the job.
    photos = [(row.kind, download_media(row.link)) for row in held if row.link]
    photos = [(kind, data) for kind, data in photos if data]
    ai.current_photos.set(tuple(photos))
    job = read_enquiry(words)
    if job is None:
        return Reply(FORWARD_HELP)
    name = job["customer_name"] or NEW_ENQUIRY
    job_id = save_job(client.id, name, job["work"], job["customer_phone"], job["address"])
    number = get_job(job_id).number
    kept = 0
    for _, data in photos:
        # Cleaned like photos added on My page: turned upright, made smaller, hidden details removed.
        cleaned = clean_photo(data)
        if cleaned and add_job_photo(client.id, job_id, cleaned):
            kept += 1

    lines = [f"Saved their enquiry as a job: {name}, {job['work']} ({job_label(number)})."]
    if job["address"]:
        lines.append("Address: " + job["address"].replace("\n", ", "))
    if job["customer_phone"]:
        lines.append(f"Phone: {job['customer_phone']}")
    if kept:
        lines.append(f"{kept} photo{'s' if kept > 1 else ''} added to the job.")
    # Forwarding never says who sent the message, so Jack asks for what's missing.
    if job["customer_name"] and job["customer_phone"]:
        clash = clash_question(client, get_job(job_id))
        if clash:
            lines.append(clash)
        return Reply("\n".join(lines), None, buttons_for(settings.WHATSAPP_JOB_BUTTONS, number))
    ask_question(client.id, "enquiry_contact", job_id)
    lines.append("\nWho's it from? Share their contact, or type their name and mobile.")
    return Reply("\n".join(lines))


def enquiry_contact_answer(client, job_id, answer):
    """Put the name and mobile the tradesperson gave on a job saved from forwarded messages."""
    job = get_job(job_id)
    if job is None or job.client_id != client.id:
        return Reply("Sorry, I lost track of that. Please start again.")
    phone = uk_mobile(answer, answer) or job.customer_phone
    # What's left once the number's taken out is the name, like "Mrs Jones".
    typed_name = re.sub(r"\+?\d[\d\s()-]{6,}", " ", answer).strip(" ,.-\n")
    name = typed_name if job.customer_name == NEW_ENQUIRY and typed_name else job.customer_name
    if name == job.customer_name and phone == job.customer_phone:
        ask_question(client.id, "enquiry_contact", job_id)
        return Reply("Sorry, I didn't catch that. Share their contact, or type their name and mobile, like Mrs Jones 07700 900123.")
    set_job_customer(job_id, name, phone)
    label = job_label(job.number)
    if name == NEW_ENQUIRY or phone is None:
        ask_question(client.id, "enquiry_contact", job_id)
        missing = "name" if name == NEW_ENQUIRY else "mobile"
        return Reply(f"Thanks. What's their {missing}?")
    text = f"Done: {label} is for {name}, {phone}."
    clash = clash_question(client, get_job(job_id))
    if clash:
        text += "\n" + clash
    return Reply(text, None, buttons_for(settings.WHATSAPP_JOB_BUTTONS, job.number))


VOICE_NOT_YET = "Sorry, I couldn't make out that voice note. Could you send it again, or type it out?"
OTHER_FILES = "I can only read photos and messages for now. Please type it out, or send a photo."


# Voice notes up to this size, a few minutes long.
MAX_VOICE_BYTES = 20 * 1024 * 1024


def voice_reply(sender, link, kind):
    """Turn a voice note into words, then handle it as if they'd been typed.

    Jack starts by saying what he heard, so a mishearing is easy to spot.
    """
    audio = download_media(link, max_bytes=MAX_VOICE_BYTES)
    heard = transcribe(audio, kind) if audio else None
    if heard is None:
        return Reply(VOICE_NOT_YET)
    reply = whatsapp_reply(sender, from_the_command(heard, COMMANDS))
    return reply._replace(text=f'I heard: "{heard}"\n\n{reply.text}')


def whatsapp_reply(sender, body="", media=(), forwarded=False):
    """Handle a WhatsApp message and return our Reply, remembering it so "why?" can be explained."""
    reply = reply_to(sender, body, media, forwarded)
    text = body.strip()
    # Login links and codes aren't kept.
    secret = text.upper() == "ADMIN" or firm_chat.wants_login_code(text)
    if text and not forwarded and not is_why(text) and not secret and reply.text:
        client = get_client_by_owner(sender.removeprefix("whatsapp:"))
        if client is not None and client.active:
            remember_exchange(client.id, text, reply.text)
    return reply


# Ways of asking Jack to explain what he just said.
WHY_WORDS = {"WHY", "WHY NOT", "HOW COME", "WHAT", "EH", "HUH", "WHAT DO YOU MEAN", "WDYM",
             "WHAT DOES THAT MEAN", "I DONT UNDERSTAND", "DONT UNDERSTAND", "I DONT GET IT",
             "WHAT DID YOU DO", "WHY DID YOU DO THAT", "WHY DID YOU SAY THAT", "EXPLAIN"}


def is_why(text):
    """True if the message just asks Jack to explain himself, like "Why?" or "what do you mean"."""
    words = re.sub(r"[^A-Z ]", "", text.upper().replace("'", "").replace("’", ""))
    return " ".join(words.split()) in WHY_WORDS


def why_reply(client):
    """Explain Jack's last reply, from their message and what he said."""
    exchange = recent_exchange(client)
    if exchange is None:
        return Reply("Sorry, I'm not sure what you're asking about. Tell me what you'd like to do, or send HELP.")
    message, said = exchange
    explanation = explain_reply(message, said)
    if explanation:
        return Reply(explanation)
    if said.startswith("Sorry, I didn't catch that"):
        return Reply(f"I couldn't work out what \"{message}\" was asking me to do. Try starting with what you want, "
                     "like \"Book Mrs Jones Tuesday 9am\" or \"What's Dan's number?\", or send HELP.")
    return Reply(f"That was my answer to \"{message}\". If I got it wrong, send UNDO or say it another way.")


def with_known_names(client_id, body):
    """Write "Emma Walsh 2" or "emma walsh bootle" as the saved name, "Emma Walsh (2)".

    Nobody types the brackets that keep two customers apart, so without this
    "Book Emma Walsh 2" would book the other Emma Walsh.
    """
    for customer in customers_for(client_id):
        name = customer["name"]
        base, tag = shown_name(name), name[len(shown_name(name)):].strip(" ()")
        if not tag or base == name:
            continue
        words = r"\s+".join(re.escape(word) for word in base.split())
        typed = re.compile(rf"(?<!\w){words}\s*\(?\s*{re.escape(tag)}\s*\)?(?!\w)", re.IGNORECASE)
        body = typed.sub(lambda match: name, body)
    return body


def full_name(client_id, message, name):
    """Put back "(Bootle)" if the AI read "Emma Walsh (Bootle)" in the message as just "Emma Walsh"."""
    for customer in customers_for(client_id):
        saved = customer["name"]
        if saved != shown_name(saved) and saved.lower() in message.lower() and name_key(shown_name(saved)) == name_key(name):
            return saved
    return name


def moved_on(client, question, body):
    """If a message isn't an answer to Jack's question, say what he's leaving undone. None if it's an answer.

    Only for questions that would take any words as the answer: what a job is, and the ones
    waiting for a YES. Without this, "Mr Dunn paid me" was saved as Mrs Quinn's job.
    """
    asked, item_id = question
    words = body.upper().strip(" .!")
    # Plain answers don't need the AI.
    if words in YES or words in ("", "NO", "N", "NOPE", "NO THANKS", "SKIP", "LATER", "DUNNO", "ALL"):
        return None
    if words.replace(",", "").replace(" ", "").isdigit():
        return None

    photo_id = None
    if asked == "job_work":
        job = get_job(item_id)
        if job is None or job.client_id != client.id:
            return None
        asking = f"What's the job for {job.customer_name}? (What work needs doing.)"
        left = f"I still need to know what {job.customer_name}'s job is: send JOB {job.customer_name}: and the work any time."
    elif asked.startswith("confirm:"):
        meant = asked.removeprefix("confirm:")
        command, _, details = meant.partition(" ")
        what = "save the prices from your photo" if meant.startswith("PRICES") else check_first_words(command, details)
        asking = f"You'd like me to {what}? Reply YES and I'll do it."
        left = f"You didn't say YES, so I didn't {what}."
    elif asked.startswith("expense:"):
        read = json.loads(asked.removeprefix("expense:"))
        # With no category Jack asks again until he gets one, so nothing's lost there.
        if read["category"] is None or expenses.category_from_answer(body) is not None:
            return None
        photo_id = read["photo_id"]
        asking = "Shall I save this receipt? Reply YES, or say what it was for."
        left = "You didn't say YES, so I didn't save that receipt."
    elif asked == "connect":
        asking = "Shall I let your accountant see your records? Reply YES."
        left = "You didn't say YES, so I haven't connected you to your accountant."
    elif asked.startswith("setup_details:"):
        asking = "Shall I save these invoice details from your photo? Reply YES to save them."
        left = "You didn't say YES, so I didn't save the details from your photo."
    elif asked.startswith("text_booking:") or asked == "text_cancel":
        job = get_job(json.loads(asked.removeprefix("text_booking:"))[0] if asked != "text_cancel" else item_id)
        if job is None or job.client_id != client.id:
            return None
        about = "their visit" if asked != "text_cancel" else "you cancelling"
        asking = f"Shall I text {job.customer_name} about {about}? Reply YES."
        left = f"You didn't say YES, so I haven't texted {job.customer_name} about {about}."
    elif asked.startswith("yearly_send:"):
        asking = "Which customers shall I text a yearly reminder? Send their numbers, or ALL."
        left = "I haven't texted any yearly reminders. Send DUE to see the list again."
    else:
        return None

    if is_answer(asking, body):
        return None
    if photo_id:
        forget_receipt_photo(client.id, photo_id)
    return left


def reply_to(sender, body="", media=(), forwarded=False):
    """Handle a WhatsApp message and return our Reply.

    media is a list of (link, type) for anything attached, like a photo.
    forwarded is True when WhatsApp says the tradesperson forwarded it from another chat.
    """
    # Twilio writes WhatsApp numbers as "whatsapp:+447...", so take that off first.
    number = sender.removeprefix("whatsapp:")
    # James's admin login, only ever from his own alert mobile.
    if settings.ALERT_MOBILE and number == settings.ALERT_MOBILE and body.strip().upper() == "ADMIN":
        token = create_admin_link()
        return Reply(f"Admin login: {settings.PUBLIC_URL}/admin/login/{token}\nWorks once, for 15 minutes.")
    # An accountant whose code didn't come by text. First, as their mobile could be a tradesperson's too.
    if firm_chat.wants_login_code(body) and (answer := firm_chat.login_code(number)):
        return Reply(answer)
    client = get_client_by_owner(number)
    if client is None or not client.active:
        # Perhaps they send receipts to an accountant who uses Ask Jack.
        return Reply(firm_chat.reply_for(number, body, media) or WHATSAPP_NOT_A_CLIENT)
    if firm_chat.invite_code(body):
        return Reply("You already use Jack for your own business, so you don't need that link. "
                     "Ask your accountant for their connect link instead, and they'll see your records.")
    mark_client_seen(client.id)
    # Starter is missed calls only: no jobs, quotes or AI.
    if client.plan == "starter":
        return starter_reply(client, body)
    # Any AI calls for this message are logged against this client.
    ai.current_client_id.set(client.id)

    # Customers' messages forwarded by the tradesperson become a new job.
    if forwarded:
        return forwarded_reply(client, body, media)

    # A shared contact counts as its mobile typed out, so it can answer "What's their mobile?".
    cards = [link for link, kind in media if kind in CONTACT_TYPES]
    card_name = ""
    if cards:
        card = download_media(cards[0], max_bytes=MAX_CARD_BYTES)
        mobile = mobile_from_card(card)
        if mobile is None:
            return Reply(CARD_NO_MOBILE)
        card_name = name_from_card(card)
        body = f"{body.strip()} {mobile}".strip()
        media = [(link, kind) for link, kind in media if kind not in CONTACT_TYPES]

    voice_notes = [(link, kind) for link, kind in media if kind.startswith("audio/")]
    if voice_notes and not body.strip():
        return voice_reply(sender, *voice_notes[0])
    sent_photos = [(link, kind) for link, kind in media if kind in PHOTO_TYPES]
    if media and not body.strip():
        if not sent_photos:
            return Reply(OTHER_FILES)
        # WhatsApp sends each photo as its own message, so captionless ones wait for the next command.
        return held_reply(client, [hold_photo(client.id, link, kind) for link, kind in sent_photos])
    # A command straight after captionless photos uses them: three invoice photos, then PRICES.
    first_word = body.strip().split()[0].upper() if body.strip() else ""
    if not sent_photos and first_word in USES_HELD_PHOTOS:
        held = held_photos(client.id, now_utc())
        if held:
            sent_photos = [(link, kind) for _, link, kind in held]
            forget_held_photos(client.id)

    # Photos go to the AI with the words. Only job photos and receipts the trade says YES to are kept.
    photos = [(kind, download_media(link)) for link, kind in sent_photos]
    photos = [(kind, data) for kind, data in photos if data]
    ai.current_photos.set(tuple(photos))

    # A menu choice may arrive as its title, like "New quote", so use its command.
    body = with_known_names(client.id, command_for_title(body) or body.strip())
    command = body.upper()
    connecting = connect_reply(client, body)
    if connecting:
        return connecting
    # "Why?" explains his last reply. Any question he asked stays waiting for its answer.
    if is_why(body):
        return why_reply(client)
    # Jack's question only gets an answer if this isn't a new command.
    question = pop_question(client.id)
    if question is not None and not is_new_command(command):
        left_undone = moved_on(client, question, body)
        if left_undone is None:
            return answer_question(client, question, body, card_name)
        reply = new_message_reply(client, body)
        return reply._replace(text=f"{left_undone}\n\n{reply.text}")
    if cards and question is None:
        return Reply(CARD_NOT_ASKED)
    return new_message_reply(client, body)


def new_message_reply(client, body):
    """Do what a message asks, when it isn't the answer to one of Jack's questions."""
    command = body.upper()
    # The first word picks the command, so it can be followed by a space or a new line.
    first_word = command.split()[0] if command else ""
    # "Job 4 is done" is about finishing a job, so JOB only runs when it's clearly that command.
    if first_word in COMMANDS and not (first_word == "JOB" and not clearly_job_command(body[len(first_word):])):
        return COMMANDS[first_word](client, body[len(first_word):])
    # "Morning", "hi" and the like get the briefing, without asking the AI.
    if all(word.strip(".,!?") in GREETINGS for word in command.split()):
        return menu_reply(client)
    # "Tomorrow?" on its own means what's booked, not a booking: there's no question waiting.
    if command.strip("?!. ") in ("TODAY", "TOMORROW", "TMRW"):
        return week_reply(client, command)
    # Just a customer's name, like "Jack Copeland", gets their details without asking the AI.
    card = name_card_reply(client, body)
    if card:
        return card
    return plain_message_reply(client, body)


# Words that just mean "hello", so the message gets the briefing and menu.
GREETINGS = {"HI", "HELLO", "HEY", "HIYA", "MORNING", "GOOD", "AFTERNOON", "EVENING", "JACK",
             "MENU", "OPTIONS", "START", "ALRIGHT", "YO", "OK", "OKAY", "THANKS", "CHEERS", "TA"}

# Commands Jack checks before doing from a plain message: ones that text customers, saving an
# expense (the AI may have picked what it's for) and YEARLY (it may say the customer agreed).
CHECK_FIRST = {"SEND", "REMIND", "EXPENSE", "YEARLY"}
# Commands that change something UNDO can put back.
UNDOABLE_COMMANDS = {"PAID", "DEPOSIT", "DONE", "CANCEL", "MOVE", "FINAL", "CHANGE"}
YES = {"YES", "Y", "YEP", "YEAH", "YUP", "OK", "OKAY", "GO", "SURE", "DO IT"}


def check_first_words(command, details):
    """Say in plain words what a command that texts customers will do."""
    if command == "REMIND":
        return f"text {details} a reminder to pay" if details else "text everyone overdue a reminder to pay"
    if command == "REQUESTS":
        return "turn on your job request page"
    if command == "EXPENSE":
        return f"save this expense: {details}"
    if command == "YEARLY":
        return f"set up a yearly reminder: {details}"
    return f"do: {command} {details}".strip()


def plain_message_reply(client, body):
    """Work out which command a plain message means, and do it (or check first)."""
    routed = route_message(with_follow_on(client, body))
    if routed is None:
        # Kept for a month, numbers taken out, so James can see what to teach Jack next.
        save_misunderstood(client.id, body)
        return Reply(
            "Sorry, I didn't catch that. You can talk to me like a workmate, like \"Book Mrs Jones Tuesday 9am\", "
            "\"What's Dan's number?\" or \"Dan has paid\". Or tap a button.",
            None,
            (settings.WHATSAPP_MENU, {}) if settings.WHATSAPP_MENU else None,
        )
    command, details = routed
    meant = f"{command} {details}".strip()
    if command in CHECK_FIRST:
        # The question remembers the command itself, since there's no quote ID to keep.
        ask_question(client.id, f"confirm:{meant}", 0)
        return Reply(f"Just to check, you'd like me to {check_first_words(command, details)}? Reply YES and I'll do it.")
    reply = COMMANDS[command](client, details)
    if command in UNDOABLE_COMMANDS:
        return reply._replace(text=f"{reply.text} (I read that as {meant}. Send UNDO if I got it wrong.)")
    return reply


SOMETHING_WENT_WRONG = "Sorry, something went wrong there and I couldn't do that. Please try again in a minute."


def answer(sender, body="", media=(), forwarded=False):
    """Work out Jack's reply to a WhatsApp message, then send it.

    This runs after Twilio has been told we got the message. Twilio only waits 15
    seconds for an answer, and a voice note, a photo or a PDF can take longer, so
    the reply is sent through Twilio's API instead of in the answer to its request.
    """
    try:
        reply = whatsapp_reply(sender, body, media, forwarded)
        # Nothing to say, like the earlier photos in a batch: the last one answers for them all.
        if not (reply.text or reply.link or reply.buttons):
            return
        if reply.buttons:
            reply = send_with_buttons(sender, reply)
            if reply is None:
                return
        send_whatsapp(sender, body=reply.text, media_url=reply.link)
    except Exception as error:
        # Never silence: say sorry, and tell James. Only the error's type is logged,
        # since its message could hold a customer's details.
        print(f"WhatsApp reply failed: {type(error).__name__}", flush=True)
        client = get_client_by_owner(sender.removeprefix("whatsapp:"))
        if client is not None:
            alert_james(client, f"Jack couldn't answer a WhatsApp message ({type(error).__name__}).")
        else:
            note_problem(None, f"Jack couldn't answer someone who isn't a client ({type(error).__name__}).")
        try:
            send_whatsapp(sender, body=SOMETHING_WENT_WRONG)
        except Exception:
            pass


def send_with_buttons(to, reply):
    """Send the PDF, then the words with buttons.

    Return None if it all went, or what's left to send as a plain reply.
    """
    # Buttons can't go in a TwiML reply, so both are sent through Twilio's API,
    # the PDF first so the buttons arrive underneath it.
    template, gaps = reply.buttons
    pdf_sent = words_sent = False
    text = reply.text
    try:
        if reply.link:
            wait_until_sent(send_whatsapp(to, media_url=reply.link))
            pdf_sent = True
        if "\n" in text:
            # WhatsApp won't put new lines in a button message's gap, so longer replies
            # go first as their own message, with a short prompt above the buttons.
            wait_until_sent(send_whatsapp(to, body=text))
            words_sent, text = True, "What would you like to do?"
        send_whatsapp_buttons(to, template, {"1": text, **gaps})
        return None
    except Exception as error:
        # A plain reply is better than none, but nothing should arrive twice.
        print(f"Buttons failed: {type(error).__name__}", flush=True)
        if words_sent:
            return None
        return reply._replace(link=None) if pdf_sent else reply
