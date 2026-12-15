"""Board watch priority (2026-12-13): priority boards every watch_interval_minutes, the rest once a day."""

from datetime import timedelta

from test_discovery import make_http  # pytest puts tests/ on the import path
from test_watch import ME, NOW, boards, run

from anvesh.config import CareersSettings
from anvesh.state import State, to_iso
from anvesh.titles import Decision, JobsResult
from anvesh.signals import Signal
from anvesh.watch import is_priority, mark_fits, watch_boards

S = CareersSettings()  # interval 120, cold 1440, hot 30 days, new 7 days


def test_priority_rules():
    old = to_iso(NOW - timedelta(days=40))
    assert is_priority({}, None, S, NOW)  # never read
    assert is_priority({"pinned": True}, {"fetched": old, "first_seen": old}, S, NOW)  # watch_companies
    recent = to_iso(NOW - timedelta(days=3))
    assert not is_priority({}, {"fetched": old, "first_seen": recent}, S, NOW)  # found lately, not news (2026-12-15)
    assert is_priority({}, {"fetched": old, "first_seen": old}, S, NOW, {"fresh": recent})  # funding story lately
    assert not is_priority({}, {"fetched": old, "first_seen": old}, S, NOW, {"fresh": old})  # story 40 days ago
    assert not is_priority({}, {"fetched": old, "first_seen": old}, CareersSettings(watch_new_days=0), NOW,
                           {"fresh": recent})  # 0 = no "new" tier
    assert not is_priority({}, {"fetched": old, "first_seen": old}, S, NOW)  # old, never a fitting role
    assert is_priority({}, {"fetched": old, "first_seen": old, "fit": to_iso(NOW - timedelta(days=5))}, S, NOW)
    assert not is_priority({}, {"fetched": old, "first_seen": old, "fit": old}, S, NOW)  # fit 40 days ago


def old_board(state):
    """Lupa, read once 20 days ago (no longer new), never a fitting role marked."""
    cache, fetches = boards(state), state.table("source_fetches")
    past = NOW - timedelta(days=20)
    fetches.upsert("board:ashby:lupa", {"fetched": to_iso(past)}, now=past)
    return cache, fetches


def test_cold_board_waits_a_day_hot_board_does_not(tmp_path):
    state = State(tmp_path)
    cache, fetches = old_board(state)
    fetches.upsert("board:ashby:lupa", {"fetched": to_iso(NOW - timedelta(hours=3))}, now=NOW)
    cold = watch_boards(cache, make_http(), S, NOW, fetches)
    assert cold.due == 0 and cold.read == []  # read 3 h ago, cold: once per 1440 min
    flat = watch_boards(cache, make_http(), CareersSettings(watch_cold_interval_minutes=0), NOW, fetches)
    assert flat.read == ["ashby:lupa"]  # 0 = no tiers, the old behaviour
    fetches.upsert("board:ashby:lupa", {"fetched": to_iso(NOW - timedelta(hours=3)), "fit": to_iso(NOW)}, now=NOW)
    hot = watch_boards(cache, make_http(), S, NOW, fetches)
    assert hot.read == ["ashby:lupa"] and hot.priority == 1


def test_priority_boards_are_read_first(tmp_path):
    state = State(tmp_path)
    cache, fetches = old_board(state)
    cache.upsert("sooner", {"name": "Sooner", "ats": "lever", "slug": "sooner", "verified": True,
                            "checked": to_iso(NOW), "none": False}, now=NOW)
    past = NOW - timedelta(days=20)
    fetches.upsert("board:lever:sooner", {"fetched": to_iso(past - timedelta(days=1)), "fit": to_iso(NOW)}, now=past)
    one = watch_boards(cache, make_http(), CareersSettings(watch_max_boards=1), NOW, fetches)
    assert one.due == 2 and one.priority == 1 and len(one.read) == 1 and one.read[0] == "lever:sooner"


def job(source, title="DevOps Engineer"):
    return Signal(source=source, title=title, link=f"https://x/{source}", publisher="X", published=to_iso(NOW),
                  region="IN", kind="job", company="X")


def test_mark_fits_kept_and_too_old_only(tmp_path):
    fetches = State(tmp_path).table("source_fetches")
    jobs = JobsResult(kept=[(job("ashby:a"), Decision(True, "keep"))],
                      dropped=[(job("ashby:b"), Decision(False, "too_old")),
                               (job("ashby:c"), Decision(False, "seniority")),
                               (job("adzuna_in"), Decision(False, "too_old"))])
    assert mark_fits(jobs, ["ashby:a", "ashby:b", "ashby:c"], fetches, NOW) == 2
    assert "fit" in fetches.get("board:ashby:a") and "fit" in fetches.get("board:ashby:b")
    assert fetches.get("board:ashby:c") is None and fetches.get("board:adzuna_in") is None


def test_run_pass_marks_the_board_that_had_a_fitting_job(tmp_path):
    state = State(tmp_path)
    boards(state)
    run(state, NOW)  # Lupa's Platform Engineer fits
    assert state.table("source_fetches").get("board:ashby:lupa").get("fit") == to_iso(NOW)


def test_funding_story_company_board_is_priority(tmp_path):
    state = State(tmp_path)
    cache, fetches = old_board(state)
    fetches.upsert("board:ashby:lupa", {"fetched": to_iso(NOW - timedelta(hours=3))}, now=NOW)
    queue = state.table("board_queue")
    queue.upsert("lupa labs inc", {"name": "Lupa Labs Inc"}, now=NOW)  # from a company list: not news
    assert watch_boards(cache, make_http(), S, NOW, fetches, queue=queue).read == []
    queue.upsert("lupa labs inc", {"fresh": to_iso(NOW - timedelta(days=1))}, now=NOW)  # in a funding story
    hot = watch_boards(cache, make_http(), S, NOW, fetches, queue=queue)
    assert hot.read == ["ashby:lupa"] and hot.priority == 1


def test_mark_roles_counts_engineers_and_keeps_your_titles(tmp_path):
    """Company-fit ranking data (2026-12-15): engineering roles per board and titles in your families, any level."""
    from anvesh.watch import mark_roles

    fetches = State(tmp_path).table("source_fetches")
    jobs = [job("ashby:a", "Senior DevOps Engineer"), job("ashby:a", "Backend Engineer"),
            job("ashby:a", "Product Designer"), job("ashby:a", "Account Executive"), job("lever:z", "SRE")]
    assert mark_roles(jobs, ["ashby:a", "ashby:b"], fetches, NOW, {"devops", "sre"}) == 2
    a, b = fetches.get("board:ashby:a"), fetches.get("board:ashby:b")
    assert a["eng"] == 2 and a["mine"] == ["Senior DevOps Engineer"] and a["roles_at"] == to_iso(NOW)
    assert b["eng"] == 0 and b["mine"] == []  # read, no jobs: recorded as none
    assert fetches.get("board:lever:z") is None  # not read this run
