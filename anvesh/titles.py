"""Decide whether a job title fits the user's profile, and say why in plain words.

Checks, in order (first one that decides wins):
1. advanced.exclude word        -> drop
2. seniority above your level   -> drop  (advanced.keep can NOT rescue this)
3. advanced.keep word           -> keep
4. role families                -> keep if ANY family you picked matches ("your pick wins");
                                   drop if only families you did not pick match;
                                   no family at all -> advanced.unmatched (drop by default)
Then, for jobs whose title passed (filter_jobs):
5. years asked in title or description > experience_years + advanced.years_slack -> drop
6. clearance: the ad needs citizenship or a security clearance of a country you are not in -> drop
   (no visa can fix it; "no clearance required" does not count)
7. location: anywhere / region covering your country / your listed countries -> keep; remote limited to
   other regions -> drop; onsite abroad -> keep only if visa: true and the ad offers sponsorship or
   relocation; unclear location -> keep (falls back to the source's region code first)
8. freshness: posted more than jobs.hours ago (+ source lag_hours) -> drop; no posted date ->
   counted from first seen (seen_jobs table), so it is alerted once and dropped when stale
"""

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from anvesh.industries import Avoid
from anvesh.salary import below_minimum
from anvesh.timezones import fmt, outside, ranges_in, user_offset
from anvesh.profile import Profile
from anvesh.roles import families_in, word_pattern
from anvesh.dedupe import normalise_link
from anvesh.locations import (SOURCE_REGIONS, Places, clearance_needed, countries_of, covers, mentions_sponsorship,
                              parse_places, residency_required)
from anvesh.state import from_iso
from anvesh.years import years_asked

if TYPE_CHECKING:
    from anvesh.signals import Signal

# "Member of Technical Staff" (MTS) is the plain engineer title at many AI startups, also for new grads and interns:
# its "Staff" is not the Staff level. Taken out of the title before the seniority check (2026-12-21).
NOT_A_LEVEL = re.compile(r"(?<![a-z0-9])(member of (the )?technical staff|mts)(?![a-z0-9])", re.IGNORECASE)

# Title words that mean a job wants more experience: (minimum years, words). Maintained by the project,
# like the role families. "II" needs 2 years, "Senior" 3, "Staff" 5, "Director" 8.
SENIORITY: list[tuple[int, list[str]]] = [
    (2, ["ii", "sde 2", "swe 2", "level 2", "l4", "engineer 2", "mid-level", "mid level", "mid-senior", "intermediate"]),
    (3, ["senior", "sr", "lead", "tech lead", "team lead"]),
    (4, ["iii", "sde 3", "swe 3", "level 3", "l5", "engineer 3"]),
    (5, ["staff", "principal", "principle", "architect", "expert", "manager", "mgr"]),  # "principle": a common misspelling
    (6, ["iv", "l6", "engineer 4"]),
    (8, ["director", "head of", "vp", "vice president", "chief", "cto", "cio", "ciso"]),
]


@dataclass(frozen=True)
class Decision:
    kept: bool
    gate: str  # avoided | clearance | timezone | salary | exclude | seniority | keep | role | other_role | no_role | years_asked | location | too_old | stale
    word: str = ""  # the title word that decided it
    family: str = ""  # role family involved, if any
    min_years: int = 0  # seniority / years_asked: years the job implies
    age_hours: int = 0  # too_old / stale: how old the job is
    note: str = ""  # location: the plain-words reason

    @property
    def reason(self) -> str:
        if self.gate == "exclude":
            return f"dropped: your exclude word '{self.word}'"
        if self.gate == "seniority":
            return f"dropped: too senior ('{self.word}' usually means {self.min_years}+ years)"
        if self.gate in ("location", "avoided", "salary", "timezone", "clearance"):
            return f"dropped: {self.note}"
        if self.gate == "too_old":
            return f"dropped: posted {self.age_hours}h ago, older than {self.word}"
        if self.gate == "stale":
            return f"dropped: no posted date, first seen {self.age_hours}h ago, older than {self.word}"
        if self.gate == "years_asked":
            return f"dropped: asks for {self.min_years}+ years of experience ('{self.word}')"
        if self.gate == "keep":
            return f"kept: your keep word '{self.word}'"
        if self.gate == "role":
            return f"kept: {self.family} role ('{self.word}')"
        if self.gate == "other_role":
            return f"dropped: {self.family} role, not one you picked ('{self.word}')"
        if self.kept:
            return "kept: no role family recognised (advanced.unmatched: keep)"
        return "dropped: no role family recognised in the title"


class TitleFilter:
    """Built once per run from the profile, then asked about each title."""

    def __init__(self, profile: Profile):
        self.profile = profile
        self.picked = set(profile.roles)
        self.too_senior = [
            (years, word, re.compile(word_pattern(word), re.IGNORECASE))
            for years, words in SENIORITY
            if profile.experience_years < years
            for word in words
        ]
        self.exclude = [(w, re.compile(word_pattern(w), re.IGNORECASE)) for w in profile.advanced.exclude]
        self.keep = [(w, re.compile(word_pattern(w), re.IGNORECASE)) for w in profile.advanced.keep]
        self.avoid = Avoid(profile.avoid_industries, profile.avoid_companies, profile.avoid_employers)
        self.countries: set[str] = set()  # every country the user will work in (regions expanded)
        for place in profile.locations:
            if place != "remote":
                self.countries |= countries_of(place)

    @staticmethod
    def _first(title: str, patterns: list) -> tuple | None:
        for item in patterns:
            if item[-1].search(title):
                return item
        return None

    def check_avoid(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job's title or company names an avoided industry or company, else None."""
        reason = self.avoid.job(signal) if self.avoid else None
        return Decision(False, "avoided", note=reason) if reason else None

    def check_timezone(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job states the UTC offsets it hires in and the user is clearly outside them."""
        user = user_offset(self.profile)
        if user is None or signal.remote is False:
            return None
        ranges = ranges_in(" \n ".join((signal.title, signal.location, signal.summary)))
        reason = outside(user, self.profile.advanced.timezone_slack, ranges, signal.timezones)
        return Decision(False, "timezone", word=reason, note=f"{reason}, you are {fmt(user)}") if reason else None

    def check_salary(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job states pay below the user's minimum in the same currency, else None."""
        if not self.profile.min_salary or not signal.salary:
            return None
        reason = below_minimum(signal.salary, self.profile.min_salary)
        return Decision(False, "salary", word=signal.salary, note=reason) if reason else None

    def check_years(self, title: str, summary: str = "") -> Decision | None:
        """A drop Decision if the job asks for more years than allowed, else None. keep words do not rescue it."""
        asked = years_asked(summary, title=title)
        limit = self.profile.experience_years + self.profile.advanced.years_slack
        if asked is not None and asked.years > limit:
            return Decision(False, "years_asked", word=asked.phrase, min_years=asked.years)
        return None

    def check_clearance(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job needs a citizenship or security clearance of a country you are not in.
        A clearance with no country named counts for the job's own location: kept if that covers you."""
        hit = clearance_needed(signal.title, signal.summary)
        if hit is None:
            return None
        country, phrase = hit
        home = self.profile.based_in
        if country is not None:
            if country == home:
                return None
            note = f"needs {country} citizenship or clearance ('{phrase}')"
        else:
            places = parse_places(signal.location)
            if not places.unclear and covers(places, home):
                return None
            note = f"needs a security clearance ('{phrase}')"
        return Decision(False, "clearance", word=phrase, note=note)

    def check_location(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job's location does not work for the user, else None.
        A job the location line lets through is also dropped when its description limits where the hire must
        live or be allowed to work ("Remote" + "must be based in the US") and that excludes the user."""
        decision = self._check_location_line(signal)
        if decision is not None or signal.remote is False and not parse_places(signal.location).unclear:
            return decision
        hit = residency_required(signal.title, signal.summary)
        if hit is None:
            return None
        places, phrase = hit
        home = self.profile.based_in
        if covers(places, home) or any(covers(places, c) for c in self.countries):
            return None
        if self.profile.visa and mentions_sponsorship(signal.title, signal.summary) and not places.anywhere:
            # relocation with a sponsored visa is fine for an onsite / hybrid job, never for a remote one
            if signal.remote is False:
                return None
        return Decision(False, "location", word=phrase, note=f"the ad says '{phrase}'")

    def clearly_mine(self, signal: "Signal") -> bool:
        """True only if the job's location line names a place you work in (your country, a listed country, a
        region covering them, or anywhere). Unclear, unknown or abroad-with-sponsorship places are False.
        Used for "open now" jobs, which must be realistic without a second look (2026-12-07)."""
        places = parse_places(signal.location)
        if places.unclear and signal.region in SOURCE_REGIONS:
            places = Places(frozenset({SOURCE_REGIONS[signal.region]}))
        if places.anywhere:
            return True
        if places.unclear or places.unknown and not places.places:
            return False
        return covers(places, self.profile.based_in) or any(covers(places, c) for c in self.countries)

    def _check_location_line(self, signal: "Signal") -> Decision | None:
        text = signal.location
        places = parse_places(text)
        if places.unclear and signal.region in SOURCE_REGIONS:
            places = Places(frozenset({SOURCE_REGIONS[signal.region]}))
            text = text or signal.region
        if places.unclear or places.anywhere:
            return None
        remote = signal.remote
        if remote is None:
            remote = signal.region == "REMOTE" or "remote" in text.lower()
        home = self.profile.based_in
        if remote:
            if self.profile.work_mode == "onsite":
                return Decision(False, "location", word=text, note="remote, you want onsite only")
            if covers(places, home) or any(covers(places, c) for c in self.countries):
                return None
            return Decision(False, "location", word=text, note=f"remote, limited to {text}")
        if self.profile.work_mode == "remote":
            return Decision(False, "location", word=text, note=f"onsite in {text}, you want remote only")
        if any(covers(places, c) for c in self.countries):
            return None
        if self.profile.visa and mentions_sponsorship(signal.title, signal.summary):
            return None
        why = "no visa sponsorship mentioned" if self.profile.visa else "not in your locations"
        return Decision(False, "location", word=text, note=f"onsite in {text}, {why}")

    def decide(self, title: str) -> Decision:
        if hit := self._first(title, self.exclude):
            return Decision(False, "exclude", word=hit[0])
        if hit := self._first(NOT_A_LEVEL.sub(" ", title), self.too_senior):
            return Decision(False, "seniority", word=hit[1], min_years=hit[0])
        if hit := self._first(title, self.keep):
            return Decision(True, "keep", word=hit[0])

        found = families_in(title)
        for family, word in found.items():
            if family in self.picked:
                return Decision(True, "role", word=word, family=family)
        if found:
            family, word = next(iter(found.items()))
            return Decision(False, "other_role", word=word, family=family)
        if self.profile.advanced.unmatched == "keep":
            return Decision(True, "no_role")
        return Decision(False, "no_role")


@dataclass
class JobsResult:
    """Job signals judged against the profile. Nothing here is sent yet (Session 19)."""

    kept: list[tuple["Signal", Decision]]
    dropped: list[tuple["Signal", Decision]]

    def dropped_by_gate(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _, decision in self.dropped:
            counts[decision.gate] = counts.get(decision.gate, 0) + 1
        return dict(sorted(counts.items()))


@dataclass
class Freshness:
    """The 24-hour rule for jobs. `seen` is the seen_jobs state table (first_seen per job link)."""

    now: datetime
    hours: int = 24
    lag_hours: dict[str, int] = field(default_factory=dict)  # source name -> extra hours
    seen: object | None = None  # state Table; None = every undated job counts as first seen now

    def check(self, signal: "Signal") -> Decision | None:
        """A drop Decision if the job is too old, else None. Records first_seen for every job checked."""
        limit = self.hours + self.lag_hours.get(signal.source, 0)
        first_seen = self.now
        if self.seen is not None:
            key = normalise_link(signal.link)
            record = {"title": signal.title, "company": signal.company, "source": signal.source}
            self.seen.upsert(key, record, now=self.now)
            first_seen = from_iso(self.seen.get(key)["first_seen"])
        if signal.published is not None:
            age = self.now - from_iso(signal.published)
            gate = "too_old"
        else:
            age = self.now - first_seen
            gate = "stale"
        if age > timedelta(hours=limit):
            return Decision(False, gate, word=f"{limit}h", age_hours=int(age.total_seconds() // 3600))
        return None  # a date slightly in the future (clock skew) is kept


def filter_jobs(
    signals: list["Signal"], title_filter: TitleFilter, freshness: Freshness | None = None
) -> JobsResult:
    """Split job signals into kept and dropped, each with the Decision that says why.
    Order: title, avoided industry/company, years asked, clearance, location, time zone, salary, then freshness (only jobs that passed the first two are recorded)."""
    result = JobsResult(kept=[], dropped=[])
    for signal in signals:
        decision = title_filter.decide(signal.title)
        if decision.kept:
            decision = title_filter.check_avoid(signal) or decision
        if decision.kept:
            decision = title_filter.check_years(signal.title, signal.summary) or decision
        if decision.kept:
            decision = title_filter.check_clearance(signal) or decision
        if decision.kept:
            decision = title_filter.check_location(signal) or decision
        if decision.kept:
            decision = title_filter.check_timezone(signal) or decision
        if decision.kept:
            decision = title_filter.check_salary(signal) or decision
        if decision.kept and freshness is not None:
            decision = freshness.check(signal) or decision
        (result.kept if decision.kept else result.dropped).append((signal, decision))
    return result


def record_excluded(table, jobs: JobsResult, now: datetime) -> int:
    """Save every dropped job with its reason in the `excluded` state table. Returns how many were new.

    Insert-only: a job already recorded with the same reason is left alone, so each run adds lines
    instead of rewriting hundreds (small state commits). It is pruned excluded_days after first seen.
    """
    added = 0
    for signal, decision in jobs.dropped:
        key = normalise_link(signal.link)
        old = table.get(key)
        if old is not None and old.get("gate") == decision.gate and old.get("word") == decision.word:
            continue
        added += table.upsert(key, {
            "title": signal.title, "company": signal.company, "source": signal.source, "link": signal.link,
            "gate": decision.gate, "word": decision.word, "reason": decision.reason,
        }, now=now)
    return added
