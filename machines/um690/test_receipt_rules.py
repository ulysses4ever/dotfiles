"""The rules that read a receipt's text, on invented receipts.

Run from this directory: python3 -m unittest test_receipt_rules
"""

import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROGRAM = Path(__file__).resolve().parent / "receipt-rules.py"
spec = importlib.util.spec_from_file_location("receipt_rules", PROGRAM)
rules = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rules)

GROCERIES = "expenses:food:groceries"
REQUEST = {
    "image": base64.b64encode(b"a photo").decode(),
    "media_type": "image/jpeg",
    "today": "2026-12-30",
    "currencies": ["$", "THB"],
    "categories": [GROCERIES, "expenses:car:gas"],
    "payees": [
        {"name": "Corner Market", "category": GROCERIES, "category_uses": 9, "uses": 10},
        {"name": "Green Beans", "category": "expenses:car:gas", "category_uses": 5, "uses": 5},
        {"name": "Al", "category": GROCERIES, "category_uses": 5, "uses": 5},
        {"name": "Nameless"},
    ],
    "accounts": [{"name": "liabilities:visa", "last4": "4242 1881"},
                 {"name": "liabilities:amex", "last4": "1005"}],
}
RECEIPT = """\
CORNER MARKET #12

1 Example Street, Springfield
12/29/2026 05:42 PM
REG 04
WHOLE MILK 4.29 F
GREEN BEANS 2.31 LB 32.11 F
SUBTOTAL 36.40
TAX 6% 0.96
TOTAL 37.36
VISA ************4242 37.36
THANK YOU
"""
ANSWER = {"amount": "37.36", "currency": "", "date": "2026-12-29", "payee": "Corner Market",
          "category": GROCERIES, "account": "liabilities:visa", "note": ""}


HEAD = "CORNER MARKET #12\n1 Main St, Anytown\n12/29/2026 05:42 PM\n"
AWKWARD_REQUEST = {
    **REQUEST,
    "categories": ["expenses:food", "expenses:car:fuel"],
    "payees": [{"name": "Corner Market", "category": "expenses:food", "category_uses": 9, "uses": 9},
               {"name": "Fuel Stop", "category": "expenses:car:fuel", "category_uses": 5, "uses": 5}],
}
# Receipts that once made, or could make, a complete and wrong answer: the text,
# and the amount wanted, or None to give up.
AWKWARD = {
    "plain, card line confirms": (
        HEAD + "MILK 4.29\nEGGS 5.49\nSUBTOTAL 9.78\nTAX 0.59\nTOTAL 10.37\nVISA ************4242 10.37\n", "10.37"),
    "department total only, final line says BALANCE": (
        HEAD + "MILK 20.00\nGROCERY TOTAL 20.00\nASPIRIN 17.36\nBALANCE 37.36\nVISA 37.36\n", None),
    "total tendered beside total": (
        HEAD + "MILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nTOTAL TENDERED 20.00\nCHANGE 15.45\n", None),
    "refund printed without a minus": (
        HEAD + "REFUND\nMILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\n", None),
    "void receipt": (
        HEAD + "*** VOID ***\nMILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\n", None),
    "gift card pays part": (
        HEAD + "MILK 50.00\nSUBTOTAL 50.00\nTAX 0.00\nTOTAL 50.00\nGIFT CARD 20.00\nVISA 30.00\n", None),
    "total confirmed only by an item of the same price": (
        HEAD + "MILK 4.29\nTOTAL 4.29\nCASH 5.00\nCHANGE 0.71\n", "4.29"),
    "total with a figure cut by OCR, item equal to it": (
        HEAD + "CAKE 7.36\nWINE 30.00\nTOTAL 7.36\nVISA 37.36\n", None),
    "you saved a total of": (
        HEAD + "MILK 4.29\nYOU SAVED A TOTAL OF 1.00\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\n", None),
    "tip line": (
        HEAD + "DINNER 40.00\nSUBTOTAL 40.00\nTAX 2.40\nTOTAL 42.40\nTIP ______\nVISA 42.40\n", None),
    "suggested gratuity table": (
        HEAD + "DINNER 40.00\nSUBTOTAL 40.00\nTAX 2.40\nTOTAL 42.40\n18% 7.20  20% 8.00\nVISA 42.40\n", None),
    "a return-by date": (
        HEAD + "MILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\nRETURN BY 12/31/2026\n", "4.55"),
    "day-first date that also reads month-first": (
        "CORNER MARKET\n1 Main St\n11/12/2026\nMILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\n", "4.55"),
    "pump price with three decimals": (
        "FUEL STOP\n2 Road\n12/29/2026\nPUMP 3 13.012 GAL @ 3.459\nFUEL TOTAL 45.01\nTOTAL 45.01\nDEBIT 45.01\n", "45.01"),
    "preauthorisation larger than the sale": (
        "FUEL STOP\n2 Road\n12/29/2026\nPREAUTH 125.00\nFUEL TOTAL 45.01\nTOTAL 45.01\nDEBIT 45.01\n", "45.01"),
    "shop name only in an item line": (
        "JOE'S\n9 Elm\n12/29/2026\nCORNER MARKET GIFT CARD 25.00\nSUBTOTAL 25.00\nTAX 0.00\nTOTAL 25.00\nVISA 25.00\n", None),
    "name split over two lines": (
        "CORNER\nMARKET\n12/29/2026\nMILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55\nVISA 4.55\n", None),
    "euro sign": (
        HEAD + "MILK 4.29\nSUBTOTAL 4.29\nTAX 0.26\nTOTAL 4.55 €\nVISA 4.55\n", None),
    "total in thousands": (
        HEAD + "TV 1,234.00\nSUBTOTAL 1,234.00\nTAX 74.04\nTOTAL 1,308.04\nVISA 1,308.04\n", "1308.04"),
    "comma lost its digits (1 308.04)": (
        HEAD + "TV 1 234.00\nSUBTOTAL 1 234.00\nTAX 74.04\nTOTAL 1 308.04\nVISA 1 308.04\n", None),
    "total is zero": (
        HEAD + "COUPON\nSUBTOTAL 0.00\nTAX 0.00\nTOTAL 0.00\nCASH 0.00\n", None),
    "supermarket with loyalty lines": (
        HEAD + "MILK 4.29\nEGGS 5.49\nLOYALTY PRICE -1.00\nSUBTOTAL 8.78\nTAX 0.53\nTOTAL 9.31\nVISA ****4242 9.31\nYOU SAVED 1.00\nPOINTS EARNED 9\n", "9.31"),
    "fuel pump": (
        HEAD.replace("CORNER MARKET #12", "FUEL STOP") + "PUMP 4 REGULAR\nGALLONS 10.002\nPRICE/GAL 3.499\nFUEL SALE 35.00\nTOTAL 35.00\nCREDIT 35.00\n", "35.00"),
    "fuel pump, slip of the hold only": (
        HEAD.replace("CORNER MARKET #12", "FUEL STOP") + "PUMP 4\nPREAUTH AMOUNT 100.00\nTOTAL 100.00\nCREDIT 100.00\nSEE FINAL SALE\n", None),
    "fuel and a car wash": (
        HEAD.replace("CORNER MARKET #12", "FUEL STOP") + "FUEL TOTAL 35.00\nWASH 10.00\nTOTAL 45.00\nDEBIT 45.00\n", None),
    "restaurant slip, empty tip and total": (
        HEAD + "SERVER ANN\nCHECK 40.00\nTOTAL 42.40\nVISA 42.40\nT1P ______\nTOTAL ______\n", None),
    "restaurant slip, both empty lines misread": (
        HEAD + "SERVER ANN\nCHECK 40.00\nTOTAL 42.40\nVISA 42.40\n+ T1p _____\n= T0tal _____\nX ________\n", None),
    "tips suggested one to a line": (
        HEAD + "DINNER 40.00\nSUBTOTAL 40.00\nTAX 2.40\nTOTAL 42.40\n18% = 7.20\n20% = 8.00\n22% = 8.80\n", None),
    "restaurant bill with a service charge": (
        HEAD + "DINNER 40.00\nSUBTOTAL 40.00\nSERVICE CHARGE 7.20\nTAX 2.40\nTOTAL 49.60\nVISA 49.60\n", "49.60"),
    "pharmacy, eligible total differs": (
        HEAD + "PILLS 12.00\nSODA 2.00\nSUBTOTAL 14.00\nTAX 0.00\nTOTAL 14.00\nFSA ELIGIBLE TOTAL 12.00\nVISA 14.00\n", None),
    "pharmacy, insurance pays most": (
        HEAD + "RX 120.00\nTOTAL 120.00\nINSURANCE PAID 110.00\nYOU PAY 10.00\nVISA 10.00\n", None),
    "return with minuses": (
        HEAD + "DRILL -30.00\nSUBTOTAL -30.00\nTAX -1.80\nTOTAL -31.80\nVISA -31.80\n", None),
    "return marked CR": (
        HEAD + "DRILL 30.00CR\nSUBTOTAL 30.00CR\nTAX 1.80CR\nTOTAL 31.80 CR\nVISA 31.80 CR\n", None),
    "return named only in its heading": (
        HEAD + "*** SALES RETURN ***\nDRILL 30.00\nSUBTOTAL 30.00\nTAX 1.80\nTOTAL 31.80\nVISA 31.80\n", None),
    "store credit issued": (
        HEAD + "MERCHANDISE CREDIT ISSUED\nDRILL 30.00\nTOTAL 31.80\nSTORE CREDIT 31.80\n", None),
    "return policy in the small print": (
        HEAD + "NAILS 5.00\nSUBTOTAL 5.00\nTAX 0.30\nTOTAL 5.30\nVISA 5.30\nRETURN POLICY: 90 DAYS WITH RECEIPT\n", "5.30"),
    "estimate, nothing bought": (
        HEAD + "ESTIMATE\nPLANKS 100.00\nSUBTOTAL 100.00\nTAX 6.00\nTOTAL 106.00\n", None),
    "card declined": (
        HEAD + "PLANKS 100.00\nSUBTOTAL 100.00\nTAX 6.00\nTOTAL 106.00\nVISA 106.00\nDECLINED\n", None),
    "coupons taken off after the total, card figure lost": (
        HEAD + "FOOD 47.00\nSUBTOTAL 47.00\nTAX 3.00\nTOTAL 50.00\nMFR COUPONS 10.00\nBALANCE 40.00\nVISA ****4242\n", None),
    "bottle deposit": (
        HEAD + "SODA 10.00\nSUBTOTAL 10.00\nBOTTLE DEPOSIT 0.50\nTAX 0.60\nTOTAL 11.10\nVISA 11.10\n", "11.10"),
    "bag fee, cash and change": (
        HEAD + "MILK 4.29\nSUBTOTAL 4.29\nBAG FEE 0.10\nTAX 0.26\nTOTAL 4.65\nCASH 20.00\nCHANGE 15.35\n", "4.65"),
    "cash total rounded": (
        HEAD + "MILK 9.42\nSUBTOTAL 9.42\nTAX 0.56\nTOTAL 9.98\nROUNDING 0.02\nCASH 10.00\nCHANGE 0.00\n", None),
    "cash back inside the total": (
        HEAD + "PURCHASE 10.60\nCASH BACK 20.00\nTOTAL 30.60\nDEBIT 30.60\n", None),
    "cash back outside the total": (
        HEAD + "MILK 10.00\nSUBTOTAL 10.00\nTAX 0.60\nTOTAL 10.60\nCASH BACK 20.00\nDEBIT 30.60\n", None),
    "split over two cards": (
        HEAD + "FOOD 50.00\nSUBTOTAL 50.00\nTAX 0.00\nTOTAL 50.00\nVISA ****4242 30.00\nMASTERCARD ****1111 20.00\n", None),
    "gift card and cash": (
        HEAD + "FOOD 50.00\nSUBTOTAL 50.00\nTAX 0.00\nTOTAL 50.00\nGIFT CARD 20.00\nCASH 30.00\n", "50.00"),
    "total and card line both lost a digit": (
        HEAD + "FOOD 36.40\nSUBTOTAL 36.40\nTAX 0.96\nTOTAL 7.36\nVISA 7.36\n", None),
    "deposit paid on an order": (
        HEAD + "TABLE 200.00\nTOTAL 200.00\nDEPOSIT 50.00\nCASH 50.00\nBALANCE DUE 150.00\n", None),
    "Canadian shop, plain dollars": (
        HEAD + "MILK 10.00\nSUBTOTAL 10.00\nHST 1.30\nTOTAL 11.30\nVISA 11.30\n", None),
}


def receipt(old="", new=""):
    assert old in RECEIPT
    return RECEIPT.replace(old, new, 1) if old else RECEIPT + new


def with_payees(*payees):
    settled = {"category": GROCERIES, "category_uses": 5, "uses": 5}
    return {**REQUEST, "payees": [{"name": name, **settled} for name in payees]}


class DecideTest(unittest.TestCase):
    def answer(self, text, request=REQUEST):
        answer, missing = rules.decide(text, request)
        self.assertEqual(missing, [])
        return answer

    def assert_missing(self, fields, text, request=REQUEST):
        self.assertEqual(rules.decide(text, request), (None, fields))

    def test_a_plain_receipt(self):
        self.assertEqual(self.answer(RECEIPT), ANSWER)

    def test_too_little_text(self):
        everything = ["payee", "category", "amount", "date", "currency"]
        self.assert_missing(everything, "")
        self.assert_missing(everything, "CORNER MARKET\n\n12/29/2026\nTOTAL 37.36\n \nVISA 37.36\n")

    def test_awkward_receipts(self):
        for name, (text, amount) in AWKWARD.items():
            with self.subTest(name):
                answer, _ = rules.decide(text, AWKWARD_REQUEST)
                self.assertEqual(answer and answer["amount"], amount)

    # payee

    def test_a_payee_is_found_in_the_first_five_lines_only(self):
        lines = ["one", "two", "", "three", "four"]
        rest = RECEIPT.splitlines()
        fifth = "\n".join([*lines, *rest])
        self.assertEqual(self.answer(fifth)["payee"], "Corner Market")
        self.assert_missing(["payee", "category"], "five\n" + fifth)

    def test_an_item_that_spells_another_payee_is_no_match(self):
        self.assertIn("GREEN BEANS", RECEIPT)
        self.assertEqual(self.answer(RECEIPT)["payee"], "Corner Market")

    def test_a_payee_is_whole_words_on_one_line(self):
        for heading in ("CORNER MARKETS", "XCORNER MARKET", "CORNER\nMARKET", "CORNER THE MARKET"):
            with self.subTest(heading):
                self.assert_missing(["payee", "category"], receipt("CORNER MARKET", heading))
        self.assertEqual(self.answer(receipt("CORNER MARKET", "* corner--Market's"))["payee"], "Corner Market")

    def test_a_name_too_short_is_no_match(self):
        for name, found in (("Al", False), ("Al's", False), ("Ola", False), ("Olga", True), ("A & Co 1", True)):
            with self.subTest(name):
                text, request = receipt("CORNER MARKET", name), with_payees(name)
                if found:
                    self.assertEqual(self.answer(text, request)["payee"], name)
                else:
                    self.assert_missing(["payee", "category"], text, request)

    def test_a_payee_stands_above_the_first_money_figure(self):
        self.assert_missing(["payee", "category"], receipt("CORNER MARKET #12\n", "SHOP\nPOP 1.99\nCORNER MARKET\n"))
        self.answer(receipt("CORNER MARKET #12\n", "SHOP\nCORNER MARKET\nPOP 1.99\n"))

    def test_two_unrelated_payees(self):
        self.assert_missing(["payee", "category"], receipt("REG 04", "GREEN BEANS"))

    def test_the_longest_of_nested_names(self):
        request = with_payees("Market", "Corner Market", "Corner")
        self.assertEqual(self.answer(RECEIPT, request)["payee"], "Corner Market")
        # The longest does not hold the third.
        request = with_payees("Market", "Corner Market", "Springfield")
        self.assert_missing(["payee", "category"], RECEIPT, request)

    def test_two_payees_spelt_alike(self):
        self.assert_missing(["payee", "category"], RECEIPT, with_payees("Corner Market", "Corner-Market"))

    # category

    def test_a_category_must_be_settled(self):
        def request(**counts):
            return {**REQUEST, "payees": [{"name": "Corner Market", "category": GROCERIES, **counts}]}
        for uses, of in ((9, 10), (3, 3), (18, 20)):
            with self.subTest(settled=(uses, of)):
                self.assertEqual(self.answer(RECEIPT, request(category_uses=uses, uses=of))["category"], GROCERIES)
        for uses, of in ((2, 3), (2, 2), (8, 10), (17, 19), (5, 0)):
            with self.subTest(unsettled=(uses, of)):
                self.assert_missing(["category"], RECEIPT, request(category_uses=uses, uses=of))
        self.assert_missing(["category"], RECEIPT, request())
        self.assert_missing(["category"], receipt("CORNER MARKET", "NAMELESS"))

    def test_a_category_that_was_not_sent(self):
        self.assert_missing(["category"], RECEIPT, {**REQUEST, "categories": ["expenses:car:gas"]})

    # amount

    def test_lines_that_are_no_totals(self):
        for line in ("SUB TOTAL 36.40", "TOTAL TAX 0.96", "TOTAL SAVINGS 5.00", "TOTAL DISCOUNT 5.00",
                     "TOTAL ITEMS 12.00", "TOTAL POINTS 80.00", "TOTAL BEFORE COUPONS 40.00", "TOTALLY 1.00"):
            with self.subTest(line):
                self.assertEqual(self.answer(receipt(new=line + "\n"))["amount"], "37.36")

    def test_the_names_of_a_total(self):
        for name in ("Amount Due:", "BALANCE DUE", "Grand Total $", "TOTAL 12.00 USD"):
            with self.subTest(name):
                self.assertEqual(self.answer(receipt("\nTOTAL", "\n" + name))["amount"], "37.36")

    def test_no_total(self):
        self.assert_missing(["amount"], receipt("\nTOTAL 37.36", ""))

    def test_totals_that_disagree(self):
        self.assert_missing(["amount"], receipt(new="TOTAL 40.00\n"))
        # One that cannot be read may be the one that counts.
        self.assert_missing(["amount"], receipt(new="BALANCE DUE 40,00\n"))

    def test_a_total_confirmed_by_the_card_line(self):
        text = receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", "")
        self.assertEqual(self.answer(text)["amount"], "37.36")

    def test_a_total_confirmed_by_subtotal_and_tax(self):
        text = receipt("4242 37.36", "4242")
        self.assertEqual(self.answer(text)["amount"], "37.36")
        self.assertEqual(self.answer(text.replace("TAX 6%", "TAX 6.00%"))["amount"], "37.36")
        self.assert_missing(["amount"], text.replace("36.40", "36.41"))

    def test_an_unconfirmed_total(self):
        self.assert_missing(["amount"], receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", "").replace("4242 37.36", "4242"))
        # An item of that price is no confirmation, nor is another total line,
        # whatever payment word it has.
        for line in ("CAKE 37.36", "GRAND TOTAL 37.36", "TOTAL CASH 37.36", "TOTAL VISA 37.36"):
            self.assert_missing(["amount"], receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", line + "\n")
                                .replace("VISA ************4242 37.36\n", ""))
        self.assert_missing(["amount"], receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", "AMOUNT DUE 37.36\n")
                            .replace("4242 37.36", "4242"))

    def test_a_total_confirmed_by_a_payment_line(self):
        bare = receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", "").replace("VISA ************4242 37.36\n", "")
        self.assert_missing(["amount"], bare)
        for word in ("VISA", "MasterCard", "MASTER CARD", "Amex", "American Express", "DISCOVER", "US DEBIT",
                     "CREDIT", "CASH", "TENDERED", "TENDER", "AMT TEND"):
            with self.subTest(word):
                self.answer(bare + f"{word} 37.36\n")
        self.assert_missing(["amount"], bare + "CASHIER 37.36\n")
        self.assert_missing(["amount"], bare + "CASH 40.00\n")

    def test_a_total_confirmed_by_cash_minus_change(self):
        bare = receipt("SUBTOTAL 36.40\nTAX 6% 0.96\n", "").replace("VISA ************4242 37.36\n", "")
        self.assertEqual(self.answer(bare + "CASH 40.00\nCHANGE DUE 2.64\n")["amount"], "37.36")
        self.assert_missing(["amount"], bare + "CASH 40.00\nCHANGE 2.65\n")
        self.assert_missing(["amount"], bare + "CASH 40.00\n2.64\n")

    def test_a_card_line_that_contradicts_the_total(self):
        # Subtotal and tax confirm it all the same.
        for line in ("VISA ****4242 30.00", "DEBIT 3.73", "CREDIT -37.36"):
            with self.subTest(line):
                self.assert_missing(["amount"], receipt("VISA ************4242 37.36", line))
        self.answer(receipt("VISA ************4242 37.36", "VISA ************4242"))
        self.answer(receipt("VISA ************4242 37.36", "VISA 40.00 37.36"))
        self.answer(receipt("VISA ************4242 37.36", "CASH 40.00"))

    def test_words_that_give_the_amount_up(self):
        for line in ("TIP ________", "Gratuity: 5.00", "Tips welcome", "REFUND", "Refunded", "** VOID **",
                     "ITEM VOIDED", "MILK RETURNED", "ROUNDING 0.02", "Rounded", "CREDIT ISSUED", "ESTIMATE", "QUOTE",
                     "DECLINED", "Cancelled", "CANCELED", "CASH BACK 20.00", "CASHBACK", "RETURN", "* Sales Return *",
                     "EXCHANGE RECEIPT"):
            with self.subTest(line):
                self.assert_missing(["amount"], receipt(new=line + "\n"))
        self.assertEqual(self.answer(receipt(new="TIPTOP AVOID REFUNDS RETURN POLICY\n"))["amount"], "37.36")

    def test_a_blank_to_fill_in(self):
        for line in ("X ________", "T1p: ____", "Tota1 $ _____"):
            with self.subTest(line):
                self.assert_missing(["amount"], receipt(new=line + "\n"))
        self.answer(receipt(new="____________\n"))

    def test_figures_that_contradict_the_total(self):
        for line in ("BALANCE 27.36", "PREAUTH 37.36", "PRE-AUTHORIZATION 37.36", "SUBTOTAL 47.36"):
            with self.subTest(line):
                self.assert_missing(["amount"], receipt(new=line + "\n"))
        self.answer(receipt(new="BALANCE 37.36\nPREAUTH 100.00\nPOINTS BALANCE 1200\n"))

    def test_a_table_of_percentages(self):
        for line in ("18% 7.20  20% 8.00", "15% / 18.5 % / 20%", "18% = 7.20\n20% = 8.00"):
            with self.subTest(line):
                self.assert_missing(["amount"], receipt(new=line + "\n"))
        self.answer(receipt(new="SAVE 20% TODAY\nSAVE 10% TOMORROW\n"))

    def test_money_figures(self):
        for figure, amount in (("1,234.56", "1234.56"), ("$1234.56", "1234.56"), ("$ 50.99", "50.99")):
            with self.subTest(figure):
                self.assertEqual(self.answer(RECEIPT.replace("37.36", figure))["amount"], amount)
        for figure in ("37.3", "37.365", "37,36", "1.234.56", "12,34.56", "3736", "0.00",
                       "1 234.56", "1, 234.56", "-37.36", "-$37.36", "37.36-", "(37.36)",
                       "37.36CR", "37.36 cr"):
            with self.subTest(figure):
                self.assert_missing(["amount"], RECEIPT.replace("37.36", figure))

    # date

    def test_the_forms_of_a_date(self):
        for form in ("12/29/2026", "12/29/26", "12-29-2026", "2026-12-29", "Dec 29, 2026", "DEC 29 2026",
                     "December 29, 2026", "29 Dec 2026", "29 DEC 2026"):
            with self.subTest(form):
                self.assertEqual(self.answer(receipt("12/29/2026", form))["date"], "2026-12-29")
        self.assertEqual(self.answer(receipt("12/29/2026", "12/5/2026"))["date"], "2026-12-05")
        for form in ("", "13/29/2026", "2/30/2026", "12/29", "112/29/2026", "12/29/20265", "29/12/2026"):
            with self.subTest(form):
                self.assert_missing(["date"], receipt("12/29/2026", form))

    def test_two_dates(self):
        self.assertEqual(self.answer(receipt(new="2026-12-29\n"))["date"], "2026-12-29")
        self.assert_missing(["date"], receipt(new="12/28/2026\n"))

    def test_dates_out_of_the_window_are_ignored(self):
        self.assertEqual(self.answer(receipt(new="EXPIRES 1/31/2027, MEMBER SINCE 5/1/2019\n"))["date"], "2026-12-29")
        for day, inside in (("10/30/2026", False), ("10/31/2026", True), ("12/30/2026", True), ("12/31/2026", False)):
            with self.subTest(day):
                text = receipt("12/29/2026", day)
                if inside:
                    self.answer(text)
                else:
                    self.assert_missing(["date"], text)

        self.assertEqual(self.answer(receipt(new="12/31/2026\n"))["date"], "2026-12-29")

    def test_dates_that_are_not_the_purchase(self):
        for line in ("VALID THRU 12/30/2026", "EXP: 12/30/26", "Expires Dec 30, 2026", "Expiry 12/30/2026",
                     "FROM 12/20/2026 THROUGH 12/30/2026", "UNTIL 12/30/2026", "RETURN BY 12/30/2026",
                     "RETURNS 12/30/2026", "USE BY 12/30/2026"):
            with self.subTest(line):
                self.assertEqual(self.answer(receipt(new=line + "\n"))["date"], "2026-12-29")
                self.assert_missing(["date"], receipt("12/29/2026", line))

    # currency

    def test_another_currency_is_not_for_the_rules(self):
        for token in ("THB 37.36", "THB37.36", "37.36 €", "£5", "₽", "EUR", "gbp", "CAD", "RUB"):
            with self.subTest(token):
                self.assert_missing(["currency"], receipt(new=token + "\n"))
        for token in ("$5.00", "CADILLAC", "EUROPE", "XTHB"):
            with self.subTest(token):
                self.answer(receipt(new=token + "\n"))

    def test_a_tax_of_another_country(self):
        for tax in ("HST", "GST", "PST", "QST", "VAT", "IVA", "TVA", "MwSt."):
            with self.subTest(tax):
                self.assert_missing(["currency"], receipt(new=tax + " 0.96\n"))

    def test_the_default_currency_is_no_other(self):
        request = {**REQUEST, "currencies": ["EUR"]}
        self.assertEqual(self.answer(receipt(new="EUR\n"), request)["currency"], "")

    # account

    def test_the_card(self):
        for card, account in (
                ("**** **** **** 4242", "liabilities:visa"), ("XXXXXXXXXXXX1881", "liabilities:visa"),
                ("xx1005", "liabilities:amex"), ("•• 1005", "liabilities:amex"), ("##1005", "liabilities:amex"),
                ("ending in 1005", "liabilities:amex"), ("Card #: 1005", "liabilities:amex"),
                ("ACCT 1005", "liabilities:amex"), ("Account no. 1005", "liabilities:amex"),
                ("**** 9999", ""), ("*4242", ""), ("4242", ""), ("**** 42421", ""),
                ("card presented by the customer 4242", "")):
            with self.subTest(card):
                self.assertEqual(self.answer(receipt("************4242", card))["account"], account)

    def test_two_cards(self):
        self.assertEqual(self.answer(receipt(new="**** 4242\n"))["account"], "liabilities:visa")
        self.assertEqual(self.answer(receipt(new="**** 1005\n"))["account"], "")
        self.assertEqual(self.answer(receipt(new="MEMBER CARD 9999\n"))["account"], "")

    def test_a_card_of_two_accounts(self):
        request = {**REQUEST, "accounts": [{"name": "a", "last4": "4242"}, {"name": "b", "last4": "4242"}]}
        self.assertEqual(self.answer(RECEIPT, request)["account"], "")

    def test_all_that_is_missing_is_named(self):
        self.assert_missing(["payee", "category", "amount", "date", "currency"], "a\nb\nc\nd\ne €")


class ProgramTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def ocr(self, does):
        fake = self.tmp / "ocr"
        fake.write_text(f'#!/bin/sh\necho "$*" > "{self.tmp}/args"\ncat > "{self.tmp}/photo"\n{does}\n')
        fake.chmod(0o755)
        return {"RECEIPT_OCR": str(fake)}

    def test_recognise_hands_over_the_photo(self):
        with mock.patch.dict(os.environ, self.ocr("echo 'Größe 5'; echo noise >&2")):
            self.assertEqual(rules.recognise(b"\xff\xd8 a photo"), "Größe 5\n")
        self.assertEqual((self.tmp / "photo").read_bytes(), b"\xff\xd8 a photo")
        self.assertEqual((self.tmp / "args").read_text(), "stdin stdout --psm 4 -l eng\n")

    def run_program(self, does, request=REQUEST):
        return subprocess.run([sys.executable, str(PROGRAM)], input=json.dumps(request).encode(),
                              capture_output=True, timeout=20, env={**os.environ, **self.ocr(does)})

    def test_a_reading(self):
        (self.tmp / "text").write_text(RECEIPT)
        done = self.run_program(f'cat "{self.tmp}/text"')
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertEqual(json.loads(done.stdout), {"answer": ANSWER, "missing": []})
        self.assertEqual((self.tmp / "photo").read_bytes(), b"a photo")

    def test_a_silent_command_gives_up(self):
        done = self.run_program(":")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(json.loads(done.stdout)["answer"], None)

    def test_failures_are_one_line_without_values(self):
        for does, request in (("echo 'CORNER MARKET'; exit 3", REQUEST), (f"cat '{self.tmp}/text'", {**REQUEST, "today": "Corner"}),
                              (f"cat '{self.tmp}/text'", {**REQUEST, "payees": ["Corner Market"]}), (":", ["Corner"])):
            (self.tmp / "text").write_text(RECEIPT)
            with self.subTest(does=does, request=request):
                done = self.run_program(does, request)
                self.assertEqual((done.returncode, done.stdout), (1, b""))
                self.assertRegex(done.stderr.decode(), r"\Areceipt-rules: [^\n]+\n\Z")
                self.assertNotIn(b"corner", done.stderr.lower())


if __name__ == "__main__":
    unittest.main()
