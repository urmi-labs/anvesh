"""Board watch step c: read every careers board Anvesh has found, each run, and pass its jobs on.

company_boards (filled by the careers marks and the discovery queue) lists each startup's board. Each run
reads the boards that are due (not read in the last careers.watch_interval_minutes), least recently read
first, at most careers.watch_max_boards and within careers.watch_seconds. Only verified boards are read
unless careers.watch_unverified is true: an unverified match may be another company with the same name.
The jobs are ordinary kind-job Signals (source "<ats>:<slug>"), so they go through the usual job path:
title, years, location, the 24h rule, seen_jobs and the repost check. The first time a board is read,
its jobs are recorded silently (like a new source), so a newly found board never floods Telegram.
Read times live in the state table source_fetches under "board:<ats>:<slug>".
Jobs get the company's team_size from board_queue (yc-oss), for the "team 12" / founding tag in alerts.
sources.yaml `watch_companies` adds boards the user picked ({name, ats, slug}); they are read even if
discovery never found them, and count as verified.
"""

import time
from dataclasses import dataclass, field, replace
from datetime import datetime

import httpx

from anvesh.careers import ATS
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import to_iso


@dataclass
class Watch:
    jobs: list[Signal] = field(default_factory=list)
    read: list[str] = field(default_factory=list)  # board source names read this run ("ashby:lupa")
    first_time: set[str] = field(default_factory=set)  # boards read for the first time: their jobs stay silent
    failed: list[str] = field(default_factory=list)  # network errors (tried again next run)
    due: int = 0  # boards that were due this run
    out_of_time: bool = False


def board_source(ats: str, slug: str) -> str:
    return f"{ats}:{slug}"


def watched_boards(cache, settings, extra=()) -> list[tuple[str, dict]]:
    """(company key, company_boards record) of every board to watch: found boards plus `extra`
    (sources.yaml watch_companies, trusted as the user's own pick). A board listed twice is read once."""
    out = []
    names = set()  # "ats:slug" in lower case: Ashby slugs are not case-sensitive (ElevenLabs = elevenlabs)
    for company in extra:
        if board_source(company.ats, company.slug).lower() in names:
            continue
        record = {"name": company.name, "ats": company.ats, "slug": company.slug, "verified": True, "pinned": True}
        out.append((company.name.lower(), record))
        names.add(board_source(company.ats, company.slug).lower())
    for key, record in (cache.records.items() if cache is not None else []):
        if record.get("none") or record.get("ats") not in ATS or not record.get("slug"):
            continue
        if not record.get("verified") and not settings.watch_unverified:
            continue
        if board_source(record["ats"], record["slug"]).lower() in names:
            continue
        names.add(board_source(record["ats"], record["slug"]).lower())
        out.append((key, record))
    return out


def watch_boards(cache, http: Http, settings, now: datetime, fetches, clock=time.monotonic, extra=(),
                 queue=None) -> Watch:
    """Read the boards that are due (see module docstring)."""
    from anvesh.pipeline import too_soon  # local: pipeline imports this module

    result = Watch()
    due = []
    for key, record in watched_boards(cache, settings, extra):
        name = board_source(record["ats"], record["slug"])
        if fetches is not None and too_soon(f"board:{name}", settings.watch_interval_minutes, fetches, now):
            continue
        last = ((fetches.get(f"board:{name}") or {}).get("fetched", "")) if fetches is not None else ""
        due.append((last, key, record))
    due.sort(key=lambda t: t[0])  # never read ("") first, then least recently read
    result.due = len(due)
    start = clock()
    for last, key, record in due[: settings.watch_max_boards]:
        if clock() - start >= settings.watch_seconds:
            result.out_of_time = True
            break
        name = board_source(record["ats"], record["slug"])
        try:
            board = ATS[record["ats"]](record["slug"], http, record.get("name") or key.title())  # old records: no name saved
        except httpx.HTTPError:
            result.failed.append(name)
            continue
        if fetches is not None:
            fetches.upsert(f"board:{name}", {"fetched": to_iso(now)}, now=now)
        result.read.append(name)
        if not last:
            result.first_time.add(name)
        if board is not None:
            team = ((queue.get(key) or {}).get("team_size") if queue is not None else None) or record.get("team_size")
            result.jobs.extend(replace(j, team_size=team) if isinstance(team, int) and not j.team_size else j
                               for j in board.jobs)
    return result
