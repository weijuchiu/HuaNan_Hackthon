import unittest
from pathlib import Path

import ui_server
from ui_server import (
    analyze_open_finance,
    analyze_request,
    authorized_transactions,
    create_consent,
    compare_open_finance,
    expanded_demo_csv,
    get_consent,
    revoke_consent,
)


ROOT = Path(__file__).resolve().parents[1]


class LocalUIAnalysisTests(unittest.TestCase):
    def test_csv_comparison_profile_uses_observed_dates_per_account(self):
        content = (
            "txn_id,account_id,txn_date,posted_date,amount_twd,raw_description\n"
            "a1,card_a,2026-11-05,2026-11-07,90,PRIVATE MERCHANT\n"
            "b1,card_b,2026-10-01,2026-10-02,39,OTHER\n"
            "a2,card_a,,2026-11-15,190,POSTING ONLY\n"
            "no-account,,2026-12-01,2026-12-02,30,OTHER\n"
        )
        self.assertEqual(ui_server.csv_comparison_profile({"csv_content": content}), {
            "transaction_count": 4,
            "accounts": [
                {"id": "card_a", "start": "2026-11-05", "end": "2026-11-15"},
                {"id": "card_b", "start": "2026-10-01", "end": "2026-10-01"},
            ],
        })

    def test_receipt_comparison_limits_ledger_fields_and_can_scope_excel_csv_account(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description\n"
            "apple-a,card_a,2026-11-05,90,APPLE.COM/BILL\n"
            "apple-b,card_b,2026-11-05,90,APPLE.COM/BILL\n"
            "refund,card_a,2026-11-05,-90,APPLE.COM/BILL\n"
            "other,card_a,2026-11-05,90,OTHER\n"
        )
        request = {"source": "csv", "csv_content": content, "csv_account": "card_a"}
        candidates = ui_server.receipt_comparison_candidates(request)["receipt_candidates"]
        self.assertEqual([row["txn_id"] for row in candidates], ["apple-a"])
        self.assertNotIn("account_id", candidates[0])
        self.assertNotIn("raw_description", candidates[0])
        with self.assertRaises(ValueError):
            ui_server.receipt_comparison_candidates(dict(request, email_body="not accepted"))

    def test_expanded_csv_download_matches_the_saved_ledger_and_imports_as_regular_csv(self):
        download = expanded_demo_csv()
        self.assertEqual(download, (ROOT / "transactions_web_demo.csv").read_bytes())
        result = analyze_request({"csv_content": download.decode("utf-8-sig"), "as_of": "2026-11-05"})
        self.assertEqual(result["source"], "uploaded_csv")
        self.assertEqual(result["transaction_count"], 491)
        self.assertEqual(len(result["receipt_candidates"]), 22)
        self.assertFalse(result["renewal_firewall"]["cancellation_reviews"])

    def test_expanded_web_demo_has_at_least_sixteen_records_in_core_views(self):
        result = analyze_request({"demo": True, "demo_variant": "expanded"})
        subscriptions = result["subscriptions"]
        current = [row for row in subscriptions if row["status"] != "ended"]
        firewall = result["renewal_firewall"]
        before = {signal["service"] for signal in firewall["triage"] if signal["route"] == "scheduled_price_change"}
        before |= {item["canonical_name"] for item in result["reminders"] if item["type"] == "annual_charge"}
        confirmed_disputes = [item for item in firewall["cancellation_reviews"] if item["status"] == "prepare_dispute_evidence"]
        resolved = [item for item in firewall["cancellation_reviews"] if item["status"] in {
            "pre_cancellation_transaction", "refund_observed",
        }]
        counts = {
            "current": len(current),
            "overlap": sum("overlap" in row["flags"] for row in current),
            "history": len(subscriptions) - len(current),
            "documented difficulty": sum(bool(row["cancellation_difficulty"]["paths"]) for row in current),
            "before": len(before),
            "resolved": len(resolved),
            "risk": len(firewall["transaction_risk"]["findings"]),
            "receipt": len(result["receipt_candidates"]),
        }
        for name, count in counts.items():
            with self.subTest(view=name):
                self.assertGreaterEqual(count, 16)
        self.assertTrue(all(item["evidence"]["cancellation"]["receipt_id"].startswith("WEB-DEMO-CANCEL-")
                            for item in confirmed_disputes))
        self.assertGreater(len(confirmed_disputes), 0)

    def test_source_comparison_reports_only_shared_account_and_period_as_possible_gaps(self):
        token = create_consent({
            "bank_id": "harbor_bank", "period_days": 90, "as_of": "2026-11-07", "agreed": True,
        })["access_token"]
        self.addCleanup(revoke_consent, token)
        content = (ROOT / "research/subsight_upload_sample.csv").read_text(encoding="utf-8-sig")
        payload = {
            "access_token": token, "csv_content": content, "csv_account": "card_a",
            "csv_start": "2026-10-01", "csv_end": "2026-11-30",
        }
        result = compare_open_finance(payload)
        self.assertEqual((result["common_start"], result["common_end"]), ("2026-10-01", "2026-11-07"))
        self.assertEqual(result["csv_other_account_count"], 4)
        buckets = result["buckets"]
        self.assertGreater(buckets["api_only"]["api_count"], 0)
        self.assertGreater(buckets["csv_only"]["csv_count"], 0)
        self.assertEqual(buckets["outside_scope"]["csv_count"], 4)
        self.assertEqual(sum(bucket["csv_count"] for bucket in buckets.values()), 11)
        with self.assertRaisesRegex(ValueError, "沒有交集"):
            compare_open_finance(dict(payload, csv_start="2026-12-01", csv_end="2026-12-31"))
        revoke_consent(token)
        with self.assertRaises(ValueError):
            compare_open_finance(payload)

    def test_reconciliation_keeps_ambiguous_charges_and_preserves_field_conflicts(self):
        def row(identifier, name, amount, date="2026-10-01", posted="2026-10-01"):
            return dict(txn_id=identifier, raw_description=name, amount_twd=amount, txn_date=date, posted_date=posted)

        api = [row("a1", "ＡＢＣ", "120"), row("a2", "Dup", "19"), row("a3", "Dup", "19"),
               row("a4", "Amount", "90"), row("a5", "Posted", "390"), row("a6", "Only API", "10")]
        csv = [row("c1", "abc", "120.00"), row("c2", "Dup", "19"), row("c3", "Dup", "20"),
               row("c4", "Amount", "99"), row("c5", "Posted", "390", posted="2026-10-03"),
               row("c6", "Only CSV", "15"), row("c7", "Posting only", "30", date="")]
        start = ui_server._parse_as_of("2026-10-01")
        result = ui_server.reconcile_transactions(api, csv, start, start)
        self.assertEqual(result["matched"]["csv_count"], 1)
        self.assertEqual((result["ambiguous"]["api_count"], result["ambiguous"]["csv_count"]), (2, 2))
        self.assertEqual({sample["reason"] for sample in result["difference"]["samples"]}, {"amount", "posting_date"})
        self.assertEqual(result["outside_scope"]["samples"][0]["reason"], "missing_date")
        self.assertEqual((result["api_only"]["api_count"], result["csv_only"]["csv_count"]), (1, 1))

    def test_receipt_candidates_include_only_positive_apple_charges_with_minimal_fields(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description,orig_currency,orig_amount\n"
            "apple,private-account,2026-11-05,90,APPLE.COM/BILL,TWD,90.00\n"
            "other-apple,second-private-account,2026-11-05,90,APPLE.COM/BILL,TWD,90.00\n"
            "refund,private-account,2026-11-05,-90,APPLE.COM/BILL,TWD,-90.00\n"
            "retail,private-account,2026-11-05,90,LOCAL SHOP,,\n"
        )
        result = analyze_request({"csv_content": content, "as_of": "2026-11-05"})
        candidate, other = result["receipt_candidates"]
        self.assertEqual([candidate["txn_id"], other["txn_id"]], ["apple", "other-apple"])
        self.assertEqual(candidate["orig_amount"], "90.00")
        self.assertEqual([candidate["source_id"], other["source_id"]], ["SOURCE_01", "SOURCE_02"])
        self.assertEqual(set(candidate), {"txn_id", "source_id", "txn_date", "posted_date", "amount_twd", "orig_amount", "orig_currency"})

    def test_monthly_retail_and_mixed_accounts_do_not_look_like_subscriptions(self):
        header = "txn_id,account_id,txn_date,amount_twd,raw_description,merchant_code,recurring_indicator"
        lines = [header]
        for month in (7, 8, 9, 10):
            date = f"2026-{month:02d}-05"
            lines.append(f"retail-{month},card_a,{date},149,MORNING SHOP XX,5812,")
            lines.append(f"mixed-{month},card_{month % 2},{date},149,CLOUD SERVICE XX,,")
            lines.append(f"normal-{month},card_a,{date},149,LANGUAGE COURSE XX,,")
            noisy_code = "5812" if month == 9 else ""
            lines.append(f"noisy-{month},card_a,{date},149,UNKNOWN CLUB MONTHLY,{noisy_code},")
        lines.append("signal,card_a,2026-10-12,99,NEW UNKNOWN SERVICE,5411,true")
        result = analyze_request({"csv_content": "\n".join(lines), "as_of": "2026-11-01"})
        subscriptions = {row["canonical_name"]: row for row in result["subscriptions"]}
        self.assertNotIn("MORNING SHOP XX", subscriptions)
        self.assertNotIn("CLOUD SERVICE XX", subscriptions)
        self.assertEqual(subscriptions["LANGUAGE COURSE XX"]["status"], "suspected")
        self.assertEqual(subscriptions["UNKNOWN CLUB MONTHLY"]["status"], "suspected")
        marked = subscriptions["NEW UNKNOWN SERVICE"]
        self.assertEqual(marked["status"], "suspected")
        self.assertEqual(marked["recurrence_evidence"]["payment_indicators"], ["recurring_indicator"])

    def test_cancellation_difficulty_shows_scope_factors_and_unverified_services(self):
        result = analyze_request({"demo": True})
        profiles = {item["canonical_name"]: item["cancellation_difficulty"] for item in result["subscriptions"]}
        netflix, apple, carrier = profiles["Netflix"]["paths"]
        self.assertEqual(netflix["score"], 5)
        self.assertEqual(len(netflix["steps"]), 3)
        self.assertTrue(netflix["source_url"].startswith("https://help.netflix.com/"))
        self.assertEqual((netflix["signup_step_count"], netflix["cancellation_step_count"], netflix["step_difference"]), (4, 3, -1))
        self.assertEqual((apple["channel"], carrier["channel"]), ("app_store", "carrier"))
        self.assertIsNone(apple["step_difference"])
        self.assertIsNone(carrier["cancellation_step_count"])
        self.assertTrue(carrier["entry_url"].startswith("https://www.cht.com.tw/"))
        notion, notion_apple = profiles["Notion"]["paths"]
        self.assertEqual(notion["step_difference"], 1)
        self.assertIsNone(notion_apple["step_difference"])
        self.assertEqual([path["score"] for path in profiles["iCloud+"]["paths"]], [5, 15])
        phone, = profiles["○○健身房月費"]["paths"]
        self.assertEqual(phone["factors"]["method"], 45)
        self.assertTrue(phone["simulated"])
        unknown = profiles["○○人壽醫療險"]
        self.assertEqual((unknown["status"], unknown["paths"]), ("unverified", []))
        self.assertIn("apps.apple.com", unknown["channel_guidance"]["app_store"]["entry_url"])

    def test_dataset_total_includes_rows_without_a_subscription_estimate(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description,is_refund\n"
            "charge,card_a,2026-11-01,199.50,BOOKSTORE,false\n"
            "refund,card_a,2026-11-02,20,BOOKSTORE,true\n"
            "other,card_a,2026-11-02,50.25,BAKERY,false\n"
        )
        result = analyze_request({"csv_content": content, "as_of": "2026-11-03"})
        self.assertEqual(result["transaction_count"], 3)
        self.assertEqual(result["dataset_net_twd"], 229.75)
        self.assertEqual(result["overview"]["monthly_total_twd"], 0)

    def test_previous_month_uses_calendar_month_and_the_selected_date_field(self):
        content = (
            "txn_id,txn_date,posted_date,amount_twd,raw_description,is_refund\n"
            "before,2026-11-29,2026-11-30,1000,BEFORE,false\n"
            "start,2026-11-30,2026-12-01,100.25,START,false\n"
            "refund,2026-12-04,2026-12-06,15.50,REFUND,true\n"
            "end,2026-12-31,2026-12-31,49.25,END,false\n"
            "after,2026-12-31,2027-01-01,999,AFTER,false\n"
        )
        result = analyze_request({"csv_content": content, "as_of": "2027-01-05", "date_field": "posted_date"})
        self.assertEqual(result["previous_month"], {
            "start_date": "2026-12-01", "end_date": "2026-12-31",
            "transaction_count": 3, "net_twd": 134.0,
        })
        self.assertEqual(result["transaction_count"], 5)

    def test_cancellation_rubric_scores_apple_names_and_documented_payment_channels(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description,channel,recurring_indicator\n"
            "arcade,card_a,2026-11-01,220,APPLE ARCADE,,true\n"
            "music,card_a,2026-11-01,165,APPLE MUSIC,Google Play,true\n"
            "app,card_a,2026-11-01,49,UNKNOWN GAME,App Store,true\n"
            "pay,card_a,2026-11-01,25,UNKNOWN CLUB,Apple Pay,true\n"
        )
        result = analyze_request({"csv_content": content, "as_of": "2026-11-03"})
        profiles = {item["canonical_name"]: item["cancellation_difficulty"] for item in result["subscriptions"]}
        rubric = result["cancellation_rubric"]
        arcade, = profiles["APPLE ARCADE"]["paths"]
        self.assertEqual((arcade["channel"], arcade["score"], arcade["level"]), ("app_store", 10, "low"))
        self.assertEqual(arcade["factors"]["steps"], 2 * rubric["steps"]["per_additional"])
        google = next(path for path in profiles["APPLE MUSIC"]["paths"] if path["channel"] == "google_play")
        self.assertTrue(google["minimum_steps"])
        self.assertEqual(profiles["APPLE MUSIC"]["observed_channels"], ["google_play"])
        self.assertEqual(profiles["UNKNOWN GAME"]["paths"][0]["channel"], "app_store")
        self.assertEqual(profiles["UNKNOWN CLUB"]["status"], "unverified")

    def test_simulated_cancellation_path_is_excluded_from_csv_upload(self):
        result = analyze_request({"csv_content": (ROOT / "mock_data/output/transactions_mock.csv").read_text(encoding="utf-8-sig"),
                                  "as_of": "2026-11-05"})
        gym = next(item for item in result["subscriptions"] if item["canonical_name"] == "○○健身房月費")
        self.assertEqual(gym["cancellation_difficulty"]["status"], "unverified")

    def test_demo_returns_overlap_and_duplicate_findings(self):
        result = analyze_request({
            "demo": True,
        })

        self.assertEqual(result["source"], "demo")
        self.assertEqual(result["as_of"], "2026-11-05")
        self.assertEqual(result["transaction_count"], 246)
        self.assertEqual(len(result["subscriptions"]), 16)
        by_name = {item["canonical_name"]: item for item in result["subscriptions"]}
        self.assertIn("overlap", by_name["Netflix"]["flags"])
        self.assertIn("duplicate_charge", by_name["Disney+"]["flags"])
        self.assertEqual(by_name["○○人壽醫療險"]["actionability"], "protected")
        self.assertNotIn("raw_description", result)

    def test_cross_source_duplicate_is_visible_with_anonymous_evidence(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description\n"
            "a,card-a,2026-08-05,390,NETFLIX.COM\n"
            "b,card-b,2026-08-07,395,NETFLIX.COM\n"
            "c,card-a,2026-09-05,390,NETFLIX.COM\n"
            "d,card-a,2026-10-05,390,NETFLIX.COM\n"
        )
        result = analyze_request({
            "csv_content": content,
            "as_of": "2026-11-05",
        })
        netflix = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "Netflix"
        )
        self.assertIn("cross_source_duplicate", netflix["flags"])
        self.assertEqual(
            len(netflix["flag_details"]["cross_source_duplicate"]["pairs"]),
            1,
        )
        self.assertEqual(
            netflix["flag_details"]["cross_source_duplicate"]["pairs"][0]["source_ids"],
            netflix["source_ids"],
        )
        self.assertEqual(
            [item["type"] for item in result["anomalies"]],
            ["cross_source_duplicate"],
        )

    def test_uploaded_csv_is_analyzed_without_echoing_input(self):
        content = (
            "txn_id,txn_date,amount_twd,raw_description\n"
            "a,2026-08-01,199,Example Club\n"
            "b,2026-09-01,199,Example Club\n"
            "c,2026-10-02,199,Example Club\n"
        )
        result = analyze_request({
            "csv_content": content,
            "as_of": "2026-11-05",
        })

        self.assertEqual(result["source"], "uploaded_csv")
        self.assertEqual(result["transaction_count"], 3)
        self.assertEqual(len(result["subscriptions"]), 1)
        self.assertNotIn("raw_description", str(result))

    def test_ui_exposes_anonymous_sources_and_classification_evidence(self):
        result = analyze_request({
            "demo": True,
            "as_of": "2026-11-05",
        })
        netflix = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "Netflix"
        )
        self.assertIn("classification_type", netflix)
        self.assertIn("confidence", netflix)
        self.assertTrue(netflix["classification_evidence_txn_ids"])
        self.assertTrue(netflix["rules_used"])
        self.assertTrue(all(
            "account_id" not in charge for charge in netflix["charges"]
        ))

    def test_feedback_rules_apply_and_invalid_feedback_is_rejected(self):
        content = (
            "txn_id,account_id,txn_date,amount_twd,raw_description\n"
            "a,card-a,2026-08-01,199,Example Club\n"
            "b,card-a,2026-09-01,199,Example Club\n"
            "c,card-a,2026-10-02,199,Example Club\n"
        )
        result = analyze_request({
            "csv_content": content,
            "as_of": "2026-11-05",
            "feedback_rules": [{
                "match_name": "EXAMPLE CLUB",
                "action": "not_subscription",
            }],
        })
        self.assertFalse(result["subscriptions"])

        with self.assertRaisesRegex(ValueError, "回饋規則欄位無效"):
            analyze_request({
                "csv_content": content,
                "as_of": "2026-11-05",
                "feedback_rules": [{
                    "match_name": "EXAMPLE CLUB",
                    "action": "unknown",
                }],
            })

    def test_csv_can_select_posted_date(self):
        content = (
            "posted_date,amount_twd,raw_description\n"
            "2026-08-01,199,Example Club\n"
            "2026-09-01,199,Example Club\n"
        )
        result = analyze_request({
            "csv_content": content,
            "date_field": "posted_date",
            "as_of": "2026-11-05",
        })

        self.assertEqual(result["transaction_count"], 2)

    def test_invalid_csv_inputs_have_actionable_errors(self):
        cases = [
            ({"csv_content": ""}, "CSV 檔案是空的"),
            ({"csv_content": "date,amount\n2026-01-01,1\n"}, "CSV 缺少必要欄位"),
            ({"csv_content": "txn_date,amount_twd,raw_description\n"}, "沒有交易紀錄"),
            (
                {
                    "csv_content": (
                        "txn_date,amount_twd,raw_description\n"
                        "2026-13-40,1,Example\n"
                    )
                },
                "Invalid transaction date",
            ),
            (
                {
                    "csv_content": (
                        "txn_date,amount_twd,raw_description\n"
                        "2026-01-01,1,Example\n"
                    ),
                    "date_field": "posted_date",
                },
                "CSV 缺少日期欄位",
            ),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                with self.assertRaisesRegex(ValueError, expected):
                    analyze_request(payload)

    def test_ui_page_and_launcher_are_present(self):
        self.assertTrue((ROOT / "web" / "index.html").is_file())
        self.assertTrue((ROOT / "run_ui.py").is_file())

    def test_simulated_banks_expose_only_public_institution_details(self):
        self.assertEqual(len(ui_server.BANKS), 3)
        public_banks = [
            {key: bank[key] for key in ("bank_id", "display_name", "account_label")}
            for bank in ui_server.BANKS
        ]
        self.assertTrue(all("account_id" not in bank for bank in public_banks))
        self.assertTrue(all("模擬" in bank["display_name"] for bank in public_banks))

    def test_consent_requires_agreement_and_can_be_revoked_or_expire(self):
        with self.assertRaisesRegex(ValueError, "同意"):
            create_consent({
                "bank_id": "harbor_bank",
                "period_days": 90,
                "as_of": "2026-11-05",
                "agreed": False,
            })

        consent = create_consent({
            "bank_id": "harbor_bank",
            "period_days": 90,
            "as_of": "2026-11-05",
            "agreed": True,
        })
        self.assertEqual(consent["scope"], ["transactions.read"])
        self.assertEqual(consent["period_start"], "2026-08-08")
        self.assertEqual(get_consent(consent["access_token"])["bank_id"], "harbor_bank")
        self.assertTrue(revoke_consent(consent["access_token"]))
        with self.assertRaisesRegex(ValueError, "撤銷"):
            get_consent(consent["access_token"])

        expired = create_consent({
            "bank_id": "forest_bank",
            "period_days": 90,
            "as_of": "2026-11-05",
            "agreed": True,
        })
        ui_server._CONSENTS[expired["access_token"]]["expires_at"] = (
            ui_server.datetime.now(ui_server.timezone.utc) - ui_server.timedelta(seconds=1)
        )
        with self.assertRaisesRegex(ValueError, "撤銷"):
            get_consent(expired["access_token"])

    def test_authorized_transaction_api_returns_only_the_granted_account_data(self):
        consent = create_consent({
            "bank_id": "harbor_bank",
            "period_days": 90,
            "as_of": "2026-11-05",
            "agreed": True,
        })
        response = authorized_transactions(consent["access_token"])

        self.assertTrue(response["is_simulated"])
        self.assertEqual(response["bank_name"], "海港銀行（模擬）")
        self.assertGreater(response["transaction_count"], 0)
        self.assertEqual(response["transaction_count"], len(response["transactions"]))
        self.assertTrue(all(
            "account_id" not in transaction
            for transaction in response["transactions"]
        ))

    def test_open_finance_aggregates_authorized_accounts_in_the_same_pipeline(self):
        consents = [
            create_consent({
                "bank_id": bank_id,
                "period_days": 365,
                "as_of": "2026-11-05",
                "agreed": True,
            })
            for bank_id in ("harbor_bank", "forest_bank")
        ]
        result = analyze_open_finance({
            "access_tokens": [consent["access_token"] for consent in consents],
            "as_of": "2026-11-05",
        })

        self.assertEqual(result["source"], "open_finance")
        self.assertEqual(result["transaction_count"], 231)
        self.assertEqual(len(result["institutions"]), 2)
        self.assertEqual(
            [institution["transaction_count"] for institution in result["institutions"]],
            [118, 113],
        )
        self.assertEqual(
            [institution["bank_name"] for institution in result["institutions"]],
            ["海港銀行（模擬）", "青禾銀行（模擬）"],
        )
        netflix = next(
            item for item in result["subscriptions"]
            if item["canonical_name"] == "Netflix"
        )
        self.assertTrue(netflix["source_ids"])
        self.assertNotIn("account_id", str(result))
        self.assertNotIn("raw_description", str(result))

    def test_open_finance_rejects_revoked_tokens_and_duplicate_banks(self):
        consent = create_consent({
            "bank_id": "harbor_bank",
            "period_days": 365,
            "as_of": "2026-11-05",
            "agreed": True,
        })
        with self.assertRaisesRegex(ValueError, "重複"):
            analyze_open_finance({
                "access_tokens": [consent["access_token"], consent["access_token"]],
                "as_of": "2026-11-05",
            })
        revoke_consent(consent["access_token"])
        with self.assertRaisesRegex(ValueError, "撤銷"):
            analyze_open_finance({
                "access_tokens": [consent["access_token"]],
                "as_of": "2026-11-05",
            })


if __name__ == "__main__":
    unittest.main()
