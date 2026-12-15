"""Company lists: an accelerator's / VC's public portfolio PAGE listing its startups, read at most once per
`refresh_hours`, only where robots.txt allows. Matching companies go into board_queue, so discovery finds their
careers boards and board watch reads their jobs (the same path yc-oss companies take). Nothing from a list reaches
the funding digest.

Page formats (sources.yaml `company_lists`, see config.CompanyList):
  cards      HTML blocks, each starting with `card` (Antler, SparkLabs, Seedcamp). Fields: an attribute of the card's
             opening tag, `first:<attr>` (that attribute's first value anywhere in the card), `href` (first http(s)
             link), `text:<class>` (the text inside the first element with that class, e.g. a name in a <span>).
  next_data  the page's __NEXT_DATA__ JSON; `items` = dotted path to the list; fields = dotted paths per item
             (Elevation, Prime VP).
  links      every link matching `link_pattern` (one group = the slug) is a company: name from the slug, no
             website (Accel, Z47, Kalaari, Stellaris, speedrun, South Park Commons, Pi Ventures, Heavybit ...).
  json       the URL answers JSON; `items` = dotted path to the companies, a list or an object whose values are
             the companies (CNCF Landscape data/full.json: crunchbase_data, with size and company type for `where`).
  websites   every <a href> to another site is a company's website (Boldstart, Unusual, Work-Bench): one row per
             site, name = the link text when it reads like a name, else from the domain. The VC's own site, social
             and news sites (SKIP_SITES) and `skip` domains are left out; `start` / `end` cut the page to the
             portfolio part when nav or footer links to other sites.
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
    new_signals: list = field(default_factory=list)  # companies NEW on a page since its last read (announce)
    reshuffled: list[str] = field(default_factory=list)  # pages where too many changed at once: recorded, not sent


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
    from anvesh.adapters.json_api import next_data
    return _rows(next_data(page), items, fields)


def parse_json(page: str, items: str, fields: dict[str, str]) -> list[dict[str, str]]:
    """format json: the whole answer is JSON (CNCF Landscape data/full.json)."""
    import json

    from anvesh.adapters.base import SourceError

    try:
        data = json.loads(page)
    except ValueError as exc:
        raise SourceError("not JSON") from exc
    return _rows(data, items, fields)


def _rows(data, items: str, fields: dict[str, str]) -> list[dict[str, str]]:
    """One row per company at `items` (a list, or an object whose values are the companies)."""
    from anvesh.adapters.json_api import dig

    records = dig(data, items)
    if isinstance(records, dict):
        records = list(records.values())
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


SKIP_SITES = {
    "linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com", "youtu.be",
    "medium.com", "substack.com", "github.com", "crunchbase.com", "techcrunch.com", "google.com", "apple.com",
    "spotify.com", "tiktok.com", "threads.net", "wikipedia.org", "notion.so", "notion.site", "calendly.com",
    "typeform.com", "bit.ly", "linktr.ee", "wa.me", "t.me", "discord.gg", "discord.com", "reddit.com",
    "angel.co", "wellfound.com", "ycombinator.com", "forbes.com", "bloomberg.com", "wsj.com", "nytimes.com",
    "businessinsider.com", "venturebeat.com", "axios.com", "inc42.com", "yourstory.com", "economictimes.com",
    "livemint.com", "vccircle.com", "entrackr.com", "webflow.com", "wix.com", "squarespace.com", "framer.com",
    "wordpress.com", "wordpress.org", "hubspot.com", "mailchimp.com", "mailchi.mp", "gstatic.com", "googleapis.com",
    "cloudfront.net", "amazonaws.com", "w3.org", "schema.org", "cookiebot.com", "onetrust.com", "vimeo.com",
    "soundcloud.com", "podcasts.apple.com", "eventbrite.com", "lu.ma", "luma.com", "docs.google.com", "forms.gle",
}
GENERIC_TEXT = re.compile(r"^(visit|website|visit website|learn more|read more|view|more|link|site|open|go|"
                          r"explore|know more|text link|talk to us|view website|view more|see more|read story|"
                          r"case study|details|blog|company website|the website|visit company website|visit the website|\W*)$",
                          re.IGNORECASE)
VISIT_PREFIX = re.compile(r"^visit\s+(?=\S)", re.IGNORECASE)  # "Visit Zipline" (Lerer Hippeau) -> "Zipline"
EDGE_SYMBOLS = re.compile(r"^[\s→←↗↘↑↓›»‹«>·•|–—-]+|[\s→←↗↘↑↓›»‹«>·•|–—-]+$")  # arrows and marks around link text: "achira.ai →" -> "achira.ai"
NEW_TAB = re.compile(r"\(?\s*opens? in (?:a )?new (?:tab|window)\s*\)?", re.IGNORECASE)  # screen-reader note (Felicis)
DOMAIN_TEXT = re.compile(r"(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+/?", re.IGNORECASE)  # "vark.io/", "achira.ai"
A_LINK = re.compile(r'<a\b[^>]*\bhref="(https?://[^"]+)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def site_of(url: str) -> str:
    """'https://www.airops.com/x' -> 'airops.com' (the host without www.)."""
    host = re.sub(r"^https?://", "", url).split("/", 1)[0].split(":", 1)[0].split("?", 1)[0].lower()
    return host[4:] if host.startswith("www.") else host


def _skipped(site: str, own: str, extra: set[str]) -> bool:
    return any(site == d or site.endswith("." + d) for d in SKIP_SITES | extra | {own})


def parse_websites(page: str, list_url: str, skip: list[str], start: str | None = None,
                   end: str | None = None) -> list[dict[str, str]]:
    """One row per other site linked from the page part between `start` and `end` (whole page when unset)."""
    if start and start in page:
        page = page.split(start, 1)[1]
    if end and end in page:
        page = page.split(end, 1)[0]
    own, extra = site_of(list_url), {d.lower().removeprefix("www.") for d in skip}
    rows: dict[str, dict[str, str]] = {}
    for href, inner in A_LINK.findall(page):
        site = site_of(htmlmod.unescape(href))
        if not site or "." not in site or site in rows or _skipped(site, own, extra):
            continue
        text = htmlmod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner))).strip()
        text = EDGE_SYMBOLS.sub("", NEW_TAB.sub(" ", text).strip())
        if not GENERIC_TEXT.match(text):
            text = VISIT_PREFIX.sub("", text)
        if (not text or len(text) > 40 or GENERIC_TEXT.match(text) or text.lower().startswith(("http", "www."))
                or DOMAIN_TEXT.fullmatch(text)):  # a domain as link text: name it from the site's domain
            text = name_from_slug(site.split(".")[0])
        rows[site] = {"name": text, "website": f"https://{site}", "slug": ""}
    return list(rows.values())


LIST_JUNK = re.compile(r"#|\(|\b(acquired|exited|closed|ipo|m&a|fund\s*\d+)\b", re.IGNORECASE)


def clean_name(name: str, website: str) -> str:
    """Cut what a list glued onto a company's name, using its website's domain (2026-12-15: "Brysk Fund 2 Acquired
    Exited Closed", "Youappi # Ad # Asia M&A", "Fueled (Acquired by OpenSend", taglines like "Payroll API for LatAm"
    for palenca.com). Words are cut only when what is cut off is list junk (LIST_JUNK: #, (, Acquired, Exited,
    Closed, IPO, M&A, Fund 2), and only back to the longest leading words found in the domain: "Sova Health" and
    "Outbound Aerospace" stay whole. Three or more words (not counting Pvt, Ltd, Inc ...) with none of them in the
    domain = a tagline, and a name with no Latin letters cannot be guessed as a slug: both are named from the domain."""
    from anvesh.careers import domain_stem, name_words  # local: careers is heavy and only needed here

    stem = re.sub(r"[^a-z0-9]", "", domain_stem(website))
    if not stem or not name.strip():
        return name
    from_domain = name_from_slug(domain_stem(website))
    head = name.split(" # ", 1)[0].strip() if " # " in name else name  # "Youappi # Ad # Asia M&A"
    if not re.search(r"[A-Za-z]", head):
        return from_domain  # "タイミー" (timee.co.jp)
    words = head.split()
    for k in range(len(words), 0, -1):
        prefix = re.sub(r"[^\w&.'’)]+$", "", " ".join(words[:k])).rstrip(" (")
        joined = re.sub(r"[^a-z0-9]", "", prefix.lower())
        if joined and (joined == stem or (len(joined) >= 3 and joined in stem)):
            rest = " ".join(words[k:])
            return prefix if (rest and LIST_JUNK.search(rest)) else head
    if " # " in name:
        return head  # "The Chain Museum # Media # Japan": the part before # is the name, never a tagline
    if LIST_JUNK.search(head):
        return from_domain
    return from_domain if len(name_words(head)) >= 3 else head  # legal words not counted


def parse_page(lst, page: str) -> list[dict[str, str]]:
    fields = lst.fields.model_dump(exclude_none=True)
    if lst.format == "websites":
        rows = parse_websites(page, lst.url, lst.skip, lst.start, lst.end)
    elif lst.format == "next_data":
        rows = parse_next_data(page, lst.items, fields)
    elif lst.format == "json":
        rows = parse_json(page, lst.items, fields)
    elif lst.format == "links":
        rows = parse_links(page, lst.link_pattern, lst.skip)
    else:
        rows = parse_cards(page, lst.card, fields)
    for row in rows:
        if row.get("name") and row.get("website"):
            row["name"] = clean_name(row["name"], row["website"])
    return rows


def matches(row: dict[str, str], where: dict[str, str]) -> bool:
    return all(re.search(pattern, row.get(key, ""), re.IGNORECASE) for key, pattern in where.items())


RESHUFFLE_SHARE = 0.25  # more new names than this share of the page (and RESHUFFLE_MIN) = a redesign, not new deals
RESHUFFLE_MIN = 15


def member_key(row: dict[str, str]) -> str:
    """Who a row is, stable across our own name clean-ups: the website's domain, else the slug, else the name."""
    site = row.get("website", "")
    if site.startswith("http"):
        return site_of(site)
    return (row.get("slug") or re.sub(r"[^a-z0-9]+", "-", row.get("name", "").lower())).strip("-")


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
            signals.append(Signal(lst.name, name, site, lst.name, None, "GLOBAL", row.get("about", ""),
                                  company=name, website=site, slug=slug))
        result.matched += len(signals)
        result.added += enqueue(queue, signals, [], now, min_length)
        members = {member_key(r): r for r in rows if r.get("name") and matches(r, lst.where) and member_key(r)}
        before = (state.get(lst.name) or {}).get("members") if state is not None else None
        if before is not None and lst.announce:  # first read with members: record only (no flood of old names)
            fresh = [k for k in members if k not in set(before)]
            if len(fresh) > max(RESHUFFLE_MIN, RESHUFFLE_SHARE * len(before)):
                result.reshuffled.append(f"{lst.name} ({len(fresh)} new)")
            else:
                for k in fresh:
                    row = members[k]
                    site = row.get("website", "") if row.get("website", "").startswith("http") else ""
                    # "X gets backing from Y": the headline names the startup, so dedupe merges it with a news
                    # story about the same raise, and seen memory knows it when the news comes later
                    result.new_signals.append(Signal(
                        lst.name, f"{row['name']} gets backing from {lst.display()}", site or lst.url,
                        lst.display(), to_iso(now), "GLOBAL",
                        summary=lst.tag(), company=row["name"], website=site, slug=row.get("slug", "")))
        if state is not None:
            known = sorted(set(before or []) | set(members))  # a name that drops off and comes back is not new
            state.upsert(lst.name, {"read": to_iso(now), "companies": len(rows), "matched": len(signals),
                                    "members": known}, now=now)
    return result
