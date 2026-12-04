import unittest
from datetime import date
from unittest.mock import patch

from engine.source_dataset import prepare_dataset
from ui_server import analyze_confirmed_sources, prepare_source_request


DAY = date(2026, 11, 5)
SCOPE = ("card_a", "statement_a", date(2026, 10, 1), DAY)
RECEIPT = {"service": "iCloud+", "date": str(DAY), "currency": "TWD", "amount": "90.00", "synthetic": False}


def charge(transaction_id, account, amount="90", description="APPLE.COM/BILL", **extra):
    return {"txn_id": transaction_id, "account_id": account, "txn_date": str(DAY),
            "amount_twd": amount, "raw_description": description, **extra}


class SourceDatasetTests(unittest.TestCase):
    def test_same_charge_in_three_sources_is_one_transaction_with_provenance(self):
        result = prepare_dataset([charge("A", "card_a")], [charge("C", "statement_a")], [RECEIPT], DAY,
                                 overlap=SCOPE)
        preview = result["preview"]
        self.assertEqual(preview["source_counts"], {"api": 1, "csv": 1, "email": 1})
        self.assertEqual((preview["transaction_count"], preview["duplicate_count"], preview["unresolved_count"]),
                         (1, 2, 0))
        self.assertEqual([ref["source"] for ref in preview["transactions"][0]["references"]],
                         ["api", "csv", "email"])
        self.assertEqual(result["email_evidence"][0]["service"], "iCloud+")

    def test_different_accounts_and_ambiguous_receipt_are_not_collapsed(self):
        preview = prepare_dataset([charge("A", "card_a")], [charge("C", "statement_a")], [RECEIPT], DAY)["preview"]
        self.assertEqual((preview["transaction_count"], preview["duplicate_count"], preview["unresolved_count"]),
                         (2, 0, 1))
        self.assertEqual(preview["conflicts"][0]["reason"], "email_match")

    def test_conflicting_ledger_amounts_require_selection(self):
        api, csv = [charge("A", "card_a")], [charge("C", "statement_a", amount="99")]
        initial = prepare_dataset(api, csv, None, DAY, overlap=SCOPE)
        self.assertEqual(initial["preview"]["transaction_count"], 0)
        item, = initial["preview"]["conflicts"]
        result = prepare_dataset(api, csv, None, DAY, overlap=SCOPE, decisions={item["id"]: "csv"})
        self.assertNotEqual(result["dataset_id"], initial["dataset_id"])
        self.assertEqual(result["preview"]["unresolved_count"], 0)
        self.assertEqual(result["rows"][0]["amount_twd"], "99")

    def test_unmatched_twd_receipt_can_be_used_and_foreign_amount_is_held(self):
        usd = {**RECEIPT, "currency": "USD"}
        preview = prepare_dataset(None, None, [RECEIPT, usd], DAY)["preview"]
        self.assertEqual((preview["transaction_count"], preview["unresolved_count"]), (1, 1))
        self.assertEqual(preview["conflicts"][0]["reason"], "email_amount")

    def test_server_accepts_selected_sources_and_applies_overlap(self):
        consent = {"account_id": "card_a", "bank_id": "harbor_bank",
                   "period_start": date(2026, 10, 1), "period_end": DAY}
        payload = {"sources": ["api", "csv", "email"], "access_tokens": ["demo-token"],
                   "as_of": str(DAY), "receipts": [RECEIPT],
                   "csv_content": ("txn_id,account_id,txn_date,amount_twd,raw_description\n"
                                   "C,statement_a,2026-11-05,90,APPLE.COM/BILL\n"),
                   "overlap": {"access_token": "demo-token", "csv_account": "statement_a",
                               "csv_start": "2026-10-01", "csv_end": str(DAY)}}
        with patch("ui_server._get_active_consent", return_value=consent), patch(
            "ui_server._read_authorized_rows", return_value=([], [charge("A", "card_a")])
        ):
            preview = prepare_source_request(payload)["preview"]
            self.assertEqual(preview["transaction_count"], 1)
            result = analyze_confirmed_sources({**payload, "dataset_id": preview["dataset_id"]})
            self.assertEqual((result["source"], result["transaction_count"]), ("multi_source", 1))
            self.assertEqual(result["case_dataset"]["dataset_id"], preview["dataset_id"])
            with self.assertRaisesRegex(ValueError, "重新比對"):
                analyze_confirmed_sources({**payload, "dataset_id": "stale-preview"})

    def test_preview_shows_up_to_one_thousand_without_truncating_the_dataset(self):
        rows = [charge(f"CSV-{index:04d}", "statement_a") for index in range(1005)]
        for total in (608, 1005):
            with self.subTest(total=total):
                result = prepare_dataset(None, rows[:total], None, DAY)
                self.assertEqual(result["preview"]["preview_limit"], 1000)
                self.assertEqual(len(result["preview"]["transactions"]), min(total, 1000))
                self.assertEqual(result["preview"]["transaction_count"], total)
                self.assertEqual(len(result["rows"]), total)
