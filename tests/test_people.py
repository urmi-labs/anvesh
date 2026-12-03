"""E2: founders and leaders named in funding articles and on startup pages."""

import pytest

from anvesh.people import Person, clean_title, page_text, people_in, rank_people

URL = "https://inc42.com/buzz/lupa"


def names(text, company="Lupa Labs"):
    return [(p.name, p.title) for p in people_in(text, company, URL)]


@pytest.mark.parametrize("text, found", [
    ("The startup was founded by Asha Rao and Vikram Shah in 2022.", [("Asha Rao", "co-founder"), ("Vikram Shah", "co-founder")]),
    ("Founded in 2021 by Meera Iyer, the startup builds robots.", [("Meera Iyer", "founder")]),
    ("said co-founder and CEO Rohit Sharma.", [("Rohit Sharma", "co-founder & CEO")]),
    ("Rohit Sharma, Co-Founder and Chief Executive Officer of Lupa Labs, said", [("Rohit Sharma", "co-founder & CEO")]),
    ("said Vikram Shah, the company's CTO.", [("Vikram Shah", "CTO")]),
    ("Lupa Labs CTO Vikram Shah said the money will go to hiring.", [("Vikram Shah", "CTO")]),
    ("Lupa Labs raises $4M Series A led by Peak XV Partners", []),  # no titles, no names
    ("CEO Accel Partners led the round", []),  # funding words are never names
    ("founded by Lupa Labs Group", []),
    # Baaz, Inc42 2026-12-02: investors named with THEIR companies' titles are not this startup's people
    ("from Zypp Electric co-founder & CEO Akash Gupta and Rapido co-founder Aravind Sanka", []),
    ("angels including Rapido's Aravind Sanka", []),
    ("and Aravind Sanka, co-founder of Rapido, joined", []),
    ("said Lupa Labs co-founder Asha Rao", [("Asha Rao", "co-founder")]),  # own company before the title
    ("Asha Rao, co-founder of Lupa Labs, said", [("Asha Rao", "co-founder")]),
    ("Zypp Electric co-founder Akash Gupta", []),
    ("It is based in Mumbai. Co-founder and CEO Rohit Sharma said", [("Rohit Sharma", "co-founder & CEO")]),
])
def test_people_in(text, found):
    assert names(text) == found


def test_a_later_specific_title_wins():
    text = "founded by Asha Rao and Vikram Shah. Asha Rao, CEO, said"
    assert names(text) == [("Asha Rao", "CEO"), ("Vikram Shah", "co-founder")]


def test_titles_are_cleaned():
    assert clean_title("Co Founder & Chief Technology Officer") == "co-founder & CTO"
    assert clean_title("ceo") == "CEO"


def test_page_text_drops_scripts():
    assert page_text("<p>Hi&nbsp;there</p><script>var CEO='Fake Person'</script>") == "Hi there"


def test_rank_founders_first_and_limit():
    people = [Person("Vikram Shah", "CTO", URL), Person("Asha Rao", "co-founder & CEO", URL),
              Person("Asha Rao", "founder", "https://lupalabs.ai/about"), Person("Kiran Das", "COO", URL)]
    assert [(p.name, p.title) for p in rank_people(people, 2)] == [("Asha Rao", "co-founder & CEO"), ("Vikram Shah", "CTO")]


def test_job_words_are_not_names_and_longer_names_merge():
    """avra.ai about page, 2026-12-02: 'Bruno Alano Researcher' next to 'CTO' became a second Bruno."""
    assert names("Bruno Alano Researcher, CTO") == [("Bruno Alano", "CTO")]
    people = [Person("Bruno Alano", "co-founder", URL), Person("Bruno Alano Researcher", "CTO", "https://avra.ai/about")]
    assert [(p.name, p.title) for p in rank_people(people, 3)] == [("Bruno Alano", "CTO")]


def test_menu_words_next_to_a_title_are_not_people():
    # ycombinator.com company pages: "Startup School Co-Founder Matching Resources" in the menu (2026-12-03 alert)
    text = "Startup School Co-Founder Matching Resources Library Tinfoil Founded: 2024 Batch: Spring 2025"
    assert names(text, "Tinfoil") == []


def test_hyphenated_title_word_is_trimmed_from_a_name():
    # whitespacehq.ai team section: "Founder Alex Tung Co-Founder" -> Alex Tung, not "Alex Tung Co-Founder"
    assert names("Founder Alex Tung Co-Founder", "Whitespace") == [("Alex Tung", "founder")]


def test_hyphenated_real_names_stay():
    assert names("co-founder and CEO Jean-Pierre Dubois said", "Whitespace") == [("Jean-Pierre Dubois", "co-founder & CEO")]


def test_yc_page_founders_come_from_the_page_data():
    from pathlib import Path

    from anvesh.people import listed_founders
    page = (Path(__file__).parent / "fixtures" / "yc_company_page_2026-12-03.html").read_text()
    url = "https://www.ycombinator.com/companies/tinfoil"
    assert listed_founders(page, url) == [
        Person("Tanya Verma", "founder & CEO", url, "https://www.linkedin.com/in/tanya-verma-130a23124/"),
        Person("Jules Drean", "co-founder & CTO", url, ""),  # no profile listed -> search link later
    ]  # is_active false (former founder) skipped
    assert listed_founders("<html><p>no data here</p></html>", url) == []
    assert listed_founders('<div data-page="{not json"></div>', url) == []


def test_investor_named_after_a_comma_is_not_the_startups_ceo():
    # yourstory FarMart feed item, 2026-12-03: Impact Fund Denmark's CEO was shown as FarMart's CEO
    text = ('"Our investment aims to accelerate that progress," said Lars Bo Bertram, CEO, Impact Fund Denmark. '
            "Alekh Sanghera, co-founder and CEO, FarMart, said")
    assert names(text, "FarMart") == [("Alekh Sanghera", "co-founder & CEO")]


def test_place_after_the_comma_is_not_another_company():
    assert names("Asha Rao, CEO, Mumbai-based Lupa Labs, said", "Lupa Labs") == [("Asha Rao", "CEO")]


def test_founded_by_list_stops_after_the_and():
    assert names("founded by Gautam Bhasin and Paras Jain, Secret Alchemist makes perfumes", "Secret Alchemist") == [
        ("Gautam Bhasin", "co-founder"), ("Paras Jain", "co-founder")]
    assert names("founded by Asha Rao, Vikram Shah and Meera Iyer in 2022") == [
        ("Asha Rao", "co-founder"), ("Vikram Shah", "co-founder"), ("Meera Iyer", "co-founder")]
    assert names("founded by Asha Rao, Prospurts Wealth offers") == [("Asha Rao", "founder")]


def test_slash_titles_are_cleaned():
    assert clean_title("Founder/CEO") == "founder & CEO"
