"""The menu and the help text, kept in one place.

"morning" shows three buttons (Jobs, Money, More), and each opens its own short menu.
When a new command works, add it to a group in MENU_GROUPS (or NOT_IN_MENU). A test
fails until every command is in one of them. After changing a group, remake its
template: python create_button_templates.py WHATSAPP_JOBS_MENU (or MONEY, MORE)
"""

# Each group: its button title, and its choices as (title, command, description).
# A group with more than 3 choices becomes a list, since WhatsApp allows 3 buttons.
MENU_GROUPS = {
    "JOBS": ("Jobs", [
        ("Log a job", "LOG", "Save a new job or enquiry"),
        ("New quote", "QUOTE", "Tell Jack about a job"),
        ("Book a job", "BOOK", "Put a job in your diary"),
        ("Job requests", "REQUESTS", "New requests, and your page's link"),
        ("What's on this week", "WEEK", "Your jobs for the next 7 days"),
        ("Job done", "DONE", "Mark a job as finished"),
        ("Yearly checks due", "DUE", "Gas checks, services and EICRs coming up"),
    ]),
    "MONEY": ("Money", [
        ("Who owes me", "OWED", "Unpaid invoices, oldest first"),
        ("Mark as paid", "PAID", "Record a payment"),
        ("My quotes", "QUOTES", "Drafts, ready to send, and waiting"),
        ("Make an invoice", "INVOICE", "From a final quote"),
        ("Add a receipt", "RECEIPT", "Save a receipt for your tax records"),
    ]),
    "MORE": ("More", [
        ("My prices", "PRICES", "See your saved prices"),
        ("My page", "PAGE", "Your jobs and money on the web"),
        ("Help", "HELP", "Everything you can send"),
    ]),
}

# Every choice in every group, in one list.
MENU_CHOICES = [choice for title, choices in MENU_GROUPS.values() for choice in choices]

# Commands reached another way: by buttons, or typed with a quote number.
NOT_IN_MENU = [
    "FINAL", "CHANGE", "PRICE", "MARKUP", "ALERTS", "EXPORT",
    "MOVE", "CANCEL", "UNDO", "SEND", "REMIND", "CALL", "PHONE", "ADDRESS", "CUSTOMERS", "JOB", "NOTE", "MENU", "MONTH", "SETUP", "NUDGE", "REMINDERS",
    "EXPENSE", "TAX", "ACCOUNTANT", "YEARLY", "DEPOSIT",
]

def group_text(group):
    """Return a group's menu as plain text, for when its template isn't set up."""
    title, choices = MENU_GROUPS[group]
    return f"{title}:\n" + "\n".join(f"{command}: {description}" for _, command, description in choices)

HELP_TEXT = (
    "Just tell me what you need, in your own words or a voice note. Like:\n"
    "Quote Mrs Patel bathroom, 3 days, 650 materials\n"
    "Book Mrs Jones boiler service Tuesday 9am\n"
    "Mrs Jones paid\n"
    "Who owes me?\n"
    "You can send photos too: your notes, a price list or an old invoice.\n"
    "Forward me a customer's WhatsApp message, with their photos, and I'll save it as a job.\n\n"
    "Shortcuts, if you like them:\n"
    "LOG and the job, to save a new job\n"
    "QUOTE and the job\n"
    "CHANGE Q6 and what to change\n"
    "FINAL Q6, or FINAL and the customer's name\n"
    "QUOTES to see your open quotes\n"
    "SEND Q6 to text a final quote to the customer, or SEND on its own to pick one\n"
    "NUDGE Q6 to send the customer a friendly follow-up about a quote\n"
    "INVOICE Q6, or INVOICE and the customer's name, or INVOICE on its own to pick one\n"
    "DEPOSIT Q6 50 to ask for a deposit on a quote, and DEPOSIT Q6 PAID when it arrives\n"
    "BOOK and the job and when, to book it in\n"
    "WEEK to see what's on\n"
    "REQUESTS for new job requests and the link to give customers (REQUESTS ON or OFF for the page)\n"
    "REMINDERS OFF to stop texting customers the day before a job (REMINDERS ON to start again)\n"
    "DONE J4, or DONE and the customer's name, when a job's finished\n"
    "MOVE J4 Thursday 2pm, or MOVE Mrs Jones to Thursday 2pm\n"
    "CANCEL J4, or CANCEL and the customer's name\n"
    "UNDO to undo the last thing I did\n"
    "WHY? if you're not sure what I meant, and I'll explain\n"
    "OWED to see who owes you\n"
    "REMIND to text overdue customers a polite reminder, or REMIND and a name to chase one\n"
    "CALL Q6, or CALL and the customer's name, for their number\n"
    "PHONE and the customer's name and number, to change their number\n"
    "ADDRESS and the customer's name and address, to change their address\n"
    "CUSTOMERS for your customers, or a customer's name for their details\n"
    "JOB and the customer's name and the work, to change what their job is\n"
    "NOTE and the customer's name and a note, like where the key is\n"
    "WEEK for your week, or TODAY, TOMORROW or a day like WEEK Thursday\n"
    "PAID INV-0244, or PAID and the customer's name\n"
    "PRICE boiler service 85 to save a price\n"
    "PRICES to see your prices, or PRICES and a list (one a line) or a photo to save lots\n"
    "MARKUP 15 to add 15% to materials\n"
    "EXPORT for all your data as a spreadsheet\n"
    "PAGE for a link to your web page\n"
    "SETUP with a photo of an old invoice, to fill in your invoice details\n"
    "MONTH for this month so far, or MONTH LAST for last month\n"
    "RECEIPT with a photo of a receipt, to keep it for your tax records (Pro Plus)\n"
    "EXPENSE Screwfix 42.50 materials, to keep one with no photo\n"
    "TAX for this tax quarter's money in and out (TAX LAST for the one before)\n"
    "ACCOUNTANT for a private link to send your accountant, with your money in, money out and receipts (ACCOUNTANT LAST for last quarter, ACCOUNTANT YEAR for the tax year)\n"
    "YEARLY J4 gas, YEARLY J4 boiler or YEARLY J4 eicr, for a job that comes round every year. Add OK if the customer's happy to get a reminder text (Pro Plus)\n"
    "DUE for yearly checks coming up, to text customers a reminder\n"
    "Or just say hi for the menu."
)


def command_for_title(text):
    """Return the command for a menu button's title, like "New quote" or "Jobs", or None."""
    for title, command, _ in MENU_CHOICES:
        if text.strip().upper() == title.upper():
            return command
    for group, (title, _) in MENU_GROUPS.items():
        if text.strip().upper() == title.upper():
            return f"MENU {group}"
    return None
