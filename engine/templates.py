"""Traditional-Chinese deterministic explanation templates."""

from datetime import date

from engine import config


def _iso(value):
    if value is None:
        return ""
    return value.isoformat() if isinstance(value, date) else str(value)


def _fmt(value):
    if value is None:
        return "0"
    return "%s" % format(round(value) if isinstance(value, float) else value, ",")


def _reason(sub):
    reasons = sub.get("reasons", [])
    if reasons:
        rank = {name: index for index, name in enumerate(config.REASON_PRIORITY)}
        severity = {"high": 0, "medium": 1, "low": 2}
        return min(
            reasons,
            key=lambda row: (
                severity.get(row.get("severity"), 9),
                rank.get(row.get("code"), len(rank)),
            ),
        )
    flags = sub.get("flags", [])
    for code in config.REASON_PRIORITY:
        if code in flags:
            return {"code": code, "params": sub.get("flag_details", {}).get(code, {})}
    return None


def explain(sub):
    """Render a stable explanation from the structured result only."""
    name = sub.get("canonical_name", "")
    amount = sub.get("last_amount_twd")
    annual = sub.get("annual_cost_twd")
    actionability = sub.get("actionability", "full")
    selected = _reason(sub)
    if sub.get("status") == "ended" or sub.get("verdict") is None:
        return ""
    if sub.get("user_required"):
        return "【保留】你已將%s列為必留服務。" % name
    if sub.get("classification_type") == "unknown_recurring":
        return "【待確認】%s無法對應知識庫，但交易呈現穩定的%s扣款週期，請確認是否為訂閱。" % (
            name, sub.get("cycle_type", "固定")
        )
    if actionability == "protected":
        return "【建議保留】%s屬於保障或公益類支出，建議保留。" % name
    if selected is None:
        return "【建議保留】目前匯入的交易未見%s有待查核線索，最近單次扣款 %s 元。" % (name, _fmt(amount))

    code = selected.get("code")
    params = selected.get("params") or sub.get("flag_details", {}).get(
        selected.get("code"), {}
    )
    role = sub.get("overlap_role", params.get("role"))
    if code == "bundle_covered":
        return "【建議取消】你的%s已包含 %s，目前仍另付每月 %s 元，預估年省 %s 元。" % (
            params.get("covering_service", ""), name, _fmt(amount), _fmt(annual)
        )
    if code == "bundle_possible":
        return "【建議檢視】請確認%s的實際方案是否包含 %s。" % (params.get("covering_service", ""), name)
    if code == "low_usage_strong":
        return "【建議取消】%s最近 %s 天沒有任何%s，每月仍付 %s 元，預估年省 %s 元。" % (
            name, _fmt(params.get("window_days")), params.get("signal_label", ""),
            _fmt(amount), _fmt(annual),
        )
    if code == "promo_ending":
        return "【建議檢視】%s優惠期即將結束，%s 起每月由 %s 元變為 %s 元，每年多支出約 %s 元。" % (
            name, _iso(sub.get("next_charge_date")),
            _fmt(params.get("promo_price_twd")),
            _fmt(params.get("regular_price_twd")),
            _fmt(params.get("annual_impact_twd")),
        )
    if code == "price_up":
        latest = (sub.get("flag_details", {}).get("price_up") or params)
        pct_twd = latest.get("pct_twd", 0)
        pct = int(pct_twd * 100 + 0.5)
        return "【建議檢視】%s最近調漲約 %d%%，每年多支出約 %s 元。" % (
            name, pct, _fmt(latest.get("annual_impact_twd")),
        )
    if code == "annual_upcoming":
        days = params.get("days_until_next", sub.get("days_until_next"))
        return "【建議檢視】%s年費將於 %s 扣款 %s 元（%s 天後），請決定是否續訂。" % (
            name, _iso(sub.get("next_charge_date")), _fmt(amount), _fmt(days)
        )
    if code == "trial_to_paid":
        return "【建議檢視】%s疑似由試用轉為付費，下次預計 %s 扣款 %s 元，請確認是否仍需要。" % (
            name, _iso(sub.get("next_charge_date")), _fmt(amount)
        )
    if code == "overlap":
        members = params.get("members", [])
        names = "、".join(item["canonical_name"] for item in members)
        mode = params.get("mode", "partial")
        if role == "keeper":
            return "【建議保留】你同時訂了%s，系統建議先保留%s，其餘可考慮擇一或輪流。" % (
                names, name
            )
        if mode == "partial" or role == "partial":
            others = "、".join(
                item["canonical_name"] for item in members
                if item["canonical_name"] != name
            )
            return "【建議檢視】%s與%s功能部分重疊，請確認是否都需要。" % (name, others)
        return "【建議檢視】你同時訂了%s，可考慮擇一或輪流訂閱，%s每年 %s 元。" % (
            names, name, _fmt(annual)
        )
    if code == "low_usage_unknown":
        return "【建議檢視】資料看不出%s的使用情況，每年 %s 元，想請你確認是否還有在使用。" % (
            name, _fmt(annual)
        )
    if code == "duplicate_charge":
        duplicates = params.get("duplicates", [])
        if duplicates:
            duplicate = duplicates[0]
            return "【異常提示】%s在 %s 與 %s 各扣款 %s 元，疑似重複扣款，建議向商家或銀行詢問。" % (
                name,
                _iso(duplicate.get("original_date")),
                _iso(duplicate.get("date")),
                _fmt(duplicate.get("amount_twd")),
            )
    if code == "cross_source_duplicate":
        pairs = params.get("pairs", [])
        if pairs:
            pair = pairs[0]
            return "【跨來源異常提示】%s在不同帳戶來源於 %s、%s 附近重複扣款，請核對來源 %s 與 %s 是否各自有有效訂閱。" % (
                name,
                _iso(pair["dates"][0]),
                _iso(pair["dates"][1]),
                pair["source_ids"][0],
                pair["source_ids"][1],
            )
    return "【建議保留】目前匯入的交易未見%s有待查核線索，最近單次扣款 %s 元。" % (name, _fmt(amount))
