"""Board watch step b: discovery queue (board_queue) looked up a few companies per run."""

import json
from datetime import UTC, datetime, timedelta

import httpx
from test_careers import ASHBY, GREENHOUSE, LEVER, ME  # pytest puts tests/ on the import path

from anvesh.careers import find_board
from anvesh.config import CareersSettings, FiltersConfig, HttpSettings, SourcesConfig
from anvesh.dedupe import Story
from anvesh.discovery import discover, enqueue, pending
from anvesh.http import Http
from anvesh.pipeline import run_pass, summary_line
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.state import State, to_iso

NOW = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)
YC_URL = "https://yc-oss.github.io/api/companies/hiring.json"
YC = [
    {"name": "Lupa Labs Inc", "slug": "lupa-labs", "website": "https://lupa.ai", "one_liner": "Robots",
     "batch": "Fall 2025", "status": "Active", "url": "https://www.ycombinator.com/companies/lupa-labs"},
    {"name": "Trella", "slug": "trella", "website": "https://trella.app", "one_liner": "Trucking",
     "batch": "Winter 2026", "status": "Active", "url": "https://www.ycombinator.com/companies/trella"},
    {"name": "Nowhere Labs", "slug": "nowhere-labs", "website": "https://nowhere.dev", "one_liner": "Stuff",
     "batch": "Winter 2026", "status": "Active", "url": "https://www.ycombinator.com/companies/nowhere-labs"},
]


def make_http(calls=None):
    def handler(request):
        if calls is not None:
            calls.append(f"{request.url.host}{request.url.path}")
        if str(request.url) == YC_URL:
            return httpx.Response(200, content=json.dumps(YC).encode())
        table = {"boards-api.greenhouse.io": GREENHOUSE, "api.lever.co": LEVER, "api.ashbyhq.com": ASHBY}
        data = table.get(request.url.host, {}).get(request.url.path)
        if data is None:
            return httpx.Response(404, json={"ok": False})
        return httpx.Response(200, content=json.dumps(data).encode())

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def yc(name, slug="", website=""):
    return Signal("yc_hiring", f"{name} (YC)", f"https://www.ycombinator.com/companies/{slug or name}", "yc_hiring",
                  None, "GLOBAL", company=name, slug=slug, website=website)


def news(title):
    s = Signal("inc42", title, f"https://news.example/{title[:10]}", "Inc42", None, "IN")
    return Story(s, ["inc42"], signals=[s])


def tables(tmp_path):
    state = State(tmp_path)
    return state, state.table("board_queue"), state.table("company_boards")


def test_enqueue_funding_signals_and_story_names(tmp_path):
    _, queue, _ = tables(tmp_path)
    job = Signal("remoteok", "DevOps Engineer", "https://r.example/1", "remoteok", None, "REMOTE", kind="job",
                 company="Bigcorp")
    added = enqueue(queue, [yc("Lupa Labs Inc", "lupa-labs", "https://lupa.ai"), yc("M"), job],
                    [news("Trella Raises USD 22M"), news("Kabeer Biswas’ M Raises $9 Mn")], NOW)
    assert added == 2 and set(queue.records) == {"lupa labs inc", "trella"}  # no job companies, no "M"
    assert queue.get("lupa labs inc")["website"] == "https://lupa.ai"
    assert queue.get("trella")["source"] == "inc42"
    assert queue.get("trella")["link"].startswith("http")  # where it was seen: read for founders when a job is sent
    later = NOW + timedelta(days=3)
    assert enqueue(queue, [yc("Lupa Labs Inc", "lupa-labs", "https://lupa.ai")], [], later) == 0
    assert queue.get("lupa labs inc")["last_seen"] == to_iso(later)  # refreshed: stays while the source lists it
    assert queue.get("trella")["fresh"] == to_iso(NOW)  # in a funding story: newly funded (watch priority)
    assert queue.get("trella")["about"].startswith("Trella Raises USD 22M")  # for company-fit ranking
    assert queue.get("trella")["region"] == "IN"
    assert "fresh" not in queue.get("lupa labs inc")  # a list row is not news


def test_pending_order_and_fresh_records(tmp_path):
    _, queue, cache = tables(tmp_path)
    settings = CareersSettings()
    queue.upsert("old", {"name": "Old"}, now=NOW - timedelta(days=5))
    queue.upsert("newer", {"name": "Newer"}, now=NOW - timedelta(days=1))
    queue.upsert("found", {"name": "Found"}, now=NOW)
    queue.upsert("gone", {"name": "Gone"}, now=NOW)
    queue.upsert("stale", {"name": "Stale"}, now=NOW)
    cache.upsert("found", {"ats": "ashby", "slug": "found", "verified": True, "checked": to_iso(NOW - timedelta(days=2)), "none": False})
    cache.upsert("gone", {"none": True, "checked": to_iso(NOW - timedelta(days=20)),  # not found 20 days ago: wait
                          "tried": list(settings.ats)})
    cache.upsert("stale", {"none": True, "checked": to_iso(NOW - timedelta(days=31))})  # 31 days: try again
    assert [r["name"] for r in pending(queue, cache, NOW, settings)] == ["Newer", "Old", "Stale"]
    queue.upsert("pregem", {"name": "PreGem"}, now=NOW)
    cache.upsert("pregem", {"none": True, "checked": to_iso(NOW - timedelta(days=20))})  # saved before Gem: try Gem
    assert [r["name"] for r in pending(queue, cache, NOW, settings)] == ["Newer", "Old", "Stale", "PreGem"]  # oldest check first


def test_discover_looks_up_a_few_and_caches(tmp_path):
    _, queue, cache = tables(tmp_path)
    enqueue(queue, [yc("Lupa Labs Inc", "lupa-labs", "https://lupa.ai"), yc("Trella", "trella"),
                    yc("Nowhere Labs", "nowhere-labs")], [], NOW)
    first = discover(queue, cache, make_http(), CareersSettings(discover_per_run=2), NOW)
    assert len(first.probed) == 2 and first.waiting == 1
    second = discover(queue, cache, make_http(), CareersSettings(discover_per_run=2), NOW)
    assert len(second.probed) == 1 and second.waiting == 0
    assert sorted(first.found + second.found) == ["Lupa Labs Inc", "Trella"]
    assert cache.get("lupa labs inc")["slug"] == "lupa" and cache.get("nowhere labs")["none"]
    calls = []
    third = discover(queue, cache, make_http(calls), CareersSettings(), NOW + timedelta(days=1))
    assert third.probed == [] and calls == []  # everything has a fresh record


def test_discover_stops_at_the_time_budget(tmp_path):
    _, queue, cache = tables(tmp_path)
    enqueue(queue, [yc("Lupa Labs Inc", "lupa-labs", "https://lupa.ai"), yc("Trella", "trella"),
                    yc("Nowhere Labs", "nowhere-labs")], [], NOW)
    ticks = iter([0, 0, 50, 130, 130])  # start, before #1, before #2, before #3 (over 120 s)
    result = discover(queue, cache, make_http(), CareersSettings(discover_seconds=120, discover_workers=1), NOW,
                      clock=lambda: next(ticks))
    assert len(result.probed) == 2 and result.out_of_time and result.waiting == 1


def test_discover_threads_same_result_in_queue_order(tmp_path):
    names = [("Lupa Labs Inc", "lupa-labs", "https://lupa.ai"), ("Trella", "trella", ""),
             ("Nowhere Labs", "nowhere-labs", "")] + [(f"Ghost Co {i}", f"ghost-{i}", "") for i in range(9)]
    runs = []
    for workers in (1, 6):
        _, queue, cache = tables(tmp_path / str(workers))
        enqueue(queue, [yc(*n) for n in names], [], NOW)
        result = discover(queue, cache, make_http(), CareersSettings(discover_per_run=50, discover_workers=workers), NOW)
        runs.append((result, {k: (r.get("none"), r.get("slug")) for k, r in cache.records.items()}))
    (one, one_cache), (many, many_cache) = runs
    assert many.probed == one.probed and len(many.probed) == 12 and many.waiting == 0
    assert sorted(many.found) == ["Lupa Labs Inc", "Trella"] and many.found == one.found
    assert many_cache == one_cache and not many.out_of_time


def test_discover_threads_overlap_the_waiting(tmp_path):
    import threading
    import time as real_time
    _, queue, cache = tables(tmp_path)
    enqueue(queue, [yc(f"Ghost Co {i}", f"ghost-{i}") for i in range(8)], [], NOW)
    busy, peak, lock = [0], [0], threading.Lock()

    def handler(request):  # every company asks other hosts too; pretend each answer takes 20 ms
        with lock:
            busy[0] += 1
            peak[0] = max(peak[0], busy[0])
        real_time.sleep(0.02)
        with lock:
            busy[0] -= 1
        return httpx.Response(404, json={})

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t",
                settings=HttpSettings(min_interval_per_host_seconds=0))
    result = discover(queue, cache, http, CareersSettings(discover_per_run=8, discover_workers=4), NOW)
    assert len(result.probed) == 8 and peak[0] > 1 and peak[0] <= 4


def test_discover_threads_stop_at_the_time_budget(tmp_path):
    _, queue, cache = tables(tmp_path)
    enqueue(queue, [yc(f"Ghost Co {i}", f"ghost-{i}") for i in range(6)], [], NOW)
    result = discover(queue, cache, make_http(), CareersSettings(discover_seconds=0, discover_workers=4), NOW)
    assert result.probed == [] and result.out_of_time and result.waiting == 6


def test_not_found_is_rechecked_after_its_own_days(tmp_path):
    _, _, cache = tables(tmp_path)
    assert find_board("Nowhere Labs", make_http(), cache, NOW, not_found_days=30) is None
    calls = []
    find_board("Nowhere Labs", make_http(calls), cache, NOW + timedelta(days=10), recheck_days=7, not_found_days=30)
    assert calls == []  # 10 days: still within 30
    find_board("Nowhere Labs", make_http(calls), cache, NOW + timedelta(days=31), recheck_days=7, not_found_days=30)
    assert calls  # tried again


def yc_sources():
    return SourcesConfig.model_validate({"sources": [{
        "name": "yc_hiring", "adapter": "json_api", "url": YC_URL, "region": "GLOBAL", "all_funded": True,
        "items": "", "where": {"batch": "2025|2026", "status": "^Active$"},
        "fields": {"title_template": "{name} (YC {batch}): {one_liner}", "link": "url", "company": "name",
                   "summary": "one_liner", "slug": "slug", "website": "website"}}]})


def test_run_pass_discovers_silenced_yc_companies(tmp_path):
    state = State(tmp_path)
    profile = Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1,
                                      "based_in": "india", "locations": ["india", "remote"], "visa": True})
    known = state.table("sources")
    known.upsert("other", {}, now=NOW)  # Anvesh ran before: yc_hiring's first run is silent
    p = run_pass(yc_sources(), FiltersConfig(), make_http(), NOW, profile=profile, known_sources=known,
                 careers=CareersSettings(), company_boards=state.table("company_boards"),
                 board_queue=state.table("board_queue"))
    assert len(p.silenced_stories) == 3 and p.marks == {}  # nothing sent, so no marks ...
    assert sorted(p.discovery.found) == ["Lupa Labs Inc", "Trella"]  # ... but their boards are found anyway
    assert "discovery: 3 looked up, 2 boards found, 0 waiting" in summary_line(p)
    assert ME.decide("Platform Engineer").kept  # the Lupa job a later step will watch fits the profile


def test_dry_run_only_counts(tmp_path):
    state = State(tmp_path, read_only=True)
    profile = Profile.model_validate({"roles": ["devops"], "experience_years": 1, "based_in": "india",
                                      "locations": ["india", "remote"], "visa": False})
    calls = []
    known = state.table("sources")
    known.upsert("other", {}, now=NOW)  # silent first run: no marks, so only the queue counts
    p = run_pass(yc_sources(), FiltersConfig(), make_http(calls), NOW, profile=profile, known_sources=known,
                 careers=CareersSettings(),
                 company_boards=state.table("company_boards"), board_queue=state.table("board_queue"),
                 discover_boards=False)
    assert p.discovery.waiting == 3 and p.discovery.probed == []
    assert calls == ["yc-oss.github.io/api/companies/hiring.json"]


def test_unconditional_source_gives_records_when_unchanged(tmp_path):
    """yc-oss went 2+ days without a rebuild: with ETags every run got 304 and no companies for the queue."""
    from anvesh.adapters.json_api import fetch_json
    sent_etag = []

    def handler(request):
        sent_etag.append(request.headers.get("If-None-Match"))
        if request.headers.get("If-None-Match") == '"v1"':
            return httpx.Response(304)
        return httpx.Response(200, headers={"ETag": '"v1"'}, content=json.dumps(YC).encode())

    state = State(tmp_path)
    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None,
                cache=state.table("http_cache"))
    conditional = yc_sources().sources[0].model_copy(update={"conditional": True})
    assert len(fetch_json(conditional, http)) == 3 and fetch_json(conditional, http) == []  # 304: nothing
    full = yc_sources().sources[0].model_copy(update={"conditional": False})
    assert len(fetch_json(full, http)) == 3 and len(fetch_json(full, http)) == 3
    assert sent_etag[-1] is None  # no ETag sent, so never a 304


def test_story_where_older_batch_queued_but_no_story(tmp_path):
    """story_where: an older YC company (Summer 2012) still hiring goes to the queue and is looked up, no story."""
    global YC
    old = {"name": "Oldco", "slug": "oldco", "website": "https://oldco.com", "one_liner": "Payroll",
           "batch": "Summer 2012", "status": "Active", "url": "https://www.ycombinator.com/companies/oldco"}
    saved, YC = YC, YC + [old]
    try:
        sources = yc_sources()
        sources.sources[0].where = {"status": "^Active$"}
        sources.sources[0].story_where = {"batch": "2025|2026"}
        state = State(tmp_path)
        profile = Profile.model_validate({"roles": ["devops"], "experience_years": 1, "based_in": "india",
                                          "locations": ["india", "remote"], "visa": True})
        p = run_pass(sources, FiltersConfig(), make_http(), NOW, profile=profile, known_sources=state.table("sources"),
                     silent_first_run=False, careers=CareersSettings(), company_boards=state.table("company_boards"),
                     board_queue=state.table("board_queue"))
        names = {st.signal.company for st in p.new}
        assert "Oldco" not in names and {"Lupa Labs Inc", "Trella"} <= names
        assert "oldco" in state.table("board_queue").records
    finally:
        YC = saved


def test_clean_about_one_line_capped():
    from anvesh.discovery import ABOUT_CHARS, clean_about

    assert clean_about("Acme raises $2M.\n  It builds   Kubernetes tools.") == "Acme raises $2M. It builds Kubernetes tools."
    long = clean_about("word " * 200)
    assert len(long) <= ABOUT_CHARS and long.endswith("…")
