"""Board watch step b: a queue of every funded startup Anvesh has seen, looked up a few at a time.

Before this, careers boards were only looked up for stories being SENT, so companies recorded silently
(the YC list on its first run) or seen earlier were never checked. Now every company with a name goes
into the state table `board_queue`; each run looks up at most careers.discover_per_run of them that have
no fresh company_boards record, within careers.discover_seconds. Never-checked companies go first, newest
first. find_board caches each result in company_boards (found: recheck_days, not found:
not_found_recheck_days). The jobs found are not sent here; step c (board watch) reads the found boards.
Queue records are refreshed whenever a run sees the company again, so companies that leave every
source expire with state.retention_days.
"""

import time
from dataclasses import dataclass, field
from datetime import datetime

from anvesh.careers import company_key, find_board, is_fresh, slug_candidates
from anvesh.http import Http


@dataclass
class Discovery:
    probed: list[str] = field(default_factory=list)  # names looked up this run
    found: list[str] = field(default_factory=list)  # names whose board was found this run
    waiting: int = 0  # queued companies still without a fresh company_boards record after this run
    out_of_time: bool = False  # stopped by discover_seconds


def enqueue(queue, signals, stories, now: datetime, min_length: int = 3) -> int:
    """Add or refresh every company named by a funding signal (yc_hiring's `company`) or a tech story.
    Returns how many companies were new to the queue."""
    from anvesh.companies import story_company  # local: only needed here

    found: dict[str, dict] = {}
    for signal in signals:
        if signal.kind == "funding" and signal.company:
            found[company_key(signal.company)] = {"name": signal.company, "slug": signal.slug,
                                                 "website": signal.website, "source": signal.source,
                                                 "team_size": signal.team_size, "link": signal.link}
    for story in stories:
        name = story.signal.company or story_company([s.title for s in (story.signals or [story.signal])])
        if name and company_key(name) not in found:
            found[company_key(name)] = {"name": name, "slug": story.signal.slug, "website": story.signal.website,
                                        "source": story.signal.source, "team_size": story.signal.team_size,
                                        "link": story.signal.link}  # link: read for founders when a job is sent
    added = 0
    for key, data in found.items():
        if not slug_candidates(data["name"], min_length, data["slug"], data["website"]):
            continue  # nothing usable to look up ("M" with no website)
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


def discover(queue, cache, http: Http, settings, now: datetime, clock=time.monotonic) -> Discovery:
    """Look up the next queued companies (see module docstring)."""
    result = Discovery()
    todo = pending(queue, cache, now, settings)
    start = clock()
    for record in todo[: settings.discover_per_run]:
        if clock() - start >= settings.discover_seconds:
            result.out_of_time = True
            break
        name = record["name"]
        result.probed.append(name)
        board = find_board(name, http, cache, now, list(settings.ats), settings.recheck_days, settings.min_name_length,
                           record.get("slug", ""), record.get("website", ""), list(settings.all_slugs_ats),
                           settings.other_ats_slugs, settings.not_found_recheck_days)
        if board is not None:
            result.found.append(name)
    result.waiting = len(pending(queue, cache, now, settings))
    return result
