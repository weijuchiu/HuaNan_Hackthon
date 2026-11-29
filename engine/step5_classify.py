"""Confidence scoring and subscription/fixed-expense classification."""

from collections import Counter, defaultdict
from datetime import date

from engine import config as default_config
from engine.step3_cycle import analyze_cycle


def _as_date(value):
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _channel_score(group, cfg):
    channels = group.get("channels") or {}
    if not channels:
        counts = Counter(
            row.get("channel") or "unknown" for row in group.get("charges", [])
        )
    else:
        counts = Counter(channels)
    if not counts:
        return "unknown", cfg.CHANNEL_SCORE["unknown"]
    channel = min(
        counts,
        key=lambda item: (-counts[item], -cfg.CHANNEL_SCORE.get(item, cfg.CHANNEL_SCORE["unknown"]), item),
    )
    return channel, cfg.CHANNEL_SCORE.get(channel, cfg.CHANNEL_SCORE["unknown"])


def _trial_bonus(group, cfg):
    charges = group.get("charges", [])
    zero_rows = group.get("zero_amount", [])
    if not charges or not zero_rows:
        return 0
    first_charge = min(_as_date(row["date"]) for row in charges)
    for row in zero_rows:
        zero_date = _as_date(row["date"])
        days = (first_charge - zero_date).days
        if 0 <= days <= cfg.TRIAL_WINDOW_DAYS:
            return cfg.TRIAL_BONUS
    return 0


def _class_for_score(score, cfg):
    if score >= cfg.SCORE_ACTIVE_MIN:
        return "active"
    if score >= cfg.SCORE_SUSPECTED_MIN:
        return "suspected"
    return "not_subscription"


def classify_score(score, cfg=default_config):
    return _class_for_score(score, cfg)


def classify(group, cfg=default_config):
    """Score one group without mutating it."""
    n_charges = int(group.get("n_charges", len(group.get("charges", []))))
    cycle = group.get("cycle", {})
    cycle_type = cycle.get("type", "unknown")
    stability = group.get("amount", {}).get("stability", "single")
    hint = group.get("is_subscription_hint")

    occurrence = 0
    if cycle_type in ("quarterly", "yearly"):
        if n_charges >= 2:
            occurrence = cfg.OCCURRENCE_SCORE["quarterly_yearly"]["two_or_more"]
        elif n_charges == 1:
            occurrence = cfg.OCCURRENCE_SCORE["quarterly_yearly"]["one"]
    else:
        rules = cfg.OCCURRENCE_SCORE["other"]
        if n_charges >= 3:
            occurrence = rules["three_or_more"]
        elif n_charges == 2:
            occurrence = rules["two"]
        elif n_charges == 1:
            occurrence = rules["one"]

    interval_count = int(cycle.get("n_intervals", len(cycle.get("intervals_days", []))))
    fit_count = int(cycle.get("fit_count", 0))
    all_fit = bool(cycle.get("all_fit", False))
    if interval_count >= 1 and all_fit:
        regularity = cfg.REGULARITY_SCORE["all_fit"]
    elif cycle.get("reason") == "day_drift":
        regularity = cfg.REGULARITY_SCORE["day_drift"]
    elif interval_count >= 2 and fit_count == interval_count - 1:
        regularity = cfg.REGULARITY_SCORE["partial_fit"]
    else:
        regularity = cfg.REGULARITY_SCORE["none"]

    event_classes = [
        event.get("class") for event in group.get("amount", {}).get("events", [])
    ]
    if stability == "small_fluctuation" or (
        event_classes and all(item == "small_fluctuation" for item in event_classes)
    ):
        stability_score = cfg.STABILITY_SCORE["stable"]
    else:
        stability_score = cfg.STABILITY_SCORE.get(stability, 0)
    prior = cfg.PRIOR_SCORE.get(hint, cfg.PRIOR_SCORE[None])
    channel, channel_score = _channel_score(group, cfg)
    trial_bonus = _trial_bonus(group, cfg) if n_charges else 0

    raw_score = min(
        100,
        occurrence + regularity + stability_score + prior + channel_score + trial_bonus,
    )
    cap_applied = None
    if hint is False:
        cap_applied = "hint_false"
    elif cycle_type == "irregular" and n_charges > 0:
        cap_applied = "irregular"
    score = min(raw_score, cfg.CAP_SCORE) if cap_applied else raw_score
    if n_charges == 0:
        score = 0
        cap_applied = None
    subscription_class = _class_for_score(score, cfg)
    user_feedback = group.get("user_feedback")
    evidence_ids = list(
        group.get("charge_txn_ids") or group.get("txn_ids", [])
    )[:cfg.MAX_EVIDENCE_TXN_IDS]
    if user_feedback and user_feedback.get("action") == "not_subscription":
        return {
            "score": 0,
            "class": "not_subscription",
            "kind": "other",
            "actionability": "none",
            "classification_type": "user_feedback",
            "confidence": 1.0,
            "evidence_txn_ids": evidence_ids,
            "rules_used": ["user_feedback:not_subscription"],
            "score_breakdown": {
                "occurrence": {"score": 0, "n_charges": n_charges, "cycle_type": cycle_type},
                "regularity": {"score": 0, "n_intervals": interval_count, "fit_count": fit_count},
                "stability": {"score": 0, "stability": stability},
                "prior": {"score": 0, "is_subscription_hint": False},
                "channel": {"score": 0, "channel": None},
                "trial_bonus": 0,
                "cap_applied": None,
                "raw_score": 0,
            },
        }

    regular_intervals = all_fit or (
        cycle.get("reason") == "day_drift"
        and fit_count == interval_count
        and interval_count > 0
    )
    charges = group.get("charges", [])
    has_processor_signal = any(row.get("recurring_indicator") is True for row in charges)
    daily_category_count = sum(str(row.get("merchant_code") or "").strip() in cfg.DAILY_SPEND_MCCS for row in charges)
    daily_purchase = (
        group.get("alias_source") == "unresolved" and not has_processor_signal and not group.get("subscription_ref")
        and daily_category_count >= 2 and daily_category_count * 2 > len(charges)
    )
    same_account = True
    charges_by_account = defaultdict(list)
    if group.get("alias_source") == "unresolved":
        for row in charges:
            charges_by_account[(row.get("source_id"), row.get("account_id"))].append(row)
        if len(charges_by_account) > 1:
            same_account = any(len(rows) >= 3 and analyze_cycle(rows)["all_fit"] for rows in charges_by_account.values())
    unknown_recurring = (
        group.get("alias_source") == "unresolved"
        and n_charges >= 3
        and cycle_type in ("monthly", "quarterly", "yearly")
        and regular_intervals
        and same_account and not daily_purchase
        and stability in ("stable", "small_fluctuation")
    )
    if daily_purchase or (group.get("alias_source") == "unresolved" and not same_account and not has_processor_signal):
        cap_applied = "daily_purchase" if daily_purchase else "mixed_account_recurrence"
        score = min(score, cfg.CAP_SCORE)
        subscription_class = "not_subscription"
    elif group.get("alias_source") == "unresolved" and has_processor_signal and n_charges:
        score = max(score, cfg.SCORE_SUSPECTED_MIN)
        subscription_class = "suspected"
    elif unknown_recurring:
        subscription_class = "suspected"
    elif group.get("alias_source") == "unresolved" and subscription_class == "active":
        subscription_class = "suspected"
        score = cfg.SCORE_ACTIVE_MIN - 1
    category = group.get("category", "unknown")
    if subscription_class == "not_subscription":
        kind = "fixed_expense" if category in cfg.FIXED_EXPENSE_CATEGORIES else "other"
        actionability = "none"
    else:
        kind = "subscription"
        actionability = next(
            (level for level, categories in cfg.ACTIONABILITY.items() if category in categories),
            "full" if category == "unknown" else "full",
        )

    knowledge_match = group.get("knowledge_match")
    if unknown_recurring:
        classification_type = "unknown_recurring"
        confidence = min(
            0.92,
            0.55
            + 0.15 * float(regular_intervals)
            + 0.15 * float(stability in ("stable", "small_fluctuation"))
            + 0.12 * min(1.0, n_charges / 5),
        )
    elif user_feedback and user_feedback.get("action") == "service":
        classification_type = "user_feedback"
        confidence = 1.0
    elif knowledge_match:
        classification_type = "catalog_match"
        confidence = knowledge_match["confidence"]
    elif group.get("alias_source") not in ("unresolved", None):
        classification_type = "merchant_alias"
        confidence = 0.95 if hint is True else 0.85
    else:
        classification_type = "rule_based"
        confidence = min(0.79, round(score / 100, 3))

    rules_used = [
        "cycle:" + str(cycle_type),
        "amount:" + str(stability),
        "source:" + str(group.get("alias_source") or "unknown"),
    ]
    if knowledge_match:
        rules_used.extend(knowledge_match.get("rules_used", []))
    if unknown_recurring:
        rules_used.append("unknown_recurring:3_or_more_stable_charges")
    if has_processor_signal:
        rules_used.append("payment_metadata:recurring_indicator")
    if user_feedback:
        rules_used.append("user_feedback:" + str(user_feedback.get("action")))

    return {
        "score": score,
        "class": subscription_class,
        "kind": kind,
        "actionability": actionability,
        "classification_type": classification_type,
        "confidence": round(confidence, 3),
        "evidence_txn_ids": evidence_ids,
        "rules_used": rules_used,
        "payment_indicators": ["recurring_indicator"] if has_processor_signal else [],
        "score_breakdown": {
            "occurrence": {"score": occurrence, "n_charges": n_charges, "cycle_type": cycle_type},
            "regularity": {
                "score": regularity, "n_intervals": interval_count,
                "fit_count": fit_count, "all_fit": all_fit,
                "reason": cycle.get("reason"),
            },
            "stability": {"score": stability_score, "stability": stability},
            "prior": {"score": prior, "is_subscription_hint": hint},
            "channel": {"score": channel_score, "channel": channel},
            "trial_bonus": trial_bonus,
            "cap_applied": cap_applied,
            "raw_score": raw_score,
        },
    }
