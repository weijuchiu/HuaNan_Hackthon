import unittest
import json
from datetime import datetime, timezone
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from contract_documents import extract_contract
from official_terms import _fetch_notion, _netflix_sections
from public_news import parse_news_feed, public_brand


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
