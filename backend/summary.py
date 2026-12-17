"""The monthly round-up: what Ask Jack did for a client last month.

It goes out at 9am UK time on the 1st, so each client can see what they got for their
money, like "14 missed calls, 11 texted back. 3 quotes accepted (£2,350.00)".
"""

from datetime import datetime, timezone

import settings
from alerts import alert_by_sms
from database import active_clients, month_stats, now_utc, save_pending_alert, whatsapp_alerts_on
from diary import UK, uk_now
from plans import plan_includes
from quotes import money
from sms import send_template


def month_range(year, month):
    """Return the start and end of a UK calendar month, in UTC, so a call at 11:30pm on the 31st counts."""
    start = datetime(year, month, 1, tzinfo=UK)
    end = datetime(year + month // 12, month % 12 + 1, 1, tzinfo=UK)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def last_month(now):
    """Return (year, month) of the month before now, in UK time."""
    today = uk_now(now)
    return (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)


def plural(count, word):
    """Return "1 quote" or "3 quotes"."""
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def summary_line(stats, plan):
    """Return the month on one line, for the WhatsApp template and the text.

    WhatsApp won't allow new lines in a template's gaps, so it's one line.
    Starter clients only get the missed-call part, since that's all their plan does.
    """
    if stats["calls"]:
        parts = [f"{plural(stats['calls'], 'missed call')}, {stats['texted']} texted back"]
    else:
        parts = ["no missed calls"]
    if plan_includes(plan, "pro"):
        if stats["jobs"]:
            parts.append(f"{plural(stats['jobs'], 'job')} logged")
        if stats["quotes_sent"]:
            parts.append(f"{plural(stats['quotes_sent'], 'quote')} sent")
        if stats["accepted"]:
            parts.append(f"{stats['accepted']} accepted ({money(stats['accepted_pence'])})")
        if stats["paid_pence"]:
            parts.append(f"{money(stats['paid_pence'])} paid to you")
    if plan_includes(plan, "plus") and stats.get("receipts"):
        parts.append(f"{plural(stats['receipts'], 'receipt')} saved ({money(stats['spent_pence'])})")
    return ", ".join(parts)


def summary_text(title, stats, plan):
    """Return the month in full, a line each, for the MONTH command."""
    lines = [f"{title} with Ask Jack:",
             f"Missed calls: {stats['calls']}, and {stats['texted']} texted back"]
    if plan_includes(plan, "pro"):
        lines += [
            f"Jobs logged: {stats['jobs']}",
            f"Quotes sent: {stats['quotes_sent']}",
            f"Quotes accepted: {stats['accepted']} ({money(stats['accepted_pence'])})",
            f"Paid to you: {money(stats['paid_pence'])}",
            f"Review requests sent: {stats['reviews']}",
        ]
    if plan_includes(plan, "plus"):
        lines.append(f"Receipts saved: {stats.get('receipts', 0)} ({money(stats.get('spent_pence', 0))})")
    return "\n".join(lines)


def month_reply_text(client, details, now):
    """Return the text for MONTH (this month so far) or MONTH LAST (last month)."""
    if details.strip().upper() == "LAST":
        year, month = last_month(now)
        start, end = month_range(year, month)
        title = f"{start.astimezone(UK):%B}"
    else:
        today = uk_now(now)
        start, _ = month_range(today.year, today.month)
        end = now
        title = f"{today:%B} so far"
    return summary_text(title, month_stats(client.id, start, end), client.plan)


def anything_happened(stats):
    """Return True if there's anything to report: no round-up for an empty month."""
    return any(stats.get(key) for key in ("calls", "jobs", "quotes_sent", "accepted", "paid_pence", "receipts"))


def send_monthly_summaries():
    """Send every active client last month's round-up: on WhatsApp if they get alerts there, else by text."""
    year, month = last_month(now_utc())
    start, end = month_range(year, month)
    name = f"{start.astimezone(UK):%B}"
    for client in active_clients():
        stats = month_stats(client.id, start, end)
        if not anything_happened(stats):
            continue
        line = summary_line(stats, client.plan)
        text = f"Your {name} with Ask Jack: {line}. Send MONTH LAST to Jack for the details."
        if settings.WHATSAPP_NUMBER and settings.WHATSAPP_MONTHLY_TEMPLATE and whatsapp_alerts_on(client.id):
            try:
                message_sid = send_template(
                    client.owner_mobile, settings.WHATSAPP_MONTHLY_TEMPLATE, {"1": name, "2": line}
                )
                # Like the other alerts: if WhatsApp doesn't deliver it, the text goes instead.
                save_pending_alert(message_sid, client.id, text)
                continue
            except Exception as error:
                print(f"Monthly summary failed: {type(error).__name__}", flush=True)
        alert_by_sms(client, text)
