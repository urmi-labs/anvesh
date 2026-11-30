"""HN "Who is hiring" thread: each top-level comment becomes a job signal."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from anvesh.adapters import fetch
from anvesh.adapters.base import SourceError
from anvesh.adapters.hn_thread import first_line, parse_post, parse_thread, thread_id
from anvesh.config import Source
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.titles import TitleFilter, filter_jobs

NOW = datetime(2026, 12, 1, 20, 0, tzinfo=UTC)
SEARCH = {"hits": [
    {"objectID": "500", "title": "Ask HN: Who wants to be hired? (December 2026)"},
    {"objectID": "400", "title": "Ask HN: Freelancer? Seeking freelancer? (December 2026)"},
    {"objectID": "300", "title": "Ask HN: Who is hiring? (December 2026)"},
    {"objectID": "100", "title": "Ask HN: Who is hiring? (November 2026)"},
]}
THREAD = {"id": 300, "children": [
    {"id": 301, "created_at": "2026-12-01T16:00:00.000Z",
     "text": "Lupa Robotics | DevOps Engineer | Bangalore, India | ONSITE | Full-time | ₹25L<p>We are YC W26. "
             "1+ years of experience with Kubernetes. Email jobs&#x40;lupa.ai</p>",
     "children": [{"id": 302, "text": "Is this open to freshers?", "created_at": "2026-12-01T17:00:00.000Z"}]},
    {"id": 303, "created_at": "2026-12-01T15:00:00.000Z",
     "text": "Acme | Senior SRE, Platform Engineer | San Francisco, CA | REMOTE (US only) | $180k<p>Series B.</p>"},
    {"id": 304, "created_at": "2026-12-01T14:00:00.000Z",
     "text": "Bigco is hiring engineers in Berlin. See our site.<p>Apply on the site.</p>"},
    {"id": 305, "created_at": "2026-12-01T13:00:00.000Z", "text": None},  # deleted
    {"id": 306, "created_at": "2026-12-01T12:00:00.000Z",
     "text": "Tinyco | Founding Infrastructure Engineer | Remote (Anywhere) <p>Seed stage, 4 people.</p>"},
]}


def source(**changes):
    data = {"name": "hn_whoishiring", "adapter": "hn_thread", "kind": "job", "region": "GLOBAL",
            "url": "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10"}
    data.update(changes)
    return Source.model_validate(data)


def test_thread_id_picks_newest_who_is_hiring():
    assert thread_id(SEARCH) == "300"
    assert thread_id({"hits": [{"objectID": "1", "title": "Ask HN: Who wants to be hired?"}]}) is None
    assert thread_id([]) is None


@pytest.mark.parametrize("line, expected", [
    ("Lupa Robotics | DevOps Engineer | Bangalore, India | ONSITE | Full-time | ₹25L",
     ("DevOps Engineer", "Lupa Robotics", "Bangalore, India, ONSITE", False)),
    ("Acme | Senior SRE, Platform Engineer | San Francisco, CA | REMOTE (US only) | $180k",
     ("Senior SRE, Platform Engineer", "Acme", "San Francisco, CA, REMOTE (US only)", True)),
    ("Tinyco | Founding Infrastructure Engineer | Remote (Anywhere)",
     ("Founding Infrastructure Engineer", "Tinyco", "Remote (Anywhere)", True)),
    ("Bigco is hiring engineers in Berlin. See our site.",
     ("Bigco is hiring engineers in Berlin. See our site.", "", "", None)),
    ("Zed | Backend Engineer | Hybrid, Toronto | No remote", ("Backend Engineer", "Zed", "Hybrid, Toronto, No remote", False)),
])
def test_parse_post(line, expected):
    assert parse_post(line) == expected


def test_first_line_stops_at_paragraph():
    assert first_line("Acme | SRE | Remote<p>Long text</p>") == "Acme | SRE | Remote"
    assert first_line("A &amp; B | SRE") == "A & B | SRE"


def test_parse_thread_top_level_comments_only():
    signals = parse_thread(source(), THREAD, NOW)
    assert [s.title for s in signals] == ["DevOps Engineer", "Senior SRE, Platform Engineer",
                                          "Bigco is hiring engineers in Berlin. See our site.",
                                          "Founding Infrastructure Engineer"]  # no reply, no deleted comment
    lupa = signals[0]
    assert lupa.link == "https://news.ycombinator.com/item?id=301" and lupa.company == "Lupa Robotics"
    assert lupa.published == "2026-12-01T16:00:00Z" and lupa.kind == "job" and lupa.remote is False
    assert "jobs@lupa.ai" in lupa.summary  # the email stays in the text, for enrichment later


def test_funded_only():
    signals = parse_thread(source(funded_only=True), THREAD, NOW)
    assert [s.company for s in signals] == ["Lupa Robotics", "Tinyco"]  # YC W26, Seed/Founding; Series B is not early


def test_profile_judges_posts_like_any_job():
    me = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1,
                                             "based_in": "india", "locations": ["india", "remote"], "visa": True}))
    result = filter_jobs(parse_thread(source(), THREAD, NOW), me)
    assert sorted(s.title for s, _ in result.kept) == ["DevOps Engineer", "Founding Infrastructure Engineer"]
    gates = {s.company: d.gate for s, d in result.dropped}
    assert gates["Acme"] == "seniority"  # "Senior" in the title: dropped before location (US only) is checked


def make_http(calls, search=SEARCH, thread=THREAD, status=200):
    def handler(request):
        calls.append(str(request.url))
        if request.url.path.endswith("/search_by_date"):
            return httpx.Response(status, content=json.dumps(search).encode())
        if request.url.path == "/api/v1/items/300":
            return httpx.Response(200, content=json.dumps(thread).encode())
        return httpx.Response(404)
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_fetch_reads_search_then_thread():
    calls = []
    signals = fetch(source(), make_http(calls))
    assert len(signals) == 4 and calls[1] == "https://hn.algolia.com/api/v1/items/300"


def test_fetch_errors_are_source_errors():
    with pytest.raises(SourceError, match="HTTP 503"):
        fetch(source(), make_http([], status=503))
    with pytest.raises(SourceError, match="no 'Who is hiring' story"):
        fetch(source(), make_http([], search={"hits": []}))


# Real first lines from the November 2026 thread (checked 2026-11-30 on the maintainer's machine).
@pytest.mark.parametrize("line, title, location", [
    ("LiveKit | VoiceAI, webRTC | Remote | Full Time LiveKit is building the infrastructure layer for the "
     "voice-driven era of computing. Our platform gives developers everything they need",
     "VoiceAI, webRTC", "VoiceAI, webRTC, Remote"),  # the sentence is not the role; unplaceable text shown as written
    ("Zefr | Site Reliability Engineer | Los Angeles, CA (Marina del Rey), On-site 2-3x per week",
     "Site Reliability Engineer", "Los Angeles, CA (Marina del Rey), On-site 2-3x per week"),
])
def test_real_lines(line, title, location):
    got_title, _, got_location, _ = parse_post(line)
    assert (got_title, got_location) == (title, location)


def test_real_posts_judged_right():
    me = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform"], "experience_years": 1,
                                             "based_in": "india", "locations": ["india", "remote"], "visa": True}))
    lines = {
        "simple": "Simple Analytics | DevOps Engineer | REMOTE (worldwide, any timezone)",
        "zefr": "Zefr | Site Reliability Engineer | Los Angeles, CA (Marina del Rey), On-site 2-3x per week",
        "united": "United Risk | Early-Career AI Engineers – Full-Stack, Data Science, Infrastructure/DevOps "
                  "(10 openings) | New York, NY | HYBRID (2 days/week in office)",
        "livekit": "LiveKit | VoiceAI, webRTC | Remote | Full Time LiveKit is building the infrastructure layer for "
                   "the voice-driven era of computing. Our platform gives developers everything they need",
    }
    thread = {"children": [{"id": i, "created_at": "2026-11-03T10:00:00Z", "text": text}
                           for i, text in enumerate(lines.values(), 1)]}
    result = filter_jobs(parse_thread(source(), thread, NOW), me)
    assert [s.company for s, _ in result.kept] == ["Simple Analytics"]
    gates = {s.company: d.gate for s, d in result.dropped}
    assert gates == {"Zefr": "location", "United Risk": "location", "LiveKit": "no_role"}
