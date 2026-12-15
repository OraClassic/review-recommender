"""표준 라이브러리만 쓰는 HTTP 헬퍼.

- 사람 브라우저와 같은 User-Agent / Accept 헤더
- gzip 응답 해제
- 5xx·네트워크 오류는 지수 백오프로 재시도
- 429 는 Retry-After 를 읽어 짧으면 기다렸다 재시도, 길면 RateLimited 로 넘겨
  호출한 수집기가 그 소스만 건너뛰고 나머지를 계속하게 한다.
"""

import gzip
import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
    "Accept-Encoding": "gzip",
}


class FetchError(Exception):
    """재시도 후에도 실패한 요청."""

    def __init__(self, message, status=None, url=None, body=b""):
        super().__init__(message)
        self.status = status
        self.url = url
        self.body = body


class RateLimited(FetchError):
    """429. retry_after 초 동안 기다려야 한다."""

    def __init__(self, message, retry_after=None, url=None, body=b""):
        super().__init__(message, status=429, url=url, body=body)
        self.retry_after = retry_after


def build_url(url, params=None):
    if not params:
        return url
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    if not clean:
        return url
    qs = urllib.parse.urlencode(clean, doseq=True, safe=",")
    return url + ("&" if "?" in url else "?") + qs


def _retry_after_seconds(headers, default=None):
    if not headers:
        return default
    raw = headers.get("Retry-After")
    if not raw:
        return default
    try:
        return float(str(raw).strip())
    except (TypeError, ValueError):
        return default


def fetch(
    url,
    params=None,
    timeout=40,
    retries=2,
    headers=None,
    max_retry_after_wait=20.0,
    sleep=time.sleep,
):
    """GET 요청. (status, bytes) 를 돌려주고 실패하면 예외."""
    full = build_url(url, params)
    hdrs = dict(DEFAULT_HEADERS)
    if headers:
        hdrs.update(headers)
    last_err = None
    attempt = 0
    while attempt <= retries:
        attempt += 1
        req = urllib.request.Request(full, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in enc:
                    try:
                        data = gzip.decompress(data)
                    except OSError:
                        pass
                return resp.status, data
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:  # noqa: BLE001
                pass
            if e.code == 429:
                wait = _retry_after_seconds(e.headers)
                if wait is not None and wait <= max_retry_after_wait and attempt <= retries:
                    sleep(wait + 0.5)
                    continue
                raise RateLimited(
                    "429 요청이 너무 많습니다 (Retry-After=%s)" % (wait,),
                    retry_after=wait,
                    url=full,
                    body=body,
                )
            if e.code in (500, 502, 503, 504) and attempt <= retries:
                last_err = FetchError("HTTP %s" % e.code, e.code, full, body)
                sleep(min(8.0, 1.5 * (2 ** (attempt - 1))))
                continue
            raise FetchError("HTTP %s %s" % (e.code, full), e.code, full, body)
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            last_err = FetchError("연결 실패 %s (%s)" % (full, e), None, full)
            if attempt <= retries:
                sleep(min(8.0, 1.5 * (2 ** (attempt - 1))))
                continue
            raise last_err
    raise last_err or FetchError("알 수 없는 실패 %s" % full)


def fetch_json(url, params=None, **kw):
    status, data = fetch(url, params, **kw)
    try:
        return json.loads(data.decode("utf-8", "replace"))
    except ValueError as e:
        raise FetchError("JSON 아님 (HTTP %s)" % status, status, build_url(url, params), data) from e


def fetch_text(url, params=None, **kw):
    status, data = fetch(url, params, **kw)
    charset = "utf-8"
    head = data[:2048].decode("ascii", "ignore").lower()
    if "charset=euc-kr" in head or "charset=euc_kr" in head:
        charset = "euc-kr"
    return data.decode(charset, "replace")
