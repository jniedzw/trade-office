"""The database tables, one class each. database.py has the functions that use them.

Each class is a table: its fields are the columns. SQLModel builds the tables from these.
"""

from datetime import date, datetime, timezone

from sqlalchemy import Column, LargeBinary
from sqlmodel import Field, SQLModel, UniqueConstraint


class Client(SQLModel, table=True):
    """One tradesperson using Trade Office."""

    id: int | None = Field(default=None, primary_key=True)
    business_name: str
    owner_mobile: str
    twilio_number: str = Field(unique=True, index=True)
    text_back_message: str
    active: bool = True
    # Added to materials on quotes, as a percentage.
    markup_percent: int = 0
    # The owner's first name, so Jack can say "Morning Dave". Empty if not given.
    owner_name: str = ""
    # "starter", "pro" or "plus": see plans.py for what each includes.
    plan: str = "pro"
    # Text customers the day before a booked job. On unless the owner sends REMINDERS OFF.
    reminders_on: bool = True
    # The switches on My page Settings, under "What Jack does for you". All on unless turned off.
    # Text back callers they miss. Off: the owner still hears about the call, but the caller isn't texted.
    text_back_on: bool = True
    # Ask the owner whether to chase a sent quote nobody's answered after a few days.
    nudges_on: bool = True
    # Text customers who said yes to reviews, the day after their job's done.
    reviews_on: bool = True
    # Text a customer one reminder by himself once an invoice is a week overdue. Off until turned on,
    # since it's about money: the owner chooses it.
    chase_payments_on: bool = False
    # Their public "Request a visit" page. Off until they turn it on. See visit_requests.py.
    requests_on: bool = False
    # The end of the page's address, like "daves-plumbing-k7m2". Made the first time it's turned on, then kept.
    request_code: str = ""
    # Put the page's link on the end of the missed-call text, while the page is on.
    request_link_on: bool = True
    # When they last messaged Jack on WhatsApp, so James can see who's gone quiet.
    last_seen_at: datetime | None = None
    # The customer they were last talking to Jack about, so "and her address?" means them.
    last_customer: str = ""
    last_customer_at: datetime | None = None
    # Their last message to Jack and his answer, so "why?" can be explained. Links are taken out.
    last_message: str = ""
    last_reply: str = ""
    last_reply_at: datetime | None = None
    # Their Stripe subscription, like "sub_1AbC...", or "" if they don't pay through Stripe.
    stripe_subscription: str = ""
    # When James made them live, which started their free month in Stripe. None until then.
    live_since: datetime | None = None


def now_utc():
    """Return the current time in UTC, so times don't jump when the clocks change."""
    return datetime.now(timezone.utc)


class Call(SQLModel, table=True):
    """One missed call to a client's Twilio number."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    caller: str
    texted: bool
    time: datetime = Field(default_factory=now_utc)


class SkipNumber(SQLModel, table=True):
    """A number (family, friends, suppliers) that never gets this client's text-back."""

    # The same number can't be on one client's list twice.
    __table_args__ = (UniqueConstraint("client_id", "number"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    number: str


class OptOut(SQLModel, table=True):
    """A customer who replied STOP, so this client must never text them again."""

    __table_args__ = (UniqueConstraint("client_id", "number"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    number: str
    time: datetime = Field(default_factory=now_utc)


class WhatsAppAlerts(SQLModel, table=True):
    """A client who opted in to missed-call alerts on WhatsApp."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", unique=True)
    time: datetime = Field(default_factory=now_utc)


class PendingAlert(SQLModel, table=True):
    """A WhatsApp alert we haven't seen delivered yet, kept so SMS can take over."""

    id: int | None = Field(default=None, primary_key=True)
    message_sid: str = Field(unique=True, index=True)
    client_id: int = Field(foreign_key="client.id")
    body: str
    time: datetime = Field(default_factory=now_utc)


class Quote(SQLModel, table=True):
    """One quote a client has made for a customer."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    customer_name: str
    title: str
    job_code: str
    # Whole pence, because floats can't hold amounts like 0.1 exactly.
    total_pence: int
    # draft, then final.
    status: str = "draft"
    time: datetime = Field(default_factory=now_utc)
    # The job it was quoted from, or None for a quote made straight away.
    job_id: int | None = None
    # Each client's quotes are numbered 1, 2, 3..., shown as Q1, Q2, Q3.
    number: int | None = None
    # The mobile it was texted to, and when it was sent and accepted, if it has been.
    customer_phone: str | None = None
    sent_at: datetime | None = None
    accepted_at: datetime | None = None
    # True only if the customer ticked the box saying they're happy to be asked for a review.
    review_ok: bool = False
    # The parts of the price, as JSON, when Jack worked it out from saved prices: "" if typed.
    breakdown: str = ""
    # When Jack asked the owner about chasing it, and when the customer was nudged: once each.
    nudge_asked_at: datetime | None = None
    nudged_at: datetime | None = None
    # True only if the customer ticked the box saying they'd like a reminder when their next one's due.
    yearly_ok: bool = False
    # The deposit asked for, in pence, or 0. Once it's in, the invoice asks for the rest. See deposits.py.
    deposit_pence: int = 0
    deposit_paid_at: datetime | None = None


class QuoteLine(SQLModel, table=True):
    """One line of a quote's scope of works, like "Fit new basin"."""

    id: int | None = Field(default=None, primary_key=True)
    quote_id: int = Field(foreign_key="quote.id", index=True)
    # Keeps the lines in the order they were written.
    position: int
    text: str


class BusinessDetails(SQLModel, table=True):
    """What a client's quotes and invoices need: who they are and how to pay them."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", unique=True)
    legal_name: str
    # Lines separated by "\n", so it prints the way it's written.
    address: str
    # Letters at the start of their references, like DPL.
    ref_letters: str
    payment_days: int = 14
    bank_details: str
    # The accent colour on their PDFs, as a web colour like #b8975a.
    brand_colour: str = "#b8975a"
    # A phone number or email for customers, shown on quotes and invoices.
    contact: str = ""
    # The number of their first Ask Jack invoice, so it carries on from their own.
    invoice_start: int = 1
    # The same for quotes: their first Ask Jack quote is Q and this number.
    quote_start: int = 1
    # True to show the price of each part on quotes and invoices, not just the total.
    show_breakdown: bool = False
    # "bold" (a coloured header band and total box) or "clean" (white, light on ink).
    pdf_style: str = "bold"
    # The bold style's header and total box colour: black unless they pick their own.
    header_colour: str = "#1a1a1a"
    # Their Google review link, or "" if they don't want review requests sent.
    review_link: str = ""
    # Their logo as a small PNG, for the top of their PDFs, or None. Checked by logos.py.
    logo: bytes | None = Field(default=None, sa_column=Column(LargeBinary))


class Invoice(SQLModel, table=True):
    """An invoice made from a client's final quote."""

    # Each client numbers their invoices 1, 2, 3..., and a quote gets one invoice.
    __table_args__ = (UniqueConstraint("client_id", "number"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    quote_id: int = Field(foreign_key="quote.id", unique=True)
    number: int
    # Invoices must show the customer's address; quotes don't need it.
    customer_address: str
    time: datetime = Field(default_factory=now_utc)
    # When it was paid, or None while it's still owed.
    paid_at: datetime | None = None
    # When the customer was last texted a reminder, so they aren't chased too often.
    reminded_at: datetime | None = None
    # When it was texted to the customer, or None if the trade forwarded it themselves.
    sent_at: datetime | None = None


class Job(SQLModel, table=True):
    """A piece of work for a customer, logged before it's quoted or booked."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    customer_name: str
    # Either can be missing when the job's logged, and filled in later.
    customer_phone: str | None = None
    address: str | None = None
    work: str
    # logged, then quoted, booked, done, invoiced and paid.
    status: str = "logged"
    time: datetime = Field(default_factory=now_utc)
    # When it's booked for, saved in UTC, and the last day of a job that runs over days.
    starts_at: datetime | None = None
    ends_on: date | None = None
    # Each client's jobs are numbered 1, 2, 3..., shown as J1, J2, J3.
    number: int | None = None
    # When the tradesperson said the work was finished, or None.
    done_at: datetime | None = None
    # When the customer was asked for a review, so it only happens once.
    review_asked_at: datetime | None = None
    # When the customer was texted a reminder about the booking. Moving the job clears it.
    reminder_sent_at: datetime | None = None


class JobRequest(SQLModel, table=True):
    """What a customer sent from a tradesperson's "Request a visit" page, for the job it became.

    It goes when the job is deleted.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # One request per job. Not a foreign key, like JobPhoto.job_id.
    job_id: int = Field(unique=True)
    # Everything they wrote. The job's own "work" is a short version of it.
    details: str
    # When suits them, like "Tue or Thu, mornings", or "" if they didn't say.
    suits: str = ""
    urgent: bool = False
    # The booking time the customer was last texted, so the page can say whether they know.
    told_time: datetime | None = None
    # When they were told the tradesperson can't do it.
    told_no_at: datetime | None = None
    time: datetime = Field(default_factory=now_utc)


class JobPhoto(SQLModel, table=True):
    """A photo the tradesperson added to a job, like before and after shots. Checked by photos.py."""

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # Not a foreign key, like Quote.job_id, so deleting a client can take tables in any order.
    job_id: int = Field(index=True)
    # A JPEG, made smaller and with the phone's hidden details (like where it was taken) removed.
    data: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    time: datetime = Field(default_factory=now_utc)


class Expense(SQLModel, table=True):
    """One receipt or bill a Pro Plus client has saved, for their tax records.

    Only saved once the tradesperson typed it themselves, or said YES to what Jack read off a photo.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # The day on the receipt, which decides which tax quarter it's in.
    spent_on: date = Field(index=True)
    # Where it was bought, like "Screwfix".
    shop: str
    # Whole pence, like quotes. The total includes any VAT.
    total_pence: int
    # The VAT shown on the receipt, or 0 if it doesn't show any.
    vat_pence: int = 0
    # One of the keys in expenses.CATEGORIES, like "materials".
    category: str
    time: datetime = Field(default_factory=now_utc)


class ReceiptPhoto(SQLModel, table=True):
    """A photo of a receipt, cleaned like job photos by photos.py (smaller, location removed).

    Held with no expense_id while Jack waits for YES, and deleted after a day if YES never comes.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # Not a foreign key, like JobPhoto.job_id, so deleting a client can take tables in any order.
    expense_id: int | None = Field(default=None, index=True)
    data: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    time: datetime = Field(default_factory=now_utc)


class AccountantShare(SQLModel, table=True):
    """A private link that lets a Pro Plus client's accountant see one tax quarter or year.

    Turning a link off deletes its row, which stops it working straight away.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # Random, and part of the address. Not the id, because SQLite can use a deleted row's id again,
    # and an old link must never open somebody else's records.
    code: str = Field(unique=True, index=True)
    # From start up to (not including) end.
    start: date
    end: date
    time: datetime = Field(default_factory=now_utc)
    expires_at: datetime
    # The last time a file was downloaded through it, so the tradesperson can see it arrived.
    downloaded_at: datetime | None = None


class Firm(SQLModel, table=True):
    """An accountant's or bookkeeper's firm, with its own login. firms.py has the rules.

    They see two kinds of people: Pro Plus tradespeople who chose to connect (FirmTrade, free), and
    clients the firm pays for, who only send Jack receipts (FirmClient).
    """

    id: int | None = Field(default=None, primary_key=True)
    name: str
    contact_name: str = ""
    # How they log in: a code is texted to it.
    mobile: str = Field(unique=True, index=True)
    # What a tradesperson sends Jack to connect: CONNECT and this. Not a secret.
    code: str = Field(unique=True, index=True)
    active: bool = True
    # How many clients they can have: some to try it with, for 60 days, then the package they pay for in Stripe.
    free_seats: int = 0
    paid_seats: int = 0
    stripe_subscription: str = ""
    # When they agreed to the terms, which they do the first time they log in.
    terms_agreed_at: datetime | None = None
    # When James marked them as leaving. They get 30 days to download, then he deletes them.
    leaving_at: datetime | None = None
    time: datetime = Field(default_factory=now_utc)


class FirmEnquiry(SQLModel, table=True):
    """An accountant who filled in the form on askjack.uk to try Ask Jack. James adds them, or not."""

    id: int | None = Field(default=None, primary_key=True)
    firm_name: str
    contact_name: str
    mobile: str = Field(unique=True, index=True)
    time: datetime = Field(default_factory=now_utc)


class FirmLogin(SQLModel, table=True):
    """A firm's login code, or a logged-in browser. Only hashes are kept."""

    id: int | None = Field(default=None, primary_key=True)
    firm_id: int = Field(foreign_key="firm.id", index=True)
    # "code" (six digits, by text) or "session" (a browser's cookie).
    kind: str
    token_hash: str = Field(index=True)
    expires_at: datetime
    # Wrong guesses at a code. After a few it stops working.
    tries: int = 0
    time: datetime = Field(default_factory=now_utc)


class FirmTrade(SQLModel, table=True):
    """A Pro Plus tradesperson who chose to let a firm see their records. Disconnecting deletes the row."""

    id: int | None = Field(default=None, primary_key=True)
    firm_id: int = Field(foreign_key="firm.id", index=True)
    # One accountant each.
    client_id: int = Field(foreign_key="client.id", unique=True, index=True)
    time: datetime = Field(default_factory=now_utc)


class FirmClient(SQLModel, table=True):
    """Someone a firm pays for, who sends Jack receipts for the firm to see. Not a Client: they have no
    Twilio number, quotes or jobs, and none of the tradesperson features touch them.
    """

    id: int | None = Field(default=None, primary_key=True)
    firm_id: int = Field(foreign_key="firm.id", index=True)
    # What the firm calls them, like "Dan Webb Joinery".
    name: str
    # In the invite link the firm sends them. Their first message is JOIN and this.
    code: str = Field(unique=True, index=True)
    # "invited", then "joined" once they say YES, or "left".
    status: str = "invited"
    # None until they say YES. The one that sent JOIN waits in asked_mobile until then.
    mobile: str | None = Field(default=None, index=True)
    asked_mobile: str | None = Field(default=None, index=True)
    asked_at: datetime | None = None
    joined_at: datetime | None = None
    # They can turn reminders off by sending STOP. The firm can't turn them back on.
    reminders_on: bool = True
    last_sent_at: datetime | None = None
    # When they last said "that's everything".
    done_at: datetime | None = None
    reminded_at: datetime | None = None
    # Reminders since they last answered. Jack gives up after a couple.
    reminders_sent: int = 0
    time: datetime = Field(default_factory=now_utc)


class FirmReceipt(SQLModel, table=True):
    """A receipt a firm's client sent. Saved straight away, for the firm to check against the photo."""

    id: int | None = Field(default=None, primary_key=True)
    firm_client_id: int = Field(foreign_key="firmclient.id", index=True)
    # The day on the receipt, or the day it was sent if that couldn't be read.
    spent_on: date = Field(index=True)
    shop: str = ""
    # None if the total couldn't be read, so it's never mistaken for £0.
    total_pence: int | None = None
    vat_pence: int = 0
    category: str = "other"
    # Why the firm should look at it, like "Couldn't read the date". Empty once they've checked it.
    check: str = ""
    # A cleaned JPEG, like ReceiptPhoto. None if they typed it.
    photo: bytes | None = Field(default=None, sa_column=Column(LargeBinary, nullable=True))
    time: datetime = Field(default_factory=now_utc)


class YearlyCheck(SQLModel, table=True):
    """A job that comes round every year, like a gas safety check, so Jack can offer a reminder (Pro Plus).

    Jack texts the customer only after the tradesperson says YES, only if the customer agreed,
    and only once for each due date. Next year's job gets its own row.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # The job it was done on: one yearly check per job. Not a foreign key, like JobPhoto.job_id.
    job_id: int = Field(unique=True)
    # "gas", "boiler", "eicr" or "other": see yearly.KINDS.
    kind: str
    # What it's called in messages, like "gas safety check".
    what: str
    due_on: date = Field(index=True)
    # The tradesperson told Jack the customer agreed to a reminder, and when. A tick on the
    # quote's accept page (Quote.yearly_ok) counts too.
    customer_ok: bool = False
    consent_at: datetime | None = None
    # When Jack asked the tradesperson about it, and when the customer was texted: once each.
    asked_at: datetime | None = None
    sent_at: datetime | None = None
    time: datetime = Field(default_factory=now_utc)


class SetupFormId(SQLModel, table=True):
    """A photo of a customer's ID, from when the setup form used to ask for one.

    Nothing adds to this table any more (since December 2026). It stays so that any photo
    already sent is still deleted when James adds them as a client, and never kept longer
    than ID_DAYS in database.py.
    """

    id: int | None = Field(default=None, primary_key=True)
    # Not a foreign key, so a form and its ID can be deleted in either order.
    form_id: int = Field(index=True, unique=True)
    data: bytes = Field(sa_column=Column(LargeBinary, nullable=False))
    # "image/jpeg", "image/png" or "application/pdf", worked out from the file itself.
    content_type: str
    time: datetime = Field(default_factory=now_utc)


class PriceItem(SQLModel, table=True):
    """One of a client's standard prices, like a boiler service for £85."""

    __table_args__ = (UniqueConstraint("client_id", "name"),)

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # Saved in lower case, so "Boiler Service" and "boiler service" are one price.
    name: str
    pence: int


class AiCall(SQLModel, table=True):
    """One call to the AI, for working out costs. Never the message itself."""

    id: int | None = Field(default=None, primary_key=True)
    # None when there's no client, as when the test set runs.
    client_id: int | None = Field(default=None, index=True)
    purpose: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float
    time: datetime = Field(default_factory=now_utc)


class LoginLink(SQLModel, table=True):
    """A one-time link that logs a client in to their page."""

    id: int | None = Field(default=None, primary_key=True)
    # Only a hash of the link's secret part is kept, so a leaked database can't log anyone in.
    token_hash: str = Field(unique=True, index=True)
    client_id: int = Field(foreign_key="client.id")
    expires_at: datetime
    used_at: datetime | None = None


class WebSession(SQLModel, table=True):
    """A logged-in browser, kept as a hash of the cookie it holds."""

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True, index=True)
    client_id: int = Field(foreign_key="client.id")
    expires_at: datetime


class Customer(SQLModel, table=True):
    """One of a client's customers, made the first time their name turns up on a job or quote.

    Jobs and quotes still hold the customer's name; this row adds notes, and any
    phone or address the tradesperson corrected on their web page.
    """

    __table_args__ = (UniqueConstraint("client_id", "name_key"),)
    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    name: str
    # The name in lower case without spaces at the ends, so "mrs jones" and "Mrs Jones" are one customer.
    name_key: str
    # None until the tradesperson sets them; until then the newest job's are used.
    phone: str | None = None
    address: str | None = None
    notes: str = ""
    time: datetime = Field(default_factory=now_utc)


class UndoStep(SQLModel, table=True):
    """The last change Jack made for a client, kept so UNDO can put it back."""

    id: int | None = Field(default=None, primary_key=True)
    # Only the latest change can be undone, so there's one row per client.
    client_id: int = Field(foreign_key="client.id", unique=True)
    # What changed, for Jack's reply, like "INV-0244 marked as paid".
    description: str
    # The rows as they were before, as JSON: [{"table": "job", "id": 4, "fields": {...}}].
    before: str
    time: datetime = Field(default_factory=now_utc)


class AdminLogin(SQLModel, table=True):
    """James's admin access: a one-time link, or a logged-in browser. Only hashes are kept."""

    id: int | None = Field(default=None, primary_key=True)
    token_hash: str = Field(unique=True, index=True)
    # "link" until it's used to log in, then a separate "session" row for the browser.
    kind: str
    expires_at: datetime
    used_at: datetime | None = None


class HeldPhoto(SQLModel, table=True):
    """A photo sent with no caption, held for a few minutes until the tradesperson says what it's for.

    Only WhatsApp's link to the photo is kept, never the photo itself.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    link: str
    kind: str
    time: datetime = Field(default_factory=now_utc)


class HeldForward(SQLModel, table=True):
    """A customer's message or photo the tradesperson forwarded to Jack, held for a moment.

    WhatsApp sends each forwarded message as its own message, so they're held until the
    last one arrives, then read together as one enquiry. A photo keeps only WhatsApp's link.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    # The words of a forwarded message, or "" for a photo.
    text: str = ""
    # A forwarded photo's link and type, or "" for words.
    link: str = ""
    kind: str = ""
    time: datetime = Field(default_factory=now_utc)


class PendingQuestion(SQLModel, table=True):
    """Something Jack asked a client and is waiting to hear back about."""

    id: int | None = Field(default=None, primary_key=True)
    # One question at a time per client: a new one replaces the old.
    client_id: int = Field(foreign_key="client.id", unique=True)
    # What was asked, like "invoice_address", and which quote it's about.
    question: str
    quote_id: int
    time: datetime = Field(default_factory=now_utc)


# Columns added after their table was first made. create_all only makes missing
# tables, never missing columns, so these are added by hand: a small migration.


class SetupForm(SQLModel, table=True):
    """A new customer's setup form: a private link James sends, and their answers once sent.

    Only a hash of the link's code is kept, like the admin links, so a copy of the
    database can't be used to read or change someone's answers.
    """

    id: int | None = Field(default=None, primary_key=True)
    code_hash: str = Field(unique=True, index=True)
    # Who James made it for, like "Dave, plumber", so he knows whose answers they are.
    label: str
    created_at: datetime = Field(default_factory=now_utc)
    # Their answers as JSON, empty until they send the form.
    answers: str = ""
    sent_at: datetime | None = None
    # For forms made when someone pays online: a hash of their Stripe checkout, so each payment gets one form.
    stripe_session_hash: str | None = None
    # The Stripe subscription that payment started, passed on to the client James makes from the form.
    stripe_subscription: str = ""
    # The client made from this form, once James has added them. Until then None.
    client_id: int | None = None


class Backup(SQLModel, table=True):
    """Each time James downloads a backup, so the admin page can remind him when one's due."""

    id: int | None = Field(default=None, primary_key=True)
    taken_at: datetime = Field(default_factory=now_utc)


class Problem(SQLModel, table=True):
    """Something that went wrong, like a text that didn't send, for the admin page.

    Never a customer's name or number: just what happened, and for which client if known.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int | None = Field(default=None, index=True)
    text: str
    at: datetime = Field(default_factory=now_utc)


class Misunderstood(SQLModel, table=True):
    """A message from a tradesperson that Jack couldn't make sense of.

    Kept for MISUNDERSTOOD_DAYS so James can see what to teach Jack next. Phone numbers and
    other long numbers are taken out before it's saved.
    """

    id: int | None = Field(default=None, primary_key=True)
    client_id: int = Field(foreign_key="client.id", index=True)
    text: str
    time: datetime = Field(default_factory=now_utc)
