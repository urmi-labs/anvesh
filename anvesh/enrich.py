"""Company enrichment, step E1: website, emails found on the company's own site, LinkedIn search links.

HARD RULE (CLAUDE.md): every email is shown with how it was found and never as more than it is. E1 only
finds emails written on the company's own pages, so every email here is "found on <that page>". Anvesh has no
contact database. LinkedIn is never fetched: Anvesh only builds people-search links the user opens.

For each funding story being sent (at most enrich.per_run per run, within enrich.seconds):
1. Website: the source's own website field (yc-oss), else a guess from the name (<name>.com, .ai ...) that is
   kept only if the page's title or site name contains the company's name, it is not a parked domain, AND the
   page mentions something the news says the startup does (a topic word: "rockets", "commerce" ...). One-word
   names ("Lute", "Astrobase") are common, so the name alone never proves it is the same company.
2. Pages: the homepage and a few usual paths (/contact, /about, /team ...), each only if robots.txt allows it.
3. Emails: mailto: links and plain-text addresses AT THE COMPANY'S DOMAIN, best first (founders@, careers@,
   jobs@, hello@ ...), at most enrich.max_emails. Hidden or obfuscated addresses (e.g. Cloudflare email
   protection) are not decoded: a site hiding addresses does not want them collected.
Results are cached per company in the state table company_info for enrich.recheck_days.
"""

import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from anvesh.careers import _same_name, company_key, name_words
from anvesh.http import Http
from anvesh.state import from_iso, to_iso

EMAIL = re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![\w-])")
MAILTO = re.compile(r'href=["\']mailto:([^"\'?]+)', re.IGNORECASE)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.S)
SITE_NAME = re.compile(r'<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']+)', re.IGNORECASE)
PARKED = re.compile(r"for sale|buy this domain|domain (is )?parked|parked domain|hugedomains|sedo|dan\.com|"
                    r"godaddy|this domain|coming soon|under construction", re.IGNORECASE)
JSON_ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")  # "\u003e" inside script text = ">"
WORD = re.compile(r"[a-z][a-z0-9-]{3,}")
# words in funding headlines that say nothing about what a startup does
GENERIC = set("""raises raised raise raising funding funds fund round seed series pre-seed million billion crore lakh
startup startups company firm based backed led from with investors investor capital ventures venture partners
participation including others amid after more than about first year years this that their its into help helps build
builds launch launches expand expands growth global india indian bengaluru bangalore mumbai delhi pune hyderabad
chennai london york francisco american european africa african asia asian news announces announced secures secured
bags lands closes closed valuation extension bridge strategic investment investments total pre-series plans plan
aims aim uses using backs back over also week today report reports platform platforms product products
solution solutions service services beyond across west east north south central co-founder cofounder founder
founders ceo former team""".split())
NOT_EMAILS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
# best first: who a job seeker should write to
RANK = ["founders", "founder", "ceo", "cto", "careers", "jobs", "hiring", "talent", "recruiting", "hr", "people",
        "hello", "hi", "team", "contact", "info"]
SKIP = {"noreply", "no-reply", "donotreply", "privacy", "abuse", "legal", "security", "dmca", "unsubscribe",
        "billing", "invoices", "accounts", "postmaster", "webmaster"}


@dataclass(frozen=True)
class Email:
    """An email and how Anvesh knows it. how: found (on a page) | verified (by a service, with the user's key) |
    guessed (from a pattern). E1 makes only `found`."""

    address: str
    how: Literal["found", "verified", "guessed"]
    where: str = ""  # found: the exact page URL; verified: the service name


GUESSED_LABEL = "⚠️ guessed, not verified"  # fixed text (HARD RULE), not configurable


def email_label(email: Email) -> str:
    """The label every shown email carries. There is no way to show an email without one."""
    if email.how == "found":
        return f"found on {short_url(email.where)}"
    if email.how == "verified":
        return f"verified by {email.where}"
    return GUESSED_LABEL


@dataclass
class Contact:
    company: str
    website: str = ""  # https://acme.ai
    website_how: str = ""  # "from yc_hiring" | "matched by name" | ""
    emails: list[Email] = field(default_factory=list)
    linkedin: list[tuple[str, str]] = field(default_factory=list)  # (label, people-search URL)


def short_url(url: str) -> str:
    """'https://www.acme.ai/contact/' -> 'acme.ai/contact'."""
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    return (host + parts.path.rstrip("/")) or url


def registered_host(url: str) -> str:
    return urlsplit(url if "://" in url else f"https://{url}").netloc.lower().split(":")[0].removeprefix("www.")


def linkedin_links(name: str, searches: dict[str, str]) -> list[tuple[str, str]]:
    """People-search links (opened by the user, never fetched): ('founder', 'https://www.linkedin.com/...')."""
    return [(label, "https://www.linkedin.com/search/results/people/?keywords="
             + quote(f'"{name}" {words}'.strip())) for label, words in searches.items()]


def emails_in(html: str, domain: str) -> list[str]:
    """Addresses at `domain` (or a subdomain of it) written on the page, best first, no repeats."""
    html = JSON_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), html)
    found: list[str] = []
    for address in MAILTO.findall(html) + EMAIL.findall(re.sub(r"<[^>]+>", " ", html)):
        address = address.strip().lower()
        local, _, host = address.partition("@")
        if not host or address.endswith(NOT_EMAILS) or local in SKIP:
            continue
        if host != domain and not host.endswith("." + domain):
            continue
        if address not in found:
            found.append(address)
    rank = {word: i for i, word in enumerate(RANK)}
    return sorted(found, key=lambda a: rank.get(a.split("@")[0], len(RANK)))


def page_names(html: str) -> str:
    title = TITLE.search(html)
    site = SITE_NAME.search(html)
    return " ".join(x.group(1) for x in (title, site) if x)


GUESS = {"retries": 0, "timeout": 8}  # a guessed domain may not exist: fail fast, never retry


class Robots:
    """robots.txt per host, read once per run through Http. Missing robots.txt (404) = allowed; a host that
    does not answer at all = not allowed (nothing else is fetched from it)."""

    def __init__(self, http: Http, agent: str = "anvesh"):
        self.http, self.agent, self.parsers = http, agent, {}

    def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self.parsers:
            parser = RobotFileParser()
            try:
                response = self.http.get(base + "/robots.txt", **GUESS)
                parser.parse(response.text.splitlines() if response.status_code == 200 else [])
            except httpx.HTTPError:
                parser.parse(["User-agent: *", "Disallow: /"])  # unreachable host: skip it
            self.parsers[base] = parser
        return self.parsers[base].can_fetch(self.agent, url)


def _get_html(http: Http, url: str) -> tuple[str, str] | None:
    """(final URL, html) of a page answering 200 with HTML, else None."""
    try:
        response = http.get(url, **GUESS)
    except httpx.HTTPError:
        return None
    if response.status_code != 200 or "html" not in response.headers.get("content-type", "html"):
        return None
    return str(response.url), response.text


def topic_words(text: str, name: str) -> set[str]:
    """What the news says the startup does: headline/summary words minus the name and generic funding words."""
    skip = set(name_words(name)) | GENERIC
    return {w for w in WORD.findall(text.lower()) if w not in skip and not w.isdigit()}


def mentions_topic(html: str, topics: set[str]) -> str | None:
    """The first topic word (or its singular / plural) found in the page's visible text, else None."""
    text = " " + re.sub(r"[^a-z0-9-]+", " ", re.sub(r"<[^>]+>", " ", html).lower()) + " "
    for word in sorted(topics):
        stem = word[:-1] if word.endswith("s") and len(word) > 4 else word
        if f" {stem} " in text or f" {stem}s " in text:
            return word
    return None


def find_website(name: str, given: str, http: Http, robots: Robots, tlds: list[str],
                 topics: set[str] = frozenset()) -> tuple[str, str, str] | None:
    """(url, how, homepage html) for the company, or None. A given website is trusted. A guess must name the
    company in its title AND mention something the news says it does (a topic word); no topics = no guess."""
    if given:
        url = given if "://" in given else f"https://{given}"
        page = _get_html(http, url) if robots.allowed(url) else None
        return (page[0] if page else url), "given", (page[1] if page else "")
    words = name_words(name)
    if not words or len("".join(words)) < 3 or not topics:
        return None
    stems = list(dict.fromkeys(["".join(words), "-".join(words)]))
    for stem in stems:
        for tld in tlds:
            url = f"https://{stem}.{tld}/"
            if not robots.allowed(url):
                continue
            page = _get_html(http, url)
            if page is None:
                continue
            names = page_names(page[1])
            if names and _same_name(name, names) and not PARKED.search(names) and mentions_topic(page[1], topics):
                return page[0], "matched by name", page[1]
    return None


def enrich_company(name: str, website: str, source: str, http: Http, settings, robots: Robots,
                   news: str = "") -> dict:
    """Look the company up (no cache). `news`: the story's headlines and summaries (topic words for a guessed
    website). Returns the company_info record."""
    site = find_website(name, website, http, robots, list(settings.tlds), topic_words(news, name))
    if site is None:
        return {"name": name, "none": True}
    url, how, home = site
    domain = registered_host(url)
    how = f"from {source}" if how == "given" else how
    emails: list[Email] = []
    seen: set[str] = set()
    pages = [(url, home)] if home else []
    for path in settings.paths:
        page_url = urljoin(url, path)
        if robots.allowed(page_url):
            page = _get_html(http, page_url)
            if page is not None and registered_host(page[0]) == domain:
                pages.append(page)
    for page_url, html in pages:
        for address in emails_in(html, domain):
            if address not in seen:
                seen.add(address)
                emails.append(Email(address, "found", page_url))
    rank = {word: i for i, word in enumerate(RANK)}
    emails.sort(key=lambda e: rank.get(e.address.split("@")[0], len(RANK)))
    return {"name": name, "website": url, "website_how": how,
            "emails": [{"address": e.address, "found_on": e.where} for e in emails[: settings.max_emails]]}


def _fresh(record: dict | None, now: datetime, days: int) -> bool:
    return bool(record) and now - from_iso(record["checked"]) < timedelta(days=days)


def enrich_stories(stories, marks: dict, http: Http, settings, cache=None, now: datetime | None = None,
                   clock=time.monotonic) -> dict:
    """story_key -> Contact for stories whose company is named, up to settings.per_run lookups within
    settings.seconds (cached companies cost nothing). LinkedIn links need no lookup."""
    from anvesh.companies import story_company
    from anvesh.dedupe import story_key

    contacts: dict[str, Contact] = {}
    if not settings.enabled:
        return contacts
    robots = Robots(http)
    looked, start = 0, clock()
    for story in stories:
        key = story_key(story)
        mark = marks.get(key)
        name = (mark.company if mark is not None else None) or story.signal.company or story_company(
            [s.title for s in (story.signals or [story.signal])])
        if not name:
            continue
        contact = Contact(name, linkedin=linkedin_links(name, settings.linkedin) if settings.show_linkedin else [])
        ckey = company_key(name)
        record = cache.get(ckey) if cache is not None else None
        if not _fresh(record, now, settings.recheck_days):
            if looked >= settings.per_run or clock() - start >= settings.seconds:
                contacts[key] = contact
                continue
            looked += 1
            news = " ".join(f"{s.title} {s.summary}" for s in (story.signals or [story.signal]))
            record = enrich_company(name, story.signal.website, story.signal.source, http, settings, robots, news)
            if cache is not None:
                cache.upsert(ckey, {**record, "checked": to_iso(now)}, now=now)
        if record and not record.get("none"):
            contact.website, contact.website_how = record.get("website", ""), record.get("website_how", "")
            contact.emails = [Email(e["address"], "found", e["found_on"]) for e in record.get("emails", [])]
        contacts[key] = contact
    return contacts
