"""Read how many years of experience a job asks for, from its title and description.

A number of years only counts when "experience" / "exp" / "experienced" is within 6 words of it,
so "founded 10 years ago" or "18+ years old" never drop a job. When a text mentions several,
the smallest wins ("3+ years required, 5 preferred" -> 3): a missed drop costs one extra alert,
a wrong drop costs a real job.
"""

import re
from dataclasses import dataclass

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15,
}
MAX_YEARS = 20  # bigger numbers are not experience asks ("100 years of history")
CONTEXT_WORDS = 6

_NUM = r"(\d{1,2}(?:\.\d)?|" + "|".join(WORD_NUMBERS) + r")"  # 3, 3.5, three
_YEARS = re.compile(
    r"(?<![\w.])"
    r"(?:(?:at least|minimum(?: of)?|min\.?|over|more than)\s+)?"
    + _NUM
    + r"\s*(?:\+|plus)?\s*(?:(?:-|–|—|to)\s*" + _NUM + r"\s*\+?\s*)?"
    + r"(?:years?|yrs?)(?![a-z])",
    re.IGNORECASE,
)
_EXPERIENCE = re.compile(r"\b(?:experience[sd]?|exp)\b", re.IGNORECASE)


@dataclass(frozen=True)
class YearsAsked:
    years: int  # the minimum the job asks for
    phrase: str  # the words that said it, e.g. "3-5 years"


def _number(text: str) -> int:
    """'3' -> 3, '3.5' -> 3 (rounded down), 'three' -> 3."""
    if text[0].isdigit():
        return int(float(text))
    return WORD_NUMBERS[text.lower()]


def _near_experience(text: str, start: int, end: int) -> bool:
    before = text[:start].split()[-CONTEXT_WORDS:]
    after = text[end:].split()[:CONTEXT_WORDS]
    return bool(_EXPERIENCE.search(" ".join(before + after)))


def years_asked(*texts: str, title: str = "") -> YearsAsked | None:
    """The smallest experience ask found in any of the texts, or None.

    title: a job title. A number of years in a title is always an experience ask ("SRE - 7 to 10 years"), so
    there it needs no "experience" word nearby."""
    found: list[YearsAsked] = []
    for text, need_context in [(title, False)] + [(t, True) for t in texts]:
        for match in _YEARS.finditer(text or ""):
            years = _number(match.group(1))
            if years > MAX_YEARS or (need_context and not _near_experience(text, match.start(), match.end())):
                continue
            found.append(YearsAsked(years, " ".join(match.group(0).split())))
    return min(found, key=lambda f: f.years) if found else None
