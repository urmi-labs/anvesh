"""Enrichment step E2: founders' and leaders' names and titles, read from text Anvesh already has a right to read
(funding headlines and summaries, the funding article when robots.txt allows, the startup's own pages).

Only plain sentence patterns, never guesses:
  "founded by Asha Rao and Vikram Shah"        "founded in 2021 by Asha Rao"
  "co-founder and CEO Asha Rao"                 "CTO Vikram Shah said"
  "Asha Rao, co-founder and CEO of Lupa Labs"   "said Vikram Shah, the company's CTO"
A name is 2-3 capitalised words; words that are funding, place or company words are never names.
"""

import html as htmlmod
import json
import re
from dataclasses import dataclass

WORD = r"[A-Z][a-z]+(?:[-'][A-Za-z][a-z]+)?"
FULL = rf"{WORD}(?:\s+{WORD}){{1,2}}"
TITLE = (r"co-?\s?founder|founder|chief executive officer|chief technology officer|chief operating officer|"
         r"chief product officer|managing director|ceo|cto|coo|cpo")
TITLES = rf"(?:{TITLE})(?:\s*(?:and|&|,)\s*(?:{TITLE}))*"
# "founded by A, B and C" / "founded by A and B": a comma list must end with "and X"; after "and X" the list ends,
# so "founded by A and B, Secret Alchemist makes ..." does not take the company as a third founder.
FOUNDED_BY = re.compile(rf"(?i:founded\s+(?:in\s+\d{{4}}\s+)?by)\s+"
                        rf"({FULL}(?:(?:\s*,\s*{FULL})*\s*,?\s*(?:and|&)\s*{FULL})?)")
TITLE_THEN_NAME = re.compile(rf"(?<![A-Za-z])(?i:{TITLES})\s+({FULL})")
NAME_THEN_TITLE = re.compile(rf"({FULL}),\s+(?:(?i:the|its)\s+)?(?:(?i:company's)\s+)?((?i:{TITLES}))(?![a-z])")
# "Rapido co-founder X", "Rapido's X": a capitalised word (or possessive) right before the title names ANOTHER
# company unless it is this company's own name. "..., co-founder of Rapido" likewise after the title.
BEFORE = re.compile(r"([A-Z][\w&-]*?)(?:'s|’s)?\s*$")  # no "." : "...in Mumbai. Co-founder X" is a new sentence
AFTER = re.compile(r"\s+(?:of|at)\s+([A-Z][\w&.-]*)|,\s+([A-Z][\w&.-]*)")  # "X, CEO, Impact Fund Denmark"
OWN = {"The", "Its", "Their", "His", "Her", "Our", "Said", "Says", "Startup", "Company", "Its"}
SPLIT = re.compile(r"\s*(?:,|\band\b|&)\s*")
STOP = set("""The A An This That Its Series Seed Pre Round Funding Capital Ventures Venture Partners Fund Funds Group
Holdings Inc Ltd Limited Pvt Private Llc Labs Technologies Technology Tech Ai Bank Network Networks India Indian
Bengaluru Bangalore Mumbai Delhi Pune Hyderabad Chennai Gurugram Noida London Berlin Paris Singapore Dubai
Africa African Nigeria Kenya Lagos America American Europe European Asia Asian Global New York San Francisco Silicon
Valley January February March April May June July August September October November December Monday Tuesday
Wednesday Thursday Friday Saturday Sunday Co Founder Founders Ceo Cto Coo Chief Officer Executive Managing
Director Head Vice President Said Says Told According Startup Startups Company Platform Read Also Related
Researcher Research Engineer Engineering Scientist Designer Developer Manager Lead Partner Advisor Adviser Investor
Analyst Consultant Professor Dr Mr Ms Mrs Phd Board Member Members Team About Our Meet Leadership Linkedin Twitter
Email Contact Product Sales Marketing Operations Growth Data Science Software Senior Principal Staff
Matching Resources Resource Library Program Programs School Directory Jobs Job Careers Hiring Apply Login Home
Blog News Events Pricing Privacy Terms Help Support Docs Customers Companies Community Learn More Share""".split())
# Site menus put titles next to menu words: ycombinator.com has "Co-Founder Matching Resources" on every company page.
TITLE_ORDER = ["co-founder & CEO", "founder & CEO", "CEO", "co-founder", "founder", "CTO", "co-founder & CTO", "COO",
               "CPO", "managing director"]


@dataclass(frozen=True)
class Person:
    name: str
    title: str
    found_on: str  # the page (or story link) the sentence was on
    linkedin: str = ""  # exact profile URL, only when the page itself lists it (YC founders), never searched


def page_text(html: str) -> str:
    """Visible text of a page: scripts/styles dropped, tags to spaces, entities decoded, one space."""
    html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    return " ".join(htmlmod.unescape(re.sub(r"<[^>]+>", " ", html)).split())


def clean_title(raw: str) -> str:
    """'Co-Founder and Chief Executive Officer' -> 'co-founder & CEO'."""
    t = raw.lower()
    t = re.sub(r"co-?\s?founder", "co-founder", t)
    for long, short in (("chief executive officer", "CEO"), ("chief technology officer", "CTO"),
                        ("chief operating officer", "COO"), ("chief product officer", "CPO")):
        t = t.replace(long, short)
    t = re.sub(r"\b(ceo|cto|coo|cpo)\b", lambda m: m.group(1).upper(), t)
    parts = [p for p in re.split(r"\s*(?:,|/|\band\b|&)\s*", t) if p]  # "Founder/CEO" -> founder & CEO
    return " & ".join(dict.fromkeys(parts))


def _same_person(a: str, b: str) -> bool:
    """'Bruno Alano' and 'Bruno Alano Researcher': one name starts with the other's words."""
    x, y = a.split(), b.split()
    short, long_ = (x, y) if len(x) <= len(y) else (y, x)
    return long_[: len(short)] == short


def _more_specific(new: str, old: str) -> bool:
    """'co-founder & CEO' says more than 'co-founder' (from "founded by ...")."""
    return old in ("founder", "co-founder") and new not in ("founder", "co-founder")


def _stop(word: str, company_words: set[str]) -> bool:
    """A word that is never part of a name. Hyphenated: any part counts ("Co-Founder" -> Co; "Jean-Pierre" is fine)."""
    parts = word.split("-")
    return any(p.capitalize() in STOP for p in parts) or word.lower() in company_words


def _is_name(name: str, company_words: set[str]) -> bool:
    words = name.split()
    return 2 <= len(words) <= 3 and not any(_stop(w, company_words) for w in words)


def people_in(text: str, company: str, found_on: str) -> list[Person]:
    """People named with a founder / leadership title in the text, in the order found, no repeats."""
    company_words = {w.lower() for w in re.findall(r"[A-Za-z]+", company)}
    found: dict[str, Person] = {}

    def add(name: str, title: str) -> None:
        words = name.split()
        while words and _stop(words[0], company_words):  # "Said Asha Rao" -> "Asha Rao"
            words.pop(0)
        while words and _stop(words[-1], company_words):  # "Asha Rao Said", "Alex Tung Co-Founder"
            words.pop()
        name = " ".join(words)
        if not _is_name(name, company_words):
            return
        if name not in found or _more_specific(title, found[name].title):
            found[name] = Person(name, title, found_on)

    for m in FOUNDED_BY.finditer(text):
        names = [n for n in SPLIT.split(m.group(1)) if n]
        for name in names:
            add(name, "co-founder" if len(names) > 1 else "founder")
    def other_company(word: str | None) -> bool:
        return bool(word) and word not in OWN and word.lower() not in company_words

    for m in TITLE_THEN_NAME.finditer(text):
        before = BEFORE.search(text[max(0, m.start() - 40):m.start()])
        if before and other_company(before.group(1)):
            continue  # "Rapido co-founder Aravind Sanka": someone else's founder (often an investor)
        title = clean_title(text[m.start():m.start(1)].strip())
        add(m.group(1), title)
    for m in NAME_THEN_TITLE.finditer(text):
        after = AFTER.match(text, m.end())
        other = after and (after.group(1) or after.group(2))
        if other and after.group(2) and _stop(other, company_words):
            other = None  # "Asha Rao, CEO, Mumbai-based ...": a place or funding word, not another company
        if other and other_company(other):
            continue  # "Aravind Sanka, co-founder of Rapido"
        add(m.group(1), clean_title(m.group(2)))
    return list(found.values())


def rank_people(people: list[Person], limit: int) -> list[Person]:
    """Founders and CEOs first, then CTO and other leaders; at most `limit`."""
    order = {t: i for i, t in enumerate(TITLE_ORDER)}
    unique: dict[str, Person] = {}
    for p in people:  # the same person on two pages: keep the first, unless a later one has a more specific title
        same = next((k for k in unique if _same_person(k, p.name)), None)
        if same is None:
            unique[p.name] = p
        else:
            keep = unique[same]
            title = p.title if _more_specific(p.title, keep.title) else keep.title
            name = min(same, p.name, key=len)  # "Bruno Alano", not "Bruno Alano Researcher"
            del unique[same]
            unique[name] = Person(name, title, keep.found_on if title == keep.title else p.found_on,
                                  keep.linkedin or p.linkedin)
    return sorted(unique.values(), key=lambda p: order.get(p.title, len(order)))[:limit]


DATA_PAGE = re.compile(r'data-page="([^"]*)"')


def listed_founders(html: str, found_on: str) -> list[Person]:
    """Founders a page lists as data, not prose: ycombinator.com/companies/<slug> carries
    data-page="{...props.company.founders: [{full_name, title, linkedin_url, is_active}]}" (checked 2026-12-03).
    Former founders (is_active false) are skipped. No such data -> []."""
    out: list[Person] = []
    for m in DATA_PAGE.finditer(html):
        try:
            data = json.loads(htmlmod.unescape(m.group(1)))
        except ValueError:
            continue
        company = (data.get("props") or {}).get("company") if isinstance(data, dict) else None
        founders = company.get("founders") if isinstance(company, dict) else None
        for f in founders if isinstance(founders, list) else []:
            if not isinstance(f, dict) or f.get("is_active") is False:
                continue
            name = " ".join(str(f.get("full_name") or "").split())
            if not name:
                continue
            title = clean_title(str(f.get("title") or "")) or "founder"
            link = str(f.get("linkedin_url") or "")
            link = link if re.match(r"https://(?:[a-z]{2,3}\.)?linkedin\.com/in/", link) else ""
            out.append(Person(name, title, found_on, link))
    return out
