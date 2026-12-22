"""Tests for Jack's WhatsApp commands: quotes, invoices, jobs, bookings and the menu."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlmodel import Session, select
from twilio.request_validator import RequestValidator

import ai
import alerts
import database
import diary
import export
import menu
import quotes
import settings
import whatsapp
from database import Client
from test_main import (
    sent_whatsapp,
    OUR_NUMBER,
    JAMES,
    MOBILE_CALLER,
    OWNER,
    client,
    path_of,
    signed_whatsapp,
    use_fakes,
    use_quote_links,
)
from test_web import add_other_client


def test_alerts_on_and_off_by_whatsapp(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", " alerts on ")
    assert text.startswith("Done")
    assert link is None
    assert database.whatsapp_alerts_on(1) is True

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "ALERTS OFF")
    assert database.whatsapp_alerts_on(1) is False


def test_a_stranger_cant_turn_alerts_on(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    whatsapp.whatsapp_reply(f"whatsapp:{MOBILE_CALLER}", "ALERTS ON")

    assert database.whatsapp_alerts_on(1) is False


def test_owner_can_save_a_quote_by_whatsapp(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    reply = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "quote Mrs Jones | Bathroom refit | BR | 1250.50"
    )

    assert reply == whatsapp.Reply(
        "Quote for Mrs Jones ready to check (Q1): Bathroom refit, £1,250.50, 0 lines of work. "
        "Check it, then tap Finish quote (or send FINAL Q1)."
    )
    assert database.get_quote(1).total_pence == 125050


def test_a_badly_written_quote_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    # A made-up key, so the test passes with or without a real one (CI has none).
    # The AI itself is faked, so nothing is sent.
    monkeypatch.setattr(whatsapp.settings, "ANTHROPIC_API_KEY", "test-key")

    reply = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE bathroom about 1250")

    assert reply == whatsapp.Reply(whatsapp.QUOTE_HELP)
    assert database.get_quote(1) is None


def test_a_stranger_cant_make_a_quote(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    reply = whatsapp.whatsapp_reply(
        f"whatsapp:{MOBILE_CALLER}", "QUOTE Mrs Jones | Bathroom | BR | 100"
    )

    assert reply == whatsapp.Reply(whatsapp.WHATSAPP_NOT_A_CLIENT)
    assert database.get_quote(1) is None


def test_a_quote_reply_links_to_its_pdf(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "QUOTE Mrs Jones | Bathroom refit | BR | 1250"
    )

    assert text.startswith("Quote for Mrs Jones ready to check (Q1)")
    assert link.startswith(f"{settings.PUBLIC_URL}/quotes/1.pdf?expires=")
    # The link in the reply really downloads the PDF.
    assert client.get(path_of(link)).content.startswith(b"%PDF-")


def test_a_quote_with_lines_by_whatsapp(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}",
        "QUOTE Mrs Jones | Bathroom refit | BR | 1250\n- Remove old suite\n- Fit basin",
    )

    assert "£1,250.00, 2 lines of work." in text
    assert database.get_quote_lines(1) == ["Remove old suite", "Fit basin"]


def test_quote_can_be_on_its_own_line(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "Quote\nMrs Jones | Bathroom refit | BR | 1250"
    )

    assert text.startswith("Quote for Mrs Jones ready to check (Q1)")


def test_a_rough_quote_is_read_by_the_ai(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    quote = {
        "customer_name": "Mrs Jones",
        "title": "Bathroom refit",
        "job_code": "BR",
        "total_pence": 125000,
        "lines": ["Remove old suite"],
    }
    monkeypatch.setattr(whatsapp, "read_quote", lambda details, **kwargs: quote)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "quote bathroom mrs jones 1250")

    assert text.startswith("Quote for Mrs Jones ready to check (Q1): Bathroom refit")
    assert database.get_quote_lines(1) == ["Remove old suite"]


def test_final_makes_a_quote_final(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "final 1")

    assert text == "Mrs Jones's quote is finished (Q1). Tap Send to customer to text it to them, or forward this PDF yourself."
    assert link.startswith(f"{settings.PUBLIC_URL}/quotes/1.pdf")
    assert database.get_quote(1).status == "final"


def test_final_needs_a_number_or_a_name(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "FINAL")

    assert text.startswith("To finish a quote")
    assert link is None
    assert database.get_quote(1).status == "draft"


def test_final_for_a_quote_that_doesnt_exist(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "FINAL 9")

    assert text == "There's no quote Q9 for Test Plumbing."
    assert link is None


def test_a_client_cant_finish_another_clients_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    other_owner = "+447700900790"
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=other_owner,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{other_owner}", "FINAL 1")

    assert text == "There's no quote Q1 for Other Plumbing."
    assert database.get_quote(1).status == "draft"


ADDRESS = "\n12 Test Road\nLiverpool L1 0AA"


def use_final_quote(monkeypatch, tmp_path, with_details=True):
    """Save quote 1 as final, and the test client's business details."""
    use_quote_links(monkeypatch, tmp_path)
    database.finish_quote(1, 1)
    if with_details:
        database.save_business_details(
            1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Test Bank"
        )


def test_invoice_saves_an_invoice(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "invoice 1" + ADDRESS)

    assert text == (
        "Invoice INV-0001 saved for Mrs Jones, £1,250.50. "
        "Reply SEND INV-0001 and I'll text it to them, or forward this PDF yourself."
    )
    assert link.startswith(f"{settings.PUBLIC_URL}/invoices/1.pdf?expires=")
    assert client.get(path_of(link)).content.startswith(b"%PDF-")
    invoice = database.get_invoice_for_quote(1)
    # The postcode goes on its own line.
    assert invoice.customer_address == "12 Test Road\nLiverpool\nL1 0AA"


def test_invoicing_a_quote_twice_gives_the_same_invoice(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)

    assert text.startswith("Invoice INV-0001 saved")


def test_invoice_numbers_go_up_by_one(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)
    database.finish_quote(1, 2)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 2" + ADDRESS)

    assert text.startswith("Invoice INV-0002 saved for Mr Smith, £85.00.")


def test_invoice_without_an_address_asks_for_one(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1")
    assert text.startswith("What's Mrs Jones's address?")
    assert database.get_invoice_for_quote(1) is None

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "12 Test Road\nLiverpool")
    assert text.startswith("Invoice INV-0001 saved for Mrs Jones")
    assert database.get_invoice_for_quote(1).customer_address == "12 Test Road\nLiverpool"


def test_invoice_on_its_own_offers_quotes_accepted_first(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    accepted = database.save_quote(1, "Mr Khan", "New boiler", "BLR", 220000)
    database.finish_quote(1, accepted)
    database.accept_quote(accepted)
    database.save_quote(1, "Mrs Patel", "Shower", "SHW", 60000)  # a draft, so not offered

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "invoice")
    assert text == (
        "Which quote shall I make an invoice for?\n1. Q2 Mr Khan, New boiler, £2,200.00, accepted\n"
        "2. Q1 Mrs Jones, Bathroom refit, £1,250.50\nReply with its number."
    )

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "2")
    assert text.startswith("What's Mrs Jones's address?")
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "12 Test Road\nLiverpool")
    assert text.startswith("Invoice INV-0001 saved for Mrs Jones")

    # Invoiced, so it isn't offered again.
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE")
    assert "Mrs Jones" not in text and "1. Q2 Mr Khan" in text


def test_invoice_with_nothing_ready(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE")

    assert text == "No quotes are ready to invoice. Send QUOTES to see your quotes."


def test_a_command_instead_of_an_answer_forgets_the_question(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE Mr Smith | Boiler | BS | 85")
    assert text.startswith("Quote for Mr Smith ready to check (Q2)")

    # The question's gone, so an address now is just a message, not an invoice.
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "12 Test Road")
    assert database.get_invoice_for_quote(1) is None


def test_an_old_question_is_forgotten(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    database.ask_question(1, "invoice_address", 1)
    with Session(database.engine) as session:
        row = session.exec(select(database.PendingQuestion)).first()
        row.time = database.now_utc() - timedelta(hours=25)
        session.add(row)
        session.commit()

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "12 Test Road")

    assert database.get_invoice_for_quote(1) is None


def test_make_invoice_on_an_invoiced_quote_resends_it(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1")

    assert text.startswith("Invoice INV-0001 saved")


def test_a_draft_cant_be_invoiced(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)

    assert text == "Mrs Jones's quote isn't finished yet. Send FINAL Q1 first."


def test_invoice_without_business_details_alerts_james(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.save_quote(1, "Mrs Jones", "Bathroom refit", "BR", 125050)
    database.finish_quote(1, 1)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)

    assert text.startswith("Your invoice details aren't set up yet")
    assert texted_numbers == [JAMES]
    assert database.get_invoice_for_quote(1) is None


def test_a_client_cant_invoice_another_clients_quote(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    other_owner = "+447700900790"
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=other_owner,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{other_owner}", "INVOICE 1" + ADDRESS)

    assert text == "There's no quote Q1 for Other Plumbing."
    assert database.get_invoice_for_quote(1) is None


def test_a_quote_link_cant_open_an_invoice(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)
    quote_link = quotes.signed_link("quote", 1, database.now_utc())

    response = client.get(path_of(quote_link).replace("/quotes/", "/invoices/"))

    assert response.status_code == 403


def use_buttons(monkeypatch, failing=False):
    """Turn button templates on, and return a list of WhatsApp messages "sent"."""
    sent = []
    monkeypatch.setattr(settings, "WHATSAPP_DRAFT_BUTTONS", "HX_DRAFT")
    monkeypatch.setattr(settings, "WHATSAPP_FINAL_BUTTONS", "HX_FINAL")

    def fake_send_whatsapp(to, body="", media_url=None):
        sent.append(("pdf", media_url is not None))
        sent_whatsapp.append((body, media_url))

    def fake_send_whatsapp_buttons(to, template, variables):
        if failing:
            raise RuntimeError("Twilio is unhappy")
        sent.append((template, variables.get("2")))

    monkeypatch.setattr(whatsapp, "send_whatsapp", fake_send_whatsapp)
    monkeypatch.setattr(whatsapp, "wait_until_sent", lambda message_sid: sent.append(("waited", None)))
    monkeypatch.setattr(whatsapp, "send_whatsapp_buttons", fake_send_whatsapp_buttons)
    return sent


def test_a_draft_quote_gets_make_final_buttons(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    sent = use_buttons(monkeypatch)

    signed_whatsapp(OWNER, "QUOTE Mr Smith | Boiler service | BS | 85")

    # The PDF first, then the buttons for the new quote, and nothing in the response.
    assert sent == [("pdf", True), ("waited", None), ("HX_DRAFT", "2")]


def test_a_final_quote_gets_make_invoice_buttons(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    sent = use_buttons(monkeypatch)

    signed_whatsapp(OWNER, "FINAL 1")

    assert sent == [("pdf", True), ("waited", None), ("HX_FINAL", "1")]


def test_a_plain_reply_if_buttons_fail(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_buttons(monkeypatch, failing=True)

    signed_whatsapp(OWNER, "FINAL 1")

    # The PDF already went, so the plain reply is just the words.
    words, link = sent_whatsapp[-1]
    assert "quote is finished (Q1)" in words and link is None


def test_quotes_stop_at_the_daily_limit(monkeypatch, tmp_path):
    texted_numbers = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "MAX_QUOTES_PER_DAY", 2)
    for _ in range(2):
        whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE Mr Smith | Boiler | BS | 85")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE Mr Smith | Boiler | BS | 85")

    assert text.startswith("That's 2 quotes today")
    assert database.get_quote(3) is None
    assert texted_numbers == [JAMES]


def use_fake_change(monkeypatch, changed):
    """Make the AI's change return changed, without calling the real AI."""
    monkeypatch.setattr(whatsapp, "change_quote", lambda quote, lines, change: changed)


CHANGED = {
    "customer_name": "Mrs Jones",
    "title": "Bathroom refit",
    "job_code": "BR",
    "total_pence": 130000,
    "lines": ["Remove old suite", "Tile the floor"],
}


def test_change_updates_a_draft(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, CHANGED)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "change 1 price is 1300, add tiling")

    assert text.startswith("Mrs Jones's quote changed (Q1): Bathroom refit, £1,300.00, 2 lines")
    assert link.startswith(f"{settings.PUBLIC_URL}/quotes/1.pdf")
    assert database.get_quote(1).total_pence == 130000
    assert database.get_quote_lines(1) == ["Remove old suite", "Tile the floor"]


def test_tapping_change_asks_what_to_change(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, CHANGED)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE 1")
    assert text == "What needs changing on Mrs Jones's quote (Q1)?"

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "price is 1300")
    assert text.startswith("Mrs Jones's quote changed (Q1)")


def test_changing_a_final_quote_makes_it_a_draft(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, CHANGED)
    database.finish_quote(1, 1)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE 1 price is 1300")

    assert database.get_quote(1).status == "draft"


def test_an_invoiced_quote_cant_change(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, CHANGED)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE 1" + ADDRESS)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE 1 price is 1300")

    assert "can't change" in text
    assert database.get_quote(1).total_pence == 125050


def test_a_change_the_ai_cant_make(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, None)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE 1 make it cheaper")

    assert text.startswith("Sorry, I couldn't make that change")
    assert database.get_quote(1).total_pence == 125050


def test_a_client_cant_change_another_clients_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_fake_change(monkeypatch, CHANGED)
    other_owner = "+447700900790"
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=other_owner,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{other_owner}", "CHANGE 1 price 1300")

    assert text == "There's no quote Q1 for Other Plumbing."
    assert database.get_quote(1).total_pence == 125050


def test_saving_changing_and_listing_prices(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "price Boiler Service 85")
    assert text == "Saved: boiler service, £85.00."
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE boiler service £90")
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE gas safety cert 65")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES")
    assert text == "Your prices:\nboiler service: £90.00\ngas safety cert: £65.00\nMaterials markup: 0%"


def test_deleting_a_price(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE boiler service 85")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE boiler service delete")
    assert text == "Deleted the price for boiler service."
    assert database.get_prices(1) == []

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE boiler service DELETE")
    assert text.startswith("There's no price for boiler service")


def test_a_badly_written_price_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    for message in ["PRICE", "PRICE 85", "PRICE boiler service", "PRICE boiler service abc"]:
        text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", message)
        assert text == whatsapp.PRICE_HELP, message
    assert database.get_prices(1) == []


def test_no_prices_yet(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES")

    assert text.startswith("You haven't saved any prices yet.")


def test_is_new_command():
    assert whatsapp.is_new_command("QUOTE MRS JONES | BATHROOM | BR | 1250") is True
    assert whatsapp.is_new_command("FINAL 6") is True
    assert whatsapp.is_new_command("CHANGE 6 PRICE IS 1300") is True
    assert whatsapp.is_new_command("PRICES") is True
    # Answers that happen to start with a command's word.
    assert whatsapp.is_new_command("CHANGE THE PRICE TO 1300") is False
    assert whatsapp.is_new_command("PRICE IS 1300") is False
    assert whatsapp.is_new_command("FINAL PRICE 1300") is False
    assert whatsapp.is_new_command("12 ELM ROAD") is False


def test_hi_gets_the_menu(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    sent = use_buttons(monkeypatch)
    monkeypatch.setattr(settings, "WHATSAPP_MENU", "HX_MENU")

    signed_whatsapp(OWNER, "Morning")

    # The briefing goes first as its own message, then the buttons.
    assert sent == [("pdf", False), ("waited", None), ("HX_MENU", None)]


def test_without_the_menu_template_hi_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "hello")

    assert text.endswith(whatsapp.HELP_TEXT)


def test_new_quote_from_the_menu_asks_about_the_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    # The list menu's choice, by its ID or just its title.
    for tapped in ["QUOTE", "New quote"]:
        text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", tapped)
        assert text.startswith("Tell me about the job")

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "Mrs Jones | Bathroom refit | BR | 1250"
    )
    assert text.startswith("Quote for Mrs Jones ready to check (Q1)")


def test_every_command_is_in_the_menu_or_marked_as_not():
    # If this fails, a new command needs adding to MENU_CHOICES or NOT_IN_MENU in menu.py.
    in_menu = {command for _, command, _ in menu.MENU_CHOICES}
    assert set(whatsapp.COMMANDS) == in_menu | set(menu.NOT_IN_MENU)


def test_log_a_typed_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "LOG Mrs Jones | 12 Test Road, Liverpool | Leaking radiator"
    )

    assert text == "Job saved: Mrs Jones, Leaking radiator (J1).\nAddress: 12 Test Road, Liverpool"
    job = database.get_job(1)
    assert job.address == "12 Test Road\nLiverpool"
    assert job.status == "logged"


def test_log_a_job_from_the_menu(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job = {
        "customer_name": "Mrs Jones",
        "work": "Leaking radiator",
        "customer_phone": "+447700900123",
        "address": None,
    }
    monkeypatch.setattr(whatsapp, "read_job", lambda details: job)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Log a job")
    assert text.startswith("Tell me about the job")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "mrs jones leaking rad 07700 900123")
    assert text == "Job saved: Mrs Jones, Leaking radiator (J1).\nPhone: +447700900123"


def test_a_job_jack_cant_read_gets_help(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "LOG something")

    assert text == whatsapp.LOG_HELP
    assert database.get_job(1) is None


def test_alerts_needs_on_or_off(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "ALERTS please")

    assert text.startswith("Send ALERTS ON")


def log_test_job(address="12 Test Road\nLiverpool"):
    """Save job 1 for the test client, the way LOG would."""
    return database.save_job(1, "Mrs Jones", "Leaking radiator", address=address)


def test_quote_it_turns_a_job_into_a_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    log_test_job()
    seen = []

    def fake_read_quote(details, typed=None, **kwargs):
        seen.append(typed)
        return {"customer_name": "Someone else", "title": "Radiator", "job_code": "RAD",
                "total_pence": 45000, "lines": ["Fit new radiator"]}

    monkeypatch.setattr(whatsapp, "read_quote", fake_read_quote)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE JOB 1")
    assert text.startswith("What's the price for Mrs Jones's job")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "450, fit new radiator")
    # Quote 2, because use_quote_links already saved quote 1.
    assert text.startswith("Quote for Mrs Jones ready to check (Q2): Radiator, £450.00")
    # Only the tradesperson's answer is used for the price check.
    assert seen == ["450, fit new radiator"]
    assert database.get_quote(2).job_id == 1
    assert database.get_job(1).status == "quoted"


def test_invoicing_a_job_quote_uses_the_jobs_address(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=1)
    database.finish_quote(1, quote_id)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", f"INVOICE {quote_id}")

    assert text.startswith("Invoice INV-0001 saved for Mrs Jones")
    assert database.get_invoice_for_quote(quote_id).customer_address == "12 Test Road\nLiverpool"


def test_a_client_cant_quote_another_clients_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    other_owner = "+447700900790"
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=other_owner,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{other_owner}", "QUOTE JOB 1")

    assert text == "There's no job J1 for Other Plumbing."


def test_a_logged_job_gets_a_quote_it_button(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    sent = use_buttons(monkeypatch)
    monkeypatch.setattr(settings, "WHATSAPP_JOB_BUTTONS", "HX_JOB")

    signed_whatsapp(OWNER, "LOG Mrs Jones | Leaking radiator")

    assert sent == [("HX_JOB", "1")]


def make_invoice(quote_id, days_ago=0):
    """Invoice a final quote for the test client, dated days_ago days back."""
    invoice = database.save_invoice(1, quote_id, "12 Test Road")
    with Session(database.engine) as session:
        row = session.get(database.Invoice, invoice.id)
        row.time = database.now_utc() - timedelta(days=days_ago)
        session.add(row)
        session.commit()
    return invoice.number


def test_who_owes_me_lists_unpaid_invoices_oldest_first(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)  # quote 1, Mrs Jones £1,250.50, 14 days to pay
    database.save_quote(1, "Mr Smith", "Boiler service", "BS", 8500)
    make_invoice(2, days_ago=3)
    make_invoice(1, days_ago=20)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Who owes me")

    assert text.startswith(
        "Who owes you:\n"
        "INV-0002: Mrs Jones, £1,250.50, 6 days overdue\n"
        "INV-0001: Mr Smith, £85.00\n"
        "Total: £1,335.50\n\nTap Send reminders"
    )
    # The example is their own overdue invoice, not a made-up number.
    assert text.endswith("or send REMIND INV-0002 for one.")


def test_nobody_owes_anything(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "OWED")

    assert text.startswith("Nobody owes you anything")


def test_paid_marks_an_invoice_and_its_job(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=1)
    make_invoice(quote_id)
    assert database.get_job(1).status == "invoiced"

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "paid 1")
    assert text == "INV-0001 marked as paid."
    assert database.unpaid_invoices(1) == []
    assert database.get_job(1).status == "paid"

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAID 1")
    assert text == "INV-0001 was already marked as paid."


def test_mark_as_paid_from_the_menu_asks_which(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    make_invoice(1)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Mark as paid")
    assert text.startswith("Who owes you:\nINV-0001: Mrs Jones")
    assert text.endswith("Which invoice has been paid? Send its number or the customer's name.")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "1")
    assert text == "INV-0001 marked as paid."


def test_paid_for_an_invoice_that_isnt_theirs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAID 7")

    assert text == "There's no invoice INV-0007 for Test Plumbing."


MONDAY_9AM = datetime(2026, 11, 9, 9, 0, tzinfo=ZoneInfo("Europe/London"))


def test_book_it_books_a_logged_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK JOB 1")
    assert text.startswith("When's Mrs Jones's job?")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "monday 9am")
    assert text == "Booked: Mrs Jones, Leaking radiator, Mon 9 Nov, 9am."
    assert database.get_job(1).status == "booked"


def test_an_unclear_time_asks_again(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK JOB 1")
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "sometime soon")
    assert "I couldn't tell from that" in text

    # Still waiting for the time, so the next answer books it.
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "monday 9am")
    assert text.startswith("Booked: Mrs Jones")


def test_book_a_new_job_in_one_message(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job = {"customer_name": "Mr Smith", "work": "Boiler service", "customer_phone": None, "address": None}
    monkeypatch.setattr(whatsapp, "read_job", lambda details: job)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK Mr Smith boiler service monday 9am")

    assert text == "Booked: Mr Smith, Boiler service, Mon 9 Nov, 9am."
    assert database.get_job(1).status == "booked"


def test_a_client_cant_book_another_clients_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    other_owner = "+447700900790"
    with Session(database.engine) as session:
        session.add(
            Client(
                business_name="Other Plumbing",
                owner_mobile=other_owner,
                twilio_number="+447700900457",
                text_back_message="Hi",
            )
        )
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{other_owner}", "BOOK JOB 1")

    assert text == "There's no job J1 for Other Plumbing."


def accepted_test_quote(phone="+447700900123"):
    """Save quote Q1 for Mrs Patel, sent to her mobile and accepted, and return its ID."""
    quote_id = database.save_quote(1, "Mrs Patel", "Bathroom refit", "BR", 149750)
    database.finish_quote(1, quote_id)
    database.mark_quote_sent(quote_id, phone)
    database.accept_quote(quote_id)
    return quote_id


def test_book_it_in_from_an_accepted_quote(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    quote_id = accepted_test_quote()
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    # What the Book it in button sends: no need to type the customer in again.
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK Q1")
    assert text.startswith("When's Mrs Patel's job?")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "monday 9am")
    assert text == "Booked: Mrs Patel, Bathroom refit, Mon 9 Nov, 9am."
    job = database.get_job(1)
    # The job has her mobile for the day-before reminder, and is linked to the quote.
    assert job.status == "booked" and job.customer_phone == "+447700900123"
    assert database.get_quote(quote_id).job_id == job.id


def test_book_a_quote_and_its_time_in_one_message(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    accepted_test_quote()
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "book q1 monday 9am")

    assert text == "Booked: Mrs Patel, Bathroom refit, Mon 9 Nov, 9am."


def test_booking_a_quote_from_a_job_uses_that_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 25000, job_id=job_id)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", f"BOOK Q{quote_id} monday 9am")

    assert text == "Booked: Mrs Jones, Leaking radiator, Mon 9 Nov, 9am."
    assert database.get_job(2) is None


def test_book_on_its_own_picks_the_only_accepted_quote(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    accepted_test_quote()

    # What today's Book it in button sends.
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK")

    assert text.startswith("When's Mrs Patel's job?")


def test_book_on_its_own_lists_accepted_quotes_to_pick(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    accepted_test_quote()
    second = database.save_quote(1, "Mr Khan", "New boiler", "BLR", 220000)
    database.finish_quote(1, second)
    database.mark_quote_sent(second, "+447700900124")
    database.accept_quote(second)
    # Already booked, so it isn't offered.
    booked = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 25000, job_id=log_test_job())
    database.accept_quote(booked)
    database.book_job(1, MONDAY_9AM)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK")
    assert text == (
        "Which job do you want to book in?\n1. Mr Khan, New boiler (Q2)\n"
        "2. Mrs Patel, Bathroom refit (Q1)\nReply with its number, or tell me a new job and when."
    )

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "2 monday 9am")
    assert text == "Booked: Mrs Patel, Bathroom refit, Mon 9 Nov, 9am."


def test_book_with_nothing_accepted_asks_for_the_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    # Already invoiced, so the job's been done: nothing to book.
    database.save_invoice(1, accepted_test_quote(), "1 Test Street")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK")

    assert text == "Tell me the job and when: who it's for, the work, and the day and time."


def test_booking_a_quote_that_isnt_theirs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "BOOK Q7")

    assert text == "There's no quote Q7 for Test Plumbing."


def test_week_lists_booked_jobs(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    tomorrow = diary.uk_now(database.now_utc()).date() + timedelta(days=1)
    tomorrow_2pm = datetime(tomorrow.year, tomorrow.month, tomorrow.day, 14, tzinfo=diary.UK)
    database.book_job(1, tomorrow_2pm)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "What's on this week")

    assert text.startswith("Your week:\n")
    assert "  2pm Mrs Jones: Leaking radiator (12 Test Road)" in text


def test_nothing_booked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "WEEK")

    assert text == "Nothing booked for the next 7 days."


def test_markup(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "MARKUP 15%")
    assert text == "Saved: 15% added to materials on your quotes."
    assert database.get_client(1).markup_percent == 15

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "MARKUP lots")
    assert text.startswith("To set your materials markup")


def test_export_sends_the_spreadsheet(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Export my data")

    assert text.startswith("Here's all your data")
    assert link.startswith(f"{settings.PUBLIC_URL}/exports/1.xlsx?expires=")
    response = client.get(path_of(link))
    assert response.status_code == 200
    assert response.headers["content-type"] == export.XLSX
    assert "job photos" not in text

    database.add_job_photo(1, database.save_job(1, "Mrs Jones", "Tap", "+447700900111", "12 Test Road"), b"jpeg")
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "EXPORT")
    assert "Your job photos come with Download my data, in Settings on My page." in text


def test_an_export_link_stops_working_after_an_hour(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    two_hours_ago = database.now_utc() - timedelta(hours=2)
    link = quotes.signed_link("export", 1, two_hours_ago, lasts=export.LINK_LASTS, extension="xlsx")

    assert client.get(path_of(link)).status_code == 403


def test_a_quote_link_cant_open_an_export(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    quote_link = quotes.signed_link("quote", 1, database.now_utc())

    response = client.get(path_of(quote_link).replace("/quotes/1.pdf", "/exports/1.xlsx"))

    assert response.status_code == 403


def add_quote(client_id, name, pence=8500, final=True):
    """Save a quote, maybe make it final, and return its database ID."""
    quote_id = database.save_quote(client_id, name, "Work", "WK", pence)
    if final:
        database.finish_quote(client_id, quote_id)
    return quote_id


def test_each_client_numbers_from_one(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    add_other_client()
    add_quote(1, "Mrs Jones")
    add_quote(1, "Mr Smith")
    database.save_job(1, "Mrs Jones", "Radiator")

    # Client 2's first quote and job are Q1 and J1, whatever client 1 has done.
    their_quote = database.get_quote(add_quote(2, "Their Customer"))
    their_job = database.get_job(database.save_job(2, "Their Customer", "Tap"))

    assert (their_quote.number, their_job.number) == (1, 1)
    assert database.get_quote_by_number(1, 2).customer_name == "Mr Smith"


def test_old_jobs_and_quotes_get_numbers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    for name in ["First", "Second"]:
        add_quote(1, name)
    with Session(database.engine) as session:
        for quote in session.exec(select(database.Quote)).all():
            quote.number = None
            session.add(quote)
        session.commit()

    database.create_tables()

    assert [database.get_quote_by_number(1, n).customer_name for n in (1, 2)] == ["First", "Second"]


def test_invoices_carry_on_from_the_tradespersons_own_numbers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_business_details(
        1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank", invoice_start=244
    )

    first = database.save_invoice(1, add_quote(1, "Mrs Jones"), "12 Test Road")
    second = database.save_invoice(1, add_quote(1, "Mr Smith"), "13 Test Road")

    assert (first.number, second.number) == (244, 245)


def test_labels_can_be_typed(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE q1" + ADDRESS)
    assert text.startswith("Invoice INV-0001 saved")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "paid inv-0001")
    assert text == "INV-0001 marked as paid."


def test_final_and_invoice_by_customer_name(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)  # Q1 is a draft for Mrs Jones
    database.save_business_details(
        1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank"
    )

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "FINAL mrs jones")
    assert text.startswith("Mrs Jones's quote is finished (Q1)")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE jones" + ADDRESS)
    assert text.startswith("Invoice INV-0001 saved for Mrs Jones")


def test_paid_by_customer_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, add_quote(1, "Mrs Jones"), "12 Test Road")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAID Mrs Jones")

    assert text == "INV-0001 marked as paid."


def test_a_name_with_more_than_one_match_asks_which(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, add_quote(1, "Mrs Jones", 8500), "12 Test Road")
    database.save_invoice(1, add_quote(1, "Mrs Jones", 9900), "12 Test Road")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAID jones")

    assert text.startswith("jones has more than one unpaid invoice: INV-0001 (£85.00), INV-0002 (£99.00)")
    assert database.unpaid_invoices(1) != []


def test_a_name_with_no_match(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE mr nobody")

    assert text == "There's no final quote for mr nobody."


def test_jobs_can_be_typed_as_j_numbers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE J1")

    assert text.startswith("What's the price for Mrs Jones's job")


def test_typed_labels_count_as_new_commands():
    assert whatsapp.is_new_command("FINAL Q6") is True
    assert whatsapp.is_new_command("PAID INV-0244") is True
    # A name could be part of an answer, like "final price 1300".
    assert whatsapp.is_new_command("FINAL PRICE 1300") is False


def test_done_marks_a_job_finished_and_offers_an_invoice(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WHATSAPP_INVOICE_BUTTONS", "HX_INVOICE")
    sent = use_buttons(monkeypatch)
    log_test_job()
    database.finish_quote(1, database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=1))

    signed_whatsapp(OWNER, "DONE J1")

    job = database.get_job(1)
    assert job.status == "done" and job.done_at is not None
    # Just the Make invoice button, for quote Q2 (Q1 came from use_final_quote).
    assert sent == [("HX_INVOICE", "2")]


def test_done_offers_an_invoice_for_a_quote_made_without_the_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WHATSAPP_INVOICE_BUTTONS", "HX_INVOICE")
    sent = use_buttons(monkeypatch)
    log_test_job()
    # Made with QUOTE, so it isn't linked to J1.
    quote_id = database.save_quote(1, "mrs jones", "Radiator", "RAD", 45000)
    database.finish_quote(1, quote_id)

    signed_whatsapp(OWNER, "DONE J1")

    assert sent == [("HX_INVOICE", "1")]
    assert database.get_quote(quote_id).job_id == 1


def test_done_without_the_button_says_how_to_invoice(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    database.finish_quote(1, database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=1))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "DONE J1")

    assert text.endswith("Nice one. Send INVOICE Q1 to bill Mrs Jones for it.")
    assert buttons is None


def test_done_says_if_the_quote_is_still_a_draft(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "DONE J1")

    assert text.endswith("Their quote isn't finished yet. Send FINAL Q1, then you can invoice it.")
    assert database.get_quote(1).job_id is None


def test_done_doesnt_offer_a_quote_thats_already_invoiced(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000)
    database.finish_quote(1, quote_id)
    database.save_business_details(1, legal_name="Test", address="1 Test Street", ref_letters="TP", bank_details="Bank")
    database.save_invoice(1, quote_id, "12 Test Road")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "DONE J1")

    assert text == "Done: Mrs Jones, Leaking radiator. Nice one."


def test_done_by_customer_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "done mrs jones")

    assert text == "Done: Mrs Jones, Leaking radiator. Nice one."


def test_tapping_job_done_asks_which(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Job done")
    assert text.startswith("Which job's done?")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "J1")
    assert text.startswith("Done: Mrs Jones")


def test_a_paid_job_stays_paid_when_marked_done(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=job_id)
    database.save_invoice(1, quote_id, "12 Test Road")
    database.mark_paid(1, 1)

    database.mark_job_done(job_id)

    assert database.get_job(job_id).status == "paid"


THURSDAY_2PM = datetime(2026, 11, 12, 14, 0, tzinfo=ZoneInfo("Europe/London"))


def test_move_a_job_by_number(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = log_test_job()
    database.book_job(job_id, MONDAY_9AM)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (THURSDAY_2PM, None))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "MOVE J1 thursday 2pm")

    assert text == "Moved: Mrs Jones, Leaking radiator, Thu 12 Nov, 2pm."


def test_move_a_job_by_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.book_job(log_test_job(), MONDAY_9AM)
    heard = []

    def fake_read_booking(message, now_uk):
        heard.append(message)
        return THURSDAY_2PM, None

    monkeypatch.setattr(whatsapp, "read_booking", fake_read_booking)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "move mrs jones to thursday 2pm")

    assert text.startswith("Moved: Mrs Jones")
    # Only the time goes to the AI, not the name.
    assert heard == ["thursday 2pm"]


def test_cancel_takes_a_job_out_of_the_diary(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = log_test_job()
    database.book_job(job_id, datetime.now(ZoneInfo("Europe/London")) + timedelta(days=1))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CANCEL J1")

    assert text.startswith("Cancelled: Mrs Jones")
    assert database.get_job(job_id).status == "cancelled"
    assert database.booked_jobs(1, database.now_utc()) == []


def test_undo_puts_back_a_cancelled_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = log_test_job()
    database.book_job(job_id, MONDAY_9AM)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CANCEL J1")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "undo")

    assert text == "Undone: cancelling Mrs Jones's job."
    assert database.get_job(job_id).status == "booked"


def test_undo_a_payment_and_its_job(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    job_id = log_test_job()
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=job_id)
    database.save_invoice(1, quote_id, "12 Test Road")
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAID INV-0001")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")

    assert text == "Undone: INV-0001 marked as paid."
    assert database.unpaid_invoices(1) != []
    assert database.get_job(job_id).status == "invoiced"


def test_undo_a_change_to_a_quote(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    database.update_quote(1, "Mrs Jones", "Bathroom refit", "BR", 125050, ["Fit basin"])
    use_fake_change(monkeypatch, CHANGED)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE Q1 price is 1300")

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")

    assert database.get_quote(1).total_pence == 125050
    assert database.get_quote_lines(1) == ["Fit basin"]


def test_undo_only_works_once(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "DONE J1")
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")

    assert text.startswith("There's nothing to undo")


def test_an_old_change_cant_be_undone(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "DONE J1")
    with Session(database.engine) as session:
        step = session.exec(select(database.UndoStep)).first()
        step.time = database.now_utc() - timedelta(hours=25)
        session.add(step)
        session.commit()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")

    assert text.startswith("There's nothing to undo")
    assert database.get_job(1).status == "done"


def use_sms_log(monkeypatch):
    """Keep every text "sent" as (to, body), on top of use_fakes."""
    sent = []

    def fake_send_sms(to, body, from_number):
        assert from_number == OUR_NUMBER  # always from the tradesperson's own number
        sent.append((to, body))

    monkeypatch.setattr(alerts, "send_sms", fake_send_sms)
    return sent


def final_job_quote(phone="+447700900123"):
    """Save a job with a mobile, and a final quote for it. Return the quote's ID."""
    job_id = database.save_job(1, "Mrs Jones", "Leaking radiator", customer_phone=phone)
    quote_id = database.save_quote(1, "Mrs Jones", "Radiator", "RAD", 45000, job_id=job_id)
    database.finish_quote(1, quote_id)
    return quote_id


def test_send_texts_the_quote_link_to_the_customer(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    quote_id = final_job_quote()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND Q2")

    assert text.startswith("Sent Mrs Jones their quote (+447700900123)")
    [(to, body)] = texts
    assert to == "+447700900123"
    assert f"{settings.PUBLIC_URL}/q/{quote_id}?expires=" in body
    assert database.get_quote(quote_id).sent_at is not None


def test_send_asks_for_a_mobile_when_there_isnt_one(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    database.finish_quote(1, 1)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND Q1")
    assert text == "What's Mrs Jones's mobile number? Type it or share their contact, and I'll text them the quote."

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "0151 496 0000")
    assert text.startswith("That doesn't look like a UK mobile")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "07700 900456")
    assert text.startswith("Sent Mrs Jones their quote (+447700900456)")
    assert [to for to, body in texts] == ["+447700900456"]


# A contact shared from an iPhone, as WhatsApp sends it: a landline and a mobile.
CONTACT_CARD = (
    b"BEGIN:VCARD\r\nVERSION:3.0\r\nN:Jones;Mrs;;;\r\nFN:Mrs Jones\r\n"
    b"TEL;type=HOME:0151 496 0000\r\nitem1.TEL;type=CELL;waid=447700900456:+44 7700 900456\r\nEND:VCARD\r\n"
)


def test_mobile_from_a_contact_card():
    assert whatsapp.mobile_from_card(CONTACT_CARD) == "+447700900456"
    assert whatsapp.mobile_from_card(b"BEGIN:VCARD\nTEL:0151 496 0000\nEND:VCARD") is None
    assert whatsapp.mobile_from_card(None) is None


def test_a_shared_contact_answers_whats_their_mobile(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    database.finish_quote(1, 1)
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: CONTACT_CARD)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND Q1")

    card = [("https://api.twilio.com/card", "text/vcard")]
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", card)

    assert text.startswith("Sent Mrs Jones their quote (+447700900456)")
    assert [to for to, body in texts] == ["+447700900456"]


def test_a_contact_with_no_mobile_or_nothing_asked(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    card = [("https://api.twilio.com/card", "text/vcard")]

    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: b"TEL:0151 496 0000")
    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", card).text == whatsapp.CARD_NO_MOBILE

    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: CONTACT_CARD)
    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", card).text == whatsapp.CARD_NOT_ASKED


def test_quotes_lists_open_quotes_by_what_to_do_next(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    database.mark_quote_sent(final_job_quote(), "+447700900123")
    ready = database.save_quote(1, "Mr Khan", "New boiler", "BLR", 220000)
    database.finish_quote(1, ready)
    accepted = database.save_quote(1, "Mrs Patel", "Shower", "SHW", 60000)
    database.accept_quote(accepted)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "quotes")

    assert text == (
        "Your open quotes:\n\nDrafts to check (FINAL):\nQ1 Mrs Jones, Bathroom refit, £1,250.50\n"
        "\nReady to send (SEND):\nQ3 Mr Khan, New boiler, £2,200.00\n"
        "\nWaiting for a reply (NUDGE):\nQ2 Mrs Jones, Radiator, £450.00\n"
        "\nSend the word and the number, like SEND Q3."
    )


def test_send_quote_offers_the_quotes_ready_to_send(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    final_job_quote()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "send quote")
    assert text == "Which quote shall I text to the customer?\n1. Q2 Mrs Jones, Radiator, £450.00\nReply with its number."
    # Nothing goes to a customer until the trade picks.
    assert texts == []

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "1")
    assert text.startswith("Sent Mrs Jones their quote (+447700900123)")


def test_send_with_nothing_ready(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND")

    assert text == "No quotes are ready to send. Send QUOTES to see your drafts."


def test_a_draft_cant_be_sent(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND Q1")

    assert text.startswith("Mrs Jones's quote isn't finished yet")


def test_no_text_to_a_customer_who_said_stop(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    final_job_quote()
    database.opt_out(1, "+447700900123")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND Q2")

    assert "replied STOP" in text
    assert texts == []


def overdue_invoice(name="Mrs Jones", phone="+447700900123", days_ago=20):
    """Save a final job quote and an invoice dated days_ago days back. Return the invoice number."""
    job_id = database.save_job(1, name, "Radiator", customer_phone=phone)
    quote_id = database.save_quote(1, name, "Radiator", "RAD", 45000, job_id=job_id)
    database.finish_quote(1, quote_id)
    return make_invoice(quote_id, days_ago=days_ago)


def test_remind_texts_overdue_customers(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice()
    overdue_invoice("Mr Smith", "+447700900456", days_ago=3)  # not due yet

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND")

    assert text == "Reminders sent to Mrs Jones (INV-0001)."
    [(to, body)] = texts
    assert to == "+447700900123"
    assert "invoice INV-0001 for £450.00 is now due" in body
    assert f"{settings.PUBLIC_URL}/invoices/" in body


def test_a_customer_isnt_reminded_twice_in_a_week(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice()
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND mrs jones")

    assert "Mrs Jones (INV-0001): reminded in the last week" in text
    assert len(texts) == 1


def test_reminders_skip_no_mobile_and_stop(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice("Mrs Jones", phone=None)
    overdue_invoice("Mr Smith", "+447700900456")
    database.opt_out(1, "+447700900456")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND")

    assert "Mrs Jones (INV-0001): no mobile saved" in text
    assert "Mr Smith (INV-0002): replied STOP" in text
    assert texts == []


def test_who_owes_me_offers_reminders_only_when_something_is_overdue(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "WHATSAPP_OWED_BUTTONS", "HX_OWED")
    overdue_invoice(days_ago=3)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "OWED")
    assert buttons is None

    overdue_invoice("Mr Smith", "+447700900456", days_ago=20)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "OWED")
    assert buttons == ("HX_OWED", {})


PHOTO = [("https://api.twilio.com/media/ME1", "image/jpeg")]


def test_a_photo_with_a_command_goes_to_the_ai(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    seen = []

    def fake_read_quote(details, **kwargs):
        seen.append(ai.current_photos.get())
        return None

    monkeypatch.setattr(whatsapp, "read_quote", fake_read_quote)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE mrs jones bathroom 1250", PHOTO)

    assert seen == [(("image/jpeg", b"photo-bytes"),)]


def test_a_photo_on_its_own_gets_asked_what_to_do(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", PHOTO)

    assert text.startswith("Got 1 photo. What is it? Reply:\nPRICES")


def test_a_voice_note_without_the_service_gets_a_polite_no(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", [("https://x/ME2", "audio/ogg")])

    assert text == whatsapp.VOICE_NOT_YET


def test_other_files_get_a_polite_no(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", [("https://x/ME3", "application/pdf")])

    assert text == whatsapp.OTHER_FILES


def test_photos_arrive_through_the_webhook(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    form = {"From": f"whatsapp:{OWNER}", "To": f"whatsapp:{OUR_NUMBER}", "Body": "",
            "NumMedia": "1", "MediaUrl0": "https://api.twilio.com/media/ME1", "MediaContentType0": "image/jpeg"}
    signature = RequestValidator(settings.TWILIO_AUTH_TOKEN).compute_signature(settings.PUBLIC_URL + "/whatsapp", form)

    client.post("/whatsapp", data=form, headers={"X-Twilio-Signature": signature})

    assert sent_whatsapp[-1][0].startswith("Got 1 photo")


VOICE = [("https://api.twilio.com/media/ME9", "audio/ogg; codecs=opus")]


def hear(monkeypatch, words):
    """Make every voice note sound like these words."""
    monkeypatch.setattr(whatsapp, "transcribe", lambda audio, kind: words)


def test_a_voice_note_is_handled_like_typing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    hear(monkeypatch, "Hi Jack, can you log Mrs Jones | Leaking radiator")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", VOICE)

    assert text == (
        'I heard: "Hi Jack, can you log Mrs Jones | Leaking radiator"\n\n'
        "Job saved: Mrs Jones, Leaking radiator (J1)."
    )


def test_a_voice_note_without_a_command_says_how_to_start(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    hear(monkeypatch, "Mrs Jones rang about her boiler")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", VOICE)

    assert text.startswith('I heard: "Mrs Jones rang about her boiler"\n\nSorry, I didn\'t catch that')


def test_a_voice_note_that_cant_be_heard(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", VOICE)

    assert text == whatsapp.VOICE_NOT_YET


def test_a_menu_button_opens_its_group(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    sent = use_buttons(monkeypatch)
    monkeypatch.setattr(settings, "WHATSAPP_JOBS_MENU", "HX_JOBS")

    signed_whatsapp(OWNER, body="Jobs", button="MENU JOBS")

    assert sent == [("HX_JOBS", None)]


def test_a_group_title_typed_or_tapped_works_too(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "money")

    # No template set up, so the plain-text version of the Money menu.
    assert text == "Money:\nOWED: Unpaid invoices, oldest first\nPAID: Record a payment\nQUOTES: Drafts, ready to send, and waiting\nINVOICE: From a final quote\nRECEIPT: Save a receipt for your tax records"


def test_the_briefing_shows_today_and_whats_owed(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_owner_name(1, "Dave")
    job_id = log_test_job()
    now = diary.uk_now(database.now_utc())
    database.book_job(job_id, datetime(now.year, now.month, now.day, 23, 0, tzinfo=diary.UK))
    database.save_invoice(1, add_quote(1, "Mr Smith"), "12 Test Road")

    text = whatsapp.briefing(database.get_client(1))

    assert text.splitlines()[0] in ("Morning Dave.", "Afternoon Dave.", "Evening Dave.")
    assert "11pm Mrs Jones: Leaking radiator (12 Test Road)" in text
    assert "£85.00 owed to you." in text


def route_as(monkeypatch, command, details):
    """Make the AI read every plain message as this command."""
    monkeypatch.setattr(whatsapp, "route_message", lambda message: (command, details))


def test_a_plain_message_runs_the_command_it_means(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, add_quote(1, "Mrs Jones"), "12 Test Road")
    route_as(monkeypatch, "PAID", "Mrs Jones")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "mrs jones has paid")

    assert text == "INV-0001 marked as paid. (I read that as PAID Mrs Jones. Send UNDO if I got it wrong.)"


def test_texting_customers_from_a_plain_message_checks_first(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    final_job_quote()
    route_as(monkeypatch, "SEND", "Q2")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "can you text mrs jones her quote")
    assert text == "Just to check, you'd like me to do: SEND Q2? Reply YES and I'll do it."
    assert texts == []

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "yes")
    assert text.startswith("Sent Mrs Jones their quote")


def test_saying_no_to_the_check(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    final_job_quote()
    route_as(monkeypatch, "SEND", "Q2")
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "can you text mrs jones her quote")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "no wait")

    assert text == "OK, I won't."
    assert texts == []


def test_greetings_dont_use_the_ai(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    def must_not_run(message):
        raise AssertionError("asked the AI about a greeting")

    monkeypatch.setattr(whatsapp, "route_message", must_not_run)

    for greeting in ["morning", "Good morning Jack!", "hiya", "cheers"]:
        whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", greeting)


def test_a_command_followed_by_a_name_and_more_words(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_sms_log(monkeypatch)
    final_job_quote()

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "send mrs jones her quote")

    assert text.startswith("Sent Mrs Jones their quote")


def test_starter_clients_only_get_missed_calls(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "starter")

    def no_ai(message):
        raise AssertionError("Starter clients must never reach the AI")

    monkeypatch.setattr(whatsapp, "route_message", no_ai)

    for message in ["hi", "LOG Mrs Jones | Leaking radiator", "who owes me", "MENU JOBS"]:
        text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", message)
        assert text == whatsapp.STARTER_TEXT, message
    assert database.everything_for(1)["jobs"] == []


def test_starter_clients_can_still_switch_alerts(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.set_plan(1, "starter")

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "alerts on")

    assert text.startswith("Done. Missed-call alerts will come here.")
    assert database.whatsapp_alerts_on(1)


def test_a_typed_list_of_prices_is_saved_in_one_go(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "PRICES\nBoiler service 85\nDay rate: £250\ncall out charge\nRadiator valve - 12.50")

    assert database.get_prices(1) == [("boiler service", 8500), ("day rate", 25000), ("radiator valve", 1250)]
    assert text.startswith("Saved 3 prices:")
    assert text.endswith("These need a price at the end, like boiler service 85:\ncall out charge")


def test_price_with_several_lines_saves_a_list_too(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICE\ntap 10\nvalve 5")

    assert database.get_prices(1) == [("tap", 1000), ("valve", 500)]


def test_a_photo_of_prices_is_only_saved_after_yes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_price_list", lambda: [("boiler service", 8500), ("copper pipe 15mm", 450)])

    text, link, buttons = whatsapp.whatsapp_reply(
        f"whatsapp:{OWNER}", "PRICES", [("https://api.twilio.com/media/ME1", "image/jpeg")])

    assert "I read 2 prices from your photo:\nboiler service: £85.00\ncopper pipe 15mm: £4.50" in text
    assert "Reply YES" in text
    assert database.get_prices(1) == []

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "yes")

    assert text.startswith("Saved 2 prices:")
    assert database.get_prices(1) == [("boiler service", 8500), ("copper pipe 15mm", 450)]


def test_saying_no_to_a_photo_list_saves_nothing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_price_list", lambda: [("boiler service", 8500)])
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES", [("https://api.twilio.com/media/ME1", "image/jpeg")])

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "no")

    assert text == "OK, I won't."
    assert database.get_prices(1) == []


def test_a_photo_with_no_prices_or_a_failed_read_says_so(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    photo = [("https://api.twilio.com/media/ME1", "image/jpeg")]

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES", photo)
    assert text.startswith("Sorry, I couldn't read that photo")

    monkeypatch.setattr(whatsapp, "read_price_list", lambda: [])
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES", photo)
    assert text.startswith("I couldn't find any clear prices")


def test_a_quote_keeps_its_parts_until_it_is_changed_and_undo_brings_them_back(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    parts = [{"item": "day rate", "quantity": "3", "unit_pence": 25000, "pence": 75000}]
    quote_id = database.save_quote(1, "Mrs Jones", "Bathroom", "BR", 75000, ["Fit basin"], breakdown=parts)
    assert database.quote_breakdown(database.get_quote(quote_id)) == parts

    monkeypatch.setattr(whatsapp, "change_quote", lambda quote, lines, change: {
        "customer_name": "Mrs Jones", "title": "Bathroom", "job_code": "BR", "total_pence": 80000,
        "lines": ["Fit basin"], "breakdown": []})
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CHANGE Q1 price is 800")
    assert database.get_quote(quote_id).breakdown == ""

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "UNDO")
    assert database.quote_breakdown(database.get_quote(quote_id)) == parts


INVOICE_PHOTO = [("https://api.twilio.com/media/ME1", "image/jpeg")]
READ_FROM_INVOICE = {
    "legal_name": "Test Person t/a Test Plumbing", "address": "1 Test Street\nLiverpool",
    "bank_details": "Test Bank\nSort code 00-00-00\nAccount 12345678", "contact": "07700 900123",
    "payment_days": 7, "invoice_number": 243,
}


def test_setup_reads_details_off_an_invoice_and_saves_them_after_yes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: dict(READ_FROM_INVOICE))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP", INVOICE_PHOTO)

    assert "Name: Test Person t/a Test Plumbing" in text
    assert "Bank: Test Bank, Sort code 00-00-00, Account 12345678" in text
    assert "Your next invoice: INV-0244" in text and "especially the bank details" in text
    assert database.get_business_details(1) is None

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "yes")

    details = database.get_business_details(1)
    assert text.startswith("Saved. Your next invoice will be INV-0244.")
    assert (details.invoice_start, details.payment_days, details.ref_letters) == (244, 7, "TP")


def test_saying_no_to_setup_saves_nothing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: dict(READ_FROM_INVOICE))
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP", INVOICE_PHOTO)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "no thanks")

    assert text == "OK, nothing's changed."
    assert database.get_business_details(1) is None


def test_setup_keeps_details_it_couldnt_read(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_business_details(1, legal_name="Old Name", address="1 Old Street", ref_letters="OLD",
                                   bank_details="Old Bank", contact="old@example.com", review_link="https://g.page/r/x")
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: {"legal_name": "New Name", "invoice_number": 99})

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP", INVOICE_PHOTO)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "YES")

    details = database.get_business_details(1)
    assert (details.legal_name, details.bank_details, details.contact) == ("New Name", "Old Bank", "old@example.com")
    assert (details.ref_letters, details.review_link, details.invoice_start) == ("OLD", "https://g.page/r/x", 100)


def test_setup_that_changes_bank_details_warns_the_owner_and_james(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    database.save_business_details(1, legal_name="Old Name", address="1 Old Street", ref_letters="TP",
                                   bank_details="Old Bank")
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: dict(READ_FROM_INVOICE))

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP", INVOICE_PHOTO)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "YES")

    assert texted == [OWNER, JAMES]


def test_setup_says_what_it_couldnt_read(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "read_invoice_details", lambda: {"legal_name": "Test Person"})

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP", INVOICE_PHOTO)

    assert text.startswith("I couldn't read your address or your bank details from that photo.")
    assert database.get_business_details(1) is None


def test_setup_without_a_photo_explains_how(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SETUP")

    assert text == whatsapp.SETUP_HELP


def test_reference_letters_from_a_business_name():
    assert whatsapp.ref_letters_for("Test Plumbing") == "TP"
    assert whatsapp.ref_letters_for("Test & Sons Plumbing and Heating Ltd") == "TSPA"
    assert whatsapp.ref_letters_for("Testplumb") == "TE"


def test_an_address_typed_on_one_line_is_tidied_for_the_invoice(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "INVOICE Q1")
    assert "Send it however you like" in text

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "12 test road, liverpool l1 0aa")

    assert database.get_invoice_for_quote(1).customer_address == "12 test road\nliverpool\nL1 0AA"


def test_several_photos_then_prices_reads_them_all_together(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    downloaded, seen = [], []
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: downloaded.append(link) or b"photo")
    monkeypatch.setattr(whatsapp, "read_price_list",
                        lambda: seen.append(len(ai.current_photos.get())) or [("radiator valve", 4250)])
    for n in (1, 2, 3):
        whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "", [(f"https://api.twilio.com/media/ME{n}", "image/jpeg")])
    # Held, not downloaded: nothing is fetched until Jack knows what the photos are for.
    assert downloaded == []

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES")

    assert seen == [3]
    assert downloaded == [f"https://api.twilio.com/media/ME{n}" for n in (1, 2, 3)]
    assert "I read 1 price from your photo" in text
    assert database.held_photos(1, database.now_utc()) == []


def test_only_the_last_photo_in_a_batch_replies(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    first = database.hold_photo(1, "https://api.twilio.com/media/ME1", "image/jpeg")
    database.hold_photo(1, "https://api.twilio.com/media/ME2", "image/jpeg")
    client = database.get_client(1)

    # The earlier photo sees a newer one has arrived, so it stays quiet.
    assert whatsapp.held_reply(client, [first]).text == ""
    assert database.held_photos(1, database.now_utc())[-1][0] != first


def test_a_quiet_reply_sends_nothing(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "whatsapp_reply", lambda sender, body="", media=(), forwarded=False: whatsapp.Reply(""))

    whatsapp.answer(f"whatsapp:{OWNER}", "")

    assert sent_whatsapp == []


def test_old_held_photos_are_not_used(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.hold_photo(1, "https://api.twilio.com/media/ME1", "image/jpeg")
    later = database.now_utc() + timedelta(minutes=database.HELD_PHOTO_MINUTES + 1)

    assert database.held_photos(1, later) == []


def test_a_command_with_its_own_photo_ignores_held_ones(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.hold_photo(1, "https://api.twilio.com/media/OLD", "image/jpeg")
    downloaded = []
    monkeypatch.setattr(whatsapp, "download_media", lambda link, max_bytes=None: downloaded.append(link) or b"photo")
    monkeypatch.setattr(whatsapp, "read_price_list", lambda: [])

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PRICES", [("https://api.twilio.com/media/NEW", "image/jpeg")])

    assert downloaded == ["https://api.twilio.com/media/NEW"]


def test_without_the_ai_a_bad_quote_gets_the_exact_format(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp.settings, "ANTHROPIC_API_KEY", None)

    reply = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "QUOTE bathroom about 1250")

    assert reply == whatsapp.Reply(whatsapp.QUOTE_FORMAT_HELP)



# Texting an invoice to the customer.

def test_send_texts_an_invoice_to_the_customer(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    texted = []
    monkeypatch.setattr(whatsapp, "try_send", lambda to, body, from_number: texted.append((to, body)) or True)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "invoice 1" + ADDRESS)

    asked, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND INV-0001")
    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "07700 900123")

    assert asked.startswith("What's Mrs Jones's mobile number?")
    assert text == "Sent invoice INV-0001 to Mrs Jones (+447700900123)."
    to, body = texted[-1]
    assert to == "+447700900123"
    assert body.startswith("Hi Mrs Jones, here's your invoice from Test Plumbing for Bathroom refit, £1,250.50: ")
    assert "/invoices/1.pdf?expires=" in body and "Test Bank" not in body
    assert database.get_invoice_for_quote(1).sent_at is not None
    # The mobile is kept, so payment reminders can reach them too.
    assert database.get_quote(1).customer_phone == "+447700900123"


def test_a_paid_or_missing_invoice_isnt_sent(monkeypatch, tmp_path):
    use_final_quote(monkeypatch, tmp_path)
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "invoice 1" + ADDRESS)
    database.mark_paid(1, 1)

    paid, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND INV-0001")
    missing, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "SEND INV-0009")

    assert paid == "Invoice INV-0001 is already paid, so there's nothing to send."
    assert missing == "There's no invoice INV-0009 for Test Plumbing."


def test_remind_by_name_chases_an_invoice_before_its_due(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice("Mr Smith", "+447700900456", days_ago=3)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Mr Smith")

    assert text == "Reminders sent to Mr Smith (INV-0001)."
    [(to, body)] = texts
    assert to == "+447700900456"
    # Not "now due", since it isn't yet: it says the day it's due by.
    assert "invoice INV-0001 for £450.00 is due by " in body and "now due" not in body


def test_remind_on_its_own_still_only_chases_overdue_invoices(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice("Mr Smith", "+447700900456", days_ago=3)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND")

    assert "Nothing's overdue" in text and "REMIND and their name" in text
    assert texts == []


def test_remind_says_when_a_customer_owes_nothing(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Mr Nobody")

    assert text == "I can't find an unpaid invoice for Mr Nobody. Send OWED to see who owes you."


def test_remind_uses_a_mobile_saved_on_the_customers_page(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice("Mrs Jones", phone=None)
    jones = next(c for c in database.customers_for(1) if c["name"] == "Mrs Jones")
    database.save_customer_details(1, jones["id"], "+447700900789", None)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Mrs Jones")

    assert text == "Reminders sent to Mrs Jones (INV-0001)."
    assert [to for to, body in texts] == ["+447700900789"]


def test_remind_without_a_mobile_says_how_to_add_one(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    use_sms_log(monkeypatch)
    overdue_invoice("Mrs Jones", phone=None)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Mrs Jones")

    assert "Mrs Jones (INV-0001): no mobile saved" in text
    assert "send PAGE, open the customer and fill in Phone and address" in text


def test_nudge_on_an_accepted_invoiced_quote_chases_the_money(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    number = overdue_invoice("Mr Smith", "+447700900456", days_ago=3)
    quote = database.get_invoice_by_number(1, number).quote_id
    database.accept_quote(quote)

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "NUDGE Mr Smith")

    assert text == "Reminders sent to Mr Smith (INV-0001)."
    assert [to for to, body in texts] == ["+447700900456"]


def test_a_plain_chase_message_checks_first_in_plain_words(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "route_message", lambda body: ("REMIND", "Dan Murphy"))

    text, link, buttons = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Dan Murphy hasn't paid")

    assert text == "Just to check, you'd like me to text Dan Murphy a reminder to pay? Reply YES and I'll do it."


def test_call_gives_the_customers_number_to_tap(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    overdue_invoice("Mr Smith", "+447700900456")

    by_number = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CALL Q2").text
    by_name = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "call mr smith").text

    assert by_number == by_name == "Mr Smith: 07700 900456\nTap the number to call them."


def test_call_without_a_number_says_where_to_add_one(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    # Quote 1, Mrs Jones, has no phone anywhere.
    assert "I don't have a number for Mrs Jones" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CALL Q1").text
    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CALL Q99").text == "I can't find Q99."
    assert "like CALL Q12" in whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CALL").text


def test_my_page_link_says_how_long_the_login_lasts(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)

    text = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PAGE").text

    assert "Tap it within 15 minutes and you'll stay logged in for 30 days" in text


def test_phone_changes_a_customers_number(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    overdue_invoice("Dan Murphy", "+447700900456")

    text = whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "PHONE Dan Murphy's new number is 07700 900789").text

    assert text == "Saved: Dan Murphy's number is now 07700 900789."
    dan = next(c for c in database.customers_for(1) if c["name"] == "Dan Murphy")
    assert dan["phone"] == "+447700900789"
    # The new number is used from now on, not the one on the old quote.
    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Dan")
    assert [to for to, body in texts] == ["+447700900789"]
    assert whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "CALL Dan").text.startswith("Dan Murphy: 07700 900789")


def test_phone_says_what_went_wrong(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    database.save_job(1, "Dan Murphy", "Tap")
    database.save_job(1, "Dan Smith", "Boiler")

    def reply(message):
        return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", message).text

    assert reply("PHONE Dan Murphy") == whatsapp.PHONE_HELP
    assert reply("PHONE Dan Murphy 12345 678901") == "That doesn't look like a UK phone number, like 07700 900123."
    assert reply("PHONE Mr Nobody 07700 900123").startswith("I can't find a customer called Mr Nobody")
    assert reply("PHONE Dan 07700 900123") == "Dan could be Dan Smith, Dan Murphy. Send PHONE with their full name."


def test_messages_jack_doesnt_understand_are_kept_without_numbers(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    monkeypatch.setattr(whatsapp, "route_message", lambda body: None)

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "Dan Murphy is on 07700 900123 now")

    [(business, text, time)] = database.misunderstood_messages()
    assert business == "Test Plumbing" and text == "Dan Murphy is on [number] now"


def sent_overdue_invoice(name, phone, days_ago):
    """An overdue invoice that's been sent to the customer. Return its number."""
    number = overdue_invoice(name, phone, days_ago=days_ago)
    database.mark_invoice_sent(database.get_invoice_by_number(1, number).id, phone)
    return number


def test_jack_chases_a_week_overdue_invoice_once_when_turned_on(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    monkeypatch.setattr(whatsapp, "daytime", lambda now: True)
    database.set_plan(1, "plus")
    sent_overdue_invoice("Mrs Jones", "+447700900123", days_ago=14 + 8)  # a week overdue
    sent_overdue_invoice("Mr Smith", "+447700900456", days_ago=14 + 3)  # only 3 days overdue

    whatsapp.chase_overdue_invoices()
    assert texts == []  # off until the owner turns it on

    database.set_switch(1, "chasing", True)
    whatsapp.chase_overdue_invoices()
    whatsapp.chase_overdue_invoices()

    assert [to for to, body in texts] == ["+447700900123"]


def test_jack_doesnt_chase_on_pro_at_night_or_after_a_reminder(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    database.set_switch(1, "chasing", True)
    sent_overdue_invoice("Mrs Jones", "+447700900123", days_ago=30)

    monkeypatch.setattr(whatsapp, "daytime", lambda now: True)
    whatsapp.chase_overdue_invoices()  # Pro, not Pro Plus
    database.set_plan(1, "plus")
    monkeypatch.setattr(whatsapp, "daytime", lambda now: False)
    whatsapp.chase_overdue_invoices()  # night time
    assert texts == []

    whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", "REMIND Mrs Jones")  # the owner chased it already
    monkeypatch.setattr(whatsapp, "daytime", lambda now: True)
    whatsapp.chase_overdue_invoices()
    assert len(texts) == 1


def jack_says(message):
    return whatsapp.whatsapp_reply(f"whatsapp:{OWNER}", message).text


def test_call_finds_a_customer_who_only_has_a_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Emma Walsh", "Boiler service", "07700 900321", None)
    database.save_job(1, "Jack Copeland", "Leaking washing machine", None, None)

    # No quote yet, but the job is enough: the bug was CALL only looking at quotes.
    assert "07700 900321" in jack_says("CALL Emma")
    assert "PHONE Jack Copeland 07700 900123" in jack_says("CALL Jack Copeland")
    assert jack_says("CALL Emma Walsch").startswith("I can't find Emma Walsch. Did you mean Emma Walsh?")


def test_address_changes_a_customers_address(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Jack Copeland", "Leaking washing machine", None, None)

    text = jack_says("ADDRESS Jack Copeland 11 whitefield lane, Kirkby")
    assert text == "Saved: Jack Copeland's address is now 11 whitefield lane, Kirkby."
    # The other ways of saying it work too, and the open job gets the new address for Directions.
    assert "now 12 Test Road" in jack_says("ADDRESS jack copeland's new address is 12 Test Road")
    assert "now 14 Test Road" in jack_says("ADDRESS Jack: 14 Test Road")
    assert database.customers_for(1)[0]["address"] == "14 Test Road"
    assert "ADDRESS Dan Murphy" in jack_says("Address")
    assert "can't find a customer called Nobody" in jack_says("ADDRESS Nobody: 1 Test Road")


def test_a_customers_name_on_its_own_gets_their_details(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Jack Copeland", "Leaking washing machine", "07700 900322", "11 Test Lane")

    card = jack_says("Jack Copeland")
    assert card.startswith("Jack Copeland\nPhone: 07700 900322\nAddress: 11 Test Lane\n1 job")
    assert jack_says("copeland").startswith("Jack Copeland\n")
    assert "Jack Copeland: 07700 900322" in jack_says("Customers")
    assert jack_says("CUSTOMERS Jack").startswith("Jack Copeland\n")


def test_customers_with_none_yet(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)

    assert "don't have any customers yet" in jack_says("Customers")


def test_booking_without_the_work_asks_what_the_job_is(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Emma Walsh", whatsapp.NO_WORK, None, None)
    monkeypatch.setattr(whatsapp, "read_booking", lambda answer, now: (whatsapp.now_utc(), None))

    text = whatsapp.book_from_answer(database.get_client(1), job_id, "23rd December").text
    assert "What's the job for Emma Walsh?" in text
    # The next message is the answer, saved as the work with a capital letter.
    assert jack_says("boiler service").startswith("Got it: Emma Walsh, Boiler service")
    assert database.get_job(job_id).work == "Boiler service"


def test_job_changes_what_a_job_is(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    job_id = database.save_job(1, "Emma Walsh", whatsapp.NO_WORK, None, None)
    number = database.get_job(job_id).number

    assert "Boiler service" in jack_says("JOB Emma Walsh: boiler service")
    assert "Leaking tap" in jack_says(f"JOB J{number} leaking tap")
    assert database.get_job(job_id).work == "Leaking tap"
    assert "Powerflush" in whatsapp.job_reply(database.get_client(1), "Emma's job is a powerflush").text
    assert "can't find a customer called Nobody" in jack_says("JOB Nobody: tap")


def test_job_4_is_done_is_not_read_as_the_job_command(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    route_as(monkeypatch, "WEEK", "")

    # It goes to the AI, which here is faked to say WEEK: what matters is JOB didn't grab it.
    assert jack_says("job 4 is done").startswith("Nothing booked")


def test_note_adds_to_a_customers_notes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Jack Copeland", "Leaking washing machine", None, None)

    assert jack_says("NOTE Jack Copeland: key under the mat").startswith("Noted for Jack Copeland: key under the mat")
    jack_says("NOTE for jack copeland: dog in the garden")
    # Both kept, the older one first, and shown on the customer's details.
    assert database.customers_for(1)[0]["notes"] == "key under the mat\ndog in the garden"
    assert "Notes: key under the mat / dog in the garden" in jack_says("Jack Copeland")
    assert "NOTE Jack Copeland: key under the mat" in jack_says("NOTE")


def test_week_can_show_just_one_day(monkeypatch, tmp_path):
    from datetime import date
    today = date(2026, 12, 14)  # a Monday
    assert whatsapp.day_from_words("what have i got tomorrow", today) == date(2026, 12, 15)
    assert whatsapp.day_from_words("anything on thurs", today) == date(2026, 12, 17)
    assert whatsapp.day_from_words("monday", today) == today
    assert whatsapp.day_from_words("this week", today) is None

    use_fakes(monkeypatch, tmp_path)
    assert jack_says("Tomorrow?") == "Nothing booked tomorrow."


def test_her_means_the_last_customer_talked_about(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Emma Walsh", "Boiler service", "07700 900321", None)
    seen = []
    monkeypatch.setattr(whatsapp, "route_message", lambda message: seen.append(message) or ("CALL", "Emma Walsh"))

    jack_says("Emma Walsh")
    jack_says("whats her number")
    assert "her, him, his or their means Emma Walsh" in seen[-1]
    # A message with no "her" or "him" goes to the AI as it was typed.
    jack_says("whats the number")
    assert seen[-1] == "whats the number"


def test_note_and_address_work_with_just_a_first_name(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Jack Copeland", "Leaking washing machine", None, None)

    # From the 14 Dec log: "Note for Jack the key is under the mat" got the help text.
    assert jack_says("Note for Jack the key is under the mat").startswith("Noted for Jack Copeland: the key is under the mat")
    assert "now 11 Test Lane" in jack_says("ADDRESS Jack 11 Test Lane")


def log_as(monkeypatch, name, phone, address):
    """Make LOG read the next message as a job for this customer, without the AI."""
    job = {"customer_name": name, "work": "Leaking tap", "customer_phone": phone, "address": address}
    monkeypatch.setattr(whatsapp, "parse_job", lambda details: dict(job))


def test_a_second_customer_with_the_same_name_is_asked_about(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", "12 Test Road\nKirkby")
    log_as(monkeypatch, "Mrs Jones", "+447700900222", "4 Other Street\nBootle\nL20 1AA")

    text = jack_says("LOG Mrs Jones, leaking tap, 4 Other Street, Bootle")
    assert "You already have someone called Mrs Jones at 12 Test Road. Is this the same person?" in text

    # NEW keeps them apart, named by their town, so texts can't go to the wrong one.
    assert jack_says("new").startswith("Saved as a new customer: Mrs Jones (Bootle).")
    names = sorted(customer["name"] for customer in database.customers_for(1))
    assert names == ["Mrs Jones", "Mrs Jones (Bootle)"]
    assert "Mrs Jones could be" in jack_says("CALL Mrs Jones")
    assert "07700 900222" in jack_says("CALL Mrs Jones (Bootle)")


def test_yes_means_the_same_customer_with_new_details(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", "12 Test Road")
    log_as(monkeypatch, "Mrs Jones", "+447700900222", None)

    jack_says("LOG Mrs Jones, leaking tap, 07700 900222")
    assert jack_says("yes") == "OK, same Mrs Jones. I've updated their details."
    (customer,) = database.customers_for(1)
    assert customer["phone"] == "+447700900222" and customer["address"] == "12 Test Road"


def test_the_same_details_or_none_are_not_a_clash(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", "12 Test Road")

    log_as(monkeypatch, "Mrs Jones", "07700 900111", "12 test road")
    assert "already have" not in jack_says("LOG Mrs Jones, leaking tap")
    log_as(monkeypatch, "Mrs Jones", None, None)
    assert "already have" not in jack_says("LOG Mrs Jones, leaking tap")


def test_a_second_name_with_no_address_gets_a_number(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", None)
    assert whatsapp.distinct_name(1, "Mrs Jones", None) == "Mrs Jones (2)"
    assert whatsapp.distinct_name(1, "Mrs Jones", "L20 1AA") == "Mrs Jones (2)"


def test_sending_a_quote_to_a_new_number_for_a_known_name_asks_first(monkeypatch, tmp_path):
    texted = use_fakes(monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "QUOTE_LINK_SECRET", "test-secret")
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", None)
    quote_id = add_quote(1, "Mrs Jones")
    number = database.get_quote(quote_id).number
    # Her saved number wins for SEND, so make this quote one with no number yet.
    monkeypatch.setattr(whatsapp, "customer_mobile", lambda quote: None)

    jack_says(f"SEND Q{number}")
    assert "You already have someone called Mrs Jones on 07700 900111" in jack_says("07700 900222")
    assert texted == []

    jack_says("new")
    assert texted == ["+447700900222"]
    assert database.get_quote(quote_id).customer_name == "Mrs Jones (2)"
    # The customer's text and page say just "Mrs Jones": the bracket is for the tradesperson.
    assert whatsapp.shown_name("Mrs Jones (2)") == "Mrs Jones"
    assert whatsapp.shown_name("Mrs Jones (Bootle)") == "Mrs Jones"


def test_why_explains_the_last_reply(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    seen = []
    monkeypatch.setattr(whatsapp, "explain_reply",
                        lambda message, reply: seen.append((message, reply)) or "I didn't know who Emma was.")

    jack_says("What's Emma's number")
    assert jack_says("Why?") == "I didn't know who Emma was."
    # The AI saw their message and Jack's answer, and asking again still means the same one.
    assert seen[0][0] == "What's Emma's number" and seen[0][1].startswith("Sorry, I didn")
    jack_says("what do you mean")
    assert seen[1][0] == "What's Emma's number"


def test_why_without_the_ai_still_helps(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    assert "not sure what you're asking about" in jack_says("why")
    jack_says("blah blah")
    assert jack_says("Huh?").startswith('I couldn\'t work out what "blah blah" was asking me to do.')


def test_why_leaves_jacks_question_waiting(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Jones", "Boiler service", "+447700900111", None)
    log_as(monkeypatch, "Mrs Jones", "+447700900222", None)

    jack_says("LOG Mrs Jones, leaking tap")
    jack_says("why?")
    # "why" wasn't taken as the answer: YES still answers "Is this the same person?".
    assert jack_says("yes") == "OK, same Mrs Jones. I've updated their details."


def test_links_in_jacks_reply_are_not_kept(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    jack_says("PAGE")
    client = database.get_client(1)
    assert "[link]" in client.last_reply and "/login/" not in client.last_reply


def test_a_second_customer_can_be_typed_without_brackets(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Emma Walsh", "Boiler service", "+447700900111", None)
    database.save_job(1, "Emma Walsh (2)", "Dripping tap", "+447700900222", None)
    database.save_job(1, "Mrs Jones (Bootle)", "Leaking tap", "+447700900333", None)

    assert whatsapp.with_known_names(1, "Book Emma Walsh 2 Thursday") == "Book Emma Walsh (2) Thursday"
    assert whatsapp.with_known_names(1, "book emma walsh (2)") == "book Emma Walsh (2)"
    assert whatsapp.with_known_names(1, "call mrs jones bootle") == "call Mrs Jones (Bootle)"
    # The first Emma, and a 2 that's part of something else, are left alone.
    assert whatsapp.with_known_names(1, "Emma Walsh 25 Test Road") == "Emma Walsh 25 Test Road"
    assert "07700 900222" in jack_says("CALL Emma Walsh 2")
    assert "could be" in jack_says("CALL Emma Walsh")


def test_the_bracket_is_kept_when_the_ai_drops_it(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Emma Walsh", "Boiler service", "+447700900111", None)
    database.save_job(1, "Emma Walsh (Bootle)", "Dripping tap", "+447700900222", None)
    # The real AI read "Emma Walsh (Bootle)" as Emma Walsh, with Bootle as her address.
    log_as(monkeypatch, "Emma Walsh", None, "Bootle")

    assert "Emma Walsh (Bootle), Leaking tap" in jack_says("LOG Emma Walsh Bootle, leaking tap")


def book_as(monkeypatch, name, work=None, phone=None, address=None):
    """Make the AI read every booking as this customer and work, on Monday at 9am."""
    job = {"customer_name": name, "work": work or whatsapp.NO_WORK, "customer_phone": phone, "address": address}
    monkeypatch.setattr(whatsapp, "read_job", lambda details: dict(job))
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))


def job_count():
    return database.count_jobs_today(1)


def test_booking_a_customer_by_name_books_their_saved_job(monkeypatch, tmp_path):
    for number, name in enumerate(("Mrs Quinn", "mrs quinn", "Quinn")):
        folder = tmp_path / str(number)
        folder.mkdir()
        use_fakes(monkeypatch, folder)
        database.save_job(1, "Mrs Quinn", "Leaking tap")
        book_as(monkeypatch, name)

        assert jack_says(f"book {name} monday 9am") == "Booked: Mrs Quinn, Leaking tap, Mon 9 Nov, 9am."
        assert job_count() == 1


def test_undo_unbooks_the_saved_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Leaking tap")
    book_as(monkeypatch, "Mrs Quinn")
    jack_says("book mrs quinn monday 9am")

    assert jack_says("undo").startswith("Undone")
    assert database.get_job(1).status == "logged"
    assert database.get_job(1).starts_at is None


def test_booking_adds_details_the_saved_job_didnt_have(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", whatsapp.NO_WORK)
    book_as(monkeypatch, "Mrs Quinn", "Leaking tap", MOBILE_CALLER, "3 Test Road")

    assert jack_says("book mrs quinn monday 9am").startswith("Booked: Mrs Quinn, Leaking tap")
    job = database.get_job(1)
    assert (job.customer_phone, job.address, job_count()) == (MOBILE_CALLER, "3 Test Road", 1)


def test_booking_different_work_is_still_a_new_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Leaking tap")

    book_as(monkeypatch, "Mrs Quinn", "Boiler service")
    assert jack_says("book mrs quinn boiler service monday 9am").startswith("Booked: Mrs Quinn, Boiler service")
    assert job_count() == 2
    assert database.get_job(1).status == "logged"

    # The same work in fewer words is the saved job.
    book_as(monkeypatch, "Mrs Quinn", "the tap")
    assert jack_says("book mrs quinn the tap monday 9am").startswith("Booked: Mrs Quinn, Leaking tap")
    assert job_count() == 2


def test_booking_someone_at_a_different_address_doesnt_book_the_saved_job(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Leaking tap", address="3 Test Road")
    book_as(monkeypatch, "Mrs Quinn", address="9 Sample Street")

    assert "Is this the same person?" in jack_says("book mrs quinn at 9 Sample Street monday 9am")
    assert database.get_job(1).status == "logged"


def test_booking_a_similar_name_or_a_booked_job_makes_a_new_one(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Joan Marsh", "Leaking tap")
    book_as(monkeypatch, "Jo", "New sink")
    jack_says("book jo new sink monday 9am")
    assert database.get_job(1).status == "logged"

    # Jo's job is in the diary already, so this is another visit.
    jack_says("book jo monday 9am")
    assert job_count() == 3


def test_booking_with_two_saved_jobs_asks_which(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Leaking tap")
    database.save_job(1, "Mrs Quinn", "New radiator")
    book_as(monkeypatch, "Mrs Quinn")

    text = jack_says("book mrs quinn monday 9am")
    assert "J1: Mrs Quinn, Leaking tap" in text and "J2: Mrs Quinn, New radiator" in text
    assert "There's no job J9" in jack_says("J9")
    # The time they gave first is kept.
    assert jack_says("J1") == "Booked: Mrs Quinn, Leaking tap, Mon 9 Nov, 9am."

    # Only one is left waiting, so there's nothing to ask.
    assert jack_says("book mrs quinn monday 9am").startswith("Booked: Mrs Quinn, New radiator")


def test_two_saved_jobs_can_still_be_a_new_one_or_something_else(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Leaking tap")
    database.save_job(1, "Mrs Quinn", "New radiator")
    book_as(monkeypatch, "Mrs Quinn")

    jack_says("book mrs quinn monday 9am")
    route_as(monkeypatch, "OWED", "")
    assert jack_says("who owes me money") == "Nobody owes you anything. Nice one."

    jack_says("book mrs quinn monday 9am")
    assert "What's the job for Mrs Quinn?" in jack_says("new")
    assert job_count() == 3


def test_book_with_the_jobs_number_and_time(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    log_test_job()
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None))

    assert jack_says("BOOK J1 monday 9am") == "Booked: Mrs Jones, Leaking radiator, Mon 9 Nov, 9am."
    assert "There's no job J7" in jack_says("BOOK J7 monday 9am")
    assert job_count() == 1


def test_a_new_message_isnt_saved_as_what_the_job_is(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_invoice(1, add_quote(1, "Mr Dunn"), "12 Test Road")
    book_as(monkeypatch, "Mrs Quinn")
    assert "What's the job for Mrs Quinn? A few words will do." in jack_says("book mrs quinn monday 9am")

    monkeypatch.setattr(whatsapp, "is_answer", lambda question, message: False)
    route_as(monkeypatch, "PAID", "Mr Dunn")
    text = jack_says("Mr Dunn paid me")

    assert text.startswith("I still need to know what Mrs Quinn's job is: send JOB Mrs Quinn:")
    assert "INV-0001 marked as paid." in text
    assert database.latest_open_job(1, "Mrs Quinn").work == whatsapp.NO_WORK


def test_a_new_message_instead_of_yes_still_gets_done(monkeypatch, tmp_path):
    use_quote_links(monkeypatch, tmp_path)
    texts = use_sms_log(monkeypatch)
    final_job_quote()
    database.save_job(1, "Mrs Hale", "2 bed flat move")
    route_as(monkeypatch, "SEND", "Q2")
    jack_says("can you text mrs jones her quote")

    monkeypatch.setattr(whatsapp, "is_answer", lambda question, message: False)
    route_as(monkeypatch, "DONE", "the hale move")
    text = jack_says("done the hale move")

    assert text.startswith("You didn't say YES, so I didn't do: SEND Q2.")
    assert "Done: Mrs Hale, 2 bed flat move." in text
    assert texts == []
    # The old question has gone, so a late YES can't text anyone.
    monkeypatch.setattr(whatsapp, "route_message", lambda message: None)
    jack_says("yes")
    assert texts == []


def test_moving_on_from_a_receipt_deletes_its_photo_and_says_so(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    forgotten = []
    monkeypatch.setattr(whatsapp, "forget_receipt_photo", lambda client_id, photo_id: forgotten.append(photo_id))
    monkeypatch.setattr(whatsapp, "is_answer", lambda question, message: False)
    route_as(monkeypatch, "OWED", "")
    read = {"shop": "Test Shop", "total_pence": 4500, "vat_pence": None, "category": "materials",
            "spent_on": whatsapp.now_utc().date()}
    database.ask_question(1, whatsapp.expense_payload(read, 7), 0)

    assert jack_says("who owes me money").startswith("You didn't say YES, so I didn't save that receipt.")
    assert forgotten == [7]


def test_plain_answers_never_ask_the_ai_if_theyre_answers(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    client = database.get_client(1)

    def fail(question, message):
        raise AssertionError("asked the AI")

    monkeypatch.setattr(whatsapp, "is_answer", fail)
    for question in ("confirm:SEND Q2", "yearly_send:[1, 2]", "setup_details:{}"):
        for answer in ("yes", "No.", "1, 2", "ALL"):
            assert whatsapp.moved_on(client, (question, 0), answer) is None
    # Questions with their own checks are left to them.
    assert whatsapp.moved_on(client, ("book_job", 1), "monday 9am") is None


def test_the_hale_move_finds_mrs_hale(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    client = database.get_client(1)
    database.save_job(1, "Mrs Hale", "2 bed flat move")
    database.save_job(1, "Mr Patel (Bootle)", "New tap")

    assert whatsapp.find_job(client, "the hale move")[0].customer_name == "Mrs Hale"
    assert whatsapp.find_job(client, "the hale's")[0].customer_name == "Mrs Hale"
    assert whatsapp.find_job(client, "the patels")[0].customer_name == "Mr Patel (Bootle)"
    # Someone else's name, or a word that isn't one, never finds her job.
    for ref in ("Mr Hale", "Emma Hale", "the flat move", "the hal move"):
        assert whatsapp.find_job(client, ref)[0] is None


def test_booking_someone_with_just_a_quote_uses_the_quote(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    quote_id = database.save_quote(1, "Mrs Hale", "2 bed flat move", "MV", 28000)
    book_as(monkeypatch, "Hale")

    assert jack_says("book hale monday 9am") == "Booked: Mrs Hale, 2 bed flat move, Mon 9 Nov, 9am."
    # The quote belongs to the job now, so DONE can offer the invoice.
    assert database.get_quote(quote_id).job_id == database.latest_open_job(1, "Mrs Hale").id
    assert job_count() == 1


def test_booking_with_a_job_and_a_quote_asks_which(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Hale", "Collect a wardrobe")
    quote_id = database.save_quote(1, "Mrs Hale", "2 bed flat move", "MV", 28000)
    book_as(monkeypatch, "Mrs Hale")

    text = jack_says("book mrs hale monday 9am")
    assert "J1: Mrs Hale, Collect a wardrobe" in text and "Q1: Mrs Hale, 2 bed flat move (quoted)" in text
    assert jack_says("Q1").startswith("Booked: Mrs Hale, 2 bed flat move")
    assert database.get_quote(quote_id).job_id is not None


def test_booking_ignores_old_invoiced_and_different_quotes(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    old = database.save_quote(1, "Mrs Hale", "Old job", "OJ", 5000)
    with Session(database.engine) as session:
        quote = session.get(database.Quote, old)
        quote.time = database.now_utc() - timedelta(days=100)
        session.add(quote)
        session.commit()
    database.save_invoice(1, database.save_quote(1, "Mrs Hale", "Paid job", "PJ", 5000), "12 Test Road")
    database.save_quote(1, "Mrs Hale", "New kitchen", "NK", 5000)
    book_as(monkeypatch, "Mrs Hale", "Leaking tap")

    assert jack_says("book mrs hale leaking tap monday 9am").startswith("Booked: Mrs Hale, Leaking tap")


def test_repeat_visits_are_all_booked_and_undone_together(monkeypatch, tmp_path):
    use_fakes(monkeypatch, tmp_path)
    database.save_job(1, "Mrs Quinn", "Wasp nest", MOBILE_CALLER, "3 Test Road")
    book_as(monkeypatch, "Mrs Quinn")
    later = MONDAY_9AM + timedelta(days=14)
    monkeypatch.setattr(whatsapp, "read_booking", lambda message, now_uk: (MONDAY_9AM, None, (later, None)))

    text = jack_says("book mrs quinn monday 9am and again in 2 weeks")

    assert text == "Booked: Mrs Quinn, Wasp nest, Mon 9 Nov, 9am. Then again: Mon 23 Nov, 9am."
    second = database.get_job(2)
    assert (second.work, second.status, second.address) == ("Wasp nest (visit 2)", "booked", "3 Test Road")

    jack_says("undo")
    assert database.get_job(1).status == "logged"
    assert database.get_job(2).status == "cancelled"
