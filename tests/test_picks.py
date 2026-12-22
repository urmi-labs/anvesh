"""Founder picks: ranking from state tables, once a day, no repeats (offline)."""

from datetime import datetime, timedelta, timezone

from anvesh.config import PicksSettings, DigestSettings
from anvesh.picks import (DAY_KEY, avoider, board_url, build_picks, due, rank, recently_picked, remember)
from anvesh.profile import Profile
from anvesh.state import State, to_iso

NOW = datetime(2026, 12, 22, 4, 30, tzinfo=timezone.utc)


def profile(**changes) -> Profile:
    data = {"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1, "based_in": "india",
            "locations": ["india", "remote"], "visa": False, "stack": ["kubernetes", "terraform"]}
    data.update(changes)
    return Profile.model_validate(data)


def tables(tmp_path):
    state = State(str(tmp_path))
    q, boards, fetches, info = (state.table(n) for n in ("board_queue", "company_boards", "source_fetches",
                                                          "company_info"))
    fresh = to_iso(NOW - timedelta(days=2))
    q.upsert("kubeops", {"name": "KubeOps", "fresh": fresh, "region": "IN", "team_size": 8,
                         "about": "KubeOps raises seed for Kubernetes cost observability", "link": "https://inc42.com/a"}, now=NOW)
    q.upsert("bigco", {"name": "BigCo", "fresh": fresh, "about": "cloud infrastructure giant"}, now=NOW)
    q.upsert("snackly", {"name": "Snackly", "fresh": fresh, "about": "D2C snacks brand raises seed"}, now=NOW)
    q.upsert("oldinfra", {"name": "OldInfra", "fresh": to_iso(NOW - timedelta(days=40)), "about": "devops platform"}, now=NOW)
    q.upsert("cryptoops", {"name": "CryptoOps", "fresh": fresh, "about": "crypto exchange infrastructure"}, now=NOW)
    boards.upsert("kubeops", {"ats": "ashby", "slug": "kubeops"}, now=NOW)
    boards.upsert("bigco", {"ats": "greenhouse", "slug": "bigco"}, now=NOW)
    fetches.upsert("board:ashby:kubeops", {"eng": 6, "mine": ["Senior SRE", "Platform Engineer"],
                                           "fit": to_iso(NOW - timedelta(days=1))}, now=NOW)
    fetches.upsert("board:greenhouse:bigco", {"eng": 400, "mine": ["SRE"]}, now=NOW)
    info.upsert("kubeops", {"people": [{"name": "Asha Rao", "title": "CEO", "found_on": "https://inc42.com/a"}]}, now=NOW)
    return state, q, boards, fetches, info


def test_rank_scores_and_leaves_out(tmp_path):
    _, q, boards, fetches, info = tables(tmp_path)
    picks = rank(q, boards, fetches, info, profile(avoid_industries=["crypto"]), PicksSettings(), NOW,
                 avoid=avoider(profile(avoid_industries=["crypto"])))
    assert [p.name for p in picks] == ["KubeOps"]  # BigCo too big, Snackly no infra, OldInfra too old, crypto avoided
    kube = picks[0]
    assert kube.board_url == "https://jobs.ashbyhq.com/kubeops" and kube.eng == 6
    assert "uses kubernetes" in kube.reasons and "India" in kube.reasons and "founders known" in kube.reasons
    assert "a role that fits you lately" in kube.reasons and "2 infra roles on its board" in kube.reasons
    # kubernetes + observability (4) + stack kubernetes (1) + 2 infra titles (4) + fit (4) + eng 6 (2) + India (2)
    # + team 8 (1) + founders known (1)
    assert kube.score == 19


def test_no_repeat_and_once_a_day(tmp_path):
    state, q, boards, fetches, info = tables(tmp_path)
    table = state.table("picks_sent")
    s = PicksSettings()
    assert not due(table, NOW.replace(hour=3), s)  # before after_utc_hour
    assert due(table, NOW, s)
    picks = rank(q, boards, fetches, info, profile(), s, NOW)
    remember(table, picks, NOW)
    assert not due(table, NOW + timedelta(hours=3), s)  # same day
    assert due(table, NOW + timedelta(days=1), s)
    assert "kubeops" in recently_picked(table, NOW + timedelta(days=5), s.repeat_days)
    assert rank(q, boards, fetches, info, profile(), s, NOW, recently_picked(table, NOW, 30)) == []  # picked: not again
    assert DAY_KEY not in recently_picked(table, NOW, 30)


def test_message_has_why_board_and_header(tmp_path):
    _, q, boards, fetches, info = tables(tmp_path)
    picks = rank(q, boards, fetches, info, profile(), PicksSettings(), NOW)
    text = build_picks(picks, {}, PicksSettings(), DigestSettings())
    assert text.startswith("<b>Founder picks today: ")
    assert '<b><a href="https://inc42.com/a">KubeOps</a></b>' in text
    assert "<i>why: " in text and 'href="https://jobs.ashbyhq.com/kubeops"' in text and "6 engineering roles" in text
    assert build_picks([], {}, PicksSettings(), DigestSettings()) == ""


def test_same_board_two_names_once(tmp_path):
    _, q, boards, fetches, info = tables(tmp_path)
    q.upsert("kubeops has", {"name": "KubeOps has", "fresh": to_iso(NOW), "about": "kubernetes devops"}, now=NOW)
    boards.upsert("kubeops has", {"ats": "ashby", "slug": "kubeops"}, now=NOW)
    names = [p.name for p in rank(q, boards, fetches, info, profile(), PicksSettings(), NOW)]
    assert names.count("KubeOps") + names.count("KubeOps has") == 1


def test_board_url_and_header_check():
    assert board_url("yc", "acme") == "https://www.ycombinator.com/companies/acme/jobs"
    assert board_url("unknown", "acme") == "" and board_url("ashby", "") == ""
    import pytest
    with pytest.raises(ValueError):
        PicksSettings(header="{oops}")
