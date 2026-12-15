"""공고 업종을 소스와 무관한 7개 묶음으로 정규화한다.

소스마다 업종 표기가 다르다.
- 리뷰콕: food/beauty/living/culture/stay/etc → 한글로 바뀌어 들어옴(맛집/뷰티/생활/문화/여가/숙박/기타)
- 리뷰에브리띵: 맛집/카페/뷰티/여가/생활/여행/기타 …
- 체험모아: Restaurant/Leisure/Beauty/Etc …

'기타'나 빈 값에는 식당·뷰티샵이 자주 섞여 있어서, 이때만 제목으로 업종을 추정한다.
술집(혼술바·포차·이자카야 등)은 소스가 '맛집'으로 주기 때문에, 맛집이어도 제목에
술집 단어가 있으면 '술집'으로 따로 뗀다.
"""

FOOD = "맛집·카페"
BAR = "술집"
BEAUTY = "뷰티"
LEISURE = "여가"
STAY = "숙박·여행"
LIVING = "생활"
ETC = "기타"

GROUPS = [FOOD, BAR, BEAUTY, LEISURE, STAY, LIVING, ETC]

# 제목에 있으면 술집으로 보는 단어('바' 한 글자는 바베큐·바다 등과 겹쳐서 쓰지 않는다)
BAR_WORDS = ("혼술", "술집", "포차", "이자카야", "호프", "주점", "선술집", "펍", "pub",
             "와인바", "칵테일", "위스키", "하이볼", "라운지바", "루프탑바", "바틀샵", "막걸리")

# 소스 업종 원문(소문자) → 묶음
RAW_MAP = {
    "맛집": FOOD, "카페": FOOD, "식품": FOOD, "음식": FOOD, "푸드": FOOD,
    "food": FOOD, "restaurant": FOOD, "cafe": FOOD,
    "뷰티": BEAUTY, "beauty": BEAUTY,
    "여가": LEISURE, "문화": LEISURE, "문화/여가": LEISURE, "culture": LEISURE, "leisure": LEISURE,
    "숙박": STAY, "여행": STAY, "stay": STAY, "travel": STAY, "accommodation": STAY,
    "생활": LIVING, "서비스": LIVING, "유아": LIVING, "반려동물": LIVING, "디지털": LIVING,
    "쇼핑": LIVING, "패션": LIVING, "living": LIVING, "pet": LIVING, "digital": LIVING,
    "shopping": LIVING, "fashion": LIVING, "service": LIVING, "kids": LIVING,
    "기타": ETC, "etc": ETC, "": ETC,
}

# 사용자가 쓰는 말 → 묶음 (config.json·CLI·웹에서 받는 값)
ALIASES = dict(RAW_MAP)
ALIASES.update({
    "맛집·카페": FOOD, "맛집카페": FOOD, "맛집/카페": FOOD, "식당": FOOD,
    "숙박·여행": STAY, "숙박/여행": STAY,
    "술집": BAR, "바": BAR, "혼술바": BAR, "포차": BAR, "주점": BAR, "이자카야": BAR,
    "bar": BAR, "pub": BAR,
})

# 제목 추정용 단어. 위에서부터 먼저 걸리는 묶음을 쓴다
# (키즈카페·보드게임카페가 맛집으로 잡히지 않도록 여가를 먼저 본다).
TITLE_HINTS = [
    (BAR, BAR_WORDS),
    (LEISURE, ("키즈카페", "보드게임", "만화카페", "방탈출", "타로", "사주", "신점", "철학관", "점집",
               "사진관", "스튜디오", "공방", "클래스", "볼링", "당구", "노래방", "코인노래",
               "필라테스", "요가", "헬스", "클라이밍", "레이저태그", "아레나", "vr", "pc방")),
    (BEAUTY, ("네일", "헤어", "미용", "피부", "에스테틱", "왁싱", "속눈썹", "눈썹", "메이크업",
              "마사지", "두피", "스킨케어", "뷰티", "살롱")),
    (STAY, ("펜션", "호텔", "모텔", "리조트", "게스트하우스", "글램핑", "캠핑장", "풀빌라")),
    (FOOD, ("맛집", "식당", "카페", "커피", "베이커리", "제과", "명과", "빵", "디저트", "케이크", "케익",
            "고기", "갈비", "막창", "곱창", "삼겹", "돼지", "소고기", "한우", "국밥", "칼국수", "냉면",
            "국수", "라멘", "스시", "초밥", "횟집", "치킨", "피자", "버거", "파스타", "쭈꾸미", "주꾸미",
            "낙지", "해물", "족발", "보쌈", "분식", "떡볶이", "브런치", "반점", "중식", "양식", "일식", "한식", "정육", "식육",
            "닭갈비", "감자탕", "삼계탕", "순대", "만두", "샤브")),
]


def normalize_group(value):
    """사용자 입력 하나를 묶음 이름으로. 모르는 값이면 빈 문자열."""
    v = str(value or "").strip()
    if not v:
        return ""
    return ALIASES.get(v.lower(), ALIASES.get(v, ""))


def normalize_groups(values):
    """여러 입력(목록 또는 쉼표 문자열)을 중복 없는 묶음 목록으로."""
    if not values:
        return []
    if isinstance(values, str):
        values = values.replace("/", ",").replace("·", ",").split(",") if values not in ALIASES else [values]
    out = []
    for v in values:
        g = normalize_group(v)
        if g and g not in out:
            out.append(g)
    return out


def is_bar(text):
    t = (text or "").lower()
    return any(w in t for w in BAR_WORDS)


def guess_from_title(text):
    t = (text or "").lower()
    for group, words in TITLE_HINTS:
        if any(w in t for w in words):
            return group
    return ""


def group_of(c):
    """공고의 업종 묶음과, 제목으로 추정했는지 여부를 돌려준다."""
    raw = (c.category or "").strip()
    group = RAW_MAP.get(raw.lower(), RAW_MAP.get(raw, ""))
    if group == FOOD and is_bar(c.title):
        return BAR, True
    if group and group != ETC:
        return group, False
    guessed = guess_from_title(c.title)
    if guessed:
        return guessed, True
    return group or ETC, False
