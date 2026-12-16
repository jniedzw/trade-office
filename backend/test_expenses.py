"""Receipts and expenses: saving them, and each client only ever seeing their own."""

from datetime import date, timedelta

import database
from test_main import use_fakes


def second_client():
    """Add another tradesperson, with made-up numbers, and return their ID."""
    return database.add_client("Other Electrics", "+447700900222", "+447700900333", "Sorry we missed you.", plan="plus")


def test_an_expense_is_saved_with_its_details(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    expense_id = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials", vat_pence=708)

    expense = database.get_expense(1, expense_id)
    assert (expense.spent_on, expense.shop, expense.total_pence, expense.vat_pence, expense.category) == (
        date(2026, 12, 14), "Screwfix", 4250, 708, "materials"
    )


def test_expenses_come_back_oldest_first_and_by_dates(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials")
    database.save_expense(1, date(2026, 10, 6), "Shell", 6000, "van")
    database.save_expense(1, date(2027, 1, 6), "Toolstation", 1999, "tools")

    assert [e.shop for e in database.expenses_for(1)] == ["Shell", "Screwfix", "Toolstation"]
    # From the start day, up to but not including the end day.
    in_quarter = database.expenses_for(1, date(2026, 10, 6), date(2027, 1, 6))
    assert [e.shop for e in in_quarter] == ["Shell", "Screwfix"]


def test_a_client_only_sees_their_own_expenses(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    mine = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials")
    theirs = database.save_expense(other, date(2026, 12, 14), "CEF", 9900, "materials")

    assert [e.id for e in database.expenses_for(1)] == [mine]
    assert database.get_expense(1, theirs) is None
    # Nor can they delete someone else's.
    assert database.delete_expense(1, theirs) is False
    assert database.get_expense(other, theirs) is not None


def test_a_held_photo_is_kept_with_the_expense(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    photo_id = database.hold_receipt_photo(1, b"jpeg")

    expense_id = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials", photo_id=photo_id)

    assert database.receipt_photo_for(1, expense_id) == b"jpeg"
    [(expense, data)] = database.receipt_photos_for(1)
    assert expense.id == expense_id and data == b"jpeg"


def test_another_clients_photo_cant_be_attached_or_seen(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    their_photo = database.hold_receipt_photo(other, b"theirs")

    expense_id = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials", photo_id=their_photo)

    assert database.receipt_photo_for(1, expense_id) is None
    assert database.receipt_photos_for(1) == []


def test_deleting_an_expense_deletes_its_photo(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    photo_id = database.hold_receipt_photo(1, b"jpeg")
    expense_id = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials", photo_id=photo_id)

    assert database.delete_expense(1, expense_id) is True

    assert database.expenses_for(1) == []
    assert database.receipt_photos_for(1) == []


def test_an_unconfirmed_photo_goes_after_a_day_but_a_saved_one_stays(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    held = database.hold_receipt_photo(1, b"never confirmed")
    saved = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials",
                                  photo_id=database.hold_receipt_photo(1, b"confirmed"))

    counts = database.delete_expired(database.now_utc() + timedelta(days=2))

    assert counts["receiptphoto"] == 1
    assert database.receipt_photo_for(1, saved) == b"confirmed"
    with database.Session(database.engine) as session:
        assert session.get(database.ReceiptPhoto, held) is None


def test_forgetting_a_held_photo_never_touches_a_saved_one(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    photo_id = database.hold_receipt_photo(1, b"jpeg")
    expense_id = database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials", photo_id=photo_id)

    database.forget_receipt_photo(1, photo_id)

    assert database.receipt_photo_for(1, expense_id) == b"jpeg"


def test_paid_invoices_are_found_by_when_they_were_paid(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    for client_id in (1, other):
        quote_id = database.save_quote(client_id, "Mrs Jones", "Radiator", "RAD", 45000)
        database.finish_quote(client_id, quote_id)
        invoice = database.save_invoice(client_id, quote_id, "1 Test Street")
        database.mark_paid(client_id, invoice.number)
    now = database.now_utc()

    [(invoice, quote)] = database.paid_invoices_between(1, now - timedelta(days=1), now + timedelta(days=1))
    assert invoice.client_id == 1 and quote.total_pence == 45000
    assert database.paid_invoices_between(1, now + timedelta(days=1), now + timedelta(days=2)) == []


def test_deleting_a_client_deletes_their_expenses_and_photos(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_expense(1, date(2026, 12, 14), "Screwfix", 4250, "materials",
                          photo_id=database.hold_receipt_photo(1, b"jpeg"))

    counts = database.delete_client(1)

    assert counts["expense"] == 1 and counts["receiptphoto"] == 1
