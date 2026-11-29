"""Evidence-backed event flag detection."""

from datetime import date
from datetime import timedelta
import statistics

from engine import config as default_config


def _date(value):
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def _bounded(ids, cfg):
    return sorted(set(ids))[:cfg.MAX_EVIDENCE_TXN_IDS]


def _is_active(subscription):
    return subscription.get("status") == "active"


def _detail(subscription, code, details, evidence, cfg):
    subscription.setdefault("flags", [])
    subscription.setdefault("flag_details", {})
    if code not in subscription["flags"]:
        subscription["flags"].append(code)
    subscription["flag_details"][code] = details
    subscription.setdefault("evidence_txn_ids", {})
    subscription["evidence_txn_ids"][code] = _bounded(evidence, cfg)


def calculate_flags(group, subscription, subscriptions, groups, rules, as_of, cfg=default_config):
    """Calculate flags for a single prepared subscription."""
    result = dict(subscription)
    result["flags"] = list(result.get("flags", []))
    result["flag_details"] = dict(result.get("flag_details", {}))
    result["evidence_txn_ids"] = dict(result.get("evidence_txn_ids", {}))
    if result.get("status") not in ("active", "suspected"):
        result["flags"] = []
        result["flag_details"] = {}
        result["evidence_txn_ids"] = {}
        return result

    charges = group.get("charges", [])
    zero_amount = group.get("zero_amount", [])
    amount = group.get("amount", {})
    latest = amount.get("latest_change") or {}
    events = amount.get("events", [])
    repeated = latest.get("evidence_strength") == "repeated_new_price"
    change_event = events[-2] if repeated else events[-1] if events else {}
    if change_event.get("class") == "price_up" and latest.get("direction") == "up":
        previous_twd = [row["amount_twd"] for row in (charges[:-2] if repeated else charges[:-1])]
        median = statistics.median(previous_twd) if previous_twd else 0
        pct_twd = (
            (charges[-1]["amount_twd"] - median) / median if median else 0
        )
        evidence = [change_event.get("from_txn"), change_event.get("to_txn")]
        if repeated:
            evidence.append(charges[-1]["txn_id"])
        _detail(result, "price_up", {
            "pct_basis": latest.get("pct"),
            "basis": latest.get("basis"),
            "pct_twd": pct_twd,
            "previous_median_twd": median,
            "annual_impact_twd": latest.get("annual_impact_twd"),
            "evidence_strength": latest.get("evidence_strength"),
            "txn_id": change_event.get("to_txn"),
            "charge_date": _date(charges[-2 if repeated else -1]["date"]),
            "charged_amount_twd": charges[-2 if repeated else -1]["amount_twd"],
            "twd_delta": change_event.get("twd_delta"),
            "original_price_effect_twd": change_event.get("original_price_effect_twd"),
            "exchange_effect_twd": change_event.get("exchange_effect_twd"),
        }, [item for item in evidence if item], cfg)

    duplicates = group.get("duplicates", [])
    if duplicates:
        details = []
        evidence = []
        for duplicate in duplicates:
            details.append({
                "txn_id": duplicate["txn_id"],
                "duplicate_of": duplicate["duplicate_of"],
                "date": _date(duplicate["date"]),
                "original_date": _date(duplicate["original_date"]),
                "source_id": duplicate.get("source_id"),
                "original_source_id": duplicate.get("original_source_id"),
                "amount_twd": duplicate["amount_twd"],
            })
            evidence.extend([duplicate["txn_id"], duplicate["duplicate_of"]])
        _detail(result, "duplicate_charge", {"duplicates": details}, evidence, cfg)

    all_charges = sorted(
        group.get("all_charges", charges),
        key=lambda row: (_date(row["date"]), row["txn_id"]),
    )
    cross_source_pairs = []
    for index, first in enumerate(all_charges):
        for next_index in range(index + 1, len(all_charges)):
            second = all_charges[next_index]
            if _date(second["date"]) - _date(first["date"]) > timedelta(
                days=cfg.CROSS_SOURCE_DUPLICATE_WINDOW_DAYS
            ):
                break
            if (
                first.get("source_id")
                and second.get("source_id")
                and first["source_id"] != second["source_id"]
                and abs(first["amount_twd"] - second["amount_twd"]) <= (
                    max(first["amount_twd"], second["amount_twd"]) * cfg.CROSS_SOURCE_DUPLICATE_RELATIVE_TOLERANCE
                )
            ):
                cross_source_pairs.append({
                    "txn_ids": [first["txn_id"], second["txn_id"]],
                    "dates": [_date(first["date"]), _date(second["date"])],
                    "amounts_twd": [first["amount_twd"], second["amount_twd"]],
                    "source_ids": [first["source_id"], second["source_id"]],
                })
    if cross_source_pairs:
        cross_source_pairs = cross_source_pairs[:cfg.MAX_EVIDENCE_TXN_IDS // 2]
        _detail(
            result,
            "cross_source_duplicate",
            {
                "window_days": cfg.CROSS_SOURCE_DUPLICATE_WINDOW_DAYS,
                "pairs": cross_source_pairs,
            },
            [txn_id for pair in cross_source_pairs for txn_id in pair["txn_ids"]],
            cfg,
        )

    first_charge = min((_date(row["date"]) for row in charges), default=None)
    trial_found = False
    if first_charge is not None:
        trial_found = any(
            0 <= (first_charge - _date(row["date"])).days <= cfg.TRIAL_WINDOW_DAYS
            for row in zero_amount
        )
    trial_found = trial_found or (
        result.get("status") == "suspected"
        and len(charges) == 1
        and result.get("is_subscription_hint") is True
    )
    if trial_found:
        paid = min(charges, key=lambda row: (_date(row["date"]), row["txn_id"]), default=None)
        _detail(result, "trial_to_paid", {
            "next_charge_date": result.get("next_charge_date"),
            "amount_twd": result.get("last_amount_twd"),
            "txn_id": paid["txn_id"] if paid else None,
            "charge_date": _date(paid["date"]) if paid else None,
            "charged_amount_twd": paid["amount_twd"] if paid else None,
        }, [row["txn_id"] for row in zero_amount] + [row["txn_id"] for row in charges], cfg)

    # Bundled coverage is resolved before overlap membership.
    for rule in rules.get("bundle_rules", []):
        covering = next((
            sub for sub in subscriptions
            if sub.get("canonical_name") == rule.get("covering_service")
        ), None)
        covered = next((
            sub for sub in subscriptions
            if sub.get("canonical_name") == rule.get("covered_service")
        ), None)
        if (
            covered and covered.get("sub_id") == result.get("sub_id")
            and covering and _is_active(covering) and _is_active(covered)
            and (not rule.get("effective_from") or _date(rule["effective_from"]) <= _date(as_of))
            and (not rule.get("valid_through") or _date(as_of) <= _date(rule["valid_through"]))
        ):
            confirmed = rules.get("bundle_terms_confirmed", True)
            _detail(result, "bundle_covered" if confirmed else "bundle_possible", {
                "covering_service": rule["covering_service"],
                "note": rule.get("note", ""),
                "confirmation": "verified_in_input_scope" if confirmed else "needs_user_confirmation",
                "rule_version": rule.get("version") or rules.get("rule_revision"),
            }, (covering.get("classification_evidence_txn_ids", [])[-1:]
                + result.get("classification_evidence_txn_ids", [])[-1:]), cfg)

    catalog = next((
        row for row in rules.get("subscription_catalog", [])
        if row.get("canonical_name") == result.get("canonical_name")
    ), None)
    if catalog and charges and catalog.get("promo_price_twd") not in (None, ""):
        promo_price = float(catalog["promo_price_twd"])
        promo_periods = int(catalog["promo_periods"])
        regular_price = float(catalog["regular_price_twd"])
        promo_start = _date(catalog["promo_start_date"])
        periods_used = sum(
            _date(row["date"]) >= promo_start and row["amount_twd"] == promo_price
            for row in charges
        )
        if (
            promo_price > 0
            and periods_used >= promo_periods
            and charges[-1]["amount_twd"] == promo_price
        ):
            multiplier = cfg.ANNUAL_MULTIPLIER.get(result.get("cycle_type"))
            impact = (regular_price - promo_price) * multiplier if multiplier else 0
            _detail(result, "promo_ending", {
                "promo_price_twd": promo_price,
                "regular_price_twd": regular_price,
                "periods_used": periods_used,
                "annual_impact_twd": round(impact),
                "annual_cost_after_promo_twd": regular_price * multiplier if multiplier else None,
            }, [row["txn_id"] for row in charges if row["amount_twd"] == promo_price], cfg)

    if (
        result.get("cycle_type") == "yearly"
        and result.get("days_until_next") is not None
        and 0 <= result["days_until_next"] <= cfg.ANNUAL_UPCOMING_DAYS
    ):
        _detail(result, "annual_upcoming", {
            "days_until_next": result["days_until_next"],
            "next_charge_date": result.get("next_charge_date"),
            "amount_twd": result.get("last_amount_twd"),
        }, [row["txn_id"] for row in charges[-1:]], cfg)

    signal_rule = rules.get("usage_signal_map", {}).get(result.get("canonical_name"))
    if signal_rule:
        signal_group = next((
            candidate for candidate in groups
            if candidate.get("canonical_name") == signal_rule.get("signal_canonical")
        ), None)
        signal_charges = signal_group.get("charges", []) if signal_group else []
        start = _date(as_of) - timedelta(days=cfg.USAGE_WINDOW_DAYS)
        recent = [
            row for row in signal_charges
            if start <= _date(row["date"]) <= _date(as_of)
        ]
        if not recent and rules.get("usage_coverage_complete", True):
            latest_signal = max(
                (_date(row["date"]) for row in signal_charges), default=None
            )
            _detail(result, "low_usage_strong", {
                "signal_label": signal_rule["label"],
                "window_days": cfg.USAGE_WINDOW_DAYS,
                "last_signal_date": latest_signal,
            }, [row["txn_id"] for row in signal_charges[-cfg.RECENT_SIGNAL_EVIDENCE_COUNT:]], cfg)
        elif not recent:
            _detail(result, "low_usage_unknown", {"reason": "source_coverage_unverified"}, [], cfg)

    if (
        result.get("category") in cfg.UNKNOWN_USAGE_CATEGORIES
        and "low_usage_strong" not in result["flags"]
    ):
        _detail(result, "low_usage_unknown", {}, [row["txn_id"] for row in charges[-1:]], cfg)

    return result


def apply_flags(subscriptions, groups, rules, as_of, cfg=default_config):
    group_by_id = {group["group_id"]: group for group in groups}
    prepared = []
    for subscription in subscriptions:
        group = group_by_id[subscription["group_id"]]
        prepared.append(calculate_flags(
            group, subscription, subscriptions, groups, rules, as_of, cfg
        ))

    # Bundle flags must be established before evaluating overlap membership. A
    # second overlap pass ensures membership does not depend on input ordering.
    for row in prepared:
        if row.get("status") not in ("active", "suspected"):
            continue
        for overlap_rule in rules.get("overlap_groups", []):
            if overlap_rule.get("canonical_name") != row.get("canonical_name"):
                continue
            members = [
                other for other in prepared
                if other.get("canonical_name") in {
                    item["canonical_name"] for item in rules["overlap_groups"]
                    if item.get("group_id") == overlap_rule.get("group_id")
                }
                and other.get("status") == "active"
                and "bundle_covered" not in other.get("flags", [])
            ]
            if len(members) >= 2 and "bundle_covered" not in row.get("flags", []):
                _detail(row, "overlap", {
                    "group_id": overlap_rule["group_id"],
                    "group_name": overlap_rule["group_name"],
                    "mode": overlap_rule.get("mode", "partial"),
                    "members": [{
                        "canonical_name": member["canonical_name"],
                        "last_amount_twd": member.get("last_amount_twd"),
                    } for member in sorted(members, key=lambda item: item["canonical_name"])],
                }, [], cfg)
    for row in prepared:
        row["flags"] = sorted(set(row.get("flags", [])))
    return prepared
