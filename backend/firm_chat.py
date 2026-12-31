"""What Jack says on WhatsApp to accountants' clients, who only send receipts, and when he reminds them.

They join with a link their accountant sends them, so Jack never messages anyone who hasn't
messaged him first and said YES. Receipts are saved straight away and the accountant checks
them against the photo: nobody would send a shoebox of receipts if each one needed a YES.
"""

import re
from datetime import timedelta

import ai
import database
import expenses
import firms
import settings
from alerts import note_problem
from diary import uk_now
from followups import daytime
from photos import clean_photo
from quotes import money
from sms import delete_media, download_media, send_template

PHOTO_TYPES = {"image/jpeg", "image/png", "image/webp"}
YES = {"YES", "Y", "YEP", "YEAH", "YUP", "OK", "OKAY", "SURE", "AGREE", "I AGREE"}
NO = {"NO", "N", "NOPE", "NO THANKS"}
DONE = {"DONE", "THATS EVERYTHING", "THATS ALL", "THATS IT", "ALL DONE", "ALL SENT", "NOTHING", "NONE", "NO RECEIPTS", "NOTHING ELSE"}
STOP = {"STOP", "STOP REMINDERS", "UNSUBSCRIBE", "STOPALL", "REMINDERS OFF"}
START = {"START", "REMINDERS ON"}
# Each photo costs a little to read, so one person can't run up a bill.
MAX_A_DAY = 60
UNDO_LASTS = timedelta(days=1)

# Jack reminds someone after two quiet weeks, or a month after they said that's everything. Twice, then he stops.
REMIND_AFTER = timedelta(days=14)
REMIND_AFTER_DONE = timedelta(days=30)
MAX_REMINDERS = 2
# The Remind button on the firm's page can't be used to pester someone.
REMIND_AGAIN_AFTER = timedelta(days=3)

HOW_TO = (
    "Send me a photo of each receipt and I'll save it for {firm}. No photo? Type it, like: Screwfix 42.50 materials\n\n"
    "DONE when that's everything for now\nUNDO to take back the last one\nSTOP to turn off reminders\nLEAVE to stop sharing with {firm}"
)
NOT_COVERED = "Sorry, {firm} hasn't got this switched on for you at the moment, so I haven't saved that. Please send it to them directly."


# What the login page's WhatsApp button sends.
LOGIN_WORDS = "LOGIN CODE"


def words_of(body):
    """Return a message in capitals with no punctuation, so "That's everything!" matches."""
    return " ".join(re.sub(r"[^A-Z0-9 ]", "", body.upper().replace("\n", " ")).split())


def invite_code(body):
    """Return the code in "JOIN K7M2QXAB", or None if the message isn't that."""
    found = re.fullmatch(rf"\s*JOIN\s+([{firms.CODE_LETTERS}]{{8}})[\s.!]*", body.upper())
    return found[1] if found else None


def reply_for(mobile, body="", media=()):
    """Return Jack's answer to a mobile that isn't an Ask Jack client's, or None if no firm knows them either.

    Our copy of a receipt is the only one we keep: Twilio's goes as soon as it's been dealt with, so when
    an accountant deletes a receipt, it's really gone. If this fails before then, Twilio still has it.
    """
    reply = answer_for(mobile, body, media)
    # A list, not a generator, so one that won't delete doesn't stop the others being tried.
    if reply is not None and media and not all([delete_media(link) for link, _ in media]):
        note_problem(None, "Twilio kept its copy of a receipt photo. It goes after 12 months, like other messages.")
    return reply


def wants_login_code(body):
    return words_of(body) == LOGIN_WORDS


def login_code(mobile):
    """Answer an accountant who can't get their code by text. Return None if this mobile isn't a firm's.

    WhatsApp says who a message is from, so this proves it's their mobile just as well as a text to it.
    """
    firm = firms.firm_by_mobile(mobile)
    if firm is None or not firm.active:
        return None
    code = firms.make_login_code(firm)
    if code is None:
        return "You've had a lot of codes today, so I can't send any more. Please email hello@askjack.uk and we'll help."
    return f"{code} is your Ask Jack login code. It works for 10 minutes. Don't share it with anyone."


def answer_for(mobile, body, media):
    """Work out who this is, and answer them."""
    code = invite_code(body)
    if code:
        return join(mobile, code)
    client = firms.client_by_mobile(mobile)
    if client:
        return receipts_reply(client, body, media)
    asked = firms.client_asked(mobile)
    if asked:
        return agree(asked, mobile, body)
    return None


def join(mobile, code):
    """Someone tapped their accountant's link: say what they'd be agreeing to, and wait for YES."""
    client = firms.client_by_invite(code)
    if client and client.status == "joined" and client.mobile == mobile:
        return "You're already set up. " + HOW_TO.format(firm=firms.get_firm(client.firm_id).name)
    already = firms.client_by_mobile(mobile)
    if already:
        firm = firms.get_firm(already.firm_id).name
        return f"You're already sending receipts to {firm} from this number. To change, send LEAVE first, then tap the new link."
    # A link works for one phone, so one that's been forwarded can't let a stranger in.
    if client is None or client.status != "invited" or not firms.covered(client):
        return "That link isn't working any more. Please ask your accountant for a new one."
    firms.wait_for_yes(client, mobile)
    firm = firms.get_firm(client.firm_id).name
    return (
        f"Hi, I'm Jack. {firm} would like me to collect receipts for {client.name}.\n\n"
        f"If you agree:\n- You send me photos of your receipts here. AI reads them, and {firm} can see them and what they say\n"
        f"- They can see the mobile number you're messaging from\n"
        f"- I'll remind you here if I haven't had any for a while\n- You can stop any time\n\n"
        "How your information is used: https://askjack.uk/privacy\n\nReply YES to agree, or NO."
    )


def agree(client, mobile, body):
    """Handle the answer to join()'s question."""
    words = words_of(body)
    firm = firms.get_firm(client.firm_id).name
    if words in NO:
        firms.change_firm_client(client.id, asked_mobile=None, asked_at=None)
        return f"No problem, I won't. If you change your mind, tap the link from {firm} again."
    if words not in YES:
        return f"Before I can save anything for {firm}, I need a YES. Reply YES to agree, or NO."
    if not firms.covered(client):
        return "That link isn't working any more. Please ask your accountant for a new one."
    firms.change_firm_client(
        client.id, status="joined", mobile=mobile, asked_mobile=None, asked_at=None,
        joined_at=database.now_utc(), reminders_on=True, reminders_sent=0,
    )
    return "Thanks, you're all set. " + HOW_TO.format(firm=firm)


def receipts_reply(client, body, media):
    """Answer someone who's joined: save receipts, or do one of the few things they can ask for."""
    firm = firms.get_firm(client.firm_id).name
    words = words_of(body)
    if words in STOP:
        firms.change_firm_client(client.id, reminders_on=False)
        return "Reminders are off. You can still send receipts any time. Send START to turn them back on."
    if words in START:
        firms.change_firm_client(client.id, reminders_on=True, reminders_sent=0)
        return "Reminders are on."
    if words == "LEAVE":
        firms.change_firm_client(client.id, status="left", mobile=None)
        return (f"Done. I won't save or send {firm} anything else, or remind you. They keep what you've already sent. "
                "Ask them if you'd like it deleted.")
    if not firms.covered(client):
        return NOT_COVERED.format(firm=firm)
    pictures = [link for link, kind in media if kind in PHOTO_TYPES]
    if pictures:
        return "\n".join(save_photo(client, link) for link in pictures)
    if media:
        return "I can only read photos for now. If it's a PDF or an email, take a screenshot and send me that."
    if words in DONE:
        firms.change_firm_client(client.id, done_at=database.now_utc(), reminders_sent=0)
        return f"Great, I've told {firm} that's everything for now."
    if words == "UNDO":
        return undo(client)
    return typed(client, body) or HOW_TO.format(firm=firm)


def save_photo(client, link):
    """Read a receipt's photo and save it, even if it can't be read, so nothing they sent is lost."""
    if firms.sent_today(client.id) >= MAX_A_DAY:
        return f"That's {MAX_A_DAY} receipts in a day, the most I can take. Please send the rest tomorrow."
    data = download_media(link)
    photo = clean_photo(data) if data else None
    if photo is None:
        return "That photo didn't come through, so I haven't saved it. Please send it again."
    today = uk_now(database.now_utc()).date()
    ai.current_photos.set((("image/jpeg", photo),))
    try:
        read = ai.read_receipt(today)
    finally:
        ai.current_photos.set(())
    if read is None:
        firms.add_receipt(client, photo, spent_on=today, check="Couldn't read it")
        return "I couldn't read that one, but I've saved the photo for your accountant to look at. If it's blurry, send UNDO and try again."
    date_read = read.pop("date_read")
    if same_receipt(client, read):
        check = "Might be a duplicate"
    else:
        check = "" if date_read else "Couldn't read the date"
    firms.add_receipt(client, photo, check=check, **read)
    note = " It looks like one you've already sent, so I've asked them to check." if check == "Might be a duplicate" else ""
    return f"Saved: {line(read, date_read)}.{note}"


def same_receipt(client, read):
    """True if they've already sent one from the same shop, on the same day, for the same amount."""
    day = read["spent_on"]
    return any(
        (receipt.shop.lower(), receipt.total_pence) == (read["shop"].lower(), read["total_pence"])
        for receipt in firms.receipts_of(client.id, day, day + timedelta(days=1))
    )


def line(read, date_read=True):
    """Return a receipt in a few words, like "14 Dec, Screwfix, £42.50, Materials"."""
    day = f"{read['spent_on'].day} {read['spent_on']:%b}" if date_read else "date not clear"
    shop = read["shop"] or "shop not clear"
    return f"{day}, {shop}, {money(read['total_pence'])}, {expenses.CATEGORIES[read['category']]}"


def typed(client, body):
    """Save a receipt typed out, like "Screwfix 42.50 materials". Return None if it isn't one."""
    details = re.sub(r"^\s*(EXPENSE|RECEIPT)\b", "", body, flags=re.IGNORECASE)
    # It needs a price with pence, a £ or a category, so "see you at 5" isn't saved as a receipt.
    if not re.search(r"£\s?\d|\d\.\d\d\b", details) and not any(expenses.category_for(word) for word in details.split()):
        return None
    read = expenses.read_typed_expense(details, uk_now(database.now_utc()).date())
    if isinstance(read, str) or not read["shop"]:
        return None
    if firms.sent_today(client.id) >= MAX_A_DAY:
        return f"That's {MAX_A_DAY} receipts in a day, the most I can take. Please send the rest tomorrow."
    check = "" if read["category"] else "They didn't say what it was for"
    read["category"] = read["category"] or "other"
    firms.add_receipt(client, check=check, **read)
    return f"Saved: {line(read)}. No photo with that one, so keep the receipt if you have it. Wrong? Send UNDO."


def undo(client):
    """Take back the last receipt they sent, if it was in the last day."""
    recent = [r for r in firms.receipts_of(client.id) if database.as_utc(r.time) > database.now_utc() - UNDO_LASTS]
    if not recent:
        return "There's nothing from the last day to take back. For anything older, ask your accountant."
    last = max(recent, key=lambda receipt: receipt.id)
    firms.delete_receipt(client.id, last.id)
    what = f"{last.shop or 'the last one'}" + (f", {money(last.total_pence)}" if last.total_pence is not None else "")
    return f"Done, I've deleted {what}."


# Reminders. Jack messages first here, so they need the template Meta has approved.


def can_remind():
    """True if reminders are set up at all."""
    return bool(settings.WHATSAPP_NUMBER and settings.WHATSAPP_RECEIPTS_TEMPLATE)


def due_a_reminder(client, now):
    """True if it's time for Jack to remind this client by himself."""
    if not client.reminders_on or client.reminders_sent >= MAX_REMINDERS:
        return False
    if client.reminded_at and now - database.as_utc(client.reminded_at) < REMIND_AFTER:
        return False
    # They said that's everything, and nothing's come since: leave them alone for a month.
    said_done = client.done_at and (client.last_sent_at is None or client.done_at >= client.last_sent_at)
    return now - firms.last_heard(client) >= (REMIND_AFTER_DONE if said_done else REMIND_AFTER)


def remind(client):
    """Send one reminder. Return True if it went."""
    firm = firms.get_firm(client.firm_id)
    # Counted whatever happens, so a number that fails isn't tried every hour.
    firms.change_firm_client(client.id, reminded_at=database.now_utc(), reminders_sent=client.reminders_sent + 1)
    try:
        send_template(client.mobile, settings.WHATSAPP_RECEIPTS_TEMPLATE, {"1": firm.name})
        return True
    except Exception as error:
        print(f"Receipt reminder failed: {type(error).__name__}", flush=True)
        note_problem(None, f"A receipt reminder to one of {firm.name}'s clients didn't send.")
        return False


def why_not_remind(client, now):
    """Return why the firm can't remind this client now, or "" if they can."""
    if not can_remind():
        return "Reminders aren't switched on yet."
    if client.status != "joined":
        return "They haven't joined yet, so send them their link again."
    if not firms.covered(client):
        return "You have more clients than you have room for, so Jack can't remind this one."
    if not client.reminders_on:
        return "They've turned reminders off, so give them a ring."
    if not daytime(now):
        return "Jack only messages people between 10am and 7pm."
    if client.reminded_at and now - database.as_utc(client.reminded_at) < REMIND_AGAIN_AFTER:
        return "They had a reminder in the last 3 days."
    return ""


def send_receipt_reminders():
    """Remind everyone who's gone quiet. Runs hourly, and only messages people in the daytime."""
    now = database.now_utc()
    if not (can_remind() and daytime(now)):
        return
    for client in firms.joined_clients():
        # Someone who's since signed up to Ask Jack themselves talks to Jack about their own business now.
        own_business = database.get_client_by_owner(client.mobile)
        if due_a_reminder(client, now) and firms.covered(client) and not (own_business and own_business.active):
            remind(client)
