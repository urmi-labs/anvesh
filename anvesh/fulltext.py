"""Full job text for sources that send only a snippet (2026-12-04: Adzuna's API gives ~500 characters, so
"6 to 8 years" and "12+ years" further down the EY and SAP ads were never seen).

For a job about to be sent from a source with `full_text: true`, its own page (the job link) is read once and the
experience, clearance and location checks run again on the whole ad. A job that fails is not sent and is
remembered with the reason, so its page is not read again. A page that cannot be read leaves the job as it was.
"""

import html as htmlmod
import json
import re
from dataclasses import replace

from anvesh.http import Http
from anvesh.signals import Signal

MAX_PAGE_BYTES = 3_000_000
MAX_TEXT = 20_000
# Where a job page's own ad ends and the site's lists begin (Adzuna "Similar jobs"); cut there
TAIL = re.compile(r"\b(similar jobs|receive similar jobs|jobs you may like|related jobs|more jobs like this)\b", re.I)


def job_text(page: str) -> str:
    """The ad's text: a JobPosting description in JSON-LD if the page has one, else the visible page text up to
    the first 'Similar jobs'-style list (so other jobs' titles and salaries are not read as this ad's)."""
    for raw in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        for item in data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []:
            if isinstance(item, dict) and item.get("@type") == "JobPosting" and item.get("description"):
                text = re.sub(r"<[^>]+>", " ", htmlmod.unescape(str(item["description"])))
                return " ".join(text.split())[:MAX_TEXT]
    body = re.sub(r"<(script|style|noscript|nav|header|footer)[^>]*>.*?</\1>", " ", page, flags=re.S | re.I)
    text = " ".join(htmlmod.unescape(re.sub(r"<[^>]+>", " ", body)).split())
    tail = TAIL.search(text)
    return (text[: tail.start()] if tail else text)[:MAX_TEXT]


def full_text_check(jobs: list[Signal], names: set[str], title_filter, http: Http, limit: int = 60,
                    log=None) -> tuple[list[Signal], list[tuple[Signal, str]]]:
    """(jobs to send, [(job, reason) dropped on its full text]). Only jobs whose source is in `names` are read,
    at most `limit` pages a run (the rest are sent as they are)."""
    keep, dropped, read = [], [], 0
    for job in jobs:
        if job.source not in names or read >= limit:
            keep.append(job)
            continue
        read += 1
        response = http.get(job.link)
        if response.status_code != 200 or len(response.content) > MAX_PAGE_BYTES:
            keep.append(job)
            continue
        text = job_text(response.text)
        if len(text) <= len(job.summary or ""):
            keep.append(job)
            continue
        full = replace(job, summary=text)
        decision = (title_filter.check_years(full.title, full.summary) or title_filter.check_clearance(full)
                    or title_filter.check_location(full))
        if decision is None:
            keep.append(job)
        else:
            dropped.append((job, decision.reason))
            if log is not None:
                log(f"full text: dropped {job.title!r} ({job.company}): {decision.reason}")
    return keep, dropped
