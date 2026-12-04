"""Time-zone limits in remote job posts ("Hiring GMT-8 to GMT+2", Himalayas timezoneRestrictions).

A job is dropped only when it clearly states which UTC offsets it hires in and the user's offset is more than
profile advanced.timezone_slack hours (default 1) outside them. Only explicit UTC/GMT offsets in the text are
read: a range ("UTC-5 to UTC+1", "GMT-8 - GMT+2", "between UTC−3 and UTC+3") or a plus/minus form
("UTC+1 ± 3 hours", "CET +/- 2" is NOT read: zone names like EST/CET are left out on purpose, they are too
often only meeting-time hints). A single offset alone ("we are in UTC+1") says nothing about who can apply.
Since 2026-12-04 three zone-name forms ARE read, because they state a hiring window, not a meeting time:
"CET ±2h" (zone plus/minus hours), "EST to PST" / "(EST/PST)" (zone to zone), and "US time zones",
"European working hours" (a region's time zones or hours). A bare zone name alone still counts for nothing.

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


ZONES: dict[str, float] = {  # named zones -> standard UTC offset (summer names map to their own offset)
    "gmt": 0, "utc": 0, "wet": 0, "bst": 1, "cet": 1, "cest": 2, "eet": 2, "eest": 3, "msk": 3,
    "est": -5, "edt": -4, "et": -5, "cst": -6, "cdt": -5, "ct": -6, "mst": -7, "mdt": -6, "mt": -7,
    "pst": -8, "pdt": -7, "pt": -8, "akst": -9, "hst": -10, "brt": -3, "art": -3,
    "sgt": 8, "hkt": 8, "jst": 9, "kst": 9, "aest": 10, "aedt": 11, "nzst": 12,
}
_ZONE = r"\b(" + "|".join(sorted(ZONES, key=len, reverse=True)) + r")\b"
NAMED_PLUS_MINUS = re.compile(rf"{_ZONE}\s*(?:±|\+/-|\+-|plus or minus)\s*(\d{{1,2}})", re.IGNORECASE)
NAMED_RANGE = re.compile(rf"{_ZONE}\s*(?:/|to|-|–|—|through|and)\s*{_ZONE}", re.IGNORECASE)
REGION_HOURS: dict[str, tuple[float, float]] = {
    "us": (-10, -4), "u.s.": (-10, -4), "usa": (-10, -4), "united states": (-10, -4), "american": (-10, -4),
    "north american": (-10, -4), "north america": (-10, -4), "americas": (-10, -3), "canadian": (-8, -3.5),
    "european": (-1, 3), "europe": (-1, 3), "eu": (-1, 3), "uk": (0, 1), "emea": (-1, 4), "latam": (-6, -3),
    "apac": (5, 12), "asia": (5, 9), "australian": (8, 11),
}
REGION_ZONE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(REGION_HOURS, key=len, reverse=True)) + r")\b"
    r"(?:\s+\(?[a-z/ ,]{0,25}\)?)?\s+(?:time\s*zones?|timezones?|working hours|business hours|work hours)",
    re.IGNORECASE,
)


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
    for m in NAMED_PLUS_MINUS.finditer(text):  # "CET ±2h"; "UTC+1 ± 3" is PLUS_MINUS above
        if m[1].lower() in ("gmt", "utc"):
            continue
        centre = ZONES[m[1].lower()]
        found.append((centre - int(m[2]), centre + int(m[2])))
    for m in NAMED_RANGE.finditer(text):  # "EST to PST", "(EST/PST)"; GMT/UTC have exact rules above
        if {m[1].lower(), m[2].lower()} & {"gmt", "utc"}:
            continue
        a, b = ZONES[m[1].lower()], ZONES[m[2].lower()]
        found.append((min(a, b), max(a, b)))
    for m in REGION_ZONE.finditer(text):  # "US time zones", "European working hours"
        found.append(REGION_HOURS[m[1].lower()])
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
