"""Merchant cleanup, alias resolution, fallback grouping, and aggregator clusters."""

import re
import statistics
import unicodedata
from hashlib import sha256

from engine import config
from engine.llm_stub import classify_merchant
from engine.knowledge import generic_billing_provider, match_catalog, match_feedback


def clean_description(raw):
    normalized = unicodedata.normalize("NFKC", str(raw or ""))
    return " ".join(normalized.strip().split())


def fallback_key(description):
    text = clean_description(description).upper()
    tokens = []
    for token in text.split():
        if (len(token) >= config.FALLBACK_NUMERIC_TOKEN_MIN_LENGTH
                and any(character.isdigit() for character in token)):
            continue
        tokens.append(token)
    text = " ".join(tokens)
    suffix_pattern = "(?:" + "|".join(config.FALLBACK_TERMINAL_SUFFIXES) + ")$"
    text = re.sub(suffix_pattern, "", text, flags=re.IGNORECASE)
    text = re.sub(config.FALLBACK_TRAILING_CHARACTERS, "", text)
    return " ".join(text.split())


def _is_true(value):
    return str(value).strip().lower() in config.TRUE_VALUES


def _alias_source(row):
    return row.get("source") or "manual"


def _aggregator_alias(row):
    return any(
        row["pattern"].strip().lower() == pattern.strip().lower()
        for pattern in config.AGGREGATOR_PATTERNS
    )


def _cluster_aggregator(rows):
    ordered = sorted(
        rows,
        key=lambda row: (
            row["amount_twd"],
            row.get("date", row.get("txn_date")),
            row["txn_id"],
        ),
    )
    clusters = []
    for row in ordered:
        if not clusters:
            clusters.append([row])
            continue
        current = clusters[-1]
        center = statistics.median(item["amount_twd"] for item in current)
        relative_delta = abs(row["amount_twd"] - center) / abs(center) if center else float("inf")
        if relative_delta > config.AGGREGATOR_CLUSTER_TOLERANCE:
            clusters.append([row])
        else:
            current.append(row)

    assignments = {}
    for cluster in clusters:
        center = int(round(statistics.median(item["amount_twd"] for item in cluster)))
        for row in cluster:
            assignments[row["txn_id"]] = "%s%s%d" % (
                row["canonical_name"], config.AGGREGATOR_GROUP_SEPARATOR, center
            )
    return assignments


def normalize_transactions(transactions, aliases, catalog=None, feedback_rules=None):
    """Return enriched transaction rows and sorted unresolved merchant counts."""
    ordered_aliases = sorted(aliases, key=lambda row: (-len(row["pattern"]), row["pattern"]))
    compiled = [
        (row, re.compile(row["pattern"], re.IGNORECASE))
        for row in ordered_aliases
    ]
    results = []
    unresolved_counts = {}
    aggregator_ids = set()

    for transaction in transactions:
        cleaned = clean_description(transaction["raw_description"])
        generic_provider = generic_billing_provider(cleaned)
        knowledge = match_catalog(
            cleaned, catalog or [], amount=transaction.get("amount_twd")
        )
        match = next(
            ((alias, regex) for alias, regex in compiled if regex.search(cleaned)),
            None,
        )
        if match and not generic_provider:
            knowledge = {"match": None, "candidates": [], "generic_provider": None}
        if match:
            alias = match[0]
            canonical = alias["canonical_name"]
            category = alias["category"]
            hint_value = alias.get("is_subscription_hint")
            hint = None if hint_value in (None, "") else _is_true(hint_value)
            source = _alias_source(alias)
            group_id = canonical
            if _aggregator_alias(alias):
                aggregator_ids.add(transaction["txn_id"])
        else:
            catalog_match = knowledge.get("match")
            if catalog_match:
                canonical = catalog_match["canonical_name"]
                category = catalog_match["category"]
                hint = True
                source = "knowledge"
                group_id = canonical
            else:
                fallback = fallback_key(cleaned)
                # Keep the classifier seam while intentionally using the current stub result.
                classification = classify_merchant(cleaned, transaction.get("amount_twd"))
                canonical = fallback
                category = classification["category"]
                hint = classification["is_subscription_hint"]
                source = "unresolved"
                group_id = fallback

        feedback = match_feedback(canonical, feedback_rules)
        if feedback:
            action = feedback.get("action")
            if action == "not_subscription":
                hint = False
                source = "user_feedback"
            elif action == "service" and feedback.get("service_name"):
                canonical = str(feedback["service_name"]).strip()
                if not canonical:
                    feedback = None
                else:
                    catalog_row = next(
                        (row for row in catalog or ()
                         if row.get("canonical_name") == canonical),
                        None,
                    )
                    category = (
                        catalog_row.get("category") or "unknown"
                        if catalog_row else "unknown"
                    )
                    hint = True
                    source = "user_feedback"
            else:
                feedback = None
            group_id = canonical

        if source == "unresolved":
            unresolved_counts[canonical] = unresolved_counts.get(canonical, 0) + 1

        result = dict(transaction)
        result.update({
            "clean_description": cleaned,
            "group_id": group_id,
            "canonical_name": canonical,
            "category": category,
            "is_subscription_hint": hint,
            "alias_source": source,
            "knowledge_match": knowledge.get("match"),
            "knowledge_candidates": knowledge.get("candidates", []),
            "generic_provider": generic_provider,
            "user_feedback": feedback,
            "is_duplicate": False,
            "duplicate_of": "",
            "is_zero_amount": transaction["amount_twd"] == 0,
        })
        results.append(result)

    aggregator_rows = {}
    for result in results:
        instance = result.get("subscription_ref")
        if instance:
            # References are scoped to an account and bank source, which may reuse values elsewhere.
            scope = (result.get("source_scope", result.get("source_id")), result.get("account_id"), instance)
            suffix = sha256(repr(scope).encode("utf-8")).hexdigest()[:24]
            result["group_id"] = f"{result['group_id']}#subscription-{suffix}"
        elif result["txn_id"] in aggregator_ids:
            aggregator_rows.setdefault(result["canonical_name"], []).append(result)
    for rows in aggregator_rows.values():
        assignments = _cluster_aggregator(rows)
        for result in rows:
            result["group_id"] = assignments[result["txn_id"]]

    unresolved = [
        {"fallback_key": key, "count": unresolved_counts[key]}
        for key in sorted(unresolved_counts)
    ]
    return results, unresolved
