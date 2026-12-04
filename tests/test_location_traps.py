"""'Remote' that is not remote for you (2026-12-04, maintainer: "remote USA only or UK only or Europe only").
A user in India, roles devops/sre/platform/cloud, locations india + remote, visa: true."""

import pytest

from anvesh.locations import residency_required
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.titles import TitleFilter, filter_jobs

ME = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1,
                                         "based_in": "india", "locations": ["india", "remote"], "visa": True}))
CASES = [  # location, remote flag, description, kept?
    ("Remote", True, "", True),
    ("Remote - US", True, "", False), ("Remote (USA only)", True, "", False), ("Remote, United States", True, "", False),
    ("US Remote", True, "", False), ("Remote - UK", True, "", False), ("Remote (Europe)", True, "", False),
    ("Remote EMEA", True, "", False), ("Remote - Americas", True, "", False), ("Remote - North America", True, "", False),
    ("Remote - LATAM", True, "", False), ("Remote - Canada", True, "", False), ("Remote, Germany", True, "", False),
    ("Remote (APAC)", True, "", True), ("Remote, India", True, "", True), ("Remote (Anywhere)", True, "", True),
    ("Worldwide", True, "", True), ("Anywhere in the world", True, "", True),
    ("Remote (CET ±2h)", True, "", False),
    ("Remote", True, "You must be based in the United States.", False),
    ("Remote", True, "Applicants must reside in the EU.", False),
    ("Remote", True, "Must be authorized to work in the US. We do not sponsor visas.", False),
    ("Remote", True, "This role is open to candidates in US time zones (EST/PST).", False),
    ("Remote", True, "US residents only.", False),
    ("Remote", True, "Open to EU citizens only.", False),
    ("Remote", True, "Great team. India based candidates only.", True),
    ("Remote", True, "Right to work in the UK is required.", False),
    ("Remote", True, "Must work US business hours.", False),
    ("Remote", True, "We hire anywhere in the world.", True),
    ("Remote", True, "Must be based in the US or India.", True),
    ("Remote", True, "You must be based in US, Canada or India, and have 2 years of AWS.", True),
    ("Remote", True, "Candidates must be based in India or willing to relocate.", True),
    ("Remote", True, "We meet daily at 10am PST.", True),
    ("Remote", True, "Overlap of 4 hours with EST is required.", True),
    ("Remote", True, "Experience living in a Linux shell is a must.", True),
    ("Remote", True, "Our customers are in the US and Europe.", True),
    ("Pune, India", False, "", True), ("Bengaluru", False, "", True), ("Hybrid - Bangalore", False, "", True),
    ("San Francisco, CA", False, "", False), ("London, UK", False, "", False), ("Singapore", False, "", False),
    ("Berlin, Germany", False, "We offer visa sponsorship and relocation support.", True),
    ("Remote (India); New York, NY", True, "", True), ("APAC, EMEA, LATAM, Canada, USA", True, "", True),
]


@pytest.mark.parametrize("location, remote, summary, kept", CASES)
def test_location_traps(location, remote, summary, kept):
    job = Signal("t", "DevOps Engineer", f"https://x.example/{abs(hash((location, summary)))}", "P", None, "GLOBAL",
                 summary, kind="job", company="Co", location=location, remote=remote)
    result = filter_jobs([job], ME)
    assert bool(result.kept) is kept, result.dropped and result.dropped[0][1].reason


def test_residency_phrase_is_shown_in_the_reason():
    job = Signal("t", "SRE", "https://x.example/r", "P", None, "GLOBAL", "You must be based in the United States.",
                 kind="job", company="Co", location="Remote", remote=True)
    [(_, decision)] = filter_jobs([job], ME).dropped
    assert decision.reason == "dropped: the ad says 'must be based in the United States'"


def test_unrecognised_places_are_ignored():
    assert residency_required("Must be based in our Bangalore office three days a week.") is None
    assert residency_required("You must be located in a great team.") is None


@pytest.mark.parametrize("title, kept", [
    ("Junior DevOps Engineer", True), ("DevOps Engineer I", True), ("Associate Site Reliability Engineer", True),
    ("Graduate Cloud Engineer", True), ("DevOps Intern", True), ("Trainee Cloud Engineer", True),
    ("DevOps Engineer - Fresher", True), ("DevOps Engineer - Mid Market", True),
    ("Mid-level DevOps Engineer", False), ("Intermediate Cloud Engineer", False), ("Mid-Senior SRE", False),
    ("SRE II", False), ("Senior DevOps Engineer", False), ("Sr. Cloud Engineer", False), ("Lead SRE", False),
])
def test_entry_level_titles(title, kept):
    assert ME.decide(title).kept is kept
