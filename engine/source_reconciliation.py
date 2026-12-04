"""Compare two declared views of one account without merging their ledgers."""

from collections import defaultdict
from decimal import Decimal
from unicodedata import normalize

from engine.loader import load_transactions


def _descriptor(row):
    return " ".join(normalize("NFKC", row["raw_description"]).casefold().split())


def _sample(row):
    return {
        "id": row["txn_id"],
        "transaction_date": row["txn_date"],
        "posted_date": row["posted_date"],
        "amount_twd": row["amount_twd"],
    }


def reconcile_transactions(api_rows, csv_rows, start, end, sample_limit=6, on_group=None):
    """Use actual transaction dates for scope and withhold ambiguous pairings."""
    kinds = ("matched", "api_only", "csv_only", "difference", "ambiguous", "outside_scope")
    result = {kind: {"api_count": 0, "csv_count": 0, "samples": []} for kind in kinds}
    groups = defaultdict(lambda: {"api": [], "csv": []})

    def record(kind, api=(), csv=(), reason=None):
        if on_group is not None:
            on_group(kind, api, csv, reason)
        bucket = result[kind]
        bucket["api_count"] += len(api)
        bucket["csv_count"] += len(csv)
        if len(bucket["samples"]) < sample_limit:
            bucket["samples"].append({
                "api": [_sample(row) for row in api[:3]],
                "csv": [_sample(row) for row in csv[:3]],
                "api_count": len(api), "csv_count": len(csv), "reason": reason,
            })

    for source, rows in (("api", api_rows), ("csv", csv_rows)):
        for row in load_transactions(rows):
            day, merchant = row["txn_date"], _descriptor(row)
            if day is None or not start <= day <= end or not merchant:
                reason = "missing_date" if day is None else "outside_period" if not start <= day <= end else "missing_merchant"
                record("outside_scope", **{source: [row]}, reason=reason)
            else:
                groups[day, merchant, row["is_refund"]][source].append(row)

    for group in groups.values():
        by_amount = defaultdict(lambda: {"api": [], "csv": []})
        for source, rows in group.items():
            for row in rows:
                by_amount[Decimal(row["amount_twd_exact"])][source].append(row)
        remaining = {"api": [], "csv": []}
        for sides in by_amount.values():
            api, csv = sides["api"], sides["csv"]
            if not (api and csv):
                remaining["api"].extend(api)
                remaining["csv"].extend(csv)
            elif len(api) == len(csv) == 1:
                if api[0]["posted_date"] and csv[0]["posted_date"] and api[0]["posted_date"] != csv[0]["posted_date"]:
                    record("difference", api, csv, "posting_date")
                else:
                    record("matched", api, csv)
            else:
                remaining["api"].extend(api)
                remaining["csv"].extend(csv)
        api, csv = remaining["api"], remaining["csv"]
        if len(api) == len(csv) == 1:
            record("difference", api, csv, "amount")
        elif api and csv:
            record("ambiguous", api, csv, "multiple_different_amounts")
        else:
            for row in api:
                record("api_only", [row])
            for row in csv:
                record("csv_only", csv=[row])
    return result
