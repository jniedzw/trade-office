from datetime import datetime, timezone

from sqlmodel import Session

import alerts
import database
import settings
import summary
import whatsapp
from database import Call
from test_main import OWNER, use_fakes

# The 1st of December 2026, 9am UK time (GMT, so 9am UTC): November's round-up goes out.
DECEMBER_1ST = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
IN_NOVEMBER = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
IN_OCTOBER = datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)


def add_call(when, texted=True):
    """Save a missed call for client 1 at a given time."""
    with Session(database.engine) as session:
        session.add(Call(client_id=1, caller="+447700900123", texted=texted, time=when))
        session.commit()


def test_month_range_is_in_uk_time():
    # November is GMT, so midnight UK is midnight UTC.
    assert summary.month_range(2026, 11) == (
        datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 1, tzinfo=timezone.utc))
    # July is BST, so midnight UK on the 1st is 11pm UTC the night before.
    start, end = summary.month_range(2026, 7)
    assert start == datetime(2026, 6, 30, 23, tzinfo=timezone.utc)
    # December runs into the next year.
    assert summary.month_range(2026, 12)[1] == datetime(2027, 1, 1, tzinfo=timezone.utc)


def test_last_month_wraps_round_the_year():
    assert summary.last_month(DECEMBER_1ST) == (2026, 11)
    assert summary.last_month(datetime(2027, 1, 1, 9, tzinfo=timezone.utc)) == (2026, 12)


def test_month_stats_only_counts_that_month(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_call(IN_NOVEMBER)
    add_call(IN_NOVEMBER, texted=False)
    add_call(IN_OCTOBER)

    stats = database.month_stats(1, *summary.month_range(2026, 11))

    assert (stats["calls"], stats["texted"]) == (2, 1)


def test_summary_line_for_pro_and_starter():
    stats = {"calls": 14, "texted": 11, "jobs": 6, "quotes_sent": 4, "accepted": 3,
             "accepted_pence": 235000, "paid_pence": 184000, "reviews": 2}

    assert summary.summary_line(stats, "pro") == (
        "14 missed calls, 11 texted back, 6 jobs logged, 4 quotes sent, "
        "3 accepted (£2,350.00), £1,840.00 paid to you")
    assert summary.summary_line(stats, "starter") == "14 missed calls, 11 texted back"
    assert summary.summary_line(stats | {"calls": 0, "texted": 0}, "starter") == "no missed calls"


def use_monthly(monkeypatch, failing=False):
    """Turn the monthly template on, and return a list of round-ups "sent" on WhatsApp."""
    sent = []
    monkeypatch.setattr(settings, "WHATSAPP_MONTHLY_TEMPLATE", "HX_MONTHLY")
    monkeypatch.setattr(summary, "now_utc", lambda: DECEMBER_1ST)

    def fake_send_template(to, template, variables):
        if failing:
            raise RuntimeError("Twilio is unhappy")
        sent.append((to, template, variables))
        return "SM_MONTHLY"

    monkeypatch.setattr(summary, "send_template", fake_send_template)
    return sent


def test_round_up_goes_on_whatsapp_with_a_text_as_backup(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    sent = use_monthly(monkeypatch)
    database.set_whatsapp_alerts(1, True)
    add_call(IN_NOVEMBER)

    summary.send_monthly_summaries()

    assert sent == [(OWNER, "HX_MONTHLY", {"1": "November", "2": "1 missed call, 1 texted back"})]
    client_id, backup = database.pop_pending_alert("SM_MONTHLY")
    assert backup.startswith("Your November with Ask Jack: 1 missed call")


def test_round_up_goes_by_text_without_whatsapp_alerts(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    sent = use_monthly(monkeypatch)
    add_call(IN_NOVEMBER)

    summary.send_monthly_summaries()

    assert sent == [] and texted == [OWNER]


def test_no_round_up_for_an_empty_month(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    sent = use_monthly(monkeypatch)
    database.set_whatsapp_alerts(1, True)
    add_call(IN_OCTOBER)

    summary.send_monthly_summaries()

    assert sent == [] and texted == []


def test_a_failed_whatsapp_round_up_goes_by_text(monkeypatch, tmp_path):
    texts = []
    use_fakes(monkeypatch, tmp_path)
    use_monthly(monkeypatch, failing=True)
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append(body))
    database.set_whatsapp_alerts(1, True)
    add_call(IN_NOVEMBER)

    summary.send_monthly_summaries()

    assert len(texts) == 1 and texts[0].startswith("Your November with Ask Jack")


def test_month_command_shows_the_month(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_call(database.now_utc())

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "MONTH")

    assert "so far with Ask Jack:" in text and "Missed calls: 1, and 1 texted back" in text
    assert "Quotes sent: 0" in text


def test_starter_clients_can_see_their_month_but_only_calls(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "starter")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "month last")

    assert "with Ask Jack:" in text and "Missed calls" in text
    assert "Quotes" not in text


def test_pro_plus_round_up_counts_receipts_saved():
    stats = {"calls": 0, "texted": 0, "jobs": 0, "quotes_sent": 0, "accepted": 0,
             "accepted_pence": 0, "paid_pence": 0, "reviews": 0, "receipts": 3, "spent_pence": 10250}

    assert summary.summary_line(stats, "plus") == "no missed calls, 3 receipts saved (£102.50)"
    # Receipts are Pro Plus, so Pro never hears about them.
    assert summary.summary_line(stats, "pro") == "no missed calls"
    assert summary.anything_happened(stats)


def test_month_counts_this_clients_receipts_only(monkeypatch, tmp_path):
    from datetime import date

    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    database.save_expense(1, date(2026, 12, 1), "Screwfix", 4250, "materials")
    other = database.add_client("Other Electrics", "+447700900222", "+447700900333", "Sorry we missed you.", plan="plus")
    database.save_expense(other, date(2026, 12, 1), "CEF", 9900, "materials")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "MONTH")

    assert "Receipts saved: 1 (£42.50)" in text
