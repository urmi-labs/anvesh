"""Zoho Recruit careers sites (<slug>.zohorecruit.in/jobs/Careers): the job list is JSON in a hidden <input>."""

import html
import json

import httpx

from anvesh.careers import ATS, find_board, zoho_jobs
from anvesh.http import Http
from anvesh.portfolio import BOARD_LINKS

# Shape as served by selah.zohorecruit.in/jobs/Careers (checked 2026-12-04): a 1.7 MB page, trimmed.
RECORDS = [
    {"Remote_Job": False, "Posting_Title": "DevOps Engineer", "City": "Bangalore South", "Country": "India",
     "Job_Description": "Acmezo Digital runs on AWS and Kubernetes...", "Work_Experience": "0-1 year",
     "Job_Type": "Full time", "Job_Opening_Name": "DevOps Engineer", "id": "213761000001199218", "Publish": True,
     "Date_Opened": "2026-12-03", "Keep_on_Career_Site": True},
    {"Remote_Job": True, "Posting_Title": "Lead Software Engineer (Full-Stack Developer)", "Country": "India",
     "Work_Experience": "4-5 years", "id": "213761000001199300", "Publish": True, "Date_Opened": "2026-08-10"},
    {"Posting_Title": "Hidden role", "id": "1", "Publish": False},
]
META = [{"api_name": "Job_Openings", "fields": [{"api_name": "Posting_Title"}]}]  # field list, not jobs


def page(records=RECORDS, company="Acmezo Digital Private Limited"):
    value = html.escape(json.dumps(records), quote=True).replace("&quot;", "&#34;")
    meta = html.escape(json.dumps(META), quote=True)
    return (f"<html><head><title>Jobs at {company}</title></head><body>"
            f'<input type="hidden" value="{meta}" id="moduleMeta">'
            f'<input type="hidden" value="{value}" id="jobs">'
            "<script>var x = 1;</script></body></html>")


MISSING = "<html><title>Page does not exist</title><h2>x.zohorecruit.com does not exist.</h2></html>"


def http(body=None, host="acmezo.zohorecruit.in", log=None):
    def handler(request):
        if log is not None:
            log.append(str(request.url))
        if request.url.host == host and request.url.path == "/jobs/Careers":
            return httpx.Response(200, text=body if body is not None else page())
        return httpx.Response(200, text=MISSING)  # Zoho answers unknown tenants with 200 + an error page

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_zoho_jobs_come_from_the_hidden_input_not_the_field_list():
    jobs = zoho_jobs(page())
    assert [j["Posting_Title"] for j in jobs] == [
        "DevOps Engineer", "Lead Software Engineer (Full-Stack Developer)", "Hidden role"]
    assert zoho_jobs(MISSING) == []


def test_zoho_board_read_and_verified_by_page_title():
    board = ATS["zoho"]("acmezo", http(), "Acmezo Digital")
    assert (board.ats, board.slug, board.verified, board.label) == ("zoho", "acmezo.zohorecruit.in", True, "Zoho Recruit")
    assert board.url == "https://acmezo.zohorecruit.in/jobs/Careers"
    first, second = board.jobs  # "Publish": false is not shown
    assert first.link == "https://acmezo.zohorecruit.in/jobs/Careers/213761000001199218/DevOps-Engineer"
    assert first.published is None  # Date_Opened is not the posted date: freshness uses first seen
    assert first.location == "Bangalore South, India"
    assert first.remote is False and first.summary.startswith("Work experience: 0-1 year.")
    assert second.remote is True
    assert second.link.endswith("/Lead-Software-Engineer-Full-Stack-Developer")


def test_zoho_tries_india_then_com_and_whole_hosts():
    log = []
    board = ATS["zoho"]("acmezo", http(host="acmezo.zohorecruit.com", log=log), "Acmezo Digital")
    assert board.slug == "acmezo.zohorecruit.com" and len(log) == 2  # .in said "does not exist", then .com
    assert ATS["zoho"]("acmezo.zohorecruit.in", http(), "Acmezo Digital").slug == "acmezo.zohorecruit.in"
    assert ATS["zoho"]("evil.example.com", http(), "X") is None  # never another host
    assert ATS["zoho"]("ghost", http(), "Ghost") is None


def test_zoho_other_company_is_unverified():
    board = ATS["zoho"]("acmezo", http(page(company="Zeta Foods Pvt Ltd")), "Acmezo Digital")
    assert board is not None and board.verified is False


def test_find_board_reaches_zoho():
    assert find_board("Acmezo", http()).ats == "zoho"


def test_portfolio_finds_zoho_links():
    [pattern] = [p for ats, p in BOARD_LINKS if ats == "zoho"]
    assert pattern.findall('href="https://acmezo.zohorecruit.in/jobs/Careers/1/DevOps"') == ["acmezo.zohorecruit.in"]
    assert pattern.findall('href="https://x.zohorecruit.com.au/jobs/Careers"') == ["x.zohorecruit.com.au"]
