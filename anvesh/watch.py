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
Priority (2026-12-13: 2,257 boards due, ~1,000 read per run, 18 fitting jobs from 29,723): a board is read every
watch_interval_minutes when it is a priority board, else only every watch_cold_interval_minutes (0 = no tiers).
Priority = watch_companies (pinned), a role that fits you seen on it in the last watch_hot_days (mark_fits, from
the pipeline: kept, or fits except the 24h rule), never read yet, or a company in a funding story in the last
watch_new_days (board_queue `fresh`, set by discovery.enqueue). Due boards are read priority first, then least
recently read. 2026-12-15: "new" used to mean "first read in the last watch_new_days"; after the discovery backlog
(~13k companies from investor lists, Dec 11-14) that made 2,732 of 3,048 due boards priority, so watch ran out
of time again. A board's first read date says when Anvesh found it, not when the company was funded.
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
from datetime import datetime, timedelta

import httpx

from anvesh.careers import ATS
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import from_iso, to_iso


@dataclass
class Watch:
    jobs: list[Signal] = field(default_factory=list)
    read: list[str] = field(default_factory=list)  # board source names read this run ("ashby:lupa")
    first_time: set[str] = field(default_factory=set)  # boards read for the first time (counted in the summary)
    failed: list[str] = field(default_factory=list)  # network errors (tried again next run)
    due: int = 0  # boards that were due this run
    priority: int = 0  # of those, priority boards (read first)
    out_of_time: bool = False
    throttled: list[str] = field(default_factory=list)  # job systems that answered 429: stopped for this run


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
        record = {"name": company.name, "ats": company.ats, "slug": company.slug, "verified": True,
                  "pinned": getattr(company, "pinned", True)}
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


def is_priority(record: dict, fetch: dict | None, settings, now: datetime, queued: dict | None = None) -> bool:
    """A board read at the short interval: pinned, never read, its company in a funding story lately (queued =
    its board_queue record, `fresh`), or a fitting role lately."""
    if record.get("pinned") or not fetch or "fetched" not in fetch:
        return True
    new_days = getattr(settings, "watch_new_days", 0)
    fresh = (queued or {}).get("fresh")
    if new_days and fresh and now - from_iso(fresh) < timedelta(days=new_days):
        return True
    fit = fetch.get("fit")
    return bool(fit) and now - from_iso(fit) < timedelta(days=getattr(settings, "watch_hot_days", 30))


def mark_fits(jobs, read: list[str], fetches, now: datetime) -> int:
    """Stamp "fit" on each board read this run that showed a role that fits you: a kept job, or one dropped only
    by the 24h rule (too_old / stale: the company hires your role). Returns how many boards were stamped."""
    if fetches is None or jobs is None:
        return 0
    boards = set(read)
    hits = {s.source for s, _ in jobs.kept if s.source in boards}
    hits |= {s.source for s, d in jobs.dropped if d.gate in ("too_old", "stale") and s.source in boards}
    for name in hits:
        fetches.upsert(f"board:{name}", {"fit": to_iso(now)}, now=now)
    return len(hits)


NOT_ENGINEERING = {"design", "product", "sales", "support"}  # role families that are not engineers
MAX_ROLE_TITLES = 5


def mark_roles(jobs, read: list[str], fetches, now: datetime, picked: set[str]) -> int:
    """For company-fit ranking (2026-12-15): on each board read this run, record how many engineering roles it
    lists (`eng`: titles in any role family but design / product / sales / support) and up to MAX_ROLE_TITLES
    titles in YOUR role families at any level (`mine`: a team hiring Senior DevOps has an infra team, even when
    the role is not for you), with `roles_at`. Every job on the board counts, before any filter. Returns how
    many boards were stamped."""
    from anvesh.roles import families_in  # local: only needed here

    if fetches is None:
        return 0
    eng: dict[str, int] = {name: 0 for name in read}
    mine: dict[str, list[str]] = {name: [] for name in read}
    for job in jobs or []:
        if job.source not in eng:
            continue
        families = set(families_in(job.title))
        if families - NOT_ENGINEERING:
            eng[job.source] += 1
        if families & picked and len(mine[job.source]) < MAX_ROLE_TITLES and job.title not in mine[job.source]:
            mine[job.source].append(job.title)
    for name in read:
        fetches.upsert(f"board:{name}", {"eng": eng[name], "mine": mine[name], "roles_at": to_iso(now)}, now=now)
    return len(read)


def watch_boards(cache, http: Http, settings, now: datetime, fetches, clock=time.monotonic, extra=(),
                 queue=None) -> Watch:
    """Read the boards that are due (see module docstring)."""
    from anvesh.pipeline import too_soon  # local: pipeline imports this module

    result = Watch()
    due = []
    cold = getattr(settings, "watch_cold_interval_minutes", 0)
    for key, record in watched_boards(cache, settings, extra):
        name = board_source(record["ats"], record["slug"])
        hot = is_priority(record, (fetches.get(f"board:{name}") if fetches is not None else None), settings, now,
                          queue.get(key) if queue is not None else None)
        cold_here = (getattr(settings, "watch_cold_interval_per_ats", {}) or {}).get(record["ats"], cold)
        interval = (settings.watch_interval_minutes if hot or not cold_here
                    else max(cold_here, settings.watch_interval_minutes))
        if fetches is not None and too_soon(f"board:{name}", interval, fetches, now):
            continue
        last = ((fetches.get(f"board:{name}") or {}).get("fetched", "")) if fetches is not None else ""
        due.append((0 if hot else 1, last, key, record))
    due.sort(key=lambda t: (t[0], t[1]))  # priority first; then never read ("") first, then least recently read
    result.due = len(due)
    result.priority = sum(1 for t in due if t[0] == 0)
    todo = [(last, key, record) for _, last, key, record in due[: settings.watch_max_boards]]
    start = clock()
    outcomes: dict[int, object] = {}  # index in todo -> Board | None | httpx.HTTPError; missing = not reached

    stopped: set[str] = set()  # job systems that answered 429 this run: no more requests to them

    def read_group(chain: tuple[str, list[int]]) -> None:
        """Read one chain of a job system's boards in order until time runs out (runs in a worker thread).
        A 429 (after retries) is not a read: the board stays due, and the whole job system stops for this run,
        so a busy API is never hammered and no board is wrongly marked as read."""
        ats, indexes = chain
        for i in indexes:
            if clock() - start >= settings.watch_seconds or ats in stopped:
                return
            _, key, record = todo[i]
            reset = getattr(http, "reset_throttled", None)
            if reset:
                reset()
            try:
                outcomes[i] = ATS[record["ats"]](record["slug"], http, record.get("name") or key.title())  # old records: no name saved
            except httpx.HTTPError as exc:
                outcomes[i] = exc
            if getattr(http, "throttled", False):
                outcomes[i] = httpx.HTTPError(f"{ats}: 429 too many requests")
                stopped.add(ats)
                return

    groups: dict[str, list[int]] = {}
    for i, (_, _, record) in enumerate(todo):
        groups.setdefault(record["ats"], []).append(i)
    threads_per = getattr(settings, "watch_threads_per_ats", {}) or {}
    chains: list[tuple[str, list[int]]] = []
    for ats, indexes in groups.items():  # split a big job system into N interleaved chains (priority stays first)
        n = max(1, min(int(threads_per.get(ats, 1)), len(indexes)))
        chains += [(ats, indexes[k::n]) for k in range(n)]
    chains.sort(key=lambda c: -len(c[1]))  # longest first, so it never waits for a free thread
    workers = max(1, min(settings.watch_workers + sum(max(0, int(n) - 1) for n in threads_per.values()),
                         len(chains)))
    if workers == 1:
        for chain in chains:
            read_group(chain)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(read_group, chains))
    result.throttled = sorted(stopped)
    result.out_of_time = len(outcomes) < len(todo)

    for i, (last, key, record) in enumerate(todo):  # results in the original order, state written here only
        if i not in outcomes:
            continue
        name = board_source(record["ats"], record["slug"])
        board = outcomes[i]
        if isinstance(board, httpx.HTTPError):
            result.failed.append(name)  # not marked as read: due again next run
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
