"""A client's data as an Excel spreadsheet: for their accountant, or to take with them."""

from datetime import timedelta
from decimal import Decimal
from io import BytesIO
import re
from zipfile import ZIP_STORED, ZipFile

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Font

from diary import to_uk
from expenses import CATEGORIES, NOT_HMRC, quarter_for, quarter_name
from quotes import deposit_paid, invoice_label, job_label, left_to_pay, quote_label

# How long the download link works. Twilio fetches the file straight away to send it.
LINK_LASTS = timedelta(hours=1)

# The type browsers and WhatsApp use for Excel files.
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

MONEY = "£#,##0.00"
DAY = "DD/MM/YYYY"
DAY_AND_TIME = "DD/MM/YYYY HH:MM"


def pounds(pence):
    """Return pence as pounds, exactly, for a spreadsheet cell."""
    return Decimal(pence) / 100


def uk_day(moment):
    """Return a database time as a UK date with no timezone, which Excel needs."""
    return to_uk(moment).replace(tzinfo=None) if moment else None


def add_row(sheet, row):
    """Add a row, making sure words stay words.

    Customers type some of these themselves on the request page. Anything starting with "=" would
    become a live formula in Excel, and hidden control characters would stop the file being made.
    """
    sheet.append([ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value for value in row])
    if not row:
        return
    for cell in sheet[sheet.max_row]:
        if cell.data_type == "f":
            cell.data_type = "s"


def add_sheet(book, title, headings, rows, formats=None):
    """Add a sheet with bold headings that stay on screen, and one row per record.

    formats maps a column number (from 0) to an Excel number format, like MONEY.
    """
    sheet = book.create_sheet(title)
    sheet.append(headings)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    sheet.freeze_panes = "A2"
    for row in rows:
        add_row(sheet, row)
    for column, number_format in (formats or {}).items():
        for cell in list(sheet.iter_cols(min_col=column + 1, max_col=column + 1, min_row=2))[0]:
            cell.number_format = number_format
    # Wide enough for the longest entry in each column, within reason.
    for cells in sheet.columns:
        longest = max(len(str(cell.value or "")) for cell in cells)
        sheet.column_dimensions[cells[0].column_letter].width = min(max(longest + 2, 10), 50)


def make_export(data, markup_percent):
    """Return the spreadsheet as bytes, from everything_for() in database.py."""
    book = Workbook()
    # Workbook() starts with an empty sheet we don't need.
    book.remove(book.active)

    # Quotes point at jobs by their database ID; show the job's own number instead.
    job_numbers = {job.id: job.number for job in data["jobs"]}
    photo_counts = data.get("photo_counts", {})
    requests = data.get("requests", {})
    jobs = []
    for job in data["jobs"]:
        booked = uk_day(job.starts_at)
        jobs.append([
            job_label(job.number), uk_day(job.time), job.customer_name, job.customer_phone or "",
            (job.address or "").replace("\n", ", "), job.work, job.status,
            booked, job.ends_on, photo_counts.get(job.id, 0), requests.get(job.id, ""),
        ])
    add_sheet(
        book, "Jobs",
        ["Job", "Logged", "Customer", "Phone", "Address", "Work", "Status", "Booked for", "Finishes on", "Photos", "Their request"],
        jobs, {1: DAY, 7: DAY_AND_TIME, 8: DAY},
    )

    quotes = [
        [quote_label(quote.number), uk_day(quote.time), quote.customer_name, quote.title, quote.status,
         pounds(quote.total_pence), job_label(job_numbers[quote.job_id]) if quote.job_id in job_numbers else "",
         pounds(quote.deposit_pence) if quote.deposit_pence else None, uk_day(quote.deposit_paid_at)]
        for quote in data["quotes"]
    ]
    add_sheet(book, "Quotes", ["Quote", "Date", "Customer", "Work", "Status", "Total", "Job", "Deposit", "Deposit paid on"], quotes,
              {1: DAY, 5: MONEY, 7: MONEY, 8: DAY})

    invoices = [
        [invoice_label(invoice.number), uk_day(invoice.time), quote.customer_name,
         invoice.customer_address.replace("\n", ", "), quote_label(quote.number),
         pounds(quote.total_pence), uk_day(invoice.paid_at), pounds(deposit_paid(quote)), pounds(left_to_pay(quote))]
        for invoice, quote in data["invoices"]
    ]
    add_sheet(
        book, "Invoices", ["Invoice", "Date", "Customer", "Address", "Quote", "Amount", "Paid on", "Deposit paid", "Rest to pay"],
        invoices, {1: DAY, 5: MONEY, 6: DAY, 7: MONEY, 8: MONEY},
    )

    customers = [
        [customer.name, customer.phone or "", (customer.address or "").replace("\n", ", "), customer.notes]
        for customer in data["customers"]
    ]
    add_sheet(book, "Customers", ["Customer", "Phone", "Address", "Notes"], customers)

    expenses = data.get("expenses", [])
    if expenses:
        receipt_ids = data.get("receipt_ids", set())
        add_sheet(
            book, "Expenses", ["Date", "Shop", "For", "Total", "VAT", "Receipt photo"],
            [[expense.spent_on, expense.shop, CATEGORIES.get(expense.category, "Other"), pounds(expense.total_pence),
              pounds(expense.vat_pence), receipt_file(expense) if expense.id in receipt_ids else ""]
             for expense in expenses],
            {0: DAY, 3: MONEY, 4: MONEY},
        )
        add_quarters_sheet(book, data["invoices"], expenses, data["quotes"])

    prices = [[name, pounds(pence)] for name, pence in data["prices"]]
    prices.append(["Materials markup", f"{markup_percent}%"])
    add_sheet(book, "Prices", ["Item", "Price"], prices, {1: MONEY})

    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()



def add_quarters_sheet(book, invoices, expenses, quotes=()):
    """Add a sheet with each UK tax quarter's money in (invoices and deposits paid) and out (expenses, by category)."""
    quarters = {}

    def quarter(day):
        start = quarter_for(day)[0]
        return quarters.setdefault(start, {"in": 0, "out": 0, "vat": 0, **{key: 0 for key in CATEGORIES}})

    for invoice, quote in invoices:
        if invoice.paid_at:
            quarter(to_uk(invoice.paid_at).date())["in"] += left_to_pay(quote)
    for quote in quotes:
        if quote.deposit_paid_at:
            quarter(to_uk(quote.deposit_paid_at).date())["in"] += quote.deposit_pence
    for expense in expenses:
        figures = quarter(expense.spent_on)
        figures["out"] += expense.total_pence
        figures["vat"] += expense.vat_pence
        figures[expense.category if expense.category in CATEGORIES else "other"] += expense.total_pence
    rows = [
        [quarter_name(start), start, quarter_for(start)[1] - timedelta(days=1), pounds(figures["in"]),
         pounds(figures["out"]), pounds(figures["vat"]), *(pounds(figures[key]) for key in CATEGORIES)]
        for start, figures in sorted(quarters.items())
    ]
    # Said on the sheet itself, as it may be passed on without Jack's messages.
    rows += [[], [NOT_HMRC]]
    money_columns = {column: MONEY for column in range(3, 6 + len(CATEGORIES))}
    add_sheet(
        book, "Tax quarters",
        ["Quarter", "From", "To", "Money in (invoices paid)", "Money out", "VAT on receipts", *CATEGORIES.values()],
        rows, {1: DAY, 2: DAY, **money_columns},
    )


def make_accountant_export(records):
    """Return the accountant's spreadsheet as bytes, from records_for() in accountant.py.

    Only money in, money out and the totals. Customers' names are there to match payments to
    invoices, but never their phone numbers, addresses or notes.
    """
    book = Workbook()
    summary = book.active
    summary.title = "Summary"
    period, figures, photo_ids = records["period"], records["figures"], records["photo_ids"]
    missing = len(records["expenses"]) - len(photo_ids)
    lines = [
        ["Business", records["business_name"]],
        ["Period", period.name],
        ["Dates", period.dates],
        [],
        ["Money in", pounds(figures["income_pence"])],
        ["Money out", pounds(figures["spent_pence"])],
        *([f"  {label}", pounds(pence)] for label, pence in figures["by_category"]),
        ["VAT on receipts (included in money out)", pounds(figures["vat_pence"])],
        [],
        ["Expenses with no receipt photo", missing],
        ["Money in counts on the day it was paid, not the day it was invoiced. Money out counts on the date on the receipt."],
        [NOT_HMRC],
    ]
    for line in lines:
        add_row(summary, line)
    for label, value in summary.iter_rows(min_col=1, max_col=2):
        label.font = Font(bold=label.value in ("Business", "Period", "Dates", "Money in", "Money out"))
        if isinstance(value.value, Decimal):
            value.number_format = MONEY
    summary.column_dimensions["A"].width = 42
    summary.column_dimensions["B"].width = 38

    add_sheet(
        book, "Money in", ["Date paid", "What", "Number", "Customer", "Amount", "Deposit already paid"],
        [[uk_day(row["paid_at"]), row["what"], row["number"], row["customer"], pounds(row["pence"]),
          pounds(row["deposit_pence"]) if row["deposit_pence"] else None] for row in records["payments"]],
        {0: DAY, 4: MONEY, 5: MONEY},
    )
    add_sheet(
        book, "Money out", ["Date", "Shop", "For", "Total", "VAT", "Receipt photo"],
        [[expense.spent_on, expense.shop, CATEGORIES.get(expense.category, "Other"), pounds(expense.total_pence),
          pounds(expense.vat_pence), receipt_file(expense) if expense.id in photo_ids else ""]
         for expense in records["expenses"]],
        {0: DAY, 3: MONEY, 4: MONEY},
    )
    # A whole year also gets each quarter's totals, since that's how they're sent to HMRC.
    if quarter_for(period.start)[1] != period.end:
        add_accountant_quarters(book, records)
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def add_accountant_quarters(book, records):
    """Add a sheet with each tax quarter's money in and out, for a whole year's records."""
    rows, start = [], records["period"].start
    while start < records["period"].end:
        end = quarter_for(start)[1]
        spent = [expense for expense in records["expenses"] if start <= expense.spent_on < end]
        by_category = [sum(e.total_pence for e in spent if e.category == key) for key in CATEGORIES]
        rows.append([
            quarter_name(start), start, end - timedelta(days=1),
            pounds(sum(row["pence"] for row in records["payments"] if start <= to_uk(row["paid_at"]).date() < end)),
            pounds(sum(e.total_pence for e in spent)), pounds(sum(e.vat_pence for e in spent)),
            *(pounds(pence) for pence in by_category),
        ])
        start = end
    add_sheet(
        book, "Tax quarters", ["Quarter", "From", "To", "Money in", "Money out", "VAT on receipts", *CATEGORIES.values()],
        rows, {1: DAY, 2: DAY, **{column: MONEY for column in range(3, 6 + len(CATEGORIES))}},
    )


def make_firm_client_export(name, period, receipts, photo_ids):
    """Return one of an accountant's clients' receipts as a spreadsheet: just what they sent, so no money in."""
    book = Workbook()
    book.remove(book.active)
    add_sheet(
        book, "Receipts", ["Date", "Shop", "For", "Total", "VAT", "To check", "Receipt photo"],
        [[receipt.spent_on, receipt.shop, CATEGORIES.get(receipt.category, "Other"),
          pounds(receipt.total_pence) if receipt.total_pence is not None else None, pounds(receipt.vat_pence), receipt.check,
          receipt_file(receipt) if receipt.id in photo_ids else ""] for receipt in receipts],
        {0: DAY, 3: MONEY, 4: MONEY},
    )
    by_category = [
        [label, pounds(sum(r.total_pence or 0 for r in receipts if r.category == key))] for key, label in CATEGORIES.items()
    ]
    add_sheet(
        book, "Totals", [f"{name}, {period.dates}", "Total"],
        [*by_category, ["Everything", pounds(sum(r.total_pence or 0 for r in receipts))],
         ["VAT on receipts (included above)", pounds(sum(r.vat_pence for r in receipts))]],
        {1: MONEY},
    )
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def write_zip(target, parts):
    """Write (file name, bytes) pairs into an open file as a zip.

    parts can be a generator, so a year of photos is never all in memory at once.
    """
    with ZipFile(target, "w", ZIP_STORED) as bundle:
        for name, data in parts:
            bundle.writestr(name, data)


def safe_name(text):
    """Return text safe to use in a file or folder name on any computer."""
    return re.sub(r'[\\/:*?"<>|\s]+', " ", text).strip()


def receipt_file(expense):
    """Return where an expense's receipt photo goes in the zip, like "Receipts/2026-12-14 Screwfix 7.jpg"."""
    return f"Receipts/{expense.spent_on:%Y-%m-%d} {safe_name(expense.shop) or 'Receipt'} {expense.id}.jpg"


def photo_folder(job):
    """Return a folder name for a job's photos, like "J4 Mrs Jones", safe on any computer."""
    return f"{job_label(job.number)} {safe_name(job.customer_name)}".strip()


def make_bundle(spreadsheet, spreadsheet_name, jobs, photos, receipts=()):
    """Return a zip of the spreadsheet plus every job photo, in a folder per job, and every receipt photo.

    photos is (job id, JPEG bytes) pairs from photos_for() in database.py, and receipts is
    (expense, JPEG bytes) pairs from receipt_photos_for(). The photos are already squashed
    JPEGs, so they're stored as they are rather than squashed again.
    """
    folders = {job.id: photo_folder(job) for job in jobs}
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_STORED) as bundle:
        bundle.writestr(spreadsheet_name, spreadsheet)
        counts = {}
        for job_id, data in photos:
            counts[job_id] = counts.get(job_id, 0) + 1
            bundle.writestr(f"Job photos/{folders.get(job_id, 'Other')}/{counts[job_id]}.jpg", data)
        for expense, data in receipts:
            bundle.writestr(receipt_file(expense), data)
    return buffer.getvalue()
