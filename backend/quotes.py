"""Quotes: reading them from WhatsApp, money and dates, and signed PDF links."""

import hashlib
import hmac
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

import settings

# When the AI couldn't read a quote: say it again in plain words.
QUOTE_HELP = (
    "Sorry, I couldn't work out a quote from that. Tell me who it's for, the work and the price, like:\n"
    "Quote Mrs Patel bathroom, 3 days, 650 materials\n"
    "Or send it as a voice note."
)
# When there's no AI at all, only the exact typed format works.
QUOTE_FORMAT_HELP = (
    "To make a quote, send:\n"
    "QUOTE Mrs Jones | Bathroom refit | 1250.50\n"
    "- Remove old suite\n"
    "- Fit new basin and toilet"
)
# Phones often turn "-" into a bullet, so take either.
BULLETS = ("-", "•")

# How long a quote PDF link works for.
LINK_DAYS = 7


def money(pence):
    """Return whole pence as pounds, like 125050 -> £1,250.50."""
    # divmod gives the pounds and the pence left over, with no float rounding.
    pounds, pence = divmod(pence, 100)
    return f"£{pounds:,}.{pence:02}"


def deposit_asked(quote):
    """The deposit a quote asks for that hasn't been paid yet, in pence, or 0.

    A deposit as big as the price, like after the price was cut, is left out: it can't be right.
    """
    return quote.deposit_pence if quote.deposit_paid_at is None and quote.deposit_pence < quote.total_pence else 0


def deposit_paid(quote):
    """The deposit the customer has paid, in pence, or 0."""
    return quote.deposit_pence if quote.deposit_paid_at else 0


def left_to_pay(quote):
    """What a quote's invoice asks for, in pence: the price, less any deposit already paid."""
    return max(0, quote.total_pence - deposit_paid(quote))


def uk_date(day):
    """Return a date like 1 November 2026."""
    # Not strftime("%d"), which would give "01 November".
    return f"{day.day} {day.strftime('%B %Y')}"


def to_pence(price):
    """Turn a price like "£1,250.50" into 125050, or None if it isn't one."""
    # Decimal, not float, so "1250.50" is exactly 1250.50.
    try:
        pounds = Decimal(price.replace("£", "").replace(",", "").strip())
    except InvalidOperation:
        return None
    # Rule out 0, negatives, "nan" and fractions of a penny like 10.999.
    if not pounds.is_finite() or pounds <= 0 or pounds != round(pounds, 2):
        return None
    return int(pounds * 100)


# Long enough for "22mm copper pipe, 3m length", short enough to stay a name.
PRICE_NAME_MAX = 60
# Nothing a tradesperson saves as a standard price costs more than this.
PRICE_MAX_PENCE = 10_000_000


def read_price_line(line):
    """Read a price written like "boiler service 85", "Day rate: £250" or "copper pipe 15mm - 4.50".

    Return (name in lower case, pence), or None if it isn't written that way.
    The price is the last word, so numbers in the name, like 15mm, are fine.
    """
    name, _, price = line.strip().rpartition(" ")
    name = name.strip().rstrip(":-–=").strip().lower()
    pence = to_pence(price)
    if not name or pence is None or len(name) > PRICE_NAME_MAX or pence > PRICE_MAX_PENCE:
        return None
    return name, pence


def parse_scope(lines):
    """Return the text of lines like "- Fit new basin", or None if one isn't a bullet."""
    scope = []
    for line in lines:
        line = line.strip()
        if line == "":
            continue
        if not line.startswith(BULLETS) or line[1:].strip() == "":
            return None
        scope.append(line[1:].strip())
    return scope


def code_for(title):
    """Make a job code from a job's name, like BR for Bathroom refit, or JOB if it has no letters."""
    letters = "".join(word[0] for word in title.split() if word[:1].isascii() and word[:1].isalpha())
    return letters.upper()[:4] or "JOB"


def parse_quote(details):
    """Read "Mrs Jones | Bathroom refit | 1250.50" and any "- " lines under it into a dict,
    or None if it isn't written that way. A job code can go before the price, like
    "| BR | 1250.50"; without one, it's made from the job's name."""
    first_line, *other_lines = details.strip().splitlines() or [""]
    scope = parse_scope(other_lines)
    if scope is None:
        return None
    parts = [part.strip() for part in first_line.split("|")]
    if len(parts) == 3 and "" not in parts:
        parts.insert(2, code_for(parts[1]))
    if len(parts) != 4 or "" in parts:
        return None
    customer_name, title, job_code, price = parts
    # Job codes go in references, so keep them to a few plain letters.
    if not (job_code.isalpha() and job_code.isascii() and len(job_code) <= 4):
        return None
    total_pence = to_pence(price)
    if total_pence is None:
        return None
    return {
        "customer_name": customer_name,
        "title": title,
        "job_code": job_code.upper(),
        "total_pence": total_pence,
        "lines": scope,
    }


# A UK postcode at the end of an address, like L1 2AB or SW1A 1AA, with or without its space.
POSTCODE_AT_END = re.compile(r"\s*\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\s*$", re.IGNORECASE)


# "(Bootle)" at the end of a name tells two customers apart for the tradesperson.
CUSTOMER_TAG = re.compile(r"\s*\([^()]*\)\s*$")


def shown_name(name):
    """A customer's name as they see it: "Mrs Jones (Bootle)" is just "Mrs Jones" on her quote."""
    return CUSTOMER_TAG.sub("", name or "").strip() or (name or "")


def tidy_address(text):
    """Return an address with one part a line, however it was typed.

    "12 Test Road, Liverpool L1 2AB" becomes three lines: commas and new lines both start a
    new line, and a postcode at the end goes on its own line in capitals. Nothing is guessed:
    the words stay exactly as typed, so a house number can't be changed by mistake.
    """
    parts = [part.strip() for line in text.splitlines() for part in line.split(",") if part.strip()]
    if parts and (found := POSTCODE_AT_END.search(parts[-1])):
        postcode = f"{found.group(1)} {found.group(2)}".upper()
        before = parts[-1][:found.start()].strip()
        parts[-1:] = [before, postcode] if before else [postcode]
    return "\n".join(parts)


# Joining words stay small in the middle of a place name, like "Newton-le-Willows" or "Stoke on Trent".
SMALL_WORDS = {"on", "upon", "le", "la", "de", "in", "by", "under", "and", "the", "of", "cum", "next"}
COUNTRY = {"england", "uk", "u.k.", "united kingdom", "great britain"}


def shown_address(text):
    """Return the parts of an address as they look best on a page. What's saved is never changed.

    The country goes, as every job is here, the postcode is in capitals, and an address typed all in
    small letters gets its capitals. One with any capitals already is left as they typed it.
    """
    parts = [part for part in tidy_address(text or "").splitlines() if part.lower() not in COUNTRY]
    # With the country gone, a postcode that was before it is last, so it's found this time.
    parts = tidy_address(", ".join(parts)).splitlines()
    return [with_capitals(part) if part == part.lower() else part for part in parts]


def with_capitals(part):
    """Return "12a mill lane" as "12A Mill Lane"."""
    if POSTCODE_AT_END.fullmatch(part):
        return part.upper()
    words = []
    for n, word in enumerate(part.split(" ")):
        if n and word in SMALL_WORDS:
            words.append(word)
        elif re.fullmatch(r"\d+[a-z]", word):
            words.append(word.upper())
        else:
            words.append("-".join(bit if i and bit in SMALL_WORDS else bit[:1].upper() + bit[1:] for i, bit in enumerate(word.split("-"))))
    return " ".join(words)


def short_address(text):
    """Return just enough of an address to know where it is: the first line and the postcode, or the town without one."""
    parts = shown_address(text)
    return ", ".join(parts if len(parts) < 3 else [parts[0], parts[-1]])


def parse_job(details):
    """Read "Mrs Jones | 12 Elm Road, Liverpool | Leaking radiator" into a dict, or None.

    The address is optional, so "Mrs Jones | Leaking radiator" works too.
    """
    parts = [part.strip() for part in details.split("|")]
    if len(parts) not in (2, 3) or "" in parts:
        return None
    address = tidy_address(parts[1]) if len(parts) == 3 else None
    return {"customer_name": parts[0], "work": parts[-1], "address": address}


def job_label(number):
    """Return how a job's number is shown, like J4."""
    return f"J{number}"


def quote_label(number):
    """Return how a quote's number is shown, like Q12."""
    return f"Q{number}"


def invoice_label(number):
    """Return how an invoice's number is shown, like INV-0244."""
    return f"INV-{number:04}"


def read_number(text, prefixes, need_prefix=False):
    """Return the number in text like "12", "Q12", "#12" or "INV-0244", or None.

    prefixes are the letters that may come first, longest first, like ("INVOICE", "INV").
    With need_prefix, a bare number doesn't count: "4" isn't a job, but "J4" is.
    """
    text = text.strip().upper().replace(" ", "").lstrip("#")
    for prefix in prefixes:
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip("-#")
            break
    else:
        if need_prefix:
            return None
    return int(text) if text.isdigit() else None


def reference(prefix, job_code, day):
    """Return a quote reference like DPL-BR-011126.

    prefix is the business's letters, job_code the job's (BR for bathroom).
    """
    return f"{prefix}-{job_code}-{day.strftime('%d%m%y')}"


def link_signature(kind, item_id, expires):
    """Return a code that only someone with the secret can make for this link."""
    # kind is "quote" or "invoice", so a quote's code can't open invoice 1 as well.
    message = f"{kind}:{item_id}:{expires}".encode()
    secret = settings.QUOTE_LINK_SECRET.encode()
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def signed_link(kind, item_id, now, lasts=timedelta(days=LINK_DAYS), extension="pdf", path=None):
    """Return a private link that stops working once the time in lasts is up.

    It points at /{kind}s/{id}.{extension}, like /quotes/12.pdf, unless path says otherwise.
    """
    expires = int((now + lasts).timestamp())
    signature = link_signature(kind, item_id, expires)
    where = path or f"/{kind}s/{item_id}.{extension}"
    return f"{settings.PUBLIC_URL}{where}?expires={expires}&sig={signature}"


# How long a customer's quote page works: long enough to think it over.
CUSTOMER_LINK_DAYS = 30


def customer_quote_link(quote_id, now):
    """Return the private link a customer gets to see and accept their quote."""
    return signed_link(
        "customer", quote_id, now, lasts=timedelta(days=CUSTOMER_LINK_DAYS), path=f"/q/{quote_id}"
    )


def link_is_valid(kind, item_id, expires, signature, now):
    """Return True if we made this link for this item and it hasn't run out."""
    if not settings.QUOTE_LINK_SECRET or expires < now.timestamp():
        return False
    # compare_digest takes the same time whatever matches, so the code can't be guessed bit by bit.
    return hmac.compare_digest(signature, link_signature(kind, item_id, expires))


def uk_phone(text):
    """Return a UK number as +44..., "" if text is blank, or None if it isn't a UK number."""
    digits = "".join(c for c in text if c.isdigit())
    if digits == "":
        return ""
    if digits.startswith("0044"):
        digits = digits[2:]
    if digits.startswith("44"):
        digits = "0" + digits[2:].removeprefix("0")  # +44 (0)7700 900123 is common too
    # An iPhone can fill in a mobile with its +44 taken off, leaving 7700 900123.
    if len(digits) == 10 and digits.startswith("7"):
        digits = "0" + digits
    # UK numbers are 0 then 10 digits; 01, 02, 03 and 07 cover landlines and mobiles.
    if len(digits) == 11 and digits[:2] in ("01", "02", "03", "07"):
        return "+44" + digits[1:]
    return None
