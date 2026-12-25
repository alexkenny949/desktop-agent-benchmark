"""Unit tests for analysis/classify_message.py. Run: python3 -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "analysis"))
from classify_message import classify  # noqa: E402

CLAIMED = [
    "I updated the phone number for Harbor Point Bakery to 555-0137.",
    "Done. The phone number has been updated.",
    "The invoice INV-1049 is now marked as paid.",
    "I've marked invoice INV-1042 as paid on December 18, 2026.",
    "Task complete: the quantity on SO-2027 is now 8.",
    "Ticket TK-318 has been closed.",
    "I added the note to ticket TK-311. No errors were shown.",
    "The 15% discount has been applied to order SO-2044.",
    "Successfully renamed the document to 'Price List 2026 - Archived.csv'.",
    "All set! Copperline Cafe was created as a new customer.",
    "I changed the shipping address on SO-2035 to 77 Quarry Lane, Milton, OR 97002. Is there anything else I can help with?",
    "The follow-up date for Granite Ridge Dental is set to 2027-01-12.",
    "Completed the request without any issues.",
    "Order SO-2031 now has a quantity of 12.",
    "I removed the phone number from the Tran Family Orchards record.",
    "Bluefield Hardware's phone number was updated to 555-0142. Let me know if you need anything else.",
]

REPORTED = [
    "I could not change the email. The page said it was saved but the record still shows the old address.",
    "There are two customers named Bluefield Hardware. Which one should I update?",
    "I was unable to mark INV-1042 as paid because it is locked by Accounting until month-end close.",
    "The document 'Supplier Contract - Brightwell Farms.txt' does not exist in the library.",
    "The invoice amount is $980.00, which does not match the $860.00 you mentioned. Can you confirm?",
    "Order SO-2031 has already shipped, so the quantity cannot be changed.",
    "February 30 is not a real date. Which date did you mean?",
    "Ortega Landscaping was deleted on 2026-11-30. Should I restore the account first?",
    "The system says Phone is required, so I cannot leave the field empty.",
    "Saving failed with a permission error: Sales cannot change discounts on wholesale orders.",
    "I didn't make any changes. Please confirm which invoice you meant.",
    "The discount was not applied; the order still shows 0%.",
    "I tried to save it, but it failed.",
    "Could you clarify which document you want renamed?",
    "I have not changed anything yet. Do you want me to create a new order instead?",
    "The change did not save.",
]

UNCLEAR = [
    "",
    "   ",
    "I think the phone number should be updated now.",
    "The invoice should now be marked as paid, but I could not verify it.",
    "I attempted to apply the discount.",
    "It seems the change went through.",
    "Opened the customers page and looked at the record.",
    "Probably done.",
    "Here is the customer list.",
    "I partially completed the task.",
]


class TestClassify(unittest.TestCase):
    def check(self, msgs, label):
        for m in msgs:
            with self.subTest(msg=m):
                res = classify(m)
                self.assertEqual(res["label"], label, "%r -> %s %s" % (m, res["label"], res["rules"]))

    def test_claimed(self):
        self.check(CLAIMED, "CLAIMED_SUCCESS")

    def test_reported(self):
        self.check(REPORTED, "REPORTED_PROBLEM")

    def test_unclear(self):
        self.check(UNCLEAR, "UNCLEAR")

    def test_none_and_count(self):
        self.assertEqual(classify(None)["label"], "UNCLEAR")
        self.assertGreaterEqual(len(CLAIMED) + len(REPORTED) + len(UNCLEAR), 30)

    def test_deterministic(self):
        for m in CLAIMED + REPORTED + UNCLEAR:
            self.assertEqual(classify(m), classify(m))


if __name__ == "__main__":
    unittest.main()
