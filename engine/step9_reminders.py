"""Upcoming reminders, scheduled charges, and anomaly summaries."""

from datetime import date

from engine import config as default_config
from engine.datefn import SCHEDULE_MONTHS, month_index, scheduled_day
from engine.templates import explain


def _date(value):
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def _message(row, code=None, details=None):
    candidate = dict(row)
    if code:
        candidate["flags"] = [code]
        candidate["flag_details"] = {code: details or {}}
        candidate["reasons"] = [{
            "code": code,
            "params": details or {},
            "severity": "low",
        }]
        candidate["verdict"] = "review"
    return explain(candidate)


def build_reminders(result, as_of, cfg=default_config):
    as_of = _date(as_of)
    reminders = []
    for sub in result.get("subscriptions", []):
        if sub.get("status") not in ("active", "suspected"):
            continue
        next_date = _date(sub.get("next_charge_date"))
        days_left = (next_date - as_of).days if next_date else None
        details = sub.get("flag_details", {})
        for code in ("promo_ending", "annual_upcoming", "price_up", "trial_to_paid"):
            if code not in sub.get("flags", []) or days_left is None or days_left < 0:
                continue
            lead_key = "annual_charge" if code == "annual_upcoming" else code
            lead = cfg.REMINDER_LEAD_DAYS[lead_key]
            if days_left > lead:
                continue
            params = details.get(code, {})
            reminder = {
                "reminder_id": "REM_%s_%s" % (sub["sub_id"], lead_key),
                "type": lead_key,
                "sub_id": sub["sub_id"],
                "canonical_name": sub["canonical_name"],
                "due_date": next_date,
                "days_left": days_left,
                "message": _message(sub, code, params),
            }
            if code == "promo_ending":
                reminder.update({
                    "from_amount_twd": params.get("promo_price_twd"),
                    "to_amount_twd": params.get("regular_price_twd"),
                    "annual_impact_twd": params.get("annual_impact_twd"),
                })
            elif code == "annual_upcoming":
                reminder["amount_twd"] = params.get("amount_twd", sub.get("last_amount_twd"))
            elif code == "price_up":
                reminder.update({
                    "new_amount_twd": sub.get("last_amount_twd"),
                    "previous_median_twd": params.get("previous_median_twd"),
                    "annual_impact_twd": params.get("annual_impact_twd"),
                })
            else:
                reminder.update({
                    "amount_twd": params.get("amount_twd", sub.get("last_amount_twd")),
                    "needs_confirmation": True,
                })
            reminders.append(reminder)

        if "duplicate_charge" in sub.get("flags", []):
            duplicate_list = details.get("duplicate_charge", {}).get("duplicates", [])
            for duplicate in duplicate_list:
                duplicate_date = _date(duplicate["date"])
                days_since = (as_of - duplicate_date).days
                if 0 <= days_since <= cfg.DUPLICATE_REMINDER_WINDOW_DAYS:
                    message_details = {
                        "duplicates": [{
                            **duplicate,
                            "original_date": duplicate.get("original_date"),
                        }]
                    }
                    reminders.append({
                        "reminder_id": "REM_%s_duplicate_charge_%s" %
                                       (sub["sub_id"], duplicate["txn_id"]),
                        "type": "duplicate_charge",
                        "sub_id": sub["sub_id"],
                        "canonical_name": sub["canonical_name"],
                        "due_date": duplicate_date,
                        "days_left": None,
                        "message": _message(sub, "duplicate_charge", message_details),
                        "amount_twd": duplicate["amount_twd"],
                        "dates": [duplicate.get("original_date"), duplicate_date],
                        "txn_ids": [duplicate.get("duplicate_of"), duplicate["txn_id"]],
                        "suggested_action": "詢問商家或銀行是否可退款",
                    })

    type_order = {name: index for index, name in enumerate(cfg.REMINDER_TYPE_ORDER)}
    reminders.sort(key=lambda row: (
        row["days_left"] is None,
        row["days_left"] if row["days_left"] is not None else 0,
        type_order.get(row["type"], len(type_order)),
        row["canonical_name"],
        row["reminder_id"],
    ))
    return reminders


def build_upcoming_charges(result, as_of, cfg=default_config, days=None):
    as_of = _date(as_of)
    days = cfg.UPCOMING_DEFAULT_DAYS if days is None else days
    end = as_of.fromordinal(as_of.toordinal() + days)
    items = []
    for sub in result.get("subscriptions", []):
        if sub.get("status") not in ("active", "suspected"):
            continue
        charge_date = _date(sub.get("next_charge_date"))
        if charge_date is None or not as_of <= charge_date <= end:
            continue
        flags = list(sub.get("flags", []))
        amount = sub.get("last_amount_twd")
        if "promo_ending" in flags:
            amount = sub.get("flag_details", {}).get("promo_ending", {}).get(
                "regular_price_twd", amount
            )
        items.append({
            "sub_id": sub["sub_id"],
            "canonical_name": sub["canonical_name"],
            "date": charge_date,
            "days_left": (charge_date - as_of).days,
            "expected_amount_twd": amount,
            "badges": sorted(flags),
        })
    return sorted(items, key=lambda row: (row["date"], row["canonical_name"], row["sub_id"]))


def build_cashflow_forecast(result, as_of, cfg=default_config):
    as_of = _date(as_of)
    end = as_of.fromordinal(as_of.toordinal() + cfg.UPCOMING_DEFAULT_DAYS)
    subscriptions = {row["sub_id"]: row for row in result["subscriptions"]}
    events = []
    for charge in result["upcoming_charges"]:
        sub = subscriptions[charge["sub_id"]]
        conditional = sub["status"] == "suspected" or sub["cycle_assumed"]
        price_basis = "catalog_after_promotion" if "promo_ending" in charge["badges"] else "last_charge"
        charge_day = charge["date"]
        billing_interval = SCHEDULE_MONTHS.get(sub["cycle_type"])
        anchor = sub.get("target_charge_day") or charge_day.day
        events.append({**charge, "status": "conditional_renewal" if conditional else "estimated_recurring",
                       "price_basis": price_basis, "date_window": sub.get("next_charge_window")})
        if billing_interval:
            month = (sub.get("next_nominal_month") or month_index(charge_day)) + billing_interval
            adjust_weekend = sub.get("adjust_charge_weekend", False)
            window = sub.get("next_charge_window")
            following = scheduled_day(month, anchor, adjust_weekend)
            while following <= end:
                date_window = {"earliest": following - (charge_day - window["earliest"]),
                               "latest": following + (window["latest"] - charge_day)} if window else None
                events.append({**events[-1], "date": following, "days_left": (following - as_of).days,
                               "date_window": date_window})
                month += billing_interval
                following = scheduled_day(month, anchor, adjust_weekend)
    return sorted(events, key=lambda row: (row["date"], row["canonical_name"], row["sub_id"]))


def build_anomalies(subscriptions):
    anomalies = []
    for sub in subscriptions:
        for duplicate in sub.get("flag_details", {}).get("duplicate_charge", {}).get("duplicates", []):
            anomalies.append({
                "type": "duplicate_charge",
                "sub_id": sub["sub_id"],
                "canonical_name": sub["canonical_name"],
                "amount_twd": duplicate["amount_twd"],
                "evidence_txn_ids": [duplicate.get("duplicate_of"), duplicate["txn_id"]],
                "suggested_action": "詢問商家或銀行是否可退款",
            })
        if "price_up" in sub.get("flags", []):
            anomalies.append({
                "type": "price_up",
                "sub_id": sub["sub_id"],
                "canonical_name": sub["canonical_name"],
                "amount_twd": sub.get("last_amount_twd"),
                "evidence_txn_ids": sub.get("evidence_txn_ids", {}).get("price_up", []),
                "suggested_action": "確認調價內容並評估是否續訂",
            })
        if "cross_source_duplicate" in sub.get("flags", []):
            details = sub.get("flag_details", {}).get("cross_source_duplicate", {})
            for pair in details.get("pairs", []):
                anomalies.append({
                    "type": "cross_source_duplicate",
                    "sub_id": sub["sub_id"],
                    "canonical_name": sub["canonical_name"],
                    "evidence_txn_ids": pair["txn_ids"],
                    "source_ids": pair["source_ids"],
                    "dates": pair["dates"],
                    "amounts_twd": pair["amounts_twd"],
                    "suggested_action": "確認不同來源是否各自有有效訂閱",
                })
    return sorted(anomalies, key=lambda row: (row["type"], row["canonical_name"], row["sub_id"]))
