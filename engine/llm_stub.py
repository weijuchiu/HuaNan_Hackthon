"""Replaceable merchant classification interface; this stage never calls an LLM."""

from engine.config import LLM_CACHE_PATH


def classify_merchant(cleaned_description, amount):
    # TODO: Replace the stub with an approved classifier and cache results at LLM_CACHE_PATH.
    return {
        "category": "unknown",
        "is_subscription_hint": None,
        "confidence": 0.0,
        "source": "stub",
    }
