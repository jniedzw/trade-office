"""Deposits: asking for one on a quote, and recording it when it arrives.

The money goes straight to the tradesperson's bank, never through Ask Jack: this only
keeps track. A quote has one deposit. Once it's in, the invoice asks for the rest, and
it counts as money in on the day it arrived.
"""

import re

import database
from quotes import money, quote_label, to_pence

PAID_WORDS = {"PAID", "RECEIVED", "IN", "ARRIVED", "GOT", "PAYED"}
OFF_WORDS = {"OFF", "NONE", "REMOVE", "DELETE", "CANCEL"}
# Words that don't say who or how much, so "a £50 deposit from Mrs Hale" still reads.
FILLER = {"DEPOSIT", "A", "THE", "OF", "FOR", "FROM", "ON", "HAS", "HAVE", "HIS", "HER", "THEIR", "QUOTE", "ASK", "ADD", "AND",
          "WITH", "PLEASE", "TO", "IS", "QUID", "POUNDS", "UP", "FRONT", "UPFRONT", "ME"}
AMOUNT = re.compile(r"£?\d[\d,]*(?:\.\d{1,2})?%?")
# Commas only inside thousands, so "1500, deposit of 100" isn't read as "1500, deposit".
SUM = r"£?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?\s*%?"
# A deposit mentioned while describing a job: "with a £50 deposit", or "deposit of 100".
BEFORE = re.compile(
    rf",?\s*(?P<link>(?:\b(?:and|with|plus|add|ask for|an?|the)\s+)*)(?<![\w£.,])(?P<sum>{SUM})\s*(?:pounds?\b|quid\b)?\s*\bdeposit\b",
    re.IGNORECASE,
)
AFTER = re.compile(
    rf",?\s*(?:\b(?:and|with|plus|add|ask for|an?|the)\s+)*\bdeposit\s+(?P<link>(?:(?:of|is|to be)\s+)?)(?P<sum>{SUM})(?![\w.,]*\d)(?!\w)",
    re.IGNORECASE,
)


def amount_from(text, total_pence):
    """Turn "50", "£50" or "20%" into pence, using the quote's price for a percentage. None if it isn't one."""
    text = text.replace(" ", "")
    if text.endswith("%"):
        percent = to_pence(text[:-1])
        # To the nearest pound, since nobody asks for a £127.43 deposit.
        return round(total_pence * percent / 10_000 / 100) * 100 or None if percent else None
    return to_pence(text)


def read_command(details):
    """Read what follows DEPOSIT: return (who, amount, paid, off).

    who is a quote number or a name, and amount is still text, like "50" or "20%", or "".
    """
    words = details.replace("\n", " ").split()
    plain = [word.upper().strip(".,!?") for word in words]
    paid = any(word in PAID_WORDS for word in plain)
    off = any(word in OFF_WORDS for word in plain)
    left = [word.strip(",!?").rstrip(".") for word, name in zip(words, plain) if name not in PAID_WORDS | OFF_WORDS | FILLER]
    amounts = [place for place, word in enumerate(left) if AMOUNT.fullmatch(word)]
    # Words that can only be money go first, so "3 £50" is quote 3. Then the last number.
    money_words = [place for place in amounts if left[place].startswith("£") or left[place].endswith("%")]
    place = money_words[-1] if money_words else amounts[-1] if amounts else None
    amount = left.pop(place) if place is not None else ""
    return " ".join(left), amount, paid, off


def take_mention(text):
    """Find a deposit in a message about a quote. Return (the text without it, the amount or "")."""
    def is_clear(found):
        return found is not None and bool(found["link"] or "£" in found["sum"] or "%" in found["sum"])

    before, after = BEFORE.search(text), AFTER.search(text)
    found = before or after
    if before and after and before.end() >= after.start():
        # A number on both sides, like "bathroom 1500 deposit 100" or "with a 50 deposit 3 days".
        # Go by "with a", "of" or a £ sign. If that doesn't settle it, a number that ends the message is the deposit.
        if is_clear(after) != is_clear(before):
            found = after if is_clear(after) else before
        else:
            found = after if text[after.end():].strip(" .!") == "" else before
    if found is None:
        return text, ""
    rest = " ".join(filter(None, [text[:found.start()].rstrip(" ,"), text[found.end():].lstrip(" ,")]))
    return rest, found["sum"].strip()


def problem_with(quote, pence):
    """Say why a quote can't have this deposit, or "" if it can."""
    label = quote_label(quote.number)
    if quote.total_pence == 0:
        return f"{quote.customer_name}'s quote ({label}) has no price yet. Add that first, then the deposit."
    if not pence:
        return "I couldn't read that amount. Send it like 50, or 20%."
    if pence >= quote.total_pence:
        return (f"{money(pence)} is the whole price of {label} or more, so it's not a deposit. "
                f"If they've paid it all, send INVOICE {label}, then PAID.")
    return ""


def save(client_id, quote, pence, paid):
    """Save a quote's deposit, as asked for or as paid. pence 0 takes it off.

    A customer who's paid a deposit has said yes, so a finished quote counts as accepted too:
    otherwise Jack would ask about chasing them for an answer.
    """
    fields = ["deposit_pence", "deposit_paid_at", "accepted_at"]
    what = f"the deposit on {quote_label(quote.number)}"
    database.remember_change(client_id, what, [database.snapshot("quote", quote.id, fields)])
    database.set_deposit(quote.id, pence, paid)


def left_words(quote):
    """Say what's left to pay on a quote, like "£400.00 left to pay"."""
    return f"{money(quote.total_pence - quote.deposit_pence)} left to pay"
