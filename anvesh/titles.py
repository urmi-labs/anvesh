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
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from anvesh.profile import Profile
from anvesh.roles import families_in, word_pattern
from anvesh.years import years_asked

if TYPE_CHECKING:
    from anvesh.signals import Signal

# Title words that mean a job wants more experience: (minimum years, words). Maintained by the project,
# like the role families. "II" needs 2 years, "Senior" 3, "Staff" 5, "Director" 8.
SENIORITY: list[tuple[int, list[str]]] = [
    (2, ["ii", "sde 2", "swe 2", "level 2", "l4"]),
    (3, ["senior", "sr", "lead", "tech lead", "team lead"]),
    (4, ["iii", "sde 3", "swe 3", "level 3", "l5"]),
    (5, ["staff", "principal", "architect", "engineering manager"]),
    (6, ["iv", "l6"]),
    (8, ["director", "head of", "vp", "vice president", "chief", "cto", "cio", "ciso"]),
]


@dataclass(frozen=True)
class Decision:
    kept: bool
    gate: str  # exclude | seniority | keep | role | other_role | no_role | years_asked
    word: str = ""  # the title word that decided it
    family: str = ""  # role family involved, if any
    min_years: int = 0  # seniority: years the title implies

    @property
    def reason(self) -> str:
        if self.gate == "exclude":
            return f"dropped: your exclude word '{self.word}'"
        if self.gate == "seniority":
            return f"dropped: too senior ('{self.word}' usually means {self.min_years}+ years)"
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

    @staticmethod
    def _first(title: str, patterns: list) -> tuple | None:
        for item in patterns:
            if item[-1].search(title):
                return item
        return None

    def check_years(self, title: str, summary: str = "") -> Decision | None:
        """A drop Decision if the job asks for more years than allowed, else None. keep words do not rescue it."""
        asked = years_asked(title, summary)
        limit = self.profile.experience_years + self.profile.advanced.years_slack
        if asked is not None and asked.years > limit:
            return Decision(False, "years_asked", word=asked.phrase, min_years=asked.years)
        return None

    def decide(self, title: str) -> Decision:
        if hit := self._first(title, self.exclude):
            return Decision(False, "exclude", word=hit[0])
        if hit := self._first(title, self.too_senior):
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


def filter_jobs(signals: list["Signal"], title_filter: TitleFilter) -> JobsResult:
    """Split job signals into kept and dropped, each with the Decision that says why."""
    result = JobsResult(kept=[], dropped=[])
    for signal in signals:
        decision = title_filter.decide(signal.title)
        if decision.kept:
            decision = title_filter.check_years(signal.title, signal.summary) or decision
        (result.kept if decision.kept else result.dropped).append((signal, decision))
    return result
