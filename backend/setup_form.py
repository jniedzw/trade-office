"""The setup form a new customer fills in before their setup call.

James makes a private link on the admin page and sends it to the customer. The form itself
is a page on askjack.uk, which sends the answers here. They're checked, saved in the
database, and James gets a text to say they've arrived.
"""

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

import settings
from ai import uk_mobile
from alerts import try_send
from database import get_setup_form, save_setup_answers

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
PLANS = ("Starter", "Pro")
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
    # It gets texted to customers, so only a proper web address will do.
    if answers["review_link"] and not answers["review_link"].startswith("https://"):
        return "The review link must start with https://, like the one Google gives you.", None
    return None, answers


@router.get("/{code}")
def form_status(code: str):
    """Tell the page whether its link works, and whether the form was already sent."""
    form = get_setup_form(code)
    if form is None:
        return JSONResponse({"error": "This link doesn't work. Please ask us for a new one."}, status_code=404)
    return {"sent": form.sent_at is not None}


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
    if not save_setup_answers(code, answers):
        return JSONResponse({"error": "This link doesn't work. Please ask us for a new one."}, status_code=404)
    # No names in the logs: they're customer details.
    print("A setup form was sent.", flush=True)
    if settings.ALERT_MOBILE and settings.WHATSAPP_NUMBER:
        message = f"Ask Jack: {answers['business_name']} sent their setup form. It's on the admin page."
        try_send(settings.ALERT_MOBILE, message, settings.WHATSAPP_NUMBER)
    return {"ok": True}
