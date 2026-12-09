"""Talking to Stripe about a client's subscription.

Customers pay through a Stripe payment link, which starts a subscription with a free trial
straight away. Setting someone up can take a while (their number has to be registered), so
when James makes them live, their free month starts again from that day: see start_free_month.

Needs a Stripe key allowed to write subscriptions (STRIPE_SECRET_KEY in .env).
"""

import re
from datetime import timedelta

import requests

import settings

STRIPE_SUBSCRIPTIONS = "https://api.stripe.com/v1/subscriptions/"
FREE_DAYS = 30
# Which plan each monthly price in pence is, to follow customers who switch plan in Stripe.
# Change these if the prices in Stripe change. Discount codes don't matter: they're separate.
PLAN_BY_PRICE = {2900: "starter", 4900: "pro", 6900: "plus"}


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
