import unittest
from datetime import date

from engine.step5_classify import classify, classify_score
from engine.step6_lifecycle import lifecycle
from engine.step7_flags import calculate_flags
from engine.step8_verdict import apply_verdicts, simulate_savings, suggest_for_target
from engine.step9_reminders import build_reminders, build_upcoming_charges
from engine.datefn import add_months, add_years
from engine.templates import explain
from engine import config


def make_group(
    name="Example", category="影音串流", hint=True, cycle_type="monthly",
    charges=None, zero_amount=None, stability="stable", intervals=None,
    fit_count=None, all_fit=None, reason=None, channels=None, duplicates=None,
):
    charges = charges or []
    zero_amount = zero_amount or []
    intervals = intervals if intervals is not None else (
        [31] * max(0, len(charges) - 1)
    )
    if fit_count is None:
        fit_count = len(intervals)
    if all_fit is None:
        all_fit = bool(intervals) and fit_count == len(intervals)
    return {
        "group_id": name,
        "canonical_name": name,
        "category": category,
        "is_subscription_hint": hint,
        "alias_source": "manual" if hint is not None else "unresolved",
        "accounts": sorted({row.get("account_id", "card_a") for row in charges}),
        "txn_ids": [row["txn_id"] for row in charges + zero_amount],
        "charge_txn_ids": [row["txn_id"] for row in charges],
        "zero_amount_txn_ids": [row["txn_id"] for row in zero_amount],
        "refund_txn_ids": [],
        "duplicate_txn_ids": [row["txn_id"] for row in (duplicates or [])],
        "duplicates": duplicates or [],
        "charges": charges,
        "zero_amount": zero_amount,
        "n_charges": len(charges),
        "channels": channels or {},
        "first_date": charges[0]["date"] if charges else None,
        "last_date": charges[-1]["date"] if charges else None,
        "date_field": "txn_date",
        "cycle": {
            "type": cycle_type, "intervals_days": intervals,
            "n_intervals": len(intervals), "fit_count": fit_count,
            "all_fit": all_fit, "low_sample": len(charges) == 2,
            **({"reason": reason} if reason else {}),
        },
        "amount": {
            "stability": stability, "events": [],
            "latest_change": None,
            "median_twd": None, "first_twd": charges[0]["amount_twd"] if charges else None,
            "last_twd": charges[-1]["amount_twd"] if charges else None,
            "min_twd": None, "max_twd": None,
        },
    }


def charge(txn_id, day, amount, channel="card", **extra):
    result = {
        "txn_id": txn_id, "date": day, "amount_twd": amount,
        "orig_amount": None, "orig_currency": None,
        "account_id": "card_a", "channel": channel,
    }
    result.update(extra)
    return result


class Step5ClassifyTests(unittest.TestCase):
    def test_three_monthly_charges_score_95_active(self):
        group = make_group(charges=[
            charge("a", "2026-01-01", 100), charge("b", "2026-02-01", 100),
            charge("c", "2026-03-04", 100),
        ])
        result = classify(group, config)
        self.assertEqual((result["score"], result["class"]), (95, "active"))

    def test_two_fitting_monthly_charges_score_85(self):
        result = classify(make_group(charges=[
            charge("a", "2026-01-01", 100), charge("b", "2026-02-01", 100),
        ]), config)
        self.assertEqual((result["score"], result["class"]), (85, "active"))

    def test_trial_bonus_within_forty_days(self):
        result = classify(make_group(
            charges=[charge("paid", "2026-10-20", 389)],
            zero_amount=[charge("trial", "2026-09-20", 0)],
            stability="single", intervals=[], fit_count=0, all_fit=False,
        ), config)
        self.assertEqual((result["score"], result["class"]), (55, "suspected"))
        self.assertEqual(result["score_breakdown"]["trial_bonus"], 15)

    def test_trial_at_forty_one_days_is_not_counted(self):
        result = classify(make_group(
            charges=[charge("paid", "2026-10-31", 389)],
            zero_amount=[charge("trial", "2026-09-20", 0)],
            stability="single", intervals=[], fit_count=0, all_fit=False,
        ), config)
        self.assertEqual((result["score"], result["class"]), (40, "not_subscription"))

    def test_false_hint_caps_score(self):
        result = classify(make_group(hint=False, charges=[
            charge("a", "2026-01-01", 149), charge("b", "2026-02-01", 149),
            charge("c", "2026-03-04", 149),
        ]), config)
        self.assertEqual(result["score"], 49)
        self.assertEqual(result["score_breakdown"]["cap_applied"], "hint_false")

    def test_irregular_unknown_hint_caps_score(self):
        result = classify(make_group(
            hint=None, cycle_type="irregular",
            charges=[charge("a", "2026-01-01", 100), charge("b", "2026-02-06", 100),
                     charge("c", "2026-03-01", 100)],
            intervals=[36, 23], fit_count=0, all_fit=False,
            stability="stable",
        ), config)
        self.assertLessEqual(result["score"], 49)
        self.assertEqual(result["score_breakdown"]["cap_applied"], "irregular")

    def test_unknown_hint_two_monthly_charges_score_73(self):
        result = classify(make_group(hint=None, charges=[
            charge("a", "2026-01-01", 190), charge("b", "2026-02-01", 190),
        ]), config)
        self.assertEqual((result["score"], result["class"]), (73, "suspected"))

    def test_single_charge_true_hint_score_40(self):
        result = classify(make_group(
            charges=[charge("a", "2026-01-01", 150)],
            stability="single", intervals=[], fit_count=0, all_fit=False,
        ), config)
        self.assertEqual(result["score"], 40)
        self.assertEqual(result["class"], "not_subscription")

    def test_stability_score_price_change_and_single(self):
        changed = classify(make_group(stability="price_change", charges=[
            charge("a", "2026-01-01", 100), charge("b", "2026-02-01", 110),
        ]), config)
        single = classify(make_group(
            stability="single", charges=[charge("a", "2026-01-01", 100)],
            intervals=[], fit_count=0, all_fit=False,
        ), config)
        self.assertEqual(changed["score_breakdown"]["stability"]["score"], 12)
        self.assertEqual(single["score_breakdown"]["stability"]["score"], 10)

    def test_channel_scores_and_missing_channel(self):
        for channel, expected in (("auto_debit", 10), ("transfer", 3), ("unknown", 5)):
            group = make_group(charges=[charge("a", "2026-01-01", 100, channel)],
                               stability="single", intervals=[], fit_count=0, all_fit=False)
            self.assertEqual(classify(group, config)["score_breakdown"]["channel"]["score"], expected)

    def test_day_drift_scores_fifteen(self):
        result = classify(make_group(
            charges=[charge("a", "2026-01-01", 100), charge("b", "2026-01-30", 100),
                     charge("c", "2026-02-27", 100)],
            reason="day_drift", intervals=[29, 28], fit_count=2, all_fit=False,
        ), config)
        self.assertEqual(result["score_breakdown"]["regularity"]["score"], 15)

    def test_zero_charges_is_not_subscription(self):
        result = classify(make_group(charges=[]), config)
        self.assertEqual((result["score"], result["class"]), (0, "not_subscription"))

    def test_classification_thresholds_and_actionability(self):
        self.assertEqual(classify_score(75, config), "active")
        self.assertEqual(classify_score(74, config), "suspected")
        self.assertEqual(classify_score(50, config), "suspected")
        self.assertEqual(classify_score(49, config), "not_subscription")
        cases = [
            ("房租", "房租", "fixed_expense", "none"),
            ("電信", "電信", "subscription", "limited"),
            ("保險", "保險", "subscription", "protected"),
            ("SaaS", "SaaS", "subscription", "full"),
            ("unknown", "unknown", "subscription", "full"),
        ]
        for name, category, kind, expected_action in cases:
            group = make_group(name=name, category=category, hint=False, charges=[])
            if expected_action != "none":
                group = make_group(name=name, category=category, hint=True, charges=[
                    charge("a", "2026-01-01", 100), charge("b", "2026-02-01", 100),
                    charge("c", "2026-03-04", 100),
                ])
            result = classify(group, config)
            self.assertEqual(result["kind"], kind)
            self.assertEqual(result["actionability"], expected_action)


class Step6LifecycleTests(unittest.TestCase):
    def classify_as(self, group, klass="active"):
        return {"class": klass, "actionability": "full", "score": 95}

    def test_monthly_next_date_rolls_to_as_of_and_status_ended_boundary(self):
        group = make_group(charges=[charge("a", "2026-09-25", 10)])
        group["cycle"]["type"] = "monthly"
        result = lifecycle(group, self.classify_as(group), date(2026, 11, 5), config)
        self.assertEqual(result["next_charge_date"], date(2026, 11, 25))
        self.assertEqual(result["status"], "active")
        for days, expected in ((45, "active"), (46, "ended")):
            last = date(2026, 11, 5).toordinal() - days
            group = make_group(charges=[charge("a", date.fromordinal(last).isoformat(), 10)])
            group["cycle"]["type"] = "monthly"
            self.assertEqual(lifecycle(group, self.classify_as(group),
                                       date(2026, 11, 5), config)["status"], expected)

    def test_annual_end_boundary(self):
        as_of = date(2026, 11, 5)
        for days, expected in ((547, "active"), (548, "ended")):
            last = date.fromordinal(as_of.toordinal() - days).isoformat()
            group = make_group(cycle_type="yearly", charges=[charge("a", last, 10)])
            self.assertEqual(lifecycle(group, self.classify_as(group), as_of, config)["status"], expected)

    def test_month_end_and_leap_year_clamp(self):
        group = make_group(charges=[charge("a", "2026-01-31", 10)])
        self.assertEqual(add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(add_years(date(2024, 2, 29), 1), date(2025, 2, 28))
        group["cycle"]["type"] = "monthly"
        self.assertEqual(lifecycle(group, self.classify_as(group), date(2026, 1, 31),
                                   config)["next_charge_date"], date(2026, 2, 28))

    def test_quarterly_next_charge(self):
        group = make_group(cycle_type="quarterly", charges=[charge("a", "2026-08-15", 10)])
        self.assertEqual(lifecycle(group, self.classify_as(group), date(2026, 8, 15),
                                   config)["next_charge_date"], date(2026, 11, 15))

    def test_unknown_with_trial_assumes_monthly(self):
        group = make_group(charges=[charge("paid", "2026-10-20", 100)],
                           zero_amount=[charge("zero", "2026-09-20", 0)],
                           cycle_type="unknown")
        result = lifecycle(group, self.classify_as(group, "suspected"),
                           date(2026, 11, 5), config)
        self.assertTrue(result["cycle_assumed"])
        self.assertEqual(result["next_charge_date"], date(2026, 11, 20))

    def test_unknown_without_trial_has_no_next_date(self):
        group = make_group(cycle_type="unknown", charges=[charge("a", "2026-10-20", 100)])
        result = lifecycle(group, self.classify_as(group), date(2026, 11, 5), config)
        self.assertIsNone(result["next_charge_date"])

    def test_median_low_day_and_last_amount_annual_cost(self):
        dates = ["2026-08-03", "2026-09-01", "2026-10-01", "2026-11-02"]
        group = make_group(charges=[
            charge(str(index), day, amount)
            for index, (day, amount) in enumerate(zip(dates, [270, 273, 350, 350]))
        ])
        result = lifecycle(group, self.classify_as(group), date(2026, 11, 5), config)
        self.assertEqual(result["target_charge_day"], 1)
        self.assertEqual(result["annual_cost_twd"], 4200)


class Step7FlagsTests(unittest.TestCase):
    def test_price_up_flag_and_twd_impact(self):
        group = make_group(charges=[
            charge("a", "2026-08-18", 270), charge("b", "2026-09-18", 273),
            charge("c", "2026-10-18", 350),
        ], stability="price_change")
        group["amount"].update({
            "events": [{"class": "stable"}, {"class": "price_up"}],
            "latest_change": {"direction": "up", "pct": 0.25,
                              "basis": "orig", "annual_impact_twd": 942},
        })
        subscription = {"status": "active", "next_charge_date": date(2026, 11, 18),
                        "days_until_next": 13, "canonical_name": "Example",
                        "sub_id": "x", "last_amount_twd": 350, "category": "SaaS"}
        flags = calculate_flags(group, subscription, [subscription], [group], {},
                                date(2026, 11, 5), config)
        self.assertIn("price_up", flags["flags"])
        self.assertAlmostEqual(flags["flag_details"]["price_up"]["pct_twd"], 0.289, delta=0.001)
        self.assertEqual(flags["flag_details"]["price_up"]["annual_impact_twd"], 942)

    def test_price_up_flag_disappears_when_last_event_is_stable(self):
        group = make_group(charges=[
            charge("a", "2026-07-01", 99), charge("b", "2026-08-01", 99),
            charge("c", "2026-09-01", 299), charge("d", "2026-10-01", 299),
        ], stability="price_change")
        group["amount"].update({
            "events": [{"class": "stable"}, {"class": "price_up"}, {"class": "stable"}],
            "latest_change": {"direction": "up", "pct": 0.1, "basis": "twd",
                              "annual_impact_twd": 0},
        })
        sub = {"status": "active", "sub_id": "s", "canonical_name": "Example"}
        result = calculate_flags(group, sub, [sub], [group], {}, date(2026, 11, 5), config)
        self.assertNotIn("price_up", result["flags"])

    def test_price_down_has_no_up_flag(self):
        group = make_group(charges=[
            charge("a", "2026-09-01", 200), charge("b", "2026-10-01", 100),
        ])
        group["amount"]["events"] = [{"class": "price_down"}]
        group["amount"]["latest_change"] = {
            "direction": "down", "pct": -0.5, "basis": "twd",
            "annual_impact_twd": -1200,
        }
        sub = {"status": "active", "sub_id": "s", "canonical_name": "Example"}
        result = calculate_flags(group, sub, [sub], [group], {}, date(2026, 11, 5), config)
        self.assertNotIn("price_up", result["flags"])

    def test_duplicate_flag_keeps_both_transaction_ids(self):
        group = make_group(charges=[charge("kept", "2026-10-10", 289)])
        group["duplicates"] = [{
            "txn_id": "duplicate", "duplicate_of": "kept",
            "date": "2026-10-11", "original_date": "2026-10-10",
            "amount_twd": 289,
        }]
        sub = {"status": "active", "sub_id": "s", "canonical_name": "Disney+"}
        result = calculate_flags(group, sub, [sub], [group], {}, date(2026, 11, 5), config)
        self.assertIn("duplicate_charge", result["flags"])
        self.assertEqual(set(result["evidence_txn_ids"]["duplicate_charge"]), {"kept", "duplicate"})

    def test_bundle_requires_active_pair(self):
        groups = [
            make_group(name="cover", charges=[charge("a", "2026-10-01", 799)]),
            make_group(name="covered", charges=[charge("b", "2026-10-02", 199)]),
        ]
        subs = [{"group_id": "cover", "canonical_name": "cover", "status": "active"},
                {"group_id": "covered", "canonical_name": "covered", "status": "active"}]
        rules = {"bundle_rules": [{"covering_service": "cover", "covered_service": "covered",
                                   "note": "included"}], "overlap_groups": [],
                 "subscription_catalog": []}
        result = calculate_flags(groups[1], subs[1], subs, groups, rules,
                                 date(2026, 11, 5), config)
        self.assertIn("bundle_covered", result["flags"])

    def test_bundle_is_not_flagged_if_covering_service_ended(self):
        sub = {"group_id": "covered", "sub_id": "covered-sub",
               "canonical_name": "covered", "status": "active"}
        all_subs = [
            {"sub_id": "cover-sub", "canonical_name": "cover", "status": "ended"},
            sub,
        ]
        rules = {"bundle_rules": [{"covering_service": "cover", "covered_service": "covered"}],
                 "subscription_catalog": [], "overlap_groups": []}
        result = calculate_flags(make_group(name="covered"), sub, all_subs,
                                 [make_group(name="covered")], rules,
                                 date(2026, 11, 5), config)
        self.assertNotIn("bundle_covered", result["flags"])

    def test_promo_ending_requires_usage_and_nonzero_price(self):
        group = make_group(name="Paper", charges=[
            charge("a", "2026-08-12", 99), charge("b", "2026-09-12", 99),
            charge("c", "2026-10-12", 99),
        ])
        rules = {"subscription_catalog": [{
            "canonical_name": "Paper", "promo_price_twd": "99", "promo_periods": "3",
            "regular_price_twd": "299", "promo_start_date": "2026-08-12",
        }], "bundle_rules": [], "overlap_groups": []}
        subscription = {"status": "active", "canonical_name": "Paper",
                        "sub_id": "paper", "category": "新聞",
                        "cycle_type": "monthly", "last_amount_twd": 99,
                        "next_charge_date": date(2026, 11, 12)}
        result = calculate_flags(group, subscription, [subscription], [group], rules,
                                 date(2026, 11, 5), config)
        self.assertIn("promo_ending", result["flags"])
        self.assertEqual(result["flag_details"]["promo_ending"]["annual_impact_twd"], 2400)

    def test_promo_ending_requires_three_uses_last_promo_and_nonzero_price(self):
        charges = [
            charge("a", "2026-08-12", 99), charge("b", "2026-09-12", 99),
            charge("c", "2026-10-12", 99),
        ]
        group = make_group(name="Paper", charges=charges)
        sub = {"status": "active", "sub_id": "paper", "canonical_name": "Paper",
               "category": "新聞", "cycle_type": "monthly", "last_amount_twd": 99}
        catalog = {"canonical_name": "Paper", "promo_price_twd": "99",
                   "promo_periods": "3", "regular_price_twd": "299",
                   "promo_start_date": "2026-08-12"}
        for altered, should_flag in (
            (charges[:2], False),
            (charges + [charge("regular", "2026-11-12", 299)], False),
        ):
            candidate = make_group(name="Paper", charges=altered)
            result = calculate_flags(candidate, sub, [sub], [candidate],
                                     {"subscription_catalog": [catalog]},
                                     date(2026, 11, 5), config)
            self.assertEqual("promo_ending" in result["flags"], should_flag)
        zero_catalog = dict(catalog, promo_price_twd="0")
        result = calculate_flags(group, sub, [sub], [group],
                                 {"subscription_catalog": [zero_catalog]},
                                 date(2026, 11, 5), config)
        self.assertNotIn("promo_ending", result["flags"])

    def test_trial_window_boundaries_and_suspected_single(self):
        for days, expected in ((40, True), (41, False)):
            zero_day = (date(2026, 10, 31).fromordinal(
                date(2026, 10, 31).toordinal() - days
            )).isoformat()
            group = make_group(
                charges=[charge("paid", "2026-10-31", 389)],
                zero_amount=[charge("trial", zero_day, 0)],
            )
            sub = {"status": "suspected", "sub_id": "s", "canonical_name": "Trial"}
            result = calculate_flags(group, sub, [sub], [group], {},
                                     date(2026, 11, 5), config)
            self.assertEqual("trial_to_paid" in result["flags"], expected)
        group = make_group(charges=[charge("paid", "2026-10-31", 389)])
        sub = {"status": "suspected", "sub_id": "s", "canonical_name": "Trial",
               "is_subscription_hint": True}
        self.assertIn("trial_to_paid", calculate_flags(
            group, sub, [sub], [group], {}, date(2026, 11, 5), config
        )["flags"])

    def test_annual_upcoming_boundaries_and_cycle_requirement(self):
        for days, expected in ((14, True), (15, False)):
            next_day = date(2026, 11, 5).fromordinal(date(2026, 11, 5).toordinal() + days)
            group = make_group(name="Yearly", cycle_type="yearly",
                               charges=[charge("a", "2025-11-05", 100)])
            sub = {"status": "active", "sub_id": "s", "canonical_name": "Yearly",
                   "cycle_type": "yearly", "days_until_next": days,
                   "next_charge_date": next_day, "last_amount_twd": 100}
            result = calculate_flags(group, sub, [sub], [group], {},
                                     date(2026, 11, 5), config)
            self.assertEqual("annual_upcoming" in result["flags"], expected)
        monthly = {"status": "active", "sub_id": "m", "canonical_name": "Monthly",
                   "cycle_type": "monthly", "days_until_next": 1}
        result = calculate_flags(make_group(name="Monthly"), monthly, [monthly],
                                 [make_group(name="Monthly")], {},
                                 date(2026, 11, 5), config)
        self.assertNotIn("annual_upcoming", result["flags"])

    def test_low_usage_signal_window(self):
        sub = {"group_id": "pro", "canonical_name": "foodpanda pro",
               "category": "外送會員", "status": "active"}
        groups = [make_group(name="FOODPANDA", category="外送訂單", hint=False, charges=[])]
        rules = {"usage_signal_map": {"foodpanda pro": {
            "signal_canonical": "FOODPANDA", "label": "外送訂單"}},
            "bundle_rules": [], "overlap_groups": [], "subscription_catalog": []}
        result = calculate_flags(groups[0], sub, [sub], groups, rules,
                                 date(2026, 11, 5), config)
        self.assertIn("low_usage_strong", result["flags"])

    def test_low_usage_signal_one_recent_charge_disables_strong_flag(self):
        sub = {"group_id": "pro", "canonical_name": "foodpanda pro",
               "category": "外送會員", "status": "active"}
        signal_group = make_group(name="FOODPANDA", category="外送訂單", hint=False,
                                  charges=[charge("recent", "2026-10-20", 200)])
        rules = {"usage_signal_map": {"foodpanda pro": {
            "signal_canonical": "FOODPANDA", "label": "外送訂單"}},
            "bundle_rules": [], "overlap_groups": [], "subscription_catalog": []}
        result = calculate_flags(signal_group, sub, [sub], [signal_group], rules,
                                 date(2026, 11, 5), config)
        self.assertNotIn("low_usage_strong", result["flags"])

    def test_low_usage_unknown_and_ended_behavior(self):
        group = make_group(name="Gym", category="運動", charges=[
            charge("a", "2026-10-01", 1290),
        ])
        active = {"group_id": "Gym", "sub_id": "g", "canonical_name": "Gym",
                  "category": "運動", "status": "active"}
        flags = calculate_flags(group, active, [active], [group], {},
                                date(2026, 11, 5), config)
        self.assertIn("low_usage_unknown", flags["flags"])
        ended = dict(active, status="ended")
        result = calculate_flags(group, ended, [ended], [group], {},
                                 date(2026, 11, 5), config)
        self.assertEqual(result["flags"], [])


class Step8VerdictTests(unittest.TestCase):
    def test_bundle_cancel_and_duplicate_keep(self):
        base = {"status": "active", "actionability": "full", "last_amount_twd": 100,
                "annual_cost_twd": 1200, "flag_details": {}, "canonical_name": "Example"}
        self.assertEqual(apply_verdicts([{**base, "flags": ["bundle_covered"]}], {}, config)[0]["verdict"],
                         "cancel")
        self.assertEqual(apply_verdicts([{**base, "flags": ["duplicate_charge"]}], {}, config)[0]["verdict"],
                         "keep")

    def test_protected_and_limited_caps(self):
        template = {"status": "active", "flags": ["bundle_covered"], "flag_details": {},
                    "last_amount_twd": 100, "annual_cost_twd": 1200}
        protected = apply_verdicts([{**template, "actionability": "protected"}], {}, config)[0]
        limited = apply_verdicts([{**template, "actionability": "limited"}], {}, config)[0]
        self.assertEqual(protected["verdict"], "keep")
        self.assertEqual(limited["verdict"], "review")

    def test_rotate_keeper_and_partial_roles(self):
        subs = [
            {"sub_id": "a", "canonical_name": "A", "status": "active", "actionability": "full",
             "last_amount_twd": 390, "annual_cost_twd": 4680, "flags": ["overlap"],
             "flag_details": {"overlap": {"mode": "rotate", "members": []}}},
            {"sub_id": "b", "canonical_name": "B", "status": "active", "actionability": "full",
             "last_amount_twd": 289, "annual_cost_twd": 3468, "flags": ["overlap"],
             "flag_details": {"overlap": {"mode": "rotate", "members": []}}},
        ]
        result = apply_verdicts(subs, {}, config)
        self.assertEqual([row["overlap_role"] for row in result], ["keeper", "candidate"])
        self.assertEqual([row["verdict"] for row in result], ["keep", "review"])

    def test_three_member_rotate_excludes_bundled_member(self):
        subs = [
            {"sub_id": "high", "canonical_name": "Netflix", "status": "active",
             "actionability": "full", "last_amount_twd": 390, "annual_cost_twd": 4680,
             "flags": ["overlap"], "flag_details": {"overlap": {
                 "group_id": "video", "mode": "rotate", "members": []}}},
            {"sub_id": "middle", "canonical_name": "Disney+", "status": "active",
             "actionability": "full", "last_amount_twd": 289, "annual_cost_twd": 3468,
             "flags": ["overlap"], "flag_details": {"overlap": {
                 "group_id": "video", "mode": "rotate", "members": []}}},
            {"sub_id": "bundled", "canonical_name": "myVideo", "status": "active",
             "actionability": "full", "last_amount_twd": 199, "annual_cost_twd": 2388,
             "flags": ["bundle_covered"], "flag_details": {"bundle_covered": {}}},
        ]
        results = {row["sub_id"]: row for row in apply_verdicts(subs, {}, config)}
        self.assertEqual((results["high"]["overlap_role"], results["high"]["verdict"]),
                         ("keeper", "keep"))
        self.assertEqual((results["middle"]["overlap_role"], results["middle"]["verdict"]),
                         ("candidate", "review"))
        self.assertEqual((results["bundled"]["overlap_role"], results["bundled"]["verdict"]),
                         ("none", "cancel"))

    def test_partial_group_has_review_and_no_savings(self):
        subs = [
            {"sub_id": sid, "canonical_name": name, "status": "active",
             "actionability": "full", "last_amount_twd": 100, "annual_cost_twd": 1200,
             "flags": ["overlap"], "flag_details": {"overlap": {
                 "group_id": "music", "mode": "partial", "members": []}}}
            for sid, name in (("a", "A"), ("b", "B"))
        ]
        results = apply_verdicts(subs, {}, config)
        self.assertEqual({row["overlap_role"] for row in results}, {"partial"})
        self.assertEqual({row["verdict"] for row in results}, {"review"})
        self.assertEqual({row["savings_tier"] for row in results}, {"none"})

    def test_rotate_keeper_with_price_up_is_review(self):
        subs = [
            {"sub_id": "a", "canonical_name": "A", "status": "active",
             "actionability": "full", "last_amount_twd": 390, "annual_cost_twd": 4680,
             "flags": ["overlap", "price_up"], "flag_details": {
                 "overlap": {"group_id": "g", "mode": "rotate", "members": []},
                 "price_up": {"annual_impact_twd": 100}}},
            {"sub_id": "b", "canonical_name": "B", "status": "active",
             "actionability": "full", "last_amount_twd": 289, "annual_cost_twd": 3468,
             "flags": ["overlap"], "flag_details": {
                 "overlap": {"group_id": "g", "mode": "rotate", "members": []}}},
        ]
        results = apply_verdicts(subs, {}, config)
        self.assertEqual(results[0]["overlap_role"], "keeper")
        self.assertEqual(results[0]["verdict"], "review")

    def test_rotate_keeper_tie_breaks_by_canonical_name(self):
        subs = [
            {"sub_id": "b", "canonical_name": "B", "status": "active",
             "actionability": "full", "last_amount_twd": 100, "annual_cost_twd": 1200,
             "flags": ["overlap"], "flag_details": {"overlap": {
                 "group_id": "g", "mode": "rotate", "members": []}}},
            {"sub_id": "a", "canonical_name": "A", "status": "active",
             "actionability": "full", "last_amount_twd": 100, "annual_cost_twd": 1200,
             "flags": ["overlap"], "flag_details": {"overlap": {
                 "group_id": "g", "mode": "rotate", "members": []}}},
        ]
        results = {row["canonical_name"]: row for row in apply_verdicts(subs, {}, config)}
        self.assertEqual(results["A"]["overlap_role"], "keeper")

    def test_explanation_templates_match_exact_strings(self):
        myvideo = {
            "canonical_name": "myVideo", "verdict": "cancel", "status": "active",
            "last_amount_twd": 199, "annual_cost_twd": 2388,
            "flags": ["bundle_covered"], "flag_details": {"bundle_covered": {
                "covering_service": "○○電信月租"}},
            "reasons": [{"code": "bundle_covered"}],
        }
        newspaper = {
            "canonical_name": "○○日報數位版", "verdict": "review", "status": "active",
            "last_amount_twd": 99, "annual_cost_twd": 1188,
            "next_charge_date": date(2026, 11, 12), "flags": ["promo_ending"],
            "flag_details": {"promo_ending": {"promo_price_twd": 99,
                "regular_price_twd": 299, "annual_impact_twd": 2400}},
            "reasons": [{"code": "promo_ending"}],
        }
        self.assertEqual(explain(myvideo),
                         "【建議取消】你的○○電信月租已包含 myVideo，目前仍另付每月 199 元，預估年省 2,388 元。")
        self.assertEqual(explain(newspaper),
                         "【建議檢視】○○日報數位版優惠期即將結束，2026-11-12 起每月由 99 元變為 299 元，每年多支出約 2,400 元。")

    def test_simulate_savings_errors_exclusions_and_dedup(self):
        result = {"data_as_of": "2026-11-05", "subscriptions": [
            {"sub_id": "a", "status": "active", "actionability": "full", "annual_cost_twd": 1200},
            {"sub_id": "p", "status": "active", "actionability": "protected", "annual_cost_twd": 5000},
            {"sub_id": "e", "status": "ended", "actionability": "full", "annual_cost_twd": 0},
        ]}
        simulated = simulate_savings(result, ["a", "a", "p", "e", "missing"])
        self.assertEqual(simulated["annual_saving_twd"], 1200)
        self.assertEqual(len(simulated["included"]), 1)
        self.assertEqual(len(simulated["excluded"]), 2)
        self.assertEqual(simulated["errors"][0]["code"], "UNKNOWN_SUB")

    def test_suggest_target_confirmation(self):
        result = {"subscriptions": [
            {"sub_id": "known", "status": "active", "savings_tier": "conservative",
             "annual_cost_twd": 7044},
            {"sub_id": "gym", "canonical_name": "健身房", "status": "active",
             "savings_tier": "needs_confirmation", "annual_cost_twd": 15480},
        ]}
        low = suggest_for_target(result, 500)
        self.assertTrue(low["reached"])
        self.assertEqual(low["requires_confirmation"], [])
        high = suggest_for_target(result, 1000)
        self.assertTrue(high["reached"])
        self.assertEqual(high["shortfall_after_conservative_twd"], 413)
        self.assertEqual(high["requires_confirmation"], ["gym"])
        unreachable = suggest_for_target(result, 5000)
        self.assertFalse(unreachable["reached"])
        self.assertGreater(unreachable["shortfall_twd"], 0)


class Step9ReminderTests(unittest.TestCase):
    def test_upcoming_charge_inclusive_boundary_and_promo_amount(self):
        result = {"subscriptions": [
            {"sub_id": "a", "canonical_name": "Paper", "status": "active",
             "next_charge_date": date(2026, 12, 5), "last_amount_twd": 99,
             "flags": ["promo_ending"], "flag_details": {"promo_ending": {
                 "regular_price_twd": 299}}},
            {"sub_id": "b", "canonical_name": "Far", "status": "active",
             "next_charge_date": date(2026, 12, 6), "last_amount_twd": 10, "flags": []},
            {"sub_id": "e", "canonical_name": "Ended", "status": "ended",
             "next_charge_date": None, "flags": []},
        ]}
        items = build_upcoming_charges(result, date(2026, 11, 5), config)
        self.assertEqual([row["sub_id"] for row in items], ["a"])
        self.assertEqual(items[0]["expected_amount_twd"], 299)

    def test_ended_has_no_reminders(self):
        reminders = build_reminders({"subscriptions": [{
            "sub_id": "x", "canonical_name": "Old", "status": "ended",
            "flags": ["price_up"], "flag_details": {}, "next_charge_date": None,
        }]}, date(2026, 11, 5), config)
        self.assertEqual(reminders, [])

    def test_reminder_lead_boundaries(self):
        for flag, days, expected_type in (
            ("promo_ending", 14, "promo_ending"),
            ("promo_ending", 15, None),
            ("price_up", 14, "price_up"),
            ("price_up", 15, None),
            ("trial_to_paid", 30, "trial_to_paid"),
            ("trial_to_paid", 31, None),
        ):
            next_date = date(2026, 11, 5).fromordinal(date(2026, 11, 5).toordinal() + days)
            sub = {"sub_id": flag, "canonical_name": "Example", "status": "active",
                   "flags": [flag], "flag_details": {flag: {
                       "promo_price_twd": 10, "regular_price_twd": 20,
                       "annual_impact_twd": 120, "amount_twd": 10}},
                   "next_charge_date": next_date, "last_amount_twd": 10,
                   "annual_cost_twd": 120, "verdict": "review",
                   "actionability": "full", "reasons": [{"code": flag,
                       "severity": "medium", "params": {}}]}
            reminders = build_reminders({"subscriptions": [sub]}, date(2026, 11, 5), config)
            self.assertEqual(reminders[0]["type"] if reminders else None, expected_type)

    def test_duplicate_reminder_window_and_sorting(self):
        for days, expected in ((30, True), (31, False)):
            duplicate_date = date(2026, 11, 5).fromordinal(date(2026, 11, 5).toordinal() - days)
            sub = {"sub_id": "d", "canonical_name": "D", "status": "active",
                   "flags": ["duplicate_charge"], "flag_details": {
                       "duplicate_charge": {"duplicates": [{
                           "txn_id": "dup", "duplicate_of": "orig", "date": duplicate_date,
                           "original_date": duplicate_date, "amount_twd": 100,
                       }]}},
                   "next_charge_date": date(2026, 12, 1), "last_amount_twd": 100,
                   "annual_cost_twd": 1200, "verdict": "keep", "actionability": "full",
                   "reasons": [{"code": "duplicate_charge", "severity": "low", "params": {}}]}
            reminders = build_reminders({"subscriptions": [sub]}, date(2026, 11, 5), config)
            self.assertEqual(bool(reminders), expected)
            if reminders:
                self.assertIsNone(reminders[0]["days_left"])
                self.assertEqual(len(reminders[0]["dates"]), 2)

    def test_reminder_sorting_by_due_date_then_type_order(self):
        as_of = date(2026, 11, 5)
        subs = []
        for flag, days in (("price_up", 5), ("promo_ending", 5), ("trial_to_paid", 4)):
            due = as_of.fromordinal(as_of.toordinal() + days)
            subs.append({
                "sub_id": flag, "canonical_name": flag, "status": "active",
                "flags": [flag], "flag_details": {flag: {
                    "promo_price_twd": 10, "regular_price_twd": 20,
                    "annual_impact_twd": 120, "amount_twd": 10}},
                "next_charge_date": due, "last_amount_twd": 10,
                "annual_cost_twd": 120, "verdict": "review", "actionability": "full",
                "reasons": [{"code": flag, "severity": "medium", "params": {}}],
            })
        reminders = build_reminders({"subscriptions": subs}, as_of, config)
        self.assertEqual([row["type"] for row in reminders],
                         ["trial_to_paid", "promo_ending", "price_up"])


if __name__ == "__main__":
    unittest.main()
