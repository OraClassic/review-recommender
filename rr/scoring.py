"""중복 제거 · 조건 필터 · 추천 점수 계산."""

from .category import group_of
from .model import (
    TYPE_CODE,
    TYPE_FROM_KO,
    haversine_km,
    region_matches,
    today_kst,
    weekdays_label,
)

# 점수 배점 (합계 100 + 방문요일 보너스 8)
W_COMP = 40.0     # 경쟁률
W_URGENCY = 30.0  # 마감 임박
W_KEYWORD = 20.0  # 키워드 매칭
W_REWARD = 10.0   # 혜택 규모
W_SCHEDULE = 8.0  # 희망 요일 체험 가능 확인


def dedupe(campaigns):
    """플랫폼+캠페인ID 또는 정규화 URL 로 중복 제거. 정보가 많은 쪽을 남기고 빈 필드는 다른 쪽에서 채운다."""
    kept = {}
    order = []
    for c in campaigns:
        k = c.key
        if k not in kept:
            kept[k] = c
            order.append(k)
            continue
        old = kept[k]
        if _richness(c) > _richness(old):
            _merge(c, old)
            kept[k] = c
        else:
            _merge(old, c)
    return [kept[k] for k in order]


MERGE_FIELDS = (
    "url", "address", "region", "lat", "lng", "deadline", "recruit", "applicants",
    "reward", "reward_value", "category", "channel", "type", "first_seen", "tags", "image",
)
# 업종이 '기타'인 쪽은 다른 소스의 구체적인 업종으로 덮어쓴다.
_VAGUE_CATEGORY = ("", "기타", "etc")


def _merge(dst, src):
    """비어 있는 값만 채운다(좌표·주소가 있는 소스의 정보를 살린다)."""
    if dst is src:
        return
    for f in MERGE_FIELDS:
        if not getattr(dst, f, None) and getattr(src, f, None):
            setattr(dst, f, getattr(src, f))
    if (dst.category or "").strip().lower() in _VAGUE_CATEGORY and \
            (src.category or "").strip().lower() not in _VAGUE_CATEGORY:
        dst.category = src.category
    if not dst.platform_key and src.platform_key:
        dst.platform_key = src.platform_key
    for k, v in (src.extra or {}).items():
        if v and not dst.extra.get(k):
            dst.extra[k] = v
    if dst.lat and dst.lng and not dst.extra.get("geo_from"):
        dst.extra["geo_from"] = src.source


def _richness(c):
    score = 0
    score += 2 if c.url else 0
    score += 2 if c.deadline else 0
    score += 2 if c.comp_ratio is not None else 0
    score += 1 if c.address else 0
    score += 1 if c.reward else 0
    score += 1 if c.reward_value else 0
    score += 1 if c.lat else 0
    # 공식 API(리뷰에브리띵)를 스냅샷보다 살짝 우대
    score += 1 if c.source == "revieweverything" else 0
    return score


def is_blog(c):
    ch = (c.channel or "").lower()
    return any(m in ch for m in ("블로그", "포스트", "blog", "post_naver"))


def apply_filters(campaigns, query, today=None):
    """조건에 맞지 않는 공고를 떨어뜨리고 (통과 목록, 제외 사유 집계)를 돌려준다."""
    today = today or today_kst()
    reasons = {}
    passed = []
    for c in campaigns:
        c.compute_basics(today)
        c.cat_group, c.cat_guessed = group_of(c)
        reason = None
        if c.deadline is not None and c.days_left is not None and c.days_left < 0:
            reason = "마감 지남"
        elif query.type_code and c.type and _type_code(c.type) != query.type_code:
            reason = "유형 불일치"
        elif query.categories and c.cat_group not in query.categories:
            reason = "업종 불일치"
        elif query.blog_only and c.channel and not is_blog(c):
            reason = "블로그 채널 아님"
        elif (query.depth1 or query.depth2) and not region_matches(
            c.region, _region_hay(c), query.depth1, query.depth2
        ):
            reason = "지역 불일치"
        elif query.deadline is not None and c.deadline is None:
            reason = "상시모집(마감 필터 제외)"
        elif query.deadline is not None and c.days_left is not None and c.days_left > query.deadline:
            reason = "마감 %d일 초과" % query.deadline
        elif query.max_comp is not None and c.comp_ratio is not None and c.comp_ratio > query.max_comp:
            reason = "경쟁률 초과"
        else:
            blob = " ".join([c.title, c.tags, c.reward, c.extra.get("brief_desc", "")]).lower()
            if any(x.lower() in blob for x in query.exclude):
                reason = "제외어 포함"
            elif query.require_keywords and not any(
                k.lower() in blob for k in query.require_keywords
            ):
                reason = "필수 키워드 없음"
            elif query.near:
                if c.lat and c.lng:
                    c.distance_km = round(
                        haversine_km(query.near[0], query.near[1], c.lat, c.lng), 2
                    )
                    if query.radius_km and c.distance_km > query.radius_km:
                        reason = "반경 %.1fkm 밖" % query.radius_km
                else:
                    c.extra["distance_unknown"] = True
        if reason:
            reasons[reason] = reasons.get(reason, 0) + 1
            c.excluded_reason = reason
        else:
            passed.append(c)
    return passed, reasons


def _type_code(type_value):
    """'방문형'/'VST' 어느 쪽으로 들어와도 'VST' 로 맞춘다."""
    v = (type_value or "").strip()
    if v in TYPE_CODE:
        return v
    return TYPE_FROM_KO.get(v, v)


def _region_hay(c):
    """지역 판정용 문자열. 스냅샷이 '지역 미표기'면 제목까지 본다(제목에 동네 이름이 많은 편)."""
    hay = c.address or ""
    hay += " " + (c.extra.get("region_depth2") or "")
    reg = (c.region or "").strip()
    if reg in ("", "지역 미표기", "전국") or "미표기" in reg:
        hay += " " + c.title
    return hay


def schedule_matches(c, desired):
    if not desired or not c.schedule:
        return None
    ok = c.schedule.get("days_ok")
    if ok is None:
        return None
    return bool(set(desired) & set(ok))


def score_all(campaigns, query, today=None):
    today = today or today_kst()
    for c in campaigns:
        c.score, c.score_detail = score_one(c, query)
    return campaigns


def score_one(c, query):
    detail = {}

    # --- 경쟁률 40점: 0.5:1 이하는 만점, 3:1 이상은 0점
    r = c.comp_ratio
    if r is None:
        comp = W_COMP * 0.5
        detail["경쟁률"] = "미표기(중간값)"
    elif r <= 0.5:
        comp = W_COMP
        detail["경쟁률"] = "%.2f:1 만점" % r
    elif r >= 3.0:
        comp = 0.0
        detail["경쟁률"] = "%.2f:1 0점" % r
    else:
        comp = W_COMP * (3.0 - r) / 2.5
        detail["경쟁률"] = "%.2f:1" % r

    # --- 마감 30점: 오늘 마감 만점, 21일 이상 남으면 0점
    if c.deadline is None:
        urg = W_URGENCY * 0.4
        detail["마감"] = "상시"
    else:
        d = max(0, c.days_left or 0)
        urg = W_URGENCY * (1.0 - min(d, 21) / 21.0)
        detail["마감"] = "D-%d" % d

    # --- 키워드 20점: 맞은 키워드마다 10점, 최대 20점
    blob = " ".join([c.title, c.tags, c.reward, c.extra.get("brief_desc", "")]).lower()
    hits = [k for k in query.keywords if k and k.lower() in blob]
    kw = min(W_KEYWORD, 10.0 * len(hits))
    detail["키워드"] = ",".join(hits) if hits else "-"

    # --- 혜택 10점: 5만원 이상 만점
    rv = c.reward_value or 0
    rew = min(W_REWARD, rv / 5000.0) if rv else 0.0
    detail["혜택"] = ("%s원" % format(rv, ",")) if rv else "-"

    # --- 방문요일 보너스 8점
    sch = 0.0
    matched = schedule_matches(c, query.weekdays)
    if matched:
        sch = W_SCHEDULE
        detail["요일"] = "%s 가능" % weekdays_label(query.weekdays)
    elif matched is False:
        detail["요일"] = "%s 불가" % weekdays_label(query.weekdays)

    total = comp + urg + kw + rew + sch
    detail["합계"] = round(total, 1)
    # 화면에서 '왜 이 점수인지' 보여 주기 위한 항목별 [이름, 받은 점수, 만점, 근거]
    detail["_parts"] = [
        ["경쟁률", round(comp, 1), W_COMP, detail["경쟁률"]],
        ["마감 임박", round(urg, 1), W_URGENCY, detail["마감"]],
        ["키워드", round(kw, 1), W_KEYWORD, detail["키워드"]],
        ["혜택", round(rew, 1), W_REWARD, detail["혜택"]],
    ] + ([["희망 요일", round(sch, 1), W_SCHEDULE, detail["요일"]]] if "요일" in detail else [])
    return round(total, 1), detail


def sort_campaigns(campaigns, sort="score"):
    if sort == "deadline":
        return sorted(
            campaigns,
            key=lambda c: (c.days_left if c.days_left is not None else 9999, -c.score),
        )
    if sort == "comp":
        return sorted(
            campaigns,
            key=lambda c: (c.comp_ratio if c.comp_ratio is not None else 99, -c.score),
        )
    if sort == "reward":
        return sorted(campaigns, key=lambda c: (-(c.reward_value or 0), -c.score))
    return sorted(
        campaigns,
        key=lambda c: (
            -c.score,
            c.days_left if c.days_left is not None else 9999,
            -(c.reward_value or 0),
            c.comp_ratio if c.comp_ratio is not None else 99,
        ),
    )
