"""json_api cursor paging + the Himalayas source (remote jobs, location restrictions)."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml

from anvesh.adapters.json_api import fetch_json
from anvesh.config import Source
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.titles import TitleFilter, filter_jobs

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def job(n, title="DevOps Engineer", where=(), when=1764480000):
    return {"title": title, "companyName": f"Co{n}", "guid": f"https://himalayas.app/companies/co{n}/jobs/{n}",
            "applicationLink": f"https://co{n}.example/apply?utm_source=api", "pubDate": when,
            "description": "<p>1+ years of experience with Kubernetes.</p>", "locationRestrictions": list(where),
            "seniority": ["Entry-level"]}


PAGES = {
    None: {"jobs": [job(1), job(2, where=["United States"])], "nextCursor": "c2", "totalCount": 120072},
    "c2": {"jobs": [job(3, where=["India", "Singapore"])], "nextCursor": "c3"},
    "c3": {"jobs": [job(4, title="Senior SRE")], "nextCursor": None},
}


def make_http(calls, fail_on="never"):
    def handler(request):
        cursor = request.url.params.get("cursor")
        calls.append(cursor)
        if cursor == fail_on:
            return httpx.Response(500)
        return httpx.Response(200, content=json.dumps(PAGES[cursor]).encode())
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def himalayas(**changes):
    example = yaml.safe_load((Path(__file__).parent.parent / "config" / "sources.example.yaml").read_text())
    data = next(s for s in example["sources"] if s["name"] == "himalayas")
    data.update({"until_hours": None, **changes})  # test jobs are dated 2025: no age stop unless a test sets it
    return Source.model_validate(data)


def test_follows_the_cursor_up_to_pages():
    calls = []
    signals = fetch_json(himalayas(), make_http(calls))
    assert [s.company for s in signals] == ["Co1", "Co2", "Co3", "Co4"] and calls == [None, "c2", "c3"]  # stops at null
    calls = []
    assert len(fetch_json(himalayas(pages=2), make_http(calls))) == 3 and calls == [None, "c2"]


def test_a_failing_later_page_keeps_what_was_read():
    assert [s.company for s in fetch_json(himalayas(), make_http([], fail_on="c3"))] == ["Co1", "Co2", "Co3"]


def test_mapping():
    first = fetch_json(himalayas(pages=1), make_http([]))[0]
    assert first.link == "https://himalayas.app/companies/co1/jobs/1" and first.kind == "job"
    assert first.published == "2025-11-30T05:20:00Z" and "1+ years of experience" in first.summary
    assert first.location == "" and first.region == "REMOTE"


def test_pages_need_a_cursor_field():
    with pytest.raises(ValueError, match="cursor_field"):
        himalayas(cursor_field=None)


def test_profile_judges_himalayas_jobs():
    me = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1,
                                             "based_in": "india", "locations": ["india", "remote"], "visa": True}))
    result = filter_jobs(fetch_json(himalayas(), make_http([])), me)
    assert [s.company for s, _ in result.kept] == ["Co1", "Co3"]  # worldwide; India allowed
    assert {s.company: d.gate for s, d in result.dropped} == {"Co2": "location", "Co4": "seniority"}


def test_until_hours_stops_paging_once_jobs_are_old():
    """Himalayas posts in bursts (live 2026-11-30: 200 jobs within 27 minutes, then nothing for 2 hours)."""
    now = datetime(2025, 11, 30, 12, 0, tzinfo=UTC)
    fresh, old = 1764500000, 1764480000  # 2025-11-30 10:53 / 05:20 UTC
    pages = {None: {"jobs": [job(1, when=fresh)], "nextCursor": "c2"},
             "c2": {"jobs": [job(2, when=old)], "nextCursor": "c3"},
             "c3": {"jobs": [job(3, when=old)], "nextCursor": "c4"}}
    calls = []

    def handler(request):
        cursor = request.url.params.get("cursor")
        calls.append(cursor)
        return httpx.Response(200, content=json.dumps(pages[cursor]).encode())
    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    signals = fetch_json(himalayas(pages=50, until_hours=3), http, now)
    assert [s.company for s in signals] == ["Co1", "Co2"] and calls == [None, "c2"]  # c2 is all older than 3 h: stop
