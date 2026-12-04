"""Prepare one local ledger from selected sources and explicit reconciliation choices."""

from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re

from engine.knowledge import generic_billing_provider
from engine.loader import load_transactions
from engine.pipeline import transaction_available
from engine.source_reconciliation import reconcile_transactions


DATASET_PREVIEW_LIMIT = 1000

_CONTEXT_FIELDS = ("account_id", "raw_description", "orig_currency", "merchant_code", "channel",
                   "is_refund", "source", "recurring_indicator", "subscription_ref",
                   "authorization_id", "reversal_of")


def _ledger_entries(raw_rows, source, as_of, date_field=None):
    entries = {}
    excluded = 0
    for tx in load_transactions(raw_rows, date_field=date_field):
        if not transaction_available(tx, as_of):
            excluded += 1
            continue
        ref = tx["external_txn_id"] or tx["txn_id"]
        key = f"{source}:{tx['txn_id']}:{tx['source_scope'][:12]}"
        raw = {field: tx[field] for field in _CONTEXT_FIELDS}
        raw.update({
            "txn_id": key,
            "source_id": f"{source}:{tx['source_scope'][:16]}",
            "amount_twd": tx["amount_twd_exact"],
            "orig_amount": tx["orig_amount_exact"],
            "txn_date": tx["txn_date"].isoformat() if tx["txn_date"] else "",
            "posted_date": tx["posted_date"].isoformat() if tx["posted_date"] else "",
            "txn_at": tx["txn_at"].isoformat() if tx["txn_at"] else "",
            "_case_date_field": tx["date_field"],
        })
        entries[key] = {
            "row": raw, "date": tx["date"].isoformat(),
            "references": [{"source": source, "reference": ref}],
        }
    refs = {(entry["row"]["source_id"], entry["row"]["account_id"],
             entry["references"][0]["reference"]): key for key, entry in entries.items()}
    for entry in entries.values():
        row = entry["row"]
        if row["reversal_of"]:
            row["reversal_of"] = refs.get((row["source_id"], row["account_id"], row["reversal_of"]),
                                          row["reversal_of"])
    return entries, excluded


def _summary(entry):
    row = entry["row"]
    return {"id": row["txn_id"], "date": entry["date"], "name": row["raw_description"],
            "amount_twd": row["amount_twd"], "references": list(entry["references"])}


def _conflict_key(reason, ids):
    return sha256(json.dumps([reason, sorted(ids)]).encode()).hexdigest()[:24]


def _validated_receipt(raw):
    if not isinstance(raw, dict) or set(raw) != {"service", "date", "currency", "amount", "synthetic"}:
        raise ValueError("Email 收據格式無效。")
    service, day, currency, amount, synthetic = (raw[key] for key in
                                                 ("service", "date", "currency", "amount", "synthetic"))
    if (not isinstance(service, str) or not 1 <= len(service.strip()) <= 150 or "@" in service
            or not isinstance(day, str) or len(day) != 10
            or currency not in ("TWD", "USD", "HKD", "JPY", "EUR")
            or not isinstance(amount, str) or not re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,2})?", amount)
            or type(synthetic) is not bool):
        raise ValueError("Email 收據需要有效的服務、日期、幣別及實付金額。")
    try:
        day = date.fromisoformat(day)
        amount = Decimal(amount)
        if not amount.is_finite() or amount <= 0 or amount >= 10**12 or amount.as_tuple().exponent < -2:
            raise ValueError
    except (ValueError, InvalidOperation) as error:
        raise ValueError("Email 收據的日期或實付金額無效。") from error
    return service.strip(), day, currency, amount, synthetic


def _receipt_entry(receipt, receipt_id):
    service, day, _, amount, synthetic = receipt
    day_text = day.isoformat()
    return {
        "row": {"txn_id": receipt_id, "source_id": "email:apple", "account_id": "email:apple",
                "raw_description": service, "amount_twd": str(amount), "txn_date": day_text,
                "channel": "Apple", "recurring_indicator": True},
        "date": day_text,
        "references": [{"source": "email", "reference": receipt_id, "synthetic": synthetic}],
    }


def prepare_dataset(api_rows, csv_rows, receipts, as_of, date_field=None, overlap=None, decisions=None):
    """Return canonical rows, provenance, counts, and conflicts for the same analysis date."""
    selected = {"api": api_rows, "csv": csv_rows, "email": receipts}
    counts = {source: len(rows) for source, rows in selected.items() if rows is not None}
    outside = dict.fromkeys(counts, 0)
    api, api_excluded = _ledger_entries(api_rows or [], "api", as_of)
    csv, csv_excluded = _ledger_entries(csv_rows or [], "csv", as_of, date_field)
    cutoff = as_of.isoformat()
    for source, excluded in (("api", api_excluded), ("csv", csv_excluded)):
        if source in outside:
            outside[source] = excluded
    dataset = {**api, **csv}
    conflicts = []
    decisions = decisions or {}
    email_evidence = []
    held_entries = []
    merged_into = {}

    def conflict(reason, records, options, receipt=None):
        ids = [entry["row"]["txn_id"] for entry in records]
        key = _conflict_key(reason, ids + ([receipt["id"]] if receipt else []))
        choice = decisions.get(key, "exclude")
        if choice not in {option["value"] for option in options}:
            raise ValueError("待核對項目的選擇已失效，請重新比對。")
        conflicts.append({"id": key, "reason": reason, "rows": [_summary(row) for row in records[:6]],
                          "record_count": len(records) + bool(receipt), "options": options,
                          "choice": choice, "receipt": receipt})
        return choice

    if overlap:
        api_account, csv_account, start, end = overlap
        bank_entries = [entry for entry in api.values() if entry["row"]["account_id"] == api_account]
        csv_entries = [entry for entry in csv.values() if entry["row"]["account_id"] == csv_account]
        if bank_entries:
            canonical_source = bank_entries[0]["row"]["source_id"]
            for entry in csv_entries:
                entry["row"].update({"source_id": canonical_source, "account_id": api_account})

        def reconcile_group(kind, bank_rows, statement_rows, reason):
            if kind not in {"matched", "difference", "ambiguous"}:
                return
            bank = [api[row["txn_id"]] for row in bank_rows]
            statement = [csv[row["txn_id"]] for row in statement_rows]
            if kind == "matched":
                winner, other = bank[0], statement[0]
                for field in ("txn_at", "posted_date", "orig_amount", "orig_currency", "merchant_code",
                              "recurring_indicator", "subscription_ref", "authorization_id", "reversal_of"):
                    if winner["row"].get(field) in (None, "") and other["row"].get(field) not in (None, ""):
                        winner["row"][field] = other["row"][field]
                winner["references"].extend(other["references"])
                dataset.pop(other["row"]["txn_id"])
                merged_into[other["row"]["txn_id"]] = winner["row"]["txn_id"]
                return
            options = [{"value": key, "label": label} for key, label in (
                ("exclude", "暫不納入"), ("api", "只採用銀行 API"), ("csv", "只採用 CSV"), ("both", "保留各筆")
            )]
            choice = conflict(reason, bank + statement, options)
            for key, entries in (("api", bank), ("csv", statement)):
                if choice not in {key, "both"}:
                    for entry in entries:
                        held_entries.append(dataset.pop(entry["row"]["txn_id"]))

        reconcile_transactions([entry["row"] for entry in bank_entries],
                               [entry["row"] for entry in csv_entries],
                               start, end, sample_limit=0, on_group=reconcile_group)

    # A receipt enriches a documented Apple charge only when the match is unique.
    apple = [entry for entry in [*dataset.values(), *held_entries]
             if generic_billing_provider(entry["row"]["raw_description"]) == "APPLE"
             and not entry["row"]["is_refund"] and Decimal(entry["row"]["amount_twd"]) > 0]
    for index, raw in enumerate(receipts or [], 1):
        receipt = _validated_receipt(raw)
        service, day, currency, amount, synthetic = receipt
        reference = "email:" + _conflict_key("receipt", [str(index), service, str(day), currency, str(amount)])
        if day > as_of:
            outside["email"] += 1
            continue
        candidates = []
        for entry in apple:
            row = entry["row"]
            matching_amount = row["amount_twd"] if currency == "TWD" else (
                row["orig_amount"] if (row["orig_currency"] or "").upper() == currency else None
            )
            if matching_amount is None or Decimal(matching_amount) != amount:
                continue
            txn_date, posted = row["txn_date"], row["posted_date"]
            if (txn_date == day.isoformat()
                    or (not txn_date and posted and 0 <= (date.fromisoformat(posted) - day).days <= 3)):
                candidates.append(entry)
        if (len(candidates) == 1 and candidates[0]["row"]["txn_id"] in dataset
                and candidates[0]["row"]["txn_date"] and not any(
                    ref["source"] == "email" for ref in candidates[0]["references"]
                )):
            choice = candidates[0]["row"]["txn_id"]
        elif not candidates and currency == "TWD":
            choice = "keep"
        else:
            meta = {"id": reference, "name": service, "date": day.isoformat(),
                    "currency": currency, "amount": str(amount), "synthetic": synthetic}
            options = [{"value": "exclude", "label": "暫不納入這封收據"}]
            eligible = [entry for entry in candidates if entry["row"]["txn_id"] in dataset and not any(
                ref["source"] == "email" for ref in entry["references"])]
            options.extend({"value": entry["row"]["txn_id"],
                            "label": f"核對後連結 {entry['row']['txn_id']}"}
                           for entry in eligible[:12])
            if currency == "TWD":
                options.append({"value": "keep", "label": "保留為一筆獨立已付款收據"})
            choice = conflict("email_amount" if not candidates and currency != "TWD" else "email_match",
                              candidates, options, meta)
        if choice == "keep":
            dataset[reference] = _receipt_entry(receipt, reference)
        elif choice != "exclude":
            entry = dataset[choice]
            source_ref = _receipt_entry(receipt, reference)["references"][0]
            entry["references"].append(source_ref)
            if not synthetic:
                email_evidence.append({"txn_id": choice, "service": service})
    entries = sorted(dataset.values(), key=lambda row: (row["date"], row["row"]["txn_id"]))
    rows = [entry["row"] for entry in entries]
    for row in rows:
        reversal = row.get("reversal_of")
        if reversal in merged_into:
            row["reversal_of"] = merged_into[reversal]
    provenance = [_summary(entry) for entry in entries]
    identity = {"rows": rows, "provenance": provenance, "as_of": cutoff,
                "counts": counts, "conflicts": conflicts, "outside": outside}
    version = sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {
        "rows": rows, "dataset_id": version, "email_evidence": email_evidence,
        "account_mapping": (overlap[1], overlap[0]) if overlap else None,
        "preview": {"dataset_id": version, "as_of": cutoff, "source_counts": counts, "after_date": outside,
                    "transaction_count": len(rows),
                    "duplicate_count": sum(len(row["references"]) - 1 for row in provenance),
                    "unresolved_count": sum(item["choice"] == "exclude" for item in conflicts),
                    "conflicts": conflicts, "transactions": provenance[:DATASET_PREVIEW_LIMIT],
                    "preview_limit": DATASET_PREVIEW_LIMIT,
                    "account_confirmed": overlap is not None},
    }
