from datetime import datetime, timedelta, timezone

import billing
import database
from test_admin import admin_cookie
from test_main import client, use_fakes
from test_setup_form import ANSWERS, PAID, FakeStripe, use_stripe

# Made up, in Stripe's format.
SUBSCRIPTION = "sub_1TestAbCdEfGh123"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


class FakeStripePost:
    """Stands in for requests.post to Stripe, remembering what was sent."""

    def __init__(self, code=200, answer=None):
        self.code = code
        self.answer = answer or {"id": SUBSCRIPTION, "status": "trialing"}
        self.sent = []

    def post(self, url, data, auth, timeout):
        self.sent.append((url, data, auth))
        response = type("Response", (), {})()
        response.status_code = self.code
        response.json = lambda: self.answer
        return response


def use_stripe_post(monkeypatch, fake):
    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "rk_test_fake")
    monkeypatch.setattr(billing.requests, "post", fake.post)


def test_the_free_month_starts_from_now(monkeypatch):
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)

    assert billing.start_free_month(SUBSCRIPTION, NOW) is None

    in_30_days = int((NOW + timedelta(days=30)).timestamp())
    assert stripe.sent == [(
        f"https://api.stripe.com/v1/subscriptions/{SUBSCRIPTION}",
        {"trial_end": in_30_days, "proration_behavior": "none"},
        ("rk_test_fake", ""),
    )]


def test_a_bad_subscription_id_isnt_sent(monkeypatch):
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)

    for bad in ["", "cus_123456789", "sub_../../v1/customers", "sub_1Test?expand=x"]:
        assert "isn't a Stripe subscription ID" in billing.start_free_month(bad, NOW)

    assert stripe.sent == []


def test_stripe_saying_no_is_passed_on(monkeypatch):
    answer = {"error": {"message": "No such subscription: 'sub_1TestAbCdEfGh123'"}}
    use_stripe_post(monkeypatch, FakeStripePost(code=404, answer=answer))

    assert billing.start_free_month(SUBSCRIPTION, NOW) == f"Stripe said no: No such subscription: '{SUBSCRIPTION}'"


def test_stripe_being_down_or_no_key(monkeypatch):
    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", None)
    assert billing.start_free_month(SUBSCRIPTION, NOW) == "There's no Stripe key on the server."

    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "rk_test_fake")

    def down(*args, **kwargs):
        raise billing.requests.ConnectionError()

    monkeypatch.setattr(billing.requests, "post", down)
    assert billing.start_free_month(SUBSCRIPTION, NOW) == "Stripe didn't answer. Please try again."


def test_paying_online_passes_the_subscription_to_the_client(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripe()
    stripe.answer["subscription"] = SUBSCRIPTION
    use_stripe(monkeypatch, stripe)
    start = client.get(f"/setup-form/start?plan=pro&session_id={PAID}", follow_redirects=False)
    code = start.headers["location"].split("code=")[1]
    client.post(f"/setup-form/{code}", json=ANSWERS)
    form_id = database.get_setup_form(code).id

    client.post(f"/admin/setup-forms/{form_id}/client", data={"twilio_number": "+447700900999"}, headers=admin_cookie())

    new = database.get_client_by_number("+447700900999")
    assert new.stripe_subscription == SUBSCRIPTION
    assert new.live_since is None


def test_going_live_starts_the_free_month(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)
    cookie = admin_cookie()
    assert "Not live yet" in client.get("/admin/clients/1", headers=cookie).text

    response = client.post("/admin/clients/1/go-live", data={"subscription": f" {SUBSCRIPTION} "},
                           headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/admin/clients/1?saved=live"
    test_client = database.get_client(1)
    assert test_client.stripe_subscription == SUBSCRIPTION
    assert test_client.live_since is not None
    assert len(stripe.sent) == 1
    page = client.get("/admin/clients/1", headers=cookie).text
    assert "Live since" in page and "first payment is due" in page


def test_going_live_twice_does_nothing_more(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)
    cookie = admin_cookie()
    client.post("/admin/clients/1/go-live", data={"subscription": SUBSCRIPTION}, headers=cookie)

    response = client.post("/admin/clients/1/go-live", data={"subscription": SUBSCRIPTION}, headers=cookie)

    assert "already live" in response.text
    assert len(stripe.sent) == 1


def test_a_stripe_problem_leaves_them_not_live(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    use_stripe_post(monkeypatch, FakeStripePost(code=400, answer={"error": {"message": "This subscription is canceled."}}))

    response = client.post("/admin/clients/1/go-live", data={"subscription": SUBSCRIPTION}, headers=admin_cookie())

    assert "Stripe said no: This subscription is canceled." in response.text
    assert database.get_client(1).live_since is None


def test_going_live_needs_an_admin_login(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)

    assert client.post("/admin/clients/1/go-live", data={"subscription": SUBSCRIPTION}).status_code == 401
    assert stripe.sent == []


# A customer who cancelled, then signed up again.

NEW_SUBSCRIPTION = "sub_1TestNewOne456789"


def gone_and_back(monkeypatch, tmp_path):
    """The test client went live, then their subscription ended and they were paused."""
    use_fakes(monkeypatch, tmp_path)
    stripe = FakeStripePost()
    use_stripe_post(monkeypatch, stripe)
    database.set_live(1, SUBSCRIPTION, NOW)
    database.set_active(1, False)
    return stripe


def test_a_returning_customer_is_turned_back_on_and_pays_now(monkeypatch, tmp_path):
    stripe = gone_and_back(monkeypatch, tmp_path)
    cookie = admin_cookie()
    assert "Coming back?" in client.get("/admin/clients/1", headers=cookie).text

    response = client.post("/admin/clients/1/subscription", data={"subscription": f" {NEW_SUBSCRIPTION} "},
                           headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/admin/clients/1?saved=returned"
    returned = database.get_client(1)
    assert returned.stripe_subscription == NEW_SUBSCRIPTION and returned.active
    # No second free month: the trial ends now, so Stripe charges straight away.
    assert stripe.sent == [(
        f"https://api.stripe.com/v1/subscriptions/{NEW_SUBSCRIPTION}",
        {"trial_end": "now", "proration_behavior": "none"},
        ("rk_test_fake", ""),
    )]


def test_a_stripe_problem_leaves_a_returning_customer_paused(monkeypatch, tmp_path):
    gone_and_back(monkeypatch, tmp_path)
    use_stripe_post(monkeypatch, FakeStripePost(code=400, answer={"error": {"message": "No such subscription."}}))

    response = client.post("/admin/clients/1/subscription", data={"subscription": NEW_SUBSCRIPTION},
                           headers=admin_cookie())

    assert "Stripe said no: No such subscription." in response.text
    assert database.get_client(1).stripe_subscription == SUBSCRIPTION
    assert not database.get_client(1).active


def test_the_same_subscription_or_not_live_yet_is_refused(monkeypatch, tmp_path):
    stripe = gone_and_back(monkeypatch, tmp_path)
    cookie = admin_cookie()

    same = client.post("/admin/clients/1/subscription", data={"subscription": SUBSCRIPTION}, headers=cookie)
    database.add_client("Other Test Ltd", "+447700900111", "+447700900999", "Sorry we missed you")
    other = database.get_client_by_number("+447700900999")
    not_live = client.post(f"/admin/clients/{other.id}/subscription", data={"subscription": NEW_SUBSCRIPTION},
                           headers=cookie)

    assert "already their subscription" in same.text
    assert "use Go live instead" in not_live.text
    assert stripe.sent == []


def test_turning_back_on_needs_an_admin_login(monkeypatch, tmp_path):
    stripe = gone_and_back(monkeypatch, tmp_path)

    response = client.post("/admin/clients/1/subscription", data={"subscription": NEW_SUBSCRIPTION})

    assert response.status_code == 401
    assert stripe.sent == []


# How much comes in each month.

def plan_subscription(pence, status="active", discounts=()):
    return {"status": status, "discounts": list(discounts),
            "items": {"data": [{"quantity": 1, "price": {"unit_amount": pence, "recurring": {"interval": "month"}}}]}}


class FakeStripeList:
    """Stands in for requests.get listing subscriptions. A code per try, so the first can fail."""

    def __init__(self, subscriptions, codes=(200,)):
        self.subscriptions = subscriptions
        self.codes = list(codes)
        self.asked = []

    def get(self, url, params, auth, timeout):
        self.asked.append(params["expand[]"])
        response = type("Response", (), {})()
        response.status_code = self.codes.pop(0)
        response.json = lambda: {"data": self.subscriptions}
        return response


def test_discounts_come_off_the_monthly_amount():
    founder = {"source": {"coupon": {"amount_off": 3900}}}
    half = {"coupon": {"percent_off": 50}}

    assert billing.monthly_amount(plan_subscription(6900, discounts=[founder])) == (3000, False)
    assert billing.monthly_amount(plan_subscription(4900, discounts=[half])) == (2450, False)
    # A discount we can't read is left on, and said so.
    assert billing.monthly_amount(plan_subscription(4900, discounts=["di_test_1"])) == (4900, True)


def test_income_adds_up_paying_and_free_month_customers(monkeypatch):
    stripe = FakeStripeList([
        plan_subscription(2900),
        plan_subscription(6900, discounts=[{"source": {"coupon": {"amount_off": 3900}}}]),
        plan_subscription(4900, status="trialing"),
        plan_subscription(4900, status="canceled"),
    ])
    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "rk_test_fake")
    monkeypatch.setattr(billing.requests, "get", stripe.get)

    income = billing.monthly_income()

    assert income == {"paying": 5900, "paying_count": 2, "trial": 4900, "trial_count": 1, "discounts_unread": False}


def test_income_still_adds_up_if_coupons_cant_be_read(monkeypatch):
    stripe = FakeStripeList([plan_subscription(2900)], codes=(403, 200))
    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "rk_test_fake")
    monkeypatch.setattr(billing.requests, "get", stripe.get)

    assert billing.monthly_income()["paying"] == 2900
    assert stripe.asked == ["data.discounts.source.coupon", "data.discounts"]


def test_the_stats_page_shows_the_monthly_income(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = admin_cookie()
    assert "Couldn't check Stripe" in client.get("/admin/stats", headers=cookie).text
    income = {"paying": 5900, "paying_count": 2, "trial": 4900, "trial_count": 1, "discounts_unread": False}
    monkeypatch.setattr(billing, "monthly_income", lambda: income)

    page = client.get("/admin/stats", headers=cookie).text

    assert "£59.00 a month" in page and "2 paying, 1 in their free month (+£49.00 once they pay)" in page
