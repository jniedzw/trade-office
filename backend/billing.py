"""Talking to Stripe about a client's subscription.

Customers pay through a Stripe payment link, which starts a subscription with a free trial
straight away. Setting someone up can take a while (their number has to be registered), so
when James makes them live, their free month starts again from that day: see start_free_month.

Needs a Stripe key allowed to write subscriptions (STRIPE_SECRET_KEY in .env).
"""

import re
from datetime import timedelta
from typing import NamedTuple

import requests

import settings

STRIPE_SUBSCRIPTIONS = "https://api.stripe.com/v1/subscriptions/"
FREE_DAYS = 30
# Which plan each monthly price in pence is, to follow customers who switch plan in Stripe.
# Change these if the prices in Stripe change. Discount codes don't matter: they're separate.
# Pro Plus went from £69 to £65 in December 2026; £69 stays so anyone still on the old
# price is still followed.
PLAN_BY_PRICE = {2900: "starter", 4900: "pro", 6500: "plus", 6900: "plus"}


def good_subscription_id(text):
    """Return True if this looks like a Stripe subscription ID, like sub_1AbC..."""
    return bool(re.fullmatch(r"sub_[A-Za-z0-9]{8,100}", text))


def start_free_month(subscription_id, now):
    """Make this subscription's free trial end FREE_DAYS from now. Return None, or what went wrong.

    The first payment is then taken when the trial ends. proration_behavior "none" stops
    Stripe charging or crediting anything for the change itself.
    """
    return set_trial_end(subscription_id, int((now + timedelta(days=FREE_DAYS)).timestamp()))


def end_free_month(subscription_id):
    """End this subscription's free trial now, so Stripe takes the first payment straight away.

    For a returning customer: they sign up again through the usual payment link, which
    starts a free month, but they've had theirs. Return None, or what went wrong.
    """
    return set_trial_end(subscription_id, "now")


def set_trial_end(subscription_id, trial_end):
    """Move a subscription's trial end to trial_end (a time in seconds, or "now"). Return None, or what went wrong."""
    if not settings.STRIPE_SECRET_KEY:
        return "There's no Stripe key on the server."
    if not good_subscription_id(subscription_id):
        return "That isn't a Stripe subscription ID. They start sub_."
    try:
        response = requests.post(
            STRIPE_SUBSCRIPTIONS + subscription_id,
            data={"trial_end": trial_end, "proration_behavior": "none"},
            auth=(settings.STRIPE_SECRET_KEY, ""),
            timeout=10,
        )
    except requests.RequestException:
        return "Stripe didn't answer. Please try again."
    if response.status_code != 200:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = f"error {response.status_code}"
        return f"Stripe said no: {message}"
    return None


def get_subscription(subscription_id):
    """Ask Stripe for a subscription. Return it as a dict, or None if that didn't work."""
    if not settings.STRIPE_SECRET_KEY or not good_subscription_id(subscription_id):
        return None
    try:
        response = requests.get(STRIPE_SUBSCRIPTIONS + subscription_id, auth=(settings.STRIPE_SECRET_KEY, ""), timeout=10)
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    return response.json()


def plan_of(subscription):
    """Return which plan a Stripe subscription is for, from its monthly price, or None if we can't tell."""
    try:
        price = subscription["items"]["data"][0]["price"]
    except (KeyError, IndexError, TypeError):
        return None
    if price.get("currency") != "gbp":
        return None
    return PLAN_BY_PRICE.get(price.get("unit_amount"))


class Package(NamedTuple):
    """What an accountant pays for: room for this many clients, for this many pence a month."""
    clients: int
    pence: int
    link: str


# The accountants' packages, each with its own product and payment link in Stripe. The links are
# public, like the ones on askjack.uk, so they're fine here. If a price changes in Stripe, change it
# here, on askjack.uk/accountants and in firm_terms.html.
FIRM_PACKAGES = (
    Package(5, 1500, "https://buy.stripe.com/5kQfZi3ri9xj9gKg2Q8ww06"),
    Package(10, 2500, "https://buy.stripe.com/bJeeVe2nedNz2SmaIw8ww07"),
    Package(25, 5900, "https://buy.stripe.com/28E7sM0f64cZakO2c08ww08"),
    Package(50, 9900, "https://buy.stripe.com/aFa7sMaTK24R0Ke4k88ww09"),
    Package(100, 16900, "https://buy.stripe.com/28E00kge424RcsW03S8ww0a"),
)
# Stripe's page where accountants change package, change their card or cancel. It's separate from the
# tradespeople's one, so neither is offered the other's prices.
FIRM_PORTAL = "https://billing.stripe.com/p/login/cNi8wQ7HydNz78C6sg8ww01"


def firm_clients_paid_for(subscription):
    """Return how many clients an accountant's subscription covers, or None if it isn't an accountant's."""
    clients_for = {package.pence: package.clients for package in FIRM_PACKAGES}
    count = None
    for item in ((subscription or {}).get("items") or {}).get("data") or []:
        price = item.get("price") or {}
        if price.get("currency") == "gbp" and price.get("unit_amount") in clients_for:
            count = (count or 0) + clients_for[price["unit_amount"]] * (item.get("quantity") or 0)
    return count


def firm_package(firm):
    """Return the package this firm pays for, or None."""
    return next((package for package in FIRM_PACKAGES if package.clients == firm.paid_seats), None)


def firm_pay_link(firm, package):
    """Return where this firm pays for a package. The reference tells the webhook which firm paid."""
    return f"{package.link}?client_reference_id=firm-{firm.id}"


def monthly_amount(subscription):
    """Return what a subscription brings in each month, in pence, after any discount.

    Returns (pence, True if a discount couldn't be read, so the figure may be too high).
    """
    pence = 0
    for item in (subscription.get("items") or {}).get("data") or []:
        price = item.get("price") or {}
        recurring = price.get("recurring") or {}
        amount = (price.get("unit_amount") or 0) * (item.get("quantity") or 1)
        if recurring.get("interval") == "year":
            amount = amount / 12
        pence += amount
    unread = False
    for discount in subscription.get("discounts") or []:
        if not isinstance(discount, dict):
            unread = True
            continue
        # Older Stripe versions put the coupon on the discount, newer ones under "source".
        coupon = discount.get("coupon") or (discount.get("source") or {}).get("coupon")
        if not isinstance(coupon, dict):
            unread = True
        elif coupon.get("amount_off"):
            pence -= coupon["amount_off"]
        elif coupon.get("percent_off"):
            pence -= pence * coupon["percent_off"] / 100
    return max(round(pence), 0), unread


def monthly_income():
    """Add up every subscription in Stripe. Return a dict, or None if Stripe didn't answer.

    "paying" is pence a month from customers past their free month, "trial" the same for
    those still in it, so James can see what's coming once they start paying.
    """
    if not settings.STRIPE_SECRET_KEY:
        return None
    # Asking for the coupons too means discounts like FOUNDER30 are taken off. If the key
    # isn't allowed to read them, ask again without, and say the figure may be too high.
    tries = [{"status": "all", "limit": 100, "expand[]": "data.discounts.source.coupon"},
             {"status": "all", "limit": 100, "expand[]": "data.discounts"}]
    for params in tries:
        try:
            response = requests.get(STRIPE_SUBSCRIPTIONS.rstrip("/"), params=params,
                                    auth=(settings.STRIPE_SECRET_KEY, ""), timeout=10)
        except requests.RequestException:
            return None
        if response.status_code == 200:
            break
    else:
        return None
    income = {"paying": 0, "paying_count": 0, "trial": 0, "trial_count": 0, "discounts_unread": False}
    for subscription in response.json().get("data") or []:
        status = subscription.get("status")
        if status in ("active", "past_due"):
            kind = "paying"
        elif status == "trialing":
            kind = "trial"
        else:
            continue
        pence, unread = monthly_amount(subscription)
        income[kind] += pence
        income[f"{kind}_count"] += 1
        income["discounts_unread"] = income["discounts_unread"] or unread
    return income
