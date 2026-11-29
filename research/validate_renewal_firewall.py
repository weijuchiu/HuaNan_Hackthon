"""Run the offline, synthetic renewal firewall experiment from the project root."""

import argparse
import csv
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import ui_server
from engine import config
from engine.datefn import add_years
from engine.full_pipeline import run_full_pipeline

DATA = ROOT / "mock_data" / "output"
FIXTURE = Path(__file__).with_name("netflix_cancellation_cases.json")


def analyze(path, **kwargs):
    return run_full_pipeline(path, DATA / "merchant_alias.csv", DATA, **kwargs)


def cancellation_check(transaction, posted_date, receipt):
    if not receipt or receipt["status"] != "confirmed":
        return "request_cancellation_receipt", None
    if (transaction["canonical_name"], transaction["account_id"]) != (
        receipt["service"], receipt["account_id"]
    ):
        return "confirm_subscription_identity", None
    effective_at = datetime.fromisoformat(receipt["effective_at"])
    transaction_date = transaction["date"]
    if transaction_date < effective_at.date():
        return "pre_cancellation_transaction", None
    if transaction_date == effective_at.date():
        return "confirm_transaction_time", None
    evidence = {
        "synthetic": True,
        "status": "candidate_for_user_review",
        "finding": "Matching charge transaction date is after the recorded cancellation effective date.",
        "cancellation": receipt,
        "charge": {
            "txn_id": transaction["txn_id"],
            "service": transaction["canonical_name"],
            "source_id": transaction["source_id"],
            "amount_twd": transaction["amount_twd"],
            "merchant_descriptor": transaction["raw_description"],
            "transaction_date": transaction_date.isoformat(),
            "posting_date": posted_date,
        },
        "review_required": [
            "Verify the original confirmation and that it applies to this subscription and card.",
            "Check for later refunds or reactivation. This fixture does not supply that evidence.",
        ],
    }
    return "prepare_dispute_evidence", evidence


def cancellation_experiment():
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    with (DATA / "transactions_mock.csv").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames
        history = list(reader)
    receipt = fixture["cancellation"]
    effective_date = datetime.fromisoformat(receipt["effective_at"]).date()
    results = []
    for case in fixture["cases"]:
        row = {**fixture["transaction_template"], "txn_id": case["txn_id"], "txn_date": case["txn_date"]}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "transactions.csv"
            with path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows([*history, row])
            result = analyze(path, as_of=fixture["as_of"], date_field="txn_date")
        transaction = next(x for x in result["transactions_annotated"] if x["txn_id"] == case["txn_id"])
        subscription = next(x for x in result["subscriptions"] if x["group_id"] == transaction["group_id"])
        has_receipt = case.get("has_receipt", True)
        decision, evidence = cancellation_check(transaction, row["posted_date"], receipt if has_receipt else None)
        assert decision == case["expected"]
        if evidence:
            assert evidence["cancellation"]["receipt_id"] == receipt["receipt_id"]
            assert evidence["charge"]["txn_id"] == row["txn_id"]
            assert evidence["charge"]["amount_twd"] == 390
            assert evidence["charge"]["transaction_date"] == row["txn_date"]
            assert evidence["charge"]["posting_date"] == row["posted_date"]
            prior = max(x["date"] for x in subscription["charges"] if x["txn_id"] != row["txn_id"])
            evidence["prior_charge_reference"] = [
                {"txn_id": x["txn_id"], "date": x["date"].isoformat(), "amount_twd": x["amount_twd"]}
                for x in subscription["charges"] if x["date"] == prior and x["txn_id"] != row["txn_id"]
            ]
        results.append({
            "case": case["id"],
            "transaction_date": row["txn_date"],
            "posting_date": row["posted_date"],
            "existing_status": subscription["status"],
            "existing_verdict": subscription["verdict"],
            "existing_flags": subscription["flags"],
            "existing_has_dispute_evidence": False,
            "posting_date_only_alert": has_receipt and date.fromisoformat(row["posted_date"]) > effective_date,
            "research_decision": decision,
            "evidence": evidence,
        })
    return results


def existing_controls():
    result = analyze(DATA / "transactions_mock.csv")
    checks = {
        "promo_ending": "scheduled_price_change",
        "price_up": "confirm_price_terms",
        "trial_to_paid": "confirm_trial_terms",
        "duplicate_charge": "review_historical_duplicate",
    }
    controls = []
    for flag, decision in checks.items():
        sub = next(x for x in result["subscriptions"] if flag in x["flags"])
        evidence = sub["evidence_txn_ids"][flag]
        assert evidence
        if flag == "promo_ending":
            assert sub["flag_details"][flag]["regular_price_twd"] == 299
        if flag == "trial_to_paid":
            assert any(x["txn_id"] in evidence and x["amount_twd"] == 0 for x in result["transactions_annotated"])
        controls.append({
            "service": sub["canonical_name"], "flag": flag, "existing_verdict": sub["verdict"],
            "research_route": decision, "evidence_txn_ids": evidence,
        })
    return controls


def annual_experiment():
    snapshots = {}
    today = config.AS_OF
    deadline = today + timedelta(days=13)
    with (DATA / "subscription_catalog.csv").open(encoding="utf-8-sig", newline="") as stream:
        annual_catalog = {row["canonical_name"] for row in csv.DictReader(stream) if row["cycle"] == "yearly"}

    def record(*args, **kwargs):
        result = run_full_pipeline(*args, **kwargs)
        snapshots[period] = result
        return result

    for period in (90, 365):
        tokens = [ui_server.create_consent({
            "bank_id": bank["bank_id"], "period_days": period, "agreed": True, "as_of": today.isoformat(),
        })["access_token"] for bank in ui_server.BANKS]
        with patch.object(ui_server, "run_full_pipeline", side_effect=record):
            ui_server.analyze_open_finance({"access_tokens": tokens, "as_of": today.isoformat()})

    result = snapshots[365]
    assert all(x["canonical_name"] != "Switch Online" for x in result["upcoming_charges"])
    assert all(x["canonical_name"] != "Switch Online" for x in snapshots[90]["groups"])
    candidate, = [
        g for g in result["groups"]
        if g["canonical_name"] in annual_catalog and len(g["charges"]) == 1
        and add_years(g["charges"][0]["date"], 1) == deadline
    ]
    known = sum(x["expected_amount_twd"] for x in result["upcoming_charges"] if x["date"] <= deadline)
    higher = known + candidate["charges"][0]["amount_twd"]
    assert (known, higher) == (1766, 2446)
    ask_at_2000 = known <= 2000 < higher
    ask_at_2500 = known <= 2500 < higher
    assert ask_at_2000 and not ask_at_2500
    return {
        "deadline": deadline.isoformat(), "candidate": candidate["canonical_name"],
        "evidence_txn_ids": candidate["charge_txn_ids"], "with_renewal_twd": higher,
        "without_renewal_twd": known, "ask_at_2000": ask_at_2000, "ask_at_2500": ask_at_2500,
        "observed_at_90_days": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write the synthetic results to this JSON file.")
    args = parser.parse_args()
    report = json.dumps({
        "synthetic": True,
        "cancellation_cases": cancellation_experiment(),
        "existing_controls": existing_controls(),
        "annual_confirmation": annual_experiment(),
    }, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(report + "\n", encoding="utf-8")
    else:
        print(report)
