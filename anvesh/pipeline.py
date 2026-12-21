"""One radar pass: fetch every enabled source, then pre-filter what came back.

Later steps (dedupe, digest) plug in after filter. A broken source never stops
the run: its error is recorded and the other sources still run.
"""

import os
import sys
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from anvesh.adapters import IMPLEMENTED, SourceError, fetch
from anvesh.dedupe import SeenStories, Story, dedupe, normalise_link
from anvesh.sector import SectorResult, filter_sector
from anvesh.config import FiltersConfig, SourcesConfig
from anvesh.filters import FilterResult, apply_filters
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.state import from_iso, to_iso
from anvesh.careers import ATS, mark_stories
from anvesh.config import CareersSettings
from anvesh.titles import Freshness, JobsResult, TitleFilter, filter_jobs


@dataclass
class Collected:
    signals: list[Signal] = field(default_factory=list)
    ok: list[str] = field(default_factory=list)  # sources that answered (304 "unchanged" counts)
    failed: dict[str, str] = field(default_factory=dict)  # source name -> error
    skipped: dict[str, str] = field(default_factory=dict)  # source name -> why


def collect(sources: SourcesConfig, http: Http, language: str = "en",
            now: datetime | None = None, fetches=None) -> Collected:
    """Fetch every enabled source.

    Skipped (not failed): sources missing a needed env var, sources whose adapter is not built yet,
    and sources fetched less than their min_interval_minutes ago (`fetches` = state table
    source_fetches, last fetch time per source). "failed" is kept for real breakage, so it stays worth reading.
    """
    out = Collected()
    turn = workday_turn(sources, now, fetches)
    for source in sources.enabled():
        if source.adapter not in IMPLEMENTED:
            out.skipped[source.name] = f"adapter '{source.adapter}' not built yet"
            continue
        missing = [name for name in source.needs if not os.environ.get(name)]
        if missing:
            out.skipped[source.name] = f"needs {', '.join(missing)}"
            continue
        if fetches is not None and now is not None:
            wait = too_soon(source.name, source.min_interval_minutes, fetches, now)
            if wait:
                out.skipped[source.name] = wait
                continue
            if source.adapter == "workday" and source.name not in turn:
                out.skipped[source.name] = f"waiting its turn (workday_per_run {sources.workday_per_run})"
                continue
            before = fetches.get(source.name)
            fetches.upsert(source.name, {"fetched": to_iso(now)}, now=now)
        try:
            out.signals.extend(fetch(source, http, language))
            out.ok.append(source.name)
        except SourceError as exc:
            out.failed[source.name] = str(exc)
            if source.adapter == "workday" and "HTTP 429" in str(exc) and fetches is not None and now is not None:
                _undo_fetch(fetches, source.name, before)  # blocked before reading: first in line next run
    return out


def _undo_fetch(fetches, name: str, before: dict | None) -> None:
    """Workday 429 (2026-12-11: the runner's shared IP is limited, often on the very first request). The
    turn was not really used, so the old read time comes back and workday_turn picks this site first next
    run, instead of a whole cycle later (its jobs would pass the 24h rule by then)."""
    if before is None:
        fetches.records.pop(name, None)
    else:
        fetches.records[name] = before


def workday_turn(sources: SourcesConfig, now: datetime | None, fetches) -> set[str]:
    """Workday sites read this run: due ones (past min_interval_minutes), never-read first, then the longest
    since their last read, at most sources.workday_per_run. The rest wait (skipped, not failed): every site
    gets its turn over a few runs."""
    due = [s for s in sources.enabled() if s.adapter == "workday"
           and (fetches is None or now is None or not too_soon(s.name, s.min_interval_minutes, fetches, now))]
    def last(source):
        record = fetches.get(source.name) if fetches is not None else None
        return record.get("fetched", "") if record else ""
    return {s.name for s in sorted(due, key=last)[:sources.workday_per_run]}


def too_soon(name: str, min_minutes: int, fetches, now: datetime) -> str | None:
    """The skip reason if the source was fetched less than min_minutes ago, else None."""
    record = fetches.get(name)
    if not min_minutes or record is None or "fetched" not in record:
        return None
    minutes = int((now - from_iso(record["fetched"])).total_seconds() // 60)
    if minutes < min_minutes:
        return f"fetched {minutes} min ago, source allows one fetch per {min_minutes} min"
    return None


def all_sources_failed(collected: Collected) -> bool:
    """True when sources were tried and not one answered: the run saw nothing, so it must not
    look like a quiet day. (Sources that answered 304 "unchanged" give no signals but did work.)"""
    return bool(collected.failed) and not collected.ok


@dataclass
class Pass:
    """Everything one run found, step by step."""

    collected: Collected
    held: list[Signal]  # launches, and jobs when there is no profile.yaml: fetched and counted, not sent
    filtered: FilterResult
    stories: list[Story]  # after dedupe
    sector: SectorResult  # tech kept / not-tech dropped
    new: list[Story]  # tech, and not delivered in an earlier run
    already_seen: int
    jobs: JobsResult | None = None  # job titles judged against profile.yaml
    new_jobs: list[Signal] = field(default_factory=list)  # jobs that fit and were never sent, newest first
    reposts: int = 0  # jobs that fit but repeat a sent job (same company + title, new link)
    first_run: set[str] = field(default_factory=set)  # sources answering for the first time: recorded, not sent
    silenced_stories: list[Story] = field(default_factory=list)  # new stories only from first-run sources
    silenced_jobs: list[Signal] = field(default_factory=list)  # new jobs from first-run sources
    marks: dict = field(default_factory=dict)  # story_key -> careers.Mark: roles that fit at that startup
    discovery: object = None  # discovery.Discovery: queued companies looked up this run (None = not run)
    watch: object = None  # watch.Watch: found boards read this run (None = not run)
    harvest: object = None  # portfolio.Harvest: VC portfolio pages read this run (None = no portfolios)
    roundups: object = None  # roundups.RoundupResult: weekly roundup articles split into one story per startup
    contacts: dict = field(default_factory=dict)  # story_key -> enrich.Contact (website, found emails, LinkedIn links)
    avoided: list = field(default_factory=list)  # (story, reason): tech stories naming an avoided industry/company
    job_contacts: dict = field(default_factory=dict)  # job link -> enrich.Contact, first job of each company only
    lists: object = None  # company_lists.ListsResult: portfolio pages read this run (None = no lists)
    open_now: list = field(default_factory=list)  # board jobs that fit but are past the 24h rule: sent once
    open_now_waiting: int = 0  # more such jobs, held for later runs by open_now_per_run / open_now_per_company
    hidden: list = field(default_factory=list)  # (story, reason): new stories story_fit holds back, remembered as sent
    step_failures: list = field(default_factory=list)  # optional steps that crashed this run (run went on without them)


def optional_step(name: str, failures: list, default, fn, *args, **kwargs):
    """Run one optional step; if it crashes, log it and go on with `default` instead of losing the whole run.
    2026-12-17: one company with no article link crashed contact lookups and the run sent nothing at all.
    The full traceback goes to the private log; 'FAIL step:<name>' is what the public log shows."""
    import traceback
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - deliberately broad: an extra must never stop alerts
        traceback.print_exc(file=sys.stderr)
        print(f"FAIL step:{name}: {type(exc).__name__}: {exc}", file=sys.stderr)
        failures.append(name)
        return default


def run_pass(
    sources: SourcesConfig,
    filters: FiltersConfig,
    http: Http,
    now: datetime,
    seen: SeenStories | None = None,
    language: str = "en",
    profile: Profile | None = None,
    seen_jobs=None,
    known_sources=None,
    silent_first_run: bool = True,
    fetches=None,
    careers: CareersSettings | None = None,
    company_boards=None,
    board_queue=None,
    discover_boards: bool = True,
    portfolio_pages=None,
    list_state=None,
    roundup_cache=None,
    enrich=None,
    company_info=None,
    digest=None,
) -> Pass:
    """fetch -> 24h + funding filter -> dedupe -> tech only -> drop stories delivered before."""
    collected = collect(sources, http, language, now, fetches)
    failures: list[str] = []
    funding = [s for s in collected.signals if s.kind == "funding"]
    held = [s for s in collected.signals if s.kind != "funding"]
    jobs = None
    watch = None
    harvested = None
    if profile is not None:
        watched = []
        extra = list(sources.watch_companies)
        yc_lists = {s.name for s in sources.sources if getattr(s, "yc_job_pages", False)}
        if yc_lists:
            from anvesh.config import WatchCompany
            for s in collected.signals:
                if s.source in yc_lists and s.slug:
                    try:
                        extra.append(WatchCompany(name=s.company or s.slug, ats="yc", slug=s.slug, pinned=False))
                    except ValueError:
                        continue  # a slug the YC page cannot use
        if careers is not None and careers.enabled and sources.portfolios and portfolio_pages is not None:
            from anvesh.portfolio import harvest, pending, portfolio_boards, Harvest
            if discover_boards and careers.portfolio_pages_per_run:
                harvested = optional_step("portfolios", failures, Harvest(), harvest, sources.portfolios,
                                          portfolio_pages, http, careers, now)
            else:  # dry-run: nothing read, only what is waiting
                harvested = Harvest(waiting=len(pending(sources.portfolios, portfolio_pages, now)))
            extra += portfolio_boards(sources.portfolios, portfolio_pages)
        if careers is not None and careers.enabled and careers.watch_boards and (
                company_boards is not None or extra):
            from anvesh.watch import watch_boards
            from anvesh.watch import Watch
            watch = optional_step("board_watch", failures, Watch(), watch_boards, company_boards, http, careers, now,
                                  fetches, extra=extra, queue=board_queue)
            watched = watch.jobs
        freshness = Freshness(now, filters.jobs.hours, {s.name: s.lag_hours for s in sources.sources}, seen_jobs)
        jobs = filter_jobs([s for s in held if s.kind == "job"] + watched, TitleFilter(profile), freshness)
        if watch is not None:  # boards that showed a role that fits you stay priority boards (watch_hot_days)
            from anvesh.watch import mark_fits, mark_roles
            optional_step("mark_fits", failures, 0, mark_fits, jobs, watch.read, fetches, now)
            optional_step("mark_roles", failures, 0, mark_roles, watch.jobs, watch.read, fetches, now,
                          set(profile.roles))  # for company-fit ranking
        held = [s for s in held if s.kind != "job"]
    from anvesh.roundups import expand
    # split roundups BEFORE the funding filter: its default excludes roundups as one story, while their rows
    # ("Lawvek raises $550K") are ordinary funding signals that the window and patterns then judge
    # story_where misses (older YC batches): careers discovery only (enqueue below), never a story
    from anvesh.roundups import RoundupResult
    plain = [s for s in funding if not s.queue_only]
    roundups = optional_step("roundups", failures, RoundupResult(signals=plain), expand, plain, filters.roundups,
                             http, roundup_cache, now)  # crashed: each roundup stays one story
    filtered = apply_filters(roundups.signals, sources.sources, filters, now)
    lists = None
    if (profile is not None and careers is not None and careers.enabled and board_queue is not None
            and sources.company_lists):  # portfolio pages: companies for discovery + "new in X's portfolio" stories
        from anvesh.company_lists import read_lists
        from anvesh.company_lists import ListsResult
        lists = optional_step("company_lists", failures, ListsResult(), read_lists, sources.company_lists, list_state,
                              board_queue, http, now, careers.min_name_length, read=discover_boards)
    # a portfolio newcomer that is also in the news merges with the news story (shown as news, no tag)
    stories = dedupe(filtered.kept + (lists.new_signals if lists else []), filters.dedupe)
    sector = filter_sector(stories, filters.sector)
    avoided: list[tuple[Story, str]] = []
    if profile is not None and (profile.avoid_industries or profile.avoid_companies):
        from anvesh.industries import Avoid
        avoid, kept = Avoid(profile.avoid_industries, profile.avoid_companies), []
        for story in sector.kept:  # avoided stories are not sent, marked, or queued for board discovery
            reason = avoid.story(story)
            (avoided.append((story, reason)) if reason else kept.append(story))
        sector.kept = kept
    new = [s for s in sector.kept if seen is None or seen.check(s, now) is None]
    new_jobs, reposts = unsent_jobs(jobs, seen_jobs) if jobs is not None else ([], 0)
    full_names = {s.name for s in sources.sources if s.full_text}
    if new_jobs and full_names and profile is not None and discover_boards:  # dry runs read no job pages
        from anvesh.fulltext import full_text_check
        new_jobs, full_dropped = optional_step("full_text", failures, (new_jobs, []), full_text_check, new_jobs,
                                               full_names, TitleFilter(profile), http,
                                               log=lambda line: print(line, file=sys.stderr))
        for job, reason in full_dropped:  # remembered as handled: never read or sent again
            if seen_jobs is not None:
                seen_jobs.upsert(normalise_link(job.link), {"sent": to_iso(now), "silenced": True,
                                                            "dropped": reason, "title": job.title,
                                                            "company": job.company, "source": job.source}, now=now)
    first_run = first_run_sources(collected.ok, known_sources, now) if silent_first_run else set()
    silenced_stories = [s for s in new if set(s.sources) <= first_run]
    # a board read for the first time is not silenced: its fresh jobs are new, its older ones go to open_now
    silenced_jobs = [j for j in new_jobs if j.source in first_run]
    to_send = [s for s in new if s not in silenced_stories]
    marks = {}
    if profile is not None and careers is not None and careers.enabled:
        marks = optional_step("careers_marks", failures, {}, mark_stories, to_send, TitleFilter(profile), http,
                              careers, company_boards, now)
    hidden: list[tuple[Story, str]] = []
    if marks and filters.story_fit.active:  # before contacts: hidden stories cost no lookups
        from anvesh.story_fit import fit_stories
        to_send, hidden = optional_step("story_fit", failures, (to_send, []), fit_stories, to_send, marks,
                                        filters.story_fit)
    contacts, job_contacts = {}, {}
    jobs_to_send = [j for j in new_jobs if j not in silenced_jobs]
    if profile is not None and enrich is not None and enrich.enabled:
        from anvesh.enrich import _Lookups, enrich_jobs, enrich_stories
        lookups = _Lookups(http, enrich, company_info, now, time.monotonic)  # one budget; jobs first (timing)
        job_contacts = optional_step("contacts_jobs", failures, {}, enrich_jobs, jobs_to_send, http, enrich,
                                     company_info, board_queue, now, lookups=lookups)
        contacts = optional_step("contacts_stories", failures, {}, enrich_stories, to_send, marks, http, enrich,
                                 company_info, now, lookups=lookups)
        if lookups.failed:
            failures.append("contact")
    discovery = None
    if profile is not None and careers is not None and careers.enabled and board_queue is not None:
        from anvesh.discovery import Discovery, discover, enqueue, pending
        optional_step("enqueue", failures, None, enqueue, board_queue, funding, sector.kept, now,
                      careers.min_name_length)
        if discover_boards and careers.discover_per_run:
            discovery = optional_step("discovery", failures, Discovery(), discover, board_queue, company_boards, http,
                                      careers, now)
        else:  # dry-run: no lookups, only how many are waiting
            discovery = Discovery(waiting=len(pending(board_queue, company_boards, now, careers)))
    open_now, open_now_waiting = [], 0
    if jobs is not None and digest is not None and digest.open_now and digest.open_now_per_run:
        place_ok = None if digest.open_now_abroad else TitleFilter(profile).clearly_mine
        open_now, open_now_waiting = optional_step("open_now", failures, ([], 0), open_now_jobs, jobs, seen_jobs,
                                                   new_jobs, now, digest, place_ok)
    result = Pass(
        collected, held, filtered, stories, sector,
        to_send, len(sector.kept) - len(new), jobs,
        jobs_to_send, reposts, first_run, silenced_stories, silenced_jobs, marks,
        discovery, watch, harvested, roundups, contacts, avoided, job_contacts, lists,
        open_now, open_now_waiting, hidden, failures,
    )
    return result


def is_board_job(signal: Signal) -> bool:
    """A job read from a startup's own careers board ("ashby:lupa"), not from a job board or search."""
    return ":" in signal.source and signal.source.split(":", 1)[0] in ATS


def open_now_jobs(jobs: JobsResult, seen_jobs, new_jobs: list[Signal], now: datetime, digest,
                  place_ok=None) -> tuple[list[Signal], int]:
    """(jobs to send as "open now, not new", how many more wait). Board jobs that passed every check except the
    24h rule (gate too_old / stale), were never sent (link or same company + title), and were posted within
    open_now_max_days (undated pass: they are on the board now). Newest first; at most open_now_per_company
    from one company and open_now_per_run in all. Once sent they are remembered like any job: never again."""
    sent_prints = set()
    if seen_jobs is not None:
        sent_prints = {job_fingerprint(r.get("company", ""), r.get("title", ""))
                       for r in seen_jobs.records.values() if r.get("sent")}
    taken_links = {normalise_link(j.link) for j in new_jobs}
    taken_prints = {job_fingerprint(j.company, j.title) for j in new_jobs}
    oldest = now - timedelta(days=digest.open_now_max_days)
    eligible: dict[str, Signal] = {}
    for signal, decision in jobs.dropped:
        if decision.gate not in ("too_old", "stale") or not is_board_job(signal):
            continue
        if place_ok is not None and not place_ok(signal):  # only jobs clearly where you work (open_now_abroad)
            continue
        if signal.published and from_iso(signal.published) < oldest:
            continue
        key = normalise_link(signal.link)
        record = seen_jobs.get(key) if seen_jobs is not None else None
        fingerprint = job_fingerprint(signal.company, signal.title)
        if (record and record.get("sent")) or key in taken_links or fingerprint in sent_prints | taken_prints:
            continue
        eligible.setdefault(fingerprint, signal)  # one per company + title (a job listed in two cities)
    dated = sorted((s for s in eligible.values() if s.published), key=lambda s: s.published, reverse=True)
    ordered = dated + [s for s in eligible.values() if not s.published]
    chosen: list[Signal] = []
    per_company: dict[str, int] = {}
    for signal in ordered:
        company = (signal.company or signal.source).lower()
        if len(chosen) >= digest.open_now_per_run or per_company.get(company, 0) >= digest.open_now_per_company:
            continue
        per_company[company] = per_company.get(company, 0) + 1
        chosen.append(signal)
    return chosen, len(ordered) - len(chosen)


def first_run_sources(ok: list[str], known, now: datetime) -> set[str]:
    """Sources that answered and were never seen before. All answering sources are recorded as known.

    If the `sources` table does not exist yet (first run of Anvesh, or the first run after this feature
    was added) every source is recorded without being called new: a fresh install gets a full first
    digest, and existing installs do not go silent once.
    """
    if known is None:
        return set()
    seeding = not known.existed and len(known) == 0
    new = {name for name in ok if name not in known} if not seeding else set()
    for name in ok:
        known.upsert(name, {}, now=now)
    return new


# Words a job board adds to a company's name: 'MicroStrategy India', 'Acme Pvt Ltd', 'Circana Careers' (2026-12-21).
COMPANY_TAILS = frozenset({"india", "inc", "llc", "ltd", "limited", "pvt", "private", "plc", "gmbh", "corp",
                           "corporation", "co", "careers", "jobs"})


def job_fingerprint(company: str, title: str) -> str:
    """'Knack', 'Cloud Engineer (Remote)' -> 'knack|cloud engineer remote'. Same job, new link = same print.
    Trailing board words leave the company name: 'MicroStrategy India' and 'MicroStrategy' are one company."""
    def words(text: str) -> list[str]:
        return re.findall(r"[a-z0-9]+", (text or "").lower())
    name = words(company)
    while len(name) > 1 and name[-1] in COMPANY_TAILS:
        name.pop()
    return f"{' '.join(name)}|{' '.join(words(title))}"


def unsent_jobs(jobs: JobsResult, seen_jobs=None) -> tuple[list[Signal], int]:
    """(jobs to send, reposts skipped). A job is sent if it fits and was never sent: not by its link,
    and not as a repost (same company + title as a sent job, under a new link). One per link
    (arbeitnow and arbeitnow_uk can list the same job). Newest posted first; undated after, in source order."""
    sent_prints = set()
    if seen_jobs is not None:
        sent_prints = {
            job_fingerprint(r.get("company", ""), r.get("title", ""))
            for r in seen_jobs.records.values() if r.get("sent")
        }
    out: dict[str, Signal] = {}
    reposts = 0
    for signal, _ in jobs.kept:
        key = normalise_link(signal.link)
        record = seen_jobs.get(key) if seen_jobs is not None else None
        if key in out or (record and record.get("sent")):
            continue
        fingerprint = job_fingerprint(signal.company, signal.title)
        if fingerprint in sent_prints:
            reposts += 1
            continue
        sent_prints.add(fingerprint)  # same job twice in one run (YC page + Ashby board): sent once
        out[key] = signal
    dated = sorted((s for s in out.values() if s.published), key=lambda s: s.published, reverse=True)
    return dated + [s for s in out.values() if not s.published], reposts


def summary_line(p: Pass) -> str:
    """e.g. 'fetched 467 signals from 16 sources (0 failed, 8 skipped); kept 115; dropped ...;
    33 stories, 3 not tech (30 new, 0 already seen)'"""
    collected, result = p.collected, p.filtered
    ok = len({s.source for s in collected.signals})
    drops = " ".join(f"{reason}={n}" for reason, n in sorted(result.dropped.items())) or "none"
    held = Counter(s.kind for s in p.held)
    first_text = ""
    if p.first_run:
        first_text = (f"; first run of {', '.join(sorted(p.first_run))}: {len(p.silenced_stories)} stories, "
                      f"{len(p.silenced_jobs)} jobs recorded, not sent")
    held_text = f"; held (not sent yet): {' '.join(f'{k}={n}' for k, n in sorted(held.items()))}" if held else ""
    jobs_text = ""
    if p.jobs is not None:
        gates = " ".join(f"{gate}={n}" for gate, n in p.jobs.dropped_by_gate().items()) or "none"
        repost_text = f", {p.reposts} reposts" if p.reposts else ""
        jobs_text = f"; jobs: {len(p.jobs.kept)} fit your profile ({len(p.new_jobs)} new{repost_text}), dropped {gates}"
        if p.open_now or p.open_now_waiting:
            jobs_text += f"; open now: {len(p.open_now)} to send, {p.open_now_waiting} waiting"
    if p.marks:
        looked = [m for m in p.marks.values() if m.looked_up]
        boards = [m for m in looked if m.board is not None]
        fitting = [m for m in boards if m.fits]
        jobs_text += (f"; careers: {len(looked)} looked up, {len(boards)} boards, "
                      f"{len(fitting)} with roles that fit")
    if p.roundups is not None and (p.roundups.roundups or p.roundups.failed):
        r = p.roundups
        failed = f", {r.failed} could not be read" if r.failed else ""
        jobs_text += f"; roundups: {r.roundups} split into {r.rows} startups{failed}"
    if p.lists is not None:
        ls = p.lists
        failed = f", failed: {'; '.join(ls.failed)}" if ls.failed else ""
        waiting = f", {ls.waiting} due (dry-run reads none)" if ls.waiting else ""
        jobs_text += (f"; lists: {len(ls.read)} read, {ls.companies} companies, {ls.matched} match, "
                      f"{ls.added} new to discovery, {len(ls.new_signals)} new in portfolios"
                      + (f" (reshuffled, not sent: {', '.join(ls.reshuffled)})" if ls.reshuffled else "")
                      + f"{failed}{waiting}")
    if p.harvest is not None:
        h = p.harvest
        maps = f"sitemap read: {', '.join(h.sitemaps)}, " if h.sitemaps else ""
        extra = (f", {h.failed} failed" if h.failed else "") + (", out of time" if h.out_of_time else "")
        jobs_text += f"; portfolios: {maps}{h.pages_read} pages read, {h.boards_found} with a board, {h.waiting} waiting{extra}"
    if p.watch is not None:
        w = p.watch
        first = f" ({len(w.first_time)} first time)" if w.first_time else ""
        if getattr(w, "priority", 0):
            first += f", {w.priority} priority due"
        extra = (f", {len(w.failed)} failed" if w.failed else "") + (", out of time" if w.out_of_time else "")
        if getattr(w, "throttled", None):
            extra += f", 429 from {', '.join(w.throttled)} (stopped for this run)"
        jobs_text += f"; watch: {len(w.read)} of {w.due} due boards read{first}, {len(w.jobs)} jobs{extra}"
    if p.discovery is not None:
        d = p.discovery
        timing = ", out of time" if d.out_of_time else ""
        jobs_text += f"; discovery: {len(d.probed)} looked up, {len(d.found)} boards found, {d.waiting} waiting{timing}"
    avoided_text = f", {len(p.avoided)} avoided" if p.avoided else ""
    if p.hidden:
        why = Counter(reason for _, reason in p.hidden)
        jobs_text += f"; hidden stories: {len(p.hidden)} ({', '.join(f'{r} {n}' for r, n in sorted(why.items()))})"
    return (
        f"fetched {len(collected.signals)} signals from {ok} sources "
        f"({len(collected.failed)} failed, {len(collected.skipped)} skipped); "
        f"kept {len(result.kept)}; dropped {drops}; "
        f"{len(p.stories)} stories, {len(p.sector.dropped)} not tech{avoided_text} "
        f"({len(p.new)} new, {p.already_seen} already seen){jobs_text}{held_text}{first_text}"
    )
