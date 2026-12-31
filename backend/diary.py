"""Booked jobs in UK time: reading dates, and laying out the week ahead."""

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
# A booking at exactly midnight means "that day, no time set".
NO_TIME = time(0, 0)


def to_uk(moment):
    """Return a UTC time from the database in UK time (GMT or BST)."""
    # SQLite gives times back without a timezone; they were saved as UTC.
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(UK)


def uk_now(now_utc):
    """Return the time now in the UK."""
    return now_utc.astimezone(UK)


def due_day(invoiced_at, days_to_pay):
    """Return the UK date an invoice has to be paid by: the day it was made plus the days to pay."""
    return to_uk(invoiced_at).date() + timedelta(days=days_to_pay)


def days_late(invoiced_at, days_to_pay, now):
    """Return how many days past its due date an invoice is: 1 the day after, 0 or less before then.

    Whole days on the calendar, not 24-hour stretches. An invoice due on 22 Nov is a day late all
    through 23 Nov, whatever time of day it was made.
    """
    return (uk_now(now).date() - due_day(invoiced_at, days_to_pay)).days


def start_time(day, at):
    """Return the UK day and time as one time-zone-aware moment, or midnight for no time."""
    return datetime.combine(day, at or NO_TIME, tzinfo=UK)


def clock(moment):
    """Return a time like "9am" or "2:30pm"."""
    minutes = f":{moment:%M}" if moment.minute else ""
    return f"{moment.hour % 12 or 12}{minutes}{'am' if moment.hour < 12 else 'pm'}"


def open_job_groups(jobs, today):
    """Split open jobs into (needs finishing, coming up, not booked yet), each in the order to deal with them.

    A job needs finishing once the last day it was booked for has gone. Jobs with a date go
    soonest first, and jobs without one go oldest first, as they've waited longest.
    """
    booked = sorted((job for job in jobs if job.starts_at), key=lambda job: to_uk(job.starts_at))
    needs_finishing = [job for job in booked if days_of(job)[-1] < today]
    coming_up = [job for job in booked if days_of(job)[-1] >= today]
    not_booked = sorted((job for job in jobs if not job.starts_at), key=lambda job: job.id)
    return needs_finishing, coming_up, not_booked


def when(starts_at, ends_on=None):
    """Return a booking for people to read, like "Mon 9 Nov, 9am" or "Mon 9 Nov to Fri 13 Nov"."""
    start = to_uk(starts_at)
    text = f"{start:%a} {start.day} {start:%b}"
    if ends_on and ends_on != start.date():
        text += f" to {ends_on:%a} {ends_on.day} {ends_on:%b}"
    if start.time() != NO_TIME:
        text += f", {clock(start)}"
    return text


def days_of(job):
    """Return every UK date a booked job covers, from its start to its end."""
    first = to_uk(job.starts_at).date()
    last = job.ends_on or first
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def week_days(jobs, today):
    """Return the next 7 days that have jobs, as (day, [(start time or "", job), ...]).

    Shared by the WhatsApp week and the web page, so both always agree.
    """
    return [(day, todays) for day, todays in calendar_days(jobs, today) if todays]


def calendar_days(jobs, first_day, count=7):
    """Return count days from first_day, each as (day, [(start time or "", job), ...]), empty days too."""
    days = []
    for day in [first_day + timedelta(days=n) for n in range(count)]:
        todays = sorted(
            (job for job in jobs if job.starts_at and day in days_of(job)),
            key=lambda job: to_uk(job.starts_at).time(),
        )
        days.append((day, [(start_on(job, day), job) for job in todays]))
    return days


def start_on(job, day):
    """Return a job's start time, like "9am", but only on its first day and only if it has one."""
    start = to_uk(job.starts_at)
    return clock(start) if start.date() == day and start.time() != NO_TIME else ""


def day_name(day):
    """Return a day like "Mon 9 Nov"."""
    return f"{day:%a} {day.day} {day:%b}"


def week_ahead(jobs, today):
    """Return the next 7 days' booked jobs as text, grouped by day, or None if there are none."""
    lines = []
    for day, todays in week_days(jobs, today):
        lines.append(day_name(day))
        for at, job in todays:
            where = f" ({job.address.splitlines()[0]})" if job.address else ""
            done = " (done)" if job.done_at else ""
            lines.append(f"  {at + ' ' if at else ''}{job.customer_name}: {job.work}{where}{done}")
    return "\n".join(lines) if lines else None


def check_booking(day, at, end_day, today):
    """Return the booking's (start, end date) if it makes sense, or None.

    day and end_day are dates, at is a time or None, and today is today's UK date.
    """
    if day < today or day > today + timedelta(days=365):
        return None
    if end_day is not None and not (day <= end_day <= day + timedelta(days=60)):
        return None
    return start_time(day, at), end_day


def parse_iso_date(text):
    """Return a date from "2026-11-09", or None."""
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def parse_iso_time(text):
    """Return a time from "09:30", or None."""
    try:
        return time.fromisoformat(text) if text else None
    except ValueError:
        return None
