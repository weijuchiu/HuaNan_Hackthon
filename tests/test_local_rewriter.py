import json
import unittest
from unittest.mock import patch

from local_rewriter import ModelUnavailable, rewrite_dispute


class LocalRewriteTests(unittest.TestCase):
    def test_only_editable_lines_are_sent_to_an_installed_local_model(self):
        payload = {"instruction": "語氣強硬一點", "lines": ["請協助查核。"]}
        model = {"models": [{"name": "local:latest", "size": 15_000_000}]}
        reply = {"message": {"content": json.dumps({"lines": ["請務必查核。"]})}}
        with patch.dict("os.environ", {"SUBSIGHT_LOCAL_REWRITE_MODEL": "local:latest"}):
            with patch("local_rewriter._ollama", side_effect=[model, reply]) as mock:
                self.assertEqual(rewrite_dispute(payload), {"lines": ["請務必查核。"]})
                request = mock.call_args.args[2]
                self.assertEqual(json.loads(request["messages"][1]["content"]), payload)
                self.assertFalse(request["stream"])
        with patch("local_rewriter._ollama") as mock:
            with self.assertRaises(ValueError):
                rewrite_dispute({**payload, "lines": ["交易日 2026-11-05 · NT$ 90"]})
            mock.assert_not_called()

    def test_rejects_remote_models_and_inserted_amounts(self):
        payload = {"instruction": "改寫", "lines": ["請查核。"]}
        model = {"models": [{"name": "local:latest", "size": 15_000_000}]}
        remote = {"models": [{**model["models"][0], "remote_host": "https://example.com"}]}
        answer = {"message": {"content": json.dumps({"lines": ["請退 NT$ 99。"]})}}
        with patch.dict("os.environ", {"SUBSIGHT_LOCAL_REWRITE_MODEL": "local:latest"}):
            with patch("local_rewriter._ollama", return_value=remote) as mock:
                with self.assertRaises(ModelUnavailable):
                    rewrite_dispute(payload)
                self.assertEqual(mock.call_count, 1)
            with patch("local_rewriter._ollama", side_effect=[model, answer]):
                with self.assertRaises(ModelUnavailable):
                    rewrite_dispute(payload)
