from datetime import datetime, timedelta, timezone

import httpx
import pytest

from anvesh.check import age_text, count_json_items, run_check, select_sources
from anvesh.config import SourcesConfig
from anvesh.http import Http

FIELDS = {"title": "title", "link": "url"}
RSS = '<?xml version="1.0"?><rss><channel><item>a</item><item>b</item></channel></rss>'
EMPTY_RSS = '<?xml version="1.0"?><rss><channel></channel></rss>'


def make_config(*sources):
    return SourcesConfig.model_validate({"sources": list(sources)})


def make_http(routes):
    def handler(request):
        status, body = routes[request.url.host]
        return httpx.Response(status, text=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Http(client=client, user_agent="test", sleep=lambda s: None)


def test_verdicts_for_each_kind_of_reply(monkeypatch):
    monkeypatch.delenv("RADAR_CONTACT", raising=False)
    config = make_config(
        {"name": "good_feed", "adapter": "rss", "url": "https://good.com/feed"},
        {"name": "empty_feed", "adapter": "rss", "url": "https://empty.com/feed"},
        {"name": "html_page", "adapter": "rss", "url": "https://html.com/feed"},
        {"name": "gone", "adapter": "rss", "url": "https://gone.com/feed"},
        {"name": "good_api", "adapter": "json_api", "url": "https://api.com/jobs", "fields": FIELDS},
        {"name": "bad_api", "adapter": "json_api", "url": "https://bad.com/jobs", "fields": FIELDS},
        {"name": "sec", "adapter": "json_api", "url": "https://sec.gov/x", "needs": ["RADAR_CONTACT"], "fields": FIELDS},
        {"name": "paused", "adapter": "rss", "url": "https://good.com/feed", "enabled": False},
    )
    http = make_http(
        {
            "good.com": (200, RSS),
            "empty.com": (200, EMPTY_RSS),
            "html.com": (200, "<html><body>Not a feed</body></html>"),
            "gone.com": (404, "missing"),
            "api.com": (200, '{"jobs": [{"id": 1}, {"id": 2}, {"id": 3}]}'),
            "bad.com": (200, "<html>oops</html>"),
        }
    )
    lines = []
    results = run_check(config, http, echo=lines.append)
    verdicts = {r.label: (r.verdict, r.items, r.reason) for r in results}
    assert verdicts == {
        "good_feed": ("OK", 2, ""),
        "empty_feed": ("WARN", 0, "feed has no items"),
        "html_page": ("FAIL", None, "not an RSS or Atom feed"),
        "gone": ("FAIL", None, "HTTP 404"),
        "good_api": ("OK", 3, ""),
        "bad_api": ("FAIL", None, "reply is not JSON"),
        "sec": ("SKIP", None, "needs RADAR_CONTACT"),
    }
    assert "paused" not in verdicts
    assert lines[-1].endswith("7 checked: 2 ok, 1 warn, 3 fail, 1 skipped")


def test_include_disabled():
    config = make_config({"name": "paused", "adapter": "rss", "url": "https://good.com/feed", "enabled": False})
    results = run_check(config, make_http({"good.com": (200, RSS)}), include_disabled=True, echo=lambda s: None)
    assert [r.label for r in results] == ["paused"]


def test_connection_error_is_a_fail_not_a_crash():
    def handler(request):
        raise httpx.ConnectError("down")

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    config = make_config({"name": "down", "adapter": "rss", "url": "https://down.com/feed"})
    [result] = run_check(config, http, echo=lambda s: None)
    assert result.verdict == "FAIL" and result.reason == "ConnectError"


def test_count_json_items():
    assert count_json_items([1, 2]) == 2
    assert count_json_items({"meta": {}, "data": [1, 2, 3]}) == 3
    assert count_json_items({"total": 5}) is None


DATED_RSS = (
    '<?xml version="1.0"?><rss version="2.0"><channel>'
    "<item><title>a</title><pubDate>Mon, 30 Nov 2026 10:00:00 GMT</pubDate></item>"
    "<item><title>b</title><pubDate>Wed, 02 Dec 2026 07:00:00 GMT</pubDate></item>"
    "<item><title>c</title></item>"
    "</channel></rss>"
)
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def test_newest_item_age_is_shown_for_feeds():
    config = make_config({"name": "dated", "adapter": "rss", "url": "https://good.com/feed"})
    lines = []
    [result] = run_check(config, make_http({"good.com": (200, DATED_RSS)}), echo=lines.append, now=NOW)
    assert result.newest == datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    assert lines[0].endswith("newest 5h ago")


def test_undated_feed_has_no_newest():
    config = make_config({"name": "plain", "adapter": "rss", "url": "https://good.com/feed"})
    [result] = run_check(config, make_http({"good.com": (200, RSS)}), echo=lambda s: None, now=NOW)
    assert result.newest is None


def test_age_text():
    assert age_text(NOW - timedelta(minutes=40), NOW) == "40m ago"
    assert age_text(NOW - timedelta(hours=30), NOW) == "30h ago"
    assert age_text(NOW - timedelta(days=5), NOW) == "5d ago"
    assert age_text(NOW + timedelta(hours=1), NOW) == "0m ago"


def test_only_checks_named_sources_even_when_disabled():
    config = make_config(
        {"name": "one", "adapter": "rss", "url": "https://good.com/feed"},
        {"name": "two", "adapter": "rss", "url": "https://good.com/feed", "enabled": False},
        {"name": "three", "adapter": "rss", "url": "https://good.com/feed"},
    )
    assert [s.name for s in select_sources(config, only=["two", "one", "two"])] == ["two", "one"]


def test_only_unknown_name_is_an_error():
    config = make_config({"name": "one", "adapter": "rss", "url": "https://good.com/feed"})
    with pytest.raises(ValueError, match="no source named nope"):
        select_sources(config, only=["nope"])


def test_window_overrides_google_news_only_for_the_check():
    config = make_config(
        {"name": "gn", "adapter": "google_news", "query": "site:x.com raises", "regions": ["US"]},
        {"name": "feed", "adapter": "rss", "url": "https://good.com/feed"},
    )
    seen = []

    def handler(request):
        seen.append(request.url.params.get("q"))
        return httpx.Response(200, text=RSS)

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    run_check(config, http, echo=lambda s: None, window="7d")
    assert seen == ["site:x.com raises when:7d", None]
    assert config.sources[0].window == "1d"  # config itself unchanged
