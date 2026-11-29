import csv
import tempfile
import unittest
from pathlib import Path

from engine.full_pipeline import run_full_pipeline
from engine.knowledge import match_catalog, ngram_similarity, normalize_billing_text
from engine.rules_loader import load_rules
from engine.step5_classify import classify


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "mock_data" / "output"
CATALOG = [
    {
        "canonical_name": "iCloud+",
        "aliases": "ICLOUD",
        "billing_descriptions": "APPLE.COM/BILL",
        "category": "雲端",
        "typical_prices_twd": "90",
        "cycle": "monthly",
        "catalog_version": "test-v1",
    }
]


class KnowledgeMatchingTests(unittest.TestCase):
    def _write_transactions(self, rows, aliases=None):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        input_path = Path(directory.name) / "transactions.csv"
        with input_path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "txn_id", "account_id", "txn_date", "amount_twd",
                    "raw_description",
                ],
            )
            writer.writeheader()
            writer.writerows(rows)
        alias_path = DATA / "merchant_alias.csv"
        if aliases is not None:
            alias_path = Path(directory.name) / "merchant_alias.csv"
            with alias_path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=[
                        "pattern", "canonical_name", "category",
                        "is_subscription_hint", "source",
                    ],
                )
                writer.writeheader()
                writer.writerows(aliases)
        return input_path, alias_path

    def test_normalization_and_character_ngram_similarity(self):
        self.assertEqual(
            normalize_billing_text("NETFLIX.COM SAN FRANCISCO 123456"),
            "NETFLIX",
        )
        self.assertGreater(ngram_similarity("NETFLLX", "NETFLIX"), 0.4)
        self.assertLess(ngram_similarity("NETFLLX", "NETFLIX"), 1.0)

    def test_generic_billing_uses_price_and_cycle_without_auto_identifying(self):
        result = match_catalog(
            "APPLE.COM/BILL", CATALOG, amount=90, cycle_type="monthly"
        )
        self.assertIsNone(result["match"])
        self.assertEqual(result["generic_provider"], "APPLE")
        self.assertEqual(result["candidates"][0]["canonical_name"], "iCloud+")
        self.assertEqual(result["candidates"][0]["confidence"], 0.74)

    def test_high_confidence_ngram_match_resolves_small_merchant_variation(self):
        catalog = [{
            "canonical_name": "Netflix Premium",
            "aliases": "NETFLIX PREMIUM STREAMING",
            "category": "影音串流",
            "typical_prices_twd": "390",
            "catalog_version": "test-v1",
        }]
        result = match_catalog(
            "NETFLIX PREMIUM STREAMINX", catalog, amount=390
        )
        self.assertEqual(result["match"]["canonical_name"], "Netflix Premium")
        self.assertGreaterEqual(result["match"]["confidence"], 0.84)

    def test_unknown_stable_recurring_group_is_suspected_with_evidence(self):
        classification = classify({
            "n_charges": 3,
            "charges": [],
            "charge_txn_ids": ["T1", "T2", "T3"],
            "txn_ids": ["T1", "T2", "T3"],
            "cycle": {
                "type": "monthly",
                "n_intervals": 2,
                "fit_count": 2,
                "all_fit": True,
            },
            "amount": {"stability": "small_fluctuation", "events": []},
            "is_subscription_hint": None,
            "category": "unknown",
            "alias_source": "unresolved",
            "channels": {"card": 3},
        })
        self.assertEqual(classification["class"], "suspected")
        self.assertEqual(classification["classification_type"], "unknown_recurring")
        self.assertGreaterEqual(classification["confidence"], 0.8)
        self.assertEqual(classification["evidence_txn_ids"], ["T1", "T2", "T3"])

    def test_unknown_recurring_group_allows_regular_interval_day_drift(self):
        classification = classify({
            "n_charges": 3,
            "charges": [],
            "charge_txn_ids": ["T1", "T2", "T3"],
            "txn_ids": ["T1", "T2", "T3"],
            "cycle": {
                "type": "monthly",
                "n_intervals": 2,
                "fit_count": 2,
                "all_fit": False,
                "reason": "day_drift",
            },
            "amount": {"stability": "stable", "events": []},
            "is_subscription_hint": None,
            "category": "unknown",
            "alias_source": "unresolved",
            "channels": {"card": 3},
        })
        self.assertEqual(classification["classification_type"], "unknown_recurring")
        self.assertEqual(classification["class"], "suspected")

    def test_cross_source_charges_are_merged_with_anonymous_source_ids(self):
        rows = [
            {"txn_id": "T1", "account_id": "full-card-number-a", "txn_date": "2026-08-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
            {"txn_id": "T2", "account_id": "full-card-number-b", "txn_date": "2026-09-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
            {"txn_id": "T3", "account_id": "full-card-number-a", "txn_date": "2026-10-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
        ]
        input_path, alias_path = self._write_transactions(rows)
        result = run_full_pipeline(
            input_path, alias_path, DATA, as_of="2026-11-05"
        )
        subscription = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "Netflix"
        )
        self.assertTrue(subscription["cross_source"])
        self.assertEqual(len(subscription["source_ids"]), 2)
        self.assertTrue(all(source.startswith("SOURCE_") for source in subscription["source_ids"]))
        self.assertEqual(
            {charge["source_id"] for charge in subscription["charges"]},
            set(subscription["source_ids"]),
        )

    def test_cross_source_short_interval_charge_is_flagged_with_evidence(self):
        rows = [
            {"txn_id": "T1", "account_id": "card-a", "txn_date": "2026-08-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
            {"txn_id": "T2", "account_id": "card-b", "txn_date": "2026-08-07",
             "amount_twd": "395", "raw_description": "NETFLIX.COM"},
            {"txn_id": "T3", "account_id": "card-a", "txn_date": "2026-09-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
            {"txn_id": "T4", "account_id": "card-a", "txn_date": "2026-10-05",
             "amount_twd": "390", "raw_description": "NETFLIX.COM"},
        ]
        input_path, alias_path = self._write_transactions(rows)
        result = run_full_pipeline(
            input_path, alias_path, DATA, as_of="2026-11-05"
        )
        subscription = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "Netflix"
        )
        self.assertIn("cross_source_duplicate", subscription["flags"])
        detail = subscription["flag_details"]["cross_source_duplicate"]
        self.assertEqual(detail["pairs"][0]["txn_ids"], ["T1", "T2"])
        self.assertEqual(len(detail["pairs"][0]["source_ids"]), 2)
        anomaly = next(
            item for item in result["anomalies"]
            if item["type"] == "cross_source_duplicate"
        )
        self.assertEqual(anomaly["evidence_txn_ids"], ["T1", "T2"])
        self.assertIn("跨來源", subscription["explanation"])

    def test_unknown_recurring_merchant_and_feedback_rule(self):
        rows = [
            {"txn_id": "T1", "account_id": "card-a", "txn_date": "2026-08-10",
             "amount_twd": "200", "raw_description": "MYSTERY CLUB"},
            {"txn_id": "T2", "account_id": "card-a", "txn_date": "2026-09-10",
             "amount_twd": "200", "raw_description": "MYSTERY CLUB"},
            {"txn_id": "T3", "account_id": "card-a", "txn_date": "2026-10-10",
             "amount_twd": "200", "raw_description": "MYSTERY CLUB"},
        ]
        input_path, alias_path = self._write_transactions(rows)
        result = run_full_pipeline(
            input_path, alias_path, DATA, as_of="2026-11-05"
        )
        unknown = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "MYSTERY CLUB"
        )
        self.assertEqual(unknown["status"], "suspected")
        self.assertEqual(unknown["classification_type"], "unknown_recurring")
        self.assertTrue(unknown["classification_evidence_txn_ids"])
        self.assertIn(
            "unknown_recurring:3_or_more_stable_charges", unknown["rules_used"]
        )

        rejected = run_full_pipeline(
            input_path,
            alias_path,
            DATA,
            as_of="2026-11-05",
            feedback_rules=[{
                "match_name": "MYSTERY CLUB",
                "action": "not_subscription",
            }],
        )
        self.assertNotIn(
            "MYSTERY CLUB",
            {item["canonical_name"] for item in rejected["subscriptions"]},
        )
        debug = next(
            item for item in rejected["classification_debug"]
            if item["group_id"] == "MYSTERY CLUB"
        )
        self.assertEqual(debug["classification_type"], "user_feedback")
        self.assertIn("user_feedback:not_subscription", debug["rules_used"])

        identified = run_full_pipeline(
            input_path,
            alias_path,
            DATA,
            as_of="2026-11-05",
            feedback_rules=[{
                "match_name": "MYSTERY CLUB",
                "action": "service",
                "service_name": "Mystery Subscription",
            }],
        )
        identified_subscription = next(
            item for item in identified["subscriptions"]
            if item["canonical_name"] == "Mystery Subscription"
        )
        self.assertEqual(identified_subscription["classification_type"], "user_feedback")

    def test_generic_provider_suggestions_include_price_and_cycle_evidence(self):
        rows = [
            {"txn_id": "T1", "account_id": "card-a", "txn_date": "2026-08-10",
             "amount_twd": "90", "raw_description": "APPLE.COM/BILL"},
            {"txn_id": "T2", "account_id": "card-a", "txn_date": "2026-09-10",
             "amount_twd": "90", "raw_description": "APPLE.COM/BILL"},
            {"txn_id": "T3", "account_id": "card-a", "txn_date": "2026-10-10",
             "amount_twd": "90", "raw_description": "APPLE.COM/BILL"},
        ]
        input_path, alias_path = self._write_transactions(rows)
        result = run_full_pipeline(
            input_path, alias_path, DATA, as_of="2026-11-05"
        )
        suggestion = next(
            item for item in result["knowledge_suggestions"]
            if item["merchant_name"] == "iCloud+"
        )
        self.assertEqual(suggestion["candidates"][0]["canonical_name"], "iCloud+")
        self.assertEqual(suggestion["candidates"][0]["match_type"], "generic_price_cycle")
        self.assertEqual(suggestion["candidates"][0]["confidence"], 0.74)

    def test_legacy_catalog_schema_remains_loadable(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / "overlap_groups.csv").write_text(
            "group_id,group_name,canonical_name\n", encoding="utf-8"
        )
        (root / "bundle_rules.csv").write_text(
            "rule_id,covering_service,covered_service\n", encoding="utf-8"
        )
        (root / "subscription_catalog.csv").write_text(
            "canonical_name,promo_price_twd,promo_periods,regular_price_twd,promo_start_date,note\n"
            "Paper,99,3,199,2026-01-01,test\n",
            encoding="utf-8",
        )
        rules = load_rules(root)
        self.assertEqual(rules["subscription_catalog"][0]["canonical_name"], "Paper")
        self.assertEqual(rules["subscription_catalog"][0]["catalog_version"], "legacy")
        self.assertEqual(rules["subscription_catalog"][0]["aliases"], "")


if __name__ == "__main__":
    unittest.main()
