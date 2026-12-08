"""Workday job sites (<tenant>.wd<N>.myworkdayjobs.com): the careers sites of most large companies and GCCs
(Nvidia, Mastercard, Walmart Global Tech, Target, Visa ...). One source = one company's site.

`url` is the site as a person opens it: https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite
(an /en-US/ part is fine). The site's page loads its jobs from a public search endpoint:
  POST https://<host>/wday/cxs/<tenant>/<site>/jobs
  {"appliedFacets": {...}, "limit": 20, "offset": 0, "searchText": "devops"}
  -> {"total": 85, "jobPostings": [{title, externalPath, locationsText, postedOn, bulletFields}], "facets": [...]}
Checked 2026-12-08 on the maintainer's machine: 200 with job data; the sites have no robots.txt (the address
answers with the normal page).

Each run: when `countries` is set (["India"]), one request (no search, 1 job) reads the site's facet list and
the country facet with that name is applied to every search, so only those jobs come back (none there: nothing
more is asked). Then per search in `searches` (title words): up to `pages` pages of 20 (relevance order, so dates are mixed). Kept: jobs posted today or yesterday ("Posted
Today", "Posted Yesterday"; Workday gives only days, so published = now / now - 24h and the source's lag_hours
lets yesterday's pass the 24h rule). "Posted 2 Days Ago" and older are skipped here.
  title    = title; link = https://<host>/<site><externalPath>
  location = locationsText; "2 Locations" under a country facet -> the country name (one of them is there)
  company  = the source's `company`
Workday sends no description in the search answer: summary is the requisition id only.

Workday limits requests by IP across all its sites (2026-12-08: 16 of 20 sites got HTTP 429 from GitHub Actions
when read back to back). So: every Workday request waits request_gap_seconds after the previous one (any site),
and pipeline.workday_turn reads at most sources.workday_per_run sites a run, longest-waiting first.
"""

import re
from datetime import timedelta

import httpx

from anvesh.adapters.base import SourceError, clean_text
from anvesh.config import Source
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import to_iso, utc_now

PAGE = 20  # Workday's largest page
SITE = re.compile(r"^https://(?P<host>(?P<tenant>[a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com)/"
                  r"(?:[a-z]{2}-[A-Z]{2}/)?(?P<site>[A-Za-z0-9_-]+)/?$")
POSTED = re.compile(r"posted\s+(today|yesterday|(\d+)\+?\s+days?\s+ago)", re.IGNORECASE)
MANY = re.compile(r"^\d+\s+locations?$", re.IGNORECASE)


def site_parts(url: str) -> tuple[str, str, str]:
    """(host, tenant, site) of a Workday careers site URL; SourceError if it is not one."""
    match = SITE.match((url or "").strip())
    if not match:
        raise SourceError(f"not a Workday site address: {url!r} (want https://<tenant>.wd<N>.myworkdayjobs.com/<site>)")
    return match["host"], match["tenant"], match["site"]


def days_ago(posted: str | None) -> int | None:
    """'Posted Today' -> 0, 'Posted Yesterday' -> 1, 'Posted 3 Days Ago' -> 3, 'Posted 30+ Days Ago' -> 30."""
    match = POSTED.search(posted or "")
    if not match:
        return None
    word = match[1].lower()
    return 0 if word == "today" else 1 if word == "yesterday" else int(match[2])


def country_facets(facets, names: list[str]) -> dict[str, list[str]]:
    """{facetParameter: [ids]} for facet values whose name is one of `names` ("India"), in a country facet
    (facetParameter or descriptor mentions country). Facets can be nested one level (locationMainGroup)."""
    wanted = {n.strip().lower() for n in names}
    chosen: dict[str, list[str]] = {}

    def walk(items, parent=""):
        for facet in items or []:
            if not isinstance(facet, dict):
                continue
            param = str(facet.get("facetParameter") or parent)
            label = f"{param} {facet.get('descriptor') or ''}".lower()
            for value in facet.get("values") or []:
                if not isinstance(value, dict):
                    continue
                if value.get("values"):  # a group: its values are facets
                    walk([value], param)
                    continue
                name = str(value.get("descriptor") or "").strip().lower()
                if "country" in label and name in wanted and value.get("id"):
                    chosen.setdefault(param, []).append(str(value["id"]))

    walk(facets)
    return chosen


_last_request = [0.0]  # time.monotonic() of the last Workday request, across all Workday sources this run


def _space(http: Http, gap: float) -> None:
    """Wait so that two Workday requests are at least `gap` seconds apart, whichever sites they go to."""
    wait = _last_request[0] + gap - http.clock()
    if wait > 0:
        http.sleep(wait)
    _last_request[0] = http.clock()


def _page(http: Http, endpoint: str, search: str, facets: dict, offset: int, name: str, limit: int = PAGE,
          gap: float = 0.0) -> dict:
    _space(http, gap)
    try:
        response = http.post_json(endpoint, {"appliedFacets": facets, "limit": limit, "offset": offset,
                                             "searchText": search})
    except httpx.HTTPError as exc:
        raise SourceError(f"{name}: {type(exc).__name__}") from exc
    if response.status_code != 200:
        raise SourceError(f"{name}: HTTP {response.status_code} for search {search!r}")
    try:
        data = response.json()
    except ValueError as exc:
        raise SourceError(f"{name}: answer is not JSON (blocked?)") from exc
    if not isinstance(data, dict) or not isinstance(data.get("jobPostings"), list):
        raise SourceError(f"{name}: answer has no jobPostings")
    return data


def fetch_workday(source: Source, http: Http) -> list[Signal]:
    host, tenant, site = site_parts(source.url or "")
    endpoint = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    now = utc_now()
    company = source.company or tenant
    signals: dict[str, Signal] = {}
    facets: dict = {}
    if source.countries:  # one request for the site's facet list, then every search uses the country facet
        listing = _page(http, endpoint, "", {}, 0, source.name, limit=1, gap=source.request_gap_seconds)
        facets = country_facets(listing.get("facets"), source.countries)
        if not facets:
            return []  # no open jobs in those countries at all
    for search in source.searches:
        data = _page(http, endpoint, search, facets, 0, source.name, gap=source.request_gap_seconds)
        total = data.get("total") if isinstance(data.get("total"), int) else 0
        for page in range(source.pages):
            if page:
                if page * PAGE >= total:
                    break
                data = _page(http, endpoint, search, facets, page * PAGE, source.name, gap=source.request_gap_seconds)
            for row in data.get("jobPostings") or []:
                if not isinstance(row, dict):
                    continue
                title, path = clean_text(row.get("title")), str(row.get("externalPath") or "")
                age = days_ago(row.get("postedOn"))
                if not title or not path.startswith("/") or age is None or age > 1:
                    continue
                link = f"https://{host}/{site}{path}"
                where = clean_text(row.get("locationsText"))
                if MANY.match(where) and facets:
                    where = ", ".join(source.countries)
                ids = [clean_text(b) for b in row.get("bulletFields") or [] if isinstance(b, str)]
                signals.setdefault(link, Signal(
                    source.name, title, link, "Workday", to_iso(now - timedelta(days=age)), source.region,
                    f"Requisition {ids[0]}." if ids else "", kind="job", company=company, location=where,
                    remote=True if re.search(r"\bremote\b", where, re.IGNORECASE) else None))
            if len(data.get("jobPostings") or []) < PAGE:
                break
    return list(signals.values())
