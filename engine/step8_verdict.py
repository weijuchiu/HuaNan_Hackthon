"""Verdicts, evidence reasons, savings summaries, and what-if calculations."""

from datetime import date, timedelta
from decimal import Decimal
from itertools import combinations

from engine import config as default_config
from engine.templates import explain


def apply_verdicts(subscriptions, overlap_rules=None, cfg=default_config, *, assume_equivalent=True, preferences=None):
    overlap_rules = overlap_rules or []
    if preferences is None:
        preferences = {}
    if not isinstance(preferences, dict):
        raise ValueError("subscription_preferences 必須為物件。")
    required = preferences.get("required_services", [])
    approved = preferences.get("equivalent_groups", [])
    for values in (required, approved):
        if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
            raise ValueError("訂閱偏好的服務及重疊群組必須為名稱清單。")
    required = {value.strip().casefold() for value in required}
    approved = set(approved)
    results = [dict(row) for row in subscriptions]
    overlap_groups = {}
    for row in results:
        detail = row.get("flag_details", {}).get("overlap")
        if detail:
            key = detail.get("group_id", detail.get("group_name"))
            overlap_groups.setdefault(key, []).append(row)

    for group_id, members in overlap_groups.items():
        mode = members[0]["flag_details"]["overlap"].get("mode", "partial")
        if mode == "rotate" and (assume_equivalent or group_id in approved):
            keeper = min(
                members,
                key=lambda row: (
                    row["canonical_name"].casefold() not in required,
                    (row.get("annual_cost_twd") if row.get("annual_cost_twd") is not None else float("inf"))
                    if group_id in approved else -float(row.get("last_amount_twd") or 0),
                    row["canonical_name"],
                ),
            )
            for row in members:
                row["overlap_role"] = "keeper" if row is keeper else "candidate"
        else:
            for row in members:
                row["overlap_role"] = "partial"

    for row in results:
        row.setdefault("overlap_role", "none")
        row.setdefault("flags", [])
        row.setdefault("flag_details", {})
        evidence_map = row.get("evidence_txn_ids", {})
        if isinstance(evidence_map, list):
            evidence_map = {"all": evidence_map}

        if row.get("status") == "ended":
            row["verdict"] = None
            row["reasons"] = []
            row["explanation"] = ""
            row["savings_tier"] = "none"
            row["est_annual_saving_twd"] = 0
            row["annual_increase_twd"] = 0
            continue

        reasons = []
        for code in row["flags"]:
            severity = cfg.FLAG_SEVERITY.get(code, "low")
            details = row["flag_details"].get(code, {})
            evidence = evidence_map.get(code, [])
            reason = {
                "code": code,
                "severity": severity,
                "params": details,
                "evidence_txn_ids": list(evidence),
            }
            if code == "overlap" and row["overlap_role"] == "keeper":
                reason["note"] = "keeper"
            reasons.append(reason)
        if not reasons:
            reasons.append({
                "code": "no_flags",
                "severity": "low",
                "params": {},
                "evidence_txn_ids": [],
            })

        candidate_verdict = "keep"
        verdict_flags = [
            code for code in row["flags"] if code in cfg.FLAG_VERDICT
        ]
        if verdict_flags:
            candidate_verdict = max(
                (cfg.FLAG_VERDICT[code] for code in verdict_flags),
                key=lambda item: {"keep": 0, "review": 1, "cancel": 2}[item],
            )
        overlap = row.get("flag_details", {}).get("overlap")
        if overlap:
            if row["overlap_role"] == "partial":
                candidate_verdict = "review"
            elif row["overlap_role"] == "candidate" and candidate_verdict != "cancel":
                candidate_verdict = "review"
            elif row["overlap_role"] == "keeper":
                other_medium = any(
                    code not in ("overlap", "duplicate_charge")
                    and cfg.FLAG_SEVERITY.get(code) == "medium"
                    for code in row["flags"]
                )
                if not other_medium and candidate_verdict == "review":
                    candidate_verdict = "keep"

        user_required = row.get("canonical_name", "").casefold() in required
        row["user_required"] = user_required
        if row.get("actionability") == "protected" or user_required:
            verdict = "keep"
        elif row.get("actionability") == "limited" or row.get("status") == "suspected":
            verdict = "review" if candidate_verdict == "cancel" else candidate_verdict
        else:
            verdict = candidate_verdict

        row["verdict"] = verdict
        row["reasons"] = reasons
        row["explanation"] = explain(row)

        if (
            row.get("status") == "active"
            and not user_required and row.get("actionability") == "full"
            and (verdict == "cancel" or row["overlap_role"] == "candidate")
        ):
            tier = "conservative"
        elif row.get("status") == "active" and not user_required and "low_usage_unknown" in row["flags"]:
            tier = "needs_confirmation"
        else:
            tier = "none"
        row["savings_tier"] = tier
        row["est_annual_saving_twd"] = (
            row.get("annual_cost_twd") or 0 if tier != "none" else 0
        )
        row["annual_increase_twd"] = sum(
            row.get("flag_details", {}).get(code, {}).get("annual_impact_twd") or 0
            for code in ("price_up", "promo_ending")
        )
    return results


def summarize_savings(subscriptions):
    conservative = [
        row for row in subscriptions if row.get("savings_tier") == "conservative"
    ]
    confirmation = [
        row for row in subscriptions if row.get("savings_tier") == "needs_confirmation"
    ]
    increases = [
        row for row in subscriptions if row.get("annual_increase_twd", 0)
    ]
    conservative_total = sum(row.get("est_annual_saving_twd", 0) for row in conservative)
    confirmation_total = sum(row.get("est_annual_saving_twd", 0) for row in confirmation)
    increase_total = sum(row.get("annual_increase_twd", 0) for row in increases)
    return {
        "conservative_annual_twd": conservative_total,
        "conservative_monthly_twd": round(conservative_total / 12),
        "conservative_items": [
            {"sub_id": row["sub_id"], "canonical_name": row["canonical_name"],
             "annual_saving_twd": row["est_annual_saving_twd"]}
            for row in conservative
        ],
        "needs_confirmation_annual_twd": confirmation_total,
        "needs_confirmation_items": [
            {"sub_id": row["sub_id"], "canonical_name": row["canonical_name"],
             "annual_saving_twd": row["est_annual_saving_twd"]}
            for row in confirmation
        ],
        "full_annual_twd": conservative_total + confirmation_total,
        "full_monthly_twd": round((conservative_total + confirmation_total) / 12),
        "annual_increase_total_twd": increase_total,
        "annual_increase_items": [
            {"sub_id": row["sub_id"], "canonical_name": row["canonical_name"],
             "annual_increase_twd": row["annual_increase_twd"]}
            for row in increases
        ],
    }


def simulate_savings(result, cancel_sub_ids):
    subscriptions = result.get("subscriptions", [])
    by_id = {row["sub_id"]: row for row in subscriptions}
    included = []
    excluded = []
    errors = []
    annual = 0
    seen = set()
    for sub_id in cancel_sub_ids:
        if sub_id in seen:
            continue
        seen.add(sub_id)
        row = by_id.get(sub_id)
        if row is None:
            errors.append({"sub_id": sub_id, "code": "UNKNOWN_SUB"})
        elif row.get("status") == "ended":
            excluded.append({"sub_id": sub_id, "reason": "ended"})
        elif row.get("actionability") == "protected":
            excluded.append({"sub_id": sub_id, "reason": "protected"})
        else:
            amount = row.get("annual_cost_twd") or 0
            annual += amount
            included.append({"sub_id": sub_id, "annual_cost_twd": amount})
    return {
        "annual_saving_twd": annual,
        "monthly_saving_twd": round(annual / 12),
        "included": included,
        "excluded": excluded,
        "errors": errors,
        "data_as_of": result.get("data_as_of"),
    }


def suggest_for_target(result, target_monthly_twd):
    subscriptions = result.get("subscriptions", [])
    conservative = sorted(
        [row for row in subscriptions if row.get("savings_tier") == "conservative"],
        key=lambda row: (-row.get("annual_cost_twd", 0), row.get("canonical_name", "")),
    )
    confirmation = sorted(
        [row for row in subscriptions if row.get("savings_tier") == "needs_confirmation"],
        key=lambda row: (-row.get("annual_cost_twd", 0), row.get("canonical_name", "")),
    )
    conservative_annual = sum(row.get("annual_cost_twd", 0) for row in conservative)
    conservative_monthly = round(conservative_annual / 12)
    selected = []
    total_annual = 0
    for row in conservative + confirmation:
        if round(total_annual / 12) >= target_monthly_twd:
            break
        selected.append(row)
        total_annual += row.get("annual_cost_twd", 0)
    total_monthly = round(total_annual / 12)
    available_annual = sum(row.get("annual_cost_twd", 0) for row in conservative + confirmation)
    available_monthly = round(available_annual / 12)
    return {
        "reached": total_monthly >= target_monthly_twd,
        "selected": [row["sub_id"] for row in selected],
        "conservative_monthly_twd": conservative_monthly,
        "total_monthly_twd": total_monthly,
        "requires_confirmation": [
            row["sub_id"] for row in selected
            if row.get("savings_tier") == "needs_confirmation"
        ],
        "shortfall_after_conservative_twd": max(0, target_monthly_twd - conservative_monthly),
        "shortfall_twd": max(0, target_monthly_twd - available_monthly),
    }


def plan_period_savings(result, options, as_of):
    """Minimize the number of changes for a dated saving target."""
    if not isinstance(options, dict):
        raise ValueError("savings_plan 必須為物件。")
    amount = options.get("target_twd")
    if type(amount) not in (int, float) or not Decimal(str(amount)).is_finite() or amount < 0:
        raise ValueError("savings_plan.target_twd 必須為非負金額。")
    try:
        deadline = date.fromisoformat(options.get("deadline"))
        cutoffs = options.get("cancel_by", {})
        if not isinstance(cutoffs, dict):
            raise ValueError
        cutoffs = {key: date.fromisoformat(value) for key, value in cutoffs.items()}
    except (ValueError, TypeError) as error:
        raise ValueError("savings_plan 的期限須為 YYYY-MM-DD。") from error
    if not as_of <= deadline <= as_of + timedelta(days=default_config.UPCOMING_DEFAULT_DAYS):
        raise ValueError("省錢期限須在分析基準日至未來 30 天內。")
    costs = {}
    for charge in result["cashflow_forecast"]:
        if charge["date"] <= deadline and charge["status"] == "estimated_recurring":
            sub_id = charge["sub_id"]
            costs[sub_id] = costs.get(sub_id, Decimal(0)) + Decimal(str(charge["expected_amount_twd"]))
    candidates = []
    for sub in result["subscriptions"]:
        sub_id = sub["sub_id"]
        cutoff = cutoffs.get(sub_id, cutoffs.get(sub["stable_sub_id"]))
        if (sub["savings_tier"] in ("conservative", "needs_confirmation") and sub_id in costs
                and (cutoff is None or cutoff >= as_of)):
            confirmation = cutoff is None or sub["savings_tier"] == "needs_confirmation"
            candidates.append((sub_id, costs[sub_id], confirmation))
    target = Decimal(str(amount))
    available = sum(row[1] for row in candidates)
    approximate = len(candidates) > 16
    selected = ()
    if 0 < target <= available:
        if approximate:
            for row in sorted(candidates, key=lambda item: (-item[1], item[2], item[0])):
                selected += (row,)
                if sum(item[1] for item in selected) >= target:
                    break
        else:
            for count in range(1, len(candidates) + 1):
                feasible = (combo for combo in combinations(candidates, count) if sum(item[1] for item in combo) >= target)
                selected = min(feasible, key=lambda combo: (sum(item[2] for item in combo),
                               sum(item[1] for item in combo), tuple(item[0] for item in combo)), default=())
                if selected:
                    break
    return {"deadline": deadline, "reached": available >= target, "approximate": approximate,
            "available_twd": float(available), "selected": [item[0] for item in selected],
            "requires_confirmation": [item[0] for item in selected if item[2]],
            "potential_saving_twd": float(sum(item[1] for item in selected)),
            "shortfall_twd": float(max(0, target - available))}
