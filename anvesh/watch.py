"""Board watch step c: read every careers board Anvesh has found, each run, and pass its jobs on.

company_boards (filled by the careers marks and the discovery queue) lists each startup's board. Each run
reads the boards that are due (not read in the last careers.watch_interval_minutes), least recently read
first, at most careers.watch_max_boards and within careers.watch_seconds. Only verified boards are read
unless careers.watch_unverified is true: an unverified match may be another company with the same name.
The jobs are ordinary kind-job Signals (source "<ats>:<slug>"), so they go through the usual job path:
title, years, location, the 24h rule, seen_jobs and the repost check. A board read for the first time is
not silenced (2026-12-07): its fresh jobs are new, and its older fitting jobs go to "open now" (pipeline
open_now_jobs: sent once, capped per run and per company), so a newly found board still cannot flood Telegram.
Read times live in the state table source_fetches under "board:<ats>:<slug>".
Boards are read by up to careers.watch_workers threads at once, one thread per job system (Greenhouse, Ashby,
Lever ...), each reading its boards one after another. Every job system is a different site, so the per-site
politeness gap in http.py still holds; only the waiting overlaps. watch_workers 1 = one board at a time.
Jobs get the company's team_size from board_queue (yc-oss), for the "team 12" / founding tag in alerts.
sources.yaml `watch_companies` adds boards the user picked ({name, ats, slug}); they are read even if
discovery never found them, and count as verified.
"""

import time
from concurrent.futures import ThreadPoolExecutor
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
    first_time: set[str] = field(default_factory=set)  # boards read for the first time (counted in the summary)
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
    todo = due[: settings.watch_max_boards]
    start = clock()
    outcomes: dict[int, object] = {}  # index in todo -> Board | None | httpx.HTTPError; missing = not reached

    def read_group(indexes: list[int]) -> None:
        """Read one job system's boards in order until time runs out (runs in a worker thread)."""
        for i in indexes:
            if clock() - start >= settings.watch_seconds:
                return
            _, key, record = todo[i]
            try:
                outcomes[i] = ATS[record["ats"]](record["slug"], http, record.get("name") or key.title())  # old records: no name saved
            except httpx.HTTPError as exc:
                outcomes[i] = exc

    groups: dict[str, list[int]] = {}
    for i, (_, _, record) in enumerate(todo):
        groups.setdefault(record["ats"], []).append(i)
    workers = max(1, min(settings.watch_workers, len(groups)))
    if workers == 1:
        for indexes in groups.values():
            read_group(indexes)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(read_group, groups.values()))
    result.out_of_time = len(outcomes) < len(todo)

    for i, (last, key, record) in enumerate(todo):  # results in the original order, state written here only
        if i not in outcomes:
            continue
        name = board_source(record["ats"], record["slug"])
        board = outcomes[i]
        if isinstance(board, httpx.HTTPError):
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
