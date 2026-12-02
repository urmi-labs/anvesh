"""Enrichment step E4: an email GUESS for each person found in E2, always labelled "⚠️ guessed, not verified".

Only for a company whose website Anvesh has (given by the source or matched by name AND topic), and only if that
domain receives mail (it has MX records, checked through public DNS-over-HTTPS). The pattern is learned from an
address found on the company's pages when its local part fits a known person ("asha@" + Asha Rao -> first,
"asha.rao@" -> first.last); otherwise the most common startup pattern, first name. If the person's own address
was FOUND on a page, that found address is used instead of a guess. Names with letters outside a-z (after
removing accents is not attempted) get no guess. Guessed addresses are never sent to automatically.
"""

import re

import httpx

from anvesh.http import Http

DOH_URL = "https://cloudflare-dns.com/dns-query"
PATTERNS = {  # name -> how to build the local part from (first, last)
    "first": lambda f, l: f,
    "first.last": lambda f, l: f"{f}.{l}",
    "firstlast": lambda f, l: f"{f}{l}",
    "f.last": lambda f, l: f"{f[0]}.{l}",
    "flast": lambda f, l: f"{f[0]}{l}",
    "first_last": lambda f, l: f"{f}_{l}",
    "first.l": lambda f, l: f"{f}.{l[0]}",
    "last": lambda f, l: l,
}
DEFAULT_PATTERN = "first"
ASCII_NAME = re.compile(r"^[a-z]+$")


def name_parts(name: str) -> tuple[str, str] | None:
    """'Asha Rao' -> ('asha', 'rao'); 'Asha K. Rao' -> ('asha', 'rao'); non a-z letters -> None."""
    words = [w.lower().strip(".'-") for w in name.split()]
    words = [w for w in words if len(w) > 1]
    if len(words) < 2 or not all(ASCII_NAME.match(w) for w in (words[0], words[-1])):
        return None
    return words[0], words[-1]


def local_part(name: str, pattern: str) -> str | None:
    parts = name_parts(name)
    return PATTERNS[pattern](*parts) if parts else None


def learn_pattern(found: list[str], names: list[str]) -> str | None:
    """The pattern of the first found address whose local part is a known person's name in some pattern."""
    for address in found:
        local = address.split("@")[0].lower()
        for name in names:
            parts = name_parts(name)
            if not parts:
                continue
            for pattern, build in PATTERNS.items():
                if build(*parts) == local:
                    return pattern
    return None


def has_mx(domain: str, http: Http) -> bool | None:
    """True / False from a DNS-over-HTTPS MX lookup; None when the lookup itself failed (then no guesses)."""
    try:
        response = http.get(DOH_URL, params={"name": domain, "type": "MX"},
                            headers={"accept": "application/dns-json"}, retries=0, timeout=8)
        if response.status_code != 200:
            return None
        data = response.json()
    except (httpx.HTTPError, ValueError):
        return None
    if data.get("Status") != 0:  # NXDOMAIN etc.
        return False
    return any(answer.get("type") == 15 for answer in data.get("Answer") or [])


def person_emails(people: list[dict], domain: str, found: list[str], mx: bool | None) -> dict[str, dict]:
    """name -> {"address", "how": found|guessed, "where" (found: page), "pattern" (guessed)} for each person.
    `found`: every address found on the company's pages (not only the shown ones), as (address, page) pairs."""
    names = [p["name"] for p in people]
    found_addresses = [a for a, _ in found]
    pattern = learn_pattern(found_addresses, names)
    out: dict[str, dict] = {}
    for person in people:
        parts = name_parts(person["name"])
        if not parts:
            continue
        mine = next(((a, page) for a, page in found
                     if any(build(*parts) == a.split("@")[0] for build in PATTERNS.values())), None)
        if mine:
            out[person["name"]] = {"address": mine[0], "how": "found", "where": mine[1]}
        elif mx:
            used = pattern or DEFAULT_PATTERN
            out[person["name"]] = {"address": f"{PATTERNS[used](*parts)}@{domain}", "how": "guessed",
                                   "pattern": used if pattern else f"{used} (common pattern)"}
    return out
