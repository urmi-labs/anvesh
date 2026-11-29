"""Hard rules for jobs: things a profile can never be talked out of (Session 18b)."""

import pytest

from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.titles import TitleFilter, filter_jobs
from anvesh.years import years_asked


@pytest.mark.parametrize(
    "text, years, phrase",
    [
        ("3+ years of experience with Kubernetes", 3, "3+ years"),
        ("Experience: 3-5 years", 3, "3-5 years"),
        ("Experience: 3–5 yrs", 3, "3–5 yrs"),
        ("at least three years of hands-on DevOps experience", 3, "at least three years"),
        ("Minimum of 4 yrs exp in AWS", 4, "Minimum of 4 yrs"),
        ("0-2 years experience", 0, "0-2 years"),
        ("1+ year experience", 1, "1+ year"),
        ("Over 5 years experience", 5, "Over 5 years"),
        ("more than 2 years' experience", 2, "more than 2 years"),
        ("2 to 4 years of relevant work experience", 2, "2 to 4 years"),
        ("experience 3yrs", 3, "3yrs"),
        ("3.5 years experience", 3, "3.5 years"),
        ("5 years preferred, 3+ years experience required", 3, "3+ years"),  # smallest wins
        ("You have 4 plus years of experienced work in SRE", 4, "4 plus years"),
    ],
)
def test_years_found(text, years, phrase):
    asked = years_asked(text)
    assert (asked.years, asked.phrase) == (years, phrase)


@pytest.mark.parametrize(
    "text",
    [
        "We were founded 10 years ago and serve 2 million users",  # no experience word nearby
        "You must be 18+ years old",
        "6 months experience with Linux",
        "Senior Engineer, 7+ yrs",  # no experience word: the title's "Senior" handles this one
        "Over 100 years of combined experience on the team",  # > 20: not an ask
        "",
    ],
)
def test_years_not_found(text):
    assert years_asked(text) is None


def test_years_from_title_or_summary():
    assert years_asked("DevOps Engineer", "Requires 4+ years of experience").years == 4
    assert years_asked("DevOps Engineer (2+ years experience)", "").years == 2


def make(experience=1, **advanced) -> TitleFilter:
    return TitleFilter(Profile.model_validate({
        "roles": ["devops"], "experience_years": experience, "based_in": "india",
        "locations": ["remote"], "visa": False, "advanced": advanced,
    }))


def job(title, summary=""):
    return Signal(source="jobs", title=title, link=f"https://j.example/{title}", publisher="J",
                  published=None, region="REMOTE", summary=summary, kind="job")


def test_one_year_profile_allows_up_to_two_years():
    f = make(experience=1)
    assert f.check_years("DevOps Engineer", "1-2 years of experience") is None
    assert f.check_years("DevOps Engineer", "2+ years experience") is None
    d = f.check_years("DevOps Engineer", "3+ years experience")
    assert (d.kept, d.gate, d.min_years, d.word) == (False, "years_asked", 3, "3+ years")
    assert d.reason == "dropped: asks for 3+ years of experience ('3+ years')"


def test_slack_is_configurable():
    assert make(experience=1, years_slack=0).check_years("DevOps", "2 years experience") is not None
    assert make(experience=1, years_slack=2).check_years("DevOps", "3 years experience") is None


def test_filter_jobs_applies_years_after_title():
    result = filter_jobs(
        [job("DevOps Engineer", "0-1 years experience"), job("DevOps Engineer II", "1 year experience"),
         job("Cloud DevOps Engineer", "Minimum 5 years of experience"), job("Accountant", "10 years experience")],
        make(experience=1),
    )
    assert [s.title for s, _ in result.kept] == ["DevOps Engineer"]
    assert result.dropped_by_gate() == {"no_role": 1, "seniority": 1, "years_asked": 1}


def test_keep_word_does_not_rescue_years():
    result = filter_jobs([job("MLOps Engineer", "5+ years of experience")], make(experience=1, keep=["mlops"]))
    assert result.dropped_by_gate() == {"years_asked": 1}
