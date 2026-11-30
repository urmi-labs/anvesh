"""Weekly funding roundups (filters.yaml `roundups`): one story per startup instead of one for the whole article.

Outlets like Inc42 publish a weekly article ("Indian Startups Raised About $147 Mn This Week") with a table of
every deal, including small ones that never get a story of their own. A funding signal (before the funding
filter, which drops roundups as one story by default) whose title matches
roundups.title_patterns and whose link is on one of roundups.hosts (sites checked to allow reading articles) is
fetched once; every table with a startup-name column gives one signal per row:
  title   "Lawvek raises $550K (Pre-Seed)", company "Lawvek", summary = sector, model, investors, the roundup
  link    the article with ?startup=<name> (one story per row; the page is the same)
The roundup signal itself is replaced by its rows (kept as is when no table is found). Rows then go through
dedupe (a startup the outlet also covered on its own merges with that story), the tech filter, seen memory,
careers marks and the discovery queue like any story. Parsed rows are cached in the state table `roundups`.
YourStory answers bots with a Cloudflare challenge (checked 2026-11-30), so it is not in the default hosts.
"""

import re
from dataclasses import dataclass, field, replace
from urllib.parse import quote, urlparse

import httpx

from anvesh.adapters.base import clean_text
from anvesh.dedupe import normalise_link
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import to_iso

NAME = {"name", "startup", "startup name", "company", "company name", "startups"}
AMOUNT = {"funding round size", "amount", "funding amount", "round size", "amount raised", "funding"}
ROUND = {"funding round type", "round", "round type", "stage", "funding round", "series"}
INVESTORS = {"investors", "investor", "lead investor", "lead investors"}
DETAILS = {"sector", "subsector", "sub sector", "industry", "vertical", "business model"}
EMPTY = {"", "-", "–", "—", "na", "n/a", "undisclosed"}


@dataclass
class RoundupResult:
    signals: list[Signal] = field(default_factory=list)  # kept signals with roundups replaced by their rows
    roundups: int = 0  # roundup articles expanded
    rows: int = 0  # startups taken from them
    failed: int = 0  # roundup articles that could not be read (kept as one story)


def _cells(row_html: str) -> list[str]:
    return [clean_text(c) for c in re.findall(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>", row_html)]


def _value(text: str) -> str:
    text = text.strip().rstrip("*").strip()
    return "" if text.lower() in EMPTY else text


def table_rows(html: str) -> list[dict]:
    """Rows of every table whose header row names a startup column, as {header (lower case): cell}."""
    out = []
    for table in re.findall(r"(?is)<table.*?</table>", html or ""):
        rows = [_cells(r) for r in re.findall(r"(?is)<tr.*?</tr>", table)]
        if not rows:
            continue
        header = [h.lower() for h in rows[0]]
        if not NAME & set(header):
            continue
        for cells in rows[1:]:
            if len(cells) != len(header):
                continue  # notes rows ("Source: Inc42") span several columns
            record = {h: _value(c) for h, c in zip(header, cells)}
            if any(record.get(h) for h in NAME):
                out.append(record)
    return out


def _pick(record: dict, names: set[str]) -> str:
    for key, value in record.items():
        if key in names and value:
            return value
    return ""


def row_signal(parent: Signal, record: dict) -> Signal:
    name = _pick(record, NAME)
    amount, stage = _pick(record, AMOUNT), _pick(record, ROUND)
    title = f"{name} raises {amount or 'funding'}" + (f" ({stage})" if stage else "")
    details = [record[k] for k in record if k in DETAILS and record[k]]
    investors = _pick(record, INVESTORS)
    summary = "; ".join(details + ([f"investors: {investors}"] if investors else [])
                        + [f"from the weekly roundup: {parent.title}"])
    sep = "&" if "?" in parent.link else "?"
    return replace(parent, title=title, link=f"{parent.link}{sep}startup={quote(name.lower())}", summary=summary,
                   company=name)


def is_roundup(signal: Signal, settings) -> bool:
    host = (urlparse(signal.link).hostname or "").lower()
    on_host = any(host == h or host.endswith("." + h) for h in settings.hosts)
    return on_host and any(re.search(p, signal.title, re.IGNORECASE) for p in settings.title_patterns)


def expand(signals: list[Signal], settings, http: Http, cache=None, now=None) -> RoundupResult:
    """Replace each roundup signal by one signal per startup in its tables (see module docstring)."""
    result = RoundupResult()
    for signal in signals:
        if not settings.enabled or signal.kind != "funding" or not is_roundup(signal, settings):
            result.signals.append(signal)
            continue
        key = normalise_link(signal.link)
        cached = cache.get(key) if cache is not None else None
        rows = cached.get("rows") if cached else None
        if rows is None:
            try:
                response = http.get(signal.link)
                rows = table_rows(response.text) if response.status_code == 200 else None
            except httpx.HTTPError:
                rows = None
            if rows is None:
                result.failed += 1
                result.signals.append(signal)
                continue
            if cache is not None and now is not None:
                cache.upsert(key, {"rows": rows, "checked": to_iso(now)}, now=now)
        rows = rows[: settings.max_rows]
        if not rows:
            result.signals.append(signal)  # no deal table: keep the article as one story
            continue
        result.roundups += 1
        result.rows += len(rows)
        result.signals.extend(row_signal(signal, r) for r in rows)
    return result
