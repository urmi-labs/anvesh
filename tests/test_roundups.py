"""Weekly funding roundups: one story per startup from the article's deal table (real Inc42 page, trimmed)."""

from datetime import UTC, datetime
from pathlib import Path

import httpx

from anvesh.config import FiltersConfig, RoundupSettings, Source, SourcesConfig, load_filters
from anvesh.dedupe import dedupe
from anvesh.http import Http
from anvesh.roundups import expand, is_roundup, table_rows
from anvesh.signals import Signal
from anvesh.state import State

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
PAGE = (Path(__file__).parent / "fixtures" / "inc42_roundup_2026-11-28.html").read_text(encoding="utf-8")
LINK = "https://inc42.com/buzz/from-finnable-to-m-indian-startups-raised-about-147-mn-this-week/"
TITLE = "From Finnable To M — Indian Startups Raised About $147 Mn This Week"


def signal(title=TITLE, link=LINK):
    return Signal("inc42", title, link, "Inc42", "2026-11-28T04:30:00Z", "IN", "Weekly report")


def make_http(calls, status=200):
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(status, text=PAGE)
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_table_rows_from_the_real_page():
    rows = table_rows(PAGE)
    assert len(rows) == 15  # the "Source: Inc42" notes row and the empty layout table are skipped
    assert rows[0]["name"] == "Finnable" and rows[0]["funding round size"] == "$43.8 Mn"
    assert rows[5]["funding round size"] == "$10 Mn"  # "$10 Mn*" (mix of primary and secondary)
    assert rows[7]["name"] == "M" and rows[7]["funding round type"] == ""  # "–" means not stated


def test_is_roundup():
    settings = RoundupSettings()
    assert is_roundup(signal(), settings)
    assert not is_roundup(signal(title="Finnable raises $43.8 Mn"), settings)
    assert not is_roundup(signal(link="https://yourstory.com/2026/11/weekly-funding-roundup-nov-21-27"), settings)
    assert is_roundup(signal(title="[Weekly funding roundup Nov 21-27] VC inflow dips",
                             link="https://yourstory.com/x"), RoundupSettings(hosts=["yourstory.com"]))


def test_expand_replaces_the_roundup_with_its_rows(tmp_path):
    other = Signal("inc42", "Astrobase Raises $75 Mn", "https://inc42.com/astrobase", "Inc42", None, "IN")
    calls = []
    cache = State(tmp_path).table("roundups")
    result = expand([signal(), other], RoundupSettings(), make_http(calls), cache, NOW)
    assert (result.roundups, result.rows) == (1, 15) and len(result.signals) == 16 and calls == [LINK]
    lawvek = next(s for s in result.signals if s.company == "Lawvek")
    assert lawvek.title == "Lawvek raises $550K (Pre-Seed)" and lawvek.link == LINK + "?startup=lawvek"
    assert "AI; Application Layer; B2B; investors: Neon Fund, Inzas Ventures" in lawvek.summary
    assert lawvek.published == "2026-11-28T04:30:00Z" and lawvek.region == "IN"
    wild = next(s for s in result.signals if s.company == "indē wild")
    assert wild.title == "indē wild raises funding"  # no amount, no round stated
    again = expand([signal()], RoundupSettings(), make_http(calls), cache, NOW)
    assert again.rows == 15 and calls == [LINK]  # second run: rows from the cache, no request


def test_unreadable_or_tableless_article_stays_one_story():
    result = expand([signal()], RoundupSettings(), make_http([], status=503))
    assert result.failed == 1 and [s.title for s in result.signals] == [TITLE]

    def no_table(request):
        return httpx.Response(200, text="<p>Weekly Funding Rundown & more: newsletter</p>")
    http = Http(client=httpx.Client(transport=httpx.MockTransport(no_table)), user_agent="t", sleep=lambda s: None)
    result = expand([signal(title="The Agentic Commerce Catch-22, Weekly Funding Rundown & More")],
                    RoundupSettings(), http)
    assert result.rows == 0 and len(result.signals) == 1


def test_off_and_max_rows():
    assert expand([signal()], RoundupSettings(enabled=False), make_http([])).signals == [signal()]
    assert expand([signal()], RoundupSettings(max_rows=3), make_http([])).rows == 3


def test_row_merges_with_the_outlets_own_story():
    own = Signal("inc42", "Finnable Bags $43.8 Mn In Series C Round", "https://inc42.com/finnable", "Inc42", None, "IN")
    result = expand([signal(), own], RoundupSettings(), make_http([]))
    finnable = [s for s in dedupe(result.signals, FiltersConfig().dedupe) if "Finnable" in s.signal.title]
    assert len(finnable) == 1  # same name + same amount: one story, the outlet's own link kept


def test_example_filters_file_has_the_default_roundups(tmp_path):
    import shutil
    shutil.copy(Path(__file__).parent.parent / "config" / "filters.example.yaml", tmp_path / "filters.yaml")
    assert load_filters(tmp_path).roundups == RoundupSettings()


def test_run_pass_sends_rows_as_stories(tmp_path):
    from anvesh.pipeline import run_pass, summary_line
    feed = f"""<?xml version="1.0"?><rss version="2.0"><channel><title>Inc42</title>
<item><title>{TITLE}</title><link>{LINK}</link><pubDate>Sat, 28 Nov 2026 04:30:00 GMT</pubDate></item>
</channel></rss>"""

    def handler(request):
        return httpx.Response(200, text=feed if request.url.host == "inc42.example" else PAGE)
    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    sources = SourcesConfig(sources=[Source(name="inc42", adapter="rss", url="https://inc42.example/feed", region="IN")])
    p = run_pass(sources, FiltersConfig(), http, NOW, roundup_cache=State(tmp_path).table("roundups"))
    titles = [s.signal.title for s in p.stories]
    assert "Lawvek raises $550K (Pre-Seed)" in titles and TITLE not in titles
    assert "roundups: 1 split into 15 startups" in summary_line(p)
