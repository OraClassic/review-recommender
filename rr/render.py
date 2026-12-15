"""결과를 md / text / json 으로 출력."""

import json

from .model import WEEKDAY_KO, now_kst, today_kst, weekdays_label
from .schedule import schedule_label

WEEKDAY_NAMES = ["월", "화", "수", "목", "금", "토", "일"]


def _conditions(query):
    bits = []
    if query.region_text:
        bits.append("지역 " + query.region_text)
    if query.type_ko:
        bits.append(query.type_ko)
    if query.categories:
        bits.append("업종 " + ", ".join(query.categories))
    if query.channel_code:
        bits.append({"BP": "블로그", "IP": "인스타그램"}.get(query.channel_code, query.channel_code))
    bits.append("마감 %d일 이내" % query.deadline if query.deadline else "마감 제한 없음")
    if query.max_comp is not None:
        bits.append("경쟁률 %.1f 이하" % query.max_comp)
    if query.radius_km and query.near:
        bits.append("반경 %.1fkm" % query.radius_km)
    if query.weekdays:
        bits.append("희망 요일 " + weekdays_label(query.weekdays))
    if query.keywords:
        bits.append("가점 키워드 " + ",".join(query.keywords))
    return " · ".join(bits)


def _source_line(stats):
    parts = []
    for s in stats.get("sources", []):
        name = {
            "revieweverything": "리뷰에브리띵",
            "reviewkok": "리뷰콕",
            "cheheum": "체험모아",
        }.get(s["source"], s["source"])
        if s.get("skipped"):
            parts.append("%s 건너뜀(%s)" % (name, s["skipped"]))
        else:
            extra = ""
            if s.get("cache"):
                extra = ", 캐시 %s" % s["cache"]
            parts.append("%s %s건%s" % (name, format(s.get("raw", 0), ","), extra))
        if s.get("errors"):
            parts.append("오류 %d" % len(s["errors"]))
    return " / ".join(parts)


def _headline(query, total_after, passed, shown, stats, today):
    weekday = WEEKDAY_NAMES[today.weekday()]
    lines = []
    title = "추천 체험단 · %s (%s)" % (today.isoformat(), weekday)
    if query.preset:
        title += " · 프리셋 `%s`" % query.preset
    lines.append(title)
    lines.append("조건: " + _conditions(query))
    lines.append("수집: " + _source_line(stats))
    lines.append(
        "중복 제거 %s건 → 조건 통과 %s건 → %d건 표시"
        % (format(total_after, ","), format(passed, ","), shown)
    )
    if stats.get("excluded"):
        ex = ", ".join(
            "%s %s" % (k, format(v, ","))
            for k, v in sorted(stats["excluded"].items(), key=lambda x: -x[1])[:6]
        )
        lines.append("제외: " + ex)
    return lines


def render_md(items, query, stats, today=None):
    today = today or today_kst()
    head = _headline(query, stats.get("after_dedupe", 0), stats.get("passed", 0), len(items), stats, today)
    out = ["# " + head[0], ""]
    for h in head[1:]:
        out.append("- " + h)
    if query.near:
        unknown = sum(1 for c in items if c.distance_km is None)
        if unknown:
            out.append(
                "- 위치 좌표가 없는 %d건은 거리 확인 불가(반경 필터 미적용) — 원문에서 위치를 봐 주세요" % unknown
            )
    out.append("")
    if not items:
        out.append("조건에 맞는 공고가 없습니다. `--deadline`·`--max-comp` 를 넓히거나 `--preset` 을 바꿔 보세요.")
        out.append("")
        return "\n".join(out)
    for i, c in enumerate(items, 1):
        out.append("%d. **[%s점] %s**" % (i, c.score, c.title))
        meta = [c.platform or c.source, c.type or "-"]
        if c.cat_group or c.category:
            meta.append(c.cat_group or c.category)
        meta.append(c.deadline_label)
        out.append("   %s · %s" % (" · ".join(meta), c.comp_label))
        if c.reward:
            out.append("   제공: %s" % c.reward)
        place = c.address or c.region
        if place:
            if c.distance_km is not None:
                place += " (%.2fkm)" % c.distance_km
            elif query.near:
                place += " (거리 확인 불가)"
            out.append("   위치: %s" % place)
        if query.check_schedule:
            sched = schedule_label(c) if (c.schedule or {}).get("checked") else ""
            if sched:
                out.append("   방문: %s" % sched)
        else:
            sched = schedule_label(c) if c.schedule else ""
            if sched:
                out.append("   방문: %s" % sched)
        link = c.url or "(원문 링크 없음)"
        out.append("   → [원문 열기](%s)" % link)
        out.append("")
    out.append("---")
    hint = "`python3 recommend.py --preset %s`" % query.preset if query.preset else "`python3 recommend.py --help`"
    out.append(
        "자동 수집·점수화 결과입니다. 신청·선정은 원문 플랫폼에서 직접 진행하세요. "
        "생성: %s KST · %s" % (now_kst().strftime("%Y-%m-%d %H:%M"), hint)
    )
    return "\n".join(out)


def render_text(items, query, stats, today=None):
    today = today or today_kst()
    head = _headline(query, stats.get("after_dedupe", 0), stats.get("passed", 0), len(items), stats, today)
    out = [head[0], ""]
    for h in head[1:]:
        out.append("  " + h)
    out.append("")
    if not items:
        out.append("조건에 맞는 공고가 없습니다.")
        return "\n".join(out)
    for i, c in enumerate(items, 1):
        out.append("%2d. [%s점] %s" % (i, c.score, c.title))
        out.append(
            "    %s · %s · %s · %s"
            % (c.platform or c.source, c.type or "-", c.deadline_label, c.comp_label)
        )
        if c.reward:
            out.append("    제공: %s" % c.reward)
        if query.near:
            place = c.address or c.region
            if place:
                dist = " (%.2fkm)" % c.distance_km if c.distance_km is not None else " (거리 확인 불가)"
                out.append("    위치: %s%s" % (place, dist))
        if c.schedule and c.schedule.get("checked"):
            s = schedule_label(c)
            if s:
                out.append("    방문: %s" % s)
        out.append("    %s" % (c.url or "(원문 없음)"))
        out.append("")
    return "\n".join(out)


def render_json(items, query, stats, today=None):
    today = today or today_kst()
    payload = {
        "generated_at": today.isoformat(),
        "preset": query.preset,
        "conditions": {
            "region": query.region_text,
            "type": query.type_ko,
            "channel": query.channel_code,
            "deadline_days": query.deadline,
            "max_comp": query.max_comp,
            "weekdays": weekdays_label(query.weekdays),
            "keywords": query.keywords,
            "radius_km": query.radius_km,
            "sources": query.sources,
        },
        "stats": stats,
        "count": len(items),
        "items": [c.to_dict() for c in items],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


RENDERERS = {"md": render_md, "markdown": render_md, "text": render_text, "txt": render_text, "json": render_json}


def render(items, query, stats, fmt="md", today=None):
    fn = RENDERERS.get((fmt or "md").lower(), render_md)
    return fn(items, query, stats, today)
