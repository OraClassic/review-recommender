"""리뷰에브리띵 공개 JSON API 수집기.

https://revieweverything.kr/api/campaigns
- 인증 없이 열린 목록 API. limit 최대 100, page*limit 10,000 초과 시 400.
- 지역(시도/시군구)·유형·채널·마감일·경쟁률 서버 필터가 실제로 동작한다(2026-12-15 실측).
- 지역·유형 서버 필터를 걸고 마지막 페이지까지 받는다(페이지 사이 0.25초 간격).
  max_pages 를 주면 그 페이지까지만 받는다.
"""

import math
import time

from ..http import FetchError, fetch_json
from ..model import Campaign, TYPE_CODE, clean_text, parse_iso_to_kst_date

BASE = "https://revieweverything.kr/api/campaigns"
PAGE_SIZE = 100
MAX_PAGE = 100


def _type_ko(code):
    return TYPE_CODE.get(code, code or "")


def _channel_ko(media_type, tags):
    if media_type == "BP":
        return "블로그"
    if media_type == "IP":
        return "인스타그램"
    t = (tags or "").lower()
    if "blog" in t or "블로그" in t:
        return "블로그"
    return media_type or ""


def collect(query, ctx):
    stats = {"source": "revieweverything", "requests": 0, "raw": 0, "errors": []}
    out = []
    params = {
        "limit": PAGE_SIZE,
        "page": 1,
        "region_depth1": query.depth1,
        "region_depth2": query.depth2,
        "campaign_type": query.type_code or None,
        "media_type": query.channel_code or None,
        "max_deadline_days": query.deadline,
        "max_comp": query.max_comp,
        "q": query.search_text or None,
        "sort": "deadline_asc" if query.deadline else None,
    }

    total = None
    page = 1
    # max_pages 0(기본) = 서버가 알려 준 마지막 페이지까지 전부. 서버 한도(page*limit ≤ 10,000)는 넘지 않는다.
    last = min(query.max_pages, MAX_PAGE) if query.max_pages and query.max_pages > 0 else MAX_PAGE
    while page <= last:
        if page > 1:
            time.sleep(0.25)  # 상대 서버 부담을 줄이려고 페이지 사이를 살짝 띄운다
        params["page"] = page
        try:
            data = fetch_json(BASE, params, timeout=35)
            stats["requests"] += 1
        except FetchError as e:
            stats["errors"].append("page %d: %s" % (page, e))
            ctx.log("  [리뷰에브리띵] page %d 실패: %s" % (page, e))
            break
        items = data.get("campaigns") or []
        meta = data.get("meta") or {}
        total = data.get("total", total)
        stats["raw"] += len(items)
        for c in items:
            out.append(_to_campaign(c))
        total_pages = meta.get("totalPages") or 0
        if not items or (total_pages and page >= total_pages):
            break
        page += 1

    stats["total_reported"] = total
    stats["pages"] = params["page"]
    ctx.log(
        "  [리뷰에브리띵] %d페이지 %d건 수집 (서버 보고 total=%s)"
        % (stats["pages"], stats["raw"], total)
    )
    return out, stats


def _to_campaign(c):
    platform = c.get("platform") or {}
    tags = c.get("tags") or ""
    return Campaign(
        source="revieweverything",
        platform=platform.get("name") or "",
        platform_key=str(platform.get("id") or ""),
        campaign_id=str(c.get("id") or ""),
        title=clean_text(c.get("title"), 120),
        url=(c.get("url") or "").strip(),
        type=_type_ko(c.get("campaign_type")),
        channel=_channel_ko(c.get("media_type"), tags),
        category=clean_text(c.get("category")),
        region=clean_text(c.get("location") or c.get("region_depth2") or ""),
        address=clean_text(c.get("location")),
        deadline=parse_iso_to_kst_date(c.get("apply_end_date")),
        recruit=_int(c.get("recruit_count")),
        applicants=_int(c.get("applicant_count")),
        reward=clean_text(c.get("reward_text"), 160),
        reward_value=_int(c.get("reward_value")) or 0,
        tags=clean_text(tags),
        lat=_float(c.get("lat")),
        lng=_float(c.get("lng")),
        first_seen=(c.get("first_seen_at") or "")[:10],
        image=(c.get("thumbnail_url") or "").strip(),
        extra={"region_depth1": c.get("region_depth1"), "region_depth2": c.get("region_depth2"),
               "brief_desc": clean_text(c.get("brief_desc"), 200)},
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
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None
