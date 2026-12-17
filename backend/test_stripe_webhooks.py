import hashlib
import hmac
import json
import time

import billing
import database
import stripe_webhooks
from stripe_webhooks import signature_ok
from test_admin import admin_cookie
from test_main import JAMES, OUR_NUMBER, client, use_fakes
from test_setup_form import FakeStripe, use_stripe

# Made up, in Stripe's formats.
SECRET = "whsec_test_madeup123"
SUBSCRIPTION = "sub_1TestAbCdEfGh123"
CHECKOUT = "cs_test_a1B2c3D4e5F6g7H8"


def signed(payload, secret=SECRET, at=None):
    """The Stripe-Signature header Stripe would send with this payload."""
    at = int(time.time()) if at is None else at
    signature = hmac.new(secret.encode(), f"{at}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={at},v1={signature}"


def send(event, secret=SECRET, at=None):
    """Post an event to the webhook the way Stripe does, and return the response."""
    payload = json.dumps(event).encode()
    return client.post("/stripe/webhook", content=payload, headers={"Stripe-Signature": signed(payload, secret, at)})


def event(kind, thing, before=None):
    data = {"object": thing}
    if before is not None:
        data["previous_attributes"] = before
    return {"id": "evt_test_1", "type": kind, "data": data}


def priced(pence):
    """A subscription on a plan at this monthly price."""
    return {"id": SUBSCRIPTION, "items": {"data": [{"price": {"currency": "gbp", "unit_amount": pence}}]}}


def setup(monkeypatch, tmp_path):
    """The usual fakes, a webhook secret, and the test client paying through SUBSCRIPTION."""
    texted = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(stripe_webhooks.settings, "STRIPE_WEBHOOK_SECRET", SECRET)
    the_client = database.get_client_by_number(OUR_NUMBER)
    database.set_subscription(the_client.id, SUBSCRIPTION)
    return texted, the_client.id


# The signature check.

def test_a_real_signature_passes():
    payload = b'{"type": "test"}'
    assert signature_ok(payload, signed(payload, at=1000), SECRET, now=1000)


def test_a_wrong_secret_or_changed_payload_fails():
    payload = b'{"type": "test"}'
    assert not signature_ok(payload, signed(payload, "whsec_someone_else", at=1000), SECRET, now=1000)
    assert not signature_ok(b'{"type": "changed"}', signed(payload, at=1000), SECRET, now=1000)


def test_an_old_signature_fails_so_it_cant_be_replayed():
    payload = b'{"type": "test"}'
    assert signature_ok(payload, signed(payload, at=1000), SECRET, now=1000 + 299)
    assert not signature_ok(payload, signed(payload, at=1000), SECRET, now=1000 + 301)


def test_a_missing_or_garbled_header_fails():
    for header in ["", "nonsense", "t=1000", "v1=abc", "t=soon,v1=abc"]:
        assert not signature_ok(b"{}", header, SECRET, now=1000)


def test_the_webhook_turns_away_unsigned_calls(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)

    response = send(event("customer.subscription.deleted", {"id": SUBSCRIPTION}), secret="whsec_wrong")

    assert response.status_code == 400
    assert database.get_client(client_id).active
    assert texted == []


def test_without_a_secret_the_webhook_is_off(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    monkeypatch.setattr(stripe_webhooks.settings, "STRIPE_WEBHOOK_SECRET", None)

    assert send(event("customer.subscription.deleted", {"id": SUBSCRIPTION})).status_code == 503


def test_events_we_dont_use_are_just_thanked(monkeypatch, tmp_path):
    texted, _ = setup(monkeypatch, tmp_path)

    assert send(event("customer.created", {"id": "cus_test_1"})).status_code == 200
    assert texted == []


# What each event does.

def test_an_ended_subscription_pauses_the_client_once(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)

    assert send(event("customer.subscription.deleted", {"id": SUBSCRIPTION})).status_code == 200
    # Stripe can send the same event twice.
    send(event("customer.subscription.deleted", {"id": SUBSCRIPTION}))

    assert not database.get_client(client_id).active
    assert texted == [JAMES]


def test_switching_plan_in_stripe_changes_it_in_admin(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)
    database.set_plan(client_id, "pro")

    send(event("customer.subscription.updated", priced(6900), before={"items": {}}))

    assert database.get_client(client_id).plan == "plus"
    assert texted == [JAMES]


def test_the_new_and_old_pro_plus_prices_are_both_pro_plus(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)

    for pence in (6500, 6900):
        database.set_plan(client_id, "pro")
        send(event("customer.subscription.updated", priced(pence), before={"items": {}}))
        assert database.get_client(client_id).plan == "plus"


def test_a_price_we_dont_know_leaves_the_plan_and_tells_james(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)
    database.set_plan(client_id, "pro")

    send(event("customer.subscription.updated", priced(9900), before={"items": {}}))

    assert database.get_client(client_id).plan == "pro"
    assert texted == [JAMES]


def test_cancelling_tells_james_but_jack_keeps_working_till_the_month_ends(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)
    sent = []
    monkeypatch.setattr(stripe_webhooks, "try_send", lambda to, body, sender: sent.append(body))
    cancelling = {**priced(4900), "cancel_at_period_end": True, "cancel_at": 1799539200}

    send(event("customer.subscription.updated", cancelling, before={"cancel_at_period_end": False}))

    assert database.get_client(client_id).active
    assert "until 10 Jan 2027" in sent[0]


def test_a_failed_payment_tells_james_and_leaves_the_service_on(monkeypatch, tmp_path):
    texted, client_id = setup(monkeypatch, tmp_path)
    sent = []
    monkeypatch.setattr(stripe_webhooks, "try_send", lambda to, body, sender: sent.append(body))
    # Newer Stripe versions put the subscription under "parent".
    invoice = {"amount_due": 6900, "parent": {"subscription_details": {"subscription": SUBSCRIPTION}}}

    send(event("invoice.payment_failed", invoice))

    assert database.get_client(client_id).active
    assert "£69.00 failed" in sent[0]


def test_a_payment_without_reaching_the_form_still_makes_one(monkeypatch, tmp_path):
    texted, _ = setup(monkeypatch, tmp_path)
    monkeypatch.setattr(billing, "get_subscription", lambda subscription: priced(4900))
    checkout = {"id": CHECKOUT, "mode": "subscription", "subscription": SUBSCRIPTION,
                "customer_details": {"name": "Sam Test"}}

    send(event("checkout.session.completed", checkout))
    send(event("checkout.session.completed", checkout))

    forms = database.all_setup_forms()
    assert [(form.label, form.stripe_subscription) for form in forms] == [("Sam Test, Pro, paid online", SUBSCRIPTION)]
    assert texted == [JAMES]


def test_reaching_the_form_first_means_no_second_form_or_text(monkeypatch, tmp_path):
    texted, _ = setup(monkeypatch, tmp_path)
    use_stripe(monkeypatch, FakeStripe())
    client.get(f"/setup-form/start?plan=pro&session_id={CHECKOUT}", follow_redirects=False)

    send(event("checkout.session.completed", {"id": CHECKOUT, "mode": "subscription", "subscription": SUBSCRIPTION}))

    assert len(database.all_setup_forms()) == 1
    assert texted == [JAMES]


# Making a new link in admin, for someone who never reached their form.

def test_james_makes_a_new_link_and_the_old_one_stops(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    old = database.create_setup_form("Sam, electrician")
    form_id = database.all_setup_forms()[0].id

    text = client.post(f"/admin/setup-forms/{form_id}/link", headers=cookie).text

    new = text.split("askjack.uk/setup?code=")[1].split('"')[0]
    assert client.get(f"/setup-form/{new}").json() == {"sent": False}
    assert client.get(f"/setup-form/{old}").status_code == 404


def test_new_links_need_an_admin_login(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.create_setup_form("Sam, electrician")
    form_id = database.all_setup_forms()[0].id

    response = client.post(f"/admin/setup-forms/{form_id}/link", follow_redirects=False)

    assert response.status_code in (303, 401, 403)
    assert "setup?code=" not in response.text
