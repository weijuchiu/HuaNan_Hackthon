import csv
import io
import json
import unittest
from datetime import date
from pathlib import Path

from ui_server import BANKS, analyze_open_finance, analyze_request, create_consent, revoke_consent


FIXTURE = Path(__file__).resolve().parents[1] / "research" / "netflix_cancellation_cases.json"


class RenewalFirewallTests(unittest.TestCase):
    def analyze_netflix(self, case, receipt, **overrides):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        charge = {
            **fixture["transaction_template"],
            "txn_id": case["txn_id"], "txn_date": case["txn_date"],
            **overrides,
        }
        content = io.StringIO()
        writer = csv.DictWriter(content, fieldnames=list(charge))
        writer.writeheader()
        writer.writerow({**charge, "txn_id": "T00241", "txn_date": "2026-11-05", "posted_date": "2026-11-05"})
        writer.writerow(charge)
        return analyze_request({
            "csv_content": content.getvalue(), "date_field": "posted_date", "as_of": fixture["as_of"],
            "renewal_firewall": {"cancellation_receipts": [receipt]},
        })["renewal_firewall"]

    def test_cancellation_fixture_uses_transaction_date_even_in_posted_mode(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            with self.subTest(case=case["id"]):
                receipt = dict(fixture["cancellation"])
                if not case.get("has_receipt", True):
                    receipt.update(status="reported", receipt_id=None)
                review, = self.analyze_netflix(case, receipt)["cancellation_reviews"]
                self.assertEqual(review["status"], case["expected"])
                if case["expected"] == "prepare_dispute_evidence":
                    evidence = review["evidence"]
                    self.assertEqual(evidence["cancellation"]["receipt_id"], receipt["receipt_id"])
                    self.assertEqual(evidence["charge"]["txn_id"], case["txn_id"])
                    self.assertEqual(evidence["charge"]["amount_twd"], 390)
                    self.assertEqual(evidence["charge"]["transaction_date"], date(2026, 12, 6))
                    self.assertEqual(evidence["charge"]["posting_date"], date(2026, 12, 7))
                    self.assertEqual(evidence["prior_charge"]["txn_id"], "T00241")
                else:
                    self.assertNotIn("evidence", review)

    def test_missing_transaction_date_does_not_fall_back_to_posting_date(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        review, = self.analyze_netflix(
            fixture["cases"][0], fixture["cancellation"], txn_date="",
        )["cancellation_reviews"]
        self.assertEqual(review["status"], "confirm_transaction_time")
        self.assertIsNone(review["charge"]["transaction_date"])

    def test_same_day_timestamp_distinguishes_before_and_after_receipt(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for time, status in (("03:59:00Z", "pre_cancellation_transaction"), ("04:01:00Z", "prepare_dispute_evidence")):
            with self.subTest(time=time):
                review, = self.analyze_netflix(fixture["cases"][0], fixture["cancellation"],
                                               txn_date="2026-12-05", txn_at="2026-12-05T" + time)["cancellation_reviews"]
                self.assertEqual(review["status"], status)
                self.assertIsNotNone(review["charge"]["transaction_time"])

    def test_linked_refund_and_distinct_subscription_references_change_the_review(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        base = fixture["transaction_template"]
        base = {**base, "txn_id": "charge", "txn_date": "2026-12-06",
                "reversal_of": "", "subscription_ref": "plan-a"}
        alternatives = (
            ({**base, "txn_id": "refund", "amount_twd": "-390", "reversal_of": "charge"},
             "refund_observed"),
            ({**base, "txn_id": "refund", "amount_twd": "-190", "reversal_of": "charge"},
             "prepare_dispute_evidence"),
            ({**base, "txn_id": "other", "subscription_ref": "plan-b"}, "confirm_subscription_identity"),
        )
        for alternative, expected in alternatives:
            with self.subTest(expected=expected):
                content = io.StringIO()
                writer = csv.DictWriter(content, fieldnames=list(base))
                writer.writeheader()
                writer.writerows([base, alternative])
                result = analyze_request({"csv_content": content.getvalue(), "as_of": fixture["as_of"],
                                          "renewal_firewall": {"cancellation_receipts": [fixture["cancellation"]]}})
                reviews = result["renewal_firewall"]["cancellation_reviews"]
                review = next(row for row in reviews if row["charge"]["txn_id"] == "charge")
                self.assertEqual(review["status"], expected)
                if expected != "confirm_subscription_identity":
                    self.assertEqual(review["refunds"][0]["txn_id"], "refund")
                    self.assertEqual(review["unreversed_amount_twd"], 0 if expected == "refund_observed" else 200)
                else:
                    receipt = {**fixture["cancellation"], "subscription_ref": "plan-a"}
                    resolved = analyze_request({"csv_content": content.getvalue(), "as_of": fixture["as_of"],
                                                "renewal_firewall": {"cancellation_receipts": [receipt]}})
                    selected, = resolved["renewal_firewall"]["cancellation_reviews"]
                    self.assertEqual(selected["charge"]["txn_id"], "charge")
                    self.assertEqual(selected["status"], "prepare_dispute_evidence")

    def test_known_price_change_and_known_frequency_spike_remain_separate(self):
        sample = "txn_id,account_id,txn_date,amount_twd,raw_description\n"
        history = ["one,card_a,2026-08-05,390,NETFLIX.COM", "two,card_a,2026-09-05,390,NETFLIX.COM"]
        recent = ["three,card_a,2026-11-01,420,NETFLIX.COM"]
        analyze = lambda rows: analyze_request({"csv_content": sample + "\n".join(rows), "as_of": "2026-11-05"})
        normal = analyze(history + recent)["renewal_firewall"]["transaction_risk"]
        self.assertEqual(normal["findings"], [])
        burst = analyze(history + recent + ["four,card_a,2026-11-01,421,NETFLIX.COM",
                                           "five,card_a,2026-11-01,422,NETFLIX.COM"])
        finding, = burst["renewal_firewall"]["transaction_risk"]["findings"]
        self.assertEqual(finding["signal"], "known_recurring_frequency_spike")
        self.assertEqual(finding["historic_daily_peak"], 1)
        self.assertEqual(finding["observed_count"], 3)

    def test_receipt_cannot_match_a_different_account_or_a_future_posting(self):
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for overrides in ({"account_id": "card_b"}, {"posted_date": "2026-12-08"}, {"is_refund": "true"}):
            with self.subTest(overrides=overrides):
                result = self.analyze_netflix(fixture["cases"][0], fixture["cancellation"], **overrides)
                self.assertEqual(result["cancellation_reviews"], [])

    def budget_review(self, period_days, amount, *, bank_count=3, answers=None):
        as_of = "2026-11-05"
        tokens = [create_consent({
            "bank_id": bank["bank_id"], "period_days": period_days, "agreed": True, "as_of": as_of,
        })["access_token"] for bank in BANKS[:bank_count]]
        for token in tokens:
            self.addCleanup(revoke_consent, token)
        return analyze_open_finance({
            "access_tokens": tokens, "as_of": as_of,
            "renewal_firewall": {"budget": {
                "amount_twd": amount, "deadline": "2026-11-18", "renewal_answers": answers or {},
            }},
        })["renewal_firewall"]["budget_review"]

    def test_one_year_candidate_is_asked_only_when_it_changes_the_budget(self):
        crossing = self.budget_review(365, 2000)
        self.assertEqual(crossing["status"], "confirmation_needed")
        self.assertEqual(crossing["observed_projection_min_twd"], 1766)
        self.assertEqual(crossing["observed_projection_max_twd"], 2446)
        candidate = crossing["next_question"]
        self.assertEqual(candidate["service"], "Switch Online")
        self.assertEqual(candidate["evidence_txn_ids"], ["T00002"])
        for renew, expected in ((True, "projected_over_budget"), (False, "projected_within_budget")):
            reviewed = self.budget_review(365, 2000, answers={candidate["candidate_id"]: renew})
            self.assertEqual(reviewed["status"], expected)
            self.assertIsNone(reviewed["next_question"])
        surplus = self.budget_review(365, 2500)
        self.assertEqual(surplus["status"], "projected_within_budget")
        self.assertIsNone(surplus["next_question"])

    def test_partial_history_does_not_claim_the_budget_is_safe(self):
        for period, banks in ((90, 3), (365, 1)):
            with self.subTest(period=period, banks=banks):
                review = self.budget_review(period, 2000, bank_count=banks)
                self.assertEqual(review["status"], "coverage_limited")
                self.assertIsNone(review["next_question"])

    def test_demo_triages_four_signals_with_their_existing_evidence(self):
        result = analyze_request({"demo": True})
        triage = result["renewal_firewall"]["triage"]
        self.assertEqual({row["route"] for row in triage}, {
            "scheduled_price_change", "confirm_price_terms", "confirm_trial_terms", "review_historical_duplicate",
        })
        self.assertTrue(all(row["evidence_txn_ids"] for row in triage))
        self.assertIn("annual_charge", {row["type"] for row in result["reminders"]})
        evidence = {row["txn_id"]: row for row in result["renewal_firewall"]["evidence_transactions"]}
        self.assertEqual(evidence["T00117"]["amount_twd"], 0)
        self.assertEqual(evidence["T00117"]["txn_date"], date(2026, 9, 20))
        self.assertEqual(set(evidence["T00117"]), {"txn_id", "txn_date", "posted_date", "amount_twd", "is_zero_amount"})
        self.assertEqual(result["renewal_firewall"]["cancellation_reviews"], [])

    def test_uploaded_csv_adds_personal_risk_evidence_and_keeps_a_known_price_change_separate(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description\n"
            "n1,card_a,2026-08-05,390,NETFLIX.COM\n"
            "n2,card_a,2026-09-05,390,NETFLIX.COM\n"
            "n3,card_a,2026-10-05,390,NETFLIX.COM\n"
            "known_raise,card_a,2026-12-05,490,NETFLIX.COM\n"
            "typo,card_a,2026-12-06,390,NETFLX.COM\n"
            "p1,card_a,2026-12-06,19,ORBIT STORE\n"
            "p2,card_a,2026-12-06,19,ORBIT STORE\n"
            "p3,card_a,2026-12-06,29,ORBIT STORE\n"
            "p4,card_b,2026-12-06,29,ORBIT STORE\n"
            "carrier,card_a,2026-12-06,49,電信代收 商家未詳\n"
        )
        response = analyze_request({"csv_content": content, "as_of": "2026-12-07"})
        firewall = response["renewal_firewall"]
        risk = firewall["transaction_risk"]
        self.assertEqual(risk["baseline_count"], 1)
        by_signal = {item["signal"]: item for item in risk["findings"]}
        self.assertEqual(set(by_signal), {"unfamiliar_small_charge_burst", "similar_subscription_descriptor", "unidentified_carrier_billing"})
        self.assertEqual(by_signal["unfamiliar_small_charge_burst"]["evidence_txn_ids"], ["p1", "p2", "p3"])
        self.assertEqual(by_signal["similar_subscription_descriptor"]["baseline_txn_id"], "n3")
        self.assertNotIn("known_raise", {key for row in risk["findings"] for key in row["evidence_txn_ids"]})
        self.assertIn("n3", {row["txn_id"] for row in firewall["evidence_transactions"]})

    def test_uploaded_csv_compares_only_the_confirmed_authorization_scope(self):
        content = (
            "txn_id,account_id,txn_date,posted_date,amount_twd,raw_description\n"
            "old,a,2026-10-05,2026-10-05,490,NETFLIX.COM\n"
            "valid,a,2026-11-05,2026-11-06,390,NETFLIX.COM\n"
            "early,a,2026-11-06,2026-11-07,390,NETFLIX.COM\n"
            "other,b,2026-11-07,2026-11-07,490,NETFLIX.COM\n"
            "high,a,2026-12-05,2026-12-06,490,NETFLIX.COM\n"
            "expired,a,2026-12-06,2026-12-06,390,NETFLIX.COM\n"
        )
        response = analyze_request({
            "csv_content": content, "as_of": "2026-12-07", "date_field": "posted_date",
            "renewal_firewall": {"authorization_rules": [{
                "service": "Netflix", "account_id": "a", "limit_twd": 390, "cycle": "monthly",
                "effective_from": "2026-11-01", "valid_through": "2026-12-05",
            }]},
        })
        by_id = {row["charge"]["txn_id"]: row for row in response["renewal_firewall"]["authorization_reviews"]}
        self.assertEqual(set(by_id), {"early", "high", "expired"})
        self.assertEqual(by_id["early"]["reasons"], ["earlier_than_authorized_cycle"])
        self.assertEqual(by_id["early"]["prior_txn_id"], "valid")
        self.assertEqual(by_id["high"]["reasons"], ["amount_exceeds_limit"])
        self.assertEqual(by_id["expired"]["reasons"], ["after_authorization_expired"])

    def test_invalid_budget_and_confirmation_inputs_are_rejected(self):
        for options in (
            {"budget": {"amount_twd": True, "deadline": "2026-11-18"}},
            {"budget": {"amount_twd": 1000, "deadline": "2026-12-06"}},
            {"cancellation_receipts": [{"service": "Netflix", "account_id": "card_a", "status": "confirmed",
                                        "effective_at": "2026-11-01T10:00:00+08:00"}]},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                analyze_request({"demo": True, "as_of": "2026-11-05", "renewal_firewall": options})
