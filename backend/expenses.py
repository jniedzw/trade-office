"""Receipts and expenses (Pro Plus): the categories, the typed EXPENSE command and the tax quarters.

Jack keeps the records and adds them up for the tradesperson and their accountant. He never
sends anything to HMRC, and every summary says so.
"""

import re
from datetime import date, datetime, timedelta, timezone

import database
from diary import UK
from quotes import money, to_pence, uk_date

# The kinds of spending Jack offers, as (key, what the tradesperson sees). Kept short and in
# trade words; their accountant puts each one in the right box on the tax return.
CATEGORIES = {
    "materials": "Materials",
    "tools": "Tools and equipment",
    "van": "Van and travel",
    "office": "Phone and office",
    "clothing": "Clothing and PPE",
    "training": "Training and insurance",
    "other": "Other",
}

# Words a tradesperson might type for each category, all in lower case.
CATEGORY_WORDS = {
    "materials": {"materials", "material", "parts", "stock", "supplies"},
    "tools": {"tools", "tool", "equipment"},
    "van": {"van", "travel", "fuel", "diesel", "petrol", "parking", "toll", "tolls", "train", "mileage"},
    "office": {"phone", "office", "stationery", "software", "internet", "postage"},
    "clothing": {"clothing", "clothes", "ppe", "workwear", "boots"},
    "training": {"training", "course", "insurance"},
    "other": {"other"},
}

NOT_HMRC = "Jack keeps these records for you and your accountant. He doesn't send anything to HMRC."
# The same, said to the accountant.
NOT_HMRC_FIRM = "Jack doesn't send anything to HMRC."
# Jack keeps receipts while they're a client; when they leave, everything is deleted. So it's the
# tradesperson's own copy that HMRC's time limit applies to.
KEEP_A_COPY = "Keep a copy: HMRC asks you to keep records for at least 5 years after the 31 January deadline for that tax year."

EXPENSE_HELP = (
    "To save a receipt, send a photo of it with the caption RECEIPT. Or type it, like:\n"
    "EXPENSE Screwfix 42.50 materials\n"
    "Add VAT 7.08 if the receipt shows VAT, and yesterday or a date like 12/12 if it wasn't today."
)


def category_for(word):
    """Return the category key for a word like "diesel" or "Materials", or None."""
    word = word.strip(".,!").lower()
    for key, words in CATEGORY_WORDS.items():
        if word in words or word == CATEGORIES[key].lower():
            return key
    return None


def category_list():
    """Return the categories as a numbered list, for asking which one."""
    return "\n".join(f"{number}. {label}" for number, label in enumerate(CATEGORIES.values(), start=1))


def category_from_answer(answer):
    """Return the category key for an answer like "2", "tools" or "Van and travel", or None."""
    answer = answer.strip().strip(".!").lower()
    if answer.isdigit() and 1 <= int(answer) <= len(CATEGORIES):
        return list(CATEGORIES)[int(answer) - 1]
    for key, label in CATEGORIES.items():
        if answer == label.lower():
            return key
    words = answer.split()
    return category_for(words[0]) if len(words) == 1 else None


def day_from_word(word, today):
    """Return the day meant by "today", "yesterday", "12/12" or "12/12/26", or None.

    A day and month with no year means the last time that date came round.
    """
    word = word.lower()
    if word == "today":
        return today
    if word == "yesterday":
        return today - timedelta(days=1)
    found = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2}|\d{4}))?", word)
    if not found:
        return None
    day, month, year = found.groups()
    if year is None:
        year = today.year
    elif len(year) == 2:
        year = 2000 + int(year)
    try:
        when = date(int(year), int(month), int(day))
    except ValueError:
        return None
    if found.group(3) is None and when > today:
        when = when.replace(year=when.year - 1)
    return when


def tidy_shop(words):
    """Return a shop's name with each word starting with a capital, like "Screwfix" or "B&Q"."""
    return " ".join(word[:1].upper() + word[1:] if word.islower() else word for word in words)


def read_typed_expense(text, today):
    """Read "Screwfix 42.50 VAT 7.08 materials yesterday" into a dict, or return a problem as text.

    The dict has spent_on, shop, total_pence, vat_pence and category (None if they didn't say).
    Every number comes from their own words, so nothing needs checking with them.
    """
    words = text.split()
    total = vat = spent_on = category = None
    shop = []
    position = 0
    while position < len(words):
        word = words[position]
        if word.lower().strip(":") == "vat" and position + 1 < len(words):
            vat = to_pence(words[position + 1])
            if vat is None:
                return "I couldn't read the VAT. Write it like VAT 7.08."
            position += 2
            continue
        if total is None and re.fullmatch(r"£?\d[\d,]*(\.\d{1,2})?", word):
            total = to_pence(word)
        elif category is None and category_for(word):
            category = category_for(word)
        elif spent_on is None and day_from_word(word, today):
            spent_on = day_from_word(word, today)
        else:
            shop.append(word)
        position += 1
    if total is None:
        return EXPENSE_HELP
    if vat is not None and vat >= total:
        return "The VAT should be less than the total. Please check them and send it again."
    spent_on = spent_on or today
    if spent_on > today:
        return "That date hasn't happened yet. Please check it and send it again."
    return {
        "spent_on": spent_on, "shop": tidy_shop(shop), "total_pence": total,
        "vat_pence": vat or 0, "category": category,
    }


def expense_line(expense):
    """Return one expense on a line, like "14 Dec: Screwfix, £42.50 (VAT £7.08), Materials"."""
    shop = expense.shop or "No shop given"
    vat = f" (VAT {money(expense.vat_pence)})" if expense.vat_pence else ""
    return f"{expense.spent_on.day} {expense.spent_on:%b}: {shop}, {money(expense.total_pence)}{vat}, {CATEGORIES.get(expense.category, 'Other')}"


# UK tax quarters start on these days (month, day): the tax year runs from 6 April to 5 April.
QUARTER_STARTS = [(4, 6), (7, 6), (10, 6), (1, 6)]


def quarter_for(day):
    """Return (first day, day after the last) of the UK tax quarter a day falls in."""
    starts = sorted(
        date(year, month, start_day)
        for year in (day.year - 1, day.year, day.year + 1)
        for month, start_day in QUARTER_STARTS
    )
    start = max(start for start in starts if start <= day)
    return start, starts[starts.index(start) + 1]


def quarter_name(start):
    """Return a quarter's name, like "Q3 of the 2026-27 tax year"."""
    number = [month for month, _ in QUARTER_STARTS].index(start.month) + 1
    first_year = start.year if start.month >= 4 else start.year - 1
    return f"Q{number} of the {first_year}-{(first_year + 1) % 100:02} tax year"


def uk_midnight(day):
    """Return the start of a UK day in UTC, so an invoice paid at 11:30pm counts on the right day."""
    return datetime(day.year, day.month, day.day, tzinfo=UK).astimezone(timezone.utc)


def quarter_figures(client_id, start, end):
    """Return a quarter's money in and out for one client, from start up to (not including) end."""
    paid = database.paid_invoices_between(client_id, uk_midnight(start), uk_midnight(end))
    expenses = database.expenses_for(client_id, start, end)
    by_category = {}
    for expense in expenses:
        by_category[expense.category] = by_category.get(expense.category, 0) + expense.total_pence
    return {
        "income_pence": database.money_in(client_id, uk_midnight(start), uk_midnight(end)),
        "invoices": len(paid),
        "deposits": len(database.deposits_between(client_id, uk_midnight(start), uk_midnight(end))),
        "spent_pence": sum(expense.total_pence for expense in expenses),
        "receipts": len(expenses),
        "vat_pence": sum(expense.vat_pence for expense in expenses),
        # In the order of CATEGORIES, leaving out any with nothing spent.
        "by_category": [(CATEGORIES[key], by_category[key]) for key in CATEGORIES if key in by_category],
    }


def plural(count, word):
    """Return "1 receipt" or "3 receipts"."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def quarter_text(client_id, details, today):
    """Return the TAX reply: this quarter so far, or the last one with TAX LAST."""
    start, end = quarter_for(today)
    so_far = ", so far"
    if details.strip().upper() == "LAST":
        start, end = quarter_for(start - timedelta(days=1))
        so_far = ""
    figures = quarter_figures(client_id, start, end)
    payments = plural(figures["invoices"], "paid invoice")
    if figures["deposits"]:
        payments += f" and {plural(figures['deposits'], 'deposit')}"
    lines = [
        f"{quarter_name(start)}: {uk_date(start)} to {uk_date(end - timedelta(days=1))}{so_far}.",
        f"Money in: {money(figures['income_pence'])} from {payments}",
        f"Money out: {money(figures['spent_pence'])} from {plural(figures['receipts'], 'receipt')}",
    ]
    lines += [f"- {label}: {money(pence)}" for label, pence in figures["by_category"]]
    if figures["vat_pence"]:
        lines.append(f"VAT on those receipts: {money(figures['vat_pence'])}")
    lines += ["", NOT_HMRC, "Send ACCOUNTANT for a private link to share with your accountant."]
    return "\n".join(lines)
