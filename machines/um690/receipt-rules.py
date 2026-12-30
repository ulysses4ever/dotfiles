"""Read a plain receipt without Claude: text recognition, then rules.

The local reader that receipt-reader.py starts beside Claude; the design is
~/Dev/accounting/receipt-prefill-design.md, "Fast path". It takes the same JSON
request on stdin and prints {"answer": {the seven fields}, "missing": []}, or
{"answer": null, "missing": [the fields it could not settle]}.

A complete answer goes to the form without Claude's, so every rule gives up
rather than guess. On a failure this exits 1 with one line on stderr, which
like the rest of the journal never holds a value from the receipt.

RECEIPT_OCR is the text recognition command (tesseract).
"""

import base64
import itertools
import json
import os
import re
import subprocess
import sys
from datetime import date, timedelta

CAN_BE_MISSING = ["payee", "category", "amount", "date", "currency"]

NOT_A_TOTAL = {"sub", "subtotal", "tax", "saving", "savings", "discount", "items", "item", "points", "before"}
CARDS_PAID = ["visa", "mastercard", "master card", "amex", "american express", "discover", "debit", "credit"]
PAID = [*CARDS_PAID, "cash", "tendered", "tender", "tend"]
# What was paid may not be the printed total, or nothing was paid at all.
NOT_A_PURCHASE = ["tip", "tips", "gratuity", "refund", "refunded", "void", "voided", "returned",
                  "rounding", "rounded", "cash back", "cashback", "issued", "estimate", "quote",
                  "declined", "canceled", "cancelled"]
# A line of these alone, one of the first two among them, is a heading and not
# the small print about returns.
RETURN_HEADING = {"return", "exchange", "sales", "sale", "merchandise", "transaction", "receipt"}
PREAUTHORISED = ["preauth", "pre auth", "preauthorization", "pre authorization"]
BLANK = re.compile(r"[^\W_].*_{3}")  # "Tip: ____", to be filled in by hand
# Digits with exactly two decimals, and no percentage.
MONEY = re.compile(r"(?<![\w.,])([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)\.([0-9]{2})(?![0-9]|[.,][0-9]|\s*%)")
PERCENTAGE = re.compile(r"[0-9]\s*%")
MINUS = "-\u2212\u2013\u2014"

MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = (r"(?P<name>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
         r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?")
DATES = [re.compile(rf"(?<![\w/-]){form}(?![\w/-])", re.IGNORECASE) for form in (
    r"(?P<m>[0-9]{1,2})/(?P<d>[0-9]{1,2})/(?P<y>[0-9]{4}|[0-9]{2})",
    r"(?P<m>[0-9]{1,2})-(?P<d>[0-9]{1,2})-(?P<y>[0-9]{4})",
    r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})",
    MONTH + r"\s+(?P<d>[0-9]{1,2}),?\s+(?P<y>[0-9]{4})",
    r"(?P<d>[0-9]{1,2})\s+" + MONTH + r"\s+(?P<y>[0-9]{4})",
)]

NOT_THE_PURCHASE_DATE = {"exp", "expires", "expiry", "valid", "thru", "through", "until", "return", "returns", "by"}

FOREIGN = ["€", "£", "₽", "EUR", "GBP", "CAD", "RUB"]
FOREIGN_TAXES = {"hst", "gst", "pst", "qst", "vat", "iva", "tva", "mwst"}

CARDS = [re.compile(form + r"([0-9]{4})(?![0-9])", re.IGNORECASE) for form in (
    r"[*x#•](?:\s*[*x#•])+\s*",
    r"\b(?:ending in|acct|account|card)\b[^0-9]{0,12}",
)]


class Failed(Exception):
    """The program could not run; the message goes to the journal."""


def recognise(image):
    """The photo's text. The photo goes in on stdin, never through a file."""
    command = [os.environ.get("RECEIPT_OCR", "tesseract"), "stdin", "stdout", "--psm", "4", "-l", "eng"]
    done = subprocess.run(command, input=image, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if done.returncode != 0:
        raise Failed(f"the text recognition exited with {done.returncode}")
    return done.stdout.decode(errors="replace")


def normal(text):
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def has_words(text, words):
    """Whether `words` stand in `text` as whole words, both normalised."""
    return f" {words} " in f" {text} "


def has_any(text, names):
    return any(has_words(text, name) for name in names)


def find_payee(lines, payees):
    # The shop's name is above the items, whose lines can spell another shop's.
    top = [normal(line) for line in itertools.takewhile(lambda line: not MONEY.search(line), lines[:5])]
    names = [(normal(payee["name"]), payee) for payee in payees]
    found = [(name, payee) for name, payee in names
             if len(name.replace(" ", "")) >= 4 and any(has_words(line, name) for line in top)]
    if not found:
        return None
    longest, payee = max(found, key=lambda match: len(match[0]))
    spelt_alike = sum(name == longest for name, _ in found) > 1
    if spelt_alike or not all(has_words(longest, name) for name, _ in found):
        return None
    return payee


def settled_category(payee, categories):
    category = payee.get("category")
    uses, of = payee.get("category_uses"), payee.get("uses")
    if category not in categories or not isinstance(uses, int) or not isinstance(of, int):
        return None
    return category if 3 <= uses <= of and uses * 10 >= of * 9 else None


def money(line):
    """The line's money figures in cents, in order; None for one that is
    negative or may have lost its thousands ("1 234.56")."""
    figures = []
    for match in MONEY.finditer(line):
        before, after = line[:match.start()].rstrip(" $"), line[match.end():].lstrip(" ")
        negative = before.endswith((*MINUS, "(")) or after.startswith((*MINUS, ")"))
        negative = negative or re.match(r"cr\b", after, re.IGNORECASE)
        cut = len(match[1]) == 3 and re.search(r"(?<![0-9.,])[0-9]{1,3}[,.]?\s+$", line[:match.start()])
        figures.append(None if negative or cut else int(match[1].replace(",", "") + match[2]))
    return figures


def find_amount(lines):
    """The total, if the rest of the receipt bears it out."""
    totals, subtotals, taxes, cash, change = [], [], [], [], []
    paid = set()  # the figures on payment lines
    must_show = []  # the figures of each line that must have the total among them
    must_not_show = set()
    percentages = 0
    for line in lines:
        text, figures = normal(line), money(line)
        words = set(text.split())
        if has_any(text, NOT_A_PURCHASE) or BLANK.search(line):
            return None
        if words & {"return", "exchange"} and words <= RETURN_HEADING:
            return None
        # A table of suggested tips, on one line or on several.
        in_line = len(PERCENTAGE.findall(line))
        percentages += in_line if figures and "tax" not in words else 0
        if in_line > 1 or percentages > 1:
            return None
        last = figures[-1] if figures else None
        if has_any(text, ("total", "amount due", "balance due")) and not words & NOT_A_TOTAL:
            totals.append(last)
            continue
        if has_any(text, PAID):
            paid.update(figures)
        if figures and ("balance" in words or has_any(text, CARDS_PAID)):
            must_show.append(figures)
        if has_any(text, PREAUTHORISED):
            must_not_show.update(figures)
        if "cash" in words:
            cash += [figure for figure in figures if figure is not None]
        if last is None:
            continue
        if "change" in words:
            change.append(last)
        if "subtotal" in words or has_words(text, "sub total"):
            subtotals.append(last)
        elif "tax" in words:
            taxes.append(last)
    if len(set(totals)) != 1 or not totals[0]:
        return None
    total = totals[0]
    confirmed = (total in paid
                 or any(c - back == total for c in cash for back in change)
                 or any(s + t == total for s in subtotals for t in taxes))
    contradicted = (any(total not in figures for figures in must_show)
                    or total in must_not_show
                    or any(s > total for s in subtotals))
    if contradicted or not confirmed:
        return None
    return f"{total // 100}.{total % 100:02d}"


def find_date(lines, today):
    days = set()
    for line in lines:
        if NOT_THE_PURCHASE_DATE & set(normal(line).split()):
            continue
        for form in DATES:
            for match in form.finditer(line):
                part = match.groupdict()
                month = MONTHS.index(part["name"][:3].lower()) + 1 if "name" in part else int(part["m"])
                year = int(part["y"]) + (2000 if len(part["y"]) == 2 else 0)
                try:
                    day = date(year, month, int(part["d"]))
                except ValueError:
                    continue
                if today - timedelta(days=60) <= day <= today:
                    days.add(day)
    return days.pop().isoformat() if len(days) == 1 else None


def is_foreign(text, currencies):
    default, *others = currencies
    if FOREIGN_TAXES & set(normal(text).split()):
        return True
    for token in {*FOREIGN, *others} - {default, ""}:
        # A name must not be part of a longer word; a symbol counts anywhere.
        start = r"(?<![^\W\d_])" if token[0].isalpha() else ""
        end = r"(?![^\W\d_])" if token[-1].isalpha() else ""
        if re.search(start + re.escape(token) + end, text, re.IGNORECASE):
            return True
    return False


def find_account(lines, accounts):
    """The account of the one card on the receipt, or ""."""
    cards = {card for line in lines for form in CARDS for card in form.findall(line)}
    if len(cards) != 1:
        return ""
    card = cards.pop()
    names = [account["name"] for account in accounts if card in account["last4"].split()]
    return names[0] if len(names) == 1 else ""


def decide(text, request):
    """(the answer, []), or (None, the fields that are missing)."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 5:
        return None, list(CAN_BE_MISSING)
    payee = find_payee(lines, request["payees"])
    found = {
        "payee": payee and payee["name"],
        "category": payee and settled_category(payee, request["categories"]),
        "amount": find_amount(lines),
        "date": find_date(lines, date.fromisoformat(request["today"])),
        "currency": None if is_foreign(text, request["currencies"]) else "",
    }
    missing = [field for field in CAN_BE_MISSING if found[field] is None]
    if missing:
        return None, missing
    return {**found, "account": find_account(lines, request["accounts"]), "note": ""}, []


def main():
    try:
        try:
            request = json.load(sys.stdin.buffer)
            answer, missing = decide(recognise(base64.b64decode(request["image"], validate=True)), request)
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise Failed(f"a request that makes no sense ({type(e).__name__})")
        except OSError as e:
            raise Failed(f"the text recognition did not start ({type(e).__name__})")
    except Failed as e:
        print(f"receipt-rules: {e}", file=sys.stderr)
        return 1
    print(json.dumps({"answer": answer, "missing": missing}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
