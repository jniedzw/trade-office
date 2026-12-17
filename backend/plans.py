"""The three plans, cheapest first. Each includes everything in the ones before it.

Starter: missed-call text-back only.
Pro: Jack on WhatsApp, jobs, quotes, invoices, My page and forwarded enquiries.
Pro Plus: Pro, plus the texts Jack sends customers by himself: day-before reminders,
quote follow-ups and review requests. Those cost us per text, so they're the dearer plan.
It also keeps receipts and expenses for the tax return (RECEIPT, EXPENSE and TAX), and offers
customers a reminder when a yearly check, like a gas safety check, is due (YEARLY and DUE).
"""

# The value saved on each client, and the name people see. In order, cheapest first.
PLANS = {"starter": "Starter", "pro": "Pro", "plus": "Pro Plus"}


def plan_includes(plan, needed):
    """Return True if a client on plan gets what's in the needed plan, like plan_includes("plus", "pro")."""
    order = list(PLANS)
    return plan in PLANS and order.index(plan) >= order.index(needed)
