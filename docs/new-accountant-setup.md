# Setting up an accountant

## Once, before the first one

1. Read the terms at `/firm/terms`. They include the data protection contract, so get them checked by someone who knows UK data protection.
2. Publish the privacy page update on askjack.uk.
3. Make the reminder template and send it to Meta for approval: `python create_button_templates.py WHATSAPP_RECEIPTS_TEMPLATE`. Put the ID it prints in Render. Until then everything works except reminders.
4. Nothing to do in Stripe: the five packages (£15, £25, £59, £99 and £169 a month) and the page where accountants change or cancel were made on 30 December 2026. If a price changes, make a new price and payment link in Stripe, add the price to the Accountants portal configuration there, then change `FIRM_PACKAGES` in `billing.py` and the prices on askjack.uk/accountants.

## For each accountant

1. Admin, Accountants, Add an accountant. Their mobile gets the login codes, so check it with them.
2. Their own page opens. Tap Send on WhatsApp to send them their login.
3. They log in, agree to the terms, and send links to their clients.

## When one leaves

Cancel their subscription in Stripe and set their free clients to 0 on their page in admin. Their clients can't send any more, but they can still log in and download. After 30 days, delete them in admin, which deletes their clients and receipts too. Tradespeople who connected to them keep their own records.
