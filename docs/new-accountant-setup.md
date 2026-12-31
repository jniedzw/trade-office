# Setting up an accountant

## Once, before the first one

1. Read the terms at `/firm/terms`. They include the data protection contract, so get them checked by someone who knows UK data protection.
2. Publish the privacy page update on askjack.uk.
3. Make the reminder template and send it to Meta for approval: `python create_button_templates.py WHATSAPP_RECEIPTS_TEMPLATE`. Put the ID it prints in Render. Until then everything works except reminders.
4. Nothing to do in Stripe: the five packages (£15, £25, £59, £99 and £169 a month) and the page where accountants change or cancel were made on 30 December 2026. If a price changes, make a new price and payment link in Stripe, add the price to the Accountants portal configuration there, then change `FIRM_PACKAGES` in `billing.py` and the prices on askjack.uk/accountants.

## For each accountant

1. If they used the form on askjack.uk/accountants, you get a text and they're at the top of Admin, Accountants. Check who they are, then tap Add. Otherwise use Add an accountant. Their mobile gets the login codes, so check it with them.
2. Their own page opens. Tap Send on WhatsApp to send them their login.
3. They log in, agree to the terms, and send links to their clients. If the code doesn't come by text, they tap Get my code on WhatsApp on the login page.
4. Agreeing to the terms starts their free trial: 60 days with up to 3 clients, and no card. Jack texts you 3 days before it ends if they haven't picked a package, so you can ring them. After it, their clients can't send receipts until they pick one, but they can still log in and download.

## When one leaves

1. If they pay, their package has to be cancelled in Stripe and have ended first. They can do that themselves with Change or cancel.
2. On their page in admin, open They're leaving and tap the button. Their clients can't send any more, but the firm can still log in and download for 30 days.
3. On the 30th day Jack texts you, and again each week until it's done. Delete them in admin, which deletes their clients and receipts too. The terms promise this.

Tradespeople who connected to them keep their own records. Changed their mind? Tap They're staying.
