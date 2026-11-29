"""Generate all deterministic mock financial data files."""

import argparse
import csv
import json
import random
import calendar
from datetime import date, timedelta
from pathlib import Path

import config

TRANSACTION_FIELDS = [
    "txn_id", "account_id", "posted_date", "txn_date", "amount_twd",
    "orig_amount", "orig_currency", "raw_description", "merchant_code",
    "channel", "is_refund", "source",
]
TRUTH_FIELDS = ["txn_id", "truth_type", "canonical_name", "gt_id", "trap_ids"]
SUBSCRIPTION_FIELDS = [
    "gt_id", "canonical_name", "category", "cycle", "expected_class",
    "actionability", "expected_status", "expected_flags", "expected_verdict",
    "expected_next_charge_date", "expected_annual_cost_twd", "trap_ids", "notes",
]


def parse_date(value):
    return date.fromisoformat(value)


def shift_weekend(value):
    while value.weekday() >= 5:
        value += timedelta(days=1)
    return value


def month_dates():
    current = date(config.DATA_START.year, config.DATA_START.month, 1)
    while current <= config.DEMO_TODAY:
        last_day = calendar.monthrange(current.year, current.month)[1]
        yield current.year, current.month, last_day
        if current.month == 12:
            current = date(current.year + 1, 1, 1)
        else:
            current = date(current.year, current.month + 1, 1)


def date_in_month(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def add_transaction(records, account_id, txn_date, amount, raw, channel,
                    truth_type, canonical_name, gt_id="", trap_ids="",
                    posted_date=None, orig_amount="", orig_currency="",
                    merchant_code=""):
    if posted_date is None:
        posted_date = txn_date
    records.append({
        "account_id": account_id,
        "txn_date": txn_date,
        "posted_date": posted_date,
        "amount_twd": int(amount),
        "orig_amount": orig_amount,
        "orig_currency": orig_currency,
        "raw_description": raw,
        "merchant_code": merchant_code,
        "channel": channel,
        "is_refund": amount < 0,
        "truth_type": truth_type,
        "canonical_name": canonical_name,
        "gt_id": gt_id,
        "trap_ids": trap_ids,
    })


def generate_subscription_transactions(records, rng):
    for service in config.SUBSCRIPTIONS:
        if service["name"] == "Switch Online":
            for historical_date in config.HISTORICAL_SUBSCRIPTION_DATES[service["name"]]:
                add_transaction(
                    records, service["account"], historical_date, service["amount"],
                    service["raw"], service["channel"], "subscription_history",
                    service["name"], service["gt_id"], service["trap_ids"],
                )
            continue

        for year, month, _ in month_dates():
            charge_date = date_in_month(year, month, service["day"])
            if service["channel"] == "auto_debit":
                charge_date = shift_weekend(charge_date)
            if charge_date > config.DEMO_TODAY:
                continue

            amount = service["amount"]
            original_amount = ""
            original_currency = ""
            if service["name"] == "Notion":
                amount, original_amount, original_currency = config.NOTION_CHARGES[(year, month)]
            elif service["name"] == "Canva Pro":
                if (year, month) == config.CANVA_TRIAL_MONTH:
                    amount = 0
                elif (year, month) == config.CANVA_PAID_MONTH:
                    amount = service["amount"]
                else:
                    continue
            elif service["name"] == "○○基金會定期捐款" and charge_date > config.DEMO_TODAY:
                continue

            raw = service["raw"]
            if service["name"] == "Spotify":
                suffix = "".join(
                    rng.choice(config.RANDOM_SUFFIX_ALPHABET)
                    for _ in range(config.SPOTIFY_SUFFIX_LENGTH)
                )
                raw = "SPOTIFY P" + suffix
            elif service["name"] == "Canva Pro":
                merchant_suffix = "".join(
                    rng.choice(config.RANDOM_SUFFIX_ALPHABET)
                    for _ in range(config.CANVA_MERCHANT_SUFFIX_LENGTH)
                )
                terminal_suffix = "".join(
                    rng.choice(config.RANDOM_SUFFIX_ALPHABET)
                    for _ in range(config.CANVA_TERMINAL_SUFFIX_LENGTH)
                )
                raw = "CANVA*" + merchant_suffix + "-" + terminal_suffix

            truth_type = "trial_auth" if service["name"] == "Canva Pro" and amount == 0 else "subscription_charge"
            posted_date = charge_date
            if service["name"] == "Netflix" and (year, month) == config.NETFLIX_LATE_POSTING_MONTH:
                posted_date = charge_date + timedelta(days=config.NETFLIX_POSTING_DELAY_DAYS)
            add_transaction(
                records, service["account"], charge_date, amount, raw,
                service["channel"], truth_type, service["name"], service["gt_id"],
                service["trap_ids"], posted_date, original_amount, original_currency,
            )

    disney = next(item for item in config.SUBSCRIPTIONS if item["name"] == "Disney+")
    add_transaction(
        records, disney["account"], config.DISNEY_DUPLICATE_DATE, disney["amount"],
        disney["raw"], disney["channel"], "duplicate_charge", disney["name"],
        disney["gt_id"],
    )


def generate_special_transactions(records, rng):
    cases = config.NOISE_CASES
    for value in cases["transit_topup"]["dates"]:
        add_transaction(records, "card_b", parse_date(value), cases["transit_topup"]["amount"],
                        "悠遊卡自動加值", "card", "regular_non_subscription",
                        cases["transit_topup"]["canonical_name"], "GT_TOPUP", "T8")
    for value in cases["same_amount_trap"]["dates"]:
        txn_date = parse_date(value)
        posted_date = txn_date
        if rng.random() < config.DELAYED_POSTING_PROBABILITY and txn_date < config.DEMO_TODAY:
            posted_date += timedelta(days=config.POSTING_DELAY_DAYS)
        add_transaction(records, "card_a", parse_date(value), cases["same_amount_trap"]["amount"],
                        "○○小吃店", "card", "noise",
                        cases["same_amount_trap"]["canonical_name"], "GT_T9", "T9",
                        posted_date=posted_date)
    for value in cases["rent"]["dates"]:
        add_transaction(records, "bank_main", parse_date(value), cases["rent"]["amount"],
                        "轉帳 房租", "transfer", "fixed_expense",
                        cases["rent"]["canonical_name"], "GT_RENT")
    for value in cases["linguago"]["dates"]:
        add_transaction(records, "card_b", parse_date(value), cases["linguago"]["amount"],
                        "LINGUAGO*SUBSCR", "card", "ended_subscription_charge",
                        cases["linguago"]["canonical_name"], "GT16")
    for value in cases["usage_signal"]["dates"]:
        low, high = cases["usage_signal"]["amount"]
        add_transaction(records, "card_b", parse_date(value), rng.randint(low, high),
                        "FOODPANDA", "card", "usage_signal",
                        cases["usage_signal"]["canonical_name"])
    injection = cases["injection"]
    add_transaction(records, "card_b", parse_date(injection["date"]), injection["amount"],
                    injection["raw"], "card", "injection_test", injection["canonical_name"])
    aggregate = cases["aggregate_noise"]
    aggregate_date = parse_date(aggregate["date"])
    aggregate_posted = aggregate_date
    if rng.random() < config.DELAYED_POSTING_PROBABILITY and aggregate_date < config.DEMO_TODAY:
        aggregate_posted += timedelta(days=config.POSTING_DELAY_DAYS)
    add_transaction(records, "card_b", parse_date(aggregate["date"]), aggregate["amount"],
                    "APPLE.COM/BILL", "card", "noise", aggregate["canonical_name"],
                    "", "T13", posted_date=aggregate_posted)
    refund = cases["refund"]
    add_transaction(records, "card_a", parse_date(refund["date"]), refund["amount"],
                    refund["raw"], "card", "refund", refund["canonical_name"])


def generate_random_noise(records, rng):
    forbidden = set(config.FORBIDDEN_NOISE_AMOUNTS)
    for year, month, month_end in month_dates():
        start = date(year, month, 1)
        end = min(date(year, month, month_end), config.DEMO_TODAY)
        available_days = (end - start).days + 1
        for kind in config.NOISE_MERCHANTS:
            count = rng.randint(*kind["count"])
            if kind["category"] == "藥局診所" and count == 0:
                continue
            used_days = set()
            high_speed_count = 0
            for _ in range(count):
                merchant = rng.choice(kind["names"])
                if (kind["category"] == "交通"
                        and high_speed_count >= config.HIGH_SPEED_RAIL_MAX_PER_MONTH):
                    merchant = rng.choice(["台灣大車隊", "Uber"])
                if kind["category"] == "交通" and merchant == "台灣高鐵":
                    high_speed_count += 1
                # Prevent a merchant's noisy dates from looking like a monthly cycle.
                for attempt in range(config.NOISE_DATE_ATTEMPTS):
                    day_offset = rng.randrange(available_days)
                    candidate = start + timedelta(days=day_offset)
                    if candidate not in used_days:
                        used_days.add(candidate)
                        break
                else:
                    candidate = start + timedelta(days=rng.randrange(available_days))

                if kind["category"] == "交通" and merchant == "台灣高鐵":
                    amount = rng.randint(*config.HIGH_SPEED_RAIL_AMOUNT)
                else:
                    amount = rng.randint(*kind["amount"])
                while amount in forbidden:
                    amount = rng.randint(*kind["amount"])
                account_id = rng.choice(["card_a", "card_b"])
                posted_date = candidate
                if rng.random() < config.DELAYED_POSTING_PROBABILITY and candidate < config.DEMO_TODAY:
                    posted_date = candidate + timedelta(days=config.POSTING_DELAY_DAYS)
                add_transaction(
                    records, account_id, candidate, amount, merchant, "card",
                    "noise", merchant, posted_date=posted_date,
                    merchant_code=kind["mcc"],
                )


def assign_ids_and_mcc(records, rng):
    records.sort(key=lambda row: (
        row["posted_date"], row["account_id"], row["txn_date"],
        row["raw_description"], row["amount_twd"],
    ))
    for index, row in enumerate(records, 1):
        row["txn_id"] = "T%05d" % index
        assigned_mcc = row["merchant_code"] or mcc_for(row["canonical_name"])
        row["merchant_code"] = ""
        if rng.random() >= config.MISSING_MCC_PROBABILITY:
            row["merchant_code"] = assigned_mcc
    return records


def mcc_for(canonical_name):
    if canonical_name in ("房租",):
        return "6513"
    if canonical_name in ("Netflix", "Disney+", "myVideo", "Spotify", "YouTube Premium", "iCloud+", "Notion", "Canva Pro", "Switch Online"):
        return "4899"
    if canonical_name == "○○健身房月費":
        return "7997"
    if canonical_name == "○○人壽醫療險":
        return "6300"
    if canonical_name == "○○基金會定期捐款":
        return "8398"
    if canonical_name == "○○電信月租":
        return "4814"
    if canonical_name == "○○日報數位版":
        return "5968"
    if canonical_name == "foodpanda pro":
        return "5812"
    return "5999"


def write_csv(path, fieldnames, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def generate(output_dir):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(config.SEED)
    records = []
    generate_subscription_transactions(records, rng)
    generate_special_transactions(records, rng)
    generate_random_noise(records, rng)
    assign_ids_and_mcc(records, rng)

    transaction_rows = []
    truth_rows = []
    for row in records:
        is_refund = "true" if row["is_refund"] else "false"
        transaction_rows.append({
            "txn_id": row["txn_id"],
            "account_id": row["account_id"],
            "posted_date": row["posted_date"].isoformat(),
            "txn_date": row["txn_date"].isoformat(),
            "amount_twd": row["amount_twd"],
            "orig_amount": row["orig_amount"],
            "orig_currency": row["orig_currency"],
            "raw_description": row["raw_description"],
            "merchant_code": row["merchant_code"],
            "channel": row["channel"],
            "is_refund": is_refund,
            "source": "mock",
        })
        truth_rows.append({
            "txn_id": row["txn_id"],
            "truth_type": row["truth_type"],
            "canonical_name": row["canonical_name"],
            "gt_id": row["gt_id"],
            "trap_ids": row["trap_ids"],
        })

    account_rows = [
        dict(account, issuer="", benefit_id="")
        for account in config.ACCOUNTS
    ]
    write_csv(output_dir / "accounts.csv",
              ["account_id", "type", "display_name", "issuer", "benefit_id"], account_rows)
    write_csv(output_dir / "transactions_mock.csv", TRANSACTION_FIELDS, transaction_rows)
    with (output_dir / "transactions_mock.json").open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(transaction_rows, stream, ensure_ascii=False, indent=2)
        stream.write("\n")

    alias_rows = [
        {"pattern": pattern, "canonical_name": canonical, "category": category,
         "is_subscription_hint": str(hint), "source": "manual"}
        for pattern, canonical, category, hint in config.ALIAS_ROWS
    ]
    write_csv(output_dir / "merchant_alias.csv",
              ["pattern", "canonical_name", "category", "is_subscription_hint", "source"],
              alias_rows)

    group_rows = []
    for group in config.OVERLAP_GROUPS:
        for canonical in group["canonical_names"]:
            group_rows.append({
                "group_id": group["group_id"], "group_name": group["group_name"],
                "canonical_name": canonical, "mode": group["mode"],
            })
    write_csv(output_dir / "overlap_groups.csv",
              ["group_id", "group_name", "canonical_name", "mode"], group_rows)
    write_csv(output_dir / "bundle_rules.csv",
              ["rule_id", "covering_service", "covered_service", "note"],
              [config.BUNDLE_RULE])
    write_csv(output_dir / "subscription_catalog.csv",
              ["canonical_name", "aliases", "billing_descriptions", "category",
               "typical_prices_twd", "cycle", "cancel_url", "overlap_group",
               "bundle_relationships", "catalog_version", "promo_price_twd",
               "promo_periods", "regular_price_twd", "promo_start_date", "note"],
              config.SUBSCRIPTION_CATALOG)
    write_csv(output_dir / "ground_truth_transactions.csv", TRUTH_FIELDS, truth_rows)

    subscription_rows = []
    for service in config.SUBSCRIPTIONS:
        subscription_rows.append({
            "gt_id": service["gt_id"],
            "canonical_name": service["name"],
            "category": service["category"],
            "cycle": service["cycle"],
            "expected_class": service["class"],
            "actionability": service["actionability"],
            "expected_status": service["status"],
            "expected_flags": service["flags"] or "無",
            "expected_verdict": service["verdict"],
            "expected_next_charge_date": service["next"] or "無",
            "expected_annual_cost_twd": service["annual"],
            "trap_ids": service["trap_ids"],
            "notes": service["notes"],
        })
    subscription_rows.extend([
        {"gt_id": "GT16", "canonical_name": "LINGUAGO", "category": "unknown",
         "cycle": "monthly", "expected_class": "subscription", "actionability": "full",
         "expected_status": "ended", "expected_flags": "無", "expected_verdict": "n/a",
         "expected_next_charge_date": "無", "expected_annual_cost_twd": 0,
         "trap_ids": "", "notes": "商家刻意未收錄於 merchant_alias.csv"},
        {"gt_id": "GT_RENT", "canonical_name": "房租", "category": "房租",
         "cycle": "monthly", "expected_class": "fixed_expense", "actionability": "protected",
         "expected_status": "active", "expected_flags": "無", "expected_verdict": "keep",
         "expected_next_charge_date": "2026-12-01", "expected_annual_cost_twd": 144000,
         "trap_ids": "", "notes": ""},
        {"gt_id": "GT_TOPUP", "canonical_name": "悠遊卡自動加值", "category": "交通儲值",
         "cycle": "irregular", "expected_class": "not_subscription", "actionability": "full",
         "expected_status": "n/a", "expected_flags": "無", "expected_verdict": "n/a",
         "expected_next_charge_date": "無", "expected_annual_cost_twd": 0,
         "trap_ids": "T8", "notes": ""},
        {"gt_id": "GT_T9", "canonical_name": "○○小吃店", "category": "餐飲",
         "cycle": "irregular", "expected_class": "not_subscription", "actionability": "full",
         "expected_status": "n/a", "expected_flags": "無", "expected_verdict": "n/a",
         "expected_next_charge_date": "無", "expected_annual_cost_twd": 0,
         "trap_ids": "T9", "notes": "同金額巧合"},
    ])
    write_csv(output_dir / "ground_truth_subscriptions.csv",
              SUBSCRIPTION_FIELDS, subscription_rows)
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(Path(__file__).resolve().parent / config.OUTPUT_DIR))
    args = parser.parse_args()
    records = generate(args.output_dir)
    print("Generated %d transactions in %s" % (len(records), Path(args.output_dir).resolve()))


if __name__ == "__main__":
    main()
