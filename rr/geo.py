"""주소 → 좌표 (지도 표시용).

리뷰에브리띵·체험뷰 공고는 좌표(lat/lng)를 같이 주지만, 리뷰콕·포포몬 공고는 주소만 준다.
원문 확인(rr.verify)으로 번지까지 있는 주소를 얻은 공고만 OpenStreetMap Nominatim 으로 좌표를 구한다.

주의: Nominatim 은 한국 '지번'(예: 신흑동 2275-10)을 거의 모른다. 모르는 번지를 물으면 오류 대신
동(洞) 중심점을 1등 결과로 돌려주는데, 이걸 그대로 쓰면 가게가 수 km 떨어진 곳에 찍힌다.
그래서 결과의 정밀도(place_rank)와 번지 일치를 확인해 '건물·번지 수준'으로 맞은 것만 쓴다.
번지가 안 맞으면 그 동 범위 안에서 상호명으로 한 번 더 찾고(OSM 에 가게가 등록된 경우),
그래도 못 찾으면 좌표를 비워 지도 대신 목록에만 둔다. 틀린 핀보다 핀이 없는 편이 낫다.

Nominatim 이용 정책을 지킨다: 초당 1건 이하, 앱을 알리는 User-Agent, 결과는 디스크에 캐시
(.cache/geocode_v2.json, 실패한 주소도 기억해 다시 묻지 않음). 한 번 조회에 최대 MAX_LOOKUPS 주소만 새로 묻는다.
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
# v1 캐시(geocode.json)에는 동 중심점으로 떨어진 틀린 좌표가 섞여 있어 버전을 올려 새로 쌓는다.
CACHE_FILE = "geocode_v2.json"

# 건물·번지 수준(place_rank 28 이상: 30=건물/POI, 28~29=번지). 26~27 은 도로 전체, 16~20 은 동/읍면.
MIN_RANK = 28
# 상호명 재검색 범위로 쓸 동·읍면 최소/최대 크기(도 단위). 너무 넓은 범위에선 동명이점 위험이 크다.
AREA_MIN_SPAN = 0.02
AREA_MAX_SPAN = 0.25
# 대한민국 대략 범위(소스가 준 좌표 상식 검사용)
SHOP_CATEGORIES = ("amenity", "shop", "tourism", "leisure", "craft", "club", "office", "healthcare")
KR_LAT = (33.0, 38.7)
KR_LNG = (124.5, 131.9)

_lock = threading.Lock()
_cache = None
_last_call = 0.0

# 번지·도로명 번호가 있어야 한 점을 찍을 수 있다('서울 마포구'만으로는 구청 위치가 나와서 오해를 부른다)
RE_PRECISE = re.compile(r"(?:\d+-?\d*\s*(?:번지)?|(?:로|길)\s*\d+)")
# 주소 머리(시·구·동/도로) + 번호. 번호는 '2275-10' 처럼 부번까지 통째로 잡는다.
RE_HEAD = re.compile(r"^(.*?)(?:(\S+(?:로|길))\s*(\d+(?:-\d+)?)|(\S+(?:동|리|가|읍|면))\s+(?:산\s*)?(\d+(?:-\d+)?)(?:\s*번지)?)")
RE_NOISE = re.compile(r"\bundefined\b|\bnull\b|\(.*?\)|\[.*?\]|\d+\s*층|지하\s*\d*층?|\d+\s*호|[0-9A-Za-z]+동\s*\d+호|,")


def _path(cache_dir):
    return os.path.join(cache_dir, CACHE_FILE)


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


def parse_address(address):
    """주소를 (검색용 주소, 번호, 뒤에 붙은 상호명) 으로 나눈다. 번호가 없으면 None."""
    a = re.sub(r"\s+", " ", address or "").strip()
    m = RE_HEAD.search(a)
    if not m:
        return None
    number = m.group(3) or m.group(5)
    query = a[:m.end()].strip()
    tail = RE_NOISE.sub(" ", a[m.end():])
    tail = re.sub(r"\s+", " ", tail).strip(" -·")
    return query, number, tail


def _norm(s):
    return re.sub(r"[\s\W_]+", "", (s or "").lower())


def shop_name(c, tail=""):
    """상호명 후보: 주소 꼬리('… 2275-10 해물창고') → 없으면 제목에서 [지역]·(괄호) 를 걷어낸 것."""
    for cand in (tail, re.sub(r"\[.*?\]|\(.*?\)|<.*?>", " ", getattr(c, "title", "") or "")):
        cand = re.sub(r"\s+", " ", cand or "").strip(" -·/")
        if len(_norm(cand)) >= 2:
            return cand
    return ""


def _search(params):
    """Nominatim 한 번 호출(속도 제한 지킴). 네트워크 실패면 FetchError."""
    global _last_call
    wait = MIN_INTERVAL - (time.time() - _last_call)
    if wait > 0:
        time.sleep(wait)
    _last_call = time.time()
    p = {"format": "jsonv2", "addressdetails": 1, "countrycodes": "kr", "limit": 5}
    p.update(params)
    res = fetch_json(NOMINATIM, p, timeout=10, retries=0, headers=HEADERS)
    return res if isinstance(res, list) else []


def _point(r):
    try:
        return [round(float(r["lat"]), 7), round(float(r["lon"]), 7)]
    except (KeyError, TypeError, ValueError):
        return None


def _rank(r):
    try:
        return int(r.get("place_rank") or 0)
    except (TypeError, ValueError):
        return 0


def _same_number(r, number):
    hn = ((r.get("address") or {}).get("house_number") or "").replace(" ", "")
    return bool(hn) and hn == number


def _pick_address(results, number):
    """번지까지 정확히 맞은 건물·번지 결과만 고른다."""
    for r in results:
        if _rank(r) >= MIN_RANK and _same_number(r, number):
            return r
    return None


def _area_viewbox(results):
    """번지를 못 찾았을 때 Nominatim 이 대신 준 동·읍면 결과의 범위(상호명 재검색용)."""
    for r in results:
        if 16 <= _rank(r) <= 22:
            try:
                s, n, w, e = [float(x) for x in r.get("boundingbox")]
            except (TypeError, ValueError):
                continue
            cy, cx = (s + n) / 2, (w + e) / 2
            hy = max((n - s) / 2, AREA_MIN_SPAN / 2)
            hx = max((e - w) / 2, AREA_MIN_SPAN / 2)
            if hy * 2 > AREA_MAX_SPAN or hx * 2 > AREA_MAX_SPAN:
                return None
            return "%.6f,%.6f,%.6f,%.6f" % (cx - hx, cy + hy, cx + hx, cy - hy)
    return None


def _pick_shop(results, name, address=""):
    """상호명이 맞는 가게·시설(POI)만 고른다. 역·도로·행정구역 같은 지명은 받지 않는다."""
    want = _norm(name)
    if not want or want in _norm(address):
        return None  # '상계' 처럼 주소의 지명과 겹치는 이름은 상호로 믿을 수 없다
    for r in results:
        if _rank(r) < MIN_RANK or r.get("category") not in SHOP_CATEGORIES:
            continue
        got = _norm(r.get("name"))
        if got and (got == want or (len(want) >= 3 and (want in got or got in want))):
            return r
    return None


def lookup(address, cache_dir, name="", allow_network=True):
    """(lat, lng, 방법) 또는 None. allow_network=False 면 캐시만 본다."""
    parsed = parse_address(address)
    if not parsed:
        return None
    query, number, _tail = parsed
    key = query + ("|" + _norm(name) if name else "")
    with _lock:
        cache = _load(cache_dir)
        if key in cache:
            hit = cache[key]
            return tuple(hit) if hit else None
        if not allow_network:
            return None
        hit = None
        try:
            results = _search({"q": query})
            r = _pick_address(results, number)
            if r:
                hit = _point(r) + ["주소 검색(OSM, 번지 일치)"]
            elif name:
                box = _area_viewbox(results)
                if box:
                    r = _pick_shop(_search({"q": name, "viewbox": box, "bounded": 1}), name, query)
                    if r:
                        hit = _point(r) + ["상호 검색(OSM, 같은 동)"]
        except FetchError:
            return None  # 네트워크 실패는 캐시하지 않고 다음에 다시 묻는다
        if hit and None in hit[:2]:
            hit = None
        cache[key] = hit
        _save(cache_dir)
        return tuple(hit) if hit else None


def _sane(lat, lng):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    if KR_LAT[0] <= lat <= KR_LAT[1] and KR_LNG[0] <= lng <= KR_LNG[1]:
        return lat, lng
    if KR_LAT[0] <= lng <= KR_LAT[1] and KR_LNG[0] <= lat <= KR_LNG[1]:
        return lng, lat  # 위·경도가 뒤바뀐 소스 값
    return None


def fill_coordinates(campaigns, cache_dir, log=None):
    """좌표가 없고 번지까지 있는 주소를 가진 공고에 좌표를 채운다. 채운 건수를 돌려준다.

    정밀하게 맞은 결과만 쓰고, 못 맞추면 좌표를 비워 둔다(지도 대신 목록에만 표시).
    소스가 준 좌표도 대한민국 범위를 벗어나면 버린다.
    """
    filled = asked = dropped = 0
    for c in campaigns:
        if c.lat and c.lng:
            ok = _sane(c.lat, c.lng)
            if ok:
                c.lat, c.lng = ok
                continue
            c.lat = c.lng = None
            c.extra.pop("geo_from", None)
            dropped += 1
        if not is_precise(c.address):
            continue
        parsed = parse_address(c.address)
        if not parsed:
            continue
        name = shop_name(c, parsed[2])
        key = parsed[0] + ("|" + _norm(name) if name else "")
        allow = asked < MAX_LOOKUPS
        if allow and key not in _load(cache_dir):
            asked += 1
        hit = lookup(c.address, cache_dir, name=name, allow_network=allow)
        if hit:
            c.lat, c.lng = hit[0], hit[1]
            c.extra["geo_from"] = hit[2] if len(hit) > 2 else "주소 검색(OSM)"
            filled += 1
    if log and (filled or asked or dropped):
        log("  [지도] 주소로 좌표 %d건 채움 (새로 조회 %d건, 정밀도 부족은 목록에만)%s"
            % (filled, asked, " · 범위 밖 좌표 %d건 버림" % dropped if dropped else ""))
    return filled
