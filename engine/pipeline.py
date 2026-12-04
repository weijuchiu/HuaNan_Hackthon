"""Pipeline orchestration for normalization, duplicates, cycle, and amount."""

from engine.datefn import TAIPEI
from engine.loader import read_aliases, read_transactions
from engine import config
from engine.step1_normalize import normalize_transactions
from engine.step2_duplicates import detect_duplicates
from engine.step3_cycle import analyze_cycle
from engine.step4_amount import analyze_amount
from engine.knowledge import match_catalog

def transaction_available(row, as_of):
    return (max(value for value in (row["date"], row["txn_date"], row["posted_date"]) if value) <= as_of
            and (not row.get("txn_at") or row["txn_at"].astimezone(TAIPEI).date() <= as_of))


def run_pipeline(input_path, alias_path, date_field=None, minimal=False,
                 catalog=None, feedback_rules=None, as_of=None, *, per_row_date=False):
    transactions = read_transactions(input_path, date_field=date_field, minimal=minimal,
                                     per_row_date=per_row_date)
    if as_of is not None:
        transactions = [row for row in transactions if transaction_available(row, as_of)]
    aliases = read_aliases(alias_path)
    annotated, unresolved = normalize_transactions(
        transactions, aliases, catalog=catalog, feedback_rules=feedback_rules
    )
    duplicate_results = detect_duplicates(annotated)
    for row in annotated:
        row.update(duplicate_results[row["txn_id"]])

    grouped = {}
    for row in annotated:
        grouped.setdefault(row["group_id"], []).append(row)

    groups = []
    for group_id in sorted(grouped):
        rows = sorted(grouped[group_id], key=lambda row: (row["date"], row["txn_id"]))
        first = rows[0]
        rows_by_id = {row["txn_id"]: row for row in rows}
        charges = [
            row for row in rows
            if not row["is_refund"]
            and row["amount_twd"] > config.MIN_CHARGE_AMOUNT
            and not row["is_duplicate"]
        ]
        all_charges = [
            row for row in rows
            if not row["is_refund"]
            and row["amount_twd"] > config.MIN_CHARGE_AMOUNT
        ]
        zero_ids = sorted(
            row["txn_id"] for row in rows
            if not row["is_refund"] and row["amount_twd"] == config.ZERO_AMOUNT
        )
        refund_ids = sorted(row["txn_id"] for row in rows if row["is_refund"])
        duplicate_ids = sorted(row["txn_id"] for row in rows if row["is_duplicate"])
        cycle = analyze_cycle(rows)
        amount = analyze_amount(rows, cycle["type"])
        knowledge_match = next(
            (row.get("knowledge_match") for row in rows if row.get("knowledge_match")),
            None,
        )
        knowledge_candidates = _group_candidates(rows)
        generic_provider = next(
            (row.get("generic_provider") for row in rows if row.get("generic_provider")),
            None,
        )
        if generic_provider and catalog:
            generic_row = next(
                row for row in rows if row.get("generic_provider") == generic_provider
            )
            price_candidates = match_catalog(
                generic_row["clean_description"],
                catalog,
                amount=amount.get("median_twd"),
                cycle_type=cycle.get("type"),
            )["candidates"]
            knowledge_candidates = _merge_candidates(knowledge_candidates, price_candidates)
        groups.append({
            "group_id": group_id,
            "canonical_name": first["canonical_name"],
            "category": first["category"],
            "is_subscription_hint": first["is_subscription_hint"],
            "alias_source": first["alias_source"],
            "accounts": sorted({row["account_id"] for row in rows}),
            "subscription_ref": first.get("subscription_ref"),
            "source_ids": sorted({row["source_id"] for row in rows}),
            "txn_ids": [row["txn_id"] for row in rows],
            "charge_txn_ids": [row["txn_id"] for row in charges],
            "all_charges": [{
                "txn_id": row["txn_id"],
                "date": row["date"],
                "amount_twd": row["amount_twd"],
                "account_id": row["account_id"],
                "source_id": row["source_id"],
            } for row in all_charges],
            "charges": [{
                "txn_id": row["txn_id"],
                "date": row["date"],
                "amount_twd": row["amount_twd"],
                "orig_amount": row["orig_amount"],
                "orig_currency": row["orig_currency"],
                "account_id": row["account_id"],
                "source_id": row["source_id"],
                "channel": row.get("channel") or "unknown",
                "merchant_code": row.get("merchant_code"),
                "recurring_indicator": row.get("recurring_indicator"),
            } for row in charges],
            "zero_amount_txn_ids": zero_ids,
            "zero_amount": [{
                "txn_id": row["txn_id"], "date": row["date"]
            } for row in rows
                if not row["is_refund"] and row["amount_twd"] == config.ZERO_AMOUNT],
            "refund_txn_ids": refund_ids,
            "duplicate_txn_ids": duplicate_ids,
            "duplicates": [{
                "txn_id": row["txn_id"],
                "date": row["date"],
                "source_id": row["source_id"],
                "amount_twd": row["amount_twd"],
                "duplicate_of": row["duplicate_of"],
                "original_date": rows_by_id[row["duplicate_of"]]["date"],
                "original_source_id": rows_by_id[row["duplicate_of"]]["source_id"],
            } for row in rows if row["is_duplicate"]],
            "channels": {
                channel: sum(
                    (row.get("channel") or "unknown") == channel for row in charges
                )
                for channel in sorted({row.get("channel") or "unknown" for row in charges})
            },
            "n_charges": len(charges),
            "first_date": min(row["date"] for row in rows).isoformat(),
            "last_date": max(row["date"] for row in rows).isoformat(),
            "date_field": first["date_field"],
            "cycle": cycle,
            "amount": amount,
            "knowledge_match": knowledge_match,
            "knowledge_candidates": knowledge_candidates,
            "generic_provider": generic_provider,
            "charge_txn_ids": [row["txn_id"] for row in charges],
            "user_feedback": next(
                (row.get("user_feedback") for row in rows if row.get("user_feedback")),
                None,
            ),
        })

    return groups, annotated, unresolved


def _group_candidates(rows):
    candidates = []
    for row in rows:
        candidates.extend(row.get("knowledge_candidates", []))
    return _merge_candidates(candidates)


def _merge_candidates(*candidate_lists):
    candidates = {}
    for candidate_list in candidate_lists:
        for candidate in candidate_list:
            key = candidate["canonical_name"]
            if key not in candidates or candidate["confidence"] > candidates[key]["confidence"]:
                candidates[key] = candidate
    return sorted(
        candidates.values(),
        key=lambda item: (-item["confidence"], item["canonical_name"]),
    )[:5]
