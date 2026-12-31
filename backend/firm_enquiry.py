"""The form on askjack.uk/accountants, where an accountant asks to try Ask Jack.

It only puts them on James's list and texts him. Nobody gets a login, or a text, until he adds
them, so the form can't be used to run up a bill or to pester someone else's phone.
"""

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

import firms
import settings
from alerts import try_send
from quotes import uk_phone
from request_page import one_line, sender_of, sent_too_many, tidy_name

router = APIRouter()

# Bigger than any honest form, so a huge upload is turned away before it's read.
MAX_BODY_BYTES = 5_000
# With this many waiting, something's wrong: stop saving and texting until James has been through them.
MAX_WAITING = 40


def check_enquiry(data):
    """Return (what's wrong, None), or (None, the answers ready to save)."""
    answers = data if isinstance(data, dict) else {}
    firm = one_line(answers.get("firm"))[:80]
    name = tidy_name(one_line(answers.get("name")))[:60]
    mobile = uk_phone(one_line(answers.get("mobile"))[:30]) or ""
    if not firm or not name:
        return "Please type your firm's name and your name.", None
    if not mobile.startswith("+447"):
        return "Please use a UK mobile, like 07700 900123. We text your login codes to it.", None
    return None, {"firm_name": firm, "contact_name": name, "mobile": mobile}


def save_enquiry(answers):
    """Add them to the list and text James. Someone who's already on it, or has a login, isn't added twice."""
    if len(firms.enquiries()) >= MAX_WAITING:
        return False
    if firms.add_enquiry(**answers) and settings.ALERT_MOBILE and settings.WHATSAPP_NUMBER:
        # Their name and mobile stay out of it: we promise to forget those sooner than Twilio forgets a text.
        message = (
            f"Ask Jack: new accountant. {answers['firm_name']} would like to try it free.\n\n"
            f"Check who they are, then tap Add: {settings.PUBLIC_URL}/admin/accountants"
        )
        try_send(settings.ALERT_MOBILE, message, settings.WHATSAPP_NUMBER)
    return True


def sorry(text, status_code):
    return JSONResponse({"error": text}, status_code=status_code)


@router.post("/accountant-enquiry")
async def ask_to_try(request: Request):
    """Take the form's answers. A mobile we know gets the same answer as any other, so nobody can find out who uses Ask Jack."""
    body = await request.body()
    if len(body) > MAX_BODY_BYTES:
        return sorry("That's too much to send. Please shorten your answers.", 413)
    try:
        data = await request.json()
    except ValueError:
        data = None
    # A box people can't see. Only a program fills it in, and it's told all is well so it doesn't try again.
    if isinstance(data, dict) and data.get("company_fax"):
        return {"ok": True}
    problem, answers = check_enquiry(data)
    if problem:
        return sorry(problem, 400)
    if sent_too_many("accountants", sender_of(request)):
        return sorry("That's a lot of forms at once. Please email hello@askjack.uk instead.", 429)
    # Saving and texting take a moment, so they don't hold up anyone else.
    if not await run_in_threadpool(save_enquiry, answers):
        return sorry("We can't take this form right now. Please email hello@askjack.uk instead.", 503)
    return {"ok": True}
