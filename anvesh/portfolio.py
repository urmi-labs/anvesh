"""VC / accelerator portfolio boards (sources.yaml `portfolios`): collect each portfolio company's own careers board.

A VC job board (jobs.a16z.com) has one page per portfolio company, and that page links to the company's board
(jobs.ashbyhq.com/patch.io, boards.greenhouse.io/andurilindustries ...). Anvesh reads the VC's sitemap every
refresh_days, queues the company pages in the state table `portfolio_pages`, and each run reads at most
careers.portfolio_pages_per_run of them (never read first, then the oldest) within careers.portfolio_seconds.
Each page's board is saved on its record; board watch reads all of them like watch_companies (trusted: the VC
itself links the company to that board). Jobs are never read from the VC site itself.
Pages from a sitemap keep the board they link to most often (a company page links to its own board);
pages listed by hand keep every board they link to (a VC's main jobs page lists many companies).
"""

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from anvesh.config import WatchCompany
from anvesh.http import Http
from anvesh.state import from_iso, to_iso

# (ats, pattern): the slug is group 1. Matched on the page's HTML as it is served.
BOARD_LINKS = [
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9][A-Za-z0-9._%-]*)")),
    ("greenhouse", re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9][A-Za-z0-9_-]*)")),
    ("lever", re.compile(r"jobs\.lever\.co/([A-Za-z0-9][A-Za-z0-9._-]*)")),
    ("workable", re.compile(r"apply\.workable\.com/([A-Za-z0-9][A-Za-z0-9_-]*)")),
    ("recruitee", re.compile(r"\b([a-z0-9][a-z0-9-]*)\.recruitee\.com")),
    ("smartrecruiters", re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9][A-Za-z0-9_-]*)")),
    ("personio", re.compile(r"\b([a-z0-9][a-z0-9-]*)\.jobs\.personio\.(?:de|com)")),
    ("gem", re.compile(r"jobs\.gem\.com/([A-Za-z0-9][A-Za-z0-9_-]*)")),
    ("keka", re.compile(r"\b([a-z0-9][a-z0-9-]*)\.keka\.com/careers")),
    ("breezy", re.compile(r"\b([a-z0-9][a-z0-9-]*)\.breezy\.hr\b")),
    ("teamtailor", re.compile(r"\b([a-z0-9][a-z0-9-]*)\.teamtailor\.com\b")),
    ("rippling", re.compile(r"ats\.rippling\.com/(?:api/v2/board/)?([A-Za-z0-9][A-Za-z0-9_-]*)")),
    ("zoho", re.compile(r"\b([a-z0-9][a-z0-9-]*\.zohorecruit\.(?:in|com|eu|com\.au|jp))(?![a-z0-9.-])")),
    # tenant, plus the company id when it is not "main" ("tvsm/5ffc190a05f27"); see careers.darwinbox_parts
    ("darwinbox", re.compile(r"\b([a-z0-9][a-z0-9-]*\.darwinbox\.in/ms/candidate(?:v2)?/[A-Za-z0-9_-]+)")),
]
NOT_SLUGS = {"embed", "api", "j", "o", "v0", "v1", "jobs", "www", "careers", "static", "assets", "app", "widget"}
LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")


@dataclass
class Harvest:
    sitemaps: list[str] = field(default_factory=list)  # portfolio names whose sitemap was read this run
    pages_read: int = 0
    boards_found: int = 0  # pages read this run that link to a board
    failed: int = 0
    waiting: int = 0  # pages due after this run
    out_of_time: bool = False


def board_links(html: str) -> list[tuple[str, str]]:
    """Every (ats, slug) linked in a page, in order of how often, most first."""
    counts: Counter = Counter()
    for ats, pattern in BOARD_LINKS:
        for slug in pattern.findall(html or ""):
            slug = slug.rstrip(".")
            if ats == "darwinbox":
                slug = darwinbox_slug(slug)
            if slug.lower() not in NOT_SLUGS:
                counts[(ats, slug)] += 1
    return [board for board, _ in counts.most_common()]


def darwinbox_slug(found: str) -> str:
    """'acme.darwinbox.in/ms/candidatev2/main' -> 'acme'; '.../candidatev2/5ffc19' -> 'acme/5ffc19';
    the old '.../ms/candidate/careers' page -> 'acme' (company id "main")."""
    tenant, _, rest = found.partition(".darwinbox.in/ms/")
    company = rest.rsplit("/", 1)[-1]
    return tenant if company in ("main", "careers", "") else f"{tenant}/{company}"


def page_name(url: str) -> str:
    """'https://jobs.a16z.com/jobs/eka-robotics' -> 'Eka Robotics'."""
    last = url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]
    return " ".join(w.capitalize() for w in re.split(r"[-_]+", last) if w) or url


def _due(record: dict, now: datetime, days: int) -> bool:
    checked = record.get("checked")
    return not checked or now - from_iso(checked) >= timedelta(days=days)


def refresh_sitemaps(portfolios, pages, http: Http, now: datetime, result: Harvest) -> None:
    """Read each portfolio's sitemap when due and queue its company pages (refreshed while they are listed)."""
    for portfolio in portfolios:
        if not portfolio.enabled:
            continue
        for url in portfolio.pages:  # listed by hand: always queued
            pages.upsert(url, {"portfolio": portfolio.name, "all_boards": True}, now=now)
        if not portfolio.sitemap:
            continue
        marker = f"sitemap:{portfolio.name}"
        if not _due(pages.get(marker) or {}, now, portfolio.refresh_days):
            continue
        try:
            response = http.get(portfolio.sitemap)
        except httpx.HTTPError:
            result.failed += 1
            continue
        if response.status_code != 200:
            result.failed += 1
            continue
        pattern = re.compile(portfolio.page_pattern) if portfolio.page_pattern else None
        for url in LOC.findall(response.text):
            if pattern is None or pattern.search(url):
                pages.upsert(url, {"portfolio": portfolio.name}, now=now)
        pages.upsert(marker, {"checked": to_iso(now), "sitemap": True}, now=now)
        result.sitemaps.append(portfolio.name)


def pending(portfolios, pages, now: datetime) -> list[tuple[str, dict]]:
    days = {p.name: p.refresh_days for p in portfolios if p.enabled}
    due = [(key, r) for key, r in pages.records.items()
           if not r.get("sitemap") and r.get("portfolio") in days and _due(r, now, days[r["portfolio"]])]
    due.sort(key=lambda kr: (bool(kr[1].get("checked")), kr[1].get("checked", "")))
    return due


def harvest(portfolios, pages, http: Http, settings, now: datetime, clock=time.monotonic) -> Harvest:
    """Refresh sitemaps, then read the next due company pages and save the boards they link to."""
    result = Harvest()
    if pages is None or not portfolios:
        return result
    refresh_sitemaps(portfolios, pages, http, now, result)
    start = clock()
    for url, record in pending(portfolios, pages, now)[: settings.portfolio_pages_per_run]:
        if clock() - start >= settings.portfolio_seconds:
            result.out_of_time = True
            break
        try:
            response = http.get(url)
        except httpx.HTTPError:
            result.failed += 1
            continue
        result.pages_read += 1
        boards = board_links(response.text) if response.status_code == 200 else []
        if not record.get("all_boards"):
            boards = boards[:1]
        pages.upsert(url, {"checked": to_iso(now), "status": response.status_code,
                           "boards": [list(b) for b in boards]}, now=now)
        result.boards_found += bool(boards)
    result.waiting = len(pending(portfolios, pages, now))
    return result


def portfolio_boards(portfolios, pages) -> list[WatchCompany]:
    """Every board collected from enabled portfolios, once each (as WatchCompany entries for board watch)."""
    enabled = {p.name for p in portfolios if p.enabled}
    out, seen = [], set()
    for url, record in (pages.records.items() if pages is not None else []):
        if record.get("portfolio") not in enabled:
            continue
        for ats, slug in record.get("boards") or []:
            key = (ats, slug.lower())
            if key in seen:
                continue
            seen.add(key)
            name = page_name(url) if not record.get("all_boards") else slug
            try:
                out.append(WatchCompany(name=name, ats=ats, slug=slug))
            except ValueError:
                continue  # a slug our ATS readers cannot use
    return out
