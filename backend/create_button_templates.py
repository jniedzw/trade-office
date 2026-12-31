"""Create the WhatsApp button templates in Twilio. Run it once, from your laptop:
    python create_button_templates.py
Then put the IDs it prints in .env and in Render's Environment.

Most are only sent as replies inside WhatsApp's 24-hour window, which Twilio
says needs no approval. The weekly, quote-accepted, monthly, nudge, yearly, job-request and receipts ones are the exceptions:
name each on its own (python create_button_templates.py WHATSAPP_ACCEPTED_TEMPLATE)
to create it and submit it to Meta.
"""

import sys

import requests

import settings
from menu import MENU_GROUPS

CONTENT_API = "https://content.twilio.com/v1/Content"

# {{1}} is Jack's reply and {{2}} the quote number. Each button's id is the
# command a tap sends back to us (see ButtonPayload in main.py).
TEMPLATES = {
    "WHATSAPP_DRAFT_BUTTONS": [
        {"title": "Finish quote", "id": "FINAL {{2}}"},
        {"title": "Change", "id": "CHANGE {{2}}"},
    ],
    "WHATSAPP_FINAL_BUTTONS": [
        {"title": "Send to customer", "id": "SEND {{2}}"},
        {"title": "Make invoice", "id": "INVOICE {{2}}"},
    ],
    # Under DONE, once a job's finished: the quote was sent long ago, so only invoicing is left.
    "WHATSAPP_INVOICE_BUTTONS": [
        {"title": "Make invoice", "id": "INVOICE {{2}}"},
    ],
    # Under Who owes me, when something's overdue. No number: it reminds everyone overdue.
    "WHATSAPP_OWED_BUTTONS": [
        {"title": "Send reminders", "id": "REMIND"},
    ],
    # Under a logged job, where {{2}} is the job number.
    "WHATSAPP_JOB_BUTTONS": [
        {"title": "Quote it", "id": "QUOTE JOB {{2}}"},
        {"title": "Book it", "id": "BOOK JOB {{2}}"},
    ],
}


# The main menu: three buttons, one for each group in menu.py.
MAIN_MENU = [{"title": title, "id": f"MENU {group}"} for group, (title, _) in MENU_GROUPS.items()]


def menu_template(name):
    """Return the Content API request for the main menu or one group's menu.

    A group with up to 3 choices is buttons. More than that is a list, opened by a button.
    """
    if name == "WHATSAPP_MENU":
        return template(name, MAIN_MENU)
    group = name.removeprefix("WHATSAPP_").removesuffix("_MENU")
    title, choices = MENU_GROUPS[group]
    if len(choices) <= 3:
        return template(name, [{"title": t, "id": command} for t, command, _ in choices])
    items = [{"item": t, "id": command, "description": d} for t, command, d in choices]
    return {
        "friendly_name": name.lower(),
        "language": "en",
        "variables": {"1": f"{title}: what would you like?"},
        "types": {"twilio/list-picker": {"body": "{{1}}", "button": title, "items": items}},
    }


MENU_NAMES = ["WHATSAPP_MENU", *(f"WHATSAPP_{group}_MENU" for group in MENU_GROUPS)]


# The Sunday week-ahead opener. Jack messages first, outside the 24-hour window,
# so unlike the others this one must be approved by Meta. WhatsApp won't allow new
# lines in a variable, so it's a short summary, and a tap opens the window for details.
WEEKLY = {
    "body": "Hi, it's Jack with your week ahead: {{1}} booked, and {{2}} owed to you. Tap below for the details.",
    "actions": [
        {"title": "See my week", "id": "WEEK"},
        {"title": "Who owes me", "id": "OWED"},
    ],
}


# Sent when a customer accepts a quote on their quote page. Jack messages first here too.
# {{2}} is the quote number, so the button sends BOOK Q12 and Jack knows which job.
ACCEPTED = {
    "body": "Good news: {{1}} accepted quote {{2}} for {{3}}. Tap below to book it in, or to get their number and call them.",
    "actions": [{"title": "Book it in", "id": "BOOK {{2}}"}, {"title": "Call customer", "id": "CALL {{2}}"}],
}


# The round-up on the 1st of each month. {{1}} is the month, {{2}} the month on one line.
MONTHLY = {
    "body": "Hi, it's Jack with your {{1}} round-up: {{2}}. Tap below for the details.",
    "actions": [{"title": "See my month", "id": "MONTH LAST"}],
}


# Sent a few days after a quote went out, if the customer hasn't accepted it. {{2}} is the quote
# number, so the button sends NUDGE Q12 back to us.
NUDGE = {
    # Meta rejects a template that starts or ends with a gap, so it starts with "Hi".
    "body": "Hi, it's Jack. {{1}} hasn't replied to quote {{2}} yet. Want me to send them a friendly follow-up?",
    "actions": [{"title": "Send nudge", "id": "NUDGE {{2}}"}],
}


def nudge_template():
    """Return what the Content API needs to create the quote-nudge template."""
    return {
        "friendly_name": "quote_nudge_jack",
        "language": "en",
        "variables": {"1": "Mrs Jones", "2": "Q12"},
        "types": {"twilio/quick-reply": NUDGE},
    }


# Sent about a month before a yearly check (like a gas safety check) is due. {{4}} is the check's
# number, so the button sends DUE SEND 7 back to us, and Jack texts that customer.
YEARLY = {
    "body": "Hi, it's Jack. {{1}}'s {{2}} is due {{3}}. Want me to text them a reminder?",
    "actions": [{"title": "Send reminder", "id": "DUE SEND {{4}}"}],
}


def yearly_template():
    """Return what the Content API needs to create the yearly-check template."""
    return {
        "friendly_name": "yearly_due_jack",
        "language": "en",
        "variables": {"1": "Mrs Jones", "2": "gas safety check", "3": "on 14 January 2028", "4": "7"},
        "types": {"twilio/quick-reply": YEARLY},
    }


# Sent when a customer fills in the tradesperson's "Request a visit" page. {{4}} is the job's number,
# so the buttons send BOOK J4, CALL J4 and CANCEL J4 back to us.
REQUEST = {
    "body": "Hi, it's Jack. New job request from {{1}}: {{2}}. When: {{3}}. Do you want to book it in?",
    "actions": [
        {"title": "Book it in", "id": "BOOK {{4}}"},
        {"title": "Call customer", "id": "CALL {{4}}"},
        {"title": "Can't do it", "id": "CANCEL {{4}}"},
    ],
}


def request_template():
    """Return what the Content API needs to create the job-request template."""
    return {
        "friendly_name": "job_request_jack",
        "language": "en",
        "variables": {"1": "Mrs Jones", "2": "Leaking kitchen tap", "3": "Tue or Thu, mornings", "4": "J12"},
        "types": {"twilio/quick-reply": REQUEST},
    }


# Reminds an accountant's client to send receipts. {{1}} is the accountant's firm, so they know who it's for.
RECEIPTS = {
    "body": "Hi, it's Jack, collecting receipts for {{1}}. Have you got any to send? Just reply with a photo of each one.",
    "actions": [{"title": "That's everything", "id": "DONE"}, {"title": "Stop reminders", "id": "REMINDERS OFF"}],
}


def receipts_template():
    """Return what the Content API needs to create the receipts-reminder template."""
    return {
        "friendly_name": "receipts_reminder_jack",
        "language": "en",
        "variables": {"1": "Example Accountants"},
        "types": {"twilio/quick-reply": RECEIPTS},
    }


def monthly_template():
    """Return what the Content API needs to create the monthly round-up template."""
    return {
        "friendly_name": "monthly_summary",
        "language": "en",
        "variables": {"1": "November", "2": "14 missed calls, 11 texted back, 3 quotes sent, \u00a31,840.00 paid to you"},
        "types": {"twilio/quick-reply": MONTHLY},
    }


def accepted_template():
    """Return what the Content API needs to create the quote-accepted template."""
    return {
        "friendly_name": "quote_accepted_book_call",
        "language": "en",
        "variables": {"1": "Mrs Jones", "2": "Q12", "3": "£1,250.50"},
        "types": {"twilio/quick-reply": ACCEPTED},
    }


def weekly_template():
    """Return what the Content API needs to create the Sunday week-ahead template."""
    return {
        "friendly_name": "weekly_update",
        "language": "en",
        # Meta checks the example values when it reviews the template.
        "variables": {"1": "4 jobs", "2": "£1,335.50"},
        "types": {"twilio/quick-reply": WEEKLY},
    }


# Templates Jack sends first, which Meta must approve: their name at Meta, and how to make them.
NEEDS_APPROVAL = {
    "WHATSAPP_WEEKLY_TEMPLATE": ("weekly_update", weekly_template),
    "WHATSAPP_ACCEPTED_TEMPLATE": ("quote_accepted_book_call", accepted_template),
    "WHATSAPP_MONTHLY_TEMPLATE": ("monthly_summary", monthly_template),
    "WHATSAPP_NUDGE_TEMPLATE": ("quote_nudge_jack", nudge_template),
    "WHATSAPP_YEARLY_TEMPLATE": ("yearly_due_jack", yearly_template),
    "WHATSAPP_REQUEST_TEMPLATE": ("job_request_jack", request_template),
    "WHATSAPP_RECEIPTS_TEMPLATE": ("receipts_reminder_jack", receipts_template),
}


def submit_for_approval(sid, auth, name):
    """Ask WhatsApp to approve a template. Approval can take a day or two."""
    approval = {"name": name, "category": "UTILITY"}
    response = requests.post(
        f"{CONTENT_API}/{sid}/ApprovalRequests/whatsapp", json=approval, auth=auth, timeout=30
    )
    response.raise_for_status()
    print(f"Submitted for approval: {response.json().get('status')}")


def template(name, buttons):
    """Return what the Content API needs to create one quick reply template."""
    # Example values, which Twilio asks for with every variable it uses.
    variables = {"1": "Draft quote 1 saved."}
    if any("{{2}}" in button["id"] for button in buttons):
        variables["2"] = "1"
    return {
        "friendly_name": name.lower(),
        "language": "en",
        "variables": variables,
        "types": {"twilio/quick-reply": {"body": "{{1}}", "actions": buttons}},
    }


def main():
    # Name templates to make just those, like: python create_button_templates.py WHATSAPP_DRAFT_BUTTONS
    names = sys.argv[1:] or [*TEMPLATES, *MENU_NAMES]
    auth = (settings.TWILIO_API_KEY_SID, settings.TWILIO_API_KEY_SECRET)
    for name in names:
        if name in MENU_NAMES:
            made = menu_template(name)
        elif name in NEEDS_APPROVAL:
            made = NEEDS_APPROVAL[name][1]()
        else:
            made = template(name, TEMPLATES[name])
        response = requests.post(CONTENT_API, json=made, auth=auth, timeout=30)
        response.raise_for_status()
        sid = response.json()["sid"]
        print(f"{name}={sid}")
        if name in NEEDS_APPROVAL:
            submit_for_approval(sid, auth, NEEDS_APPROVAL[name][0])


if __name__ == "__main__":
    main()
