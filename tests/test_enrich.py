"""Company enrichment E1: website, emails found on the company's own pages, LinkedIn search links.
HARD RULE: no email is ever shown without how it was found."""

import re
from datetime import UTC, datetime, timedelta

import httpx

from anvesh.config import DigestSettings, EnrichSettings
from anvesh.dedupe import Story, story_key
from anvesh.digest import build_messages, contact_line
from anvesh.enrich import (RECORD_VERSION, EMAIL, GUESSED_LABEL, Contact, Email, email_label, emails_in, enrich_stories,
                           find_website, linkedin_links, mentions_topic, Robots, topic_words)
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import State

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
HOME = """<html><head><title>Lupa Labs — robots that sort parcels</title></head><body>
<p>Warehouse robotics for parcel sorting.</p>
<a href="mailto:hello@lupalabs.ai">Say hi</a> <a href="mailto:press@othermail.com">press</a>
<img src="logo@2x.png"> Contact: privacy@lupalabs.ai</body></html>"""
CAREERS = """<html><head><title>Careers | Lupa Labs</title></head><body>Write to careers@lupalabs.ai or
founders@lupalabs.ai. <a href="/cdn-cgi/l/email-protection#4a2b">[email&#160;protected]</a></body></html>"""
PARKED = "<html><head><title>lupalabs.com is for sale | HugeDomains</title></head></html>"
ROBOTS = "User-agent: *\nDisallow: /team\n"


def http_with(pages: dict, calls: list | None = None):
    """pages: URL -> (status, body). Unknown hosts raise ConnectError (domain does not exist)."""

    def handler(request):
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        if url in pages:
            status, body = pages[url]
            return httpx.Response(status, text=body, headers={"content-type": "text/html"})
        if request.url.host in {urlhost(u) for u in pages}:
            return httpx.Response(404, text="nope", headers={"content-type": "text/html"})
        raise httpx.ConnectError("no such host")

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="anvesh-test",
                sleep=lambda s: None)


def urlhost(url):
    return httpx.URL(url).host


SITE = {
    "https://lupalabs.com/robots.txt": (200, ""),
    "https://lupalabs.com/": (200, PARKED),
    "https://lupalabs.ai/robots.txt": (200, ROBOTS),
    "https://lupalabs.ai/": (200, HOME),
    "https://lupalabs.ai/careers": (200, CAREERS),
    "https://lupalabs.ai/team": (200, "<html>founders: anna@lupalabs.ai</html>"),  # robots says no
}


def story(title="Lupa Labs raises $4M seed for parcel-sorting robots", website=""):
    signal = Signal(source="techcrunch", title=title, link="https://n.example/lupa", publisher="tc",
                    published=None, region="US", website=website)
    return Story(signal, ["techcrunch"], signals=[signal])


def test_emails_only_at_the_company_domain_best_first():
    assert emails_in(HOME + CAREERS, "lupalabs.ai") == ["founders@lupalabs.ai", "careers@lupalabs.ai",
                                                        "hello@lupalabs.ai"]  # privacy@, other domains, images out


def test_protected_addresses_are_not_decoded():
    assert emails_in('<a href="/cdn-cgi/l/email-protection#4a2b">[email&#160;protected]</a>', "lupalabs.ai") == []


def test_guessed_website_must_name_the_company_and_not_be_parked():
    http = http_with(SITE)
    topics = topic_words("Lupa Labs raises $4M seed for parcel-sorting robots", "Lupa Labs")
    assert topics == {"parcel-sorting", "robots"}
    url, how, _ = find_website("Lupa Labs", "", http, Robots(http), ["com", "ai"], topics)
    assert (url, how) == ("https://lupalabs.ai/", "matched by name")  # .com is parked
    assert find_website("Trella", "", http, Robots(http), ["com", "ai"], {"trucks"}) is None  # no such domains


def test_guess_needs_a_topic_word_on_the_page():
    """Same name, different company: the name in the title is not enough."""
    http = http_with(SITE)
    assert find_website("Lupa Labs", "", http, Robots(http), ["ai"], {"rockets", "reusable"}) is None
    assert find_website("Lupa Labs", "", http, Robots(http), ["ai"], set()) is None  # no topics: no guess
    assert mentions_topic("<p>We sort parcels with robot arms</p>", {"robots"}) == "robots"  # plural / singular
    news = "Chowdeck raises $21m Series B to expand quick commerce beyond West Africa"
    assert topic_words(news, "Chowdeck") == {"commerce", "quick"}  # 'beyond', 'west' say nothing


def test_json_escaped_addresses_are_read_cleanly():
    page = '<script>{"text":"Mail \\u003ehello@chowdeck.com\\u003c/a\\u003e"}</script>'
    assert emails_in(page, "chowdeck.com") == ["hello@chowdeck.com"]


def test_enrich_reads_allowed_pages_and_labels_every_email(tmp_path):
    calls = []
    http = http_with(SITE, calls)
    cache = State(tmp_path).table("company_info")
    settings = EnrichSettings(tlds=["com", "ai"], paths=["/contact", "/team", "/careers"])
    s = story()
    contacts = enrich_stories([s], {}, http, settings, cache, NOW)
    contact = contacts[story_key(s)]
    assert contact.website == "https://lupalabs.ai/" and contact.website_how == "matched by name"
    assert [(e.address, e.where) for e in contact.emails] == [
        ("founders@lupalabs.ai", "https://lupalabs.ai/careers"), ("careers@lupalabs.ai", "https://lupalabs.ai/careers")]
    assert "https://lupalabs.ai/team" not in calls  # robots.txt disallows /team
    line = contact_line(contact)
    assert "✉️ founders@lupalabs.ai (found on lupalabs.ai/careers)" in line
    assert "(matched by name)" in line and "LinkedIn: " in line
    # cached: the next run makes no requests for this company
    calls.clear()
    again = enrich_stories([s], {}, http, settings, cache, NOW + timedelta(days=1))
    assert calls == [] and again[story_key(s)].emails == contact.emails


def test_given_website_is_used_and_per_run_cap():
    http = http_with(SITE)
    settings = EnrichSettings(per_run=1, paths=["/careers"])
    first, second = story(website="lupalabs.ai"), story("Sooner raises $20M", website="")
    second.signal = Signal(source="x", title="Sooner raises $20M", link="https://n.example/sooner", publisher="x",
                           published=None, region="US")
    contacts = enrich_stories([first, second], {}, http, settings, None, NOW)
    assert contacts[story_key(first)].website_how == "from techcrunch"
    assert contacts[story_key(second)].website == "" and contacts[story_key(second)].linkedin  # over the cap


def test_linkedin_links_are_search_urls():
    # 2026-12-03: LinkedIn's people search for '"Bionomic" founder OR CEO' returned unrelated founders near the user;
    # Google on site:linkedin.com/in with the company in quotes only returns profiles that name the company
    [(c_label, c_url), (label, url)] = linkedin_links("Lupa Labs", {"founder": "(founder OR CEO)"})
    assert (c_label, c_url) == ("company", "https://www.linkedin.com/search/results/companies/?keywords=Lupa%20Labs")
    assert label == "founder"
    assert url == ("https://www.google.com/search?q=site%3Alinkedin.com/in%20%22Lupa%20Labs%22%20"
                   "%28founder%20OR%20CEO%29")
    old = linkedin_links("Lupa Labs", {"founder": "founder OR CEO"}, how="linkedin")[1][1]
    assert old == "https://www.linkedin.com/search/results/people/?keywords=%22Lupa%20Labs%22%20founder%20OR%20CEO"


def test_every_label_kind():
    assert email_label(Email("a@x.ai", "found", "https://www.x.ai/contact/")) == "found on x.ai/contact"
    assert email_label(Email("a@x.ai", "verified", "Hunter")) == "verified by Hunter"
    assert email_label(Email("a@x.ai", "guessed")) == GUESSED_LABEL == "⚠️ guessed, not verified"


LABELLED = re.compile(r"\((found on [^)]+|verified by [^)]+|⚠️ guessed, not verified)\)")


def test_hard_rule_no_email_in_a_message_without_its_label():
    """Build a real digest with every kind of email; each address must be followed by its label."""
    s = story()
    contact = Contact("Lupa Labs", website="https://lupalabs.ai", website_how="from yc_hiring", emails=[
        Email("founders@lupalabs.ai", "found", "https://lupalabs.ai/careers"),
        Email("anna@lupalabs.ai", "verified", "Hunter"),
        Email("ravi@lupalabs.ai", "guessed")])
    from anvesh.people import Person
    contact.people = [Person("Asha Rao", "co-founder & CEO", "https://inc42.com/x"),
                      Person("Vikram Shah", "CTO", "https://inc42.com/x")]
    contact.person_emails = {"Asha Rao": Email("asha@lupalabs.ai", "guessed"),
                             "Vikram Shah": Email("vikram@lupalabs.ai", "found", "https://lupalabs.ai/team")}
    messages, _ = build_messages([s], {"new": 1, "stories": 1, "fetched": 1, "sources": 1}, DigestSettings(layout="compact"),
                                 contacts={story_key(s): contact})
    text = "\n".join(m.text for m in messages)
    addresses = EMAIL.findall(text)
    assert sorted(addresses) == ["anna@lupalabs.ai", "asha@lupalabs.ai", "founders@lupalabs.ai",
                                 "ravi@lupalabs.ai", "vikram@lupalabs.ai"]
    assert "asha@lupalabs.ai (⚠️ guessed, not verified)" in text
    for match in EMAIL.finditer(text):  # every occurrence, in the contact line and the people line
        after = text[match.end():]
        assert LABELLED.match(after.lstrip()), f"{match.group()} shown without its label"


ARTICLE = """<html><body><h1>Lupa Labs raises $4M</h1><p>The startup, founded by Asha Rao and Vikram Shah, builds
parcel-sorting robots.</p><p>"We will hire," said Asha Rao, co-founder and CEO.</p>
<script>var x = "CTO Fake Person";</script></body></html>"""


def test_people_from_the_article_and_people_line(tmp_path):
    from anvesh.digest import people_line

    pages = {**SITE, "https://inc42.com/robots.txt": (200, ""), "https://inc42.com/buzz/lupa": (200, ARTICLE)}
    calls = []
    http = http_with(pages, calls)
    s = story()
    gnews = Signal(source="gnews", title="Lupa Labs raises $4M", link="https://news.google.com/rss/articles/x",
                   publisher="g", published=None, region="US")
    direct = Signal(source="inc42", title="Lupa Labs raises $4M seed", link="https://inc42.com/buzz/lupa",
                    publisher="inc42", published=None, region="IN")
    s.signals = [gnews, direct, s.signal]
    contact = enrich_stories([s], {}, http, EnrichSettings(tlds=["ai"], paths=[]), None, NOW)[story_key(s)]
    assert [(p.name, p.title, p.found_on) for p in contact.people] == [
        ("Asha Rao", "co-founder & CEO", "https://inc42.com/buzz/lupa"),  # "said Asha Rao, co-founder and CEO"
        ("Vikram Shah", "co-founder", "https://inc42.com/buzz/lupa")]
    assert not any("news.google.com" in c for c in calls)  # Google News redirect links are not read
    line = people_line(contact)
    assert line.startswith('  ↳ 👤 <a href="https://www.google.com/search?q=site%3Alinkedin.com/in%20%22Asha%20Rao%22'
                           '%20%22Lupa%20Labs%22">Asha Rao</a> co-founder &amp; CEO')
    assert line.endswith("(named on inc42.com)")


def test_old_records_are_looked_up_again(tmp_path):
    cache = State(tmp_path).table("company_info")
    cache.upsert("lupa labs", {"name": "Lupa Labs", "website": "https://lupalabs.ai/", "emails": [],
                               "checked": "2026-12-02T10:00:00Z"}, now=NOW)  # E1 record: no "v"
    calls = []
    enrich_stories([story()], {}, http_with(SITE, calls), EnrichSettings(tlds=["ai"], paths=[]), cache, NOW)
    assert calls and cache.get("lupa labs")["v"] == RECORD_VERSION


def test_people_get_guesses_only_for_mail_domains(tmp_path):
    """End to end: article names the founders, site has a first.last address, DoH says the domain has MX."""
    team = "<html><title>Team | Lupa Labs</title><p>Write to vikram.shah@lupalabs.ai</p></html>"
    pages = {**SITE, "https://inc42.com/robots.txt": (200, ""), "https://inc42.com/buzz/lupa": (200, ARTICLE),
             "https://lupalabs.ai/about": (200, team)}

    def handler(request):
        if request.url.host == "cloudflare-dns.com":
            return httpx.Response(200, json={"Status": 0, "Answer": [{"type": 15, "data": "1 mx.lupalabs.ai."}]})
        url = str(request.url)
        if url in pages:
            return httpx.Response(pages[url][0], text=pages[url][1], headers={"content-type": "text/html"})
        if request.url.host in {urlhost(u) for u in pages}:
            return httpx.Response(404, text="", headers={"content-type": "text/html"})
        raise httpx.ConnectError("no such host")

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    s = story()
    direct = Signal(source="inc42", title="Lupa Labs raises $4M seed", link="https://inc42.com/buzz/lupa",
                    publisher="inc42", published=None, region="IN")
    s.signals = [direct, s.signal]
    contact = enrich_stories([s], {}, http, EnrichSettings(tlds=["ai"], paths=["/about"]), None, NOW)[story_key(s)]
    assert contact.person_emails["Vikram Shah"] == Email("vikram.shah@lupalabs.ai", "found", "https://lupalabs.ai/about")
    assert contact.person_emails["Asha Rao"] == Email("asha.rao@lupalabs.ai", "guessed")  # learned first.last
    from anvesh.digest import people_line
    assert "asha.rao@lupalabs.ai (⚠️ guessed, not verified)" in people_line(contact)
    off = enrich_stories([s], {}, http, EnrichSettings(tlds=["ai"], paths=["/about"], guess_emails=False), None, NOW)
    assert "Asha Rao" not in off[story_key(s)].person_emails  # guesses off; found ones stay
    assert "Vikram Shah" in off[story_key(s)].person_emails


def test_website_linked_from_the_article():
    from anvesh.enrich import linked_website
    page = """<a href="https://latamlist.com/tag/ai">AI</a> <a href="https://www.linkedin.com/company/avra">LI</a>
    <a href="https://twitter.com/avra">X</a> <a href="https://www.avra.ai/?utm=x">Avra</a>"""
    assert linked_website(page, "Avra", "https://latamlist.com/avra-raises") == "https://www.avra.ai/"
    assert linked_website('<a href="https://getavra.com/">site</a>', "Avra", "https://x.com/a") == "https://getavra.com/"
    assert linked_website('<a href="https://avraham.com/">x</a>', "Avra", "https://latamlist.com/a") is None
    assert linked_website('<a href="https://latamlist.com/avra">x</a>', "Avra", "https://latamlist.com/a") is None


def test_no_name_guessing_by_default():
    """2026-12-02: avra.com (coal trader) and stilo.com (XML software) were not the funded startups."""
    calls = []
    http = http_with(SITE, calls)
    contacts = enrich_stories([story()], {}, http, EnrichSettings(), None, NOW)
    assert not any("lupalabs.ai" in c or "lupalabs.com" in c for c in calls)
    assert contacts[story_key(story())].website == ""


def test_article_link_gives_the_website_and_founder_guesses(tmp_path):
    article = ARTICLE.replace("builds\nparcel-sorting robots.", 'builds <a href="https://lupalabs.ai/">parcel-sorting robots</a>.')
    pages = {**SITE, "https://inc42.com/robots.txt": (200, ""), "https://inc42.com/buzz/lupa": (200, article)}

    def handler(request):
        if request.url.host == "cloudflare-dns.com":
            return httpx.Response(200, json={"Status": 0, "Answer": [{"type": 15, "data": "1 mx."}]})
        url = str(request.url)
        if url in pages:
            return httpx.Response(pages[url][0], text=pages[url][1], headers={"content-type": "text/html"})
        if request.url.host in {urlhost(u) for u in pages}:
            return httpx.Response(404, text="", headers={"content-type": "text/html"})
        raise httpx.ConnectError("no such host")

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    s = story()
    s.signals = [Signal(source="inc42", title="Lupa Labs raises $4M seed", link="https://inc42.com/buzz/lupa",
                        publisher="inc42", published=None, region="IN"), s.signal]
    contact = enrich_stories([s], {}, http, EnrichSettings(paths=["/careers"]), None, NOW)[story_key(s)]
    assert (contact.website, contact.website_how) == ("https://lupalabs.ai/", "linked from inc42.com")
    assert contact.person_emails["Asha Rao"].how == "guessed"


def test_yc_page_founders_with_their_listed_linkedin(tmp_path):
    """yc_hiring story: the link is the YC page; founders come from its data, never the menu ("Matching Resources")."""
    from pathlib import Path

    from anvesh.digest import people_line
    yc = "https://www.ycombinator.com/companies/tinfoil"
    page = (Path(__file__).parent / "fixtures" / "yc_company_page_2026-12-03.html").read_text()
    http = http_with({"https://www.ycombinator.com/robots.txt": (200, "User-Agent: *\nAllow: /\n"), yc: (200, page),
                      "https://tinfoil.sh/robots.txt": (200, ""), "https://tinfoil.sh/": (200, "<title>Tinfoil</title>")})
    signal = Signal(source="yc_hiring", title="Tinfoil (YC Spring 2025): Encrypted AI with verifiable privacy",
                    link=yc, publisher="Y Combinator", published=None, region="GLOBAL", company="Tinfoil",
                    website="https://tinfoil.sh/")
    s = Story(signal, ["yc_hiring"], signals=[signal])
    cache = State(tmp_path).table("company_info")
    contact = enrich_stories([s], {}, http, EnrichSettings(paths=[], guess_emails=False), cache, NOW)[story_key(s)]
    assert [(p.name, p.title) for p in contact.people] == [("Tanya Verma", "founder & CEO"), ("Jules Drean", "co-founder & CTO")]
    line = people_line(contact)
    assert "Matching" not in line
    assert 'href="https://www.linkedin.com/in/tanya-verma-130a23124/"' in line  # exact profile, as the page listed it
    assert "%22Jules%20Drean%22%20%22Tinfoil%22" in line  # none listed -> Google search on LinkedIn profiles
    assert cache.get("tinfoil")["people"][0]["linkedin"] == "https://www.linkedin.com/in/tanya-verma-130a23124/"


def test_job_contacts_once_per_company_from_the_queue(tmp_path):
    """A watched board's job: website + YC page come from board_queue; two jobs at one company = one contact block."""
    from pathlib import Path

    from anvesh.digest import build_messages
    from anvesh.enrich import enrich_jobs
    yc = "https://www.ycombinator.com/companies/tinfoil"
    page = (Path(__file__).parent / "fixtures" / "yc_company_page_2026-12-03.html").read_text()
    http = http_with({"https://www.ycombinator.com/robots.txt": (200, ""), yc: (200, page),
                      "https://tinfoil.sh/robots.txt": (200, ""),
                      "https://tinfoil.sh/": (200, "<title>Tinfoil</title><a href='mailto:work@tinfoil.sh'>jobs</a>")})
    state = State(tmp_path)
    queue = state.table("board_queue")
    queue.upsert("tinfoil", {"name": "Tinfoil", "website": "https://tinfoil.sh/", "source": "yc_hiring", "link": yc},
                 now=NOW)
    def job(title, link, company="Tinfoil"):
        return Signal("board:ashby:tinfoil", title, link, "Ashby", None, "REMOTE", kind="job", company=company)
    jobs = [job("Platform Engineer", "https://jobs.ashbyhq.com/tinfoil/1"),
            job("SRE", "https://jobs.ashbyhq.com/tinfoil/2"),
            job("DevOps Engineer", "https://jobs.ashbyhq.com/nobody/1", company="Nobody Labs")]
    settings = EnrichSettings(paths=[], guess_emails=False)
    contacts = enrich_jobs(jobs, http, settings, state.table("company_info"), queue, NOW)
    assert set(contacts) == {"https://jobs.ashbyhq.com/tinfoil/1", "https://jobs.ashbyhq.com/nobody/1"}
    tinfoil = contacts["https://jobs.ashbyhq.com/tinfoil/1"]
    assert tinfoil.website == "https://tinfoil.sh/" and tinfoil.website_how == "from yc_hiring"
    assert [e.address for e in tinfoil.emails] == ["work@tinfoil.sh"]
    assert tinfoil.people[0].linkedin == "https://www.linkedin.com/in/tanya-verma-130a23124/"
    nobody = contacts["https://jobs.ashbyhq.com/nobody/1"]  # not queued: no website, LinkedIn search links only
    assert not nobody.website and not nobody.people and nobody.linkedin

    [msg], _ = build_messages([], {"new": 0, "stories": 0, "fetched": 0, "sources": 0}, DigestSettings(layout="compact"), jobs=jobs,
                              now=NOW, job_contacts=contacts)
    assert msg.text.count("🌐") == 1 and msg.text.count("👤") == 1  # Tinfoil's block once, under its first job
    assert msg.text.index("Platform Engineer") < msg.text.index("👤") < msg.text.index(">SRE<")
    assert "work@tinfoil.sh (found on tinfoil.sh)" in msg.text  # HARD RULE: label with every address


def test_job_contacts_can_be_turned_off(tmp_path):
    from anvesh.enrich import enrich_jobs
    job = Signal("x", "SRE", "https://j.example/1", "x", None, "REMOTE", kind="job", company="Tinfoil")
    assert enrich_jobs([job], http_with({}), EnrichSettings(jobs=False), None, None, NOW) == {}


def test_contact_line_separates_company_and_google_links():
    from anvesh.digest import contact_line
    c = Contact("Bionomic", linkedin=linkedin_links("Bionomic", {"founder": "(founder OR CEO)", "hiring": "recruiter"}))
    line = contact_line(c)
    assert 'LinkedIn: <a href="https://www.linkedin.com/search/results/companies/?keywords=Bionomic">company</a>' in line
    assert "on LinkedIn via Google: " in line and line.count("google.com/search") == 2
    assert "search/results/people" not in line


def test_raise_with_non_money_nouns_is_not_funding():
    from anvesh.config import FundingFilter
    from anvesh.filters import FundingMatcher
    from anvesh.signals import Signal
    m = FundingMatcher(FundingFilter())
    def kept(t):
        return m.check(Signal("x", t, "https://x.example/a", "p", None, "IN")) is None
    assert not kept("Redirecting farm subsidies to regenerative R&D could raise welfare: IFPRI")  # sent 2026-12-03
    assert not kept("New policy to raise farmer incomes by 2030")
    assert kept("Bionomic Raises €1.9M in Funding")
    for real in ("Lupa raises growth capital from Accel", "Acme raises revenue-based financing from Klub",
                 "Zeta raises risk capital to expand", "Startup raises fresh funding to cut costs",
                 "Fintech raises Series A, sparks interest from banks"):
        assert kept(real), real  # real raises stay


def test_template_placeholder_emails_are_skipped():
    from anvesh.enrich import emails_in
    page = '<p>Write to name@rogerhealthcare.com or firstname.lastname@rogerhealthcare.com</p>' \
           '<a href="mailto:careers@rogerhealthcare.com">careers</a>'
    assert emails_in(page, "rogerhealthcare.com") == ["careers@rogerhealthcare.com"]


def test_given_website_without_an_article_does_not_crash():
    # 2026-12-17 06:47 IST run crashed: a job's company had a website given by its list but no article link, and
    # the "linked from <host>" label was built anyway -> registered_host(None) -> TypeError, whole run failed
    from anvesh.enrich import enrich_company, registered_host
    http = http_with(SITE)
    record = enrich_company("Lupa Labs", "lupalabs.ai", "cncf", http, EnrichSettings(paths=["/careers"]),
                            Robots(http), "", [])
    assert record["website_how"] == "from cncf"
    assert registered_host(None) == "" and registered_host("") == ""
