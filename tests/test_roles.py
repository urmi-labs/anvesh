import pytest

from anvesh.roles import ALIASES, FAMILIES, check_role_names, compile_words, families_in, suggest, word_pattern


def test_seventeen_families_as_agreed():
    assert list(FAMILIES) == [
        "devops", "sre", "platform", "cloud", "security", "backend", "frontend", "fullstack", "mobile",
        "data", "ml", "mlops", "qa", "design", "product", "sales", "support",
    ]


def test_aliases_point_at_real_families():
    assert set(ALIASES.values()) <= set(FAMILIES)


@pytest.mark.parametrize(
    "title, expected",
    [
        ("DevOps Engineer", {"devops"}),
        ("Senior Site Reliability Engineer (SRE)", {"sre"}),
        ("Platform Engineer - Kubernetes", {"platform"}),
        ("Full-Stack Developer", {"fullstack"}),
        ("Fullstack Engineer", {"fullstack"}),
        ("Backend Engineer, Payments", {"backend"}),
        ("Software Engineer II", {"backend"}),
        ("SDE-2", {"backend"}),
        ("Data Platform Engineer", {"data"}),  # platform vetoed by "data" (Session 51b)
        ("MLOps Engineer", {"mlops"}),
        ("Cloud Security Engineer", {"security"}),  # a security job, not a cloud one
        ("iOS Developer", {"mobile"}),
        ("QA Automation Engineer", {"qa"}),
        ("Account Executive, India", {"sales"}),
        ("Product Designer", {"design"}),
        ("Head of Marketing", set()),
    ],
)
def test_families_in(title, expected):
    assert set(families_in(title)) == expected


@pytest.mark.parametrize("title", ["Ratios Analyst", "Pressre Operator", "Etloe Coordinator"])
def test_whole_words_only(title):
    # "ios" inside "Ratios", "sre" inside "Pressre", "etl" inside "Etloe" must not match
    found = families_in(title)
    assert "mobile" not in found and "sre" not in found and "data" not in found


def test_families_in_reports_the_word():
    assert families_in("Senior DevOps Engineer") == {"devops": "devops"}


def test_word_pattern_separators_and_plural():
    pattern = compile_words(["full stack", "ci cd"])
    for text in ["Full Stack", "full-stack", "FULLSTACK", "full/stack", "CI/CD Engineer", "ci-cd"]:
        assert pattern.search(text), text
    assert compile_words(["engineer"]).search("Platform Engineers")
    assert compile_words([]) is None
    with pytest.raises(ValueError):
        word_pattern("  - ")


def test_suggest():
    assert suggest("devosp") == "devops"
    assert suggest("site reliability") == "sre"
    assert suggest("Full Stack") == "fullstack"
    assert suggest("astronaut") is None


def test_check_role_names():
    check_role_names(["devops", "sre"])  # no error
    with pytest.raises(ValueError, match=r"'devosp' is not a role family \(did you mean devops\?\)"):
        check_role_names(["devosp"])
    with pytest.raises(ValueError, match="'astronaut' is not a role family. Families: devops"):
        check_role_names(["astronaut"])


# --- vetoes (Session 51): a family word that means another job when another word is in the title ---



from anvesh.roles import vetoed_in


@pytest.mark.parametrize("title, families", [
    ("M&S Test Case Development and Production Engineer/Analyst", {}),  # AV via 4dayweek, 2026-12-04
    ("Veeva Platform Engineer - CTI MD", {}),  # Eli Lilly via Adzuna, 2026-12-04
    ("Salesforce Marketing Cloud Engineer", {}),
    ("SAP Basis Cloud Engineer", {}),
    ("Civil Infrastructure Engineer", {}),
    ("Video Production Engineer", {}),
    ("Production Engineer", {"sre": "production engineer"}),
    ("Platform Engineer", {"platform": "platform engineer"}),
    ("Oracle Cloud Infrastructure Engineer", {"devops": "infrastructure", "cloud": "cloud infrastructure"}),
    ("Cloud Engineer (AWS)", {"cloud": "cloud engineer"}),
])
def test_vetoes(title, families):
    assert families_in(title) == families


def test_vetoed_in_says_why():
    assert vetoed_in("Veeva Platform Engineer") == [("platform engineer", "Veeva")]
    assert vetoed_in("Platform Engineer") == []
