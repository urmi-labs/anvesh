"""E3: a startup's GitHub org public profile (contact email, blog), only with evidence."""

import json
from datetime import UTC, datetime

import httpx

from anvesh.config import EnrichSettings
from anvesh.dedupe import Story, story_key
from anvesh.enrich import Email, email_label, enrich_stories
from anvesh.github_org import fetch_org, org_email, orgs_linked
from anvesh.http import Http
from anvesh.signals import Signal

NOW = datetime(2026, 12, 3, 3, 0, tzinfo=UTC)
API = "https://api.github.com/orgs/"


def org(login, name, blog="", email=""):
    return json.dumps({"login": login, "name": name, "blog": blog, "email": email, "type": "Organization"})


def http_with(pages, seen_headers=None):
    def handler(request):
        if seen_headers is not None and request.url.host == "api.github.com":
            seen_headers.append(dict(request.headers))
        url = str(request.url)
        if url in pages:
            return httpx.Response(pages[url][0], text=pages[url][1], headers={"content-type": "text/html"})
        if request.url.host in {httpx.URL(u).host for u in pages}:
            return httpx.Response(404, text="{}", headers={"content-type": "text/html"})
        raise httpx.ConnectError("no such host")
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def story(website="", link="https://n.example/lupa", title="Lupa Labs raises $4M for parcel robots"):
    s = Signal("techcrunch", title, link, "tc", None, "US", website=website)
    return Story(s, ["techcrunch"], signals=[s])


def contact_of(s, pages, **kw):
    settings = EnrichSettings(paths=[], guess_emails=False, **kw)
    return enrich_stories([s], {}, http_with(pages), settings, None, NOW)[story_key(s)]


def test_orgs_linked():
    html = ('<a href="https://github.com/lupalabs/robot-sdk">sdk</a> <a href="https://github.com/features">x</a> '
            '<a href="https://www.github.com/LupaLabs">org</a> <a href="https://github.com/other">o</a>')
    assert orgs_linked(html) == ["lupalabs", "other"]


def test_org_linked_from_the_site_gives_its_contact_email():
    pages = {"https://lupalabs.ai/robots.txt": (200, ""),
             "https://lupalabs.ai/": (200, '<title>Lupa Labs</title><a href="https://github.com/lupa-labs">GitHub</a>'),
             API + "lupa-labs": (200, org("lupa-labs", "Lupa", email="oss@lupalabs.ai"))}
    c = contact_of(story("https://lupalabs.ai/"), pages)
    assert c.emails == [Email("oss@lupalabs.ai", "found", "https://github.com/lupa-labs")]
    assert email_label(c.emails[0]) == "found on github.com/lupa-labs"


def test_guessed_org_counts_only_when_its_blog_is_the_site():
    home = {"https://lupalabs.ai/robots.txt": (200, ""), "https://lupalabs.ai/": (200, "<title>Lupa Labs</title>")}
    good = {**home, API + "lupalabs": (200, org("lupalabs", "Lupa Labs", "lupalabs.ai", "hi@lupalabs.ai"))}
    assert [e.address for e in contact_of(story("https://lupalabs.ai/"), good).emails] == ["hi@lupalabs.ai"]
    other = {**home, API + "lupalabs": (200, org("lupalabs", "Lupa Labs", "https://lupa.dev", "x@lupa.dev"))}
    assert contact_of(story("https://lupalabs.ai/"), other).emails == []  # same name, other company


def test_no_website_org_linked_from_the_article_named_like_the_company():
    article = '<p>Lupa Labs raises $4M</p><a href="https://github.com/lupalabs">their code</a>'
    pages = {"https://n.example/robots.txt": (200, ""), "https://n.example/lupa": (200, article),
             API + "lupalabs": (200, org("lupalabs", "Lupa Labs", "https://lupalabs.ai")),
             "https://lupalabs.ai/robots.txt": (200, ""), "https://lupalabs.ai/": (200, "<title>Lupa Labs</title>")}
    c = contact_of(story(), pages)
    assert c.website.rstrip("/") == "https://lupalabs.ai" and c.website_how == "from github.com/lupalabs"


def test_no_website_article_org_with_another_name_is_ignored():
    article = '<p>Lupa Labs raises $4M</p><a href="https://github.com/pytorch">built on</a>'
    pages = {"https://n.example/robots.txt": (200, ""), "https://n.example/lupa": (200, article),
             API + "pytorch": (200, org("pytorch", "PyTorch", "https://pytorch.org"))}
    assert contact_of(story(), pages).website == ""


def test_github_can_be_turned_off():
    pages = {"https://lupalabs.ai/robots.txt": (200, ""),
             "https://lupalabs.ai/": (200, '<title>Lupa Labs</title><a href="https://github.com/lupa-labs">GitHub</a>'),
             API + "lupa-labs": (200, org("lupa-labs", "Lupa", email="oss@lupalabs.ai"))}
    assert contact_of(story("https://lupalabs.ai/"), pages, github=False).emails == []


def test_token_from_env_is_sent_and_users_or_errors_are_none(monkeypatch):
    seen = []
    pages = {API + "acme": (200, org("acme", "Acme")),
             API + "someone": (200, json.dumps({"login": "someone", "type": "User"}))}
    monkeypatch.setenv("GITHUB_TOKEN", "t0ken")
    assert fetch_org("acme", http_with(pages, seen))["login"] == "acme"
    assert seen[-1]["authorization"] == "Bearer t0ken"
    monkeypatch.delenv("GITHUB_TOKEN")
    fetch_org("acme", http_with(pages, seen))
    assert "authorization" not in seen[-1]
    assert fetch_org("someone", http_with(pages)) is None  # a personal account is never used
    assert fetch_org("missing", http_with(pages)) is None


def test_org_email_skips_noreply():
    assert org_email({"email": "noreply@acme.ai"}) == "" and org_email({"email": "hi@acme.ai"}) == "hi@acme.ai"
    assert org_email({"email": None}) == "" and org_email({"email": "not an email"}) == ""
