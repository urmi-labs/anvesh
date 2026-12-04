"""Whole `anvesh run` twice, offline: fake sources (MockTransport) and a fake Telegram."""

from datetime import UTC, datetime

import httpx

import anvesh.__main__ as cli
from anvesh.http import Http

NOW = datetime(2026, 11, 28, 6, 0, tzinfo=UTC)
FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
<item><title>Acme raises $5M seed round</title><link>https://a.example/1</link>
<pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item>
<item><title>Zomato acquires Blinkit</title><link>https://a.example/2</link>
<pubDate>Sat, 28 Nov 2026 04:00:00 GMT</pubDate></item>
</channel></rss>"""


class FakeTelegram:
    sent: list[tuple[str, str | None]] = []

    @classmethod
    def from_env(cls):
        return cls()

    def send(self, text, parse_mode=None, split=True):
        FakeTelegram.sent.append((text, parse_mode))


def setup(monkeypatch, tmp_path):
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  - name: good\n    adapter: rss\n    url: https://good.example/feed\n    region: IN\n"
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=FEED.encode())))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    monkeypatch.setattr(cli, "Telegram", FakeTelegram)
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    FakeTelegram.sent = []


def test_run_delivers_once_then_remembers(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    args = ["run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]

    assert cli.main(args) == 0
    [(text, mode)] = FakeTelegram.sent
    assert mode == "HTML"
    assert '<a href="https://a.example/1">Acme raises $5M seed round</a>' in text
    assert "Zomato" not in text
    assert "Acme raises" in (tmp_path / "state" / "seen_stories.jsonl").read_text()

    assert cli.main(args) == 0  # second run: same feed, nothing new, nothing sent
    assert len(FakeTelegram.sent) == 1
    out = capsys.readouterr().out
    assert "1 stories, 0 not tech (0 new, 1 already seen)" in out and out.rstrip().endswith("nothing new, nothing sent")


def test_dry_run_prints_digest_and_writes_nothing(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    assert cli.main(["dry-run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]) == 0
    out = capsys.readouterr().out
    assert "[dry-run] message 1/1" in out and "Acme raises $5M seed round" in out
    assert FakeTelegram.sent == []
    assert not (tmp_path / "state").exists()


def test_run_exits_1_when_every_source_fails(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, text="blocked")))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    args = ["--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]
    assert cli.main(["run", *args]) == 1
    assert cli.main(["dry-run", *args]) == 1
    assert "all 1 sources failed" in capsys.readouterr().err
    assert FakeTelegram.sent == []


JOBS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Jobs</title>
<item><title>Junior DevOps Engineer</title><link>https://j.example/1</link></item>
<item><title>Senior SRE</title><link>https://j.example/2</link></item>
</channel></rss>"""


def test_dry_run_with_profile_shows_job_decisions(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  - name: jobs\n    adapter: rss\n    url: https://j.example/jobs\n    kind: job\n"
    )
    (tmp_path / "profile.yaml").write_text(
        "roles: [devops, sre]\nexperience_years: 1\nbased_in: india\nlocations: [remote]\nvisa: false\n"
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=JOBS.encode())))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    assert cli.main(["dry-run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]) == 0
    out = capsys.readouterr().out
    assert "jobs: 1 fit your profile (1 new), dropped seniority=1" in out
    assert "[dry-run] job fits [jobs] Junior DevOps Engineer · location not stated · kept: devops role ('devops')" in out
    assert "[dry-run] job dropped [jobs] Senior SRE · dropped: too senior" in out
    assert FakeTelegram.sent == []


def test_bad_profile_stops_run(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    (tmp_path / "profile.yaml").write_text("roles: [devosp]\nexperience_years: 1\nbased_in: india\nlocations: [remote]\nvisa: false\n")
    assert cli.main(["run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]) == 2
    assert "did you mean devops?" in capsys.readouterr().err
    assert FakeTelegram.sent == []


def test_run_saves_first_seen_for_jobs_dry_run_does_not(monkeypatch, tmp_path):
    setup(monkeypatch, tmp_path)
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  - name: jobs\n    adapter: rss\n    url: https://j.example/jobs\n    kind: job\n"
    )
    (tmp_path / "profile.yaml").write_text(
        "roles: [devops, sre]\nexperience_years: 1\nbased_in: india\nlocations: [remote]\nvisa: false\n"
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=JOBS.encode())))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    args = ["--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]
    assert cli.main(["dry-run", *args]) == 0
    assert not (tmp_path / "state").exists()
    assert cli.main(["run", *args]) == 0
    saved = (tmp_path / "state" / "seen_jobs.jsonl").read_text()
    assert "Junior DevOps Engineer" in saved and "Senior SRE" not in saved
    excluded = (tmp_path / "state" / "excluded.jsonl").read_text()
    assert "Senior SRE" in excluded and '"gate": "seniority"' in excluded and "Junior" not in excluded


def test_run_sends_fitting_jobs_once(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    (tmp_path / "sources.yaml").write_text(
        "sources:\n  - name: jobs\n    adapter: rss\n    url: https://j.example/jobs\n    kind: job\n"
    )
    (tmp_path / "profile.yaml").write_text(
        "roles: [devops, sre]\nexperience_years: 1\nbased_in: india\nlocations: [remote]\nvisa: false\n"
    )
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=JOBS.encode())))
    real_http = Http
    monkeypatch.setattr(cli, "Http", lambda **kw: real_http(client=client, user_agent="t", sleep=lambda s: None, **kw))
    args = ["run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]

    assert cli.main(args) == 0
    [(text, mode)] = FakeTelegram.sent
    assert "<b>New jobs that fit you: 1</b>" in text and "Junior DevOps Engineer" in text and "Senior SRE" not in text
    assert '"sent":' in (tmp_path / "state" / "seen_jobs.jsonl").read_text()

    assert cli.main(args) == 0  # same jobs again: already sent, nothing new
    assert len(FakeTelegram.sent) == 1
    assert "jobs: 1 fit your profile (0 new)" in capsys.readouterr().out


def test_dry_run_prints_source_ages(monkeypatch, tmp_path, capsys):
    setup(monkeypatch, tmp_path)
    assert cli.main(["dry-run", "--config", str(tmp_path), "--state-dir", str(tmp_path / "state")]) == 0
    out = capsys.readouterr().out
    assert "[dry-run] age of new stories by source, median (count): good 2h (1)" in out
    assert "Acme raises $5M seed round</a></b>\n<i>2h ago" in out  # spaced layout (default)
