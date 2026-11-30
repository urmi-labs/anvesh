"""HN "Ask HN: Who is hiring?" — the monthly thread where startups post their openings as comments.

`url` is an hn.algolia.com search for the whoishiring account's stories (newest first). The newest story
titled "Who is hiring" is the current thread; its comments come from https://hn.algolia.com/api/v1/items/<id>.
Each top-level comment is one job signal:
  title    = the role part of the first line (posts are usually "Company | Role | Location | Remote | ...");
             without a clear role part, the first line after the company
  company  = the first part
  location = the parts that name a place or say remote / onsite / hybrid
  remote   = True if they say remote, False if only onsite / hybrid, else None
  summary  = the whole comment (years asked, visa sponsorship and emails are read from it)
  published = the comment's time, so the 24h rule works: comments arrive all month
  link     = the comment on news.ycombinator.com
Both requests are always full (no ETag): the thread changes all month while the search answer does not.
Source option funded_only: keep only comments mentioning YC, seed, Series A, founding or early stage.
"""

import re

import httpx

from anvesh.adapters.base import SourceError, clean_text
from anvesh.adapters.json_api import SUMMARY_CHARS, parse_date
from anvesh.config import Source
from anvesh.http import Http
from anvesh.locations import parse_places
from anvesh.roles import families_in
from anvesh.signals import Signal

ITEM_URL = "https://hn.algolia.com/api/v1/items/{id}"
COMMENT_URL = "https://news.ycombinator.com/item?id={id}"
THREAD_TITLE = re.compile(r"who is hiring", re.IGNORECASE)
ROLE_WORDS = re.compile(
    r"\b(engineers?|developers?|devops|sre|sres|scientists?|designers?|managers?|architects?|analysts?|"
    r"administrators?|admins?|interns?|founding|platform|infrastructure|infra|cloud|security|backend|frontend|"
    r"full[- ]?stack|mobile|data|ml|ai|qa|support|recruiters?|sales|marketing|product|operations|ops)\b",
    re.IGNORECASE)
WHERE_WORDS = re.compile(r"\b(remote|onsite|on-site|on site|in[- ]office|hybrid|anywhere|relocation)\b", re.IGNORECASE)
REMOTE = re.compile(r"\bremote\b", re.IGNORECASE)
NOT_REMOTE = re.compile(r"\b(no remote|not remote|non-remote)\b", re.IGNORECASE)
ONSITE = re.compile(r"\b(onsite|on-site|on site|in[- ]office|hybrid)\b", re.IGNORECASE)
FUNDED = re.compile(r"\b(yc|y combinator|seed|series a|pre-seed|founding|early[- ]stage)\b", re.IGNORECASE)
JOB_TERMS = re.compile(r"full[- ]?time|part[- ]?time|contract|freelance|permanent|[$€£₹]|\d+\s*k\b|salary|"
                       r"equity|visa|sponsor|\bhttps?://|\bwww\.|@", re.IGNORECASE)
MAX_TITLE = 150
MAX_PART = 80  # a "|" part longer than this is a sentence, not a field


def first_line(comment_html: str) -> str:
    """The text before the first paragraph break."""
    return clean_text(re.split(r"<p>|<br\s*/?>|\n", comment_html or "", maxsplit=1)[0])


def parse_post(line: str) -> tuple[str, str, str, bool | None]:
    """'Acme | DevOps Engineer | Bangalore, India | Remote | Full-time | $90k' ->
    ('DevOps Engineer', 'Acme', 'Bangalore, India, Remote', True). Job type and pay parts are not a location;
    a place we don't know ('San Francisco, CA') is kept as written."""
    parts = [p.strip() for p in line.split("|") if p.strip()]
    if len(parts) < 2:
        return line[:MAX_TITLE], "", "", None
    company, rest = parts[0], parts[1:]
    roles, where, others = [], [], []
    for part in rest:
        if len(part) > MAX_PART:
            continue  # prose that ran on from the first line ("Full Time LiveKit is building ..."): not a field
        place_like = bool(WHERE_WORDS.search(part)) or not parse_places(part).unclear
        if not place_like and (families_in(part) or ROLE_WORDS.search(part)):
            roles.append(part)
        elif place_like or not JOB_TERMS.search(part):
            where.append(part)  # a place we know, or text we can't place: shown as written
            if not place_like:
                others.append(part)
    roles.sort(key=lambda p: not families_in(p))  # a part naming a known role family first
    title = roles[0] if roles else (" | ".join(others) or line)
    tail = " ".join(rest)
    if REMOTE.search(tail) and not NOT_REMOTE.search(tail):
        remote = True
    elif ONSITE.search(tail) or NOT_REMOTE.search(tail):
        remote = False
    else:
        remote = None
    return title[:MAX_TITLE], company[:100], ", ".join(where)[:200], remote


def thread_id(search: object) -> str | None:
    """objectID of the newest 'Who is hiring' story in an hn.algolia.com search reply."""
    hits = search.get("hits") if isinstance(search, dict) else None
    for hit in hits or []:
        if isinstance(hit, dict) and THREAD_TITLE.search(str(hit.get("title") or "")):
            return str(hit.get("objectID") or hit.get("story_id") or "") or None
    return None


def parse_thread(source: Source, item: dict, now=None) -> list[Signal]:
    signals = []
    for child in item.get("children") or []:
        if not isinstance(child, dict) or not child.get("text") or not child.get("id"):
            continue  # deleted or empty comments
        text = clean_text(child["text"])
        if source.funded_only and not FUNDED.search(text):
            continue
        title, company, location, remote = parse_post(first_line(child["text"]))
        if not title:
            continue
        signals.append(Signal(
            source=source.name, title=title, link=COMMENT_URL.format(id=child["id"]), publisher="HN Who is hiring",
            published=parse_date(child.get("created_at"), now), region=source.region, summary=text[:SUMMARY_CHARS],
            kind=source.kind, company=company, location=location, remote=remote))
    return signals


def _get_json(http: Http, url: str, name: str):
    try:
        response = http.get(url)
    except httpx.HTTPError as exc:
        raise SourceError(f"{name}: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise SourceError(f"{name}: HTTP {response.status_code}")
    try:
        return response.json()
    except ValueError as exc:
        raise SourceError(f"{name}: reply is not JSON") from exc


def fetch_thread(source: Source, http: Http) -> list[Signal]:
    search = _get_json(http, source.url, source.name)
    story = thread_id(search)
    if story is None:
        raise SourceError(f"{source.name}: no 'Who is hiring' story in the search reply")
    item = _get_json(http, ITEM_URL.format(id=story), source.name)
    if not isinstance(item, dict):
        raise SourceError(f"{source.name}: thread reply is not an object")
    return parse_thread(source, item)
