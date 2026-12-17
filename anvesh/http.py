"""One HTTP client for every source: polite rate limits, retries, timeouts and ETag caching."""

import os
import threading
import time
from collections.abc import Callable
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from anvesh import __version__
from anvesh.state import Table, utc_now

from anvesh.config import HttpSettings

# Fixed fact, not a preference: these statuses mean "try again later".
RETRY_STATUSES = {429, 500, 502, 503, 504}


def build_user_agent(contact: str | None = None, project_url: str = HttpSettings().project_url) -> str:
    """Name the project and, if given, a contact address. SEC EDGAR requires the contact."""
    contact = contact or os.environ.get("RADAR_CONTACT", "")
    agent = f"anvesh/{__version__} (+{project_url}"
    if contact:
        agent += f"; {contact}"
    return agent + ")"


def _retry_after_seconds(response: httpx.Response, cap: float) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            seconds = (parsedate_to_datetime(value) - utc_now()).total_seconds()
        except (TypeError, ValueError):
            return None
    return max(0.0, min(seconds, cap))


class Http:
    def __init__(
        self,
        cache: Table | None = None,
        client: httpx.Client | None = None,
        user_agent: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        settings: HttpSettings | None = None,
    ):
        self.settings = settings or HttpSettings()
        self.cache = cache  # state table holding ETag / Last-Modified per URL
        self.client = client or httpx.Client(timeout=self.settings.timeout_seconds, follow_redirects=True)
        self.client.headers["User-Agent"] = user_agent or build_user_agent(
            self.settings.contact, self.settings.project_url
        )
        self.sleep = sleep
        self.clock = clock
        self._last_request: dict[str, float] = {}
        self._host_locks: dict[str, threading.Lock] = {}
        self._locks_lock = threading.Lock()
        self._local = threading.local()  # .throttled: this thread's last request ended on 429 (after retries)

    @property
    def throttled(self) -> bool:
        """True if a request made by THIS thread ended on 429 since reset_throttled() (board watch backs off)."""
        return getattr(self._local, "throttled", False)

    def reset_throttled(self) -> None:
        self._local.throttled = False

    def _note(self, response: httpx.Response) -> httpx.Response:
        if response.status_code == 429:
            self._local.throttled = True
        return response

    def _wait_for_host(self, url: str) -> None:
        """Keep the politeness gap per host. Safe from several threads: two threads asking the same host
        take turns (the gap still holds); threads on different hosts never wait for each other."""
        host = urlsplit(url).netloc
        with self._locks_lock:
            lock = self._host_locks.setdefault(host, threading.Lock())
        with lock:
            last = self._last_request.get(host)
            if last is not None:
                gap = self.settings.host_gaps.get(host, self.settings.min_interval_per_host_seconds)
                wait = gap - (self.clock() - last)
                if wait > 0:
                    self.sleep(wait)
            self._last_request[host] = self.clock()

    def get(
        self,
        url: str,
        params: dict | None = None,
        headers: dict | None = None,
        conditional: bool = False,
        retries: int | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        """GET a URL. With conditional=True, a 304 response means "unchanged since last run".

        Retries timeouts, connection errors, 429 and 5xx. Raises httpx.HTTPError only if
        every attempt failed to get any response at all.
        """
        headers = dict(headers or {})
        cache_key = str(httpx.URL(url, params=params))
        if conditional and self.cache is not None and (saved := self.cache.get(cache_key)):
            if saved.get("etag"):
                headers["If-None-Match"] = saved["etag"]
            if saved.get("last_modified"):
                headers["If-Modified-Since"] = saved["last_modified"]

        retries = self.settings.retries if retries is None else retries  # 0 for guesses that may not exist
        extra = {"timeout": timeout} if timeout is not None else {}
        backoff = self.settings.backoff_seconds
        for attempt in range(retries + 1):
            self._wait_for_host(url)
            try:
                response = self.client.get(url, params=params, headers=headers, **extra)
            except httpx.TransportError:
                if attempt == retries:
                    raise
                self.sleep(backoff[attempt])
                continue
            if response.status_code in RETRY_STATUSES and attempt < retries:
                retry_after = _retry_after_seconds(response, self.settings.max_retry_after_seconds)
                self.sleep(retry_after if retry_after is not None else backoff[attempt])
                continue
            break

        if conditional and self.cache is not None and response.status_code == 200:
            etag = response.headers.get("ETag")
            last_modified = response.headers.get("Last-Modified")
            if etag or last_modified:
                self.cache.upsert(cache_key, {"etag": etag, "last_modified": last_modified})
        return self._note(response)

    def post_json(self, url: str, body: dict, retries: int | None = None,
                  timeout: float | None = None) -> httpx.Response:
        """POST a JSON body (a search endpoint that only answers POST, e.g. Workday). Same politeness gap and
        retries as get(); raises httpx.HTTPError only if every attempt failed to get any response."""
        retries = self.settings.retries if retries is None else retries
        extra = {"timeout": timeout} if timeout is not None else {}
        backoff = self.settings.backoff_seconds
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        for attempt in range(retries + 1):
            self._wait_for_host(url)
            try:
                response = self.client.post(url, json=body, headers=headers, **extra)
            except httpx.TransportError:
                if attempt == retries:
                    raise
                self.sleep(backoff[attempt])
                continue
            if response.status_code in RETRY_STATUSES and attempt < retries:
                retry_after = _retry_after_seconds(response, self.settings.max_retry_after_seconds)
                self.sleep(retry_after if retry_after is not None else backoff[attempt])
                continue
            return self._note(response)
        return self._note(response)
