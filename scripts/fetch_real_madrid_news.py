
import json
import re
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime, timezone, timedelta
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import requests

from bs4 import BeautifulSoup
from dateutil import parser as dtparser


# ==================================================
# 1. 基本設定
# ==================================================

VERSION = "3.0"

JST = timezone(timedelta(hours=9))

OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

MAX_ARTICLES = 5
MAX_PER_DOMAIN = 2
PRIMARY_HOURS = 24
FALLBACK_HOURS = 72
MAX_PER_SOURCE = 30

MODEL_NAME = "rule-based-japanese"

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
