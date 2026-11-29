"""Read public terms from fixed, first-party provider endpoints."""

import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.request import HTTPRedirectHandler, Request, build_opener


NETFLIX_TW_ZH = "https://help.netflix.com/zh-tw/legal/termsofuse"
NETFLIX_TW_EN = "https://help.netflix.com/en/legal/termsofuse"
NOTION_ORIGIN = "https://notion.notion.site"
NOTION_READER = f"{NOTION_ORIGIN}/api/v3/loadPageChunk"
OFFICIAL_TERMS = {
    "netflix-tw-zh": ("Netflix", "台灣 · 繁體中文", NETFLIX_TW_ZH, "TW"),
    "netflix-tw-en": ("Netflix", "台灣 · 英文", NETFLIX_TW_EN, "TW"),
    "notion-personal": (
        "Notion", "個人使用條款", f"{NOTION_ORIGIN}/Personal-Use-Terms-of-Service-00e4e5d0f2b9411cbee6493f15779500",
        "00e4e5d0-f2b9-411c-bee6-493f15779500",
    ),
    "notion-organization": (
        "Notion", "組織訂閱協議", f"{NOTION_ORIGIN}/master-subscription-agreement",
        "4e1c5dd3-e3de-45df-a4a8-ed60f1a43da0",
    ),
}
MAX_RESPONSE_BYTES = 2_000_000
MAX_TERMS_LENGTH = 400_000
NOTION_STEPS = 8
DATE_TOKEN = re.compile(
    r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+\d{1,2},?\s+\d{4}\b|\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日|\b\d{4}-\d{2}-\d{2}\b",
    re.I,
)
DATE_LABEL = re.compile(r"effective|last (?:updated|revised)|生效|更新日期|修訂日期|最後更新|上次更新|最後修訂", re.I)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_public(url, accept, payload=None):
    if url not in (NETFLIX_TW_ZH, NETFLIX_TW_EN, NOTION_READER):
        raise ValueError("來源不在官方擷取清單。")
    headers = {"Accept": accept, "User-Agent": "SubscriptionContractReader/1.0", "Cache-Control": "no-cache"}
    data = None
    if payload is not None:
        headers.update({"Content-Type": "application/json", "Origin": NOTION_ORIGIN})
        data = json.dumps(payload).encode("utf-8")
    with build_opener(_NoRedirect()).open(Request(url, data=data, headers=headers), timeout=7) as response:
        if response.headers.get_content_type() != accept:
            raise ValueError("官網沒有回傳預期的文件格式。")
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError("官網回傳的文件超過擷取上限。")
        return body.decode(response.headers.get_content_charset() or "utf-8")


class _NetflixBody(HTMLParser):
    break_tags = {"p", "li", "ol", "ul", "div", "br", "h1", "h2", "h3", "h4", "h5", "table", "tr", "blockquote"}

    def __init__(self, country):
        super().__init__(convert_charrefs=True)
        self.country = country
        self.depth = 0
        self.skipped = None
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "section":
            if self.depth:
                self.depth += 1
            else:
                values = dict(attrs)
                countries = (values.get("data-countries") or "").split(",")
                if "kb-article" in (values.get("class") or "").split() and self.country in countries:
                    self.depth = 1
        if not self.depth:
            return
        if tag in ("style", "script"):
            self.skipped = tag
        elif tag in self.break_tags and not self.skipped:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if not self.depth:
            return
        if tag == self.skipped:
            self.skipped = None
        if not self.skipped and tag in self.break_tags:
            self.parts.append("\n")
        if tag == "section":
            self.depth -= 1

    def handle_data(self, data):
        if self.depth and not self.skipped:
            self.parts.append(re.sub(r"\s+", " ", data))


def _netflix_sections(markup, country):
    parser = _NetflixBody(country)
    parser.feed(markup)
    return [line.strip() for line in "".join(parser.parts).splitlines() if line.strip()]


def _notion_lines(blocks, page_id, expected_title):
    root = blocks.get(page_id, {})

    def title(block):
        return "".join(item[0] for item in (block.get("properties", {}).get("title") or [])
                       if isinstance(item, list) and item and isinstance(item[0], str)).strip()

    if title(root) != expected_title or not root.get("content"):
        raise ValueError("官網回傳的文件標題不符。")
    visited = {page_id}

    def walk(parent):
        for child_id in parent.get("content", []):
            if child_id in visited:
                continue
            visited.add(child_id)
            block = blocks.get(child_id)
            if not block:
                raise ValueError("官網正文有缺頁或缺段。")
            if block.get("type") in ("page", "link_to_page", "alias", "collection_view_page"):
                continue
            label = title(block)
            if label:
                yield label
            yield from walk(block)

    return list(walk(root))


def _fetch_notion(page_id, expected_title):
    blocks = {}
    cursor = {"stack": []}
    for number in range(NOTION_STEPS):
        payload = {"pageId": page_id, "limit": 100, "cursor": cursor, "chunkNumber": number, "verticalColumns": False}
        chunk = json.loads(_read_public(NOTION_READER, "application/json", payload))
        for key, record in chunk.get("recordMap", {}).get("block", {}).items():
            value = record.get("value")
            if isinstance(value, dict):
                value = value.get("value", value)
                if isinstance(value, dict):
                    blocks[key] = value
        cursor = chunk.get("cursor")
        if not isinstance(cursor, dict) or not isinstance(cursor.get("stack"), list):
            raise ValueError("官網回傳的分頁格式異常。")
        if not cursor["stack"]:
            return _notion_lines(blocks, page_id, expected_title)
    raise ValueError("官網正文超過可完整擷取的頁數。")


def fetch_official_terms(key):
    brand, version, source_url, document_key = OFFICIAL_TERMS[key]
    if brand == "Netflix":
        title = "Netflix 使用條款" if key.endswith("-zh") else "Netflix Terms of Use"
        lines = _netflix_sections(_read_public(source_url, "text/html"), document_key)
    else:
        title = "Personal Use Terms of Service" if key == "notion-personal" else "Master Subscription Agreement"
        lines = _fetch_notion(document_key, title)
    text = "\n".join(lines)
    if len(lines) < 8 or not 1_000 <= len(text) <= MAX_TERMS_LENGTH:
        raise ValueError("無法確認已讀到完整條款正文。")
    dates = list(dict.fromkeys(date for line in (*lines[:12], *lines[-12:])
                              if DATE_LABEL.search(line) for date in DATE_TOKEN.findall(line)))
    return {
        "brand": brand, "title": title, "version": version, "source_url": source_url,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "source_dates": dates[:4],
        "sections": [{"label": title, "text": text}],
    }
