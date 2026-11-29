"""Charge amount stability and price-change analysis."""

import statistics
from decimal import Decimal

from engine import config
from engine.step3_cycle import _date


def _charges(transactions):
    return sorted(
        [
            row for row in transactions
            if not row.get("is_refund", False)
            and row.get("amount_twd", 0) > config.MIN_CHARGE_AMOUNT
            and not row.get("is_duplicate", False)
        ],
        key=lambda row: (_date(row["date"]), row["txn_id"]),
    )


def _basis(rows):
    if not rows:
        return "twd"
    currencies = [row.get("orig_currency") for row in rows]
    original_amounts = [row.get("orig_amount") for row in rows]
    if (
        all(currency not in (None, "") for currency in currencies)
        and len(set(currencies)) == 1
        and all(value is not None and value > 0 for value in original_amounts)
    ):
        return "orig"
    return "twd"


def _amount_for(row, basis):
    field = "orig_amount" if basis == "orig" else "amount_twd"
    return Decimal(row.get(field + "_exact") or str(row[field]))


def _classify(pct):
    magnitude = abs(pct)
    if magnitude <= config.AMOUNT_STABLE_MAX:
        return "stable"
    if magnitude <= config.AMOUNT_CHANGE_MIN:
        return "small_fluctuation"
    if pct > 0:
        return "price_up"
    return "price_down"


def analyze_amount(transactions, cycle_type):
    rows = _charges(transactions)
    basis = _basis(rows)
    events = []
    for previous, current in zip(rows, rows[1:]):
        previous_value = _amount_for(previous, basis)
        current_value = _amount_for(current, basis)
        pct = float((current_value - previous_value) / previous_value)
        twd_delta = _amount_for(current, "twd") - _amount_for(previous, "twd")
        price_effect = (current_value - previous_value) * _amount_for(previous, "twd") / previous_value if basis == "orig" else None
        events.append({
            "from_txn": previous["txn_id"],
            "to_txn": current["txn_id"],
            "pct": pct,
            "basis": basis,
            "class": _classify(pct),
            "twd_delta": float(twd_delta),
            "original_price_effect_twd": float(price_effect) if price_effect is not None else None,
            "exchange_effect_twd": float(twd_delta - price_effect) if price_effect is not None else None,
        })

    if len(rows) < config.AMOUNT_MIN_CHARGES:
        stability = "single"
    else:
        price_events = [event for event in events if event["class"] in ("price_up", "price_down")]
        if not price_events:
            stability = "stable"
        elif len(price_events) == 1:
            stability = "price_change"
        else:
            stability = "unstable"

    latest_change = None
    should_compute_latest = (
        len(rows) >= config.LATEST_CHANGE_MIN_CHARGES
        or (
            len(rows) == config.LATEST_CHANGE_TWO_CHARGE_MINIMUM
            and bool(events)
            and events[-1]["class"] in ("price_up", "price_down")
        )
    )
    if should_compute_latest:
        prior_values = [_amount_for(row, basis) for row in rows[:-1]]
        prior_median = statistics.median(prior_values)
        latest_value = _amount_for(rows[-1], basis)
        pct = float((latest_value - prior_median) / prior_median)
        twd_prior_median = statistics.median(_amount_for(row, "twd") for row in rows[:-1])
        annual_multiplier = config.ANNUAL_MULTIPLIER.get(cycle_type)
        annual_impact = None
        if annual_multiplier is not None:
            annual_impact = round((_amount_for(rows[-1], "twd") - twd_prior_median) * annual_multiplier)
        direction = "up" if pct > 0 else "down" if pct < 0 else "none"
        latest_change = {
            "pct": pct,
            "basis": basis,
            "direction": direction,
            "annual_impact_twd": annual_impact,
            "prior_mad": float(statistics.median(abs(value - prior_median) for value in prior_values)),
            "evidence_strength": "one_observation_at_new_price",
        }
        if len(rows) >= 4:
            base = statistics.median(prior_values[:-1])
            penultimate = prior_values[-1]
            if (abs((latest_value - penultimate) / penultimate) <= Decimal(str(config.AMOUNT_STABLE_MAX))
                    and abs((penultimate - base) / base) > Decimal(str(config.AMOUNT_CHANGE_MIN))):
                original_twd = statistics.median(_amount_for(row, "twd") for row in rows[:-2])
                current_twd = _amount_for(rows[-1], "twd")
                latest_change.update(
                    evidence_strength="repeated_new_price",
                    pct=float((latest_value - base) / base),
                    direction="up" if penultimate > base else "down",
                    annual_impact_twd=round((current_twd - original_twd) * annual_multiplier)
                    if annual_multiplier is not None else None,
                )

    twd_values = [row["amount_twd"] for row in rows]
    amount = {
        "stability": stability,
        "basis": basis,
        "events": events,
        "latest_change": latest_change,
        "median_twd": statistics.median(twd_values) if twd_values else None,
        "first_twd": twd_values[0] if twd_values else None,
        "last_twd": twd_values[-1] if twd_values else None,
        "min_twd": min(twd_values) if twd_values else None,
        "max_twd": max(twd_values) if twd_values else None,
    }
    return amount
