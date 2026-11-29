"""FS3 step 1: the startup's name in a funding headline (real headlines, 2026-11-28/29)."""

import pytest

from anvesh.companies import company_name, story_company

CASES = {
    "Kabeer Biswas’ M Raises $9 Mn Led By RTP Global": "M",
    "Dunzo founder Kabeer Biswas' AI startup M raises $9 million in follow-on round led by RTP": "M",
    "Dunzo co-founder Kabeer Biswas’s AI startup M reportedly raises $9 million": "M",
    "nextesy Raises $10.4M in Seed Funding": "nextesy",
    "Zurich-based nextesy raises €9.48 million to put business administration on autopilot": "nextesy",
    "Nextesy, Swiss AI Startup with Balkan Roots, Raises €9M Seed Led by Swisscom Ventures": "Nextesy",
    "ARK Capture Solutions Raises €5.4M in Seed Funding": "ARK Capture Solutions",
    "009 Raises $1.4M in Pre-Seed Funding": "009",
    "Profitable French startup Korben raises €10.2 million to give Europe control over its robots’ brains": "Korben",
    "Dutch startup SPCTR raises €2.8 million to bring real-time tumour margin assessment": "SPCTR",
    "Lisbon’s Lampsy Health raises €1.1 million for its AI bedside lamp": "Lampsy Health",
    "UK Plant-Based Protein Water Startup Nowhey Bags Pre-Seed Funding for Expansion": "Nowhey",
    "Munich's fintavo raises pre-seed to finance veterinary care": "fintavo",
    "Everful Secures $48.5M Series A to Scale AI-Powered Factory-Direct Sourcing": "Everful",
    "Tabu Ventures backs anorectal-health startup Polari Labs in seed round": "Polari Labs",
    "China's Xingyan raises tens of millions in seed for self-improving robots": "Xingyan",
    "Free period products startup On the House secures A$5.5 million funding": "On the House",
    "British-Ukrainian Defense Tech Startup Pai Defence Raises $5M for Drone Detection System": "Pai Defence",
    "South African Student's Robotics Startup Lupa Raises $1.67m to Teach Robots Human Dexterity": "Lupa",
    "Lupa Robotics Raises $1.67M to Train Robots": "Lupa Robotics",
    "Indian startup SUK-M raises pre-seed funding to develop thorium-based nuclear reactor": "SUK-M",
    "Egyptian Logistics Startup Trella Raises USD 22M Pre-Series C Led By Beltone VC & Verod-Kepple": "Trella",
    "UAE Fintech Sooner Raises $20 Million to Help First-Time Homebuyers": "Sooner",
    "Tamara Lands $400M as Africa, Mideast Raise $552.6M": "Tamara",
    "Crypto VC funding: Rialto raises $5M as Tether backs Lemon": "Rialto",
    "Ex-Cohere founders' AI law firm Blackletter raises $6M seed": "Blackletter",
    "Korea's pco raises $1.26M to expand AI video optimisation abroad": "pco",
    "Embo Funding: $110M Seed Round Led by Andreessen Horowitz": "Embo",  # no verb (2026-11-29)
    "Warsaw startup Lute raises $20 million to teach robots by touch": "Lute",
}


@pytest.mark.parametrize("title, name", CASES.items())
def test_company_name(title, name):
    assert company_name(title) == name


@pytest.mark.parametrize(
    "title",
    [
        "Lute’s CEO calls touch ‘the missing signal’ as it raises $20M",  # no name before the verb
        "From Finnable To M — Indian Startups Raised About $147 Mn This Week",  # a roundup
        "Ludhiana: Vet varsity startup secures govt seed funding",
        "Why founders should care about seed rounds",  # no funding verb
        "Startup Funding: what changed in 2026",  # "Funding:" after a descriptor is not a name
        "Seed Round: lessons from 50 founders",
    ],
)
def test_no_guess_when_unclear(title):
    assert company_name(title) is None


def test_fixture_names_are_mostly_found():
    with open("tests/fixtures/funding_titles_2026-11-28.txt", encoding="utf-8") as f:
        titles = [t for t in f.read().splitlines() if t]
    found = [company_name(t) for t in titles]
    assert sum(n is not None for n in found) >= len(titles) - 3


def test_story_company_votes():
    assert story_company(["Lute’s CEO calls touch ‘the missing signal’ as it raises $20M",
                          "Lute Raises $20M in Funding", "Lute Raises $20 Million for Its Robotic Models"]) == "Lute"
    assert story_company(["Zurich-based nextesy raises €9.48 million", "Nextesy, Swiss AI Startup, Raises €9M",
                          "nextesy Raises $10.4M"]) == "nextesy"
    assert story_company(["Why seed rounds matter"]) is None
