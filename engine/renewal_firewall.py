"""Evidence checks, confirmation priorities, and review routes for recurring charges."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from math import isfinite

from engine import config
from engine.datefn import TAIPEI, add_years
from engine.transaction_risk import review_transaction_risk


REVIEW_ROUTES = {
    "promo_ending": "scheduled_price_change",
    "price_up": "confirm_price_terms",
    "trial_to_paid": "confirm_trial_terms",
    "duplicate_charge": "review_historical_duplicate",
    "cross_source_duplicate": "review_cross_source_charges",
}


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必須為非空字串。")
    return value.strip()


def _scope(row):
    return row["canonical_name"].casefold(), row["account_id"], row.get("subscription_ref")


def _record_key(service, account, row):
    reference = row.get("subscription_ref")
    return service.casefold(), account, _text(reference, "subscription_ref") if reference is not None else None


def _matching_key(records, key):
    return key if key in records else (*key[:2], None)


def _receipt_index(receipts):
    if not isinstance(receipts, list):
        raise ValueError("cancellation_receipts 必須為清單。")
    index = {}
    for receipt in receipts:
        if not isinstance(receipt, dict):
            raise ValueError("取消紀錄格式無效。")
        service = _text(receipt.get("service"), "service")
        account = _text(receipt.get("account_id"), "account_id")
        status = receipt.get("status")
        if status not in ("confirmed", "reported") or account.casefold() == "unknown":
            raise ValueError("取消紀錄須包含明確帳戶及 confirmed 或 reported 狀態。")
        effective_text = _text(receipt.get("effective_at"), "effective_at")
        if effective_text.endswith("Z"):
            effective_text = effective_text[:-1] + "+00:00"
        try:
            effective = datetime.fromisoformat(effective_text)
            if effective.utcoffset() is None:
                raise ValueError
            effective = effective.astimezone(TAIPEI)
        except (ValueError, OverflowError) as error:
            raise ValueError("effective_at 必須是含時區的 ISO 日期時間。") from error
        proof = receipt.get("receipt_id")
        if status == "confirmed" or proof is not None:
            proof = _text(proof, "receipt_id")
        key = _record_key(service, account, receipt)
        if key in index:
            raise ValueError("每個服務和帳戶只能提供一份目前有效的取消紀錄。")
        index[key] = {
            "service": service, "receipt_id": proof, "status": status,
            "effective_at": effective, "subscription_ref": key[2],
        }
    return index


def _charge_evidence(row):
    return {
        "txn_id": row["txn_id"], "source_id": row["source_id"],
        "service": row["canonical_name"], "amount_twd": row["amount_twd"],
        "merchant_descriptor": row["raw_description"],
        "transaction_date": row["txn_date"], "posting_date": row["posted_date"],
        "transaction_time": row["txn_at"].isoformat() if row.get("txn_at") else None,
    }


def _authorization_index(rules):
    if not isinstance(rules, list):
        raise ValueError("authorization_rules 必須為清單。")
    index = {}
    for rule in rules:
        if not isinstance(rule, dict):
            raise ValueError("授權條件格式無效。")
        service = _text(rule.get("service"), "service")
        account = _text(rule.get("account_id"), "account_id")
        cap, cycle = rule.get("limit_twd"), rule.get("cycle")
        if type(cap) not in (int, float) or cap < 0 or (isinstance(cap, float) and not isfinite(cap)):
            raise ValueError("limit_twd 必須是有效的非負臺幣金額。")
        if cycle not in ("monthly", "quarterly", "yearly") or account.casefold() == "unknown":
            raise ValueError("授權條件須包含明確帳戶及月繳、季繳或年繳週期。")
        try:
            starts = date.fromisoformat(rule.get("effective_from"))
            ends = date.fromisoformat(rule.get("valid_through"))
        except (TypeError, ValueError) as error:
            raise ValueError("授權生效日及截止日必須為 YYYY-MM-DD。") from error
        if ends < starts:
            raise ValueError("授權截止日不得早於生效日。")
        key = _record_key(service, account, rule)
        if key in index:
            raise ValueError("同一服務與帳戶只能提供一組授權條件。")
        index[key] = {"service": service, "limit_twd": cap, "cycle": cycle,
                      "effective_from": starts, "valid_through": ends, "subscription_ref": key[2]}
    return index


def _check_authorizations(transactions, authorizations, receipts):
    previous = {}
    reviews = []
    instances = _subscription_instances(transactions)
    rows = sorted(transactions, key=lambda row: (row["txn_date"] or row["date"], row["txn_id"]))
    for row in rows:
        scope = _scope(row)
        key = _matching_key(authorizations, scope)
        rule, occurred = authorizations.get(key), row["txn_date"]
        if not rule or row["is_refund"] or not row["amount_twd"] > 0:
            continue
        date_hint = occurred or row["date"]
        if date_hint < rule["effective_from"]:
            continue
        receipt_key = _matching_key(receipts, scope)
        receipt = receipts.get(receipt_key)
        if receipt and len(instances.get(receipt_key, ())) == 1 and date_hint >= receipt["effective_at"].date():
            continue  # Cancellation review handles this charge on its own.
        reasons = []
        earlier = previous.get(key)
        if len(instances.get(key, ())) > 1:
            reviews.append({"service": row["canonical_name"], "charge": _charge_evidence(row),
                            "authorization": rule, "reasons": ["subscription_identity_ambiguous"], "prior_txn_id": None})
            continue
        if Decimal(row.get("amount_twd_exact", str(row["amount_twd"]))) > Decimal(str(rule["limit_twd"])):
            reasons.append("amount_exceeds_limit")
        if occurred is None:
            reasons.append("transaction_date_missing")
        elif occurred > rule["valid_through"]:
            reasons.append("after_authorization_expired")
        elif earlier and (occurred - earlier["txn_date"]).days < config.CYCLE_RANGES[rule["cycle"]][0]:
            reasons.append("earlier_than_authorized_cycle")
        if reasons:
            reviews.append({"service": row["canonical_name"], "charge": _charge_evidence(row),
                            "authorization": rule, "reasons": reasons,
                            "prior_txn_id": earlier["txn_id"] if earlier else None})
        elif not row["is_duplicate"]:
            previous[key] = row
    return reviews


def _subscription_instances(transactions):
    instances = {}
    for row in transactions:
        if not row["is_refund"] and row["amount_twd"] > 0:
            key = _scope(row)
            match = (row["group_id"], row.get("source_scope", row["source_id"]))
            instances.setdefault(key, set()).add(match)
            instances.setdefault((*key[:2], None), set()).add(match)
    return instances


def apply_confirmed_cancellations(subscriptions, transactions, as_of, options):
    if options is None:
        return
    if not isinstance(options, dict):
        raise ValueError("renewal_firewall 必須為物件。")
    receipts = _receipt_index(options.get("cancellation_receipts", []))
    if not receipts:
        return
    instances = _subscription_instances(transactions)
    by_group = {row["group_id"]: row for row in subscriptions}
    for key, receipt in receipts.items():
        matches = instances.get(key, ())
        if (receipt["status"] == "confirmed" and receipt["effective_at"].date() < as_of
                and len(matches) == 1):
            group_id, _ = next(iter(matches))
            sub = by_group.get(group_id)
            if sub and len(sub["accounts"]) == 1:
                sub.update(status="ended", observation_state="confirmed_cancellation_on_record",
                           next_charge_date=None, next_charge_window=None, days_until_next=None, annual_cost_twd=0)


def _check_cancellations(transactions, receipts):
    matches = {}
    reversals = {}
    instances = _subscription_instances(transactions)
    for row in transactions:
        key = _matching_key(receipts, _scope(row))
        if row["is_refund"] and row.get("reversal_of"):
            reversal_key = (row["source_id"], row["account_id"], row["reversal_of"])
            reversals.setdefault(reversal_key, []).append(row)
        if key in receipts and not row["is_refund"] and row["amount_twd"] > 0:
            matches.setdefault(key, []).append(row)

    reviews = []
    for key, rows in matches.items():
        receipt = receipts[key]
        effective = receipt["effective_at"].date()
        prior = max(
            (row for row in rows if row["txn_date"] and row["txn_date"] < effective
             and not row["is_duplicate"]),
            key=lambda row: (row["txn_date"], row["txn_id"]), default=None,
        )
        for row in rows:
            occurred, posted = row["txn_date"], row["posted_date"]
            if max(value for value in (occurred, posted, row["date"]) if value) < effective:
                continue
            txn_time = row.get("txn_at")
            if txn_time:
                txn_time = txn_time.astimezone(TAIPEI)
            time_conflict = txn_time is not None and occurred is not None and txn_time.date() != occurred
            reference = row.get("external_txn_id") or row["txn_id"]
            refunds = [item for item in reversals.get((row["source_id"], row["account_id"], reference), [])
                       if item["date"] >= row["date"]]
            refunded = sum(abs(Decimal(item.get("amount_twd_exact", str(item["amount_twd"])))) for item in refunds)
            if time_conflict:
                status = "confirm_transaction_time"
            elif (txn_time and txn_time < receipt["effective_at"]) or (not txn_time and occurred and occurred < effective):
                status = "pre_cancellation_transaction"
            elif receipt["status"] == "reported":
                status = "request_cancellation_receipt"
            elif len(instances.get(key, ())) > 1:
                status = "confirm_subscription_identity"
            elif not txn_time and (occurred is None or occurred == effective):
                status = "confirm_transaction_time"
            elif refunded >= Decimal(row.get("amount_twd_exact", str(row["amount_twd"]))):
                status = "refund_observed"
            else:
                status = "prepare_dispute_evidence"
            charge = _charge_evidence(row)
            review = {"status": status, "charge": charge}
            if refunds:
                review["refunds"] = [{"txn_id": item["txn_id"], "amount_twd": item["amount_twd"],
                                      "date": item["date"]} for item in refunds]
                charge_amount = Decimal(row.get("amount_twd_exact", str(row["amount_twd"])))
                review["unreversed_amount_twd"] = float(max(0, charge_amount - refunded))
            if status == "prepare_dispute_evidence":
                review["evidence"] = {
                    "cancellation": {**receipt, "effective_at": receipt["effective_at"].isoformat()},
                    "charge": charge,
                    "prior_charge": _charge_evidence(prior) if prior else None,
                    "refunds": review.get("refunds", []),
                    "unreversed_amount_twd": review.get("unreversed_amount_twd", charge["amount_twd"]),
                    "needs_user_verification": ["subscription_identity", "later_refund_or_reactivation"],
                }
            reviews.append(review)
    return sorted(reviews, key=lambda review: review["charge"]["txn_id"])


def _cancelled_before(group, receipts, instances, projected_date):
    accounts = group["accounts"]
    if len(accounts) != 1:
        return False
    key = _matching_key(receipts, (group["canonical_name"].casefold(), accounts[0], group.get("subscription_ref")))
    receipt = receipts.get(key)
    return bool(receipt and len(instances.get(key, ())) == 1 and receipt["status"] == "confirmed"
                and projected_date > receipt["effective_at"].date())


def _annual_candidates(groups, catalog, subscriptions, receipts, instances, as_of, deadline):
    annual_names = {row["canonical_name"] for row in catalog if row.get("cycle") == "yearly"}
    projected_groups = {row["group_id"] for row in subscriptions if row.get("next_charge_date")}
    for group in groups:
        if group["group_id"] in projected_groups or group["canonical_name"] not in annual_names:
            continue
        charges = group["charges"]
        if len(charges) != 1:
            continue
        charge = charges[0]
        projected = add_years(charge["date"], 1)
        if as_of <= projected <= deadline and not _cancelled_before(group, receipts, instances, projected):
            yield {
                "candidate_id": "annual:" + group["group_id"], "service": group["canonical_name"],
                "reason": "single_annual_history", "date": projected,
                "amount_twd": charge["amount_twd"], "evidence_txn_ids": [charge["txn_id"]],
            }


def _choose_question(pending, threshold):
    """Choose the smallest worst-case confirmation tree for a short candidate list."""
    if len(pending) > 8:
        return pending[0]

    @lru_cache(maxsize=None)
    def solve(amounts, remaining):
        if remaining < 0 or sum(amounts) <= remaining:
            return 0, 0, None
        options = []
        for index, amount in enumerate(amounts):
            rest = amounts[:index] + amounts[index + 1:]
            before, before_total, _ = solve(rest, remaining)
            after, after_total, _ = solve(rest, remaining - amount)
            options.append((1 + max(before, after), 2 ** len(amounts) + before_total + after_total, index))
        return min(options)

    _, _, best = solve(tuple(Decimal(str(row["amount_twd"])) for row in pending), threshold)
    return pending[best]


def _budget_review(result, catalog, receipts, budget, as_of, coverage):
    if not isinstance(budget, dict):
        raise ValueError("budget 必須為物件。")
    cap = budget.get("amount_twd")
    if type(cap) not in (int, float) or cap < 0 or (isinstance(cap, float) and not isfinite(cap)):
        raise ValueError("budget.amount_twd 必須是有效的非負臺幣金額。")
    try:
        deadline = date.fromisoformat(budget.get("deadline"))
    except (TypeError, ValueError) as error:
        raise ValueError("budget.deadline 必須為 YYYY-MM-DD。") from error
    if not as_of <= deadline <= as_of + timedelta(days=config.UPCOMING_DEFAULT_DAYS):
        raise ValueError("預算截止日須在基準日到未來 30 天內。")
    answers = budget.get("renewal_answers", {})
    if not isinstance(answers, dict) or any(type(value) is not bool for value in answers.values()):
        raise ValueError("budget.renewal_answers 必須以候選 ID 對應 true 或 false。")

    subscriptions = result["subscriptions"]
    by_id = {row["sub_id"]: row for row in subscriptions}
    by_group = {row["group_id"]: row for row in result["groups"]}
    instances = _subscription_instances(result["transactions_annotated"])
    candidates = list(_annual_candidates(result["groups"], catalog, subscriptions, receipts, instances, as_of, deadline))
    projected = []
    for row in result.get("cashflow_forecast", result["upcoming_charges"]):
        if row["date"] > deadline:
            continue
        sub = by_id[row["sub_id"]]
        if _cancelled_before(by_group[sub["group_id"]], receipts, instances, row["date"]):
            continue
        conditional = row.get("status") == "conditional_renewal"
        trial = "trial_to_paid" in row["badges"]
        if conditional or (sub["status"] == "suspected" and trial):
            candidate = next((item for item in candidates if item["candidate_id"] == sub["stable_sub_id"]), None)
            if candidate:
                combined = Decimal(str(candidate["amount_twd"])) + Decimal(str(row["expected_amount_twd"]))
                candidate["amount_twd"] = float(combined)
                continue
            candidates.append({
                "candidate_id": sub["stable_sub_id"], "service": sub["canonical_name"],
                "reason": "trial_renewal_uncertain" if trial else "recurrence_uncertain", "date": row["date"],
                "amount_twd": row["expected_amount_twd"],
                "evidence_txn_ids": (sub["evidence_txn_ids"].get("trial_to_paid")
                                     or sub["classification_evidence_txn_ids"]),
            })
            if sub["sub_id"] in answers and sub["stable_sub_id"] not in answers:
                answers = {**answers, sub["stable_sub_id"]: answers[sub["sub_id"]]}
        else:
            projected.append(Decimal(str(row["expected_amount_twd"])))

    pending = sorted(
        (row for row in candidates if row["candidate_id"] not in answers),
        key=lambda row: (-row["amount_twd"], row["date"], row["candidate_id"]),
    )
    low = sum(projected, Decimal(0)) + sum(
        (Decimal(str(row["amount_twd"])) for row in candidates if answers.get(row["candidate_id"])), Decimal(0)
    )
    high = low + sum((Decimal(str(row["amount_twd"])) for row in pending), Decimal(0))
    threshold = Decimal(str(cap))
    question = None
    if low > threshold:
        status = "projected_over_budget"
    elif coverage not in ("demo_reference", "full_simulated_scope"):
        status = "coverage_limited"
    elif high > threshold:
        status = "confirmation_needed"
        question = _choose_question(pending, threshold - low)
    else:
        status = "projected_within_budget"
    return {
        "status": status, "deadline": deadline, "budget_twd": cap,
        "observed_projection_min_twd": float(low), "observed_projection_max_twd": float(high),
        "next_question": question,
    }


def analyze_renewal_firewall(result, catalog, as_of, options=None, coverage="limited"):
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise ValueError("renewal_firewall 必須為物件。")
    receipts = _receipt_index(options.get("cancellation_receipts", []))
    authorizations = _authorization_index(options.get("authorization_rules", []))
    transactions = result["transactions_annotated"]
    routes = [
        {"sub_id": row["sub_id"], "service": row["canonical_name"], "signal": flag,
         "route": REVIEW_ROUTES[flag], "evidence_txn_ids": row["evidence_txn_ids"].get(flag, []),
         "details": row["flag_details"].get(flag, {})}
        for row in result["subscriptions"] for flag in row["flags"] if flag in REVIEW_ROUTES
    ]
    return {
        "coverage": coverage,
        "cancellation_reviews": _check_cancellations(transactions, receipts) if receipts else [],
        "authorization_reviews": _check_authorizations(transactions, authorizations, receipts) if authorizations else [],
        "transaction_risk": review_transaction_risk(transactions, as_of),
        "budget_review": _budget_review(result, catalog, receipts, options["budget"], as_of, coverage)
        if "budget" in options else None,
        "triage": routes,
    }
