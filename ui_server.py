"""Local-only HTTP interface for running the transaction recognition engine."""

import csv
import http.client
import io
import json
import logging
import re
import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from html import escape
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from xml.etree.ElementTree import ParseError

from engine import config
from engine.cancellation_difficulty import CANCELLATION_RUBRIC
from engine.full_pipeline import run_full_pipeline
from engine.source_reconciliation import reconcile_transactions
from engine.source_dataset import prepare_dataset
from mock_data.expanded_demo import expanded_demo
from contract_documents import MAX_DOCUMENT_BYTES, extract_contract
from engine.knowledge import generic_billing_provider
from engine.loader import load_transactions
from official_terms import OFFICIAL_TERMS, fetch_official_terms
from local_rewriter import ModelUnavailable, rewrite_dispute
from public_terms_search import TERMS_BRAND_ALIASES, check_brand_terms, read_terms_source, search_terms
from mailbox_reader import (MAIL_COOKIE, begin_gmail, browser_session, finish_gmail, forget_gmail,
                            gmail_token, oauth_settings, search_gmail)
from public_news import public_brand, search_public_news
from public_news_summary import NewsModelUnavailable, news_highlights, sign_news_titles, summarize_news


ROOT = Path(__file__).resolve().parent
WEB_ROOT = ROOT / "web"
CONTRACT_SAMPLE_DIR = ROOT / "output" / "contracts"
CONTRACT_SAMPLE_FORMATS = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
CONTRACT_SAMPLES = {
    f"/downloads/{name}.{extension}": (f"{name}.{extension}", mime)
    for name in ("gym-membership-agreement", "gym-facility-annex")
    for extension, mime in CONTRACT_SAMPLE_FORMATS.items()
}
DATA_DIR = ROOT / "mock_data" / "output"
MAX_REQUEST_BYTES = 10 * 1024 * 1024
ALLOWED_DATE_FIELDS = {None, "txn_date", "posted_date"}
CONSENT_TOKEN_TTL = timedelta(minutes=15)
CONSENT_PERIOD_DAYS = {30, 90, 180, 365}
BANKS = (
    {
        "bank_id": "harbor_bank",
        "display_name": "海港銀行（模擬）",
        "account_label": "信用卡 A",
        "account_id": "card_a",
    },
    {
        "bank_id": "forest_bank",
        "display_name": "青禾銀行（模擬）",
        "account_label": "信用卡 B",
        "account_id": "card_b",
    },
    {
        "bank_id": "sunrise_bank",
        "display_name": "日昇銀行（模擬）",
        "account_label": "扣款帳戶",
        "account_id": "bank_main",
    },
)
_CONSENTS = {}
_CONSENTS_LOCK = threading.Lock()


def _json_value(value):
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("Unsupported JSON value: %r" % (type(value),))


def _read_csv_content(content, date_field):
    if not isinstance(content, str) or not content.strip():
        raise ValueError("CSV 檔案是空的。")
    if date_field not in ALLOWED_DATE_FIELDS:
        raise ValueError("日期欄位只能選擇自動、txn_date 或 posted_date。")

    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""))
    headers = set(reader.fieldnames or [])
    missing = {"amount_twd", "raw_description"} - headers
    if missing:
        raise ValueError(
            "CSV 缺少必要欄位：" + "、".join(sorted(missing))
            + "。請確認包含 amount_twd、raw_description 和交易日期欄位。"
        )
    date_headers = {date_field} if date_field else {"txn_date", "posted_date"}
    if not headers.intersection(date_headers):
        expected = date_field or "txn_date 或 posted_date"
        raise ValueError("CSV 缺少日期欄位：" + expected + "。")
    rows = list(reader)
    if not rows:
        raise ValueError("CSV 中沒有交易紀錄。")
    return rows


def _read_feedback_rules(value):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 100:
        raise ValueError("本機回饋規則格式無效。")
    rules = []
    for rule in value:
        if not isinstance(rule, dict):
            raise ValueError("本機回饋規則格式無效。")
        match_name = rule.get("match_name")
        action = rule.get("action")
        if (
            not isinstance(match_name, str)
            or not match_name.strip()
            or len(match_name) > 120
            or action not in ("not_subscription", "service")
        ):
            raise ValueError("本機回饋規則欄位無效。")
        normalized = {"match_name": match_name.strip(), "action": action}
        if action == "service":
            service_name = rule.get("service_name")
            if (
                not isinstance(service_name, str)
                or not service_name.strip()
                or len(service_name) > 120
            ):
                raise ValueError("服務名稱需介於 1 至 120 個字元。")
            normalized["service_name"] = service_name.strip()
        rules.append(normalized)
    return rules


def _parse_as_of(value):
    try:
        return date.fromisoformat(value or date.today().isoformat())
    except (TypeError, ValueError) as error:
        raise ValueError("分析日期格式應為 YYYY-MM-DD。") from error


def _public_consent(consent):
    bank = next(bank for bank in BANKS if bank["bank_id"] == consent["bank_id"])
    return {
        "bank_id": bank["bank_id"],
        "bank_name": bank["display_name"],
        "account_label": bank["account_label"],
        "scope": ["transactions.read"],
        "period_start": consent["period_start"].isoformat(),
        "period_end": consent["period_end"].isoformat(),
        "created_at": consent["created_at"].isoformat(),
        "expires_at": consent["expires_at"].isoformat(),
    }


def create_consent(payload):
    if not isinstance(payload, dict):
        raise ValueError("授權請求格式無效。")
    bank_id = payload.get("bank_id")
    bank = next((item for item in BANKS if item["bank_id"] == bank_id), None)
    if bank is None:
        raise ValueError("找不到所選的模擬銀行。")
    if payload.get("agreed") is not True:
        raise ValueError("請先確認授權範圍並同意後再繼續。")
    period_days = payload.get("period_days")
    if (
        isinstance(period_days, bool)
        or not isinstance(period_days, int)
        or period_days not in CONSENT_PERIOD_DAYS
    ):
        raise ValueError("授權期間只能選擇 30、90、180 或 365 天。")
    period_end = _parse_as_of(payload.get("as_of"))
    now = datetime.now(timezone.utc)
    consent = {
        "bank_id": bank["bank_id"],
        "account_id": bank["account_id"],
        "period_start": period_end - timedelta(days=period_days - 1),
        "period_end": period_end,
        "created_at": now,
        "expires_at": now + CONSENT_TOKEN_TTL,
    }
    token = secrets.token_urlsafe(32)
    with _CONSENTS_LOCK:
        _CONSENTS[token] = consent
    return {"access_token": token, **_public_consent(consent)}


def _get_active_consent(token):
    if not isinstance(token, str) or not token:
        raise ValueError("授權已撤銷、過期或不存在，請重新連結銀行。")
    now = datetime.now(timezone.utc)
    with _CONSENTS_LOCK:
        consent = _CONSENTS.get(token)
        if consent is None:
            raise ValueError("授權已撤銷、過期或不存在，請重新連結銀行。")
        if consent["expires_at"] <= now:
            del _CONSENTS[token]
            raise ValueError("授權已撤銷、過期或不存在，請重新連結銀行。")
        return dict(consent)


def get_consent(token):
    return _public_consent(_get_active_consent(token))


def revoke_consent(token):
    with _CONSENTS_LOCK:
        return _CONSENTS.pop(token, None) is not None


def _read_authorized_rows(consent, as_of=None):
    rows = []
    with (DATA_DIR / "transactions_mock.csv").open(
        "r", encoding="utf-8-sig", newline=""
    ) as stream:
        reader = csv.DictReader(stream)
        fieldnames = reader.fieldnames or []
        end_date = min(consent["period_end"], as_of or consent["period_end"])
        for row in reader:
            if row["account_id"] != consent["account_id"]:
                continue
            transaction_date = date.fromisoformat(row["txn_date"])
            if consent["period_start"] <= transaction_date <= end_date:
                rows.append(row)
    if not fieldnames:
        raise ValueError("模擬銀行目前沒有可讀取的交易資料。")
    return fieldnames, rows


def authorized_transactions(token):
    consent = _get_active_consent(token)
    bank = next(item for item in BANKS if item["bank_id"] == consent["bank_id"])
    _, rows = _read_authorized_rows(consent)
    return {
        "is_simulated": True,
        "bank_name": bank["display_name"],
        "scope": ["transactions.read"],
        "period_start": consent["period_start"].isoformat(),
        "period_end": consent["period_end"].isoformat(),
        "transaction_count": len(rows),
        "transactions": [
            {
                key: row[key]
                for key in (
                    "txn_id", "txn_date", "posted_date", "amount_twd",
                    "raw_description", "channel", "is_refund",
                )
                if key in row
            }
            for row in rows
        ],
    }


def compare_open_finance(payload):
    """Compare one live mock consent with a user-confirmed CSV account and period."""
    if not isinstance(payload, dict):
        raise ValueError("對帳請求格式無效。")
    consent = _get_active_consent(payload.get("access_token"))
    account = payload.get("csv_account")
    if not isinstance(account, str) or not account.strip() or len(account) > 120:
        raise ValueError("請填寫與模擬銀行對應的 CSV account_id。")
    if not payload.get("csv_start") or not payload.get("csv_end"):
        raise ValueError("請填寫帳單匯出的開始日與結束日。")
    csv_start, csv_end = (_parse_as_of(payload[key]) for key in ("csv_start", "csv_end"))
    if csv_start > csv_end:
        raise ValueError("CSV 開始日不可晚於結束日。")
    start = max(csv_start, consent["period_start"])
    end = min(csv_end, consent["period_end"])
    if start > end:
        raise ValueError("銀行授權與 CSV 匯出期間沒有交集，請核對兩邊日期。")
    rows = _read_csv_content(payload.get("csv_content"), None)
    csv_rows = [row for row in rows if (row.get("account_id") or "").strip() == account.strip()]
    if not csv_rows:
        raise ValueError("CSV 找不到這個 account_id，請檢查帳戶識別。")
    _, api_rows = _read_authorized_rows(consent)
    return {
        "bank_name": _public_consent(consent)["bank_name"],
        "common_start": start.isoformat(), "common_end": end.isoformat(),
        "csv_other_account_count": len(rows) - len(csv_rows),
        "buckets": reconcile_transactions(api_rows, csv_rows, start, end),
    }


def csv_comparison_profile(payload):
    """Return only the account choices and observed date bounds needed for local comparison."""
    if not isinstance(payload, dict) or set(payload) != {"csv_content"}:
        raise ValueError("請選擇一份交易 CSV。")
    source_rows = _read_csv_content(payload["csv_content"], None)
    accounts = {}
    for raw, row in zip(source_rows, load_transactions(source_rows, minimal=True)):
        account = (raw.get("account_id") or "").strip()
        if not account:
            continue
        start, end = accounts.get(account, (row["date"], row["date"]))
        accounts[account] = (min(start, row["date"]), max(end, row["date"]))
    return {"transaction_count": len(source_rows),
            "accounts": [{"id": account, "start": start.isoformat(), "end": end.isoformat()}
                         for account, (start, end) in sorted(accounts.items())]}


def prepare_source_request(payload):
    fields = {"sources", "access_tokens", "csv_content", "receipts", "as_of",
              "date_field", "overlap", "decisions", "dataset_id", "feedback_rules", "renewal_firewall"}
    if not isinstance(payload, dict) or not set(payload) <= fields:
        raise ValueError("資料集請求格式無效。")
    sources = payload.get("sources")
    if (not isinstance(sources, list) or not 1 <= len(sources) <= 3
            or any(source not in ("api", "csv", "email") for source in sources)
            or len(set(sources)) != len(sources)):
        raise ValueError("請選擇至少一個已匯入的來源。")
    as_of = _parse_as_of(payload.get("as_of"))
    date_field = payload.get("date_field")
    if date_field not in (None, "txn_date", "posted_date"):
        raise ValueError("CSV 日期欄位無效。")
    decisions = payload.get("decisions", {})
    if (not isinstance(decisions, dict) or len(decisions) > 3000
            or any(not re.fullmatch(r"[a-f0-9]{24}", key) or not isinstance(value, str) or len(value) > 300
                   for key, value in decisions.items())):
        raise ValueError("待核對項目的選擇格式無效。")

    api_rows, csv_rows, receipts = None, None, None
    consents = {}
    if "api" in sources:
        tokens = payload.get("access_tokens")
        if (not isinstance(tokens, list) or not 1 <= len(tokens) <= len(BANKS)
                or any(not isinstance(token, str) or not token for token in tokens)):
            raise ValueError("請先匯入授權交易。")
        consents = {token: _get_active_consent(token) for token in tokens}
        if len({item["bank_id"] for item in consents.values()}) != len(tokens):
            raise ValueError("同一家模擬銀行不可重複匯入。")
        api_rows = [row for consent in consents.values() for row in _read_authorized_rows(consent)[1]]
    if "csv" in sources:
        csv_rows = _read_csv_content(payload.get("csv_content"), date_field)
    if "email" in sources:
        receipts = payload.get("receipts")
        if not isinstance(receipts, list) or not 1 <= len(receipts) <= 50:
            raise ValueError("請先匯入 1 至 50 封訂閱收據。")

    overlap = None
    info = payload.get("overlap")
    if info is not None:
        if (api_rows is None or csv_rows is None or not isinstance(info, dict)
                or set(info) != {"access_token", "csv_account", "csv_start", "csv_end"}
                or not all(isinstance(value, str) and value for value in info.values())):
            raise ValueError("請選擇對應銀行、CSV 帳戶及期間。")
        consent = consents.get(info["access_token"])
        account = info["csv_account"]
        if (not consent or not any((row.get("account_id") or "").strip() == account for row in csv_rows)):
            raise ValueError("找不到選定的銀行或 CSV 帳戶。")
        start = max(consent["period_start"], _parse_as_of(info["csv_start"]))
        end = min(consent["period_end"], _parse_as_of(info["csv_end"]))
        if start > end:
            raise ValueError("銀行授權與 CSV 匯出期間沒有交集，請核對日期。")
        overlap = consent["account_id"], account, start, end

    return prepare_dataset(api_rows, csv_rows, receipts, as_of, date_field, overlap, decisions)


def analyze_confirmed_sources(payload):
    prepared = prepare_source_request(payload)
    if payload.get("dataset_id") != prepared["dataset_id"]:
        raise ValueError("來源或待核對選擇已改變，請重新比對後再確認。")
    if not prepared["rows"]:
        raise ValueError("資料集沒有可分析的交易。")
    rules = payload.get("renewal_firewall")
    mapping = prepared["account_mapping"]
    if mapping and isinstance(rules, dict):
        csv_account, api_account = mapping
        rules = {
            group: [{**rule, "account_id": api_account} if isinstance(rule, dict)
                    and rule.get("account_id") == csv_account else rule for rule in values]
            if isinstance(values, list) else values for group, values in rules.items()
        }
    result = analyze_request(
        {"as_of": payload.get("as_of"), "feedback_rules": payload.get("feedback_rules"), "renewal_firewall": rules},
        prepared_rows=prepared["rows"],
    )
    if result["transaction_count"] != prepared["preview"]["transaction_count"]:
        raise ValueError("分析的筆數與預覽不符，請重新比對。")
    result.update({"source": "multi_source", "case_dataset": prepared["preview"],
                   "imported_receipt_names": prepared["email_evidence"]})
    return result


def analyze_open_finance(payload):
    if not isinstance(payload, dict):
        raise ValueError("Open Finance 分析請求格式無效。")
    tokens = payload.get("access_tokens")
    if not isinstance(tokens, list) or not 1 <= len(tokens) <= len(BANKS):
        raise ValueError("請連結 1 至 3 家模擬銀行後再分析。")
    consents = [_get_active_consent(token) for token in tokens]
    bank_ids = [consent["bank_id"] for consent in consents]
    if len(set(bank_ids)) != len(bank_ids):
        raise ValueError("同一家模擬銀行不可重複連結。")

    as_of = _parse_as_of(payload.get("as_of"))
    feedback_rules = _read_feedback_rules(payload.get("feedback_rules"))
    banks_by_id = {bank["bank_id"]: bank for bank in BANKS}
    authorized_rows = []
    institution_summaries = []
    fieldnames = []
    for consent in consents:
        bank = banks_by_id[consent["bank_id"]]
        bank_fieldnames, rows = _read_authorized_rows(
            consent, as_of=as_of
        )
        fieldnames = fieldnames or bank_fieldnames
        authorized_rows.extend(rows)
        institution_summaries.append({
            "bank_id": bank["bank_id"],
            "bank_name": bank["display_name"],
            "period_start": consent["period_start"].isoformat(),
            "period_end": consent["period_end"].isoformat(),
            "transaction_count": len(rows),
            "consent_expires_at": consent["expires_at"].isoformat(),
        })

    if not fieldnames:
        raise ValueError("模擬銀行目前沒有可讀取的交易資料。")
    if not authorized_rows:
        raise ValueError("授權期間內沒有模擬交易資料，請調整期間後重新授權。")
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    writer.writerows(authorized_rows)
    coverage = "limited"
    if as_of == config.AS_OF and len(consents) == len(BANKS) and all(
        consent["period_end"] >= as_of >= consent["period_start"] + timedelta(days=364)
        for consent in consents
    ):
        coverage = "full_simulated_scope"
    result = analyze_request({
        "csv_content": output.getvalue(),
        "date_field": "txn_date",
        "as_of": as_of.isoformat(),
        "feedback_rules": feedback_rules,
        "renewal_firewall": payload.get("renewal_firewall"),
    }, coverage=coverage)
    result["source"] = "open_finance"
    result["institutions"] = institution_summaries
    return result


def expanded_demo_input():
    extra_rows, rules, receipts = expanded_demo()
    with (DATA_DIR / "transactions_mock.csv").open("r", encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return rows + extra_rows, rules, receipts


def expanded_demo_csv():
    rows, _, _ = expanded_demo_input()
    fields = list(dict.fromkeys(key for row in rows for key in row))
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8-sig")


def _apple_receipt_candidates(transactions):
    return [{
        "txn_id": row["txn_id"], "source_id": row["source_id"],
        "txn_date": row["txn_date"], "posted_date": row["posted_date"],
        "amount_twd": row["amount_twd_exact"], "orig_amount": row["orig_amount_exact"],
        "orig_currency": (row.get("orig_currency") or "").strip().upper(),
    } for row in transactions if generic_billing_provider(row["raw_description"]) == "APPLE"
        and not row["is_refund"] and row["amount_twd"] > 0]


def receipt_comparison_candidates(payload):
    if not isinstance(payload, dict):
        raise ValueError("請選擇要比對的交易來源。")
    if payload.get("source") == "api" and set(payload) == {"source", "access_token"}:
        consent = _get_active_consent(payload.get("access_token"))
        _, rows = _read_authorized_rows(consent)
    elif payload.get("source") == "csv" and set(payload) <= {"source", "csv_content", "csv_account"}:
        rows = _read_csv_content(payload.get("csv_content"), None)
        account = payload.get("csv_account")
        if account:
            if not isinstance(account, str):
                raise ValueError("CSV 帳戶格式無效。")
            rows = [row for row in rows if (row.get("account_id") or "").strip() == account.strip()]
    else:
        raise ValueError("請選擇銀行 API 或 CSV。")
    return {"receipt_candidates": _apple_receipt_candidates(load_transactions(rows))}


def analyze_request(payload, *, coverage="limited", prepared_rows=None):
    """Run the full pipeline for the demo dataset, CSV, or a confirmed local ledger."""
    if not isinstance(payload, dict):
        raise ValueError("請求格式無效。")

    date_field = payload.get("date_field")
    if date_field not in ALLOWED_DATE_FIELDS:
        raise ValueError("日期欄位只能選擇自動、txn_date 或 posted_date。")
    is_demo = prepared_rows is None and payload.get("demo") is True
    is_expanded = is_demo and payload.get("demo_variant") == "expanded"
    default_date = config.AS_OF.isoformat() if is_demo else None
    as_of = _parse_as_of(payload.get("as_of", default_date))
    feedback_rules = _read_feedback_rules(payload.get("feedback_rules"))
    firewall_options = payload.get("renewal_firewall")
    if is_demo:
        input_path = DATA_DIR / "transactions_mock.csv"
        alias_path = DATA_DIR / "merchant_alias.csv"
        rules_dir = DATA_DIR
        additional_rules = None
        if is_expanded:
            input_path, additional_rules, receipts = expanded_demo_input()
            if firewall_options is None or isinstance(firewall_options, dict):
                firewall_options = dict(firewall_options or {})
                supplied = firewall_options.get("cancellation_receipts", [])
                if not isinstance(supplied, list):
                    raise ValueError("取消憑證須為清單。")
                firewall_options["cancellation_receipts"] = supplied + receipts
        result = run_full_pipeline(
            input_path,
            alias_path,
            rules_dir,
            as_of=as_of,
            date_field=date_field,
            feedback_rules=feedback_rules,
            firewall_options=firewall_options,
            coverage="demo_reference" if as_of == config.AS_OF else "limited",
            additional_rules=additional_rules,
        )
    else:
        rows = prepared_rows
        if rows is None:
            rows = _read_csv_content(payload.get("csv_content"), date_field)
        result = run_full_pipeline(
            rows,
            DATA_DIR / "merchant_alias.csv",
            DATA_DIR,
            as_of=as_of,
            date_field=date_field,
            feedback_rules=feedback_rules,
            firewall_options=firewall_options,
            coverage=coverage,
            per_row_date=prepared_rows is not None,
        )
    transactions = result["transactions_annotated"]
    transaction_count = len(transactions)
    previous_month_end = as_of.replace(day=1) - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    dataset_net = Decimal(0)
    month_net = Decimal(0)
    month_count = 0
    for row in transactions:
        amount = Decimal(str(row["amount_twd"]))
        if row["is_refund"]:
            amount = -abs(amount)
        dataset_net += amount
        if previous_month_start <= row["date"] <= previous_month_end:
            month_net += amount
            month_count += 1

    display_fields = (
        "sub_id", "canonical_name", "category", "status", "score", "cycle_type",
        "annual_cost_twd", "last_amount_twd", "next_charge_date", "verdict",
        "flags", "flag_details", "evidence_txn_ids", "explanation",
        "overlap_role", "reasons", "charges", "classification_type",
        "confidence", "merchant_match_score", "classification_evidence_txn_ids", "rules_used",
        "catalog_candidates", "source_ids", "cross_source", "actionability", "stable_sub_id",
        "recurrence_evidence", "next_charge_window", "observation_state", "user_required",
        "cancellation_difficulty",
    )
    subscriptions = []
    for subscription in result["subscriptions"]:
        item = {key: subscription.get(key) for key in display_fields}
        item["charges"] = [
            {
                key: charge[key]
                for key in ("txn_id", "date", "amount_twd", "source_id", "channel")
                if key in charge
            }
            for charge in subscription["charges"]
        ]
        subscriptions.append(item)
    firewall = result["renewal_firewall"]
    evidence_ids = {
        txn_id for signal in firewall["triage"] for txn_id in signal["evidence_txn_ids"]
    }
    for finding in firewall["transaction_risk"]["findings"]:
        evidence_ids.update(finding["evidence_txn_ids"])
        if finding["baseline_txn_id"]:
            evidence_ids.add(finding["baseline_txn_id"])
    for review in firewall["authorization_reviews"]:
        evidence_ids.add(review["charge"]["txn_id"])
        if review["prior_txn_id"]:
            evidence_ids.add(review["prior_txn_id"])
    for review in firewall["cancellation_reviews"]:
        evidence_ids.add(review["charge"]["txn_id"])
        evidence_ids.update(row["txn_id"] for row in review.get("refunds", []))
    for subscription in result["subscriptions"]:
        evidence_ids.update(subscription["evidence_txn_ids"].get("annual_upcoming", []))
    evidence_fields = ("txn_id", "txn_date", "posted_date", "amount_twd", "is_zero_amount")
    review_evidence = [
        {key: row[key] for key in evidence_fields}
        for row in result["transactions_annotated"] if row["txn_id"] in evidence_ids
    ]
    receipt_candidates = _apple_receipt_candidates(result["transactions_annotated"])
    return {
        "source": "demo" if is_demo else "uploaded_csv",
        **({"demo_variant": "expanded"} if is_expanded else {}),
        "as_of": as_of.isoformat(),
        "transaction_count": transaction_count,
        "dataset_net_twd": float(dataset_net),
        "previous_month": {
            "start_date": previous_month_start.isoformat(),
            "end_date": previous_month_end.isoformat(),
            "transaction_count": month_count,
            "net_twd": float(month_net),
        },
        "receipt_candidates": receipt_candidates,
        "overview": result["overview"],
        "savings": result["savings"],
        "subscriptions": subscriptions,
        "cancellation_rubric": CANCELLATION_RUBRIC,
        "knowledge_suggestions": result["knowledge_suggestions"],
        "reminders": result["reminders"],
        "anomalies": result["anomalies"],
        "rule_revision": result["rule_revision"],
        "cashflow_forecast": result["cashflow_forecast"],
        "savings_plan": result.get("savings_plan"),
        "renewal_firewall": {**firewall, "evidence_transactions": review_evidence},
    }


class UIRequestHandler(BaseHTTPRequestHandler):
    server_version = "LocalSubscriptionReview/1.0"

    def _send_json(self, status, value):
        body = json.dumps(
            value, ensure_ascii=False, default=_json_value
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_message(self, status, message):
        self._send_json(status, {"error": message})

    def _read_json_payload(self):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("請求格式應為 JSON。")
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("請求長度無效。") from error
        if content_length <= 0:
            raise ValueError("請求內容為空。")
        if content_length > MAX_REQUEST_BYTES:
            raise OverflowError("檔案過大，請選擇 10 MB 以下的 CSV。")
        try:
            return json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("無法讀取請求內容，請重新選擇檔案後再試。") from error

    def _authorization_token(self):
        authorization = self.headers.get("Authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not separator or not token.strip():
            return None
        return token.strip()

    def _is_local_request(self):
        host = self.headers.get("Host", "").split(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        origin = self.headers.get("Origin")
        if origin:
            origin_host = urlsplit(origin).hostname
            if origin_host not in ("127.0.0.1", "localhost", "::1"):
                return False
        return True

    def do_GET(self):
        if not self._is_local_request():
            self._send_error_message(403, "此服務僅允許本機存取。")
            return
        target = urlsplit(self.path)
        path = target.path
        if path == "/api/mail/status":
            self._send_json(200, {"configured": all(oauth_settings()), "connected": bool(gmail_token(self._mail_session()))})
            return
        if path == "/api/mail/connect":
            host = self.headers.get("Host", "").split(":", 1)[0].lower()
            if host not in ("localhost", "127.0.0.1"):
                self._send_error_message(400, "請透過本機 IPv4 網址連線。")
                return
            try:
                key, url = begin_gmail(f"http://{host}:{self.server.server_port}/api/mail/callback")
            except ValueError as error:
                self._send_error_message(503, str(error))
                return
            forget_gmail(self._mail_session())
            self._mail_redirect(url, key)
            return
        if path == "/api/mail/callback":
            params = parse_qs(target.query)
            try:
                finish_gmail(self._mail_session(), params["state"][0], params["code"][0])
            except (KeyError, ValueError, OSError):
                self._mail_redirect("/?mail=unavailable#email-receipt")
                return
            self._mail_redirect("/#email-receipt")
            return
        if path == "/api/official-terms":
            self._get_official_terms(target.query)
            return
        if path in CONTRACT_SAMPLES:
            filename, mime = CONTRACT_SAMPLES[path]
            try:
                body = (CONTRACT_SAMPLE_DIR / filename).read_bytes()
            except OSError:
                self._send_error_message(404, "找不到合成合約範例。")
                return
            self._send_download(filename, mime, body)
            return
        if path == "/downloads/transactions_web_demo.csv":
            try:
                body = expanded_demo_csv()
            except OSError:
                logging.exception("Unable to export the expanded demo ledger")
                self._send_error_message(500, "無法匯出範例交易。")
                return
            self._send_download("transactions_web_demo.csv", "text/csv; charset=utf-8", body)
            return
        if path == "/api/cancellation-rubric":
            self._send_json(200, CANCELLATION_RUBRIC)
            return
        if path == "/api/banks":
            self._send_json(200, {
                "banks": [
                    {key: bank[key] for key in ("bank_id", "display_name", "account_label")}
                    for bank in BANKS
                ],
                "is_simulated": True,
            })
            return
        if path == "/api/transactions":
            try:
                self._send_json(
                    200, authorized_transactions(self._authorization_token())
                )
            except ValueError as error:
                self._send_error_message(401, str(error))
            return
        if path == "/api/consent":
            try:
                self._send_json(200, get_consent(self._authorization_token()))
            except ValueError as error:
                self._send_error_message(404, str(error))
            return
        assets = {
            "/": ("index.html", "text/html"),
            "/terms.js": ("terms.js", "text/javascript"),
            "/terms-workspace.js": ("terms-workspace.js", "text/javascript"),
            "/receipt.js": ("receipt.js", "text/javascript"),
            "/mail-workspace.js": ("mail-workspace.js", "text/javascript"),
            "/review.js": ("review.js", "text/javascript"),
            "/portfolio.js": ("portfolio.js", "text/javascript"),
            "/brand-icons.svg": ("brand-icons.svg", "image/svg+xml"),
            "/brand-mark.svg": ("brand-mark.svg", "image/svg+xml"),
        }
        if path not in assets:
            self._send_error_message(404, "找不到頁面。")
            return
        try:
            filename, content_type = assets[path]
            body = (WEB_ROOT / filename).read_bytes()
        except OSError:
            logging.exception("Unable to read the local UI page")
            self._send_error_message(500, "無法讀取介面檔案。")
            return
        nonce = secrets.token_urlsafe(18)
        if content_type == "text/html":
            rubric_data = escape(json.dumps(CANCELLATION_RUBRIC), quote=True)
            body = body.replace(b'data-rubric=""', f'data-rubric="{rubric_data}"'.encode("ascii"), 1)
            terms_brands = escape(json.dumps(TERMS_BRAND_ALIASES), quote=True)
            body = body.replace(b'data-terms-brands=""', f'data-terms-brands="{terms_brands}"'.encode("ascii"), 1)
            body = body.replace(b"<script>", f'<script nonce="{nonce}">'.encode("ascii"))
        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", f"default-src 'self'; script-src 'self' 'nonce-{nonce}'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_download(self, filename, mime, body):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _mail_session(self):
        return browser_session(self.headers.get("Cookie"))

    def _mail_redirect(self, destination, cookie=None):
        self.send_response(303)
        self.send_header("Location", destination)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        if cookie:
            self.send_header("Set-Cookie", f"{MAIL_COOKIE}={cookie}; Path=/api/mail; HttpOnly; SameSite=Lax; Max-Age=3600")
        self.end_headers()

    def _get_official_terms(self, query):
        params = parse_qs(query)
        choices = params.get("source", [])
        if set(params) != {"source"} or len(choices) != 1 or choices[0] not in OFFICIAL_TERMS:
            self._send_error_message(400, "請選擇清單中的官網條款版本。")
            return
        try:
            terms = fetch_official_terms(choices[0])
        except (OSError, ValueError, UnicodeError):
            self._send_error_message(502, "目前無法從官網完整讀取所選條款，請稍後重試或查看官網。")
            return
        self._send_json(200, terms)

    def do_POST(self):
        if not self._is_local_request():
            self._send_error_message(403, "此服務僅允許本機存取。")
            return
        path = urlsplit(self.path).path
        terms_actions = {
            "/api/terms/search": ("brand", search_terms),
            "/api/terms/read": ("url", read_terms_source),
            "/api/terms/check": ("brand", check_brand_terms),
        }
        if path in terms_actions:
            key, handler = terms_actions[path]
            try:
                payload = self._read_json_payload()
                if not isinstance(payload, dict) or set(payload) != {key}:
                    raise ValueError("請輸入公開品牌或從結果選擇條款頁。")
                result = handler(payload[key])
            except (ValueError, OverflowError) as error:
                self._send_error_message(400, str(error))
            except (OSError, http.client.HTTPException):
                self._send_error_message(502, "目前無法連線讀取這個公開來源，可開啟網頁核對。")
            else:
                self._send_json(200, result)
            return
        if path == "/api/dispute/rewrite":
            try:
                result = rewrite_dispute(self._read_json_payload())
            except (ValueError, OverflowError) as error:
                self._send_error_message(400, str(error))
            except ModelUnavailable as error:
                self._send_error_message(503, str(error))
            else:
                self._send_json(200, result)
            return
        if path == "/api/mail/disconnect":
            forget_gmail(self._mail_session())
            self._send_json(200, {"connected": False})
            return
        if path == "/api/mail/search":
            self._search_mail()
            return
        if path == "/api/contracts/extract":
            self._extract_local_contract()
            return
        if path == "/api/public-news/summary":
            try:
                if not 0 < int(self.headers.get("Content-Length", "0")) <= 32768:
                    raise ValueError("新聞標題資料過長。")
                result = summarize_news(self._read_json_payload())
            except (ValueError, OverflowError) as error:
                self._send_error_message(400, str(error))
            except NewsModelUnavailable:
                self._send_error_message(503, "AI 目前無法產生摘要。")
            else:
                self._send_json(200, result)
            return
        if path == "/api/public-news":
            self._lookup_public_news()
            return
        if path not in ("/api/analyze", "/api/consents", "/api/open-finance/analyze", "/api/open-finance/compare",
                        "/api/source/receipt-candidates", "/api/source/csv-profile", "/api/source/preview", "/api/source/analyze"):
            self._send_error_message(404, "找不到分析介面。")
            return
        try:
            payload = self._read_json_payload()
            if path == "/api/consents":
                response = create_consent(payload)
            elif path == "/api/open-finance/analyze":
                response = analyze_open_finance(payload)
            elif path == "/api/open-finance/compare":
                response = compare_open_finance(payload)
            elif path == "/api/source/receipt-candidates":
                response = receipt_comparison_candidates(payload)
            elif path == "/api/source/csv-profile":
                response = csv_comparison_profile(payload)
            elif path == "/api/source/preview":
                response = prepare_source_request(payload)["preview"]
            elif path == "/api/source/analyze":
                response = analyze_confirmed_sources(payload)
            else:
                response = analyze_request(payload)
        except OverflowError as error:
            self._send_error_message(413, str(error))
            return
        except (ValueError, OSError) as error:
            status = 415 if self.headers.get_content_type() != "application/json" else 400
            self._send_error_message(status, str(error))
            return
        except Exception:
            logging.exception("Local transaction analysis failed")
            self._send_error_message(500, "分析未完成，請檢查 CSV 格式或稍後重試。")
            return
        self._send_json(200, response)

    def _extract_local_contract(self):
        kind = {
            "application/pdf": "pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        }.get(self.headers.get_content_type())
        if not kind:
            self._send_error_message(415, "本機文字擷取僅接受 PDF 或 DOCX。")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_DOCUMENT_BYTES:
                self._send_error_message(413, "單份文件須小於或等於 8 MB。")
                return
            result = extract_contract(self.rfile.read(size), kind)
        except ValueError as error:
            self._send_error_message(400, str(error))
            return
        except Exception:
            self._send_error_message(422, "本機無法解析此文件。可將正文另存為純文字再試。")
            return
        self._send_json(200, result)

    def _search_mail(self):
        session = self._mail_session()
        token = gmail_token(session)
        if not token:
            self._send_error_message(401, "請先連結 Gmail。")
            return
        try:
            payload = self._read_json_payload()
            days = payload.get("days") if isinstance(payload, dict) else None
            if type(days) is not int or days not in (30, 90, 180):
                raise ValueError
        except (ValueError, OverflowError):
            self._send_error_message(400, "請選擇要搜尋的期間。")
            return
        try:
            result = search_gmail(token, days)
        except (ValueError, OSError):
            self._send_error_message(502, "無法讀取 Gmail。請重試或重新連結。")
            return
        if gmail_token(session) != token:
            self._send_error_message(401, "Gmail 已中斷連線。")
            return
        self._send_json(200, result)

    def _lookup_public_news(self):
        try:
            if not 0 < int(self.headers.get("Content-Length", "0")) <= 2048:
                raise ValueError("請只輸入公開品牌名稱。")
            payload = self._read_json_payload()
            if not isinstance(payload, dict) or set(payload) != {"brand"}:
                raise ValueError("請只輸入公開品牌名稱。")
            brand = public_brand(payload["brand"])
        except (ValueError, OverflowError) as error:
            self._send_error_message(400, str(error))
            return
        try:
            result = search_public_news(brand)
        except (OSError, ValueError, ParseError):
            self._send_error_message(502, "目前無法取得即時新聞，可開啟下方公開新聞搜尋。")
            return
        if result["articles"]:
            titles = [article["title"] for article in result["articles"]]
            result["summary_signature"] = sign_news_titles(titles)
            result["highlights"] = news_highlights(titles)
        self._send_json(200, result)

    def do_DELETE(self):
        if not self._is_local_request():
            self._send_error_message(403, "此服務僅允許本機存取。")
            return
        path = urlsplit(self.path).path
        if path != "/api/consent":
            self._send_error_message(404, "找不到授權。")
            return
        token = self._authorization_token()
        if not revoke_consent(token):
            self._send_error_message(404, "授權已撤銷、過期或不存在。")
            return
        self._send_json(200, {"revoked": True})

    def log_message(self, format_string, *args):
        # Keep request logs free of uploaded file contents and user data.
        if urlsplit(getattr(self, "path", "")).path == "/api/mail/callback":
            logging.info("%s - Gmail authorization callback", self.address_string())
            return
        logging.info("%s - %s", self.address_string(), format_string % args)
