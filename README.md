# Trade Office

[![Tests](https://github.com/jniedzw/trade-office/actions/workflows/tests.yml/badge.svg)](https://github.com/jniedzw/trade-office/actions/workflows/tests.yml)

An office assistant for UK tradespeople, sold as **Ask Jack** ([askjack.uk](https://askjack.uk)). When a plumber or electrician can't answer their phone, the caller gets a text from the business within seconds, so the job isn't lost to the next number on Google. Then "Jack" runs the admin on WhatsApp: jobs, quotes, bookings, invoices and payments, from the tradesperson's own rough messages and voice notes.

Built with Python, FastAPI, SQLModel, Twilio and Stripe, with Claude for reading rough messages. Deployed on Render, running 24/7.

![My page on a phone: Today, Money and Customers, with made-up customers](docs/images/my-page.png)

## Highlights

- **Webhooks done safely:** every Twilio and Stripe request is checked against its signature, and Stripe's are turned away after 5 minutes so they can't be replayed.
- **Each client only ever sees their own data:** every query is scoped to the logged-in client, and tests try to reach another client's customers, PDFs, jobs and invoices to prove they can't.
- **AI that's checked, not trusted:** Claude turns "quote mrs jones new tap 120" or a voice note into a draft, never sets a price itself, and anything that texts a customer is confirmed first. A receipt read off a photo is shown back and only saved after a YES. Evaluation scripts run it against made-up messages and receipts.
- **Built for real phones:** missed calls are caught through call forwarding, WhatsApp alerts fall back to SMS if they aren't delivered within 2 minutes, and repeat scam calls can't run up costs.
- **UK GDPR in the code:** records are deleted after 12 months by a nightly job (including Twilio's own copies), job photos have their location removed, and a client can download all their data or be deleted with every record they own.
- **900+ pytest tests**, run on GitHub Actions with every push.

## What it does

Three plans, each with everything in the one before (`plans.py`):

- **Starter:** missed-call text-back, an alert for every missed call, and customers' replies forwarded to the tradesperson. Family and friends are never texted.
- **Pro:** Jack on WhatsApp. Jobs and a diary, quotes from a message, voice note or photo, PDF quotes and invoices with the trade's own logo, deposits, who owes what, payment reminders, a public page where customers can request a visit, and My page, a private web app for phones.
- **Pro Plus:** the texts Jack sends by himself: day-before reminders, quote follow-ups, review requests (only with the customer's consent) and an optional payment reminder a week after an invoice is overdue. Plus receipts and expenses for the tax return: a photo of a receipt is read by the AI and saved only after a YES, and TAX adds up each UK tax quarter, and a private link shares a quarter or year with their accountant, without customers' phone numbers or addresses (Jack never files anything with HMRC). And yearly reminders: a gas safety check, boiler service or EICR marked as yearly comes back round 11 months later, when Jack asks the trade whether to text the customer (only if the customer agreed, once per due date).
- **For accountants:** their own login, showing every Pro Plus tradesperson who chose to connect to them. They can also pay for clients of any kind who send Jack receipts on WhatsApp: the AI reads each one, the accountant checks anything unclear against the photo, and Jack reminds people who go quiet.

![A sample quote PDF in the trade's own colours](docs/images/quote.png)

Every feature in detail: [docs/features.md](docs/features.md).

## Status

Phase 1 (proof of concept) is complete and Phase 2 is built. The app runs 24/7 on Render and has been tested with real calls on a UK Twilio number, including real call forwarding from a mobile. Next: a first trial with a real tradesperson.

One real-world finding: on iPhones, **Live Voicemail** answers missed calls on the phone itself, so the network never treats them as unanswered and the divert never happens. It has to be turned off during setup.

## How it works

```mermaid
sequenceDiagram
    participant C as Customer
    participant P as Trade's mobile
    participant T as Twilio
    participant A as Trade Office (FastAPI)
    C->>P: Calls, no answer
    P->>T: Forwards unanswered call
    T->>A: POST /voice (signed)
    A->>A: Check Twilio signature
    A->>T: Text the caller back (UK mobiles only)
    A->>A: Log the call
    A->>T: Text the trade a missed-call alert
    A-->>T: TwiML: short message, then hang up
    T->>C: Plays message and sends text
    T->>P: Sends the alert to the trade
```

1. The tradesperson sets their mobile to forward unanswered calls to a Twilio number.
2. Twilio sends the call details to the `/voice` webhook.
3. The app checks the request really came from Twilio (`X-Twilio-Signature`), then texts the caller back if they're on a UK mobile. Withheld numbers and landlines hear a message but aren't texted.
4. Every genuine call is logged with its time, caller and whether a text was sent.
5. The tradesperson gets an alert text for every missed call, e.g. "Missed call from 07… We've texted them back", or a prompt to ring back if the caller couldn't be texted.
6. Family and friends on a skip list never get the business text, but the tradesperson is still alerted that they called.
7. When a customer replies to the text-back, their message is forwarded to the tradesperson's mobile, so replies aren't lost.

## Key endpoints

| Method | Path | Does |
| --- | --- | --- |
| POST | `/voice` | Twilio webhook for missed calls: checks the signature, texts the caller back, alerts the trade |
| POST | `/sms` | Customers' replies to the text-back, forwarded to the tradesperson |
| POST | `/whatsapp` | Jack: commands like `LOG`, `QUOTE`, `SEND`, `INVOICE`, `OWED` and `REMIND`, or plain messages read by the AI |
| POST | `/stripe/webhook` | Plan switches, cancellations and failed payments from Stripe |
| GET, POST | `/q/{id}` | The customer's quote page: view and accept (signed link) |
| GET | `/me`, `/calendar`, `/customers`, `/money`, `/settings` | My page, the tradesperson's own web app |
| GET, POST | `/firm/...` | The accountants' pages, opened with a code sent by text |
| GET, POST | `/admin/...` | My admin pages, opened from a one-time link sent to my phone |

All of them: [docs/endpoints.md](docs/endpoints.md).

## Project layout

```
backend/
  main.py          # FastAPI app and endpoints
  whatsapp.py      # Jack's WhatsApp commands and replies
  alerts.py        # send texts safely and alert me when something fails
  web.py           # the tradesperson's own web pages and login
  admin.py         # my admin pages for managing clients
  setup_form.py    # the new-customer setup form's answers: checked, saved, and a text to me
  plans.py         # the three plans and which features each includes
  billing.py       # Stripe: starting a client's free month when they go live
  stripe_webhooks.py # Stripe telling the app about plan switches, cancellations and failed payments
  templates/       # the HTML for those pages
  models.py        # the database tables (clients, calls, customers, jobs, quotes, invoices)
  database.py      # the functions that read and change them
  sms.py           # send_sms() using the Twilio client
  quotes.py        # read typed quotes, money and dates, signed download links
  pdfs.py          # make quote and invoice PDFs in the client's colours, with their logo
  photos.py        # job photos: checked, turned upright, made smaller, location removed
  icons.py         # the line icons used on My page
  logos.py         # check and resize uploaded logos
  details_form.py  # the checks on a client's quote and invoice details, shared by both pages
  menu.py          # the WhatsApp menus (Jobs, Money, More) and help text
  diary.py         # bookings in UK time and the week ahead
  visit_requests.py # job requests: the rules, the texts, and telling the owner
  request_page.py  # the public "Request a visit" page, with its spam checks and limits
  deposits.py      # reading, checking and saving deposits on quotes
  export.py        # a client's data as an Excel spreadsheet
  weekly.py        # the Sunday 6pm week-ahead update
  summary.py       # the monthly round-up on the 1st: missed calls caught, quotes, money
  expenses.py      # receipts and expenses (Pro Plus): categories, typed EXPENSE, UK tax quarters
  accountant.py    # records for their accountant (Pro Plus): the periods, the figures and the private links
  accountant_page.py # the pages for sharing records, and what the accountant opens
  firms.py         # accountants with a login: who they can see, codes, their clients and receipts
  firm_page.py     # the accountants' own pages at /firm
  firm_chat.py     # what Jack says to accountants' clients on WhatsApp, and when he reminds them
  followups.py     # one nudge about an unanswered quote, and day-before booking reminders
  reviews.py       # one review request after a job, only with the customer's consent
  yearly.py        # yearly checks (Pro Plus): ask the trade, then text the customer, with consent
  voice.py         # voice notes to text, with AssemblyAI's EU service
  ai.py            # read rough messages (quotes, jobs, bookings) with Claude
  eval_quotes.py   # check the AI against 27 made-up quote messages (costs about 25p)
  eval_bookings.py # check the AI's reading of dates and times (costs about 1p)
  eval_router.py   # check the AI turns plain messages into the right command (a few pence)
  eval_receipts.py # check the AI's reading of made-up receipts, drawn as pictures (a few pence)
  ai_costs.py      # what the AI cost in the last 30 days, per client
  settings.py      # app-wide settings read from .env
  add_client.py    # add a real client by answering questions
  list_clients.py  # show every client
  update_client.py # change a client's details, or pause them
  set_business_details.py  # a client's legal name, address and bank details
  delete_client.py # delete a client who's leaving, and all their records
  add_skip_numbers.py  # add a client's family and friends (never texted)
  sample_data.py   # 15 made-up customers for my own test account (Ofcom 07700 900xxx numbers)
  create_button_templates.py # make the WhatsApp button templates in Twilio, run once
  seed.py          # add two fake clients for local testing
  requirements.txt
  .env.example     # the settings the app needs (copy to .env)
```

## Run it locally

Needs Python 3.12+, a Twilio account and [ngrok](https://ngrok.com).

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then fill in your own values
uvicorn main:app --reload
```

Check it's running at http://127.0.0.1:8000, and run the tests with `pytest`. (The interactive `/docs` pages are switched off, because the app is public.)

To receive real calls, expose the app with ngrok and set your Twilio number's "A call comes in" webhook to `https://<your-ngrok-domain>/voice` (HTTP POST). Set `PUBLIC_URL` in `.env` to the same ngrok address, as the signature check depends on it.

## Security and privacy

- Secrets live in `.env`, which is never committed.
- `/voice` rejects any request without a valid Twilio signature, so the public URL can't be used to send texts.
- No public endpoint can send a text on demand: an earlier `/test-sms` endpoint was removed once the app went live, because anyone could have triggered texts at our cost. The one exception is the accountants' login code, which only ever goes to an accountant I've added, at most 10 times a day. The API docs pages are switched off too.
- The job request page is public, so it's careful: it only ever alerts the tradesperson, never the number typed into it. It turns away spam programs (a hidden box and a signed timer), takes at most 5 requests an hour from one sender and 20 a day in all, checks every upload is really a photo, calls no AI, and keeps no internet addresses.
- The call log contains callers' numbers, so it is gitignored. Customers are only ever texted about their own enquiry (UK GDPR).
- If a text fails, the caller still gets a clean message, the tradesperson is told to ring back, and I get an alert text plus a line in the logs. The logs never include a customer's number.
- WhatsApp alerts are opt-in. Each one is held until it's confirmed delivered, and goes by SMS if it fails or takes over 2 minutes, so a missed call isn't lost.
- Each number gets one text-back in 24 hours, and alerts to the tradesperson stop after three calls from that number, so repeated scam calls can't run up costs.
- The web pages only ever show the logged-in tradesperson's own data. Every page and button looks things up by that client, and tests try to reach another client's customers, PDFs, jobs and invoices to prove they can't. Customer names never go in web addresses.
- Logins come from one-time links that work for 15 minutes, and only a hash of each token is stored. My page logins last 30 days from their last use, so a phone that opens it at least once a month stays logged in, and Log out ends one at once. Admin logins last 12 hours.
- Accountants only see people who said yes to them, and a tradesperson who disconnects, pauses or leaves Pro Plus disappears from their page at once. Every page looks people up by accountant as well as by ID, and tests try each address as another accountant. Login codes last 10 minutes and 5 guesses, and the pages stay locked until the accountant agrees to the data protection terms.
- Setup form links hold a random code, and only its hash is stored. Each link is shown once, never put in a web address on my side, and the form is deleted once I've copied the answers in.
- Receipt photos are cleaned like job photos (made smaller, location removed). One waiting for a YES is deleted after a day if the YES never comes. Saved receipts stay while someone is a client, since HMRC asks for records to be kept for about 5 years; Jack tells them to keep their own copy with Download my data, because leaving still deletes everything.
- Call records are deleted after 12 months by a background job (APScheduler) that runs nightly and at every start. Opt-outs are kept, so a STOP is never forgotten. The same job deletes Twilio's own copies of texts, WhatsApps and calls once they're a year old, at most 500 a night. It refuses any date less than a year ago, so a bug can't wipe recent records.

## Setting up a client

The step-by-step checklist for onboarding a new tradesperson, from buying their Twilio number to the live test call, is in [docs/new-client-setup.md](docs/new-client-setup.md). For an accountant, it's [docs/new-accountant-setup.md](docs/new-accountant-setup.md).

## Roadmap

- **Now:** a first trial with a real tradesperson, then a 7-day reliability run
- **Next:** Postgres instead of SQLite on the server
- **Later:** a React dashboard
