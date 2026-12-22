"""Job-alert emails (LinkedIn, Naukri, Internshala, Wellfound ...) read from the user's own Gmail.

Job sites that forbid scraping still email their users alerts. This adapter reads those emails, nothing else:
  - logs in to Gmail over IMAP with an app password (env GMAIL_USER + GMAIL_APP_PASSWORD, GitHub secrets);
  - opens All Mail READ-ONLY and fetches with BODY.PEEK, so nothing is marked read, moved, labelled or deleted;
  - only messages FROM one of the source's `senders`, received in the last `lookback_hours`;
  - in each message, every link matching `link_pattern` is one job; group 1 is the job's id, and the job's link
    is `link_template` with that id (tracking redirects -> the plain job page, so the same job is one link).
Per job:
  title     = the longest link text for that id (alerts link a logo and the title to the same job)
  company   = the first text line after the title that is not the title
  location  = the next text line, if it looks like a place or says remote / hybrid / onsite
  published = when the email arrived, so the 24h rule works (an alert lists jobs from the last day)
  remote    = True if the location says remote, False if it says onsite / hybrid, else None
Everything else (role, seniority, years, location, avoided employers) is judged by the usual job filters.
"""

import email
import html
import email.utils
import imaplib
import os
import re
from datetime import datetime, timedelta, timezone
from email.message import Message

from anvesh.adapters.base import SourceError, clean_text
from anvesh.config import Source
from anvesh.signals import Signal
from anvesh.state import to_iso

IMAP_HOST = "imap.gmail.com"
ALL_MAIL = '"[Gmail]/All Mail"'
USER_ENV, PASSWORD_ENV = "GMAIL_USER", "GMAIL_APP_PASSWORD"
MAX_MESSAGES = 60  # per source per run: alerts come a few a day
ANCHOR = re.compile(r"<a\b[^>]*?\bhref\s*=\s*(['\"])(.*?)\1[^>]*>(.*?)</a\s*>", re.IGNORECASE | re.DOTALL)
BLOCK = re.compile(r"<\s*(br|/p|/div|/td|/tr|/li|/h[1-6]|/table)\b[^>]*>", re.IGNORECASE)
REMOTE = re.compile(r"\bremote\b|work from home|\bwfh\b", re.IGNORECASE)
ONSITE = re.compile(r"\b(on-?site|in[- ]office|hybrid|work from office|\bwfo\b)\b", re.IGNORECASE)
PLACE_HINT = re.compile(r",|\bremote\b|\bhybrid\b|\bon-?site\b|\bindia\b|work from|\bwfh\b|\bwfo\b", re.IGNORECASE)
NOT_A_LINE = re.compile(r"^(view job|apply|see all|easy apply|promoted|new|actively recruiting|\d+ (applicants?|connections?).*)$",
                        re.IGNORECASE)
MAX_LINE = 120


def html_part(message: Message) -> str:
    """The message's HTML body ('' if it has none; plain-text alerts are turned into simple HTML links)."""
    plain = ""
    for part in message.walk() if message.is_multipart() else [message]:
        kind = part.get_content_type()
        if kind not in ("text/html", "text/plain") or part.get_filename():
            continue
        payload = part.get_payload(decode=True) or b""
        text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if kind == "text/html":
            return text
        plain = plain or text
    # plain text: a job is a block of lines ending in its link ("Title / Company / Place / View job: <url>");
    # the block's first line becomes the link text and the other lines follow it, as in the HTML form
    out, block = [], []
    for line in plain.splitlines():
        urls = re.findall(r"https?://\S+", line)
        text = re.sub(r"https?://\S+", "", line).strip()
        if not urls:
            if text:
                block.append(html.escape(text))
            else:
                out += [f"{b}<br>" for b in block]
                block = []
            continue
        title, rest = (block[0], block[1:]) if block else (html.escape(text), [])
        out.append(f'<a href="{html.escape(urls[0])}">{title}</a><br>' + "".join(f"{b}<br>" for b in rest))
        block = []
    out += [f"{b}<br>" for b in block]
    return "\n".join(out)


def text_lines(fragment: str) -> list[str]:
    """Visible text lines of an HTML fragment, without empty, overlong or button-like lines."""
    lines = []
    for raw in BLOCK.sub("\n", fragment).split("\n"):
        line = clean_text(raw).strip(" ·|-•")
        if line and len(line) <= MAX_LINE and not NOT_A_LINE.match(line):
            lines.append(line)
    return lines


def parse_alert(body: str, source: Source, received: datetime) -> list[Signal]:
    """Jobs in one alert email's HTML, one per job id, in the order the email lists them."""
    pattern = re.compile(source.link_pattern or "", re.IGNORECASE)
    hits = []  # (job id, start, end, link text) for each matching link
    for match in ANCHOR.finditer(body):
        href = match.group(2).replace("&amp;", "&")
        found = pattern.search(href)
        if found:
            hits.append((found.group(1), match.start(), match.end(), clean_text(match.group(3))))
    jobs: list[Signal] = []
    order: list[str] = []
    titles: dict[str, str] = {}
    last_end: dict[str, int] = {}
    for job_id, _, end, label in hits:
        if job_id not in titles:
            order.append(job_id)
            titles[job_id] = ""
        if len(label) > len(titles[job_id]) and len(label) <= MAX_LINE:
            titles[job_id] = label
        last_end[job_id] = end
    starts = {job_id: start for job_id, start, _, _ in reversed(hits)}  # first link of each job
    for n, job_id in enumerate(order):
        title = titles[job_id]
        if not title:
            continue  # only a logo or a button links to it: nothing to judge by
        stop = starts[order[n + 1]] if n + 1 < len(order) else len(body)
        after = [line for line in text_lines(body[last_end[job_id]:stop]) if line != title]
        company = after[0] if after else ""
        location = after[1] if len(after) > 1 and PLACE_HINT.search(after[1]) else ""
        if not location and company and PLACE_HINT.search(company) and len(after) == 1:
            company, location = "", company
        where = f"{location} {title}"
        remote = True if REMOTE.search(where) else (False if ONSITE.search(where) else None)
        jobs.append(Signal(
            source=source.name, title=title, link=source.link_template.format(id=job_id),
            publisher=source.publisher or source.name, published=to_iso(received), region=source.region,
            summary=" | ".join(after[:4]), kind="job", company=company, location=location, remote=remote))
    return jobs


def received_at(message: Message) -> datetime | None:
    parsed = email.utils.parsedate_to_datetime(message.get("Date", "")) if message.get("Date") else None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def fetch_alerts(source: Source, now: datetime | None = None, imap_factory=imaplib.IMAP4_SSL) -> list[Signal]:
    """Jobs from the source's alert emails of the last lookback_hours. Raises SourceError if Gmail refuses."""
    user, password = os.environ.get(USER_ENV, ""), os.environ.get(PASSWORD_ENV, "")
    if not user or not password:
        raise SourceError(f"{source.name}: needs {USER_ENV} and {PASSWORD_ENV}")
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(hours=source.lookback_hours)
    try:
        imap = imap_factory(IMAP_HOST)
    except OSError as exc:
        raise SourceError(f"{source.name}: cannot reach Gmail ({exc.__class__.__name__})") from exc
    try:
        try:
            imap.login(user, password.replace(" ", ""))
        except imaplib.IMAP4.error as exc:
            raise SourceError(f"{source.name}: Gmail refused the login (check the app password, IMAP on)") from exc
        status, _ = imap.select(ALL_MAIL, readonly=True)
        if status != "OK":
            raise SourceError(f"{source.name}: cannot open All Mail")
        ids: list[bytes] = []
        day = (since - timedelta(days=1)).strftime("%d-%b-%Y")  # IMAP SINCE is by day: one day early, then by time
        for sender in source.senders:
            status, data = imap.search(None, "SINCE", day, "FROM", f'"{sender}"')
            if status == "OK" and data and data[0]:
                ids += data[0].split()
        jobs: list[Signal] = []
        for msg_id in sorted(set(ids), key=int, reverse=True)[:MAX_MESSAGES]:
            status, data = imap.fetch(msg_id, "(BODY.PEEK[])")  # PEEK: never marks the email read
            raw = next((part[1] for part in data or [] if isinstance(part, tuple)), None)
            if status != "OK" or not raw:
                continue
            message = email.message_from_bytes(raw)
            received = received_at(message)
            if received is None or received < since:
                continue
            jobs += parse_alert(html_part(message), source, received)
        return jobs
    finally:
        try:
            imap.logout()
        except Exception:  # noqa: BLE001 - logging out of a broken connection must not hide the real error
            pass
