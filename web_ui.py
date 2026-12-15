#!/usr/bin/env python3
"""체험단 스카우트 — 로컬 웹 UI (브라우저에서 카드로 보고 바로 원문 열기).

표준 라이브러리만 씁니다(http.server, ThreadingHTTPServer, webbrowser). Python 3.8+.

  python3 web_ui.py                     # http://127.0.0.1:8765 자동 오픈
  python3 web_ui.py --no-browser        # 브라우저 자동 오픈 없이 서버만
  python3 web_ui.py --host 0.0.0.0      # 같은 Wi-Fi 스마트폰에서도 접속
  python3 web_ui.py --port 9000         # 포트 지정(사용 중이면 빈 포트로 자동 전환)

웹 UI 가 하는 일
  1) 카드마다 [공고 열기 ↗] — 누르면 해당 체험단 원문이 새 탭으로 즉시 열립니다.
  2) 카드마다 ✅ 가능 요일 / ❌ 불가·휴무 요일 / ⏰ 시간대(+예약 필수) 뱃지와
     7일 스트립(○ ×)을 함께 보여 줍니다. 원문에 일정이 없는 공고(SPA·로그인 필요)는
     '상세 페이지 확인 필요(미제공)'로 정직하게 구분합니다.
"""

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from rr import config as cfgmod  # noqa: E402
from rr import platforms  # noqa: E402
from rr.category import GROUPS as CATEGORY_GROUPS, normalize_groups  # noqa: E402
from rr.model import (  # noqa: E402
    WEEKDAY_KO,
    now_kst,
    parse_desired_weekdays,
    split_region,
    today_kst,
    weekdays_label,
)
from rr.schedule import check_many, filter_by_schedule  # noqa: E402
from rr.scoring import apply_filters, dedupe, score_all, sort_campaigns  # noqa: E402
from rr.verify import verify_many  # noqa: E402
from rr.geo import fill_coordinates  # noqa: E402
from rr.guide import read_guide  # noqa: E402

# 가이드 API 는 마지막 조회 결과에 있던 공고 URL 만 읽는다(임의 주소를 대신 열어 주지 않도록)
KNOWN_URLS = set()
from rr.sources import COLLECTORS  # noqa: E402

WEBUI_DIR = os.path.join(HERE, "webui")
INDEX_FILE = os.path.join(WEBUI_DIR, "index.html")
DEFAULT_PORT = 8765
DEFAULT_TOP = 30
MAX_TOP = 500  # 화면 '표시: 전체' — 조건을 통과한 공고를 이만큼까지 모두 보여 준다
DEFAULT_CHECK_LIMIT = 15  # brief: 상위 15건까지 병렬 일정 조회

# 상단 프리셋 칩 — config.json 프리셋이 있으면 그것을 쓰고(keywords·near/radius 승계),
# 없으면 아래 값 그대로 지역 검색을 합니다.
CHIPS = [
    {"label": "노원구", "preset": "nowon", "region": "서울 노원구", "deadline": 7, "max_comp": 3.0},
    {"label": "대전 성심당", "preset": "daejeon", "region": "대전 중구", "deadline": 7, "max_comp": 5.0},
    {"label": "성심당 케익부띠크 1km", "preset": "daejeon_cake", "region": "대전 중구", "deadline": 7, "max_comp": 5.0},
    {"label": "대천해수욕장", "preset": "daecheon", "region": "충남 보령시", "deadline": 14, "max_comp": 5.0},
    {"label": "홍대/마포", "region": "서울 마포구", "deadline": 7, "max_comp": 5.0},
    {"label": "을지로/중구", "region": "서울 중구", "deadline": 7, "max_comp": 5.0},
    {"label": "혜화/종로", "region": "서울 종로구", "deadline": 7, "max_comp": 5.0},
    {"label": "서울 전체", "region": "서울", "deadline": 5, "max_comp": 3.0},
    {"label": "전국", "region": "", "deadline": 7, "max_comp": 3.0},
]

TYPE_LABEL = {"": "전체", "VST": "방문형", "SHP": "배송형", "PRS": "구매형", "RPT": "기자단"}
CHANNEL_LABEL = {"": "전체", "BP": "네이버 블로그", "IP": "인스타그램"}
SOURCE_LABEL = {"revieweverything": "리뷰에브리띵", "reviewkok": "리뷰콕", "cheheum": "체험모아"}

# ------------------------------------------------------------------ 진행 상황
PROGRESS = {
    "running": False,
    "stage": "",
    "detail": "",
    "started": 0.0,
    "finished": 0.0,
    "elapsed": 0.0,
    "log": [],
}
PROGRESS_LOCK = threading.Lock()
SEARCH_LOCK = threading.Lock()
CONFIG_PATH = None  # --config 로 받은 경로(없으면 프로그램 폴더의 config.json)


def _progress(stage, detail=""):
    with PROGRESS_LOCK:
        PROGRESS["stage"] = stage
        PROGRESS["detail"] = detail
        PROGRESS["elapsed"] = round(time.time() - (PROGRESS["started"] or time.time()), 1)
        if stage:
            line = ("%s — %s" % (stage, detail)).strip(" —")
            if not PROGRESS["log"] or PROGRESS["log"][-1] != line:
                PROGRESS["log"].append(line)
                del PROGRESS["log"][:-40]


class _Ctx:
    """수집기가 기대하는 로그/캐시 컨텍스트."""

    def __init__(self, log, cache_dir):
        self.log = log
        self.cache_dir = cache_dir


# ------------------------------------------------------------------ 질의 구성
def load_cfg(config_path=None):
    return cfgmod.load_config(config_path or CONFIG_PATH)


def chips_with_presets(cfg):
    """칩에 연결된 config.json 프리셋의 업종(categories)을 칩에 실어 보낸다.
    화면은 칩을 누를 때 업종 버튼을 그 값으로 맞춘다(없으면 전체)."""
    presets = cfg.get("presets") or {}
    out = []
    for chip in CHIPS:
        c = dict(chip)
        p = presets.get(chip.get("preset") or "") or {}
        c["categories"] = normalize_groups(c.get("categories") or p.get("categories"))
        out.append(c)
    return out


def _norm_weekdays(value):
    if not value:
        return set()
    if isinstance(value, str):
        value = [x for x in value.replace(",", " ").split() if x]
    return parse_desired_weekdays(value)


def build_query(payload, cfg):
    """웹 UI 요청 JSON → rr.config.Query (프리셋 먼저, UI 입력이 그 위를 덮는다)."""
    payload = payload or {}
    region = (payload.get("region") or "").strip()
    keyword = (payload.get("keyword") or "").strip()
    weekdays = _norm_weekdays(payload.get("weekdays"))
    check_schedule = bool(payload.get("check_schedule", True))
    if weekdays:
        # 요일 필터는 일정 확인 없이는 판정할 수 없으므로 자동 조회를 강제한다.
        check_schedule = True
    try:
        deadline = int(payload.get("deadline") or 0)
    except (TypeError, ValueError):
        deadline = 0
    try:
        max_comp = float(payload.get("max_comp") or 0)
    except (TypeError, ValueError):
        max_comp = 0.0
    try:
        top = int(payload.get("top") or DEFAULT_TOP)
    except (TypeError, ValueError):
        top = DEFAULT_TOP
    top = max(1, min(MAX_TOP, top))
    try:
        check_limit = int(payload.get("check_limit") or DEFAULT_CHECK_LIMIT)
    except (TypeError, ValueError):
        check_limit = DEFAULT_CHECK_LIMIT
    check_limit = max(0, min(40, check_limit))

    ns = SimpleNamespace(
        preset=(payload.get("preset") or None),
        region=region or None,
        type=(payload.get("type") or None),
        channel=payload.get("channel", ""),
        deadline=deadline or None,
        max_comp=max_comp or None,
        keyword=keyword or None,
        require_keyword=(payload.get("require_keyword") or None),
        search=None,
        exclude=(payload.get("exclude") or None),
        weekdays=None,
        near=None,
        radius=None,
        sources=(payload.get("sources") or None),
        top=top,
        max_pages=(payload.get("max_pages") or None),
        include_cheheum=bool(payload.get("include_cheheum", False)),
        no_cheheum=not bool(payload.get("include_cheheum", False)),
        cheheum_pages=None,
        cheheum_force=False,
        check_schedule=check_schedule,
        check_limit=check_limit,
        format="json",
        out=None,
        sort=(payload.get("sort") or "score"),
        min_score=None,
        cache_dir=None,
        cache_ttl=None,
        no_cache=False,
        verbose=False,
    )
    q = cfgmod.build_query(ns, cfg)

    # --- UI 입력으로 확실히 덮어쓰기(빈 값으로 '전체'를 고른 경우 포함)
    q.region_text = region
    q.type_code = cfgmod.normalize_type(payload.get("type")) or ""
    q.channel_code = cfgmod.normalize_channel(payload.get("channel"))
    q.blog_only = q.channel_code == "BP"
    q.deadline = deadline or None
    q.max_comp = max_comp or None
    q.keywords = [x.strip() for x in keyword.replace("/", ",").split(",") if x.strip()]
    q.categories = normalize_groups(payload.get("categories"))  # 비면 전체 업종
    q.weekdays = weekdays
    q.check_schedule = check_schedule
    q.check_limit = check_limit
    q.top = top
    q.sort = payload.get("sort") or "score"
    q.format = "json"
    q.depth1, q.depth2 = split_region(q.region_text)
    q.depth1 = q.depth1 or ""
    q.depth2 = q.depth2 or ""
    q.include_cheheum = bool(payload.get("include_cheheum", False))
    if not q.include_cheheum:
        q.sources = [s for s in q.sources if s != "cheheum"]
    elif "cheheum" not in q.sources:
        q.sources.append("cheheum")

    # 프리셋의 반경 필터는 지역이 그대로일 때만 유효하다.
    preset = (cfg.get("presets") or {}).get(q.preset or "") or {}
    if q.near and (preset.get("region") or "").strip() != q.region_text.strip():
        q.near = None
        q.radius_km = None
    # 웹 UI 는 조건을 직접 문장으로 보여 주므로 프리셋 라벨은 비워 둔다(중복 방지).
    q.label = ""
    return q


# ------------------------------------------------------------------ 일정 → 표시용 구조
def schedule_payload(c, query):
    """카드의 ✅/❌/⏰ 세 줄로 그릴 수 있게 구조화한다."""
    s = c.schedule
    if not s:
        if query.check_schedule:
            reason = "조회 범위 밖(상위 %d건까지 확인)" % query.check_limit
        else:
            reason = "일정 자동 조회 꺼짐"
        return {
            "state": "none",
            "checked": False,
            "days_ok": None,
            "days_ok_label": "",
            "days_closed": None,
            "days_closed_label": "",
            "hours": "",
            "closed": "",
            "reservation": False,
            "reason": reason,
            "evidence": "",
            "cached": False,
            "url": c.url,
        }

    checked = bool(s.get("checked"))
    days = s.get("days_ok")
    hours = (s.get("hours") or "").strip()
    if len(hours) > 64:  # 카드 한 줄에 들어가게 자르고, 전문은 evidence 에 남긴다
        hours = hours[:64].rstrip(" ,·/-(") + "…"
    out = {
        "state": "confirmed" if checked else "unknown",
        "checked": checked,
        "days_ok": None,
        "days_ok_label": "",
        "days_closed": None,
        "days_closed_label": "",
        "hours": hours,
        "closed": (s.get("closed") or "").strip(),
        "reservation": bool(s.get("reservation")),
        "reason": s.get("reason") or "",
        "evidence": s.get("evidence") or "",
        "cached": bool(s.get("cached")),
        "url": s.get("url") or c.url,
    }
    if checked and days is not None:
        days = sorted(set(days))
        closed = [i for i in range(7) if i not in days]
        out["days_ok"] = days
        out["days_ok_label"] = weekdays_label(days) or ", ".join(WEEKDAY_KO[i] for i in days)
        out["days_closed"] = closed
        out["days_closed_label"] = ", ".join(WEEKDAY_KO[i] for i in closed) if closed else ""
    return out


def campaign_to_item(c, rank, query):
    sched = schedule_payload(c, query)
    return {
        "rank": rank,
        "score": c.score,
        "score_parts": (c.score_detail or {}).get("_parts") or [],
        "title": c.title,
        "url": c.url,
        "domain": _domain(c.url),
        "platform": c.platform or c.source,
        "source": c.source,
        "type": c.type or "-",
        "channel": c.channel or "-",
        "category": c.category or "",
        "cat_group": c.cat_group or "",
        "cat_guessed": bool(c.cat_guessed),
        "region": c.region or "",
        "address": c.address or "",
        "deadline": c.deadline.isoformat() if c.deadline else None,
        "deadline_label": c.deadline_label,
        "days_left": c.days_left,
        "comp": c.comp_ratio,
        "comp_label": c.comp_label,
        "recruit": c.recruit,
        "applicants": c.applicants,
        "reward": c.reward or "",
        "reward_value": c.reward_value,
        "distance_km": c.distance_km,
        "lat": c.lat,
        "lng": c.lng,
        "image": c.image or "",
        "naver_map": naver_map_url(c),
        "verified": c.extra.get("verified") or None,
        "schedule": sched,
    }


def place_name(c):
    """'[서울 마포구] 요리연구가의연구실' → '요리연구가의연구실' (지도 검색어용)."""
    t = re.sub(r"^\s*[\[\(][^\]\)]{1,20}[\]\)]\s*", "", c.title or "").strip()
    return t or (c.title or "")


def naver_map_url(c):
    """네이버 지도 검색 링크(사용자가 눌러서 사진·리뷰를 직접 본다). 크롤링하지 않는다."""
    area = c.address if c.address and len(c.address) > 6 else (c.region or "")
    words = [w for w in area.split() if w][:2]
    query = " ".join(words + [place_name(c)]).strip()
    return "https://map.naver.com/p/search/" + quote(query) if query else ""


def _domain(url):
    try:
        h = urlparse(url or "").hostname or ""
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def weekday_summary(items):
    rows = []
    for i, label in enumerate(WEEKDAY_KO):
        ok = blocked = unknown = 0
        for it in items:
            days = (it.get("schedule") or {}).get("days_ok")
            if days is None:
                unknown += 1
            elif i in days:
                ok += 1
            else:
                blocked += 1
        rows.append({"day": i, "label": label, "ok": ok, "blocked": blocked, "unknown": unknown})
    return rows


# ------------------------------------------------------------------ 검색 실행
def run_search(payload, cfg, quiet=True):
    t0 = time.time()
    q = build_query(payload, cfg)
    with PROGRESS_LOCK:
        PROGRESS["running"] = True
        PROGRESS["started"] = t0
        PROGRESS["finished"] = 0.0
        PROGRESS["elapsed"] = 0.0
        PROGRESS["log"] = []
    _progress("조건 확인", q.describe() or "전체")

    def log(msg):
        if quiet:
            _progress("수집", msg.strip())
        print(msg, file=sys.stderr)

    today = today_kst()
    all_items = []
    stats = {"sources": [], "excluded": {}}
    for name in q.sources:
        fn = COLLECTORS.get(name)
        if not fn:
            continue
        _progress("수집", SOURCE_LABEL.get(name, name))
        try:
            items, sstats = fn(q, _Ctx(log, q.cache_dir))
        except Exception as e:  # noqa: BLE001 — 한 소스가 죽어도 나머지로 계속
            items, sstats = [], {"source": name, "errors": [str(e)], "raw": 0}
            print("  ! %s 수집 실패: %s" % (name, e), file=sys.stderr)
        all_items.extend(items)
        stats["sources"].append(sstats)

    if not all_items:
        errs = "; ".join(
            "%s: %s" % (s["source"], ", ".join(s.get("errors") or [])) for s in stats["sources"]
        )
        with PROGRESS_LOCK:
            PROGRESS["running"] = False
            PROGRESS["finished"] = time.time()
        return {
            "ok": False,
            "error": "수집된 공고가 없습니다. %s" % (errs or "조건을 확인하세요"),
            "items": [],
        }

    merged = dedupe(all_items)
    platforms.normalize_campaigns(merged)
    stats["collected"] = len(all_items)
    stats["after_dedupe"] = len(merged)

    _progress("필터", "중복 제거 %s건 → 조건 대조" % format(len(merged), ","))
    passed, excluded = apply_filters(merged, q, today)
    stats["excluded"] = excluded
    stats["passed"] = len(passed)

    # 집계 사이트의 마감일·모집 상태를 원문(포포몬 등)에서 바로잡는다. 화면 위쪽에 올 공고부터.
    score_all(passed, q, today)
    passed = sort_campaigns(passed, q.sort)
    _progress("원문 확인", "모집 상태·마감일을 원문에서 확인하는 중")
    passed, vdrop, vstats = verify_many(passed, q, today, log)
    passed, again = apply_filters(passed, q, today)  # 정정된 마감일·경쟁률로 다시 거른다
    for d in (vdrop, again):
        for k, v in d.items():
            stats["excluded"][k] = stats["excluded"].get(k, 0) + v
    stats["verify"] = vstats
    stats["passed"] = len(passed)

    if q.check_schedule and passed:
        score_all(passed, q, today)
        head = sort_campaigns(passed, q.sort)[: q.top + q.check_limit]
        # 화면에 보일 순서를 우선하되, 앞 5건은 반드시 확인하고 남은 예산은 일정이 노출되는
        # 호스트(디너의여왕·아싸뷰 등)에 먼저 쓴다.
        limits = min(q.check_limit, len(head))
        _progress("일정 확인", "원문 상세 %d건을 병렬로 읽는 중" % limits)
        check_many(head, q, log, prefer_hosts=True, keep_head=5)
        score_all(head, q, today)  # 요일 가능 보너스(+8) 반영
        head = sort_campaigns(head, q.sort)
        head, drop = filter_by_schedule(head, q)
        for k, v in drop.items():
            stats["excluded"][k] = stats["excluded"].get(k, 0) + v
        stats["schedule_dropped"] = sum(drop.values())
        ranked = head[: q.top]
    else:
        score_all(passed, q, today)
        ranked = sort_campaigns(passed, q.sort)[: q.top]

    stats["passed"] = len(passed)
    _progress("지도", "주소로 위치를 찾는 중")
    fill_coordinates(ranked, q.cache_dir, log)
    items = [campaign_to_item(c, i, q) for i, c in enumerate(ranked, 1)]
    KNOWN_URLS.update(it["url"] for it in items if it["url"])

    confirmed = sum(1 for it in items if (it["schedule"] or {}).get("days_ok") is not None)
    checked = sum(1 for it in items if (it["schedule"] or {}).get("checked"))
    elapsed = round(time.time() - t0, 1)
    with PROGRESS_LOCK:
        PROGRESS["running"] = False
        PROGRESS["stage"] = "완료"
        PROGRESS["finished"] = time.time()
        PROGRESS["elapsed"] = elapsed

    conditions = {
        "region": q.region_text or "전국",
        "type": TYPE_LABEL.get(q.type_code, q.type_code or "전체"),
        "channel": CHANNEL_LABEL.get(q.channel_code or "", "전체"),
        "deadline": q.deadline,
        "max_comp": q.max_comp,
        "keywords": q.keywords,
        "categories": q.categories,
        "weekdays": weekdays_label(q.weekdays) if q.weekdays else "",
        "radius_km": q.radius_km,
        "check_schedule": q.check_schedule,
        "check_limit": q.check_limit,
        "sources": q.sources,
        "sort": q.sort,
    }
    notes = []
    vs = stats.get("verify") or {}
    if vs.get("targets"):
        notes.append(
            "포포몬 공고 %d건은 원문에서 모집 상태·마감일을 다시 확인했습니다(마감일 정정 %d건, 이미 마감 %d건 제외). "
            "다른 플랫폼은 집계 사이트 날짜를 그대로 씁니다." % (vs["verified"], vs["deadline_fixed"], vs["closed"])
        )
    if q.check_schedule:
        notes.append("일정은 상위 %d건까지만 원문에서 확인합니다(서버 부담 제한)." % q.check_limit)
    notes.append(
        "리뷰노트처럼 로그인·앱 화면에서만 일정이 보이는 공고는 '확인 필요(미제공)'로 남깁니다."
    )
    if q.near and q.radius_km:
        unknown = sum(1 for it in items if it["distance_km"] is None)
        if unknown:
            notes.append("좌표가 없어 거리 확인이 안 되는 %d건은 반경 필터를 통과시켰습니다." % unknown)

    return {
        "ok": True,
        "generated_at": now_kst().isoformat(timespec="seconds"),
        "conditions": conditions,
        "description": q.describe(),
        "counts": {
            "collected": stats.get("collected", 0),
            "after_dedupe": stats.get("after_dedupe", 0),
            "passed": stats.get("passed", 0),
            "shown": len(items),
            "candidate_total": stats.get("passed", 0),
            "schedule_checked": checked,
            "schedule_confirmed": confirmed,
        },
        "excluded": stats.get("excluded", {}),
        "sources": stats.get("sources", []),
        "weekday_summary": weekday_summary(items),
        "notes": notes,
        "elapsed_sec": elapsed,
        "items": items,
    }


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ReviewScoutUI/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 브라우저 요청 로그는 조용히
        if os.environ.get("RR_UI_VERBOSE"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # --- helpers
    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str))

    # --- routes
    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        try:
            if path in ("/", "/index.html"):
                return self._serve_index()
            if path == "/api/health":
                return self._json(200, {"ok": True, "time": now_kst().isoformat(timespec="seconds")})
            if path == "/api/presets":
                return self._json(200, {
                    "ok": True, "chips": chips_with_presets(load_cfg()),
                    "weekdays": WEEKDAY_KO, "categories": CATEGORY_GROUPS,
                })
            if path == "/api/guide":
                url = (parse_qs(urlparse(self.path).query).get("url") or [""])[0]
                if url not in KNOWN_URLS:
                    return self._json(404, {"ok": False, "note": "조회 결과에 있는 공고만 가이드를 읽을 수 있습니다. 다시 조회해 주세요."})
                return self._json(200, read_guide(url, os.path.join(cfgmod.HERE, ".cache")))
            if path == "/api/progress":
                with PROGRESS_LOCK:
                    return self._json(200, dict(PROGRESS))
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._serve_static(path)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._json(500, {"ok": False, "error": str(e)})

    def do_POST(self):
        path = urlparse(self.path).path
        if path != "/api/search":
            return self._json(404, {"ok": False, "error": "알 수 없는 경로"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError) as e:
            return self._json(400, {"ok": False, "error": "요청 형식 오류: %s" % e})
        if not isinstance(payload, dict):
            return self._json(400, {"ok": False, "error": "JSON 객체가 필요합니다"})

        if not SEARCH_LOCK.acquire(blocking=False):
            return self._json(
                409, {"ok": False, "error": "다른 조회가 진행 중입니다. 끝난 뒤 다시 눌러 주세요."}
            )
        try:
            result = run_search(payload, load_cfg())
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            with PROGRESS_LOCK:
                PROGRESS["running"] = False
            return self._json(500, {"ok": False, "error": "조회 중 오류: %s" % e, "items": []})
        finally:
            SEARCH_LOCK.release()
        return self._json(200 if result.get("ok") else 502, result)

    # --- static
    def _serve_index(self):
        if not os.path.exists(INDEX_FILE):
            return self._send(500, "webui/index.html 이 없습니다.", "text/plain; charset=utf-8")
        with open(INDEX_FILE, "rb") as f:
            body = f.read()
        return self._send(200, body, "text/html; charset=utf-8")

    def _serve_static(self, path):
        rel = path.lstrip("/")
        target = os.path.realpath(os.path.join(WEBUI_DIR, rel))
        root = os.path.realpath(WEBUI_DIR)
        if not target.startswith(root + os.sep) or not os.path.isfile(target):
            return self._json(404, {"ok": False, "error": "없는 파일"})
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".json": "application/json; charset=utf-8",
        }.get(os.path.splitext(target)[1].lower(), "application/octet-stream")
        with open(target, "rb") as f:
            return self._send(200, f.read(), ctype)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host, port):
    """요청 포트를 먼저 시도하고, 사용 중이면 빈 포트로 자동 전환."""
    try:
        return Server((host, port), Handler), port
    except OSError as e:
        print("포트 %d 사용 불가(%s) → 빈 포트로 자동 전환" % (port, e), file=sys.stderr)
        return Server((host, 0), Handler), 0


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def build_parser():
    p = argparse.ArgumentParser(
        prog="web_ui.py",
        description="체험단 스카우트 로컬 웹 UI 서버(표준 라이브러리만).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시)\n"
            "  python3 web_ui.py\n"
            "  python3 web_ui.py --no-browser --port 18765\n"
            "  python3 web_ui.py --host 0.0.0.0 --port 8765   # 같은 Wi-Fi 폰에서 접속\n"
        ),
    )
    p.add_argument("--host", default="127.0.0.1", help="바인드 주소(기본 127.0.0.1, 폰 접속은 0.0.0.0)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="포트(기본 %d, 사용 중이면 빈 포트)" % DEFAULT_PORT)
    p.add_argument("--no-browser", action="store_true", help="기본 브라우저를 자동으로 열지 않음")
    p.add_argument("--config", help="config.json 경로(기본: 프로그램 폴더의 config.json)")
    p.add_argument("--verbose", action="store_true", help="브라우저 요청 로그까지 표시")
    return p


def disable_console_quick_edit():
    """Windows 콘솔의 '빠른 편집(QuickEdit)'을 끈다.

    켜져 있으면 서버 창을 마우스로 한 번 클릭하기만 해도 선택 모드가 되고, 그 창에
    로그를 찍는 순간 서버 스레드가 통째로 멈춘다. 그러면 조회가 잠금을 쥔 채 끝나지 않아
    이후 조회가 모두 '다른 조회가 진행 중'으로 거절된다. 표준 라이브러리 ctypes 만 쓴다.
    """
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = wintypes.DWORD()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return  # 콘솔이 아님(파이프·서비스 등)
        ENABLE_QUICK_EDIT_MODE = 0x0040
        ENABLE_EXTENDED_FLAGS = 0x0080
        kernel32.SetConsoleMode(handle, (mode.value & ~ENABLE_QUICK_EDIT_MODE) | ENABLE_EXTENDED_FLAGS)
    except Exception:  # noqa: BLE001 — 실패해도 서버는 그대로 동작
        pass


def main(argv=None):
    try:  # 파이프·리다이렉트에서도 안내문이 바로 보이도록
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass
    disable_console_quick_edit()
    args = build_parser().parse_args(argv)
    if args.verbose:
        os.environ["RR_UI_VERBOSE"] = "1"
    global CONFIG_PATH
    CONFIG_PATH = args.config
    cfgmod.load_config(args.config)  # 형식 오류는 시작 시점에 잡는다

    httpd, real_port = make_server(args.host, args.port)
    host_for_url = "127.0.0.1" if args.host in ("0.0.0.0", "", "::") else args.host
    url = "http://%s:%d" % (host_for_url, real_port)

    print("=" * 58)
    print(" 체험단 스카우트 웹 UI")
    print("   PC 브라우저 : %s" % url)
    if args.host in ("0.0.0.0", "", "::"):
        ip = lan_ip()
        if ip:
            print("   같은 Wi-Fi 폰 : http://%s:%d   (PC와 같은 공유기에서)" % (ip, real_port))
    else:
        print("   폰에서도 보려면 : python3 web_ui.py --host 0.0.0.0 --port %d" % real_port)
    print("   종료 : Ctrl+C")
    print("=" * 58)

    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n종료합니다.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
