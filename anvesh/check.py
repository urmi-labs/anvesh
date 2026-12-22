"""check-sources: call every source once and report whether it works."""

import calendar
import json
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import feedparser
import httpx

from anvesh.adapters.base import SourceError
from anvesh.adapters.json_api import dig, next_data
from anvesh.config import Source, SourcesConfig
from anvesh.http import Http

FEED_MARKERS = ("<rss", "<feed", "<rdf:RDF")


@dataclass
class Result:
    label: str
    adapter: str
    verdict: str  # OK, WARN, FAIL or SKIP
    http_status: int | None = None
    size_bytes: int = 0
    items: int | None = None
    millis: int = 0
    reason: str = ""
    newest: datetime | None = None  # feeds: publish time of the newest item


def newest_item(text: str) -> datetime | None:
    """Publish (else updated) time of the newest entry in an RSS/Atom feed, UTC; None if no entry is dated."""
    times = []
    for entry in feedparser.parse(text).entries:
        parsed = entry.get("published_parsed") or entry.get("updated_parsed")
        if parsed:
            times.append(datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc))
    return max(times) if times else None


def age_text(then: datetime, now: datetime) -> str:
    """'40m ago', '5h ago', '3d ago' (future times count as 0m)."""
    minutes = max(0, int((now - then).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes}m ago"
    if minutes < 48 * 60:
        return f"{minutes // 60}h ago"
    return f"{minutes // 1440}d ago"


def count_json_items(data) -> int | None:
    """Number of records in a JSON reply: the list itself, or the first list inside a dict."""
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for value in data.values():
            if isinstance(value, list):
                return len(value)
    return None


def judge(source: Source, response: httpx.Response) -> tuple[str, int | None, str]:
    """Decide OK / WARN / FAIL for one reply. Returns (verdict, items, reason)."""
    if response.status_code != 200:
        return "FAIL", None, f"HTTP {response.status_code}"
    if source.adapter in ("rss", "google_news"):
        head = response.text[:2000]
        if not any(marker in head for marker in FEED_MARKERS):
            return "FAIL", None, "not an RSS or Atom feed"
        items = response.text.count("<item") + response.text.count("<entry")
        if items == 0:
            return "WARN", 0, "feed has no items"
        return "OK", items, ""
    if source.format == "next_data":
        try:
            records = dig(next_data(response.text), source.items)
        except SourceError as exc:
            return "FAIL", None, str(exc)
        if not isinstance(records, list):
            return "FAIL", None, f"no list at items path '{source.items}'"
        return ("OK", len(records), "") if records else ("WARN", 0, "page lists no records")
    try:
        data = response.json()
    except (json.JSONDecodeError, ValueError):
        return "FAIL", None, "reply is not JSON"
    items = count_json_items(data)
    if items == 0:
        return "WARN", 0, "JSON has no records"
    return "OK", items, ""


def check_source(source: Source, http: Http, language: str = "en") -> list[Result]:
    missing = [name for name in source.needs if not os.environ.get(name)]
    if missing:
        return [Result(source.name, source.adapter, "SKIP", reason=f"needs {', '.join(missing)}")]
    if source.adapter == "email_alerts":
        return [check_email_source(source)]
    results = []
    for label, url, params in source.requests(language):
        started = time.monotonic()
        try:
            response = http.get(url, params=params)
        except httpx.HTTPError as exc:
            millis = int((time.monotonic() - started) * 1000)
            results.append(Result(label, source.adapter, "FAIL", millis=millis, reason=type(exc).__name__))
            continue
        millis = int((time.monotonic() - started) * 1000)
        verdict, items, reason = judge(source, response)
        newest = newest_item(response.text) if verdict == "OK" and source.adapter in ("rss", "google_news") else None
        results.append(
            Result(
                label, source.adapter, verdict, response.status_code, len(response.content), items, millis, reason, newest
            )
        )
    return results


def check_email_source(source: Source) -> Result:
    """email_alerts: log in, read the alert emails, report jobs found and 2 samples (titles only, never addresses)."""
    from anvesh.adapters.base import SourceError
    from anvesh.adapters.email_alerts import fetch_alerts
    started = time.monotonic()
    try:
        jobs = fetch_alerts(source)
    except SourceError as exc:
        return Result(source.name, source.adapter, "FAIL", millis=int((time.monotonic() - started) * 1000),
                      reason=str(exc).split(": ", 1)[-1])
    millis = int((time.monotonic() - started) * 1000)
    if not jobs:
        return Result(source.name, source.adapter, "WARN", items=0, millis=millis,
                      reason=f"no jobs in alert emails of the last {source.lookback_hours} h (alerts on? senders right?)")
    samples = "; ".join(f"{j.title} @ {j.company or '?'} ({j.location or 'no location'})" for j in jobs[:2])
    return Result(source.name, source.adapter, "OK", items=len(jobs), millis=millis, reason=f"e.g. {samples}")


def format_result(r: Result, now: datetime | None = None) -> str:
    status = str(r.http_status) if r.http_status else "-"
    size = f"{r.size_bytes / 1024:.0f} KB" if r.size_bytes else "-"
    items = f"{r.items} items" if r.items is not None else "-"
    line = f"{r.verdict:<5} {r.label:<26} {r.adapter:<12} {status:>4} {size:>7} {items:>11} {r.millis:>6} ms"
    notes = [r.reason] if r.reason else []
    if r.newest is not None:
        notes.append(f"newest {age_text(r.newest, now or datetime.now(timezone.utc))}")
    return f"{line}  {'; '.join(notes)}" if notes else line


def select_sources(
    config: SourcesConfig, include_disabled: bool = False, only: list[str] | None = None, window: str | None = None
) -> list[Source]:
    """Sources to check. `only` names sources (checked even if disabled; unknown name -> ValueError).
    `window` replaces the google_news window (e.g. "7d") for this check only; config is not changed."""
    if only:
        by_name = {s.name: s for s in config.sources}
        unknown = [name for name in only if name not in by_name]
        if unknown:
            raise ValueError(f"no source named {', '.join(unknown)} in sources.yaml")
        sources = [by_name[name] for name in dict.fromkeys(only)]
    else:
        sources = config.sources if include_disabled else config.enabled()
    if window:
        sources = [s.model_copy(update={"window": window}) if s.adapter == "google_news" else s for s in sources]
    return sources


def run_check(
    config: SourcesConfig,
    http: Http,
    include_disabled: bool = False,
    echo=print,
    language: str = "en",
    only: list[str] | None = None,
    window: str | None = None,
    now: datetime | None = None,
) -> list[Result]:
    results = []
    for source in select_sources(config, include_disabled, only, window):
        for result in check_source(source, http, language):
            echo(format_result(result, now))
            results.append(result)
    counts = {v: sum(r.verdict == v for r in results) for v in ("OK", "WARN", "FAIL", "SKIP")}
    echo(
        f"\n{len(results)} checked: {counts['OK']} ok, {counts['WARN']} warn, "
        f"{counts['FAIL']} fail, {counts['SKIP']} skipped"
    )
    return results
