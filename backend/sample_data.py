"""Made-up customers for trying out My page: only ever for James's own test account.

Every phone number is in 07700 900000 to 900999, which Ofcom keeps for TV and films, so
nothing here can ever reach a real person. The names and streets are made up too.
"""

from datetime import date, datetime, timedelta

from sqlalchemy import delete
from sqlmodel import Session, select

from database import (
    Customer,
    Invoice,
    Job,
    JobPhoto,
    PendingQuestion,
    Quote,
    QuoteLine,
    UndoStep,
    accept_quote,
    book_job,
    finish_quote,
    mark_invoice_sent,
    mark_job_done,
    mark_paid,
    mark_quote_sent,
    now_utc,
    save_invoice,
    save_job,
    save_quote,
)
import database
from diary import UK

# Name, phone, address, the work, and what's happened so far:
#   booked N    booked N days from today (0 is today), at the hour given
#   logged      just logged, not booked or quoted
#   draft       a quote still being worked on      ready   a finished quote, not sent
#   sent        a quote waiting for an answer      accepted  a quote they said yes to
#   unpaid      invoiced, not paid yet             overdue   invoiced a month ago, not paid
#   paid        invoiced and paid
SAMPLES = [
    ("Mrs Hughes", "+447700900401", "14 Elm Grove\nLiverpool\nL7 8RT", "Boiler service", "booked", 0, 9, 8500),
    ("Mr Okafor", "+447700900402", "3 Beech Close\nBootle\nL20 4QP", "Leaking kitchen tap", "booked", 0, 13, 9500),
    ("Sarah Collins", "+447700900403", "27 Mersey View\nWallasey\nCH45 2LN", "New bathroom suite", "booked", 1, 8, 320000),
    ("Tom Fletcher", "+447700900404", "9 Holly Road\nCrosby\nL23 5TW", "Radiator not heating up", "booked", 3, 10, 12000),
    ("Priya Shah", "+447700900405", "52 Rose Lane\nLiverpool\nL18 1DE", "Fit an outside tap", "booked", 5, 14, 11000),
    ("Mr Doyle", "+447700900406", "6 Station Street\nPrescot\nL34 5GA", "Blocked toilet", "logged", None, None, 0),
    ("Emma Walsh", "+447700900407", "18 Park Avenue\nWaterloo\nL22 3XB", "Shower pump making a noise", "logged", None, None, 0),
    ("Mr and Mrs Patel", "+447700900408", "41 Willow Way\nHuyton\nL36 9UJ", "Combi boiler swap", "draft", None, None, 245000),
    ("Gary Lloyd", "+447700900409", "11 Church Walk\nMaghull\nL31 6BN", "Replace two radiators", "ready", None, None, 68000),
    ("Linda Moore", "+447700900410", "7 Orchard Drive\nFormby\nL37 2HQ", "Kitchen sink and waste", "sent", None, None, 27500),
    ("Kevin Ashworth", "+447700900411", "29 Victoria Road\nLiverpool\nL13 8AW", "Powerflush central heating", "accepted", None, None, 42000),
    ("Mrs Riley", "+447700900412", "2 Meadow Bank\nKirkby\nL32 7SD", "Fix dripping overflow", "unpaid", None, None, 9000),
    ("Dan Murphy", "+447700900413", "15 Canal Side\nLiverpool\nL3 7HJ", "New thermostat fitted", "overdue", None, None, 18500),
    ("Helen Clarke", "+447700900414", "33 Grange Road\nWest Kirby\nCH48 4DY", "Annual boiler service", "paid", None, None, 8500),
    ("Josh Bennett", "+447700900415", "8 Hillside Crescent\nLiverpool\nL25 5JT", "Burst pipe in loft", "paid", None, None, 21000),
]


def wipe_customers(session, client_id):
    """Delete every customer, job, quote and invoice this client has, inside a session."""
    quote_ids = select(Quote.id).where(Quote.client_id == client_id)
    session.exec(delete(Invoice).where(Invoice.client_id == client_id))
    session.exec(delete(QuoteLine).where(QuoteLine.quote_id.in_(quote_ids)))
    session.exec(delete(PendingQuestion).where(PendingQuestion.client_id == client_id))
    session.exec(delete(Quote).where(Quote.client_id == client_id))
    session.exec(delete(JobPhoto).where(JobPhoto.client_id == client_id))
    session.exec(delete(Job).where(Job.client_id == client_id))
    session.exec(delete(Customer).where(Customer.client_id == client_id))
    # UNDO could otherwise try to put back something that's gone.
    session.exec(delete(UndoStep).where(UndoStep.client_id == client_id))


def backdate(model, row_id, field, days):
    """Make a row look older, so an invoice from a month ago shows as overdue."""
    with Session(database.engine) as session:
        row = session.get(model, row_id)
        setattr(row, field, now_utc() - timedelta(days=days))
        session.add(row)
        session.commit()


def replace_with_samples(client_id):
    """Swap all of a client's customers for the made-up ones above. Return how many were added."""
    with Session(database.engine) as session:
        wipe_customers(session, client_id)
        session.commit()

    today = date.today()
    for name, phone, address, work, stage, days, hour, pence in SAMPLES:
        job_id = save_job(client_id, name, work, phone, address)
        if stage == "booked":
            day = today + timedelta(days=days)
            book_job(job_id, datetime(day.year, day.month, day.day, hour, tzinfo=UK))
        if stage in ("booked", "logged"):
            continue
        quote_id = save_quote(client_id, name, work, work[:3].upper(), pence, [work], job_id)
        if stage == "draft":
            continue
        finish_quote(client_id, quote_id)
        if stage == "ready":
            continue
        mark_quote_sent(quote_id, phone)
        if stage == "sent":
            continue
        accept_quote(quote_id)
        if stage == "accepted":
            continue
        mark_job_done(job_id)
        invoice = save_invoice(client_id, quote_id, address)
        mark_invoice_sent(invoice.id, phone)
        if stage == "overdue":
            backdate(Invoice, invoice.id, "time", 30)
        if stage == "paid":
            mark_paid(client_id, invoice.number)

    # No day-before reminder texts for made-up customers: mark them as already sent.
    with Session(database.engine) as session:
        for job in session.exec(select(Job).where(Job.client_id == client_id)):
            job.reminder_sent_at = now_utc()
            session.add(job)
        session.commit()
    return len(SAMPLES)
