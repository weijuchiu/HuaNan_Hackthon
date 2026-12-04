"""Look up recent public subscription coverage by a confirmed brand name."""

import re
from concurrent.futures import ThreadPoolExecutor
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
RELATED_TOPICS = {
    "退訂與解約資訊": re.compile(
        r"退訂|取消訂閱|終止訂閱|提前解約|解約金|退會|終止會籍|取消會籍|"
        r"\bunsubscrib\w*\b|\b(?:cancel(?:s|l?ing|l?ed)?|end(?:s|ing|ed)?)\s+(?:a |your |its |their )?"
        r"(?:subscription(?:s)?|membership(?:s)?)\b|\b(?:subscription|membership) cancellation\b", re.I),
    "訂閱收費、續訂與退款": re.compile(
        r"漲價|調漲|加價|月費|年費|訂閱費|會費|自動續[訂約費]|續訂|續費|扣款|退款|"
        r"\b(?:price hikes?|price increases?|raises? prices?|raising prices|subscription pric\w*|"
        r"subscription cost\w*|monthly fees?|annual fees?|billing|auto[ -]?renew\w*|refund\w*)\b", re.I),
    "會員方案與使用規則": re.compile(
        r"會籍|(?:會員|訂閱).{0,8}(?:方案|新制|優惠|通行)|全台據點通行|"
        r"\b(?:membership|subscription) (?:plans?|options?|deals?|offers?|tiers?|benefits?)\b", re.I),
    "消費爭議與監管動態": re.compile(
        r"消費爭議|消費申訴|消保[官會]|霸王條款|不公平條款|集體訴訟|"
        r"\b(?:consumer complaints?|consumer protection|class[ -]action|unfair (?:terms|billing))\b", re.I),
}
EDITIONS = (
    ("zh-TW", "TW", "TW:zh-Hant",
     '退訂 OR 取消訂閱 OR 解約 OR 扣款 OR 付款失敗 OR 退款 OR 續訂 OR 月費 OR 漲價 OR 消費爭議 OR 會籍 OR 會費 OR 會員'),
    ("en-US", "US", "US:en",
     'subscription OR membership OR unsubscribe OR cancellation OR billing OR refund OR "auto renewal" OR '
     '"price hike" OR "consumer complaints"'),
)
BRAND_ALIASES = {
    "disney+": ("Disney Plus", "Disney+"),
    "foodpanda pro": ("foodpanda pro", "foodpanda"),
    "netflix": ("Netflix", "網飛", "奈飛"),
    "switch online": ("Nintendo Switch Online", "Switch Online"),
    "world gym": ("World Gym", "世界健身"),
    "youtube premium": ("YouTube Premium", "YouTube 付費會員"),
}
NAME = re.compile(r"[\w .&+'’()\-·]{2,60}")
IMPERSONATION = re.compile(
    r"釣魚|冒名|假冒|詐騙|偽冒|phishing|impersonat|scam|"
    r"\bfake\b.{0,65}\b(?:billing|payments?|invoices?|receipts?)\b", re.I)


def public_brand(value):
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if (not NAME.fullmatch(name) or not any(character.isalpha() for character in name)
            or re.search(r"\d[ .-]*\d[ .-]*\d[ .-]*\d[ .-]*\d", name)
            or re.match(r"(?:https?|www)\b", name, re.I)):
        raise ValueError("請輸入公開品牌名稱，移除姓名、電話、帳號、網址或交易編號。")
    return name


def _brand_names(brand):
    return BRAND_ALIASES.get(brand.casefold(), (brand,))


def _feed_parameters(brand, edition):
    language, country, edition_id, topics = edition
    aliases = _brand_names(brand)
    names = " OR ".join(f'"{name}"' for name in aliases)
    if len(aliases) > 1:
        names = f"({names})"
    return urlencode({"q": f"{names} ({topics}) when:{NEWS_DAYS}d",
                      "hl": language, "gl": country, "ceid": edition_id})


def _article_matches(channels, brand, now):
    brand_pattern = re.compile("|".join(
        rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])" for name in _brand_names(brand)
    ), re.I)
    cutoff = now - timedelta(days=NEWS_DAYS)
    deduplicated = {}
    for channel in channels:
        for item in channel.iterfind("item"):
            headline = (item.findtext("title") or "").strip()
            publisher = (item.findtext("source") or "").strip()
            if publisher and headline.endswith(" - " + publisher):
                headline = headline[:-len(publisher) - 3]
            if not headline or not brand_pattern.search(headline):
                continue
            categories = [label for label, pattern in TOPICS.items() if pattern.search(headline)]
            direct_match = bool(categories)
            if not categories:
                categories = [label for label, pattern in RELATED_TOPICS.items() if pattern.search(headline)]
            if not categories:
                continue
            try:
                link = (item.findtext("link") or "").strip()
                target = urlsplit(link)
                if len(link) > 3000 or target.scheme != "https" or not target.hostname or target.username or target.password:
                    continue
                published = parsedate_to_datetime(item.findtext("pubDate") or "")
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                published = published.astimezone(timezone.utc)
            except (TypeError, ValueError, OverflowError):
                continue
            if not cutoff <= published <= now:
                continue
            if IMPERSONATION.search(headline):
                categories = ["冒名付款通知或詐騙線索"]
            key = re.sub(r"\W+", "", headline.casefold())
            article = {"title": headline[:350], "publisher": publisher[:120] or "來源未標示",
                       "date": published.date().isoformat(), "url": link, "topics": categories}
            rank = (direct_match, published)
            if key not in deduplicated or rank > deduplicated[key][0]:
                deduplicated[key] = (rank, article)
    ranked = sorted(deduplicated.values(), key=lambda item: item[0], reverse=True)
    return [article for _, article in ranked[:12]]


def _read_channel(body):
    if len(body) > MAX_FEED_BYTES or b"<!DOCTYPE" in body.upper():
        raise ValueError("新聞來源回傳資料格式異常。")
    channel = ET.fromstring(body).find("channel")
    if channel is None:
        raise ValueError("新聞來源回傳資料格式異常。")
    return channel


def parse_news_feed(body, brand, now):
    return _article_matches((_read_channel(body),), brand, now)


def _fetch_channel(brand, edition):
    params = _feed_parameters(brand, edition)
    request = Request(f"{PROVIDER}/rss/search?{params}",
                      headers={"Accept": "application/rss+xml", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=6) as response:
        return _read_channel(response.read(MAX_FEED_BYTES + 1))


def search_public_news(value):
    brand = public_brand(value)
    channels = []
    failures = []
    with ThreadPoolExecutor(max_workers=len(EDITIONS)) as executor:
        requests = [executor.submit(_fetch_channel, brand, edition) for edition in EDITIONS]
        for request in requests:
            try:
                channels.append(request.result())
            except (OSError, ValueError, ET.ParseError) as error:
                failures.append(error)
    if not channels:
        raise failures[0]
    fetched_at = datetime.now(timezone.utc)
    return {"brand": brand, "days": NEWS_DAYS, "fetched_at": fetched_at.isoformat(),
            "partial": bool(failures), "articles": _article_matches(channels, brand, fetched_at)}
