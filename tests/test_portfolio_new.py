"""Portfolio newcomers: a company NEW on an investor's page since the last read is a funding signal."""

from datetime import UTC, datetime, timedelta

from test_company_lists import http_with  # pytest puts tests/ on the import path

from anvesh.company_lists import read_lists
from anvesh.config import CompanyList, FiltersConfig, SourcesConfig
from anvesh.dedupe import dedupe
from anvesh.digest import story_tag
from anvesh.signals import Signal
from anvesh.state import State

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
URL = "https://www.accel.com/portfolio"


def page(*sites):
    return "".join(f'<a href="https://{s}">{s.split(".")[0].title()}</a>' for s in sites) + "<footer></footer>"


def accel(**kw):
    return CompanyList.model_validate({"name": "accel", "url": URL, "format": "websites", "end": "<footer", **kw})


def read(state, html, when, lst=None):
    http = http_with({"https://www.accel.com/robots.txt": (200, ""), URL: (200, html)})
    return read_lists([lst or accel()], state.table("company_lists"), state.table("board_queue"), http, when)


def test_first_read_silent_then_only_newcomers(tmp_path):
    state = State(tmp_path)
    old = [f"co{i}.com" for i in range(20)]
    assert read(state, page(*old), NOW).new_signals == []  # first read: who is there, nothing sent
    r = read(state, page(*old, "newco.ai"), NOW + timedelta(hours=25))
    assert [(s.title, s.company, s.website, s.publisher, s.summary) for s in r.new_signals] == [
        ("Newco gets backing from Accel", "Newco", "https://newco.ai", "Accel", "new in Accel's portfolio")]
    assert r.new_signals[0].published  # dated now: counts as fresh news
    # a name that drops off the page and comes back later is not new again
    read(state, page(*old), NOW + timedelta(hours=50))
    assert read(state, page(*old, "newco.ai"), NOW + timedelta(hours=75)).new_signals == []


def test_redesign_is_recorded_not_sent(tmp_path):
    state = State(tmp_path)
    read(state, page(*[f"co{i}.com" for i in range(20)]), NOW)
    r = read(state, page(*[f"other{i}.com" for i in range(20)]), NOW + timedelta(hours=25))
    assert r.new_signals == [] and r.reshuffled == ["accel (20 new)"]


def test_announce_off_and_label(tmp_path):
    state = State(tmp_path)
    lst = accel(announce=False)
    read(state, page("a.com"), NOW, lst)
    assert read(state, page("a.com", "b.com"), NOW + timedelta(hours=25), lst).new_signals == []
    assert accel(name="sv_angel").tag() == "new in Sv Angel's portfolio"
    assert accel(label="SV Angel").tag() == "new in SV Angel's portfolio"


def test_newcomer_in_the_news_merges_into_the_news_story(tmp_path):
    state = State(tmp_path)
    read(state, page(*[f"co{i}.com" for i in range(20)]), NOW)
    r = read(state, page(*[f"co{i}.com" for i in range(20)], "newco.ai"), NOW + timedelta(hours=25))
    news = Signal("inc42", "Newco raises $5M seed led by Accel", "https://inc42.com/newco", "Inc42",
                  "2026-12-11T10:00:00+00:00", "IN")
    stories = dedupe([news] + r.new_signals, FiltersConfig().dedupe)
    tags = {"accel": accel().tag()}
    assert len(stories) == 1 and story_tag(stories[0], tags) == ""  # shown as news, not tagged
    alone = dedupe(r.new_signals, FiltersConfig().dedupe)
    assert story_tag(alone[0], tags) == "new in Accel's portfolio"


def test_run_pass_sends_portfolio_newcomer_as_a_story(tmp_path):
    from anvesh.config import CareersSettings
    from anvesh.pipeline import run_pass, summary_line
    from anvesh.profile import Profile

    state = State(tmp_path)
    profile = Profile.model_validate({"roles": ["devops"], "experience_years": 1, "based_in": "india",
                                      "locations": ["india", "remote"], "visa": True})
    sources = SourcesConfig.model_validate({"sources": [], "company_lists": [
        {"name": "accel", "url": URL, "format": "websites", "end": "<footer"}]})
    old = [f"co{i}.com" for i in range(20)]

    def run(html, when):
        http = http_with({"https://www.accel.com/robots.txt": (200, ""), URL: (200, html)})
        return run_pass(sources, FiltersConfig(), http, when, profile=profile, known_sources=state.table("sources"),
                        careers=CareersSettings(discover_per_run=0), company_boards=state.table("company_boards"),
                        board_queue=state.table("board_queue"), list_state=state.table("company_lists"))

    assert run(page(*old), NOW).new == []
    p = run(page(*old, "newco.ai"), NOW + timedelta(hours=25))
    assert [s.signal.title for s in p.new] == ["Newco gets backing from Accel"]
    assert "1 new in portfolios" in summary_line(p)
