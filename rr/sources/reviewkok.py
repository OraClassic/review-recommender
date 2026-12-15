"""리뷰콕 정적 스냅샷 수집기.

https://reviewkok.co.kr/public/data/campaigns.json (약 15MB, 37,000여 건, 매일 오전 갱신)
- 인증·차단 없음. 한 파일을 받아 로컬에서 지역·키워드·채널 필터링한다.
- 매 실행마다 15MB 를 받지 않도록 TTL 캐시(.cache/reviewkok.json)를 쓴다.
"""

import json
import os
import time

from ..http import FetchError, fetch_json, fetch_text
from ..model import Campaign, TYPE_CODE, TYPE_FROM_KO, clean_text, parse_iso_to_kst_date, parse_reward_value

SNAPSHOT = "https://reviewkok.co.kr/public/data/campaigns.json"
PLATFORMS = "https://reviewkok.co.kr/public/data/platforms.json"
CACHE_NAME = "reviewkok.json"
META_NAME = "reviewkok.meta.json"
CATEGORY_KO = {
    "food": "맛집", "beauty": "뷰티", "living": "생활", "culture": "문화/여가",
    "stay": "숙박", "etc": "기타", "cafe": "카페", "fashion": "패션",
    "pet": "반려동물", "digital": "디지털", "shopping": "쇼핑",
}


def _cache_paths(ctx):
    return (
        os.path.join(ctx.cache_dir, CACHE_NAME),
        os.path.join(ctx.cache_dir, META_NAME),
    )


def _load_cache(ctx):
    data_path, meta_path = _cache_paths(ctx)
    if not os.path.exists(data_path):
        return None, None
    try:
        with open(meta_path, "r", encoding="utf-8") as f:
            meta = json.load(f)
    except (OSError, ValueError):
        meta = {}
    try:
        with open(data_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None, None
    return data, meta


def _save_cache(ctx, data, meta):
    data_path, meta_path = _cache_paths(ctx)
    os.makedirs(ctx.cache_dir, exist_ok=True)
    tmp = data_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, data_path)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)


def _snapshot_meta(ctx):
    try:
        return fetch_json(PLATFORMS, timeout=25)
    except FetchError:
        return {}


def _fresh(meta, ttl_hours):
    fetched = meta.get("fetchedAt")
    if not fetched:
        return False
    age = time.time() - float(fetched)
    return age < ttl_hours * 3600


def collect(query, ctx):
    stats = {"source": "reviewkok", "requests": 0, "raw": 0, "errors": [], "cache": "miss"}
    ttl = query.cache_ttl_hours
    data, meta = _load_cache(ctx)
    if data is not None and _fresh(meta, ttl):
        stats["cache"] = "hit(%.1fh)" % ((time.time() - float(meta["fetchedAt"])) / 3600.0)
    else:
        try:
            smeta = _snapshot_meta(ctx)
            stats["requests"] += 1
            status, raw = 0, fetch_text(SNAPSHOT, timeout=90)
            stats["requests"] += 1
            data = json.loads(raw)
            meta = {
                "fetchedAt": time.time(),
                "generatedAt": smeta.get("generatedAt") or data.get("generatedAt"),
                "total": data.get("total"),
                "source": data.get("source"),
            }
            _save_cache(ctx, data, meta)
            stats["cache"] = "refresh"
        except (FetchError, ValueError) as e:
            stats["errors"].append("스냅샷 실패: %s" % e)
            ctx.log("  [리뷰콕] 스냅샷 갱신 실패: %s" % e)
            if data is None:
                return [], stats
            stats["cache"] = "stale"
            ctx.log("  [리뷰콕] 저장된 이전 스냅샷으로 진행")

    fields = data.get("fields") or [
        "id", "name", "platform", "channels", "category", "region", "mode",
        "offer", "recruit", "applicants", "deadline", "firstSeen", "link", "image",
    ]
    rows = data.get("campaigns") or []
    stats["raw"] = len(rows)
    stats["generated_at"] = meta.get("generatedAt")

    out = []
    for row in rows:
        if isinstance(row, dict):
            rec = row
        else:
            rec = dict(zip(fields, row))
        ch = rec.get("channels") or []
        if isinstance(ch, str):
            ch = [ch]
        ch = [str(x).lower() for x in ch]
        if query.blog_only and "blog" not in ch:
            continue
        out.append(_to_campaign(rec, ch))

    ctx.log(
        "  [리뷰콕] 전체 %d건 중 채널 통과 %d건 (스냅샷 %s, 캐시 %s)"
        % (stats["raw"], len(out), stats.get("generated_at"), stats["cache"])
    )
    return out, stats


def _to_campaign(rec, channels):
    mode = clean_text(rec.get("mode"))
    type_ko = mode if mode in TYPE_FROM_KO else TYPE_CODE.get(mode, mode)
    return Campaign(
        source="reviewkok",
        platform=clean_text(rec.get("platform")),
        platform_key=clean_text(rec.get("platform")),
        campaign_id=str(rec.get("id") or ""),
        title=clean_text(rec.get("name"), 120),
        url=(rec.get("link") or "").strip(),
        type=type_ko,
        channel="블로그" if "blog" in channels else (",".join(channels) if channels else ""),
        category=CATEGORY_KO.get((rec.get("category") or "").lower(), clean_text(rec.get("category"))),
        region=clean_text(rec.get("region")),
        address="",
        deadline=parse_iso_to_kst_date(rec.get("deadline")),
        recruit=_int(rec.get("recruit")),
        applicants=_int(rec.get("applicants")),
        reward=clean_text(rec.get("offer"), 160),
        reward_value=parse_reward_value(rec.get("offer")),
        tags=clean_text(rec.get("region")) + " " + ",".join(channels),
        first_seen=str(rec.get("firstSeen") or "")[:10],
        image=_http_url(rec.get("image")),
        extra={"cached_image": rec.get("image")},
    )


def _http_url(v):
    v = (v or "").strip()
    return v if v.lower().startswith(("http://", "https://")) else ""


def _int(v):
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None
