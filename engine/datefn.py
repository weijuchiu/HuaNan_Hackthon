"""Calendar arithmetic with end-of-month clamping."""

import calendar
from datetime import date, timedelta, timezone
from statistics import median

TAIPEI = timezone(timedelta(hours=8))


def add_months(value, months):
    month_index = value.year * 12 + value.month - 1 + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_years(value, years):
    year = value.year + years
    day = min(value.day, calendar.monthrange(year, value.month)[1])
    return date(year, value.month, day)


SCHEDULE_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def month_index(value):
    return value.year * 12 + value.month - 1


def scheduled_day(index, anchor, adjust_weekend=False):
    year, month = divmod(index, 12)
    month += 1
    day = date(year, month, min(anchor, calendar.monthrange(year, month)[1]))
    if adjust_weekend and day.weekday() >= 5:
        day += timedelta(days=7 - day.weekday())
    return day


def fit_calendar_schedule(dates, cycle, tolerance=3):
    step = SCHEDULE_MONTHS[cycle]
    months = [month_index(day) for day in dates]
    options = []
    for first in (max(12, months[0] - 1), months[0]):
        for anchor in sorted({day.day for day in dates} | {31}):
            for weekend in (False, True):
                slots = []
                errors = []
                for observed, month in zip(dates, months):
                    nearby = [(abs((observed - scheduled_day(index, anchor, weekend)).days), index)
                              for index in (month - 1, month) if index >= first and (index - first) % step == 0]
                    if not nearby:
                        break
                    error, slot = min(nearby)
                    if error > tolerance or (slots and slot <= slots[-1]):
                        break
                    slots.append(slot)
                    errors.append(error)
                if len(slots) < len(dates):
                    continue
                missing = (slots[-1] - slots[0]) // step - (len(dates) - 1)
                if not any(b - a == step for a, b in zip(slots, slots[1:])):
                    continue
                if weekend and sum(scheduled_day(slot, anchor, True) != scheduled_day(slot, anchor)
                                   for slot in slots) < 2:
                    continue
                rank = (sum(errors) + 2 * missing, median(errors), max(errors), weekend, anchor)
                options.append((rank, {"anchor_day": anchor, "adjust_weekend": weekend,
                                       "missed_periods": missing, "median_error_days": median(errors),
                                       "max_error_days": max(errors), "last_nominal_month": slots[-1]}))
    return min(options, key=lambda item: item[0])[1] if options else None
