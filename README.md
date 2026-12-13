# Trade Office

[![Tests](https://github.com/jniedzw/trade-office/actions/workflows/tests.yml/badge.svg)](https://github.com/jniedzw/trade-office/actions/workflows/tests.yml)

An office assistant for UK tradespeople, sold as **Ask Jack** ([askjack.uk](https://askjack.uk)). When a plumber or electrician can't answer their phone, the caller gets a text from the business within seconds, so the job isn't lost to the next number on Google. Then "Jack" handles the admin on WhatsApp: jobs, quotes, bookings, invoices and payments, in the tradesperson's own words.

Built with Python, FastAPI, SQLModel and Twilio, with Claude for reading rough messages.

## What it does

There are three plans, each with everything in the one before (`plans.py`):

- **Starter:** missed-call text-back.
- **Pro:** Jack on WhatsApp, with jobs, quotes, invoices, My page and forwarded enquiries.
- **Pro Plus:** the texts Jack sends customers by himself: day-before reminders, quote follow-ups, review requests and, if the tradesperson turns it on, one payment reminder when an invoice is a week overdue. They cost per text, so they're on the dearer plan.

- **Missed calls:** texts the caller back from the business, alerts the tradesperson, and forwards the customer's replies. Family and friends are never texted, and STOP is always respected.
- **Jobs and diary on WhatsApp:** log a job, book it in, see the week, then MOVE, CANCEL or mark it DONE. Plain messages work too: "send mrs jones her quote" is understood, and anything that texts a customer is checked first.
- **Quotes:** from a typed message, a voice note or a photo of notes, with the tradesperson's saved prices. Quotes are PDFs with the trade's own logo and colours, and invoice numbers carry on from theirs. Each trade chooses whether customers see just the total or a price for each part. They pick a Bold or Clean style and up to two colours, and any colour is darkened just enough to stay readable. Setup can start from a photo of an old invoice: Jack reads the trade's details and bank details off it, and saves them only after a YES. The customer gets a private link to view and accept the quote; the trade can type their mobile or just share the contact on WhatsApp. Prices can be saved one at a time, as a pasted list, or from a photo of a price list (checked by the tradesperson before saving).
- **Invoices and money:** turn a final quote into an invoice, text it to the customer as a link (SEND INV-0003, or Send on My page), see who owes what, mark payments, and text customers a polite reminder: everyone overdue with REMIND, or one customer by name even before it's due ("Dan Murphy hasn't paid" or "chase Dan Murphy" works too, and NUDGE on an invoiced quote chases the money). Money has a Send reminder button, and reminders use a mobile saved on the customer's page. CALL Q12 or CALL and a name replies with the customer's number to tap, and the quote-accepted message has a Call customer button next to Book it in.
- **Reviews:** one review request the day after a job, only if the customer ticked a box saying yes.
- **Forwarded enquiries:** a tradesperson forwards a customer's WhatsApp messages and photos to Jack, and he saves them as one new job. WhatsApp marks forwarded messages, and each arrives on its own, so Jack holds them for a few seconds and reads the batch together. The AI picks out the work, the postcode or address, and the customer's name and number if they wrote them (an address or number must really be in their words). The photos are cleaned and kept on the job. Forwarding never says who sent a message, so if the name or mobile is missing, Jack asks: sharing the customer's contact fills in both. Jack never messages the customer. Pro and Pro Plus.
- **Follow-ups:** if a quote hasn't been accepted after 3 days, Jack asks the tradesperson whether to send one friendly nudge. Customers booked in for tomorrow get a one-text reminder (REMINDERS OFF stops them). On Pro Plus, with Payment reminders switched on in Settings (it starts off), a customer whose sent invoice is a week overdue gets one polite reminder, unless they've already been reminded. PHONE Dan Murphy 07700 900123, or "Dan's new number is...", changes a customer's number, which then beats the one on old quotes.
- **A monthly round-up** on the 1st: missed calls caught, quotes sent and accepted, and money paid, so customers see what Ask Jack did for them.
- **A morning briefing** with the day's jobs and what's owed, and short menus (Jobs, Money, More) instead of commands to remember.
- **UNDO** for the last change, from WhatsApp or the web.
- **My page:** a private web page logged into from WhatsApp, built for phones first: tabs along the top on a phone, which slide away when scrolling down and come back when scrolling up, a sidebar on a computer, and a + button on every page for New job, New customer, Create quote and Create invoice (final quotes, one tap from an invoice). Each page starts with a summary and its main buttons, with the details folded away below to tap into. Today shows what needs doing, in order: a red banner if anything is overdue, the last 24 hours' missed calls (one row per caller, with their name if Jack knows the number and a Call back button), today's jobs with Call, Directions and Done, accepted quotes to book in, what's owed and paid this month, and what's coming up. Money starts with one big figure, what's owed, saying how much of it is overdue in red and what's been paid this month, then one list at a time (Unpaid, with overdue invoices at the top and the most overdue first, Paid, or Quotes), each invoice with its due date, a status badge, one main button (Send if it hasn't gone, otherwise Mark as paid, which asks first) and the rest under More. A Jobs tab has two views, switched at the top: Week and All jobs (open, done or cancelled, with a search). Week shows a week at a time (a list of days on a phone, seven columns on a computer), booked days tinted and free days marked, with Previous, This week and Next, and jobs not booked yet. Tapping a free day starts a new job on that day, and the New job form can book a job in straight away with a day and a start time. Customers has a card for each customer (address, phone, jobs, when last seen) with Call, Directions, History and New job, and a search that finds them by name, address, postcode or phone number, however it's typed. Each customer's page starts with their details and Call, Directions, New job and New quote, then their jobs, quotes, invoices and notes. Tradespeople can open PDFs, correct a phone number or address, and tap Job done or Mark as paid. From a customer's page they can start a quote, make it final, text it to the customer and make the invoice. Open quotes can be deleted from their page or from Money (not once invoiced), and a customer with no invoices can be deleted with their jobs and quotes, for when they ask for their details to be removed. Each job can have up to 12 photos, like before and after shots, taken with the camera or picked from the phone: they're turned the right way up, made smaller, and stripped of hidden details like where they were taken. The pages use plain words rather than codes and jargon: a quote is "Not finished", "Ready to send", "Waiting for an answer" or "Accepted", lists show the customer and the job instead of J and Q numbers (invoice numbers stay, as customers and accountants use them), and Finish quote replaces Make final. Jack's WhatsApp replies lead with the customer's name too, like "Job saved: Mrs Jones, Leaking radiator (J4)", keeping the code in brackets so commands like DONE J4 and FINAL Q3 still work. Each quote has its own page where costs are added one at a time (labour, materials with the trade's markup, or anything else) and the total adds itself up. A quote can start with no price, like "Quote Mr Patel new tap" on WhatsApp, but it can't be made final or sent until it has one. Settings folds into sections (their details, payment details, invoice and quote numbers, the look of their PDFs and logo, and reviews), each showing a short summary when closed, with Save changes kept in reach, a warning before leaving with changes not saved, and the bank details hidden apart from the last four digits until Change is tapped. Changing where numbering starts never renumbers invoices already made. Underneath, "What Jack does for you" lists each automatic feature with a one-line explanation and its own switch: missed-call text-back (pause it and the owner still hears about every call, but callers aren't texted), day-before reminders (the same as `REMINDERS` on WhatsApp), quote follow-ups and review requests. Each client only sees the switches their plan has: Starter just text-back, Pro text-back too, and Pro Plus all four. Each switch is checked where the feature runs, not just on the page. A Notifications switch chooses WhatsApp or texts for missed-call alerts (the same as `ALERTS`). Then their prices to add, change, paste in or read from up to 5 photos of a price list or supplier invoices (the prices fill the paste box to check, and nothing is saved until Save the list), and their account: their Ask Jack number, how to put Ask Jack on their home screen, Download my data (a spreadsheet, or a zip of the spreadsheet and their job photos in a folder per job if they've added any) and Log out. My page can go on a phone's home screen with its own icon and open like an app (a web app manifest), and PDFs and job photos open in a viewer with a Close button, since an app on the home screen has no Back button.
- **Admin pages** for me, in the same phone-first style as My page: a tab bar (Clients, Setup forms, Stats) on a phone, a sidebar on a computer, and a + button for Add a client and Make a setup link. Clients starts with four figures (clients, missed calls this month, the Twilio balance and the backup, which turns red when one's due), then anything else that needs me (a low Twilio balance, problems this week like texts that didn't send, clients who haven't messaged Jack for 2 weeks, setup forms sent back and paused clients), then a card for each client with their plan, status and missed calls, and a search once there are more than five. Adding a client, this week's problems and Download a backup fold away underneath. Each client's page starts with their name, contact details, Call and Sample quote, this month's figures and anything still to do from their setup form. Client and text-back, Quotes and invoices, Logo, Family and friends and Delete client fold away below, each with a short summary, and the bank details stay hidden apart from the last four digits until Change is tapped. Setup forms groups the links into sent back, waiting and added, with a Copy button for a new link. Stats shows this month's totals, then each client's missed calls, quotes, payments and AI cost: a card each on a phone, one table on a big screen. Under it, "What Jack didn't understand" lists messages that got "Sorry, I didn't catch that", with long numbers taken out, kept for 30 days, to show what to teach Jack next.
- **Test data:** on my own account only (the one with my mobile), the admin page can swap every customer for 15 made-up ones at different stages, from booked to paid, after typing REPLACE. Their numbers are in 07700 900xxx, kept by Ofcom for TV and films, and no reminder texts go to them.
- **A setup form** for new customers: someone who pays online goes straight to their own form (the app checks the payment with Stripe first), or I make a private link on the admin page. They fill in their details on askjack.uk, and I get a text. Because UK phone rules (Ofcom) say every number must be registered to whoever uses it, the form also asks for their address and either a public page for their business or a photo of their ID, for registering their Twilio number. The ID is checked to be a real JPEG, PNG or PDF, only I can view it on the admin page, and it's deleted when I add them as a client, or after 30 days at most. One button then adds them as a client from their answers (name, plan, text-back, family numbers and invoice details), and anything it can't fill in, like prices, is listed on their page to do by hand. Their Stripe subscription comes with them, and once they're set up, a Go live button on their page restarts their 30 free days in Stripe from that day, so the free month isn't used up while their number is being registered.
- **Stripe webhooks**: Stripe tells the app when something changes, at `/stripe/webhook`. Every call is checked against Stripe's HMAC-SHA256 signature (and turned away if it's over 5 minutes old, so it can't be replayed). A plan switch in Stripe's customer portal updates the client's plan, a cancellation texts me the date their paid month ends, an ended subscription pauses their service, and a failed payment texts me while Stripe retries. Someone who pays but closes the page before reaching their setup form still gets one, and I can make them a fresh link from the admin page. A customer who cancels and later signs up again is turned back on from their page with their new subscription, which ends its free month straight away, so returning customers pay from day one. The admin stats page adds up every subscription in Stripe to show what comes in each month, after discount codes, with customers still in their free month shown separately.
- **Their data, their way out:** a full Excel export at any time, and deleting a client removes every record they own.

## Status

Phase 1 (proof of concept) is complete and Phase 2 is built. The app is deployed on Render and runs 24/7, and it has been tested with real calls on a UK Twilio number, including real call forwarding from a mobile. It has 664 pytest tests, run on GitHub Actions with every push, plus small evaluation scripts that check the AI against made-up messages. Next: a first trial with a real tradesperson.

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

## Endpoints

| Method | Path | Does |
| --- | --- | --- |
| GET | `/` | Health check |
| POST | `/voice` | Twilio webhook for incoming calls |
| POST | `/sms` | Twilio webhook for incoming texts: forwards customers' replies to the tradesperson |
| POST | `/whatsapp` | Twilio webhook for incoming WhatsApp messages: recognises tradespeople by their mobile number, and handles a menu, `LOG` to save a job, `OWED` and `PAID` for money owed, `BOOK` (a new job, an accepted quote like `BOOK Q3`, or on its own to pick from accepted quotes not yet booked) and `WEEK` for the diary, `EXPORT` for all their data, `ALERTS ON`, `ALERTS OFF`, `QUOTE` to save a draft quote and reply with its PDF, `QUOTES` (also under Money in the menu, and on the Money tab of the web page) to list open quotes (drafts, ready to send, waiting for a reply), `SEND` on its own to pick a quote to text, `CHANGE` to edit a draft in plain words, `FINAL` to finish one, `INVOICE` to make an invoice from it (or on its own to pick a quote, accepted ones first), and `PRICE` / `PRICES` to manage standard prices |
| GET | `/quotes/{id}.pdf` | Downloads a quote's PDF; only works with a signed link that expires after 7 days |
| GET | `/invoices/{id}.pdf` | Downloads an invoice's PDF, signed the same way |
| POST | `/whatsapp-status` | Twilio delivery updates: sends a WhatsApp alert by SMS instead if it fails |
| GET, POST | `/q/{id}` | The customer's quote page: view and accept a quote (signed link, 30 days) |
| GET, POST | `/login/{token}` | Logs a tradesperson in from a one-time WhatsApp link |
| GET | `/me`, `/calendar`, `/customers`, `/customers/{id}`, `/money` | The tradesperson's own pages: Today, Calendar (`?week=1` for the week after), Customers, one customer, Money (`?show=outstanding`, `paid` or `quotes`; `overdue` still works for old links) |
| POST | `/customers/{id}/notes`, `/customers/{id}/details` | Save a customer's notes, or correct their phone or address |
| POST | `/customers/{id}/quote`, `/customers/{id}/quotes/{n}/final`, `.../send`, `.../invoice` | Quote, finish, send and invoice from a customer's page, doing the same as the WhatsApp commands |
| GET, POST | `/new/quote`, `/new/job` | Start a quote (for anyone, a customer or a logged job) or log a new job from the web, no AI needed for the job; a day and time book it in (`?day=` fills in the date, `?new=customer` heads it New customer) |
| GET | `/new/invoice` | Create invoice: final quotes not invoiced yet, each with a Make invoice button |
| GET, POST | `/quote/{n}`, `/quote/{n}/costs`, `/quote/{n}/costs/{i}/remove`, `/quote/{n}/work`, `/quote/{n}/final` | One quote's page: add and remove costs, change the work, make it final (not once it's invoiced) |
| POST | `/jobs/{number}/done`, `/invoices/{number}/paid`, `/undo` | The Job done, Mark as paid and Undo buttons |
| GET | `/my/quotes/{id}.pdf`, `/my/invoices/{id}.pdf` | PDFs for the logged-in tradesperson |
| GET | `/view` | One of their PDFs or job photos, with Close and Save buttons |
| POST | `/invoices/{number}/remind` | The Send reminder button on Money |
| POST | `/prices/photos` | Reads prices from photos into the paste box, to check before saving |
| GET | `/download` | All the tradesperson's data as a spreadsheet, or a zip with their job photos too |
| GET, POST | `/settings`, `/settings/details`, `/settings/logo`, `/settings/logo/remove`, `/settings/preview.pdf` | Settings: save their details, add or remove a logo, preview a made-up quote in their style |
| POST | `/settings/preferences` | The feature switches (text-back, reminders, quote follow-ups, review requests) and WhatsApp or texts for missed-call alerts |
| GET, POST | `/prices`, `/prices/save`, `/prices/paste`, `/prices/delete`, `/prices/markup` | Their standard prices and materials markup |
| POST | `/logout` | Logs out on this phone or computer |
| GET, POST | `/jobs/{number}/photos...` | A job's photos: add, view and delete |
| POST | `/quote/{number}/delete`, `/customers/{id}/delete` | Deletes an open quote, or a customer with no invoices, after a yes |
| GET | `/manifest.webmanifest`, `/static/...` | The name, icon and colours a phone needs to put My page on its home screen |

| GET | `/setup-form/start` | Stripe sends customers here after they pay; the app checks the checkout with Stripe, makes their setup form and sends them to it |
| GET, POST | `/setup-form/{code}` | The new-customer setup form on askjack.uk checks its link and sends its answers here (only askjack.uk is allowed to call it from a browser) |
| POST | `/setup-form/{code}/id` | A photo of the customer's ID, sent before the answers when they have no public business page, for registering their Twilio number |
| GET, POST | `/admin/...` | My admin pages for clients, opened from a one-time link sent to my phone |

## Project layout

```
backend/
  main.py          # FastAPI app and endpoints
  whatsapp.py      # Jack's WhatsApp commands and replies
  alerts.py        # send texts safely and alert me when something fails
  web.py           # the tradesperson's own web pages and login
  admin.py         # my admin pages for managing clients
  setup_form.py    # the new-customer setup form's answers: checked, saved, and a text to me
  billing.py       # Stripe: starting a client's free month when they go live
  stripe_webhooks.py # Stripe telling the app about plan switches, cancellations and failed payments
  templates/       # the HTML for those pages
  models.py        # the database tables (clients, calls, customers, jobs, quotes, invoices)
  database.py      # the functions that read and change them
  sms.py           # send_sms() using the Twilio client
  quotes.py        # read typed quotes, money and dates, signed download links
  pdfs.py          # make quote and invoice PDFs in the client's colours, with their logo
  logos.py         # check and resize uploaded logos
  details_form.py  # the checks on a client's quote and invoice details, shared by both pages
  menu.py          # the WhatsApp menus (Jobs, Money, More) and help text
  diary.py         # bookings in UK time and the week ahead
  export.py        # a client's data as an Excel spreadsheet
  weekly.py        # the Sunday 6pm week-ahead update
  summary.py       # the monthly round-up on the 1st: missed calls caught, quotes, money
  followups.py     # one nudge about an unanswered quote, and day-before booking reminders
  reviews.py       # one review request after a job, only with the customer's consent
  voice.py         # voice notes to text, with AssemblyAI's EU service
  ai.py            # read rough messages (quotes, jobs, bookings) with Claude
  eval_quotes.py   # check the AI against 27 made-up quote messages (costs about 25p)
  eval_bookings.py # check the AI's reading of dates and times (costs about 1p)
  eval_router.py   # check the AI turns plain messages into the right command (a few pence)
  ai_costs.py      # what the AI cost in the last 30 days, per client
  settings.py      # app-wide settings read from .env
  add_client.py    # add a real client by answering questions
  list_clients.py  # show every client
  update_client.py # change a client's details, or pause them
  set_business_details.py  # a client's legal name, address and bank details
  delete_client.py # delete a client who's leaving, and all their records
  add_skip_numbers.py  # add a client's family and friends (never texted)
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
- No public endpoint can send a text on demand: an earlier `/test-sms` endpoint was removed once the app went live, because anyone could have triggered texts at our cost. The API docs pages are switched off too.
- The call log contains callers' numbers, so it is gitignored. Customers are only ever texted about their own enquiry (UK GDPR).
- If a text fails, the caller still gets a clean message, the tradesperson is told to ring back, and I get an alert text plus a line in the logs. The logs never include a customer's number.
- WhatsApp alerts are opt-in. Each one is held until it's confirmed delivered, and goes by SMS if it fails or takes over 2 minutes, so a missed call isn't lost.
- Each number gets one text-back in 24 hours, and alerts to the tradesperson stop after three calls from that number, so repeated scam calls can't run up costs.
- The web pages only ever show the logged-in tradesperson's own data. Every page and button looks things up by that client, and tests try to reach another client's customers, PDFs, jobs and invoices to prove they can't. Customer names never go in web addresses.
- Logins come from one-time links that work for 15 minutes, and only a hash of each token is stored. My page logins last 30 days from their last use, so a phone that opens it at least once a month stays logged in, and Log out ends one at once. Admin logins last 12 hours.
- Setup form links hold a random code, and only its hash is stored. Each link is shown once, never put in a web address on my side, and the form is deleted once I've copied the answers in.
- Call records are deleted after 12 months by a background job (APScheduler) that runs nightly and at every start. Opt-outs are kept, so a STOP is never forgotten. The same job deletes Twilio's own copies of texts, WhatsApps and calls once they're a year old, at most 500 a night. It refuses any date less than a year ago, so a bug can't wipe recent records.

## Setting up a client

The step-by-step checklist for onboarding a new tradesperson, from buying their Twilio number to the live test call, is in [docs/new-client-setup.md](docs/new-client-setup.md).

## Roadmap

- **Now:** a first trial with a real tradesperson, then a 7-day reliability run
- **Next:** Stripe webhooks, so payments, failed payments and cancellations update each client automatically (payments use Stripe payment links for now); Postgres on deployment; deleting old records at Twilio too
- **Later:** a React dashboard
