# New client setup

A checklist for setting up a new tradesperson on Ask Jack, start to finish. It works from anywhere, including abroad: everything is done online, and the setup call is a WhatsApp video call.

Tick each box as you go. Never paste a client's real numbers, bank details or address into code, commits or chat: they go into Twilio, the admin page, or the Render Shell only.

---

## 0. First: your side and the paperwork

Do these before asking the client for anything, so it's clearly a business arrangement from the start.

- [ ] Your own checks done: insurance in place, ICO fee paid, business address on the website
- [ ] Fill in the top of the agreement PDF (`Ask-Jack-customer-agreement-BLANK.pdf`): their name, business, plan, any agreed price, start date. Sign and date both "for Ask Jack" and "for the Processor" lines
- [ ] Email it from hello@askjack.uk. They fill in their email, sign both "by you" and "for the Controller" lines, and send it back. On a phone: open the PDF, tap the pen or Markup icon, and sign with a finger
- [ ] Send the Stripe payment link, and see the first payment or trial start in Stripe

## 1. A week before: collect what you need

Send the client this list and ask them to reply in one message (or fill it in together on a call).

- [ ] Business name, as customers know it (e.g. "Dave's Plumbing")
- [ ] Their first name (Jack says "Morning Dave")
- [ ] Their mobile number
- [ ] Their mobile network (EE, O2, Vodafone, Three, giffgaff…) and phone (iPhone or Android)
- [ ] Plan: Starter (missed calls only) or Pro (everything)
- [ ] The text a missed caller should get, or happy with the default:
      "Hi, it's {business}. Sorry we missed your call. What can we help with? We'll call you back today."
- [ ] Family and friends numbers that should never get the text

Pro only, for quotes and invoices:

- [ ] A photo of one of their old invoices (Jack reads their details and bank details from it), or:
  - [ ] Legal name, like "Dave Smith t/a Dave's Plumbing"
  - [ ] Business address
  - [ ] Bank details for invoices
  - [ ] Phone or email for customers
- [ ] Their last invoice number, so ours carry on from it
- [ ] Days customers get to pay (default 14)
- [ ] Logo (PNG or JPG) and a colour, if they have them
- [ ] Their Google review link, if they want review requests
- [ ] Their price list: a photo, a list, or a few common jobs and prices

### Setup form (the easy way)

Paid online? They're sent straight to their own form, and you get a text. It's under Setup forms, labelled "paid online". Skip making a link.

The form asks which day suits them (from two working days ahead, morning, afternoon or evening). It's only a request, so nothing goes in your calendar.

- [ ] Message them to confirm the day and agree an exact time

- [ ] Admin page → Setup forms → type who it's for (like "Dave, plumber") → **Make a setup form link**. Copy the link straight away: it's only shown once.
- [ ] Send them the message below. You get a text when they've filled it in, and their answers show on the admin page.
- [ ] When it comes back: buy their Twilio number (step 2), then on their form type the number and tap **Add as a client**. Check their client page, do the "Still to do" list, then tap **Done: delete the form**.

```
Hi {first name}, looking forward to getting you set up with Jack. Before our call, could you fill in this short form? It takes about 5 minutes, and you can skip anything you haven't got to hand.

{link}

If you've got a logo, or a photo of one of your old invoices or a price list, just send them here on WhatsApp.
```

### Message to send them (if they'd rather not use the form)

Copy this into WhatsApp. It asks for everything above in plain words. Bank details aren't asked for here: they come from the invoice photo on the call, or they tell you on the call.

```
Hi {first name}, looking forward to getting you set up with Jack. Before our call, could you send me these when you get a minute:

1. Your business name, as customers know it
2. Which network your mobile's on (EE, O2, Vodafone, Three, giffgaff...) and whether it's an iPhone or Android
3. What should a missed caller get by text? Or are you happy with: "Hi, it's {business}. Sorry we missed your call. What can we help with? We'll call you back today."
4. Any family or friends' numbers that should never get that text

For quotes and invoices:
5. A photo of one of your old invoices (Jack reads your details off it on the call)
6. Your last invoice number, so the new ones carry on from it
7. How many days customers get to pay (most use 14)
8. Your logo, if you have one, and a colour you like
9. Your Google review link, if you'd like customers asked for reviews
10. Your prices: a photo of a price list, or just a few common jobs and what you charge

Don't worry if you haven't got some of these. We can sort the rest on the call.
```

## 2. Before the call: Twilio number (about 10 minutes)

In the Twilio Console:

- [ ] Account is upgraded (a trial account can only text verified numbers)
- [ ] Phone Numbers → Buy a number → United Kingdom → **Mobile** (+447…), with Voice and SMS
- [ ] When asked for a regulatory bundle, pick the approved one you already have
- [ ] Friendly name: the client's business name
- [ ] Voice → A call comes in: **Webhook**, `https://trade-office.onrender.com/voice`, **HTTP POST**
- [ ] Voice → Primary handler fails: the **`call-fallback`** TwiML Bin
  (Customers see `app.askjack.uk`, but Twilio keeps using the `onrender.com` address: both reach the same app.)
- [ ] Messaging → A message comes in: **Webhook**, `https://trade-office.onrender.com/sms`, **HTTP POST**
- [ ] Save
- [ ] Check the Twilio balance has room for the month (auto-recharge is on)

## 3. Before the call: add them to Ask Jack (about 10 minutes)

- [ ] From your own alert mobile, send **ADMIN** to Jack on WhatsApp and open the login link (works once, for 15 minutes)
- [ ] **Add a client:** business name, their mobile, their new Twilio number (+447…), plan
- [ ] Open the new client and fill in:
  - [ ] First name
  - [ ] Text-back message (read it out loud: is it how they talk?)
  - [ ] Active is ticked
- [ ] **Quotes and invoices** (Pro; or leave for SETUP on the call):
  - [ ] Legal name, address, bank details, contact, reference letters (2–4 letters, like DPL)
  - [ ] "Start invoices from": their next invoice number
  - [ ] Days to pay, colour, style, Google review link
- [ ] **Logo:** upload it, then open the preview PDF and check it looks right
- [ ] **Family and friends:** add each number
- [ ] Dry run: ring the new Twilio number from your own UK mobile. You should get the text-back, and they should get an alert by text (WhatsApp comes after step 4).
      A caller only gets one text-back a day, so use a different phone for the live test on the call.

## 4. The setup call (about 30 minutes, WhatsApp video)

Book it for a time that suits them in UK time (UK is 5 hours ahead of New York, 8 ahead of California). Have them on a laptop or a second phone if they can, so they can see you while using their mobile.

### a. Divert missed calls to Jack

- [ ] They dial this and press call, using their new Twilio number in full:
      `**004*+447XXXXXXXXX#`
      This sends calls they miss, decline, or get while their phone is off to Jack, as the agreement says. It replaces their voicemail.
- [ ] If their network rejects it, set the three one at a time instead:
  - not answered: `**61*+447XXXXXXXXX#` (or `**61*+447XXXXXXXXX*11*20#` to ring for 20 seconds first)
  - declined or on a call: `**67*+447XXXXXXXXX#`
  - phone off or no signal: `**62*+447XXXXXXXXX#`
- [ ] Check it worked: dial `*#61#` and press call. It should show the new number.

### b. Jack on WhatsApp

Both plans:

- [ ] They save Jack's WhatsApp number in their contacts as "Jack"
- [ ] They send **ALERTS ON**, so missed-call alerts come on WhatsApp, not text

Pro only:

- [ ] They send **hi**. They should get their day and three buttons: Jobs, Money, More
- [ ] If you skipped the invoice details in step 3: they send the old invoice photo with the caption **SETUP**, check what Jack read, and reply **YES**
- [ ] Prices: a photo of their price list with the caption **PRICES**, or **PRICE boiler service 85** for a few
- [ ] They send **PAGE** and open their private page

### c. Test it all, live

- [ ] **Missed call:** someone *else* rings their mobile (a partner, a mate, a second phone, not one used for the dry run today). They let it ring out without declining.
  - [ ] The caller gets the text-back from the business name
  - [ ] They get the alert on WhatsApp
  - [ ] The caller replies to the text, and the reply reaches them
- [ ] **Quote (Pro):** they send **QUOTE** with a small made-up job for themselves, using their own mobile as the customer's number
  - [ ] They tap **Make final**, then **Send to customer**
  - [ ] They open the link on their own phone and tap **Accept**
  - [ ] They get "accepted", tap **Book it in**, and give a time
- [ ] Don't make a test **invoice**: it uses up their next real invoice number.

### d. Show them the basics

- [ ] **HELP** lists everything they can send
- [ ] **UNDO** puts back the last change
- [ ] To switch Jack off: dial `##002#` and press call (their network can turn voicemail back on)
- [ ] They reply to you on WhatsApp if anything looks wrong

## 5. After the call

- [ ] Send the welcome message below the same day
- [ ] Note the setup date, plan and price in Notion
- [ ] Message them the next day: "Any missed calls yet? All OK?"
- [ ] For the first week, check Render's logs once a day for anything red
- [ ] Only deploy in the evening from now on, as a deploy drops calls for 1–2 minutes

### Welcome message

Copy this into WhatsApp after the call, so they have everything in one place.

```
Thanks {first name}, you're all set up! From now on, any call you don't answer gets a text back from {business} within seconds, and you'll get a WhatsApp alert saying who rang.

A few things worth keeping:
- Say "hi" to Jack any time for your day and the menu
- Send HELP to Jack for everything you can ask him
- Send UNDO if Jack gets something wrong
- Send REQUESTS ON for a page where customers can send you jobs, to put on Facebook, Google or your website
- The full guide: askjack.uk/guide
- To switch it off, dial ##002# and press call

Anything at all, message me here or email hello@askjack.uk. I'll check in tomorrow to see how it's going.
```

## If something doesn't work

| Problem | Likely cause | Fix |
|---|---|---|
| Caller still gets voicemail | The divert didn't take, or the network's voicemail wins | Dial `*#61#` to check; dial the `**61*` code again; ask the network to turn off voicemail |
| Caller gets nothing at all | Twilio number's webhook is wrong, or that phone already had a text today | Check the Voice and Messaging URLs in step 2; test from a phone that hasn't rung today |
| Jack says they're not a client | Their mobile in the admin page doesn't match the phone they're messaging from | Fix their mobile on the admin page |
| Alerts come by text, not WhatsApp | ALERTS ON not sent, or WhatsApp couldn't deliver | Send **ALERTS ON**; if it keeps happening, check the template in Twilio |
| A family member got the text | Their number isn't on the family and friends list | Add it on the admin page |
| Calls on WhatsApp don't divert | WhatsApp calls can't be diverted | Nothing to fix: only normal calls go to Jack |
