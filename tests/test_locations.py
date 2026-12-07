"""Location session: reading where a job is, and judging it against the profile."""

from datetime import UTC, datetime, timedelta

import pytest

from anvesh.adapters.json_api import parse_records
from anvesh.adapters.rss import parse_feed
from anvesh.config import ConfigError, DigestSettings, Source
from anvesh.digest import job_line
from anvesh.locations import COUNTRIES, REGIONS, covers, known_place, mentions_sponsorship, parse_places
from anvesh.profile import Profile, load_profile
from anvesh.signals import Signal
from anvesh.state import to_iso
from anvesh.titles import TitleFilter, filter_jobs

NOW = datetime(2026, 11, 29, 14, 0, tzinfo=UTC)


def json_source(**fields):
    return Source.model_validate({
        "name": "board", "adapter": "json_api", "url": "https://b.example/api", "kind": "job", "items": "jobs",
        "fields": {"title": "t", "link": "u", **fields},
    })


def test_json_location_text_list_and_remote_flag():
    data = {"jobs": [
        {"t": "SRE", "u": "https://b/1", "geo": "Europe", "rem": True},
        {"t": "SRE", "u": "https://b/2", "geo": ["USA", "Canada"], "rem": "false"},
        {"t": "SRE", "u": "https://b/3"},
    ]}
    one, two, three = parse_records(json_source(location="geo", remote="rem"), data, NOW)
    assert (one.location, one.remote) == ("Europe", True)
    assert (two.location, two.remote) == ("USA, Canada", False)
    assert (three.location, three.remote) == ("", None)


def test_rss_location_tag():
    feed = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>W</title>
<item><title>Knack: Cloud Engineer</title><link>https://w.example/1</link><region>Anywhere in the World</region></item>
</channel></rss>"""
    source = Source(name="wwr", adapter="rss", url="https://w.example/rss", kind="job",
                    company_prefix=True, location_tag="region")
    [job] = parse_feed(source, feed)
    assert (job.company, job.title, job.location) == ("Knack", "Cloud Engineer", "Anywhere in the World")
    plain = Source(name="wwr", adapter="rss", url="https://w.example/rss", kind="job")
    assert parse_feed(plain, feed)[0].location == ""


def test_job_line_shows_location():
    job = Signal("jobicy", "SRE", "https://j/1", "J", to_iso(NOW - timedelta(hours=4)), "REMOTE",
                 kind="job", company="Nebius", location="Europe")
    assert job_line(job, DigestSettings(layout="compact"), NOW).endswith("SRE</a> · Nebius · Europe · 4h ago · jobicy")


# --- step 2: catalogue ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, places",
    [  # real texts from jobicy, remoteok and WWR on 2026-11-29
        ("USA", {"united states"}), ("US Only", {"united states"}), ("USA Only", {"united states"}),
        ("UK Only", {"united kingdom"}), ("Europe Only", {"europe"}), ("Europe, Israel", {"europe", "israel"}),
        ("Netherlands, Portugal", {"netherlands", "portugal"}), ("LATAM, Europe", {"latam", "europe"}),
        ("Türkiye", {"turkey"}), ("UAE", {"united arab emirates"}), ("Latin America", {"latam"}),
        ("North America Only", {"north america"}), ("Asia", {"asia"}), ("Remote (EMEA)", {"emea"}),
        ("Remote - India", {"india"}), ("Berlin, Germany", {"germany"}),
    ],
)
def test_parse_places(text, places):
    assert set(parse_places(text).places) == places


def test_anywhere_unclear_and_unknown():
    assert parse_places("Anywhere in the World").anywhere
    assert parse_places("Worldwide").anywhere
    town = parse_places("Smallville")
    assert town.unclear and town.unknown == ("smallville",)
    assert parse_places("Toronto").places == {"canada"}  # cities are read in job locations (2026-12-07)
    assert parse_places("").unclear


@pytest.mark.parametrize(
    "text, india",
    [("Asia", True), ("APAC", True), ("India, Singapore", True), ("Anywhere in the World", True),
     ("Europe", False), ("EMEA", False), ("US Only", False), ("Toronto", False)],
)
def test_covers_india(text, india):
    assert covers(parse_places(text), "india") is india


def test_catalogue_consistent():
    countries = set(COUNTRIES)
    for name, (members, _) in REGIONS.items():
        assert members <= countries, name
    assert known_place("UK") == "united kingdom" and known_place("Europe") == "europe"
    assert known_place("Atlantis") is None


def test_no_short_alias_clash():
    # "in", "de", "ca" as aliases would turn normal words into countries
    for word in ("in", "de", "ca", "na", "sea"):
        assert known_place(word) is None


# --- step 3: the rule --------------------------------------------------------------------------



def me(**changes) -> TitleFilter:
    data = {"roles": ["devops", "sre"], "experience_years": 1, "based_in": "india",
            "locations": ["india", "remote"], "visa": True}
    data.update(changes)
    return TitleFilter(Profile.model_validate(data))


def jobat(location="", region="REMOTE", remote=None, summary=""):
    return Signal("board", "Site Reliability Engineer", f"https://j/{location}{region}{remote}{summary[:9]}", "B",
                  None, region, summary=summary, kind="job", location=location, remote=remote)


@pytest.mark.parametrize(
    "job, kept, note",
    [
        (jobat("Europe"), False, "remote, limited to Europe"),  # the Nebius job of 2026-11-29
        (jobat("US Only"), False, "remote, limited to US Only"),
        (jobat("Anywhere in the World"), True, ""),
        (jobat("APAC"), True, ""),
        (jobat("Asia"), True, ""),
        (jobat("Remote - India"), True, ""),
        (jobat("Smallville"), True, ""),  # unknown town on a remote board: kept, shown as written
        (jobat("Toronto"), False, "remote, limited to Toronto"),  # a known city: Canada
        (jobat("", region="GLOBAL"), True, ""),  # hn_jobs: no location at all
        (jobat("Karlsruhe", region="EU", remote=False), False, "onsite in Karlsruhe, no visa sponsorship mentioned"),
        (jobat("Karlsruhe", region="EU", remote=False, summary="We offer visa sponsorship."), True, ""),
        (jobat("Berlin", region="EU", remote=False, summary="We cannot offer visa sponsorship."), False,
         "onsite in Berlin, no visa sponsorship mentioned"),
        (jobat("Berlin", region="EU", remote=True), False, "remote, limited to Berlin"),
        (jobat("Bengaluru, India", region="GLOBAL", remote=False), True, ""),  # onsite at home, india listed
    ],
)
def test_location_rule_for_india_with_visa(job, kept, note):
    decision = me().check_location(job)
    assert (decision is None) is kept
    if decision is not None:
        assert decision.note == note and decision.reason == f"dropped: {note}"


def test_without_visa_abroad_onsite_is_dropped_even_with_sponsorship():
    job = jobat("Berlin", region="EU", remote=False, summary="Relocation package provided")
    assert me(visa=False).check_location(job).note == "onsite in Berlin, not in your locations"


def test_listed_region_counts():
    europe_ok = me(based_in="germany", locations=["europe"])
    assert europe_ok.check_location(jobat("Netherlands, Portugal")) is None
    assert europe_ok.check_location(jobat("Berlin", region="EU", remote=False)) is None


def test_work_mode():
    assert me(work_mode="remote").check_location(jobat("India", region="GLOBAL", remote=False)).note == (
        "onsite in India, you want remote only")
    assert me(work_mode="onsite").check_location(jobat("Anywhere")) is None  # anywhere is not judged
    assert me(work_mode="onsite").check_location(jobat("India")).note == "remote, you want onsite only"


def test_filter_jobs_applies_location_after_years():
    result = filter_jobs([jobat("Europe"), jobat("Anywhere in the World")], me())
    assert len(result.kept) == 1 and result.dropped_by_gate() == {"location": 1}


@pytest.mark.parametrize(
    "text, yes",
    [("We offer visa sponsorship and relocation support.", True), ("Relocation package provided", True),
     ("We sponsor your work visa", True), ("EU Blue Card support available", True),
     ("Visa-Sponsoring möglich", True), ("We will help with your relocation to Berlin", True),
     ("Unfortunately we cannot offer visa sponsorship.", False), ("No visa sponsorship", False),
     ("We do not sponsor visas or provide relocation", False), ("You must have the right to work in Germany.", False),
     ("This role is not eligible for sponsorship", False), ("Sponsorship of conferences and courses", False),
     ("Great team, remote-friendly", False)],
)
def test_mentions_sponsorship(text, yes):
    assert mentions_sponsorship(text) is yes


PROFILE = "roles: [devops]\nexperience_years: 1\nbased_in: {b}\nlocations: {l}\nvisa: true\n"


def test_profile_places_checked(tmp_path):
    (tmp_path / "profile.yaml").write_text(PROFILE.format(b="India", l="[India, Remote, UK, europe]"))
    p = load_profile(tmp_path)
    assert p.based_in == "india" and p.locations == ["india", "remote", "united kingdom", "europe"]
    for b, l, msg in [("indai", "[remote]", "did you mean india"), ("europe", "[remote]", "'europe' is not a country"),
                      ("india", "[pune]", "'pune' is not a country, region or 'remote'"),
                      ("india", "[remot]", "did you mean remote")]:
        (tmp_path / "profile.yaml").write_text(PROFILE.format(b=b, l=l))
        with pytest.raises(ConfigError, match=msg):
            load_profile(tmp_path)


def test_us_city_state_codes():
    from anvesh.locations import parse_places
    assert "united states" in parse_places("San Francisco, CA").places
    assert "united states" in parse_places("New York, NY, HYBRID (2 days/week in office)").places
    assert "united states" in parse_places("Los Angeles, CA (Marina del Rey), On-site").places
    assert "united states" not in parse_places("Berlin, DE").places  # Germany, not Delaware
    assert "united states" not in parse_places("Pune, IN").places  # India, not Indiana
    assert parse_places("remote or onsite").unclear  # lower-case words are not state codes


# --- citizenship / security clearance (Session 51) ---

@pytest.mark.parametrize(
    "summary, country",
    [
        ("Must be a US citizen with an active Secret clearance.", "united states"),
        ("Candidates must hold TS/SCI with polygraph.", "united states"),
        ("This position requires access to ITAR-controlled data.", "united states"),
        ("Green card holders only.", "united states"),
        ("SC clearance required for this role.", "united kingdom"),
        ("Ability to obtain a security clearance.", None),
    ],
)
def test_clearance_needed(summary, country):
    from anvesh.locations import clearance_needed
    hit = clearance_needed(summary)
    assert hit is not None and hit[0] == country


@pytest.mark.parametrize("summary", [
    "No security clearance required.", "US citizenship not required.", "You do not need a security clearance.",
    "We sponsor visas and help with relocation.", "Our customers are in the US.", "",
])
def test_no_clearance(summary):
    from anvesh.locations import clearance_needed
    assert clearance_needed(summary) is None


def test_clearance_drops_onsite_us_job_even_with_visa_words():
    # the ARiA "Linux Infrastructure Engineer / ISSO" kind of job (HN, 2026-12-04): onsite US, VISA in the post
    job = jobat("Madison, VA", region="GLOBAL", remote=False,
                summary="ONSITE | VISA sponsorship. Must be a U.S. citizen able to obtain a Secret clearance.")
    result = filter_jobs([job], me())
    [(_, decision)] = result.dropped
    assert decision.gate == "clearance" and "united states" in decision.reason


def test_clearance_of_your_own_country_is_fine():
    us = me(based_in="united states", locations=["united states", "remote"])
    assert us.check_clearance(jobat("United States", summary="Must be a US citizen.")) is None
    # a clearance with no country named: fine when the job is in your country, dropped when it is not
    assert me().check_clearance(jobat("India", summary="Must hold a security clearance.")) is None
    assert me().check_clearance(jobat("Germany", summary="Must hold a security clearance.")) is not None
