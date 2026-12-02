"""Time-zone limits: stated UTC ranges and Himalayas timezoneRestrictions."""

import httpx
import pytest

from anvesh.adapters.json_api import fetch_json
from anvesh.config import Source
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.timezones import COUNTRY_UTC, fmt, outside, ranges_in, user_offset
from anvesh.titles import TitleFilter, filter_jobs
from anvesh.locations import COUNTRIES

INDIA = {"roles": ["devops", "platform"], "experience_years": 1, "based_in": "india", "locations": ["india", "remote"],
         "visa": False}


@pytest.mark.parametrize("text, found", [
    ("PostHog | Platform Engineer | REMOTE (Hiring GMT-8 to GMT+2)", [(-8, 2)]),
    ("Remote, between UTC−3 and UTC+3", [(-3, 3)]),
    ("Overlap required: UTC+1 ± 3 hours", [(-2, 4)]),
    ("Remote (GMT to GMT+3)", [(0, 3)]),
    ("UTC+05:30 - UTC+08:00 preferred", [(5.5, 8)]),
    ("We are based in UTC+1", []),  # a single offset says nothing about who can apply
    ("Remote, EST hours", []),  # zone names are not read
    ("3 - 5 years, UTC", []),
])
def test_ranges_in(text, found):
    assert ranges_in(text) == found


def test_outside_with_slack():
    assert outside(5.5, 1, [(-8, 2)]) == "hires in UTC-8 to UTC+2"
    assert outside(3, 1, [(-8, 2)]) is None  # 1 hour of slack
    assert outside(3.5, 1, [(-8, 2)]) is not None
    assert outside(5.5, 1, offsets=(5.5,)) is None
    assert outside(5.5, 1, offsets=(-1, 0, 1, 2, 3)) == "hires in UTC-1 to UTC+3"
    assert outside(5.5, 3, offsets=(-1, 0, 1, 2, 3)) is None
    assert fmt(5.5) == "UTC+5:30" and fmt(-8) == "UTC-8"


def test_country_table_uses_known_country_names():
    assert set(COUNTRY_UTC) <= set(COUNTRIES)


def test_user_offset_from_country_or_profile():
    assert user_offset(Profile.model_validate(INDIA)) == 5.5
    us = {**INDIA, "based_in": "united states", "locations": ["remote"]}
    assert user_offset(Profile.model_validate(us)) is None  # several zones: needs utc_offset
    assert user_offset(Profile.model_validate({**us, "utc_offset": -5})) == -5


def job(title, summary="", remote=True, timezones=()):
    return Signal(source="b", title=title, link=f"https://j.example/{title}/{summary}/{timezones}", publisher="b",
                  published=None, region="REMOTE", summary=summary, kind="job", company="Acme", remote=remote,
                  timezones=timezones)


def test_timezone_gate():
    tf = TitleFilter(Profile.model_validate(INDIA))
    result = filter_jobs([
        job("Platform Engineer", "Remote. Hiring GMT-8 to GMT+2."),
        job("Platform Engineer", "Remote, UTC+3 to UTC+9"),
        job("DevOps Engineer", timezones=(-5.0, -4.0)),
        job("DevOps Engineer", timezones=(5.5,)),
        job("DevOps Engineer", "Hiring GMT-8 to GMT+2", remote=False),  # onsite: location decides, not this
        job("DevOps Engineer"),
    ], tf)
    assert len(result.kept) == 4
    assert [d.reason for _, d in result.dropped] == [
        "dropped: hires in UTC-8 to UTC+2, you are UTC+5:30",
        "dropped: hires in UTC-5 to UTC-4, you are UTC+5:30",
    ]


HIMALAYAS = {"jobs": [
    {"title": "DevOps Engineer", "guid": "https://himalayas.app/jobs/1", "companyName": "Acme", "pubDate": 1764662400,
     "timezoneRestrictions": [-1, 0, 1, 2, 3], "seniority": ["Mid-level"], "currency": "USD", "minSalary": 90000,
     "maxSalary": 120000, "salaryPeriod": "annual", "locationRestrictions": []},
    {"title": "SRE", "guid": "https://himalayas.app/jobs/2", "companyName": "Beta", "pubDate": 1764662400,
     "timezoneRestrictions": [], "seniority": [], "currency": None, "minSalary": None, "maxSalary": None,
     "salaryPeriod": None, "locationRestrictions": []},
    {"title": "Senior SRE", "guid": "https://himalayas.app/jobs/3", "companyName": "Gamma", "pubDate": 1764662400,
     "timezoneRestrictions": [], "seniority": ["Senior"], "locationRestrictions": []},
]}


def test_himalayas_timezones_salary_and_seniority_mapping():
    source = Source.model_validate({
        "name": "himalayas", "adapter": "json_api", "url": "https://himalayas.app/jobs/api", "region": "REMOTE",
        "kind": "job", "items": "jobs", "where": {"seniority": "^$|entry|mid"},
        "fields": {"title": "title", "link": "guid", "company": "companyName", "published": "pubDate",
                   "location": "locationRestrictions", "timezones": "timezoneRestrictions",
                   "salary_template": "{currency} {minSalary} - {maxSalary} {salaryPeriod}"}})
    http = Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=HIMALAYAS))),
                user_agent="t", sleep=lambda s: None)
    first, second = fetch_json(source, http)  # "Senior" record left out by `where`
    assert first.timezones == (-1.0, 0.0, 1.0, 2.0, 3.0) and first.salary == "USD 90000 - 120000 annual"
    assert second.timezones == () and second.salary == ""
