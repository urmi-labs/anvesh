"""2026-12-17: board watch ran out of time every run. Ashby (1,392 boards) and Greenhouse (2 requests a board) were
each read by one thread behind the 1 s per-host gap, so ~300 cold boards went 24-48 h unread. Now: per-host gaps
(http.host_gaps), several threads per job system (careers.watch_threads_per_ats), and a 429 is never a read."""

from datetime import UTC, datetime

import httpx

from anvesh.careers import find_board
from anvesh.config import CareersSettings, HttpSettings
from anvesh.http import Http
from anvesh.state import State
from anvesh.watch import watch_boards

NOW = datetime(2026, 12, 17, 10, 17, tzinfo=UTC)
ASHBY = {"jobs": [{"title": "DevOps Engineer", "jobUrl": "https://jobs.ashbyhq.com/x/1", "publishedAt": "2026-12-17T09:00:00Z",
                   "location": "Remote", "isRemote": True, "isListed": True}], "apiVersion": "1"}


def make_http(handler, **settings):
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)),
                settings=HttpSettings(backoff_seconds=[0, 0], **settings), sleep=lambda s: None)


def boards(state, n):
    table = state.table("company_boards")
    for i in range(n):
        table.upsert(f"co{i}", {"ats": "ashby", "slug": f"co{i}", "name": f"Co{i}", "verified": True}, now=NOW)
    return table


def test_host_gap_override_is_used():
    waits = []
    http = Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))),
                settings=HttpSettings(host_gaps={"api.ashbyhq.com": 0.25}), sleep=waits.append, clock=lambda: 100.0)
    http.get("https://api.ashbyhq.com/a")
    http.get("https://api.ashbyhq.com/b")
    http.get("https://other.example/a")
    http.get("https://other.example/b")
    assert waits == [0.25, 1.0]


def test_429_stops_the_job_system_and_marks_nothing_read(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) >= 3:
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, json=ASHBY)

    state = State(tmp_path)
    table = boards(state, 10)
    fetches = state.table("source_fetches")
    settings = CareersSettings(watch_seconds=600, watch_max_boards=50, watch_cold_interval_minutes=0)
    http = make_http(handler, retries=0)
    result = watch_boards(table, http, settings, NOW, fetches)
    assert len(result.read) == 2 and result.throttled == ["ashby"]
    assert len(result.failed) == 1  # the throttled board: due again next run
    assert len(calls) == 3  # stopped at the first 429, no hammering
    assert len([k for k in fetches.records if k.startswith("board:")]) == 2


def test_threads_per_ats_reads_every_board_once(tmp_path):
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json=ASHBY)

    state = State(tmp_path)
    table = boards(state, 30)
    settings = CareersSettings(watch_seconds=600, watch_max_boards=50, watch_cold_interval_minutes=0,
                               watch_threads_per_ats={"ashby": 3})
    result = watch_boards(table, make_http(handler, host_gaps={"api.ashbyhq.com": 0}), settings, NOW,
                          state.table("source_fetches"))
    assert len(result.read) == 30 and len(seen) == 30 and len(set(seen)) == 30


def test_discovery_429_is_not_cached_as_no_board(tmp_path):
    http = make_http(lambda r: httpx.Response(429, text="slow down"), retries=0)
    cache = State(tmp_path).table("company_boards")
    assert find_board("Lupa Labs", http, cache, NOW, ["ashby", "greenhouse"]) is None
    assert cache.get("lupa labs") is None  # tried again next run, not "none" for 30 days
