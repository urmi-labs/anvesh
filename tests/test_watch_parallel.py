"""Board watch reads different job systems at the same time; the per-site gap still holds."""

import threading
import time
from datetime import UTC, datetime

import httpx

from anvesh.config import CareersSettings, HttpSettings
from anvesh.http import Http
from anvesh.state import State, to_iso
from anvesh.watch import watch_boards

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
ASHBY = {"jobs": [{"title": "Platform Engineer", "jobUrl": "https://jobs.ashbyhq.com/x/1",
                   "publishedAt": "2026-12-02T09:00:00Z", "descriptionPlain": "", "location": "Remote"}]}
GREENHOUSE = {"jobs": [{"title": "SRE", "absolute_url": "https://boards.greenhouse.io/x/jobs/1",
                        "updated_at": "2026-12-02T09:00:00Z", "location": {"name": "Remote"}, "content": ""}]}


def board_cache(state):
    cache = state.table("company_boards")
    for name, ats in [("alpha", "ashby"), ("beta", "ashby"), ("gamma", "greenhouse"), ("delta", "greenhouse")]:
        cache.upsert(name, {"name": name.title(), "ats": ats, "slug": name, "verified": True,
                            "checked": to_iso(NOW), "none": False}, now=NOW)
    return cache


def handler_with(on_request=lambda request: None):
    def handler(request):
        on_request(request)
        if "ashbyhq" in request.url.host:
            return httpx.Response(200, json=ASHBY)
        if request.url.path.endswith("/jobs"):
            return httpx.Response(200, json=GREENHOUSE)
        return httpx.Response(200, json={"name": "x"})  # greenhouse board name lookup

    return handler


def http_for(handler, gap=0.0):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Http(client=client, user_agent="t", settings=HttpSettings(min_interval_per_host_seconds=gap))


def test_parallel_reads_the_same_boards_in_the_same_order(tmp_path):
    one = watch_boards(board_cache(State(tmp_path / "a")), http_for(handler_with()),
                       CareersSettings(watch_workers=1), NOW, State(tmp_path / "a").table("source_fetches"))
    many = watch_boards(board_cache(State(tmp_path / "b")), http_for(handler_with()),
                        CareersSettings(watch_workers=4), NOW, State(tmp_path / "b").table("source_fetches"))
    assert one.read == many.read and len(many.read) == 4 and not many.out_of_time
    assert [j.title for j in one.jobs] == [j.title for j in many.jobs]
    assert sorted({j.title for j in many.jobs}) == ["Platform Engineer", "SRE"]


def test_two_job_systems_are_read_at_the_same_time(tmp_path):
    barrier = threading.Barrier(2, timeout=5)  # breaks unless an Ashby and a Greenhouse request overlap
    hosts_met = set()

    def meet(request):
        host = request.url.host
        if host not in hosts_met:
            hosts_met.add(host)
            barrier.wait()

    state = State(tmp_path)
    result = watch_boards(board_cache(state), http_for(handler_with(meet)), CareersSettings(watch_workers=2),
                          NOW, state.table("source_fetches"))
    assert not barrier.broken and len(result.read) == 4


def test_per_site_gap_holds_across_threads():
    gap = 0.05
    times = []
    lock = threading.Lock()

    def handler(request):
        with lock:
            times.append(time.monotonic())
        return httpx.Response(200, text="ok")

    http = http_for(handler, gap=gap)
    threads = [threading.Thread(target=http.get, args=("https://same.example/x",)) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    times.sort()
    assert len(times) == 4
    assert all(b - a >= gap * 0.9 for a, b in zip(times, times[1:]))
