"""Salary filter: pay as stated, compared only in the user's own currencies, never converted."""

import pytest

from anvesh.profile import Profile
from anvesh.salary import Pay, below_minimum, parse_pay
from anvesh.signals import Signal
from anvesh.titles import TitleFilter, filter_jobs

BASE = {"roles": ["devops"], "experience_years": 1, "based_in": "india", "locations": ["india", "remote"],
        "visa": False}


@pytest.mark.parametrize("text, pay", [
    ("₹12L - ₹21L / yr", Pay("INR", 2_100_000, "year", True)),  # Cutshort
    ("USD 90,000–120,000 per year", Pay("USD", 120_000, "year", True)),  # Lever (careers.lever_salary)
    ("$150K – $200K • 0.5% – 1.0%", Pay("USD", 200_000, "year", False)),  # Ashby: no period = yearly
    ("€60K - €80K • Offers Equity", Pay("EUR", 80_000, "year", False)),
    ("£45,000 - £55,000 a year", Pay("GBP", 55_000, "year", True)),
    ("CA$120K – CA$150K", Pay("CAD", 150_000, "year", False)),
    ("INR 8 - 12 LPA", Pay("INR", 1_200_000, "year", True)),
    ("₹50,000 - ₹70,000 per month", Pay("INR", 70_000, "month", True)),
    ("$45/hr", Pay("USD", 45, "hour", True)),
    ("Rs 1.2 Cr per annum", Pay("INR", 12_000_000, "year", True)),
])
def test_parse_pay(text, pay):
    assert parse_pay(text) == pay


@pytest.mark.parametrize("text", ["", "Competitive", "DOE", "Equity only", "100k"])  # no currency = not read
def test_unreadable_pay_is_none(text):
    assert parse_pay(text) is None


def minimums(*items):
    return Profile.model_validate({**BASE, "min_salary": list(items)}).min_salary


def test_compared_only_in_the_same_currency_and_period():
    inr = minimums({"currency": "INR", "amount": 1_000_000, "period": "year"})
    assert below_minimum("₹6L - ₹9L / yr", inr) == "pays up to ₹6L - ₹9L / yr, below your INR 1,000,000 per year"
    assert below_minimum("₹6L - ₹12L / yr", inr) is None  # top of the range counts
    assert below_minimum("₹70,000 per month", inr) == \
        "pays up to ₹70,000 per month, below your INR 1,000,000 per year"  # 840,000 a year
    assert below_minimum("₹90,000 per month", inr) is None  # 1,080,000 a year
    assert below_minimum("$40K – $60K", inr) is None  # USD, no USD minimum set: passes, never converted
    usd_month = minimums({"currency": "USD", "amount": 4000, "period": "month"})
    assert below_minimum("$40K – $45K", usd_month) is not None  # 45,000 < 48,000 a year
    assert below_minimum("$30/hr", usd_month) is None  # 62,400 a year


def job(title, salary=""):
    return Signal(source="b", title=title, link=f"https://j.example/{title}/{salary}", publisher="b",
                  published=None, region="IN", kind="job", company="Acme", salary=salary)


def test_salary_gate_in_the_job_path():
    me = Profile.model_validate({**BASE, "min_salary": [{"currency": "INR", "amount": 1_000_000}]})
    result = filter_jobs([job("DevOps Engineer", "₹4L - ₹6L / yr"), job("DevOps Engineer", "₹10L - ₹15L / yr"),
                          job("DevOps Engineer"), job("DevOps Engineer", "Competitive")], TitleFilter(me))
    assert [s.salary for s, _ in result.kept] == ["₹10L - ₹15L / yr", "", "Competitive"]
    [(_, dropped)] = result.dropped
    assert dropped.gate == "salary"
    assert dropped.reason == "dropped: pays up to ₹4L - ₹6L / yr, below your INR 1,000,000 per year"
    no_minimum = filter_jobs([job("DevOps Engineer", "₹4L - ₹6L / yr")], TitleFilter(Profile.model_validate(BASE)))
    assert len(no_minimum.kept) == 1
