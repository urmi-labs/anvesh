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
                  searches=["devops"], **kw)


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
