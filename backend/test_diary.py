from datetime import date, datetime, time, timezone

from database import Job
from diary import UK, check_booking, days_late, due_day, open_job_groups, start_time, week_ahead, when


def test_when_shows_day_time_and_end_day():
    assert when(start_time(date(2026, 11, 9), time(9, 0))) == "Mon 9 Nov, 9am"
    assert when(start_time(date(2026, 11, 9), time(14, 30))) == "Mon 9 Nov, 2:30pm"
    # No time set, and a job running to Friday.
    assert when(start_time(date(2026, 11, 9), None), date(2026, 11, 13)) == "Mon 9 Nov to Fri 13 Nov"


def test_when_uses_uk_summer_time():
    # 8am UTC in July is 9am in the UK, because of British Summer Time.
    assert when(datetime(2026, 7, 6, 8, 0, tzinfo=timezone.utc)) == "Mon 6 Jul, 9am"


def test_week_ahead_groups_by_day_and_repeats_long_jobs():
    jobs = [
        Job(client_id=1, customer_name="Mrs Jones", work="Bathroom", address="12 Test Road\nLiverpool",
            starts_at=start_time(date(2026, 11, 9), time(8, 0)), ends_on=date(2026, 11, 10)),
        Job(client_id=1, customer_name="Mr Smith", work="Boiler service",
            starts_at=start_time(date(2026, 11, 9), time(14, 0))),
    ]

    assert week_ahead(jobs, date(2026, 11, 9)) == (
        "Mon 9 Nov\n"
        "  8am Mrs Jones: Bathroom (12 Test Road)\n"
        "  2pm Mr Smith: Boiler service\n"
        "Tue 10 Nov\n"
        "  Mrs Jones: Bathroom (12 Test Road)"
    )


def test_week_ahead_with_nothing_booked():
    assert week_ahead([], date(2026, 11, 9)) is None


def test_check_booking_rejects_dates_that_dont_make_sense():
    today = date(2026, 11, 5)
    assert check_booking(date(2026, 11, 9), time(9, 0), None, today) == (
        datetime(2026, 11, 9, 9, 0, tzinfo=UK), None
    )
    assert check_booking(date(2026, 11, 1), None, None, today) is None  # in the past
    assert check_booking(date(2026, 11, 9), None, date(2026, 11, 8), today) is None  # ends before it starts
    assert check_booking(date(2028, 1, 1), None, None, today) is None  # over a year away


def test_week_ahead_marks_done_jobs():
    job = Job(client_id=1, customer_name="Mr Smith", work="Boiler service",
              starts_at=start_time(date(2026, 11, 9), time(9, 0)),
              done_at=datetime(2026, 11, 9, 11, 0, tzinfo=timezone.utc))

    assert week_ahead([job], date(2026, 11, 9)) == "Mon 9 Nov\n  9am Mr Smith: Boiler service (done)"


def test_an_invoice_is_a_day_late_all_through_the_day_after_its_due():
    """Whole days on the calendar: the time of day it was made doesn't matter."""
    made = datetime(2026, 11, 8, 15, 0, tzinfo=timezone.utc)  # 3pm, 14 days to pay: due 22 November
    assert due_day(made, 14) == date(2026, 11, 22)

    def late(*moment):
        return days_late(made, 14, datetime(*moment, tzinfo=timezone.utc))

    assert late(2026, 11, 22, 23, 59) == 0  # still due today
    assert late(2026, 11, 23, 0, 1) == 1 and late(2026, 11, 23, 23, 59) == 1
    assert late(2026, 12, 31, 9, 0) == 39 and late(2026, 12, 31, 16, 0) == 39


def test_overdue_days_change_at_midnight_in_the_uk_in_summer():
    made = datetime(2026, 6, 30, 23, 30, tzinfo=timezone.utc)  # 12:30am on 1 July in the UK
    assert due_day(made, 14) == date(2026, 7, 15)
    assert days_late(made, 14, datetime(2026, 7, 15, 22, 59, tzinfo=timezone.utc)) == 0
    assert days_late(made, 14, datetime(2026, 7, 15, 23, 1, tzinfo=timezone.utc)) == 1


def test_open_jobs_are_grouped_by_what_to_do_with_them():
    today = date(2026, 11, 9)

    def job(job_id, day=None, last_day=None):
        return Job(id=job_id, client_id=1, customer_name="Mr Smith", work="Tap", ends_on=last_day,
                   starts_at=start_time(day, time(23, 0)) if day else None)

    jobs = [job(6), job(5, date(2026, 11, 12)), job(4), job(3, date(2026, 11, 9)), job(2, date(2026, 11, 6), date(2026, 11, 9)),
            job(1, date(2026, 11, 8)), job(7, date(2026, 11, 2), date(2026, 11, 4))]

    needs_finishing, coming_up, not_booked = open_job_groups(jobs, today)

    assert [job.id for job in needs_finishing] == [7, 1]
    # One that runs until today, and one later today, aren't late yet.
    assert [job.id for job in coming_up] == [2, 3, 5]
    assert [job.id for job in not_booked] == [4, 6]
