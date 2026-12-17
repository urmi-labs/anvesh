"""Company enrichment, step E1: website, emails found on the company's own site, LinkedIn search links.

HARD RULE (CLAUDE.md): every email is shown with how it was found and never as more than it is. E1 only
finds emails written on the company's own pages, so every email here is "found on <that page>". Anvesh has no
contact database. LinkedIn is never fetched: Anvesh only builds people-search links the user opens.

For each funding story being sent (at most enrich.per_run per run, within enrich.seconds):
1. Website, only with evidence: the source's own website field (yc-oss), else a link IN the funding article
   whose domain is the company's name (avra.ai, getavra.com), else none. Guessing <name>.com from the name is
   off by default (enrich.tlds: []): on 2026-12-02 avra.com (a coal trader) and stilo.com (XML software) passed
   a name + topic-word check for two unrelated startups. With no website there are no site emails and no
   guessed founder emails; founders' names and LinkedIn links still show.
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

from anvesh.careers import _same_name, company_key, domain_stem, name_words
from anvesh.guess import has_mx, person_emails
from anvesh.http import Http
from anvesh.people import Person, listed_founders, page_text, people_in, rank_people
from anvesh.state import from_iso, to_iso

RECORD_VERSION = 6  # older company_info records are looked up again (v2 people, v3 people's emails,
# v4 no more name-guessed websites: avra.com / stilo.com were other companies, 2026-12-02;
# v5 YC founders from the page data, menu words no longer names: "Matching Resources", 2026-12-03;
# v6 GitHub org contact email / blog, 2026-12-03)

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
        "billing", "invoices", "accounts", "postmaster", "webmaster",
        # template placeholders on team / about pages ("name@rogerhealthcare.com", 2026-12-04), not real inboxes
        "name", "yourname", "your.name", "firstname", "first.last", "firstname.lastname", "first", "last",
        "email", "youremail", "your.email", "you", "user", "username", "someone", "example", "test", "xxx", "abc"}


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
    people: list[Person] = field(default_factory=list)  # E2: founders / leaders named in the article or on the site
    person_emails: dict[str, Email] = field(default_factory=dict)  # E4: name -> found or GUESSED (labelled) email
    search: str = "google"  # how a named person's link searches (settings enrich.people_search)


def short_url(url: str) -> str:
    """'https://www.acme.ai/contact/' -> 'acme.ai/contact'."""
    parts = urlsplit(url)
    host = parts.netloc.lower().removeprefix("www.")
    return (host + parts.path.rstrip("/")) or url


def registered_host(url: str | None) -> str:
    if not url:  # no link at all: no host (never crash a whole run over one missing link)
        return ""
    return urlsplit(url if "://" in url else f"https://{url}").netloc.lower().split(":")[0].removeprefix("www.")


GOOGLE = "https://www.google.com/search?q="
LINKEDIN_PEOPLE = "https://www.linkedin.com/search/results/people/?keywords="
LINKEDIN_COMPANIES = "https://www.linkedin.com/search/results/companies/?keywords="


def linkedin_links(name: str, searches: dict[str, str], how: str = "google") -> list[tuple[str, str]]:
    """Links the user opens (never fetched): ('company', LinkedIn company search) first, then one per label.
    how google: site:linkedin.com/in "<company>" <words> (profiles that name the company);
    how linkedin: LinkedIn's own people search (loose: returned unrelated founders near the user, 2026-12-03)."""
    links = [("company", LINKEDIN_COMPANIES + quote(name))]
    for label, words in searches.items():
        if how == "linkedin":
            links.append((label, LINKEDIN_PEOPLE + quote(f'"{name}" {words}'.strip())))
        else:
            links.append((label, GOOGLE + quote(f'site:linkedin.com/in "{name}" {words}'.strip())))
    return links


def person_search(person: str, company: str, how: str = "google") -> str:
    """A named person's search link: their name and the company, both in quotes."""
    if how == "linkedin":
        return LINKEDIN_PEOPLE + quote(f"{person} {company}")
    return GOOGLE + quote(f'site:linkedin.com/in "{person}" "{company}"')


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


HREF = re.compile(r'href=["\'](https?://[^"\'#?]+)', re.IGNORECASE)
NOT_COMPANY_SITES = ("linkedin.com", "twitter.com", "x.com", "facebook.com", "instagram.com", "youtube.com",
                     "youtu.be", "crunchbase.com", "tracxn.com", "pitchbook.com", "wikipedia.org", "google.com",
                     "apple.com", "medium.com", "substack.com", "github.com", "t.me", "whatsapp.com", "bit.ly",
                     "ycombinator.com", "producthunt.com", "angel.co", "wellfound.com", "dealroom.co")
PREFIXES, SUFFIXES = ("get", "try", "use", "join", "go", "hello", "with"), ("hq", "app", "ai", "labs", "inc", "io")


def linked_website(html: str, name: str, publisher: str) -> str | None:
    """The startup's site as LINKED in the funding article: a link whose domain is the company's name
    (avra.ai, getavra.com, avrahq.com), not the publisher's own, not a social / news / database site."""
    words = name_words(name)
    if not words:
        return None
    joined = "".join(words)
    wanted = {joined, "-".join(words)} | {p + joined for p in PREFIXES} | {joined + x for x in SUFFIXES}
    publisher_host = registered_host(publisher)
    for url in HREF.findall(html):
        host = registered_host(url)
        if not host or host == publisher_host or host.endswith("." + publisher_host):
            continue
        if any(host == bad or host.endswith("." + bad) for bad in NOT_COMPANY_SITES):
            continue
        if domain_stem(url).replace("_", "-") in wanted:
            return f"https://{urlsplit(url).netloc}/"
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
                   news: str = "", articles: list[tuple[str, str]] = ()) -> dict:
    """Look the company up (no cache). Returns the company_info record.
    news: the story's headlines and summaries (topic words for a guessed website).
    articles: (link, headline + summary) of each merged signal: their text is searched for people, and the first
    direct publisher link (not news.google.com) is read when robots.txt allows."""
    record: dict = {"name": name, "v": RECORD_VERSION}
    people: list[Person] = []
    for link, text in articles:
        people += people_in(text, name, link)
    article = next((link for link, _ in articles if link.startswith("http") and "news.google.com" not in link), None)
    linked = None
    article_html = ""
    if article and robots.allowed(article):
        page = _get_html(http, article)
        if page is not None:
            article_html = page[1]
            listed = listed_founders(page[1], page[0])  # YC company pages: the founders as data
            people += listed or people_in(page_text(page[1]), name, page[0])
            if not website:
                linked = linked_website(page[1], name, page[0])

    # website evidence, strongest first: given by the source; linked from the article; opt-in name guess
    site = find_website(name, website or linked or "", http, robots, list(settings.tlds), topic_words(news, name))
    if site is not None and linked and not website:
        site = (site[0], "linked", site[2])
    org = None
    if site is None and settings.github and article_html:  # E3: an org linked from the article, named like the company
        org = _github_org(name, "", [], article_html, [], http, settings)
        if org and registered_host(org["blog"]) not in NOT_COMPANY_SITES:
            site = find_website(name, org["blog"], http, robots, [], set())
            if site is not None:
                site = (site[0], f"from github.com/{org['login']}", site[2])
    if site is None:
        record["none"] = True
    else:
        url, how, home = site
        domain = registered_host(url)
        emails: list[Email] = []
        seen: set[str] = set()
        pages = [(url, home)] if home else []
        for path in settings.paths:
            page_url = urljoin(url, path)
            if robots.allowed(page_url):
                page = _get_html(http, page_url)
                if page is not None and registered_host(page[0]) == domain:
                    pages.append(page)
        all_found: list[tuple[str, str]] = []
        for page_url, html in pages:
            for address in emails_in(html, domain):
                if address not in [a for a, _ in all_found]:
                    all_found.append((address, page_url))
            people += people_in(page_text(html), name, page_url)
        if settings.github and org is None:  # E3: linked from the site, or its blog is this site
            from anvesh.careers import domain_stem
            org = _github_org(name, domain, [h for _, h in pages], article_html, [domain_stem(url)], http, settings)
        if org is not None:
            from anvesh.github_org import org_email, org_url
            record["github"] = org_url(org)
            address = org_email(org)
            if address and address not in [a for a, _ in all_found]:
                all_found.append((address, org_url(org)))  # "found on github.com/<org>"
        for address, page_url in all_found:
            if address not in seen:
                seen.add(address)
                emails.append(Email(address, "found", page_url))
        rank = {word: i for i, word in enumerate(RANK)}
        emails.sort(key=lambda e: rank.get(e.address.split("@")[0], len(RANK)))
        # 2026-12-17: the dict built both labels eagerly, so a given website with no article link (a job from a
        # company list) crashed on registered_host(None). Build only the label that applies.
        if how == "given":
            how = f"from {source}"
        elif how == "linked":
            how = f"linked from {registered_host(article)}" if article else "linked from the article"
        record.update({"website": url, "website_how": how,
                       "emails": [{"address": e.address, "found_on": e.where} for e in emails[: settings.max_emails]]})
    record["people"] = [{"name": p.name, "title": p.title, "found_on": p.found_on,
                         **({"linkedin": p.linkedin} if p.linkedin else {})}
                        for p in rank_people(people, settings.max_people)]
    if record["people"] and not record.get("none"):  # found addresses always; guesses only with guess_emails
        domain = registered_host(record["website"])
        mx = has_mx(domain, http) if settings.guess_emails else False
        emails_of = person_emails(record["people"], domain, all_found, mx)
        for person in record["people"]:
            if person["name"] in emails_of:
                person["email"] = emails_of[person["name"]]
        record["mx"] = mx
    return record


def _github_org(name: str, domain: str, site_html: list[str], article_html: str, guesses: list[str], http: Http,
                settings) -> dict | None:
    from anvesh.github_org import find_org
    return find_org(name, domain, site_html, article_html, guesses, http, settings.github_calls,
                    settings.github_token_env, registered_host, _same_name)


def _email(data: dict) -> Email:
    """A stored person email -> Email. Only 'found' carries a page; anything else is a guess (never 'verified'
    without a service, which E4 does not use)."""
    if data.get("how") == "found":
        return Email(data["address"], "found", data.get("where", ""))
    return Email(data["address"], "guessed")


def _fresh(record: dict | None, now: datetime, days: int) -> bool:
    return (bool(record) and record.get("v") == RECORD_VERSION
            and now - from_iso(record["checked"]) < timedelta(days=days))


class _Lookups:
    """One run's company lookups: cached companies are free; at most settings.per_run new lookups within
    settings.seconds. Shared by stories and jobs so a company is looked up once per run."""

    def __init__(self, http: Http, settings, cache, now: datetime | None, clock):
        self.http, self.settings, self.cache, self.now, self.clock = http, settings, cache, now, clock
        self.robots = Robots(http)
        self.looked, self.start = 0, clock()
        self.failed: list[str] = []  # companies whose lookup crashed this run

    def contact(self, name: str, website: str, source: str, news: str, articles: list[tuple[str, str]]) -> Contact:
        settings = self.settings
        contact = Contact(name, linkedin=linkedin_links(name, settings.linkedin, settings.people_search)
                          if settings.show_linkedin else [], search=settings.people_search)
        ckey = company_key(name)
        record = self.cache.get(ckey) if self.cache is not None else None
        if not _fresh(record, self.now, settings.recheck_days):
            if self.looked >= settings.per_run or self.clock() - self.start >= settings.seconds:
                return contact  # over budget: LinkedIn links only, looked up in a later run
            self.looked += 1
            try:
                record = enrich_company(name, website, source, self.http, settings, self.robots, news, articles)
            except Exception as exc:  # noqa: BLE001 - one odd company: LinkedIn links only, never a lost run
                import sys
                import traceback
                traceback.print_exc(file=sys.stderr)
                print(f"FAIL step:contact: {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
                self.failed.append(name)
                return contact  # not cached: tried again next run (after a fix)
            if self.cache is not None:
                self.cache.upsert(ckey, {**record, "checked": to_iso(self.now)}, now=self.now)
        if record and not record.get("none"):
            contact.website, contact.website_how = record.get("website", ""), record.get("website_how", "")
            contact.emails = [Email(e["address"], "found", e["found_on"]) for e in record.get("emails", [])]
        if record:
            contact.people = [Person(p["name"], p["title"], p["found_on"], p.get("linkedin", ""))
                              for p in record.get("people", [])]
            contact.person_emails = {p["name"]: _email(p["email"]) for p in record.get("people", []) if p.get("email")}
        return contact


def enrich_stories(stories, marks: dict, http: Http, settings, cache=None, now: datetime | None = None,
                   clock=time.monotonic, lookups: _Lookups | None = None) -> dict:
    """story_key -> Contact for stories whose company is named, up to settings.per_run lookups within
    settings.seconds (cached companies cost nothing). LinkedIn links need no lookup."""
    from anvesh.companies import story_company
    from anvesh.dedupe import story_key

    contacts: dict[str, Contact] = {}
    if not settings.enabled:
        return contacts
    lookups = lookups or _Lookups(http, settings, cache, now, clock)
    for story in stories:
        mark = marks.get(story_key(story))
        name = (mark.company if mark is not None else None) or story.signal.company or story_company(
            [s.title for s in (story.signals or [story.signal])])
        if not name:
            continue
        signals = story.signals or [story.signal]
        news = " ".join(f"{s.title} {s.summary}" for s in signals)
        articles = [(s.link, f"{s.title}. {s.summary}") for s in signals]
        contacts[story_key(story)] = lookups.contact(name, story.signal.website, story.signal.source, news, articles)
    return contacts


def enrich_jobs(jobs, http: Http, settings, cache=None, queue=None, now: datetime | None = None,
                clock=time.monotonic, lookups: _Lookups | None = None) -> dict:
    """job link -> Contact, for the FIRST job of each company only (one contact block per company per message).
    Website and the page to read come from the job itself or the company's board_queue record (website, and
    `link` = where the company was seen: the YC page with its founders, or the funding article)."""
    contacts: dict[str, Contact] = {}
    if not (settings.enabled and settings.jobs):
        return contacts
    lookups = lookups or _Lookups(http, settings, cache, now, clock)
    done: set[str] = set()
    for job in jobs:
        if not job.company or company_key(job.company) in done:
            continue
        done.add(company_key(job.company))
        queued = (queue.get(company_key(job.company)) if queue is not None else None) or {}
        website = job.website or queued.get("website", "")
        link = queued.get("link", "")
        articles = [(link, "")] if link.startswith("http") else []
        contacts[job.link] = lookups.contact(job.company, website, queued.get("source", job.source), "", articles)
    return contacts
