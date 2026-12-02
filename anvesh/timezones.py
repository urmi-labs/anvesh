"""Time-zone limits in remote job posts ("Hiring GMT-8 to GMT+2", Himalayas timezoneRestrictions).

A job is dropped only when it clearly states which UTC offsets it hires in and the user's offset is more than
profile advanced.timezone_slack hours (default 1) outside them. Only explicit UTC/GMT offsets in the text are
read: a range ("UTC-5 to UTC+1", "GMT-8 - GMT+2", "between UTC−3 and UTC+3") or a plus/minus form
("UTC+1 ± 3 hours", "CET +/- 2" is NOT read: zone names like EST/CET are left out on purpose, they are too
often only meeting-time hints). A single offset alone ("we are in UTC+1") says nothing about who can apply.

The user's offset: profile utc_offset, else COUNTRY_UTC for countries with one time zone; countries with
several (United States, Canada, Australia, Brazil, Mexico, Indonesia) need utc_offset set, otherwise no check.
"""

import re

COUNTRY_UTC: dict[str, float] = {  # standard time, no daylight saving
    "india": 5.5, "sri lanka": 5.5, "nepal": 5.75, "pakistan": 5, "bangladesh": 6, "united arab emirates": 4,
    "qatar": 3, "saudi arabia": 3, "turkey": 3, "kenya": 3, "israel": 2, "egypt": 2, "south africa": 2,
    "nigeria": 1, "morocco": 1, "united kingdom": 0, "ireland": 0, "portugal": 0, "iceland": 0,
    "germany": 1, "france": 1, "spain": 1, "italy": 1, "netherlands": 1, "belgium": 1, "luxembourg": 1,
    "switzerland": 1, "austria": 1, "poland": 1, "czechia": 1, "slovakia": 1, "hungary": 1, "slovenia": 1,
    "croatia": 1, "serbia": 1, "bosnia": 1, "montenegro": 1, "north macedonia": 1, "albania": 1, "malta": 1,
    "denmark": 1, "norway": 1, "sweden": 1, "finland": 2, "estonia": 2, "latvia": 2, "lithuania": 2,
    "greece": 2, "romania": 2, "bulgaria": 2, "moldova": 2, "ukraine": 2, "cyprus": 2,
    "vietnam": 7, "thailand": 7, "singapore": 8, "malaysia": 8, "philippines": 8, "china": 8, "hong kong": 8,
    "taiwan": 8, "japan": 9, "south korea": 9, "new zealand": 12,
    "argentina": -3, "uruguay": -3, "chile": -4, "colombia": -5, "peru": -5, "costa rica": -6,
}

_SIGN = r"[+\-−–]"
OFFSET = rf"(?:utc|gmt)\s*({_SIGN})\s*(\d{{1,2}})(?::(\d{{2}}))?"
RANGE = re.compile(rf"{OFFSET}\s*(?:to|-|–|—|and|through|until)\s*(?:utc|gmt)?\s*({_SIGN})\s*(\d{{1,2}})(?::(\d{{2}}))?",
                   re.IGNORECASE)
PLUS_MINUS = re.compile(rf"{OFFSET}\s*(?:±|\+/-|\+-|plus or minus)\s*(\d{{1,2}})", re.IGNORECASE)
ZERO_RANGE = re.compile(rf"(?:utc|gmt)\s*(?:to|-|–|and)\s*(?:utc|gmt)\s*({_SIGN})\s*(\d{{1,2}})", re.IGNORECASE)


def _hours(sign: str, hours: str, minutes: str | None) -> float:
    value = int(hours) + (int(minutes) / 60 if minutes else 0)
    return -value if sign in "-−–" else value


def ranges_in(text: str) -> list[tuple[float, float]]:
    """Every UTC offset range stated in the text, as (low, high) hours."""
    found = []
    for m in RANGE.finditer(text):
        a, b = _hours(m[1], m[2], m[3]), _hours(m[4], m[5], m[6])
        found.append((min(a, b), max(a, b)))
    for m in PLUS_MINUS.finditer(text):
        centre = _hours(m[1], m[2], m[3])
        found.append((centre - int(m[4]), centre + int(m[4])))
    for m in ZERO_RANGE.finditer(text):  # "GMT to GMT+3"
        other = _hours(m[1], m[2], None)
        found.append((min(0.0, other), max(0.0, other)))
    return [r for r in found if -12 <= r[0] <= r[1] <= 14]


def user_offset(profile) -> float | None:
    if profile.utc_offset is not None:
        return profile.utc_offset
    return COUNTRY_UTC.get(profile.based_in)


def outside(user: float, slack: float, ranges: list[tuple[float, float]] = (),
            offsets: tuple[float, ...] = ()) -> str | None:
    """A plain reason if the user's offset is outside every stated range / listed offset, else None."""
    if ranges and not any(low - slack <= user <= high + slack for low, high in ranges):
        return "hires in " + ", ".join(f"{fmt(low)} to {fmt(high)}" for low, high in ranges)
    if offsets and not any(abs(o - user) <= slack for o in offsets):
        return f"hires in {fmt(min(offsets))} to {fmt(max(offsets))}"
    return None


def fmt(hours: float) -> str:
    sign = "-" if hours < 0 else "+"
    whole, rest = divmod(abs(hours) * 60, 60)
    return f"UTC{sign}{int(whole)}" + (f":{int(rest):02d}" if rest else "")
