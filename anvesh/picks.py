"""Founder picks: once a day, the few startups most worth a direct message to a founder.

Why: early startups (above all Indian ones) often post no job Anvesh can read, and a short note to a founder gets
more replies than a cold application. So once a day Anvesh ranks recently funded / newly hiring startups by how well
they fit the user and sends the top `count`, each with why it scored, its careers board and its founders.

Candidates: board_queue companies with `fresh` (in a funding story, a portfolio newcomer or new on YC's hiring list)
in the last window_days. Score (each reason is shown in the message):
  infra words in what the company does (`about`)            +2 each, at most +6
  the user's stack words there (profile.stack)              +1 each, at most +3
  infra titles on its board at ANY level (`mine`)           +3, +1 per more title, at most +6 (an infra team exists)
  a role that fits the user lately (board "fit" stamp)      +4
  engineering roles on its board (`eng`)                    +1, or +2 with 5 or more
  in India (region IN)                                      +2
  small team (team_size <= small_team)                      +1
Big companies (more than max_eng engineering roles, or team_size > max_team) are left out: their founders do
not answer cold messages (their jobs still arrive as job alerts). One board counts once (best-scored name).
  founders known (company_info people)                      +1
A company needs an infra signal (infra/stack word, infra title or a fit) to be picked at all; avoided
companies / employers / industries are never picked; a pick is not repeated for repeat_days.
"""

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from anvesh.careers import company_key
from anvesh.roles import word_pattern
from anvesh.state import from_iso, to_iso

BOARD_URLS = {
    "ashby": "https://jobs.ashbyhq.com/{slug}", "greenhouse": "https://job-boards.greenhouse.io/{slug}",
    "lever": "https://jobs.lever.co/{slug}", "workable": "https://apply.workable.com/{slug}",
    "recruitee": "https://{slug}.recruitee.com", "smartrecruiters": "https://jobs.smartrecruiters.com/{slug}",
    "personio": "https://{slug}.jobs.personio.de", "gem": "https://jobs.gem.com/{slug}",
    "keka": "https://{slug}.keka.com/careers", "zoho": "https://{slug}/jobs/Careers",
    "breezy": "https://{slug}.breezy.hr", "teamtailor": "https://{slug}.teamtailor.com/jobs",
    "rippling": "https://ats.rippling.com/{slug}/jobs", "yc": "https://www.ycombinator.com/companies/{slug}/jobs",
}
ATS_LABELS = {"smartrecruiters": "SmartRecruiters", "yc": "YC", "zoho": "Zoho Recruit"}
DAY_KEY = "day"  # picks_sent record holding the last day picks went out


@dataclass
class Pick:
    name: str
    key: str
    score: int
    reasons: list[str]
    link: str = ""  # where the company was seen (funding article / YC page)
    website: str = ""
    source: str = ""
    board_url: str = ""
    board_label: str = ""
    eng: int = 0
    mine: list[str] = field(default_factory=list)


def board_url(ats: str, slug: str) -> str:
    template = BOARD_URLS.get(ats or "")
    return template.format(slug=slug) if template and slug else ""


def _words(words: list[str]) -> list[tuple[str, re.Pattern]]:
    return [(w, re.compile(word_pattern(w), re.IGNORECASE)) for w in words if w.strip()]


def due(table, now: datetime, settings) -> bool:
    """True once a day: at the first run at or after after_utc_hour (UTC) on a day with no picks sent yet."""
    if now.hour < settings.after_utc_hour:
        return False
    record = table.get(DAY_KEY) if table is not None else None
    return not record or record.get("date") != now.date().isoformat()


def recently_picked(table, now: datetime, days: int) -> set[str]:
    out = set()
    for key, record in (table.records.items() if table is not None else []):
        if key != DAY_KEY and record.get("picked") and now - from_iso(record["picked"]) < timedelta(days=days):
            out.add(key)
    return out


def rank(board_queue, company_boards, fetches, company_info, profile, settings, now: datetime,
         picked: set[str] | None = None, avoid=None) -> list[Pick]:
    """avoid(name, about) -> True to leave a company out (the profile's avoided companies / employers / industries).
    Every candidate that has an infra signal, best first (ties: more engineering roles, then name)."""
    infra, stack = _words(settings.infra_words), _words(list(getattr(profile, "stack", []) or []))
    since = now - timedelta(days=settings.window_days)
    hot = timedelta(days=settings.fit_days)
    picked = picked or set()
    out: list[Pick] = []
    for key, queued in (board_queue.records.items() if board_queue is not None else []):
        fresh = queued.get("fresh")
        if not fresh or from_iso(fresh) < since or key in picked:
            continue
        name = queued.get("name") or key.title()
        about = queued.get("about", "")
        if avoid is not None and avoid(name, about):
            continue
        board = (company_boards.get(key) if company_boards is not None else None) or {}
        ats, slug = ("", "") if board.get("none") else (board.get("ats", ""), board.get("slug", ""))
        fetch = (fetches.get(f"board:{ats}:{slug}") if fetches is not None and ats else None) or {}
        score, reasons, signal = 0, [], False
        hits = [w for w, p in infra if p.search(about)]
        hits = [w for w in hits if not any(w != o and w in o for o in hits)]  # "infra" inside "infrastructure": once
        if hits:
            score += min(2 * len(hits), 6)
            reasons.append(", ".join(hits[:3]))
            signal = True
        tools = [w for w, p in stack if p.search(about)]
        if tools:
            score += min(len(tools), 3)
            reasons.append("uses " + ", ".join(tools[:3]))
            signal = True
        mine = list(fetch.get("mine") or [])
        if mine:
            score += min(3 + len(mine) - 1, 6)
            reasons.append(f"{len(mine)} infra role{'s' if len(mine) != 1 else ''} on its board")
            signal = True
        if fetch.get("fit") and now - from_iso(fetch["fit"]) < hot:
            score += 4
            reasons.append("a role that fits you lately")
            signal = True
        if not signal:
            continue  # no sign of infra work: not worth a founder message for an infra profile
        eng = int(fetch.get("eng") or 0)
        team = queued.get("team_size")
        if eng > settings.max_eng or (isinstance(team, int) and team > settings.max_team):
            continue  # a big company: a founder message goes nowhere (its jobs still come as job alerts)
        if eng:
            score += 2 if eng >= 5 else 1
            reasons.append(f"{eng} engineering role{'s' if eng != 1 else ''}")
        if queued.get("region") == "IN":
            score += 2
            reasons.append("India")
        if isinstance(team, int) and 0 < team <= settings.small_team:
            score += 1
            reasons.append(f"team {team}")
        info = (company_info.get(key) if company_info is not None else None) or {}
        if info.get("people"):
            score += 1
            reasons.append("founders known")
        if score < settings.min_score:
            continue
        out.append(Pick(name, key, score, reasons, link=queued.get("link", ""), website=queued.get("website", ""),
                        source=queued.get("source", ""), board_url=board_url(ats, slug),
                        board_label=ATS_LABELS.get(ats, ats.title()), eng=eng, mine=mine))
    out.sort(key=lambda p: (-p.score, -p.eng, p.name.lower()))
    seen_boards, unique = set(), []
    for pick in out:  # one company under two names ("Antares", "Antares Nuclear has"): the best-scored name wins
        if pick.board_url and pick.board_url in seen_boards:
            continue
        seen_boards.add(pick.board_url)
        unique.append(pick)
    return unique


def pick_block(pick: Pick, contact, digest_settings) -> str:
    """One pick: bold linked name, why it scored, careers board line, contacts (website, emails, founders)."""
    from anvesh.digest import details

    name = html.escape(pick.name, quote=False)
    head = f'<b><a href="{html.escape(pick.link, quote=True)}">{name}</a></b>' if pick.link.startswith("http") else f"<b>{name}</b>"
    lines = [f"• {head}", f"<i>why: {html.escape('; '.join(pick.reasons), quote=False)}</i>"]
    if pick.board_url:
        roles = f", {pick.eng} engineering role{'s' if pick.eng != 1 else ''}" if pick.eng else ""
        lines.append(f'  ↳ careers: <a href="{html.escape(pick.board_url, quote=True)}">'
                     f'{html.escape(pick.board_label, quote=False)}{roles}</a>')
        if pick.mine:
            lines.append("  ↳ infra roles: " + html.escape(", ".join(pick.mine[:3]), quote=False))
    extra = details(contact, digest_settings)
    if extra:
        lines.append(extra)
    return "\n".join(lines)


def build_picks(picks: list[Pick], contacts: dict, settings, digest_settings) -> str:
    if not picks:
        return ""
    header = settings.header.format(count=len(picks))
    blocks = [pick_block(p, contacts.get(p.key), digest_settings) for p in picks]
    return f"<b>{html.escape(header, quote=False)}</b>\n\n" + "\n\n".join(blocks)


def remember(table, picks: list[Pick], now: datetime) -> None:
    for pick in picks:
        table.upsert(pick.key, {"name": pick.name, "picked": to_iso(now), "score": pick.score}, now=now)
    table.upsert(DAY_KEY, {"date": now.date().isoformat()}, now=now)


def contacts_for(picks: list[Pick], lookups) -> dict:
    """company key -> enrich.Contact (website, found emails, founders with LinkedIn), within the lookup budget."""
    out = {}
    for pick in picks:
        articles = [(pick.link, "")] if pick.link.startswith("http") else []
        out[pick.key] = lookups.contact(pick.name, pick.website, pick.source, "", articles)
    return out


__all__ = ["Pick", "board_url", "build_picks", "contacts_for", "due", "rank", "recently_picked", "remember",
           "company_key"]


def avoider(profile):
    """avoid(name, about) for rank(): avoided companies and industries (name + about), avoided employers (name)."""
    from anvesh.industries import Avoid

    avoid = Avoid(profile.avoid_industries, profile.avoid_companies, profile.avoid_employers)
    if not avoid:
        return None

    def check(name: str, about: str) -> bool:
        if avoid.hit(f"{name} \n {about}"):
            return True
        return any(pattern.search(name) for _, pattern in avoid.employers)
    return check


def make_picks(state, settings, profile, http, now: datetime, contacts: bool = True) -> tuple[list[Pick], str]:
    """(picks, message text) from the state tables; contacts looked up within settings.enrich's budget."""
    import time

    from anvesh.enrich import _Lookups

    p = settings.picks
    table = state.table("picks_sent")
    picks = rank(state.table("board_queue"), state.table("company_boards"), state.table("source_fetches"),
                 state.table("company_info"), profile, p, now, recently_picked(table, now, p.repeat_days),
                 avoider(profile))[: p.count]
    found = {}
    if contacts and settings.enrich.enabled and picks:
        lookups = _Lookups(http, settings.enrich, state.table("company_info"), now, time.monotonic)
        found = contacts_for(picks, lookups)
    return picks, build_picks(picks, found, p, settings.digest)
