"""Accountants' firms: who they can see, their logins, and the clients they pay for.

Two rules matter most. A firm only ever sees people who said yes to that firm, so everything
here is looked up by firm as well as by id. And a tradesperson who disconnects, pauses or leaves
Pro Plus disappears from the firm's page straight away.

firm_page.py has the web pages, firm_chat.py what Jack says to the firms' clients.
"""

import secrets
from datetime import timedelta

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, delete, select, update

import database
from database import as_utc, hash_token
from diary import to_uk
from models import Client, Firm, FirmClient, FirmEnquiry, FirmLogin, FirmReceipt, FirmTrade
from plans import plan_includes

# No letters or numbers that look alike, since people read these out and type them.
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

LOGIN_CODE_LASTS = timedelta(minutes=10)
# A code is only six digits, so guessing has to be hopeless: 5 tries each, and 10 codes a day.
MAX_TRIES = 5
MAX_CODES_A_DAY = 10
# Asking again sooner than this sends nothing: the first text is probably still on its way.
CODE_GAP = timedelta(seconds=25)
# Shorter than a tradesperson's 30 days, as one login opens many people's records. Renewed as it's used.
SESSION_LASTS = timedelta(days=7)

# With nothing sent for this long, someone counts as behind.
QUIET_AFTER = timedelta(days=30)
# How long a firm can try it for, from when they first log in and agree to the terms.
FREE_DAYS = 60
# The terms give a firm that stops this long to download what it needs, then we delete it.
LEAVING_DAYS = 30
# Someone who taps an invite and never answers: their mobile is forgotten after this.
YES_WAITS = timedelta(days=1)


def new_code(length):
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(length))


def _save(row):
    """Save a new or changed row, and return it ready to use."""
    with Session(database.engine) as session:
        session.add(row)
        session.commit()
        session.refresh(row)
        return row


def _change(model, row_id, **values):
    with Session(database.engine) as session:
        session.exec(update(model).where(model.id == row_id).values(**values))
        session.commit()


# Firms


def add_firm(name, contact_name, mobile, free_seats=0):
    """Add a firm and return it, or None if another firm already logs in with that mobile."""
    if firm_by_mobile(mobile):
        return None
    return _save(Firm(name=name, contact_name=contact_name, mobile=mobile, free_seats=free_seats, code=new_code(6)))


def all_firms():
    with Session(database.engine) as session:
        return session.exec(select(Firm).order_by(Firm.name)).all()


def get_firm(firm_id):
    with Session(database.engine) as session:
        return session.get(Firm, firm_id)


def _one_firm(condition):
    with Session(database.engine) as session:
        return session.exec(select(Firm).where(condition)).first()


def firm_by_mobile(mobile):
    return _one_firm(Firm.mobile == mobile)


def firm_by_code(code):
    """Return the active firm with this code, however it was typed, or None."""
    firm = _one_firm(Firm.code == code.strip().upper())
    return firm if firm and firm.active else None


def firm_by_subscription(subscription):
    return _one_firm(Firm.stripe_subscription == subscription) if subscription else None


def change_firm(firm_id, **values):
    _change(Firm, firm_id, **values)
    if values.get("active") is False:
        # Paused means logged out everywhere, now rather than when the cookie runs out.
        with Session(database.engine) as session:
            session.exec(delete(FirmLogin).where(FirmLogin.firm_id == firm_id))
            session.commit()


def delete_firm(firm_id):
    """Delete a firm, its clients and their receipts. Tradespeople's own records aren't touched."""
    with Session(database.engine) as session:
        clients = select(FirmClient.id).where(FirmClient.firm_id == firm_id)
        session.exec(delete(FirmReceipt).where(FirmReceipt.firm_client_id.in_(clients)))
        for model in (FirmClient, FirmTrade, FirmLogin):
            session.exec(delete(model).where(model.firm_id == firm_id))
        session.exec(delete(Firm).where(Firm.id == firm_id))
        session.commit()


def free_until(firm):
    """Return when a firm's free trial ends, or None if they haven't started it."""
    return as_utc(firm.terms_agreed_at) + timedelta(days=FREE_DAYS) if firm.terms_agreed_at else None


def trial_over(firm):
    return firm.terms_agreed_at is not None and database.now_utc() >= free_until(firm)


def trials_ending(today, days):
    """Return the firms whose free trial ends in this many days, and who haven't picked a package."""
    return [
        firm for firm in all_firms()
        if firm.active and not firm.leaving_at and not firm.stripe_subscription and firm.free_seats and firm.terms_agreed_at
        and to_uk(free_until(firm)).date() == today + timedelta(days=days)
    ]


def delete_on(firm):
    """Return the UK day a firm that's leaving should be deleted, or None if it's staying."""
    return to_uk(firm.leaving_at).date() + timedelta(days=LEAVING_DAYS) if firm.leaving_at else None


def due_to_go(today):
    """Return the firms that left long enough ago to be deleted."""
    return [firm for firm in all_firms() if firm.leaving_at and delete_on(firm) <= today]


# Accountants who asked to try it, from the form on askjack.uk


def add_enquiry(firm_name, contact_name, mobile):
    """Save someone who'd like to try Ask Jack. Return False if they've already asked, or already have a login."""
    if firm_by_mobile(mobile):
        return False
    try:
        _save(FirmEnquiry(firm_name=firm_name, contact_name=contact_name, mobile=mobile, time=database.now_utc()))
        return True
    except IntegrityError:
        return False  # They pressed Send twice.


def enquiries():
    """Return everyone waiting to hear back, the longest wait first."""
    with Session(database.engine) as session:
        return session.exec(select(FirmEnquiry).order_by(FirmEnquiry.time)).all()


def get_enquiry(enquiry_id):
    with Session(database.engine) as session:
        return session.get(FirmEnquiry, enquiry_id)


def delete_enquiry(enquiry_id):
    with Session(database.engine) as session:
        session.exec(delete(FirmEnquiry).where(FirmEnquiry.id == enquiry_id))
        session.commit()


# Logging in, with a code sent by text. A code rather than a link, so they can use it on their computer.


def _live_codes(firm_id, now):
    """Pick out the codes that still work: not used, not guessed at too often, not too old."""
    return (FirmLogin.firm_id == firm_id, FirmLogin.kind == "code", FirmLogin.tries < MAX_TRIES, FirmLogin.expires_at > now)


def code_just_sent(firm):
    """True if we've only just texted this firm a code they haven't used."""
    now = database.now_utc()
    with Session(database.engine) as session:
        return session.exec(select(FirmLogin.id).where(*_live_codes(firm.id, now), FirmLogin.time > now - CODE_GAP)).first() is not None


def make_login_code(firm):
    """Return a new six-digit code for this firm, or None if they've had too many today."""
    now = database.now_utc()
    with Session(database.engine) as session:
        recent = session.exec(select(func.count()).select_from(FirmLogin).where(
            FirmLogin.firm_id == firm.id, FirmLogin.kind == "code", FirmLogin.time > now - timedelta(days=1)
        )).one()
        if recent >= MAX_CODES_A_DAY:
            return None
        # Codes sent in the last few minutes still work, as texts can arrive late or out of order.
        code = f"{secrets.randbelow(1_000_000):06}"
        session.add(FirmLogin(firm_id=firm.id, kind="code", token_hash=hash_token(f"{firm.id}:{code}"),
                              expires_at=now + LOGIN_CODE_LASTS, time=now))
        session.commit()
        return code


def use_login_code(mobile, code):
    """Check a code and log a browser in. Return the secret for its cookie, or None if it's no good."""
    firm = firm_by_mobile(mobile) if mobile else None
    if firm is None or not firm.active:
        return None
    now = database.now_utc()
    with Session(database.engine) as session:
        live = _live_codes(firm.id, now)
        right = FirmLogin.token_hash == hash_token(f"{firm.id}:{code.strip()}")
        # Done in the database, so two guesses at the same moment both count.
        spent = session.exec(update(FirmLogin).where(*live, right).values(tries=MAX_TRIES)).rowcount
        # The right one uses up any others too. A wrong one takes a try off them all, so having a few
        # codes out never means more guesses.
        session.exec(update(FirmLogin).where(*live).values(tries=MAX_TRIES if spent else FirmLogin.tries + 1))
        token = None
        if spent:
            token = secrets.token_urlsafe(32)
            session.add(FirmLogin(firm_id=firm.id, kind="session", token_hash=hash_token(token),
                                  expires_at=now + SESSION_LASTS, time=now))
        session.commit()
        return token


def firm_for_session(token):
    """Return the active firm logged in with this cookie, or None."""
    if not token:
        return None
    now = database.now_utc()
    with Session(database.engine) as session:
        login = session.exec(select(FirmLogin).where(
            FirmLogin.token_hash == hash_token(token), FirmLogin.kind == "session"
        )).first()
        if login is None or as_utc(login.expires_at) < now:
            return None
        firm = session.get(Firm, login.firm_id)
        if firm is None or not firm.active:
            return None
        # At most once a day, to save writing on every page.
        if now + SESSION_LASTS - as_utc(login.expires_at) > timedelta(days=1):
            login.expires_at = now + SESSION_LASTS
            session.add(login)
            session.commit()
            session.refresh(firm)
        return firm


def end_firm_session(token):
    with Session(database.engine) as session:
        session.exec(delete(FirmLogin).where(FirmLogin.token_hash == hash_token(token), FirmLogin.kind == "session"))
        session.commit()


# Tradespeople who chose to connect. Free to the firm.


def connect_trade(firm_id, client_id):
    """Let a firm see this client's records, instead of any firm they had before."""
    disconnect_trade(client_id)
    _save(FirmTrade(firm_id=firm_id, client_id=client_id))


def disconnect_trade(client_id):
    with Session(database.engine) as session:
        session.exec(delete(FirmTrade).where(FirmTrade.client_id == client_id))
        session.commit()


def firm_of_trade(client_id):
    """Return the firm this client is connected to, or None."""
    with Session(database.engine) as session:
        return session.exec(select(Firm).join(FirmTrade, FirmTrade.firm_id == Firm.id).where(FirmTrade.client_id == client_id)).first()


def trades_of(firm_id):
    """Return the tradespeople a firm can see right now, by name."""
    with Session(database.engine) as session:
        clients = session.exec(
            select(Client).join(FirmTrade, FirmTrade.client_id == Client.id)
            .where(FirmTrade.firm_id == firm_id, Client.active).order_by(func.lower(Client.business_name))
        ).all()
    return [client for client in clients if plan_includes(client.plan, "plus")]


def trade_of(firm_id, client_id):
    """Return one of this firm's tradespeople, or None if the firm can't see them."""
    return next((client for client in trades_of(firm_id) if client.id == client_id), None)


# Clients the firm pays for, who send Jack receipts


def seats(firm):
    """How many clients this firm can have: its package, or the free ones while its free trial lasts.

    None once they're leaving, so nothing more comes in. A firm that pays keeps its free ones as well, but only
    as the least it can have: that's how James gives room to one whose payment the app couldn't read.
    """
    if firm.leaving_at:
        return 0
    free = firm.free_seats if firm.stripe_subscription or not trial_over(firm) else 0
    return max(free, firm.paid_seats)


def clients_of(firm_id):
    """Return every client a firm has added, by name."""
    with Session(database.engine) as session:
        return session.exec(select(FirmClient).where(FirmClient.firm_id == firm_id).order_by(func.lower(FirmClient.name))).all()


def using_seats(clients):
    """Return the clients that count towards the limit: everyone but those who left."""
    return [client for client in clients if client.status != "left"]


def numbers(firm):
    """Return a firm's numbers for the admin pages: how many people, never who they are."""
    clients = using_seats(clients_of(firm.id))
    with Session(database.engine) as session:
        receipts = session.exec(
            select(func.count()).select_from(FirmReceipt).join(FirmClient, FirmReceipt.firm_client_id == FirmClient.id)
            .where(FirmClient.firm_id == firm.id, FirmReceipt.time > database.now_utc() - QUIET_AFTER)
        ).one()
    return {
        "trades": len(trades_of(firm.id)), "used": len(clients), "seats": seats(firm), "receipts": receipts,
        "joined": sum(client.status == "joined" for client in clients),
    }


def firm_status(firm, counts):
    """Return how far a firm has got, as (words, badge colour). counts come from numbers()."""
    if not firm.active:
        return "Paused", "awaiting"
    if firm.leaving_at:
        return "Leaving", "awaiting"
    if not firm.terms_agreed_at:
        return "Not started yet", "draft"
    if not counts["used"] and not counts["trades"]:
        return "No clients yet", "draft"
    if counts["used"] and not counts["seats"]:
        return "Free trial over", "awaiting"
    return "Up and running", "paid"


def add_firm_client(firm, name):
    """Add a client and return them, or None if the firm has no room."""
    if len(using_seats(clients_of(firm.id))) >= seats(firm):
        return None
    return _save(FirmClient(firm_id=firm.id, name=name, code=new_code(8)))


def get_firm_client(firm_id, firm_client_id):
    """Return one of this firm's clients, or None."""
    with Session(database.engine) as session:
        client = session.get(FirmClient, firm_client_id)
        return client if client and client.firm_id == firm_id else None


def change_firm_client(firm_client_id, **values):
    _change(FirmClient, firm_client_id, **values)


def new_invite(firm_client_id):
    """Start someone's invite again with a new link, like for a new phone. Their receipts stay."""
    change_firm_client(firm_client_id, code=new_code(8), status="invited", mobile=None, asked_mobile=None)


def delete_firm_client(firm_id, firm_client_id):
    """Delete one of this firm's clients and every receipt they sent."""
    if get_firm_client(firm_id, firm_client_id) is None:
        return
    with Session(database.engine) as session:
        session.exec(delete(FirmReceipt).where(FirmReceipt.firm_client_id == firm_client_id))
        session.exec(delete(FirmClient).where(FirmClient.id == firm_client_id))
        session.commit()


def covered(client):
    """True if this client's firm is active and paying for them.

    If a firm drops to fewer clients than it has, the ones it added first carry on.
    """
    firm = get_firm(client.firm_id)
    if firm is None or not firm.active or client.status == "left":
        return False
    first = sorted(using_seats(clients_of(firm.id)), key=lambda other: other.id)[:seats(firm)]
    return client.id in {other.id for other in first}


def _one_client(*conditions):
    with Session(database.engine) as session:
        return session.exec(select(FirmClient).where(*conditions).order_by(FirmClient.id.desc())).first()


def client_by_invite(code):
    return _one_client(FirmClient.code == code.strip().upper())


def client_by_mobile(mobile):
    """Return the firm's client who joined from this mobile, or None."""
    return _one_client(FirmClient.mobile == mobile, FirmClient.status == "joined")


def wait_for_yes(client, mobile):
    """Remember that this mobile has been asked to agree, in place of any other invite it was asked about."""
    with Session(database.engine) as session:
        session.exec(update(FirmClient).where(FirmClient.asked_mobile == mobile).values(asked_mobile=None, asked_at=None))
        session.exec(update(FirmClient).where(FirmClient.id == client.id).values(asked_mobile=mobile, asked_at=database.now_utc()))
        session.commit()


def client_asked(mobile):
    """Return the client whose YES we're waiting for from this mobile, or None."""
    return _one_client(
        FirmClient.asked_mobile == mobile, FirmClient.status == "invited", FirmClient.asked_at > database.now_utc() - YES_WAITS
    )


def forget_unanswered():
    """Forget the mobiles of people who tapped an invite but never said YES. Return how many."""
    with Session(database.engine) as session:
        gone = session.exec(update(FirmClient).where(
            FirmClient.asked_mobile != None, FirmClient.asked_at < database.now_utc() - YES_WAITS  # noqa: E711
        ).values(asked_mobile=None, asked_at=None)).rowcount
        session.commit()
        return gone


def joined_clients():
    with Session(database.engine) as session:
        return session.exec(select(FirmClient).where(FirmClient.status == "joined")).all()


# Their receipts. Photos are big, so they're only loaded one at a time.

_EVERYTHING_BUT_PHOTO = [column for column in FirmReceipt.__table__.columns if column.name != "photo"]


def add_receipt(client, photo=None, **values):
    """Save a receipt someone sent, and note that they've answered. Return its id."""
    receipt = _save(FirmReceipt(firm_client_id=client.id, photo=photo, time=database.now_utc(), **values))
    change_firm_client(client.id, last_sent_at=database.now_utc(), reminders_sent=0)
    return receipt.id


def receipts_of(firm_client_id, start=None, end=None):
    """Return a client's receipts, oldest first, without their photos: those from start up to (not including) end."""
    statement = select(*_EVERYTHING_BUT_PHOTO).where(FirmReceipt.firm_client_id == firm_client_id)
    if start is not None:
        statement = statement.where(FirmReceipt.spent_on >= start, FirmReceipt.spent_on < end)
    with Session(database.engine) as session:
        return session.exec(statement.order_by(FirmReceipt.spent_on, FirmReceipt.id)).all()


def receipts_with_photos(firm_client_id):
    with Session(database.engine) as session:
        return set(session.exec(
            select(FirmReceipt.id).where(FirmReceipt.firm_client_id == firm_client_id, FirmReceipt.photo != None)  # noqa: E711
        ).all())


def receipt_photo(firm_client_id, receipt_id):
    with Session(database.engine) as session:
        return session.exec(select(FirmReceipt.photo).where(
            FirmReceipt.id == receipt_id, FirmReceipt.firm_client_id == firm_client_id
        )).first()


def sent_today(firm_client_id):
    """How many receipts someone has sent in the last day."""
    with Session(database.engine) as session:
        return session.exec(select(func.count()).select_from(FirmReceipt).where(
            FirmReceipt.firm_client_id == firm_client_id, FirmReceipt.time > database.now_utc() - timedelta(days=1)
        )).one()


def change_receipt(firm_client_id, receipt_id, **values):
    """Save the firm's corrections to a receipt. Return True if it was theirs."""
    with Session(database.engine) as session:
        changed = session.exec(update(FirmReceipt).where(
            FirmReceipt.id == receipt_id, FirmReceipt.firm_client_id == firm_client_id
        ).values(**values)).rowcount
        session.commit()
        return changed > 0


def delete_receipt(firm_client_id, receipt_id):
    with Session(database.engine) as session:
        gone = session.exec(delete(FirmReceipt).where(
            FirmReceipt.id == receipt_id, FirmReceipt.firm_client_id == firm_client_id
        )).rowcount
        session.commit()
        return gone > 0


# How someone's doing for a period, as (words, badge colour, True if the firm might want to do something).


def trade_status(records, last_saved, today):
    """Return how a tradesperson's records look. Jack can't know what they haven't told him, so it never says "complete"."""
    if not records["payments"] and not records["expenses"]:
        return "Nothing yet", "overdue", True
    missing = len(records["expenses"]) - len(records["photo_ids"])
    if missing:
        return f"{missing} missing a photo", "awaiting", True
    period_is_over = records["period"].end <= today
    if not period_is_over and (last_saved is None or database.now_utc() - as_utc(last_saved) > QUIET_AFTER):
        return "Gone quiet", "overdue", True
    return "Up to date", "paid", False


def client_status(client, receipts, to_check):
    """Return how one of the firm's own clients is doing. receipts are the period's, to_check a count over all time."""
    if client.status == "left":
        return "Left", "draft", False
    if client.status == "invited":
        return "Not joined yet", "draft", True
    if to_check:
        return f"{to_check} to check", "awaiting", True
    if client.done_at and (client.last_sent_at is None or client.done_at >= client.last_sent_at):
        return "Says all sent", "paid", False
    if database.now_utc() - last_heard(client) > QUIET_AFTER:
        return "Gone quiet", "overdue", True
    if not receipts:
        return "Nothing yet", "overdue", True
    return "Sending", "paid", False


def last_heard(client):
    """Return when this client last sent something, said that's everything, or joined."""
    return max((as_utc(moment) for moment in (client.last_sent_at, client.done_at, client.joined_at) if moment), default=None)
