# Setting up an accountant

## Once, before the first one

1. Read the terms at `/firm/terms`. They include the data protection contract, so get them checked by someone who knows UK data protection.
2. Publish the privacy page update on askjack.uk.
3. Make the reminder template and send it to Meta for approval: `python create_button_templates.py WHATSAPP_RECEIPTS_TEMPLATE`. Put the ID it prints in Render. Until then everything works except reminders.
4. In Stripe, make a product at £5 a month, then a payment link where the customer can change the quantity. After payment, send them to `https://app.askjack.uk/firm`. Put the link in Render as `STRIPE_FIRM_LINK`. Until then there's no Pay button, and accountants only have the free clients you give them. If the price ever changes, change `FIRM_CLIENT_PRICE` in `billing.py` too.

## For each accountant

1. Admin, Accountants, Add an accountant. Their mobile gets the login codes, so check it with them.
2. Their own page opens. Tap Send on WhatsApp to send them their login.
3. They log in, agree to the terms, and send links to their clients.

## When one leaves

Cancel their subscription in Stripe and set their free clients to 0 on their page in admin. Their clients can't send any more, but they can still log in and download. After 30 days, delete them in admin, which deletes their clients and receipts too. Tradespeople who connected to them keep their own records.
