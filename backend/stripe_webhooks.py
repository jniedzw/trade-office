"""Stripe telling the app when something changes with a customer's subscription.

A webhook is Stripe calling one of our addresses, POST /stripe/webhook, whenever something
happens, the way Twilio calls /voice for a call. Each call is signed with a secret only
Stripe and the app know (STRIPE_WEBHOOK_SECRET), so anyone else posting here is turned away.

What happens for each kind of event:
- checkout.session.completed: someone paid. Make sure their setup form exists, even if
  they closed the page before Stripe sent them to it.
- customer.subscription.updated: follow a plan switch, and tell James about a cancellation.
  Cancelling takes effect at the end of the month they've paid for (set in Stripe's portal).
- customer.subscription.deleted: the subscription has ended, so pause their service.
- invoice.payment_failed: tell James. Stripe tries again by itself, so the service stays on.

Stripe can send the same event twice, so each step must be safe to repeat.
"""

import hashlib
import hmac
import json
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Request, Response
from starlette.concurrency import run_in_threadpool

import billing
import settings
from alerts import note_problem, try_send
from database import client_by_subscription, set_active, set_plan, setup_form_exists, setup_form_for_payment
from plans import PLANS

router = APIRouter()

# Stripe's advice: turn away signatures more than 5 minutes old, so an old call can't be replayed.
TOLERANCE_SECONDS = 5 * 60


def signature_ok(payload, header, secret, now):
    """Return True if Stripe really sent this payload (bytes). header is the Stripe-Signature header.

    The header looks like "t=1765000000,v1=5257a8...". Stripe makes v1 by signing
    "<t>.<payload>" with the secret using HMAC-SHA256, so we do the same and compare.
    """
    timestamp = ""
    signatures = []
    for part in header.split(","):
        key, _, value = part.strip().partition("=")
        if key == "t":
            timestamp = value
        elif key == "v1":
            signatures.append(value)
    if not timestamp.isdigit() or not signatures:
        return False
    if abs(now - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
    # compare_digest takes the same time however much matches, so the answer can't be guessed bit by bit.
    return any(hmac.compare_digest(expected, signature) for signature in signatures)


def tell_james(text, client_id=None, problem=False):
    """Text James. A problem is also kept for the admin page."""
    if problem:
        note_problem(client_id, text)
    if settings.ALERT_MOBILE and settings.WHATSAPP_NUMBER:
        try_send(settings.ALERT_MOBILE, f"Ask Jack: {text}", settings.WHATSAPP_NUMBER)


def uk_date(timestamp):
    """Turn a Stripe time (seconds since 1970) into a date like "9 Jan 2027"."""
    day = datetime.fromtimestamp(timestamp, timezone.utc)
    return f"{day.day} {day:%b %Y}"


def checkout_completed(checkout, before):
    """Someone paid. If they never reached their setup form, make it, so James can send them a link."""
    session_id = checkout.get("id") or ""
    if checkout.get("mode") != "subscription" or not session_id or setup_form_exists(session_id):
        return
    subscription = checkout.get("subscription") or ""
    if not isinstance(subscription, str):
        subscription = ""
    name = ((checkout.get("customer_details") or {}).get("name") or "").strip()[:60] or "New customer"
    plan_name = PLANS.get(billing.plan_of(billing.get_subscription(subscription)), "plan not known")
    # The code is thrown away: James makes them a fresh link in admin if they need one.
    setup_form_for_payment(session_id, f"{name}, {plan_name}, paid online", subscription)
    tell_james(f"{name} signed up to {plan_name} online. If they don't send their setup form, "
               "make them a new link on the setup forms page.")


def subscription_updated(subscription, before):
    """A plan switch or a cancellation in Stripe's customer portal."""
    client = client_by_subscription(subscription.get("id"))
    cancel_changed = "cancel_at_period_end" in before or "cancel_at" in before
    if client is None:
        if cancel_changed and subscription.get("cancel_at"):
            tell_james(f"a customer who isn't set up yet cancelled ({subscription.get('id')}). Check Stripe.", problem=True)
        return
    if "items" in before:
        plan = billing.plan_of(subscription)
        if plan is None:
            tell_james(f"{client.business_name} switched to a price the app doesn't know. "
                       "Check their plan in admin.", client.id, problem=True)
        elif plan != client.plan:
            set_plan(client.id, plan)
            tell_james(f"{client.business_name} switched to {PLANS[plan]}. Their plan in admin is updated.")
    if cancel_changed:
        if subscription.get("cancel_at"):
            tell_james(f"{client.business_name} cancelled. Jack keeps working for them until "
                       f"{uk_date(subscription['cancel_at'])}, then their service pauses.", client.id, problem=True)
        else:
            tell_james(f"{client.business_name} changed their mind and isn't cancelling any more.")


def subscription_deleted(subscription, before):
    """The subscription has ended, so pause their service."""
    client = client_by_subscription(subscription.get("id"))
    if client is None:
        tell_james(f"a subscription ended for a customer who isn't set up yet ({subscription.get('id')}).",
                   problem=True)
        return
    if client.active:
        set_active(client.id, False)
        tell_james(f"{client.business_name}'s subscription has ended, so their service is paused. "
                   "Tick Active on their page in admin to turn it back on.", client.id, problem=True)


def invoice_subscription(invoice):
    """Return the subscription an invoice is for. Newer Stripe versions keep it under "parent"."""
    subscription = invoice.get("subscription")
    if isinstance(subscription, str):
        return subscription
    details = (invoice.get("parent") or {}).get("subscription_details") or {}
    subscription = details.get("subscription")
    return subscription if isinstance(subscription, str) else ""


def payment_failed(invoice, before):
    """A payment didn't go through. Stripe tries again by itself, and ends the subscription if it never works."""
    client = client_by_subscription(invoice_subscription(invoice))
    who = client.business_name if client else "A customer who isn't set up yet"
    amount = f"£{invoice.get('amount_due', 0) / 100:.2f}"
    tell_james(f"{who}'s payment of {amount} failed. Stripe will try again, "
               "and their service stays on for now.", client.id if client else None, problem=True)


HANDLERS = {
    "checkout.session.completed": checkout_completed,
    "customer.subscription.updated": subscription_updated,
    "customer.subscription.deleted": subscription_deleted,
    "invoice.payment_failed": payment_failed,
}


@router.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    """Check Stripe sent this, then deal with it. Any other answer than 200 makes Stripe try again later."""
    if not settings.STRIPE_WEBHOOK_SECRET:
        return Response(status_code=503)
    # The raw bytes, exactly as sent: the signature is over these, not over the parsed JSON.
    payload = await request.body()
    header = request.headers.get("stripe-signature", "")
    if not signature_ok(payload, header, settings.STRIPE_WEBHOOK_SECRET, int(time.time())):
        return Response(status_code=400)
    event = json.loads(payload)
    print(f"Stripe event: {event.get('type')}", flush=True)
    handler = HANDLERS.get(event.get("type"))
    if handler is not None:
        data = event.get("data") or {}
        # The database and Stripe calls wait on the network, so they run off the main loop.
        await run_in_threadpool(handler, data.get("object") or {}, data.get("previous_attributes") or {})
    return {"received": True}
