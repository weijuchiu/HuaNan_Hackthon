"""Shared thresholds and defaults for the recognition pipeline."""

from datetime import date

CYCLE_RANGES = {
    "monthly": (25, 35),
    "quarterly": (85, 97),
    "yearly": (355, 375),
}
DAY_DEVIATION_MAX = 3
CYCLE_MIN_CHARGES = 2
CYCLE_LOW_SAMPLE_CHARGES = 2
DUPLICATE_WINDOW_DAYS = 3
DUPLICATE_MIN_SAME_AMOUNT = 3
CROSS_SOURCE_DUPLICATE_WINDOW_DAYS = 7
CROSS_SOURCE_DUPLICATE_RELATIVE_TOLERANCE = 0.02
MIN_CHARGE_AMOUNT = 0
DAILY_SPEND_MCCS = {"5411", "5499", "5541", "5542", "5812", "5813", "5814"}
ZERO_AMOUNT = 0
AGGREGATOR_CLUSTER_TOLERANCE = 0.02
AGGREGATOR_PATTERNS = [r"APPLE\.COM/BILL"]
AGGREGATOR_GROUP_SEPARATOR = "#"
FALLBACK_NUMERIC_TOKEN_MIN_LENGTH = 4
FALLBACK_TERMINAL_SUFFIXES = [r"\*SUBSCR", r" SUBSCR"]
FALLBACK_TRAILING_CHARACTERS = r"[\*#\-_ ]+$"
AMOUNT_STABLE_MAX = 0.02
AMOUNT_CHANGE_MIN = 0.05
AMOUNT_MIN_CHARGES = 2
LATEST_CHANGE_MIN_CHARGES = 3
LATEST_CHANGE_TWO_CHARGE_MINIMUM = 2
ANNUAL_MULTIPLIER = {
    "monthly": 12,
    "quarterly": 4,
    "yearly": 1,
}
DATE_FIELD_PRIORITY = ["txn_date", "posted_date"]
DEFAULT_OUTPUT = "engine_output"
LLM_CACHE_PATH = "engine/cache/merchant_llm_cache.json"
TRUE_VALUES = {"true", "1", "yes", "y"}
FALSE_VALUES = {"false", "0", "no", "n", ""}

AS_OF = date(2026, 11, 5)
SCORE_ACTIVE_MIN = 75
SCORE_SUSPECTED_MIN = 50
CAP_SCORE = 49
OCCURRENCE_SCORE = {
    "quarterly_yearly": {"two_or_more": 25, "one": 5},
    "other": {"three_or_more": 25, "two": 15, "one": 5},
}
REGULARITY_SCORE = {
    "all_fit": 25,
    "partial_fit": 15,
    "day_drift": 15,
    "none": 0,
}
CHANNEL_SCORE = {"auto_debit": 10, "card": 5, "transfer": 3, "unknown": 5}
PRIOR_SCORE = {True: 20, None: 8, False: 0}
STABILITY_SCORE = {
    "stable": 20,
    "price_change": 12,
    "unstable": 0,
    "single": 10,
    "small_fluctuation": 20,
}
TRIAL_WINDOW_DAYS = 40
TRIAL_BONUS = 15
CYCLE_DAYS = {"monthly": 30, "quarterly": 90, "yearly": 365}
ENDED_FACTOR = 1.5
ACTIONABILITY = {
    "full": ["影音串流", "音樂", "雲端", "SaaS", "外送會員", "運動", "新聞", "遊戲"],
    "limited": ["電信"],
    "protected": ["保險", "捐款", "房租", "貸款"],
}
FIXED_EXPENSE_CATEGORIES = ["房租", "貸款"]
UNKNOWN_USAGE_CATEGORIES = ["運動"]
USAGE_SIGNAL_MAP = {
    "foodpanda pro": {"signal_canonical": "FOODPANDA（一般訂單，非 PRO）", "label": "外送訂單"},
}
USAGE_WINDOW_DAYS = 30
ANNUAL_UPCOMING_DAYS = 14
REMINDER_LEAD_DAYS = {
    "annual_charge": 14,
    "promo_ending": 14,
    "price_up": 14,
    "trial_to_paid": 30,
    "duplicate_charge": 30,
}
REMINDER_TYPE_ORDER = [
    "promo_ending", "annual_charge", "price_up", "trial_to_paid", "duplicate_charge",
]
UPCOMING_DEFAULT_DAYS = 30
REASON_PRIORITY = [
    "cross_source_duplicate", "bundle_covered", "bundle_possible", "low_usage_strong", "promo_ending", "price_up",
    "annual_upcoming", "trial_to_paid", "overlap", "low_usage_unknown",
]
FLAG_SEVERITY = {
    "bundle_covered": "high",
    "bundle_possible": "medium",
    "low_usage_strong": "high",
    "overlap": "medium",
    "price_up": "medium",
    "promo_ending": "medium",
    "trial_to_paid": "medium",
    "annual_upcoming": "medium",
    "low_usage_unknown": "medium",
    "duplicate_charge": "low",
    "cross_source_duplicate": "medium",
}
FLAG_VERDICT = {
    "bundle_covered": "cancel",
    "bundle_possible": "review",
    "low_usage_strong": "cancel",
    "overlap": "review",
    "price_up": "review",
    "promo_ending": "review",
    "trial_to_paid": "review",
    "annual_upcoming": "review",
    "low_usage_unknown": "review",
    "cross_source_duplicate": "review",
}
MAX_EVIDENCE_TXN_IDS = 6
RECENT_SIGNAL_EVIDENCE_COUNT = 3
DUPLICATE_REMINDER_WINDOW_DAYS = 30
