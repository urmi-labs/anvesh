from pathlib import Path

import pytest

from anvesh.config import ConfigError
from anvesh.profile import Profile, load_profile

EXAMPLE = Path(__file__).parent.parent / "config" / "profile.example.yaml"

MINIMAL = "roles: [devops]\nexperience_years: 1\nbased_in: india\nlocations: [india, remote]\nvisa: false\n"


def write(tmp_path, text):
    (tmp_path / "profile.yaml").write_text(text, encoding="utf-8")
    return tmp_path


def test_missing_file_means_no_profile(tmp_path):
    assert load_profile(tmp_path) is None


def test_example_file_is_valid(tmp_path):
    profile = load_profile(write(tmp_path, EXAMPLE.read_text(encoding="utf-8")))
    assert isinstance(profile, Profile)


def test_example_is_role_neutral():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert "roles: [backend]" in text  # not the maintainer's own devops profile


def test_minimal_profile_gets_optional_defaults(tmp_path):
    p = load_profile(write(tmp_path, MINIMAL))
    assert p.roles == ["devops"]
    assert p.experience_years == 1
    assert p.work_mode == "any"
    assert p.min_salary == []
    assert p.advanced.keep == []


def test_words_are_cleaned(tmp_path):
    text = MINIMAL.replace("[devops]", "['  DevOps ', SRE, devops]").replace("based_in: india", "based_in: ' India '")
    p = load_profile(write(tmp_path, text))
    assert p.roles == ["devops", "sre"]  # lowercased, trimmed, repeat removed, order kept
    assert p.based_in == "india"


@pytest.mark.parametrize(
    "change, field",
    [
        (("roles: [devops]", "roles: []"), "roles"),
        (("experience_years: 1", "experience_years: -1"), "experience_years"),
        (("locations: [india, remote]", "locations: []"), "locations"),
        (("visa: false\n", ""), "visa"),
        (("experience_years: 1", "experiance_years: 1"), "experiance_years"),  # typo
    ],
)
def test_bad_profile_names_the_field(tmp_path, change, field):
    with pytest.raises(ConfigError, match=field):
        load_profile(write(tmp_path, MINIMAL.replace(*change)))


def test_unknown_role_suggests_family(tmp_path):
    with pytest.raises(ConfigError, match="did you mean devops"):
        load_profile(write(tmp_path, MINIMAL.replace("[devops]", "[devosp]")))
    p = load_profile(write(tmp_path, MINIMAL.replace("[devops]", "[DevOps, SRE, platform]")))
    assert p.roles == ["devops", "sre", "platform"]


def test_min_salary_currency_uppercased_and_unique(tmp_path):
    ok = MINIMAL + "min_salary:\n  - {currency: inr, amount: 1000000}\n  - {currency: USD, amount: 4000, period: month}\n"
    p = load_profile(write(tmp_path, ok))
    assert [s.currency for s in p.min_salary] == ["INR", "USD"]
    assert p.min_salary[0].period == "year"

    twice = MINIMAL + "min_salary:\n  - {currency: INR, amount: 1}\n  - {currency: inr, amount: 2}\n"
    with pytest.raises(ConfigError, match="repeated: INR"):
        load_profile(write(tmp_path, twice))


def test_advanced_words_cleaned(tmp_path):
    p = load_profile(write(tmp_path, MINIMAL + "advanced:\n  keep: [MLOps]\n  exclude: [' Salesforce ']\n"))
    assert p.advanced.keep == ["mlops"]
    assert p.advanced.exclude == ["salesforce"]
