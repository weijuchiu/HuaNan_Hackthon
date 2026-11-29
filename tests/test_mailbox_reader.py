import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

import mailbox_reader as mail


class MailboxReaderTests(unittest.TestCase):
    def test_oauth_session_binds_one_code_exchange_to_its_browser_and_uses_pkce(self):
        with patch.object(mail, "oauth_settings", return_value=("test-client", "test-secret")):
            key, url = mail.begin_gmail("http://127.0.0.1:8766/api/mail/callback")
            self.addCleanup(mail.forget_gmail, key)
            parsed = parse_qs(urlsplit(url).query)
            self.assertEqual(parsed["scope"], [mail.SCOPE])
            self.assertEqual(parsed["code_challenge_method"], ["S256"])
            with patch.object(mail, "_json_request", return_value={"scope": mail.SCOPE, "access_token": "test-token"}) as exchange:
                with self.assertRaises(ValueError):
                    mail.finish_gmail(None, parsed["state"][0], "wrong-browser")
                exchange.assert_not_called()
                mail.finish_gmail(key, parsed["state"][0], "test-code")
                self.assertIn("code_verifier", exchange.call_args.kwargs["form"])
                self.assertEqual(mail.gmail_token(key), "test-token")
                with self.assertRaises(ValueError):
                    mail.finish_gmail(key, parsed["state"][0], "replay")
                self.assertEqual(exchange.call_count, 1)
                mail.forget_gmail(key)
                self.assertIsNone(mail.gmail_token(key))

    def test_search_requests_only_selected_period_and_message_metadata(self):
        with patch.object(mail, "_json_request", side_effect=[
            {"messages": [{"id": "positive"}, {"id": "../../not-a-message"}], "nextPageToken": "next"},
            {"snippet": "subscription", "payload": {"headers": [{"name": "Subject", "value": "Receipt"}]}},
        ]) as google:
            result = mail.search_gmail("test-token", 90)
        first, second = [parse_qs(urlsplit(call.args[0]).query) for call in google.call_args_list]
        self.assertIn("newer_than:90d", first["q"][0])
        self.assertIn("自動扣款", first["q"][0])
        self.assertEqual(second["format"], ["metadata"])
        self.assertEqual(second["metadataHeaders"], ["Subject", "Date"])
        self.assertEqual(result, {"messages": [{"subject": "Receipt", "date": "", "snippet": "subscription"}],
                                  "more": True, "failed": 1})
