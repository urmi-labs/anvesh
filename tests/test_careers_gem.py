"""Gem job boards (jobs.gem.com/<slug>): keyless JSON at api.gem.com/job_board/v0/<slug>/job_posts/."""

import json
from datetime import UTC

import httpx

from anvesh.careers import ATS, find_board
from anvesh.http import Http
from anvesh.portfolio import BOARD_LINKS

# Shape as served for jobs.gem.com/nominal (checked 2026-12-01), trimmed.
GEM = [
    {"absolute_url": "https://jobs.gem.com/nominal/37c9854b", "title": "Cloud Infrastructure Engineer",
     "content": "<h3>About Nominal</h3>", "content_plain": "About Nominal\nEngineers today are building ...",
     "created_at": "2024-03-06T17:24:22.000Z", "first_published_at": "2026-11-28T17:24:22.000Z",
     "location": {"name": "Los Angeles, United States"}, "location_type": "in_office", "id": "37c9854b"},
    {"absolute_url": "https://jobs.gem.com/nominal/aa11", "title": "Platform Engineer",
     "content_plain": "Nominal is hiring.", "first_published_at": "2026-11-30T09:00:00.000Z",
     "location": {"name": "United States"}, "location_type": "remote", "id": "aa11"},
    {"title": "no link, skipped"},
]


def http(other=None):
    def handler(request):
        if request.url.host == "api.gem.com":
            if request.url.path == "/job_board/v0/nominal/job_posts/":
                return httpx.Response(200, content=json.dumps(GEM).encode())
            if request.url.path == "/job_board/v0/othernominal/job_posts/" and other is not None:
                return httpx.Response(200, content=json.dumps(other).encode())
        return httpx.Response(404, json={"error": "not found"})

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_gem_board_verified_by_job_text():
    board = find_board("Nominal", http())
    assert (board.ats, board.slug, board.verified, board.label) == ("gem", "nominal", True, "Gem")
    assert board.url == "https://jobs.gem.com/nominal"
    first, second = board.jobs
    assert (first.title, first.link, first.location, first.remote) == (
        "Cloud Infrastructure Engineer", "https://jobs.gem.com/nominal/37c9854b", "Los Angeles, United States", False)
    assert first.published.startswith("2026-11-28")  # first_published_at, not created_at
    assert second.remote is True and "Nominal" in second.summary


def test_gem_unknown_and_empty_boards_are_not_found():
    assert find_board("Ghostco", http()) is None  # 404


def test_gem_unverified_when_name_not_in_jobs():
    other = [{"absolute_url": "https://jobs.gem.com/x/1", "title": "Engineer", "content_plain": "Acme builds rockets."}]
    board = ATS["gem"]("othernominal", http(other), "Nominal")
    assert board is not None and board.verified is False and board.label == "Gem, unverified match"
    assert ATS["gem"]("othernominal", http([]), "Nominal") is None  # empty list = no board


def test_portfolio_finds_gem_links():
    [pattern] = [p for ats, p in BOARD_LINKS if ats == "gem"]
    assert pattern.findall('<a href="https://jobs.gem.com/nominal/201216f8-3cd8">') == ["nominal"]


class Cache:
    def __init__(self, records):
        self.records = records

    def get(self, key):
        return self.records.get(key)

    def upsert(self, key, data, now=None):
        self.records[key] = data


def counting_http(log):
    def handler(request):
        log.append(request.url.host)
        if request.url.host == "api.gem.com" and request.url.path == "/job_board/v0/nominal/job_posts/":
            return httpx.Response(200, content=json.dumps(GEM).encode())
        return httpx.Response(404, json={"error": "not found"})

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_old_not_found_record_tries_only_gem():
    from datetime import datetime

    now = datetime(2026, 12, 1, tzinfo=UTC)
    cache = Cache({"nominal": {"none": True, "checked": "2026-11-30T00:00:00Z"}})  # saved before Gem: no "tried"
    log = []
    board = find_board("Nominal", counting_http(log), cache, now, not_found_days=30)
    assert board.ats == "gem" and set(log) == {"api.gem.com"}  # the 7 older job systems were not asked again


def test_partial_not_found_keeps_check_time_and_records_tried():
    from datetime import datetime

    from anvesh.careers import ATS, WATCH_ONLY_ATS
    from anvesh.careers import is_fresh

    ALL = [a for a in ATS if a not in WATCH_ONLY_ATS]  # discovery never guesses watch-only systems (YC)

    now = datetime(2026, 12, 1, tzinfo=UTC)
    cache = Cache({"ghostco": {"none": True, "checked": "2026-11-30T00:00:00Z"}})
    log = []
    assert find_board("Ghostco", counting_http(log), cache, now, not_found_days=30) is None
    assert set(log) == {"api.gem.com", "ghostco.keka.com", "ghostco.zohorecruit.in", "ghostco.zohorecruit.com",
                        "ghostco.breezy.hr", "ghostco.teamtailor.com", "ats.rippling.com"}  # only systems added since
    assert cache.records["ghostco"] == {"none": True, "checked": "2026-11-30T00:00:00Z", "tried": sorted(ALL)}
    assert is_fresh(cache.records["ghostco"], now, 7, 30, list(ALL))
    log.clear()
    assert find_board("Ghostco", counting_http(log), cache, now, not_found_days=30) is None and log == []
