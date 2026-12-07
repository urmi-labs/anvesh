"""Industries a user can avoid (profile.yaml avoid_industries), as plain words, never regex.

A funding story is dropped when any of its headlines or feed summaries names an avoided industry or an
avoided company (avoid_companies). A job is dropped when its title or company name does: job descriptions
are not read for this, because "experience with fintech clients" or "blockchain a plus" would drop
ordinary infra jobs. avoid_employers is for jobs only and checks only the hiring company's name (e.g. IT
services firms or staffing agencies): a funding story that mentions one ("ex-Infosys founders") stays. Words match whole words, any case, with an optional plural s (roles.word_pattern).
"""

import difflib
import re

from anvesh.roles import word_pattern

INDUSTRIES: dict[str, list[str]] = {
    "crypto": ["crypto", "cryptocurrency", "web3", "web 3", "blockchain", "defi", "nft", "bitcoin", "ethereum",
               "stablecoin", "onchain", "on-chain", "dapp", "memecoin", "altcoin", "crypto exchange"],
    "gambling": ["gambling", "betting", "casino", "sportsbook", "igaming", "real money gaming", "real-money gaming",
                 "fantasy sports", "poker", "lottery"],
    "gaming": ["gaming", "game studio", "video game", "mobile game", "esports"],
    "defense": ["defense", "defence", "military", "weapon", "munition", "missile"],
    "adtech": ["adtech", "ad tech", "programmatic advertising", "ad network"],
    "tobacco": ["tobacco", "vape", "vaping", "cigarette", "nicotine"],
    "alcohol": ["alcohol", "liquor", "brewery", "winery", "distillery", "craft beer"],
    "fintech": ["fintech", "neobank", "lending", "payments", "insurtech", "wealthtech", "credit card"],
    "healthtech": ["healthtech", "health tech", "medtech", "healthcare", "digital health", "telemedicine"],
    "biotech": ["biotech", "pharma", "pharmaceutical", "drug discovery", "life sciences"],
    "edtech": ["edtech", "ed tech", "test prep", "tutoring", "online learning"],
    "ecommerce": ["e-commerce", "ecommerce", "d2c", "direct-to-consumer", "quick commerce", "q-commerce"],
    "proptech": ["proptech", "real estate", "property management"],
}
ALIASES = {"web3": "crypto", "blockchain": "crypto", "betting": "gambling", "defence": "defense",
           "health": "healthtech", "e-commerce": "ecommerce", "real estate": "proptech", "education": "edtech",
           "games": "gaming", "pharma": "biotech"}


def suggest(name: str) -> str | None:
    name = " ".join(name.lower().split())
    if name in ALIASES:
        return ALIASES[name]
    close = difflib.get_close_matches(name, list(INDUSTRIES), n=1, cutoff=0.6)
    return close[0] if close else None


def check_industry_names(names: list[str]) -> None:
    """Raise ValueError naming every unknown industry, with a suggestion where there is one."""
    problems = []
    for name in names:
        if name in INDUSTRIES:
            continue
        guess = suggest(name)
        problems.append(f"'{name}' is not an industry Anvesh knows" + (f" (did you mean {guess}?)" if guess else ""))
    if problems:
        raise ValueError("; ".join(problems) + f". Industries: {', '.join(INDUSTRIES)}")


class Avoid:
    """Built once per run from the profile. hit(text) -> plain reason ('crypto: blockchain') or None."""

    def __init__(self, industries: list[str], companies: list[str], employers: list[str] = ()):
        self.words = [(name, word, re.compile(word_pattern(word), re.IGNORECASE))
                      for name in industries for word in INDUSTRIES[name]]
        self.companies = [(name, re.compile(word_pattern(name), re.IGNORECASE)) for name in companies]
        self.employers = [(name, re.compile(word_pattern(name), re.IGNORECASE)) for name in employers]

    def __bool__(self) -> bool:
        return bool(self.words or self.companies or self.employers)

    def hit(self, text: str) -> str | None:
        for name, pattern in self.companies:
            if pattern.search(text):
                return f"company you avoid: {name}"
        for name, word, pattern in self.words:
            if pattern.search(text):
                return f"industry you avoid: {name} ('{word}')"
        return None

    def story(self, story) -> str | None:
        """Every merged headline and summary of a funding story."""
        signals = story.signals or [story.signal]
        return self.hit(" \n ".join(f"{s.title} \n {s.summary} \n {s.company}" for s in signals))

    def job(self, signal) -> str | None:
        """A job's title and company name only (descriptions are too noisy, see module docstring)."""
        for name, pattern in self.employers:
            if pattern.search(signal.company or ""):
                return f"employer you avoid: {name}"
        return self.hit(f"{signal.title} \n {signal.company}")
