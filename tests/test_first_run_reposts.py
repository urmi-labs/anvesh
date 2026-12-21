"""Session 19b: a new source's first run stays silent; reposted jobs are not sent again."""

from datetime import UTC, datetime, timedelta

import httpx

import anvesh.__main__ as cli
from anvesh.config import SourcesConfig
from anvesh.http import Http
from anvesh.pipeline import collect, first_run_sources, job_fingerprint, too_soon, unsent_jobs
from anvesh.signals import Signal
from anvesh.state import State, to_iso
from anvesh.titles import Decision, JobsResult

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)


def test_first_ever_run_seeds_without_silencing(tmp_path):
    known = State(tmp_path).table("sources")
    assert first_run_sources(["inc42", "wwr"], known, NOW) == set()  # table did not exist: seed only
    assert set(known.records) == {"inc42", "wwr"}


def test_source_added_later_is_new_once(tmp_path):
    state = State(tmp_path)
    first_run_sources(["inc42"], state.table("sources"), NOW)
    state.save()
    known = State(tmp_path).table("sources")  # next run reads the saved table
    assert first_run_sources(["inc42", "jobicy"], known, NOW) == {"jobicy"}
    assert first_run_sources(["inc42", "jobicy"], known, NOW + timedelta(hours=2)) == set()


def test_no_table_no_silence():
    assert first_run_sources(["inc42"], None, NOW) == set()


def test_job_fingerprint():
    assert job_fingerprint("Knack", "Cloud Engineer (Remote)") == "knack|cloud engineer remote"
    assert job_fingerprint("", "DevOps Engineer") == "|devops engineer"


def job(title, company, link):
    return Signal("wwr", title, link, "WWR", to_iso(NOW), "REMOTE", kind="job", company=company)


def test_repost_with_new_link_is_skipped(tmp_path):
    table = State(tmp_path).table("seen_jobs")
    table.upsert("https://j.example/old", {"title": "Cloud Engineer", "company": "Knack", "sent": to_iso(NOW)}, now=NOW)
    table.upsert("https://j.example/unsent", {"title": "SRE", "company": "Gusto"}, now=NOW)  # seen, never sent
    kept = [(j, Decision(True, "role")) for j in (
        job("Cloud Engineer", "Knack", "https://j.example/new-link"),  # repost
        job("Cloud Engineer", "Other Co", "https://j.example/other"),  # same title, other company: new
        job("SRE", "Gusto", "https://j.example/sre-2"),  # matches a job that was never sent: new
    )]
    jobs, reposts = unsent_jobs(JobsResult(kept=kept, dropped=[]), table)
    assert [j.company for j in jobs] == ["Other Co", "Gusto"] and reposts == 1


# --- whole run --------------------------------------------------------------------------

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>F</title>
<item><title>Acme raises $5M seed round</title><link>https://a.example/1</link>
<pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item></channel></rss>"""
NEW_FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>N</title>
<item><title>Zeta raises $7M Series A</title><link>https://n.example/1</link>
<pubDate>Sat, 28 Nov 2026 05:00:00 GMT</pubDate></item></channel></rss>"""


class FakeTelegram:
    sent: list[str] = []

    @classmethod
    def from_env(cls):
        return cls()

    def send(self, text, parse_mode=None, split=True):
        FakeTelegram.sent.append(text)


def test_new_source_first_run_recorded_not_sent_then_normal(monkeypatch, tmp_path, capsys):
    def handler(request):
        return httpx.Response(200, content=(NEW_FEED if request.url.host == "n.example" else FEED).encode())

    client = httpx.Client(transport=httpx.MockTransport(handler))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    monkeypatch.setattr(cli, "Telegram", FakeTelegram)
    monkeypatch.setattr(cli, "utc_now", lambda: datetime(2026, 11, 28, 6, 0, tzinfo=UTC))
    FakeTelegram.sent = []
    args = ["run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]
    one = "sources:\n  - name: old\n    adapter: rss\n    url: https://a.example/feed\n"

    (tmp_path / "sources.yaml").write_text(one)
    assert cli.main(args) == 0  # very first run of Anvesh: not silent
    assert "Acme raises" in FakeTelegram.sent[0]

    (tmp_path / "sources.yaml").write_text(one + "  - name: fresh\n    adapter: rss\n    url: https://n.example/feed\n")
    assert cli.main(args) == 0  # `fresh` answers for the first time: its story is recorded, not sent
    assert len(FakeTelegram.sent) == 1
    assert "first run of fresh: 1 stories, 0 jobs recorded, not sent" in capsys.readouterr().out
    assert "Zeta raises" in (tmp_path / "state" / "seen_stories.jsonl").read_text()

    assert cli.main(args) == 0  # later runs: Zeta was remembered, so it is not sent late either
    assert len(FakeTelegram.sent) == 1


# --- 19c: min_interval_minutes ------------------------------------------------------------


def test_too_soon(tmp_path):
    fetches = State(tmp_path).table("source_fetches")
    assert too_soon("jobicy", 60, fetches, NOW) is None  # never fetched
    fetches.upsert("jobicy", {"fetched": to_iso(NOW)}, now=NOW)
    assert too_soon("jobicy", 60, fetches, NOW + timedelta(minutes=20)) == (
        "fetched 20 min ago, source allows one fetch per 60 min")
    assert too_soon("jobicy", 60, fetches, NOW + timedelta(minutes=60)) is None
    assert too_soon("jobicy", 0, fetches, NOW + timedelta(minutes=1)) is None  # no limit set


def test_collect_skips_source_fetched_too_recently(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        return httpx.Response(200, content=FEED.encode())

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    sources = SourcesConfig.model_validate({"sources": [
        {"name": "limited", "adapter": "rss", "url": "https://l.example/feed", "min_interval_minutes": 60},
        {"name": "free", "adapter": "rss", "url": "https://f.example/feed"},
    ]})
    fetches = State(tmp_path).table("source_fetches")
    first = collect(sources, http, now=NOW, fetches=fetches)
    assert first.skipped == {} and sorted(calls) == ["f.example", "l.example"]
    calls.clear()
    second = collect(sources, http, now=NOW + timedelta(minutes=30), fetches=fetches)
    assert second.skipped == {"limited": "fetched 30 min ago, source allows one fetch per 60 min"}
    assert calls == ["f.example"]
    calls.clear()
    third = collect(sources, http, now=NOW + timedelta(minutes=61), fetches=fetches)
    assert third.skipped == {} and sorted(calls) == ["f.example", "l.example"]


def test_job_fingerprint_board_words_in_company():
    # 2026-12-21: Adzuna sent the same job as "MicroStrategy India" and "MicroStrategy"
    one = job_fingerprint("MicroStrategy India", "Cloud Support Engineer I")
    assert one == job_fingerprint("MicroStrategy", "Cloud Support Engineer I")
    assert job_fingerprint("Acme Services Private Limited", "DevOps") == job_fingerprint("Acme Services", "DevOps")
    assert job_fingerprint("Circana Careers", "AI DevOps Engineer") == job_fingerprint("Circana", "AI DevOps Engineer")
    assert job_fingerprint("India", "DevOps") == "india|devops"  # a name is never emptied
