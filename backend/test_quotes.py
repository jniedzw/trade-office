from datetime import date

from quotes import (
    invoice_label,
    job_label,
    money,
    parse_job,
    parse_quote,
    quote_label,
    read_number,
    reference,
    to_pence,
    uk_date,
)


def test_money_adds_pound_sign_and_pence():
    assert money(8500) == "£85.00"


def test_money_adds_commas():
    assert money(125050) == "£1,250.50"


def test_money_pads_small_pence():
    assert money(105) == "£1.05"


def test_uk_date_has_no_leading_zero():
    assert uk_date(date(2026, 11, 1)) == "1 November 2026"


def test_reference_uses_prefix_code_and_date():
    assert reference("DPL", "BR", date(2026, 11, 1)) == "DPL-BR-011126"


def test_parse_quote_reads_all_four_parts():
    assert parse_quote(" Mrs Jones | Bathroom refit | br | £1,250.50 ") == {
        "customer_name": "Mrs Jones",
        "title": "Bathroom refit",
        "job_code": "BR",
        "total_pence": 125050,
        "lines": [],
    }


def test_parse_quote_needs_three_or_four_parts():
    assert parse_quote("Mrs Jones | 1250") is None
    assert parse_quote("Mrs Jones | Bathroom refit | BR | 1250 | extra") is None


def test_parse_quote_rejects_empty_parts():
    assert parse_quote("Mrs Jones |  | BR | 1250") is None


def test_parse_quote_rejects_bad_job_codes():
    assert parse_quote("Mrs Jones | Bathroom | B-R | 1250") is None
    assert parse_quote("Mrs Jones | Bathroom | BATHROOM | 1250") is None


def test_to_pence():
    assert to_pence("85") == 8500
    assert to_pence("0.1") == 10


def test_to_pence_rejects_bad_prices():
    for price in ["abc", "0", "-50", "10.999", "nan", "inf", ""]:
        assert to_pence(price) is None, price


def test_parse_quote_reads_the_scope_of_works():
    quote = parse_quote(
        "Mrs Jones | Bathroom refit | BR | 1250\n- Remove old suite\n\n• Fit new basin "
    )

    assert quote["lines"] == ["Remove old suite", "Fit new basin"]


def test_parse_quote_rejects_a_line_that_isnt_a_bullet():
    assert parse_quote("Mrs Jones | Bathroom | BR | 1250\nRemove old suite") is None
    assert parse_quote("Mrs Jones | Bathroom | BR | 1250\n- ") is None


def test_parse_job_with_and_without_an_address():
    assert parse_job("Mrs Jones | 12 Test Road, Liverpool | Leaking radiator") == {
        "customer_name": "Mrs Jones",
        "work": "Leaking radiator",
        "address": "12 Test Road\nLiverpool",
    }
    assert parse_job("Mrs Jones | Leaking radiator")["address"] is None
    assert parse_job("leaking radiator for mrs jones") is None
    assert parse_job("Mrs Jones |  | Leaking radiator") is None


def test_labels():
    assert (job_label(4), quote_label(12), invoice_label(244)) == ("J4", "Q12", "INV-0244")


def test_read_number_takes_every_way_of_writing_it():
    for text in ["12", "Q12", "q12", "#12", "Q 12", "q-12"]:
        assert read_number(text, ("Q",)) == 12, text
    for text in ["244", "INV-0244", "inv 244", "INVOICE 244", "#0244"]:
        assert read_number(text, ("INVOICE", "INV")) == 244, text


def test_read_number_needs_digits():
    assert read_number("mrs jones", ("Q",)) is None
    assert read_number("Q", ("Q",)) is None


def test_a_job_needs_its_letter():
    assert read_number("J4", ("JOB", "J"), need_prefix=True) == 4
    assert read_number("JOB 4", ("JOB", "J"), need_prefix=True) == 4
    assert read_number("4", ("JOB", "J"), need_prefix=True) is None


def test_read_price_line_takes_the_ways_people_write_prices():
    from quotes import read_price_line
    assert read_price_line("boiler service 85") == ("boiler service", 8500)
    assert read_price_line("Day rate: £250") == ("day rate", 25000)
    assert read_price_line("copper pipe 15mm - 4.50") == ("copper pipe 15mm", 450)
    assert read_price_line("Radiator £1,250") == ("radiator", 125000)
    for line in ["", "85", "boiler service", "boiler service lots", "free gift 0", "x" * 61 + " 5", "gold tap 200000"]:
        assert read_price_line(line) is None, line


def test_tidy_address_puts_each_part_on_its_own_line():
    from quotes import tidy_address
    expected = "12 Test Road\nLiverpool\nL1 2AB"
    for typed in ["12 Test Road, Liverpool, L1 2AB", "12 Test Road, Liverpool L1 2AB",
                  "12 Test Road\nLiverpool\nL1 2AB", " 12 Test Road ,, Liverpool,l12ab ", "12 Test Road\r\nLiverpool L1 2ab"]:
        assert tidy_address(typed) == expected, typed
    assert tidy_address("Flat 2, 10 Test Street, London SW1A 1AA") == "Flat 2\n10 Test Street\nLondon\nSW1A 1AA"
    # No postcode, or words that only look like one, are left exactly as typed.
    assert tidy_address("12 Test Road, Liverpool") == "12 Test Road\nLiverpool"
    assert tidy_address("Unit 4b") == "Unit 4b"
    assert tidy_address("") == ""


def test_an_address_is_tidied_for_showing_only():
    from quotes import shown_address, short_address

    # All small letters: capitals go in, the country goes, and the postcode is found behind it.
    assert shown_address("4 test lane, liverpool, england, l17 4aa") == ["4 Test Lane", "Liverpool", "L17 4AA"]
    assert shown_address("Flat 2, 10 Test St, London SW1A 1AA, UK") == ["Flat 2", "10 Test St", "London", "SW1A 1AA"]
    assert shown_address("12a st mary's road\nnewton-le-willows") == ["12A St Mary's Road", "Newton-le-Willows"]
    # Any capitals already there, and it's left as they typed it.
    assert shown_address("8 McAllister Way, Stoke-on-Trent") == ["8 McAllister Way", "Stoke-on-Trent"]
    assert short_address("4 test lane, liverpool, england, l17 4aa") == "4 Test Lane, L17 4AA"
    assert short_address("4 Test Lane, Liverpool") == "4 Test Lane, Liverpool"
    assert shown_address(None) == [] and short_address("") == ""


def test_the_job_code_can_be_left_out():
    quote = parse_quote("Mrs Jones | Bathroom refit | 1250.50")

    assert (quote["customer_name"], quote["title"], quote["job_code"], quote["total_pence"]) == (
        "Mrs Jones", "Bathroom refit", "BR", 125050,
    )
    assert parse_quote("Mrs Jones | 2 new radiators | 300")["job_code"] == "NR"
    assert parse_quote("Mrs Jones | 123 | 300")["job_code"] == "JOB"
    assert parse_quote("Mrs Jones | | 300") is None
