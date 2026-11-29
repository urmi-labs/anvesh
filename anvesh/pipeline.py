"""One radar pass: fetch every enabled source, then pre-filter what came back.

Later steps (dedupe, digest) plug in after filter. A broken source never stops
the run: its error is recorded and the other sources still run.
"""

import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from anvesh.adapters import IMPLEMENTED, SourceError, fetch
from anvesh.dedupe import SeenStories, Story, dedupe, normalise_link
from anvesh.sector import SectorResult, filter_sector
from anvesh.config import FiltersConfig, SourcesConfig
from anvesh.filters import FilterResult, apply_filters
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.titles import Freshness, JobsResult, TitleFilter, filter_jobs


@dataclass
class Collected:
    signals: list[Signal] = field(default_factory=list)
    ok: list[str] = field(default_factory=list)  # sources that answered (304 "unchanged" counts)
    failed: dict[str, str] = field(default_factory=dict)  # source name -> error
    skipped: dict[str, str] = field(default_factory=dict)  # source name -> why


def collect(sources: SourcesConfig, http: Http, language: str = "en") -> Collected:
    """Fetch every enabled source.

    Skipped (not failed): sources missing a needed env var, and sources whose adapter
    is not built yet. "failed" is kept for real breakage, so it stays worth reading.
    """
    out = Collected()
    for source in sources.enabled():
        if source.adapter not in IMPLEMENTED:
            out.skipped[source.name] = f"adapter '{source.adapter}' not built yet"
            continue
        missing = [name for name in source.needs if not os.environ.get(name)]
        if missing:
            out.skipped[source.name] = f"needs {', '.join(missing)}"
            continue
        try:
            out.signals.extend(fetch(source, http, language))
            out.ok.append(source.name)
        except SourceError as exc:
            out.failed[source.name] = str(exc)
    return out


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


def run_pass(
    sources: SourcesConfig,
    filters: FiltersConfig,
    http: Http,
    now: datetime,
    seen: SeenStories | None = None,
    language: str = "en",
    profile: Profile | None = None,
    seen_jobs=None,
) -> Pass:
    """fetch -> 24h + funding filter -> dedupe -> tech only -> drop stories delivered before."""
    collected = collect(sources, http, language)
    funding = [s for s in collected.signals if s.kind == "funding"]
    held = [s for s in collected.signals if s.kind != "funding"]
    jobs = None
    if profile is not None:
        freshness = Freshness(now, filters.jobs.hours, {s.name: s.lag_hours for s in sources.sources}, seen_jobs)
        jobs = filter_jobs([s for s in held if s.kind == "job"], TitleFilter(profile), freshness)
        held = [s for s in held if s.kind != "job"]
    filtered = apply_filters(funding, sources.sources, filters, now)
    stories = dedupe(filtered.kept, filters.dedupe)
    sector = filter_sector(stories, filters.sector)
    new = [s for s in sector.kept if seen is None or seen.match(s) is None]
    new_jobs = unsent_jobs(jobs, seen_jobs) if jobs is not None else []
    return Pass(collected, held, filtered, stories, sector, new, len(sector.kept) - len(new), jobs, new_jobs)


def unsent_jobs(jobs: JobsResult, seen_jobs=None) -> list[Signal]:
    """Jobs that fit and have no `sent` time in seen_jobs. One per link (arbeitnow and arbeitnow_uk
    can list the same job). Newest posted first; jobs without a date after them, in source order."""
    out: dict[str, Signal] = {}
    for signal, _ in jobs.kept:
        key = normalise_link(signal.link)
        record = seen_jobs.get(key) if seen_jobs is not None else None
        if key in out or (record and record.get("sent")):
            continue
        out[key] = signal
    dated = sorted((s for s in out.values() if s.published), key=lambda s: s.published, reverse=True)
    return dated + [s for s in out.values() if not s.published]


def summary_line(p: Pass) -> str:
    """e.g. 'fetched 467 signals from 16 sources (0 failed, 8 skipped); kept 115; dropped ...;
    33 stories, 3 not tech (30 new, 0 already seen)'"""
    collected, result = p.collected, p.filtered
    ok = len({s.source for s in collected.signals})
    drops = " ".join(f"{reason}={n}" for reason, n in sorted(result.dropped.items())) or "none"
    held = Counter(s.kind for s in p.held)
    held_text = f"; held (not sent yet): {' '.join(f'{k}={n}' for k, n in sorted(held.items()))}" if held else ""
    jobs_text = ""
    if p.jobs is not None:
        gates = " ".join(f"{gate}={n}" for gate, n in p.jobs.dropped_by_gate().items()) or "none"
        jobs_text = f"; jobs: {len(p.jobs.kept)} fit your profile ({len(p.new_jobs)} new), dropped {gates}"
    return (
        f"fetched {len(collected.signals)} signals from {ok} sources "
        f"({len(collected.failed)} failed, {len(collected.skipped)} skipped); "
        f"kept {len(result.kept)}; dropped {drops}; "
        f"{len(p.stories)} stories, {len(p.sector.dropped)} not tech "
        f"({len(p.new)} new, {p.already_seen} already seen){jobs_text}{held_text}"
    )
