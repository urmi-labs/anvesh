"""scout-lists: find a readable portfolio page from an investor's home page."""

import httpx
import yaml
from pathlib import Path

from anvesh.http import Http
from anvesh.scout import candidate_pages, read_links, read_page, scout

HOME = ('<a href="/about">About</a><a href="/portfolio">Portfolio</a><a href="https://other.com/portfolio">x</a>'
        '<a href="/portfolio/acme">Acme</a>')
LINKS_PAGE = "".join(f'<a href="/portfolio/co-{i}">Co {i}</a>' for i in range(20)) + '<a href="/portfolio/page">2</a>'
SITES_PAGE = "".join(f'<a href="https://co{i}.io">Co {i}</a>' for i in range(18)) + '<footer><a href="https://x.com/vc">X</a></footer>'


class AllowAll:
    def allowed(self, url):
        return "blocked" not in url


def http_for(pages):
    def handler(request):
        body = pages.get(str(request.url))
        return httpx.Response(200, text=body) if body is not None else httpx.Response(404, text="")
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_candidate_pages_home_links_then_guesses():
    pages = candidate_pages("https://vc.com/", HOME)
    assert pages[0] == "https://vc.com/portfolio"  # from the home page, one path part only
    assert "https://vc.com/companies" in pages and "https://other.com/portfolio" not in pages
    assert len([p for p in pages if p.rstrip("/") == "https://vc.com/portfolio"]) == 1  # no repeats


def test_read_links_and_websites():
    links = read_links(LINKS_PAGE, "https://vc.com/portfolio")
    assert links.count == 20 and "page" not in links.sample  # pagination is not a company
    assert links.link_pattern == r"^(?:https://vc\.com)?/portfolio/([a-z0-9][a-z0-9-]*)/?$"
    best = read_page(SITES_PAGE, "https://vc.com/companies")
    assert best.format == "websites" and best.count == 18  # footer link cut off
    assert read_page('<a href="https://a.io">A</a>', "https://vc.com/portfolio") is None  # under MIN_COMPANIES


def test_scout_finds_best_page_and_writes_entry():
    http = http_for({"https://vc.com": HOME, "https://vc.com/portfolio": LINKS_PAGE,
                     "https://vc.com/companies": SITES_PAGE})
    r = scout("Some VC", "vc.com", http, AllowAll(), "US")
    assert r.status == "ok" and r.best.format == "links" and r.best.count == 20
    entry = r.entry("2026-12-10")
    assert "  - name: some_vc" in entry and "format: links" in entry and "enabled: false" in entry
    assert yaml.safe_load("lists:\n" + entry)["lists"][0]["link_pattern"] == r.best.link_pattern


def test_scout_known_robots_and_no_list():
    http = http_for({"https://vc.com": "<p>nothing</p>"})
    assert scout("Known", "vc.com", http, AllowAll(), known_sites={"vc.com"}).status == "known"
    assert scout("Blocked", "blocked.com", http, AllowAll()).status == "robots"
    r = scout("Empty", "vc.com", http, AllowAll())
    assert r.status == "no list" and r.tried and all("HTTP 404" in t for t in r.tried)


def test_candidates_file_is_valid():
    data = yaml.safe_load((Path(__file__).parent.parent / "config" / "vc_candidates.yaml").read_text())
    assert len(data) > 150 and all({"name", "home", "region"} <= set(c) for c in data)
    homes = [c["home"] for c in data]
    assert len(homes) == len(set(homes))


def test_candidates_batches_and_regions():
    data = yaml.safe_load((Path(__file__).parent.parent / "config" / "vc_candidates.yaml").read_text())
    assert sum(1 for c in data if c.get("batch") == 2) > 100
    assert {c["region"] for c in data} <= {"IN", "US", "EU", "ME", "IL", "SEA", "CA", "AU", "APAC"}
