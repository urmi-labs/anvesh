"""The user's profile (profile.yaml): who they are and what jobs they want."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from anvesh.config import ConfigError, _format_errors, _read_yaml
from anvesh.industries import check_industry_names
from anvesh.locations import check_place_names
from anvesh.roles import check_role_names


def _clean_words(values: list[str]) -> list[str]:
    """Lowercase, trim, drop empties and repeats, keep the user's order."""
    out: list[str] = []
    for value in values:
        word = " ".join(str(value).split()).lower()
        if word and word not in out:
            out.append(word)
    return out


class MinSalary(BaseModel):
    """One minimum salary, in a currency the user picked. Never converted to another currency."""

    model_config = ConfigDict(extra="forbid")

    currency: str = Field(pattern=r"^[A-Z]{3}$")  # ISO code: INR, USD, EUR
    amount: float = Field(gt=0)  # whole units: 1000000 INR, not "10 lakh" (init converts that)
    period: Literal["year", "month"] = "year"

    @field_validator("currency", mode="before")
    @classmethod
    def upper(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value


class Advanced(BaseModel):
    """For power users: plain words, not regex. keep rescues a title, exclude drops it."""

    model_config = ConfigDict(extra="forbid")

    keep: list[str] = []  # e.g. [mlops]: kept even if it looks like a family you did not pick
    exclude: list[str] = []  # e.g. [salesforce]: dropped even if it matches your roles
    unmatched: Literal["drop", "keep"] = "drop"  # titles with no role family at all ("Solutions Engineer")
    years_slack: int = Field(1, ge=0, le=5)  # jobs may ask up to this many years more than you have
    timezone_slack: float = Field(1, ge=0, le=12)  # hours you can stretch outside a job's stated time zones

    @field_validator("keep", "exclude")
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_words(values)


class Profile(BaseModel):
    """profile.yaml. Required answers first, optional details after. Lists are lowercased."""

    model_config = ConfigDict(extra="forbid")  # a typo like experiance_years is an error

    # The 5 essentials
    roles: list[str] = Field(min_length=1)  # role family names, e.g. [devops, sre]
    experience_years: int = Field(ge=0, le=60)
    based_in: str = Field(min_length=2)  # country you live in, e.g. india
    locations: list[str] = Field(min_length=1)  # countries and/or "remote"; no cities
    visa: bool  # true = you need a sponsored visa to work in another country

    # Optional details (Enter skips them in `anvesh init --detailed`)
    stack: list[str] = []  # tools you know, e.g. [kubernetes, terraform, aws]
    work_mode: Literal["any", "remote", "hybrid", "onsite"] = "any"
    company_stage: list[str] = []  # e.g. [seed, series-a]; empty = any
    avoid_industries: list[str] = []  # e.g. [crypto, gambling]
    avoid_companies: list[str] = []
    avoid_employers: list[str] = []  # jobs only: employer names, e.g. [infosys, consulting]; stories untouched
    min_salary: list[MinSalary] = []  # one per currency you care about
    utc_offset: float | None = Field(None, ge=-12, le=14)  # your time zone, e.g. 5.5; empty = from based_in
    advanced: Advanced = Field(default_factory=Advanced)

    @field_validator("roles", "locations", "stack", "company_stage", "avoid_industries", "avoid_companies",
                     "avoid_employers")
    @classmethod
    def clean_lists(cls, values: list[str]) -> list[str]:
        return _clean_words(values)

    @field_validator("roles")
    @classmethod
    def known_families(cls, roles: list[str]) -> list[str]:
        check_role_names(roles)  # runs after clean_lists, so names are already lowercase
        return roles

    @field_validator("avoid_industries")
    @classmethod
    def known_industries(cls, names: list[str]) -> list[str]:
        check_industry_names(names)  # runs after clean_lists
        return names

    @field_validator("based_in")
    @classmethod
    def clean_country(cls, value: str) -> str:
        return check_place_names([" ".join(value.split()).lower()], countries_only=True)[0]

    @field_validator("locations")
    @classmethod
    def known_locations(cls, values: list[str]) -> list[str]:
        return check_place_names(values, allow=("remote",))  # runs after clean_lists

    @field_validator("min_salary")
    @classmethod
    def one_per_currency(cls, values: list[MinSalary]) -> list[MinSalary]:
        seen = [s.currency for s in values]
        repeats = sorted({c for c in seen if seen.count(c) > 1})
        if repeats:
            raise ValueError(f"one min_salary per currency; repeated: {', '.join(repeats)}")
        return values


def load_profile(config_dir: str | Path) -> Profile | None:
    """Read profile.yaml. None if it does not exist: jobs are then held, not filtered."""
    path = Path(config_dir) / "profile.yaml"
    if not path.exists():
        return None
    try:
        return Profile.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError(_format_errors(path.name, exc)) from exc
