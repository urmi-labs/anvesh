"""Session 19a: jobs that fit the profile, in the Telegram digest."""

from datetime import UTC, datetime, timedelta

import pytest

from anvesh.config import DigestSettings
from anvesh.dedupe import Story
from anvesh.digest import age_text, build_messages, deliver, job_line, visible_length
from anvesh.pipeline import unsent_jobs
from anvesh.signals import Signal
from anvesh.state import State, to_iso
from anvesh.telegram import TelegramError
from anvesh.titles import Decision, JobsResult

NOW = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
COUNTS = {"new": 1, "stories": 1, "fetched": 10, "sources": 2}


def job(title, hours_ago=None, company="Knack", source="wwr_devops", link=None):
    published = to_iso(NOW - timedelta(hours=hours_ago)) if hours_ago is not None else None
    return Signal(source, title, link or f"https://j.example/{title.replace(' ', '-')}", "WWR", published,
                  "REMOTE", kind="job", company=company)


def story(title):
    return Story(Signal("inc42", title, f"https://inc42.com/{title}", "Inc42", None, "IN"), ["inc42"])


@pytest.mark.parametrize("hours, text", [(None, ""), (0.5, "just now"), (5, "5h ago"), (47, "47h ago"), (50, "2d ago")])
def test_age_text(hours, text):
    published = to_iso(NOW - timedelta(hours=hours)) if hours is not None else None
    assert age_text(published, NOW) == text


def test_job_line():
    line = job_line(job("Cloud & <Infra> Engineer", 5), DigestSettings(layout="compact"), NOW)
    assert line == ('• <a href="https://j.example/Cloud-&amp;-&lt;Infra&gt;-Engineer">Cloud &amp; &lt;Infra&gt; Engineer</a>'
                    " · Knack · 5h ago · wwr_devops")
    bare = job_line(job("SRE", None, company=""), DigestSettings(layout="compact", show_sources=False, show_job_age=False), NOW)
    assert bare == '• <a href="https://j.example/SRE">SRE</a>'


def test_jobs_come_first_in_their_own_message():
    """Timing is the point (2026-12-02): a job gets its own message, and so its own notification, before the news."""
    jobs_msg, news_msg = build_messages([story("Acme raises $5M")], COUNTS, DigestSettings(layout="compact"),
                                        jobs=[job("DevOps Engineer", 2), job("SRE", 3)], now=NOW)[0]
    assert jobs_msg.text.startswith("<b>New jobs that fit you: 2</b>\n• ")
    assert [j.title for j in jobs_msg.jobs] == ["DevOps Engineer", "SRE"] and jobs_msg.stories == []
    assert "Acme raises" in news_msg.text and news_msg.jobs == [] and len(news_msg.stories) == 1


def test_jobs_follow_stories_when_jobs_first_is_off():
    [message], _ = build_messages([story("Acme raises $5M")], COUNTS, DigestSettings(layout="compact", jobs_first=False),
                                  jobs=[job("DevOps Engineer", 2), job("SRE", 3)], now=NOW)
    text = message.text
    assert text.index("Acme raises") < text.index("<b>New jobs that fit you: 2</b>") < text.index("DevOps Engineer")
    assert [j.title for j in message.jobs] == ["DevOps Engineer", "SRE"] and len(message.stories) == 1


def test_jobs_only_message_starts_with_jobs_heading():
    [message], _ = build_messages([], COUNTS, DigestSettings(layout="compact"), jobs=[job("DevOps Engineer", 2)], now=NOW)
    assert message.text.startswith("<b>New jobs that fit you: 1</b>\n• ")
    assert "newly funded" not in message.text


def test_nothing_new_nothing_sent():
    assert build_messages([], COUNTS, DigestSettings(layout="compact"), jobs=[], now=NOW) == ([], 0)


def test_jobs_split_across_messages_repeat_heading():
    jobs = [job(f"DevOps Engineer {i:03d} " + "x" * 60, 1) for i in range(60)]
    messages, _ = build_messages([], COUNTS, DigestSettings(layout="compact"), limit=1000, jobs=jobs, now=NOW)
    assert len(messages) > 1
    assert all(visible_length(m.text) <= 1000 for m in messages)
    assert all(m.text.startswith("<b>New jobs that fit you: 60</b>") for m in messages)
    assert sum(len(m.jobs) for m in messages) == 60


def test_jobs_header_placeholder_checked():
    with pytest.raises(ValueError, match="jobs_header"):
        DigestSettings(layout="compact", jobs_header="{count} jobs")


def test_deliver_remembers_jobs_only_after_their_message_went_out():
    messages, _ = build_messages([], COUNTS, DigestSettings(layout="compact"), limit=200,
                                 jobs=[job(f"Engineer {i} " + "y" * 50, 1) for i in range(6)], now=NOW)
    assert len(messages) >= 2
    sent, remembered = [], []

    def send(text):
        if len(sent) == 1:
            raise TelegramError("network down")
        sent.append(text)

    delivered, error = deliver(messages, send, remember=lambda s: None, remember_job=remembered.append)
    assert isinstance(error, TelegramError)
    assert remembered == messages[0].jobs  # the failed message's jobs come again next run


def test_unsent_jobs_skips_sent_and_duplicate_links_newest_first(tmp_path):
    table = State(tmp_path).table("seen_jobs")
    a, b, c = job("A", 10), job("B", 2), job("C", None)
    twin = job("A again", 10, source="arbeitnow_uk", link=a.link)
    old = job("Old", 1)
    table.upsert("https://j.example/Old", {"sent": to_iso(NOW)}, now=NOW)
    kept = [(s, Decision(True, "role")) for s in (a, b, c, twin, old)]
    jobs, reposts = unsent_jobs(JobsResult(kept=kept, dropped=[]), table)
    assert [s.title for s in jobs] == ["B", "A", "C"] and reposts == 0


# --- FS1: age on funding stories ----------------------------------------------------------------

def dated_story(title, *hours_ago):
    signals = [Signal(f"src{i}", title, f"https://n.example/{title}{i}", "N", to_iso(NOW - timedelta(hours=h)), "IN")
               for i, h in enumerate(hours_ago)]
    return Story(signals[0], [s.source for s in signals], signals=signals)


def test_story_age_uses_earliest_outlet():
    from anvesh.digest import story_line, story_published

    s = dated_story("Acme raises $5M", 3, 20, 7)  # one outlet was 20h ago: the news is 20h old
    assert story_published(s) == to_iso(NOW - timedelta(hours=20))
    assert story_line(s, DigestSettings(layout="compact"), NOW) == (
        '• <a href="https://n.example/Acme raises $5M0">Acme raises $5M</a> · 20h ago · src0 +2')
    assert "ago" not in story_line(s, DigestSettings(layout="compact", show_story_age=False), NOW)
    assert "ago" not in story_line(story("No date raises $1M"), DigestSettings(layout="compact"), NOW)  # undated: no age


def test_digest_shows_story_age():
    [message], _ = build_messages([dated_story("Acme raises $5M", 5)], COUNTS, DigestSettings(layout="compact"), now=NOW)
    assert "Acme raises $5M</a> · 5h ago · src0" in message.text


def test_seen_story_record_keeps_first_publish_time():
    from anvesh.dedupe import story_record

    assert story_record(dated_story("Acme raises $5M", 3, 9))["published"] == to_iso(NOW - timedelta(hours=9))
    assert story_record(story("No date raises $1M"))["published"] is None


def test_job_board_jobs_come_after_startup_jobs_in_their_own_message():
    """2026-12-18: Adzuna sent 77% of jobs (mostly MNC roles) and buried startup jobs. board_job_sources moves them
    into their own message after the other new jobs; news stays last."""
    settings = DigestSettings(layout="compact", board_job_sources=["adzuna"])
    jobs = [job("Cloud Engineer", 1, "Cisco", "adzuna_in_cloud"), job("SRE-1", 2, "Signzy", "keka:signzy"),
            job("DevOps Engineer", 3, "Comcast", "adzuna_in_devops")]
    startup, boards, news = build_messages([story("Acme raises $5M")], COUNTS, settings, jobs=jobs, now=NOW)[0]
    assert startup.text.startswith("<b>New jobs that fit you: 1</b>") and [j.title for j in startup.jobs] == ["SRE-1"]
    assert boards.text.startswith("<b>More new jobs from job boards: 2</b>")
    assert [j.title for j in boards.jobs] == ["Cloud Engineer", "DevOps Engineer"]
    assert "Acme raises" in news.text


def test_only_job_board_jobs_still_sent():
    settings = DigestSettings(layout="compact", board_job_sources=["adzuna"])
    [message], _ = build_messages([], COUNTS, settings, jobs=[job("SRE", 1, "Cisco", "adzuna_in_sre")], now=NOW)
    assert message.text.startswith("<b>More new jobs from job boards: 1</b>") and len(message.jobs) == 1


def test_no_board_sources_keeps_one_list():
    [message], _ = build_messages([], COUNTS, DigestSettings(layout="compact"),
                                  jobs=[job("SRE", 1, "Cisco", "adzuna_in_sre"), job("SRE-1", 2)], now=NOW)
    assert message.text.startswith("<b>New jobs that fit you: 2</b>")
