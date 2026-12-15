"""플랫폼 표기 통일.

리뷰에브리띵은 플랫폼 이름을 영문 코드(Popomon, Weu, GangnamFood …)로 주고,
리뷰콕은 한글 이름(포포몬, 위유, 강남맛집 …)을 준다. 같은 공고가 다르게 보이지 않도록
① 체험모아 urlTemplate 의 '영문 코드 → 한글 이름' 표,
② 원문 URL 도메인 → 한글 이름 표,
③ 도메인으로 확인한 소수 별칭
순서로 한글 이름을 찾아 바꾼다. 한글 이름이 이미 있으면 건드리지 않는다.
"""

import json
import os
import re
from urllib.parse import urlsplit

_ASCII = re.compile(r"^[A-Za-z0-9_.\- ]+$")
_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "company_url_templates.json"
)

# 도메인으로 확인한 별칭 (예: 리뷰에브리띵 'GangnamFood' → xn--939au0g4vj8sq.net = 강남맛집)
ALIASES = {
    "gangnamfood": "강남맛집",
    "gangnammatjip": "강남맛집",
    "4blog": "포블로그",
    "ringble": "링블",
    "reviewkok": "리뷰콕",
}

_codes = None
_domains = None


def _load():
    global _codes, _domains
    if _codes is not None:
        return
    _codes, _domains = {}, {}
    try:
        with open(_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    for code, info in data.items():
        if code.startswith("_") or not isinstance(info, dict):
            continue
        name = (info.get("name") or "").strip()
        url = (info.get("url") or "").strip()
        if not name:
            continue
        _codes.setdefault(code.lower(), name)
        host = _host(url)
        if host:
            _domains.setdefault(host, name)


def _host(url):
    if not url:
        return ""
    try:
        h = urlsplit(url if "//" in url else "https://" + url).hostname or ""
    except ValueError:
        return ""
    h = h.lower()
    if h.startswith("www."):
        h = h[4:]
    return h


def display_name(name, url=""):
    _load()
    n = (name or "").strip()
    if not n:
        host = _host(url)
        return _domains.get(host, n)
    if not _ASCII.match(n):
        return n  # 이미 한글
    low = n.lower()
    if low in ALIASES:
        return ALIASES[low]
    if low in _codes:
        return _codes[low]
    host = _host(url)
    if host and host in _domains:
        return _domains[host]
    return n


def normalize_campaigns(campaigns):
    for c in campaigns:
        c.platform = display_name(c.platform, c.url)
    return campaigns
