import unittest
import json
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from contract_documents import extract_contract
from official_terms import _fetch_notion, _netflix_sections
from public_news import parse_news_feed, public_brand, search_public_news
from public_news_summary import NewsModelUnavailable, news_highlights, sign_news_titles, summarize_news


class ContractDocumentsAndNewsTests(unittest.TestCase):
    def test_public_netflix_reader_uses_only_the_matching_regional_body(self):
        markup = """<p>Navigation</p>
          <section class="kb-article" data-countries=",US,"><p>US contract</p></section>
          <section class="kb-article kb-article-variant" data-countries=",TW,HK,">
            <p>1. 台灣條款 <strong>的正文</strong></p><script>hiddenText()</script>
            <section><p>2. 付款</p></section>
          </section><p>Footer</p>"""
        self.assertEqual(_netflix_sections(markup, "TW"), ["1. 台灣條款 的正文", "2. 付款"])
        self.assertEqual(_netflix_sections(markup, "JP"), [])

    def test_notion_reader_loads_all_chunks_without_following_external_documents(self):
        def block(title, kind="text", children=()):
            return {"value": {"value": {"type": kind, "content": list(children),
                                        "properties": {"title": [[title]]}}}}

        def chunk(blocks, stack):
            return json.dumps({"recordMap": {"block": blocks}, "cursor": {"stack": stack}})

        first = chunk({"root": block("Allowed document", "page", ("a", "previous", "b")),
                       "a": block("First paragraph"),
                       "previous": block("Previous edition", "page", ("unfetched",))}, [["next"]])
        second = chunk({"b": block("Last paragraph")}, [])
        with patch("official_terms._read_public", side_effect=[first, second]) as network:
            self.assertEqual(_fetch_notion("root", "Allowed document"), ["First paragraph", "Last paragraph"])
            self.assertEqual(network.call_count, 2)
            self.assertEqual(network.call_args.args[2]["cursor"], {"stack": [["next"]]})

    def test_word_extracts_tabular_content_without_external_resources(self):
        payload = BytesIO()
        with ZipFile(payload, "w") as package:
            package.writestr("word/document.xml", """
                <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                  <w:body><w:p><w:r><w:t>第 20 條</w:t></w:r></w:p>
                  <w:tbl><w:tr><w:tc><w:p><w:r><w:t>未使用餘額概不退款</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
                  </w:body>
                </w:document>
            """)
        result = extract_contract(payload.getvalue(), "docx")
        self.assertIn("第 20 條\n未使用餘額概不退款", result["sections"][0]["text"])
        self.assertFalse(result["unreadable"])

    def test_feed_filters_time_brand_and_topic_and_separates_scam_alerts(self):
        items = (
            ("Netflix payment failed due to outage", "Mon, 23 Nov 2026 12:00:00 GMT"),
            ("Scam emails claim Netflix payment failed", "Sun, 22 Nov 2026 12:00:00 GMT"),
            ("Spotify payment failed due to outage", "Sun, 22 Nov 2026 12:00:00 GMT"),
            ("Netflix launches a comedy", "Sun, 22 Nov 2026 12:00:00 GMT"),
            ("Netflix hard to cancel for some users", "Wed, 01 Jul 2026 12:00:00 GMT"),
        )
        feed = "<rss><channel>" + "".join(
            f"<item><title>{title}</title><pubDate>{date}</pubDate>"
            "<link>https://example.com/news</link><source>示範新聞</source></item>"
            for title, date in items
        ) + "</channel></rss>"
        now = datetime(2026, 11, 28, tzinfo=timezone.utc)
        articles = parse_news_feed(feed.encode(), "Netflix", now)
        self.assertEqual([row["topics"] for row in articles],
                         [["扣款或付款失敗"], ["冒名付款通知或詐騙線索"]])
        for private in ("person@example.com", "0999-555-111", "https://example.com"):
            with self.subTest(value=private), self.assertRaises(ValueError):
                public_brand(private)

    def test_live_news_keeps_a_successful_edition_and_matches_brand_aliases(self):
        feed = b"""<rss><channel>
            <item><title>Disney Plus subscription price increases</title>
              <pubDate>Fri, 27 Nov 2026 12:00:00 GMT</pubDate>
              <link>https://example.com/prices</link></item>
            <item><title>Disney Plus launches a new show</title>
              <pubDate>Fri, 27 Nov 2026 12:00:00 GMT</pubDate>
              <link>https://example.com/show</link></item>
            <item><title>Disney+ payment failed</title>
              <pubDate>Thu, 26 Nov 2026 12:00:00 GMT</pubDate>
              <link>https://example.com/failed</link></item>
        </channel></rss>"""

        def fetch(request, timeout):
            if "gl=TW" in request.full_url:
                raise TimeoutError()
            self.assertIn("gl=US", request.full_url)
            return BytesIO(feed)

        now = datetime(2026, 11, 28, tzinfo=timezone.utc)
        with patch("public_news.urlopen", side_effect=fetch) as network:
            with patch("public_news.datetime") as clock:
                clock.now.return_value = now
                result = search_public_news("disney+")

        self.assertEqual(network.call_count, 2)
        self.assertTrue(result["partial"])
        self.assertEqual(result["fetched_at"], now.isoformat())
        self.assertEqual([row["topics"] for row in result["articles"]],
                         [["扣款或付款失敗"], ["訂閱收費、續訂與退款"]])

    def test_gemini_uses_only_signed_titles_and_rejects_invalid_summaries(self):
        titles = ["Disney+ 英國方案漲至 15 英鎊", "Disney+ 美國無廣告方案漲至 21.49 美元"]
        payload = {"titles": titles, "signature": sign_news_titles(titles)}
        duplicates = [
            {"text": "價格調整影響用戶數量", "sources": [1]},
            {"text": "價格調整影響用戶數量。", "sources": [2]},
        ]
        unsupported = {"text": "Disney+ 台灣方案調至 21.49 美元。", "sources": [1]}
        supported = {"text": "Disney+ 美國無廣告方案漲至 21.49 美元。", "sources": [2, 2]}
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            with patch("public_news_summary._generate_with_gemini", return_value=duplicates) as gemini:
                with self.assertRaises(ValueError):
                    summarize_news({**payload, "titles": ["未經新聞搜尋驗證的資料"]})
                gemini.assert_not_called()
                with self.assertRaises(NewsModelUnavailable):
                    summarize_news(payload)
            with patch("public_news_summary._generate_with_gemini", return_value=[unsupported, supported]) as gemini:
                self.assertEqual(summarize_news(payload), {
                    "points": [{**supported, "sources": [2]}]
                })
                gemini.assert_called_once_with([
                    {"id": 1, "evidence": titles[0]}, {"id": 2, "evidence": titles[1]}
                ], "test-key")
            with patch("public_news_summary._generate_with_gemini", return_value=[
                {"text": "未列出的來源", "sources": [3]}
            ]), self.assertRaises(NewsModelUnavailable):
                summarize_news(payload)

    def test_missing_gemini_key_does_not_generate_an_ai_summary(self):
        with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
            with patch("public_news_summary._generate_with_gemini") as gemini:
                with self.assertRaises(NewsModelUnavailable):
                    summarize_news({"titles": ["Disney+ 訂閱方案價格變動"]})
                gemini.assert_not_called()

    def test_prices_and_renewal_issues_are_visible_without_gemini(self):
        titles = [
            "Disney+、Hulu調漲逾一成，無廣告方案漲到21.49美元",
            "Disney+傳再漲價！無廣告方案月費大漲13%",
            "Disney+ 取消後仍被扣款，使用者提出申訴",
            "Fake Disney+ billing alert claims payments failed",
        ]
        self.assertEqual(news_highlights(titles), {
            "price": [
                {"text": "調整後價格（無廣告方案） 21.49美元", "sources": [1]},
                {"text": "漲幅（無廣告方案） 13%", "sources": [2]},
            ],
            "renewal": [{"text": "取消後仍遭扣款", "sources": [3]}],
        })

    def test_gemini_prioritizes_short_price_and_renewal_evidence(self):
        titles = [f"Disney+ 續訂付款第 {index} 則新聞 " + "內容" * 80 for index in range(10)]
        titles += ["Disney+ 月費漲到 21.49 美元", "Disney+ 續費失敗"]
        payload = {"titles": titles, "signature": sign_news_titles(titles)}
        with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}):
            with patch("public_news_summary._generate_with_gemini", return_value=[]) as gemini:
                self.assertEqual(summarize_news(payload), {"points": []})
        evidence, _ = gemini.call_args.args
        self.assertEqual(len(evidence), 2)
        self.assertEqual([row["id"] for row in evidence[:2]], [12, 11])
        self.assertTrue(all(len(row["evidence"]) <= 127 for row in evidence))
