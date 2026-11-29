import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from public_terms_search import check_brand_terms


def result(url, title="使用條款"):
    return {"url": url, "host": urlsplit(url).hostname, "title": title}


class BatchTermsTests(unittest.TestCase):
    @patch("public_terms_search.read_searched_terms")
    @patch("public_terms_search.search_terms")
    def test_taiwan_official_page_precedes_global_and_third_party(self, search, read):
        taiwan_terms = "https://www.spotify.com/tw/legal/end-user-agreement/"
        search.return_value = {"results": [
            result("https://www.spotify.com/legal/end-user-agreement/"),
            result("https://spotify.example.com/tw/legal/terms"),
            result("https://www.spotify.com/hk-zh/legal/end-user-agreement/"),
            result("https://www.spotify.com/tw/legal/privacy-policy/"),
            result(taiwan_terms),
        ]}
        read.return_value = {"source_url": taiwan_terms}

        self.assertEqual(check_brand_terms("Spotify"), {
            "status": "checked", "region": "taiwan", "document": read.return_value,
        })
        read.assert_called_once_with(taiwan_terms)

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
