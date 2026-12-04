"""Step 1–9 orchestration and summary construction."""

import hashlib
import statistics
from datetime import date
from pathlib import Path

from engine import config
from engine.pipeline import run_pipeline
from engine.cancellation_difficulty import score_cancellation_paths
from engine.renewal_firewall import analyze_renewal_firewall, apply_confirmed_cancellations
from engine.rules_loader import load_rules, rule_revision
from engine.step5_classify import classify
from engine.step6_lifecycle import lifecycle
from engine.step7_flags import apply_flags
from engine.step8_verdict import apply_verdicts, plan_period_savings, summarize_savings
from engine.step9_reminders import (
    build_anomalies,
    build_cashflow_forecast,
    build_reminders,
    build_upcoming_charges,
)


def _iso(value):
    return value.isoformat() if isinstance(value, date) else value


def _subscription_id(group_id):
    digest = hashlib.sha1(group_id.encode("utf-8")).hexdigest()[:6].upper()
    return "SUB_" + digest


def _subscription_record(group, classification, lifecycle_result):
    return {
        "sub_id": _subscription_id(group["group_id"]),
        "stable_sub_id": "SUB_" + hashlib.sha256(group["group_id"].encode("utf-8")).hexdigest()[:24].upper(),
        "group_id": group["group_id"],
        "canonical_name": group["canonical_name"],
        "category": group["category"],
        "is_subscription_hint": group["is_subscription_hint"],
        "actionability": classification["actionability"],
        "status": lifecycle_result["status"],
        "score": classification["score"],
        "classification_type": classification["classification_type"],
        "confidence": classification["confidence"],
        "merchant_match_score": (group.get("knowledge_match") or {}).get("confidence"),
        "recurrence_evidence": {"charge_count": group["n_charges"], "fitted_intervals": group["cycle"]["fit_count"],
                               "payment_indicators": classification.get("payment_indicators", []),
                               "observed_intervals": group["cycle"]["n_intervals"], "cycle_assumed": lifecycle_result["cycle_assumed"]},
        "classification_evidence_txn_ids": classification["evidence_txn_ids"],
        "rules_used": classification["rules_used"],
        "catalog_candidates": group.get("knowledge_candidates", []),
        "source_ids": group.get("source_ids", []),
        "cross_source": len(group.get("source_ids", [])) > 1,
        "score_breakdown": classification["score_breakdown"],
        "cycle_type": lifecycle_result["cycle_type"],
        "cycle_assumed": lifecycle_result["cycle_assumed"],
        "n_charges": group["n_charges"],
        "last_charge_date": lifecycle_result["last_charge_date"],
        "days_since_last": lifecycle_result["days_since_last"],
        "last_amount_twd": lifecycle_result["last_amount_twd"],
        "typical_amount_twd": lifecycle_result["typical_amount_twd"],
        "annual_cost_twd": lifecycle_result["annual_cost_twd"],
        "next_charge_date": lifecycle_result["next_charge_date"],
        "next_charge_window": lifecycle_result.get("next_charge_window"),
        "target_charge_day": lifecycle_result.get("target_charge_day"),
        "next_nominal_month": lifecycle_result.get("next_nominal_month"),
        "adjust_charge_weekend": lifecycle_result.get("adjust_charge_weekend", False),
        "observation_state": lifecycle_result.get("observation_state", "history_insufficient"),
        "days_until_next": lifecycle_result["days_until_next"],
        "flags": [],
        "flag_details": {},
        "evidence_txn_ids": {},
        "verdict": None,
        "reasons": [],
        "overlap_role": "none",
        "savings_tier": "none",
        "est_annual_saving_twd": 0,
        "annual_increase_twd": 0,
        "explanation": "",
        "accounts": list(group["accounts"]),
        "amount": group["amount"],
        "charges": list(group["charges"]),
        "zero_amount": list(group["zero_amount"]),
        "duplicates": list(group["duplicates"]),
        "channels": dict(group["channels"]),
        "cycle": dict(group["cycle"]),
        "date_field": group["date_field"],
        "kind": classification["kind"],
        "alias_source": group["alias_source"],
        "txn_ids": list(group["txn_ids"]),
    }


def _regular_expenses(groups, debug_by_id):
    items = []
    for group in groups:
        debug = debug_by_id[group["group_id"]]
        if (
            debug["class"] == "not_subscription"
            and group["n_charges"] >= 3
            and group["amount"]["stability"] == "stable"
        ):
            items.append({
                "name": group["canonical_name"],
                "kind": debug["kind"],
                "cycle_type": group["cycle"]["type"],
                "typical_amount_twd": statistics.median(
                    row["amount_twd"] for row in group["charges"]
                ) if group["charges"] else None,
                "cap_applied": debug["score_breakdown"]["cap_applied"],
                "group_id": group["group_id"],
            })
    return sorted(items, key=lambda row: (row["name"], row["group_id"]))


def _overview(subscriptions, as_of, date_field):
    included = [row for row in subscriptions if row["status"] in ("active", "suspected")]
    active = [row for row in subscriptions if row["status"] == "active"]
    annual_total = sum(row.get("annual_cost_twd") or 0 for row in included)
    active_total = sum(row.get("annual_cost_twd") or 0 for row in active)
    by_category = {}
    for row in included:
        category = row["category"]
        by_category[category] = by_category.get(category, 0) + (row.get("annual_cost_twd") or 0)
    return {
        "monthly_total_twd": round(annual_total / 12),
        "annual_total_twd": annual_total,
        "annual_total_active_only_twd": active_total,
        "counts": {
            "active": sum(row["status"] == "active" for row in subscriptions),
            "suspected": sum(row["status"] == "suspected" for row in subscriptions),
            "ended": sum(row["status"] == "ended" for row in subscriptions),
            "subscriptions_total": len(included),
        },
        "by_category": dict(sorted(by_category.items())),
        "data_as_of": as_of,
        "date_field": date_field,
    }


def _knowledge_suggestions(groups):
    suggestions = []
    for group in groups:
        candidates = group.get("knowledge_candidates", [])
        if (
            not candidates
            or (
                group.get("alias_source") not in ("unresolved", "knowledge")
                and not group.get("generic_provider")
            )
        ):
            continue
        suggestions.append({
            "group_id": group["group_id"],
            "merchant_name": group["canonical_name"],
            "cycle_type": group["cycle"]["type"],
            "typical_amount_twd": group["amount"]["median_twd"],
            "source_ids": group["source_ids"],
            "evidence_txn_ids": group["charge_txn_ids"],
            "candidates": candidates,
        })
    return sorted(
        suggestions,
        key=lambda item: (-item["candidates"][0]["confidence"], item["merchant_name"]),
    )


def run_full_pipeline(input_path, alias_path, rules_dir, as_of=None,
                      date_field=None, minimal=False, feedback_rules=None,
                      firewall_options=None, coverage="limited", additional_rules=None, *, per_row_date=False):
    as_of = as_of or config.AS_OF
    if not isinstance(as_of, date):
        as_of = date.fromisoformat(str(as_of))
    rules = load_rules(rules_dir)
    if additional_rules:
        rules["subscription_catalog"].extend(additional_rules["subscription_catalog"])
        rules["overlap_groups"].extend(additional_rules["overlap_groups"])
        rules["cancellation_profiles"].update(additional_rules["cancellation_profiles"])
    groups, annotated, unresolved = run_pipeline(
        input_path,
        alias_path,
        date_field=date_field,
        minimal=minimal,
        catalog=rules["subscription_catalog"],
        feedback_rules=feedback_rules,
        as_of=as_of,
        per_row_date=per_row_date,
    )
    rules["usage_signal_map"] = config.USAGE_SIGNAL_MAP
    example_path = Path(__file__).resolve().parents[1] / "mock_data" / "output" / "transactions_mock.csv"
    example_rules = coverage in ("demo_reference", "full_simulated_scope") or (
        not isinstance(input_path, list) and Path(input_path).resolve() == example_path
    )
    rules["usage_coverage_complete"] = example_rules and as_of == config.AS_OF
    rules["bundle_terms_confirmed"] = example_rules
    revision = rule_revision(rules, alias_path)
    rules["rule_revision"] = revision

    debug_rows = []
    subscriptions = []
    for group in groups:
        classification = classify(group, config)
        debug_rows.append({
            "group_id": group["group_id"],
            "score": classification["score"],
            "class": classification["class"],
            "kind": classification["kind"],
            "classification_type": classification["classification_type"],
            "confidence": classification["confidence"],
            "evidence_txn_ids": classification["evidence_txn_ids"],
            "rules_used": classification["rules_used"],
            "cap_applied": classification["score_breakdown"]["cap_applied"],
            "score_breakdown": classification["score_breakdown"],
        })
        if classification["class"] == "not_subscription":
            continue
        lifecycle_result = lifecycle(group, classification, as_of, config)
        subscription = _subscription_record(group, classification, lifecycle_result)
        subscription["cancellation_difficulty"] = score_cancellation_paths(
            group["canonical_name"], rules["cancellation_profiles"],
            payment_channels=group["channels"], include_simulated=example_rules,
        )
        subscriptions.append(subscription)

    apply_confirmed_cancellations(subscriptions, annotated, as_of, firewall_options)
    subscriptions = apply_flags(subscriptions, groups, rules, as_of, config)
    subscriptions = apply_verdicts(subscriptions, rules["overlap_groups"], config,
                                   assume_equivalent=example_rules,
                                   preferences=(firewall_options or {}).get("subscription_preferences"))
    subscriptions.sort(key=lambda row: (row["canonical_name"], row["sub_id"]))
    debug_by_id = {row["group_id"]: row for row in debug_rows}
    savings = summarize_savings(subscriptions)
    overview = _overview(
        subscriptions,
        as_of.isoformat(),
        date_field or groups[0]["date_field"] if groups else date_field,
    )
    result = {
        "subscriptions": subscriptions,
        "overview": overview,
        "savings": savings,
        "reminders": [],
        "upcoming_charges": [],
        "anomalies": [],
        "knowledge_suggestions": _knowledge_suggestions(groups),
        "regular_expenses": _regular_expenses(groups, debug_by_id),
        "classification_debug": sorted(debug_rows, key=lambda row: row["group_id"]),
        "groups": groups,
        "transactions_annotated": annotated,
        "unresolved_merchants": unresolved,
        "transaction_group_ids": {
            row["txn_id"]: row["group_id"] for row in annotated
        },
        "data_as_of": as_of.isoformat(),
        "rule_revision": revision,
    }
    result["reminders"] = build_reminders(result, as_of, config)
    result["upcoming_charges"] = build_upcoming_charges(result, as_of, config)
    result["cashflow_forecast"] = build_cashflow_forecast(result, as_of, config)
    if firewall_options and "savings_plan" in firewall_options:
        result["savings_plan"] = plan_period_savings(result, firewall_options["savings_plan"], as_of)
    result["anomalies"] = build_anomalies(subscriptions)
    result["renewal_firewall"] = analyze_renewal_firewall(
        result, rules["subscription_catalog"], as_of, firewall_options, coverage,
    )
    return result
