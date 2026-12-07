"""Find a funded startup's careers board and read its open jobs.

Every ATS here publishes free, keyless data for exactly this (what their careers pages show):
  Greenhouse       https://boards-api.greenhouse.io/v1/boards/<slug>/jobs?content=true (+ /boards/<slug>: name)
  Lever            https://api.lever.co/v0/postings/<slug>?mode=json
  Ashby            https://api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true
  Workable         https://apply.workable.com/api/v1/widget/accounts/<slug>                 (has the name)
  Recruitee        https://<slug>.recruitee.com/api/offers/                                 (has company_name)
  SmartRecruiters  https://api.smartrecruiters.com/v1/companies/<slug>/postings             (has company.name)
  Personio         https://<slug>.jobs.personio.de/xml                                      (XML, no name)
  Gem              https://api.gem.com/job_board/v0/<slug>/job_posts/                        (no name)
  Keka             https://<slug>.keka.com/careers/api/jobs/default/active                  (+ careerportalinfo: name)
                   (Indian HR suite; robots.txt allows only /careers/, checked 2026-12-04)
  Breezy HR        https://<slug>.breezy.hr/json                                            (company.name)
  Teamtailor       https://<slug>.teamtailor.com/jobs.rss                                   (channel title)
  Rippling         https://ats.rippling.com/api/v2/board/<slug>/jobs?page=N                 (no name, no date)
                   (all three: robots.txt allows these paths, checked 2026-12-04; Pinpoint's robots.txt disallows)
  Zoho Recruit     https://<slug>.zohorecruit.in/jobs/Careers (also .com): the jobs are JSON in a hidden <input>
                   of the careers page; <title> "Jobs at <company>" (robots.txt allows /jobs/*, checked 2026-12-04)
  Darwinbox        POST https://<tenant>.darwinbox.in/ms/candidateapi/job/alljobs?companyId=<id> (no name)
                   slug "<tenant>" (company id "main") or "<tenant>/<id>"; Indian HR suite used by many Indian
                   startups. No robots.txt (it redirects to the login page), checked 2026-12-07
A board is found by trying slugs: the source's own slug for the company (yc-oss), its website's domain
(resend.com -> resend), then slugs made from the startup's name. A slug can belong to another company with
the same name, so every board is checked: where the ATS states the company name it must match (whole
words); otherwise (Lever, Ashby, Personio, Gem) the name must appear in the job texts. A board that cannot be checked is used, but marked "unverified".
Results are cached in the state table company_boards (see CareersSettings.recheck_days).
"""

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import httpx

from anvesh.adapters.base import clean_text
from anvesh.adapters.json_api import SUMMARY_CHARS, parse_date
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import from_iso, to_iso

BOARD_PAGES = {
    "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}",
    "ashby": "https://jobs.ashbyhq.com/{slug}",
    "workable": "https://apply.workable.com/{slug}/",
    "recruitee": "https://{slug}.recruitee.com/",
    "smartrecruiters": "https://careers.smartrecruiters.com/{slug}",
    "personio": "https://{slug}.jobs.personio.de/",
    "gem": "https://jobs.gem.com/{slug}",
    "keka": "https://{slug}.keka.com/careers/",
    "zoho": "https://{slug}/jobs/Careers",  # slug is the whole host: selah.zohorecruit.in
    "breezy": "https://{slug}.breezy.hr/",
    "teamtailor": "https://{slug}.teamtailor.com/jobs",
    "rippling": "https://ats.rippling.com/{slug}/jobs",
    "darwinbox": "https://{tenant}.darwinbox.in/ms/candidatev2/{company}/careers/allJobs",  # see darwinbox_parts
}
ATS_NAMES = {"greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby", "workable": "Workable",
             "recruitee": "Recruitee", "smartrecruiters": "SmartRecruiters", "personio": "Personio",
             "gem": "Gem", "keka": "Keka", "zoho": "Zoho Recruit",
             "breezy": "Breezy HR", "teamtailor": "Teamtailor", "rippling": "Rippling", "darwinbox": "Darwinbox"}
DARWINBOX_PAGE = 50  # jobs per request
DARWINBOX_MAX_PAGES = 6  # 300 jobs: more than any startup lists
MAX_XML_BYTES = 3_000_000  # Personio XML: larger answers are not a startup's job list
MAX_ZOHO_BYTES = 6_000_000  # a Zoho Recruit careers page is ~1.7 MB of scripts around the job list
ZOHO_HOSTS = ("zohorecruit.in", "zohorecruit.com")  # data centres tried for a guessed slug, India first


@dataclass
class Board:
    ats: str  # greenhouse | lever | ashby
    slug: str
    verified: bool  # the board is checked to belong to this company
    jobs: list[Signal] = field(default_factory=list)

    @property
    def url(self) -> str:
        if self.ats == "darwinbox":
            tenant, company = darwinbox_parts(self.slug)
            return BOARD_PAGES["darwinbox"].format(tenant=tenant, company=company)
        return BOARD_PAGES[self.ats].format(slug=self.slug)

    @property
    def label(self) -> str:
        """'Lever' or 'Lever, unverified match'."""
        name = ATS_NAMES[self.ats]
        return name if self.verified else f"{name}, unverified match"


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


# Hosts that are not the company's own domain: the label before them is the company's ("acme.vercel.app" -> acme);
# on the host itself (a YC page, a LinkedIn page) there is no company domain at all.
SHARED_HOSTS = ("ycombinator.com", "linkedin.com", "github.com", "github.io", "vercel.app", "netlify.app",
                "notion.site", "webflow.io", "framer.website", "framer.ai", "carrd.co", "substack.com",
                "medium.com", "wixsite.com", "x.com", "twitter.com", "facebook.com", "instagram.com")
# Second-level parts of country domains: "acme.co.in" -> acme, not "co".
SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "ltd", "plc"}


def _usable(slug: str, min_length: int) -> bool:
    return len(slug.replace("-", "")) >= min_length and not slug.replace("-", "").isdigit()


def domain_stem(website: str) -> str:
    """'https://www.resend.com/about' -> 'resend'; 'acme.co.in' -> 'acme'; 'acme.vercel.app' -> 'acme';
    a shared host itself (ycombinator.com/companies/x) or no website -> ''."""
    host = re.sub(r"^[a-z]+://", "", (website or "").strip().lower()).split("/")[0].split(":")[0]
    host = host.removeprefix("www.")
    if "." not in host:
        return ""
    for shared in SHARED_HOSTS:
        if host == shared:
            return ""
        if host.endswith("." + shared):
            return host[: -len(shared) - 1].split(".")[-1]
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2:
        return labels[-3]
    return labels[-2]


def slug_candidates(name: str, min_length: int = 3, slug: str = "", website: str = "") -> list[str]:
    """Slugs to try, best first: the source's slug, the website's domain, then from the name.
    'Lupa Robotics' -> ['luparobotics', 'lupa-robotics', 'lupa']. Nothing usable (name "M", no slug) -> [] (no lookup)."""
    out = []
    given = "-".join(_words(slug))
    if _usable(given, min_length):
        out.append(given)
    stem = domain_stem(website)
    if _usable(stem, min_length):
        out.append(stem)
    words = _words(name)
    joined = "".join(words)
    if _usable(joined, min_length):
        out.append(joined)
        if len(words) > 1:
            out.append("-".join(words))
            if len(words[0]) >= 4:
                out.append(words[0])
    return list(dict.fromkeys(out))


def _tries(candidates: list[str], ats_order: list[str], all_slugs_ats=None, other_ats_slugs: int | None = None):
    """(ats, slug) pairs, slug by slug. ATS outside all_slugs_ats get only the first other_ats_slugs slugs."""
    wide = set(ats_order if all_slugs_ats is None else all_slugs_ats)
    limit = len(candidates) if other_ats_slugs is None else other_ats_slugs
    return [(ats, slug) for i, slug in enumerate(candidates) for ats in ats_order if ats in wide or i < limit]


def _plain(text: str) -> str:
    """Greenhouse sends HTML escaped twice; Lever/Ashby plain text. Always return plain text."""
    return clean_text(html.unescape(text or ""))[:SUMMARY_CHARS]


def _greenhouse(slug: str, http: Http, name: str) -> Board | None:
    board = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
    if board.status_code != 200:
        return None
    try:
        board_name = board.json().get("name", "")
        data = http.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"}).json()
    except (ValueError, AttributeError):
        return None
    jobs = []
    for job in data.get("jobs", []) if isinstance(data, dict) else []:
        title, link = clean_text(job.get("title")), job.get("absolute_url") or ""
        if not title or not link:
            continue
        location = clean_text((job.get("location") or {}).get("name"))
        jobs.append(Signal(f"greenhouse:{slug}", title, link, "Greenhouse",
                           parse_date(job.get("first_published")), "GLOBAL", _plain(job.get("content")),
                           kind="job", company=name, location=location))
    verified = _same_name(name, board_name)
    return Board("greenhouse", slug, verified, jobs)


def lever_salary(pay) -> str:
    """Lever salaryRange {min, max, currency, interval} -> 'USD 90,000–120,000 per year'; no range -> ''."""
    if not isinstance(pay, dict):
        return ""
    low, high = pay.get("min"), pay.get("max")
    if not isinstance(low, (int, float)) and not isinstance(high, (int, float)):
        return ""
    amounts = "–".join(f"{int(v):,}" for v in (low, high) if isinstance(v, (int, float)))
    interval = re.sub(r"-(salary|wage)$", "", clean_text(str(pay.get("interval") or ""))).replace("-", " ")
    return " ".join(p for p in (clean_text(str(pay.get("currency") or "")), amounts, interval) if p)


def _lever(slug: str, http: Http, name: str) -> Board | None:
    response = http.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, list):
        return None
    jobs = []
    for job in data:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("text")), job.get("hostedUrl") or ""
        if not title or not link:
            continue
        place = job.get("workplaceType")
        remote = True if place == "remote" else False if place in ("onsite", "on-site", "hybrid") else None
        summary = _plain(f"{job.get('descriptionPlain') or ''} {job.get('additionalPlain') or ''}")
        jobs.append(Signal(f"lever:{slug}", title, link, "Lever", parse_date(job.get("createdAt")), "GLOBAL",
                           summary, kind="job", company=name,
                           location=clean_text((job.get("categories") or {}).get("location")), remote=remote,
                           salary=lever_salary(job.get("salaryRange"))))
    if not jobs:  # nothing to show or verify; an empty answer may not even be this company's board
        return None
    return Board("lever", slug, _named_in_jobs(name, jobs), jobs)


def _ashby(slug: str, http: Http, name: str) -> Board | None:
    response = http.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
                        params={"includeCompensation": "true"})
    if response.status_code != 200:
        return None
    try:
        data = response.json()
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return None
    jobs = []
    for job in data["jobs"]:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("title")), job.get("jobUrl") or ""
        if not title or not link:
            continue
        remote = job.get("isRemote") if isinstance(job.get("isRemote"), bool) else None
        comp = job.get("compensation") if isinstance(job.get("compensation"), dict) else {}
        salary = clean_text(comp.get("compensationTierSummary") or comp.get("scrapeableCompensationSalarySummary"))
        jobs.append(Signal(f"ashby:{slug}", title, link, "Ashby", parse_date(job.get("publishedAt")), "GLOBAL",
                           _plain(job.get("descriptionPlain")), kind="job", company=name,
                           location=clean_text(job.get("location")), remote=remote, salary=salary))
    if not jobs:
        return None
    return Board("ashby", slug, _named_in_jobs(name, jobs), jobs)


# Legal-form words left out when matching names: job texts say "Lupa Labs", rarely "Lupa Labs Inc".
LEGAL_WORDS = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "gmbh", "ag", "sa",
               "sas", "bv", "pvt", "private", "plc", "oy", "ab", "srl", "pte"}


def name_words(name: str) -> list[str]:
    """'Lupa Labs, Inc.' -> ['lupa', 'labs']; a name that is only legal words keeps them."""
    words = _words(name)
    core = list(words)
    while len(core) > 1 and core[-1] in LEGAL_WORDS:
        core.pop()
    return core


def _same_name(name: str, other: str) -> bool:
    """Whole words of `name`, in order, inside `other`: "Trella" ~ "Trella Inc", not "Embodied Robotics".
    Trailing legal words of `name` are ignored ("Trella Inc" ~ "Trella")."""
    mine, theirs = name_words(name), _words(other)
    n = len(mine)
    return n > 0 and any(theirs[i:i + n] == mine for i in range(len(theirs) - n + 1))


def _json(response) -> object | None:
    if response.status_code != 200:
        return None
    try:
        return response.json()
    except ValueError:
        return None


def _workable(slug: str, http: Http, name: str) -> Board | None:
    data = _json(http.get(f"https://apply.workable.com/api/v1/widget/accounts/{slug}"))
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        return None
    jobs = []
    for job in data["jobs"]:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("title")), job.get("url") or job.get("shortlink") or ""
        if not title or not link:
            continue
        place = ", ".join(p for p in (clean_text(job.get("city")), clean_text(job.get("country"))) if p)
        remote = job.get("telecommuting") if isinstance(job.get("telecommuting"), bool) else None
        jobs.append(Signal(f"workable:{slug}", title, link, "Workable",
                           parse_date(job.get("published_on") or job.get("created_at")), "GLOBAL",
                           _plain(job.get("description")), kind="job", company=name, location=place, remote=remote))
    return Board("workable", slug, _same_name(name, str(data.get("name", ""))), jobs)


def _recruitee(slug: str, http: Http, name: str) -> Board | None:
    data = _json(http.get(f"https://{slug}.recruitee.com/api/offers/"))
    if not isinstance(data, dict) or not isinstance(data.get("offers"), list):
        return None
    jobs, company = [], ""
    for job in data["offers"]:
        if not isinstance(job, dict):
            continue
        company = company or str(job.get("company_name") or "")
        title, link = clean_text(job.get("title")), job.get("careers_url") or ""
        if not title or not link:
            continue
        remote = job.get("remote") if isinstance(job.get("remote"), bool) else None
        summary = _plain(f"{job.get('description') or ''} {job.get('requirements') or ''}")
        jobs.append(Signal(f"recruitee:{slug}", title, link, "Recruitee",
                           parse_date(job.get("published_at") or job.get("created_at")), "GLOBAL", summary,
                           kind="job", company=name, location=clean_text(job.get("location")), remote=remote))
    if not jobs:
        return None
    return Board("recruitee", slug, _same_name(name, company) or _named_in_jobs(name, jobs), jobs)


def _smartrecruiters(slug: str, http: Http, name: str) -> Board | None:
    data = _json(http.get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"))
    if not isinstance(data, dict) or not isinstance(data.get("content"), list) or not data["content"]:
        return None  # unknown companies answer with an empty list
    jobs, company = [], ""
    for job in data["content"]:
        if not isinstance(job, dict):
            continue
        company = company or str((job.get("company") or {}).get("name") or "")
        title, job_id = clean_text(job.get("name")), job.get("id")
        if not title or not job_id:
            continue
        where = job.get("location") or {}
        place = clean_text(where.get("fullLocation")) or ", ".join(
            p for p in (clean_text(where.get("city")), clean_text(where.get("country"))) if p)
        remote = where.get("remote") if isinstance(where.get("remote"), bool) else None
        ident = (job.get("company") or {}).get("identifier") or slug
        jobs.append(Signal(f"smartrecruiters:{slug}", title, f"https://jobs.smartrecruiters.com/{ident}/{job_id}",
                           "SmartRecruiters", parse_date(job.get("releasedDate")), "GLOBAL", "",
                           kind="job", company=name, location=place, remote=remote))
    if not jobs:
        return None
    return Board("smartrecruiters", slug, _same_name(name, company), jobs)


def _personio(slug: str, http: Http, name: str) -> Board | None:
    import xml.etree.ElementTree as ET  # local: only Personio speaks XML

    response = http.get(f"https://{slug}.jobs.personio.de/xml")
    if response.status_code != 200 or len(response.content) > MAX_XML_BYTES or b"<position" not in response.content:
        return None
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return None
    jobs = []
    for position in root.iter("position"):
        title, job_id = clean_text(position.findtext("name")), clean_text(position.findtext("id"))
        if not title or not job_id:
            continue
        texts = " ".join(clean_text(v.findtext("value")) for v in position.iter("jobDescription"))
        office = clean_text(position.findtext("office"))
        jobs.append(Signal(f"personio:{slug}", title, f"https://{slug}.jobs.personio.de/job/{job_id}", "Personio",
                           parse_date(position.findtext("createdAt")), "GLOBAL", _plain(texts), kind="job",
                           company=name, location=office))
    if not jobs:
        return None
    return Board("personio", slug, _named_in_jobs(name, jobs), jobs)


def _gem(slug: str, http: Http, name: str) -> Board | None:
    """Gem job board API: a JSON list of posts; unknown boards answer 404 (or an empty list)."""
    data = _json(http.get(f"https://api.gem.com/job_board/v0/{slug}/job_posts/"))
    if not isinstance(data, list):
        return None
    jobs = []
    for job in data:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("title")), job.get("absolute_url") or ""
        if not title or not link:
            continue
        place = clean_text((job.get("location") or {}).get("name")) if isinstance(job.get("location"), dict) else ""
        kind = job.get("location_type")
        remote = True if kind == "remote" else False if kind in ("in_office", "hybrid") else None
        jobs.append(Signal(f"gem:{slug}", title, link, "Gem",
                           parse_date(job.get("first_published_at") or job.get("created_at")), "GLOBAL",
                           _plain(job.get("content_plain") or job.get("content")), kind="job", company=name,
                           location=place, remote=remote))
    if not jobs:
        return None
    return Board("gem", slug, _named_in_jobs(name, jobs), jobs)


def darwinbox_parts(slug: str) -> tuple[str, str]:
    """'scripbox' -> ('scripbox', 'main'); 'tvsm/5ffc190a05f27' -> ('tvsm', '5ffc190a05f27')."""
    tenant, _, company = slug.partition("/")
    return tenant, company or "main"


def _darwinbox(slug: str, http: Http, name: str) -> Board | None:
    """Darwinbox careers site: POST alljobs, 50 a page, newest first. posted_on is epoch seconds (moves when a
    job is re-released; created_on is the fallback). The answer has no company name: checked in the job texts."""
    tenant, company = darwinbox_parts(slug)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", tenant) or not re.fullmatch(r"[A-Za-z0-9_-]+", company):
        return None
    endpoint = f"https://{tenant}.darwinbox.in/ms/candidateapi/job/alljobs?companyId={company}"
    jobs: list[Signal] = []
    seen: set[str] = set()
    for page in range(1, DARWINBOX_MAX_PAGES + 1):
        data = _json(http.post_json(endpoint, {"companyId": company, "page": page, "sort_option": "new",
                                               "limit": DARWINBOX_PAGE}, retries=0 if page == 1 else None))
        if not isinstance(data, dict) or data.get("status") != "success" or not isinstance(data.get("data"), list):
            if page == 1:
                return None  # not a Darwinbox tenant, or blocked
            break
        for row in data["data"]:
            if not isinstance(row, dict):
                continue
            title, job_id = clean_text(row.get("title")), str(row.get("id") or "").strip()
            if not title or not job_id or job_id in seen or not re.fullmatch(r"[A-Za-z0-9_-]+", job_id):
                continue
            seen.add(job_id)
            tips = [clean_text(t) for t in row.get("tool_tip_locations") or [] if isinstance(t, str)]
            place = "; ".join(dict.fromkeys(t for t in tips if t)) or clean_text(row.get("locations"))
            posted = row.get("posted_on")
            published = (to_iso(datetime.fromtimestamp(posted).astimezone())
                         if isinstance(posted, (int, float)) and posted > 0 else parse_date(row.get("created_on")))
            years = clean_text(row.get("experience") or row.get("work_experience") or "")
            summary = (f"Experience: {years}. " if years else "") + _plain(row.get("jd") or "")
            remote = True if re.search(r"\bremote\b", f"{title} {place}", re.IGNORECASE) else None
            jobs.append(Signal(f"darwinbox:{slug}", title,
                               f"https://{tenant}.darwinbox.in/ms/candidatev2/{company}/careers/jobDetails/{job_id}",
                               "Darwinbox", published, "GLOBAL", summary, kind="job", company=name,
                               location=place, remote=remote))
        if len(data["data"]) < DARWINBOX_PAGE:
            break
    if not jobs:
        return None
    return Board("darwinbox", slug, _named_in_jobs(name, jobs) or _same_name(name, tenant), jobs)


def _keka_place(where) -> str:
    """Keka jobLocations entry {city, state, countryName, name} -> 'Hyderabad, India'."""
    if not isinstance(where, dict):
        return ""
    city = clean_text(where.get("city") or where.get("name"))
    country = clean_text(where.get("countryName"))
    return ", ".join(p for p in (city, country) if p)


def _keka_name(info) -> str:
    """The organisation name from careerportalinfo, whatever the field is called."""
    if not isinstance(info, dict):
        return ""
    for key in ("organizationName", "organisationName", "companyName", "orgName", "name", "title"):
        if isinstance(info.get(key), str) and info[key].strip():
            return info[key]
    for value in info.values():  # sometimes nested: {"data": {...}}
        if isinstance(value, dict) and (found := _keka_name(value)):
            return found
    return ""


def _keka(slug: str, http: Http, name: str) -> Board | None:
    """Keka Hire careers portal (<slug>.keka.com/careers): JSON list of active jobs, posted date publishedOn."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        return None  # a Keka slug is a subdomain
    data = _json(http.get(f"https://{slug}.keka.com/careers/api/jobs/default/active"))
    if not isinstance(data, list):
        return None
    jobs = []
    for job in data:
        if not isinstance(job, dict):
            continue
        title, job_id = clean_text(job.get("title")), job.get("id")
        if not title or not job_id:
            continue
        places = [_keka_place(w) for w in job.get("jobLocations") or [] if isinstance(w, dict)]
        place = "; ".join(p for p in places if p)
        text = " ".join(str(job.get(k) or "") for k in ("experience", "description"))
        remote = True if re.search(r"\bremote\b", f"{title} {place}", re.IGNORECASE) else None
        jobs.append(Signal(f"keka:{slug}", title, f"https://{slug}.keka.com/careers/jobdetails/{job_id}", "Keka",
                           parse_date(job.get("publishedOn")), "GLOBAL", _plain(text), kind="job", company=name,
                           location=place, remote=remote))
    if not jobs:
        return None
    info = _json(http.get(f"https://{slug}.keka.com/careers/api/organization/default/careerportalinfo"))
    org = _keka_name(info)
    return Board("keka", slug, _same_name(name, org) if org else _named_in_jobs(name, jobs), jobs)


_ZOHO_INPUT = re.compile(r"<input\b[^>]*?\bvalue=\"([^\"]*Posting_Title[^\"]*)\"", re.IGNORECASE)
_ZOHO_TITLE = re.compile(r"<title>\s*Jobs at\s+([^<]+?)\s*</title>", re.IGNORECASE)


def zoho_jobs(page: str) -> list[dict]:
    """The job records a Zoho Recruit careers page carries in a hidden <input value="[{...}]">."""
    import json  # local: only Zoho needs it here

    for raw in _ZOHO_INPUT.findall(page or ""):
        try:
            data = json.loads(html.unescape(raw))
        except ValueError:
            continue
        if isinstance(data, list) and any(isinstance(j, dict) and "Posting_Title" in j for j in data):
            return [j for j in data if isinstance(j, dict)]
    return []


def _zoho_link_title(title: str) -> str:
    """'Lead Software Engineer (Full-Stack)' -> 'Lead-Software-Engineer-Full-Stack' (Zoho's job URL style)."""
    return re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-") or "job"


def _zoho(slug: str, http: Http, name: str) -> Board | None:
    """Zoho Recruit careers site. slug: a whole host (selah.zohorecruit.in) or a guessed name (selah: .in, then .com)."""
    if "." in slug:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.zohorecruit\.(in|com|eu|com\.au|jp)", slug):
            return None
        hosts = [slug]
    elif re.fullmatch(r"[a-z0-9][a-z0-9-]*", slug):
        hosts = [f"{slug}.{domain}" for domain in ZOHO_HOSTS]
    else:
        return None
    for host in hosts:
        response = http.get(f"https://{host}/jobs/Careers")
        if response.status_code != 200 or len(response.content) > MAX_ZOHO_BYTES:
            continue
        page = response.text
        records = zoho_jobs(page)
        if not records:
            continue  # "does not exist" page, or a site with no open jobs
        jobs = []
        for job in records:
            if job.get("Publish") is False or job.get("Keep_on_Career_Site") is False:
                continue
            title, job_id = clean_text(job.get("Posting_Title") or job.get("Job_Opening_Name")), job.get("id")
            if not title or not job_id:
                continue
            place = ", ".join(p for p in (clean_text(job.get("City")), clean_text(job.get("State")),
                                          clean_text(job.get("Country"))) if p)
            remote = job.get("Remote_Job") if isinstance(job.get("Remote_Job"), bool) else None
            years = clean_text(job.get("Work_Experience"))
            summary = (f"Work experience: {years}. " if years else "") + _plain(job.get("Job_Description") or "")
            jobs.append(Signal(f"zoho:{host}", title, f"https://{host}/jobs/Careers/{job_id}/{_zoho_link_title(title)}",
                               # Date_Opened is a bare date the recruiter sets, often before the job is posted:
                               # no posted date, so freshness counts from first seen (board watch: every run)
                               "Zoho Recruit", None, "GLOBAL", summary, kind="job",
                               company=name, location=place, remote=remote))
        if not jobs:
            continue
        found = _ZOHO_TITLE.search(page)
        company = html.unescape(found.group(1)) if found else ""
        verified = _same_name(name, company) if company else _named_in_jobs(name, jobs)
        return Board("zoho", host, verified, jobs)
    return None


_SUBDOMAIN = re.compile(r"[a-z0-9][a-z0-9-]*")
RIPPLING_MAX_PAGES = 10  # 20 jobs a page; a startup board is far smaller


def _place(where) -> str:
    """A location given as text or as {name | city, state, country: {name} | text} -> 'Pune, India'."""
    if isinstance(where, str):
        return clean_text(where)
    if not isinstance(where, dict):
        return ""
    if where.get("name") and isinstance(where["name"], str):
        return clean_text(where["name"])
    country = where.get("country")
    country = country.get("name") if isinstance(country, dict) else country
    state = where.get("state")
    state = state.get("name") if isinstance(state, dict) else state
    return ", ".join(clean_text(p) for p in (where.get("city"), state, country) if isinstance(p, str) and p.strip())


def _remote_from(*values) -> bool | None:
    text = " ".join(str(v) for v in values if v)
    return True if re.search(r"\bremote\b", text, re.IGNORECASE) else None


def _breezy(slug: str, http: Http, name: str) -> Board | None:
    """Breezy HR: <slug>.breezy.hr/json, a JSON list of published positions with published_date."""
    if not _SUBDOMAIN.fullmatch(slug):
        return None
    data = _json(http.get(f"https://{slug}.breezy.hr/json"))
    if not isinstance(data, list):
        return None
    jobs, company = [], ""
    for job in data:
        if not isinstance(job, dict):
            continue
        title, link = clean_text(job.get("name")), job.get("url") or ""
        if not title or not link:
            continue
        where = job.get("location") or {}
        places = [_place(w) for w in job.get("locations") or [] if w] or [_place(where)]
        place = "; ".join(p for p in places if p)
        remote = True if isinstance(where, dict) and where.get("is_remote") else _remote_from(title, place)
        kind = job.get("type")
        kind = kind.get("name") if isinstance(kind, dict) else kind
        info = job.get("company")
        company = company or (clean_text(info.get("name")) if isinstance(info, dict) else "")
        summary = " ".join(str(x) for x in (kind, job.get("salary")) if x)
        jobs.append(Signal(f"breezy:{slug}", title, link, "Breezy HR", parse_date(job.get("published_date")),
                           "GLOBAL", _plain(summary), kind="job", company=name, location=place, remote=remote))
    if not jobs:
        return None
    return Board("breezy", slug, _same_name(name, company) if company else _named_in_jobs(name, jobs), jobs)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _teamtailor(slug: str, http: Http, name: str) -> Board | None:
    """Teamtailor career site RSS: <slug>.teamtailor.com/jobs.rss; pubDate is the posted date."""
    import xml.etree.ElementTree as ET  # local: only XML boards need it

    if not _SUBDOMAIN.fullmatch(slug):
        return None
    response = http.get(f"https://{slug}.teamtailor.com/jobs.rss")
    if response.status_code != 200 or len(response.content) > MAX_XML_BYTES or b"<item" not in response.content:
        return None
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return None
    channel = root.find("channel")
    company = clean_text(channel.findtext("title")) if channel is not None else ""
    jobs = []
    for item in root.iter("item"):
        title, link = clean_text(item.findtext("title")), clean_text(item.findtext("link"))
        if not title or not link:
            continue
        places, remote_words = [], []
        for child in item.iter():
            tag = _local(child.tag)
            if any(w in tag for w in ("location", "city", "country")) and child.text and child.text.strip():
                places.append(clean_text(child.text))
            if "remote" in tag:
                remote_words.append(f"{tag} {child.text or ''}")
        place = ", ".join(dict.fromkeys(places))
        remote = _remote_from(title, place, *[w for w in remote_words if not re.search(r"\bnone\b|\bfalse\b", w)])
        jobs.append(Signal(f"teamtailor:{slug}", title, link, "Teamtailor", parse_date(item.findtext("pubDate")),
                           "GLOBAL", _plain(item.findtext("description") or ""), kind="job", company=name,
                           location=place, remote=remote))
    if not jobs:
        return None
    verified = _same_name(name, re.sub(r"\s*[-|–]?\s*(jobs|careers|career site)\b.*$", "", company, flags=re.I)) \
        if company else False
    return Board("teamtailor", slug, verified or _named_in_jobs(name, jobs), jobs)


def _rippling(slug: str, http: Http, name: str) -> Board | None:
    """Rippling ATS board API (paginated JSON). It gives no posted date: freshness counts from first seen."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", slug):
        return None
    jobs, page, pages = [], 0, 1
    while page < min(pages, RIPPLING_MAX_PAGES):
        data = _json(http.get(f"https://ats.rippling.com/api/v2/board/{slug}/jobs?page={page}"))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            break
        pages = data.get("totalPages") if isinstance(data.get("totalPages"), int) else 1
        for job in data["items"]:
            if not isinstance(job, dict):
                continue
            title, link = clean_text(job.get("name")), job.get("url") or ""
            if not title or not link:
                continue
            places = [_place(w) for w in job.get("locations") or []]
            place = "; ".join(p for p in places if p)
            kinds = [str(w.get("workplaceType", "")) for w in job.get("locations") or [] if isinstance(w, dict)]
            dept = job.get("department")
            dept = dept.get("name") if isinstance(dept, dict) else dept
            jobs.append(Signal(f"rippling:{slug}", title, link, "Rippling", None, "GLOBAL", _plain(str(dept or "")),
                               kind="job", company=name, location=place, remote=_remote_from(place, *kinds)))
        page += 1
    if not jobs:
        return None
    # Rippling lists one entry per city ("Business Operations Manager | New York" and "| San Francisco"): one job
    # with all its places, so Telegram shows the opening once (checked on ats.rippling.com/rippling, 2026-12-04)
    from dataclasses import replace

    merged: dict[str, Signal] = {}
    for job in jobs:
        key = job.title.casefold()
        first = merged.get(key)
        if first is None:
            merged[key] = job
            continue
        places = [p for p in (first.location or "").split("; ") if p]
        if job.location and job.location not in places:
            places.append(job.location)
        merged[key] = replace(first, location="; ".join(places), remote=first.remote or job.remote)
    jobs = list(merged.values())
    return Board("rippling", slug, _named_in_jobs(name, jobs), jobs)


ATS = {"greenhouse": _greenhouse, "lever": _lever, "ashby": _ashby, "workable": _workable,
       "recruitee": _recruitee, "smartrecruiters": _smartrecruiters, "personio": _personio,
       "gem": _gem, "keka": _keka, "zoho": _zoho,
       "breezy": _breezy, "teamtailor": _teamtailor, "rippling": _rippling, "darwinbox": _darwinbox}


def _named_in_jobs(name: str, jobs: list[Signal]) -> bool:
    """Lever, Ashby, Personio and Gem do not state the company name: it must appear in a job's title or text."""
    words = name_words(name)
    pattern = re.compile(r"(?<![a-z0-9])" + r"\W*".join(map(re.escape, words)) + r"(?![a-z0-9])", re.IGNORECASE)
    return bool(words) and any(pattern.search(f"{j.title} {j.summary}") for j in jobs)


def company_key(name: str) -> str:
    """Key of a company in the company_boards and board_queue tables: 'Lupa Robotics, Inc.' -> 'lupa robotics inc'."""
    return " ".join(_words(name))


# Job systems tried for not-found records saved before records listed them (2026-12-01, before Gem).
FIRST_ATS = ("greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters", "personio")


def untried(record: dict | None, ats_order: list[str] | None) -> list[str]:
    """Job systems in ats_order that a not-found record has not tried yet (a job system added since)."""
    if not record or not record.get("none") or ats_order is None:
        return []
    tried = set(record.get("tried") or FIRST_ATS)
    return [ats for ats in ats_order if ats not in tried]


def is_fresh(record: dict | None, now: datetime | None, recheck_days: int = 7, not_found_days: int | None = None,
             ats_order: list[str] | None = None) -> bool:
    """A cached company_boards record that is still good: found boards for recheck_days, not-found for not_found_days
    (a not-found record is stale at once for a job system in ats_order it has not tried)."""
    if record is None or now is None:
        return False
    if untried(record, ats_order):
        return False
    if not record.get("none") and not record.get("verified") and "jobs" not in record:
        return False  # unverified board saved before 2026-11-30: may be an empty one of another company, look again
    days = (not_found_days or recheck_days) if record.get("none") else recheck_days
    return now - from_iso(record.get("checked", "1970-01-01T00:00:00Z")) < timedelta(days=days)


def _cached(cache, key: str, name: str, board: "Board", now: datetime | None) -> "Board":
    if cache is not None and now is not None:
        cache.upsert(key, {"name": name, "ats": board.ats, "slug": board.slug, "verified": board.verified,
                           "jobs": len(board.jobs), "checked": to_iso(now), "none": False}, now=now)
    return board


def find_board(name: str, http: Http, cache=None, now: datetime | None = None, ats_order: list[str] | None = None,
               recheck_days: int = 7, min_length: int = 3, slug: str = "", website: str = "",
               all_slugs_ats: list[str] | None = None, other_ats_slugs: int | None = None,
               not_found_days: int | None = None) -> Board | None:
    """The startup's careers board with its open jobs, or None. Network errors count as not found this run
    (nothing is cached for them, so the next run tries again). A not-found result is reused for
    not_found_days (default: recheck_days)."""
    ats_order = ats_order or list(ATS)
    key = company_key(name)
    record = cache.get(key) if cache is not None else None
    fresh = is_fresh(record, now, recheck_days, not_found_days, ats_order)
    tries: list[tuple[str, str]]
    if fresh and record.get("none"):
        return None
    new_ats = untried(record, ats_order)
    partial = False  # True: only the newly added job systems are tried this time
    if fresh and record.get("ats") in ats_order:
        tries = [(record["ats"], record["slug"])]
    elif new_ats and is_fresh(record, now, recheck_days, not_found_days):
        # Not found recently on the other job systems: try only the ones added since.
        tries = _tries(slug_candidates(name, min_length, slug, website), new_ats, all_slugs_ats, other_ats_slugs)
        partial = True
    else:
        tries = _tries(slug_candidates(name, min_length, slug, website), ats_order, all_slugs_ats, other_ats_slugs)
    fallback: Board | None = None
    for ats, candidate in tries:
        try:
            board = ATS[ats](candidate, http, name)
        except httpx.HTTPError:
            return None
        if board is None:
            continue
        if board.verified:
            return _cached(cache, key, name, board, now)
        # An unverified board may be another company's ("10x-dental" on Workable is Cognizant's): keep looking
        # for a verified one. An empty unverified board says nothing about this company: never a result.
        if board.jobs and fallback is None:
            fallback = board
    if fallback is not None:
        return _cached(cache, key, name, fallback, now)
    if cache is not None and now is not None and tries:
        # A partial try keeps the old check time: the full re-check stays due on its own schedule.
        tried = set(ats_order) | (set(record.get("tried") or FIRST_ATS) if partial else set())
        checked = record["checked"] if partial else to_iso(now)
        cache.upsert(key, {"none": True, "checked": checked, "tried": sorted(tried)}, now=now)
    return None


@dataclass
class Mark:
    """What one funding story's startup is hiring for, judged against the profile."""

    company: str | None  # None = the headline did not name the startup clearly
    board: Board | None = None
    fits: list[Signal] = field(default_factory=list)
    looked_up: bool = True  # False: over max_companies_per_run, or the name is too short to look up


def mark_stories(stories, title_filter, http: Http, settings, cache=None, now: datetime | None = None) -> dict:
    """story_key -> Mark for each story, in order, up to settings.max_companies_per_run lookups.

    Board jobs are judged with the title, years and location rules (not freshness: an open role at a
    just-funded startup matters even if it was posted last week).
    """
    from anvesh.companies import story_company  # local: companies is only needed here
    from anvesh.dedupe import story_key

    marks: dict[str, Mark] = {}
    lookups = 0
    for story in stories:
        name = story.signal.company or story_company([s.title for s in (story.signals or [story.signal])])
        key = story_key(story)
        if name is None:
            marks[key] = Mark(None, looked_up=False)
            continue
        slug, website = story.signal.slug, story.signal.website
        if lookups >= settings.max_companies_per_run or not slug_candidates(name, settings.min_name_length, slug, website):
            marks[key] = Mark(name, looked_up=False)
            continue
        lookups += 1
        board = find_board(name, http, cache, now, list(settings.ats), settings.recheck_days, settings.min_name_length,
                           slug, website, list(settings.all_slugs_ats), settings.other_ats_slugs,
                           settings.not_found_recheck_days)
        fits = []
        if board is not None:
            for job in board.jobs:
                decision = title_filter.decide(job.title)
                if decision.kept:
                    decision = title_filter.check_years(job.title, job.summary) or decision
                if decision.kept:
                    decision = title_filter.check_location(job) or decision
                if decision.kept:
                    fits.append(job)
        marks[key] = Mark(name, board, fits)
    return marks
