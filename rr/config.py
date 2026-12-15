"""설정 파일(config.json)·프리셋과 CLI 인자를 하나의 질의(Query)로 합친다."""

import json
import os
from dataclasses import dataclass, field

from .category import GROUPS, normalize_groups
from .model import (
    CHANNEL_CODE,
    TYPE_CODE,
    TYPE_FROM_KO,
    parse_desired_weekdays,
    split_region,
)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(HERE, "config.json")

TYPE_ALIASES = {
    "vst": "VST", "visit": "VST", "방문": "VST", "방문형": "VST",
    "shp": "SHP", "shipping": "SHP", "배송": "SHP", "배송형": "SHP",
    "prs": "PRS", "purchase": "PRS", "구매": "PRS", "구매형": "PRS", "구매평": "PRS",
    "rpt": "RPT", "press": "RPT", "기자단": "RPT", "기자": "RPT",
}
CHANNEL_ALIASES = {
    "bp": "BP", "blog": "BP", "블로그": "BP", "네이버블로그": "BP", "네이버 블로그": "BP",
    "ip": "IP", "insta": "IP", "instagram": "IP", "인스타": "IP", "인스타그램": "IP",
    "": None, "all": None, "전체": None,
}

DEFAULTS = {
    "sources": ["revieweverything", "reviewkok"],
    "top": 20,
    "format": "md",
    "max_pages": 0,  # 0 = 마지막 페이지까지 전부
    "cache_ttl_hours": 12,
    "cheheum_pages": 2,
    "cheheum_min_interval_sec": 120,
    "check_limit": 12,
    "schedule_cache_hours": 24,
    "exclude": ["배송형", "기자단", "구매평"],
}


@dataclass
class Query:
    label: str = ""
    preset: str = ""
    region_text: str = ""
    depth1: str = ""
    depth2: str = ""
    type_code: str = ""
    channel_code: str = ""
    blog_only: bool = False
    deadline: int = None
    max_comp: float = None
    keywords: list = field(default_factory=list)
    require_keywords: list = field(default_factory=list)
    exclude: list = field(default_factory=list)
    categories: list = field(default_factory=list)  # 업종 묶음(rr.category.GROUPS). 비면 전체
    search_text: str = ""
    near: tuple = None
    radius_km: float = None
    weekdays: set = field(default_factory=set)
    sources: list = field(default_factory=list)
    top: int = 20
    max_pages: int = 0  # 0 = 마지막 페이지까지 전부
    include_cheheum: bool = False
    cheheum_pages: int = 2
    cheheum_force: bool = False
    cheheum_min_interval: int = 120
    check_schedule: bool = False
    check_limit: int = 12
    schedule_cache_hours: float = 24
    format: str = "md"
    out: str = ""
    sort: str = "score"
    min_score: float = None
    cache_dir: str = ""
    cache_ttl_hours: float = 12
    no_cache: bool = False
    verbose: bool = False

    @property
    def type_ko(self):
        return TYPE_CODE.get(self.type_code, "")

    def describe(self):
        bits = []
        if self.label:
            bits.append(self.label)
        if self.region_text:
            bits.append("지역 " + self.region_text)
        if self.type_ko:
            bits.append(self.type_ko)
        if self.categories:
            bits.append("업종 " + ", ".join(self.categories))
        if self.channel_code:
            bits.append("채널 " + CHANNEL_CODE.get(self.channel_code, self.channel_code))
        if self.deadline:
            bits.append("마감 %d일 이내" % self.deadline)
        if self.max_comp:
            bits.append("경쟁률 %.1f 이하" % self.max_comp)
        if self.weekdays:
            from .model import weekdays_label

            bits.append("희망 요일 " + weekdays_label(self.weekdays))
        if self.near and self.radius_km:
            bits.append("반경 %.1fkm" % self.radius_km)
        return " · ".join(bits)


def normalize_type(value):
    if not value:
        return ""
    v = str(value).strip()
    if v in TYPE_CODE:
        return v
    if v in TYPE_FROM_KO:
        return TYPE_FROM_KO[v]
    return TYPE_ALIASES.get(v.lower(), TYPE_ALIASES.get(v, ""))


def normalize_channel(value):
    if value is None:
        return None
    v = str(value).strip()
    if v in CHANNEL_CODE:
        return v
    key = v.lower()
    if key in CHANNEL_ALIASES:
        return CHANNEL_ALIASES[key]
    return key.upper() if key in ("bp", "ip") else None


def load_config(path=None):
    path = path or DEFAULT_CONFIG_PATH
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        cfg = {}
    except ValueError as e:
        raise SystemExit("config.json 형식 오류: %s" % e)
    cfg.setdefault("defaults", {})
    cfg.setdefault("presets", {})
    return cfg


def _split_list(value):
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        out = []
        for v in value:
            out.extend(_split_list(v))
        return out
    return [x.strip() for x in str(value).replace("/", ",").split(",") if x.strip()]


def _apply_preset(query, preset):
    if not preset:
        return query
    query.label = preset.get("label") or query.label
    if preset.get("region"):
        query.region_text = preset["region"]
    if preset.get("type"):
        query.type_code = normalize_type(preset["type"]) or query.type_code
    if preset.get("channel"):
        query.channel_code = normalize_channel(preset["channel"])
    if preset.get("deadline") is not None:
        query.deadline = int(preset["deadline"])
    if preset.get("max_comp") is not None:
        query.max_comp = float(preset["max_comp"])
    if preset.get("keywords"):
        query.keywords = _split_list(preset["keywords"])
    if preset.get("require"):
        query.require_keywords = _split_list(preset["require"])
    if preset.get("exclude") is not None:
        query.exclude = _split_list(preset["exclude"])
    if preset.get("categories"):
        query.categories = normalize_groups(preset["categories"])
    if preset.get("weekdays"):
        query.weekdays = parse_desired_weekdays(preset["weekdays"])
    if preset.get("check_schedule"):
        query.check_schedule = True
        query.weekdays = query.weekdays or parse_desired_weekdays("토,일")
    if preset.get("near"):
        near = preset["near"]
        if isinstance(near, dict):
            query.near = (float(near["lat"]), float(near["lng"]))
        elif isinstance(near, (list, tuple)) and len(near) == 2:
            query.near = (float(near[0]), float(near[1]))
        query.radius_km = float(preset.get("radius_km") or 3.0)
    if preset.get("sources"):
        query.sources = [str(s) for s in _split_list(preset["sources"])]
    if preset.get("cheheum"):
        query.include_cheheum = True
    if preset.get("top") is not None:
        query.top = int(preset["top"])
    if preset.get("max_pages") is not None:
        query.max_pages = int(preset["max_pages"])
    if preset.get("sort"):
        query.sort = preset["sort"]
    return query


def build_query(args, cfg):
    """CLI args(namespace) + config → Query. 우선순위: 기본값 < 프리셋 < CLI."""
    defaults = dict(DEFAULTS)
    defaults.update({k: v for k, v in (cfg.get("defaults") or {}).items() if v is not None})

    q = Query()
    q.max_pages = int(defaults.get("max_pages", 0))
    q.top = int(defaults.get("top", 20))
    q.format = defaults.get("format", "md")
    q.cache_ttl_hours = float(defaults.get("cache_ttl_hours", 12))
    q.cheheum_pages = int(defaults.get("cheheum_pages", 2))
    q.cheheum_min_interval = int(defaults.get("cheheum_min_interval_sec", 120))
    q.check_limit = int(defaults.get("check_limit", 12))
    q.schedule_cache_hours = float(defaults.get("schedule_cache_hours", 24))
    q.exclude = _split_list(defaults.get("exclude") or [])
    q.sources = [str(s) for s in _split_list(defaults.get("sources") or ["revieweverything"])]

    preset_name = getattr(args, "preset", None)
    if preset_name:
        preset = (cfg.get("presets") or {}).get(preset_name)
        if preset is None:
            raise SystemExit(
                "프리셋 '%s' 없음. 사용 가능: %s"
                % (preset_name, ", ".join(sorted((cfg.get("presets") or {}).keys())))
            )
        q.preset = preset_name
        _apply_preset(q, preset)

    # ---- CLI 덮어쓰기
    if getattr(args, "region", None):
        q.region_text = args.region
    if getattr(args, "type", None):
        q.type_code = normalize_type(args.type)
    if getattr(args, "channel", None) is not None:
        q.channel_code = normalize_channel(args.channel)
    if getattr(args, "deadline", None) is not None:
        q.deadline = int(args.deadline)
    if getattr(args, "max_comp", None) is not None:
        q.max_comp = float(args.max_comp)
    if getattr(args, "keyword", None):
        q.keywords = _split_list(args.keyword)
    if getattr(args, "require_keyword", None):
        q.require_keywords = _split_list(args.require_keyword)
    if getattr(args, "search", None):
        q.search_text = args.search
    if getattr(args, "exclude", None):
        q.exclude = q.exclude + _split_list(args.exclude)
    if getattr(args, "category", None):
        q.categories = normalize_groups(args.category)
        if not q.categories:
            raise SystemExit("업종 '%s' 을(를) 알 수 없음. 사용 가능: %s" % (args.category, ", ".join(GROUPS)))
    if getattr(args, "weekdays", None):
        q.weekdays = parse_desired_weekdays(args.weekdays)
        q.check_schedule = True
    if getattr(args, "near", None):
        lat, lng = [float(x) for x in args.near.split(",")]
        q.near = (lat, lng)
        q.radius_km = float(args.radius or 3.0)
    if getattr(args, "radius", None) is not None and q.near:
        q.radius_km = float(args.radius)
    if getattr(args, "sources", None):
        q.sources = [str(s) for s in _split_list(args.sources)]
    if getattr(args, "top", None) is not None:
        q.top = int(args.top)
    if getattr(args, "max_pages", None) is not None:
        q.max_pages = int(args.max_pages)
    if getattr(args, "include_cheheum", False):
        q.include_cheheum = True
    if getattr(args, "no_cheheum", False):
        q.include_cheheum = False
    if getattr(args, "cheheum_pages", None) is not None:
        q.cheheum_pages = int(args.cheheum_pages)
    if getattr(args, "cheheum_force", False):
        q.cheheum_force = True
    if getattr(args, "check_schedule", False):
        q.check_schedule = True
    if getattr(args, "check_limit", None) is not None:
        q.check_limit = int(args.check_limit)
    if getattr(args, "format", None):
        q.format = args.format
    if getattr(args, "out", None) is not None:
        q.out = args.out
    if getattr(args, "sort", None):
        q.sort = args.sort
    if getattr(args, "min_score", None) is not None:
        q.min_score = float(args.min_score)
    if getattr(args, "cache_dir", None):
        q.cache_dir = args.cache_dir
    if getattr(args, "cache_ttl", None) is not None:
        q.cache_ttl_hours = float(args.cache_ttl)
    if getattr(args, "no_cache", False):
        q.no_cache = True
        q.cache_ttl_hours = 0.0
    if getattr(args, "verbose", False):
        q.verbose = True

    if not q.cache_dir:
        q.cache_dir = os.path.join(HERE, ".cache")

    # 지역 분해
    q.depth1, q.depth2 = split_region(q.region_text)
    q.depth1 = q.depth1 or ""
    q.depth2 = q.depth2 or ""

    q.blog_only = q.channel_code == "BP"

    # 체험모아 포함 여부에 따른 소스 정리
    sources = []
    for s in q.sources:
        from .sources import normalize_source_name

        n = normalize_source_name(s)
        if n not in sources:
            sources.append(n)
    if q.include_cheheum and "cheheum" not in sources:
        sources.append("cheheum")
    if not q.include_cheheum:
        sources = [s for s in sources if s != "cheheum"]
    q.sources = sources
    if not q.label:
        q.label = q.region_text or "전체"
    return q
