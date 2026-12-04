"""Live discovery of public legal pages and bounded, public-only HTML extraction."""

import http.client
import ipaddress
import re
import socket
import ssl
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import Request, urlopen
from unicodedata import normalize

from public_news import public_brand
from official_terms import OFFICIAL_TERMS, fetch_official_terms


MAX_HTML = 3_000_000
LEGAL_TITLE = re.compile(r"條款|契約|條件|協議|terms|agreement|subscription.policy|conditions", re.I)
LEGAL_PATH = re.compile(r"legal|terms|agreement|policy|refund|subscription", re.I)
TW_LOCALE = re.compile(r"(?:^|[/._=-])(?:zh[-_]tw|zh[-_]hant[-_]tw|tw|taiwan)(?=$|[/._&#-])", re.I)
OTHER_LOCALE = re.compile(r"^/(?:(?:zh|en)-(?:cn|hk|us|gb|au|sg)|(?:hk|cn|jp|sg|uk|us|au|gb|ca|in|my|de|fr)(?:-[a-z]+)?)(?:/|$)", re.I)
POLICY_ONLY = re.compile(r"privacy|cookies?|community|gift.card|promotional.offer|trial.offer|隱私|私隱|社群|禮物卡", re.I)
TERMS_DOCUMENT = re.compile(r"terms|agreement|conditions|條款|契約|協議", re.I)


def _brand_key(value):
    return " ".join(normalize("NFKC", value).casefold().split())


def _official_source(title, url, region="unspecified", *, readable=True):
    return {"title": title, "url": url, "host": urlsplit(url).hostname, "region": region,
            "official": True, "readable": readable}


APPLE_MEDIA_TERMS = _official_source(
    "Apple 媒體服務約定條款（台灣）",
    "https://www.apple.com/tw/legal/internet-services/itunes/tw/terms.html", "taiwan",
)
OFFICIAL_BRAND_TERMS = {
    "Netflix": (
        _official_source("Netflix 使用條款（台灣繁中入口）", OFFICIAL_TERMS["netflix-tw-zh"][2], "taiwan"),
        _official_source("Netflix 使用條款（台灣英文入口）", OFFICIAL_TERMS["netflix-tw-en"][2], "taiwan"),
    ),
    "Notion": (
        _official_source("Notion 個人使用條款", OFFICIAL_TERMS["notion-personal"][2]),
        _official_source("Notion 組織訂閱協議", OFFICIAL_TERMS["notion-organization"][2]),
        _official_source("Notion 方案、續訂與退款說明",
                         "https://www.notion.com/help/upgrade-or-downgrade-your-plan", readable=False),
    ),
    "Spotify": (_official_source("Spotify 使用條款（台灣）",
                                 "https://www.spotify.com/tw/legal/end-user-agreement/", "taiwan"),),
    "Disney+": (
        _official_source("Disney+ 訂閱協議入口", "https://www.disneyplus.com/legal/subscriber-agreement"),
        _official_source("Disney+ 訂閱協議存檔（含台灣 2023 年版）",
                         "https://www.disneyplus.com/zh-tw/welcome/subscriber-agreement", "taiwan", readable=False),
        _official_source("Disney+ 台灣第三方訂閱說明",
                         "https://help.disneyplus.com/zh-TW/article/disneyplus-zh-tw-third-party-subscription",
                         "taiwan", readable=False),
    ),
    "YouTube Premium": (
        _official_source("YouTube 付費服務與 Premium 條款",
                         "https://www.youtube.com/t/terms_paidservice?hl=zh-TW&gl=TW"),
    ),
    "iCloud+": (_official_source("iCloud 條款（繁體中文）",
                                 "https://www.apple.com/tw/legal/internet-services/icloud/cn_tr/terms.html"),),
    "Canva Pro": (_official_source("Canva 服務條款（繁體中文）",
                                   "https://www.canva.com/zh_tw/policies/terms-of-use/"),),
    "foodpanda pro": (
        _official_source("foodpanda 平台使用條款（台灣）",
                         "https://www.foodpanda.com.tw/contents/terms-and-conditions.htm", "taiwan"),
        _official_source("pandapro 訂閱常見問答",
                         "https://www.foodpanda.com.tw/contents/subscription-faq", "taiwan", readable=False),
    ),
    "myVideo": (
        _official_source("MyVideo 月租訂閱方案與說明",
                         "https://www.myvideo.net.tw/event/member/", "taiwan", readable=False),
    ),
    "Switch Online": (
        _official_source("Nintendo Switch Online 自動續費說明（台灣）",
                         "https://support.nintendo.com/tw/switch/support/nintendo_switch_online/04.html",
                         "taiwan", readable=False),
    ),
    **{name: (APPLE_MEDIA_TERMS,) for name in ("Apple Music", "Apple Arcade", "Apple TV+", "Apple One", "Apple Fitness+")},
}
TERMS_BRAND_ALIASES = {
    **{_brand_key(brand): brand for brand in OFFICIAL_BRAND_TERMS},
    "notion plus": "Notion", "notion business": "Notion", "spotify premium": "Spotify",
    "disney plus": "Disney+", "disneyplus": "Disney+", "canva": "Canva Pro",
    "youtube premium lite": "YouTube Premium", "youtube music premium": "YouTube Premium",
    "youtubepremium": "YouTube Premium", "icloud": "iCloud+", "pandapro": "foodpanda pro",
    "nintendo switch online": "Switch Online", "apple tv": "Apple TV+",
    **{f"icloud+ {size}{space}{unit}": "iCloud+" for size, unit in
       ((50, "gb"), (200, "gb"), (2, "tb"), (6, "tb"), (12, "tb")) for space in (" ", "")},
}


def _official_brand_sources(brand):
    return OFFICIAL_BRAND_TERMS.get(TERMS_BRAND_ALIASES.get(_brand_key(brand)), ())


BRAND_DOMAINS = {
    "canvapro": "canva.com", "disney": "disneyplus.com", "googleone": "google.com",
    "icloud": "apple.com", "notion": "notion.com", "spotify": "spotify.com",
    "switchonline": "nintendo.com", "youtubepremium": "youtube.com", "foodpandapro": "foodpanda.com.tw",
}


def _https_url(value):
    if not isinstance(value, str) or len(value) > 1800 or any(ord(char) <= 32 for char in value):
        raise ValueError("網址格式無效。")
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in (None, 443) or "." not in parsed.hostname):
        raise ValueError("請選擇公開的 HTTPS 條款網址。")
    return parsed


class _SearchLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.href, self.parts, self.results = None, [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and "result-link" in (attrs.get("class") or "").split():
            self.href, self.parts = attrs.get("href"), []

    def handle_data(self, text):
        if self.href:
            self.parts.append(text)

    def handle_endtag(self, tag):
        if tag != "a" or not self.href:
            return
        link, self.href = self.href, None
        parsed = urlsplit(link)
        if parsed.hostname in ("duckduckgo.com", "lite.duckduckgo.com"):
            link = parse_qs(parsed.query).get("uddg", [""])[0]
        try:
            parsed = _https_url(link)
        except ValueError:
            return
        title = " ".join("".join(self.parts).split())
        if title and (LEGAL_TITLE.search(title) or LEGAL_PATH.search(parsed.path)):
            self.results.append({"title": title[:200], "url": parsed._replace(fragment="").geturl(),
                                 "host": parsed.hostname})


def _search_web(query, locale):
    params = urlencode({"q": query, "kl": locale})
    request = Request("https://lite.duckduckgo.com/lite/?" + params,
                      headers={"User-Agent": "Mozilla/5.0", "Accept": "text/html"})
    with urlopen(request, timeout=7) as response:
        if response.status != 200:
            raise OSError("搜尋服務目前無法回傳結果。")
        data = response.read(MAX_HTML + 1)
    if len(data) > MAX_HTML:
        raise ValueError("搜尋結果超過讀取上限。")
    parser = _SearchLinks()
    parser.feed(data.decode("utf-8", errors="replace"))
    unique = {item["url"]: item for item in parser.results}
    return list(unique.values())[:12]


def search_terms(value):
    brand = public_brand(value)
    official = _official_brand_sources(brand)
    if official:
        return {"results": list(official)}
    results = _search_web(f"{brand} 台灣 使用條款 訂閱", "tw-tzh")
    if not results:
        results = _search_web(f"{brand} terms of service subscription", "us-en")
    return {"results": results}


def _batch_candidate(brand, candidate):
    target = urlsplit(candidate["url"])
    host = target.hostname
    label = re.sub(r"[\W_]+", "", brand.casefold())
    domain = BRAND_DOMAINS.get(label)
    # Check the brand against the site itself, rather than a search-result title or subdomain.
    suffix_size = 2 if host.endswith((".com.tw", ".org.tw", ".net.tw", ".co.uk", ".com.au", ".co.jp", ".com.hk")) else 1
    labels = host.split(".")
    site = labels[-suffix_size - 1] if len(labels) > suffix_size else ""
    first_party = (domain and (host == domain or host.endswith("." + domain))) or (
        len(label) >= 3 and re.sub(r"[-_]", "", site) == label)
    address = unquote(target.path)
    page = f'{address} {candidate["title"]}'
    if not first_party or POLICY_ONLY.search(page) or not TERMS_DOCUMENT.search(page):
        return None
    taiwan = host.endswith(".tw") or bool(TW_LOCALE.search(address + "?" + target.query)) or bool(
        re.search(r"台灣|臺灣|\btaiwan\b", candidate["title"], re.I))
    if not taiwan and (OTHER_LOCALE.search(address) or host.endswith((".hk", ".cn", ".jp", ".sg", ".uk", ".au"))):
        return None
    return {**candidate, "region": "taiwan" if taiwan else "unspecified"}


def read_terms_source(url):
    version = next((key for key, source in OFFICIAL_TERMS.items() if source[2] == url), None)
    return fetch_official_terms(version) if version else read_searched_terms(url)


def check_brand_terms(value):
    brand = public_brand(value)
    official = _official_brand_sources(brand)
    if official:
        primary = official[0]
        result = {"official_links": list(official)}
        if not primary["readable"]:
            return {"status": "official_links", **result}
        try:
            document = read_terms_source(primary["url"])
        except (ValueError, OSError, http.client.HTTPException):
            return {"status": "unreadable", **result}
        return {"status": "checked", "region": primary["region"], "document": document, **result}

    failed_sources = []
    search_failed = False
    try:
        candidates = [match for item in search_terms(brand)["results"]
                      if (match := _batch_candidate(brand, item))]
    except (ValueError, OSError, http.client.HTTPException):
        candidates = []
        search_failed = True

    taiwan = [item for item in candidates if item["region"] == "taiwan"]
    other = [item for item in candidates if item["region"] == "unspecified"]
    attempts = [(item["url"], item["region"], read_searched_terms, item["url"]) for item in taiwan]
    attempts.extend((item["url"], item["region"], read_searched_terms, item["url"]) for item in other)
    for url, region, reader, source in attempts[:3]:
        try:
            return {"status": "checked", "region": region, "document": reader(source)}
        except (ValueError, OSError, http.client.HTTPException):
            failed_sources.append(url)
    if failed_sources:
        return {"status": "unreadable", "sources": list(dict.fromkeys(failed_sources))}
    return {"status": "unavailable" if search_failed else "not_found"}


def _public_address(host):
    addresses = list(dict.fromkeys(info[4][0] for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    ips = [ipaddress.ip_address(value) for value in addresses]
    if not ips or any(not ip.is_global or ip.is_multicast for ip in ips):
        raise ValueError("此網址無法確認為公開網站。")
    return next((value for value in addresses if ":" not in value), addresses[0])


class _PublicHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address):
        super().__init__(host, 443, timeout=7, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        # Connect to the previously validated IP while verifying TLS against the host.
        raw = socket.create_connection((self.address, self.port), self.timeout)
        with raw:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _LegalBody(HTMLParser):
    blocks = {"p", "div", "section", "li", "br", "h1", "h2", "h3", "h4", "h5", "tr", "article"}
    excluded = {"script", "style", "nav", "footer", "aside", "svg", "noscript"}

    def __init__(self):
        super().__init__()
        self.sections, self.parts, self.title = [], [], []
        self.in_title = False
        self.skip = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in ("main", "article"):
            self.sections.append(tag)
        if tag in self.excluded:
            self.skip.append(tag)
        if self.sections and not self.skip and tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if self.skip and tag == self.skip[-1]:
            self.skip.pop()
        if self.sections and not self.skip and tag in self.blocks:
            self.parts.append("\n")
        if self.sections and tag == self.sections[-1]:
            self.sections.pop()

    def handle_data(self, text):
        if self.in_title:
            self.title.append(text)
        if self.sections and not self.skip:
            self.parts.append(re.sub(r"\s+", " ", text))


def read_searched_terms(url):
    target = _https_url(url)
    host = target.hostname.encode("idna").decode("ascii")
    connection = _PublicHTTPS(host, _public_address(host))
    path = target.path or "/"
    if target.query:
        path += "?" + target.query
    try:
        connection.request("GET", path, headers={"Accept": "text/html", "User-Agent": "SubscriptionContractReader/1.0"})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("此網站需轉址、登入或另開頁面。請開啟原文核對。")
        content_type = response.getheader("Content-Type", "").lower()
        data = response.read(MAX_HTML + 1)
    finally:
        connection.close()
    if "text/html" not in content_type or len(data) > MAX_HTML:
        raise ValueError("此頁無法讀成可分析的條款正文。")
    parser = _LegalBody()
    parser.feed(data.decode("utf-8", errors="replace"))
    title = " ".join("".join(parser.title).split())[:220]
    lines = list(dict.fromkeys(line.strip() for line in "".join(parser.parts).splitlines() if line.strip()))
    text = "\n".join(lines)
    if (not 500 <= len(text) <= 400_000 or len(lines) < 5
            or not (LEGAL_TITLE.search(title) or LEGAL_TITLE.search(text[:1500]))):
        raise ValueError("此頁未辨識到可直接讀取的條款正文。可在官網確認後貼上文字檢查。")
    return {"title": title or host, "source_url": url,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sections": [{"label": title or host, "text": text}]}
