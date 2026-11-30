"""Board watch step e: team size, founding tag and stated salary in job alerts."""

from datetime import UTC, datetime

from anvesh.adapters.json_api import parse_records
from anvesh.careers import lever_salary
from anvesh.config import DigestSettings, Source
from anvesh.digest import is_founding, job_line
from anvesh.signals import Signal

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def job(title="DevOps Engineer", team=None, salary=""):
    return Signal("ashby:lupa", title, "https://jobs.ashbyhq.com/lupa/1", "Ashby", "2026-11-30T01:00:00Z", "GLOBAL",
                  kind="job", company="Lupa", location="Remote", team_size=team, salary=salary)


def test_job_line_shows_salary_team_and_founding():
    line = job_line(job(team=8, salary="$120K – $160K • Offers Equity"), DigestSettings(), NOW)
    assert "· Remote · $120K – $160K • Offers Equity · team 8 · founding · 5h ago" in line


def test_extras_can_be_turned_off():
    settings = DigestSettings(show_salary=False, show_team_size=False, founding_team_max=0)
    line = job_line(job(team=8, salary="$120K"), settings, NOW)
    assert "$120K" not in line and "team" not in line and "founding" not in line


def test_founding_rules():
    assert is_founding(job("Founding Infrastructure Engineer", team=200))  # the title says so
    assert is_founding(job(team=10)) and not is_founding(job(team=11))
    assert not is_founding(job(team=None)) and not is_founding(job(team=5), team_max=0)
    assert not is_founding(job("Cofounding partner"))  # whole word only


def test_lever_salary():
    assert lever_salary({"min": 90000, "max": 120000, "currency": "USD", "interval": "per-year-salary"}) == \
        "USD 90,000–120,000 per year"  # Lever's interval "per-year-salary"
    assert lever_salary({"min": 50, "currency": "EUR", "interval": "per-hour-wage"}) == "EUR 50 per hour"
    assert lever_salary(None) == "" and lever_salary({"currency": "USD"}) == ""


def test_ashby_compensation_is_read():
    import json

    import httpx

    from anvesh.careers import find_board
    from anvesh.http import Http
    data = {"jobs": [{"title": "SRE", "jobUrl": "https://jobs.ashbyhq.com/acme/1", "publishedAt": "2026-11-29T00:00:00Z",
                      "descriptionPlain": "Acme keeps things up.",
                      "compensation": {"compensationTierSummary": "₹18L – ₹25L"}}]}
    http = Http(client=httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=json.dumps(data).encode()) if r.url.host == "api.ashbyhq.com"
        else httpx.Response(404))), user_agent="t", sleep=lambda s: None)
    assert find_board("Acme", http).jobs[0].salary == "₹18L – ₹25L"


def test_team_size_from_yc_list_reaches_watched_jobs(tmp_path):
    from test_discovery import make_http  # pytest puts tests/ on the import path

    from anvesh.config import CareersSettings
    from anvesh.discovery import enqueue
    from anvesh.state import State, to_iso
    from anvesh.watch import watch_boards
    source = Source.model_validate({
        "name": "yc_hiring", "adapter": "json_api", "url": "https://yc-oss.github.io/api/companies/hiring.json",
        "region": "GLOBAL", "all_funded": True, "items": "",
        "fields": {"title_template": "{name}", "link": "url", "company": "name", "team_size": "team_size"}})
    [yc, bad] = parse_records(source, [
        {"name": "Lupa Labs Inc", "url": "https://www.ycombinator.com/companies/lupa-labs", "team_size": 6},
        {"name": "Big", "url": "https://www.ycombinator.com/companies/big", "team_size": "lots"}], NOW)
    assert yc.team_size == 6 and bad.team_size is None
    state = State(tmp_path)
    queue, cache = state.table("board_queue"), state.table("company_boards")
    enqueue(queue, [yc], [], NOW)
    cache.upsert("lupa labs inc", {"name": "Lupa Labs Inc", "ats": "ashby", "slug": "lupa", "verified": True,
                                   "jobs": 1, "checked": to_iso(NOW), "none": False}, now=NOW)
    w = watch_boards(cache, make_http(), CareersSettings(), NOW, None, queue=queue)
    assert [j.team_size for j in w.jobs] == [6]
