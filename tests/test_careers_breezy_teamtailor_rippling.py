"""Breezy HR, Teamtailor and Rippling boards (probed 2026-12-04 from the maintainer's machine)."""

import json

import httpx

from anvesh.careers import ATS, find_board
from anvesh.http import Http
from anvesh.portfolio import BOARD_LINKS

BREEZY = [
    {"id": "a1", "friendly_id": "devops-engineer", "name": "DevOps Engineer", "url": "https://acmezo.breezy.hr/p/a1-devops-engineer",
     "published_date": "2026-12-04T05:00:00.000Z", "type": {"id": "fullTime", "name": "Full-Time"},
     "location": {"country": {"name": "India", "id": "IN"}, "state": {"name": "Maharashtra"}, "city": "Pune",
                  "name": "Pune, MH", "is_remote": False},
     "locations": [], "department": "Engineering", "salary": "", "company": {"name": "Acmezo Labs", "friendly_id": "acmezo"}},
    {"id": "a2", "name": "Site Reliability Engineer", "url": "https://acmezo.breezy.hr/p/a2-sre",
     "published_date": "2026-11-20T05:00:00.000Z", "location": {"name": "Remote", "is_remote": True},
     "company": {"name": "Acmezo Labs"}},
]
TEAMTAILOR = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:tt="https://teamtailor.com/locations"><channel><title>Acmezo - Jobs</title>
<item><title>Platform Engineer</title><link>https://acmezo.teamtailor.com/jobs/123-platform-engineer</link>
<pubDate>Wed, 02 Dec 2026 21:10:34 +0100</pubDate><description>&lt;p&gt;Kubernetes at Acmezo&lt;/p&gt;</description>
<tt:locations><tt:location><tt:city>Bengaluru</tt:city><tt:country>India</tt:country></tt:location></tt:locations>
<remoteStatus>none</remoteStatus></item>
<item><title>Cloud Engineer (Remote)</title><link>https://acmezo.teamtailor.com/jobs/124-cloud</link>
<pubDate>Mon, 16 Nov 2026 10:25:07 +0100</pubDate><description>x</description></item>
</channel></rss>"""
RIPPLING = {0: {"items": [{"id": "r1", "name": "DevOps Engineer", "url": "https://ats.rippling.com/acmezo/jobs/r1",
                           "department": {"name": "Engineering"}, "language": "en-US",
                           "locations": [{"name": "Remote (India)", "country": "IN", "workplaceType": "REMOTE"}]}],
                "page": 0, "pageSize": 20, "totalItems": 2, "totalPages": 2},
            1: {"items": [{"id": "r2", "name": "Acmezo Support Lead", "url": "https://ats.rippling.com/acmezo/jobs/r2",
                           "locations": [{"name": "Pune, India", "workplaceType": "ON_SITE"}]}],
                "page": 1, "pageSize": 20, "totalItems": 2, "totalPages": 2}}


def http(log=None):
    def handler(request):
        if log is not None:
            log.append(str(request.url))
        url = request.url
        if url.host == "acmezo.breezy.hr" and url.path == "/json":
            return httpx.Response(200, content=json.dumps(BREEZY).encode())
        if url.host == "acmezo.teamtailor.com" and url.path == "/jobs.rss":
            return httpx.Response(200, text=TEAMTAILOR)
        if url.host == "ats.rippling.com" and url.path == "/api/v2/board/acmezo/jobs":
            return httpx.Response(200, content=json.dumps(RIPPLING[int(url.params.get("page", 0))]).encode())
        return httpx.Response(404, text="nope")

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_breezy():
    board = ATS["breezy"]("acmezo", http(), "Acmezo Labs")
    assert (board.ats, board.verified, board.url, board.label) == ("breezy", True, "https://acmezo.breezy.hr/", "Breezy HR")
    first, second = board.jobs
    assert first.location == "Pune, Maharashtra, India" or first.location == "Pune, MH"
    assert first.published.startswith("2026-12-04") and first.remote is None
    assert second.remote is True and second.link.endswith("a2-sre")
    assert ATS["breezy"]("ghost", http(), "Ghost") is None
    assert ATS["breezy"]("x.y", http(), "X") is None


def test_teamtailor():
    board = ATS["teamtailor"]("acmezo", http(), "Acmezo")
    assert (board.ats, board.verified, board.url) == ("teamtailor", True, "https://acmezo.teamtailor.com/jobs")
    first, second = board.jobs
    assert first.title == "Platform Engineer" and first.location == "Bengaluru, India"
    assert first.published.startswith("2026-12-02T20:10") and first.remote is None  # remoteStatus none
    assert "Kubernetes" in first.summary
    assert second.remote is True
    assert ATS["teamtailor"]("ghost", http(), "Ghost") is None


def test_rippling_reads_every_page_and_has_no_posted_date():
    board = ATS["rippling"]("acmezo", http(), "Acmezo")
    assert [j.title for j in board.jobs] == ["DevOps Engineer", "Acmezo Support Lead"]
    assert all(j.published is None for j in board.jobs)  # freshness counts from first seen
    assert board.jobs[0].remote is True and board.jobs[0].location == "Remote (India)"
    assert board.jobs[1].remote is None
    assert board.verified is True  # named in a job title
    assert board.url == "https://ats.rippling.com/acmezo/jobs"
    assert ATS["rippling"]("ghost", http(), "Ghost") is None


def test_find_board_reaches_the_new_systems():
    assert find_board("Acmezo Labs", http()).ats in ("breezy", "teamtailor", "rippling")


def test_portfolio_links_for_new_systems():
    links = dict((ats, p) for ats, p in BOARD_LINKS)
    assert links["breezy"].findall('href="https://acmezo.breezy.hr/p/a1"') == ["acmezo"]
    assert links["teamtailor"].findall('href="https://acmezo.teamtailor.com/jobs"') == ["acmezo"]
    assert links["rippling"].findall('href="https://ats.rippling.com/acmezo/jobs/r1"') == ["acmezo"]


def test_rippling_one_job_per_title_with_all_places():
    from anvesh.careers import ATS
    two_cities = {0: {"items": [
        {"id": "a", "name": "Business Operations Manager", "url": "https://ats.rippling.com/acmezo/jobs/a",
         "locations": [{"name": "New York, NY"}]},
        {"id": "b", "name": "Business Operations Manager", "url": "https://ats.rippling.com/acmezo/jobs/b",
         "locations": [{"name": "San Francisco, CA"}]},
        {"id": "c", "name": "SRE", "url": "https://ats.rippling.com/acmezo/jobs/c",
         "locations": [{"name": "Remote (India)", "workplaceType": "REMOTE"}]}], "totalPages": 1}}
    RIPPLING.clear(); RIPPLING.update(two_cities)
    board = ATS["rippling"]("acmezo", http(), "Acmezo")
    assert [(j.title, j.location) for j in board.jobs] == [
        ("Business Operations Manager", "New York, NY; San Francisco, CA"), ("SRE", "Remote (India)")]
