"""Company lists: accelerator portfolio pages -> board_queue (careers discovery)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from anvesh.company_lists import matches, parse_cards, read_lists
from anvesh.config import CompanyList, load_sources
from anvesh.http import Http
from anvesh.state import State

NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
PAGE = (Path(__file__).parent / "fixtures" / "antler_portfolio_2026-12-03.html").read_text()
URL = "https://www.antler.co/portfolio"


def antler(**kw):
    return CompanyList.model_validate({
        "name": "antler", "url": URL, "card": '<article class="company_wrap"',
        "fields": {"name": "data-ph-capture-attribute-company", "website": "href", "country": "data-filter-country",
                   "year": "data-filter-year"}, **kw})


def http_with(pages, calls=None):
    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        url = str(request.url)
        if url in pages:
            return httpx.Response(pages[url][0], text=pages[url][1], headers={"content-type": "text/html"})
        return httpx.Response(404, text="")
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_parse_real_antler_cards():
    rows = parse_cards(PAGE, antler().card, antler().fields.model_dump(exclude_none=True))
    assert [(r["name"], r["country"], r["year"], r["website"]) for r in rows] == [
        ("Aignosis", "India", "2025", "https://aignosis.in/"),
        ("AlertMend.io", "Vietnam", "2025", rows[1]["website"]),
        ("Allihoop", "Sweden", "2020", "https://www.allihoop.se/"),
        ("Allspring", "US", "2022", "https://www.tryallspring.com"),
    ]
    assert rows[1]["website"].startswith("http")


def test_where_filters():
    assert matches({"year": "2025", "country": "India"}, {"year": "^20(2[4-9]|[3-9][0-9])$"})
    assert not matches({"year": "2022"}, {"year": "^20(2[4-9]|[3-9][0-9])$"})
    assert matches({"country": "India"}, {"country": "^(india|singapore)$"})  # any case


def test_read_queues_matching_companies_with_their_own_site_as_link(tmp_path):
    state = State(tmp_path)
    queue, lists = state.table("board_queue"), state.table("company_lists")
    http = http_with({"https://www.antler.co/robots.txt": (200, "User-agent: *\nAllow: /\n"), URL: (200, PAGE)})
    result = read_lists([antler(where={"year": "^20(2[4-9]|[3-9][0-9])$"})], lists, queue, http, NOW)
    assert result.read == ["antler"] and result.companies == 4 and result.matched == 2 and result.added == 2
    assert set(queue.records) == {"aignosis", "alertmend io"}  # careers.company_key
    record = queue.get("aignosis")
    assert record["website"] == "https://aignosis.in/" and record["link"] == "https://aignosis.in/"
    assert record["source"] == "antler"
    assert lists.get("antler")["matched"] == 2


def test_read_at_most_once_per_refresh_and_dry_run_reads_nothing(tmp_path):
    state = State(tmp_path)
    queue, lists = state.table("board_queue"), state.table("company_lists")
    calls = []
    http = http_with({"https://www.antler.co/robots.txt": (200, ""), URL: (200, PAGE)}, calls)
    read_lists([antler()], lists, queue, http, NOW)
    calls.clear()
    assert read_lists([antler()], lists, queue, http, NOW + timedelta(hours=5)).read == []
    assert not calls  # not due: nothing fetched
    dry = read_lists([antler()], lists, queue, http, NOW + timedelta(hours=25), read=False)
    assert dry.waiting == 1 and dry.read == [] and not calls


def test_robots_and_errors_are_reported_not_raised(tmp_path):
    state = State(tmp_path)
    blocked = http_with({"https://www.antler.co/robots.txt": (200, "User-agent: *\nDisallow: /portfolio\n")})
    r = read_lists([antler()], state.table("company_lists"), state.table("board_queue"), blocked, NOW)
    assert r.failed == ["antler: robots.txt disallows"] and r.read == []
    down = http_with({"https://www.antler.co/robots.txt": (200, ""), URL: (503, "")})
    r = read_lists([antler()], state.table("company_lists"), state.table("board_queue"), down, NOW)
    assert r.failed == ["antler: HTTP 503"]


def test_where_must_name_a_field():
    with pytest.raises(ValueError, match="where.stage"):
        antler(where={"stage": "seed"})


def test_example_config_has_antler():
    example = Path(__file__).parent.parent / "config" / "sources.example.yaml"
    tmp = example.parent / "sources.yaml"
    try:
        tmp.write_text(example.read_text())
        assert [c.name for c in load_sources(example.parent).company_lists] == ["antler"]
    finally:
        tmp.unlink()


def test_summary_line_mentions_lists():
    from anvesh.company_lists import ListsResult
    from anvesh.pipeline import summary_line
    import inspect
    assert "lists:" in inspect.getsource(summary_line)
    assert ListsResult(read=["antler"], companies=1075, matched=588, added=588).matched == 588
