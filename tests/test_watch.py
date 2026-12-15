"""Board watch step c: found boards are read each run and their new jobs go the normal job path."""

from datetime import UTC, datetime, timedelta

import httpx
from test_discovery import make_http, yc_sources  # pytest puts tests/ on the import path

from anvesh.config import CareersSettings, DigestSettings, FiltersConfig, SourcesConfig
from anvesh.digest import build_messages
from anvesh.http import Http
from anvesh.pipeline import run_pass, summary_line
from anvesh.profile import Profile
from anvesh.state import State, to_iso
from anvesh.watch import watch_boards, watched_boards

# test_careers ASHBY: board "lupa" has "Platform Engineer", publishedAt 2026-11-28T09:00:00Z, remote
NOW = datetime(2026, 11, 28, 20, 0, tzinfo=UTC)  # 11 h after the Lupa job was posted
ME = Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1, "based_in": "india",
                             "locations": ["india", "remote"], "visa": True})


def boards(state):
    cache = state.table("company_boards")
    cache.upsert("lupa labs inc", {"name": "Lupa Labs Inc", "ats": "ashby", "slug": "lupa", "verified": True,
                                   "checked": to_iso(NOW), "none": False}, now=NOW)
    cache.upsert("sooner", {"name": "Sooner", "ats": "lever", "slug": "sooner", "verified": False,
                            "checked": to_iso(NOW), "none": False}, now=NOW)
    cache.upsert("nowhere labs", {"none": True, "checked": to_iso(NOW)}, now=NOW)
    return cache


def test_only_verified_boards_are_watched_by_default(tmp_path):
    cache = boards(State(tmp_path))
    assert [k for k, _ in watched_boards(cache, CareersSettings())] == ["lupa labs inc"]
    assert len(watched_boards(cache, CareersSettings(watch_unverified=True))) == 2


def test_first_read_then_interval_then_again(tmp_path):
    state = State(tmp_path)
    cache, fetches = boards(state), state.table("source_fetches")
    first = watch_boards(cache, make_http(), CareersSettings(), NOW, fetches)
    assert first.read == ["ashby:lupa"] and first.first_time == {"ashby:lupa"}
    assert [j.title for j in first.jobs] == ["Platform Engineer"] and first.jobs[0].company == "Lupa Labs Inc"
    calls = []
    soon = watch_boards(cache, make_http(calls), CareersSettings(), NOW + timedelta(minutes=30), fetches)
    assert soon.read == [] and soon.due == 0 and calls == []  # read 30 min ago, interval 120
    flat = CareersSettings(watch_cold_interval_minutes=0)  # no tiers: found lately is not priority (2026-12-15)
    later = watch_boards(cache, make_http(), flat, NOW + timedelta(hours=3), fetches)
    assert later.read == ["ashby:lupa"] and later.first_time == set()


def test_caps_time_and_network_errors(tmp_path):
    state = State(tmp_path)
    cache, fetches = boards(state), state.table("source_fetches")
    settings = CareersSettings(watch_unverified=True, watch_workers=1,  # fake clock: one thread, fixed order
                               watch_cold_interval_minutes=0)  # no tiers: the run 3 h later reads both again
    ticks = iter([0, 0, 200])
    timed = watch_boards(cache, make_http(), settings, NOW, fetches, clock=lambda: next(ticks))
    assert len(timed.read) == 1 and timed.out_of_time and timed.due == 2
    broken = Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(
        httpx.ConnectError("down")))), user_agent="t", sleep=lambda s: None)
    failed = watch_boards(cache, broken, settings, NOW + timedelta(hours=3), fetches)
    assert failed.read == [] and len(failed.failed) == 2
    assert "board:lever:sooner" not in fetches  # never read: tried first again next run


def run(state, now):
    """Only board watch: no sources (so no marks re-checking boards)."""
    return run_pass(SourcesConfig(sources=[]), FiltersConfig(), make_http(), now, profile=ME,
                    known_sources=state.table("sources"),
                    seen_jobs=state.table("seen_jobs"), fetches=state.table("source_fetches"),
                    careers=CareersSettings(discover_per_run=0), company_boards=state.table("company_boards"),
                    seen=None)


def test_run_pass_first_read_sends_fresh_jobs_then_new_ones(tmp_path):
    state = State(tmp_path)
    boards(state)
    first = run(state, NOW)  # a board read for the first time is not silenced (2026-12-07): fresh jobs are new
    assert [j.title for j in first.new_jobs] == ["Platform Engineer"] and first.silenced_jobs == []
    assert "watch: 1 of 1 due boards read (1 first time), 1 priority due, 1 jobs" in summary_line(first)
    seen_jobs = state.table("seen_jobs")
    for job in first.new_jobs:  # what `anvesh run` does once a job is delivered
        seen_jobs.upsert(job.link.rstrip("/"), {"sent": to_iso(NOW)}, now=NOW)
    # a new job appears on the board 3 hours later
    from test_careers import ASHBY
    ASHBY["/posting-api/job-board/lupa"]["jobs"].append(
        {"title": "Site Reliability Engineer", "jobUrl": "https://jobs.ashbyhq.com/lupa/2", "location": "Remote",
         "isRemote": True, "publishedAt": to_iso(NOW + timedelta(hours=2)), "descriptionPlain": "Keep robots up."})
    try:
        second = run(state, NOW + timedelta(hours=3))
    finally:
        ASHBY["/posting-api/job-board/lupa"]["jobs"].pop()
    assert [j.title for j in second.new_jobs] == ["Site Reliability Engineer"]
    assert second.silenced_jobs == [] and second.new_jobs[0].company == "Lupa Labs Inc"


def run_open(state, now, digest=None):
    return run_pass(SourcesConfig(sources=[]), FiltersConfig(), make_http(), now, profile=ME,
                    known_sources=state.table("sources"),
                    seen_jobs=state.table("seen_jobs"), fetches=state.table("source_fetches"),
                    careers=CareersSettings(discover_per_run=0), company_boards=state.table("company_boards"),
                    seen=None, digest=digest or DigestSettings())


def test_open_now_sends_an_older_board_job_once(tmp_path):
    state = State(tmp_path)
    boards(state)
    later = NOW + timedelta(days=3)  # the Lupa job is 3 days old: past the 24h rule, still on the board
    abroad = DigestSettings(open_now_abroad=True)  # the Lupa job says only "Remote"
    p = run_open(state, later, abroad)
    assert p.new_jobs == [] and [j.title for j in p.open_now] == ["Platform Engineer"]
    assert "open now: 1 to send, 0 waiting" in summary_line(p)
    messages, _ = build_messages([], {"new": 0, "stories": 0, "fetched": 0, "sources": 0}, DigestSettings(),
                                 open_now=p.open_now, now=later)
    assert len(messages) == 1 and messages[0].text.startswith("<b>Open now at startups, not new: 1</b>")
    assert messages[0].jobs == p.open_now
    state.table("seen_jobs").upsert("https://jobs.ashbyhq.com/lupa/1", {"sent": to_iso(later)}, now=later)
    again = run_open(state, later + timedelta(hours=3), abroad)
    assert again.open_now == [] and again.new_jobs == []  # sent once, never again


def test_open_now_limits_and_switch(tmp_path):
    state = State(tmp_path)
    boards(state)
    later = NOW + timedelta(days=3)
    assert run_open(state, later, DigestSettings(open_now=False)).open_now == []
    state2 = State(tmp_path / "b")
    boards(state2)
    old = run_open(state2, NOW + timedelta(days=90), DigestSettings(open_now_max_days=60))
    assert old.open_now == [] and old.open_now_waiting == 0  # posted 90 days ago: too old even for open now


def test_open_now_caps_per_company_and_run():
    from anvesh.pipeline import open_now_jobs
    from anvesh.signals import Signal
    from anvesh.titles import Decision, JobsResult

    def job(n, company, source="ashby:x", hours=48):
        return Signal(source=source, title=f"SRE {n}", link=f"https://j.example/{company}/{n}", publisher="ashby",
                      published=to_iso(NOW - timedelta(hours=hours + n)), region="GLOBAL", summary="",
                      kind="job", company=company)
    old = Decision(False, "too_old", word="24h", age_hours=48)
    dropped = [(job(n, "Big"), old) for n in range(5)] + [(job(n, "Small"), old) for n in range(2)]
    dropped += [(job(9, "Agg", source="adzuna_in_sre"), old)]  # a job board, not a careers board: never open now
    dropped += [(job(8, "Big2"), Decision(False, "seniority", word="senior"))]  # failed another check
    chosen, waiting = open_now_jobs(JobsResult(kept=[], dropped=dropped), None, [], NOW,
                                    DigestSettings(open_now_per_company=2, open_now_per_run=3))
    assert [j.company for j in chosen] == ["Big", "Small", "Big"] and waiting == 4


def test_watch_off(tmp_path):
    state = State(tmp_path)
    boards(state)
    p = run_pass(yc_sources(), FiltersConfig(), make_http(), NOW, profile=ME, careers=CareersSettings(
        watch_boards=False, discover_per_run=0), company_boards=state.table("company_boards"))
    assert p.watch is None


def test_legal_words_do_not_block_verification():
    from anvesh.careers import _named_in_jobs, _same_name, name_words
    from anvesh.signals import Signal
    assert name_words("Lupa Labs, Inc.") == ["lupa", "labs"] and name_words("Acme Pvt Ltd") == ["acme"]
    assert name_words("Inc") == ["inc"]  # nothing else left: keep it
    job = Signal("ashby:lupa", "Platform Engineer", "https://x/1", "Ashby", None, "GLOBAL", "Lupa Labs builds robots.")
    assert _named_in_jobs("Lupa Labs Inc", [job]) and not _named_in_jobs("Lupa Robotics Inc", [job])
    assert _same_name("Trella Inc", "Trella") and not _same_name("Embo Inc", "Embodied Robotics")


def test_unverified_board_does_not_stop_the_search(tmp_path):
    """Live 2026-11-30: Workable '10x-dental' is Cognizant's (0 jobs) and hid the real board elsewhere."""
    import json as _json

    from anvesh.careers import find_board, is_fresh

    def handler(request):
        host, path = request.url.host, request.url.path
        if host == "apply.workable.com" and path.endswith("/10x-dental"):
            return httpx.Response(200, content=_json.dumps({"name": "Cognizant Technology Solutions", "jobs": []}))
        if host == "10x-dental.recruitee.com":
            return httpx.Response(200, content=_json.dumps({"offers": [
                {"title": "DevOps Engineer", "careers_url": "https://10x-dental.recruitee.com/o/devops",
                 "company_name": "10x Dental", "location": "Remote", "published_at": "2026-11-29 10:00:00 UTC"}]}))
        return httpx.Response(404)

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    cache = State(tmp_path).table("company_boards")
    board = find_board("10x Dental", http, cache, NOW)
    assert board is not None and (board.ats, board.verified) == ("recruitee", True)
    assert cache.get("10x dental")["jobs"] == 1
    old = {"name": "10x Dental", "ats": "workable", "slug": "10x-dental", "verified": False, "none": False,
           "checked": to_iso(NOW)}
    assert not is_fresh(old, NOW)  # saved before this fix: looked up again
    assert is_fresh({**old, "jobs": 3}, NOW)


def test_watch_companies_are_read_once_and_trusted(tmp_path):
    from anvesh.config import WatchCompany
    state = State(tmp_path)
    cache, fetches = boards(state), state.table("source_fetches")
    extra = [WatchCompany(name="Sooner", ats="lever", slug="sooner"),  # unverified in the cache, but picked by me
             WatchCompany(name="Lupa", ats="ashby", slug="lupa")]  # also found by discovery: read once
    w = watch_boards(cache, make_http(), CareersSettings(), NOW, fetches, extra=extra)
    assert sorted(w.read) == ["ashby:lupa", "lever:sooner"]
    assert {j.company for j in w.jobs} == {"Sooner", "Lupa"}


def test_watch_companies_config():
    import pytest
    with pytest.raises(ValueError):
        SourcesConfig.model_validate({"sources": [], "watch_companies": [{"name": "X", "ats": "taleo", "slug": "x"}]})
    with pytest.raises(ValueError):
        SourcesConfig.model_validate({"sources": [], "watch_companies": [{"name": "X", "ats": "ashby", "slug": "a b"}]})
    ok = SourcesConfig.model_validate({"sources": [], "watch_companies": [{"name": "X", "ats": "ashby", "slug": "x"}]})
    assert ok.watch_companies[0].slug == "x"


def test_run_pass_watches_listed_companies_without_company_boards():
    sources = SourcesConfig.model_validate({"sources": [], "watch_companies": [
        {"name": "Lupa", "ats": "ashby", "slug": "lupa"}]})
    p = run_pass(sources, FiltersConfig(), make_http(), NOW, profile=ME, careers=CareersSettings())
    assert p.watch.read == ["ashby:lupa"] and [j.title for j in p.new_jobs] == ["Platform Engineer"]


def test_open_now_only_where_you_work():
    from anvesh.pipeline import open_now_jobs
    from anvesh.signals import Signal
    from anvesh.titles import Decision, JobsResult, TitleFilter

    def job(n, location):
        return Signal(source="ashby:x", title=f"SRE {n}", link=f"https://j.example/{n}", publisher="ashby",
                      published=to_iso(NOW - timedelta(hours=48 + n)), region="GLOBAL", summary="", kind="job",
                      company=f"C{n}", location=location)
    old = Decision(False, "too_old", word="24h", age_hours=48)
    places = ["San Francisco", "Bengaluru", "Remote, AMER", "Remote - India", "London", "Remote", "Pune, India",
              "Anywhere", "Cambridge"]
    dropped = [(job(n, where), old) for n, where in enumerate(places)]
    me = TitleFilter(ME)
    chosen, _ = open_now_jobs(JobsResult(kept=[], dropped=dropped), None, [], NOW, DigestSettings(), me.clearly_mine)
    assert [j.location for j in chosen] == ["Bengaluru", "Remote - India", "Pune, India", "Anywhere"]
    every, _ = open_now_jobs(JobsResult(kept=[], dropped=dropped), None, [], NOW, DigestSettings())
    assert len(every) == len(places)  # open_now_abroad: true passes no check
