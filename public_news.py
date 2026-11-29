"""Look up recent public subscription coverage by a confirmed brand name."""

import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET


PROVIDER = "https://news.google.com"
NEWS_DAYS = 90
MAX_FEED_BYTES = 2 * 1024 * 1024
TOPICS = {
    "退訂或解約困難": re.compile(
        r"無法(?:取消|退訂|解約)|取消不(?:了|掉)|退訂.{0,8}(?:困難|障礙)|解約.{0,7}(?:困難|糾紛|爭議)|"
        r"(?:hard|difficult|unable|can't|cannot|impossible)\s+to cancel|can't cancel|cannot cancel|"
        r"cancel(?:lation|ling|ing) (?:issues?|problems?|barriers|difficulties)|(?:阻礙|阻止).{0,9}(?:退訂|解約)", re.I),
    "取消後扣款或退款爭議": re.compile(
        r"取消後.{0,12}(?:扣款|收費)|退訂後.{0,12}(?:扣款|收費)|解約後.{0,12}(?:扣款|收費)|重複扣款|訂閱.{0,16}退款爭議|"
        r"(?:charged|billed).{0,35}after canc|subscription.{0,20}refund dispute|unauthorized (?:subscription )?charg", re.I),
    "扣款或付款失敗": re.compile(
        r"(?:無法|不能|未能)(?:付款|扣款|續費)|(?:付款|扣款|續費)(?:失敗|異常|中斷|故障)|"
        r"(?:payment|billing|renewal) (?:failed|failures?|outages?|declined)|(?:can't|cannot|unable to) (?:pay|renew)", re.I),
}
QUERY_TOPICS = (
    '"無法取消" OR "無法退訂" OR "取消後扣款" OR "重複扣款" OR "退訂困難" OR "解約爭議" OR "付款失敗" OR "扣款失敗" OR "無法扣款" '
    'OR "charged after cancelling" OR "hard to cancel" OR "unable to cancel" OR "payment failed" OR "billing outage"'
)
NAME = re.compile(r"[\w .&+'’()\-·]{2,60}")
IMPERSONATION = re.compile(r"釣魚|冒名|假冒|詐騙|偽冒|phishing|impersonat|scam", re.I)


def public_brand(value):
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if (not NAME.fullmatch(name) or not any(character.isalpha() for character in name)
            or re.search(r"\d[ .-]*\d[ .-]*\d[ .-]*\d[ .-]*\d", name)
            or re.match(r"(?:https?|www)\b", name, re.I)):
        raise ValueError("請輸入公開品牌名稱，移除姓名、電話、帳號、網址或交易編號。")
    return name


def _feed_parameters(brand):
    return urlencode({"q": f'"{brand}" ({QUERY_TOPICS}) when:{NEWS_DAYS}d',
                      "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})


def parse_news_feed(body, brand, now):
    if len(body) > MAX_FEED_BYTES or b"<!DOCTYPE" in body.upper():
        raise ValueError("新聞來源回傳資料格式異常。")
    root = ET.fromstring(body)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("新聞來源回傳資料格式異常。")
    aliases = {"Disney+": ("Disney Plus", "Disney+"), "Switch Online": ("Nintendo Switch Online", "Switch Online"),
               "YouTube Premium": ("YouTube Premium",), "foodpanda pro": ("foodpanda pro", "foodpanda")}
    names = aliases.get(brand, (brand,))
    brand_pattern = re.compile("|".join(
        rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])" for name in names
    ), re.I)
    deduplicated = {}
    for item in channel.iterfind("item"):
        headline = (item.findtext("title") or "").strip()
        publisher = (item.findtext("source") or "").strip()
        if publisher and headline.endswith(" - " + publisher):
            headline = headline[:-len(publisher) - 3]
        categories = [label for label, pattern in TOPICS.items() if pattern.search(headline)]
        if not headline or not brand_pattern.search(headline) or not categories:
            continue
        try:
            link = (item.findtext("link") or "").strip()
            target = urlsplit(link)
            if len(link) > 3000 or target.scheme != "https" or not target.hostname or target.username or target.password:
                continue
            published = parsedate_to_datetime(item.findtext("pubDate")).astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            continue
        if not now - timedelta(days=NEWS_DAYS) <= published <= now:
            continue
        if IMPERSONATION.search(headline):
            categories = ["冒名付款通知或詐騙線索"]
        key = re.sub(r"\W+", "", headline.casefold())
        article = {"title": headline[:350], "publisher": publisher[:120] or "來源未標示",
                   "date": published.date().isoformat(), "url": link, "topics": categories}
        if key not in deduplicated or published > deduplicated[key][0]:
            deduplicated[key] = (published, article)
    ranked = sorted(deduplicated.values(), key=lambda item: item[0], reverse=True)
    return [article for _, article in ranked[:12]]


def search_public_news(value):
    brand = public_brand(value)
    params = _feed_parameters(brand)
    request = Request(f"{PROVIDER}/rss/search?{params}", headers={"Accept": "application/rss+xml"})
    with urlopen(request, timeout=6) as response:
        articles = parse_news_feed(response.read(MAX_FEED_BYTES + 1), brand, datetime.now(timezone.utc))
    return {"brand": brand, "days": NEWS_DAYS, "articles": articles}
