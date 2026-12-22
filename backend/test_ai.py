from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic
import httpx2

import ai
import database
import settings
from ai import (
    BookingDraft,
    JobDraft,
    PricedItem,
    QuoteDraft,
    RouteDraft,
    change_quote,
    prices_in,
    read_booking,
    read_enquiry,
    read_job,
    read_quote,
    uk_mobile,
)
from database import Quote
from test_database import use_temp_database

MESSAGE = "bathroom for mrs jones, rip out old suite, new basin and loo, 1,250 all in"


def use_fake_claude(monkeypatch, draft):
    """Make ask_claude return draft instead of calling the real AI."""
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(ai, "ask_claude", lambda message, system, shape, photo_note=True: draft)


def good_draft(**changes):
    details = {
        "customer_name": "Mrs Jones",
        "title": "Bathroom refit",
        "job_code": "br",
        "price": "1,250",
        "items": [],
        "materials": None,
        "lines": ["Remove old suite", "Fit new basin and toilet", " "],
    }
    return QuoteDraft(**(details | changes))


def test_prices_in():
    assert prices_in("£1,250.50 or 300 for 2 rooms") == {125050, 30000, 200}


def test_read_quote_tidies_claudes_answer(monkeypatch):
    use_fake_claude(monkeypatch, good_draft())

    assert read_quote(MESSAGE) == {
        "customer_name": "Mrs Jones",
        "title": "Bathroom refit",
        "job_code": "BR",
        "total_pence": 125000,
        "lines": ["Remove old suite", "Fit new basin and toilet"],
        # A typed total has no parts to show.
        "breakdown": [],
    }


def test_read_quote_rejects_a_price_that_isnt_in_the_message(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price="1300"))

    assert read_quote(MESSAGE) is None


def test_read_quote_needs_a_customer(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(customer_name=" "))
    assert read_quote(MESSAGE) is None


def test_a_quote_with_no_price_is_a_draft_with_no_price_yet(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price=None))

    quote = read_quote(MESSAGE)

    assert quote["total_pence"] == 0 and quote["breakdown"] == []


def test_read_quote_replaces_a_bad_job_code(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(job_code="B-R"))

    assert read_quote(MESSAGE)["job_code"] == "JOB"


def test_read_quote_when_claude_refuses(monkeypatch):
    use_fake_claude(monkeypatch, None)

    assert read_quote(MESSAGE) is None


def test_read_quote_when_the_ai_is_down(monkeypatch, capsys):
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")

    def broken(message, system, shape, photo_note=True):
        request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        raise anthropic.APIConnectionError(request=request)

    monkeypatch.setattr(ai, "ask_claude", broken)

    assert read_quote(MESSAGE) is None
    # The log names the error but never the customer.
    assert "Jones" not in capsys.readouterr().out


def test_read_quote_without_a_key_never_calls_claude(monkeypatch):
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", None)

    def must_not_run(message, system, shape):
        raise AssertionError("called Claude")

    monkeypatch.setattr(ai, "ask_claude", must_not_run)

    assert read_quote(MESSAGE) is None


def saved_quote():
    return Quote(
        id=1,
        client_id=1,
        customer_name="Mrs Jones",
        title="Bathroom refit",
        job_code="BR",
        total_pence=125000,
    )


def test_change_quote_can_take_a_new_price_from_the_change(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price="1300"))

    changed = change_quote(saved_quote(), ["Remove old suite"], "price is 1,300 now")

    assert changed["total_pence"] == 130000


def test_change_quote_can_keep_the_old_price(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price="1250.00"))

    changed = change_quote(saved_quote(), ["Remove old suite"], "add tiling the floor")

    assert changed["total_pence"] == 125000


def test_change_quote_rejects_an_invented_price(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price="1400"))

    assert change_quote(saved_quote(), ["Remove old suite"], "add tiling the floor") is None


def test_uk_mobile_must_be_in_the_message():
    message = "mrs jones 07700 900123 leaking rad"
    assert uk_mobile("07700 900123", message) == "+447700900123"
    assert uk_mobile("+44 7700 900123", "call +44 7700 900123") == "+447700900123"
    # Made up by the AI, or not a mobile.
    assert uk_mobile("07700 900999", message) is None
    assert uk_mobile("0151 496 0000", "0151 496 0000") is None


def test_read_job_drops_a_made_up_address(monkeypatch):
    draft = JobDraft(
        customer_name="Mrs Jones",
        customer_phone=None,
        address="99 Made Up Street",
        work="Leaking radiator",
    )
    use_fake_claude(monkeypatch, draft)

    job = read_job("mrs jones leaking rad")

    assert job == {
        "customer_name": "Mrs Jones",
        "work": "Leaking radiator",
        "customer_phone": None,
        "address": None,
    }


def test_read_enquiry_keeps_only_what_the_customer_wrote(monkeypatch):
    draft = JobDraft(customer_name="", customer_phone="07700 900999", address="SW1A 1AA", work="")
    use_fake_claude(monkeypatch, draft)

    job = read_enquiry("hi, my tap keeps dripping, I'm at SW1A 1AA")

    # No name is fine (Jack asks), the made-up number goes, and no work becomes "Enquiry".
    assert job == {"customer_name": "", "work": "Enquiry", "customer_phone": None, "address": "SW1A 1AA"}


def test_read_quote_checks_the_price_against_only_what_was_typed(monkeypatch):
    use_fake_claude(monkeypatch, good_draft(price="3"))

    # "3" is in the job's description, but not in what the tradesperson typed.
    assert read_quote("For Mrs Jones: 3 radiators. 1,250 all in", typed="1,250 all in") is None


THURSDAY = datetime(2026, 11, 5, 18, 0, tzinfo=ZoneInfo("Europe/London"))


def test_read_booking(monkeypatch):
    use_fake_claude(monkeypatch, BookingDraft(date="2026-11-09", time="09:00", end_date=None))

    starts_at, ends_on = read_booking("monday 9am", THURSDAY)

    assert starts_at == datetime(2026, 11, 9, 9, 0, tzinfo=ZoneInfo("Europe/London"))
    assert ends_on is None


def test_read_booking_rejects_a_bad_date(monkeypatch):
    use_fake_claude(monkeypatch, BookingDraft(date="2026-11-02", time=None, end_date=None))
    assert read_booking("last monday", THURSDAY) is None

    use_fake_claude(monkeypatch, BookingDraft(date="soon", time=None, end_date=None))
    assert read_booking("soon", THURSDAY) is None


class FakeResponse:
    """Just the parts of Claude's response that record() reads."""

    model = "claude-sonnet-5-5"

    class usage:
        input_tokens = 900
        output_tokens = 120


def test_record_logs_the_cost_against_the_client(monkeypatch, tmp_path):
    use_temp_database(monkeypatch, tmp_path)
    ai.current_client_id.set(1)

    ai.record(ai.JOB_INSTRUCTIONS, JobDraft, FakeResponse(), 1.234)

    [logged] = database.ai_calls_since(database.now_utc().replace(year=2000))
    assert (logged.client_id, logged.purpose, logged.input_tokens, logged.seconds) == (1, "JobDraft", 900, 1.23)


def test_a_logging_failure_doesnt_lose_the_answer(monkeypatch, capsys):
    def broken(*args):
        raise RuntimeError("database is down")

    monkeypatch.setattr(database, "record_ai_call", broken)

    ai.record(ai.INSTRUCTIONS, None, FakeResponse(), 1.0)

    assert "AI log failed: RuntimeError" in capsys.readouterr().out


def test_read_job_without_the_work_still_saves_a_job(monkeypatch):
    draft = JobDraft(customer_name="Mr Jones", customer_phone=None, address=None, work="")
    use_fake_claude(monkeypatch, draft)

    assert read_job("book mr jones friday 3pm")["work"] == "Job"


PRICE_LIST = [("day rate", 25000), ("boiler service", 8500), ("call-out", 6000)]


def priced_draft(items, materials=None):
    return good_draft(price=None, items=[PricedItem(name=n, quantity=q) for n, q in items], materials=materials)


def test_read_quote_adds_up_items_and_materials_with_markup(monkeypatch):
    use_fake_claude(monkeypatch, priced_draft([("Day rate", "3")], materials="650"))

    quote = read_quote("mrs jones bathroom, 3 days, 650 materials", prices=PRICE_LIST, markup_percent=15)

    # 3 days at £250, plus £650 materials with 15% on top: £750 + £747.50.
    assert quote["total_pence"] == 149750


def test_read_quote_with_one_item_and_no_quantity_typed(monkeypatch):
    use_fake_claude(monkeypatch, priced_draft([("boiler service", "1")]))

    assert read_quote("boiler service for dave", prices=PRICE_LIST)["total_pence"] == 8500


def test_read_quote_rejects_an_item_not_on_the_list(monkeypatch):
    use_fake_claude(monkeypatch, priced_draft([("powerflush", "1")]))

    assert read_quote("powerflush for dave", prices=PRICE_LIST) is None


def test_read_quote_rejects_a_quantity_that_wasnt_typed(monkeypatch):
    use_fake_claude(monkeypatch, priced_draft([("day rate", "4")]))

    assert read_quote("bathroom for mrs jones, 3 days", prices=PRICE_LIST) is None


def test_read_quote_rejects_materials_that_werent_typed(monkeypatch):
    use_fake_claude(monkeypatch, priced_draft([("day rate", "1")], materials="900"))

    assert read_quote("mrs jones, 1 day plus materials", prices=PRICE_LIST) is None


def test_a_typed_total_beats_the_price_list(monkeypatch):
    draft = good_draft(price="1,250", items=[PricedItem(name="day rate", quantity="3")])
    use_fake_claude(monkeypatch, draft)

    assert read_quote(MESSAGE, prices=PRICE_LIST)["total_pence"] == 125000


def test_photos_go_before_the_words():
    ai.current_photos.set((("image/png", b"abc"),))

    content = ai.with_photos("QUOTE mrs jones")

    assert content[0]["type"] == "image" and content[0]["source"]["data"] == "YWJj"
    assert content[1] == {"type": "text", "text": "QUOTE mrs jones"}
    ai.current_photos.set(())
    assert ai.with_photos("hi") == "hi"


def test_route_message(monkeypatch):
    use_fake_claude(monkeypatch, RouteDraft(command="paid", details="Mrs Jones"))

    assert ai.route_message("mrs jones paid me today") == ("PAID", "Mrs Jones")


def test_is_answer(monkeypatch):
    use_fake_claude(monkeypatch, ai.AnswerCheck(is_answer=False))
    assert ai.is_answer("What's the job for Mrs Quinn?", "Mr Dunn paid me") is False

    # With no AI, it counts as the answer, the way it always has.
    monkeypatch.setattr(ai, "safely_ask_claude", lambda *args: None)
    assert ai.is_answer("What's the job for Mrs Quinn?", "leaking tap") is True


def test_route_message_refuses_a_made_up_number(monkeypatch):
    use_fake_claude(monkeypatch, RouteDraft(command="QUOTE", details="Mr Smith boiler service 95"))

    assert ai.route_message("quote mr smith a boiler service") is None


def test_route_message_refuses_unknown_commands(monkeypatch):
    for command in ["NONE", "ALERTS", "DELETE"]:
        use_fake_claude(monkeypatch, RouteDraft(command=command, details=""))
        assert ai.route_message("something") is None


def test_prices_read_from_a_photo_go_through_the_same_check_as_typed_ones(monkeypatch):
    found = ai.PriceList(items=[
        ai.PriceListItem(name="Boiler service", price="£85"),
        ai.PriceListItem(name="Copper pipe 15mm", price="4.50"),
        ai.PriceListItem(name="Mystery item", price="ask"),
        ai.PriceListItem(name="Free gift", price="0"),
    ])
    monkeypatch.setattr(ai, "safely_ask_claude", lambda message, system, shape, photo_note: found)

    assert ai.read_price_list() == [("boiler service", 8500), ("copper pipe 15mm", 450)]


def test_reading_a_price_list_turns_off_the_no_prices_from_photos_rule(monkeypatch):
    seen = {}

    def fake(message, system, shape, photo_note):
        seen.update(system=system, photo_note=photo_note)
        return ai.PriceList(items=[])

    monkeypatch.setattr(ai, "safely_ask_claude", fake)
    ai.read_price_list()

    assert seen == {"system": ai.PRICE_LIST_INSTRUCTIONS, "photo_note": False}


def test_a_total_worked_out_from_prices_keeps_its_parts():
    from ai import PricedItem, QuoteDraft, prices_in, tidy
    draft = QuoteDraft(customer_name="Mrs Jones", title="Bathroom", job_code="br", price=None,
                       items=[PricedItem(name="Day rate", quantity="3"), PricedItem(name="radiator valve", quantity="2")],
                       materials="650", lines=["Fit basin"])

    quote = tidy(draft, prices_in("Mrs Jones bathroom, 3 days, 2 valves, 650 materials"),
                 {"day rate": 25000, "radiator valve": 1250}, markup_percent=15)

    assert quote["breakdown"] == [
        {"item": "day rate", "quantity": "3", "unit_pence": 25000, "pence": 75000},
        {"item": "radiator valve", "quantity": "2", "unit_pence": 1250, "pence": 2500},
        # The markup is folded into materials: customers never see it on its own.
        {"item": "materials", "quantity": "", "unit_pence": None, "pence": 74750},
    ]
    # The parts always add up to the total exactly.
    assert quote["total_pence"] == sum(part["pence"] for part in quote["breakdown"]) == 152250


def test_invoice_details_read_from_a_photo_are_tidied(monkeypatch):
    draft = ai.DetailsDraft(legal_name=" Test Person t/a Test Plumbing ", address=["1 Test Street", "", "Liverpool"],
                            bank_details=["Test Bank", "00-00-00", "12345678"], contact=None, payment_days=14,
                            document_number="INV-0243", is_quote=False)
    monkeypatch.setattr(ai, "safely_ask_claude", lambda message, system, shape, photo_note: draft)

    assert ai.read_invoice_details() == {
        "legal_name": "Test Person t/a Test Plumbing", "address": "1 Test Street\nLiverpool",
        "bank_details": "Test Bank\n00-00-00\n12345678", "payment_days": 14, "invoice_number": 243,
    }


def test_a_quote_photo_gives_the_quote_number_and_odd_numbers_are_left_out(monkeypatch):
    draft = ai.DetailsDraft(legal_name="Test", address=[], bank_details=[], contact="07700 900123",
                            payment_days=400, document_number="Q-87", is_quote=True)
    monkeypatch.setattr(ai, "safely_ask_claude", lambda message, system, shape, photo_note: draft)

    assert ai.read_invoice_details() == {"legal_name": "Test", "contact": "07700 900123", "quote_number": 87}


def test_ai_stops_at_the_daily_limit_and_tells_james_once(monkeypatch, tmp_path):
    from test_main import JAMES, use_fakes
    texted = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(ai, "limit_alerts_sent", set())
    calls = []
    monkeypatch.setattr(ai, "ask_claude", lambda message, system, shape, photo_note=True: calls.append(1) or "answer")
    token = ai.current_client_id.set(1)
    try:
        monkeypatch.setattr(database, "count_ai_calls", lambda client_id, since: ai.MAX_AI_CALLS_PER_DAY - 1)
        assert ai.safely_ask_claude("hi") == "answer"

        monkeypatch.setattr(database, "count_ai_calls", lambda client_id, since: ai.MAX_AI_CALLS_PER_DAY)
        assert ai.safely_ask_claude("hi") is None
        assert ai.safely_ask_claude("hi again") is None
    finally:
        # Put it back, so later tests don't run as client 1.
        ai.current_client_id.reset(token)

    assert len(calls) == 1
    assert texted == [JAMES]  # once, not for every blocked message


def test_a_quantity_on_an_invoice_line_gives_the_price_for_one():
    from ai import price_for_one
    assert price_for_one("replace radiator valve x2", 8500) == ("replace radiator valve", 4250)
    assert price_for_one("2 x radiator valve", 8500) == ("radiator valve", 4250)
    assert price_for_one("radiator valve (x3)", 3600) == ("radiator valve", 1200)
    # Left as printed when it doesn't divide to a whole penny, or there's no quantity.
    assert price_for_one("radiator valve x3", 1000) == ("radiator valve x3", 1000)
    assert price_for_one("copper pipe 15mm", 450) == ("copper pipe 15mm", 450)
    assert price_for_one("boiler service x1", 8500) == ("boiler service x1", 8500)


def test_a_name_in_small_letters_gets_capitals():
    assert ai.tidy_name("test person") == "Test Person"
    assert ai.tidy_name(" mrs jones ") == "Mrs Jones"
    assert ai.tidy_name("Dan McDonald") == "Dan McDonald"


def test_why_instructions_list_what_jack_can_do():
    assert "- BOOK: book a job in." in ai.WHY_INSTRUCTIONS and "Rules:" not in ai.WHY_INSTRUCTIONS


def test_route_message_knows_expenses_and_tax(monkeypatch):
    use_fake_claude(monkeypatch, RouteDraft(command="EXPENSE", details="Screwfix 42.50 materials"))
    assert ai.route_message("spent 42.50 at screwfix on materials") == ("EXPENSE", "Screwfix 42.50 materials")
    use_fake_claude(monkeypatch, RouteDraft(command="TAX", details=""))
    assert ai.route_message("hows my tax looking") == ("TAX", "")


def test_read_booking_with_more_visits(monkeypatch):
    now = datetime(2026, 11, 6, 10, 0, tzinfo=ZoneInfo("Europe/London"))
    use_fake_claude(monkeypatch, BookingDraft(
        date="2026-11-07", time="10:00", end_date=None,
        more_visits=[ai.VisitDraft(date="2026-11-21", time=None), ai.VisitDraft(date="2026-12-05", time="14:00")]))

    first, ends_on, second, third = ai.read_booking("tomorrow 10am, again in 2 weeks, then 5 dec 2pm", now)

    assert (first.day, first.hour, ends_on) == (7, 10, None)
    # The same time as the first visit, unless they gave it its own.
    assert (second[0].day, second[0].hour) == (21, 10)
    assert (third[0].day, third[0].hour) == (5, 14)


def test_read_booking_asks_again_if_a_visit_makes_no_sense(monkeypatch):
    now = datetime(2026, 11, 6, 10, 0, tzinfo=ZoneInfo("Europe/London"))
    for bad in ("2026-11-07", "2026-11-01", "soon"):
        use_fake_claude(monkeypatch, BookingDraft(
            date="2026-11-07", time="10:00", end_date=None, more_visits=[ai.VisitDraft(date=bad, time=None)]))
        assert ai.read_booking("tomorrow 10am and again", now) is None
