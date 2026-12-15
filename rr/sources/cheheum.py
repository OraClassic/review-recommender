"""체험모아 공개 검색 v3 수집기.

https://api.cheheum.com/v3/chd/visits | shipping | press
- 비로그인 공개 엔드포인트지만 레이트리밋이 있다(429 + Retry-After, 213초 관측).
- 그래서 기본은 꺼 두고(--include-cheheum 으로 켬), 켜져 있어도
  - 실행 간 최소 간격(cheheum_min_interval_sec, 기본 120초)을 지키고
  - 429 를 받으면 Retry-After 만큼 '쉬는 시간'을 상태 파일에 적어 다음 실행이 건너뛰게 한다.
- 응답의 url 이 null 이면 data/company_url_templates.json 의 87개 플랫폼 urlTemplate 로 조합한다.
"""

import json
import os
import time

from ..http import FetchError, RateLimited, fetch_json
from ..model import Campaign, TYPE_CODE, clean_text, parse_iso_to_kst_date, parse_reward_value

BASE = "https://api.cheheum.com"
ENDPOINTS = {
    "VST": "/v3/chd/visits",
    "SHP": "/v3/chd/shipping",
    "RPT": "/v3/chd/press",
}
PAGE_SIZE = 60
BLOG_CHANNELS = {"POST_NAVER", "BLOG"}
CH_LABEL = {
    "POST_NAVER": "네이버포스트/블로그",
    "BLOG": "블로그",
    "CLIP": "클립",
    "REELS": "릴스",
    "INSTAGRAM": "인스타그램",
    "YOUTUBE": "유튜브",
    "SHORTS": "숏츠",
    "TIKTOK": "틱톡",
    "THREADS": "스레드",
    "FEED": "피드",
    "PHOTO": "포토",
    "RECEIPT": "영수증",
    "VISIT": "방문",
    "NONE": "미지정",
}

_TEMPLATES = None


def _data_file(name):
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(here, "data", name)


def load_templates():
    global _TEMPLATES
    if _TEMPLATES is None:
        try:
            with open(_data_file("company_url_templates.json"), "r", encoding="utf-8") as f:
                _TEMPLATES = json.load(f)
        except (OSError, ValueError):
            _TEMPLATES = {}
    return _TEMPLATES


def build_url(company, chd_id, given):
    if given:
        return given
    tpl = load_templates().get(company or "")
    if tpl and tpl.get("url"):
        return tpl["url"].replace("{chdId}", str(chd_id))
    return ""


def _state_path(ctx):
    return os.path.join(ctx.cache_dir, "cheheum_state.json")


def _load_state(ctx):
    try:
        with open(_state_path(ctx), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_state(ctx, state):
    os.makedirs(ctx.cache_dir, exist_ok=True)
    try:
        with open(_state_path(ctx), "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def collect(query, ctx):
    stats = {"source": "cheheum", "requests": 0, "raw": 0, "errors": [], "skipped": None}
    now = time.time()
    state = _load_state(ctx)

    not_before = float(state.get("notBefore") or 0)
    if not query.cheheum_force:
        if now < not_before:
            stats["skipped"] = "429 쿨다운 중 (%.0f초 남음)" % (not_before - now)
            ctx.log("  [체험모아] %s — 건너뜀" % stats["skipped"])
            return [], stats
        last = float(state.get("lastCall") or 0)
        if last and now - last < query.cheheum_min_interval:
            stats["skipped"] = "최소 간격 미충족 (%.0f초 전 호출)" % (now - last)
            ctx.log("  [체험모아] %s — 건너뜀" % stats["skipped"])
            return [], stats

    endpoints = []
    if query.type_code:
        endpoints = [ENDPOINTS[query.type_code]] if query.type_code in ENDPOINTS else []
    else:
        endpoints = [ENDPOINTS["VST"]]

    state["lastCall"] = now
    _save_state(ctx, state)

    keyword = query.depth2
    if keyword:
        for suf in ("특별시", "광역시", "시", "군", "구"):
            if keyword.endswith(suf) and len(keyword) > len(suf) + 1:
                keyword = keyword[: -len(suf)]
                break

    out = []
    for path in endpoints:
        cursor = None
        page = 0
        while page < query.cheheum_pages:
            page += 1
            params = {
                "channels": "POST_NAVER,BLOG" if query.blog_only else None,
                "keyword": keyword or None,
                "size": PAGE_SIZE,
                "cursor": cursor,
            }
            try:
                data = fetch_json(BASE + path, params, timeout=30, retries=1, max_retry_after_wait=10.0)
                stats["requests"] += 1
            except RateLimited as e:
                wait = e.retry_after or 300
                state["notBefore"] = time.time() + wait
                state["lastRateLimit"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                _save_state(ctx, state)
                stats["errors"].append("429 (Retry-After=%s초): 다음 실행부터 %s 까지 쉼" % (wait, "쿨다운"))
                ctx.log("  [체험모아] 429 — Retry-After %s초. 이번 실행은 여기까지." % wait)
                break
            except FetchError as e:
                stats["errors"].append(str(e))
                ctx.log("  [체험모아] %s 실패: %s" % (path, e))
                break

            payload = data.get("data") or {}
            items = payload.get("result") or []
            stats["raw"] += len(items)
            for it in items:
                if it.get("type") and it.get("type") != "campaign":
                    continue  # 광고 상품 섞임
                ch = (it.get("channel") or "").upper()
                if query.blog_only and ch not in BLOG_CHANNELS:
                    continue
                out.append(_to_campaign(it, path))
            if not payload.get("hasNext") or not payload.get("nextCursor"):
                break
            cursor = payload.get("nextCursor")
            time.sleep(1.0)
    ctx.log("  [체험모아] %d건 수집" % len(out))
    return out, stats


def _to_campaign(it, path):
    cm = (it.get("company") or "").strip()
    chd = str(it.get("chdId") or "")
    address = clean_text(it.get("roadAddress") or it.get("address") or "")
    parts = address.split()
    region = " ".join(parts[:2]) if len(parts) >= 2 else address
    endpo = path.rsplit("/", 1)[-1]
    type_ko = {"visits": "방문형", "shipping": "배송형", "press": "기자단"}.get(endpo, "")
    ch = (it.get("channel") or "").upper()
    return Campaign(
        source="cheheum",
        platform=cm,
        platform_key=cm,
        campaign_id=chd or str(it.get("id") or ""),
        title=clean_text(it.get("title"), 120),
        url=build_url(cm, chd, (it.get("url") or "").strip()),
        type=type_ko,
        channel=CH_LABEL.get(ch, ch),
        category=clean_text(it.get("category")),
        region=region,
        address=address,
        deadline=parse_iso_to_kst_date(it.get("applyEndAt")),
        recruit=_int(it.get("recruitmentCapacity")),
        applicants=_int(it.get("applicantCount")),
        reward=clean_text(it.get("offer"), 160),
        reward_value=parse_reward_value(it.get("offer")),
        tags=clean_text(it.get("categoryName") or it.get("category")),
        lat=_float(it.get("latitude")),
        lng=_float(it.get("longitude")),
        extra={"status": it.get("status"), "building": it.get("buildingName")},
    )


def _int(v):
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _float(v):
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None
