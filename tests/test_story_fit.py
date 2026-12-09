import pytest
from pydantic import ValidationError

from anvesh.careers import Board, Mark
from anvesh.companies import company_name
from anvesh.config import StoryFitFilter
from anvesh.dedupe import Story, story_key
from anvesh.signals import Signal
from anvesh.story_fit import NO_BOARD, NO_FIT, NOT_SOFTWARE, UNNAMED, fit_stories


def story(title, summary="", link=None):
    return Story(Signal("finsmes", title, link or f"https://x.test/{abs(hash(title))}", "x", None, "US", summary))


def job(title):
    return Signal("ashby:acme", title, f"https://jobs.test/{title}", "Acme", None, "GLOBAL", kind="job")


ON = StoryFitFilter(hide_no_fit=True, hide_unnamed=True, unknown_board="match")


def run(pairs, settings=ON):
    stories = [s for s, _ in pairs]
    marks = {story_key(s): m for s, m in pairs}
    return fit_stories(stories, marks, settings)


def test_off_by_default_sends_everything():
    s = story("Nox Metals raises $50M")
    send, hidden = run([(s, Mark("Nox Metals", Board("ashby", "nox", True, [job("Welder")])))], StoryFitFilter())
    assert send == [s] and hidden == []


def test_fitting_role_always_sent_even_if_not_software():
    s = story("Nox Metals raises $50M to expand metal supply")
    send, _ = run([(s, Mark("Nox Metals", Board("ashby", "nox", True, [job("SRE")]), fits=[job("SRE")]))])
    assert send == [s]


def test_board_read_no_fit_hidden():
    s = story("Dotfile raises $12M for its verification platform")
    send, hidden = run([(s, Mark("Dotfile", Board("ashby", "dotfile", True, [job("Account Executive")])))])
    assert send == [] and hidden == [(s, NO_FIT)]


def test_unnamed_hidden():
    s = story("IIT Bombay Startup Raises Seed Funding to Predict Semiconductor Chip Failures")
    _, hidden = run([(s, Mark(None, looked_up=False))])
    assert hidden == [(s, UNNAMED)]


def test_no_board_sent_only_when_software():
    ai = story("Burger Index secures $4M", summary="an AI data infrastructure startup")
    metal = story("Mottu raises $125M and becomes a unicorn", summary="motorcycle rentals for delivery riders")
    late = story("Crystil raises $6M to tie enterprise AI spend to teams")
    send, hidden = run([(ai, Mark("Burger Index")), (metal, Mark("Mottu")),
                        (late, Mark("Crystil", looked_up=False))])  # over max_companies_per_run
    assert send == [ai, late] and hidden == [(metal, NOT_SOFTWARE)]


def test_unknown_board_send_and_hide():
    s = story("Mottu raises $125M")
    assert run([(s, Mark("Mottu"))], StoryFitFilter(unknown_board="send"))[0] == [s]
    assert run([(s, Mark("Mottu"))], StoryFitFilter(unknown_board="hide"))[1] == [(s, NO_BOARD)]


def test_title_only_ignores_summary():
    s = story("Obin raises $35M", summary="cloud software for clinics")
    title_only = StoryFitFilter(unknown_board="match", match_fields=["title"])
    assert run([(s, Mark("Obin"))], title_only)[1] == [(s, NOT_SOFTWARE)]
    assert run([(s, Mark("Obin"))])[0] == [s]


def test_no_marks_means_no_judging():
    s = story("Mottu raises $125M")
    assert fit_stories([s], {}, ON) == ([s], [])


def test_bad_pattern_rejected():
    with pytest.raises(ValidationError):
        StoryFitFilter(software=["("])


@pytest.mark.parametrize("title,name", [
    ("Inco AI raises $45M seed round to automate AI inference optimization at scale", "Inco AI"),
    ("Overland AI raises $360M to develop autonomous military vehicles", "Overland AI"),
    ("French startup Mistral AI raises $600M", "Mistral AI"),
    ("Indian AI startup Sarvam raises $41M", "Sarvam"),
    ("Swiss AI raises $5M", None),
    ("AI raises $5M", None),
    ("A crypto wunderkind raised $35M from a16z, Thrive", None),
    ("nextesy raises $1M", "nextesy"),
    ("fintech nextesy raises $1M", "nextesy"),
])
def test_names_ending_in_ai_and_lowercase_descriptions(title, name):
    assert company_name(title) == name
