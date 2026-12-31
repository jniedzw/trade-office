import hashlib
from collections import Counter
import json
import os
import re
import secrets
import sqlite3
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete, inspect, text, update
from sqlmodel import Session, SQLModel, create_engine, select

# A local SQLite file unless .env says otherwise (on Render it's on the persistent disk).
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///trade_office.db")
engine = create_engine(DATABASE_URL)

# The privacy policy promises call records are deleted after 12 months.
RETENTION_DAYS = 365
# A WhatsApp alert that isn't delivered within this many minutes goes by SMS instead.
ALERT_WAIT_MINUTES = 2
# A caller only gets one text-back in this many hours, however often they ring.
REPEAT_HOURS = 24
# Jack forgets a question that hasn't been answered in this many hours.
QUESTION_HOURS = 24
# UNDO only works on a change made in the last this many hours.
UNDO_HOURS = 24
# A login link works for this many minutes, and a login lasts this many days.
LOGIN_LINK_MINUTES = 15
# A login lasts 30 days from the last time it's used, so someone who opens My page at least once a month
# stays logged in. That matters on iPhones, where the home screen app can't pick up a new login from Safari.
SESSION_DAYS = 30
# The cookie itself lasts longer; the database decides when a login has run out.
COOKIE_DAYS = 365
# Admin can change any client, so its logins are kept short.
ADMIN_SESSION_HOURS = 12


from quotes import deposit_asked, left_to_pay
from models import (  # noqa: F401  (kept here so `from database import Job` still works)
    Misunderstood,
    AccountantShare,
    AdminLogin,
    AiCall,
    Backup,
    Problem,
    BusinessDetails,
    Call,
    Client,
    Customer,
    Expense,
    Firm,
    FirmClient,
    FirmEnquiry,
    FirmLogin,
    FirmReceipt,
    FirmTrade,
    HeldForward,
    HeldPhoto,
    Invoice,
    Job,
    JobPhoto,
    JobRequest,
    SetupFormId,
    LoginLink,
    OptOut,
    PendingAlert,
    PendingQuestion,
    PriceItem,
    Quote,
    QuoteLine,
    ReceiptPhoto,
    SetupForm,
    SkipNumber,
    UndoStep,
    WebSession,
    WhatsAppAlerts,
    YearlyCheck,
    now_utc,
)


NEW_COLUMNS = [
    ("invoice", "sent_at", "DATETIME"),
    ("client", "last_seen_at", "DATETIME"),
    ("setupform", "stripe_session_hash", "VARCHAR"),
    ("setupform", "client_id", "INTEGER"),
    ("setupform", "stripe_subscription", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "stripe_subscription", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "live_since", "DATETIME"),
    ("businessdetails", "brand_colour", "VARCHAR NOT NULL DEFAULT '#b8975a'"),
    ("businessdetails", "contact", "VARCHAR NOT NULL DEFAULT ''"),
    ("quote", "job_id", "INTEGER"),
    ("invoice", "paid_at", "DATETIME"),
    ("job", "starts_at", "DATETIME"),
    ("job", "ends_on", "DATE"),
    ("client", "markup_percent", "INTEGER NOT NULL DEFAULT 0"),
    ("job", "number", "INTEGER"),
    ("quote", "number", "INTEGER"),
    ("businessdetails", "invoice_start", "INTEGER NOT NULL DEFAULT 1"),
    ("job", "done_at", "DATETIME"),
    ("quote", "customer_phone", "VARCHAR"),
    ("quote", "sent_at", "DATETIME"),
    ("quote", "accepted_at", "DATETIME"),
    ("invoice", "reminded_at", "DATETIME"),
    ("quote", "review_ok", "BOOLEAN NOT NULL DEFAULT 0"),
    ("job", "review_asked_at", "DATETIME"),
    ("businessdetails", "review_link", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "owner_name", "VARCHAR NOT NULL DEFAULT ''"),
    # Clients from before plans existed keep everything they had.
    ("client", "plan", "VARCHAR NOT NULL DEFAULT 'pro'"),
    ("businessdetails", "logo", "BLOB"),
    ("businessdetails", "quote_start", "INTEGER NOT NULL DEFAULT 1"),
    ("quote", "breakdown", "TEXT NOT NULL DEFAULT ''"),
    ("businessdetails", "show_breakdown", "BOOLEAN NOT NULL DEFAULT 0"),
    ("businessdetails", "pdf_style", "VARCHAR NOT NULL DEFAULT 'bold'"),
    ("businessdetails", "header_colour", "VARCHAR NOT NULL DEFAULT '#1a1a1a'"),
    ("client", "reminders_on", "BOOLEAN NOT NULL DEFAULT 1"),
    ("quote", "nudge_asked_at", "DATETIME"),
    ("quote", "nudged_at", "DATETIME"),
    ("job", "reminder_sent_at", "DATETIME"),
    # The feature switches start on, so existing clients carry on as before.
    ("client", "text_back_on", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("client", "nudges_on", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("client", "reviews_on", "BOOLEAN NOT NULL DEFAULT TRUE"),
    # Off to start with: chasing money is the owner's choice.
    ("client", "chase_payments_on", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("client", "last_customer", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "last_customer_at", "DATETIME"),
    ("client", "last_message", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "last_reply", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "last_reply_at", "DATETIME"),
    ("quote", "yearly_ok", "BOOLEAN NOT NULL DEFAULT 0"),
    ("quote", "deposit_pence", "INTEGER NOT NULL DEFAULT 0"),
    ("quote", "deposit_paid_at", "DATETIME"),
    # Off to start with: it's a public page, so putting it up is the owner's choice.
    ("client", "requests_on", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ("client", "request_code", "VARCHAR NOT NULL DEFAULT ''"),
    ("client", "request_link_on", "BOOLEAN NOT NULL DEFAULT TRUE"),
    ("firm", "leaving_at", "DATETIME"),
]


def add_missing_columns():
    """Add any column in NEW_COLUMNS that an existing table doesn't have yet."""
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table, column, definition in NEW_COLUMNS:
            existing = [col["name"] for col in inspector.get_columns(table)]
            if column not in existing:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def database_ok():
    """Return True if the database answers a simple question, for the health check."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def backup_bytes():
    """Return a copy of the whole SQLite database as bytes.

    SQLite's own backup copies it safely even while the app is writing to it,
    unlike copying the file, which could catch it halfway through a change.
    """
    raw = engine.raw_connection()
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "backup.db"
            target = sqlite3.connect(path)
            raw.driver_connection.backup(target)
            target.close()
            return path.read_bytes()
    finally:
        raw.close()


def create_tables():
    """Create any tables that don't exist yet, then add any new columns."""
    SQLModel.metadata.create_all(engine)
    add_missing_columns()
    number_old_rows()


def next_number(session, model, client_id):
    """Return the client's next number for a job or quote: their highest so far, plus 1."""
    numbers = session.exec(select(model.number).where(model.client_id == client_id)).all()
    return max((n for n in numbers if n is not None), default=0) + 1


def number_old_rows():
    """Give a number to any job or quote saved before numbers existed, in the order they were made."""
    with Session(engine) as session:
        for model in (Job, Quote):
            rows = session.exec(select(model).where(model.number == None).order_by(model.id)).all()  # noqa: E711
            for row in rows:
                row.number = next_number(session, model, row.client_id)
                session.add(row)
                # flush, so the next row's next_number sees this one.
                session.flush()
        session.commit()


def get_client_by_number(twilio_number):
    """Return the client who owns this Twilio number, or None if nobody does."""
    with Session(engine) as session:
        statement = select(Client).where(Client.twilio_number == twilio_number)
        return session.exec(statement).first()


def log_call(client_id, caller, texted):
    """Save one missed call for this client."""
    with Session(engine) as session:
        session.add(Call(client_id=client_id, caller=caller, texted=texted))
        session.commit()


def active_clients():
    """Return every client who isn't paused."""
    with Session(engine) as session:
        return session.exec(select(Client).where(Client.active == True)).all()  # noqa: E712


def get_client_by_owner(owner_mobile):
    """Return the client with this mobile, or None if there isn't one."""
    with Session(engine) as session:
        statement = select(Client).where(Client.owner_mobile == owner_mobile)
        return session.exec(statement).first()


def whatsapp_alerts_on(client_id):
    """Return True if this client opted in to WhatsApp alerts."""
    with Session(engine) as session:
        statement = select(WhatsAppAlerts).where(WhatsAppAlerts.client_id == client_id)
        return session.exec(statement).first() is not None


def set_whatsapp_alerts(client_id, on):
    """Turn this client's WhatsApp alerts on or off."""
    with Session(engine) as session:
        statement = select(WhatsAppAlerts).where(WhatsAppAlerts.client_id == client_id)
        row = session.exec(statement).first()
        if on and row is None:
            session.add(WhatsAppAlerts(client_id=client_id))
        elif not on and row is not None:
            session.delete(row)
        session.commit()


def save_pending_alert(message_sid, client_id, body):
    """Remember a WhatsApp alert until it's delivered."""
    with Session(engine) as session:
        session.add(PendingAlert(message_sid=message_sid, client_id=client_id, body=body))
        session.commit()


def pop_pending_alert(message_sid):
    """Remove this alert and return its client ID and body, or None if it's gone."""
    with Session(engine) as session:
        statement = select(PendingAlert).where(PendingAlert.message_sid == message_sid)
        row = session.exec(statement).first()
        if row is None:
            return None
        result = (row.client_id, row.body)
        session.delete(row)
        session.commit()
        return result


def overdue_alert_sids():
    """Return the IDs of WhatsApp alerts that have waited too long."""
    cutoff = now_utc() - timedelta(minutes=ALERT_WAIT_MINUTES)
    with Session(engine) as session:
        statement = select(PendingAlert).where(PendingAlert.time < cutoff)
        return [row.message_sid for row in session.exec(statement).all()]


def get_client(client_id):
    """Return the client with this ID, or None."""
    with Session(engine) as session:
        return session.get(Client, client_id)


def save_quote(client_id, customer_name, title, job_code, total_pence, lines=(), job_id=None, breakdown=()):
    """Save a new draft quote and its scope of works, and return its ID.

    With a job_id, the job is marked as quoted in the same commit.
    """
    quote = Quote(
        client_id=client_id,
        customer_name=customer_name,
        title=title,
        job_code=job_code,
        total_pence=total_pence,
        job_id=job_id,
        breakdown=json.dumps(list(breakdown)) if breakdown else "",
    )
    with Session(engine) as session:
        _, quote.number = next_numbers(session, client_id)
        session.add(quote)
        # flush sends the quote to the database without committing, so it gets an ID
        # the lines can point to. One commit then saves all of it, or none of it.
        session.flush()
        for position, words in enumerate(lines):
            session.add(QuoteLine(quote_id=quote.id, position=position, text=words))
        set_job_status(session, job_id, "quoted")
        session.commit()
        return quote.id


def get_business_details(client_id):
    """Return this client's business details, or None if they haven't been added."""
    with Session(engine) as session:
        statement = select(BusinessDetails).where(BusinessDetails.client_id == client_id)
        return session.exec(statement).first()


def save_business_details(client_id, **details):
    """Add this client's business details, or replace the ones already saved."""
    with Session(engine) as session:
        statement = select(BusinessDetails).where(BusinessDetails.client_id == client_id)
        row = session.exec(statement).first() or BusinessDetails(client_id=client_id)
        for name, value in details.items():
            setattr(row, name, value)
        session.add(row)
        session.commit()


def set_logo(client_id, logo):
    """Save a client's logo (PNG bytes), or remove it with None. Return False if they have no details yet."""
    with Session(engine) as session:
        row = session.exec(select(BusinessDetails).where(BusinessDetails.client_id == client_id)).first()
        if row is None:
            return False
        row.logo = logo
        session.add(row)
        session.commit()
        return True


def update_quote(quote_id, customer_name, title, job_code, total_pence, lines, breakdown=()):
    """Replace a quote's details and lines, and make it a draft again."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        quote.customer_name = customer_name
        quote.title = title
        quote.job_code = job_code
        quote.total_pence = total_pence
        # A change can alter the total, so the old parts only stay if the change came with new ones.
        quote.breakdown = json.dumps(list(breakdown)) if breakdown else ""
        # A changed quote needs checking again before it's sent.
        quote.status = "draft"
        session.add(quote)
        old_lines = session.exec(select(QuoteLine).where(QuoteLine.quote_id == quote_id))
        for line in old_lines:
            session.delete(line)
        for position, words in enumerate(lines):
            session.add(QuoteLine(quote_id=quote_id, position=position, text=words))
        # One commit, so the quote never ends up with half its new lines.
        session.commit()


def finish_quote(client_id, quote_id):
    """Mark this client's quote as final and return it, or None if it isn't theirs."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        # Checking the owner stops one tradesperson finishing another's quote.
        if quote is None or quote.client_id != client_id:
            return None
        quote.status = "final"
        session.add(quote)
        session.commit()
        session.refresh(quote)
        return quote


def get_invoice(invoice_id):
    """Return the invoice with this ID, or None."""
    with Session(engine) as session:
        return session.get(Invoice, invoice_id)


def get_invoice_for_quote(quote_id):
    """Return the invoice already made from this quote, or None."""
    with Session(engine) as session:
        statement = select(Invoice).where(Invoice.quote_id == quote_id)
        return session.exec(statement).first()


def next_numbers(session, client_id):
    """Return the client's next (invoice number, quote number), the one rule both use.

    Numbers run in order with no gaps: the highest used so far plus one, but never below
    the number they asked to start from, if they already numbered their own.
    """
    details = session.exec(select(BusinessDetails).where(BusinessDetails.client_id == client_id)).first()
    invoices = session.exec(select(Invoice.number).where(Invoice.client_id == client_id)).all()
    next_invoice = max(max(invoices, default=0) + 1, details.invoice_start if details else 1)
    next_quote = max(next_number(session, Quote, client_id), details.quote_start if details else 1)
    return next_invoice, next_quote


def upcoming_numbers(client_id):
    """Return the client's next (invoice number, quote number), to show them."""
    with Session(engine) as session:
        return next_numbers(session, client_id)


def save_invoice(client_id, quote_id, customer_address):
    """Save an invoice with the client's next invoice number, and return it."""
    with Session(engine) as session:
        number, _ = next_numbers(session, client_id)
        invoice = Invoice(
            client_id=client_id,
            quote_id=quote_id,
            number=number,
            customer_address=customer_address,
        )
        session.add(invoice)
        set_job_status(session, session.get(Quote, quote_id).job_id, "invoiced")
        session.commit()
        session.refresh(invoice)
        return invoice


def set_job_status(session, job_id, status):
    """Move a job on to status, inside an open session. Does nothing without a job."""
    if job_id is not None:
        job = session.get(Job, job_id)
        job.status = status
        session.add(job)


def as_utc(moment):
    """Return a time from SQLite with its UTC timezone put back."""
    # SQLite stores times without a timezone, so they come back without one.
    return moment.replace(tzinfo=timezone.utc)


def unpaid_invoices(client_id):
    """Return this client's unpaid invoices, oldest first.

    Each is a dict with the invoice number, customer, amount and date.
    """
    with Session(engine) as session:
        statement = (
            select(Invoice, Quote)
            .where(Invoice.quote_id == Quote.id)
            .where(Invoice.client_id == client_id, Invoice.paid_at == None)  # noqa: E711
            .order_by(Invoice.time)
        )
        return [
            {
                "id": invoice.id,
                "number": invoice.number,
                "quote_id": quote.id,
                "customer_name": quote.customer_name,
                # What's still to come: the price, less any deposit already paid.
                "owed_pence": left_to_pay(quote),
                "time": as_utc(invoice.time),
                "reminded_at": as_utc(invoice.reminded_at) if invoice.reminded_at else None,
                "sent_at": as_utc(invoice.sent_at) if invoice.sent_at else None,
            }
            for invoice, quote in session.exec(statement).all()
        ]


def mark_invoice_sent(invoice_id, phone):
    """Record that an invoice was texted to the customer, and keep their mobile for reminders."""
    with Session(engine) as session:
        invoice = session.get(Invoice, invoice_id)
        invoice.sent_at = now_utc()
        quote = session.get(Quote, invoice.quote_id)
        if not quote.customer_phone:
            quote.customer_phone = phone
            session.add(quote)
        session.add(invoice)
        session.commit()


def mark_reminded(invoice_id):
    """Record that the customer was just sent a reminder about this invoice."""
    with Session(engine) as session:
        invoice = session.get(Invoice, invoice_id)
        invoice.reminded_at = now_utc()
        session.add(invoice)
        session.commit()


def mark_paid(client_id, number):
    """Mark this client's invoice as paid.

    Return "paid", "already paid", or None if they have no invoice with that number.
    """
    with Session(engine) as session:
        statement = select(Invoice).where(Invoice.client_id == client_id, Invoice.number == number)
        invoice = session.exec(statement).first()
        if invoice is None:
            return None
        if invoice.paid_at is not None:
            return "already paid"
        invoice.paid_at = now_utc()
        session.add(invoice)
        set_job_status(session, session.get(Quote, invoice.quote_id).job_id, "paid")
        session.commit()
        return "paid"


def ask_question(client_id, question, quote_id):
    """Remember that Jack asked this client something, replacing any older question."""
    with Session(engine) as session:
        statement = select(PendingQuestion).where(PendingQuestion.client_id == client_id)
        old = session.exec(statement).first()
        if old is not None:
            session.delete(old)
            # Delete first, so the new row doesn't clash with the old one's client_id.
            session.flush()
        session.add(PendingQuestion(client_id=client_id, question=question, quote_id=quote_id))
        session.commit()


def pop_question(client_id):
    """Forget this client's question and return (question, quote_id), or None.

    A question older than QUESTION_HOURS is forgotten without being returned.
    """
    with Session(engine) as session:
        statement = select(PendingQuestion).where(PendingQuestion.client_id == client_id)
        row = session.exec(statement).first()
        if row is None:
            return None
        # Read everything before deleting: after commit the row can't be read.
        result = (row.question, row.quote_id)
        # SQLite gives back times without a timezone, so add UTC before comparing.
        asked = row.time.replace(tzinfo=timezone.utc)
        session.delete(row)
        session.commit()
    if asked < now_utc() - timedelta(hours=QUESTION_HOURS):
        return None
    return result


def count_quotes_today(client_id):
    """Return how many quotes this client has made since midnight (UTC)."""
    midnight = now_utc().replace(hour=0, minute=0, second=0, microsecond=0)
    with Session(engine) as session:
        statement = select(Quote.id).where(Quote.client_id == client_id, Quote.time >= midnight)
        return len(session.exec(statement).all())


def save_job(client_id, customer_name, work, customer_phone=None, address=None):
    """Save a new job and return its ID."""
    job = Job(
        client_id=client_id,
        customer_name=customer_name,
        work=work,
        customer_phone=customer_phone,
        address=address,
    )
    with Session(engine) as session:
        job.number = next_number(session, Job, client_id)
        session.add(job)
        session.commit()
        session.refresh(job)
        return job.id


def book_job(job_id, starts_at, ends_on=None):
    """Book a job in for starts_at (any timezone; saved as UTC), maybe running to ends_on."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.starts_at = starts_at.astimezone(timezone.utc)
        job.ends_on = ends_on
        # A new time means a new reminder for the customer.
        job.reminder_sent_at = None
        # A job that's already been invoiced or paid keeps that status.
        if job.status in ("logged", "quoted"):
            job.status = "booked"
        session.add(job)
        session.commit()


def booked_jobs(client_id, since):
    """Return this client's jobs booked to start in the 60 days before since, or later.

    A long job that started earlier can still be running, so the diary picks the days.
    """
    with Session(engine) as session:
        statement = select(Job).where(
            Job.client_id == client_id,
            Job.starts_at >= since - timedelta(days=60),
            Job.status != "cancelled",
        )
        return session.exec(statement).all()


def record_ai_call(client_id, purpose, model, input_tokens, output_tokens, seconds):
    """Save the details of one AI call."""
    with Session(engine) as session:
        session.add(
            AiCall(
                client_id=client_id,
                purpose=purpose,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                seconds=seconds,
            )
        )
        session.commit()


def count_ai_calls(client_id, since):
    """Return how many AI calls a client has made since a time."""
    with Session(engine) as session:
        statement = select(AiCall.id).where(AiCall.client_id == client_id, AiCall.time >= since)
        return len(session.exec(statement).all())


def ai_calls_since(since):
    """Return every AI call since a time, oldest first."""
    with Session(engine) as session:
        statement = select(AiCall).where(AiCall.time >= since).order_by(AiCall.time)
        return session.exec(statement).all()


def everything_for(client_id):
    """Return all of a client's jobs, quotes, invoices, prices and expenses, oldest first."""
    with Session(engine) as session:
        jobs = session.exec(select(Job).where(Job.client_id == client_id).order_by(Job.time)).all()
        quotes = session.exec(select(Quote).where(Quote.client_id == client_id).order_by(Quote.time)).all()
        invoices = session.exec(
            select(Invoice, Quote)
            .where(Invoice.quote_id == Quote.id, Invoice.client_id == client_id)
            .order_by(Invoice.number)
        ).all()
        customers = session.exec(select(Customer).where(Customer.client_id == client_id).order_by(Customer.name)).all()
        photo_job_ids = session.exec(select(JobPhoto.job_id).where(JobPhoto.client_id == client_id)).all()
        requests = session.exec(select(JobRequest.job_id, JobRequest.details).where(JobRequest.client_id == client_id)).all()
    return {
        "jobs": jobs, "quotes": quotes, "invoices": invoices, "prices": get_prices(client_id),
        "customers": customers, "photo_counts": Counter(photo_job_ids),
        "expenses": expenses_for(client_id), "receipt_ids": expenses_with_photos(client_id),
        # What each customer wrote on the request page, by the job it became.
        "requests": {job_id: details for job_id, details in requests},
    }


def photos_for(client_id):
    """Return all of a client's job photos as (job id, JPEG bytes), by job then oldest first."""
    with Session(engine) as session:
        return session.exec(
            select(JobPhoto.job_id, JobPhoto.data).where(JobPhoto.client_id == client_id).order_by(JobPhoto.job_id, JobPhoto.id)
        ).all()


def hash_token(token):
    """Return the hash we store in place of a secret token."""
    return hashlib.sha256(token.encode()).hexdigest()


def create_login_link(client_id):
    """Save a new one-time login link for this client, and return its secret token."""
    token = secrets.token_urlsafe(32)
    with Session(engine) as session:
        session.add(
            LoginLink(
                token_hash=hash_token(token),
                client_id=client_id,
                expires_at=now_utc() + timedelta(minutes=LOGIN_LINK_MINUTES),
            )
        )
        session.commit()
    return token


def use_login_link(token):
    """Use up a login link. Return its client ID, or None if it's unknown, used or expired."""
    with Session(engine) as session:
        statement = select(LoginLink).where(LoginLink.token_hash == hash_token(token))
        link = session.exec(statement).first()
        if link is None or link.used_at is not None or as_utc(link.expires_at) < now_utc():
            return None
        link.used_at = now_utc()
        session.add(link)
        session.commit()
        return link.client_id


def start_web_session(client_id):
    """Log a browser in for SESSION_DAYS. Return the secret token for its cookie."""
    token = secrets.token_urlsafe(32)
    with Session(engine) as session:
        session.add(
            WebSession(
                token_hash=hash_token(token),
                client_id=client_id,
                expires_at=now_utc() + timedelta(days=SESSION_DAYS),
            )
        )
        session.commit()
    return token


def client_for_session(token):
    """Return the active client logged in with this cookie, or None."""
    if not token:
        return None
    with Session(engine) as session:
        statement = select(WebSession).where(WebSession.token_hash == hash_token(token))
        web_session = session.exec(statement).first()
        if web_session is None or as_utc(web_session.expires_at) < now_utc():
            return None
        client = session.get(Client, web_session.client_id)
        # A paused client can't use their page either.
        if client is None or not client.active:
            return None
        # Used again: another 30 days from now. At most once a day, to save writing on every page.
        renewed = now_utc() + timedelta(days=SESSION_DAYS)
        if renewed - as_utc(web_session.expires_at) > timedelta(days=1):
            web_session.expires_at = renewed
            session.add(web_session)
            session.commit()
            session.refresh(client)
        return client


def end_web_session(token):
    """Log this cookie out, if it's logged in."""
    with Session(engine) as session:
        statement = select(WebSession).where(WebSession.token_hash == hash_token(token or ""))
        web_session = session.exec(statement).first()
        if web_session is not None:
            session.delete(web_session)
            session.commit()


def name_key(name):
    """Return the key that says two names are the same customer, like "mrs jones"."""
    return name.strip().lower()


def customers_for(client_id):
    """Return this client's customers, from their jobs and quotes, most recent first.

    Each is a dict: id, name, phone, address, notes, how many jobs, and when we last
    saw them. A customer seen for the first time gets a Customer row, so they have an id.
    """
    data = everything_for(client_id)
    customers = {}
    # Oldest first, so the newest phone number and address win.
    records = sorted(data["jobs"] + data["quotes"], key=lambda record: as_utc(record.time))
    for record in records:
        customer = customers.setdefault(
            name_key(record.customer_name),
            {"name": record.customer_name, "phone": None, "address": None, "jobs": 0},
        )
        if isinstance(record, Job):
            customer["jobs"] += 1
            customer["phone"] = record.customer_phone or customer["phone"]
            customer["address"] = record.address or customer["address"]
        customer["last_seen"] = as_utc(record.time)

    with Session(engine) as session:
        saved = {row.name_key: row for row in session.exec(select(Customer).where(Customer.client_id == client_id))}
        for key, customer in customers.items():
            if key not in saved:
                saved[key] = Customer(client_id=client_id, name=customer["name"], name_key=key)
                session.add(saved[key])
        session.commit()
        for key, customer in customers.items():
            row = saved[key]
            # What the tradesperson typed on their page beats what was on the jobs.
            customer.update(
                id=row.id, notes=row.notes,
                phone=row.phone or customer["phone"], address=row.address or customer["address"],
            )
    return sorted(customers.values(), key=lambda customer: customer["last_seen"], reverse=True)


def get_customer(client_id, customer_id):
    """Return this client's customer with this id, with their jobs, quotes and invoices, or None.

    The client_id check means one client can never open another's customer.
    """
    for customer in customers_for(client_id):
        if customer["id"] == customer_id:
            break
    else:
        return None
    key = name_key(customer["name"])
    data = everything_for(client_id)
    customer["job_list"] = [job for job in reversed(data["jobs"]) if name_key(job.customer_name) == key]
    customer["quote_list"] = [quote for quote in reversed(data["quotes"]) if name_key(quote.customer_name) == key]
    customer["invoice_list"] = [
        (invoice, quote) for invoice, quote in reversed(data["invoices"]) if name_key(quote.customer_name) == key
    ]
    return customer


def save_customer_notes(client_id, customer_id, notes):
    """Save the notes for this client's customer."""
    with Session(engine) as session:
        row = session.get(Customer, customer_id)
        if row and row.client_id == client_id:
            row.notes = notes
            session.add(row)
            session.commit()


def save_customer_details(client_id, customer_id, phone, address):
    """Save a customer's phone and address, and put them on their open jobs too.

    Open jobs get them so Today's Call and Directions buttons use the new ones.
    Finished jobs and invoices keep what they had: they're a record of what happened.
    """
    with Session(engine) as session:
        row = session.get(Customer, customer_id)
        if row is None or row.client_id != client_id:
            return
        row.phone, row.address = phone, address
        session.add(row)
        jobs = session.exec(select(Job).where(Job.client_id == client_id, Job.status.in_(OPEN_JOB))).all()
        for job in jobs:
            if name_key(job.customer_name) == row.name_key:
                job.customer_phone, job.address = phone, address
                session.add(job)
        session.commit()


def remember_customer(client_id, name):
    """Remember who the client was just talking about, so a follow-up can say "her" or "him"."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        if client is None:
            return
        client.last_customer, client.last_customer_at = name, now_utc()
        session.add(client)
        session.commit()


# A link in Jack's reply, like a login link, which mustn't be kept.
A_LINK = re.compile(r"https?://\S+")


def remember_exchange(client_id, message, reply):
    """Keep the client's last message and Jack's answer, so "why?" can be explained.

    Only the latest is kept, and links are taken out so a login link isn't stored.
    """
    with Session(engine) as session:
        client = session.get(Client, client_id)
        if client is None:
            return
        client.last_message = message.strip()[:500]
        client.last_reply = A_LINK.sub("[link]", reply or "")[:1000]
        client.last_reply_at = now_utc()
        session.add(client)
        session.commit()


def recent_exchange(client):
    """Return (their last message, Jack's answer) from the last half hour, or None."""
    if not client.last_reply or client.last_reply_at is None:
        return None
    if now_utc() - as_utc(client.last_reply_at) > timedelta(minutes=FOLLOW_ON_MINUTES):
        return None
    return client.last_message, client.last_reply


# How long "her" or "him" still means the last customer: after this it could be anyone.
FOLLOW_ON_MINUTES = 30


def recent_customer(client):
    """Return the customer this client was talking about in the last half hour, or ""."""
    if not client.last_customer or client.last_customer_at is None:
        return ""
    if now_utc() - as_utc(client.last_customer_at) > timedelta(minutes=FOLLOW_ON_MINUTES):
        return ""
    return client.last_customer


def first_line(address):
    """The first line of an address in small letters, for telling two addresses apart."""
    return (address or "").strip().splitlines()[0].strip().lower() if (address or "").strip() else ""


def digits_of(phone):
    """Just the digits of a phone, with 07... and +447... counted the same."""
    digits = "".join(c for c in (phone or "") if c.isdigit())
    return "0" + digits[2:] if digits.startswith("44") else digits


def name_clash(client_id, name, phone, address, leave_out_job=None):
    """Return the customer already called this name if the phone or address is different, or None.

    Two different people with one name would otherwise become one customer, and a text
    meant for one could go to the other's phone. A blank phone or address isn't a clash.
    """
    key = name_key(name)
    with Session(engine) as session:
        row = session.exec(select(Customer).where(Customer.client_id == client_id, Customer.name_key == key)).first()
        jobs = session.exec(select(Job).where(Job.client_id == client_id).order_by(Job.id.desc())).all()
        quotes = session.exec(select(Quote).where(Quote.client_id == client_id).order_by(Quote.id.desc())).all()
    others = [job for job in jobs if name_key(job.customer_name) == key and job.id != leave_out_job]
    their_quotes = [quote for quote in quotes if name_key(quote.customer_name) == key]
    if not others and not their_quotes:
        return None
    # What we have for them now: their page first, then their newest job or quote.
    phone_now = (row.phone if row else None) or next((job.customer_phone for job in others if job.customer_phone), None) \
        or next((quote.customer_phone for quote in their_quotes if quote.customer_phone), None)
    address_now = (row.address if row else None) or next((job.address for job in others if job.address), None)
    new_phone, old_phone = digits_of(phone), digits_of(phone_now)
    new_address, old_address = first_line(address), first_line(address_now)
    if (new_phone and old_phone and new_phone != old_phone) or (new_address and old_address and new_address != old_address):
        return {"name": others[0].customer_name if others else their_quotes[0].customer_name,
                "phone": phone_now, "address": address_now, "id": row.id if row else None}
    return None


def set_job_customer_name(client_id, job_id, name):
    """Give a job a different customer name, for when it turned out to be someone new."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.client_id != client_id:
            return
        job.customer_name = name
        session.add(job)
        session.commit()


def set_quote_customer(client_id, quote_id, name=None, phone=None):
    """Change a quote's customer name or phone, for this client's quote."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        if quote is None or quote.client_id != client_id:
            return
        if name:
            quote.customer_name = name
        if phone:
            quote.customer_phone = phone
        session.add(quote)
        session.commit()


def set_job_work(client_id, job_id, work):
    """Change what a job is, like "Boiler service", for this client's job."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.client_id != client_id:
            return
        job.work = work
        session.add(job)
        session.commit()


def latest_open_job(client_id, customer_name):
    """Return this customer's most recent job that isn't finished yet, or None."""
    key = name_key(customer_name)
    with Session(engine) as session:
        jobs = session.exec(select(Job).where(Job.client_id == client_id, Job.status.in_(OPEN_JOB))).all()
    theirs = [job for job in jobs if name_key(job.customer_name) == key]
    return max(theirs, key=lambda job: job.id) if theirs else None


def set_customer_address(client_id, customer_id, address):
    """Change just a customer's address, on their page and their open jobs. Their phone stays as it was."""
    with Session(engine) as session:
        row = session.get(Customer, customer_id)
        if row is None or row.client_id != client_id:
            return
        row.address = address
        session.add(row)
        jobs = session.exec(select(Job).where(Job.client_id == client_id, Job.status.in_(OPEN_JOB))).all()
        for job in jobs:
            if name_key(job.customer_name) == row.name_key:
                job.address = address
                session.add(job)
        session.commit()


def set_customer_phone(client_id, customer_id, phone):
    """Change just a customer's phone, on their page and their open jobs. Their address stays as it was."""
    with Session(engine) as session:
        row = session.get(Customer, customer_id)
        if row is None or row.client_id != client_id:
            return
        row.phone = phone
        session.add(row)
        jobs = session.exec(select(Job).where(Job.client_id == client_id, Job.status.in_(OPEN_JOB))).all()
        for job in jobs:
            if name_key(job.customer_name) == row.name_key:
                job.customer_phone = phone
                session.add(job)
        session.commit()


# How long a message Jack didn't understand is kept: long enough to spot patterns, no longer.
MISUNDERSTOOD_DAYS = 30
FIRM_ENQUIRY_DAYS = 90
# Runs of 6 or more digits, with spaces or dashes between allowed: phone numbers, sort codes, accounts.
LONG_NUMBER = re.compile(r"\+?\d(?:[\d -]{4,}\d)")


def save_misunderstood(client_id, text):
    """Keep a message Jack couldn't make sense of, with long numbers taken out."""
    cleaned = LONG_NUMBER.sub("[number]", text.strip())[:300]
    if not cleaned:
        return
    with Session(engine) as session:
        session.add(Misunderstood(client_id=client_id, text=cleaned))
        session.commit()


def misunderstood_messages(limit=50):
    """Return the newest messages Jack didn't understand, as (business name, text, time), newest first."""
    with Session(engine) as session:
        statement = (
            select(Misunderstood, Client)
            .where(Misunderstood.client_id == Client.id)
            .order_by(Misunderstood.id.desc())
            .limit(limit)
        )
        return [(client.business_name, row.text, as_utc(row.time)) for row, client in session.exec(statement).all()]


def get_job_by_number(client_id, number):
    """Return this client's job with this number (J4 is 4), or None."""
    with Session(engine) as session:
        statement = select(Job).where(Job.client_id == client_id, Job.number == number)
        return session.exec(statement).first()


def get_quote_by_number(client_id, number):
    """Return this client's quote with this number (Q12 is 12), or None."""
    with Session(engine) as session:
        statement = select(Quote).where(Quote.client_id == client_id, Quote.number == number)
        return session.exec(statement).first()


def quotes_for_customer(client_id, name):
    """Return this client's quotes for a customer, newest first. Ignores capitals."""
    with Session(engine) as session:
        quotes = session.exec(
            select(Quote).where(Quote.client_id == client_id).order_by(Quote.id.desc())
        ).all()
    return [quote for quote in quotes if same_customer(quote.customer_name, name)]


def same_customer(saved_name, typed_name):
    """Return True if a typed name matches a saved one.

    "jones" matches "Mrs Jones", and so does "mrs jones her quote", where the name
    is followed by other words.
    """
    saved, typed = saved_name.strip().lower(), typed_name.strip().lower()
    return typed != "" and saved != "" and (typed in saved or f"{saved} " in f"{typed} ")


# Jobs still to finish: done, invoiced, paid and cancelled jobs are past this.
OPEN_JOB = ("logged", "quoted", "booked")


def cancel_job(job_id):
    """Mark a job as cancelled. It's kept, but leaves the diary."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.status = "cancelled"
        session.add(job)
        session.commit()


def reopen_job(job_id):
    """Make a cancelled job an open one again."""
    with Session(engine) as session:
        set_job_status(session, job_id, "logged")
        session.commit()


def get_invoice_by_number(client_id, number):
    """Return this client's invoice with this number (INV-0244 is 244), or None."""
    with Session(engine) as session:
        statement = select(Invoice).where(Invoice.client_id == client_id, Invoice.number == number)
        return session.exec(statement).first()


# The tables UNDO can put back, by name.
UNDOABLE = {"job": Job, "quote": Quote, "invoice": Invoice}


def to_json_value(value):
    """Return a value that JSON can hold, keeping dates and times as tagged text."""
    if isinstance(value, datetime):
        return {"datetime": value.isoformat()}
    if isinstance(value, date):
        return {"date": value.isoformat()}
    return value


def from_json_value(value):
    """Undo to_json_value."""
    if isinstance(value, dict) and "datetime" in value:
        return datetime.fromisoformat(value["datetime"])
    if isinstance(value, dict) and "date" in value:
        return date.fromisoformat(value["date"])
    return value


def snapshot(table, row_id, fields):
    """Return how a row looks now, for the fields a change will touch."""
    with Session(engine) as session:
        row = session.get(UNDOABLE[table], row_id)
        state = {"table": table, "id": row_id, "fields": {f: to_json_value(getattr(row, f)) for f in fields}}
        if table == "quote":
            # A change rewrites a quote's lines too, so keep those.
            lines = session.exec(select(QuoteLine).where(QuoteLine.quote_id == row_id).order_by(QuoteLine.position))
            state["lines"] = [line.text for line in lines]
        return state


def remember_change(client_id, description, snapshots):
    """Keep the rows as they were before a change, so UNDO can put them back.

    Replaces whatever was remembered before: only the latest change can be undone.
    """
    with Session(engine) as session:
        old = session.exec(select(UndoStep).where(UndoStep.client_id == client_id)).first()
        if old is not None:
            session.delete(old)
            session.flush()
        session.add(UndoStep(client_id=client_id, description=description, before=json.dumps(snapshots)))
        session.commit()


def undo_last_change(client_id):
    """Put back the client's last remembered change. Return its description, or None."""
    with Session(engine) as session:
        step = session.exec(select(UndoStep).where(UndoStep.client_id == client_id)).first()
        if step is None:
            return None
        session.delete(step)
        if as_utc(step.time) < now_utc() - timedelta(hours=UNDO_HOURS):
            session.commit()
            return None
        for state in json.loads(step.before):
            row = session.get(UNDOABLE[state["table"]], state["id"])
            if row is None:
                # Deleted since, so there's nothing to put back.
                continue
            for field, value in state["fields"].items():
                setattr(row, field, from_json_value(value))
            session.add(row)
            if "lines" in state:
                old_lines = session.exec(select(QuoteLine).where(QuoteLine.quote_id == row.id))
                for line in old_lines:
                    session.delete(line)
                for position, words in enumerate(state["lines"]):
                    session.add(QuoteLine(quote_id=row.id, position=position, text=words))
        # One commit: the whole change comes back, or none of it.
        session.commit()
        return step.description


def jobs_for_customer(client_id, name, statuses=OPEN_JOB):
    """Return this client's jobs for a customer with one of these statuses, newest first."""
    with Session(engine) as session:
        jobs = session.exec(select(Job).where(Job.client_id == client_id).order_by(Job.id.desc())).all()
    return [job for job in jobs if job.status in statuses and same_customer(job.customer_name, name)]


def mark_job_done(job_id):
    """Mark a job as finished now. An invoiced or paid job keeps that status."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.done_at = now_utc()
        if job.status in OPEN_JOB:
            job.status = "done"
        session.add(job)
        session.commit()


def mark_quote_sent(quote_id, phone):
    """Record that a quote was texted to the customer at this mobile."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        quote.customer_phone = phone
        quote.sent_at = now_utc()
        session.add(quote)
        session.commit()


def accept_quote(quote_id, review_ok=False, yearly_ok=False):
    """Record that the customer accepted a quote, and whether they'll be asked for a review
    and reminded when a yearly job is next due.

    Return False if they'd already accepted it.
    """
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        if quote.accepted_at is not None:
            return False
        quote.accepted_at = now_utc()
        quote.review_ok = review_ok
        quote.yearly_ok = yearly_ok
        session.add(quote)
        session.commit()
        return True


# A review request goes this many hours after the job's marked done...
REVIEW_AFTER_HOURS = 20
# ...and not at all once this many days have passed.
REVIEW_WITHIN_DAYS = 7


def review_requests_due(now):
    """Return (job, quote) pairs whose customer said yes to a review and hasn't been asked yet."""
    with Session(engine) as session:
        statement = (
            select(Job, Quote)
            .where(Quote.job_id == Job.id, Quote.review_ok == True)  # noqa: E712
            .where(Job.done_at != None, Job.review_asked_at == None)  # noqa: E711
            .where(Job.done_at <= now - timedelta(hours=REVIEW_AFTER_HOURS))
            .where(Job.done_at >= now - timedelta(days=REVIEW_WITHIN_DAYS))
        )
        return session.exec(statement).all()


def mark_review_asked(job_id):
    """Record that the customer was asked for a review, so it isn't sent twice."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.review_asked_at = now_utc()
        session.add(job)
        session.commit()


# Quotes not accepted this many days after they were sent: Jack asks the owner about chasing them.
NUDGE_AFTER_DAYS = 3
# Older than this, and it's too late to chase, so Jack doesn't ask.
NUDGE_WITHIN_DAYS = 14


def quotes_to_chase(now):
    """Return sent quotes the customer hasn't accepted after a few days, that Jack hasn't asked about."""
    with Session(engine) as session:
        statement = (
            select(Quote)
            .where(Quote.status == "final", Quote.sent_at != None, Quote.accepted_at == None)  # noqa: E711
            .where(Quote.nudge_asked_at == None, Quote.nudged_at == None)  # noqa: E711
            .where(Quote.sent_at <= now - timedelta(days=NUDGE_AFTER_DAYS))
            .where(Quote.sent_at >= now - timedelta(days=NUDGE_WITHIN_DAYS))
        )
        return session.exec(statement).all()


# Accepted quotes older than this aren't offered by BOOK: they've been dealt with some other way.
BOOK_WITHIN_DAYS = 60


def quotes_to_book(client_id):
    """Return recent quotes customers have accepted whose job isn't booked or invoiced yet, newest first."""
    with Session(engine) as session:
        statement = (
            select(Quote)
            .where(Quote.client_id == client_id, Quote.accepted_at != None)  # noqa: E711
            .where(Quote.accepted_at >= now_utc() - timedelta(days=BOOK_WITHIN_DAYS))
            .order_by(Quote.accepted_at.desc())
        )
        quotes = session.exec(statement).all()
        invoiced = set(session.exec(select(Invoice.quote_id).where(Invoice.client_id == client_id)).all())
        # A quote made from a job counts until that job is booked; one with no job until it's invoiced.
        return [
            quote for quote in quotes
            if quote.id not in invoiced
            and (quote.job_id is None or session.get(Job, quote.job_id).status in ("logged", "quoted"))
        ]


def mark_quote(quote_id, field):
    """Record now in one of a quote's follow-up fields: nudge_asked_at or nudged_at."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        setattr(quote, field, now_utc())
        session.add(quote)
        session.commit()


def bookings_to_remind(now):
    """Return booked jobs starting in the next two days whose customer hasn't had a reminder.

    The caller picks out tomorrow's, in UK time.
    """
    with Session(engine) as session:
        statement = (
            select(Job)
            .where(Job.status == "booked", Job.reminder_sent_at == None)  # noqa: E711
            .where(Job.starts_at > now, Job.starts_at <= now + timedelta(days=2))
        )
        return session.exec(statement).all()


def mark_reminder_sent(job_id):
    """Record that the customer was reminded about their booking, so it's only sent once."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.reminder_sent_at = now_utc()
        session.add(job)
        session.commit()


# The Client columns that switch a feature on or off, as the Settings page names them.
SWITCHES = {
    "text_back": "text_back_on",
    "reminders": "reminders_on",
    "nudges": "nudges_on",
    "reviews": "reviews_on",
    "chasing": "chase_payments_on",
    "requests": "requests_on",
    "request_link": "request_link_on",
}


def set_switch(client_id, name, on):
    """Turn one of a client's features on or off, by its name in SWITCHES."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        # Only the names in SWITCHES, so a made-up name can't change any other column.
        setattr(client, SWITCHES[name], on)
        session.add(client)
        session.commit()


def set_reminders(client_id, on):
    """Turn a client's day-before reminders to customers on or off."""
    set_switch(client_id, "reminders", on)


def update_job(job_id, work, customer_phone, address, starts_at, ends_on):
    """Save a job's details as edited on the web page.

    starts_at None takes it out of the diary: it goes back to logged, or quoted if it has a quote.
    """
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.work, job.customer_phone, job.address = work, customer_phone, address
        if starts_at is not None:
            # A new time means a new reminder for the customer.
            if job.starts_at is None or starts_at.astimezone(timezone.utc) != as_utc(job.starts_at):
                job.reminder_sent_at = None
            job.starts_at, job.ends_on = starts_at.astimezone(timezone.utc), ends_on
            if job.status in ("logged", "quoted"):
                job.status = "booked"
        elif job.starts_at is not None:
            job.starts_at = job.ends_on = None
            if job.status == "booked":
                has_quote = session.exec(select(Quote).where(Quote.job_id == job_id)).first()
                job.status = "quoted" if has_quote else "logged"
        session.add(job)
        session.commit()


def can_delete_job(job_id):
    """Return True if a job has no quotes, so deleting it loses no business records."""
    return not quotes_for_job(job_id)


def delete_job(client_id, job_id):
    """Delete this client's job for good, if it has no quotes. Return True if it went."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.client_id != client_id or not can_delete_job(job_id):
            return False
        remove_job_parts(session, job_id)
        session.delete(job)
        session.commit()
        return True


def remove_quote(session, quote):
    """Delete a quote, its work lines and any question Jack asked about it, inside a session.

    Its job goes back to logged if this was its only quote and it isn't booked yet.
    """
    for row in session.exec(select(QuoteLine).where(QuoteLine.quote_id == quote.id)):
        session.delete(row)
    for row in session.exec(select(PendingQuestion).where(PendingQuestion.quote_id == quote.id)):
        session.delete(row)
    job = session.get(Job, quote.job_id) if quote.job_id else None
    session.delete(quote)
    session.flush()
    if job and job.status == "quoted" and not session.exec(select(Quote).where(Quote.job_id == job.id)).first():
        job.status = "logged"
        session.add(job)


def delete_quote(client_id, quote_id):
    """Delete this client's quote for good, if it hasn't been invoiced. Return True if it went.

    Invoiced quotes stay, and so do ones with a deposit paid: they're records a business has to keep.
    """
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        if quote is None or quote.client_id != client_id or quote.deposit_paid_at or get_invoice_for_quote(quote_id):
            return False
        remove_quote(session, quote)
        session.commit()
        return True


def delete_customer(client_id, customer_id):
    """Delete a customer with every job and quote for them, if none has been invoiced or had a deposit. Return True if they went.

    Only their exact name counts, so deleting "Mrs Jones" never touches "Mr Jones".
    A STOP they sent is kept, so they're still never texted.
    """
    customer = get_customer(client_id, customer_id)
    if customer is None or customer["invoice_list"] or any(quote.deposit_paid_at for quote in customer["quote_list"]):
        return False
    with Session(engine) as session:
        for quote in customer["quote_list"]:
            remove_quote(session, session.get(Quote, quote.id))
        for job in customer["job_list"]:
            remove_job_parts(session, job.id)
            session.delete(session.get(Job, job.id))
        row = session.get(Customer, customer_id)
        if row is not None:
            session.delete(row)
        session.commit()
        return True


def add_job_photo(client_id, job_id, data):
    """Save a cleaned photo on a job. Return False if the job already has the most it can."""
    from photos import MAX_PER_JOB

    with Session(engine) as session:
        if len(session.exec(select(JobPhoto.id).where(JobPhoto.job_id == job_id)).all()) >= MAX_PER_JOB:
            return False
        session.add(JobPhoto(client_id=client_id, job_id=job_id, data=data))
        session.commit()
        return True


def job_photo_ids(job_id):
    """Return the ids of a job's photos, oldest first."""
    with Session(engine) as session:
        return session.exec(select(JobPhoto.id).where(JobPhoto.job_id == job_id).order_by(JobPhoto.id)).all()


def get_job_photo(client_id, job_id, photo_id):
    """Return this client's photo on this job, or None."""
    with Session(engine) as session:
        photo = session.get(JobPhoto, photo_id)
        return photo if photo and photo.client_id == client_id and photo.job_id == job_id else None


def delete_job_photo(client_id, job_id, photo_id):
    """Delete one photo from a job. Return True if it went."""
    with Session(engine) as session:
        photo = session.get(JobPhoto, photo_id)
        if photo is None or photo.client_id != client_id or photo.job_id != job_id:
            return False
        session.delete(photo)
        session.commit()
        return True


def remove_job_parts(session, job_id):
    """Delete every photo on a job, and its yearly check, inside a session, when the job itself goes."""
    session.exec(delete(JobPhoto).where(JobPhoto.job_id == job_id))
    session.exec(delete(YearlyCheck).where(YearlyCheck.job_id == job_id))
    session.exec(delete(JobRequest).where(JobRequest.job_id == job_id))


# Receipts and expenses (Pro Plus). expenses.py has the categories and the tax quarters.


def set_request_code(client_id, code):
    """Give a client the address of their request page, unless they have one. Return the one they have."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        if not client.request_code:
            client.request_code = code
            session.add(client)
            session.commit()
        return client.request_code


def get_client_by_request_code(code):
    """Return the client whose request page has this address, or None."""
    if not code:
        return None
    with Session(engine) as session:
        return session.exec(select(Client).where(Client.request_code == code)).first()


def save_request(client_id, name, phone, address, work, details, suits, urgent):
    """Save a customer's request as a new job, and return the job's ID. Both are saved, or neither."""
    with Session(engine) as session:
        job = Job(client_id=client_id, customer_name=name, customer_phone=phone, address=address, work=work,
                  number=next_number(session, Job, client_id))
        session.add(job)
        # flush gives the job its ID before anything is committed.
        session.flush()
        session.add(JobRequest(client_id=client_id, job_id=job.id, details=details, suits=suits, urgent=urgent))
        session.commit()
        return job.id


def request_for_job(client_id, job_id):
    """Return what the customer sent for this client's job, or None if it didn't come from their page."""
    with Session(engine) as session:
        return session.exec(
            select(JobRequest).where(JobRequest.client_id == client_id, JobRequest.job_id == job_id)
        ).first()


def requests_since(client_id, since):
    """Return this client's (request, job) pairs since a time, newest first."""
    with Session(engine) as session:
        return session.exec(
            select(JobRequest, Job).where(JobRequest.job_id == Job.id, JobRequest.client_id == client_id, JobRequest.time >= since)
            .order_by(JobRequest.id.desc())
        ).all()


def new_requests(client_id):
    """Return the (request, job) pairs still waiting to be dealt with, oldest first: not quoted, booked or cancelled."""
    with Session(engine) as session:
        return session.exec(
            select(JobRequest, Job).where(JobRequest.job_id == Job.id, JobRequest.client_id == client_id, Job.status == "logged")
            .order_by(JobRequest.id)
        ).all()


def mark_request_told(job_id, booked_for=None):
    """Note that the customer was texted their booking time, or with no time, that it can't be done."""
    with Session(engine) as session:
        request = session.exec(select(JobRequest).where(JobRequest.job_id == job_id)).first()
        if request is None:
            return
        if booked_for is None:
            request.told_no_at = now_utc()
        else:
            request.told_time, request.told_no_at = booked_for, None
        session.add(request)
        session.commit()


def hold_receipt_photo(client_id, data):
    """Keep a cleaned receipt photo while Jack waits for YES, and return its ID."""
    with Session(engine) as session:
        row = ReceiptPhoto(client_id=client_id, data=data)
        session.add(row)
        session.commit()
        return row.id


def forget_receipt_photo(client_id, photo_id):
    """Delete a held receipt photo the tradesperson didn't want saved."""
    with Session(engine) as session:
        session.exec(
            delete(ReceiptPhoto).where(
                ReceiptPhoto.id == photo_id, ReceiptPhoto.client_id == client_id, ReceiptPhoto.expense_id == None  # noqa: E711
            )
        )
        session.commit()


def save_expense(client_id, spent_on, shop, total_pence, category, vat_pence=0, photo_id=None):
    """Save an expense and return its ID. A held photo of this client's is kept with it."""
    with Session(engine) as session:
        expense = Expense(
            client_id=client_id, spent_on=spent_on, shop=shop, total_pence=total_pence,
            vat_pence=vat_pence, category=category,
        )
        session.add(expense)
        session.flush()
        photo = session.get(ReceiptPhoto, photo_id) if photo_id else None
        if photo is not None and photo.client_id == client_id and photo.expense_id is None:
            photo.expense_id = expense.id
            session.add(photo)
        session.commit()
        return expense.id


def expenses_for(client_id, start=None, end=None):
    """Return a client's expenses, oldest first: those from start up to (not including) end, if given."""
    with Session(engine) as session:
        statement = select(Expense).where(Expense.client_id == client_id)
        if start is not None:
            statement = statement.where(Expense.spent_on >= start)
        if end is not None:
            statement = statement.where(Expense.spent_on < end)
        return session.exec(statement.order_by(Expense.spent_on, Expense.id)).all()


def get_expense(client_id, expense_id):
    """Return this client's expense, or None."""
    with Session(engine) as session:
        expense = session.get(Expense, expense_id)
        return expense if expense and expense.client_id == client_id else None


def delete_expense(client_id, expense_id):
    """Delete one of this client's expenses and its photo. Return True if it went."""
    with Session(engine) as session:
        expense = session.get(Expense, expense_id)
        if expense is None or expense.client_id != client_id:
            return False
        session.exec(delete(ReceiptPhoto).where(ReceiptPhoto.expense_id == expense_id))
        session.delete(expense)
        session.commit()
        return True


def receipt_photo_for(client_id, expense_id):
    """Return the JPEG of this client's receipt for an expense, or None."""
    with Session(engine) as session:
        return session.exec(
            select(ReceiptPhoto.data).where(ReceiptPhoto.client_id == client_id, ReceiptPhoto.expense_id == expense_id)
        ).first()


def expenses_with_photos(client_id):
    """Return the IDs of a client's expenses that have a receipt photo, without loading the photos."""
    with Session(engine) as session:
        return set(session.exec(
            select(ReceiptPhoto.expense_id).where(ReceiptPhoto.client_id == client_id, ReceiptPhoto.expense_id != None)  # noqa: E711
        ).all())


def receipt_photos_for(client_id):
    """Return every saved receipt photo of a client as (expense, JPEG bytes), oldest first."""
    with Session(engine) as session:
        return session.exec(
            select(Expense, ReceiptPhoto.data)
            .where(ReceiptPhoto.expense_id == Expense.id, Expense.client_id == client_id)
            .order_by(Expense.spent_on, Expense.id)
        ).all()


def deposits_between(client_id, start, end):
    """Return a client's quotes whose deposit was paid from start up to end (both UTC), oldest first."""
    with Session(engine) as session:
        return session.exec(
            select(Quote).where(Quote.client_id == client_id, Quote.deposit_paid_at >= start, Quote.deposit_paid_at < end)
            .order_by(Quote.deposit_paid_at)
        ).all()


def money_in(client_id, start, end):
    """Return everything customers paid from start up to end (both UTC), in pence.

    Each payment counts on the day it arrived: deposits, then the rest when the invoice is paid.
    """
    return (sum(left_to_pay(quote) for _, quote in paid_invoices_between(client_id, start, end))
            + sum(quote.deposit_pence for quote in deposits_between(client_id, start, end)))


def deposits_waiting(client_id):
    """Return quotes customers have accepted whose deposit hasn't come in, oldest first. Not invoiced ones."""
    with Session(engine) as session:
        invoiced = select(Invoice.quote_id).where(Invoice.client_id == client_id)
        quotes = session.exec(
            select(Quote).where(Quote.client_id == client_id, Quote.accepted_at != None, Quote.deposit_pence > 0)  # noqa: E711
            .where(Quote.deposit_paid_at == None, Quote.id.not_in(invoiced)).order_by(Quote.accepted_at)  # noqa: E711
        ).all()
    return [quote for quote in quotes if deposit_asked(quote)]


def set_deposit(quote_id, pence, paid):
    """Save a quote's deposit. Paid now if paid is True, and a finished quote then counts as accepted."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        quote.deposit_pence = pence
        quote.deposit_paid_at = now_utc() if paid else None
        if paid and quote.status == "final" and quote.accepted_at is None:
            quote.accepted_at = now_utc()
        session.add(quote)
        session.commit()


def paid_invoices_between(client_id, start, end):
    """Return a client's invoices paid from start up to end (both UTC), as (invoice, quote), oldest first."""
    with Session(engine) as session:
        return session.exec(
            select(Invoice, Quote)
            .where(Invoice.quote_id == Quote.id, Invoice.client_id == client_id)
            .where(Invoice.paid_at >= start, Invoice.paid_at < end)
            .order_by(Invoice.paid_at)
        ).all()


# Private links for a client's accountant (Pro Plus). accountant.py has the rest.


def add_accountant_share(client_id, start, end, expires_at):
    """Save a new link for the accountant, and return it."""
    with Session(engine) as session:
        # Whole seconds, because the link's own expiry time is in whole seconds and the two must match.
        share = AccountantShare(client_id=client_id, code=secrets.token_urlsafe(12), start=start, end=end,
                                expires_at=expires_at.replace(microsecond=0))
        session.add(share)
        session.commit()
        session.refresh(share)
        return share


def accountant_shares(client_id, working_at):
    """Return a client's links that will still work at this time, newest first."""
    with Session(engine) as session:
        return session.exec(
            select(AccountantShare).where(AccountantShare.client_id == client_id, AccountantShare.expires_at > working_at)
            .order_by(AccountantShare.id.desc())
        ).all()


def get_accountant_share(code):
    """Return the link with this code, or None if it's been turned off or never existed."""
    with Session(engine) as session:
        return session.exec(select(AccountantShare).where(AccountantShare.code == code)).first()


def mark_share_downloaded(share_id):
    """Note that the accountant has just downloaded something."""
    with Session(engine) as session:
        session.exec(update(AccountantShare).where(AccountantShare.id == share_id).values(downloaded_at=now_utc()))
        session.commit()


def remove_accountant_share(client_id, share_id):
    """Turn off one of this client's links. Return True if it was theirs and it went."""
    with Session(engine) as session:
        gone = session.exec(
            delete(AccountantShare).where(AccountantShare.id == share_id, AccountantShare.client_id == client_id)
        ).rowcount
        session.commit()
        return gone > 0


# Yearly checks, like gas safety checks (Pro Plus). yearly.py has the rest.


def set_yearly(client_id, job_id, kind, what, due_on, customer_ok=False):
    """Mark this client's job as a yearly one, or change it, and return the check's ID (None if not their job).

    customer_ok records that the tradesperson says the customer agreed to a reminder. It only
    ever turns consent on: marking the job again without it doesn't take back what was said.
    """
    with Session(engine) as session:
        job = session.get(Job, job_id)
        if job is None or job.client_id != client_id:
            return None
        check = session.exec(select(YearlyCheck).where(YearlyCheck.job_id == job_id)).first()
        if check is None:
            check = YearlyCheck(client_id=client_id, job_id=job_id, kind=kind, what=what, due_on=due_on)
        check.kind, check.what, check.due_on = kind, what, due_on
        if customer_ok and not check.customer_ok:
            check.customer_ok, check.consent_at = True, now_utc()
        session.add(check)
        session.commit()
        return check.id


def yearly_for_job(client_id, job_id):
    """Return this client's yearly check on a job, or None."""
    with Session(engine) as session:
        return session.exec(
            select(YearlyCheck).where(YearlyCheck.job_id == job_id, YearlyCheck.client_id == client_id)
        ).first()


def get_yearly(client_id, check_id):
    """Return this client's yearly check, or None."""
    with Session(engine) as session:
        check = session.get(YearlyCheck, check_id)
        return check if check and check.client_id == client_id else None


def remove_yearly(client_id, job_id):
    """Stop a job being a yearly one. Return True if it was."""
    with Session(engine) as session:
        result = session.exec(delete(YearlyCheck).where(YearlyCheck.job_id == job_id, YearlyCheck.client_id == client_id))
        session.commit()
        return result.rowcount > 0


def yearly_due(client_id, start, end):
    """Return this client's yearly checks not texted yet, due from start up to end, soonest first."""
    with Session(engine) as session:
        return session.exec(
            select(YearlyCheck)
            .where(YearlyCheck.client_id == client_id, YearlyCheck.sent_at == None)  # noqa: E711
            .where(YearlyCheck.due_on >= start, YearlyCheck.due_on < end)
            .order_by(YearlyCheck.due_on, YearlyCheck.id)
        ).all()


def yearly_to_ask(start, end):
    """Return every client's yearly checks due from start up to end that Jack hasn't asked about or sent."""
    with Session(engine) as session:
        return session.exec(
            select(YearlyCheck)
            .where(YearlyCheck.asked_at == None, YearlyCheck.sent_at == None)  # noqa: E711
            .where(YearlyCheck.due_on >= start, YearlyCheck.due_on < end)
            .order_by(YearlyCheck.client_id, YearlyCheck.due_on)
        ).all()


def mark_yearly(check_id, field):
    """Record the time now in a yearly check's asked_at or sent_at, so it's never done twice."""
    with Session(engine) as session:
        check = session.get(YearlyCheck, check_id)
        setattr(check, field, now_utc())
        session.add(check)
        session.commit()


def yearly_consent(check):
    """Return how the customer agreed to a yearly reminder: "trade", "quote", or "" if they haven't."""
    if check.customer_ok:
        return "trade"
    return "quote" if any(quote.yearly_ok for quote in quotes_for_job(check.job_id)) else ""


def quotes_for_job(job_id):
    """Return every quote made for a job."""
    with Session(engine) as session:
        return session.exec(select(Quote).where(Quote.job_id == job_id)).all()


def month_stats(client_id, start, end):
    """Return what Ask Jack did for a client from start up to end (both UTC), as counts and pence.

    Used for the monthly round-up and the admin page.
    """
    with Session(engine) as session:
        def count(model, field):
            statement = select(model).where(model.client_id == client_id, field >= start, field < end)
            return session.exec(statement).all()

        calls = count(Call, Call.time)
        accepted = count(Quote, Quote.accepted_at)
        # Receipts saved in this time, whatever day is on them.
        receipts = count(Expense, Expense.time)
        return {
            "calls": len(calls),
            "texted": sum(1 for call in calls if call.texted),
            "jobs": len(count(Job, Job.time)),
            "quotes_sent": len(count(Quote, Quote.sent_at)),
            "accepted": len(accepted),
            "accepted_pence": sum(quote.total_pence for quote in accepted),
            "paid_pence": money_in(client_id, start, end),
            "reviews": len(count(Job, Job.review_asked_at)),
            "receipts": len(receipts),
            "spent_pence": sum(expense.total_pence for expense in receipts),
        }


# Quotes older than this without an answer have gone cold, so QUOTES and SEND leave them out.
OPEN_WITHIN_DAYS = 60


def open_quotes(client_id):
    """Return this client's recent quotes not accepted or invoiced yet, newest first."""
    with Session(engine) as session:
        invoiced = select(Invoice.quote_id).where(Invoice.client_id == client_id)
        statement = (
            select(Quote)
            .where(Quote.client_id == client_id, Quote.accepted_at == None)  # noqa: E711
            .where(Quote.id.not_in(invoiced))
            .where(Quote.time >= now_utc() - timedelta(days=OPEN_WITHIN_DAYS))
            .order_by(Quote.id.desc())
        )
        return session.exec(statement).all()


def quotes_to_invoice(client_id):
    """Return recent final quotes with no invoice yet: accepted ones first, then newest first."""
    with Session(engine) as session:
        invoiced = select(Invoice.quote_id).where(Invoice.client_id == client_id)
        statement = (
            select(Quote)
            .where(Quote.client_id == client_id, Quote.status == "final")
            .where(Quote.id.not_in(invoiced))
            .where(Quote.time >= now_utc() - timedelta(days=OPEN_WITHIN_DAYS))
            .order_by(Quote.id.desc())
        )
        quotes = session.exec(statement).all()
    # sorted keeps the newest-first order within each part.
    return sorted(quotes, key=lambda quote: quote.accepted_at is None)


def quotes_waiting(client_id):
    """Return this client's quotes sent to a customer but not yet accepted, oldest first."""
    with Session(engine) as session:
        statement = (
            select(Quote)
            .where(Quote.client_id == client_id, Quote.sent_at != None)  # noqa: E711
            .where(Quote.accepted_at == None)  # noqa: E711
            .order_by(Quote.sent_at)
        )
        return session.exec(statement).all()


def link_quote_to_job(quote_id, job_id):
    """Say this quote is for this job, so paying its invoice marks the job paid too."""
    with Session(engine) as session:
        quote = session.get(Quote, quote_id)
        quote.job_id = job_id
        session.add(quote)
        session.commit()


def final_quote_for_job(job_id):
    """Return the newest final quote for a job, or None."""
    with Session(engine) as session:
        statement = (
            select(Quote)
            .where(Quote.job_id == job_id, Quote.status == "final")
            .order_by(Quote.id.desc())
        )
        return session.exec(statement).first()


def get_job(job_id):
    """Return the job with this ID, or None."""
    with Session(engine) as session:
        return session.get(Job, job_id)


def count_jobs_today(client_id):
    """Return how many jobs this client has logged since midnight (UTC)."""
    midnight = now_utc().replace(hour=0, minute=0, second=0, microsecond=0)
    with Session(engine) as session:
        # Requests from their public page have a limit of their own, so strangers can't use this one up.
        requested = select(JobRequest.job_id).where(JobRequest.client_id == client_id)
        statement = select(Job.id).where(Job.client_id == client_id, Job.time >= midnight, Job.id.not_in(requested))
        return len(session.exec(statement).all())


def set_price(client_id, name, pence):
    """Save one of this client's prices, replacing the old one with that name."""
    name = name.strip().lower()
    with Session(engine) as session:
        statement = select(PriceItem).where(PriceItem.client_id == client_id, PriceItem.name == name)
        item = session.exec(statement).first() or PriceItem(client_id=client_id, name=name)
        item.pence = pence
        session.add(item)
        session.commit()


def set_markup(client_id, percent):
    """Save the percentage this client adds to materials on quotes."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.markup_percent = percent
        session.add(client)
        session.commit()


def delete_price(client_id, name):
    """Delete one of this client's prices. Return False if there wasn't one."""
    with Session(engine) as session:
        statement = select(PriceItem).where(
            PriceItem.client_id == client_id, PriceItem.name == name.strip().lower()
        )
        item = session.exec(statement).first()
        if item is None:
            return False
        session.delete(item)
        session.commit()
        return True


def get_prices(client_id):
    """Return this client's prices as (name, pence) pairs, in A to Z order."""
    with Session(engine) as session:
        statement = select(PriceItem).where(PriceItem.client_id == client_id).order_by(PriceItem.name)
        return [(item.name, item.pence) for item in session.exec(statement).all()]


def get_quote(quote_id):
    """Return the quote with this ID, or None."""
    with Session(engine) as session:
        return session.get(Quote, quote_id)


def quote_breakdown(quote):
    """Return a quote's parts as a list of dicts, or [] if its total was typed."""
    return json.loads(quote.breakdown) if quote.breakdown else []


def get_quote_lines(quote_id):
    """Return the text of a quote's scope of works, in order."""
    with Session(engine) as session:
        statement = (
            select(QuoteLine)
            .where(QuoteLine.quote_id == quote_id)
            .order_by(QuoteLine.position)
        )
        return [line.text for line in session.exec(statement).all()]


def missed_calls_since(client_id, since):
    """Return the client's missed calls since a time, one per caller, newest first.

    Each is a dict: caller, how many times they rang, and when they last did. Family and
    friends are left out: these are for calling customers back.
    """
    with Session(engine) as session:
        calls = session.exec(
            select(Call).where(Call.client_id == client_id, Call.time > since).order_by(Call.time.desc())
        ).all()
        family = {row.number for row in session.exec(select(SkipNumber).where(SkipNumber.client_id == client_id))}
    callers = {}
    for call in calls:
        if call.caller in family:
            continue
        caller = callers.setdefault(call.caller, {"caller": call.caller, "times": 0, "last": as_utc(call.time)})
        caller["times"] += 1
    return list(callers.values())


def get_recent_calls(client_id, caller):
    """Return this caller's calls to this client in the last REPEAT_HOURS hours."""
    since = now_utc() - timedelta(hours=REPEAT_HOURS)
    with Session(engine) as session:
        statement = select(Call).where(
            Call.client_id == client_id, Call.caller == caller, Call.time > since
        )
        return session.exec(statement).all()


def retention_cutoff():
    """Return the moment before which records are too old to keep."""
    return now_utc() - timedelta(days=RETENTION_DAYS)


def delete_old_calls():
    """Delete calls older than RETENTION_DAYS and return how many went."""
    # OptOut rows stay: forgetting a STOP would mean texting that person again.
    cutoff = retention_cutoff()
    with Session(engine) as session:
        old_calls = session.exec(select(Call).where(Call.time < cutoff)).all()
        for call in old_calls:
            session.delete(call)
        session.commit()
    return len(old_calls)


# Photos sent without a caption are used for the next command within this many minutes.
HELD_PHOTO_MINUTES = 10
# At most this many held photos are read together, to keep one AI call a sensible size.
MAX_HELD_PHOTOS = 5


def hold_photo(client_id, link, kind):
    """Remember a captionless photo's link for a few minutes, and return its row ID."""
    with Session(engine) as session:
        row = HeldPhoto(client_id=client_id, link=link, kind=kind)
        session.add(row)
        session.commit()
        return row.id


def held_photos(client_id, now):
    """Return the client's recent held photos as (id, link, kind), oldest first, the newest few only."""
    since = now - timedelta(minutes=HELD_PHOTO_MINUTES)
    with Session(engine) as session:
        statement = (
            select(HeldPhoto).where(HeldPhoto.client_id == client_id, HeldPhoto.time >= since).order_by(HeldPhoto.id)
        )
        rows = session.exec(statement).all()
    return [(row.id, row.link, row.kind) for row in rows][-MAX_HELD_PHOTOS:]


def forget_held_photos(client_id):
    """Forget all the client's held photos, once they've been used."""
    with Session(engine) as session:
        session.exec(delete(HeldPhoto).where(HeldPhoto.client_id == client_id))
        session.commit()


def hold_forward(client_id, text="", link="", kind=""):
    """Hold a forwarded message's words, or a forwarded photo's link, and return its row ID."""
    with Session(engine) as session:
        row = HeldForward(client_id=client_id, text=text, link=link, kind=kind)
        session.add(row)
        session.commit()
        return row.id


def held_forwards(client_id, now):
    """Return the client's forwards from the last few minutes, oldest first."""
    since = now - timedelta(minutes=HELD_PHOTO_MINUTES)
    with Session(engine) as session:
        statement = (
            select(HeldForward)
            .where(HeldForward.client_id == client_id, HeldForward.time >= since)
            .order_by(HeldForward.id)
        )
        return session.exec(statement).all()


def forget_forwards(client_id):
    """Forget all the client's held forwards, once they've been read."""
    with Session(engine) as session:
        session.exec(delete(HeldForward).where(HeldForward.client_id == client_id))
        session.commit()


def set_job_customer(job_id, customer_name, customer_phone):
    """Change who a job is for and their mobile, as given after a forwarded enquiry."""
    with Session(engine) as session:
        job = session.get(Job, job_id)
        job.customer_name = customer_name
        job.customer_phone = customer_phone
        session.add(job)
        session.commit()


def delete_expired(now):
    """Delete rows that have served their purpose, and return how many went from each table.

    Logins and sessions past their expiry, questions and undo steps too old to use, and
    alerts long since dealt with. Some hold personal data (a SETUP question holds bank
    details read off a photo), so keeping them would only be a risk.
    """
    rules = [
        ("loginlink", LoginLink, LoginLink.expires_at < now),
        ("websession", WebSession, WebSession.expires_at < now),
        ("adminlogin", AdminLogin, AdminLogin.expires_at < now),
        ("accountantshare", AccountantShare, AccountantShare.expires_at < now),
        ("firmlogin", FirmLogin, FirmLogin.expires_at < now),
        # Accountants who asked to try it. The privacy page says 90 days.
        ("firmenquiry", FirmEnquiry, FirmEnquiry.time < now - timedelta(days=FIRM_ENQUIRY_DAYS)),
        ("pendingquestion", PendingQuestion, PendingQuestion.time < now - timedelta(hours=QUESTION_HOURS)),
        ("undostep", UndoStep, UndoStep.time < now - timedelta(hours=UNDO_HOURS)),
        ("heldphoto", HeldPhoto, HeldPhoto.time < now - timedelta(hours=1)),
        # Forwarded customer messages are only held until the batch is read, so an hour is plenty.
        ("heldforward", HeldForward, HeldForward.time < now - timedelta(hours=1)),
        # An alert is settled within minutes, by WhatsApp or by text; a day old means it's finished with.
        ("pendingalert", PendingAlert, PendingAlert.time < now - timedelta(days=1)),
        # Normally gone when James adds them as a client; this catches any left behind.
        ("setupformid", SetupFormId, SetupFormId.time < now - timedelta(days=ID_DAYS)),
        ("misunderstood", Misunderstood, Misunderstood.time < now - timedelta(days=MISUNDERSTOOD_DAYS)),
        # A receipt photo nobody said YES to. Saved ones have an expense_id and stay.
        ("receiptphoto", ReceiptPhoto, (ReceiptPhoto.expense_id == None) & (ReceiptPhoto.time < now - timedelta(days=1))),  # noqa: E711
    ]
    counts = {}
    with Session(engine) as session:
        for name, model, too_old in rules:
            counts[name] = session.exec(delete(model).where(too_old)).rowcount
        session.commit()
    return counts


def is_skipped(client_id, number):
    """Return True if this number is on the client's family and friends list."""
    with Session(engine) as session:
        statement = select(SkipNumber).where(
            SkipNumber.client_id == client_id, SkipNumber.number == number
        )
        return session.exec(statement).first() is not None


def add_skip_number(client_id, number):
    """Add a number to the client's list. Return False if it was already there."""
    if is_skipped(client_id, number):
        return False
    with Session(engine) as session:
        session.add(SkipNumber(client_id=client_id, number=number))
        session.commit()
    return True


def skip_numbers(client_id):
    """Return the numbers on this client's family and friends list."""
    with Session(engine) as session:
        statement = select(SkipNumber.number).where(SkipNumber.client_id == client_id).order_by(SkipNumber.number)
        return list(session.exec(statement).all())


def remove_skip_number(client_id, number):
    """Take a number off the client's family and friends list."""
    with Session(engine) as session:
        statement = select(SkipNumber).where(SkipNumber.client_id == client_id, SkipNumber.number == number)
        row = session.exec(statement).first()
        if row is not None:
            session.delete(row)
            session.commit()


def all_clients():
    """Return every client, newest first."""
    with Session(engine) as session:
        return session.exec(select(Client).order_by(Client.id.desc())).all()


# The plans a client can be on, as stored, and how each is shown.
from plans import PLANS  # noqa: E402  (kept here so `from database import PLANS` still works)


def add_client(business_name, owner_mobile, twilio_number, text_back_message, plan="pro"):
    """Add a client and return their ID, or None if that Twilio number is already used."""
    if get_client_by_number(twilio_number) is not None:
        return None
    client = Client(
        business_name=business_name,
        owner_mobile=owner_mobile,
        twilio_number=twilio_number,
        text_back_message=text_back_message,
        plan=plan,
    )
    with Session(engine) as session:
        session.add(client)
        session.commit()
        session.refresh(client)
        return client.id


def create_admin_link():
    """Save a one-time admin login link, and return its secret token."""
    token = secrets.token_urlsafe(32)
    with Session(engine) as session:
        session.add(AdminLogin(
            token_hash=hash_token(token), kind="link",
            expires_at=now_utc() + timedelta(minutes=LOGIN_LINK_MINUTES),
        ))
        session.commit()
    return token


def start_admin_session(link_token):
    """Use up an admin link and return a token for the admin cookie, or None if the link's no good."""
    with Session(engine) as session:
        statement = select(AdminLogin).where(
            AdminLogin.token_hash == hash_token(link_token), AdminLogin.kind == "link"
        )
        link = session.exec(statement).first()
        if link is None or link.used_at is not None or as_utc(link.expires_at) < now_utc():
            return None
        link.used_at = now_utc()
        session.add(link)
        token = secrets.token_urlsafe(32)
        session.add(AdminLogin(
            token_hash=hash_token(token), kind="session",
            expires_at=now_utc() + timedelta(hours=ADMIN_SESSION_HOURS),
        ))
        session.commit()
        return token


def is_admin(cookie):
    """Return True if this cookie is a live admin login."""
    if not cookie:
        return False
    with Session(engine) as session:
        statement = select(AdminLogin).where(
            AdminLogin.token_hash == hash_token(cookie), AdminLogin.kind == "session"
        )
        login = session.exec(statement).first()
        return login is not None and as_utc(login.expires_at) > now_utc()


def set_plan(client_id, plan):
    """Put a client on a plan: "starter", "pro" or "plus"."""
    if plan not in PLANS:
        raise ValueError(f"Unknown plan: {plan}")
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.plan = plan
        session.add(client)
        session.commit()


def set_subscription(client_id, subscription):
    """Save which Stripe subscription a client pays through."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.stripe_subscription = subscription
        session.add(client)
        session.commit()


def set_live(client_id, subscription, when):
    """Mark a client live from this moment, paying through this Stripe subscription."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.stripe_subscription = subscription
        client.live_since = when
        session.add(client)
        session.commit()


def client_by_subscription(subscription):
    """Return the client paying through this Stripe subscription, or None."""
    if not subscription:
        return None
    with Session(engine) as session:
        return session.exec(select(Client).where(Client.stripe_subscription == subscription)).first()


def set_active(client_id, active):
    """Turn a client's service on (True) or pause it (False)."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.active = active
        session.add(client)
        session.commit()


def set_owner_name(client_id, name):
    """Save the owner's first name, for Jack's greetings."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.owner_name = name.strip()
        session.add(client)
        session.commit()


def update_client(client_id, business_name, owner_mobile, text_back_message, active):
    """Save new details for an existing client."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        client.business_name = business_name
        client.owner_mobile = owner_mobile
        client.text_back_message = text_back_message
        client.active = active
        session.add(client)
        session.commit()


def is_opted_out(client_id, number):
    """Return True if this number has replied STOP to this client."""
    with Session(engine) as session:
        statement = select(OptOut).where(
            OptOut.client_id == client_id, OptOut.number == number
        )
        return session.exec(statement).first() is not None


def opt_out(client_id, number):
    """Record that this number replied STOP."""
    if not is_opted_out(client_id, number):
        with Session(engine) as session:
            session.add(OptOut(client_id=client_id, number=number))
            session.commit()


def opt_in(client_id, number):
    """Remove this number's STOP, because they replied START."""
    with Session(engine) as session:
        statement = select(OptOut).where(
            OptOut.client_id == client_id, OptOut.number == number
        )
        row = session.exec(statement).first()
        if row is not None:
            session.delete(row)
            session.commit()


def delete_client(client_id):
    """Delete a client and everything they own, in one go. Return the rows deleted per table.

    Every table with a client_id is found automatically, so a table added later
    can't be forgotten. AI cost logs hold no personal data, so they're kept but
    unlinked from the client.
    """
    tables = SQLModel.metadata.tables
    counts = {}
    with Session(engine) as session:
        quote_ids = select(Quote.id).where(Quote.client_id == client_id)
        # Quote lines belong to quotes, not clients, so they go first.
        lines = session.exec(delete(QuoteLine).where(QuoteLine.quote_id.in_(quote_ids)))
        counts["quoteline"] = lines.rowcount
        session.exec(update(AiCall).where(AiCall.client_id == client_id).values(client_id=None))
        # Invoices point at quotes, so they go before them.
        owned = [name for name, table in tables.items() if "client_id" in table.columns and name != "aicall"]
        for name in sorted(owned, key=lambda name: name != "invoice"):
            table = tables[name]
            counts[name] = session.exec(delete(table).where(table.c.client_id == client_id)).rowcount
        counts["client"] = session.exec(delete(Client).where(Client.id == client_id)).rowcount
        # One commit: either everything goes, or nothing does.
        session.commit()
    return counts


def create_setup_form(label):
    """Save a new setup form for a customer, and return its secret code for the link."""
    code = secrets.token_urlsafe(16)
    with Session(engine) as session:
        session.add(SetupForm(code_hash=hash_token(code), label=label))
        session.commit()
    return code


def setup_form_for_payment(stripe_session_id, label, subscription=""):
    """Return a code for the setup form that goes with this Stripe payment, and whether it's new.

    Only hashes are kept, so a code can't be looked up again. Each visit gives the form a
    fresh code instead: the newest link works and older ones stop.
    """
    session_hash = hash_token(stripe_session_id)
    code = secrets.token_urlsafe(16)
    with Session(engine) as session:
        statement = select(SetupForm).where(SetupForm.stripe_session_hash == session_hash)
        form = session.exec(statement).first()
        is_new = form is None
        if is_new:
            form = SetupForm(code_hash="", label=label, stripe_session_hash=session_hash,
                             stripe_subscription=subscription)
        form.code_hash = hash_token(code)
        session.add(form)
        session.commit()
    return code, is_new


def setup_form_exists(stripe_session_id):
    """Return True if this Stripe payment already has its setup form."""
    with Session(engine) as session:
        statement = select(SetupForm).where(SetupForm.stripe_session_hash == hash_token(stripe_session_id))
        return session.exec(statement).first() is not None


def new_setup_link(form_id):
    """Give a setup form a fresh code and return it, or None if there's no such form.

    For a customer who lost their link, or who paid but closed the page before reaching
    their form. The old link stops working.
    """
    code = secrets.token_urlsafe(16)
    with Session(engine) as session:
        form = session.get(SetupForm, form_id)
        if form is None:
            return None
        form.code_hash = hash_token(code)
        session.add(form)
        session.commit()
    return code


def get_setup_form(code):
    """Return the setup form with this code, or None."""
    with Session(engine) as session:
        statement = select(SetupForm).where(SetupForm.code_hash == hash_token(code))
        return session.exec(statement).first()


def save_setup_answers(code, answers):
    """Save a customer's answers (a dict) on their form. Return False if the code's no good.

    Sending again replaces the earlier answers, so they can fix a mistake.
    """
    with Session(engine) as session:
        statement = select(SetupForm).where(SetupForm.code_hash == hash_token(code))
        form = session.exec(statement).first()
        if form is None:
            return False
        form.answers = json.dumps(answers)
        form.sent_at = now_utc()
        session.add(form)
        session.commit()
        return True


def all_setup_forms():
    """Return every setup form, newest first."""
    with Session(engine) as session:
        return list(session.exec(select(SetupForm).order_by(SetupForm.id.desc())))


def delete_setup_form(form_id):
    """Delete a setup form and its answers (and their ID, if still here), once they're copied into the client."""
    with Session(engine) as session:
        session.exec(delete(SetupFormId).where(SetupFormId.form_id == form_id))
        form = session.get(SetupForm, form_id)
        if form is not None:
            session.delete(form)
        session.commit()


# The longest a photo of someone's ID is ever kept, even if they're never added as a client.
ID_DAYS = 30


def get_setup_id(form_id):
    """Return the ID photo sent with this setup form, or None."""
    with Session(engine) as session:
        return session.exec(select(SetupFormId).where(SetupFormId.form_id == form_id)).first()


def delete_setup_id(form_id):
    """Delete the ID photo sent with this setup form. Return True if there was one."""
    with Session(engine) as session:
        gone = session.exec(delete(SetupFormId).where(SetupFormId.form_id == form_id)).rowcount
        session.commit()
    return gone > 0


def get_setup_form_by_id(form_id):
    """Return the setup form with this ID, or None."""
    with Session(engine) as session:
        return session.get(SetupForm, form_id)


def link_setup_form(form_id, client_id):
    """Remember which client was made from this setup form."""
    with Session(engine) as session:
        form = session.get(SetupForm, form_id)
        form.client_id = client_id
        session.add(form)
        session.commit()


def setup_form_for_client(client_id):
    """Return the setup form this client was made from, or None if there isn't one (or it's deleted)."""
    with Session(engine) as session:
        return session.exec(select(SetupForm).where(SetupForm.client_id == client_id)).first()


# For the admin page: backups, problems, and when each client was last on WhatsApp.

# Problems older than this are deleted, since they're only for spotting what's wrong now.
PROBLEM_DAYS = 30


def record_backup():
    """Note that James just downloaded a backup."""
    with Session(engine) as session:
        session.add(Backup())
        session.commit()


def last_backup_at():
    """Return when the last backup was downloaded, or None if there never was one."""
    with Session(engine) as session:
        return session.exec(select(Backup.taken_at).order_by(Backup.taken_at.desc())).first()


def save_problem(client_id, text):
    """Keep a note of something that went wrong, and clear out old ones."""
    with Session(engine) as session:
        session.add(Problem(client_id=client_id, text=text[:300]))
        session.exec(delete(Problem).where(Problem.at < now_utc() - timedelta(days=PROBLEM_DAYS)))
        session.commit()


def recent_problems(days=7):
    """Return the problems from the last few days, newest first."""
    with Session(engine) as session:
        statement = select(Problem).where(Problem.at >= now_utc() - timedelta(days=days)).order_by(Problem.at.desc())
        return session.exec(statement).all()


def mark_client_seen(client_id):
    """Note that a client just messaged Jack."""
    with Session(engine) as session:
        client = session.get(Client, client_id)
        if client is not None:
            client.last_seen_at = now_utc()
            session.add(client)
            session.commit()
