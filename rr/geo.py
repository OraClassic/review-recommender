"""주소 → 좌표 (지도 표시용).

리뷰에브리띵 공고는 좌표(lat/lng)를 같이 주지만, 리뷰콕 공고는 '서울 마포구' 같은 지역만 준다.
원문 확인(rr.verify)으로 번지까지 있는 주소를 얻은 공고만 OpenStreetMap Nominatim 으로 좌표를 구한다.

Nominatim 이용 정책을 지킨다: 초당 1건 이하, 앱을 알리는 User-Agent, 결과는 디스크에 캐시
(.cache/geocode.json, 실패한 주소도 기억해 다시 묻지 않음). 한 번 조회에 최대 MAX_LOOKUPS 건만 새로 묻는다.
"""

import json
import os
import re
import threading
import time

from .http import FetchError, fetch_json

NOMINATIM = "https://nominatim.openstreetmap.org/search"
HEADERS = {"User-Agent": "review-recommender/1.0 (personal local tool; stdlib urllib)"}
MAX_LOOKUPS = 12
MIN_INTERVAL = 1.1

_lock = threading.Lock()
_cache = None
_last_call = 0.0

# 번지·도로명 번호가 있어야 한 점을 찍을 수 있다('서울 마포구'만으로는 구청 위치가 나와서 오해를 부른다)
RE_PRECISE = re.compile(r"(?:\d+-?\d*\s*(?:번지)?|(?:로|길)\s*\d+)")


def _path(cache_dir):
    return os.path.join(cache_dir, "geocode.json")


def _load(cache_dir):
    global _cache
    if _cache is None:
        try:
            with open(_path(cache_dir), "r", encoding="utf-8") as f:
                _cache = json.load(f)
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save(cache_dir):
    try:
        os.makedirs(cache_dir, exist_ok=True)
        tmp = _path(cache_dir) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_cache, f, ensure_ascii=False)
        os.replace(tmp, _path(cache_dir))
    except OSError:
        pass


def is_precise(address):
    return bool(address and RE_PRECISE.search(address))


def _clean(address):
    a = re.sub(r"\s+", " ", address or "").strip()
    # '1층', '311호', 상호명 꼬리는 지오코딩을 방해한다 → 번지/도로명 번호까지만 남긴다
    m = re.search(r"^(.*?(?:\d+-\d+|\d+번지|(?:로|길)\s*\d+(?:-\d+)?|\S+동\s+\d+))", a)
    return m.group(1) if m else a


def lookup(address, cache_dir, allow_network=True):
    """(lat, lng) 또는 None. allow_network=False 면 캐시만 본다."""
    key = _clean(address)
    if not key:
        return None
    global _last_call
    with _lock:
        cache = _load(cache_dir)
        if key in cache:
            hit = cache[key]
            return tuple(hit) if hit else None
        if not allow_network:
            return None
        wait = MIN_INTERVAL - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
        try:
            res = fetch_json(NOMINATIM, {"format": "json", "limit": 1, "countrycodes": "kr", "q": key},
                             timeout=10, retries=0, headers=HEADERS)
        except FetchError:
            return None  # 네트워크 실패는 캐시하지 않고 다음에 다시 묻는다
        point = None
        if isinstance(res, list) and res:
            try:
                point = [round(float(res[0]["lat"]), 7), round(float(res[0]["lon"]), 7)]
            except (KeyError, TypeError, ValueError):
                point = None
        cache[key] = point
        _save(cache_dir)
        return tuple(point) if point else None


def fill_coordinates(campaigns, cache_dir, log=None):
    """좌표가 없고 번지까지 있는 주소를 가진 공고에 좌표를 채운다. 채운 건수를 돌려준다."""
    filled = asked = 0
    for c in campaigns:
        if (c.lat and c.lng) or not is_precise(c.address):
            continue
        allow = asked < MAX_LOOKUPS
        if allow and _clean(c.address) not in _load(cache_dir):
            asked += 1
        point = lookup(c.address, cache_dir, allow_network=allow)
        if point:
            c.lat, c.lng = point
            c.extra["geo_from"] = "주소 검색(OSM)"
            filled += 1
    if log and (filled or asked):
        log("  [지도] 주소로 좌표 %d건 채움 (새로 조회 %d건)" % (filled, asked))
    return filled
