"""Location session: reading where a job is, and judging it against the profile."""

from datetime import UTC, datetime, timedelta

import pytest

from anvesh.adapters.json_api import parse_records
from anvesh.adapters.rss import parse_feed
from anvesh.config import DigestSettings, Source
from anvesh.digest import job_line
from anvesh.locations import COUNTRIES, REGIONS, covers, known_place, parse_places
from anvesh.signals import Signal
from anvesh.state import to_iso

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
    assert job_line(job, DigestSettings(), NOW).endswith("SRE</a> · Nebius · Europe · 4h ago · jobicy")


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
    toronto = parse_places("Toronto")
    assert toronto.unclear and toronto.unknown == ("toronto",)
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
