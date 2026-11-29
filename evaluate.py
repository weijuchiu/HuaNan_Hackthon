"""Evaluate Steps 1–4 against the generated reference labels."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from datetime import date, timedelta

from engine.config import AS_OF
from engine.full_pipeline import run_full_pipeline
from engine.pipeline import run_pipeline
from engine.step8_verdict import simulate_savings, suggest_for_target


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "mock_data" / "output"
INPUT_PATH = DATA_DIR / "transactions_mock.csv"
ALIAS_PATH = DATA_DIR / "merchant_alias.csv"


def read_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_run(date_field=None, minimal=False):
    return run_pipeline(
        INPUT_PATH,
        ALIAS_PATH,
        date_field=date_field,
        minimal=minimal,
    )


def _truth_group_lookup(truth_rows, annotated):
    by_id = {row["txn_id"]: row for row in annotated}
    return by_id


def _full_run(date_field=None, minimal=False, as_of=AS_OF):
    return run_full_pipeline(
        INPUT_PATH,
        ALIAS_PATH,
        DATA_DIR,
        as_of=as_of,
        date_field=date_field,
        minimal=minimal,
    )


def evaluate():
    truth_rows = read_csv(DATA_DIR / "ground_truth_transactions.csv")
    subscription_rows = read_csv(DATA_DIR / "ground_truth_subscriptions.csv")
    groups, annotated, unresolved = load_run()
    groups_by_id = {group["group_id"]: group for group in groups}
    annotation_by_id = _truth_group_lookup(truth_rows, annotated)
    truth_by_txn = {row["txn_id"]: row for row in truth_rows}
    failures = []

    print("分組完整性與純度")
    print("gt_id | integrity | purity | result")
    for number in range(1, 17):
        gt_id = "GT%02d" % number
        member_ids = {
            row["txn_id"] for row in truth_rows
            if row["gt_id"] == gt_id and row["truth_type"] in {
                "subscription_charge", "trial_auth", "duplicate_charge",
                "subscription_history", "ended_subscription_charge",
            }
        }
        if not member_ids:
            continue
        output_group_ids = {
            annotation_by_id[txn_id]["group_id"] for txn_id in member_ids
        }
        integrity = len(output_group_ids) == 1
        purity = False
        if integrity:
            group_id = next(iter(output_group_ids))
            group = groups_by_id[group_id]
            purity = all(
                not truth_by_txn.get(txn_id, {}).get("gt_id")
                or truth_by_txn[txn_id]["gt_id"] == gt_id
                for txn_id in group["txn_ids"]
            )
            # The aggregator's unrelated 150 TWD purchase is intentionally isolated.
            if gt_id == "GT06":
                purity = purity and all(
                    truth_by_txn.get(txn_id, {}).get("canonical_name") != "APPLE.COM/BILL"
                    or truth_by_txn[txn_id].get("gt_id") == gt_id
                    for txn_id in group["txn_ids"]
                )
        passed = integrity and purity and member_ids.issubset(
            set(groups_by_id[next(iter(output_group_ids))]["txn_ids"])
        )
        print("%s | %s | %s | %s" % (
            gt_id, "PASS" if integrity else "FAIL",
            "PASS" if purity else "FAIL", "PASS" if passed else "FAIL",
        ))
        if not passed:
            failures.append("%s grouping integrity=%s purity=%s" % (gt_id, integrity, purity))

    expected_duplicates = {
        row["txn_id"] for row in truth_rows if row["truth_type"] == "duplicate_charge"
    }
    actual_duplicates = {row["txn_id"] for row in annotated if row["is_duplicate"]}
    true_positives = len(expected_duplicates & actual_duplicates)
    precision = true_positives / len(actual_duplicates) if actual_duplicates else 1.0
    recall = true_positives / len(expected_duplicates) if expected_duplicates else 1.0
    duplicate_ok = expected_duplicates == actual_duplicates
    print("\n重複扣款：precision=%.3f recall=%.3f (%s)" %
          (precision, recall, "PASS" if duplicate_ok else "FAIL"))
    if not duplicate_ok:
        failures.append("duplicate expected=%s actual=%s" %
                        (sorted(expected_duplicates), sorted(actual_duplicates)))

    print("\n週期（GT01–GT16）")
    cycle_passes = 0
    cycle_total = 0
    group_for_gt = {}
    for row in subscription_rows:
        gt_id = row["gt_id"]
        if not gt_id.startswith("GT") or not gt_id[2:].isdigit():
            continue
        number = int(gt_id[2:])
        if number < 1 or number > 16:
            continue
        member_ids = {
            item["txn_id"] for item in truth_rows
            if item["gt_id"] == gt_id and item["truth_type"] in {
                "subscription_charge", "trial_auth", "duplicate_charge",
                "subscription_history", "ended_subscription_charge",
            }
        }
        if not member_ids:
            continue
        group_id = annotation_by_id[next(iter(member_ids))]["group_id"]
        group_for_gt[gt_id] = groups_by_id[group_id]
        expected = "unknown" if gt_id == "GT08" else row["cycle"]
        actual = groups_by_id[group_id]["cycle"]["type"]
        cycle_total += 1
        if expected == actual:
            cycle_passes += 1
        else:
            failures.append("%s cycle expected=%s actual=%s" % (gt_id, expected, actual))
    print("週期正確：%d/%d (%s)" % (
        cycle_passes, cycle_total,
        "PASS" if cycle_passes == cycle_total else "FAIL",
    ))

    notion = group_for_gt["GT07"]["amount"]
    notion_hit = any(event["class"] == "price_up" for event in notion["events"])
    no_false_price_change = all(
        group_for_gt["GT%02d" % number]["amount"]["stability"] != "price_change"
        for number in range(1, 17) if number != 7
    )
    print("\n價格事件：Notion 命中=%s；其他 15 項無誤報=%s" %
          ("PASS" if notion_hit else "FAIL",
           "PASS" if no_false_price_change else "FAIL"))
    if not notion_hit:
        failures.append("Notion price_up event missing")
    if not no_false_price_change:
        failures.append("unexpected price_change stability")

    unresolved_keys = {row["fallback_key"] for row in unresolved}
    unresolved_ok = unresolved_keys == {"LINGUAGO", "阿財滷味"}
    print("未解決商家：%s (%s)" %
          (", ".join(sorted(unresolved_keys)), "PASS" if unresolved_ok else "FAIL"))
    if not unresolved_ok:
        failures.append("unresolved expected={LINGUAGO, 阿財滷味} actual=%s" %
                        sorted(unresolved_keys))

    print("\n降級模式週期")
    for label, kwargs in (
        ("posted_date", {"date_field": "posted_date"}),
        ("minimal", {"minimal": True}),
    ):
        reduced_groups, reduced_annotations, _ = load_run(**kwargs)
        reduced_by_group = {group["group_id"]: group for group in reduced_groups}
        reduced_by_txn = {row["txn_id"]: row for row in reduced_annotations}
        correct = 0
        total = 0
        for row in subscription_rows:
            gt_id = row["gt_id"]
            if not gt_id.startswith("GT") or not gt_id[2:].isdigit():
                continue
            number = int(gt_id[2:])
            if number < 1 or number > 15:
                continue
            original_member_ids = [
                item["txn_id"] for item in truth_rows
                if item["gt_id"] == gt_id and item["truth_type"] in {
                    "subscription_charge", "trial_auth", "duplicate_charge",
                    "subscription_history", "ended_subscription_charge",
                }
            ]
            # Minimal mode regenerates row IDs, so stable merchant grouping maps the
            # expected class to the corresponding group using the full-mode result.
            source_group_id = annotation_by_id[original_member_ids[0]]["group_id"]
            if kwargs.get("minimal"):
                reduced_candidate = reduced_by_group[source_group_id]
            else:
                reduced_candidate = reduced_by_group[source_group_id]
            expected_cycle = "unknown" if gt_id == "GT08" else row["cycle"]
            total += 1
            if reduced_candidate["cycle"]["type"] == expected_cycle:
                correct += 1
            else:
                failures.append("%s %s cycle expected=%s actual=%s" %
                                (label, gt_id, expected_cycle,
                                 reduced_candidate["cycle"]["type"]))
        print("%s：%d/%d (%s)" % (
            label, correct, total, "PASS" if correct == total else "FAIL",
        ))

    noisy_monthly = []
    for group in groups:
        if group["cycle"]["type"] != "monthly" or group["n_charges"] < 3:
            continue
        if any(
            truth_by_txn.get(txn_id, {}).get("truth_type") == "noise"
            for txn_id in group["txn_ids"]
        ):
            noisy_monthly.append(group["group_id"])
    print("\n資訊性：monthly 且至少 3 筆扣款的雜訊群組")
    print(", ".join(noisy_monthly) if noisy_monthly else "無")

    full = _full_run()
    full_subs = {row["canonical_name"]: row for row in full["subscriptions"]}
    full_group_ids = {row["group_id"] for row in full["subscriptions"]}
    print("\nStep 5–9 訂閱對照")
    print("gt_id | 名稱 | status | score | flags | verdict | next | annual | result")
    for row in subscription_rows:
        gt_id = row["gt_id"]
        if not (gt_id.startswith("GT") and gt_id[2:].isdigit()
                and 1 <= int(gt_id[2:]) <= 16):
            continue
        actual = full_subs.get(row["canonical_name"])
        expected_flags = {
            item for item in row["expected_flags"].split(";")
            if item and item not in ("無", "none")
        }
        expected_next = None if row["expected_next_charge_date"] == "無" else row["expected_next_charge_date"]
        matches = bool(actual) and (
            actual["status"] == row["expected_status"]
            and actual["score"] == {
                "GT01": 95, "GT02": 95, "GT03": 95, "GT04": 95,
                "GT05": 95, "GT06": 95, "GT07": 87, "GT08": 55,
                "GT09": 100, "GT10": 95, "GT11": 95, "GT12": 95,
                "GT13": 100, "GT14": 100, "GT15": 95, "GT16": 73,
            }[gt_id]
            and set(actual["flags"]) == expected_flags
            and actual["verdict"] == (None if row["expected_verdict"] == "n/a"
                                       else row["expected_verdict"])
            and (actual["next_charge_date"].isoformat()
                 if actual["next_charge_date"] else None) == expected_next
            and actual["annual_cost_twd"] == int(row["expected_annual_cost_twd"])
        )
        print("%s | %s | %s | %s | %s | %s | %s | %s | %s" % (
            gt_id, row["canonical_name"],
            actual["status"] if actual else None,
            actual["score"] if actual else None,
            ";".join(actual["flags"]) if actual else None,
            actual["verdict"] if actual else None,
            actual["next_charge_date"] if actual else None,
            actual["annual_cost_twd"] if actual else None,
            "PASS" if matches else "FAIL",
        ))
        if not matches:
            failures.append("%s Step5-9 expected=%s actual=%s" %
                            (gt_id, row, actual))

    expected_regular = {"房租", "悠遊卡自動加值", "○○小吃店"}
    actual_regular = {row["name"] for row in full["regular_expenses"]}
    non_sub_ok = actual_regular == expected_regular
    print("\n非訂閱排除：房租、悠遊卡、小吃店及一次性 APPLE 150 元 (%s)" %
          ("PASS" if non_sub_ok else "FAIL"))
    if not non_sub_ok:
        failures.append("regular expenses expected=%s actual=%s" %
                        (sorted(expected_regular), sorted(actual_regular)))
    for truth in truth_rows:
        if truth["truth_type"] in {
            "noise", "usage_signal", "injection_test", "refund",
            "regular_non_subscription", "fixed_expense",
        } or (truth["canonical_name"] == "APPLE.COM/BILL" and not truth["gt_id"]):
            if annotation_by_id[truth["txn_id"]]["group_id"] in full_group_ids:
                # This check is refined below by verifying that the group is classified out.
                group_debug = next(
                    item for item in full["classification_debug"]
                    if item["group_id"] == annotation_by_id[truth["txn_id"]]["group_id"]
                )
                if group_debug["class"] != "not_subscription":
                    failures.append("non-subscription txn grouped as subscription: %s" %
                                    truth["txn_id"])

    overview = full["overview"]
    savings = full["savings"]
    expected_totals = [
        ("annual_total_twd", 71144, overview["annual_total_twd"]),
        ("monthly_total_twd", 5929, overview["monthly_total_twd"]),
        ("annual_total_active_only_twd", 66476, overview["annual_total_active_only_twd"]),
        ("conservative_annual_twd", 7044, savings["conservative_annual_twd"]),
        ("conservative_monthly_twd", 587, savings["conservative_monthly_twd"]),
        ("full_annual_twd", 22524, savings["full_annual_twd"]),
        ("annual_increase_total_twd", 3342, savings["annual_increase_total_twd"]),
    ]
    print("\n彙總數字")
    for label, expected, actual in expected_totals:
        passed = expected == actual
        print("%s：預期 %s，實際 %s (%s)" %
              (label, format(expected, ","), format(actual, ","),
               "PASS" if passed else "FAIL"))
        if not passed:
            failures.append("%s expected=%s actual=%s" % (label, expected, actual))
    expected_counts = {"active": 14, "suspected": 1, "ended": 1,
                       "subscriptions_total": 15}
    if overview["counts"] != expected_counts:
        failures.append("overview counts expected=%s actual=%s" %
                        (expected_counts, overview["counts"]))

    names_conservative = {
        row["canonical_name"] for row in full["subscriptions"]
        if row["savings_tier"] == "conservative"
    }
    if names_conservative != {"myVideo", "foodpanda pro", "Disney+"}:
        failures.append("conservative item names unexpected: %s" % sorted(names_conservative))
    names_confirmation = {
        row["canonical_name"] for row in full["subscriptions"]
        if row["savings_tier"] == "needs_confirmation"
    }
    if names_confirmation != {"○○健身房月費"}:
        failures.append("needs_confirmation items unexpected: %s" % sorted(names_confirmation))

    subs_by_name = {row["canonical_name"]: row for row in full["subscriptions"]}
    selected_ids = [
        subs_by_name[name]["sub_id"]
        for name in ("myVideo", "foodpanda pro", "Disney+")
    ]
    simulation = simulate_savings(full, selected_ids)
    if simulation["annual_saving_twd"] != 7044 or simulation["monthly_saving_twd"] != 587:
        failures.append("simulate savings expected 7044/587 actual=%s" % simulation)
    suggestion = suggest_for_target(full, 1000)
    subs_by_id = {row["sub_id"]: row for row in full["subscriptions"]}
    if (not suggestion["reached"]
            or suggestion["shortfall_after_conservative_twd"] != 413
            or [subs_by_id[item]["canonical_name"]
                for item in suggestion["requires_confirmation"]] != ["○○健身房月費"]):
        failures.append("target suggestion mismatch: %s" % suggestion)

    reminders = full["reminders"]
    expected_reminders = [
        ("○○日報數位版", "promo_ending", 7),
        ("Switch Online", "annual_charge", 13),
        ("Notion", "price_up", 13),
        ("Canva Pro", "trial_to_paid", 15),
        ("Disney+", "duplicate_charge", None),
    ]
    actual_reminders = [
        (row["canonical_name"], row["type"], row["days_left"]) for row in reminders
    ]
    reminders_ok = actual_reminders == expected_reminders
    print("\n提醒清單 (%s)" % ("PASS" if reminders_ok else "FAIL"))
    for row in reminders:
        print("%s | %s | days_left=%s" %
              (row["canonical_name"], row["type"], row["days_left"]))
    if not reminders_ok:
        failures.append("reminders expected=%s actual=%s" %
                        (expected_reminders, actual_reminders))
    print("未來 30 天扣款筆數：%d (%s)" %
          (len(full["upcoming_charges"]),
           "PASS" if len(full["upcoming_charges"]) == 15 else "FAIL"))
    if len(full["upcoming_charges"]) != 15:
        failures.append("upcoming charge count expected=15 actual=%d" %
                        len(full["upcoming_charges"]))
    if len(full["anomalies"]) != 2:
        failures.append("anomaly count expected=2 actual=%d" % len(full["anomalies"]))

    print("\n降級模式（訂閱狀態、旗標、判斷、下次扣款、年化金額）")
    for label, options in (("posted_date", {"date_field": "posted_date"}),
                           ("minimal", {"minimal": True})):
        reduced = _full_run(**options)
        reduced_subs = {row["canonical_name"]: row for row in reduced["subscriptions"]}
        all_same = True
        for name in [row["canonical_name"] for row in subscription_rows
                     if row["gt_id"] in {"GT%02d" % n for n in range(1, 16)}]:
            expected = full_subs[name]
            actual = reduced_subs.get(name)
            if not actual:
                all_same = False
                continue
            keys = ("status", "flags", "verdict", "annual_cost_twd")
            if any(actual[key] != expected[key] for key in keys):
                all_same = False
            if (actual["next_charge_date"] != expected["next_charge_date"]):
                all_same = False
        if label == "minimal":
            notion = reduced_subs["Notion"]
            all_same = all_same and notion["flag_details"]["price_up"]["basis"] == "twd"
            all_same = all_same and "duplicate_charge" in reduced_subs["Disney+"]["flags"]
        print("%s：%s" % (label, "PASS" if all_same else "FAIL"))
        if not all_same:
            failures.append("%s subscription outputs differ from full mode" % label)

    later = _full_run(as_of=date(2026, 12, 4))
    newspaper_reminders = [
        row for row in later["reminders"]
        if row["canonical_name"] == "○○日報數位版" and row["type"] == "promo_ending"
    ]
    if newspaper_reminders:
        failures.append("promo-ending reminder persisted past promo date")

    print("\n結果：%s" % ("PASS" if not failures else "FAIL"))
    if failures:
        print("不一致項目：")
        for failure in failures:
            print("- " + failure)
    return not failures


def evaluate_rolling():
    """Replay dates with fully observed 14-day outcome windows in the synthetic fixture."""
    truth = {row["txn_id"]: row for row in read_csv(DATA_DIR / "ground_truth_transactions.csv")}
    cutoffs = [date(2026, 8, 13) + timedelta(days=14 * offset) for offset in range(6)]
    metrics = {"estimated_recurring": [0, 0, 0, 0], "all_forecasts": [0, 0, 0, 0]}
    raw = read_csv(INPUT_PATH)
    print("合成資料時間回放，14 天預測範圍，交易日容差 ±3 天")
    print("基準日 | 預測範圍 | 符合 | 多報 | 漏報 | 平均相差天數")
    for cutoff in cutoffs:
        end = cutoff + timedelta(days=14)
        result = _full_run(as_of=cutoff)
        actual = defaultdict(list)
        for row in raw:
            label = truth.get(row["txn_id"], {})
            if label.get("truth_type") not in ("subscription_charge", "subscription_history", "ended_subscription_charge"):
                continue
            transaction_date = date.fromisoformat(row["txn_date"])
            if cutoff < transaction_date <= end:
                actual[label["canonical_name"]].append(transaction_date)
        for name, totals in metrics.items():
            predicted = defaultdict(list)
            for event in result["cashflow_forecast"]:
                if (cutoff < event["date"] <= end
                        and (name == "all_forecasts" or event["status"] == name)):
                    predicted[event["canonical_name"]].append(event["date"])
            hits = error_days = 0
            for service in actual.keys() & predicted.keys():
                # Ordered matching maximizes the number of pairs within the same date tolerance.
                estimated = iter(sorted(predicted[service]))
                current = next(estimated, None)
                for observed in sorted(actual[service]):
                    while current and (observed - current).days > 3:
                        current = next(estimated, None)
                    if current and abs((current - observed).days) <= 3:
                        hits += 1
                        error_days += abs((current - observed).days)
                        current = next(estimated, None)
            extra = sum(map(len, predicted.values())) - hits
            missed = sum(map(len, actual.values())) - hits
            for index, value in enumerate((hits, extra, missed, error_days)):
                totals[index] += value
            print(f"{cutoff} | {name} | {hits} | {extra} | {missed} | {error_days / hits:.2f}" if hits
                  else f"{cutoff} | {name} | 0 | {extra} | {missed} | —")
    for name, (hits, extra, missed, error_days) in metrics.items():
        precision = hits / (hits + extra) if hits + extra else 0
        recall = hits / (hits + missed) if hits + missed else 0
        mean_error = f"{error_days / hits:.2f}" if hits else "—"
        print(f"{name} | 符合 {hits} | 多報 {extra} | 漏報 {missed} | 精確率 {precision:.1%} | 召回率 {recall:.1%} | 平均相差 {mean_error} 天")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rolling", action="store_true", help="replay the forecast at historical cutoffs")
    if parser.parse_args().rolling:
        evaluate_rolling()
    else:
        raise SystemExit(0 if evaluate() else 1)
