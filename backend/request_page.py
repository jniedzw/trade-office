"""The public "Request a visit" page: /r/daves-plumbing-k7m2.

A customer says what they need, and it's saved as a job for the tradesperson. Anyone can
open it, so everything sent is checked here, and there are limits on how much can be sent.
"""

import asyncio
import hashlib
import hmac
import re
import time
import unicodedata
from collections import defaultdict, deque
from datetime import timedelta

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.datastructures import UploadFile

import photos as job_photos
import settings
import visit_requests
from alerts import note_problem
from database import (
    add_job_photo,
    customers_for,
    digits_of,
    get_business_details,
    get_client_by_request_code,
    get_job,
    name_key,
    now_utc,
    request_for_job,
    requests_since,
    save_request,
)
from quotes import tidy_address, uk_phone
from web import page
from whatsapp import distinct_name, spaced_phone

router = APIRouter()

MAX_PHOTOS = 4
MAX_NAME, MAX_ADDRESS, MAX_DETAILS = 60, 200, 1000
# Four big photos and the words. The page makes photos smaller first, so most are far under this.
MAX_BODY_BYTES = 45 * 1024 * 1024
# A person can't fill the form in faster than this many seconds; a spam program does.
FASTEST = 3
# The most requests one page takes in a day, and one internet connection sends it in an hour.
MAX_PER_DAY = 20
MAX_PER_HOUR = 5

# When each connection last sent requests, by page. Kept in memory only and never saved, so
# nobody's internet address is stored.
recent_senders = defaultdict(deque)
# One request with photos at a time: four big photos take a lot of the server's memory.
one_at_a_time = asyncio.Lock()

POSTCODE = re.compile(r"([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})")


def stamp(code, seconds):
    """Return the time the page was opened, signed so it can't be made up."""
    secret = (settings.QUOTE_LINK_SECRET or settings.TWILIO_AUTH_TOKEN).encode()
    signature = hmac.new(secret, f"request:{code}:{seconds}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{seconds}.{signature}"


def looks_like_spam(code, form):
    """True if a program filled the form in: it used the hidden box, or was faster than a person could be."""
    if str(form.get("company_fax") or "").strip():
        return True
    seconds, _, _ = str(form.get("opened") or "").partition(".")
    if not seconds.isdecimal() or not seconds.isascii() or not hmac.compare_digest(str(form.get("opened")).encode(), stamp(code, int(seconds)).encode()):
        return True
    return time.time() - int(seconds) < FASTEST


def sender_of(request):
    """The internet address a request came from, as passed on by the servers in front of ours.

    It could be faked, so it only slows one sender down. The daily limit is the real cap.
    """
    passed_on = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
    return passed_on.strip() or (request.client.host if request.client else "")


def sent_too_many(client_id, sender):
    """True if this connection has already sent this page its fair share in the last hour."""
    now = time.time()
    # Forget everyone who's been quiet for an hour, so this never grows for long.
    for key in [key for key, times in recent_senders.items() if not times or times[-1] < now - 3600]:
        del recent_senders[key]
    times = recent_senders[(client_id, sender)]
    while times and times[0] < now - 3600:
        times.popleft()
    if len(times) >= MAX_PER_HOUR:
        return True
    times.append(now)
    return False


def one_line(text):
    """Tidy a typed line: no line breaks, hidden characters or double spaces."""
    text = "".join(" " if c.isspace() else c for c in str(text or "") if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(text.split())


# Small words that stay small inside a name, like Vincent van Dyke.
SMALL_NAME_WORDS = {"and", "bin", "da", "de", "del", "della", "der", "di", "du", "la", "le", "van", "von"}


def tidy_name(name):
    """Give a name its capitals, like "sarah o'brien-jones" to "Sarah O'Brien-Jones".

    People type fast on phones, and the name goes in their texts and on their quote. Only
    words typed all in small letters change, so McDonald and DJ stay exactly as typed.
    """
    def capitals(word):
        # The first letter, one after a hyphen, and the one after O' or D'.
        return re.sub(r"^\w|(?<=-)\w|(?<=^[od]['’])\w", lambda letter: letter[0].upper(), word)

    return " ".join(
        word if word != word.lower() or (place and word in SMALL_NAME_WORDS) else capitals(word)
        for place, word in enumerate(name.split())
    )


def check_form(form):
    """Return (problems, answers): problems is {field: what's wrong}, empty if it can be saved."""
    problems = {}
    name, address = tidy_name(one_line(form.get("name"))), one_line(form.get("address"))
    postcode = POSTCODE.fullmatch(one_line(form.get("postcode")).upper().replace(" ", ""))
    details = "\n".join(filter(None, (one_line(line) for line in str(form.get("details") or "").splitlines())))
    phone = uk_phone(str(form.get("phone") or ""))
    days = [day for day in visit_requests.DAYS if day in form.getlist("days")]
    time_of_day = str(form.get("time") or "")

    # Letters, spaces and the marks real names have. The name goes in texts, so no links or numbers.
    if not name:
        problems["name"] = "Please give your name."
    elif len(name) > MAX_NAME or not all(c.isalpha() or unicodedata.category(c)[0] == "M" or c in " '’-.&," for c in name) \
            or not any(c.isalpha() for c in name) or re.search(r"\w\.\w{2,}", name):
        problems["name"] = "Please use just your name, like Sarah Jones."
    if not phone:
        problems["phone"] = "Please give a UK phone number, like 07700 900123."
    if not address:
        problems["address"] = "Please give the address where the work is."
    elif len(address) > MAX_ADDRESS:
        problems["address"] = "That address is too long. Please shorten it."
    if postcode is None:
        problems["postcode"] = "Please give a full postcode, like L1 0AH."
    if len(details) < 5:
        problems["details"] = "Please say what needs doing."
    elif len(details) > MAX_DETAILS:
        problems["details"] = f"Please keep it under {MAX_DETAILS:,} characters."
    return problems, {
        "name": name, "phone": phone or "", "address": address,
        "postcode": f"{postcode[1]} {postcode[2]}" if postcode else "", "details": details,
        "suits": visit_requests.suits_text(days, time_of_day), "urgent": form.get("urgent") == "yes",
    }


def name_to_save(client_id, name, phone, address):
    """Return the customer's name, told apart from anyone else with it.

    Anyone can type any name here, so it only joins a customer they already have if the
    phone number matches too. Otherwise a stranger could change Mrs Jones's number.
    """
    known = next((c for c in customers_for(client_id) if name_key(c["name"]) == name_key(name)), None)
    if known is None:
        return name
    if known["phone"] and digits_of(known["phone"]) == digits_of(phone):
        return known["name"]
    return distinct_name(client_id, name, address)


def show_form(request, client, status_code=200, values=None, problems=None, opened=None, trouble="", lost_photos=False):
    """The form, with whatever they'd already typed still in it."""
    details = get_business_details(client.id)
    contact = details.contact if details else ""
    phone = uk_phone(contact) if contact else ""
    return page(
        request, "request_visit.html", status_code=status_code, business_name=client.business_name,
        code=client.request_code, has_logo=bool(details and details.logo), values=values or {}, problems=problems or {},
        opened=opened or stamp(client.request_code, int(time.time())), trouble=trouble, lost_photos=lost_photos,
        ring=phone or "", ring_shown=spaced_phone(phone) if phone else "",
        days=visit_requests.DAYS, max_photos=MAX_PHOTOS, max_details=MAX_DETAILS,
    )


def not_here(request):
    """What anyone sees at an address with no page, or one that's been turned off."""
    return page(
        request, "message.html", status_code=404, heading="This page isn't available",
        text="Please get in touch with the business directly.",
    )


@router.get("/r/{code}", response_class=HTMLResponse)
def request_form(request: Request, code: str):
    client = get_client_by_request_code(code)
    return show_form(request, client) if visit_requests.page_is_on(client) else not_here(request)


@router.get("/r/{code}/sent", response_class=HTMLResponse)
def request_sent(request: Request, code: str):
    client = get_client_by_request_code(code)
    if not visit_requests.page_is_on(client):
        return not_here(request)
    return page(request, "request_sent.html", business_name=client.business_name, code=code)


@router.get("/r/{code}/logo.png")
def request_logo(code: str):
    client = get_client_by_request_code(code)
    details = get_business_details(client.id) if visit_requests.page_is_on(client) else None
    if details is None or not details.logo:
        return Response(status_code=404)
    return Response(details.logo, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@router.post("/r/{code}", response_class=HTMLResponse)
async def send_request(request: Request, code: str):
    client = get_client_by_request_code(code)
    if not visit_requests.page_is_on(client):
        return not_here(request)
    # Checked before anything's read, so a huge upload can't fill the server.
    size = request.headers.get("content-length", "")
    if not size.isdecimal() or int(size) > MAX_BODY_BYTES:
        return show_form(request, client, 413, trouble="Those photos are too big to send. Please try again with fewer.")
    # Holding this until it's saved also means two taps at once can't both be saved.
    async with one_at_a_time, request.form(max_files=12, max_fields=30) as form:
        sent = RedirectResponse(f"/r/{code}/sent", status_code=303)
        if looks_like_spam(code, form):
            # Looks the same as a real one, so a spam program learns nothing.
            return sent
        problems, answers = check_form(form)
        if problems:
            typed = {key: str(form.get(key) or "") for key in ("name", "phone", "address", "postcode", "details", "time", "urgent")}
            typed["days"] = form.getlist("days")
            # A browser can't be handed its photos back, so say they need adding again.
            lost = any(isinstance(photo, UploadFile) and photo.filename for photo in form.getlist("photos"))
            return show_form(request, client, 400, typed, problems, opened=str(form.get("opened")), lost_photos=lost)
        uploads = [await photo.read(job_photos.MAX_UPLOAD_BYTES + 1) for photo in form.getlist("photos")[:MAX_PHOTOS]
                   if isinstance(photo, UploadFile) and photo.filename]

        today = requests_since(client.id, now_utc() - timedelta(days=1))
        # The same request again, like a second tap on a slow connection, isn't a second job.
        if any(old.details == answers["details"] and job.customer_phone == answers["phone"] for old, job in today):
            return sent
        if len(today) >= MAX_PER_DAY or sent_too_many(client.id, sender_of(request)):
            if len(today) >= MAX_PER_DAY:
                note_problem(client.id, "their request page hit its daily limit.")
            return show_form(request, client, 429, answers, trouble="Sorry, we can't take any more requests here right now. Please ring instead.")

        # Making photos smaller is slow work, so it's done off to the side while other requests carry on.
        cleaned = [photo for photo in [await run_in_threadpool(job_photos.clean_photo, data) for data in uploads] if photo]
        await run_in_threadpool(save_and_tell, client, answers, cleaned)
        return sent


def save_and_tell(client, answers, photos):
    """Save the request as a job with its photos, and tell the owner."""
    address = tidy_address(f"{answers['address']}, {answers['postcode']}")
    name = name_to_save(client.id, answers["name"], answers["phone"], address)
    job_id = save_request(
        client.id, name, answers["phone"], address, visit_requests.short_work(answers["details"]),
        answers["details"], answers["suits"], answers["urgent"],
    )
    for photo in photos:
        add_job_photo(client.id, job_id, photo)
    visit_requests.tell_owner(client, get_job(job_id), request_for_job(client.id, job_id), spaced_phone(answers["phone"]), len(photos))
