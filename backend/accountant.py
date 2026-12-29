"""Records for a tradesperson's accountant (Pro Plus): the periods they can pick, and the private link.

The accountant gets money in, money out and receipt photos for one tax quarter or year, and
nothing else: no phone numbers, addresses, notes, quotes or jobs. accountant_page.py has the
pages, export.py makes the spreadsheet, and whatsapp.py makes a link when they send ACCOUNTANT.
"""

from datetime import date, timedelta
from typing import NamedTuple

import database
import expenses
from quotes import deposit_paid, invoice_label, left_to_pay, quote_label, signed_link, uk_date

# How long a link works, and how much life an old one needs before it's handed out again.
LINK_LASTS = timedelta(days=30)
REUSE_IF_LEFT = timedelta(days=7)
# This quarter and the four before it, so the same quarter last year is always there.
QUARTERS_OFFERED = 5


class Period(NamedTuple):
    """A tax quarter or tax year: from start up to (not including) end."""

    key: str
    name: str
    start: date
    end: date

    @property
    def last_day(self):
        return self.end - timedelta(days=1)

    @property
    def dates(self):
        """Its dates in words, like "6 October 2026 to 5 January 2027"."""
        return f"{uk_date(self.start)} to {uk_date(self.last_day)}"


def make_period(start, end):
    """Return the period for these dates, named as a quarter or a whole tax year."""
    if expenses.quarter_for(start)[1] == end:
        return Period(f"quarter-{start}", expenses.quarter_name(start), start, end)
    return Period(f"year-{start.year}", f"{start.year}-{(start.year + 1) % 100:02} tax year", start, end)


def tax_year_for(day):
    """Return (first day, day after the last) of the UK tax year a day falls in."""
    year = day.year if day >= date(day.year, 4, 6) else day.year - 1
    return date(year, 4, 6), date(year + 1, 4, 6)


def quarters(today):
    """Return the tax quarters on offer, this one first."""
    found = []
    day = today
    for _ in range(QUARTERS_OFFERED):
        start, end = expenses.quarter_for(day)
        found.append(make_period(start, end))
        day = start - timedelta(days=1)
    return found


def years(today):
    """Return this tax year and the last one."""
    start, end = tax_year_for(today)
    return [make_period(start, end), make_period(*tax_year_for(start - timedelta(days=1)))]


def find_period(key, today):
    """Return the period on offer with this key, or this quarter if there isn't one."""
    offered = quarters(today) + years(today)
    return next((period for period in offered if period.key == key), offered[0])


# What someone might write after ACCOUNTANT. Anything else gets help, not a link they didn't ask for.
PERIOD_WORDS = {"LAST", "PREVIOUS", "THIS", "TAX", "QUARTER", "YEAR", "SO", "FAR", "THE", "FOR", "MY"}


def period_from_words(words, today):
    """Return the period meant by "", "LAST", "YEAR" or "LAST YEAR", or None if it isn't one of those."""
    said = set(words.upper().replace(".", " ").replace("'S", "").split())
    if not said <= PERIOD_WORDS:
        return None
    choices = years(today) if "YEAR" in said else quarters(today)
    return choices[1] if said & {"LAST", "PREVIOUS"} else choices[0]


def payments_in(client_id, period):
    """Return every payment in a period as dicts, oldest first: deposits, and invoices paid.

    Each counts on the day it arrived, the same as TAX, so the two always agree.
    """
    start, end = expenses.uk_midnight(period.start), expenses.uk_midnight(period.end)
    rows = [
        {"paid_at": invoice.paid_at, "what": "Invoice", "number": invoice_label(invoice.number),
         "customer": quote.customer_name, "pence": left_to_pay(quote), "deposit_pence": deposit_paid(quote)}
        for invoice, quote in database.paid_invoices_between(client_id, start, end)
    ] + [
        {"paid_at": quote.deposit_paid_at, "what": "Deposit", "number": quote_label(quote.number),
         "customer": quote.customer_name, "pence": quote.deposit_pence, "deposit_pence": 0}
        for quote in database.deposits_between(client_id, start, end)
    ]
    # A deposit that covered the whole price leaves an invoice for nothing: no money moved that day.
    return sorted((row for row in rows if row["pence"]), key=lambda row: row["paid_at"])


def records_for(client, period):
    """Return everything the accountant gets for a period, for the page and the spreadsheet."""
    spent = database.expenses_for(client.id, period.start, period.end)
    with_photo = database.expenses_with_photos(client.id)
    return {
        "business_name": client.business_name,
        "period": period,
        "payments": payments_in(client.id, period),
        "expenses": spent,
        "photo_ids": {expense.id for expense in spent} & with_photo,
        "figures": expenses.quarter_figures(client.id, period.start, period.end),
    }


def has_records(records):
    """True if there's anything in the period worth sending."""
    return bool(records["payments"] or records["expenses"])


def share_link(share):
    """Return a share's private address. It's signed, so changing any part of it stops it working."""
    # expires_at already says when it ends, so nothing is added to it here.
    return signed_link("accountant", share.code, database.as_utc(share.expires_at), lasts=timedelta(0), path=f"/a/{share.code}")


def share_for(client_id, period):
    """Return the live link for a period, making one if there isn't one with a week or more left."""
    now = database.now_utc()
    for share in database.accountant_shares(client_id, now + REUSE_IF_LEFT):
        if (share.start, share.end) == (period.start, period.end):
            return share
    return database.add_accountant_share(client_id, period.start, period.end, now + LINK_LASTS)
