"""FS3: Workable, Recruitee, SmartRecruiters, Personio (offline, in each system's documented format)."""

import json

import httpx

from anvesh.careers import find_board
from anvesh.config import CareersSettings
from anvesh.http import Http

WORKABLE = {"name": "Verra Technologies", "jobs": [
    {"title": "DevOps Engineer", "url": "https://apply.workable.com/verra/j/ABC123/", "city": "Berlin",
     "country": "Germany", "telecommuting": False, "published_on": "2026-11-20",
     "description": "<p>We offer visa sponsorship.</p>"},
]}
RECRUITEE = {"offers": [
    {"title": "Site Reliability Engineer", "careers_url": "https://lute.recruitee.com/o/sre", "location": "Warsaw, Poland",
     "remote": True, "published_at": "2026-11-25 10:00:00 UTC", "company_name": "Lute",
     "description": "<p>Robots by touch.</p>", "requirements": "<p>2+ years experience</p>"},
]}
SMART = {"totalFound": 1, "content": [
    {"id": "744000012345", "name": "Cloud Engineer", "releasedDate": "2026-11-26T08:00:00.000Z",
     "company": {"identifier": "Trella", "name": "Trella"},
     "location": {"city": "Cairo", "country": "eg", "remote": False, "fullLocation": "Cairo, Egypt"}},
]}
PERSONIO = b"""<?xml version="1.0" encoding="UTF-8"?>
<workzag-jobs><position><id>1987654</id><office>Remote</office><name>Platform Engineer</name>
<createdAt>2026-11-27T09:00:00+00:00</createdAt>
<jobDescriptions><jobDescription><name>About</name><value>&lt;p&gt;Korben builds robot brains.&lt;/p&gt;</value></jobDescription></jobDescriptions>
</position></workzag-jobs>"""
EMPTY_SMART = {"totalFound": 0, "content": []}


def http():
    def handler(request):
        host, path = request.url.host, request.url.path
        if host == "apply.workable.com" and path == "/api/v1/widget/accounts/verra":
            return httpx.Response(200, content=json.dumps(WORKABLE).encode())
        if host == "lute.recruitee.com" and path == "/api/offers/":
            return httpx.Response(200, content=json.dumps(RECRUITEE).encode())
        if host == "api.smartrecruiters.com":
            data = SMART if path == "/v1/companies/trella/postings" else EMPTY_SMART
            return httpx.Response(200, content=json.dumps(data).encode())
        if host == "korben.jobs.personio.de" and path == "/xml":
            return httpx.Response(200, content=PERSONIO)
        if host.endswith(".jobs.personio.de") or host.endswith(".recruitee.com"):
            return httpx.Response(200, content=b"<html>Welcome</html>")  # wildcard subdomain, not a board
        return httpx.Response(404, json={"error": "not found"})

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_workable():
    board = find_board("Verra", http())
    assert (board.ats, board.verified, board.label) == ("workable", True, "Workable")
    [job] = board.jobs
    assert (job.title, job.location, job.remote) == ("DevOps Engineer", "Berlin, Germany", False)
    assert "visa sponsorship" in job.summary and board.url == "https://apply.workable.com/verra/"


def test_recruitee():
    board = find_board("Lute", http())
    assert (board.ats, board.verified) == ("recruitee", True)
    assert board.jobs[0].remote is True and "2+ years experience" in board.jobs[0].summary


def test_smartrecruiters_and_empty_answer_is_not_a_board():
    board = find_board("Trella", http())
    assert (board.ats, board.verified, board.label) == ("smartrecruiters", True, "SmartRecruiters")
    assert board.jobs[0].link == "https://jobs.smartrecruiters.com/Trella/744000012345"
    assert board.jobs[0].location == "Cairo, Egypt"
    assert find_board("Nobody", http()) is None  # SmartRecruiters answers 200 + empty list for anyone


def test_personio_xml_verified_by_text():
    board = find_board("Korben", http())
    assert (board.ats, board.verified, board.label) == ("personio", True, "Personio")
    assert board.jobs[0].link == "https://korben.jobs.personio.de/job/1987654"
    assert board.jobs[0].summary == "Korben builds robot brains."


def test_wildcard_subdomains_are_not_boards():
    assert find_board("Ghostco", http()) is None  # recruitee/personio HTML welcome pages


def test_ats_order_is_configurable():
    assert CareersSettings().ats[:3] == ["greenhouse", "lever", "ashby"]
    assert find_board("Verra", http(), ats_order=["lever"]) is None
