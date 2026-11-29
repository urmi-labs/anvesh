"""FS3 step 2: find a startup's careers board on Greenhouse, Lever or Ashby (all offline)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from anvesh.careers import find_board, slug_candidates
from anvesh.http import Http
from anvesh.state import State

NOW = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)

GREENHOUSE = {
    "/v1/boards/trella": {"name": "Trella"},
    "/v1/boards/trella/jobs": {"jobs": [
        {"title": "DevOps Engineer", "absolute_url": "https://job-boards.greenhouse.io/trella/jobs/1",
         "location": {"name": "Cairo, Egypt"}, "first_published": "2026-11-20T10:00:00Z",
         "content": "&lt;p&gt;Join Trella. 1+ years of experience.&lt;/p&gt;"},
    ]},
    "/v1/boards/embo": {"name": "Embodied Robotics Ltd"},  # a different company owns this slug
    "/v1/boards/embo/jobs": {"jobs": []},
}
LEVER = {
    "/v0/postings/sooner": [
        {"text": "Site Reliability Engineer", "hostedUrl": "https://jobs.lever.co/sooner/1", "workplaceType": "remote",
         "categories": {"location": "Dubai, UAE"}, "createdAt": 1764400000000,
         "descriptionPlain": "Sooner helps first-time homebuyers.", "additionalPlain": ""},
    ],
    "/v0/postings/emptyco": [],
}
ASHBY = {
    "/posting-api/job-board/lupa": {"jobs": [
        {"title": "Platform Engineer", "jobUrl": "https://jobs.ashbyhq.com/lupa/1", "location": "Remote",
         "isRemote": True, "publishedAt": "2026-11-28T09:00:00Z", "descriptionPlain": "Build robot infra."},
    ]},
}


def make_http(calls=None):
    def handler(request):
        if calls is not None:
            calls.append(f"{request.url.host}{request.url.path}")
        table = {"boards-api.greenhouse.io": GREENHOUSE, "api.lever.co": LEVER, "api.ashbyhq.com": ASHBY}
        data = table.get(request.url.host, {}).get(request.url.path)
        if data is None:
            return httpx.Response(404, json={"ok": False, "error": "Document not found"})
        return httpx.Response(200, content=json.dumps(data).encode())

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_slug_candidates():
    assert slug_candidates("Lupa Robotics") == ["luparobotics", "lupa-robotics", "lupa"]
    assert slug_candidates("Trella") == ["trella"]
    assert slug_candidates("ARK Capture Solutions") == ["arkcapturesolutions", "ark-capture-solutions"]
    assert slug_candidates("M") == [] and slug_candidates("009") == []  # too ambiguous to look up


def test_greenhouse_board_verified_by_name():
    board = find_board("Trella", make_http())
    assert (board.ats, board.slug, board.verified, board.label) == ("greenhouse", "trella", True, "Greenhouse")
    [job] = board.jobs
    assert (job.title, job.location, job.company, job.kind) == ("DevOps Engineer", "Cairo, Egypt", "Trella", "job")
    assert job.summary == "Join Trella. 1+ years of experience."  # double-escaped HTML made plain
    assert board.url == "https://job-boards.greenhouse.io/trella"


def test_greenhouse_board_of_another_company_is_unverified():
    board = find_board("Embo", make_http())
    assert board.ats == "greenhouse" and not board.verified and board.label == "Greenhouse, unverified match"


def test_lever_board_verified_when_name_in_jobs():
    board = find_board("Sooner", make_http())
    assert (board.ats, board.verified) == ("lever", True)
    assert board.jobs[0].remote is True and board.jobs[0].location == "Dubai, UAE"


def test_ashby_board_found_by_first_word_unverified():
    board = find_board("Lupa Robotics", make_http())
    assert (board.ats, board.slug, board.verified) == ("ashby", "lupa", False)  # "Lupa Robotics" not in the text


def test_empty_lever_board_counts_as_not_found():
    assert find_board("Emptyco", make_http()) is None


def test_not_found_and_short_names():
    assert find_board("Nowhere Labs", make_http()) is None
    calls = []
    assert find_board("M", make_http(calls)) is None and calls == []


def test_cache_skips_lookups(tmp_path):
    cache = State(tmp_path).table("company_boards")
    calls = []
    assert find_board("Nowhere", make_http(calls), cache, NOW) is None
    assert cache.get("nowhere")["none"] is True
    calls.clear()
    assert find_board("Nowhere", make_http(calls), cache, NOW + timedelta(days=1)) is None and calls == []
    assert find_board("Nowhere", make_http(calls), cache, NOW + timedelta(days=8)) is None and calls  # rechecked

    find_board("Sooner", make_http(), cache, NOW)
    calls.clear()
    board = find_board("Sooner", make_http(calls), cache, NOW + timedelta(days=1))
    assert board.ats == "lever" and calls == ["api.lever.co/v0/postings/sooner"]  # straight to the known board


def test_network_error_is_not_cached(tmp_path):
    def broken(request):
        raise httpx.ConnectError("down")

    http = Http(client=httpx.Client(transport=httpx.MockTransport(broken)), user_agent="t", sleep=lambda s: None)
    cache = State(tmp_path).table("company_boards")
    assert find_board("Trella", http, cache, NOW) is None
    assert cache.get("trella") is None  # next run tries again


@pytest.mark.parametrize(
    "name, other, same",
    [("Trella", "Trella Inc", True), ("Embo", "Embodied Robotics Ltd", False),
     ("Lupa Robotics", "Lupa Robotics GmbH", True), ("Pai Defence", "Pai", False), ("Sooner", "", False)],
)
def test_same_name_whole_words(name, other, same):
    from anvesh.careers import _same_name

    assert _same_name(name, other) is same
