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


# The typed EXPENSE command, tax quarters and the quarterly summary (expenses.py).

import expenses  # noqa: E402

TODAY = date(2026, 12, 16)


def test_a_typed_expense_is_read_from_the_tradespersons_words():
    read = expenses.read_typed_expense("screwfix 42.50 materials", TODAY)

    assert read == {"spent_on": TODAY, "shop": "Screwfix", "total_pence": 4250, "vat_pence": 0, "category": "materials"}


def test_vat_a_day_and_a_trade_word_for_the_category_are_read():
    read = expenses.read_typed_expense("Shell £60 VAT 10 diesel yesterday", TODAY)

    assert read == {"spent_on": date(2026, 12, 15), "shop": "Shell", "total_pence": 6000, "vat_pence": 1000, "category": "van"}


def test_a_day_and_month_means_the_last_time_it_came_round():
    assert expenses.read_typed_expense("B&Q 12 tools 20/12", TODAY)["spent_on"] == date(2025, 12, 20)
    assert expenses.read_typed_expense("B&Q 12 tools 1/12", TODAY)["spent_on"] == date(2026, 12, 1)
    assert expenses.read_typed_expense("B&Q 12 tools 1/12/2026", TODAY)["shop"] == "B&Q"


def test_no_category_is_left_for_jack_to_ask():
    assert expenses.read_typed_expense("toolstation 19.99", TODAY)["category"] is None


def test_a_typed_expense_without_an_amount_gets_help():
    assert expenses.read_typed_expense("screwfix materials", TODAY) == expenses.EXPENSE_HELP


def test_vat_bigger_than_the_total_or_a_future_date_is_refused():
    assert "VAT should be less" in expenses.read_typed_expense("screwfix 10 VAT 12 materials", TODAY)
    assert "hasn't happened" in expenses.read_typed_expense("screwfix 10 materials 1/1/2027", TODAY)


def test_categories_can_be_picked_by_number_or_name():
    assert expenses.category_from_answer("2") == "tools"
    assert expenses.category_from_answer("Van and travel") == "van"
    assert expenses.category_from_answer("diesel") == "van"
    assert expenses.category_from_answer("9") is None
    assert expenses.category_from_answer("no idea really") is None


def test_tax_quarters_run_from_the_6th_to_the_5th():
    assert expenses.quarter_for(date(2026, 12, 16)) == (date(2026, 10, 6), date(2027, 1, 6))
    assert expenses.quarter_for(date(2027, 1, 5)) == (date(2026, 10, 6), date(2027, 1, 6))
    assert expenses.quarter_for(date(2027, 1, 6)) == (date(2027, 1, 6), date(2027, 4, 6))
    assert expenses.quarter_for(date(2027, 4, 5)) == (date(2027, 1, 6), date(2027, 4, 6))
    assert expenses.quarter_for(date(2027, 4, 6)) == (date(2027, 4, 6), date(2027, 7, 6))


def test_quarters_are_named_by_the_tax_year():
    assert expenses.quarter_name(date(2026, 10, 6)) == "Q3 of the 2026-27 tax year"
    assert expenses.quarter_name(date(2027, 1, 6)) == "Q4 of the 2026-27 tax year"
    assert expenses.quarter_name(date(2027, 4, 6)) == "Q1 of the 2027-28 tax year"


def test_the_quarter_adds_up_money_in_and_out_by_category(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_expense(1, date(2026, 10, 6), "Screwfix", 4250, "materials", vat_pence=708)
    database.save_expense(1, date(2026, 12, 1), "Shell", 6000, "van")
    database.save_expense(1, date(2026, 12, 2), "CPS", 1000, "materials")
    # The day before the quarter, so not in it.
    database.save_expense(1, date(2026, 10, 5), "Old", 99999, "tools")

    figures = expenses.quarter_figures(1, date(2026, 10, 6), date(2027, 1, 6))

    assert figures["spent_pence"] == 11250 and figures["receipts"] == 3 and figures["vat_pence"] == 708
    assert figures["by_category"] == [("Materials", 5250), ("Van and travel", 6000)]


def test_the_tax_summary_says_jack_doesnt_file_with_hmrc(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_expense(1, date(2026, 12, 1), "Shell", 6000, "van")

    text = expenses.quarter_text(1, "", TODAY)

    assert text.startswith("Q3 of the 2026-27 tax year: 6 October 2026 to 5 January 2027, so far.")
    assert "Money out: £60.00 from 1 receipt" in text and "- Van and travel: £60.00" in text
    assert "doesn't send anything to HMRC" in text


def test_tax_last_is_the_quarter_before(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text = expenses.quarter_text(1, "last", TODAY)

    assert text.startswith("Q2 of the 2026-27 tax year: 6 July 2026 to 5 October 2026.")


def test_the_tax_summary_only_counts_the_clients_own_money(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    other = second_client()
    quote_id = database.save_quote(other, "Mr Smith", "Rewire", "RW", 300000)
    database.finish_quote(other, quote_id)
    database.mark_paid(other, database.save_invoice(other, quote_id, "2 Test Road").number)

    # The quarter the test runs in, which holds the invoice just paid.
    start, end = expenses.quarter_for(date.today())
    database.save_expense(other, start, "CEF", 9900, "materials")

    assert expenses.quarter_figures(other, start, end)["income_pence"] == 300000
    figures = expenses.quarter_figures(1, start, end)
    assert figures["income_pence"] == 0 and figures["spent_pence"] == 0


# On WhatsApp: EXPENSE, TAX and Jack's questions about them.

import whatsapp  # noqa: E402
from test_main import OWNER  # noqa: E402


def say(text):
    """Send Jack a WhatsApp message from the test client and return his words."""
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", text).text


def test_expenses_and_tax_are_pro_plus_only(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "pro")

    assert say("EXPENSE Screwfix 42.50 materials") == whatsapp.PLUS_ONLY_RECEIPTS
    assert say("TAX") == whatsapp.PLUS_ONLY_RECEIPTS
    assert database.expenses_for(1) == []


def test_a_typed_expense_is_saved_straight_away(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    reply = say("EXPENSE Screwfix 42.50 VAT 7.08 materials")

    assert reply.startswith("Saved: ") and "Screwfix, £42.50 (VAT £7.08), Materials" in reply
    [expense] = database.expenses_for(1)
    assert (expense.total_pence, expense.vat_pence, expense.category) == (4250, 708, "materials")


def test_jack_asks_the_category_when_it_isnt_typed(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    question = say("EXPENSE Toolstation 19.99")
    assert question.startswith("What was the £19.99 at Toolstation for? Reply with a number:")
    assert database.expenses_for(1) == []

    say("2")

    [expense] = database.expenses_for(1)
    assert (expense.shop, expense.category) == ("Toolstation", "tools")


def test_a_category_answer_that_isnt_one_asks_again(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    say("EXPENSE Toolstation 19.99")

    assert say("dunno").startswith("Please reply with a number from 1 to 7")
    say("van")

    assert database.expenses_for(1)[0].category == "van"


def test_tax_shows_the_quarter_on_whatsapp(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    say("EXPENSE Screwfix 42.50 materials")

    reply = say("TAX")

    assert "Money out: £42.50 from 1 receipt" in reply and "doesn't send anything to HMRC" in reply


# RECEIPT: a photo read by the AI, saved only after YES.

from io import BytesIO  # noqa: E402

from PIL import Image  # noqa: E402

import ai  # noqa: E402

PHOTO_LINK = "https://api.twilio.com/media/ME_RECEIPT"


def a_jpeg():
    """Return a tiny real JPEG, so clean_photo has a picture to work on."""
    out = BytesIO()
    Image.new("RGB", (40, 60), "white").save(out, "JPEG")
    return out.getvalue()


def send_receipt(monkeypatch, read, caption="RECEIPT"):
    """Send a receipt photo, with the AI made to read it as read, and return Jack's words."""
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: a_jpeg())
    monkeypatch.setattr(whatsapp, "read_receipt", lambda today: dict(read) if read else None)
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", caption, [(PHOTO_LINK, "image/jpeg")]).text


SCREWFIX = {"spent_on": date(2026, 12, 14), "shop": "Screwfix", "total_pence": 4250, "vat_pence": 708,
            "category": "materials", "date_read": True}


def test_a_receipt_is_shown_and_not_saved_until_yes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    reply = send_receipt(monkeypatch, SCREWFIX)

    assert reply.startswith("I read this receipt:\nDate: 14 December 2026\nShop: Screwfix\nTotal: £42.50\nVAT: £7.08\nFor: Materials")
    assert "Reply YES to save it" in reply
    # Nothing saved from the AI's reading yet.
    assert database.expenses_for(1) == []

    assert say("yes").startswith("Saved: 14 Dec: Screwfix, £42.50 (VAT £7.08), Materials")

    [expense] = database.expenses_for(1)
    photo = database.receipt_photo_for(1, expense.id)
    # The cleaned copy, not the bytes as sent.
    assert photo is not None and Image.open(BytesIO(photo)).format == "JPEG"


def test_a_number_saves_the_receipt_as_another_category(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    send_receipt(monkeypatch, SCREWFIX)

    say("2")

    assert database.expenses_for(1)[0].category == "tools"


def test_no_means_nothing_is_kept(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    send_receipt(monkeypatch, SCREWFIX)

    assert say("no that's wrong").startswith("OK, I haven't saved it.")

    assert database.expenses_for(1) == []
    with database.Session(database.engine) as session:
        assert session.exec(database.select(database.ReceiptPhoto)).all() == []


def test_jack_says_when_he_couldnt_read_the_date(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    reply = send_receipt(monkeypatch, {**SCREWFIX, "date_read": False})

    assert "(I couldn't read it, so I've put today)" in reply


def test_an_unreadable_receipt_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    assert send_receipt(monkeypatch, None) == whatsapp.RECEIPT_UNREADABLE
    assert database.expenses_for(1) == []


def test_receipt_with_no_photo_says_how(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    assert say("RECEIPT") == whatsapp.RECEIPT_HELP
    # The menu button's title does the same.
    assert say("Add a receipt") == whatsapp.RECEIPT_HELP


def test_a_photo_captioned_expense_is_read_as_a_receipt(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")

    assert send_receipt(monkeypatch, SCREWFIX, caption="expense").startswith("I read this receipt:")


def test_receipts_are_pro_plus_only(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "pro")

    assert send_receipt(monkeypatch, SCREWFIX) == whatsapp.PLUS_ONLY_RECEIPTS


def test_a_captionless_photo_then_receipt_works(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: a_jpeg())
    monkeypatch.setattr(whatsapp, "read_receipt", lambda today: dict(SCREWFIX))

    held = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", [(PHOTO_LINK, "image/jpeg")]).text
    assert "RECEIPT to save a receipt for your tax records" in held

    assert say("receipt").startswith("I read this receipt:")


def test_the_ai_reading_is_checked_in_code(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(ai.settings, "ANTHROPIC_API_KEY", "test")
    today = date(2026, 12, 16)

    def answer(**fields):
        draft = {"is_receipt": True, "date": "2026-12-14", "shop": "Screwfix", "total": "42.50",
                 "vat": "7.08", "category": "materials", **fields}
        monkeypatch.setattr(ai, "ask_claude", lambda *args, **kwargs: ai.ReceiptDraft(**draft))
        return ai.read_receipt(today)

    assert answer() == {**SCREWFIX}
    assert answer(is_receipt=False) is None
    assert answer(total=None) is None
    # VAT as big as the total, a made-up category and a date in the future are all caught.
    assert answer(vat="42.50")["vat_pence"] == 0
    assert answer(category="beer")["category"] == "other"
    future = answer(date="2027-12-14")
    assert future["spent_on"] == today and future["date_read"] is False


def test_the_receipt_eval_draws_receipts_and_spots_mistakes(monkeypatch):
    import eval_receipts

    lines, spent_on, total, vat, category = eval_receipts.CASES[0]
    assert Image.open(BytesIO(eval_receipts.draw_receipt(lines))).format == "JPEG"
    right = {"spent_on": spent_on, "shop": "Screwfix", "total_pence": total, "vat_pence": vat, "category": category}
    monkeypatch.setattr(ai, "read_receipt", lambda today: dict(right))
    assert eval_receipts.check(lines, spent_on, total, vat, category) == []
    monkeypatch.setattr(ai, "read_receipt", lambda today: {**right, "total_pence": 1})
    assert eval_receipts.check(lines, spent_on, total, vat, category) == [f"total 1, wanted {total}"]


def test_export_reminds_them_to_keep_their_own_copy_of_tax_records(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp.settings, "QUOTE_LINK_SECRET", "test-secret")
    database.set_plan(1, "plus")

    assert whatsapp.KEEP_YOUR_RECORDS not in say("EXPORT")
    say("EXPENSE Screwfix 42.50 materials")

    assert whatsapp.KEEP_YOUR_RECORDS in say("EXPORT")
    assert "at least 5 years after the 31 January deadline" in whatsapp.KEEP_YOUR_RECORDS


# The Expenses list on My page's Money tab.

from test_web import add_other_client, as_cookie, client as web, log_in  # noqa: E402


def two_clients_with_expenses():
    """Client 1 (Pro Plus) with a Screwfix receipt and photo; client 2 with one of their own. Returns their IDs."""
    database.set_plan(1, "plus")
    mine = database.save_expense(1, TODAY, "Screwfix", 4250, "materials", vat_pence=708,
                                 photo_id=database.hold_receipt_photo(1, a_jpeg()))
    add_other_client()
    database.set_plan(2, "plus")
    theirs = database.save_expense(2, TODAY, "Their Shop", 31337, "materials",
                                   photo_id=database.hold_receipt_photo(2, a_jpeg()))
    return mine, theirs


def test_the_expenses_list_is_pro_plus_only(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    cookie = as_cookie(log_in())

    assert "show=expenses" not in web.get("/money", headers=cookie).text
    database.set_plan(1, "plus")
    assert 'href="/money?show=expenses"' in web.get("/money", headers=cookie).text


def test_the_expenses_list_shows_only_the_clients_own(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    mine, theirs = two_clients_with_expenses()

    text = web.get("/money?show=expenses", headers=as_cookie(log_in())).text

    assert "Screwfix" in text and "£42.50" in text and "VAT £7.08" in text
    assert "Their Shop" not in text and "313.37" not in text
    assert "doesn&#39;t send anything to HMRC" in text or "doesn't send anything to HMRC" in text
    # Opened in the viewer, so the address is encoded.
    assert f"file=%2Fexpenses%2F{mine}%2Fphoto.jpg" in text
    assert "Download all my data gives you every expense and receipt photo. Keep a copy" in text


def test_a_receipt_photo_only_opens_for_its_owner(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    mine, theirs = two_clients_with_expenses()
    cookie = as_cookie(log_in())

    response = web.get(f"/expenses/{mine}/photo.jpg", headers=cookie)
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert web.get(f"/expenses/{theirs}/photo.jpg", headers=cookie).status_code == 404
    assert web.get(f"/expenses/{mine}/photo.jpg").status_code == 401


def test_an_expense_can_be_deleted_but_never_another_clients(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    mine, theirs = two_clients_with_expenses()
    cookie = as_cookie(log_in())

    response = web.post(f"/expenses/{mine}/delete", headers=cookie, follow_redirects=False)
    web.post(f"/expenses/{theirs}/delete", headers=cookie, follow_redirects=False)

    assert response.headers["location"] == "/money?show=expenses&did=expense_deleted&n=0"
    assert database.expenses_for(1) == []
    assert len(database.expenses_for(2)) == 1
    assert web.post(f"/expenses/{mine}/delete").status_code == 401


def test_a_receipt_opens_in_the_viewer(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    mine, _ = two_clients_with_expenses()

    response = web.get(f"/view?file=/expenses/{mine}/photo.jpg&name=Receipt", headers=as_cookie(log_in()))

    assert response.status_code == 200


def test_an_expense_from_a_plain_message_is_checked_before_saving(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "plus")
    monkeypatch.setattr(whatsapp, "route_message", lambda message: ("EXPENSE", "Screwfix 42.50 materials"))

    question = say("spent 42.50 at screwfix on materials")

    assert question == "Just to check, you'd like me to save this expense: Screwfix 42.50 materials? Reply YES and I'll do it."
    assert database.expenses_for(1) == []
    say("yes")
    assert database.expenses_for(1)[0].total_pence == 4250


def test_help_lists_the_receipt_commands():
    from menu import HELP_TEXT

    assert "RECEIPT with a photo of a receipt" in HELP_TEXT and "EXPENSE Screwfix" in HELP_TEXT and "TAX for" in HELP_TEXT
