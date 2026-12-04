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


REGIONS = {
    "台灣": re.compile(r"[台臺]灣|\bTaiwan\b", re.I),
    "美國": re.compile(r"美國|\b(?:U\.S\.?A?|US|USA|United States)\b"),
    "英國": re.compile(r"英國|\b(?:U\.?K\.?|Britain|United Kingdom)\b", re.I),
    "香港": re.compile(r"香港|\bHong Kong\b", re.I),
    "日本": re.compile(r"日本|\bJapan\b", re.I),
    "加拿大": re.compile(r"加拿大|\bCanada\b", re.I),
    "澳洲": re.compile(r"澳洲|澳大利亞|\bAustralia\b", re.I),
}

MONEY = (r"(?:US\$|NT\$|HK\$|[$€£¥])\s*\d[\d,]*(?:\.\d+)?|"
         r"\d[\d,]*(?:\.\d+)?\s*(?:美元|美金|新[台臺]幣|[台臺]幣|港元|日圓|歐元|英鎊|元)")
CHANGE_TO = re.compile(
    rf"(?:調漲|上漲|調降|下調|降價|漲|升|降|調整|提高|收費)(?:價(?:格)?|月費|年費)?\s*(?:至|到|為)\s*(?P<zh>{MONEY})"
    rf"|\b(?:rises?|increases?|hikes?|drops?|falls?|jumps?|changes?|goes up)\s+to\s*(?P<en>{MONEY})",
    re.I,
)
PRICE_CONTEXT = re.compile(r"漲價|調漲|漲幅|價格|月費|年費|收費|訂閱費|\b(?:price|pricing|fees?|costs?)\b", re.I)
PRICE_RATE = re.compile(
    r"(?:漲幅(?:達|約|為)?|(?:調)?漲(?:價(?:格)?)?(?:達|了|近|約)?|降幅(?:達|約|為)?|(?:調)?降(?:價)?(?:達|近|約)?|"
    r"\b(?:up|down|rise[sn]?|risen|hikes?|increas(?:e[sd]?|ing)|cuts?)\s*(?:by\s*)?)\s*"
    r"(?P<rate>\d+(?:\.\d+)?\s*[%％])",
    re.I,
)
PRICE_DELTA = re.compile(
    rf"(?:漲|降)(?:了|約)?\s*(?P<zh>{MONEY})"
    rf"|\b(?:rises?|increases?|hikes?|drops?|falls?)\s+by\s*(?P<en>{MONEY})"
    rf"|(?P<en_prefix>{MONEY})\s+(?:[\w+]+\s+){{0,2}}price\s+(?:hike|increase|cut)",
    re.I,
)
PRICE_DOWN = re.compile(r"降|\b(?:drops?|falls?|down|cuts?)\b", re.I)
PLAN = re.compile(r"無廣告(?:方案|版)?|含廣告(?:方案|版)?|\bad[- ]free\b|\bad[- ]supported\b", re.I)
RENEWAL = (
    ("取消後仍遭扣款", re.compile(r"(?:取消|退訂|解約)後.{0,8}(?:仍|還|繼續|持續|照樣|又|依然).{0,5}(?:扣款|收費)|(?<!not )(?<!never )\b(?:charged|billed).{0,35}after canc", re.I)),
    ("續訂付款失敗或異常", re.compile(r"(?:續訂|續費|續約).{0,8}(?:失敗|異常)|(?:無法|不能)(?:續訂|續費|續約)|\brenewal (?:failed|failures?|declined)\b", re.I)),
    ("取消訂閱有困難", re.compile(r"無法(?:取消|退訂|解約)|退訂困難|取消不(?:了|掉)|\b(?:can't|cannot|unable to|hard to) cancel\b", re.I)),
    ("報導提及自動續訂規則", re.compile(r"自動續[訂約費]|自動更新訂閱|\bauto[ -]?renew\w*\b", re.I)),
    ("報導提及退款爭議", re.compile(r"退款爭議|拒絕退款|\brefund dispute\b", re.I)),
)


def title_details(title):
    if IMPERSONATION.search(title):
        return [], []
    plans = PLAN.findall(title)
    scope = [plans[0]] if len(set(plan.casefold() for plan in plans)) == 1 else []
    regions = [label for label, pattern in REGIONS.items() if pattern.search(title)]
    if len(regions) == 1:
        scope.insert(0, regions[0])
    context = f"（{'・'.join(scope)}）" if scope else ""
    price = []
    for match in CHANGE_TO.finditer(title):
        amount = match.group("zh") or match.group("en")
        price.append((f"調整後價格{context} {amount}", match.start()))
    if PRICE_CONTEXT.search(title):
        for pattern in (PRICE_RATE, PRICE_DELTA):
            for match in pattern.finditer(title):
                direction = "降幅" if PRICE_DOWN.search(match[0]) else "漲幅"
                amount = (match.group("rate") if pattern is PRICE_RATE
                          else match.group("zh") or match.group("en") or match.group("en_prefix"))
                price.append((f"{direction}{context} {amount}", match.start()))
    renewal = [(label, match.start()) for label, pattern in RENEWAL if (match := pattern.search(title))]
    return price, renewal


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
            specific_detail = any(title_details(headline))
            rank = (direct_match, specific_detail, published)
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
