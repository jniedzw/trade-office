"""Yearly checks, like gas safety checks: marking jobs, consent, and each client only seeing their own."""

from datetime import date

import database
from test_main import use_fakes


def second_client():
    """Add another tradesperson, with made-up numbers, and return their ID."""
    return database.add_client("Other Heating", "+447700900222", "+447700900333", "Sorry we missed you.", plan="plus")


def test_a_job_can_be_marked_yearly(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")

    check_id = database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    check = database.yearly_for_job(1, job_id)
    assert check.id == check_id and (check.kind, check.what, check.due_on) == ("gas", "gas safety check", date(2027, 12, 14))
    assert check.customer_ok is False and database.yearly_consent(check) == ""


def test_marking_it_again_changes_it_rather_than_adding_another(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Boiler service")
    first = database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    second = database.set_yearly(1, job_id, "boiler", "boiler service", date(2027, 12, 15))

    assert first == second
    assert database.yearly_for_job(1, job_id).kind == "boiler"


def test_the_trades_word_records_consent_and_when_and_isnt_taken_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")

    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14), customer_ok=True)
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    check = database.yearly_for_job(1, job_id)
    assert check.customer_ok is True and check.consent_at is not None
    assert database.yearly_consent(check) == "trade"


def test_a_tick_on_the_quote_counts_as_consent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    quote_id = database.save_quote(1, "Mrs Jones", "Gas safety check", "GS", 6500, job_id=job_id)
    database.finish_quote(1, quote_id)
    database.accept_quote(quote_id, yearly_ok=True)

    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.yearly_consent(database.yearly_for_job(1, job_id)) == "quote"


def test_another_clients_job_cant_be_marked_or_seen(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    their_job = database.save_job(other, "Mr Smith", "Boiler service")

    assert database.set_yearly(1, their_job, "boiler", "boiler service", date(2027, 12, 14)) is None
    theirs = database.set_yearly(other, their_job, "boiler", "boiler service", date(2027, 12, 14))
    assert database.yearly_for_job(1, their_job) is None
    assert database.get_yearly(1, theirs) is None
    assert database.remove_yearly(1, their_job) is False
    assert database.yearly_due(1, date(2027, 1, 1), date(2028, 1, 1)) == []


def test_due_checks_are_found_by_date_until_sent(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    soon = database.set_yearly(1, database.save_job(1, "Mrs Jones", "Gas"), "gas", "gas safety check", date(2027, 1, 10))
    later = database.set_yearly(1, database.save_job(1, "Mr Ali", "Boiler"), "boiler", "boiler service", date(2027, 6, 1))

    assert [c.id for c in database.yearly_due(1, date(2027, 1, 1), date(2027, 2, 1))] == [soon]
    assert [c.id for c in database.yearly_to_ask(date(2027, 1, 1), date(2027, 2, 1))] == [soon]

    database.mark_yearly(soon, "asked_at")
    assert database.yearly_to_ask(date(2027, 1, 1), date(2027, 2, 1)) == []
    database.mark_yearly(soon, "sent_at")
    assert database.yearly_due(1, date(2027, 1, 1), date(2027, 2, 1)) == []
    assert [c.id for c in database.yearly_due(1, date(2027, 1, 1), date(2028, 1, 1))] == [later]


def test_deleting_the_job_deletes_its_yearly_check(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.delete_job(1, job_id) is True

    assert database.yearly_for_job(1, job_id) is None


def test_removing_a_yearly_check(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Mrs Jones", "Gas safety check")
    database.set_yearly(1, job_id, "gas", "gas safety check", date(2027, 12, 14))

    assert database.remove_yearly(1, job_id) is True
    assert database.yearly_for_job(1, job_id) is None
