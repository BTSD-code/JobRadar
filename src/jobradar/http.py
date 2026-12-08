"""Small, polite HTTP helper: identifies itself, times out, retries gently."""

from __future__ import annotations

import gzip
import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

log = logging.getLogger("jobradar.http")

USER_AGENT = "JobRadar/0.1 (personal job digest; low volume)"


def get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 30,
             retries: int = 2, backoff: float = 5.0) -> Any:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    req_headers.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (404, 401, 403):
                raise
            if exc.code == 429 or exc.code >= 500:
                wait = backoff * (attempt + 1)
                log.warning("%s on %s, waiting %.0fs", exc.code, url, wait)
                time.sleep(wait)
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            time.sleep(backoff * (attempt + 1))
    assert last is not None
    raise last


def get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 60,
             retries: int = 2, backoff: float = 5.0) -> str:
    """Like get_json, for XML feeds and HTML pages."""
    req_headers = {"User-Agent": USER_AGENT}
    req_headers.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                body = resp.read()
                if body[:2] == b"\x1f\x8b":        # gzipped sitemap (.xml.gz)
                    body = gzip.decompress(body)
                return body.decode(charset, errors="replace")
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 429 or exc.code >= 500:
                time.sleep(backoff * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            time.sleep(backoff * (attempt + 1))
    assert last is not None
    raise last


class Session:
    """Keeps cookies between requests, for sites whose search is a form post
    followed by result pages (tefl.com)."""

    def __init__(self, timeout: int = 60):
        import http.cookiejar
        self.timeout = timeout
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def text(self, url: str, data: dict[str, str] | None = None) -> str:
        import urllib.parse
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
        with self.opener.open(req, timeout=self.timeout) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.read().decode(charset, errors="replace")


def post_json(url: str, body: Any, headers: dict[str, str] | None = None, timeout: int = 60,
              retries: int = 2, backoff: float = 10.0) -> Any:
    """POST a JSON body, return the JSON answer (EURES search)."""
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json",
                   "Content-Type": "application/json"}
    req_headers.update(headers or {})
    data = json.dumps(body).encode()
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code == 429 or exc.code >= 500:
                time.sleep(backoff * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
            time.sleep(backoff * (attempt + 1))
    assert last is not None
    raise last
