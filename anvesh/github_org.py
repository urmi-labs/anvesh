"""Enrichment E3: a startup's GitHub ORGANISATION public profile (api.github.com/orgs/<org>): its contact email and
blog (= website). Only the org's own profile is read: GitHub's Acceptable Use Policies (section 7) forbid using
GitHub information to send unsolicited email to users, so commit emails and member profiles are never read.

Which org belongs to the company needs evidence, never a name match alone:
  - linked from the company's own website pages -> trusted
  - linked from the funding article, or guessed from the domain / slug -> only if the org's blog is on the
    company's website domain
  - no website yet: an org linked from the funding article whose name is the company's name gives its blog as
    the website ("from github.com/<org>")
"""

import os
import re

import httpx

from anvesh.http import Http

API = "https://api.github.com/orgs/{org}"  # fixed external fact
ORG_LINK = re.compile(r"""href=["']https?://(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))(?=[/"'?#])""",
                      re.IGNORECASE)
NOT_ORGS = {"features", "about", "pricing", "login", "join", "signup", "sponsors", "topics", "marketplace", "orgs",
            "apps", "settings", "explore", "trending", "collections", "events", "enterprise", "team", "security",
            "site", "contact", "customer-stories", "readme", "github", "nonprofit", "education", "search", "issues",
            "pulls", "notifications", "new", "codespaces", "copilot", "solutions", "resources", "home"}
SKIP_LOCAL = {"noreply", "no-reply", "donotreply", "privacy", "abuse", "legal", "security", "dmca", "unsubscribe"}


def orgs_linked(html: str) -> list[str]:
    """GitHub accounts linked from a page, in order, no repeats ('github.com/acme/repo' -> acme)."""
    out: list[str] = []
    for login in ORG_LINK.findall(html or ""):
        if login.lower() not in NOT_ORGS and login.lower() not in [o.lower() for o in out]:
            out.append(login)
    return out


def fetch_org(login: str, http: Http, token_env: str = "GITHUB_TOKEN") -> dict | None:
    """The org's public profile, or None (not an org, not found, rate limited, network error).
    A token from the environment raises GitHub's limit (60/h without); it is sent, never printed or stored."""
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get(token_env, "") if token_env else ""
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = http.get(API.format(org=login), headers=headers, retries=0, timeout=10)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None  # 404 = no such org (a personal account is /users/, never read); 403/429 = rate limit
    try:
        data = response.json()
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("type", "Organization") == "Organization" else None


def org_email(org: dict) -> str:
    """The org's public contact email, '' if none or a no-reply style address."""
    email = str(org.get("email") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}", email):
        return ""
    return "" if email.split("@")[0].lower() in SKIP_LOCAL else email


def org_url(org: dict) -> str:
    return f"https://github.com/{org.get('login', '')}"


def find_org(name: str, website_host: str, site_html: list[str], article_html: str, guesses: list[str],
             http: Http, max_calls: int, token_env: str, host_of, same_name) -> dict | None:
    """The company's org by the evidence rules above (module docstring), at most max_calls API calls.
    host_of(url) -> registered host; same_name(name, other) -> bool (careers._same_name)."""
    trusted = [o for html in site_html for o in orgs_linked(html)]
    others = [o for o in orgs_linked(article_html) + [g for g in guesses if g]]
    calls = 0
    tried: set[str] = set()
    for login, from_site in [(o, True) for o in trusted] + [(o, False) for o in others]:
        if login.lower() in tried or calls >= max_calls:
            continue
        tried.add(login.lower())
        calls += 1
        org = fetch_org(login, http, token_env)
        if org is None:
            continue
        blog = str(org.get("blog") or "")
        blog = blog if blog.startswith("http") or not blog else f"https://{blog}"
        if website_host:
            if from_site or (blog and host_of(blog) == website_host):
                return {**org, "blog": blog}
        elif not from_site and login in orgs_linked(article_html) and blog and (
                same_name(name, str(org.get("name") or "")) or same_name(name, login)):
            return {**org, "blog": blog}
    return None
