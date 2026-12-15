"""업체가 원하는 리뷰 가이드라인(글자 수·사진 장수·해시태그·키워드·필수 사항)을 원문에서 읽는다.

카드의 [가이드] 버튼을 누를 때 그 공고 하나만 읽는다(주문형 → 상대 서버 부담이 작다).
- 포포몬: 페이지가 쓰는 공개 JSON 의 키워드·해시태그 필드(rr.verify 와 같은 엔드포인트).
- 디너의여왕·강남맛집·위유·키플랫·스토리앤 등: 비로그인 HTML 본문에서 가이드 문장을 고른다.
- 리뷰노트·똑똑 등 로그인/앱 전용: 읽을 수 없다고 정직하게 알려 준다(추측해서 채우지 않음).

결과는 두 층이다.
  summary : 한눈에 보는 요구사항(글자 수, 사진, 영상, 지도, 해시태그, 키워드, 배너, 예약)
  lines   : 원문에서 고른 가이드 문장(약관·개인정보 같은 상투 문구는 뺀다)
"""

import json
import re

from .http import FetchError, fetch_text
from .schedule import _read_cache, _write_cache, html_to_text
from .verify import POPOMON_API, popomon_id

GUIDE_CACHE_HOURS = 12

RE_CHARS = re.compile(r"(?:글자\s*수?|텍스트|본문|원고|공백\s*제외|분량)?[^\n]{0,12}?(\d{1,2},?\d{3}|\d{3,4})\s*자\s*이상")
RE_PHOTOS = re.compile(r"(?:사진|이미지)[^\n\d]{0,14}(\d{1,2})\s*장\s*이상|(\d{1,2})\s*장\s*이상[^\n]{0,8}(?:사진|이미지)")
RE_VIDEO = re.compile(r"(동영상|영상|클립|GIF|gif|릴스)[^\n]{0,24}(필수|첨부|포함|1개)")
RE_MAP = re.compile(r"(지도|플레이스)[^\n]{0,16}(첨부|링크|삽입|넣어|포함|필수)")
RE_BANNER = re.compile(r"(공정위|배너|#광고|#협찬|대가성\s*문구)")
RE_RESERVE = re.compile(r"((?:최소\s*)?방문\s*\d[~\-]?\d?\s*일\s*전[^\n]{0,10}예약[^\n]{0,8}|예약\s*필수|당일\s*예약\s*(?:불가|x|X))")
RE_HASHTAG = re.compile(r"#([0-9A-Za-z가-힣_]{2,25})")
RE_KEYWORD_LINE = re.compile(r"(필수\s*키워드|선택\s*키워드|서브\s*키워드|제목\s*키워드|본문\s*키워드|메인\s*키워드)\s*[:：]\s*([^\n]{2,120})")
# 가이드 예시·안내문에 쓰이는 자리표시 태그는 실제 요구 해시태그가 아니다
TEMPLATE_TAGS = {"키워드", "광고", "협찬", "업체명", "매장명", "지역명", "상호명", "태그", "태그에도", "해시태그"}

GUIDE_WORDS = re.compile(
    r"(자\s*이상|글자|해시태그|키워드|미션|가이드|사진|이미지|장\s*이상|동영상|영상|클립|지도|"
    r"제목|본문|배너|공정위|예약|필수|태그|링크|방문)"
)
BOILERPLATE = re.compile(
    r"(약관|개인정보|이용가이드|고객센터|회원이|회사가|회사의|저작권|Copyright|사업자|통신판매|"
    r"로그인|회원가입|\{\{|\}\}|이전 버전|사장님 가이드|광고문의|신청 섹션|캐러셀|더보기|상세보기|"
    r"키워드\s*복사|해시태그\s*복사|[\"']>)"
)
# 페이지 제목·탭 이름 같은 줄: '[서울 중구][클립] … 캠페인', '[ 서울 중구 ] [ 클립 ] …', '… | 사이트명'
RE_PAGE_TITLE = re.compile(r"\]\s*\[|\[[^\]]{1,20}\].*캠페인(?:\s*\S{1,6})?$|\|\s*\S+$|^\S+\s+-\s+\[|닫기$")


def _lines(text, need_guide_word=True):
    out, seen = [], set()
    for raw in re.split(r"[\n\r]+", text or ""):
        line = re.sub(r"\s+", " ", raw).strip(" -·•")
        if not (6 <= len(line) <= 220):
            continue
        if BOILERPLATE.search(line) or RE_PAGE_TITLE.search(line):
            continue
        if need_guide_word and not GUIDE_WORDS.search(line):
            continue
        key = re.sub(r"\W", "", line)
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return out


def summarize(text, extra_tags=(), extra_keywords=()):
    """원문 텍스트에서 한눈 요약을 뽑는다. 못 찾은 항목은 넣지 않는다(추측 금지)."""
    s = {}
    chars = [int(m.group(1).replace(",", "")) for m in RE_CHARS.finditer(text)]
    chars = [n for n in chars if 300 <= n <= 5000]
    if chars:
        s["chars"] = "%s자 이상" % format(max(chars), ",")
    photos = []
    for m in RE_PHOTOS.finditer(text):
        n = int(m.group(1) or m.group(2))
        if 3 <= n <= 40:
            photos.append(n)
    if photos:
        s["photos"] = "%d장 이상" % max(photos)
    m = RE_VIDEO.search(text)
    if m:
        s["video"] = "%s 필수" % ("클립 영상" if "클립" in m.group(1) else "동영상")
    if RE_MAP.search(text):
        s["map"] = "지도(플레이스) 첨부"
    if RE_BANNER.search(text):
        s["banner"] = "공정위 문구·배너(#광고/#협찬) 표기"
    m = RE_RESERVE.search(text)
    if m:
        s["reserve"] = re.sub(r"\s+", " ", m.group(1)).strip()
    tags = []
    for t in list(extra_tags) + RE_HASHTAG.findall(text):
        t = t.strip("#").strip()
        if t and t not in TEMPLATE_TAGS and t not in tags:
            tags.append(t)
    if tags:
        s["hashtags"] = ["#" + t for t in tags[:30]]
    kws = []
    for k in extra_keywords:
        k = k.strip()
        if k and k not in kws:
            kws.append(k)
    for m in RE_KEYWORD_LINE.finditer(text):
        val = m.group(2).strip()
        if "{{" in val:
            continue
        kws.append("%s: %s" % (re.sub(r"\s+", " ", m.group(1)), val))
    if kws:
        s["keywords"] = kws[:8]
    return s


def _strip_html(v):
    return html_to_text(v or "") if "<" in (v or "") else (v or "")


def _popomon(cid, cache_dir):
    key = "guide:popomon:" + cid
    raw = _read_cache(cache_dir, key, GUIDE_CACHE_HOURS)
    if raw is None:
        raw = fetch_text(POPOMON_API, {"contentIdx": cid}, timeout=15, retries=1)
        _write_cache(cache_dir, key, raw)
    cd = ((json.loads(raw).get("data") or {}).get("contentsData")) or {}
    parts = []
    if cd.get("CS_type__text"):
        parts.append("리뷰 채널: %s" % cd["CS_type__text"])
    for label, k in (("제목 키워드", "C_blog_title_keyword"), ("제목 추가 정보", "C_blog_title_add_info"),
                     ("본문 키워드", "C_blog_description_keyword"), ("본문 추가 정보", "C_blog_description_add_info")):
        if (cd.get(k) or "").strip():
            parts.append("%s: %s" % (label, cd[k].strip()))
    body = _strip_html(cd.get("C_keyword"))
    tip = _strip_html(cd.get("C_visit_tip"))
    text = "\n".join(parts + [body, tip])
    tags = RE_HASHTAG.findall((cd.get("C_needed_tag") or "") + " " + (cd.get("C_keyword_tag") or ""))
    kws = [p for p in parts if "키워드" in p]
    # 포포몬 C_keyword 는 업체가 쓴 가이드 본문 그 자체라서 단어 거름 없이 모두 보여 준다
    lines = parts + [l for l in _lines(body + "\n" + tip, need_guide_word=False) if l not in parts]
    return text, tags, kws, lines


def read_guide(url, cache_dir):
    """{ok, source, summary, lines, note} — 원문을 못 읽으면 ok False 와 이유."""
    cid = popomon_id(url)
    try:
        if cid:
            text, tags, kws, lines = _popomon(cid, cache_dir)
            source = "포포몬 원문 데이터"
        else:
            raw = _read_cache(cache_dir, url, GUIDE_CACHE_HOURS)
            if raw is None:
                raw = fetch_text(url, timeout=15, retries=0)
                _write_cache(cache_dir, url, raw)
            text = html_to_text(raw)
            tags, kws = [], []
            lines = _lines(text)
            source = "원문 페이지"
    except (FetchError, ValueError) as e:
        return {"ok": False, "note": "원문을 읽지 못했습니다: %s" % e, "summary": {}, "lines": []}

    summary = summarize(text, tags, kws)
    if not summary and len(lines) < 2:
        return {
            "ok": False,
            "source": source,
            "summary": {},
            "lines": lines,
            "note": "이 플랫폼은 로그인하거나 앱에서만 가이드를 보여 줘서 읽을 수 없습니다. [공고 열기]에서 확인해 주세요.",
        }
    return {"ok": True, "source": source, "summary": summary, "lines": lines[:40], "note": ""}
