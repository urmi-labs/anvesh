"""Board watch step b: a queue of every funded startup Anvesh has seen, looked up a few at a time.

Before this, careers boards were only looked up for stories being SENT, so companies recorded silently
(the YC list on its first run) or seen earlier were never checked. Now every company with a name goes
into the state table `board_queue`; each run looks up at most careers.discover_per_run of them that have
no fresh company_boards record, within careers.discover_seconds. Never-checked companies go first, newest
first. find_board caches each result in company_boards (found: recheck_days, not found:
not_found_recheck_days). The jobs found are not sent here; step c (board watch) reads the found boards.
Companies are looked up by up to careers.discover_workers threads at once (2026-12-11: ~110 companies per
run left ~13k waiting). Each company asks many different sites (one per job system, and per-company
subdomains), and http.py keeps the per-site gap across threads, so this only overlaps the waiting.
State writes go through one lock; results are reported in queue order. discover_workers 1 = one at a time.
Queue records are refreshed whenever a run sees the company again, so companies that leave every
source expire with state.retention_days.
A company named by a funding STORY (news, a portfolio newcomer, a new YC hiring-list entry) also gets `fresh`
(this run's time): board watch keeps its board a priority board for watch_new_days after the funding news.
Company-list rows (an investor's whole portfolio) are not news, so they never set `fresh` (2026-12-15: the
13k-company backlog had made ~2,700 boards "new" at once). With `fresh`, a story company also gets `about` (the
headlines and summaries, one line, at most ABOUT_CHARS) and `region`, for company-fit ranking.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from anvesh.careers import company_key, find_board, is_fresh, slug_candidates
from anvesh.http import Http
from anvesh.state import to_iso


@dataclass
class Discovery:
    probed: list[str] = field(default_factory=list)  # names looked up this run
    found: list[str] = field(default_factory=list)  # names whose board was found this run
    waiting: int = 0  # queued companies still without a fresh company_boards record after this run
    out_of_time: bool = False  # stopped by discover_seconds


ABOUT_CHARS = 400


def clean_about(text: str) -> str:
    """What the funding news says about the company, one line, at most ABOUT_CHARS (company-fit ranking)."""
    text = " ".join(text.split())
    return text if len(text) <= ABOUT_CHARS else text[: ABOUT_CHARS - 1].rsplit(" ", 1)[0] + "…"


def enqueue(queue, signals, stories, now: datetime, min_length: int = 3) -> int:
    """Add or refresh every company named by a funding signal (yc_hiring's `company`) or a tech story.
    Story companies get `fresh` = now (newly funded: a priority board in watch). Returns how many companies
    were new to the queue."""
    from anvesh.companies import story_company  # local: only needed here

    found: dict[str, dict] = {}
    fresh: set[str] = set()
    for signal in signals:
        if signal.kind == "funding" and signal.company:
            found[company_key(signal.company)] = {"name": signal.company, "slug": signal.slug,
                                                 "website": signal.website, "source": signal.source,
                                                 "team_size": signal.team_size, "link": signal.link}
            if signal.summary:  # yc-oss one-liner, a company list's description (CNCF): for company-fit ranking
                found[company_key(signal.company)]["about"] = clean_about(signal.summary)
    about: dict[str, dict] = {}
    for story in stories:
        name = story.signal.company or story_company([s.title for s in (story.signals or [story.signal])])
        if name:
            fresh.add(company_key(name))
            text = " ".join(f"{s.title}. {s.summary}" for s in (story.signals or [story.signal]))
            about[company_key(name)] = {"about": clean_about(text), "region": story.signal.region}
        if name and company_key(name) not in found:
            found[company_key(name)] = {"name": name, "slug": story.signal.slug, "website": story.signal.website,
                                        "source": story.signal.source, "team_size": story.signal.team_size,
                                        "link": story.signal.link}  # link: read for founders when a job is sent
    added = 0
    for key, data in found.items():
        if not slug_candidates(data["name"], min_length, data["slug"], data["website"]):
            continue  # nothing usable to look up ("M" with no website)
        if key in fresh:
            data = {**data, "fresh": to_iso(now), **about.get(key, {})}
        added += queue.upsert(key, data, now=now)
    return added


def pending(queue, cache, now: datetime, settings) -> list[dict]:
    """Queued companies without a fresh board record: never checked first, then oldest check; newest queued first."""
    out = []
    for key, record in queue.records.items():
        cached = cache.get(key) if cache is not None else None
        if is_fresh(cached, now, settings.recheck_days, settings.not_found_recheck_days, list(settings.ats)):
            continue
        checked = (cached or {}).get("checked", "")
        out.append((checked != "", checked, record.get("first_seen", ""), record))
    out.sort(key=lambda t: (t[0], t[1], _desc(t[2])))
    return [t[3] for t in out]


def _desc(iso: str) -> str:
    """Sort helper: newest ISO time first."""
    return "".join(chr(255 - ord(c)) for c in iso)


class _Locked:
    """company_boards for several threads: get and upsert one at a time (find_board uses only these two)."""

    def __init__(self, table):
        self._table = table
        self._lock = threading.Lock()

    def get(self, key: str):
        with self._lock:
            return self._table.get(key)

    def upsert(self, key: str, data: dict, now: datetime | None = None) -> bool:
        with self._lock:
            return self._table.upsert(key, data, now=now)


def discover(queue, cache, http: Http, settings, now: datetime, clock=time.monotonic) -> Discovery:
    """Look up the next queued companies (see module docstring)."""
    result = Discovery()
    todo = pending(queue, cache, now, settings)[: settings.discover_per_run]
    workers = max(1, min(getattr(settings, "discover_workers", 1), len(todo) or 1))
    shared = cache if workers == 1 or cache is None else _Locked(cache)
    found: dict[int, bool] = {}
    turn = threading.Lock()
    state = {"next": 0, "stopped": False}
    start = clock()

    def take() -> int | None:
        """The next queue position to look up, or None (queue done or time budget used up)."""
        with turn:
            if state["stopped"] or state["next"] >= len(todo):
                return None
            if clock() - start >= settings.discover_seconds:
                state["stopped"] = True
                return None
            i = state["next"]
            state["next"] += 1
            return i

    def work() -> None:
        while (i := take()) is not None:
            record = todo[i]
            board = find_board(record["name"], http, shared, now, list(settings.ats), settings.recheck_days,
                               settings.min_name_length, record.get("slug", ""), record.get("website", ""),
                               list(settings.all_slugs_ats), settings.other_ats_slugs, settings.not_found_recheck_days)
            found[i] = board is not None

    if workers == 1:
        work()
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for future in [pool.submit(work) for _ in range(workers)]:
                future.result()  # re-raise a worker's unexpected error here
    result.out_of_time = state["stopped"]
    for i in sorted(found):  # queue order, whatever order the threads finished in
        result.probed.append(todo[i]["name"])
        if found[i]:
            result.found.append(todo[i]["name"])
    result.waiting = len(pending(queue, cache, now, settings))
    return result
