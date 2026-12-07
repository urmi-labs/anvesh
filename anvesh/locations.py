"""Countries and regions: turn a job's location text into places, and say which regions hold a country.

Location texts are what job sources write: "US Only", "Europe", "Netherlands, Portugal",
"Anywhere in the World", "LATAM, Europe". No cities: a city ("Toronto") is not recognised, and the
location counts as unclear. The catalogue is maintained here, by the project, like the role families.
"""

import difflib
import re
from dataclasses import dataclass, field

# Canonical country names, each with the other ways sources write it.
COUNTRIES: dict[str, list[str]] = {
    "india": ["india", "bharat"],
    "united states": ["united states", "united states of america", "usa", "us", "u.s.", "u.s.a.", "america"],
    "canada": ["canada"],
    "mexico": ["mexico", "méxico"],
    "united kingdom": ["united kingdom", "uk", "u.k.", "great britain", "britain", "gb", "england", "scotland", "wales"],
    "ireland": ["ireland"],
    "germany": ["germany", "deutschland"],
    "france": ["france"],
    "netherlands": ["netherlands", "the netherlands", "holland"],
    "belgium": ["belgium"],
    "luxembourg": ["luxembourg"],
    "spain": ["spain", "españa"],
    "portugal": ["portugal"],
    "italy": ["italy"],
    "greece": ["greece"],
    "cyprus": ["cyprus"],
    "malta": ["malta"],
    "austria": ["austria"],
    "switzerland": ["switzerland"],
    "poland": ["poland"],
    "czechia": ["czechia", "czech republic"],
    "slovakia": ["slovakia"],
    "hungary": ["hungary"],
    "romania": ["romania"],
    "bulgaria": ["bulgaria"],
    "croatia": ["croatia"],
    "slovenia": ["slovenia"],
    "serbia": ["serbia"],
    "bosnia": ["bosnia", "bosnia and herzegovina"],
    "albania": ["albania"],
    "north macedonia": ["north macedonia", "macedonia"],
    "montenegro": ["montenegro"],
    "estonia": ["estonia"],
    "latvia": ["latvia"],
    "lithuania": ["lithuania"],
    "finland": ["finland"],
    "sweden": ["sweden"],
    "norway": ["norway"],
    "denmark": ["denmark"],
    "iceland": ["iceland"],
    "ukraine": ["ukraine"],
    "moldova": ["moldova"],
    "turkey": ["turkey", "türkiye", "turkiye"],
    "israel": ["israel"],
    "united arab emirates": ["united arab emirates", "uae", "dubai", "abu dhabi"],
    "saudi arabia": ["saudi arabia", "ksa"],
    "qatar": ["qatar"],
    "egypt": ["egypt"],
    "nigeria": ["nigeria"],
    "kenya": ["kenya"],
    "south africa": ["south africa"],
    "morocco": ["morocco"],
    "brazil": ["brazil", "brasil"],
    "argentina": ["argentina"],
    "chile": ["chile"],
    "colombia": ["colombia"],
    "peru": ["peru"],
    "uruguay": ["uruguay"],
    "costa rica": ["costa rica"],
    "china": ["china"],
    "japan": ["japan"],
    "south korea": ["south korea", "korea"],
    "singapore": ["singapore"],
    "malaysia": ["malaysia"],
    "indonesia": ["indonesia"],
    "philippines": ["philippines"],
    "vietnam": ["vietnam", "viet nam"],
    "thailand": ["thailand"],
    "pakistan": ["pakistan"],
    "bangladesh": ["bangladesh"],
    "sri lanka": ["sri lanka"],
    "nepal": ["nepal"],
    "hong kong": ["hong kong"],
    "taiwan": ["taiwan"],
    "australia": ["australia"],
    "new zealand": ["new zealand"],
}

EUROPE = {
    "united kingdom", "ireland", "germany", "france", "netherlands", "belgium", "luxembourg", "spain", "portugal",
    "italy", "greece", "cyprus", "malta", "austria", "switzerland", "poland", "czechia", "slovakia", "hungary",
    "romania", "bulgaria", "croatia", "slovenia", "serbia", "bosnia", "albania", "north macedonia", "montenegro",
    "estonia", "latvia", "lithuania", "finland", "sweden", "norway", "denmark", "iceland", "ukraine", "moldova",
    "turkey",
}
EU = EUROPE - {"united kingdom", "switzerland", "serbia", "bosnia", "albania", "north macedonia", "montenegro",
               "norway", "iceland", "ukraine", "moldova", "turkey"}
MIDDLE_EAST = {"israel", "united arab emirates", "saudi arabia", "qatar", "turkey", "egypt"}
AFRICA = {"egypt", "nigeria", "kenya", "south africa", "morocco"}
LATAM = {"mexico", "brazil", "argentina", "chile", "colombia", "peru", "uruguay", "costa rica"}
ASIA = {"india", "china", "japan", "south korea", "singapore", "malaysia", "indonesia", "philippines", "vietnam",
        "thailand", "pakistan", "bangladesh", "sri lanka", "nepal", "hong kong", "taiwan"}
OCEANIA = {"australia", "new zealand"}

# Canonical region -> its countries, and the ways sources write it.
REGIONS: dict[str, tuple[set[str], list[str]]] = {
    "europe": (EUROPE, ["europe", "european"]),
    "eu": (EU, ["eu", "european union", "eea"]),
    "north america": ({"united states", "canada", "mexico"}, ["north america"]),
    "americas": ({"united states", "canada", "mexico"} | LATAM, ["americas", "the americas", "amer", "amers"]),
    "latam": (LATAM, ["latam", "latin america", "south america", "central america"]),
    "emea": (EUROPE | MIDDLE_EAST | AFRICA, ["emea"]),
    "middle east": (MIDDLE_EAST, ["middle east", "mena", "gcc"]),
    "africa": (AFRICA, ["africa"]),
    "asia": (ASIA, ["asia", "south asia", "southeast asia"]),
    "apac": (ASIA | OCEANIA, ["apac", "asia pacific", "asia-pacific"]),
    "oceania": (OCEANIA, ["oceania", "anz"]),
}

# Cities that careers boards write without a country ("San Francisco", "Bengaluru"). Without this table a
# city-only location was "unclear" and kept, so US onsite jobs reached users in India (2026-12-07).
CITIES: dict[str, list[str]] = {
    "united states": ["san francisco", "sf", "san francisco bay area", "bay area", "sf bay area", "palo alto",
                      "menlo park", "mountain view", "sunnyvale", "san jose", "santa clara", "redwood city",
                      "san mateo", "cupertino", "oakland", "berkeley", "south san francisco", "los angeles", "la",
                      "san diego", "santa monica", "irvine", "seattle", "bellevue", "redmond", "kirkland",
                      "portland", "new york", "new york city", "nyc", "brooklyn", "manhattan", "boston",
                      "boston area", "cambridge ma", "somerville", "chicago", "austin", "dallas", "houston",
                      "denver", "boulder", "atlanta", "miami", "washington dc", "washington d.c.", "arlington",
                      "philadelphia", "pittsburgh", "salt lake city", "phoenix", "minneapolis", "detroit",
                      "raleigh", "durham", "nashville", "columbus", "baltimore", "princeton", "jersey city",
                      "hoboken", "sacramento", "las vegas", "st. louis", "kansas city", "charlotte", "tampa",
                      "orlando", "new haven", "ann arbor", "madison", "reston", "mclean", "herndon", "plano",
                      "fremont", "milpitas", "emeryville", "hawthorne", "el segundo", "torrance", "long beach",
                      # states, as written after a city ("Sunnyvale, California"); Georgia is a country too
                      "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut", "florida", "hawaii", "idaho", "illinois", "iowa", "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan", "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada", "new hampshire", "new jersey", "new mexico", "north carolina", "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont", "virginia", "washington state", "west virginia", "wisconsin", "wyoming"],
    # states, written after a city ("Sunnyvale, California"); Georgia and Washington stay out (country, city)
    "canada": ["toronto", "vancouver", "montreal", "montréal", "ottawa", "waterloo", "calgary", "edmonton"],
    "united kingdom": ["london", "manchester", "edinburgh", "cambridge uk", "oxford", "bristol", "birmingham",
                       "leeds", "glasgow", "belfast", "reading"],
    "ireland": ["dublin", "cork", "galway"],
    "germany": ["berlin", "munich", "münchen", "hamburg", "frankfurt", "cologne", "köln", "stuttgart",
                "düsseldorf", "heidelberg", "freiburg", "karlsruhe", "leipzig"],
    "france": ["paris", "lyon", "toulouse", "nice", "grenoble"],
    "netherlands": ["amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague", "delft"],
    "switzerland": ["zurich", "zürich", "geneva", "lausanne", "basel", "zug", "bern"],
    "spain": ["madrid", "barcelona", "valencia"],
    "portugal": ["lisbon", "lisboa", "porto"],
    "italy": ["milan", "milano", "rome", "turin"],
    "poland": ["warsaw", "krakow", "kraków", "wroclaw", "wrocław", "gdansk"],
    "sweden": ["stockholm", "gothenburg", "malmö"],
    "denmark": ["copenhagen"],
    "norway": ["oslo"],
    "finland": ["helsinki"],
    "austria": ["vienna", "wien"],
    "czechia": ["prague"],
    "belgium": ["brussels", "antwerp"],
    "estonia": ["tallinn"],
    "israel": ["tel aviv", "tel aviv-yafo", "jerusalem", "haifa", "herzliya"],
    "united arab emirates": ["dubai", "abu dhabi"],
    "saudi arabia": ["riyadh", "jeddah"],
    "india": ["bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "chennai", "delhi", "new delhi", "gurugram",
              "gurgaon", "noida", "kolkata", "ahmedabad", "jaipur", "kochi", "trivandrum", "thiruvananthapuram",
              "chandigarh", "indore", "coimbatore", "nagpur", "mohali", "bhubaneswar", "vadodara", "ncr",
              "delhi ncr", "navi mumbai", "thane", "mysore", "mysuru", "vizag", "visakhapatnam", "surat",
              "karnataka", "maharashtra", "telangana", "tamil nadu", "kerala", "gujarat", "haryana", "uttar pradesh", "west bengal", "rajasthan", "madhya pradesh", "odisha", "andhra pradesh", "punjab", "goa"],
    "singapore": ["singapore"],
    "japan": ["tokyo", "osaka", "kyoto"],
    "south korea": ["seoul"],
    "china": ["beijing", "shanghai", "shenzhen", "hangzhou"],
    "hong kong": ["hong kong"],
    "taiwan": ["taipei"],
    "australia": ["sydney", "melbourne", "brisbane", "perth", "canberra"],
    "new zealand": ["auckland", "wellington"],
    "brazil": ["são paulo", "sao paulo", "rio de janeiro"],
    "mexico": ["mexico city", "guadalajara", "monterrey"],
    "argentina": ["buenos aires"],
    "colombia": ["bogota", "bogotá", "medellin", "medellín"],
    "indonesia": ["jakarta"],
    "vietnam": ["ho chi minh city", "hanoi"],
    "philippines": ["manila"],
    "malaysia": ["kuala lumpur"],
    "nigeria": ["lagos"],
    "kenya": ["nairobi"],
    "south africa": ["cape town", "johannesburg"],
    "egypt": ["cairo"],
    "turkey": ["istanbul"],
}

ANYWHERE = ["anywhere in the world", "anywhere", "worldwide", "world wide", "global", "globally", "international",
            "remote worldwide", "work from anywhere"]

# Words around a place name that do not change where the job is ("US Only", "Remote - Europe").
NOISE = re.compile(r"\b(only|remote|fully|based|in|the|from|within|residents?|candidates?|timezones?|"
                   r"time zones?|hybrid|on-?site|office|hq|headquarters|metro|greater|area)\b", re.IGNORECASE)
# "San Francisco, CA" / "New York, NY": a place followed by a US state code (upper case, as written in job ads).
# DE and IN are left out: "Berlin, DE" and "Pune, IN" mean Germany and India far more often than Delaware / Indiana.
US_CITY_STATE = re.compile(
    r"[A-Za-z][A-Za-z .'-]*,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DC|FL|GA|HI|ID|IL|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|"
    r"NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b(?![a-z.])")
SPLIT = re.compile(r"\s*(?:,|;|/|\||\+|&|\band\b|\bor\b)\s*", re.IGNORECASE)

# Source `region` codes from sources.yaml, used when a job states no readable location.
SOURCE_REGIONS = {"IN": "india", "US": "united states", "GB": "united kingdom", "UK": "united kingdom",
                  "EU": "europe", "DE": "germany", "CA": "canada", "AU": "australia", "SG": "singapore"}


def _lookup() -> dict[str, str]:
    table: dict[str, str] = {}
    for name, (_, words) in REGIONS.items():
        for word in words:
            table[word] = name
    for name, words in COUNTRIES.items():
        for word in words:
            table[word] = name
    return table


_NAMES = _lookup()  # countries and regions: what a user may write in profile.yaml (cities are not used there)
# Job locations also understand cities ("San Francisco", "Bengaluru"); a country or region of the same name wins.
_JOB_NAMES = {**{word: name for name, words in CITIES.items() for word in words}, **_NAMES}


def _clean(part: str) -> str:
    part = part.replace("(", " ").replace(")", " ")  # "Remote (EMEA)" -> "remote emea"
    part = NOISE.sub(" ", part.lower())
    return " ".join(re.sub(r"[^\w.\s-]", " ", part).replace(" - ", " ").split()).strip(" .-")


@dataclass(frozen=True)
class Places:
    """What a location text says. Empty `places` and not `anywhere` = unclear."""

    places: frozenset[str] = frozenset()  # canonical country and region names
    anywhere: bool = False
    unknown: tuple[str, ...] = field(default_factory=tuple)  # parts not recognised ("toronto")

    @property
    def unclear(self) -> bool:
        return not self.places and not self.anywhere


def parse_places(text: str) -> Places:
    """'US Only' -> {united states}; 'LATAM, Europe' -> {latam, europe}; 'Anywhere in the World' -> anywhere."""
    lowered = " ".join((text or "").lower().split())
    if not lowered:
        return Places()
    if any(re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", lowered) for word in ANYWHERE):
        return Places(anywhere=True)
    places, unknown = set(), []
    for part in SPLIT.split(lowered):
        cleaned = _clean(part)
        if not cleaned:
            continue
        name = _JOB_NAMES.get(cleaned)
        if name:
            places.add(name)
            continue
        found = _names_inside(cleaned)  # "san francisco united states", "boston area"
        if found:
            places |= found
        else:
            unknown.append(cleaned)
    if US_CITY_STATE.search(text or ""):
        places.add("united states")
    return Places(frozenset(places), False, tuple(unknown))


_BY_LENGTH = sorted(_JOB_NAMES, key=len, reverse=True)


def _names_inside(part: str) -> set[str]:
    """Known names written inside a longer part, longest first, whole words only (never "us" in "campus").
    Names of one or two letters ("la", "sf", "us", "uk") only count as the whole part, not inside one."""
    found, rest = set(), f" {part} "
    for word in _BY_LENGTH:
        if len(word) <= 2:
            continue
        pattern = rf"(?<![\w]){re.escape(word)}(?![\w])"
        if re.search(pattern, rest):
            found.add(_JOB_NAMES[word])
            rest = re.sub(pattern, " ", rest)
    return found


def countries_of(place: str) -> set[str]:
    """A country -> {itself}; a region -> its countries."""
    if place in REGIONS:
        return set(REGIONS[place][0])
    return {place}


def covers(places: Places, country: str) -> bool:
    """True if a job located at `places` is open to someone in `country`."""
    return places.anywhere or any(country in countries_of(p) for p in places.places)


def check_place_names(names: list[str], countries_only: bool = False, allow: tuple[str, ...] = ()) -> list[str]:
    """Canonical names for what a user typed ("UK" -> "united kingdom"). Raises ValueError naming every
    unknown one, with "did you mean ...?" where a close name exists."""
    out, problems = [], []
    for name in names:
        key = " ".join(name.lower().split())
        if key in allow:
            out.append(key)
            continue
        place = _NAMES.get(key)
        if place and (not countries_only or place in COUNTRIES):
            out.append(place)
            continue
        choices = list(COUNTRIES) if countries_only else list(_NAMES) + list(allow)
        guess = difflib.get_close_matches(key, choices, n=1, cutoff=0.75)
        kind = "a country" if countries_only else "a country, region or 'remote'"
        problems.append(f"'{name}' is not {kind}" + (f" (did you mean {guess[0]}?)" if guess else ""))
    if problems:
        raise ValueError("; ".join(problems) + ". Cities are not used: write the country")
    return out


def known_place(name: str) -> str | None:
    """Canonical name for a country or region the user typed ("UK" -> "united kingdom"), or None."""
    return _NAMES.get(" ".join(name.lower().split()))


# --- visa sponsorship in a job ad ----------------------------------------------------------------

_NO_SPONSOR = re.compile(
    r"\b(no|not|without|unable to|cannot|can ?not|can't|won't|will not|do(?:es)? not|don't|doesn't)\b"
    r"[\w\s,()-]{0,40}?\b(sponsor\w*|visa\w*|relocat\w*)\b"
    r"|\bmust (already )?(have|hold) (the |a |full )?(right|authori[sz]ation|permit) to work\b"
    r"|\bnot eligible for (visa )?sponsorship\b",
    re.IGNORECASE,
)
_SPONSOR = re.compile(
    r"\bvisa[- ]?sponsor\w*|\bsponsor\w*\s+(your\s+|a\s+|the\s+|work\s+)?(visa|work permit|blue card)\b"
    r"|\bwe (will |can |do )?sponsor\b|\brelocation (support|package|assistance|bonus|help|allowance|provided)\b"
    r"|\b(support|help|assist)\w* (with |you with )?(your )?relocation\b|\bblue card\b",
    re.IGNORECASE,
)


def mentions_sponsorship(*texts: str) -> bool:
    """True if the ad offers visa sponsorship or relocation help, and never says it does not."""
    text = " ".join(t for t in texts if t)
    if _NO_SPONSOR.search(text):
        return False
    return bool(_SPONSOR.search(text))


# --- citizenship or security clearance in a job ad -----------------------------------------------
# A job that needs a country's citizenship or security clearance is closed to anyone from elsewhere: no visa
# sponsorship can fix it. (country, pattern); country None = a clearance of the job's own country.
_CLEARANCE: list[tuple[str | None, re.Pattern]] = [
    ("united states", re.compile(
        r"\b(u\.?s\.?|united states|american)\s+(citizen\w*|nationals?|persons?)\b"
        r"|\bcitizens? of the (u\.?s\.?a?|united states)\b|\bgreen card (holders?|required)\b|\bitar\b"
        r"|\bts\s*/\s*sci\b|\btop[- ]secret\b|\b(active )?secret clearance\b|\bpublic trust\b"
        r"|\bdod (secret |security )?clearance\b|\bpolygraph\b",
        re.IGNORECASE)),
    ("united kingdom", re.compile(
        r"\b(sc|dv|nppv)[- ]?(clearance|cleared|clearable)\b|\b(uk|british) (nationals?|citizens?)( only)?\b",
        re.IGNORECASE)),
    (None, re.compile(
        r"\bsecurity clearance\b|\bclearance (is )?required\b|\b(obtain|hold|maintain)\s+(a |an |the )?(\w+ )?clearance\b",
        re.IGNORECASE)),
]
_NO_CLEARANCE = re.compile(
    r"\b(no|without)\s+(\w+\s+){0,2}?(clearance|citizenship)\b"
    r"|\b(do(es)?n't|do(es)? not) (need|require) (a |an |any )?(\w+ )?(clearance|citizenship)\b"
    r"|\b(clearance|citizenship) (is )?not (required|needed|necessary)\b",
    re.IGNORECASE,
)


def clearance_needed(*texts: str) -> tuple[str | None, str] | None:
    """(country or None, the phrase) if the ad needs a citizenship or security clearance, else None.
    None also when the ad says none is needed ("no clearance required")."""
    text = " ".join(t for t in texts if t)
    if not text or _NO_CLEARANCE.search(text):
        return None
    for country, pattern in _CLEARANCE:
        if hit := pattern.search(text):
            return country, hit.group(0)
    return None



# --- where the ad says you must live (2026-12-04): "Remote" in the location, "must be based in the US" below ---
_PLACE = r"(?:the\s+)?([a-z][a-z ,.&/'-]{1,60}?)"
_END = r"(?=[.;:!?)\n]|$|,?\s+(?:only|and\s+(?:have|be|are)|with|who|to\s|for\s|as\s|at\s|we\s|you\s|is\b|are\b|"
_END += r"required|needed|preferred|without|from\s))"
_RESIDENCY = [
    re.compile(r"\b(?:must|need to|needs to|required to|have to|has to|should|will need to)\s+(?:be\s+)?(?:currently\s+)?"
               r"(?:based|located|residing|reside|living|live|a resident)\s+(?:in|within|of)\s+" + _PLACE + _END, re.I),
    re.compile(r"\b(?:only|exclusively)\s+(?:open\s+to|for|accepting|considering|hiring)\s+(?:candidates|applicants|people|"
               r"residents|talent)\s+(?:who\s+(?:are|live)\s+)?(?:based|located|residing|living)?\s*(?:in|within|from)\s+"
               + _PLACE + _END, re.I),
    re.compile(r"\b(?:open|available)\s+(?:only\s+)?to\s+(?:candidates|applicants|residents)\s+(?:based|located|residing|living)?"
               r"\s*(?:in|within|of)\s+" + _PLACE + _END, re.I),
    re.compile(r"\b(?:authori[sz]ed|eligible|legally\s+(?:able|allowed|authori[sz]ed|permitted))\s+to\s+work\s+"
               r"(?:full[- ]time\s+)?in\s+" + _PLACE + _END, re.I),
    re.compile(r"\b(?:work\s+authori[sz]ation|right\s+to\s+work|work\s+permit)\s+(?:in|for)\s+" + _PLACE + _END, re.I),
    re.compile(r"\b([a-z][a-z.-]*(?: [a-z][a-z.-]*){0,2}?)[- ](?:based\s+)?(?:residents?|citizens?|candidates|applicants)"
               r"\s+only\b", re.I),
]


def residency_required(*texts: str) -> tuple[Places, str] | None:
    """(where, the phrase) if the ad says the hire must live / be allowed to work somewhere, else None.
    Only phrases whose place is recognised count ("must be based in the US"); "must be based in a great team"
    parses to nothing and is ignored. Several such phrases are joined (any of them is enough for the user)."""
    text = "\n".join(t for t in texts if t)  # a line break keeps a title from running into the description
    found, phrases = set(), []
    anywhere = False
    for i, pattern in enumerate(_RESIDENCY):
        for m in pattern.finditer(text):
            places = parse_places(m.group(1))
            if places.unclear and i == len(_RESIDENCY) - 1:  # "... only": "Open to EU citizens only" -> try "EU"
                words = m.group(1).split()
                places = next((p for k in range(1, len(words)) if not (p := parse_places(" ".join(words[k:]))).unclear),
                              places)
            if places.unclear:
                continue
            anywhere = anywhere or places.anywhere
            found |= places.places
            phrases.append(" ".join(m.group(0).split()))
    if not phrases:
        return None
    return Places(frozenset(found), anywhere=anywhere), "; ".join(dict.fromkeys(phrases))
