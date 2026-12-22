"""Tests for deposits: asking for one, recording it, and getting every money figure right afterwards."""

from datetime import timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from reportlab.platypus import Paragraph, Table

import alerts
import database
import deposits
import expenses
import export
import pdfs
import quotes
import settings
import weekly
import whatsapp
from database import get_quote, now_utc
from test_main import OWNER, client as web, use_fakes
from test_web import add_other_client, as_cookie, log_in

HALE = "+447700900222"


@pytest.fixture
def shop(monkeypatch, tmp_path):
    """A client with bank details and one finished £450 quote, Q1, for Mrs Hale. Collects every text sent."""
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "secret")
    texts = []
    monkeypatch.setattr(alerts, "send_sms", lambda to, body, from_number: texts.append((to, body)) or "SM1")
    database.save_business_details(1, legal_name="Test Person", address="1 Test Street", ref_letters="TP",
                                   bank_details="Test Bank\n00-00-00 12345678")
    add_quote("Mrs Hale", "Bathroom refit", 45000)
    return texts


def add_quote(name, title, pence, final=True):
    quote_id = database.save_quote(1, name, title, "BR", pence, ["Fit it"])
    if final:
        database.finish_quote(1, quote_id)
    return quote_id


def say(words):
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", words)


def deposit(quote_id=1):
    quote = get_quote(quote_id)
    return quote.deposit_pence, quote.deposit_paid_at is not None


def words_in(content):
    """Every word on a PDF, read from the parts it's made of before they're drawn."""
    found = []
    for part in content:
        if isinstance(part, Paragraph):
            found.append(part.getPlainText())
        elif isinstance(part, Table):
            found += [words_in(row) for row in part._cellvalues]
    return " ".join(" ".join(found).split())


def words_of(make, *args):
    """Make a PDF for real, and return the words on it."""
    seen = []
    build = pdfs.build
    pdfs.build = lambda title, page, content: seen.append(words_in(content)) or build(title, page, content)
    try:
        assert make(*args).startswith(b"%PDF")
    finally:
        pdfs.build = build
    return seen[0]


def quote_pdf(quote_id=1):
    return words_of(pdfs.make_quote_pdf, get_quote(quote_id), "Test Plumbing", ["Fit it"], database.get_business_details(1))


def invoice_pdf(quote_id=1):
    invoice = database.get_invoice_for_quote(quote_id)
    return words_of(pdfs.make_invoice_pdf, invoice, get_quote(quote_id), "Test Plumbing", ["Fit it"], database.get_business_details(1))


# Reading what they typed


@pytest.mark.parametrize("words, read", [
    ("Q3 50", ("Q3", "50", False, False)),
    ("Q3 £1,250.50 PAID", ("Q3", "£1,250.50", True, False)),
    ("3 50", ("3", "50", False, False)),
    ("Q3 PAID", ("Q3", "", True, False)),
    ("Q3 20%", ("Q3", "20%", False, False)),
    ("Mrs Hale paid 50 deposit", ("Mrs Hale", "50", True, False)),
    ("of £50 from Mrs Hale has arrived", ("Mrs Hale", "£50", True, False)),
    ("Mrs Hale OFF", ("Mrs Hale", "", False, True)),
    ("INV-0001 100 paid", ("INV-0001", "100", True, False)),
    ("", ("", "", False, False)),
])
def test_read_command(words, read):
    assert deposits.read_command(words) == read


@pytest.mark.parametrize("text, rest, amount", [
    ("Mrs Patel bathroom 1500 with a £50 deposit", "Mrs Patel bathroom 1500", "£50"),
    ("Mrs Patel bathroom 1500, 20% deposit", "Mrs Patel bathroom 1500", "20%"),
    ("Mrs Patel bathroom 1500, deposit of 100, fit new basin", "Mrs Patel bathroom 1500 fit new basin", "100"),
    ("Mrs Patel bathroom 1500 deposit 100", "Mrs Patel bathroom 1500", "100"),
    ("Mrs Patel bathroom 1500 with a 50 deposit 3 days", "Mrs Patel bathroom 1500 3 days", "50"),
    ("Mrs Patel bathroom £1,500 and deposit is £1,000", "Mrs Patel bathroom £1,500", "£1,000"),
    ("Mrs Patel bathroom 1500, 100 quid deposit", "Mrs Patel bathroom 1500", "100"),
    ("50 deposit, Mrs Patel bathroom 1500", "Mrs Patel bathroom 1500", "50"),
    ("Mrs Patel bathroom 1500 no deposit", "Mrs Patel bathroom 1500 no deposit", ""),
    ("Mrs Patel bathroom, 3 days, 650 materials", "Mrs Patel bathroom, 3 days, 650 materials", ""),
    ("Mrs Patel, replace deposit box lock, 85", "Mrs Patel, replace deposit box lock, 85", ""),
])
def test_take_mention(text, rest, amount):
    assert deposits.take_mention(text) == (rest, amount)


@pytest.mark.parametrize("text, pence", [("50", 5000), ("£50.50", 5050), ("20%", 9000), ("33%", 14800), ("0%", None), ("lots", None), ("0", None)])
def test_amount_from(text, pence):
    assert deposits.amount_from(text, 45000) == pence


# Asking for one


def test_asking_for_a_deposit_puts_it_on_the_quote(shop):
    reply = say("DEPOSIT Q1 50")[0]
    assert "now asks for a £50.00 deposit" in reply and "SEND Q1" in reply and "DEPOSIT Q1 PAID" in reply
    assert deposit() == (5000, False)
    text = quote_pdf()
    assert "A deposit of £50.00 is due when you accept. The other £400.00 goes on the invoice." in text
    assert "PAYING THE DEPOSIT Test Bank00-00-00 12345678 Please use Q1" in text
    assert "£450.00" in text


def test_a_draft_never_shows_how_to_pay(shop):
    add_quote("Mr Lee", "Tap", 9000, final=False)
    say("DEPOSIT Q2 20")
    assert "PAYING THE DEPOSIT" not in quote_pdf(2) and "£20.00" in quote_pdf(2)


def test_a_deposit_said_with_the_quote(shop, monkeypatch):
    asked = []
    monkeypatch.setattr(whatsapp, "read_quote", lambda details, **kwargs: asked.append(details) or {
        "customer_name": "Mrs Patel", "title": "Basin", "job_code": "BA", "total_pence": 20000, "lines": ["Fit basin"]})
    reply = say("QUOTE Mrs Patel new basin 200 with a 25% deposit")[0]
    # The AI never sees the deposit, so it can't take it for the price.
    assert asked[0].strip() == "Mrs Patel new basin 200"
    assert "It asks for a £50.00 deposit." in reply and deposit(2) == (5000, False)
    assert "left the £200 deposit off" in say("QUOTE Mrs Patel new basin 200, £200 deposit")[0]
    assert deposit(3) == (0, False)


def test_adding_one_through_change_keeps_the_quote_finished(shop):
    assert "£50.00 deposit" in say("CHANGE Q1 add a £50 deposit")[0]
    assert get_quote(1).status == "final" and deposit() == (5000, False)


@pytest.mark.parametrize("words, problem", [
    ("DEPOSIT Q1 450", "whole price"), ("DEPOSIT Q1 0", "couldn't read that amount"), ("DEPOSIT Q9 50", "no quote Q9"),
    ("DEPOSIT Mrs Nobody 50", "no open quote for Mrs Nobody"), ("DEPOSIT 50", "Which quote"), ("DEPOSIT Q1 OFF", "no deposit"),
])
def test_deposits_that_dont_make_sense_change_nothing(shop, words, problem):
    assert problem in say(words)[0]
    assert deposit() == (0, False)


def test_no_price_no_deposit(shop):
    add_quote("Mr Lee", "Tap", 0, final=False)
    assert "no price yet" in say("DEPOSIT Q2 50")[0]


def test_jack_asks_how_much(shop):
    assert "How much deposit" in say("DEPOSIT Mrs Hale")[0]
    assert "£90.00 deposit" in say("20%")[0]
    say("DEPOSIT Q1 OFF")
    assert "How much did they pay" in say("DEPOSIT Q1 PAID")[0]
    assert "Got it: £60.00" in say("£60")[0]


def test_two_quotes_for_one_customer_asks_which(shop):
    add_quote("Mrs Hale", "Kitchen tap", 12000)
    reply = say("DEPOSIT Mrs Hale 50")[0]
    assert "more than one quote" in reply and "Kitchen tap" in reply and "DEPOSIT Q2 50" in reply
    say("DEPOSIT Q1 50")
    # Only one of them is waiting for a deposit, so that's the one that's arrived.
    assert "deposit from Mrs Hale (Q1)" in say("DEPOSIT Mrs Hale PAID")[0]


# When it arrives


def test_a_paid_deposit_comes_off_the_invoice(shop):
    say("DEPOSIT Q1 50")
    reply = say("DEPOSIT Mrs Hale PAID")[0]
    assert "Got it: £50.00 deposit from Mrs Hale (Q1). £400.00 left to pay" in reply and "BOOK Q1" in reply
    assert "Your deposit of £50.00 was received on" in quote_pdf() and "PAYING THE DEPOSIT" not in quote_pdf()

    reply = say("INVOICE Q1\n12 Test Road")[0]
    assert "£400.00 after their £50.00 deposit" in reply
    text = invoice_pdf()
    assert "Total £450.00 Less your deposit, paid" in text and "-£50.00" in text and "AMOUNT DUE £400.00" in text
    assert "£400.00 after your deposit" in whatsapp.invoice_text(database.get_client(1), database.get_invoice_for_quote(1), get_quote(1))


def test_paid_with_the_word_deposit_never_marks_the_invoice_paid(shop):
    say("INVOICE Q1\n12 Test Road")
    reply, link, _ = say("PAID Mrs Hale 50 deposit")
    assert "taken it off invoice INV-0001" in reply and "/invoices/1.pdf" in link
    assert database.get_invoice_for_quote(1).paid_at is None
    assert "AMOUNT DUE £400.00" in invoice_pdf()


def test_a_paid_deposit_counts_as_accepting_so_they_arent_chased(shop):
    database.mark_quote_sent(1, HALE)
    assert [quote.id for quote in database.quotes_waiting(1)] == [1]
    say("DEPOSIT Q1 50 PAID")
    assert database.quotes_waiting(1) == [] and [quote.id for quote in database.quotes_to_book(1)] == [1]


def test_undo_puts_everything_back(shop):
    say("DEPOSIT Q1 50 PAID")
    say("UNDO")
    assert deposit() == (0, False) and get_quote(1).accepted_at is None


def test_it_cant_be_recorded_twice_or_after_the_invoice_is_paid(shop):
    say("DEPOSIT Q1 50 PAID")
    assert "already paid a £50.00 deposit" in say("DEPOSIT Q1 60 PAID")[0]
    say("INVOICE Q1\n12 Test Road")
    say("PAID INV-0001")
    say("DEPOSIT Q1 OFF")
    assert "already paid" in say("DEPOSIT Q1 60 PAID")[0]


def test_an_invoiced_quote_cant_ask_for_one(shop):
    say("INVOICE Q1\n12 Test Road")
    assert "too late to ask" in say("DEPOSIT Q1 50")[0]


def test_a_quote_cut_below_its_deposit_stops_asking(shop):
    say("DEPOSIT Q1 100")
    database.update_quote(1, "Mrs Hale", "Bathroom", "BR", 9000, ["Fit it"])
    assert quotes.deposit_asked(get_quote(1)) == 0 and "deposit" not in quote_pdf().lower()
    assert database.deposits_waiting(1) == []


# The money figures


def test_every_figure_counts_each_payment_once(shop):
    now = now_utc()
    start, end = now - timedelta(days=1), now + timedelta(days=1)
    say("DEPOSIT Q1 50 PAID")
    assert database.money_in(1, start, end) == 5000
    say("INVOICE Q1\n12 Test Road")

    assert database.unpaid_invoices(1)[0]["owed_pence"] == 40000
    assert "£400.00" in say("OWED")[0] and "£450.00" not in say("OWED")[0]
    assert weekly.week_summary(1, now)[1] == "£400.00"
    assert "£400.00 owed to you" in say("MENU")[0]
    mine = as_cookie(log_in())
    page = web.get("/money", headers=mine).text
    assert "£400.00" in page and "£450.00" not in page and "£50.00" in page

    say("PAID INV-0001")
    assert database.money_in(1, start, end) == 45000
    assert database.month_stats(1, start, end)["paid_pence"] == 45000
    paid = web.get("/money?show=paid", headers=mine).text
    assert "£450.00" in paid and "£400.00" in paid and "Deposit, Q1" in paid


def test_the_deposit_and_the_rest_can_fall_in_different_tax_quarters(shop):
    say("DEPOSIT Q1 50 PAID")
    say("INVOICE Q1\n12 Test Road")
    say("PAID INV-0001")
    today = now_utc().date()
    this_quarter, _ = expenses.quarter_for(today)
    with database.Session(database.engine) as session:
        quote = session.get(database.Quote, 1)
        quote.deposit_paid_at = expenses.uk_midnight(this_quarter) - timedelta(days=3)
        session.add(quote)
        session.commit()
    before = expenses.quarter_figures(1, *expenses.quarter_for(this_quarter - timedelta(days=1)))
    now = expenses.quarter_figures(1, *expenses.quarter_for(today))
    assert (before["income_pence"], before["deposits"], before["invoices"]) == (5000, 1, 0)
    assert (now["income_pence"], now["deposits"], now["invoices"]) == (40000, 0, 1)
    assert "from 0 paid invoices and 1 deposit" in expenses.quarter_text(1, "LAST", today)

    # The spreadsheet agrees.
    database.save_expense(1, today, "Shop", 1000, "materials")
    book = load_workbook(BytesIO(export.make_export(database.everything_for(1), 0)))
    quarters = [row[3] for row in book["Tax quarters"].iter_rows(min_row=2, values_only=True) if row[0] and row[0].startswith("Q")]
    assert [float(amount) for amount in quarters] == [50, 400]
    assert [row[7:9] for row in book["Invoices"].iter_rows(values_only=True)] == [("Deposit paid", "Rest to pay"), (50, 400)]
    assert next(book["Quotes"].iter_rows(min_row=2, values_only=True))[7] == 50


def test_a_quote_with_a_deposit_paid_is_kept(shop):
    say("DEPOSIT Q1 50 PAID")
    customer = database.customers_for(1)[0]["id"]
    assert database.delete_quote(1, 1) is False and database.delete_customer(1, customer) is False
    mine = as_cookie(log_in())
    where = web.post("/quote/1/delete", data={"confirm": "yes"}, headers=mine, follow_redirects=False).headers["location"]
    assert "deposit_kept" in where and get_quote(1) is not None
    say("DEPOSIT Q1 OFF")
    assert database.delete_quote(1, 1) is True


# What the customer sees


def customer_page():
    return quotes.customer_quote_link(1, now_utc()).removeprefix(settings.PUBLIC_URL)


def test_the_customer_sees_the_deposit_and_how_to_pay_once_they_accept(shop):
    say("DEPOSIT Q1 50")
    before = web.get(customer_page()).text
    assert "£50.00 deposit</strong> when you accept, then £400.00" in before and "12345678" not in before
    after = web.post(customer_page()).text
    assert "Your £50.00 deposit" in after and "12345678" in after and "<strong>Q1</strong> as the payment reference" in after
    # The owner knows to look out for it.
    assert "£50.00 deposit: send DEPOSIT Q1 PAID when it arrives" in shop[0][1]
    assert "1 deposit still to come in (£50.00)" in say("MENU")[0] and "Q1 Mrs Hale: £50.00" in say("DEPOSIT")[0]

    say("DEPOSIT Q1 PAID")
    paid = web.get(customer_page()).text
    assert "£50.00 deposit has been received. £400.00 left to pay" in paid and "12345678" not in paid


def test_quotes_without_a_deposit_look_the_same_as_before(shop):
    assert "deposit" not in web.get(customer_page()).text.lower() and "deposit" not in quote_pdf().lower()
    say("INVOICE Q1\n12 Test Road")
    assert "deposit" not in invoice_pdf().lower() and "AMOUNT DUE £450.00" in invoice_pdf()


# My page


def test_the_quote_page_does_it_all(shop):
    mine = as_cookie(log_in())

    def press(**data):
        return web.post("/quote/1/deposit", data=data, headers=mine, follow_redirects=False).headers["location"]

    assert "How much?" in web.get("/quote/1", headers=mine).text
    assert "deposit_bad" in press(action="ask", amount="999") and deposit() == (0, False)
    assert "deposit_asked" in press(action="ask", amount="20%") and deposit() == (9000, False)
    assert "arrived" in web.get("/quote/1", headers=mine).text
    assert "deposit_paid" in press(action="paid") and deposit() == (9000, True)
    assert "£90.00 paid.</strong> The invoice will ask for the other £360.00" in web.get("/quote/1", headers=mine).text
    assert "deposit_bad" in press(action="paid", amount="10")
    assert "deposit_off" in press(action="off") and deposit() == (0, False)


def test_other_clients_cant_touch_it(shop):
    add_other_client()
    web.post("/quote/1/deposit", data={"amount": "50"}, headers=as_cookie(log_in("+447700900790")))
    web.post("/quote/1/deposit", data={"amount": "50"})
    assert deposit() == (0, False)
