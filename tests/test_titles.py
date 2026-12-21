import pytest

from anvesh.profile import Profile
from anvesh.titles import SENIORITY, TitleFilter


def make(**changes) -> TitleFilter:
    data = {"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1, "based_in": "india",
            "locations": ["india", "remote"], "visa": False}
    data.update(changes)
    return TitleFilter(Profile.model_validate(data))


@pytest.mark.parametrize(
    "title, kept, gate",
    [
        ("DevOps Engineer", True, "role"),
        ("Junior Site Reliability Engineer", True, "role"),
        ("Cloud Engineer (AWS)", True, "role"),
        ("DevOps / Cloud Engineer", True, "role"),
        ("MLOps/DevOps Engineer", True, "role"),  # your pick wins
        ("Software Engineer, Infrastructure", True, "role"),  # backend + devops ("infrastructure")
        ("Data Platform Engineer", False, "other_role"),  # data work: platform vetoed (Session 51b, maintainer 2026-12-04)
        ("Data Engineer", False, "other_role"),
        ("MLOps Engineer", False, "other_role"),
        ("Full Stack Developer", False, "other_role"),
        ("Senior DevOps Engineer", False, "seniority"),
        ("Sr. SRE", False, "seniority"),
        ("DevOps Engineer II", False, "seniority"),
        ("Lead Platform Engineer", False, "seniority"),
        ("Staff Site Reliability Engineer", False, "seniority"),
        ("Head of Infrastructure", False, "seniority"),
        ("Solutions Engineer", False, "no_role"),
        ("Linux System Administrator", True, "role"),
        ("Salesforce Business Systems Administrator", False, "no_role"),
    ],
)
def test_one_year_devops_profile(title, kept, gate):
    decision = make().decide(title)
    assert (decision.kept, decision.gate) == (kept, gate), decision.reason


def test_seniority_follows_experience():
    assert make(experience_years=2).decide("DevOps Engineer II").kept
    assert not make(experience_years=2).decide("Senior DevOps Engineer").kept
    assert make(experience_years=3).decide("Senior DevOps Engineer").kept
    assert not make(experience_years=3).decide("Staff SRE").kept
    assert make(experience_years=6).decide("Staff SRE").kept
    assert not make(experience_years=6).decide("Director of Platform Engineering").kept
    assert make(experience_years=10).decide("Director of Platform Engineering").kept


def test_seniority_table_is_sorted_and_lowercase():
    years = [y for y, _ in SENIORITY]
    assert years == sorted(years)
    assert all(w == w.lower() for _, words in SENIORITY for w in words)


def test_keep_rescues_other_role_but_not_seniority():
    f = make(advanced={"keep": ["MLOps"]})
    d = f.decide("MLOps Engineer")
    assert (d.kept, d.gate, d.word) == (True, "keep", "mlops")
    assert f.decide("Senior MLOps Engineer").gate == "seniority"


def test_exclude_wins_over_everything():
    d = make(advanced={"exclude": ["salesforce"]}).decide("Salesforce DevOps Engineer")
    assert (d.kept, d.gate, d.word) == (False, "exclude", "salesforce")


def test_unmatched_keep():
    d = make(advanced={"unmatched": "keep"}).decide("Solutions Engineer")
    assert d.kept and d.gate == "no_role"
    assert d.reason == "kept: no role family recognised (advanced.unmatched: keep)"


def test_seniority_words_are_whole_words():
    f = make()
    for title in ["DevOps Engineer (Leadership programme)", "Infrastructure Engineer, Srinagar", "Cloud Engineer, Vipani"]:
        assert f.decide(title).gate != "seniority", title


@pytest.mark.parametrize(
    "title, reason",
    [
        ("DevOps Engineer", "kept: devops role ('devops')"),
        ("Data Engineer", "dropped: data role, not one you picked ('data engineer')"),
        ("Senior DevOps Engineer", "dropped: too senior ('senior' usually means 3+ years)"),
        ("Accountant", "dropped: no role family recognised in the title"),
    ],
)
def test_reasons_in_plain_words(title, reason):
    assert make().decide(title).reason == reason


# --- Session 51: misses found in the jobs sent 2026-12-03/04 ---

def test_session51_title_misses():
    from anvesh.profile import Profile
    f = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1,
                                            "based_in": "india", "locations": ["india", "remote"], "visa": True}))
    dropped = ["Principle Devops Platform Engineer", "Engineer 4 - Site Reliability Engineering", "DevOps Manager",
               "Airframe Build Engineer (Early Career)", "Veeva Platform Engineer - CTI MD",
               "M&S Test Case Development and Production Engineer/Analyst", "Engineer 3 - DevOps"]
    kept = ["DevOps Engineer", "Associate Site Reliability Engineer", "Build Engineer", "Production Engineer",
            "Cloud Operations Engineer (L1)", "Founding Infrastructure Engineer", "Jr Engineer - Cloud Operations"]
    assert [t for t in dropped if f.decide(t).kept] == []
    assert [t for t in kept if not f.decide(t).kept] == []


def test_years_in_a_title_need_no_experience_word():
    from anvesh.years import years_asked
    assert years_asked("", title="Software Engineer - SRE/Devops, CI/CD - 7 to 10 years").years == 7
    assert years_asked("Founded 10 years ago.") is None  # descriptions still need "experience" nearby


def test_not_infra_platform_titles_dropped():
    from anvesh.profile import Profile
    f = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1,
                                            "based_in": "india", "locations": ["india", "remote"], "visa": True}))
    dropped = ["Data Visualization Platform Engineer", "Data Platform Engineer", "Integration Platform Engineer",
               "Platform Engineer, IAM Identity Gov. & Admin", "IT Systems Engineer, Client Platform Engineer, ChromeOS",
               "Natural Language Processing (NLP)-AI Platform Engineer",
               "Process Manager - Monitoring and Event Management (DevOps/SRE)"]
    kept = ["Storage Platform Engineer", "AI Platform Engineer", "Cloud & AI Platform Engineer (AWS)",
            "Platform Engineer / SRE / DevOps Engineer", "Integration Devops Engineer", "Kubernetes Platform Engineer"]
    assert [t for t in dropped if f.decide(t).kept] == []
    assert [t for t in kept if not f.decide(t).kept] == []


@pytest.mark.parametrize(
    "title, kept, gate",
    [
        # 2026-12-21: "Member of Technical Staff" is a plain engineer title at AI startups, not the Staff level
        ("Member of Technical Staff, Platform Engineering", True, "role"),
        ("Member of the Technical Staff - Infrastructure", True, "role"),
        ("MTS, Site Reliability (New Grad)", True, "role"),
        ("Member of Technical Staff (New Grad)", False, "no_role"),  # no infra word: not his roles, but not "senior"
        ("Staff Platform Engineer", False, "seniority"),
        ("Senior Member of Technical Staff, DevOps", False, "seniority"),
        # 2026-12-21: any manager title is a manager job ("Mgr, Site Reliability Engineering" was sent)
        ("Mgr, Site Reliability Engineering", False, "seniority"),
        ("Manager, Cloud Operations", False, "seniority"),
        ("DevOps Manager", False, "seniority"),
    ],
)
def test_mts_and_manager(title, kept, gate):
    decision = make().decide(title)
    assert (decision.kept, decision.gate) == (kept, gate), decision.reason
