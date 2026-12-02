"""E4: labelled email guesses for founders, only for mail-receiving company domains."""

import httpx

from anvesh.guess import has_mx, learn_pattern, local_part, name_parts, person_emails
from anvesh.http import Http

PEOPLE = [{"name": "Asha Rao", "title": "co-founder & CEO", "found_on": "x"},
          {"name": "Vikram Shah", "title": "CTO", "found_on": "x"}]


def test_name_parts_and_patterns():
    assert name_parts("Asha K. Rao") == ("asha", "rao")
    assert name_parts("José Núñez") is None  # no a-z guess for other letters
    assert name_parts("Madonna") is None
    assert local_part("Asha Rao", "first.last") == "asha.rao"
    assert local_part("Asha Rao", "flast") == "arao"


def test_learn_pattern_from_a_found_address_of_a_known_person():
    assert learn_pattern(["hello@lupa.ai", "vikram.shah@lupa.ai"], ["Asha Rao", "Vikram Shah"]) == "first.last"
    assert learn_pattern(["hello@lupa.ai", "zeno@lupa.ai"], ["Asha Rao"]) is None


def test_person_emails_found_beats_guessed_and_needs_mx():
    found = [("vikram.shah@lupa.ai", "https://lupa.ai/team"), ("hello@lupa.ai", "https://lupa.ai/")]
    out = person_emails(PEOPLE, "lupa.ai", found, mx=True)
    assert out["Vikram Shah"] == {"address": "vikram.shah@lupa.ai", "how": "found", "where": "https://lupa.ai/team"}
    assert out["Asha Rao"] == {"address": "asha.rao@lupa.ai", "how": "guessed", "pattern": "first.last"}
    plain = person_emails(PEOPLE, "lupa.ai", [("hello@lupa.ai", "https://lupa.ai/")], mx=True)
    assert plain["Asha Rao"]["address"] == "asha@lupa.ai" and plain["Asha Rao"]["pattern"] == "first (common pattern)"
    assert person_emails(PEOPLE, "lupa.ai", [], mx=False) == {}  # no mail servers: no guesses
    assert person_emails(PEOPLE, "lupa.ai", [], mx=None) == {}  # lookup failed: no guesses


def doh(answer):
    return Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=answer))),
                user_agent="t", sleep=lambda s: None)


def test_has_mx():
    assert has_mx("lupa.ai", doh({"Status": 0, "Answer": [{"type": 15, "data": "10 mx.lupa.ai."}]})) is True
    assert has_mx("lupa.ai", doh({"Status": 0, "Answer": [{"type": 5, "data": "x"}]})) is False
    assert has_mx("nope.ai", doh({"Status": 3})) is False
    broken = Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: (_ for _ in ()).throw(
        httpx.ConnectError("x")))), user_agent="t", sleep=lambda s: None)
    assert has_mx("lupa.ai", broken) is None
