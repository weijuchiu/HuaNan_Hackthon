"""Deterministic subscription knowledge matching."""

import re
import unicodedata


GENERIC_BILLING_PROVIDERS = {
    "APPLE": ("APPLE.COM/BILL", "APPLE BILLING"),
    "GOOGLE": ("GOOGLE", "GOOGLE PLAY", "GOOGLE *"),
}
FUZZY_AUTO_MATCH_THRESHOLD = 0.84
FUZZY_AUTO_MATCH_MARGIN = 0.06
FUZZY_CANDIDATE_THRESHOLD = 0.42
MAX_CATALOG_CANDIDATES = 5
_REGION_AND_BILLING_TOKENS = {
    "BILL", "BILLING", "CARD", "COM", "INC", "LTD", "PAYMENT", "PURCHASE",
    "SAN", "FRANCISCO", "US", "USA", "TW", "TWN", "CA",
}


def normalize_billing_text(value):
    """Normalize merchant text while removing numeric and regional noise."""
    normalized = unicodedata.normalize("NFKC", str(value or "")).upper()
    tokens = re.findall(r"[A-Z0-9]+|[\u3400-\u9fff]+", normalized)
    return " ".join(
        token for token in tokens
        if not any(character.isdigit() for character in token)
        and token not in _REGION_AND_BILLING_TOKENS
    )


def _ngrams(value):
    compact = value.replace(" ", "")
    if not compact:
        return set()
    if len(compact) < 3:
        return {compact}
    return {
        compact[index:index + size]
        for size in (2, 3)
        for index in range(len(compact) - size + 1)
    }


def ngram_similarity(left, right):
    """Return Jaccard similarity over normalized character 2/3-grams."""
    left_grams = _ngrams(normalize_billing_text(left))
    right_grams = _ngrams(normalize_billing_text(right))
    if not left_grams or not right_grams:
        return 0.0
    return len(left_grams & right_grams) / len(left_grams | right_grams)


def generic_billing_provider(description):
    normalized = normalize_billing_text(description)
    compact = normalized.replace(" ", "")
    if compact.startswith("APPLE"):
        return "APPLE"
    if compact.startswith("GOOGLE"):
        return "GOOGLE"
    return None


def _split_values(value):
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split("|") if item.strip()]


def _prices(row):
    values = []
    for item in _split_values(row.get("typical_prices_twd")):
        try:
            values.append(float(item))
        except ValueError:
            continue
    regular = row.get("regular_price_twd")
    if regular not in (None, ""):
        try:
            values.append(float(regular))
        except (TypeError, ValueError):
            pass
    promo = row.get("promo_price_twd")
    if promo not in (None, ""):
        try:
            value = float(promo)
        except (TypeError, ValueError):
            pass
        else:
            if value > 0:
                values.append(value)
    return sorted(set(values))


def _amount_match(amount, row):
    if amount is None:
        return 0.0
    try:
        amount = float(amount)
    except (TypeError, ValueError):
        return 0.0
    prices = _prices(row)
    if not prices:
        return 0.0
    return max(
        max(0.0, 1.0 - abs(amount - price) / max(abs(price), 1.0))
        for price in prices
    )


def _row_names(row):
    return [
        row.get("canonical_name", ""),
        *_split_values(row.get("aliases")),
        *_split_values(row.get("billing_descriptions")),
    ]


def _candidate(row, confidence, match_type, matched_name="", amount_score=0.0,
               cycle_match=False):
    return {
        "canonical_name": row.get("canonical_name", ""),
        "category": row.get("category") or "unknown",
        "confidence": round(max(0.0, min(1.0, confidence)), 3),
        "match_type": match_type,
        "matched_name": matched_name,
        "amount_match": round(amount_score, 3),
        "cycle_match": bool(cycle_match),
        "rules_used": ["catalog:" + str(row.get("catalog_version") or "unversioned")],
    }


def match_catalog(description, catalog, amount=None, cycle_type=None):
    """Match a merchant description and return a bounded, stable candidate list."""
    provider = generic_billing_provider(description)
    candidates = []
    for row in catalog:
        name_score = max(
            (ngram_similarity(description, name) for name in _row_names(row)),
            default=0.0,
        )
        amount_score = _amount_match(amount, row)
        cycle_match = bool(
            cycle_type and row.get("cycle") == cycle_type
        )

        if provider:
            if amount_score < 0.97:
                continue
            confidence = (
                0.55 * amount_score + 0.45
                if cycle_match else 0.55 * amount_score + 0.15
            )
            candidates.append(_candidate(
                row, min(0.74, confidence), "generic_price_cycle",
                amount_score=amount_score, cycle_match=cycle_match,
            ))
            continue

        if name_score < FUZZY_CANDIDATE_THRESHOLD:
            continue
        confidence = (
            0.94 * name_score
            + 0.03 * amount_score
            + 0.03 * float(cycle_match)
        )
        matched_name = max(
            _row_names(row),
            key=lambda name: (ngram_similarity(description, name), str(name)),
            default="",
        )
        candidates.append(_candidate(
            row, confidence, "merchant_ngram", matched_name,
            amount_score, cycle_match,
        ))

    candidates.sort(key=lambda item: (-item["confidence"], item["canonical_name"]))
    candidates = candidates[:MAX_CATALOG_CANDIDATES]
    best = candidates[0] if candidates else None
    runner_up = next((item for item in candidates[1:] if item["canonical_name"] != best["canonical_name"]), None) if best else None
    match = (
        best if best and best["match_type"] == "merchant_ngram"
        and best["confidence"] >= FUZZY_AUTO_MATCH_THRESHOLD
        and (runner_up is None or round(best["confidence"] - runner_up["confidence"], 3) >= FUZZY_AUTO_MATCH_MARGIN)
        else None
    )
    return {
        "match": match,
        "candidates": candidates,
        "generic_provider": provider,
    }


def match_feedback(current_name, feedback_rules):
    """Return a locally supplied feedback rule for a normalized merchant name."""
    normalized = normalize_billing_text(current_name)
    for rule in feedback_rules or ():
        if normalize_billing_text(rule.get("match_name")) == normalized:
            return rule
    return None
