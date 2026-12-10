"""Scout investor portfolio pages: from a VC's home page, find its portfolio page and say whether Anvesh can read it.

Input: a YAML list of {name, home, region} (config/vc_candidates.yaml). For each investor:
  1. robots.txt must allow the page (enrich.Robots); a host that does not answer is skipped.
  2. Candidate pages: links on the home page whose first path part looks like a portfolio
     (portfolio, companies, our-companies ...), then the usual guesses (/portfolio, /companies ...).
  3. Each candidate is read once and tried both ways a company_lists entry can read it:
       websites  every link to another site (company_lists.parse_websites, footer cut off)
       links     links to the investor's own company pages: /<part>/<slug>
  4. The best reading with at least MIN_COMPANIES companies wins; the result carries a ready
     company_lists entry (enabled: false until a person has looked at the sample).
Nothing is written to state; the network is only read, at the per-host gap of Http.
"""

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

import httpx

from anvesh.company_lists import parse_websites, site_of

MIN_COMPANIES = 15
PORTFOLIO_PARTS = ("portfolio", "companies", "our-companies", "company", "investments", "our-portfolio",
                   "portfolio-companies", "founders", "startups", "our-founders")
GUESSES = ("/portfolio", "/companies", "/portfolio/", "/companies/", "/our-companies", "/investments")
HREF = re.compile(r'href="([^"#]+)"', re.IGNORECASE)
NOT_COMPANIES = {"page", "tag", "tags", "category", "categories", "all", "feed", "search", "filter", "sector",
                 "sectors", "stage", "stages", "fund", "funds", "news", "blog", "team", "about", "contact"}


@dataclass
class Reading:
    url: str
    format: str  # websites | links
    count: int
    sample: list[str]
    link_pattern: str = ""


@dataclass
class Scouted:
    name: str
    home: str
    region: str = ""
    status: str = ""  # ok | robots | unreachable | no list | known
    best: Reading | None = None
    tried: list[str] = field(default_factory=list)  # "url -> HTTP 404" lines, for the report

    def entry(self, today: str) -> str:
        """A company_lists entry to paste into sources.yaml (off until a person checked the sample)."""
        b = self.best
        slug = re.sub(r"[^a-z0-9]+", "_", self.name.lower()).strip("_")
        lines = [f"  - name: {slug}   # {self.region} {b.count} companies, scouted {today}; e.g. "
                 f"{', '.join(b.sample[:4])}",
                 f'    url: "{b.url}"',
                 f"    format: {b.format}"]
        if b.format == "links":
            lines.append(f"    link_pattern: '{b.link_pattern}'")
        else:
            lines.append('    end: "<footer"')
        lines.append("    enabled: false   # turn on after the sample looks like real companies")
        return "\n".join(lines)


def candidate_pages(home_url: str, html: str) -> list[str]:
    """Portfolio-looking links on the home page (same site), then the usual guesses; in order, no repeats."""
    own = site_of(home_url)
    found: list[str] = []
    for href in HREF.findall(html):
        url = urljoin(home_url, href.strip())
        if site_of(url) != own:
            continue
        parts = [p for p in urlsplit(url).path.split("/") if p]
        if len(parts) == 1 and parts[0].lower() in PORTFOLIO_PARTS:
            found.append(url.split("?", 1)[0])
    base = f"{urlsplit(home_url).scheme}://{urlsplit(home_url).netloc}"
    found += [base + g for g in GUESSES]
    out: list[str] = []
    for url in found:
        key = url.rstrip("/")
        if key not in {u.rstrip("/") for u in out}:
            out.append(url)
    return out


def read_links(page: str, page_url: str) -> Reading | None:
    """Links to the investor's own company pages: /<part>/<slug>, the part with the most distinct slugs."""
    parts = urlsplit(page_url)
    host = re.escape(parts.netloc)
    best: Reading | None = None
    for part in {p for p in PORTFOLIO_PARTS} | {p for p in parts.path.split("/") if p}:
        rx = re.compile(rf"^(?:https?://{host})?/{re.escape(part)}/([a-z0-9][a-z0-9-]*)/?$", re.IGNORECASE)
        slugs: list[str] = []
        for href in HREF.findall(page):
            m = rx.match(href.strip())
            if m and m.group(1).lower() not in NOT_COMPANIES and m.group(1).lower() not in slugs:
                slugs.append(m.group(1).lower())
        if slugs and (best is None or len(slugs) > best.count):
            pattern = rf"^(?:https://{host})?/{re.escape(part)}/([a-z0-9][a-z0-9-]*)/?$"
            best = Reading(page_url, "links", len(slugs), slugs[:6], pattern.replace(r"\-", "-"))
    return best


def read_page(page: str, page_url: str) -> Reading | None:
    """The better of the two readings of one page, if either finds MIN_COMPANIES companies."""
    rows = parse_websites(page, page_url, [], None, "<footer")
    websites = Reading(page_url, "websites", len(rows), [r["name"] for r in rows[:6]]) if rows else None
    links = read_links(page, page_url)
    good = [r for r in (websites, links) if r is not None and r.count >= MIN_COMPANIES]
    return max(good, key=lambda r: r.count) if good else None


def scout(name: str, home: str, http, robots, region: str = "", known_sites: set[str] = frozenset(),
          max_pages: int = 4) -> Scouted:
    result = Scouted(name, home, region)
    home_url = home if home.startswith("http") else f"https://{home}"
    if site_of(home_url) in known_sites:
        result.status = "known"
        return result
    if not robots.allowed(home_url):
        result.status = "robots"
        return result
    try:
        response = http.get(home_url, retries=0, timeout=12)
    except httpx.HTTPError as exc:
        result.status, result.tried = "unreachable", [f"{home_url} -> {type(exc).__name__}"]
        return result
    final_home = str(response.url)
    pages = candidate_pages(final_home, response.text if response.status_code == 200 else "")
    robots_blocked = 0
    for url in pages[:max_pages + len(GUESSES)]:
        if len(result.tried) >= max_pages:
            break
        if not robots.allowed(url):
            robots_blocked += 1
            continue
        try:
            page = http.get(url, retries=0, timeout=12)
        except httpx.HTTPError as exc:
            result.tried.append(f"{url} -> {type(exc).__name__}")
            continue
        result.tried.append(f"{url} -> HTTP {page.status_code}")
        if page.status_code != 200:
            continue
        reading = read_page(page.text, str(page.url))
        if reading and (result.best is None or reading.count > result.best.count):
            result.best = reading
    result.status = "ok" if result.best else ("robots" if robots_blocked and not result.tried else "no list")
    return result
