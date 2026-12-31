# Endpoints

Every route the app serves. The main ones are in the [README](../README.md#key-endpoints).

| Method | Path | Does |
| --- | --- | --- |
| GET | `/` | Health check |
| POST | `/voice` | Twilio webhook for incoming calls |
| POST | `/sms` | Twilio webhook for incoming texts: forwards customers' replies to the tradesperson |
| POST | `/whatsapp` | Twilio webhook for incoming WhatsApp messages: recognises tradespeople by their mobile number, and handles a menu, `LOG` to save a job, `OWED` and `PAID` for money owed, `BOOK` (a new job, an accepted quote like `BOOK Q3`, or on its own to pick from accepted quotes not yet booked) and `WEEK` for the diary, `EXPORT` for all their data, `ALERTS ON`, `ALERTS OFF`, `QUOTE` to save a draft quote and reply with its PDF, `QUOTES` (also under Money in the menu, and on the Money tab of the web page) to list open quotes (drafts, ready to send, waiting for a reply), `SEND` on its own to pick a quote to text, `CHANGE` to edit a draft in plain words, `FINAL` to finish one, `INVOICE` to make an invoice from it (or on its own to pick a quote, accepted ones first), and `PRICE` / `PRICES` to manage standard prices |
| GET | `/quotes/{id}.pdf` | Downloads a quote's PDF; only works with a signed link that expires after 7 days |
| GET | `/invoices/{id}.pdf` | Downloads an invoice's PDF, signed the same way |
| POST | `/whatsapp-status` | Twilio delivery updates: sends a WhatsApp alert by SMS instead if it fails |
| GET, POST | `/q/{id}` | The customer's quote page: view and accept a quote (signed link, 30 days), with unticked boxes for a review request and, for a yearly job on Pro Plus, a reminder when the next one's due |
| GET, POST | `/r/{code}`, `/r/{code}/sent`, `/r/{code}/logo.png` | A tradesperson's public job request page. Off until they switch it on; anyone can open it, so it has a hidden box and a signed timer against spam programs, size limits, and limits per sender and per day |
| GET, POST | `/login/{token}` | Logs a tradesperson in from a one-time WhatsApp link |
| GET | `/me`, `/calendar`, `/customers`, `/customers/{id}`, `/money` | The tradesperson's own pages: Today, Calendar (`?week=1` for the week after), Customers, one customer, Money (`?show=outstanding`, `paid`, `quotes`, or `expenses` on Pro Plus; `overdue` still works for old links) |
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
| GET | `/accountant`, `/accountant/records.xlsx`, `/accountant/records.zip` | Pro Plus: a tax quarter or year for their accountant (`?period=`), and the same files the accountant gets |
| POST | `/accountant/share`, `/accountant/{id}/off` | Makes a private link for the accountant, or turns one off |
| GET | `/a/{code}`, `/a/{code}/records.xlsx`, `/a/{code}/records.zip` | What the accountant opens, with no login (signed link, 30 days, can be turned off) |
| POST | `/accountant/disconnect` | Stops their accountant seeing their records |
| GET, POST | `/firm/login`, `/firm/login/code`, `/firm/logout`, `/firm/terms` | Accountants log in with a code sent by text, and agree to the terms before anything opens |
| GET | `/firm`, `/firm/trades/{id}`, `/firm/clients/{id}`, `/firm/everyone.zip`, `.../records.xlsx`, `.../records.zip` | Everyone an accountant can see, how each is doing, and the downloads |
| POST | `/firm/clients/...` | Adds an accountant's clients, checks or deletes their receipts, reminds them, makes a new invite link |
| GET | `/download` | All the tradesperson's data as a spreadsheet, or a zip with their job photos too |
| GET, POST | `/settings`, `/settings/details`, `/settings/logo`, `/settings/logo/remove`, `/settings/preview.pdf` | Settings: save their details, add or remove a logo, preview a made-up quote in their style |
| POST | `/settings/preferences` | The feature switches (text-back, reminders, quote follow-ups, review requests) and WhatsApp or texts for missed-call alerts |
| GET, POST | `/prices`, `/prices/save`, `/prices/paste`, `/prices/delete`, `/prices/markup` | Their standard prices and materials markup |
| POST | `/logout` | Logs out on this phone or computer |
| GET, POST | `/jobs/{number}/photos...` | A job's photos: add, view and delete |
| GET, POST | `/expenses/{id}/photo.jpg`, `/expenses/{id}/delete` | Pro Plus: a receipt's photo, and deleting an expense saved by mistake (only their own) |
| POST | `/jobs/{number}/yearly` | Pro Plus: makes a job yearly (gas safety check, boiler service, EICR or something else), or not, and records that the customer agreed to a reminder |
| POST | `/jobs/{number}/book`, `/jobs/{number}/tell` | Books in a customer's request, and texts them the time (or that it's off) |
| POST | `/quote/{number}/deposit` | Asks for a deposit on a quote, records that it's arrived, or takes it off |
| POST | `/quote/{number}/delete`, `/customers/{id}/delete` | Deletes an open quote, or a customer with no invoices, after a yes. Not once a deposit's been paid |
| GET | `/manifest.webmanifest`, `/static/...` | The name, icon and colours a phone needs to put My page on its home screen |
| GET | `/setup-form/start` | Stripe sends customers here after they pay; the app checks the checkout with Stripe, makes their setup form and sends them to it |
| GET, POST | `/setup-form/{code}` | The new-customer setup form on askjack.uk checks its link and sends its answers here (only askjack.uk is allowed to call it from a browser) |
| GET, POST | `/admin/...` | My admin pages for clients, and for accountants at `/admin/accountants`, opened from a one-time link sent to my phone |
