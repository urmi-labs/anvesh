"""Workday job sites: POST search, country facet, posted today / yesterday only."""

import json

import httpx
import pytest

from anvesh.adapters import SourceError, fetch
from anvesh.adapters.workday import country_facets, days_ago, site_parts
from anvesh.config import Source
from anvesh.http import Http

SITE = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
FACETS = [{"facetParameter": "locationMainGroup", "values": [
    {"facetParameter": "locationHierarchy1", "descriptor": "Locations", "values": [
        {"descriptor": "India", "id": "in1", "count": 3}]},
    {"facetParameter": "locationCountry", "descriptor": "Country", "values": [
        {"descriptor": "India", "id": "c-in", "count": 4}, {"descriptor": "Germany", "id": "c-de", "count": 9}]}]}]


def job(n, posted, where="India, Pune"):
    return {"title": f"DevOps Engineer {n}", "externalPath": f"/job/India-Pune/DevOps_JR{n}",
            "locationsText": where, "postedOn": posted, "bulletFields": [f"JR{n}"]}


def make_http(calls, pages_by_facet):
    def handler(request):
        body = json.loads(request.content)
        calls.append((str(request.url), body))
        key = "india" if body["appliedFacets"] else "all"
        if body["limit"] == 1:  # the facet-list request
            return httpx.Response(200, json={"total": 1, "jobPostings": [], "facets": FACETS})
        rows = pages_by_facet[key][body["offset"] // 20] if body["offset"] // 20 < len(pages_by_facet[key]) else []
        total = sum(len(p) for p in pages_by_facet[key])
        return httpx.Response(200, json={"total": total, "jobPostings": rows, "facets": FACETS})
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def source(**kw):
    return Source(name="workday_nvidia", adapter="workday", kind="job", url=SITE, company="NVIDIA",
                  **{"searches": ["devops"], **kw})


def test_parts_and_days():
    assert site_parts(SITE) == ("nvidia.wd5.myworkdayjobs.com", "nvidia", "NVIDIAExternalCareerSite")
    assert site_parts("https://x.wd1.myworkdayjobs.com/en-US/Careers/")[2] == "Careers"
    with pytest.raises(SourceError):
        site_parts("https://example.com/jobs")
    assert [days_ago(t) for t in ["Posted Today", "Posted Yesterday", "Posted 3 Days Ago", "Posted 30+ Days Ago",
                                  "soon"]] == [0, 1, 3, 30, None]


def test_country_facet_found_inside_a_group():
    assert country_facets(FACETS, ["India"]) == {"locationCountry": ["c-in"]}
    assert country_facets(FACETS, ["Japan"]) == {}


def test_fetch_keeps_today_and_yesterday_with_country_facet():
    calls = []
    india = [[job(1, "Posted Today"), job(2, "Posted Yesterday"), job(3, "Posted 5 Days Ago"),
              job(4, "Posted Today", where="2 Locations")]]
    signals = fetch(source(countries=["India"]), make_http(calls, {"all": [[]], "india": india}))
    assert [s.title for s in signals] == ["DevOps Engineer 1", "DevOps Engineer 2", "DevOps Engineer 4"]
    assert signals[0].link == f"{SITE}/job/India-Pune/DevOps_JR1" and signals[0].company == "NVIDIA"
    assert signals[2].location == "India"  # "2 Locations" under the India facet
    assert calls[0][0] == "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs"
    assert calls[0][1]["limit"] == 1 and calls[0][1]["searchText"] == "" and len(calls) == 2
    assert calls[1][1]["appliedFacets"] == {"locationCountry": ["c-in"]} and calls[1][1]["searchText"] == "devops"


def test_no_jobs_in_the_country_stops_after_one_request():
    calls = []
    assert fetch(source(countries=["Japan"]), make_http(calls, {"all": [[]], "india": []})) == [] and len(calls) == 1


def test_fetch_pages_and_no_country():
    calls = []
    page1 = [job(n, "Posted Today", where="Germany, Berlin") for n in range(20)]
    signals = fetch(source(pages=3), make_http(calls, {"all": [page1, [job(99, "Posted Today")]], "india": []}))
    assert len(signals) == 21 and [c[1]["offset"] for c in calls] == [0, 20]


def test_blocked_site_is_a_source_error():
    http = Http(client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(403, text="<html>Attention Required</html>"))), user_agent="t", sleep=lambda s: None)
    with pytest.raises(SourceError, match="HTTP 403"):
        fetch(source(), http)


def test_bad_address_is_a_config_error():
    with pytest.raises(ValueError):
        Source(name="w", adapter="workday", url="https://example.com/careers")


def test_requests_are_spaced_across_sites():
    from anvesh.adapters import workday
    slept, now = [], [100.0]
    http = make_http([], {"all": [[]], "india": []})
    http.sleep, http.clock = slept.append, (lambda: now[0])
    workday._last_request[0] = 0.0
    fetch(source(searches=["devops", "sre"], request_gap_seconds=4), http)
    assert slept[0] == 4.0  # first request at t=100 goes at once; the second waits 4 s (then the usual per-host gap)


def test_only_a_few_sites_a_run_longest_waiting_first(tmp_path):
    from datetime import UTC, datetime, timedelta

    from anvesh.config import SourcesConfig
    from anvesh.pipeline import collect
    from anvesh.state import State, to_iso

    now = datetime(2026, 12, 8, 6, tzinfo=UTC)
    sites = [Source(name=f"workday_{n}", adapter="workday", kind="job", url=f"https://c{n}.wd1.myworkdayjobs.com/x")
             for n in range(5)]
    fetches = State(tmp_path).table("source_fetches")
    fetches.upsert("workday_0", {"fetched": to_iso(now - timedelta(hours=5))}, now=now)
    fetches.upsert("workday_1", {"fetched": to_iso(now - timedelta(hours=9))}, now=now)
    http = Http(client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"total": 0, "jobPostings": []}))), user_agent="t", sleep=lambda s: None)
    out = collect(SourcesConfig(sources=sites, workday_per_run=3), http, now=now, fetches=fetches)
    assert sorted(out.ok) == ["workday_2", "workday_3", "workday_4"]  # never read come first
    assert set(out.skipped) == {"workday_0", "workday_1"} and "turn" in out.skipped["workday_0"]
    later = collect(SourcesConfig(sources=sites, workday_per_run=3), http, now=now + timedelta(hours=3),
                    fetches=fetches)
    assert sorted(later.ok)[:2] == ["workday_0", "workday_1"]  # their turn now


def test_blocked_site_keeps_its_turn_for_the_next_run(tmp_path):
    from datetime import UTC, datetime, timedelta

    from anvesh.config import SourcesConfig
    from anvesh.pipeline import collect
    from anvesh.state import State, to_iso

    now = datetime(2026, 12, 11, 1, tzinfo=UTC)
    sites = [Source(name=f"workday_{n}", adapter="workday", kind="job", url=f"https://c{n}.wd1.myworkdayjobs.com/x")
             for n in range(4)]
    fetches = State(tmp_path).table("source_fetches")
    fetches.upsert("workday_0", {"fetched": to_iso(now - timedelta(hours=9))}, now=now)
    blocked = {"c0", "c1", "c2"}  # c0 read before, c1 never; c2 answers 500 (not a block); c3 fine

    def handler(request):
        tenant = request.url.host.split(".")[0]
        if tenant in {"c0", "c1"}:
            return httpx.Response(429)
        if tenant == "c2":
            return httpx.Response(500)
        return httpx.Response(200, json={"total": 0, "jobPostings": []})

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    config = SourcesConfig(sources=sites, workday_per_run=4)
    out = collect(config, http, now=now, fetches=fetches)
    assert set(out.failed) == {f"workday_{t[1]}" for t in blocked} and out.ok == ["workday_3"]
    assert fetches.get("workday_0")["fetched"] == to_iso(now - timedelta(hours=9))  # old read time is back
    assert fetches.get("workday_1") is None  # never read stays never read
    assert fetches.get("workday_2")["fetched"] == to_iso(now)  # a 500 still uses its turn
    nxt = collect(SourcesConfig(sources=sites, workday_per_run=2), http, now=now + timedelta(hours=3), fetches=fetches)
    assert set(nxt.failed) | set(nxt.ok) == {"workday_0", "workday_1"}  # the blocked two go first
