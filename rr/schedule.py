"""원문 상세 페이지에서 '체험 가능 요일·시간·휴무일·예약 필수' 2차 확인.

배경(2026-12-15 실측):
- 디너의여왕(dinnerqueen.net/taste/{id}) 원문 상세는 비로그인 SSR HTML 에
  "체험 시간: 월~목 10:00~18:00 / 휴무일: 금, 토, 일 체험 불가 / 네이버 예약 필수" 가 그대로 나온다.
- 모모크루(autoup.kr/go/x/...) 상세는 같은 공고를 모아 보여주지만, 2026-12-15 현재
  화면에 체험 시간·휴무일 텍스트가 렌더되지 않는다(원문 링크만 제공). 그래서 원문을 직접 읽는다.
- 아싸뷰처럼 "방문 가능 시간 : ..." 표기를 쓰는 플랫폼도 있어 패턴을 여러 개 둔다.
- SPA(포포몬·리뷰노트 등)는 비로그인 HTML 에 일정이 없다 → '확인 불가'로 남기고 필터링하지 않는다.
"""

import hashlib
import html
import json
import os
import re
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed

from .http import FetchError, fetch_text
from .model import WEEKDAY_KO, parse_weekdays, weekdays_label

STOP_WORDS = [
    "휴무일", "체험 시간", "체험시간", "방문 및 예약", "예약 필수", "예약필수",
    "해당 캠페인", "방문 가능", "방문가능", "매장 정보", "리뷰 미션", "안내",
    "주의 사항", "공지", "체험 가능", "운영 시간", "방문 위치", "블로그 키워드",
    "가이드라인", "해시태그", "키워드",
    # 웹 UI 에서 카드에 그대로 보여 주므로 뒤따르는 안내 문장까지 끌어오지 않게 막는다
    "방문 참고", "참고 사항", "참고사항", "유의 사항", "유의사항", "문의",
    "체험 인원", "예약 방법", "예약방법", "방문 전", "방문전", "주차",
]

RE_HOURS = re.compile(r"체험\s*시간\s*[:：]")
RE_CLOSED = re.compile(r"휴무일\s*[:：]")
RE_VISIT_HOURS = re.compile(r"방문\s*가능\s*(?:시간|요일)?\s*[:：]")
RE_RESERVATION = re.compile(r"(네이버\s*)?예약\s*(?:이\s*)?필수|예약\s*후\s*방문")
RE_ALWAYS = re.compile(r"연중무휴|휴무\s*없|휴무일\s*없|휴무일\s*:\s*없")

# 비로그인 SSR 에 일정이 실제로 적히는 플랫폼 호스트 — 확인 순서를 앞으로 당긴다(2026-12-15 실측 기준)
PREFERRED_HOSTS = (
    "dinnerqueen.net", "bqueens.net", "assaview.co.kr", "pavlovu.com",
    "tble.kr", "storyn.kr", "weu.kr", "autoup.kr",
)
FETCH_TIMEOUT = 12
DEAD_HOST_TTL = 6 * 3600.0  # 접속이 안 되는 호스트는 6시간 기억

_failed_hosts = set()
_dead_hosts = None


def _host(url):
    try:
        h = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""
    h = h.lower()
    return h[4:] if h.startswith("www.") else h


def html_to_text(raw):
    t = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    t = re.sub(r"<style.*?</style>", " ", t, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
    t = re.sub(r"</(p|div|li|tr|h\d|section|article)>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    t = re.sub(r"[ \t\u00a0]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t


def _capture(text, pattern, maxlen=90):
    m = pattern.search(text)
    if not m:
        return None
    rest = text[m.end(): m.end() + maxlen]
    rest = rest.lstrip(" :：-·")
    cut = len(rest)
    for w in STOP_WORDS:
        i = rest.find(w)
        if i > 0:
            cut = min(cut, i)
    val = rest[:cut].strip(" :：-·\n")
    val = re.sub(r"\s+", " ", val)
    return val or None


def _hours_excluded(hours):
    """체험시간 문구에 섞인 '체험 불가' 요일을 뽑는다."""
    if not hours or not re.search(r"불가|휴무|제외|쉼", hours):
        return None
    bad = set()
    for seg in re.split(r"[()（）\[\]]", hours):
        if re.search(r"불가|휴무|제외", seg):
            bad |= parse_weekdays(seg)
    return bad or None


def _days_from_hours(hours):
    """체험시간 문구 만으로 '체험 가능한 요일'을 추정한다."""
    if not hours:
        return None
    bad = _hours_excluded(hours)
    if bad:
        return set(range(7)) - bad
    days = parse_weekdays(hours)
    return days or None


def parse_schedule(raw_html):
    """상세 페이지 HTML → {hours, closed, days_ok, reservation, evidence}"""
    text = html_to_text(raw_html)
    hours = _capture(text, RE_HOURS) or _capture(text, RE_VISIT_HOURS)
    closed = _capture(text, RE_CLOSED)
    if closed:
        closed = re.sub(r"\s*(?:체험\s*)?불가\s*$", "", closed)
        closed = re.sub(r"\s*휴무\s*$", "", closed).strip(" ,·")
    reservation = bool(RE_RESERVATION.search(text))

    days_ok = None
    closed_ok = None
    if closed:
        if RE_ALWAYS.search(closed):
            closed_ok = set(range(7))
        else:
            bad = parse_weekdays(closed)
            if bad:
                closed_ok = set(range(7)) - bad

    # 체험시간 문구에 '체험 불가' 요일이 썪여 있으면 그쪽이 더 구체적이므로 우선한다.
    # 예) "휴무일: 연중무휴 / 체험 시간: 월-금 13:00-22:00 (토,일 및 공휴일은 체험 불가)"
    bad_hours = _hours_excluded(hours)
    if bad_hours:
        days_ok = (closed_ok if closed_ok is not None else set(range(7))) - bad_hours
    elif closed_ok is not None:
        days_ok = closed_ok
    else:
        days_ok = _days_from_hours(hours)

    evidence = " / ".join(x for x in [hours and ("체험시간 " + hours), closed and ("휴무 " + closed)] if x)
    if not evidence and reservation:
        evidence = "예약 필수"
    return {
        "hours": hours,
        "closed": closed,
        "days_ok": sorted(days_ok) if days_ok is not None else None,
        "reservation": reservation,
        "evidence": evidence[:160],
    }


def _cache_path(cache_dir, url):
    h = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    return os.path.join(cache_dir, "detail", h + ".txt")


def _dead_path(cache_dir):
    return os.path.join(cache_dir, "host_status.json")


def _load_dead(cache_dir):
    """접속 실패가 기억된 호스트. 같은 호스트를 매번 12초씩 기다리지 않게 한다."""
    global _dead_hosts
    if _dead_hosts is None:
        _dead_hosts = {}
        try:
            with open(_dead_path(cache_dir), "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            for host, info in (data or {}).items():
                if now - float(info.get("at", 0)) < DEAD_HOST_TTL:
                    _dead_hosts[host] = info
        except (OSError, ValueError, TypeError):
            _dead_hosts = {}
    return _dead_hosts


def _mark_dead(cache_dir, host, reason):
    if not host:
        return
    dead = _load_dead(cache_dir)
    dead[host] = {"at": time.time(), "reason": str(reason)[:120]}
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(_dead_path(cache_dir), "w", encoding="utf-8") as f:
            json.dump(dead, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _mark_alive(cache_dir, host):
    dead = _load_dead(cache_dir)
    if host in dead:
        dead.pop(host, None)
        try:
            with open(_dead_path(cache_dir), "w", encoding="utf-8") as f:
                json.dump(dead, f, ensure_ascii=False, indent=1)
        except OSError:
            pass


def _read_cache(cache_dir, url, ttl_hours):
    p = _cache_path(cache_dir, url)
    if not os.path.exists(p):
        return None
    if ttl_hours and time.time() - os.path.getmtime(p) > ttl_hours * 3600:
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write_cache(cache_dir, url, text):
    p = _cache_path(cache_dir, url)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def check_one(c, query, log=None):
    if not c.url or not c.url.lower().startswith("http"):
        c.schedule = {"checked": False, "reason": "원문 URL 없음"}
        return c
    host = _host(c.url)
    if host in _failed_hosts:
        c.schedule = {"checked": False, "reason": "%s 이번 실행에서 접속 실패 — 건너뜀" % host, "url": c.url}
        return c
    dead = _load_dead(query.cache_dir)
    if host in dead:
        c.schedule = {
            "checked": False,
            "reason": "%s 최근 원문 접속 실패 — 건너뜀" % host,
            "url": c.url,
        }
        return c
    cached = _read_cache(query.cache_dir, c.url, query.schedule_cache_hours)
    if cached is not None:
        parsed = parse_schedule(cached)
        parsed["checked"] = bool(parsed.get("evidence"))
        parsed["cached"] = True
        parsed["url"] = c.url
        if not parsed["checked"]:
            parsed["reason"] = "일정 정보 없음(SPA/로그인 필요)"
        c.schedule = parsed
        return c
    try:
        raw = fetch_text(c.url, timeout=FETCH_TIMEOUT, retries=0)
    except FetchError as e:
        _failed_hosts.add(host)
        _mark_dead(query.cache_dir, host, e)
        c.schedule = {"checked": False, "reason": "상세 요청 실패: %s" % e, "url": c.url}
        return c
    _mark_alive(query.cache_dir, host)
    _write_cache(query.cache_dir, c.url, raw)
    parsed = parse_schedule(raw)
    parsed["checked"] = bool(parsed.get("evidence"))
    parsed["url"] = c.url
    if not parsed["checked"]:
        parsed["reason"] = "일정 정보 없음(SPA/로그인 필요)"
    c.schedule = parsed
    return c


def select_targets(campaigns, limit, prefer_hosts=True, keep_head=0):
    """확인할 후보를 예산(limit) 안에서 고른다.

    ① keep_head 건은 넘어온 순서 그대로 먼저 잡는다(화면 맨 위 카드에 뱃지가 붙도록).
    ② 남은 예산은 prefer_hosts 면 일정이 실제로 노출되는 호스트를 먼저 채우고,
       아니면 넘어온 순서를 지킨다.
    """
    # 원문 확인(rr.verify)에서 이미 일정을 받은 공고는 다시 읽지 않는다
    pool = [c for c in campaigns if c.url and c.url.lower().startswith("http")
            and not (c.schedule and c.schedule.get("checked"))]
    if limit <= 0:
        return []
    picked = []
    seen = set()
    for c in pool[: max(0, keep_head)]:
        if id(c) not in seen:
            picked.append(c)
            seen.add(id(c))
    rest = [c for c in pool if id(c) not in seen]
    if prefer_hosts:
        rest.sort(key=lambda c: (0 if _host(c.url) in PREFERRED_HOSTS else 1))
    picked.extend(rest)
    return picked[:limit]


def check_many(campaigns, query, log=None, prefer_hosts=True, keep_head=0):
    """상위 후보 일부만 병렬로 확인한다(상대 서버 부담 제한).

    prefer_hosts=True  : 일정이 실제로 노출되는 호스트를 먼저 본다.
    keep_head=N        : 넘어온 목록의 앞 N건은 화면 순서 그대로 먼저 확인한다(웹 UI 용).
    같은 호스트에서 한 번 접속이 실패하면 이번 실행에서는 그 호스트를 더 두드리지 않고,
    실패한 호스트는 .cache/host_status.json 에 6시간 기억해 다음 실행에서 12초를 다시 기다리지 않는다.
    """
    _failed_hosts.clear()
    targets = select_targets(campaigns, query.check_limit, prefer_hosts=prefer_hosts, keep_head=keep_head)
    if not targets:
        return campaigns
    if log:
        log("  [일정 확인] %d건 상세 페이지 확인 (병렬 6, 최대 %d건)" % (len(targets), query.check_limit))
    done = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(check_one, c, query, log): c for c in targets}
        for fut in as_completed(futs):
            c = futs[fut]
            try:
                fut.result()
                done += 1
            except Exception as e:  # noqa: BLE001
                c.schedule = {"checked": False, "reason": "확인 중 오류: %s" % e}
    if log:
        found = sum(1 for c in targets if c.schedule and c.schedule.get("checked"))
        log("  [일정 확인] %d건 중 %d건에서 일정 텍스트 확인" % (done, found))
    return campaigns


def filter_by_schedule(campaigns, query):
    """확인된 휴무일이 희망 요일을 모두 막으면 제외. 미확인은 그대로 통과."""
    if not query.weekdays:
        return campaigns, {}
    want = set(query.weekdays)
    kept, dropped = [], {}
    for c in campaigns:
        ok = (c.schedule or {}).get("days_ok")
        if ok is not None and not (want & set(ok)):
            dropped["희망 요일 체험 불가"] = dropped.get("희망 요일 체험 불가", 0) + 1
            c.excluded_reason = "희망 요일(%s) 체험 불가" % weekdays_label(want)
            continue
        kept.append(c)
    return kept, dropped


def schedule_label(c):
    s = c.schedule or {}
    if not s:
        return ""
    if not s.get("checked"):
        return s.get("reason") or "확인 안 함"
    bits = []
    if s.get("days_ok") is not None:
        bits.append("가능 " + weekdays_label(s["days_ok"]) if s["days_ok"] else "가능 요일 없음")
    if s.get("hours"):
        bits.append(s["hours"])
    closed = (s.get("closed") or "").strip()
    if closed and not re.search(r"연중무휴|없", closed):
        bits.append("휴무 " + closed)
    if s.get("reservation"):
        bits.append("예약 필수")
    return " · ".join(bits)[:120]
