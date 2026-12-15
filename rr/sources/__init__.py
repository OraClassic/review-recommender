"""수집기 모음.

각 수집기는 `collect(query, ctx)` 를 제공하고 `(campaigns, stats)` 를 돌려준다.
실패해도 예외를 밖으로 던지지 않고 stats["errors"] 에 남겨 나머지 소스로 계속한다.
"""

from . import revieweverything, reviewkok, cheheum  # noqa: F401

COLLECTORS = {
    "revieweverything": revieweverything.collect,
    "reviewkok": reviewkok.collect,
    "cheheum": cheheum.collect,
}
ALIASES = {
    "re": "revieweverything",
    "review-everything": "revieweverything",
    "리뷰에브리띵": "revieweverything",
    "rk": "reviewkok",
    "리뷰콕": "reviewkok",
    "ch": "cheheum",
    "체험모아": "cheheum",
}


def normalize_source_name(name):
    n = str(name).strip().lower()
    return ALIASES.get(n, ALIASES.get(str(name).strip(), n))
