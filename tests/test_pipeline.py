from datetime import UTC, datetime

import httpx

from anvesh.config import FiltersConfig, SourcesConfig
from anvesh.http import Http
from anvesh.dedupe import SeenStories
from anvesh.pipeline import run_pass, summary_line
from anvesh.state import State

NOW = datetime(2026, 11, 28, 6, 0, tzinfo=UTC)
FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
<item><title>Acme raises $5M seed round</title><link>https://a.example/1</link>
<pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item>
<item><title>Zomato acquires Blinkit</title><link>https://a.example/2</link>
<pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item>
<item><title>Beta raises $9M Series A</title><link>https://a.example/3</link>
<pubDate>Mon, 23 Nov 2026 04:00:00 GMT</pubDate></item>
</channel></rss>"""


def make_http():
    def handler(request):
        if request.url.host == "good.example":
            return httpx.Response(200, content=FEED.encode())
        return httpx.Response(403, text="<html>blocked</html>")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Http(client=client, user_agent="test", sleep=lambda s: None)


def test_run_pass_keeps_fresh_funding_and_survives_broken_sources(monkeypatch):
    monkeypatch.delenv("SOME_KEY", raising=False)
    sources = SourcesConfig.model_validate({"sources": [
        {"name": "good", "adapter": "rss", "url": "https://good.example/feed"},
        {"name": "blocked", "adapter": "rss", "url": "https://blocked.example/feed"},
        {"name": "keyed", "adapter": "rss", "url": "https://good.example/k", "needs": ["SOME_KEY"]},
        {"name": "off", "adapter": "rss", "url": "https://good.example/off", "enabled": False},
    ]})
    result = run_pass(sources, FiltersConfig(), make_http(), NOW)
    assert [s.title for s in result.filtered.kept] == ["Acme raises $5M seed round"]
    assert dict(result.filtered.dropped) == {"excluded": 1, "too_old": 1}
    assert result.collected.failed == {"blocked": "blocked: HTTP 403"}
    assert result.collected.skipped == {"keyed": "needs SOME_KEY"}
    line = summary_line(result)
    assert "fetched 3 signals from 1 sources (1 failed, 1 skipped); kept 1" in line
    assert line.endswith("1 stories, 0 not tech (1 new, 0 already seen)")


def test_run_pass_skips_stories_seen_in_earlier_runs(tmp_path):
    sources = SourcesConfig.model_validate(
        {"sources": [{"name": "good", "adapter": "rss", "url": "https://good.example/feed"}]}
    )
    seen = SeenStories(State(tmp_path).table("seen_stories"), FiltersConfig().dedupe)
    first = run_pass(sources, FiltersConfig(), make_http(), NOW, seen)
    assert len(first.new) == 1
    for story in first.new:
        seen.remember(story, now=NOW)
    second = run_pass(sources, FiltersConfig(), make_http(), NOW, seen)
    assert second.new == [] and second.already_seen == 1


def test_all_sources_failed_only_when_none_answered():
    from anvesh.pipeline import Collected, all_sources_failed

    assert all_sources_failed(Collected(failed={"a": "a: HTTP 403", "b": "b: ConnectError"}))
    assert not all_sources_failed(Collected(ok=["c"], failed={"a": "a: HTTP 403"}))  # one worked
    assert not all_sources_failed(Collected(ok=["c"]))  # 304 / quiet day: ok, no signals
    assert not all_sources_failed(Collected(skipped={"d": "needs KEY"}))  # nothing was tried


def test_job_signals_are_held_not_sent():
    from anvesh.signals import Signal

    sources = SourcesConfig.model_validate({"sources": [
        {"name": "good", "adapter": "rss", "url": "https://good.example/feed"},
        {"name": "jobs", "adapter": "rss", "url": "https://good.example/jobs", "kind": "job"},
    ]})
    result = run_pass(sources, FiltersConfig(), make_http(), NOW)
    assert [s.title for s in result.filtered.kept] == ["Acme raises $5M seed round"]  # only from `good`
    assert {s.source for s in result.held} == {"jobs"} and all(s.kind == "job" for s in result.held)
    assert summary_line(result).endswith("; held (not sent yet): job=3")  # no profile: jobs held
    assert all(isinstance(s, Signal) for s in result.held)


JOB_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Jobs</title>
<item><title>DevOps Engineer</title><link>https://j.example/1</link></item>
<item><title>Senior SRE</title><link>https://j.example/2</link></item>
<item><title>Data Engineer</title><link>https://j.example/3</link></item>
<item><title>Accountant</title><link>https://j.example/4</link></item>
</channel></rss>"""


def test_profile_filters_job_titles_and_launches_stay_held():
    from anvesh.profile import Profile

    def handler(request):
        return httpx.Response(200, content=(JOB_FEED if "jobs" in request.url.path else FEED).encode())

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    sources = SourcesConfig.model_validate({"sources": [
        {"name": "jobs", "adapter": "rss", "url": "https://j.example/jobs", "kind": "job"},
        {"name": "launches", "adapter": "rss", "url": "https://j.example/launch", "kind": "launch"},
    ]})
    profile = Profile.model_validate({"roles": ["devops", "sre"], "experience_years": 1, "based_in": "india",
                                      "locations": ["remote"], "visa": False})
    result = run_pass(sources, FiltersConfig(), http, NOW, profile=profile)
    assert [s.title for s, _ in result.jobs.kept] == ["DevOps Engineer"]
    assert result.jobs.dropped_by_gate() == {"no_role": 1, "other_role": 1, "seniority": 1}
    assert {s.kind for s in result.held} == {"launch"}  # jobs no longer held
    line = summary_line(result)
    assert "; jobs: 1 fit your profile (1 new), dropped no_role=1 other_role=1 seniority=1" in line
    assert line.endswith("; held (not sent yet): launch=3")
