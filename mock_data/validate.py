"""Validate generated files against the mock-data specification."""

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import config


def read_csv(path):
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_data(output_dir):
    output_dir = Path(output_dir)
    transactions = read_csv(output_dir / "transactions_mock.csv")
    truth = read_csv(output_dir / "ground_truth_transactions.csv")
    subscriptions = read_csv(output_dir / "ground_truth_subscriptions.csv")
    aliases = read_csv(output_dir / "merchant_alias.csv")
    with (output_dir / "transactions_mock.json").open("r", encoding="utf-8") as stream:
        json_transactions = json.load(stream)
    return output_dir, transactions, truth, subscriptions, aliases, json_transactions


def validate(output_dir):
    output_dir, transactions, truth, subscriptions, aliases, json_transactions = load_data(output_dir)
    catalog = read_csv(output_dir / "subscription_catalog.csv")
    results = []

    def check(label, condition, detail=""):
        results.append((label, bool(condition), detail))

    truth_by_id = {row["txn_id"]: row for row in truth}
    tx_by_id = {row["txn_id"]: row for row in transactions}
    joined = [(tx, truth_by_id.get(tx["txn_id"], {})) for tx in transactions]
    dates_valid = True
    amounts_valid = True
    for tx, gt in joined:
        txn_date = date.fromisoformat(tx["txn_date"])
        posted_date = date.fromisoformat(tx["posted_date"])
        if txn_date > config.DEMO_TODAY or posted_date > config.DEMO_TODAY:
            dates_valid = False
        if gt.get("truth_type") != "subscription_history":
            if txn_date < config.DATA_START or posted_date < config.DATA_START:
                dates_valid = False
        amount = int(tx["amount_twd"])
        if tx["amount_twd"] != str(amount):
            amounts_valid = False
        if gt.get("truth_type") == "refund":
            if amount >= 0 or tx["is_refund"].lower() != "true":
                amounts_valid = False
        elif gt.get("truth_type") == "trial_auth":
            if amount != 0 or tx["is_refund"].lower() != "false":
                amounts_valid = False
        elif amount <= 0 or tx["is_refund"].lower() != "false":
            amounts_valid = False

    check("1. txn_id 唯一、金額為整數且退款符號正確",
          len(tx_by_id) == len(transactions) and amounts_valid,
          "交易筆數=%d" % len(transactions))
    check("2. 交易日期在允許區間內",
          dates_valid, "DEMO_TODAY=%s" % config.DEMO_TODAY.isoformat())
    csv_json_match = len(transactions) == len(json_transactions)
    if csv_json_match:
        for csv_row, json_row in zip(transactions, json_transactions):
            normalized = dict(json_row)
            normalized["amount_twd"] = str(normalized["amount_twd"])
            if csv_row != normalized:
                csv_json_match = False
                break
    check("3. transactions 與 ground truth txn_id 一一對應且 CSV/JSON 相同",
          set(tx_by_id) == set(truth_by_id) and len(truth_by_id) == len(truth)
          and csv_json_match)

    non_subscription_types = {
        "fixed_expense", "regular_non_subscription", "usage_signal",
        "injection_test", "refund", "noise",
    }
    non_subscription_count = sum(
        1 for row in truth if row["truth_type"] in non_subscription_types
    )
    noise_ratio = non_subscription_count / len(transactions) if transactions else 0
    check("4. 非訂閱交易比例至少 78%",
          noise_ratio >= config.NOISE_RATIO_MIN,
          "%.2f%% (%d/%d)" % (noise_ratio * 100, non_subscription_count, len(transactions)))

    netflix = [
        tx for tx, gt in joined
        if gt.get("canonical_name") == "Netflix" and tx["txn_date"] == "2026-09-05"
    ]
    check("5. Netflix 9/5 延後兩天入帳",
          len(netflix) == 1 and netflix[0]["posted_date"] == "2026-09-07")

    disney_oct = [
        tx for tx, gt in joined
        if gt.get("canonical_name") == "Disney+" and tx["txn_date"].startswith("2026-10")
    ]
    disney_ok = (
        len(disney_oct) == 2
        and Counter(tx["txn_date"] for tx in disney_oct) == Counter({"2026-10-10": 1, "2026-10-11": 1})
        and all(int(tx["amount_twd"]) == 289 for tx in disney_oct)
    )
    for month in ("2026-08", "2026-09"):
        disney_ok = disney_ok and sum(
            1 for tx, gt in joined
            if gt.get("canonical_name") == "Disney+" and tx["txn_date"].startswith(month)
        ) == 1
    check("6. Disney+ 重複扣款案例正確", disney_ok)

    notion = [
        tx for tx, gt in joined
        if gt.get("canonical_name") == "Notion"
    ]
    notion_ok = (
        len(notion) == 3
        and [tx["orig_amount"] for tx in notion] == ["8.00", "8.00", "10.00"]
        and [int(tx["amount_twd"]) for tx in notion] == [270, 273, 350]
        and all(tx["orig_currency"] == "USD" for tx in notion)
    )
    check("7. Notion 外幣原幣與臺幣金額正確", notion_ok)

    canva = [
        tx for tx, gt in joined
        if gt.get("canonical_name") == "Canva Pro"
    ]
    check("8. Canva 試用與付費交易正確",
          len(canva) == 2 and Counter(int(tx["amount_twd"]) for tx in canva) == Counter({0: 1, 389: 1}))

    switch = [
        date.fromisoformat(tx["txn_date"]) for tx, gt in joined
        if gt.get("canonical_name") == "Switch Online"
    ]
    switch_ok = (
        switch == [date(2024, 11, 18), date(2025, 11, 18)]
        and (switch[1] - switch[0]).days == 365
    )
    check("9. Switch Online 僅有指定的兩筆歷史交易", switch_ok)

    gym_dates = sorted(
        tx["txn_date"] for tx, gt in joined
        if gt.get("canonical_name") == "○○健身房月費"
    )
    telecom_dates = sorted(
        tx["txn_date"] for tx, gt in joined
        if gt.get("canonical_name") == "○○電信月租"
    )
    check("10. 健身房與電信自動扣款日期正確",
          gym_dates == ["2026-08-03", "2026-09-01", "2026-10-01", "2026-11-02"]
          and telecom_dates == ["2026-08-25", "2026-09-25", "2026-10-26"])

    usage_dates = [
        date.fromisoformat(tx["txn_date"]) for tx, gt in joined
        if gt.get("truth_type") == "usage_signal"
    ]
    usage_counts = Counter(value.strftime("%Y-%m") for value in usage_dates)
    check("11. FOODPANDA 一般訂單月筆數正確",
          usage_counts == Counter({"2026-08": 4, "2026-09": 2}))

    topups = sorted(
        date.fromisoformat(tx["txn_date"]) for tx, gt in joined
        if gt.get("truth_type") == "regular_non_subscription"
        and gt.get("canonical_name") == "悠遊卡自動加值"
    )
    topup_gaps = [(topups[i + 1] - topups[i]).days for i in range(len(topups) - 1)]
    check("12. 悠遊卡自動加值間隔不規律",
          len(topup_gaps) == 2 and all(gap < 25 or gap > 35 for gap in topup_gaps),
          "間隔=%s" % topup_gaps)

    by_merchant = defaultdict(list)
    for tx, gt in joined:
        if gt.get("truth_type") == "noise":
            by_merchant[gt.get("canonical_name", "")].append(tx)
    periodic_noise = []
    for merchant, rows in by_merchant.items():
        if merchant in ("○○小吃店", "房租", "APPLE.COM/BILL"):
            continue
        ordered = sorted(rows, key=lambda row: row["txn_date"])
        if len(ordered) < 3:
            continue
        merchant_dates = [date.fromisoformat(row["txn_date"]) for row in ordered]
        gaps = [(merchant_dates[i + 1] - merchant_dates[i]).days
                for i in range(len(merchant_dates) - 1)]
        amounts = [int(row["amount_twd"]) for row in ordered]
        close_amounts = (max(amounts) - min(amounts)) / (sum(amounts) / len(amounts)) <= 0.02
        if all(25 <= gap <= 35 for gap in gaps) and close_amounts:
            periodic_noise.append(merchant)
    check("13. 雜訊商家沒有形成規律訂閱", not periodic_noise,
          "可疑商家=%s" % (periodic_noise or "無"))

    alias_text = "\n".join(row["pattern"] + " " + row["canonical_name"] for row in aliases)
    check("14. LINGUAGO 與阿財滷味未收錄於 alias",
          not re.search(r"LINGUAGO|阿財滷味", alias_text, re.IGNORECASE))

    expected_alias_values = {
        "Netflix": ("影音串流", "True"),
        "Disney+": ("影音串流", "True"),
        "myVideo": ("影音串流", "True"),
        "Spotify": ("音樂", "True"),
        "YouTube Premium": ("音樂", "True"),
        "iCloud+": ("雲端", "True"),
        "Notion": ("SaaS", "True"),
        "Canva Pro": ("SaaS", "True"),
        "○○健身房月費": ("運動", "True"),
        "foodpanda pro": ("外送會員", "True"),
        "○○日報數位版": ("新聞", "True"),
        "Switch Online": ("遊戲", "True"),
        "○○電信月租": ("電信", "True"),
        "○○人壽醫療險": ("保險", "True"),
        "○○基金會定期捐款": ("捐款", "True"),
        "房租": ("房租", "False"),
        "悠遊卡自動加值": ("交通儲值", "False"),
        "○○小吃店": ("餐飲", "False"),
        "FOODPANDA（一般訂單，非 PRO）": ("外送訂單", "False"),
        "MOMO 退款": ("網購", "False"),
    }
    alias_values = {
        row["canonical_name"]: (row["category"], row["is_subscription_hint"])
        for row in aliases
    }
    alias_values_ok = all(
        alias_values.get(name) == expected
        for name, expected in expected_alias_values.items()
    )
    alias_patterns_ok = True
    for row in aliases:
        try:
            re.compile(row["pattern"])
        except re.error:
            alias_patterns_ok = False
            break
    alias_report = "；".join(
        "%s=%s/%s" % (name, alias_values.get(name, ("缺少", "缺少"))[0],
                      alias_values.get(name, ("缺少", "缺少"))[1])
        for name in expected_alias_values
    )
    check("14a. 別名表類別、訂閱提示與 regex 符合規格",
          alias_values_ok and alias_patterns_ok, alias_report)

    required_catalog_fields = {
        "canonical_name", "aliases", "billing_descriptions", "category",
        "typical_prices_twd", "cycle", "cancel_url", "overlap_group",
        "bundle_relationships", "catalog_version",
    }
    catalog_fields = set(catalog[0]) if catalog else set()
    catalog_ok = (
        required_catalog_fields <= catalog_fields
        and len({row["canonical_name"] for row in catalog}) == len(catalog)
        and all(row["catalog_version"] for row in catalog)
    )
    check("14b. 訂閱知識庫欄位、名稱唯一且具版本標記",
          catalog_ok, "知識庫項目=%d" % len(catalog))

    primary = [row for row in subscriptions if row["gt_id"].startswith("GT") and row["gt_id"][2:].isdigit()
               and 1 <= int(row["gt_id"][2:]) <= 15]
    active_count = sum(row["expected_status"] == "active" for row in primary)
    suspected_count = sum(row["expected_status"] == "suspected" for row in primary)
    check("15. 15 項訂閱狀態為 14 active、1 suspected",
          len(primary) == 15
          and active_count == config.EXPECTED_ACTIVE_SUBSCRIPTIONS
          and suspected_count == config.EXPECTED_SUSPECTED_SUBSCRIPTIONS,
          "active=%d, suspected=%d" % (active_count, suspected_count))

    annual_total = sum(int(row["expected_annual_cost_twd"]) for row in primary)
    check("16. 年化總額與月均符合規格",
          annual_total == config.EXPECTED_ANNUAL_SUBSCRIPTION_COST
          and round(annual_total / 12) == 5929,
          "年化=%s；月均約=%s" % (format(annual_total, ","), format(round(annual_total / 12), ",")))

    prices = {service["name"]: service["amount"] for service in config.SUBSCRIPTIONS}
    conservative_savings = 12 * (
        prices["myVideo"] + prices["foodpanda pro"] + prices["Disney+"]
    )
    full_savings = conservative_savings + 12 * prices["○○健身房月費"]
    check("17. 保守與完整可省金額正確",
          conservative_savings == config.EXPECTED_CONSERVATIVE_SAVINGS
          and full_savings == config.EXPECTED_FULL_SAVINGS,
          "保守=%s；完整=%s" % (format(conservative_savings, ","), format(full_savings, ",")))

    account_counts = Counter(tx["account_id"] for tx in transactions)
    noise_count = sum(1 for row in truth if row["truth_type"] == "noise")
    metadata_ok = all(
        tx["channel"] in ("card", "auto_debit", "transfer")
        and tx["source"] == "mock"
        and tx["account_id"] in {account["account_id"] for account in config.ACCOUNTS}
        and (not tx["merchant_code"] or (
            len(tx["merchant_code"]) == 4 and tx["merchant_code"].isdigit()
        ))
        for tx in transactions
    )
    mcc_missing_ratio = (
        sum(not tx["merchant_code"] for tx in transactions) / len(transactions)
        if transactions else 1
    )
    metadata_ok = (
        metadata_ok
        and config.MISSING_MCC_RATIO_RANGE[0] <= mcc_missing_ratio <= config.MISSING_MCC_RATIO_RANGE[1]
    )
    check("18. channel、source、帳戶與 MCC 欄位正確",
          metadata_ok, "MCC 缺漏比例=%.2f%%" % (mcc_missing_ratio * 100))

    random_noise_names = {
        name for kind in config.NOISE_MERCHANTS for name in kind["names"]
    }
    random_noise = [
        (tx, gt) for tx, gt in joined
        if gt.get("truth_type") == "noise"
        and gt.get("canonical_name") in random_noise_names
    ]
    noise_counts_ok = True
    high_speed_months = Counter()
    for kind in config.NOISE_MERCHANTS:
        for year, month, _ in (
            (2026, 8, 31), (2026, 9, 30), (2026, 10, 31), (2026, 11, 30)
        ):
            month_key = "%04d-%02d" % (year, month)
            rows = [
                tx for tx, gt in random_noise
                if gt["canonical_name"] in kind["names"]
                and tx["txn_date"].startswith(month_key)
            ]
            if not (kind["count"][0] <= len(rows) <= kind["count"][1]):
                noise_counts_ok = False
            if kind["category"] == "交通":
                high_speed_months[month_key] = sum(
                    gt["canonical_name"] == "台灣高鐵"
                    and tx["txn_date"].startswith(month_key)
                    for tx, gt in random_noise
                )
                if high_speed_months[month_key] > config.HIGH_SPEED_RAIL_MAX_PER_MONTH:
                    noise_counts_ok = False
            if any(int(tx["amount_twd"]) in config.FORBIDDEN_NOISE_AMOUNTS for tx in rows):
                noise_counts_ok = False
    check("19. 雜訊商家月筆數、金額限制與高鐵筆數正確", noise_counts_ok)

    transaction_order = [
        (tx["posted_date"], tx["account_id"], tx["txn_date"],
         tx["raw_description"], int(tx["amount_twd"]))
        for tx in transactions
    ]
    sequential_ids = [
        "T%05d" % index for index in range(1, len(transactions) + 1)
    ]
    check("20. txn_id 依入帳日與帳戶排序編號",
          transaction_order == sorted(transaction_order)
          and [tx["txn_id"] for tx in transactions] == sequential_ids)

    for label, passed, detail in results:
        print("%s %s%s" % ("PASS" if passed else "FAIL", label,
                           (" — " + detail) if detail else ""))
    print("\n關鍵數字摘要")
    print("總筆數：%d" % len(transactions))
    print("各帳戶筆數：" + "、".join(
        "%s=%d" % (account, account_counts.get(account, 0))
        for account in ("card_a", "card_b", "bank_main")
    ))
    print("雜訊筆數：%d（全部非訂閱筆數 %d，比例 %.2f%%）" %
          (noise_count, non_subscription_count, noise_ratio * 100))
    print("15 項訂閱年化總額：%s；每月約：%s" %
          (format(annual_total, ","), format(round(annual_total / 12), ",")))
    print("可省金額：保守 %s；完整 %s" %
          (format(conservative_savings, ","), format(full_savings, ",")))
    print("輸出檔資料列數：")
    for filename in (
        "accounts.csv", "transactions_mock.csv", "merchant_alias.csv",
        "overlap_groups.csv", "bundle_rules.csv", "subscription_catalog.csv",
        "ground_truth_transactions.csv", "ground_truth_subscriptions.csv",
    ):
        print("  %s: %d" % (filename, len(read_csv(output_dir / filename))))
    print("  transactions_mock.json: %d" % len(json_transactions))
    return all(passed for _, passed, _ in results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(Path(__file__).resolve().parent / config.OUTPUT_DIR))
    args = parser.parse_args()
    if not validate(args.output_dir):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
