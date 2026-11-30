"""VC portfolio boards: collect each portfolio company's own careers board for board watch."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from test_careers import ASHBY, GREENHOUSE, LEVER  # pytest puts tests/ on the import path

from anvesh.config import CareersSettings, FiltersConfig, SourcesConfig
from anvesh.http import Http
from anvesh.pipeline import run_pass, summary_line
from anvesh.portfolio import board_links, harvest, page_name, portfolio_boards
from anvesh.profile import Profile
from anvesh.state import State
from anvesh.watch import watched_boards

NOW = datetime(2026, 11, 28, 20, 0, tzinfo=UTC)
SITEMAP = """<?xml version="1.0"?><urlset>
<url><loc>https://jobs.a16z.com/</loc></url><url><loc>https://jobs.a16z.com/companies</loc></url>
<url><loc>https://jobs.a16z.com/company/lupa</loc></url><url><loc>https://jobs.a16z.com/jobs/lupa</loc></url>
<url><loc>https://jobs.a16z.com/jobs/sooner</loc></url><url><loc>https://jobs.a16z.com/jobs/nothing-co</loc></url>
</urlset>"""
PAGES = {
    "/jobs/lupa": '<a href="https://jobs.ashbyhq.com/lupa/1">x</a> <a href="https://jobs.ashbyhq.com/lupa/2">y</a>'
                  ' <a href="https://boards.greenhouse.io/a16z">footer</a>',
    "/jobs/sooner": '<a href="https://jobs.lever.co/sooner/abc">apply</a>',
    "/jobs/nothing-co": "<p>No open roles</p>",
}
GREYLOCK = ('<a href="https://job-boards.greenhouse.io/trella/jobs/1">a</a>'
            '<a href="https://jobs.ashbyhq.com/lupa/9">b</a><a href="https://jobs.ashbyhq.com/embed">c</a>')


def make_http(calls=None, sitemap_status=200):
    def handler(request):
        if calls is not None:
            calls.append(f"{request.url.host}{request.url.path}")
        host, path = request.url.host, request.url.path
        if host == "jobs.a16z.com" and path == "/sitemap.xml":
            return httpx.Response(sitemap_status, text=SITEMAP)
        if host == "jobs.a16z.com" and path in PAGES:
            return httpx.Response(200, text=PAGES[path])
        if host == "jobs.greylock.com":
            return httpx.Response(200, text=GREYLOCK)
        table = {"boards-api.greenhouse.io": GREENHOUSE, "api.lever.co": LEVER, "api.ashbyhq.com": ASHBY}
        data = table.get(host, {}).get(path)
        if data is None:
            return httpx.Response(404, json={})
        return httpx.Response(200, content=json.dumps(data).encode())
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def config(**a16z):
    return SourcesConfig.model_validate({"sources": [], "portfolios": [
        {"name": "a16z", "sitemap": "https://jobs.a16z.com/sitemap.xml",
         "page_pattern": r"^https://jobs\.a16z\.com/jobs/[^/?#]+$", **a16z},
        {"name": "greylock", "pages": ["https://jobs.greylock.com/jobs"]}]})


def test_board_links():
    html = ('jobs.ashbyhq.com/patch.io x3: jobs.ashbyhq.com/patch.io jobs.ashbyhq.com/patch.io '
            'boards.greenhouse.io/andurilindustries boards.greenhouse.io/embed/job_board?for=acme '
            'acme.recruitee.com jobs.smartrecruiters.com/Acme1 acme.jobs.personio.de apply.workable.com/j/ABC')
    found = board_links(html)
    assert found[0] == ("ashby", "patch.io")
    assert set(found) == {("ashby", "patch.io"), ("greenhouse", "andurilindustries"), ("greenhouse", "acme"),
                          ("recruitee", "acme"), ("smartrecruiters", "Acme1"), ("personio", "acme")}  # no "j"


def test_page_name():
    assert page_name("https://jobs.a16z.com/jobs/eka-robotics") == "Eka Robotics"


def test_harvest_reads_sitemap_then_pages(tmp_path):
    pages = State(tmp_path).table("portfolio_pages")
    settings = CareersSettings(portfolio_pages_per_run=2)
    first = harvest(config().portfolios, pages, make_http(), settings, NOW)
    assert first.sitemaps == ["a16z"] and first.pages_read == 2 and first.waiting == 2
    second = harvest(config().portfolios, pages, make_http(), settings, NOW)
    assert second.sitemaps == [] and second.pages_read == 2 and second.waiting == 0
    boards = {(b.ats, b.slug): b.name for b in portfolio_boards(config().portfolios, pages)}
    assert boards == {("ashby", "lupa"): "Lupa", ("lever", "sooner"): "Sooner", ("greenhouse", "trella"): "trella"}
    calls = []
    third = harvest(config().portfolios, pages, make_http(calls), settings, NOW + timedelta(days=2))
    assert third.pages_read == 0 and calls == []  # nothing due before refresh_days (greylock: 7 by default)
    later = harvest(config().portfolios, pages, make_http(), CareersSettings(), NOW + timedelta(days=8))
    assert later.sitemaps == ["a16z"] and later.pages_read == 4


def test_company_page_keeps_only_its_own_board(tmp_path):
    pages = State(tmp_path).table("portfolio_pages")
    harvest(config().portfolios, pages, make_http(), CareersSettings(), NOW)
    assert pages.get("https://jobs.a16z.com/jobs/lupa")["boards"] == [["ashby", "lupa"]]  # not the footer link


def test_sitemap_failure_and_time_budget(tmp_path):
    pages = State(tmp_path).table("portfolio_pages")
    broken = harvest(config().portfolios, pages, make_http(sitemap_status=503), CareersSettings(), NOW)
    assert broken.failed == 1 and broken.sitemaps == [] and broken.pages_read == 1  # greylock still read
    pages = State(tmp_path / "b").table("portfolio_pages")
    ticks = iter([0, 0, 100])
    timed = harvest(config().portfolios, pages, make_http(), CareersSettings(), NOW, clock=lambda: next(ticks))
    assert timed.pages_read == 1 and timed.out_of_time


def test_disabled_portfolio_is_ignored(tmp_path):
    pages = State(tmp_path).table("portfolio_pages")
    harvest(config().portfolios, pages, make_http(), CareersSettings(), NOW)
    only_greylock = portfolio_boards(config(enabled=False).portfolios, pages)
    assert {b.slug for b in only_greylock} == {"trella", "lupa"}  # a16z's Sooner is gone; greylock lists Lupa too


def test_config_checks():
    with pytest.raises(ValueError, match="needs a sitemap or pages"):
        SourcesConfig.model_validate({"sources": [], "portfolios": [{"name": "x"}]})
    with pytest.raises(ValueError, match="not a valid regex"):
        SourcesConfig.model_validate({"sources": [], "portfolios": [
            {"name": "x", "sitemap": "https://x/s.xml", "page_pattern": "(bad"}]})


def test_watch_reads_each_board_once_whatever_the_case():
    from anvesh.config import WatchCompany
    extra = [WatchCompany(name="ElevenLabs", ats="ashby", slug="elevenlabs"),
             WatchCompany(name="ElevenLabs", ats="ashby", slug="ElevenLabs")]
    assert len(watched_boards(None, CareersSettings(), extra)) == 1


def test_run_pass_portfolio_boards_are_watched(tmp_path):
    state = State(tmp_path)
    me = Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1, "based_in": "india",
                                 "locations": ["india", "remote"], "visa": True})
    p = run_pass(config(), FiltersConfig(), make_http(), NOW, profile=me, careers=CareersSettings(),
                 fetches=state.table("source_fetches"), portfolio_pages=state.table("portfolio_pages"))
    assert p.harvest.pages_read == 4 and sorted(p.watch.read) == ["ashby:lupa", "greenhouse:trella", "lever:sooner"]
    assert "portfolios: sitemap read: a16z, 4 pages read, 3 with a board, 0 waiting" in summary_line(p)
    dry = run_pass(config(), FiltersConfig(), make_http(), NOW, profile=me, careers=CareersSettings(),
                   portfolio_pages=State(tmp_path / "dry").table("portfolio_pages"), discover_boards=False)
    assert dry.harvest.pages_read == 0 and dry.watch is None
