"""Board watch step (a): better careers-board slug guesses from the source's slug and the website domain."""

from datetime import UTC, datetime

import pytest

from anvesh.adapters.json_api import parse_records
from anvesh.careers import _tries, domain_stem, find_board, mark_stories, slug_candidates
from anvesh.config import CareersSettings, Settings, Source
from anvesh.dedupe import Story
from anvesh.signals import Signal
from test_careers import ME, make_http  # pytest puts tests/ on the import path

NOW = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)


@pytest.mark.parametrize("website, stem", [
    ("https://www.resend.com/about", "resend"),
    ("resend.com", "resend"),
    ("https://app.acme.io", "acme"),
    ("https://acme.co.in", "acme"),
    ("https://www.acme.co.uk/", "acme"),
    ("https://lupa-robotics.com", "lupa-robotics"),
    ("https://acme.vercel.app", "acme"),
    ("https://www.ycombinator.com/companies/acme", ""),  # a YC page, not the company's domain
    ("https://linkedin.com/company/acme", ""),
    ("http://localhost:8000", ""),
    ("", ""),
])
def test_domain_stem(website, stem):
    assert domain_stem(website) == stem


def test_slug_candidates_best_first():
    assert slug_candidates("Trigger.dev", slug="trigger-dev", website="https://trigger.dev") == [
        "trigger-dev", "trigger", "triggerdev"]
    assert slug_candidates("Resend", slug="resend", website="https://resend.com") == ["resend"]  # no repeats
    assert slug_candidates("Lupa Robotics") == ["luparobotics", "lupa-robotics", "lupa"]  # name only: as before


def test_short_name_is_looked_up_when_slug_or_website_is_usable():
    assert slug_candidates("M") == []
    assert slug_candidates("M", website="https://mpay.in") == ["mpay"]
    assert slug_candidates("M", slug="m") == []  # a too-short slug is as ambiguous as the name


def test_other_ats_only_try_the_first_guesses():
    tries = _tries(["a1", "b2", "c3"], ["greenhouse", "lever", "ashby"], ["greenhouse", "ashby"], 2)
    assert tries == [("greenhouse", "a1"), ("lever", "a1"), ("ashby", "a1"),
                     ("greenhouse", "b2"), ("lever", "b2"), ("ashby", "b2"),
                     ("greenhouse", "c3"), ("ashby", "c3")]
    assert len(_tries(["a1", "b2", "c3"], ["greenhouse", "lever"])) == 6  # defaults: every ATS, every guess


def test_board_found_through_the_website_domain():
    calls = []
    # the name gives no slug on any board; the website's domain is Lupa's Ashby slug
    board = find_board("Lupa Labs Inc", make_http(calls), website="https://lupa.ai")
    assert board is not None and board.ats == "ashby" and board.slug == "lupa"
    assert calls[0].startswith("boards-api.greenhouse.io/v1/boards/lupa")  # domain guess tried first


def test_mark_stories_passes_slug_and_website():
    s = Signal("yc_hiring", "Lupa Labs Inc (YC Fall 2025): robots", "https://www.ycombinator.com/companies/lupa-labs",
               "yc_hiring", None, "GLOBAL", kind="funding", company="Lupa Labs Inc", slug="lupa-labs",
               website="https://lupa.ai")
    marks = mark_stories([Story(s, ["yc_hiring"], signals=[s])], ME, make_http(), CareersSettings())
    [mark] = marks.values()
    assert mark.board is not None and mark.board.slug == "lupa"
    assert [j.title for j in mark.fits] == ["Platform Engineer"]


def test_json_api_maps_slug_and_website():
    source = Source.model_validate({
        "name": "yc_hiring", "adapter": "json_api", "url": "https://yc-oss.github.io/api/companies/hiring.json",
        "region": "GLOBAL", "all_funded": True, "items": "",
        "fields": {"title_template": "{name}", "link": "url", "company": "name", "slug": "slug", "website": "website"}})
    [signal, bare] = parse_records(source, [
        {"name": "Acme", "slug": "acme", "url": "https://www.ycombinator.com/companies/acme", "website": "https://acme.dev"},
        {"name": "Bare", "url": "https://www.ycombinator.com/companies/bare"}], NOW)
    assert (signal.slug, signal.website) == ("acme", "https://acme.dev")
    assert (bare.slug, bare.website) == ("", "")


def test_settings_defaults():
    careers = Settings().careers
    assert careers.all_slugs_ats == ["greenhouse", "ashby"] and careers.other_ats_slugs == 2
