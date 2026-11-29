"""Review signals derived from this import's transaction history."""

from collections import Counter, defaultdict
from datetime import timedelta

from engine.knowledge import normalize_billing_text
from engine.step3_cycle import analyze_cycle


REVIEW_DAYS = 30
SMALL_CHARGE_TWD = 100
CARRIER_MARKERS = ("電信代收", "門號代收", "小額付費", "CARRIERBILLING")


def _signature(raw):
    return normalize_billing_text(raw).replace(" ", "")


def _near_signature(left, right):
    if min(len(left), len(right)) < 5 or left == right or abs(len(left) - len(right)) > 1:
        return False
    differences = sum(a != b for a, b in zip(left, right))
    if len(left) == len(right):
        return differences == 1
    short, long = sorted((left, right), key=len)
    first = next((index for index, char in enumerate(short) if long[index] != char), len(short))
    return long[first + 1:] == short[first:]


def review_transaction_risk(transactions, as_of):
    start = as_of - timedelta(days=REVIEW_DAYS - 1)
    prior = defaultdict(list)
    recent = defaultdict(list)
    source_dates = defaultdict(list)
    for row in transactions:
        transaction_day = row["txn_date"] or row["date"]
        source_dates[row["source_id"]].append(transaction_day)
        if row["is_refund"] or not 0 < row["amount_twd"] < float("inf"):
            continue
        signature = _signature(row["raw_description"])
        if not signature:
            continue
        key = (row["source_id"], row["account_id"]), signature
        (prior if transaction_day < start else recent)[key].append(row)

    recurring = defaultdict(dict)
    for (scope, signature), rows in prior.items():
        if len(rows) >= 2 and rows[0]["is_subscription_hint"] is not False:
            if analyze_cycle(rows)["type"] in ("monthly", "quarterly", "yearly"):
                recurring[scope][signature] = rows

    findings = []
    for (scope, signature), rows in recent.items():
        previous = prior.get((scope, signature), [])
        recurring_history = recurring[scope].get(signature, [])
        daily = defaultdict(dict)
        for row in rows:
            day = row["txn_date"] or row["date"]
            identifier = ("authorization", row["authorization_id"]) if row.get("authorization_id") else ("transaction", row["txn_id"])
            daily[day].setdefault(identifier, row)
        recent_peak_day = max(daily, key=lambda day: (len(daily[day]), day))
        recent_peak = list(daily[recent_peak_day].values())
        small_batches = [[row for row in bucket.values() if row["amount_twd"] <= SMALL_CHARGE_TWD] for bucket in daily.values()]
        burst = max(small_batches, key=len, default=[])
        last = max(rows, key=lambda row: (row["txn_date"] or row["date"], row["txn_id"]))
        known_service = last["alias_source"] not in ("knowledge", "unresolved")
        similar = next((past for name, past in recurring[scope].items()
                        if not previous and not known_service and _near_signature(signature, name)), None)
        historic_peak = max(Counter(row["txn_date"] or row["date"] for row in recurring_history).values(), default=0)
        if recurring_history and len(recent_peak) >= max(3, historic_peak * 2):
            code, score, observed = "known_recurring_frequency_spike", 60, recent_peak
            similar = recurring_history
        elif not previous and len(burst) >= 3 and not known_service:
            code, score, observed = "unfamiliar_small_charge_burst", 75, burst
        elif similar:
            code, score, observed = "similar_subscription_descriptor", 65, [last]
        elif not previous and (signature == "CARRIER" or any(marker in signature for marker in CARRIER_MARKERS)):
            code, score, observed = "unidentified_carrier_billing", 30, [last]
        else:
            continue
        observed = sorted(observed, key=lambda row: (row["txn_date"] or row["date"], row["txn_id"]))
        newest = observed[-1]
        related = max(similar, key=lambda row: (row["date"], row["txn_id"])) if similar else None
        findings.append({
            "signal": code, "review_score": score, "source_id": scope[0],
            "account_known": newest["account_id"] != "unknown",
            "merchant": newest["canonical_name"], "observed_count": len(observed),
            "date": newest["txn_date"] or newest["date"], "amount_twd": newest["amount_twd"],
            "baseline_service": related["canonical_name"] if related else None,
            "baseline_txn_id": related["txn_id"] if related else None,
            "historic_daily_peak": historic_peak if recurring_history else None,
            "evidence_txn_ids": [row["txn_id"] for row in observed[-6:]],
        })
    findings.sort(key=lambda item: (-item["review_score"], item["date"], item["merchant"], item["source_id"]))
    source_baselines = Counter()
    for (source, _), signatures in recurring.items():
        source_baselines[source] += len(signatures)
    return {
        "period_start": start, "period_end": as_of,
        "baseline_count": sum(len(descriptors) for descriptors in recurring.values()),
        "source_coverage": [{"source_id": source, "observed_from": min(days), "observed_through": max(days),
                             "transaction_count": len(days), "baseline_count": source_baselines[source]}
                            for source, days in sorted(source_dates.items())],
        "findings": findings,
    }
