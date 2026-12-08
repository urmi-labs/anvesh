"""Company lists: an accelerator's / VC's public portfolio PAGE listing its startups, read at most once per
`refresh_hours`, only where robots.txt allows. Matching companies go into board_queue, so discovery finds their
careers boards and board watch reads their jobs (the same path yc-oss companies take). Nothing from a list reaches
the funding digest.

Three page formats (sources.yaml `company_lists`, see config.CompanyList):
  cards      HTML blocks, each starting with `card` (Antler, SparkLabs, Seedcamp). Fields: an attribute of the card's
             opening tag, `first:<attr>` (that attribute's first value anywhere in the card), `href` (first http(s)
             link), `text:<class>` (the text inside the first element with that class, e.g. a name in a <span>).
  next_data  the page's __NEXT_DATA__ JSON; `items` = dotted path to the list; fields = dotted paths per item
             (Elevation, Prime VP).
  links      every link matching `link_pattern` (one group = the slug) is a company: name from the slug, no
             website (Accel, Z47, Kalaari, Stellaris, speedrun, South Park Commons).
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
    matched: int = 0  # passing `where`, with a name
    added: int = 0  # new to board_queue
    failed: list[str] = field(default_factory=list)  # "antler: HTTP 403" / "antler: robots.txt disallows"
    waiting: int = 0  # dry-run: lists due but not read


def _card_value(block: str, attrs: dict[str, str], spec: str) -> str:
    if spec == "href":
        m = HREF.search(block)
        return htmlmod.unescape(m.group(1)) if m else ""
    if spec.startswith("text:"):  # the text right inside the first element whose class has this name
        m = re.search(rf'class="[^"]*(?<![\w-]){re.escape(spec[5:])}(?![\w-])[^"]*"[^>]*>([^<]*)<', block)
        return htmlmod.unescape(re.sub(r"\s+", " ", m.group(1))).strip() if m else ""
    if spec.startswith("first:"):
        m = re.search(rf'\b{re.escape(spec[6:])}="([^"]*)"', block)
        return htmlmod.unescape(m.group(1)).strip() if m else ""
    return attrs.get(spec, "")


def parse_cards(page: str, card: str, fields: dict[str, str]) -> list[dict[str, str]]:
    """One dict per card: field -> value ('' when missing). The block of a card runs to the next card."""
    rows = []
    for block in page.split(card)[1:]:
        tag = block.split(">", 1)[0]
        attrs = {k: htmlmod.unescape(v).strip() for k, v in ATTR.findall(tag)}
        row = {name: _card_value(block, attrs, spec) for name, spec in fields.items()}
        if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)+", row.get("name", "")):  # an id like "convin-ai" (India Quotient)
            row["name"] = name_from_slug(row["name"])
        rows.append(row)
    return rows


def parse_next_data(page: str, items: str, fields: dict[str, str]) -> list[dict[str, str]]:
    from anvesh.adapters.json_api import dig, next_data
    records = dig(next_data(page), items)
    if not isinstance(records, list):
        return []
    rows = []
    for record in records:
        row = {}
        for name, path in fields.items():
            value = dig(record, path)
            row[name] = str(value).strip() if isinstance(value, (str, int, float)) else ""
        rows.append(row)
    return rows


def name_from_slug(slug: str) -> str:
    """'the-whole-truth' -> 'The Whole Truth'; '100ms' -> '100ms'."""
    return " ".join(w if w[:1].isdigit() else w.capitalize() for w in re.split(r"[-_]+", slug) if w)


def parse_links(page: str, pattern: str, skip: list[str]) -> list[dict[str, str]]:
    """One row per distinct slug in links matching `pattern` (href="..." values only), in page order."""
    rx = re.compile(pattern)
    seen: dict[str, dict[str, str]] = {}
    skipped = {s.lower() for s in skip}
    for href in re.findall(r'href="([^"]+)"', page):
        m = rx.search(href)
        if m and m.group(1).lower() not in skipped and m.group(1).lower() not in seen:
            slug = m.group(1).lower()
            seen[slug] = {"slug": slug, "name": name_from_slug(slug), "website": ""}
    return list(seen.values())


def parse_page(lst, page: str) -> list[dict[str, str]]:
    fields = lst.fields.model_dump(exclude_none=True)
    if lst.format == "next_data":
        return parse_next_data(page, lst.items, fields)
    if lst.format == "links":
        return parse_links(page, lst.link_pattern, lst.skip)
    return parse_cards(page, lst.card, fields)


def matches(row: dict[str, str], where: dict[str, str]) -> bool:
    return all(re.search(pattern, row.get(key, ""), re.IGNORECASE) for key, pattern in where.items())


def due(lst, state, now: datetime) -> bool:
    record = state.get(lst.name) if state is not None else None
    return not record or now - from_iso(record["read"]) >= timedelta(hours=lst.refresh_hours)


def read_lists(lists, state, queue, http: Http, now: datetime, min_length: int = 3, read: bool = True) -> ListsResult:
    """Read every enabled list that is due; queue its matching companies (refreshing ones already queued, so they
    stay while the list names them). read=False (dry-run): count the due lists, read nothing."""
    from anvesh.adapters.base import SourceError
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
        try:
            rows = parse_page(lst, response.text)
        except SourceError as exc:
            result.failed.append(f"{lst.name}: {exc}")
            continue
        if not rows:
            result.failed.append(f"{lst.name}: no companies found (page layout changed?)")
            continue
        result.read.append(lst.name)
        result.companies += len(rows)
        signals = []
        for row in rows:
            name, site, slug = row.get("name", ""), row.get("website", ""), row.get("slug", "")
            site = site if site.startswith("http") else ""
            if not name or not matches(row, lst.where):
                continue
            # link = the company's own site: when one of its jobs is sent, enrichment reads that, never the list
            signals.append(Signal(lst.name, name, site, lst.name, None, "GLOBAL", company=name, website=site,
                                  slug=slug))
        result.matched += len(signals)
        result.added += enqueue(queue, signals, [], now, min_length)
        if state is not None:
            state.upsert(lst.name, {"read": to_iso(now), "companies": len(rows), "matched": len(signals)}, now=now)
    return result
