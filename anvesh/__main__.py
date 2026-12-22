"""Command-line entry point: python -m anvesh <command>."""

import argparse
import re
import sys
from pathlib import Path

import httpx

from anvesh import __version__
from anvesh.check import run_check
from anvesh.config import ConfigError, load_filters, load_settings, load_sources
from anvesh.http import Http
from anvesh.dedupe import SeenStories
from anvesh.digest import build_messages, deliver, visible_length
from anvesh.profile import load_profile
from anvesh.roles import families_in, vetoed_in
from anvesh.titles import TitleFilter, record_excluded
from anvesh.dedupe import normalise_link
from anvesh.pipeline import all_sources_failed, run_pass, summary_line
from anvesh.state import State, to_iso, utc_now
from anvesh.telegram import Telegram, TelegramError

COMMANDS = {
    "run": "fetch sources, filter, score, send alerts and save state",
    "dry-run": "do everything except send to Telegram and write state",
    "check-sources": "call every URL in sources.yaml and print its status",
    "report": "show which score parts predicted the leads you acted on",
    "explain": "say whether a job title fits your profile.yaml, and why",
    "check-lists": "read the portfolio pages in sources.yaml company_lists and print what each one yields",
    "scout-lists": "find investors' portfolio pages (from a list of home pages) that Anvesh can read",
    "preview-picks": "print today's founder picks from the saved state (nothing sent, nothing saved)",
    "tracker": "jobs you tapped applied on, and per source how many were sent / applied / skipped",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anvesh",
        description="Radar for newly funded tech startups and the roles they are hiring for.",
    )
    parser.add_argument("--version", action="version", version=f"anvesh {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    commands = {}
    for name, help_text in COMMANDS.items():
        cmd = sub.add_parser(name, help=help_text, description=help_text)
        cmd.add_argument(
            "--config",
            default=".",
            help="folder with settings.yaml, sources.yaml and other config files (default: .)",
        )
        cmd.add_argument(
            "--state-dir",
            default="state",
            help="folder holding the JSONL state files (default: state)",
        )
        commands[name] = cmd
    commands["check-sources"].add_argument(
        "--all", action="store_true", help="also check sources with enabled: false"
    )
    commands["check-sources"].add_argument(
        "--only",
        metavar="NAMES",
        help="check only these sources, comma-separated (also when enabled: false), e.g. finsmes,eu_startups",
    )
    commands["check-sources"].add_argument(
        "--window",
        metavar="PERIOD",
        help="google_news look-back for this check only, e.g. 1d, 2d, 7d (sources.yaml is not changed)",
    )
    commands["check-lists"].add_argument(
        "--only", metavar="NAMES", help="check only these lists, comma-separated (also when enabled: false)"
    )
    commands["scout-lists"].add_argument(
        "--candidates", default=str(Path(__file__).resolve().parent.parent / "config" / "vc_candidates.yaml"),
        help="YAML list of {name, home, region} (default: config/vc_candidates.yaml in the code repo)")
    commands["scout-lists"].add_argument("--region", help="only investors of this region (IN, US, EU, ME, IL, SEA, CA, AU, APAC)")
    commands["scout-lists"].add_argument("--batch", type=int, help="only candidates of this batch (batch 1 = no batch key)")
    commands["scout-lists"].add_argument("--out", default="scouted_lists.yaml",
                                         help="file the ready company_lists entries are written to")
    commands["tracker"].add_argument("--days", type=int, default=30, help="look back this many days")
    commands["preview-picks"].add_argument("--show", type=int, default=15, help="how many ranked companies to print")
    commands["explain"].add_argument("titles", nargs="+", metavar="TITLE", help='job title in quotes, e.g. "Senior SRE"')
    return parser


def cmd_run(config_dir: str, state_dir: str, dry_run: bool) -> int:
    try:
        settings = load_settings(config_dir)
        sources = load_sources(config_dir)
        filters = load_filters(config_dir)
        profile = load_profile(config_dir)  # None: jobs are held, not filtered
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    state = State(state_dir, read_only=dry_run)
    runs = state.table("runs")
    now = utc_now()
    http = Http(cache=state.table("http_cache"), settings=settings.http)
    tap_failed = False
    if settings.digest.job_buttons and not dry_run:
        tap_failed = read_button_taps(state, now)

    seen = SeenStories(state.table("seen_stories"), filters.dedupe)
    result = run_pass(
        sources, filters, http, now, seen, settings.google_news.language, profile, state.table("seen_jobs"),
        known_sources=state.table("sources"), silent_first_run=settings.digest.silent_first_run,
        fetches=state.table("source_fetches"),
        careers=settings.careers, company_boards=state.table("company_boards"),
        board_queue=state.table("board_queue"), discover_boards=not dry_run,
        portfolio_pages=state.table("portfolio_pages"), roundup_cache=state.table("roundups"),
        list_state=state.table("company_lists"),
        enrich=settings.enrich, company_info=state.table("company_info"), digest=settings.digest,
    )
    excluded = state.table("excluded")
    if result.jobs is not None:
        record_excluded(excluded, result.jobs, now)  # dry-run: in memory only, never saved
    runs.upsert(
        to_iso(now),
        {
            "version": __version__,
            "dry_run": dry_run,
            "fetched": len(result.collected.signals),
            "kept": len(result.filtered.kept),
            "dropped": dict(result.filtered.dropped),
            "stories": len(result.stories),
            "new": len(result.new),
            "failed": result.collected.failed,
            "jobs_kept": len(result.jobs.kept) if result.jobs else None,
            "jobs_dropped": result.jobs.dropped_by_gate() if result.jobs else None,
        },
        now=now,
    )
    for _, error in sorted(result.collected.failed.items()):
        print(f"FAIL {error}", file=sys.stderr)
    print(summary_line(result))
    blind = all_sources_failed(result.collected)
    if blind:
        print(f"error: all {len(result.collected.failed)} sources failed; exit code 1 so the workflow alerts",
              file=sys.stderr)

    counts = {
        "new": len(result.new),
        "stories": len(result.stories),
        "fetched": len(result.collected.signals),
        "sources": len({s.source for s in result.collected.signals}),
    }
    messages, held_back = build_messages(result.new, counts, settings.digest, jobs=result.new_jobs, now=now,
                                         marks=result.marks, careers=settings.careers, watchlist=filters.watchlist,
                                         contacts=result.contacts,
                                         tags={**{s.name: s.tag for s in sources.sources if s.tag},
                                               **{c.name: c.tag() for c in sources.company_lists if c.announce}},
                                         job_contacts=result.job_contacts, open_now=result.open_now)
    if dry_run:
        shown: dict[str, int] = {}
        for signal in result.held:  # 3 samples per held source, to check the field mapping
            if shown.get(signal.source, 0) < 3:
                shown[signal.source] = shown.get(signal.source, 0) + 1
                company = f" · {signal.company}" if signal.company else ""
                print(f"[dry-run] held {signal.kind} [{signal.source}] {signal.title}{company} · "
                      f"{signal.published or 'no date'}\n    {signal.link}")
        for name, why in sorted(result.collected.skipped.items()):
            print(f"[dry-run] skipped {name}: {why}")
        if result.jobs is not None:
            print_jobs(result.jobs)
        print_source_ages(result.new, now)
        if result.discovery is not None:
            print(f"[dry-run] discovery skipped (runs only in run): {result.discovery.waiting} companies waiting")
        for story in result.sector.dropped:
            print(f"[dry-run] not tech, dropped: [{story.signal.source}] {story.signal.title}")
        for story, reason in result.avoided:
            print(f"[dry-run] avoided ({reason}): [{story.signal.source}] {story.signal.title}")
        for story, reason in result.hidden:
            print(f"[dry-run] hidden ({reason}): [{story.signal.source}] {story.signal.title}")
        for number, message in enumerate(messages, 1):
            print(f"\n[dry-run] message {number}/{len(messages)} ({visible_length(message.text)} chars, "
                  f"{len(message.stories)} stories, {len(message.jobs)} jobs) would be sent:\n{message.text}")
        if not messages:
            print("[dry-run] nothing new, nothing would be sent")
        if result.step_failures:
            print(f"[dry-run] steps failed: {', '.join(dict.fromkeys(result.step_failures))}")
        return 1 if blind else 0

    try:
        telegram = Telegram.from_env() if messages else None
    except TelegramError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1  # state not saved: nothing was delivered, so this run never happened
    seen_jobs = state.table("seen_jobs")
    jobs_sent: list = []

    def remember_job(job) -> None:
        seen_jobs.upsert(normalise_link(job.link), {"sent": to_iso(now)}, now=now)
        jobs_sent.append(job)

    keyboard, labels = None, {}
    if settings.digest.job_buttons:
        from anvesh import buttons

        button_table = state.table("job_buttons")

        def keyboard(message):
            for job in message.jobs:
                labels[normalise_link(job.link)] = message.jobs
            return buttons.keyboard(message.jobs)

        plain_remember = remember_job

        def remember_job(job) -> None:  # noqa: F811 - same, plus what the job's buttons stand for
            plain_remember(job)
            buttons.remember_button(button_table, job, labels.get(normalise_link(job.link), [job]), now)

    delivered, error = deliver(
        messages,
        send=lambda text, markup=None: (telegram.send(text, parse_mode="HTML", split=False, reply_markup=markup)
                                        if markup else telegram.send(text, parse_mode="HTML", split=False)),
        remember=lambda story: seen.remember(story, now=now),
        remember_job=remember_job,
        log=lambda line: print(line, file=sys.stderr),
        keyboard=keyboard,
    )
    runs.upsert(to_iso(now), {"delivered": delivered, "held_back": held_back, "jobs_sent": len(jobs_sent)}, now=now)
    for story in result.silenced_stories:  # first run of a new source: remembered as if sent
        seen.remember(story, now=now)
    for story, _ in result.hidden:  # story_fit: not worth a message, never judged again
        seen.remember(story, now=now)
    for job in result.silenced_jobs:
        seen_jobs.upsert(normalise_link(job.link), {"sent": to_iso(now), "silenced": True}, now=now)
    if tap_failed:
        result.step_failures.append("buttons")
    if profile is not None and settings.picks.enabled and error is None:
        picks_failed = send_picks(state, settings, profile, http, now, telegram)
        if picks_failed:
            result.step_failures.append("picks")
    excluded.prune(settings.state.excluded_days, now=now)
    state.save(settings.state.retention_days)
    if error is not None:
        print(f"error: {error}", file=sys.stderr)
        print(f"delivered {delivered} of {len(result.new)} stories and {len(jobs_sent)} of {len(result.new_jobs)} "
              "jobs; the rest come again next run", file=sys.stderr)
        return 1
    if messages:
        print(f"sent {len(messages)} message(s), {delivered} stories, {len(jobs_sent)} jobs")
    else:
        print("nothing new, nothing sent")
    if result.step_failures:  # alerts went out and state is saved; exit 3 only so the workflow's alert fires
        print(f"steps failed: {', '.join(dict.fromkeys(result.step_failures))} (run went on without them)",
              file=sys.stderr)
        return 3
    return 1 if blind else 0


def read_button_taps(state, now) -> bool:
    """Applied / skip taps since the last run (buttons.py). True if reading them failed (the run goes on)."""
    from anvesh.buttons import read_taps

    try:
        taps = read_taps(Telegram.from_env(), state.table("job_buttons"), state.table("tracker"),
                         state.table("telegram"), now)
        print(taps.text())
        return False
    except Exception as exc:  # noqa: BLE001 - never stops alerts; taps stay at Telegram for the next run
        print(f"FAIL step:buttons: {type(exc).__name__}: {exc}", file=sys.stderr)
        return True


def cmd_tracker(state_dir: str, days: int) -> int:
    """Jobs you tapped ✅ on, and per source: sent / applied / skipped."""
    from anvesh.buttons import tracker_report

    state = State(state_dir, read_only=True)
    print(tracker_report(state.table("tracker"), state.table("seen_jobs"), days, utc_now()))
    return 0


def send_picks(state, settings, profile, http, now, telegram) -> bool:
    """Founder picks, once a day (picks.due). True if the step failed (alerts already went out; run goes on)."""
    from anvesh.picks import due, make_picks, remember

    table = state.table("picks_sent")
    if not due(table, now, settings.picks):
        return False
    try:
        picks, text = make_picks(state, settings, profile, http, now)
        if not picks:
            remember(table, [], now)  # nothing worth picking today: try again tomorrow
            print("picks: none today")
            return False
        telegram = telegram or Telegram.from_env()
        telegram.send(text, parse_mode="HTML", split=False)
        remember(table, picks, now)
        print(f"picks: sent {len(picks)} ({', '.join(p.name for p in picks)})")
        return False
    except Exception as exc:  # noqa: BLE001 - an extra must never undo a delivered run
        import traceback
        traceback.print_exc(file=sys.stderr)
        print(f"FAIL step:picks: {type(exc).__name__}: {exc}", file=sys.stderr)
        return True


def cmd_preview_picks(config_dir: str, state_dir: str, show: int) -> int:
    """Print today's founder picks from the saved state (no lookups, nothing sent, state untouched)."""
    from anvesh.picks import avoider, rank, recently_picked

    try:
        settings = load_settings(config_dir)
        profile = load_profile(config_dir)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if profile is None:
        print("error: picks need profile.yaml", file=sys.stderr)
        return 2
    state = State(state_dir, read_only=True)
    now = utc_now()
    p = settings.picks
    ranked = rank(state.table("board_queue"), state.table("company_boards"), state.table("source_fetches"),
                  state.table("company_info"), profile, p, now,
                  recently_picked(state.table("picks_sent"), now, p.repeat_days), avoider(profile))
    print(f"{len(ranked)} candidates with an infra signal (window {p.window_days} d, min score {p.min_score}); "
          f"top {show}, the first {p.count} would be sent:")
    for n, pick in enumerate(ranked[:show], 1):
        board = f"{pick.board_label} {pick.board_url}" if pick.board_url else "no board"
        print(f"{n:>2}. {pick.score:>2}  {pick.name}  ·  {'; '.join(pick.reasons)}  ·  {board}")
    return 0


def print_source_ages(stories, now) -> None:
    """dry-run: how old each source's news is when Anvesh sees it (median hours over this run's new stories).
    A source that is always many hours behind is worth replacing with a faster direct feed."""
    from statistics import median

    from anvesh.state import from_iso

    ages: dict[str, list[float]] = {}
    for story in stories:
        for signal in story.signals or [story.signal]:
            if signal.published:
                ages.setdefault(signal.source, []).append((now - from_iso(signal.published)).total_seconds() / 3600)
    if ages:
        parts = [f"{name} {median(hours):.0f}h ({len(hours)})" for name, hours in sorted(ages.items())]
        print(f"[dry-run] age of new stories by source, median (count): {', '.join(parts)}")


def print_jobs(jobs, samples: int = 3, max_kept: int = 50) -> None:
    """dry-run: every job that fits (up to max_kept), then a few dropped ones per reason."""
    for signal, decision in jobs.kept[:max_kept]:
        company = f" · {signal.company}" if signal.company else ""
        where = f" · {signal.location or 'location not stated'}"
        print(f"[dry-run] job fits [{signal.source}] {signal.title}{company}{where} · {decision.reason}\n    {signal.link}")
    if len(jobs.kept) > max_kept:
        print(f"[dry-run] ... and {len(jobs.kept) - max_kept} more jobs that fit")
    shown: dict[str, int] = {}
    for signal, decision in jobs.dropped:
        if shown.get(decision.gate, 0) < samples:
            shown[decision.gate] = shown.get(decision.gate, 0) + 1
            print(f"[dry-run] job dropped [{signal.source}] {signal.title} · {decision.reason}")


def cmd_check_sources(
    config_dir: str, include_disabled: bool, only: str | None = None, window: str | None = None
) -> int:
    try:
        settings = load_settings(config_dir)
        config = load_sources(config_dir)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    names = [n.strip() for n in only.split(",") if n.strip()] if only else None
    if window is not None and not re.fullmatch(r"\d+[hdmy]", window):
        print(f'error: --window must look like 1d, 7d or 12h, not "{window}"', file=sys.stderr)
        return 2
    http = Http(settings=settings.http)
    try:
        results = run_check(
            config,
            http,
            include_disabled=include_disabled,
            language=settings.google_news.language,
            only=names,
            window=window,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 1 if any(r.verdict == "FAIL" for r in results) else 0


def cmd_check_lists(config_dir: str, only: str | None = None) -> int:
    """Read each company list now (robots.txt respected; state untouched) and print how many companies it yields,
    how many pass `where`, and a few names: the check to run before a new list goes live."""
    from anvesh.company_lists import matches, parse_page
    from anvesh.enrich import Robots

    try:
        settings = load_settings(config_dir)
        config = load_sources(config_dir)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    names = {n.strip() for n in only.split(",") if n.strip()} if only else None
    lists = [x for x in config.company_lists if (x.name in names if names else x.enabled)]
    if names and len(lists) != len(names):
        print(f"error: unknown list(s): {', '.join(sorted(names - {x.name for x in lists}))}", file=sys.stderr)
        return 2
    http = Http(settings=settings.http)
    robots = Robots(http)
    failed = 0
    for lst in lists:
        if not robots.allowed(lst.url):
            print(f"FAIL {lst.name}: robots.txt disallows {lst.url}")
            failed += 1
            continue
        try:
            response = http.get(lst.url)
        except httpx.HTTPError as exc:
            print(f"FAIL {lst.name}: {type(exc).__name__}")
            failed += 1
            continue
        rows = parse_page(lst, response.text) if response.status_code == 200 else []
        if not rows:
            print(f"FAIL {lst.name}: HTTP {response.status_code}, no companies found")
            failed += 1
            continue
        kept = [r for r in rows if r.get("name") and matches(r, lst.where)]
        sample = ", ".join(r["name"] + (f" ({r['website']})" if r.get("website") else "") for r in kept[:4])
        print(f"OK   {lst.name}: {len(rows)} companies, {len(kept)} kept; e.g. {sample}")
    return 1 if failed else 0


def cmd_scout_lists(config_dir: str, candidates: str, region: str | None, out: str, batch: int | None = None) -> int:
    """Look for a readable portfolio page for every candidate investor not already in company_lists/portfolios;
    print one line per investor and write the found ones as company_lists entries (enabled: false) to `out`."""
    import yaml

    from anvesh.company_lists import site_of
    from anvesh.enrich import Robots
    from anvesh.scout import scout

    try:
        settings = load_settings(config_dir)
        config = load_sources(config_dir)
        people = yaml.safe_load(Path(candidates).read_text(encoding="utf-8")) or []
    except (ConfigError, OSError, yaml.YAMLError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    known = {site_of(x.url) for x in config.company_lists} | {site_of(p.sitemap or p.pages[0]) for p in config.portfolios}
    todo = [c for c in people if (not region or str(c.get("region", "")).upper() == region.upper())
            and (batch is None or int(c.get("batch", 1)) == batch)]
    http = Http(settings=settings.http)
    robots = Robots(http)
    today = utc_now().date().isoformat()
    found, counts = [], {}
    for c in todo:
        r = scout(c["name"], c["home"], http, robots, str(c.get("region", "")), known)
        counts[r.status] = counts.get(r.status, 0) + 1
        if r.best:
            b = r.best
            print(f"OK      {r.name}: {b.count} via {b.format} {b.url}; e.g. {', '.join(b.sample[:4])}", flush=True)
            found.append(r.entry(today))
        else:
            print(f"{r.status.upper():7s} {r.name}" + (f": {'; '.join(r.tried)}" if r.tried else ""), flush=True)
    Path(out).write_text("\n".join(found) + ("\n" if found else ""), encoding="utf-8")
    print(f"{len(todo)} investors: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
          + f"; {len(found)} entries written to {out}")
    return 0


def cmd_explain(config_dir: str, titles: list[str]) -> int:
    """Print how each title is judged against profile.yaml. Exit 0 if all kept, 1 if any dropped."""
    try:
        profile = load_profile(config_dir)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if profile is None:
        print(
            f"error: no profile.yaml in {config_dir}. Copy config/profile.example.yaml there and edit it.",
            file=sys.stderr,
        )
        return 2
    years = profile.experience_years
    print(f"profile: roles {', '.join(profile.roles)} | {years} year{'s' if years != 1 else ''} experience")
    title_filter = TitleFilter(profile)
    all_kept = True
    for title in titles:
        decision = title_filter.decide(title)
        found = families_in(title)
        families = ", ".join(f"{f} ('{w}')" for f, w in found.items()) or "none"
        print(f"\n{'✓' if decision.kept else '✗'} {title}")
        print(f"  families: {families}")
        for word, veto in vetoed_in(title):
            print(f"  ignored '{word}': '{veto}' in the title means another kind of job")
        print(f"  {decision.reason}")
        all_kept = all_kept and decision.kept
    return 0 if all_kept else 1


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 1
    if args.command in ("run", "dry-run"):
        return cmd_run(args.config, args.state_dir, dry_run=args.command == "dry-run")
    if args.command == "check-sources":
        return cmd_check_sources(args.config, args.all, args.only, args.window)
    if args.command == "check-lists":
        return cmd_check_lists(args.config, args.only)
    if args.command == "scout-lists":
        return cmd_scout_lists(args.config, args.candidates, args.region, args.out, args.batch)
    if args.command == "explain":
        return cmd_explain(args.config, args.titles)
    if args.command == "tracker":
        return cmd_tracker(args.state_dir, args.days)
    if args.command == "preview-picks":
        return cmd_preview_picks(args.config, args.state_dir, args.show)
    print(f"{args.command}: not implemented yet (config={args.config}, state-dir={args.state_dir})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
