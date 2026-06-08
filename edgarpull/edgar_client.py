"""A polite HTTP client for SEC EDGAR.

SEC asks automated clients to (a) send a descriptive User-Agent with a contact
email and (b) stay under ~10 requests/second. This client enforces both, adds
exponential-backoff retries for transient failures, and caches GET responses on
disk so re-runs and tests don't hammer EDGAR.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Optional

import requests

from .config import CONFIG, Config

log = logging.getLogger("edgarpull.client")


class RateLimiter:
    """Simple thread-safe minimum-interval limiter."""

    def __init__(self, max_per_second: float):
        self._min_interval = 1.0 / max_per_second if max_per_second > 0 else 0.0
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            sleep_for = self._min_interval - (now - self._last)
            if sleep_for > 0:
                time.sleep(sleep_for)
            self._last = time.monotonic()


class EdgarClient:
    def __init__(self, config: Config = CONFIG, cache: bool = True):
        self.cfg = config
        self.cache = cache
        self.limiter = RateLimiter(config.max_requests_per_second)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": config.user_agent,
                "Accept-Encoding": "gzip, deflate",
            }
        )

    # -- low level --------------------------------------------------------
    def _cache_path(self, url: str) -> Path:
        import hashlib

        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        return self.cfg.raw_dir / "http_cache" / f"{digest}.bin"

    def get(self, url: str, use_cache: Optional[bool] = None) -> bytes:
        """GET a URL, returning the raw body as bytes. Cached on disk."""
        use_cache = self.cache if use_cache is None else use_cache
        cache_path = self._cache_path(url)
        if use_cache and cache_path.exists():
            return cache_path.read_bytes()

        self.cfg.validate_user_agent()
        body = self._get_with_retries(url)

        if use_cache:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(body)
        return body

    def _get_with_retries(self, url: str) -> bytes:
        last_err: Optional[Exception] = None
        for attempt in range(self.cfg.max_retries):
            self.limiter.wait()
            try:
                resp = self.session.get(url, timeout=self.cfg.request_timeout)
                if resp.status_code == 200:
                    return resp.content
                # 403 from SEC almost always means a bad/blocked User-Agent.
                if resp.status_code == 403:
                    raise PermissionError(
                        f"403 from {url}. Check EDGAR_USER_AGENT (a real contact "
                        f"email is required) and that the host is reachable."
                    )
                # 429/5xx are transient -> back off and retry.
                if resp.status_code in (429, 500, 502, 503, 504):
                    last_err = RuntimeError(f"HTTP {resp.status_code} from {url}")
                    self._backoff(attempt, resp)
                    continue
                resp.raise_for_status()
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_err = exc
                self._backoff(attempt)
        raise RuntimeError(f"GET failed after {self.cfg.max_retries} attempts: {url}") from last_err

    def _backoff(self, attempt: int, resp: Optional[requests.Response] = None) -> None:
        # Honour Retry-After when present, else exponential backoff.
        delay = 2.0 ** attempt
        if resp is not None:
            retry_after = resp.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                delay = max(delay, float(retry_after))
        log.warning("backing off %.1fs (attempt %d)", delay, attempt + 1)
        time.sleep(delay)

    # -- convenience ------------------------------------------------------
    def get_text(self, url: str, use_cache: Optional[bool] = None) -> str:
        return self.get(url, use_cache=use_cache).decode("utf-8", errors="replace")

    def get_json(self, url: str, use_cache: Optional[bool] = None):
        import json

        return json.loads(self.get(url, use_cache=use_cache))
