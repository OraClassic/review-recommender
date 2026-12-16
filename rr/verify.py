"""원문 플랫폼에 직접 물어 모집 상태·마감일을 바로잡는다.

배경(2026-12-15 실측):
- 리뷰에브리띵·리뷰콕은 포포몬 공고의 마감일로 '선정일'(C_choice_date)을 준다. 보통은
  모집 마감일(C_regi_end_date)과 같지만, 인원이 차서 일찍 마감되면 다르다.
  예) popomon 360512: 원문은 모집 12/09~12/10·상태 COMPLETE 인데, 집계 사이트는 12/16 까지로 보여 줌.
- 포포몬 원문 페이지는 SPA 지만, 페이지가 쓰는 공개 JSON
  `https://popomon.com/api_p/campaignDetail/fetch_getCampaignData?contentIdx={id}` 는
  로그인 없이 열린다. 여기에 모집 상태(C_state: ONGOING/COMPLETE), 모집 기간, 체험 요일·시간
  (C_visit_etc 의 isWorkTime), 주소, 대표 사진이 모두 들어 있다.

검증한 공고는 c.extra["verified"] 에 근거를 남기고, 마감된 공고는 c.extra["closed"] 로 표시한다.
"""

import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from .http import FetchError, fetch_text
from .model import WEEKDAY_KO, WD_INDEX, weekdays_label

VERIFY_TTL_HOURS = 2.0  # 모집 상태는 자주 바뀌므로 짧게 캐시
MAX_VERIFY = 150        # 한 번 조회에서 원문 확인할 최대 건수(상대 서버 부담 제한)
WORKERS = 6

POPOMON_API = "https://popomon.com/api_p/campaignDetail/fetch_getCampaignData"
POPOMON_IMG = "https://d17jwiodubhsh2.cloudfront.net/UPLOAD/CAMPAIGN_THUMB/"
RE_POPOMON_ID = re.compile(r"popomon\.com/(?:next/)?campaign/(\d+)")
RE_VISIT_ETC = re.compile(r"!--(\w+)(\{.*?\})--!", re.S)
CLOSED_STATES = {"COMPLETE", "END", "CLOSE", "CLOSED", "CANCEL", "STOP"}


def _cache_path(cache_dir, key):
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return os.path.join(cache_dir, "verify", h + ".json")


def _read_cache(cache_dir, key):
    p = _cache_path(cache_dir, key)
    try:
        if time.time() - os.path.getmtime(p) > VERIFY_TTL_HOURS * 3600:
            return None
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_cache(cache_dir, key, data):
    p = _cache_path(cache_dir, key)
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        pass


def _parse_date(s):
    try:
        y, m, d = [int(x) for x in str(s)[:10].split("-")]
        return date(y, m, d)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 포포몬
def popomon_id(url):
    m = RE_POPOMON_ID.search(url or "")
    return m.group(1) if m else ""


def _visit_etc(raw):
    out = {}
    for name, body in RE_VISIT_ETC.findall(raw or ""):
        try:
            out[name] = json.loads(body).get("data")
        except ValueError:
            continue
    return out


def _popomon_schedule(cd, url):
    """isWorkTime → 카드용 일정 구조(rr.schedule 과 같은 모양)."""
    work = _visit_etc(cd.get("C_visit_etc")).get("isWorkTime")
    if not isinstance(work, dict) or not work:
        return None
    days_ok, spans = [], []
    for ko, info in work.items():
        if ko not in WD_INDEX or not isinstance(info, dict) or info.get("closed"):
            continue
        days_ok.append(WD_INDEX[ko])
        span = "종일" if info.get("allDay") else "%s~%s" % (info.get("start", ""), info.get("end", ""))
        spans.append((WD_INDEX[ko], span))
    days_ok = sorted(set(days_ok))
    uniq = sorted(set(s for _, s in spans))
    if len(uniq) == 1:
        hours = uniq[0]
    else:
        hours = ", ".join("%s %s" % (WEEKDAY_KO[i], s) for i, s in sorted(spans))
    closed = [WEEKDAY_KO[i] for i in range(7) if i not in days_ok]
    tip = re.sub(r"<[^>]+>", " ", cd.get("C_visit_tip") or "")
    return {
        "checked": True,
        "days_ok": days_ok,
        "hours": hours,
        "closed": ", ".join(closed),
        "reservation": "예약" in tip,
        "evidence": "포포몬 원문 체험 가능 시간: %s %s" % (weekdays_label(days_ok), hours),
        "reason": "",
        "url": url,
    }


def fetch_popomon(cid, cache_dir):
    key = "popomon:" + cid
    cached = _read_cache(cache_dir, key)
    if cached is not None:
        cached["_cached"] = True
        return cached
    raw = fetch_text(POPOMON_API, {"contentIdx": cid}, timeout=15, retries=1)
    data = json.loads(raw)
    cd = ((data or {}).get("data") or {}).get("contentsData") or {}
    if not cd:
        raise FetchError("포포몬 응답에 공고 정보 없음")
    keep = {k: cd.get(k) for k in (
        "C_idx", "C_state", "C_title", "C_regi_start_date", "C_regi_end_date", "C_choice_date",
        "C_choice_count", "C_volunteer_count", "C_address_full", "C_visit_etc", "C_visit_tip",
        "CI_img_path",
    )}
    keep["OG_img"] = (data.get("data") or {}).get("OG_img")
    _write_cache(cache_dir, key, keep)
    return keep


def apply_popomon(c, cd, today):
    state = (cd.get("C_state") or "").upper()
    regi_end = _parse_date(cd.get("C_regi_end_date"))
    before = c.deadline
    if regi_end:
        c.deadline = regi_end
    rec, vol = _int(cd.get("C_choice_count")), _int(cd.get("C_volunteer_count"))
    if rec:
        c.recruit = rec
    if vol is not None:
        c.applicants = vol
    if cd.get("C_address_full"):
        # 상세주소가 비면 포포몬이 'undefined'/'null' 글자를 그대로 붙여 준다 → 걷어낸다
        addr = re.sub(r"(?:\s+(?:undefined|null|None))+\s*$", "", cd["C_address_full"].strip())
        if addr:
            c.address = addr
    img = cd.get("OG_img") or ""
    if not img and cd.get("CI_img_path"):
        img = POPOMON_IMG + str(cd["CI_img_path"][0])
    if img and not c.image:
        c.image = img
    sched = _popomon_schedule(cd, c.url)
    if sched:
        c.schedule = sched
    closed = state in CLOSED_STATES or (regi_end is not None and regi_end < today)
    c.extra["verified"] = {
        "by": "포포몬 원문",
        "state": state,
        "regi": "%s~%s" % (cd.get("C_regi_start_date") or "", cd.get("C_regi_end_date") or ""),
        "choice": cd.get("C_choice_date") or "",
        "deadline_was": before.isoformat() if before else "",
        "cached": bool(cd.get("_cached")),
    }
    if closed:
        c.extra["closed"] = "원문 모집 마감(%s, 모집 %s~%s)" % (
            state or "기간 종료", cd.get("C_regi_start_date") or "?", cd.get("C_regi_end_date") or "?")
    return c


# ---------------------------------------------------------------- 공통
VERIFIERS = (
    (popomon_id, fetch_popomon, apply_popomon),
)


def _target(c):
    for get_id, fetcher, applier in VERIFIERS:
        cid = get_id(c.url)
        if cid:
            return cid, fetcher, applier
    return None


def verify_many(campaigns, query, today, log=None):
    """원문 확인이 가능한 공고를 병렬로 확인한다. (남은 목록, 제외 집계, 통계)를 돌려준다."""
    jobs = []
    for c in campaigns:
        t = _target(c)
        if t:
            jobs.append((c, t))
    jobs = jobs[:MAX_VERIFY]
    stats = {"targets": len(jobs), "verified": 0, "closed": 0, "deadline_fixed": 0, "errors": 0}
    if not jobs:
        return campaigns, {}, stats
    if log:
        log("  [원문 확인] 포포몬 등 %d건 모집 상태·마감일 확인 (병렬 %d)" % (len(jobs), WORKERS))

    def run(job):
        c, (cid, fetcher, applier) = job
        before = c.deadline
        cd = fetcher(cid, query.cache_dir)
        applier(c, cd, today)
        return c, before

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(run, j) for j in jobs]
        for fut in as_completed(futs):
            try:
                c, before = fut.result()
            except Exception:  # noqa: BLE001 — 한 건 실패는 원래 값으로 둔다
                stats["errors"] += 1
                continue
            stats["verified"] += 1
            if c.deadline != before:
                stats["deadline_fixed"] += 1
            if c.extra.get("closed"):
                stats["closed"] += 1

    kept, dropped = [], {}
    for c in campaigns:
        if c.extra.get("closed"):
            c.excluded_reason = c.extra["closed"]
            dropped["원문 모집 마감"] = dropped.get("원문 모집 마감", 0) + 1
            continue
        kept.append(c)
    if log:
        log("  [원문 확인] %d건 확인 · 마감일 정정 %d건 · 이미 마감 %d건 제외 · 실패 %d건"
            % (stats["verified"], stats["deadline_fixed"], stats["closed"], stats["errors"]))
    return kept, dropped, stats
