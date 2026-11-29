
import json
import re
import time
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from typing import List, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import requests
from bs4 import BeautifulSoup
from dateutil import parser as dtparser
from deep_translator import GoogleTranslator


# ==================================================
# 1. 基本設定
# ==================================================

JST = timezone(timedelta(hours=9))

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MAX_ARTICLES = 5
MAX_PER_DOMAIN = 2
PRIMARY_HOURS = 24
FALLBACK_HOURS = 72
MAX_PER_SOURCE = 25

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0 Safari/537.36"
    )
}

SOURCES = [
    (
        "Real Madrid Official",
        "https://www.realmadrid.com/en-US/news"
    ),
    (
        "Managing Madrid",
        "https://www.managingmadrid.com/"
    ),
    (
        "Football España",
        "https://www.football-espana.net/category/la-liga/real-madrid"
    ),
    (
        "AS",
        "https://en.as.com/soccer/"
    ),
    (
        "OneFootball",
        "https://onefootball.com/en/competition/laliga-10"
    ),
    (
        "LaLiga",
        "https://www.laliga.com/laliga-easports"
    ),
    (
        "ESPN",
        "https://www.espn.com/soccer/league/_/name/esp.1"
    ),
    (
        "Sky Sports",
        "https://www.skysports.com/la-liga"
    ),
    (
        "Get Football News Spain",
        "https://getfootballnewsspain.com/"
    ),
    (
        "SoccerNews",
        "https://www.soccernews.com/"
    ),
    (
        "NewsNow",
        "https://www.newsnow.co.uk/h/Sport/Football/La+Liga/Real+Madrid"
    ),
]

RSS_SOURCES = [
    (
        "Managing Madrid",
        "https://www.managingmadrid.com/rss/index.xml"
    ),
    (
        "Football España",
        "https://www.football-espana.net/feed"
    ),
    (
        "Get Football News Spain",
        "https://getfootballnewsspain.com/feed/"
    ),
    (
        "SoccerNews",
        "https://www.soccernews.com/feed/"
    ),
]

CLUB_KEYWORDS = [
    "real madrid",
    "madridista",
    "los blancos",
    "bernabeu",
    "rmcf",
]

PLAYER_KEYWORDS = [
    "mbappe",
    "vinicius",
    "vini jr",
    "bellingham",
    "valverde",
    "courtois",
    "lunin",
    "camavinga",
    "tchouameni",
    "rodrygo",
    "endrick",
    "brahim",
    "arda guler",
    "guler",
    "militao",
    "rudiger",
    "carvajal",
    "mendy",
    "ceballos",
    "fran garcia",
    "florentino",
]

EXCLUDED_PATHS = [
    "/category/",
    "/categories/",
    "/tag/",
    "/tags/",
    "/author/",
    "/authors/",
    "/search/",
    "/competition/",
    "/standings/",
    "/basket/",
    "/basketball/",
    "/women/",
    "/femenino/",
    "/video/",
    "/videos/",
    "/live-blog/",
    "/gallery/",
    "/galleries/",
    "/podcast/",
    "/podcasts/",
]

STOP_WORDS = set("""
real madrid the a an of to in on for with from at by
and or is are was were be been has have had will would
could should as it its their his her after before
about over new latest news report reports official
confirmed update updates football soccer liga league
champions says said que del los las una por para
""".split())


# ==================================================
# 2. データ構造
# ==================================================

@dataclass
class NewsItem:
    title: str
    link: str
    source: str
    published: str = ""
    summary: str = ""
    article_text: str = ""
    category: str = ""
    title_ja: str = ""
    summary_ja: str = ""


def now_jst():
    return datetime.now(timezone.utc).astimezone(JST)


def clean_text(text):
    text = BeautifulSoup(
        str(text or ""),
        "html.parser"
    ).get_text(" ", strip=True)

    return re.sub(r"\s+", " ", text).strip()


def normalize_text(text):
    text = unicodedata.normalize(
        "NFKD",
        clean_text(text).lower()
    )

    text = "".join(
        c for c in text
        if not unicodedata.combining(c)
    )

    return text


def get_domain(url):
    host = urlsplit(url).hostname or ""
    host = host.lower()

    for prefix in ("www.", "en.", "amp.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]

    return host


def normalize_url(url):
    parts = urlsplit(url.strip())

    return urlunsplit((
        "https",
        parts.netloc.lower(),
        parts.path.rstrip("/"),
        "",
        ""
    ))


def get_html(url, timeout=15):
    response = requests.get(
        url,
        headers=HEADERS,
        timeout=timeout
    )

    response.raise_for_status()
    return response.text


def parse_dt(value):
    if not value:
        return None

    try:
        dt = dtparser.parse(str(value))

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

        return dt.astimezone(timezone.utc)

    except Exception:
        return None


def age_hours(dt):
    if not dt:
        return float("inf")

    return (
        datetime.now(timezone.utc) - dt
    ).total_seconds() / 3600


def extract_date_from_url(url):
    patterns = [
        (r"/(20\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)", "ymd"),
        (r"(\d{2})-(\d{2})-(20\d{2})(?:/|$)", "dmy"),
        (r"(20\d{2})-(\d{2})-(\d{2})(?:/|$)", "ymd"),
    ]

    path = urlsplit(url).path

    for pattern, order in patterns:
        match = re.search(pattern, path)

        if not match:
            continue

        try:
            values = list(map(int, match.groups()))

            if order == "ymd":
                year, month, day = values
            else:
                day, month, year = values

            return datetime(
                year,
                month,
                day,
                tzinfo=timezone.utc
            )

        except ValueError:
            continue

    return None


# ==================================================
# 3. 記事URLの判定
# ==================================================

def is_article_url(url):
    parts = urlsplit(url)

    if parts.scheme not in ("http", "https"):
        return False

    path = parts.path.lower().rstrip("/")
    domain = get_domain(url)

    if not path:
        return False

    if any(word in path + "/" for word in EXCLUDED_PATHS):
        return False

    if path.endswith((
        ".jpg", ".png", ".pdf", ".webp",
        ".xml", ".jpeg", ".gif"
    )):
        return False

    if domain == "managingmadrid.com":
        return bool(
            re.search(r"/\d{5,}/[^/]+", path)
            or re.search(
                r"/20\d{2}/\d{1,2}/\d{1,2}/[^/]+",
                path
            )
        )

    if domain == "football-espana.net":
        return bool(
            re.search(
                r"/20\d{2}/\d{1,2}/\d{1,2}/[^/]+",
                path
            )
        )

    if domain == "realmadrid.com":
        return (
            "/news/football/first-team/" in path
            or "/news/club/" in path
        ) and len(path.split("/")) >= 6

    if domain == "onefootball.com":
        return (
            "/news/" in path
            and bool(re.search(r"-\d{5,}$", path))
        )

    if domain == "as.com":
        return (
            "/soccer/" in path
            and path.endswith("-n")
        )

    if domain == "espn.com":
        return "/story/" in path

    if domain == "skysports.com":
        return "/news/" in path

    if domain == "laliga.com":
        return (
            "/news/" in path
            or "/noticias/" in path
        )

    segments = [
        s for s in path.split("/") if s
    ]

    return (
        bool(segments)
        and len(segments[-1]) >= 20
        and segments[-1].count("-") >= 3
    )


def is_bad_title(title):
    text = normalize_text(title)

    exact_titles = {
        "real madrid",
        "real madrid news",
        "real madrid transfer news",
        "more real madrid news",
        "la liga news",
        "real madrid cf",
        "atletico madrid",
        "football news",
    }

    if text in exact_titles:
        return True

    patterns = [
        "how to watch",
        "live stream",
        "tv channels",
        "live online",
        "predicted lineups",
        "confirmed lineups",
        "transfer news & rumors",
        "transfer news & rumours",
        "a real madrid community",
    ]

    return any(p in text for p in patterns)


def is_relevant(title, body="", source=""):
    title = normalize_text(title)
    body = normalize_text(body[:3500])

    if is_bad_title(title):
        return False

    if any(k in title for k in [
        "euroleague",
        "basketball",
        "baloncesto",
        "liga femenina",
        "women's football",
    ]):
        return False

    direct_title = any(
        k in title for k in CLUB_KEYWORDS
    )

    direct_body = any(
        k in body for k in CLUB_KEYWORDS
    )

    player_title = any(
        k in title for k in PLAYER_KEYWORDS
    )

    if direct_title:
        return True

    if player_title and direct_body:
        return True

    if source in (
        "Real Madrid Official",
        "Managing Madrid"
    ):
        return direct_body

    return False


# ==================================================
# 4. ニュース候補の収集
# ==================================================

def fetch_site(source, url):
    items = []

    try:
        soup = BeautifulSoup(
            get_html(url),
            "lxml"
        )

        for a in soup.select("a[href]"):
            href = a.get("href", "")
            title = clean_text(a.get_text(" ", strip=True))

            if len(title) < 12:
                continue

            link = urljoin(url, href)

            if not is_article_url(link):
                continue

            if is_bad_title(title):
                continue

            if (
                source != "NewsNow"
                and get_domain(link) != get_domain(url)
            ):
                continue

            if source not in (
                "Real Madrid Official",
                "Managing Madrid"
            ):
                normalized = normalize_text(title)

                if not any(
                    k in normalized
                    for k in CLUB_KEYWORDS + PLAYER_KEYWORDS
                ):
                    continue

            url_date = extract_date_from_url(link)

            if url_date and age_hours(url_date) > FALLBACK_HOURS + 24:
                continue

            items.append(
                NewsItem(
                    title=title,
                    link=normalize_url(link),
                    source=source
                )
            )

        items = dedupe_urls(items)[:MAX_PER_SOURCE]

        print(f"[INFO] {source}: {len(items)} candidates")

    except Exception as e:
        print(f"[WARN] {source}: {e}")

    return items


def fetch_rss(source, url):
    items = []

    try:
        response = requests.get(
            url,
            headers=HEADERS,
            timeout=15
        )

        response.raise_for_status()

        feed = feedparser.parse(response.content)

        for entry in feed.entries[:40]:
            title = clean_text(entry.get("title", ""))
            link = entry.get("link", "")

            published = (
                entry.get("published", "")
                or entry.get("updated", "")
            )

            summary = clean_text(
                entry.get("summary", "")
            )

            if not title or not is_article_url(link):
                continue

            dt = parse_dt(published)

            if dt and age_hours(dt) > FALLBACK_HOURS:
                continue

            if not is_relevant(
                title,
                summary,
                source
            ):
                continue

            items.append(
                NewsItem(
                    title=title,
                    link=normalize_url(link),
                    source=source,
                    published=published,
                    summary=summary
                )
            )

        print(f"[INFO] RSS {source}: {len(items)} candidates")

    except Exception as e:
        print(f"[WARN] RSS {source}: {e}")

    return items


def dedupe_urls(items):
    results = {}

    for item in items:
        key = normalize_url(item.link)

        if key not in results:
            results[key] = item
            continue

        old = results[key]

        if not old.published and item.published:
            old.published = item.published

        if len(item.summary) > len(old.summary):
            old.summary = item.summary

    return list(results.values())


# ==================================================
# 5. 記事本文・公開日時の取得
# ==================================================

def walk_json(data):
    if isinstance(data, dict):
        yield data

        for value in data.values():
            yield from walk_json(value)

    elif isinstance(data, list):
        for value in data:
            yield from walk_json(value)


def extract_article_metadata(soup):
    published = ""
    body = ""
    headline = ""

    date_selectors = [
        'meta[property="article:published_time"]',
        'meta[name="article:published_time"]',
        'meta[itemprop="datePublished"]',
        'meta[name="datePublished"]',
        'meta[name="pubdate"]',
        'meta[name="publish-date"]',
    ]

    for selector in date_selectors:
        tag = soup.select_one(selector)

        if tag:
            value = tag.get("content", "")

            if parse_dt(value):
                published = value
                break

    for script in soup.select(
        'script[type="application/ld+json"]'
    ):
        try:
            data = json.loads(
                script.string or script.get_text()
            )

            for node in walk_json(data):
                types = node.get("@type", [])

                if isinstance(types, str):
                    types = [types]

                if not any(
                    t in types for t in (
                        "NewsArticle",
                        "Article",
                        "BlogPosting",
                        "SportsArticle",
                        "ReportageNewsArticle"
                    )
                ):
                    continue

                if not published:
                    published = node.get(
                        "datePublished", ""
                    )

                if not headline:
                    headline = clean_text(
                        node.get("headline", "")
                    )

                candidate = clean_text(
                    node.get("articleBody", "")
                )

                if len(candidate) > len(body):
                    body = candidate

        except Exception:
            continue

    if not published:
        tag = soup.select_one(
            'time[itemprop="datePublished"], '
            'time.published[datetime], '
            'article time[datetime]'
        )

        if tag:
            published = tag.get("datetime", "")

    if not headline:
        tag = soup.select_one("article h1, main h1, h1")

        if tag:
            headline = clean_text(tag.get_text())

    return published, body, headline


def extract_body(soup):
    for tag in soup.select(
        "script, style, nav, header, footer, aside, "
        "noscript, .related-posts, .advertisement, "
        ".comments, .newsletter"
    ):
        tag.decompose()

    selectors = [
        '[itemprop="articleBody"]',
        ".article-body",
        ".article-content",
        ".entry-content",
        ".post-content",
        ".article__body",
        "article",
        "main",
    ]

    best = ""

    for selector in selectors:
        container = soup.select_one(selector)

        if not container:
            continue

        paragraphs = []

        for p in container.select("p"):
            text = clean_text(p.get_text(" ", strip=True))

            if len(text) < 45:
                continue

            low = normalize_text(text)

            if any(k in low for k in [
                "subscribe to",
                "sign up for",
                "privacy policy",
                "cookie policy",
                "all rights reserved",
                "follow us on",
                "read more:",
            ]):
                continue

            paragraphs.append(text)

        candidate = "\n".join(paragraphs)

        if len(candidate) > len(best):
            best = candidate

        if len(best) >= 500:
            break

    return best[:7000]


def enrich_item(item):
    try:
        response = requests.get(
            item.link,
            headers=HEADERS,
            timeout=15
        )

        response.raise_for_status()

        final_url = normalize_url(response.url)

        if not is_article_url(final_url):
            return None

        item.link = final_url

        soup = BeautifulSoup(
            response.text,
            "lxml"
        )

        published, body, headline = (
            extract_article_metadata(soup)
        )

        dt = (
            parse_dt(published)
            or parse_dt(item.published)
            or extract_date_from_url(item.link)
        )

        if not dt:
            print(f"[SKIP] No publication date: {item.title}")
            return None

        hours = age_hours(dt)

        if hours > FALLBACK_HOURS or hours < -24:
            return None

        item.published = dt.isoformat()

        if headline and len(headline) >= 12:
            item.title = headline

        if len(body) < 250:
            body = extract_body(soup)

        if len(body) < 150:
            body = item.summary

        if len(body) < 150:
            print(f"[SKIP] No article text: {item.title}")
            return None

        item.article_text = body[:7000]

        if not is_relevant(
            item.title,
            item.article_text,
            item.source
        ):
            return None

        item.category = classify_article(item)

        return item

    except Exception as e:
        print(f"[WARN] Article failed: {item.link} / {e}")
        return None


# ==================================================
# 6. ニュース分類
# ==================================================

def classify_article(item):
    text = normalize_text(
        item.title + " " + item.link
    )

    categories = [
        (
            "負傷・コンディション",
            [
                "injury", "injured", "medical",
                "fitness", "recovery", "ruled out",
                "lesion", "lesionado", "injuries",
            ]
        ),
        (
            "移籍・契約",
            [
                "transfer", "contract", "extension",
                "renewal", "signing", "loan",
                "signs", "renew", "fichaje",
                "renovacion", "until 2031",
            ]
        ),
        (
            "クラブ運営",
            [
                "florentino", "tebas", "negreira",
                "finance", "revenue", "president",
                "stadium", "assembly", "sponsorship",
            ]
        ),
        (
            "試合・戦術",
            [
                "player ratings", "immediate reaction",
                "defeat", "victory", "match",
                "tactical", "lineup", " vs ",
                "crónica", "cronica", "highlights",
                "beat", "wins", "loses",
            ]
        ),
        (
            "監督・選手の発言",
            [
                "interview", "press conference",
                "says", "said", "message",
                "praises", "speaks", "quotes",
            ]
        ),
        (
            "選手・記録",
            [
                "record", "award", "nominated",
                "team of the week", "appearances",
                "milestone", "100 games",
            ]
        ),
        (
            "チーム情報",
            [
                "training", "squad", "preparation",
                "returns", "called up",
            ]
        ),
    ]

    for category, words in categories:
        if any(word in text for word in words):
            return category

    if re.search(r"\b\d+\s*[-:]\s*\d+\b", text):
        return "試合・戦術"

    return "その他"


# ==================================================
# 7. 同じニュースの重複排除
# ==================================================

def title_tokens(text):
    words = re.findall(
        r"[a-z0-9]+",
        normalize_text(text)
    )

    return {
        word for word in words
        if len(word) >= 3
        and word not in STOP_WORDS
    }


def get_players(item):
    text = normalize_text(
        item.title + " " + item.link
    )

    return {
        player for player in PLAYER_KEYWORDS
        if player in text
    }


def get_match_opponents(item):
    text = normalize_text(
        item.title + " "
        + item.link + " "
        + item.article_text[:900]
    )

    opponents = [
        "alaves", "barcelona", "atletico",
        "villarreal", "sevilla", "valencia",
        "getafe", "osasuna", "girona",
        "betis", "real sociedad", "celta",
        "espanyol", "mallorca", "rayo",
        "athletic", "elche", "levante",
        "oviedo", "manchester city",
        "manchester united", "liverpool",
        "arsenal", "chelsea", "bayern",
        "dortmund", "juventus", "inter milan",
        "roma", "psg", "benfica", "napoli",
    ]

    return {
        team for team in opponents
        if re.search(
            r"\b" + re.escape(team) + r"\b",
            text
        )
    }


def get_event_type(item):
    text = normalize_text(
        item.title + " " + item.link
    )

    events = [
        (
            "contract",
            [
                "contract", "extension", "renew",
                "lock down", "renovacion",
            ]
        ),
        (
            "injury",
            [
                "injury", "injured", "medical",
                "fitness", "lesion", "ruled out",
            ]
        ),
        (
            "transfer",
            [
                "transfer", "signing", "loan",
                "fichaje", "move to",
            ]
        ),
        (
            "award",
            [
                "award", "nominated", "nomination",
                "team of the week",
            ]
        ),
        (
            "dispute",
            [
                "tebas", "negreira", "legal action",
            ]
        ),
        (
            "match",
            [
                "player ratings", "immediate reaction",
                "defeat", "victory", "match",
                "lineup", " vs ", "cronica",
                "beat", "wins", "loses",
            ]
        ),
    ]

    for event, words in events:
        if any(word in text for word in words):
            return event

    if re.search(r"\b\d+\s*[-:]\s*\d+\b", text):
        return "match"

    return ""


def jaccard_similarity(a, b):
    if not a or not b:
        return 0.0

    return len(a & b) / len(a | b)


def is_duplicate(a, b):
    if normalize_url(a.link) == normalize_url(b.link):
        return True

    ta = normalize_text(a.title)
    tb = normalize_text(b.title)

    if SequenceMatcher(None, ta, tb).ratio() >= 0.76:
        return True

    tokens_a = title_tokens(a.title)
    tokens_b = title_tokens(b.title)

    if jaccard_similarity(tokens_a, tokens_b) >= 0.48:
        return True

    body_a = title_tokens(a.article_text[:1200])
    body_b = title_tokens(b.article_text[:1200])

    if jaccard_similarity(body_a, body_b) >= 0.65:
        return True

    event_a = get_event_type(a)
    event_b = get_event_type(b)

    players_a = get_players(a)
    players_b = get_players(b)

    # 同じ選手の契約・負傷・移籍・受賞
    if (
        event_a
        and event_a == event_b
        and event_a in (
            "contract",
            "injury",
            "transfer",
            "award"
        )
        and players_a & players_b
    ):
        return True

    # 同じ試合の結果・採点・リアクション
    if (
        event_a == "match"
        and event_b == "match"
        and get_match_opponents(a)
        & get_match_opponents(b)
    ):
        return True

    # 同じクラブ内の論争
    if event_a == event_b == "dispute":
        if tokens_a & tokens_b & {"tebas", "negreira"}:
            return True

    # 同じ選手・同じ分類・類似した見出し
    if (
        players_a & players_b
        and a.category == b.category
        and jaccard_similarity(tokens_a, tokens_b) >= 0.25
    ):
        return True

    return False


# ==================================================
# 8. 記事の優先順位
# ==================================================

def article_quality(item):
    text = normalize_text(item.title)

    score = min(
        len(item.article_text) / 1000,
        5
    )

    if item.source == "Real Madrid Official":
        score += 1.5

    if "official" in text:
        score += 1

    if "player ratings" in text:
        score -= 0.5

    if "immediate reaction" in text:
        score -= 0.5

    return score


def sort_items(items):
    return sorted(
        items,
        key=lambda item: (
            age_hours(parse_dt(item.published))
            <= PRIMARY_HOURS,
            -age_hours(parse_dt(item.published))
            + article_quality(item)
        ),
        reverse=True
    )


def pick_diverse_items(items):
    picked = []
    domain_counts = Counter()
    category_counts = Counter()

    ordered = sort_items(items)

    def add_items(
        hours,
        domain_limit,
        category_limit
    ):
        while len(picked) < MAX_ARTICLES:
            candidates = []

            for item in ordered:
                if item in picked:
                    continue

                if age_hours(
                    parse_dt(item.published)
                ) > hours:
                    continue

                domain = get_domain(item.link)

                if domain_counts[domain] >= domain_limit:
                    continue

                if category_counts[item.category] >= category_limit:
                    continue

                if any(
                    is_duplicate(item, old)
                    for old in picked
                ):
                    continue

                candidates.append(item)

            if not candidates:
                break

            # 未採用の分類・媒体を優先
            candidates.sort(
                key=lambda item: (
                    category_counts[item.category] == 0,
                    domain_counts[get_domain(item.link)] == 0,
                    -age_hours(parse_dt(item.published))
                    + article_quality(item)
                ),
                reverse=True
            )

            item = candidates[0]

            picked.append(item)

            domain_counts[
                get_domain(item.link)
            ] += 1

            category_counts[item.category] += 1

    # 24時間以内・異なる分類を優先
    add_items(PRIMARY_HOURS, MAX_PER_DOMAIN, 1)

    # 24時間以内・同じ分類でも別ニュースなら許可
    add_items(PRIMARY_HOURS, MAX_PER_DOMAIN, 2)

    # 72時間以内まで対象を拡大
    add_items(FALLBACK_HOURS, MAX_PER_DOMAIN, 1)
    add_items(FALLBACK_HOURS, MAX_PER_DOMAIN, 2)

    # 記事不足時のみ媒体・分類の上限を緩和
    # 内容の重複判定は解除しない
    add_items(FALLBACK_HOURS, MAX_ARTICLES, MAX_ARTICLES)

    return picked[:MAX_ARTICLES]


# ==================================================
# 9. 無料翻訳・記事要約
# ==================================================

TRANSLATION_CACHE = {}


def translate_text(text):
    text = clean_text(text)

    if not text:
        return ""

    if text in TRANSLATION_CACHE:
        return TRANSLATION_CACHE[text]

    for attempt in range(3):
        try:
            result = GoogleTranslator(
                source="auto",
                target="ja"
            ).translate(text[:4500])

            if result:
                TRANSLATION_CACHE[text] = result
                time.sleep(0.5)
                return result

        except Exception as e:
            print(f"[WARN] Translation attempt {attempt + 1}: {e}")
            time.sleep(2)

    return ""


def polish_japanese(text):
    replacements = {
        "レアルマドリード": "レアル・マドリード",
        "レアル・マドリッド": "レアル・マドリード",
        "ヴィニシウス・ジュニオール": "ヴィニシウス",
        "ビニシウス": "ヴィニシウス",
        "ムバッペ": "エムバペ",
        "ベリンガム": "ベリンガム",
        "クルトイス": "クルトワ",
        "ベルナベウスタジアム": "ベルナベウ",
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    return text.strip()


def extract_important_sentences(item):
    text = clean_text(item.article_text)

    sentences = re.split(
        r"(?<=[.!?。！？])\s+",
        text
    )

    sentences = [
        sentence for sentence in sentences
        if len(sentence) >= 35
    ]

    if not sentences:
        return text[:1000]

    title_words = title_tokens(item.title)

    scored = []

    for index, sentence in enumerate(sentences[:25]):
        words = title_tokens(sentence)

        score = len(words & title_words) * 2

        if index < 3:
            score += 5 - index

        if re.search(r"\d", sentence):
            score += 1

        if any(
            k in normalize_text(sentence)
            for k in CLUB_KEYWORDS
        ):
            score += 2

        scored.append(
            (score, index, sentence)
        )

    scored.sort(
        key=lambda x: x[0],
        reverse=True
    )

    selected = []

    for _, index, sentence in scored:
        if any(
            SequenceMatcher(
                None,
                sentence,
                old_sentence
            ).ratio() > 0.75
            for _, old_sentence in selected
        ):
            continue

        selected.append((index, sentence))

        if len(selected) >= 4:
            break

    selected.sort(key=lambda x: x[0])

    result = " ".join(
        sentence for _, sentence in selected
    )

    return result[:1600]


def translate_article(item):
    translated_title = translate_text(item.title)

    item.title_ja = (
        polish_japanese(translated_title)
        if translated_title
        else "日本語タイトルの翻訳に失敗しました"
    )

    important_text = extract_important_sentences(item)

    item.summary = important_text

    translated_summary = translate_text(
        important_text
    )

    if translated_summary:
        item.summary_ja = polish_japanese(
            translated_summary
        )
    else:
        item.summary_ja = (
            "日本語への自動翻訳に失敗しました。"
            "以下は抽出した原文です。\n\n"
            + important_text
        )

    return item


# ==================================================
# 10. 全体コメント
# ==================================================

def build_overall_comment(items):
    if not items:
        return (
            "公開日時と記事本文を確認できる"
            "有効なニュースを取得できませんでした。"
        )

    categories = list(dict.fromkeys(
        item.category for item in items
    ))

    headlines = [
        item.title_ja
        for item in items[:3]
        if item.title_ja
        and "翻訳に失敗" not in item.title_ja
    ]

    parts = []

    if headlines:
        parts.append(
            "今回の主なトピックは、"
            + "、".join(
                f"「{title}」"
                for title in headlines
            )
            + "です。"
        )

    parts.append(
        "今回は"
        + "・".join(categories)
        + f"など、異なる内容のニュースを"
        + f"{len(items)}件取り上げました。"
    )

    if "負傷・コンディション" in categories:
        parts.append(
            "負傷者の回復状況と今後の選手起用に注目です。"
        )

    if "移籍・契約" in categories:
        parts.append(
            "移籍や契約については、"
            "報道とクラブの正式発表を区別して"
            "確認していきたいところです。"
        )

    if "試合・戦術" in categories:
        parts.append(
            "直近の試合内容が次戦の戦術や"
            "チーム編成にどう影響するかにも注目したいです。"
        )

    return "\n\n".join(parts)


# ==================================================
# 11. Note用ニュース
# ==================================================

def build_note_md(items):
    date_str = now_jst().strftime("%Y-%m-%d")

    lines = [
        f"# 📰 レアル・マドリードニュースまとめ（{date_str}）",
        "",
    ]

    if not items:
        lines += [
            "有効な最新ニュースを取得できませんでした。",
            "",
            "次回の自動更新をお待ちください。",
        ]

        return "\n".join(lines)

    numbers = ["①", "②", "③", "④", "⑤"]

    for index, item in enumerate(items):
        dt = parse_dt(item.published)

        date_label = (
            dt.astimezone(JST).strftime("%Y-%m-%d %H:%M")
            if dt else "不明"
        )

        lines += [
            f"## {numbers[index]} {item.title}",
            "",
            f"**{item.title_ja}**",
            "",
            f"情報元：{item.source}",
            "",
            f"分類：{item.category}",
            "",
            f"公開日時（日本時間・日付のみ取得時は概算）：{date_label}",
            "",
            "🔗 リンク",
            "",
            item.link,
            "",
            "📝 **要約（日本語）**",
            "",
            item.summary_ja,
            "",
            "---",
            "",
        ]

    lines += [
        "## 🧾 記事全体のコメント",
        "",
        build_overall_comment(items),
        "",
        "※海外メディアの記事から重要部分を抽出し、"
        "自動翻訳したニュースまとめです。",
    ]

    return "\n".join(lines)


# ==================================================
# 12. X用ニュース
# ==================================================

def trim_text(text, max_len):
    if len(text) <= max_len:
        return text

    return text[:max_len - 1] + "…"


def build_x_text(items):
    hashtags = (
        "#レアルマドリード #realmadrid #laliga"
    )

    if not items:
        return (
            "⚽ レアル・マドリード最新ニュース\n\n"
            "有効な最新ニュースを取得できませんでした。\n\n"
            + hashtags
        )

    lines = [
        "⚽ レアル・マドリード最新ニュース",
        "",
    ]

    for item in items:
        title = item.title_ja

        if not title or "翻訳に失敗" in title:
            title = item.title

        lines.append(
            "・" + trim_text(title, 16)
        )

    lines += [
        "",
        "▼noteで詳細",
        "",
        hashtags,
    ]

    return "\n".join(lines)


# ==================================================
# 13. JSON出力
# ==================================================

def build_json(items, selected):
    selected_links = {
        item.link for item in selected
    }

    payload = {
        "generated_at_jst": now_jst().isoformat(),
        "count": len(items),
        "selected_count": len(selected),
        "selected_items": [
            asdict(item) for item in selected
        ],
        "items": [
            {
                **asdict(item),
                "selected": item.link in selected_links
            }
            for item in items
        ]
    }

    return json.dumps(
        payload,
        ensure_ascii=False,
        indent=2
    )


# ==================================================
# 14. 全ニュース収集
# ==================================================

def collect_all_items():
    candidates = []

    for source, url in RSS_SOURCES:
        candidates.extend(
            fetch_rss(source, url)
        )

    for source, url in SOURCES:
        candidates.extend(
            fetch_site(source, url)
        )

    candidates = dedupe_urls(candidates)

    print(
        f"[INFO] Unique URL candidates: {len(candidates)}"
    )

    valid_items = []

    with ThreadPoolExecutor(max_workers=5) as executor:
        for result in executor.map(
            enrich_item,
            candidates
        ):
            if result:
                valid_items.append(result)

    valid_items = dedupe_urls(valid_items)
    valid_items = sort_items(valid_items)

    source_counts = Counter(
        item.source for item in valid_items
    )

    print("[INFO] Valid source counts:", dict(source_counts))
    print("[INFO] Valid recent articles:", len(valid_items))

    return valid_items


# ==================================================
# 15. メイン処理
# ==================================================

def main():
    print("=" * 50)
    print("[START] Real Madrid News Bot")
    print("[TIME]", now_jst().isoformat())
    print("=" * 50)

    items = collect_all_items()

    selected = pick_diverse_items(items)

    selected = [
        translate_article(item)
        for item in selected
    ]

    print("=" * 50)
    print("[SELECTED ARTICLES]")

    for index, item in enumerate(selected, 1):
        print(
            f"{index}. [{item.category}] "
            f"{item.source}: {item.title}"
        )

    (OUTPUT_DIR / "note.md").write_text(
        build_note_md(selected),
        encoding="utf-8"
    )

    (OUTPUT_DIR / "x.txt").write_text(
        build_x_text(selected),
        encoding="utf-8"
    )

    (OUTPUT_DIR / "news.json").write_text(
        build_json(items, selected),
        encoding="utf-8"
    )

    print("=" * 50)
    print(f"[DONE] Valid articles: {len(items)}")
    print(f"[DONE] Selected articles: {len(selected)}")
    print("[DONE] note.md / x.txt / news.json")
    print("=" * 50)


if __name__ == "__main__":
    main()
