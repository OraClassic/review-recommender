#!/usr/bin/env python3
"""추천 체험단 — 매일 돌려서 '지금 신청할 만한 체험단' 링크 목록을 뽑는 CLI.

표준 라이브러리만 씁니다(설치할 패키지 없음). Python 3.8+.

예)
  python3 recommend.py --preset nowon --top 10
  python3 recommend.py --region "대전 중구" --deadline 5 --top 10
  python3 recommend.py --preset seoul_weekend --weekdays 토 --check-schedule --out output/
  python3 recommend.py --preset nowon --include-cheheum --format json --out -
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from rr import config as cfgmod  # noqa: E402
from rr import platforms  # noqa: E402
from rr.model import today_kst  # noqa: E402
from rr.render import render  # noqa: E402
from rr.scoring import apply_filters, dedupe, score_all, sort_campaigns  # noqa: E402
from rr.schedule import check_many, filter_by_schedule  # noqa: E402
from rr.sources import COLLECTORS  # noqa: E402
from rr.verify import verify_many  # noqa: E402


def build_parser():
    p = argparse.ArgumentParser(
        prog="recommend.py",
        description="체험단 플랫폼 공개 API/스냅샷을 모아 조건에 맞는 공고를 추천합니다.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "예시)\n"
            "  python3 recommend.py --preset nowon --top 10\n"
            "  python3 recommend.py --region \"대전 중구\" --deadline 5 --top 10\n"
            "  python3 recommend.py --preset daecheon --check-schedule --weekdays 토\n"
            "  python3 recommend.py --preset nowon --include-cheheum --format json --out output/\n"
        ),
    )
    p.add_argument("--preset", help="config.json 의 프리셋 이름 (nowon, daecheon, daejeon, seoul_weekend …)")
    p.add_argument("--list-presets", action="store_true", help="프리셋 목록만 보여주고 끝냄")
    p.add_argument("--config", help="config.json 경로 (기본: 프로그램 폴더의 config.json)")

    p.add_argument("--region", help='지역. "서울 노원구", "충남 보령시", "서울" 처럼')
    p.add_argument("--type", help="유형: VST(방문형)/SHP(배송형)/PRS(구매형)/RPT(기자단)")
    p.add_argument("--channel", help="채널: BP(블로그)/IP(인스타그램)")
    p.add_argument("--deadline", type=int, help="마감 N일 이내만")
    p.add_argument("--max-comp", type=float, dest="max_comp", help="경쟁률 상한 (예: 3.0)")
    p.add_argument("--keyword", help="가점 키워드(쉼표 구분). 점수에 가산")
    p.add_argument("--require-keyword", dest="require_keyword", help="반드시 포함해야 하는 키워드(쉼표)")
    p.add_argument("--exclude", help="제외 키워드(쉼표). 기본값에 추가")
    p.add_argument("--category", help='업종(쉼표): 맛집·카페, 뷰티, 여가, 숙박·여행, 생활, 기타 (예: "맛집,뷰티")')
    p.add_argument("--search", help="서버 키워드 검색어(리뷰에브리띵 q)")
    p.add_argument("--near", help="위경도 중심점 lat,lng. 반경 필터와 함께")
    p.add_argument("--radius", type=float, help="반경 km (기본 3.0)")
    p.add_argument("--weekdays", help='희망 요일 (예: "금,토"). 지정하면 상세 일정 확인이 켜짐')

    p.add_argument("--sources", help="수집 소스(쉼표): revieweverything,reviewkok,cheheum")
    p.add_argument("--include-cheheum", action="store_true", dest="include_cheheum",
                   help="체험모아 API 포함(레이트리밋 있음. 최소 간격 준수)")
    p.add_argument("--no-cheheum", action="store_true", dest="no_cheheum", help="체험모아 제외")
    p.add_argument("--cheheum-pages", type=int, dest="cheheum_pages", help="체험모아 페이지 수(기본 2)")
    p.add_argument("--cheheum-force", action="store_true", dest="cheheum_force",
                   help="체험모아 최소 간격/쿨다운 무시(수동 테스트용)")

    p.add_argument("--check-schedule", action="store_true", dest="check_schedule",
                   help="원문 상세에서 체험 가능 요일·시간·휴무일 확인")
    p.add_argument("--check-limit", type=int, dest="check_limit", help="상세 확인 최대 건수(기본 12)")

    p.add_argument("--top", type=int, help="표시 건수 (기본 20)")
    p.add_argument("--max-pages", type=int, dest="max_pages", help="리뷰에브리띵 최대 페이지(기본 0 = 끝까지 전부)")
    p.add_argument("--sort", choices=["score", "deadline", "comp", "reward"], help="정렬 기준")
    p.add_argument("--min-score", type=float, dest="min_score", help="이 점수 미만 제외")
    p.add_argument("--format", choices=["md", "json", "text"], help="출력 형식")
    p.add_argument("--out", help='저장 경로. "-" 는 화면 출력, 폴더면 output/YYYY-MM-DD.md, "auto" 는 output/')
    p.add_argument("--cache-dir", dest="cache_dir", help="캐시 폴더(기본 .cache)")
    p.add_argument("--cache-ttl", type=float, dest="cache_ttl", help="리뷰콕 스냅샷 캐시 유효시간(시간)")
    p.add_argument("--no-cache", action="store_true", dest="no_cache", help="캐시 무시하고 새로 받기")
    p.add_argument("--verbose", action="store_true", help="수집 로그 자세히")
    p.add_argument("--quiet", action="store_true", help="진행 로그 숨김")
    return p


def make_logger(quiet, verbose):
    def log(msg):
        if quiet:
            return
        if verbose or not msg.startswith("  [일정"):
            print(msg, file=sys.stderr)

    return log


def resolve_out(out, fmt, base_dir):
    if out is None:
        return None
    ext = {"md": "md", "markdown": "md", "json": "json", "text": "txt", "txt": "txt"}.get(
        (fmt or "md").lower(), "md"
    )
    today = today_kst().isoformat()
    if out == "-":
        return "-"
    if out == "auto":
        out = "output/"
    if out.endswith(os.sep) or out.endswith("/") or os.path.isdir(out):
        out = os.path.join(out, "%s.%s" % (today, ext))
    elif "%" in out:
        out = out.replace("%Y", today[:4]).replace("%m", today[5:7]).replace("%d", today[8:10])
    if not os.path.isabs(out):
        out = os.path.join(base_dir, out)
    return out


def print_presets(cfg):
    presets = cfg.get("presets") or {}
    if not presets:
        print("프리셋이 없습니다.")
        return
    print("사용 가능한 프리셋:")
    for name, p in presets.items():
        conds = []
        if p.get("region"):
            conds.append(p["region"])
        if p.get("type"):
            conds.append(str(p["type"]))
        if p.get("channel"):
            conds.append("채널 %s" % p["channel"])
        if p.get("deadline"):
            conds.append("마감 %s일" % p["deadline"])
        if p.get("max_comp"):
            conds.append("경쟁률 %s" % p["max_comp"])
        if p.get("weekdays"):
            conds.append("요일 %s" % (",".join(p["weekdays"]) if isinstance(p["weekdays"], list) else p["weekdays"]))
        print("  %-14s %s" % (name, " · ".join(conds)))
        if p.get("label"):
            print("  %-14s └ %s" % ("", p["label"]))


def main(argv=None):
    args = build_parser().parse_args(argv)
    cfg = cfgmod.load_config(args.config)
    if args.list_presets:
        print_presets(cfg)
        return 0

    query = cfgmod.build_query(args, cfg)
    log = make_logger(args.quiet, args.verbose)
    today = today_kst()

    log("■ %s" % query.describe())
    log("  소스: %s" % ", ".join(query.sources))

    all_items = []
    stats = {"sources": [], "excluded": {}}
    for name in query.sources:
        fn = COLLECTORS.get(name)
        if not fn:
            log("  ! 알 수 없는 소스: %s" % name)
            continue
        try:
            items, sstats = fn(query, _Ctx(log, query.cache_dir))
        except Exception as e:  # noqa: BLE001 — 한 소스가 죽어도 나머지로 계속
            items, sstats = [], {"source": name, "errors": [str(e)], "raw": 0}
            log("  ! %s 수집 실패: %s" % (name, e))
        all_items.extend(items)
        stats["sources"].append(sstats)

    if not all_items:
        errs = "; ".join(
            "%s: %s" % (s["source"], ", ".join(s.get("errors") or [])) for s in stats["sources"]
        )
        print("수집된 공고가 없습니다. %s" % (errs or "조건을 확인하세요"), file=sys.stderr)
        return 2

    merged = dedupe(all_items)
    platforms.normalize_campaigns(merged)
    stats["collected"] = len(all_items)
    stats["after_dedupe"] = len(merged)
    log("  중복 제거: %d → %d" % (len(all_items), len(merged)))

    passed, excluded = apply_filters(merged, query, today)
    stats["excluded"] = excluded
    stats["passed"] = len(passed)
    log("  조건 통과: %d건" % len(passed))

    # 집계 사이트의 마감일·모집 상태를 원문(포포몬 등)에서 바로잡는다
    passed = sort_campaigns(score_all(passed, query, today), "score")
    passed, vdrop, vstats = verify_many(passed, query, today, log)
    passed, again = apply_filters(passed, query, today)
    for d in (vdrop, again):
        for k, v in d.items():
            stats["excluded"][k] = stats["excluded"].get(k, 0) + v
    stats["passed"] = len(passed)
    log("  원문 확인 후: %d건" % len(passed))

    if query.check_schedule and passed:
        passed = sort_campaigns(score_all(passed, query, today), "score")
        check_many(passed, query, log)
        passed, sched_drop = filter_by_schedule(passed, query)
        for k, v in sched_drop.items():
            stats["excluded"][k] = stats["excluded"].get(k, 0) + v
        stats["passed"] = len(passed)
        log("  일정 확인 후: %d건" % len(passed))

    score_all(passed, query, today)
    if query.min_score is not None:
        passed = [c for c in passed if c.score >= query.min_score]
    ranked = sort_campaigns(passed, query.sort)[: query.top]

    content = render(ranked, query, stats, query.format, today)

    out_path = resolve_out(args.out, query.format, cfgmod.HERE)
    if out_path == "-" or out_path is None:
        print(content)
    else:
        os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content + "\n")
        log("저장: %s (%d건)" % (out_path, len(ranked)))

    return 0


class _Ctx:
    def __init__(self, log, cache_dir):
        self.log = log
        self.cache_dir = cache_dir


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("중단됨", file=sys.stderr)
        sys.exit(130)
