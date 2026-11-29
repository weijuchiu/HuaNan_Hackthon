"""Neutral date-cycle detection."""

import statistics

from engine import config
from engine.datefn import fit_calendar_schedule


def _date(value):
    return value.date() if hasattr(value, "date") and hasattr(value, "hour") else value


def _valid_charges(transactions):
    return sorted(
        [
            row for row in transactions
            if not row.get("is_refund", False)
            and row.get("amount_twd", 0) > config.MIN_CHARGE_AMOUNT
            and not row.get("is_duplicate", False)
        ],
        key=lambda row: (_date(row["date"]), row["txn_id"]),
    )


def analyze_cycle(transactions):
    zero_ids = sorted(
        row["txn_id"] for row in transactions
        if not row.get("is_refund", False)
        and row.get("amount_twd", 0) == config.ZERO_AMOUNT
    )
    charges = _valid_charges(transactions)
    intervals = [
        (_date(charges[index]["date"]) - _date(charges[index - 1]["date"])).days
        for index in range(1, len(charges))
    ]

    result = {
        "type": "unknown",
        "intervals_days": intervals,
        "n_intervals": len(intervals),
        "fit_count": 0,
        "all_fit": False,
        "low_sample": len(charges) == config.CYCLE_LOW_SAMPLE_CHARGES,
        "max_day_dev": None,
        "zero_amount_txn_ids": zero_ids,
    }
    if not charges:
        result["reason"] = "no_charge"
        return result
    if len(charges) < config.CYCLE_MIN_CHARGES:
        result["reason"] = "single_charge"
        return result

    interval_types = []
    for interval in intervals:
        found = next((
            cycle for cycle, bounds in config.CYCLE_RANGES.items()
            if bounds[0] <= interval <= bounds[1]
        ), "none")
        interval_types.append(found)
    counts = {
        cycle: interval_types.count(cycle)
        for cycle in config.CYCLE_RANGES
    }
    best_count = max(counts.values())
    dates = [_date(row["date"]) for row in charges]
    if best_count == 0:
        if len(dates) >= 3:
            for cycle_type in config.CYCLE_RANGES:
                schedule = fit_calendar_schedule(dates, cycle_type, config.DAY_DEVIATION_MAX)
                if schedule and schedule["missed_periods"] < len(dates) - 1:
                    result.update(type=cycle_type, fit_count=len(intervals), all_fit=True, calendar_schedule=schedule)
                    return result
        result["type"] = "irregular"
        result["fit_count"] = 0
        result["all_fit"] = False
        return result

    selected = next(cycle for cycle in config.CYCLE_RANGES if counts[cycle] == best_count)
    result["type"] = selected
    result["fit_count"] = best_count
    result["all_fit"] = best_count == len(intervals)
    schedule = None
    if len(dates) >= 3:
        schedule = fit_calendar_schedule(dates, selected, config.DAY_DEVIATION_MAX)
        if schedule:
            result["calendar_schedule"] = schedule
            if schedule["missed_periods"] and schedule["missed_periods"] < len(dates) - 1:
                result.update(all_fit=True, fit_count=len(intervals))

    if selected == "monthly":
        days = [_date(row["date"]).day for row in charges]
        median_day = statistics.median(days)
        deviations = []
        for day in days:
            difference = abs(day - median_day)
            deviations.append(min(difference, 30 - difference))
        result["max_day_dev"] = max(deviations)
        calendar_explains_drift = schedule and (schedule["adjust_weekend"] or schedule["missed_periods"])
        if result["max_day_dev"] > config.DAY_DEVIATION_MAX and not calendar_explains_drift:
            result["all_fit"] = False
            result["reason"] = "day_drift"
    return result
