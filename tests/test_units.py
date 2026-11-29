import csv
import unittest
from datetime import date

from engine.datefn import fit_calendar_schedule, scheduled_day
from engine.loader import load_transactions
from engine.step1_normalize import clean_description, fallback_key, normalize_transactions
from engine.step2_duplicates import detect_duplicates
from engine.step3_cycle import analyze_cycle
from engine.step4_amount import analyze_amount


def transaction(txn_id, day, amount, description="Merchant", **extra):
    row = {
        "txn_id": txn_id,
        "date": date.fromisoformat(day),
        "amount_twd": amount,
        "raw_description": description,
        "is_refund": amount < 0,
        "group_id": "Merchant",
        "category": "unknown",
        "is_subscription_hint": None,
        "alias_source": "unresolved",
        "is_duplicate": False,
    }
    row.update(extra)
    return row


class ImportIdentityTests(unittest.TestCase):
    def test_import_rejects_non_finite_and_conflicting_explicit_ids(self):
        row = {"txn_id": "A", "txn_date": "2026-11-01", "amount_twd": "10.01", "raw_description": "MERCHANT"}
        for value in ("NaN", "Infinity", "1e999"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "finite amount"):
                load_transactions([{**row, "amount_twd": value}])
        loaded, = load_transactions([row, dict(row)])
        self.assertEqual(loaded["amount_twd_exact"], "10.01")
        with self.assertRaises(ValueError):
            load_transactions([row, {**row, "amount_twd": "10.02"}])

    def test_exact_authorization_and_distinct_authorizations(self):
        rows = [transaction(str(index), day, 100, account_id="card_a", authorization_id=auth) for index, (day, auth) in enumerate((
            ("2026-01-01", "one"), ("2026-01-02", "two"), ("2026-02-01", "one")))]
        result = detect_duplicates(rows)
        self.assertFalse(result["1"]["is_duplicate"])
        self.assertEqual(result["2"]["duplicate_of"], "0")

    def test_new_original_price_is_separated_from_fx_and_confirmed_on_repetition(self):
        rows = [transaction(str(i), f"2026-0{i}-01", twd, orig_amount=usd, orig_currency="USD")
                for i, (twd, usd) in enumerate(((300, 10), (310, 10), (390, 12), (396, 12)), 1)]
        result = analyze_amount(rows, "monthly")
        self.assertEqual(result["events"][1]["original_price_effect_twd"], 62)
        self.assertEqual(result["events"][1]["exchange_effect_twd"], 18)
        self.assertEqual(result["latest_change"]["evidence_strength"], "repeated_new_price")
        rows[0]["orig_amount"] = 0
        self.assertEqual(analyze_amount(rows, "monthly")["basis"], "twd")

    def test_month_end_schedule_survives_a_missing_billing_period(self):
        dates = list(map(date.fromisoformat, ("2026-01-31", "2026-02-28", "2026-04-30")))
        schedule = fit_calendar_schedule(dates, "monthly")
        self.assertEqual(schedule["missed_periods"], 1)
        self.assertEqual(scheduled_day(schedule["last_nominal_month"] + 1, schedule["anchor_day"]), date(2026, 5, 31))

    def test_schedule_can_learn_repeated_weekend_adjustments(self):
        dates = list(map(date.fromisoformat, ("2026-01-05", "2026-02-05", "2026-04-06", "2026-07-06")))
        schedule = fit_calendar_schedule(dates, "monthly")
        self.assertTrue(schedule["adjust_weekend"])
        self.assertEqual(schedule["anchor_day"], 5)


class Step1Tests(unittest.TestCase):
    def test_clean_description_normalizes_fullwidth_and_whitespace(self):
        self.assertEqual(clean_description("  ＦＯＯ　　ＢＡＲ \t baz  "), "FOO BAR baz")

    def test_foodpanda_pro_alias_precedes_foodpanda(self):
        aliases = [
            {"pattern": "FOODPANDA", "canonical_name": "FOODPANDA", "category": "訂單",
             "is_subscription_hint": "False", "source": "manual"},
            {"pattern": "FOODPANDA PRO", "canonical_name": "foodpanda pro",
             "category": "會員", "is_subscription_hint": "True", "source": "manual"},
        ]
        annotated, _ = normalize_transactions([
            {"txn_id": "A", "raw_description": "FOODPANDA PRO", "amount_twd": 99},
            {"txn_id": "B", "raw_description": "FOODPANDA", "amount_twd": 180},
        ], aliases)
        self.assertEqual(annotated[0]["canonical_name"], "foodpanda pro")
        self.assertNotEqual(annotated[0]["group_id"], annotated[1]["group_id"])

    def test_fallback_key_removes_numeric_tokens_and_suffixes(self):
        self.assertEqual(fallback_key("CANVA* 12345-67"), "CANVA")
        self.assertEqual(fallback_key("SPOTIFY P2A3B9"), "SPOTIFY")

    def test_aggregator_clusters_by_amount(self):
        rows = [
            {"txn_id": "A%d" % index, "raw_description": "APPLE.COM/BILL",
             "amount_twd": amount, "txn_date": date(2026, 1, index + 1)}
            for index, amount in enumerate([90, 90, 91, 150, 90])
        ]
        aliases = [{"pattern": r"APPLE\.COM/BILL", "canonical_name": "iCloud+",
                    "category": "雲端", "is_subscription_hint": "True", "source": "manual"}]
        annotated, _ = normalize_transactions(rows, aliases)
        groups = {}
        for item in annotated:
            groups.setdefault(item["group_id"], []).append(item["amount_twd"])
        self.assertEqual(sorted(sorted(values) for values in groups.values()), [[90, 90, 90, 91], [150]])

    def test_same_amount_different_merchants_are_not_grouped(self):
        rows = [
            {"txn_id": "A", "raw_description": "SPOTIFY", "amount_twd": 149},
            {"txn_id": "B", "raw_description": "○○小吃店", "amount_twd": 149},
        ]
        aliases = [
            {"pattern": "SPOTIFY", "canonical_name": "Spotify", "category": "音樂",
             "is_subscription_hint": "True", "source": "manual"},
            {"pattern": "○○小吃店", "canonical_name": "○○小吃店", "category": "餐飲",
             "is_subscription_hint": "False", "source": "manual"},
        ]
        annotated, _ = normalize_transactions(rows, aliases)
        self.assertNotEqual(annotated[0]["group_id"], annotated[1]["group_id"])


class Step2Tests(unittest.TestCase):
    def test_duplicate_marked_when_same_amount_occurs_at_least_three_times(self):
        rows = [
            transaction("A", "2026-01-01", 100),
            transaction("B", "2026-01-02", 100),
            transaction("C", "2026-02-01", 100),
        ]
        duplicates = detect_duplicates(rows)
        self.assertTrue(duplicates["B"]["is_duplicate"])
        self.assertEqual(duplicates["B"]["duplicate_of"], "A")

    def test_two_same_amount_transactions_are_not_enough(self):
        rows = [
            transaction("A", "2026-01-01", 100),
            transaction("B", "2026-01-02", 100),
        ]
        duplicates = detect_duplicates(rows)
        self.assertFalse(duplicates["B"]["is_duplicate"])

    def test_non_subscription_known_category_is_not_checked_for_duplicates(self):
        rows = [
            transaction("A", "2026-01-01", 100, category="餐飲",
                        is_subscription_hint=False),
            transaction("B", "2026-01-02", 100, category="餐飲",
                        is_subscription_hint=False),
            transaction("C", "2026-02-01", 100, category="餐飲",
                        is_subscription_hint=False),
        ]
        duplicates = detect_duplicates(rows)
        self.assertFalse(any(value["is_duplicate"] for value in duplicates.values()))

    def test_duplicate_does_not_affect_cycle_intervals(self):
        rows = [
            transaction("A", "2026-01-01", 100),
            transaction("B", "2026-01-02", 100),
            transaction("C", "2026-02-01", 100),
        ]
        duplicates = detect_duplicates(rows)
        for row in rows:
            row.update(duplicates[row["txn_id"]])
        cycle = analyze_cycle(rows)
        self.assertEqual(cycle["intervals_days"], [31])


class Step3Tests(unittest.TestCase):
    def analyze(self, dates, **kwargs):
        return analyze_cycle([
            transaction("T%d" % index, value, amount, **kwargs)
            for index, (value, amount) in enumerate(dates)
        ])

    def test_monthly_intervals(self):
        result = self.analyze([
            ("2026-01-01", 100), ("2026-02-01", 100),
            ("2026-03-03", 100), ("2026-04-03", 100),
        ])
        self.assertEqual(result["type"], "monthly")
        self.assertTrue(result["all_fit"])
        self.assertEqual(result["intervals_days"], [31, 30, 31])

    def test_end_of_month_is_monthly(self):
        result = self.analyze([
            ("2026-01-31", 100), ("2026-02-28", 100),
            ("2026-03-31", 100), ("2026-04-30", 100),
        ])
        self.assertEqual(result["type"], "monthly")
        self.assertLessEqual(result["max_day_dev"], 3)

    def test_quarterly_and_yearly_intervals(self):
        quarterly = self.analyze([
            ("2026-01-01", 100), ("2026-04-01", 100), ("2026-07-02", 100),
        ])
        self.assertEqual(quarterly["type"], "quarterly")
        self.assertEqual(quarterly["fit_count"], 2)
        for days in (365, 366):
            yearly = analyze_cycle([
                transaction("A", "2024-01-01", 100),
                transaction("B", (date(2024, 1, 1).fromordinal(
                    date(2024, 1, 1).toordinal() + days)).isoformat(), 100),
            ])
            self.assertEqual(yearly["type"], "yearly")

    def test_irregular_intervals(self):
        result = self.analyze([
            ("2026-01-01", 100), ("2026-02-06", 100), ("2026-03-01", 100),
        ])
        self.assertEqual(result["intervals_days"], [36, 23])
        self.assertEqual(result["type"], "irregular")

    def test_single_charge_has_reason(self):
        result = self.analyze([("2026-01-01", 100)])
        self.assertEqual(result["type"], "unknown")
        self.assertEqual(result["reason"], "single_charge")

    def test_two_charges_set_low_sample(self):
        result = self.analyze([("2026-01-01", 100), ("2026-02-01", 100)])
        self.assertEqual(result["type"], "monthly")
        self.assertTrue(result["low_sample"])

    def test_monthly_day_drift_keeps_type_but_fails_fit(self):
        result = self.analyze([
            ("2026-01-01", 100), ("2026-01-30", 100),
            ("2026-02-27", 100), ("2026-03-27", 100),
        ])
        self.assertEqual(result["type"], "monthly")
        self.assertFalse(result["all_fit"])
        self.assertEqual(result["reason"], "day_drift")

    def test_zero_amount_is_not_a_charge(self):
        result = self.analyze([
            ("2026-01-01", 0), ("2026-01-02", 100), ("2026-02-02", 100),
        ])
        self.assertEqual(result["zero_amount_txn_ids"], ["T0"])
        self.assertEqual(result["intervals_days"], [31])

    def test_refund_is_not_a_charge(self):
        rows = [
            transaction("A", "2026-01-01", 100),
            transaction("R", "2026-01-15", -100, is_refund=True),
            transaction("B", "2026-02-01", 100),
        ]
        result = analyze_cycle(rows)
        self.assertEqual(result["intervals_days"], [31])


class Step4Tests(unittest.TestCase):
    def analyze(self, amounts, **metadata):
        rows = []
        for index, amount in enumerate(amounts):
            row = transaction("T%d" % index, "2026-01-%02d" % (index + 1),
                              amount[0] if isinstance(amount, tuple) else amount)
            row.update(metadata.get(index, {}))
            if isinstance(amount, tuple):
                row["amount_twd"] = amount[0]
                row["orig_amount"] = amount[1]
                row["orig_currency"] = amount[2]
            rows.append(row)
        return analyze_amount(rows, "monthly")

    def test_orig_currency_stable_despite_twd_change(self):
        rows = [
            transaction("A", "2026-01-01", 270, orig_amount=8, orig_currency="USD"),
            transaction("B", "2026-02-01", 286, orig_amount=8, orig_currency="USD"),
        ]
        result = analyze_amount(rows, "monthly")
        self.assertEqual(result["events"][0]["class"], "stable")
        self.assertEqual(result["events"][0]["basis"], "orig")

    def test_missing_original_currency_uses_twd_and_price_up(self):
        result = self.analyze([270, 286])
        self.assertEqual(result["events"][0]["class"], "price_up")
        self.assertEqual(result["events"][0]["basis"], "twd")

    def test_change_threshold_boundaries(self):
        results = [
            analyze_amount([transaction("A", "2026-01-01", 100),
                            transaction("B", "2026-02-01", amount)], "monthly")["events"][0]["class"]
            for amount in (102, 105, 105.01)
        ]
        self.assertEqual(results, ["stable", "small_fluctuation", "price_up"])

    def test_price_down(self):
        result = analyze_amount([
            transaction("A", "2026-01-01", 100),
            transaction("B", "2026-02-01", 90),
        ], "monthly")
        self.assertEqual(result["events"][0]["class"], "price_down")

    def test_multiple_price_events_are_unstable(self):
        result = analyze_amount([
            transaction("A", "2026-01-01", 100),
            transaction("B", "2026-02-01", 200),
            transaction("C", "2026-03-01", 100),
        ], "monthly")
        self.assertEqual(result["stability"], "unstable")

    def test_latest_change_and_annual_impact(self):
        result = analyze_amount([
            transaction("A", "2026-01-01", 99),
            transaction("B", "2026-02-01", 99),
            transaction("C", "2026-03-01", 99),
            transaction("D", "2026-04-01", 299),
        ], "monthly")
        self.assertEqual(result["stability"], "price_change")
        self.assertAlmostEqual(result["latest_change"]["pct"], 200 / 99, delta=0.001)
        self.assertEqual(result["latest_change"]["annual_impact_twd"], 2400)


class LoaderTests(unittest.TestCase):
    def test_missing_optional_fields_are_supported(self):
        loaded = load_transactions([
            {"txn_date": "2026-01-01", "amount_twd": "12.5",
             "raw_description": "Shop"},
        ])
        self.assertEqual(loaded[0]["txn_id"], "R00001")
        self.assertEqual(loaded[0]["account_id"], "unknown")
        self.assertFalse(loaded[0]["is_refund"])
        self.assertEqual(loaded[0]["amount_twd"], 12.5)
        self.assertIsNone(loaded[0]["orig_amount"])


if __name__ == "__main__":
    unittest.main()
