import csv
import hashlib
import json
import unittest
from pathlib import Path

from engine.full_pipeline import run_full_pipeline
from engine.step8_verdict import simulate_savings, suggest_for_target


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "mock_data" / "output"
HARDCODED = {
    "GT01": ("Netflix", "active", 95, {"overlap"}, "keep", "2026-12-05", 4680, "full", "none"),
    "GT02": ("Disney+", "active", 95, {"overlap", "duplicate_charge"}, "review", "2026-11-10", 3468, "full", "conservative"),
    "GT03": ("myVideo", "active", 95, {"bundle_covered"}, "cancel", "2026-11-20", 2388, "full", "conservative"),
    "GT04": ("Spotify", "active", 95, {"overlap"}, "review", "2026-11-08", 1788, "full", "none"),
    "GT05": ("YouTube Premium", "active", 95, {"overlap"}, "review", "2026-11-15", 2148, "full", "none"),
    "GT06": ("iCloud+", "active", 95, set(), "keep", "2026-12-03", 1080, "full", "none"),
    "GT07": ("Notion", "active", 87, {"price_up"}, "review", "2026-11-18", 4200, "full", "none"),
    "GT08": ("Canva Pro", "suspected", 55, {"trial_to_paid"}, "review", "2026-11-20", 4668, "full", "none"),
    "GT09": ("○○健身房月費", "active", 100, {"low_usage_unknown"}, "review", "2026-12-01", 15480, "full", "needs_confirmation"),
    "GT10": ("foodpanda pro", "active", 95, {"low_usage_strong"}, "cancel", "2026-11-22", 1188, "full", "conservative"),
    "GT11": ("○○日報數位版", "active", 95, {"promo_ending"}, "review", "2026-11-12", 1188, "full", "none"),
    "GT12": ("Switch Online", "active", 95, {"annual_upcoming"}, "review", "2026-11-18", 680, "full", "none"),
    "GT13": ("○○電信月租", "active", 100, set(), "keep", "2026-11-25", 9588, "limited", "none"),
    "GT14": ("○○人壽醫療險", "active", 100, set(), "keep", "2026-11-28", 12600, "protected", "none"),
    "GT15": ("○○基金會定期捐款", "active", 95, set(), "keep", "2026-11-06", 6000, "protected", "none"),
    "GT16": ("LINGUAGO", "ended", 73, set(), None, None, 0, "full", "none"),
}


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


class Step5To9GroundTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run_full_pipeline(
            DATA / "transactions_mock.csv",
            DATA / "merchant_alias.csv",
            DATA,
            as_of="2026-11-05",
        )
        cls.gt_rows = read_csv(DATA / "ground_truth_transactions.csv")
        cls.gt_subs = {row["gt_id"]: row for row in read_csv(DATA / "ground_truth_subscriptions.csv")}
        cls.subs = {row["canonical_name"]: row for row in cls.result["subscriptions"]}

    def test_sixteen_subscription_predictions_match_expected_table(self):
        for gt_id, hardcoded in HARDCODED.items():
            name, status, score, flags, verdict, next_date, annual, actionability, tier = hardcoded
            gt = self.gt_subs[gt_id]
            row = self.subs[name]
            expected_flags = {
                flag for flag in gt["expected_flags"].split(";")
                if flag and flag not in ("無", "none")
            }
            expected_status = gt.get("expected_status") or gt.get("expected_class")
            expected_verdict = (
                None if gt["expected_verdict"].lower() in ("", "無", "none", "n/a")
                else gt["expected_verdict"]
            )
            expected_next_date = (
                None if gt["expected_next_charge_date"].lower() in ("", "無", "none", "n/a")
                else gt["expected_next_charge_date"]
            )
            self.assertEqual(
                (
                    gt["canonical_name"], expected_status, expected_flags,
                    expected_verdict, expected_next_date, int(gt["expected_annual_cost_twd"]),
                    gt["actionability"],
                ),
                (name, status, flags, verdict, next_date, annual, actionability),
                gt_id,
            )
            debug = next(
                item for item in self.result["classification_debug"]
                if item["group_id"] == row["group_id"]
            )
            if gt["expected_class"] == "subscription":
                self.assertIn(debug["class"], ("active", "suspected"), gt_id)
            else:
                self.assertEqual(debug["class"], gt["expected_class"], gt_id)
            self.assertEqual(
                (row["status"], row["score"], set(row["flags"]), row["verdict"],
                 row["next_charge_date"].isoformat() if row["next_charge_date"] else None,
                 row["annual_cost_twd"], row["actionability"], row["savings_tier"]),
                (status, score, flags, verdict, next_date, annual, actionability, tier),
                gt_id,
            )
            self.assertEqual(expected_flags, flags, gt_id)

    def test_non_subscription_transactions_not_in_subscriptions(self):
        sub_group_ids = {row["group_id"] for row in self.result["subscriptions"]}
        excluded_types = {
            "noise", "usage_signal", "injection_test", "refund",
            "regular_non_subscription", "fixed_expense",
        }
        for row in self.gt_rows:
            if row["truth_type"] in excluded_types or (
                row["canonical_name"] == "APPLE.COM/BILL" and not row["gt_id"]
            ):
                group_id = self.result["transaction_group_ids"][row["txn_id"]]
                self.assertNotIn(group_id, sub_group_ids)

    def test_regular_expenses_exactly_expected(self):
        self.assertEqual(
            {row["name"] for row in self.result["regular_expenses"]},
            {"房租", "悠遊卡自動加值", "○○小吃店"},
        )

    def test_overview_and_savings_totals(self):
        overview = self.result["overview"]
        savings = self.result["savings"]
        self.assertEqual(overview["annual_total_twd"], 71144)
        self.assertEqual(overview["monthly_total_twd"], 5929)
        self.assertEqual(overview["annual_total_active_only_twd"], 66476)
        self.assertEqual(sum(overview["by_category"].values()), 71144)
        self.assertEqual(savings["conservative_annual_twd"], 7044)
        self.assertEqual(savings["conservative_monthly_twd"], 587)
        self.assertEqual(savings["full_annual_twd"], 22524)
        self.assertEqual(savings["annual_increase_total_twd"], 3342)
        self.assertEqual(
            overview["counts"],
            {"active": 14, "suspected": 1, "ended": 1, "subscriptions_total": 15},
        )
        self.assertEqual(
            {item["canonical_name"] for item in savings["conservative_items"]},
            {"myVideo", "foodpanda pro", "Disney+"},
        )
        self.assertEqual(
            {item["canonical_name"] for item in savings["needs_confirmation_items"]},
            {"○○健身房月費"},
        )
        self.assertEqual(
            {item["canonical_name"] for item in savings["annual_increase_items"]},
            {"○○日報數位版", "Notion"},
        )

    def test_one_time_and_fixed_expense_classification(self):
        debug_by_id = {
            row["group_id"]: row for row in self.result["classification_debug"]
        }
        groups_by_name = {
            row["canonical_name"]: row for row in self.result["groups"]
        }
        rent = debug_by_id[groups_by_name["房租"]["group_id"]]
        transit = debug_by_id[groups_by_name["悠遊卡自動加值"]["group_id"]]
        food = debug_by_id[groups_by_name["○○小吃店"]["group_id"]]
        self.assertEqual((rent["class"], rent["kind"]), ("not_subscription", "fixed_expense"))
        self.assertEqual(transit["class"], "not_subscription")
        self.assertEqual((food["class"], food["score"], food["cap_applied"]),
                         ("not_subscription", 49, "hint_false"))

        one_time_ids = {
            self.result["transaction_group_ids"][row["txn_id"]]
            for row in self.result["transactions_annotated"]
            if row["raw_description"] == "APPLE.COM/BILL" and row["amount_twd"] == 150
        }
        one_time_groups = [
            group for group in self.result["groups"] if group["group_id"] in one_time_ids
        ]
        self.assertEqual(len(one_time_groups), 1)
        one_time = debug_by_id[one_time_groups[0]["group_id"]]
        self.assertEqual((one_time["class"], one_time["score"]),
                         ("not_subscription", 40))

    def test_savings_simulation_and_target_suggestion(self):
        by_name = {row["canonical_name"]: row for row in self.result["subscriptions"]}
        selected = [
            by_name[name]["sub_id"]
            for name in ("myVideo", "foodpanda pro", "Disney+")
        ]
        result = simulate_savings(self.result, selected)
        self.assertEqual((result["annual_saving_twd"], result["monthly_saving_twd"]),
                         (7044, 587))

        with_confirmation = simulate_savings(
            self.result, selected + [by_name["○○健身房月費"]["sub_id"]]
        )
        self.assertEqual(with_confirmation["annual_saving_twd"], 22524)
        with_protected = simulate_savings(
            self.result, selected + [by_name["○○人壽醫療險"]["sub_id"]]
        )
        self.assertEqual(with_protected["annual_saving_twd"], 7044)
        self.assertEqual(with_protected["excluded"], [
            {"sub_id": by_name["○○人壽醫療險"]["sub_id"], "reason": "protected"}
        ])
        with_ended = simulate_savings(
            self.result, selected + [by_name["LINGUAGO"]["sub_id"]]
        )
        self.assertEqual(with_ended["excluded"], [
            {"sub_id": by_name["LINGUAGO"]["sub_id"], "reason": "ended"}
        ])

        target_1000 = suggest_for_target(self.result, 1000)
        self.assertTrue(target_1000["reached"])
        self.assertEqual(target_1000["shortfall_after_conservative_twd"], 413)
        self.assertEqual(target_1000["requires_confirmation"],
                         [by_name["○○健身房月費"]["sub_id"]])
        target_500 = suggest_for_target(self.result, 500)
        self.assertTrue(target_500["reached"])
        self.assertEqual(target_500["requires_confirmation"], [])

    def test_reminders_upcoming_and_anomalies(self):
        reminders = self.result["reminders"]
        self.assertEqual(len(reminders), 5)
        self.assertEqual(
            [(row["canonical_name"], row["type"], row["days_left"]) for row in reminders],
            [
                ("○○日報數位版", "promo_ending", 7),
                ("Switch Online", "annual_charge", 13),
                ("Notion", "price_up", 13),
                ("Canva Pro", "trial_to_paid", 15),
                ("Disney+", "duplicate_charge", None),
            ],
        )
        reminder_by_name = {row["canonical_name"]: row for row in reminders}
        self.assertEqual(
            (
                reminder_by_name["○○日報數位版"]["from_amount_twd"],
                reminder_by_name["○○日報數位版"]["to_amount_twd"],
                reminder_by_name["○○日報數位版"]["annual_impact_twd"],
                reminder_by_name["Switch Online"]["amount_twd"],
                reminder_by_name["Notion"]["annual_impact_twd"],
                reminder_by_name["Canva Pro"]["needs_confirmation"],
                [day.isoformat() for day in reminder_by_name["Disney+"]["dates"]],
            ),
            (99, 299, 2400, 680, 942, True, ["2026-10-10", "2026-10-11"]),
        )
        self.assertEqual(len(self.result["upcoming_charges"]), 15)
        upcoming = self.result["upcoming_charges"]
        self.assertEqual(upcoming[0]["canonical_name"], "○○基金會定期捐款")
        self.assertEqual(upcoming[0]["date"].isoformat(), "2026-11-06")
        self.assertNotIn("LINGUAGO", {row["canonical_name"] for row in upcoming})
        daily_upcoming = next(
            row for row in upcoming if row["canonical_name"] == "○○日報數位版"
        )
        self.assertEqual(daily_upcoming["expected_amount_twd"], 299)
        self.assertEqual(len(self.result["anomalies"]), 2)
        self.assertEqual(
            {(row["canonical_name"], row["type"]) for row in self.result["anomalies"]},
            {("Disney+", "duplicate_charge"), ("Notion", "price_up")},
        )

    def test_explanations_and_reason_evidence_are_grounded(self):
        by_name = {row["canonical_name"]: row for row in self.result["subscriptions"]}
        self.assertEqual(
            by_name["myVideo"]["explanation"],
            "【建議取消】你的○○電信月租已包含 myVideo，目前仍另付每月 199 元，預估年省 2,388 元。",
        )
        self.assertEqual(
            by_name["○○日報數位版"]["explanation"],
            "【建議檢視】○○日報數位版優惠期即將結束，2026-11-12 起每月由 99 元變為 299 元，每年多支出約 2,400 元。",
        )
        known_txn_ids = {row["txn_id"] for row in self.result["transactions_annotated"]}
        for sub in self.result["subscriptions"]:
            if sub["verdict"] is None:
                continue
            self.assertTrue(sub["explanation"], sub["canonical_name"])
            self.assertTrue(sub["reasons"], sub["canonical_name"])
            for reason in sub["reasons"]:
                self.assertTrue(set(reason["evidence_txn_ids"]) <= known_txn_ids)

    def test_degraded_modes_match_full_pipeline_predictions(self):
        expected = {
            row["canonical_name"]: row for row in self.result["subscriptions"]
            if row["canonical_name"] != "LINGUAGO"
        }
        for options in ({"date_field": "posted_date"}, {"minimal": True}):
            with self.subTest(options=options):
                result = run_full_pipeline(
                    DATA / "transactions_mock.csv",
                    DATA / "merchant_alias.csv",
                    DATA,
                    as_of="2026-11-05",
                    **options,
                )
                actual = {
                    row["canonical_name"]: row for row in result["subscriptions"]
                    if row["canonical_name"] != "LINGUAGO"
                }
                self.assertEqual(set(actual), set(expected))
                fields = ("status", "flags", "verdict", "annual_cost_twd")
                if "date_field" in options:
                    fields += ("next_charge_date",)
                for name, baseline in expected.items():
                    self.assertEqual(
                        tuple(actual[name][field] for field in fields),
                        tuple(baseline[field] for field in fields),
                        (options, name),
                    )
                if options.get("minimal"):
                    self.assertEqual(actual["Notion"]["flag_details"]["price_up"]["basis"], "twd")
                    self.assertIn("duplicate_charge", actual["Disney+"]["flags"])

    def test_output_determinism_and_future_as_of(self):
        first = self.result
        second = run_full_pipeline(
            DATA / "transactions_mock.csv",
            DATA / "merchant_alias.csv",
            DATA,
            as_of="2026-11-05",
        )
        for key in ("subscriptions", "overview", "reminders"):
            encode = lambda value: json.dumps(
                value, ensure_ascii=False, sort_keys=True,
                default=lambda item: item.isoformat(),
            ).encode("utf-8")
            self.assertEqual(
                hashlib.sha256(encode(first[key])).hexdigest(),
                hashlib.sha256(encode(second[key])).hexdigest(),
            )

        future = run_full_pipeline(
            DATA / "transactions_mock.csv",
            DATA / "merchant_alias.csv",
            DATA,
            as_of="2026-12-04",
        )
        self.assertNotIn(
            "promo_ending",
            next(row for row in future["subscriptions"]
                 if row["canonical_name"] == "○○日報數位版")["flags"],
        )
        self.assertEqual(
            next(row for row in future["subscriptions"]
                 if row["canonical_name"] == "Switch Online")["status"],
            "active",
        )


if __name__ == "__main__":
    unittest.main()
