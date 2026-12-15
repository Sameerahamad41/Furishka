"""Unit tests for CRM cleaning, standardization, deduplication, and quarantine."""
from __future__ import annotations

import unittest
from datetime import date

from src.clean import (
    clean_dataset,
    normalize_country,
    normalize_email,
    normalize_lead_status,
    normalize_phone,
    parse_amount,
    parse_date,
)
from src.extract import RawDataset


class TestFieldCleaning(unittest.TestCase):
    def test_parse_date_supported_formats(self) -> None:
        self.assertEqual(parse_date("2026-11-16"), date(2026, 11, 16))
        self.assertEqual(parse_date("21/12/2025"), date(2025, 12, 21))
        self.assertEqual(parse_date("30-Mar-2026"), date(2026, 3, 30))
        self.assertIsNone(parse_date("not-a-date"))
        self.assertIsNone(parse_date(""))

    def test_parse_amount(self) -> None:
        self.assertEqual(parse_amount('"$60,000"'.strip('"')), 60000.0)
        self.assertEqual(parse_amount("$120,000"), 120000.0)
        self.assertEqual(parse_amount("5000"), 5000.0)
        self.assertIsNone(parse_amount("-100"))
        self.assertIsNone(parse_amount("abc"))

    def test_email_validation(self) -> None:
        self.assertEqual(normalize_email("  USER@Example.Com "), ("user@example.com", None))
        self.assertEqual(normalize_email(""), (None, "missing_email"))
        self.assertEqual(normalize_email("john.doe@@mail.com"), (None, "invalid_email"))
        self.assertEqual(normalize_email("no-at-sign.com"), (None, "invalid_email"))
        self.assertEqual(normalize_email("a@b"), (None, "invalid_email"))
        self.assertEqual(normalize_email("x y@z.com"), (None, "invalid_email"))

    def test_phone_normalization(self) -> None:
        self.assertEqual(normalize_phone("12345"), (None, False))
        self.assertEqual(normalize_phone(""), (None, False))
        self.assertEqual(normalize_phone("(885) 555-6147"), ("8855556147", True))
        self.assertEqual(normalize_phone("+91 9877834855"), ("+919877834855", True))

    def test_country_and_status(self) -> None:
        self.assertEqual(normalize_country("USA"), "US")
        self.assertEqual(normalize_country("united states"), "US")
        self.assertEqual(normalize_country("india"), "IN")
        self.assertEqual(normalize_country("United Kingdom"), "UK")
        self.assertEqual(normalize_country(""), "Unknown")
        self.assertEqual(normalize_lead_status("QUALIFIED"), "Qualified")
        self.assertEqual(normalize_lead_status("working"), "Working")
        self.assertIsNone(normalize_lead_status("bogus"))


class TestDeduplicationAndQuarantine(unittest.TestCase):
    def test_dedup_remaps_children_and_quarantines_anomalies(self) -> None:
        raw = RawDataset(
            leads=[
                {
                    "lead_id": "L0001",
                    "first_name": "alice",
                    "last_name": "smith",
                    "email": "alice@example.com",
                    "phone": "(555) 555-1234",
                    "company": "Acme",
                    "company_size": "100",
                    "industry": "Software",
                    "country": "USA",
                    "source": "Website",
                    "lead_status": "new",
                    "created_date": "2026-10-01",
                    "owner": "",
                },
                {
                    "lead_id": "L9001",
                    "first_name": "Alice",
                    "last_name": "Smith",
                    "email": "  ALICE@EXAMPLE.COM ",
                    "phone": "",
                    "company": "Acme",
                    "company_size": "",
                    "industry": "",
                    "country": "US",
                    "source": "Website",
                    "lead_status": "New",
                    "created_date": "2026-11-12",
                    "owner": "m.chen",
                },
                {
                    "lead_id": "L8000",
                    "first_name": "Anon",
                    "last_name": "Visitor",
                    "email": "",
                    "phone": "",
                    "company": "",
                    "company_size": "",
                    "industry": "",
                    "country": "",
                    "source": "Website",
                    "lead_status": "New",
                    "created_date": "2026-11-10",
                    "owner": "",
                },
            ],
            activities=[
                {"activity_id": "A1", "lead_id": "L9001", "activity_type": "demo_request", "activity_date": "2026-11-12"},
                {"activity_id": "A1", "lead_id": "L0001", "activity_type": "web_visit", "activity_date": "2026-11-10"},
                {"activity_id": "A2", "lead_id": "L0001", "activity_type": "web_visit", "activity_date": "2026-12-01"},
                {"activity_id": "A3", "lead_id": "L8000", "activity_type": "web_visit", "activity_date": "2026-11-10"},
                {"activity_id": "A4", "lead_id": "L7771", "activity_type": "web_visit", "activity_date": "2026-11-10"},
            ],
            opportunities=[],
            orders=[],
            tickets=[],
        )

        cleaned = clean_dataset(raw, as_of_date=date(2026, 11, 16))
        self.assertEqual(len(cleaned.leads), 1)
        lead = cleaned.leads[0]
        self.assertEqual(lead.lead_id, "L0001")
        self.assertEqual(lead.owner, "m.chen")
        self.assertEqual(lead.merged_lead_ids, ("L9001",))

        # Activity A1 from L9001 remapped to L0001
        self.assertEqual(len(cleaned.activities), 1)
        self.assertEqual(cleaned.activities[0].activity_id, "A1")
        self.assertEqual(cleaned.activities[0].lead_id, "L0001")

        reasons = sorted(r.reason for r in cleaned.rejects)
        self.assertEqual(
            reasons,
            [
                "duplicate_activity_id",
                "duplicate_email_merged_into:L0001",
                "future_activity_date",
                "missing_email",
                "orphan_lead_id",
                "parent_lead_quarantined",
            ],
        )


if __name__ == "__main__":
    unittest.main()
