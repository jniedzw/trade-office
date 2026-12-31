"""All of the app's settings in one place."""

import os

from dotenv import load_dotenv

load_dotenv()

# Secrets and machine-specific values, read from .env
TWILIO_ACCOUNT_SID = os.environ["TWILIO_ACCOUNT_SID"]
# The Auth Token is only used to check Twilio's signatures on webhooks.
TWILIO_AUTH_TOKEN = os.environ["TWILIO_AUTH_TOKEN"]
# Sending uses an API key, which can be revoked on its own if it ever leaks.
TWILIO_API_KEY_SID = os.environ["TWILIO_API_KEY_SID"]
TWILIO_API_KEY_SECRET = os.environ["TWILIO_API_KEY_SECRET"]
# The address links use, like https://app.askjack.uk.
PUBLIC_URL = os.environ["PUBLIC_URL"]
# Render sets this to the app's first address, https://trade-office.onrender.com, which still works.
# Twilio's webhooks point there, so its signatures are checked against this one as well.
RENDER_URL = os.environ.get("RENDER_EXTERNAL_URL")
# Optional: the mobile that gets a text when something fails.
ALERT_MOBILE = os.environ.get("ALERT_MOBILE")
# Optional: WhatsApp alerts stay off until both of these are set.
WHATSAPP_NUMBER = os.environ.get("WHATSAPP_NUMBER")
WHATSAPP_ALERT_TEMPLATE = os.environ.get("WHATSAPP_ALERT_TEMPLATE")
# Optional: signs quote PDF links. Quote PDFs can't be downloaded until it's set.
QUOTE_LINK_SECRET = os.environ.get("QUOTE_LINK_SECRET")
# Optional: lets Jack read rough quote messages with AI. Typed quotes work without it.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
# Optional: button templates from create_button_templates.py. Replies have no buttons without them.
WHATSAPP_DRAFT_BUTTONS = os.environ.get("WHATSAPP_DRAFT_BUTTONS")
WHATSAPP_FINAL_BUTTONS = os.environ.get("WHATSAPP_FINAL_BUTTONS")
# Just Make invoice, under DONE. Without it, DONE says to send INVOICE Q12 instead.
WHATSAPP_INVOICE_BUTTONS = os.environ.get("WHATSAPP_INVOICE_BUTTONS")
# Optional: a Stripe restricted key that can only read Checkout Sessions. Lets a customer go
# straight from paying to their setup form. Without it, they're told James will email the link.
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY")
# Optional: the signing secret (whsec_...) of the webhook set up in Stripe. Stripe then tells
# the app about plan switches, cancellations and failed payments. Without it, /stripe/webhook says no.
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET")
# Optional: the Stripe payment link where accountants pay for clients, £5 each a month. Without it, no Pay button.
STRIPE_FIRM_LINK = os.environ.get("STRIPE_FIRM_LINK")
# Reminds an accountant's client to send their receipts. Approved by Meta, since Jack messages first.
# Without it nobody's reminded.
WHATSAPP_RECEIPTS_TEMPLATE = os.environ.get("WHATSAPP_RECEIPTS_TEMPLATE")
# Optional: the Options menu template. Without it, "hi" gets plain help instead.
WHATSAPP_MENU = os.environ.get("WHATSAPP_MENU")
WHATSAPP_JOB_BUTTONS = os.environ.get("WHATSAPP_JOB_BUTTONS")
# Optional: the Sunday week-ahead template, once Meta has approved it. No updates go out without it.
WHATSAPP_WEEKLY_TEMPLATE = os.environ.get("WHATSAPP_WEEKLY_TEMPLATE")
# Tells the owner a customer accepted a quote. Approved by Meta, since Jack messages first.
WHATSAPP_ACCEPTED_TEMPLATE = os.environ.get("WHATSAPP_ACCEPTED_TEMPLATE")
# The monthly round-up on the 1st. Approved by Meta, since Jack messages first. Sent by text without it.
WHATSAPP_MONTHLY_TEMPLATE = os.environ.get("WHATSAPP_MONTHLY_TEMPLATE")
WHATSAPP_OWED_BUTTONS = os.environ.get("WHATSAPP_OWED_BUTTONS")
# Asks the owner whether to chase a quote nobody's answered. Approved by Meta, since Jack messages first.
# Without it Jack doesn't ask, but NUDGE Q12 still works.
WHATSAPP_NUDGE_TEMPLATE = os.environ.get("WHATSAPP_NUDGE_TEMPLATE")
# Asks the owner whether to remind a customer whose yearly check (like a gas safety check) is due.
# Approved by Meta, since Jack messages first. Without it Jack doesn't ask, but DUE still works.
WHATSAPP_YEARLY_TEMPLATE = os.environ.get("WHATSAPP_YEARLY_TEMPLATE")
# Tells the owner about a new request from their "Request a visit" page. Approved by Meta, since Jack
# messages first. Without it the owner gets a text instead.
WHATSAPP_REQUEST_TEMPLATE = os.environ.get("WHATSAPP_REQUEST_TEMPLATE")
# Optional: lets Jack understand voice notes. Without it, he asks for them to be typed.
ASSEMBLYAI_API_KEY = os.environ.get("ASSEMBLYAI_API_KEY")
# Optional: the menu's three groups, from create_button_templates.py.
WHATSAPP_JOBS_MENU = os.environ.get("WHATSAPP_JOBS_MENU")
WHATSAPP_MONEY_MENU = os.environ.get("WHATSAPP_MONEY_MENU")
WHATSAPP_MORE_MENU = os.environ.get("WHATSAPP_MORE_MENU")
