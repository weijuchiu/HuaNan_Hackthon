"""Subscription lifecycle and next-charge estimation."""

import statistics
import calendar
from datetime import date, timedelta

from engine import config as default_config
from engine.datefn import SCHEDULE_MONTHS, add_months, scheduled_day


def _as_date(value):
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _qualifying_trial(group, cfg):
    charges = group.get("charges", [])
    zero_rows = group.get("zero_amount", [])
    if len(charges) != 1 or not zero_rows:
        return False
    first_charge = _as_date(charges[0]["date"])
    return any(
        0 <= (first_charge - _as_date(row["date"])).days <= cfg.TRIAL_WINDOW_DAYS
        for row in zero_rows
    )


def _period_after(last_date, cycle_type, target_day):
    if cycle_type == "monthly":
        month_start = add_months(last_date.replace(day=1), 1)
    elif cycle_type == "quarterly":
        month_start = add_months(last_date.replace(day=1), 3)
    else:
        month_start = date(last_date.year + 1, last_date.month, 1)
    return date(
        month_start.year,
        month_start.month,
        min(target_day, calendar.monthrange(month_start.year, month_start.month)[1]),
    )


def lifecycle(group, classification, as_of, cfg=default_config):
    as_of = _as_date(as_of)
    charges = sorted(group.get("charges", []), key=lambda row: _as_date(row["date"]))
    charge_dates = [_as_date(row["date"]) for row in charges]
    original_cycle = group.get("cycle", {}).get("type", "unknown")
    cycle_type = original_cycle
    cycle_assumed = False
    if cycle_type == "unknown" and _qualifying_trial(group, cfg):
        cycle_type = "monthly"
        cycle_assumed = True

    if not charges:
        return {
            "status": "not_subscription", "cycle_type": cycle_type,
            "cycle_assumed": cycle_assumed, "last_charge_date": None,
            "days_since_last": None, "next_charge_date": None,
            "days_until_next": None, "annual_cost_twd": None,
            "last_amount_twd": None, "typical_amount_twd": None,
            "target_charge_day": None,
        }

    last_charge_date = charge_dates[-1]
    last_amount = charges[-1]["amount_twd"]
    typical_amount = statistics.median(row["amount_twd"] for row in charges)
    days_since_last = (as_of - last_charge_date).days
    status = classification["class"]
    ended = False
    if cycle_type in cfg.CYCLE_DAYS:
        ended = days_since_last > cfg.ENDED_FACTOR * cfg.CYCLE_DAYS[cycle_type]
    if ended:
        status = "ended"

    target_day = statistics.median_low([value.day for value in charge_dates])
    next_charge_date = None
    days_until_next = None
    schedule = group.get("cycle", {}).get("calendar_schedule")
    nominal_month = None
    if not ended and cycle_type in cfg.CYCLE_DAYS:
        if schedule and (schedule["adjust_weekend"] or schedule["missed_periods"]):
            target_day = schedule["anchor_day"]
            month = schedule["last_nominal_month"] + SCHEDULE_MONTHS[cycle_type]
            next_charge_date = scheduled_day(month, target_day, schedule["adjust_weekend"])
            while next_charge_date < as_of:
                month += SCHEDULE_MONTHS[cycle_type]
                next_charge_date = scheduled_day(month, target_day, schedule["adjust_weekend"])
            nominal_month = month
        else:
            next_charge_date = _period_after(last_charge_date, cycle_type, target_day)
            while next_charge_date < as_of:
                next_charge_date = _period_after(next_charge_date, cycle_type, target_day)
        days_until_next = (next_charge_date - as_of).days

    annual_multiplier = cfg.ANNUAL_MULTIPLIER.get(cycle_type)
    annual_cost = (
        0 if ended else
        last_amount * annual_multiplier if annual_multiplier is not None else None
    )
    return {
        "status": status,
        "cycle_type": cycle_type,
        "cycle_assumed": cycle_assumed,
        "last_charge_date": last_charge_date,
        "days_since_last": days_since_last,
        "next_charge_date": next_charge_date,
        "days_until_next": days_until_next,
        "annual_cost_twd": annual_cost,
        "last_amount_twd": last_amount,
        "typical_amount_twd": typical_amount,
        "target_charge_day": target_day,
        "next_nominal_month": nominal_month,
        "adjust_charge_weekend": bool(schedule and schedule["adjust_weekend"]),
        "observation_state": "overdue_unobserved" if ended else "history_insufficient" if cycle_type == "unknown" else "estimated_recurring",
        "next_charge_window": {
            "earliest": max(as_of, next_charge_date - timedelta(days=max(1, schedule["max_error_days"] if schedule else 3))),
            "latest": next_charge_date + timedelta(days=max(1, schedule["max_error_days"] if schedule else 3)),
        } if next_charge_date else None,
    }
