"""Company lists: accelerator portfolio pages -> board_queue (careers discovery)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from anvesh.company_lists import matches, parse_cards, read_lists
from anvesh.config import CompanyList, load_sources
from anvesh.http import Http
from anvesh.state import State

NOW = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
PAGE = (Path(__file__).parent / "fixtures" / "antler_portfolio_2026-12-03.html").read_text()
URL = "https://www.antler.co/portfolio"


def antler(**kw):
    return CompanyList.model_validate({
        "name": "antler", "url": URL, "card": '<article class="company_wrap"',
        "fields": {"name": "data-ph-capture-attribute-company", "website": "href", "country": "data-filter-country",
                   "year": "data-filter-year"}, **kw})


def http_with(pages, calls=None):
    def handler(request):
        if calls is not None:
            calls.append(str(request.url))
        url = str(request.url)
        if url in pages:
            return httpx.Response(pages[url][0], text=pages[url][1], headers={"content-type": "text/html"})
        return httpx.Response(404, text="")
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_parse_real_antler_cards():
    rows = parse_cards(PAGE, antler().card, antler().fields.model_dump(exclude_none=True))
    assert [(r["name"], r["country"], r["year"], r["website"]) for r in rows] == [
        ("Aignosis", "India", "2025", "https://aignosis.in/"),
        ("AlertMend.io", "Vietnam", "2025", rows[1]["website"]),
        ("Allihoop", "Sweden", "2020", "https://www.allihoop.se/"),
        ("Allspring", "US", "2022", "https://www.tryallspring.com"),
    ]
    assert rows[1]["website"].startswith("http")


def test_where_filters():
    assert matches({"year": "2025", "country": "India"}, {"year": "^20(2[4-9]|[3-9][0-9])$"})
    assert not matches({"year": "2022"}, {"year": "^20(2[4-9]|[3-9][0-9])$"})
    assert matches({"country": "India"}, {"country": "^(india|singapore)$"})  # any case


def test_read_queues_matching_companies_with_their_own_site_as_link(tmp_path):
    state = State(tmp_path)
    queue, lists = state.table("board_queue"), state.table("company_lists")
    http = http_with({"https://www.antler.co/robots.txt": (200, "User-agent: *\nAllow: /\n"), URL: (200, PAGE)})
    result = read_lists([antler(where={"year": "^20(2[4-9]|[3-9][0-9])$"})], lists, queue, http, NOW)
    assert result.read == ["antler"] and result.companies == 4 and result.matched == 2 and result.added == 2
    assert set(queue.records) == {"aignosis", "alertmend io"}  # careers.company_key
    record = queue.get("aignosis")
    assert record["website"] == "https://aignosis.in/" and record["link"] == "https://aignosis.in/"
    assert record["source"] == "antler"
    assert lists.get("antler")["matched"] == 2


def test_read_at_most_once_per_refresh_and_dry_run_reads_nothing(tmp_path):
    state = State(tmp_path)
    queue, lists = state.table("board_queue"), state.table("company_lists")
    calls = []
    http = http_with({"https://www.antler.co/robots.txt": (200, ""), URL: (200, PAGE)}, calls)
    read_lists([antler()], lists, queue, http, NOW)
    calls.clear()
    assert read_lists([antler()], lists, queue, http, NOW + timedelta(hours=5)).read == []
    assert not calls  # not due: nothing fetched
    dry = read_lists([antler()], lists, queue, http, NOW + timedelta(hours=25), read=False)
    assert dry.waiting == 1 and dry.read == [] and not calls


def test_robots_and_errors_are_reported_not_raised(tmp_path):
    state = State(tmp_path)
    blocked = http_with({"https://www.antler.co/robots.txt": (200, "User-agent: *\nDisallow: /portfolio\n")})
    r = read_lists([antler()], state.table("company_lists"), state.table("board_queue"), blocked, NOW)
    assert r.failed == ["antler: robots.txt disallows"] and r.read == []
    down = http_with({"https://www.antler.co/robots.txt": (200, ""), URL: (503, "")})
    r = read_lists([antler()], state.table("company_lists"), state.table("board_queue"), down, NOW)
    assert r.failed == ["antler: HTTP 503"]


def test_where_must_name_a_field():
    with pytest.raises(ValueError, match="where.stage"):
        antler(where={"stage": "seed"})


def test_example_config_has_antler():
    example = Path(__file__).parent.parent / "config" / "sources.example.yaml"
    tmp = example.parent / "sources.yaml"
    try:
        tmp.write_text(example.read_text())
        assert [c.name for c in load_sources(example.parent).company_lists] == ["antler", "elevation", "prime_vp", "cncf_landscape", "sparklabs", "accel", "z47", "kalaari", "stellaris", "speedrun", "south_park_commons", "index_ventures", "khosla", "felicis"]
    finally:
        tmp.unlink()


def test_summary_line_mentions_lists():
    from anvesh.company_lists import ListsResult
    from anvesh.pipeline import summary_line
    import inspect
    assert "lists:" in inspect.getsource(summary_line)
    assert ListsResult(read=["antler"], companies=1075, matched=588, added=588).matched == 588


# ---- formats next_data and links, and first:<attr> (shapes from the real pages read 2026-12-03) ----
from anvesh.company_lists import name_from_slug, parse_page  # noqa: E402

PRIME = ('<html><script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"pageData":'
         '{"CompanyPageData":{"data":[{"attributes":{"Name":"Wheelseye","CompanyWebsite":"https://wheelseye.com/",'
         '"PageMeta":{"Slug":"wheelseye"}}},{"attributes":{"Name":"MyGate","CompanyWebsite":"https://mygate.com/",'
         '"PageMeta":{"Slug":"mygate"}}},{"attributes":{"Name":"","CompanyWebsite":"https://x.example/"}}]}}}}}'
         '</script></html>')
ELEVATION = ('<html><script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"data":{"page":'
             '{"slices":[{},{"portfolios":[{"title":"Acko","slug":"acko","stageType":{"title":"Seed"},"links":[{'
             '"cta_link":[{"text":"Visit Acko website","url":"https://www.acko.com/"}]}]},{"title":"Adopt AI",'
             '"slug":"adopt-ai","stageType":{"title":"Series A"},"links":[]}]}]}}}}}</script></html>')
LINKS = ('<a href="/company/z47-vc">Z47</a><a href="/portfolio/razorpay">Harshil Mathur Razorpay</a>'
         '<a href="https://www.z47.com/portfolio/the-whole-truth/">x</a><a href="/portfolio/razorpay">again</a>'
         '<a href="/portfolio/100ms">100ms</a><a href="/portfolio/all">All</a><a href="/blog/portfolio/news">b</a>')
SPARK = ('<article class="relative flex h-full flex-col rounded-xl border"><img alt="Bitsensing" src="/p.png"/>'
         '<h2><a href="/portfolio/bitsensing">Bitsensing</a></h2><a href="http://bitsensing.com" target="_blank">Site</a>'
         '</article><article class="relative flex h-full flex-col rounded-xl border"><img alt="VECTARA"/>'
         '<a href="https://vectara.com/">Site</a></article>')


def cl(**kw):
    return CompanyList.model_validate({"name": "x", "url": "https://x.example/p", **kw})


def test_next_data_lists():
    prime = cl(format="next_data", items="props.pageProps.pageData.CompanyPageData.data",
               fields={"name": "attributes.Name", "website": "attributes.CompanyWebsite",
                       "slug": "attributes.PageMeta.Slug"})
    assert [(r["name"], r["website"], r["slug"]) for r in parse_page(prime, PRIME)][:2] == [
        ("Wheelseye", "https://wheelseye.com/", "wheelseye"), ("MyGate", "https://mygate.com/", "mygate")]
    elevation = cl(format="next_data", items="props.pageProps.data.page.slices.1.portfolios",
                   fields={"name": "title", "website": "links.0.cta_link.0.url", "slug": "slug"})
    assert [(r["name"], r["website"]) for r in parse_page(elevation, ELEVATION)] == [
        ("Acko", "https://www.acko.com/"), ("Adopt AI", "")]  # no link: queued by name, no website


def test_links_list_slugs_become_names():
    z47 = cl(format="links", link_pattern=r"^(?:https://www\.z47\.com)?/portfolio/([a-z0-9][a-z0-9-]*)/?$",
             skip=["all"])
    assert [(r["name"], r["slug"]) for r in parse_page(z47, LINKS)] == [
        ("Razorpay", "razorpay"), ("The Whole Truth", "the-whole-truth"), ("100ms", "100ms")]
    assert name_from_slug("ace2three") == "Ace2three"


def test_cards_first_attr():
    spark = cl(card='<article class="relative flex h-full flex-col rounded-xl', fields={"name": "first:alt",
                                                                                          "website": "href"})
    assert [(r["name"], r["website"]) for r in parse_page(spark, SPARK)] == [
        ("Bitsensing", "http://bitsensing.com"), ("VECTARA", "https://vectara.com/")]


def test_links_companies_without_website_are_queued_by_slug(tmp_path):
    state = State(tmp_path)
    lst = cl(name="z47", url="https://www.z47.com/portfolio", format="links",
             link_pattern=r"^(?:https://www\.z47\.com)?/portfolio/([a-z0-9][a-z0-9-]*)/?$", skip=["all"])
    http = http_with({"https://www.z47.com/robots.txt": (200, ""), "https://www.z47.com/portfolio": (200, LINKS)})
    r = read_lists([lst], state.table("company_lists"), state.table("board_queue"), http, NOW)
    assert r.matched == 3 and r.added == 3
    rec = state.table("board_queue").get("the whole truth")
    assert rec["slug"] == "the-whole-truth" and rec["website"] == "" and rec["link"] == ""


def test_empty_parse_is_a_failure_not_silence(tmp_path):
    state = State(tmp_path)
    http = http_with({"https://www.antler.co/robots.txt": (200, ""), URL: (200, "<html>redesigned</html>")})
    r = read_lists([antler()], state.table("company_lists"), state.table("board_queue"), http, NOW)
    assert r.failed == ["antler: no companies found (page layout changed?)"]


def test_format_needs_its_settings():
    with pytest.raises(ValueError, match="link_pattern"):
        cl(format="links")
    with pytest.raises(ValueError, match="exactly one group"):
        cl(format="links", link_pattern="/portfolio/[a-z]+")
    with pytest.raises(ValueError, match="items"):
        cl(format="next_data", fields={"name": "title"})
    with pytest.raises(ValueError, match="card"):
        cl(fields={"name": "first:alt"})


def test_example_entries_parse_the_fixtures_shapes():
    """The example's patterns, applied to the test pages above."""
    example = Path(__file__).parent.parent / "config" / "sources.example.yaml"
    tmp = example.parent / "sources.yaml"
    try:
        tmp.write_text(example.read_text())
        by = {c.name: c for c in load_sources(example.parent).company_lists}
    finally:
        tmp.unlink()
    assert [r["name"] for r in parse_page(by["prime_vp"], PRIME)][:2] == ["Wheelseye", "MyGate"]
    assert [r["name"] for r in parse_page(by["elevation"], ELEVATION)] == ["Acko", "Adopt AI"]
    assert [r["name"] for r in parse_page(by["sparklabs"], SPARK)] == ["Bitsensing", "VECTARA"]
    assert [r["slug"] for r in parse_page(by["z47"], LINKS)] == ["razorpay", "the-whole-truth", "100ms", "all"]


def test_card_names_that_are_ids_become_readable():
    from anvesh.company_lists import parse_cards
    page = '<div class="c"><div id="convin-ai"></div><a href="https://convin.ai/">x</a>' \
           '<div class="c"><div id="agrim"></div><a href="https://agrim.app/">y</a>'
    rows = parse_cards(page, 'class="c"', {"name": "first:id", "website": "href"})
    assert [r["name"] for r in rows] == ["Convin Ai", "agrim"]  # one-word ids stay as they are


SEEDCAMP = """<div class="container filters__body mt--em">
		<div class="company__item mix ai security">
	<a href="http://sablefell.com" target="_blank" class="noline company__item__link">
		Link to Sablefell&#039;s website	</a>
	<span class="company__item__name heading-semimedium">
			Sablefell
			<i class="fa-light fa-arrow-up-right-from-square"></i>
	</span>
	<h6 class="company__item__year heading-xsml case-upper font-bold mb--none">2026</h6>
</div>
		<div class="company__item mix fintech">
	<a href="http://mybuilder.com" target="_blank" class="noline company__item__link">Link to MyBuilder&#039;s website</a>
	<span class="company__item__name heading-semimedium">My Builder &amp; Co</span>
	<h6 class="company__item__year heading-xsml">2007</h6>
</div>"""


def test_cards_text_fields_seedcamp():
    rows = parse_cards(SEEDCAMP, '<div class="company__item mix',
                       {"name": "text:company__item__name", "website": "href", "year": "text:company__item__year"})
    assert rows == [{"name": "Sablefell", "website": "http://sablefell.com", "year": "2026"},
                    {"name": "My Builder & Co", "website": "http://mybuilder.com", "year": "2007"}]
    assert parse_cards(SEEDCAMP, '<div class="company__item mix', {"name": "text:company__item"})[0]["name"] == ""


def test_websites_format():
    from anvesh.company_lists import parse_websites
    page = ('<nav><a href="https://www.unusual.vc/about">About</a><a href="https://linkedin.com/company/x">in</a></nav>'
            '<section id="portfolio">'
            '<a href="http://airops.com" class="x">Visit website</a>'
            '<a href="https://www.altoira.com/">  <b>Alto</b> </a>'
            '<a href="https://www.altoira.com/team">Alto again</a>'
            '<a href="https://techcrunch.com/2025/a">Press</a>'
            '<a href="https://snyk.io"><img alt="Snyk"></a>'
            '<a href="https://blog.unusual.vc/post">Blog</a>'
            '</section><footer><a href="https://twitter.com/unusual">X</a><a href="https://sponsor.com">S</a></footer>')
    rows = parse_websites(page, "https://www.unusual.vc/portfolio", ["snyk.io"], start='<section id="portfolio"',
                          end="<footer")
    assert rows == [{"name": "Airops", "website": "https://airops.com", "slug": ""},
                    {"name": "Alto", "website": "https://altoira.com", "slug": ""}]
    everything = parse_websites(page, "https://www.unusual.vc/portfolio", [])
    assert [r["website"] for r in everything] == ["https://airops.com", "https://altoira.com", "https://snyk.io",
                                                  "https://sponsor.com"]


def test_websites_link_text_arrows_and_domains():
    """Amplify (2026-12-10): link text is the domain plus an arrow ("achira.ai →"); a newsletter link to mailchi.mp."""
    from anvesh.company_lists import parse_websites
    page = ('<a href="https://achira.ai">achira.ai →</a>'
            '<a href="https://www.allium.so/">www.allium.so ↗</a>'
            '<a href="https://abacus.ai">» Abacus</a>'
            '<a href="https://acme.dev">Acme (YC)</a>'
            '<a href="https://mailchi.mp/amplify/news">Read Now</a>')
    rows = parse_websites(page, "https://www.amplifypartners.com/portfolio/company", [])
    assert [(r["name"], r["website"]) for r in rows] == [
        ("Achira", "https://achira.ai"), ("Allium", "https://allium.so"), ("Abacus", "https://abacus.ai"),
        ("Acme (YC)", "https://acme.dev")]


def test_websites_new_tab_notes_and_domain_text():
    """Felicis (2026-12-10): "vark.io/ (opens in new tab)"; real names keep their dots ("Cal.com Inc" stays)."""
    from anvesh.company_lists import parse_websites
    page = ('<a href="https://vark.io/">vark.io/ <span>(opens in new tab)</span></a>'
            '<a href="https://adaptive.build">Adaptive <span class="sr">Opens in a new window</span></a>'
            '<a href="https://cal.com">Cal.com Inc</a>')
    rows = parse_websites(page, "https://www.felicis.com/portfolio", [])
    assert [r["name"] for r in rows] == ["Vark", "Adaptive", "Cal.com Inc"]


def test_websites_placeholder_link_text_named_from_domain():
    """Ankur Capital / Lumikai (2026-12-10): every card link reads "Text Link" or "Know More"."""
    from anvesh.company_lists import parse_websites
    page = '<a href="https://www.agnext.com">Text Link</a><a href="https://supercell.com/">Know More</a>'
    assert [r["name"] for r in parse_websites(page, "https://www.ankurcapital.com/portfolio", [])] == [
        "Agnext", "Supercell"]


def test_websites_blog_text_and_google_forms():
    """Rainmatter's Zerodha card reads "Blog"; First Cheque links a Google Form (2026-12-10)."""
    from anvesh.company_lists import parse_websites
    page = '<a href="https://zerodha.com">Blog</a><a href="https://forms.gle/abc">Forms</a>'
    assert [r["name"] for r in parse_websites(page, "https://rainmatter.com/portfolio/", [])] == ["Zerodha"]


def test_websites_visit_prefix():
    """Lerer Hippeau "Visit Zipline", LetsVenture "Visit Company Website", Spark "Visit the Website" (2026-12-10)."""
    from anvesh.company_lists import parse_websites
    page = ('<a href="https://zipline.com">Visit Zipline</a><a href="https://agnext.com">Visit Company Website</a>'
            '<a href="https://www.koo.in">Visit the Website</a>')
    assert [r["name"] for r in parse_websites(page, "https://vc.com/portfolio", [])] == ["Zipline", "Agnext", "Koo"]


def test_clean_name_cuts_what_lists_glue_on():
    """2026-12-15: list labels and taglines in names broke slug guessing ("Brysk Fund 2 Acquired Exited")."""
    from anvesh.company_lists import clean_name

    assert clean_name("Brysk Fund 2 Acquired Exited", "https://brysk.com") == "Brysk"
    assert clean_name("Kalam Labs Fund 2 Acquired Exited", "https://kalamlabs.in") == "Kalam Labs"
    assert clean_name("Fueled (Acquired by OpenSend", "https://fueled.io") == "Fueled"
    assert clean_name("FleetX Fund 2 Acquired Exited Closed", "https://fleetx.io") == "FleetX"
    assert clean_name("Youappi # Ad # Asia M&A", "https://youappi.com") == "Youappi"
    assert clean_name("ライフロボティクス # Robotics # Japan M&A", "https://liferobotics.jp") == "Liferobotics"
    assert clean_name("タイミー # HR Tech # Japan IPO", "https://timee.co.jp") == "Timee"
    assert clean_name("Payroll API for LatAm", "https://palenca.com") == "Palenca"  # a tagline
    assert clean_name("The Chain Museum # Media # Japan", "https://t-c-m.jp") == "The Chain Museum"
    assert clean_name("Acquired by HP Enterprise", "https://pachyderm.com") == "Pachyderm"
    for real in ("Sova Health", "Outbound Aerospace", "Asendia AI", "Agape Health Tech", "Foreword Fund",
                 "Bloom Institute of Technology", "Razorpay Software Private Limited"):
        site = "https://" + real.split()[0].lower() + ".com"
        assert clean_name(real, site) == real  # nothing cut off is list junk: the name stays whole
    assert clean_name("eBay for Mobile Apps", "https://apptopia.com") == "Apptopia"  # a tagline: name from domain
    assert clean_name("Phyllo", "https://www.getphyllo.com") == "Phyllo"  # already clean
    assert clean_name("Square", "https://block.xyz") == "Square"  # one or two words: a brand on another domain
    assert clean_name("Physics Wallah Private Limited", "https://pw.live") == "Physics Wallah Private Limited"
    assert clean_name("Lupa", "") == "Lupa"


CNCF_URL = "https://landscape.cncf.io/data/full.json"
CNCF = {"items": [], "crunchbase_data": {
    "https://www.crunchbase.com/organization/kubeops": {
        "name": "KubeOps Labs", "homepage_url": "https://kubeops.dev", "country": "India", "num_employees_max": 50,
        "company_type": "for_profit", "description": "Kubernetes upgrade automation for platform teams."},
    "https://www.crunchbase.com/organization/bigcloud": {
        "name": "BigCloud", "homepage_url": "https://bigcloud.com", "country": "United States",
        "num_employees_max": 10000, "company_type": "for_profit", "description": "Clouds."},
    "https://www.crunchbase.com/organization/openfoo": {
        "name": "OpenFoo Foundation", "homepage_url": "https://openfoo.org", "num_employees_max": 50,
        "company_type": "non_profit", "description": "A foundation."},
    "https://www.crunchbase.com/organization/tiny": {
        "name": "Tiny Infra", "homepage_url": "https://tinyinfra.io", "num_employees_max": None,
        "company_type": "for_profit"}}}


def cncf(**kw):
    return CompanyList.model_validate({
        "name": "cncf_landscape", "url": CNCF_URL, "format": "json", "items": "crunchbase_data", "announce": False,
        "fields": {"name": "name", "website": "homepage_url", "country": "country", "size": "num_employees_max",
                   "kind": "company_type", "about": "description"},
        "where": {"kind": "^for_profit$", "size": "^(|5|10|50|100|250|500)$"}, **kw})


def test_cncf_landscape_json_startups_only_with_descriptions(tmp_path):
    """2026-12-15: CNCF Landscape data/full.json, crunchbase_data is an object keyed by Crunchbase link."""
    import json

    state = State(tmp_path)
    queue, lists = state.table("board_queue"), state.table("company_lists")
    http = http_with({"https://landscape.cncf.io/robots.txt": (404, ""), CNCF_URL: (200, json.dumps(CNCF))})
    result = read_lists([cncf()], lists, queue, http, NOW)
    assert result.companies == 4 and result.matched == 2  # big corporate and foundation left out; unknown size kept
    assert set(queue.records) == {"kubeops labs", "tiny infra"}
    kube = queue.get("kubeops labs")
    assert kube["website"] == "https://kubeops.dev" and kube["about"].startswith("Kubernetes upgrade automation")
    assert "about" not in queue.get("tiny infra") and result.new_signals == []  # announce off: no stories


def test_json_format_needs_items_and_bad_json_fails(tmp_path):
    with pytest.raises(ValueError, match="format json needs"):
        CompanyList.model_validate({"name": "x", "url": CNCF_URL, "format": "json", "fields": {"name": "name"}})
    state = State(tmp_path)
    http = http_with({"https://landscape.cncf.io/robots.txt": (404, ""), CNCF_URL: (200, "<html>oops</html>")})
    result = read_lists([cncf()], state.table("company_lists"), state.table("board_queue"), http, NOW)
    assert result.failed == ["cncf_landscape: not JSON"]
