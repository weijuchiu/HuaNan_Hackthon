"""Deterministic fictional transactions for the larger website walkthrough."""

from datetime import date, timedelta


ACCOUNTS = ("card_a", "card_b", "bank_main")
OVERLAP_GROUPS = (
    ("影音串流", ("海灣影院", "微光劇場", "島嶼紀錄片", "星港動畫")),
    ("音樂", ("松林音樂", "河岸電台", "彗星音樂庫", "雲端音樂廳")),
    ("SaaS", ("楓葉筆記", "晨霧工作板", "河谷知識庫", "青禾協作筆記")),
    ("教育", ("白鷺語言課", "日光口說", "風帆單字庫", "山雀聽力課")),
)
HISTORICAL_SERVICES = (
    "秋田有聲書", "微雨雜誌", "南潮電子報", "練字小屋",
    "青鳥繪圖工具", "海島瑜伽", "木棉食譜", "橋下爵士頻道",
    "銀杏攝影教室", "銀河遊戲雲", "水杉親子故事", "山城跑步課",
    "禾田記帳工具", "暖陽雲端相簿", "長橋數位地圖", "淺灣英語讀本",
)
PRICE_CHANGES = (
    ("泉石雲端備份", "雲端儲存"), ("灰鯨設計素材", "SaaS"),
    ("稻穗數位報", "新聞"), ("遠山居家運動", "運動"),
    ("青霧音效素材", "SaaS"), ("遠洋科普頻道", "教育"),
    ("橡樹果園配送", "外送"), ("螢火閱讀室", "電子書"),
)


def expanded_demo():
    """Return extra ledger rows, catalog rules, and fictional cancellation receipts."""
    rows, catalog, overlaps, receipts = [], [], [], []
    profiles = {}

    def service(name, category, amount, cycle, group="", promotion=False):
        entry = {
            "canonical_name": name, "aliases": "", "billing_descriptions": name,
            "category": category, "typical_prices_twd": str(amount), "cycle": cycle,
            "cancel_url": "", "overlap_group": group, "bundle_relationships": "",
            "catalog_version": "web-expanded-demo",
        }
        if promotion:
            entry.update(promo_price_twd=str(amount), promo_periods="3",
                         regular_price_twd=str(amount + 90), promo_start_date="2026-08-01")
        catalog.append(entry)
        return name

    def charge(code, account, amount, when, *, posted=None, recurring=True, reversal_of=None):
        identifier = f"WEB-{len(rows) + 1:04d}"
        row = {
            "txn_id": identifier, "account_id": account, "txn_date": when.isoformat(),
            "posted_date": (posted or when).isoformat(), "amount_twd": str(amount),
            "raw_description": code, "channel": "card", "source": "mock",
            "is_refund": amount < 0,
        }
        if recurring:
            row["recurring_indicator"] = "true"
        if reversal_of:
            row["reversal_of"] = reversal_of
        rows.append(row)
        return identifier

    def cancellation(name, account, effective):
        receipts.append({
            "service": name, "account_id": account, "status": "confirmed",
            "effective_at": f"{effective.isoformat()}T12:00:00+08:00",
            "receipt_id": f"WEB-DEMO-CANCEL-{len(receipts) + 1:02d}",
        })

    for group_index, (category, names) in enumerate(OVERLAP_GROUPS):
        group = f"WEB-OG-{group_index + 1}"
        for index, name in enumerate(names):
            account = ACCOUNTS[(group_index + index) % len(ACCOUNTS)]
            day = 6 + 2 * group_index + index
            yearly = index < 2
            amount = (790 if yearly else 99) + group_index * 40 + index * 30
            code = service(name, category, amount, "yearly" if yearly else "monthly", group, not yearly)
            overlaps.append({"group_id": group, "group_name": category, "canonical_name": name, "mode": "partial"})
            dates = ([date(year, 11, day) for year in (2024, 2025)] if yearly
                     else [date(2026, month, day) for month in (8, 9, 10)])
            for when in dates:
                charge(code, account, amount, when)
            method = ("self_service", "self_service", "written_contact", "phone")[index]
            steps = ["開啟會員帳戶", "查看方案", "提出取消要求", "確認停止續費"]
            if index == 2:
                steps.insert(3, "送出客服表單並核對回覆")
            if index == 3:
                steps.insert(3, "致電客服核對取消要求")
            profiles[name] = [{
                "scope": "合成商家示例", "channel": "website", "method": method, "simulated": True,
                "signup_steps": ["選擇方案", "設定付款", "確認訂閱"][:2 + index % 2],
                "steps": steps[:3 + int(index > 0)] if index < 2 else steps,
                "reason_prompt": index == 1, "advance_deadline": index == 3,
                "note": "虛構商家的示範流程，用於比較訂閱與退訂的步數。",
            }]

    for index, name in enumerate(HISTORICAL_SERVICES):
        account = ACCOUNTS[index % len(ACCOUNTS)]
        amount, day = 119 + index * 15, 6 + index % 9
        code = service(name, "生活服務", amount, "monthly")
        for month in (6, 7, 8):
            charge(code, account, amount, date(2026, month, day))
        effective = date(2026, 9, day)
        cancellation(name, account, effective)
        if index % 2 == 0:
            charge(code, account, amount, effective - timedelta(days=1), posted=effective + timedelta(days=1))
        else:
            original = charge(code, account, amount, effective + timedelta(days=1))
            charge(code, account, -amount, effective + timedelta(days=2), recurring=False, reversal_of=original)

    for index, (name, category) in enumerate(PRICE_CHANGES):
        account = ACCOUNTS[index % len(ACCOUNTS)]
        amount, day = 130 + index * 30, 10 + index
        code = service(name, category, amount, "monthly")
        for month in (7, 8, 9, 10):
            charge(code, account, amount if month <= 8 else amount + 120, date(2026, month, day))

    for index, name in enumerate(("三杉故事館", "青嶺相簿", "淺礁影音", "小野健身課")):
        account = ACCOUNTS[index % len(ACCOUNTS)]
        amount, day = 180 + index * 45, 9 + index
        code = service(name, "生活服務", amount, "monthly")
        for month in (7, 8, 9, 10):
            when = date(2026, month, day)
            charge(code, account, amount, when)
        charge(code, account, amount, when)

    for index, name in enumerate(("晴港影音", "竹原閱讀", "金禾運動室", "珊瑚雲端硬碟")):
        account = ACCOUNTS[index % len(ACCOUNTS)]
        amount, day = 190 + index * 65, 1 + index
        code = service(name, "生活服務", amount, "monthly")
        for month in (8, 9, 10, 11):
            charge(code, account, amount, date(2026, month, day))
        cancellation(name, account, date(2026, 11, day) - timedelta(days=2))

    for index, (name, lookalike) in enumerate((
        ("BIRCH NOTES", "BIRCH NOIES"), ("CEDAR AUDIO", "CEDAR AUDLO"),
        ("WILLOW ATLAS", "WILLOW ATIAS"), ("FIR JOURNAL", "FIR JOURNAI"),
    )):
        account = ACCOUNTS[index % len(ACCOUNTS)]
        amount, review_day = 160 + index * 45, date(2026, 11, index + 1)
        service(name, "生活服務", amount, "monthly")
        for month in (7, 8, 9, 10):
            charge(name, account, amount, date(2026, month, 11 + index))
        for extra in (0, 10, 20):
            charge(name, account, amount + extra, review_day)
        charge(lookalike, account, amount, review_day, recurring=False)
        charge(f"門號代收 {('音訊', '天氣', '鈴聲', '短片')[index]}", account, 49 + index * 10,
               review_day, recurring=False)
        for small_amount in (13, 27, 45):
            charge(("VANTA KIOSK", "OPAL MARKET", "DUNE VENDING", "EMBER SHOP")[index],
                   account, small_amount, review_day, recurring=False)

    charge("APPLE.COM/BILL", "card_b", 90, date(2026, 11, 5), recurring=False)
    for index, amount in enumerate((33, 70, 150, 240, 49, 220, 60, 170, 120, 320, 99, 680, 28, 75, 299, 140)):
        charge("APPLE.COM/BILL", "card_b", amount, date(2026, 11, 4) - timedelta(days=3 * index), recurring=False)

    return rows, {"subscription_catalog": catalog, "overlap_groups": overlaps,
                  "cancellation_profiles": profiles}, receipts
