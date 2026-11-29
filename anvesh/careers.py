"""Find a funded startup's careers board (Greenhouse, Lever, Ashby) and read its open jobs.

All three publish free, keyless JSON for exactly this (the data behind their careers pages):
  Greenhouse  https://boards-api.greenhouse.io/v1/boards/<slug>/jobs?content=true   (+ /boards/<slug> for the name)
  Lever       https://api.lever.co/v0/postings/<slug>?mode=json
  Ashby       https://api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true
A board is found by trying slugs made from the startup's name. A slug can belong to another company with
the same name, so every board is checked: Greenhouse states the company name; for Lever and Ashby the
name must appear in the job texts. A board that cannot be checked is used, but marked "unverified".
Results are cached in the state table company_boards (see CareersSettings.recheck_days).
"""

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from anvesh.adapters.base import clean_text
from anvesh.adapters.json_api import SUMMARY_CHARS, parse_date
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import from_iso, to_iso

BOARD_PAGES = {
    "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
    "ashby": "https://jobs.ashbyhq.com/{slug}",
}


@dataclass
class Board:
    ats: str  # greenhouse | lever | ashby
    slug: str
    verified: bool  # the board is checked to belong to this company
    jobs: list[Signal] = field(default_factory=list)

    @property
    def url(self) -> str:
        return BOARD_PAGES[self.ats].format(slug=self.slug)

    @property
    def label(self) -> str:
        """'Lever' or 'Lever, unverified match'."""
        name = self.ats.capitalize()
        return name if self.verified else f"{name}, unverified match"


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def slug_candidates(name: str, min_length: int = 3) -> list[str]:
    """'Lupa Robotics' -> ['luparobotics', 'lupa-robotics', 'lupa']. Too-short names give [] (no lookup)."""
    words = _words(name)
    joined = "".join(words)
    if len(joined) < min_length or joined.isdigit():
        return []
    out = [joined]
    if len(words) > 1:
        out.append("-".join(words))
        if len(words[0]) >= 4:
            out.append(words[0])
    return list(dict.fromkeys(out))


def _plain(text: str) -> str:
    """Greenhouse sends HTML escaped twice; Lever/Ashby plain text. Always return plain text."""
    return clean_text(html.unescape(text or ""))[:SUMMARY_CHARS]


def _greenhouse(slug: str, http: Http, name: str) -> Board | None:
    board = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
    if board.status_code != 200:
        return None
    try:
        board_name = board.json().get("name", "")
        data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"}).json()
    except (ValueError, AttributeError):
        return None
    jobs = []
    for job in data.get("jobs", []) if isinstance(data, dict) else []:
        title, link = clean_text(job.get("title")), job.get("absolute_url") or ""
        if not title or not link:
            continue
        location = clean_text((job.get("location") or {}).get("name"))
        jobs.append(Signal(f"greenhouse:{slug}", title, link, "Greenhouse",
                           parse_date(job.get("first_published")), "GLOBAL", _plain(job.get("content")),
                           kind="job", company=name, location=location))
    verified = _same_name(name, board_name)
    return Board("greenhouse", slug, verified, jobs)


def _lever(slug: str, http: Http, name: str) -> Board | None:
    response = http.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    jobs = []
    for job in data:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("text")), job.get("hostedUrl") or ""
        if not title or not link:
            continue
        place = job.get("workplaceType")
        remote = True if place == "remote" else False if place in ("onsite", "on-site", "hybrid") else None
        summary = _plain(f"{job.get('descriptionPlain') or ''} {job.get('additionalPlain') or ''}")
        jobs.append(Signal(f"lever:{slug}", title, link, "Lever", parse_date(job.get("createdAt")), "GLOBAL",
                           summary, kind="job", company=name,
                           location=clean_text((job.get("categories") or {}).get("location")), remote=remote))
    if not jobs:  # nothing to show or verify; an empty answer may not even be this company's board
        return None
    return Board("lever", slug, _named_in_jobs(name, jobs), jobs)


def _ashby(slug: str, http: Http, name: str) -> Board | None:
    response = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                        params={"includeCompensation": "true"})
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return None
    jobs = []
    for job in data["jobs"]:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("title")), job.get("jobUrl") or ""
        if not title or not link:
            continue
        remote = job.get("isRemote") if isinstance(job.get("isRemote"), bool) else None
        jobs.append(Signal(f"ashby:{slug}", title, link, "Ashby", parse_date(job.get("publishedAt")), "GLOBAL",
                           _plain(job.get("descriptionPlain")), kind="job", company=name,
                           location=clean_text(job.get("location")), remote=remote))
    if not jobs:
        return None
    return Board("ashby", slug, _named_in_jobs(name, jobs), jobs)


def _same_name(name: str, other: str) -> bool:
    """Whole words of `name`, in order, inside `other`: "Trella" ~ "Trella Inc", not "Embodied Robotics"."""
    mine, theirs = _words(name), _words(other)
    n = len(mine)
    return n > 0 and any(theirs[i:i + n] == mine for i in range(len(theirs) - n + 1))


ATS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby}


def _named_in_jobs(name: str, jobs: list[Signal]) -> bool:
    """Lever and Ashby do not state the company name: it must appear in a job's title or text."""
    pattern = re.compile(r"(?<![a-z0-9])" + r"\W*".join(map(re.escape, _words(name))) + r"(?![a-z0-9])", re.IGNORECASE)
    return bool(_words(name)) and any(pattern.search(f"{j.title} {j.summary}") for j in jobs)


def find_board(name: str, http: Http, cache=None, now: datetime | None = None, ats_order: list[str] | None = None,
               recheck_days: int = 7, min_length: int = 3) -> Board | None:
    """The startup's careers board with its open jobs, or None. Network errors count as not found this run
    (nothing is cached for them, so the next run tries again)."""
    ats_order = ats_order or list(ATS)
    key = " ".join(_words(name))
    record = cache.get(key) if cache is not None else None
    fresh = record is not None and now is not None and (
        now - from_iso(record.get("checked", "1970-01-01T00:00:00Z")) < timedelta(days=recheck_days))
    tries: list[tuple[str, str]]
    if fresh and record.get("none"):
        return None
    if fresh and record.get("ats") in ats_order:
        tries = [(record["ats"], record["slug"])]
    else:
        tries = [(ats, slug) for slug in slug_candidates(name, min_length) for ats in ats_order]
    for ats, slug in tries:
        try:
            board = ATS[ats](slug, http, name)
        except httpx.HTTPError:
            return None
        if board is not None:
            if cache is not None and now is not None:
                cache.upsert(key, {"ats": ats, "slug": slug, "verified": board.verified, "checked": to_iso(now),
                                   "none": False}, now=now)
            return board
    if cache is not None and now is not None and tries:
        cache.upsert(key, {"none": True, "checked": to_iso(now)}, now=now)
    return None


@dataclass
class Mark:
    """What one funding story's startup is hiring for, judged against the profile."""

    company: str | None  # None = the headline did not name the startup clearly
    board: Board | None = None
    fits: list[Signal] = field(default_factory=list)
    looked_up: bool = True  # False: over max_companies_per_run, or the name is too short to look up


def mark_stories(stories, title_filter, http: Http, settings, cache=None, now: datetime | None = None) -> dict:
    """story_key -> Mark for each story, in order, up to settings.max_companies_per_run lookups.

    Board jobs are judged with the title, years and location rules (not freshness: an open role at a
    just-funded startup matters even if it was posted last week).
    """
    from anvesh.companies import story_company  # local: companies is only needed here
    from anvesh.dedupe import story_key

    marks: dict[str, Mark] = {}
    lookups = 0
    for story in stories:
        name = story_company([s.title for s in (story.signals or [story.signal])])
        key = story_key(story)
        if name is None:
            marks[key] = Mark(None, looked_up=False)
            continue
        if lookups >= settings.max_companies_per_run or not slug_candidates(name, settings.min_name_length):
            marks[key] = Mark(name, looked_up=False)
            continue
        lookups += 1
        board = find_board(name, http, cache, now, list(settings.ats), settings.recheck_days, settings.min_name_length)
        fits = []
        if board is not None:
            for job in board.jobs:
                decision = title_filter.decide(job.title)
                if decision.kept:
                    decision = title_filter.check_years(job.title, job.summary) or decision
                if decision.kept:
                    decision = title_filter.check_location(job) or decision
                if decision.kept:
                    fits.append(job)
        marks[key] = Mark(name, board, fits)
    return marks
