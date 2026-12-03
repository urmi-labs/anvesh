"""Company lists: an accelerator's / VC's public portfolio PAGE listing its startups (name + website), read at
most once per `refresh_hours`, only where robots.txt allows. Matching companies go into board_queue, so discovery
finds their careers boards and board watch reads their jobs (the same path yc-oss companies take). Nothing from a
list reaches the funding digest.

sources.yaml:
  company_lists:
    - name: antler
      url: https://www.antler.co/portfolio
      card: '<article class="company_wrap"'         # the text that starts each company's block
      fields: {name: data-ph-capture-attribute-company, website: href, country: data-filter-country,
               year: data-filter-year}
      where: {year: "^20(2[4-9]|[3-9][0-9])$"}      # regex per field; all must match

A field names an attribute of the card's opening tag; `href` = the first http(s) link inside the card.
"""

import html as htmlmod
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import from_iso, to_iso

ATTR = re.compile(r'([\w:.-]+)="([^"]*)"')
HREF = re.compile(r'href="(https?://[^"]+)"')


@dataclass
class ListsResult:
    read: list[str] = field(default_factory=list)  # lists read this run
    companies: int = 0  # companies on the lists read
    matched: int = 0  # passing `where`, with a name and website
    added: int = 0  # new to board_queue
    failed: list[str] = field(default_factory=list)  # "antler: HTTP 403" / "antler: robots.txt disallows"
    waiting: int = 0  # dry-run: lists due but not read


def parse_cards(page: str, card: str, fields: dict[str, str]) -> list[dict[str, str]]:
    """One dict per card: field -> value ('' when missing). The block of a card runs to the next card."""
    rows = []
    for block in page.split(card)[1:]:
        tag = block.split(">", 1)[0]
        attrs = {k: htmlmod.unescape(v).strip() for k, v in ATTR.findall(tag)}
        row = {}
        for name, source in fields.items():
            if source == "href":
                m = HREF.search(block)
                row[name] = htmlmod.unescape(m.group(1)) if m else ""
            else:
                row[name] = attrs.get(source, "")
        rows.append(row)
    return rows


def matches(row: dict[str, str], where: dict[str, str]) -> bool:
    return all(re.search(pattern, row.get(key, ""), re.IGNORECASE) for key, pattern in where.items())


def due(lst, state, now: datetime) -> bool:
    record = state.get(lst.name) if state is not None else None
    return not record or now - from_iso(record["read"]) >= timedelta(hours=lst.refresh_hours)


def read_lists(lists, state, queue, http: Http, now: datetime, min_length: int = 3, read: bool = True) -> ListsResult:
    """Read every enabled list that is due; queue its matching companies (refreshing ones already queued, so they
    stay while the list names them). read=False (dry-run): count the due lists, read nothing."""
    from anvesh.discovery import enqueue
    from anvesh.enrich import Robots

    result = ListsResult()
    robots = Robots(http)
    for lst in [x for x in lists if x.enabled and due(x, state, now)]:
        if not read:
            result.waiting += 1
            continue
        if not robots.allowed(lst.url):
            result.failed.append(f"{lst.name}: robots.txt disallows")
            continue
        try:
            response = http.get(lst.url)
        except httpx.HTTPError as exc:
            result.failed.append(f"{lst.name}: {type(exc).__name__}")
            continue
        if response.status_code != 200:
            result.failed.append(f"{lst.name}: HTTP {response.status_code}")
            continue
        rows = parse_cards(response.text, lst.card, lst.fields.model_dump(exclude_none=True))
        result.read.append(lst.name)
        result.companies += len(rows)
        signals = []
        for row in rows:
            name, site = row.get("name", ""), row.get("website", "")
            if not name or not site.startswith("http") or not matches(row, lst.where):
                continue
            # link = the company's own site: when one of its jobs is sent, enrichment reads that, not the list page
            signals.append(Signal(lst.name, name, site, lst.name, None, "GLOBAL", company=name, website=site))
        result.matched += len(signals)
        result.added += enqueue(queue, signals, [], now, min_length)
        if state is not None:
            state.upsert(lst.name, {"read": to_iso(now), "companies": len(rows), "matched": len(signals)}, now=now)
    return result
