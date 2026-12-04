"""Input parsing and optional-column defaults."""

import csv
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from math import isfinite

from engine import config


def parse_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    normalized = str(value).strip().lower()
    if normalized in config.TRUE_VALUES:
        return True
    if normalized in config.FALSE_VALUES:
        return False
    return default


def _optional_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _money(value, field, row_number):
    try:
        exact = Decimal(str(value).strip())
        if not exact.is_finite():
            raise ValueError
        numeric = float(exact)
        if not isfinite(numeric) or (numeric == 0 and exact != 0):
            raise ValueError
    except (InvalidOperation, ValueError, OverflowError) as error:
        raise ValueError(f"Invalid {field} at row {row_number}: expected a finite amount") from error
    return (int(exact) if exact == exact.to_integral_value() else numeric), str(exact)


def _timestamp(value, row_number):
    if not value:
        return None
    try:
        raw = str(value).strip()
        parsed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        if parsed.utcoffset() is None:
            raise ValueError
        return parsed
    except ValueError as error:
        raise ValueError(f"Invalid txn_at at row {row_number}: expected an ISO timestamp with time zone") from error


def load_transactions(rows, date_field=None, minimal=False, *, per_row_date=False):
    """Normalize CSV-like rows while tolerating absent optional columns."""
    loaded = []
    source_ids = {}
    imports = {}
    for row_number, raw in enumerate(rows, 1):
        row = dict(raw)
        preferred = date_field or (row.get("_case_date_field") if per_row_date else None)
        if preferred:
            selected_field = preferred
            date_value = row.get(preferred)
            if date_value in (None, ""):
                raise ValueError("No value for requested date field: %s" % preferred)
        else:
            selected_field = None
            date_value = None
            for candidate in config.DATE_FIELD_PRIORITY:
                if row.get(candidate) not in (None, ""):
                    selected_field = candidate
                    date_value = row[candidate]
                    break
            if selected_field is None:
                raise ValueError("Each transaction needs txn_date or posted_date")

        if row.get("amount_twd") in (None, ""):
            raise ValueError("Each transaction needs amount_twd")
        if row.get("raw_description") is None:
            raise ValueError("Each transaction needs raw_description")

        amount, amount_exact = _money(row["amount_twd"], "amount_twd", row_number)
        try:
            parsed_date = date_value if isinstance(date_value, date) else date.fromisoformat(str(date_value))
        except (TypeError, ValueError) as error:
            raise ValueError("Invalid transaction date at row %d" % row_number) from error

        original_amount, original_exact = None, None
        if row.get("orig_amount") not in (None, ""):
            original_amount, original_exact = _money(row["orig_amount"], "orig_amount", row_number)

        transaction = {
            "txn_id": str(row.get("txn_id") or "R%05d" % row_number),
            "account_id": str(row.get("account_id") or "unknown"),
            "date": parsed_date,
            "date_field": selected_field,
            "amount_twd": amount,
            "orig_amount": original_amount,
            "orig_currency": row.get("orig_currency") or None,
            "raw_description": str(row["raw_description"]),
            "merchant_code": row.get("merchant_code") or None,
            "channel": row.get("channel") or "unknown",
            "is_refund": parse_bool(row.get("is_refund"), amount < 0) or amount < 0,
            "source": row.get("source") or "",
        }
        if minimal:
            transaction = {
                "txn_id": "R%05d" % row_number,
                "account_id": "unknown",
                "date": transaction["date"],
                "date_field": selected_field,
                "amount_twd": amount,
                "orig_amount": None,
                "orig_currency": None,
                "raw_description": transaction["raw_description"],
                "merchant_code": None,
                "channel": "unknown",
                "is_refund": transaction["is_refund"],
                "source": "",
            }
        transaction["txn_date"] = _optional_date(row.get("txn_date"))
        transaction["posted_date"] = _optional_date(row.get("posted_date"))
        transaction["txn_at"] = _timestamp(row.get("txn_at"), row_number)
        transaction["amount_twd_exact"] = amount_exact
        transaction["orig_amount_exact"] = None if minimal else original_exact
        recurring = str(row.get("recurring_indicator") or "").strip().lower()
        transaction["recurring_indicator"] = (
            parse_bool(recurring) if not minimal and recurring and recurring in config.TRUE_VALUES | config.FALSE_VALUES else None
        )
        for field in ("subscription_ref", "authorization_id", "reversal_of"):
            value = str(row.get(field) or "").strip()
            transaction[field] = None if minimal else value or None
        source_key = str(row.get("source_id") or transaction["account_id"]).strip()
        if source_key not in source_ids:
            source_ids[source_key] = "SOURCE_%02d" % (len(source_ids) + 1)
        transaction["source_id"] = source_ids[source_key]
        transaction["source_scope"] = sha256(source_key.encode("utf-8")).hexdigest()
        external_id = str(row.get("txn_id") or "").strip() if not minimal else ""
        transaction["external_txn_id"] = external_id or None
        if external_id:
            transaction["txn_id"] = external_id
            key = source_key, transaction["account_id"], external_id
            previous = imports.get(key)
            if previous:
                identity_fields = ("date", "txn_date", "posted_date", "txn_at", "raw_description", "orig_currency",
                                   "is_refund", "subscription_ref", "authorization_id", "reversal_of", "recurring_indicator")
                same_amount = Decimal(previous["amount_twd_exact"]) == Decimal(amount_exact)
                left, right = previous["orig_amount_exact"], transaction["orig_amount_exact"]
                same_original = left == right or left is not None and right is not None and Decimal(left) == Decimal(right)
                if same_amount and same_original and all(previous[field] == transaction[field] for field in identity_fields):
                    continue
                raise ValueError(f"Conflicting transaction ID {external_id!r} at row {row_number} for this account")
            imports[key] = transaction
        loaded.append(transaction)
    id_counts = Counter(row["txn_id"] for row in loaded)
    reserved = set(id_counts)
    for key, row in imports.items():
        if id_counts[row["txn_id"]] < 2:
            continue
        suffix = sha256(repr(key).encode("utf-8")).hexdigest()[:16]
        candidate = f"{row['txn_id']}~{suffix}"
        while candidate in reserved:
            candidate += "~"
        row["txn_id"] = candidate
        reserved.add(candidate)
    return loaded


def read_transactions(path, date_field=None, minimal=False, *, per_row_date=False):
    if isinstance(path, list):
        return load_transactions(path, date_field=date_field, minimal=minimal, per_row_date=per_row_date)
    with open(path, "r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return load_transactions(rows, date_field=date_field, minimal=minimal)


def read_aliases(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))
