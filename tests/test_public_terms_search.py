import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from public_terms_search import check_brand_terms, search_terms


def result(url, title="使用條款"):
    return {"url": url, "host": urlsplit(url).hostname, "title": title}


class BatchTermsTests(unittest.TestCase):
    @patch("public_terms_search.read_searched_terms")
    @patch("public_terms_search.search_terms")
    def test_taiwan_official_page_precedes_global_and_third_party(self, search, read):
        taiwan_terms = "https://www.acme.com.tw/tw/legal/terms"
        search.return_value = {"results": [
            result("https://www.acme.com/legal/terms"),
            result("https://acme.example.com/tw/legal/terms"),
            result("https://www.acme.com/hk-zh/legal/terms"),
            result("https://www.acme.com.tw/legal/privacy-policy/"),
            result(taiwan_terms),
        ]}
        read.return_value = {"source_url": taiwan_terms}

        self.assertEqual(check_brand_terms("Acme"), {
            "status": "checked", "region": "taiwan", "document": read.return_value,
        })
        read.assert_called_once_with(taiwan_terms)

    @patch("public_terms_search.fetch_official_terms")
    @patch("public_terms_search._search_web")
    def test_notion_plan_and_manual_search_use_official_versions(self, search, fetch):
        fetch.return_value = {"title": "Notion terms"}
        result = check_brand_terms(" ＮＯＴＩＯＮ  PLUS ")
        self.assertEqual(result["status"], "checked")
        self.assertEqual(result["document"], fetch.return_value)
        fetch.assert_called_once_with("notion-personal")
        self.assertEqual(search_terms("Notion Plus")["results"], result["official_links"])
        self.assertGreater(len(result["official_links"]), 1)
        search.assert_not_called()

    @patch("public_terms_search.read_searched_terms", side_effect=OSError)
    @patch("public_terms_search._search_web")
    def test_unreadable_official_page_keeps_its_link(self, search, read):
        result = check_brand_terms("Spotify Premium")
        self.assertEqual(result["status"], "unreadable")
        self.assertEqual(result["official_links"][0]["region"], "taiwan")
        read.assert_called_once_with(result["official_links"][0]["url"])
        search.assert_not_called()

    @patch("public_terms_search.read_searched_terms")
    def test_renewal_help_is_not_analyzed_as_a_contract(self, read):
        result = check_brand_terms("Nintendo Switch Online")
        self.assertEqual(result["status"], "official_links")
        self.assertFalse(result["official_links"][0]["readable"])
        read.assert_not_called()

    @patch("public_terms_search._search_web")
    def test_unknown_brand_discovery_tries_english_if_local_search_is_empty(self, search):
        candidate = result("https://acme.com/legal/terms")
        search.side_effect = [[], [candidate]]
        self.assertEqual(search_terms("Acme"), {"results": [candidate]})
        self.assertEqual([call.args[1] for call in search.call_args_list], ["tw-tzh", "us-en"])

    @patch("public_terms_search.read_searched_terms")
    @patch("public_terms_search.search_terms")
    def test_distinguishes_no_official_match_from_unreadable(self, search, read):
        search.return_value = {"results": [result("https://example.com/acme/terms")]}
        self.assertEqual(check_brand_terms("Acme"), {"status": "not_found"})
        read.assert_not_called()

        official = "https://acme.com.tw/terms"
        search.return_value = {"results": [result(official)]}
        read.side_effect = OSError
        self.assertEqual(check_brand_terms("Acme"), {"status": "unreadable", "sources": [official]})

    @patch("public_terms_search.search_terms")
    def test_private_input_is_rejected_before_network_use(self, search):
        with self.assertRaises(ValueError):
            check_brand_terms("person@example.com")
        search.assert_not_called()
