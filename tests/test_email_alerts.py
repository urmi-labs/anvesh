"""email_alerts: job-alert emails read from Gmail (fake IMAP; no network)."""

from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime

import pytest

from anvesh.adapters.base import SourceError
from anvesh.adapters.email_alerts import ALL_MAIL, fetch_alerts, html_part, parse_alert
from anvesh.config import Source

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def source(**changes) -> Source:
    data = {"name": "linkedin_alerts", "adapter": "email_alerts", "kind": "job", "region": "IN",
            "senders": ["jobalerts-noreply@linkedin.com"],
            "link_pattern": r"linkedin\.com/(?:comm/)?jobs/view/(\d+)",
            "link_template": "https://www.linkedin.com/jobs/view/{id}/", "publisher": "LinkedIn alert"}
    data.update(changes)
    return Source.model_validate(data)


# Shaped like a LinkedIn job alert: logo link + title link per job, company and location in the next cells.
ALERT_HTML = """<html><body><table>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=abc&amp;refId=x"><img src="logo.png"></a></td>
<td><a href="https://www.linkedin.com/comm/jobs/view/4100000001/?trackingId=abc">DevOps Engineer</a>
<p>Acme Cloud</p><p>Pune, Maharashtra, India (Hybrid)</p><p>Actively recruiting</p></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/view/4100000002/?trackingId=def">Site Reliability Engineer Intern</a>
<p>Nimbus Labs</p><p>India (Remote)</p></td></tr>
<tr><td><a href="https://www.linkedin.com/comm/jobs/search/?keywords=devops">See all jobs</a></td></tr>
</table></body></html>"""


def test_parse_alert_one_job_per_id_with_plain_links():
    jobs = parse_alert(ALERT_HTML, source(), NOW)
    assert [j.title for j in jobs] == ["DevOps Engineer", "Site Reliability Engineer Intern"]
    assert [j.link for j in jobs] == ["https://www.linkedin.com/jobs/view/4100000001/",
                                      "https://www.linkedin.com/jobs/view/4100000002/"]  # tracking dropped
    assert [j.company for j in jobs] == ["Acme Cloud", "Nimbus Labs"]
    assert [j.location for j in jobs] == ["Pune, Maharashtra, India (Hybrid)", "India (Remote)"]
    assert [j.remote for j in jobs] == [False, True]
    assert all(j.kind == "job" and j.published == "2026-12-22T10:00:00Z" for j in jobs)
    assert jobs[0].publisher == "LinkedIn alert"
    assert "Actively recruiting" not in jobs[0].summary  # button-like lines skipped


def test_parse_alert_ignores_logo_only_and_other_links():
    html = '<a href="https://www.linkedin.com/jobs/view/9/"><img src=x></a><a href="https://example.com">Other</a>'
    assert parse_alert(html, source(), NOW) == []


def test_plain_text_alert():
    message = EmailMessage()
    message.set_content("Cloud Engineer\nBluesky Infra\nBengaluru, India\nhttps://www.linkedin.com/jobs/view/77/\n")
    jobs = parse_alert(html_part(message), source(), NOW)
    assert [(j.title, j.company, j.location, j.link) for j in jobs] == [
        ("Cloud Engineer", "Bluesky Infra", "Bengaluru, India", "https://www.linkedin.com/jobs/view/77/")]


def make_email(sender: str, received: datetime, html: str = ALERT_HTML) -> bytes:
    message = EmailMessage()
    message["From"] = sender
    message["Date"] = format_datetime(received)
    message["Subject"] = "DevOps Engineer: Acme Cloud and more"
    message.set_content("plain version")
    message.add_alternative(html, subtype="html")
    return message.as_bytes()


class FakeImap:
    """Records what Anvesh asks Gmail for; answers from a list of (sender, raw email)."""

    def __init__(self, mails, fail_login=False):
        self.mails, self.fail_login, self.calls = mails, fail_login, []

    def __call__(self, host):
        self.calls.append(("connect", host))
        return self

    def login(self, user, password):
        self.calls.append(("login", user, password))
        if self.fail_login:
            import imaplib
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))
        return "OK", [b"3"]

    def search(self, charset, *criteria):
        self.calls.append(("search",) + criteria)
        sender = criteria[-1].strip('"')
        ids = [str(i + 1).encode() for i, (s, _) in enumerate(self.mails) if sender in s]
        return "OK", [b" ".join(ids)]

    def fetch(self, msg_id, what):
        self.calls.append(("fetch", msg_id, what))
        return "OK", [(b"1 (BODY[] {n}", self.mails[int(msg_id) - 1][1]), b")"]

    def store(self, *args):  # would change flags: must never be called
        raise AssertionError("store called: Gmail must stay read-only")

    def logout(self):
        self.calls.append(("logout",))


@pytest.fixture
def gmail_env(monkeypatch):
    monkeypatch.setenv("GMAIL_USER", "me@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")


def test_fetch_reads_only_alert_senders_read_only(gmail_env):
    mails = [("jobalerts-noreply@linkedin.com", make_email("LinkedIn <jobalerts-noreply@linkedin.com>", NOW - timedelta(hours=2))),
             ("friend@example.com", make_email("friend@example.com", NOW - timedelta(hours=1)))]
    fake = FakeImap(mails)
    jobs = fetch_alerts(source(), now=NOW, imap_factory=fake)
    assert len(jobs) == 2
    assert ("select", ALL_MAIL, True) in fake.calls  # read-only
    assert all(c[2] == "(BODY.PEEK[])" for c in fake.calls if c[0] == "fetch")  # never marks read
    assert [c[1] for c in fake.calls if c[0] == "fetch"] == [b"1"]  # the friend's email is never fetched
    assert ("login", "me@gmail.com", "abcdefghijklmnop") in fake.calls  # spaces in the app password removed
    assert fake.calls[-1] == ("logout",)


def test_fetch_skips_emails_older_than_lookback(gmail_env):
    old = make_email("jobalerts-noreply@linkedin.com", NOW - timedelta(hours=40))
    assert fetch_alerts(source(), now=NOW, imap_factory=FakeImap([("jobalerts-noreply@linkedin.com", old)])) == []


def test_fetch_errors_are_source_errors(gmail_env, monkeypatch):
    with pytest.raises(SourceError, match="refused the login"):
        fetch_alerts(source(), now=NOW, imap_factory=FakeImap([], fail_login=True))
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    with pytest.raises(SourceError, match="needs GMAIL_USER and GMAIL_APP_PASSWORD"):
        fetch_alerts(source(), now=NOW, imap_factory=FakeImap([]))


def test_password_never_in_error(gmail_env):
    with pytest.raises(SourceError) as info:
        fetch_alerts(source(), now=NOW, imap_factory=FakeImap([], fail_login=True))
    assert "abcd" not in str(info.value)


@pytest.mark.parametrize("changes, message", [
    ({"senders": []}, "need senders"),
    ({"link_pattern": r"jobs/view/\d+"}, "needs one group"),
    ({"link_template": "https://www.linkedin.com/jobs/view/"}, "needs {id}"),
])
def test_config_checks(changes, message):
    with pytest.raises(ValueError, match=message):
        source(**changes)
