"""The setup form a new customer fills in before their setup call.

James makes a private link on the admin page and sends it to the customer, or someone who
pays online is sent straight to theirs (see start_after_payment). The form itself
is a page on askjack.uk, which sends the answers here. They're checked, saved in the
database, and James gets a text to say they've arrived.

UK phone rules (Ofcom) say each customer's Twilio number must be registered to them, so
the form also asks for their address and either a public page for their business or a
photo of their ID. The photo is sent on its own, before the answers, to /setup-form/<code>/id.
"""

import re

import requests
from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse

import settings
from ai import uk_mobile
from alerts import try_send
from database import get_setup_form, get_setup_id, save_setup_answers, save_setup_id, setup_form_for_payment
from web import page

router = APIRouter(prefix="/setup-form")

# Where the form page lives. James's link is this with ?code=... on the end.
FORM_PAGE = "https://askjack.uk/setup"

# Bigger than any honest form, so a huge upload is turned away before it's read as JSON.
MAX_BODY_BYTES = 20_000

# Every question, in the order the admin page shows the answers:
# (key, label, most characters allowed, needed on every form).
FIELDS = [
    ("your_name", "Your name", 80, True),
    ("business_name", "Business name", 80, True),
    ("mobile", "Mobile", 20, True),
    ("email", "Email", 120, True),
    ("network", "Mobile network", 40, True),
    ("phone", "iPhone or Android", 20, True),
    ("plan", "Plan", 10, True),
    ("id_address", "Home address (for their number)", 300, True),
    ("public_page", "Public page for the business", 300, False),
    ("text_back", "Text to missed callers", 320, False),
    ("family_numbers", "Family and friends numbers", 1000, False),
    ("legal_name", "Legal name", 120, False),
    ("address", "Business address", 300, False),
    ("customer_contact", "Phone or email for customers", 120, False),
    ("bank_details", "Bank details for invoices", 300, False),
    ("last_invoice", "Last invoice number", 12, False),
    ("payment_days", "Days to pay", 3, False),
    ("colour", "Colour", 40, False),
    ("review_link", "Google review link", 300, False),
    ("prices", "Prices", 2000, False),
    ("notes", "Anything else", 1000, False),
]

LABELS = {key: label for key, label, _, _ in FIELDS}
# The plans as the form shows them, and the value each is saved as on the client.
PLANS = {"Starter": "starter", "Pro": "pro", "Pro Plus": "plus"}
PHONES = ("iPhone", "Android", "Other")


def check_answers(data):
    """Return (problem, None) if something's wrong, or (None, the answers ready to save).

    data is what the page sent. Anything that isn't one of our questions is ignored.
    """
    if not isinstance(data, dict):
        return "Something went wrong sending the form. Please try again.", None
    answers = {}
    for key, label, most, needed in FIELDS:
        value = data.get(key, "")
        value = value.strip().replace("\r\n", "\n") if isinstance(value, str) else ""
        if needed and not value:
            return f"Please fill in: {label}.", None
        if len(value) > most:
            return f"{label} is too long. Please shorten it.", None
        answers[key] = value
    mobile = uk_mobile(answers["mobile"], answers["mobile"])
    if mobile is None:
        return "Please give your mobile as a UK number, like 07700 900123.", None
    answers["mobile"] = mobile
    if "@" not in answers["email"] or "." not in answers["email"].split("@")[-1]:
        return "Please check your email address.", None
    if answers["plan"] not in PLANS or answers["phone"] not in PHONES:
        return "Please pick a plan, and iPhone or Android.", None
    for key in ("last_invoice", "payment_days"):
        if answers[key] and not answers[key].isdigit():
            return f"{LABELS[key]} must be a number.", None
    # For registering their number: a Facebook page, Checkatrade profile or the like, typed any way.
    page_link = answers["public_page"]
    if page_link:
        if not page_link.startswith(("https://", "http://")):
            page_link = "https://" + page_link
        if " " in page_link or "." not in page_link.split("//", 1)[1]:
            return "Please check the link to your business page, like facebook.com/yourbusiness.", None
        answers["public_page"] = page_link
    # It gets texted to customers, so only a proper web address will do.
    if answers["review_link"] and not answers["review_link"].startswith("https://"):
        return "The review link must start with https://, like the one Google gives you.", None
    return None, answers


# Paying online: each Stripe payment link sends the customer back here once they've paid, to
# /setup-form/start?plan=pro&session_id={CHECKOUT_SESSION_ID} (Stripe fills in the id).
STRIPE_CHECKOUTS = "https://api.stripe.com/v1/checkout/sessions/"
PAID_PLANS = {"pro": "Pro", "plus": "Pro Plus", "starter": "Starter"}


def paid_checkout(session_id):
    """Ask Stripe whether this checkout went through. Return (customer's name, subscription ID) if so, else None.

    The address can be typed by anyone, so the checkout is always checked with Stripe itself.
    """
    if not settings.STRIPE_SECRET_KEY or not re.fullmatch(r"cs_(live|test)_[A-Za-z0-9]{10,200}", session_id):
        return None
    try:
        response = requests.get(STRIPE_CHECKOUTS + session_id, auth=(settings.STRIPE_SECRET_KEY, ""), timeout=10)
    except requests.RequestException:
        return None
    if response.status_code != 200:
        return None
    checkout = response.json()
    # "complete" covers the free month too, when nothing has been charged yet.
    if checkout.get("status") != "complete":
        return None
    details = checkout.get("customer_details") or {}
    name = (details.get("name") or "").strip()
    # A payment link for a monthly plan starts a subscription. Kept so James can start their free month later.
    subscription = checkout.get("subscription") or ""
    if not isinstance(subscription, str):
        subscription = ""
    return name[:60] or "New customer", subscription


# Defined before /{code}, or "start" would be read as a form's code.
@router.get("/start")
def start_after_payment(request: Request, session_id: str = "", plan: str = ""):
    """Send someone who just paid straight to a setup form of their own."""
    paid = paid_checkout(session_id)
    if paid is None:
        # Something's not right, or Stripe didn't answer. Stripe emails James about every
        # payment, so he can send the link by hand.
        return page(
            request, "message.html", heading="Thanks for signing up",
            text="We'll email you a link to your setup form within a day. Any questions: hello@askjack.uk.",
        )
    name, subscription = paid
    plan_name = PAID_PLANS.get(plan.lower(), "plan not known")
    code, is_new = setup_form_for_payment(session_id, f"{name}, {plan_name}, paid online", subscription)
    # Only on the first visit, so refreshing the page doesn't text James again.
    if is_new and settings.ALERT_MOBILE and settings.WHATSAPP_NUMBER:
        message = f"Ask Jack: {name} signed up to {plan_name} online. Their setup form is open."
        try_send(settings.ALERT_MOBILE, message, settings.WHATSAPP_NUMBER)
    return RedirectResponse(f"{FORM_PAGE}?code={code}", status_code=303)


@router.get("/{code}")
def form_status(code: str):
    """Tell the page whether its link works, and whether the form was already sent."""
    form = get_setup_form(code)
    if form is None:
        return JSONResponse({"error": "This link doesn't work. Please ask us for a new one."}, status_code=404)
    return {"sent": form.sent_at is not None}


# Big enough for a photo straight off a phone, or a scan as a PDF.
MAX_ID_BYTES = 10 * 1024 * 1024
NEITHER = "Please add a link to a public page for your business, or a photo of your ID, so we can register your number."


def id_type(data):
    """Return the file's type if it's a JPEG, PNG or PDF (read from the file itself, not its name), else None."""
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


@router.post("/{code}/id")
async def send_id(code: str, photo: UploadFile = File(...)):
    """Save a photo of the customer's ID with their form, for registering their number with Twilio."""
    data = await photo.read(MAX_ID_BYTES + 1)
    if len(data) > MAX_ID_BYTES:
        return JSONResponse({"error": "That photo is too big. Please send one under 10 MB."}, status_code=413)
    content_type = id_type(data)
    if content_type is None:
        return JSONResponse({"error": "Please send a photo (JPEG or PNG) or a PDF of your ID."}, status_code=400)
    if not save_setup_id(code, data, content_type):
        return JSONResponse({"error": "This link doesn't work. Please ask us for a new one."}, status_code=404)
    return {"ok": True}


@router.post("/{code}")
async def send_form(request: Request, code: str):
    """Check and save a customer's answers, then let James know."""
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return JSONResponse({"error": "That's too much to send. Please shorten your answers."}, status_code=413)
    try:
        data = await request.json()
    except ValueError:
        data = None
    problem, answers = check_answers(data)
    if problem:
        return JSONResponse({"error": problem}, status_code=400)
    form = get_setup_form(code)
    if form is not None and not answers["public_page"] and get_setup_id(form.id) is None:
        return JSONResponse({"error": NEITHER}, status_code=400)
    if not save_setup_answers(code, answers):
        return JSONResponse({"error": "This link doesn't work. Please ask us for a new one."}, status_code=404)
    # No names in the logs: they're customer details.
    print("A setup form was sent.", flush=True)
    if settings.ALERT_MOBILE and settings.WHATSAPP_NUMBER:
        message = f"Ask Jack: {answers['business_name']} sent their setup form. It's on the admin page."
        try_send(settings.ALERT_MOBILE, message, settings.WHATSAPP_NUMBER)
    return {"ok": True}


# Turning a sent form into a client, from the admin page.

def default_text_back(business_name):
    """The text a missed caller gets, unless the client gives their own."""
    return f"Hi, it's {business_name}. Sorry we missed your call. What can we help with? We'll call you back today."


def ref_letters_for(business_name):
    """Make 2 to 4 reference letters from a business name, like DP for Dave's Plumbing."""
    words = ["".join(c for c in word if c.isascii() and c.isalpha()) for word in business_name.split()]
    letters = "".join(word[0] for word in words if word).upper()[:4]
    if len(letters) < 2:
        # One word, like "Sparkies": use its first letters instead.
        letters = "".join(c for c in business_name if c.isascii() and c.isalpha()).upper()[:3]
    return letters if len(letters) >= 2 else "AJ"


def family_numbers(text):
    """Return (the UK numbers found, one a line, and the lines that didn't have one)."""
    found, unread = [], []
    for line in text.splitlines():
        if not line.strip():
            continue
        digits = "".join(c for c in line if c.isdigit())
        number = uk_mobile(digits, line)
        if number is None and digits.startswith("44") and len(digits) == 12:
            number = "+" + digits
        elif number is None and digits.startswith("0") and len(digits) == 11:
            number = "+44" + digits[1:]
        if number:
            found.append(number)
        else:
            unread.append(line.strip())
    return found, unread


def details_from(answers):
    """Return the quote and invoice details to check and save, or None if some are missing.

    Legal name, address and bank details are all needed, like on the client page.
    """
    if not (answers["legal_name"] and answers["address"] and answers["bank_details"]):
        return None
    last = answers["last_invoice"]
    return {
        "legal_name": answers["legal_name"], "address": answers["address"],
        "ref_letters": ref_letters_for(answers["business_name"]),
        "payment_days": answers["payment_days"] or "14", "bank_details": answers["bank_details"],
        "contact": answers["customer_contact"], "brand_colour": "#b8975a",
        "invoice_start": str(int(last) + 1) if last else "1", "quote_start": "1",
        "review_link": answers["review_link"], "show_breakdown": "", "pdf_style": "bold", "header_colour": "",
    }


# Answers that can't be filled in for James: he reads these on the client page.
STILL_TO_DO = ("email", "network", "phone", "colour", "prices", "notes")
DETAIL_KEYS = ("legal_name", "address", "customer_contact", "bank_details", "last_invoice", "payment_days", "review_link")


def still_to_do(answers, details_saved, unread_lines):
    """Return (question, answer) pairs James still needs to deal with by hand."""
    keys = STILL_TO_DO if details_saved else STILL_TO_DO + DETAIL_KEYS
    pairs = [(LABELS[key], answers[key]) for key, _, _, _ in FIELDS if key in keys and answers.get(key)]
    if unread_lines:
        pairs.append(("Family numbers I couldn't read", "\n".join(unread_lines)))
    return pairs
