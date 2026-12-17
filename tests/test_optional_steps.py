"""2026-12-17: one bad company crashed contact lookups and the whole run sent nothing.
Optional steps now fail alone: logged, skipped, and the run still sends what it has."""

from anvesh.pipeline import optional_step


def test_crashing_step_returns_default_and_is_recorded(capsys):
    failures = []

    def boom(x):
        raise TypeError("argument of type 'NoneType' is not iterable")

    assert optional_step("contacts_jobs", failures, {}, boom, 1) == {}
    assert failures == ["contacts_jobs"]
    err = capsys.readouterr().err
    assert "Traceback" in err and "FAIL step:contacts_jobs: TypeError" in err


def test_working_step_is_untouched():
    failures = []
    assert optional_step("x", failures, None, lambda a, b=0: a + b, 2, b=3) == 5
    assert failures == []


def test_one_crashing_company_does_not_stop_the_others(monkeypatch):
    from datetime import UTC, datetime
    import anvesh.enrich as enrich
    from anvesh.config import EnrichSettings

    def fake(name, *args, **kwargs):
        if name == "Bad Co":
            raise TypeError("boom")
        return {"name": name, "v": enrich.RECORD_VERSION, "website": "https://good.ai", "website_how": "given",
                "emails": [], "people": []}

    monkeypatch.setattr(enrich, "enrich_company", fake)
    lookups = enrich._Lookups(None, EnrichSettings(per_run=5), None, datetime(2026, 12, 17, tzinfo=UTC), lambda: 0)
    bad = lookups.contact("Bad Co", "", "cncf", "", [])
    good = lookups.contact("Good Co", "", "cncf", "", [])
    assert bad.website == "" and good.website == "https://good.ai"
    assert lookups.failed == ["Bad Co"]
