from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

from openpyxl import load_workbook

from database import Customer, Invoice, Job, Quote
from export import make_export


def made_up_data():
    quote = Quote(id=3, number=2, client_id=1, customer_name="Mrs Jones", title="Bathroom refit", job_code="BR",
                  total_pence=125050, status="final", job_id=1,
                  time=datetime(2026, 11, 4, 10, 0, tzinfo=timezone.utc))
    invoice = Invoice(id=1, client_id=1, quote_id=3, number=1, customer_address="12 Test Road\nLiverpool",
                      time=datetime(2026, 11, 20, tzinfo=timezone.utc),
                      paid_at=datetime(2026, 11, 25, tzinfo=timezone.utc))
    job = Job(id=1, number=1, client_id=1, customer_name="Mrs Jones", work="Bathroom refit", status="paid",
              address="12 Test Road\nLiverpool", time=datetime(2026, 11, 1, tzinfo=timezone.utc),
              starts_at=datetime(2026, 11, 9, 8, 0, tzinfo=timezone.utc), ends_on=date(2026, 11, 13))
    customer = Customer(id=1, client_id=1, name="Mrs Jones", name_key="mrs jones", notes="Side gate")
    return {"jobs": [job], "quotes": [quote], "invoices": [(invoice, quote)], "prices": [("day rate", 25000)],
            "customers": [customer]}


def open_export(data=None, markup=15):
    return load_workbook(BytesIO(make_export(data or made_up_data(), markup)))


def test_export_has_a_sheet_for_each_kind_of_data():
    assert open_export().sheetnames == ["Jobs", "Quotes", "Invoices", "Customers", "Prices"]


def test_money_is_a_number_in_pounds_not_text():
    cell = open_export()["Quotes"]["F2"]

    # A real number, so the accountant can add up a column.
    assert cell.value == Decimal("1250.5")
    assert cell.number_format == "£#,##0.00"


def test_invoices_show_when_they_were_paid():
    sheet = open_export()["Invoices"]

    assert [cell.value for cell in sheet[1]] == ["Invoice", "Date", "Customer", "Address", "Quote", "Amount", "Paid on", "Deposit paid", "Rest to pay"]
    assert sheet["D2"].value == "12 Test Road, Liverpool"
    assert sheet["G2"].value == datetime(2026, 11, 25)


def test_times_are_in_uk_time():
    # 8am UTC on 9 November is 8am in the UK (GMT), and the Excel cell has no timezone.
    assert open_export()["Jobs"]["H2"].value == datetime(2026, 11, 9, 8, 0)


def test_prices_include_the_markup():
    sheet = open_export(markup=15)["Prices"]

    assert [[cell.value for cell in row] for row in sheet.iter_rows(min_row=2)] == [
        ["day rate", 250], ["Materials markup", "15%"]
    ]


def test_an_empty_export_still_works():
    data = {"jobs": [], "quotes": [], "invoices": [], "prices": [], "customers": []}

    assert open_export(data)["Jobs"].max_row == 1


def test_numbers_are_shown_as_labels():
    book = open_export()

    assert book["Jobs"]["A2"].value == "J1"
    assert [book["Quotes"]["A2"].value, book["Quotes"]["G2"].value] == ["Q2", "J1"]
    assert [book["Invoices"]["A2"].value, book["Invoices"]["E2"].value] == ["INV-0001", "Q2"]


def test_customer_notes_are_in_the_export():
    assert open_export()["Customers"]["D2"].value == "Side gate"


def with_expenses():
    """The made-up data plus two expenses: one in the same tax quarter as the paid invoice, one later."""
    from database import Expense

    data = made_up_data()
    data["expenses"] = [
        Expense(id=7, client_id=1, spent_on=date(2026, 11, 14), shop="Screwfix", total_pence=4250, vat_pence=708,
                category="materials"),
        Expense(id=8, client_id=1, spent_on=date(2027, 1, 6), shop="Shell", total_pence=6000, category="van"),
    ]
    data["receipt_ids"] = {7}
    return data


def test_expenses_only_add_sheets_when_there_are_some():
    assert open_export(with_expenses()).sheetnames == [
        "Jobs", "Quotes", "Invoices", "Customers", "Expenses", "Tax quarters", "Prices",
    ]


def test_expenses_show_their_receipt_photo_file():
    rows = list(open_export(with_expenses())["Expenses"].iter_rows(values_only=True))

    assert rows[0] == ("Date", "Shop", "For", "Total", "VAT", "Receipt photo")
    assert rows[1][1:] == ("Screwfix", "Materials", 42.5, 7.08, "Receipts/2026-11-14 Screwfix 7.jpg")
    assert rows[2][-1] is None


def test_tax_quarters_add_up_money_in_and_out():
    sheet = open_export(with_expenses())["Tax quarters"]
    rows = list(sheet.iter_rows(values_only=True))

    assert rows[0][:6] == ("Quarter", "From", "To", "Money in (invoices paid)", "Money out", "VAT on receipts")
    # The invoice paid 25 Nov and the Screwfix receipt are both in Q3; Shell starts Q4.
    assert rows[1][0] == "Q3 of the 2026-27 tax year"
    assert rows[1][3:7] == (1250.5, 42.5, 7.08, 42.5)
    assert rows[2][0] == "Q4 of the 2026-27 tax year" and rows[2][4] == 60
    assert "doesn't send anything to HMRC" in rows[-1][0]


def test_receipt_photos_go_in_the_zip():
    from zipfile import ZipFile

    from export import make_bundle

    expense = with_expenses()["expenses"][0]
    bundle = make_bundle(b"sheet", "data.xlsx", [], [], [(expense, b"jpeg")])

    assert ZipFile(BytesIO(bundle)).read("Receipts/2026-11-14 Screwfix 7.jpg") == b"jpeg"
