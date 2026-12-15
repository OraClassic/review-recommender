"""공고 데이터 모델과 공통 정규화 유틸."""

import html
import re
import urllib.parse
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# 유형 코드 <-> 한글
TYPE_CODE = {"VST": "방문형", "SHP": "배송형", "PRS": "구매형", "RPT": "기자단"}
TYPE_FROM_KO = {v: k for k, v in TYPE_CODE.items()}

# 채널 코드 <-> 한글/표기
CHANNEL_CODE = {"BP": "블로그", "IP": "인스타그램"}
BLOG_MARKS = {"bp", "blog", "post_naver", "블로그", "네이버블로그"}

SI_DO = [
    "서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종",
    "경기", "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
]

WEEKDAY_KO = ["월", "화", "수", "목", "금", "토", "일"]
WD_INDEX = {ch: i for i, ch in enumerate(WEEKDAY_KO)}


# ---------------------------------------------------------------- 시간/날짜
def now_kst():
    return datetime.now(KST)


def today_kst():
    return now_kst().date()


def parse_iso_to_kst_date(value):
    """ISO 8601 문자열을 KST 날짜로. Z/오프셋 없으면 KST 로 본다."""
    if not value:
        return None
    txt = str(value).strip()
    if not txt:
        return None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", txt):
        y, m, d = (int(x) for x in txt.split("-"))
        return date(y, m, d)
    t = txt.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(t)
    except ValueError:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", txt)
        if m:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST).date()


def days_left(deadline, today=None):
    if deadline is None:
        return None
    return (deadline - (today or today_kst())).days


# ---------------------------------------------------------------- 지역
def split_region(text):
    """'서울 노원구' -> ('서울', '노원구'). 못 나누면 (None, 원문)."""
    if not text:
        return (None, "")
    txt = text.strip()
    parts = txt.split()
    if parts and parts[0] in SI_DO:
        return (parts[0], " ".join(parts[1:]).strip())
    # '서울시 노원구' 같은 표기 보정
    for sido in SI_DO:
        if txt.startswith(sido):
            rest = txt[len(sido):].strip()
            return (sido, rest)
    return (None, txt)


def _region_needle(token):
    """'노원구' -> ['노원구', '노원'] 처럼 접미사 뗀 형태도 허용."""
    t = token.strip()
    out = [t]
    for suf in ("특별시", "광역시", "특별자치시", "특별자치도", "시", "군", "구", "동"):
        if len(t) > len(suf) + 1 and t.endswith(suf):
            out.append(t[: -len(suf)].strip())
    return [x for x in out if x]


def region_matches(campaign_region, campaign_address, want_depth1=None, want_depth2=None):
    text = "%s %s" % (campaign_region or "", campaign_address or "")
    text = text.replace("·", " ")
    low = text.lower()
    if want_depth1:
        if not any(n in text or n in low for n in _region_needle(want_depth1)):
            return False
    if want_depth2:
        return any(n in text or n in low for n in _region_needle(want_depth2))
    return True


# ---------------------------------------------------------------- URL
TRACKING_KEYS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "from", "ref", "referer", "gclid", "fbclid", "naver",
}
LOCALE_SEGMENTS = {"ko-kr", "ko", "kr", "en", "en-us", "ja", "zh"}


def canonical_url(url):
    """중복 판정용 URL 정규화: 호스트 소문자·www 제거, 추적 파라미터·로케일 제거."""
    if not url:
        return ""
    raw = str(url).strip()
    if not raw:
        return ""
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw.lstrip("/")
    try:
        p = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw.lower()
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/{2,}", "/", p.path or "/")
    segs = [s for s in path.split("/") if s]
    if len(segs) > 1 and segs[0].lower() in LOCALE_SEGMENTS and not segs[0].isdigit():
        segs = segs[1:]
    # 포포몬은 같은 공고를 /campaign/ID(리뷰콕)와 /next/campaign/ID(리뷰에브리띵) 두 주소로 준다
    if host == "popomon.com" and len(segs) == 3 and segs[0] == "next" and segs[1] == "campaign":
        segs = segs[1:]
    # 끝의 의미 없는 세그먼트(예: view, detail)는 유지, 대소문자는 그대로 두되 id 는 살린다
    path = "/" + "/".join(segs)
    if path != "/":
        path = path.rstrip("/")
    q = urllib.parse.parse_qsl(p.query, keep_blank_values=False)
    q = [(k, v) for k, v in q if k.lower() not in TRACKING_KEYS and not k.lower().startswith("utm_")]
    q.sort()
    query = urllib.parse.urlencode(q)
    return "%s%s%s" % (host, path, ("?" + query) if query else "")


def haversine_km(lat1, lng1, lat2, lng2):
    import math

    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, a ** 0.5))


# ---------------------------------------------------------------- 요일
def parse_weekdays(text):
    """'월~목', '금,토', '주말', '평일', '매일' 같은 표기에서 요일 집합(0=월)을 뽑는다."""
    if not text:
        return set()
    t = str(text)
    found = set()
    for m in re.finditer(r"([월화수목금토일])\s*[~∼\-–—]\s*([월화수목금토일])", t):
        a, b = WD_INDEX[m.group(1)], WD_INDEX[m.group(2)]
        if a <= b:
            found.update(range(a, b + 1))
        else:
            found.update(list(range(a, 7)) + list(range(0, b + 1)))
    t2 = re.sub(r"([월화수목금토일])\s*[~∼\-–—]\s*([월화수목금토일])", " ", t)
    if "주말" in t2:
        found.update({5, 6})
    if "평일" in t2:
        found.update({0, 1, 2, 3, 4})
    if "매일" in t2 or "연중무휴" in t2:
        found.update(range(7))
    for ch in t2:
        if ch in WD_INDEX:
            found.add(WD_INDEX[ch])
    return found


def parse_desired_weekdays(text):
    if not text:
        return set()
    if isinstance(text, (list, tuple, set)):
        text = ",".join(str(x) for x in text)
    return parse_weekdays(text)


def weekdays_label(days):
    if not days:
        return ""
    ds = sorted(set(days))
    if ds == list(range(7)):
        return "매일"
    if ds == [0, 1, 2, 3, 4]:
        return "평일(월~금)"
    if ds == [5, 6]:
        return "주말(토,일)"
    return ",".join(WEEKDAY_KO[i] for i in ds)


# ---------------------------------------------------------------- 모델
@dataclass
class Campaign:
    source: str
    platform: str
    title: str
    url: str = ""
    platform_key: str = ""
    campaign_id: str = ""
    type: str = ""              # 한글 유형 (방문형/배송형/구매형/기자단)
    channel: str = ""           # 채널 원문 표기
    category: str = ""
    region: str = ""
    address: str = ""
    deadline: date = None       # KST 기준 마감일, None 이면 상시
    recruit: int = None
    applicants: int = None
    reward: str = ""
    reward_value: int = None
    tags: str = ""
    lat: float = None
    lng: float = None
    first_seen: str = ""
    image: str = ""             # 공고 대표 사진(플랫폼이 올린 업체 사진) URL
    extra: dict = field(default_factory=dict)

    # 채워지는 값
    key: str = ""
    days_left: int = None
    comp_ratio: float = None
    distance_km: float = None
    score: float = 0.0
    score_detail: dict = field(default_factory=dict)
    schedule: dict = None
    excluded_reason: str = ""
    cat_group: str = ""         # rr.category 묶음(맛집·카페/뷰티/여가/숙박·여행/생활/기타)
    cat_guessed: bool = False   # 원문 업종이 '기타'라 제목으로 추정했는지

    def __post_init__(self):
        if not self.key:
            self.key = canonical_url(self.url) or "%s:%s" % (
                (self.platform_key or self.platform or self.source).lower(),
                self.campaign_id,
            )
        if self.campaign_id is None:
            self.campaign_id = ""

    # --- 계산값
    def compute_basics(self, today=None):
        self.days_left = days_left(self.deadline, today)
        if self.recruit and self.applicants is not None:
            self.comp_ratio = round(self.applicants / float(self.recruit), 2)
        elif self.recruit:
            self.comp_ratio = 0.0
        else:
            self.comp_ratio = None

    @property
    def is_always_open(self):
        return self.deadline is None

    @property
    def deadline_label(self):
        if self.deadline is None:
            return "상시모집"
        d = self.days_left if self.days_left is not None else days_left(self.deadline)
        if d is None:
            return self.deadline.isoformat()
        if d < 0:
            return "마감(%s)" % self.deadline.isoformat()
        if d == 0:
            return "오늘마감"
        return "D-%d (%s)" % (d, self.deadline.strftime("%m/%d"))

    @property
    def comp_label(self):
        if self.comp_ratio is None:
            return "경쟁률 미표기"
        return "%.2f:1 (%s/%s)" % (
            self.comp_ratio,
            "-" if self.applicants is None else self.applicants,
            "-" if not self.recruit else self.recruit,
        )

    def to_dict(self):
        d = asdict(self)
        d["deadline"] = self.deadline.isoformat() if self.deadline else None
        d["deadline_label"] = self.deadline_label
        d["comp_label"] = self.comp_label
        return d


def clean_text(value, limit=None):
    if value is None:
        return ""
    t = html.unescape(str(value))
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if limit and len(t) > limit:
        t = t[: limit - 1] + "…"
    return t


def parse_reward_value(text):
    """혜택 문구에서 금액(원)을 뽑는다. '30만원 상당', '3만 5천원', '35,000원' 등."""
    if not text:
        return None
    t = str(text)
    found = []
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*만\s*(\d+)?\s*천?\s*원", t):
        man = float(m.group(1))
        rest = m.group(2)
        val = man * 10000 + (int(rest) * 1000 if rest else 0)
        found.append(val)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*만\s*(?:원|상당)", t):
        found.append(float(m.group(1)) * 10000)
    for m in re.finditer(r"([\d,]{3,})\s*원", t):
        try:
            found.append(float(m.group(1).replace(",", "")))
        except ValueError:
            pass
    if not found:
        return None
    val = int(max(found))
    if val < 1000 or val > 20000000:
        return None
    return val
