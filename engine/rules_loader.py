"""Load manually maintained engine rule tables."""

import csv
import hashlib
import json
from pathlib import Path


def _read_csv(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_rules(rules_dir):
    root = Path(rules_dir)
    overlap_groups = _read_csv(root / "overlap_groups.csv")
    bundle_rules = _read_csv(root / "bundle_rules.csv")
    subscription_catalog = _read_csv(root / "subscription_catalog.csv")
    cancellation_path = root / "cancellation_paths.json"
    cancellation_profiles = json.loads(cancellation_path.read_text(encoding="utf-8-sig")) if cancellation_path.exists() else {}
    for row in subscription_catalog:
        for field in (
            "aliases", "billing_descriptions", "category", "typical_prices_twd",
            "cycle", "cancel_url", "overlap_group", "bundle_relationships",
        ):
            row.setdefault(field, "")
        row.setdefault("catalog_version", "legacy")
    return {
        "overlap_groups": overlap_groups,
        "bundle_rules": bundle_rules,
        "subscription_catalog": subscription_catalog,
        "cancellation_profiles": cancellation_profiles,
        "usage_signal_map": {},
    }


def rule_revision(rules, aliases):
    tables = {key: rules[key] for key in ("overlap_groups", "bundle_rules", "subscription_catalog", "usage_signal_map", "cancellation_profiles")}
    snapshot = json.dumps(tables, sort_keys=True, ensure_ascii=False)
    snapshot += Path(aliases).read_text(encoding="utf-8-sig")
    snapshot += Path(__file__).with_name("config.py").read_text(encoding="utf-8")
    return hashlib.sha256(snapshot.encode("utf-8")).hexdigest()[:24]
