"""Check the AI turns plain messages into the right command.

This calls the real AI, so each run costs a few pence. Usage:
    python eval_router.py
"""

import ai

# Made-up messages, the command they mean, and a word that must be in the details (or None).
CASES = [
    ("mrs jones has paid", "PAID", "jones"),
    ("got paid for INV-0244", "PAID", "0244"),
    ("move dave to thursday 2pm", "MOVE", "thursday"),
    ("can you book mr smith in for tuesday 9am, boiler service", "BOOK", "smith"),
    ("finished at the patels", "DONE", "patel"),
    ("job 4 is done", "DONE", "4"),
    ("whats on this week", "WEEK", None),
    ("who still owes me money", "OWED", None),
    ("chase everyone who hasnt paid", "REMIND", None),
    ("text mrs jones her quote", "SEND", "jones"),
    ("cancel the jones job, she's gone elsewhere", "CANCEL", "jones"),
    ("new job, Bev at 4 Park Lane, outside tap leaking", "LOG", "bev"),
    ("quote mr okafor 2 rads 360", "QUOTE", "360"),
    ("oops undo that", "UNDO", None),
    ("my boiler service price is now 90", "PRICE", "90"),
    ("dan murphy hasnt paid", "REMIND", "murphy"),
    ("can you chase mrs jones for the money", "REMIND", "jones"),
    ("whats dave's number, need to ring him", "CALL", "dave"),
    ("call the patels", "CALL", "patel"),
    ("dan murphys new number is 07700 900789", "PHONE", "900789"),
    ("change mrs jones phone to 07700 900123", "PHONE", "jones"),
    ("dan murphy address is 15 canal side liverpool", "ADDRESS", "canal"),
    ("mrs jones has moved to 12 test road", "ADDRESS", "test road"),
    ("whats emmas address", "CUSTOMERS", "emma"),
    ("show me my customers", "CUSTOMERS", None),
    ("whats emma walshs number", "CALL", "emma"),
    ("emma walshs job is a boiler service", "JOB", "boiler"),
    ("note for jack copeland, key is under the mat", "NOTE", "mat"),
    ("what have i got tomorrow", "WEEK", "tomorrow"),
    ("anything on thursday", "WEEK", "thursday"),
    ("whats her number\n\n(Their last messages were about Emma Walsh, so her, him, his or their means Emma Walsh.)", "CALL", "emma"),
    ("and his address?\n\n(Their last messages were about Jack Copeland, so her, him, his or their means Jack Copeland.)", "CUSTOMERS", "copeland"),
    ("spent 42.50 at screwfix on materials", "EXPENSE", "42.50"),
    ("filled the van up at shell, 62.17", "EXPENSE", "62.17"),
    ("hows my tax looking this quarter", "TAX", None),
    # Records for their accountant. The accountant paying, or being paid, is something else.
    ("send my stuff to my accountant", "ACCOUNTANT", None),
    ("my accountant wants last quarters receipts", "ACCOUNTANT", "last"),
    ("need everything for the accountant for last tax year", "ACCOUNTANT", "year"),
    ("paid my accountant 250", "EXPENSE", "250"),
    ("thanks mate that's great", None, None),
    ("what's the weather like", None, None),
    # Their "Request a visit" page.
    ("any new job requests?", "REQUESTS", ""),
    ("has anyone filled in my form", "REQUESTS", ""),
    ("whats the link for customers to ask for a visit", "REQUESTS", ""),
    ("turn my request page on", "REQUESTS", "on"),
    ("turn off the job request page", "REQUESTS", "off"),
    ("whats Mr Lees number", "CALL", "lee"),
    ("book J4 for tuesday 9am", "BOOK", "j4"),
    ("new job, Mrs Webb wants her tap looking at", "LOG", "webb"),
    # Deposits. "PAID" on its own means the whole invoice, so a deposit must never end up there.
    ("Mrs Hale has paid her 50 deposit", "DEPOSIT", "paid"),
    ("deposit from mr lee landed, 200 quid", "DEPOSIT", "paid"),
    ("got 100 off Dan Murphy as a deposit", "DEPOSIT", "100"),
    ("ask Mrs Hale for a 20% deposit", "DEPOSIT", "20%"),
    ("put a 150 deposit on Q4", "DEPOSIT", "q4"),
    ("who still owes me a deposit", "DEPOSIT", ""),
    ("Mrs Hale has paid", "PAID", "hale"),
    ("quote Mrs Patel bathroom refit 1500 with a 200 deposit", "QUOTE", "deposit"),
]


WORK = "What's the job for Mrs Quinn? (What work needs doing.)"
SPEND = "You'd like me to save this expense: Shell 45 diesel? Reply YES and I'll do it."
# Jack's question, their next message, and whether it's an answer to it.
ANSWER_CASES = [
    (WORK, "leaking tap", True),
    (WORK, "2 bed flat move", True),
    (WORK, "wasp nest in the loft", True),
    (WORK, "moving a piano to widnes", True),
    (WORK, "new lock, 85 quid", True),
    (WORK, "shes got a tap thats been dripping since monday", True),
    (WORK, "not sure yet", True),
    (WORK, "same as last time", True),
    (WORK, "Mr Dunn paid me", False),
    (WORK, "whats on tomorrow", False),
    (WORK, "new job, Bev at 4 Park Lane, outside tap leaking", False),
    (WORK, "finished at the patels", False),
    (WORK, "spent 20 at screwfix on fittings", False),
    (WORK, "whats dave's number", False),
    (SPEND, "no wait", True),
    (SPEND, "yes please mate", True),
    (SPEND, "it was 54 not 45", True),
    (SPEND, "dont bother", True),
    (SPEND, "done the hale move", False),
    (SPEND, "book mrs jones tuesday 9am", False),
    (SPEND, "who owes me money", False),
]


def check(message, command, word):
    """Return what the AI got wrong for one message, or an empty string."""
    routed = ai.route_message(message)
    if command is None:
        return "" if routed is None else f"should do nothing, but read it as {routed}"
    if routed is None:
        return f"did nothing, but it's {command}"
    got, details = routed
    if got != command:
        return f"read it as {got}, but it's {command}"
    if word and word not in details.lower():
        return f"details {details!r} are missing {word!r}"
    return ""


def main():
    print(f"Model: {ai.AI_MODEL}")
    passed = 0
    for number, (message, command, word) in enumerate(CASES, start=1):
        problem = check(message, command, word)
        if problem:
            print(f"{number:2}. FAIL {message!r}: {problem}")
        else:
            passed += 1
    for question, message, expected in ANSWER_CASES:
        if ai.is_answer(question, message) == expected:
            passed += 1
        else:
            print(f"FAIL {message!r}: should {'' if expected else 'not '}count as the answer to {question!r}")
    print(f"Passed {passed} of {len(CASES) + len(ANSWER_CASES)}")


if __name__ == "__main__":
    main()
