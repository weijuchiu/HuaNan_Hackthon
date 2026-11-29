"""Duplicate-charge detection."""

from datetime import date
from decimal import Decimal

from engine import config


def _day(value):
    return value.date() if hasattr(value, "date") and not isinstance(value, date) else value


def detect_duplicates(transactions):
    """Return duplicate annotations keyed by transaction id."""
    by_group = {}
    for row in transactions:
        by_group.setdefault(row["group_id"], []).append(row)

    results = {
        row["txn_id"]: {"is_duplicate": False, "duplicate_of": ""}
        for row in transactions
    }
    for rows in by_group.values():
        eligible = [row for row in rows if not row.get("is_refund") and row.get("amount_twd", 0) > 0]
        eligible.sort(key=lambda row: (_day(row["date"]), row["txn_id"]))
        authorizations = {}
        for row in eligible:
            if not row.get("authorization_id") or not row.get("account_id") or row["account_id"] == "unknown":
                continue
            key = (row.get("source_id"), row["account_id"], row["authorization_id"],
                   Decimal(row.get("amount_twd_exact", str(row["amount_twd"]))))
            previous = authorizations.setdefault(key, row["txn_id"])
            if previous != row["txn_id"]:
                results[row["txn_id"]] = {"is_duplicate": True, "duplicate_of": previous}
        hint = rows[0].get("is_subscription_hint")
        category = rows[0].get("category")
        # Restricting candidates prevents ordinary grocery and restaurant traffic
        # from producing duplicate flags merely because amounts repeat.
        if hint is not True and category != "unknown":
            continue

        eligible = [row for row in eligible if not results[row["txn_id"]]["is_duplicate"]]
        amount_counts = {}
        indexed = [(row, Decimal(row.get("amount_twd_exact", str(row["amount_twd"])))) for row in eligible]
        for _, amount in indexed:
            amount_counts[amount] = amount_counts.get(amount, 0) + 1

        by_amount = {}
        for row, amount in indexed:
            if amount_counts[amount] >= config.DUPLICATE_MIN_SAME_AMOUNT:
                by_amount.setdefault(amount, []).append(row)
        for amount_rows in by_amount.values():
            amount_rows.sort(key=lambda row: (_day(row["date"]), row["txn_id"]))
            by_source = {}
            for row in amount_rows:
                source = (row.get("source_id"), row.get("account_id"))
                retained = by_source.get(source)
                current_date = _day(row["date"])
                if retained is not None:
                    days = (current_date - _day(retained["date"])).days
                    different_authorizations = (row.get("authorization_id") and retained.get("authorization_id")
                                                and row["authorization_id"] != retained["authorization_id"])
                    if days <= config.DUPLICATE_WINDOW_DAYS and not different_authorizations:
                        results[row["txn_id"]] = {
                            "is_duplicate": True,
                            "duplicate_of": retained["txn_id"],
                        }
                        continue
                by_source[source] = row
    return results
