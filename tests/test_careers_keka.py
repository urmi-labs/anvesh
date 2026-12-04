"""Keka Hire careers portals (<slug>.keka.com/careers): keyless JSON; robots.txt allows only /careers/."""

import json

import httpx

from anvesh.careers import ATS, BOARD_PAGES, find_board
from anvesh.http import Http
from anvesh.portfolio import BOARD_LINKS

# Shape as served by hr.keka.com/careers/api/jobs/default/active (checked 2026-12-04), trimmed.
ACTIVE = [
    {"id": 140001, "jobNumber": "J-1", "title": "DevOps Engineer", "publishedOn": "2026-12-03T10:00:00.000Z",
     "publishedSinceDays": 1, "experience": "0-2 years", "description": "<p>Acmekart runs on AWS.</p>",
     "jobLocations": [{"id": 64, "name": "Hyderabad", "city": "Hyderabad", "state": "TG", "countryCode": "IN",
                       "countryName": "India"}], "jobType": 1},
    {"id": 140002, "title": "Product Adoption Specialist", "publishedOn": "2026-11-23T09:05:30.39Z",
     "jobLocations": [{"name": "Remote", "countryName": "India"}]},
    {"title": "no id, skipped"},
]
INFO = {"organizationName": "Acmekart Technologies Pvt Ltd", "logo": "x.png"}


def http(active=ACTIVE, info=INFO, log=None):
    def handler(request):
        if log is not None:
            log.append(str(request.url))
        if request.url.host == "acmekart.keka.com":
            if request.url.path == "/careers/api/jobs/default/active":
                return httpx.Response(200, content=json.dumps(active).encode())
            if request.url.path == "/careers/api/organization/default/careerportalinfo":
                return httpx.Response(200, content=json.dumps(info).encode())
        return httpx.Response(404, text="not found")

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_keka_board_read_and_verified_by_portal_name():
    board = ATS["keka"]("acmekart", http(), "Acmekart")
    assert (board.ats, board.slug, board.verified, board.label) == ("keka", "acmekart", True, "Keka")
    assert board.url == "https://acmekart.keka.com/careers/"
    first, second = board.jobs
    assert first.title == "DevOps Engineer"
    assert first.link == "https://acmekart.keka.com/careers/jobdetails/140001"
    assert first.published.startswith("2026-12-03") and first.location == "Hyderabad, India"
    assert "0-2 years" in first.summary and "AWS" in first.summary and first.remote is None
    assert second.remote is True  # "Remote" location


def test_keka_found_by_name_and_only_careers_paths_are_asked():
    log = []
    board = find_board("Acmekart", http(log=log))
    assert board is not None and board.ats == "keka"
    assert all("/careers/" in url for url in log if ".keka.com" in url)  # robots.txt: only /careers/ is allowed


def test_keka_other_company_is_unverified_and_empty_is_none():
    board = ATS["keka"]("acmekart", http(info={"organizationName": "Zeta Foods"}), "Acmekart")
    assert board is not None and board.verified is False
    assert ATS["keka"]("acmekart", http(active=[]), "Acmekart") is None
    assert ATS["keka"]("ghost", http(), "Ghost") is None  # 404
    assert ATS["keka"]("bad.slug", http(), "Bad") is None  # not a subdomain: never asked


def test_keka_without_portal_name_checks_job_texts():
    board = ATS["keka"]("acmekart", http(info={}), "Acmekart")
    assert board.verified is True  # "Acmekart runs on AWS." names the company


def test_portfolio_finds_keka_links():
    [pattern] = [p for ats, p in BOARD_LINKS if ats == "keka"]
    assert pattern.findall('<a href="https://acmekart.keka.com/careers/jobdetails/1">') == ["acmekart"]
    assert "keka" in BOARD_PAGES
