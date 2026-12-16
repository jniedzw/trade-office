"""Check the AI's reading of receipt photos against made-up receipts with known right answers.

Each receipt is drawn as a picture here, so no real receipt (or anyone's card details) is
ever used. This calls the real AI, so each run costs a few pence. Usage:
    python eval_receipts.py                     (the model in ai.py)
    python eval_receipts.py claude-haiku-5-5    (try another model)
"""

import sys
from datetime import date
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

import ai

TODAY = date(2026, 12, 16)

# The lines printed on each made-up receipt, then what Jack should read: the date, total and
# VAT in pence (0 if none is printed) and the category. A total of None means Jack must
# say he couldn't read it rather than guess.
CASES = [
    (["SCREWFIX", "Liverpool Speke", "14/12/2026 08:12", "15mm Copper Pipe 3m x2   21.98",
      "Compression Elbow 15mm x4  6.36", "PTFE Tape                  1.16", "TOTAL           £29.50",
      "VAT @20%         £4.92", "Card payment"], date(2026, 12, 14), 2950, 492, "materials"),
    (["SHELL", "Aintree Service Station", "Date: 02/12/26", "Pump 4 Diesel 41.20L", "TOTAL £62.17",
      "Incl. VAT £10.36"], date(2026, 12, 2), 6217, 1036, "van"),
    (["TOOLSTATION", "06-12-2026", "SDS Drill Bit Set   £19.99", "Total to pay  £19.99",
      "VAT included  £3.33"], date(2026, 12, 6), 1999, 333, "tools"),
    (["Arco Safety Ltd", "Invoice date 28 Nov 2026", "Safety Boots size 10  45.00",
      "Hi-vis vest x2       12.00", "Subtotal 57.00", "VAT 11.40", "Total 68.40"],
     date(2026, 11, 28), 6840, 1140, "clothing"),
    # A market stall with no VAT printed.
    (["Bootle Market - J's Tools", "10/12/2026", "Second hand pipe bender", "TOTAL 25.00", "Cash. Thanks!"],
     date(2026, 12, 10), 2500, 0, "tools"),
    (["NCP Car Parks", "Liverpool One", "11 Dec 2026", "Stay 3h 20m", "Amount paid £9.80", "VAT £1.63"],
     date(2026, 12, 11), 980, 163, "van"),
    (["CITY PLUMBING SUPPLIES", "15/11/2026", "Combi boiler 30kW   £845.00", "Flue kit            £64.99",
      "NET £758.32", "VAT £151.67", "TOTAL £909.99"], date(2026, 11, 15), 90999, 15167, "materials"),
    # No total printed anywhere: Jack must not add the lines up himself.
    (["WICKES", "13/12/2026", "Plasterboard x6  51.00", "Screws 1000      9.50"], date(2026, 12, 13), None, 0, "materials"),
]


def draw_receipt(lines):
    """Return a made-up receipt as a JPEG, black text on white like a till roll."""
    font = ImageFont.load_default(size=22)
    image = Image.new("RGB", (560, 60 + 34 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for number, line in enumerate(lines):
        draw.text((24, 30 + 34 * number), line, fill="black", font=font)
    out = BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def check(lines, spent_on, total_pence, vat_pence, category):
    """Return a list of what the AI got wrong for one receipt (empty if right)."""
    ai.current_photos.set((("image/jpeg", draw_receipt(lines)),))
    read = ai.read_receipt(TODAY)
    if total_pence is None:
        return [] if read is None else [f"should refuse, but read a total of {read['total_pence']}"]
    if read is None:
        return ["couldn't read it, but should have"]
    problems = []
    if read["spent_on"] != spent_on:
        problems.append(f"date {read['spent_on']}, wanted {spent_on}")
    if read["total_pence"] != total_pence:
        problems.append(f"total {read['total_pence']}, wanted {total_pence}")
    if read["vat_pence"] != vat_pence:
        problems.append(f"VAT {read['vat_pence']}, wanted {vat_pence}")
    # The category is only a suggestion the trade checks, but it should usually be right.
    if read["category"] != category:
        problems.append(f"category {read['category']}, wanted {category}")
    return problems


def main():
    if len(sys.argv) > 1:
        ai.AI_MODEL = sys.argv[1]
    print(f"Model: {ai.AI_MODEL}")
    passed = 0
    for number, (lines, *expected) in enumerate(CASES, start=1):
        problems = check(lines, *expected)
        if problems:
            print(f"{number:2}. FAIL {lines[0]!r}: {'; '.join(problems)}")
        else:
            passed += 1
    print(f"Passed {passed} of {len(CASES)}")


if __name__ == "__main__":
    main()
