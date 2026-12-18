"""2026-12-18: YC job pages. Jack & Jill sent YC startup jobs Anvesh never saw: it read YC's company list but not
each company's jobs page. Shape below is from the probe on 2026-12-18 (CircuitHub, Rescale)."""

import html
import json
from datetime import UTC, datetime

import httpx

from anvesh.careers import ATS, _yc
from anvesh.config import CareersSettings, HttpSettings, WatchCompany
from anvesh.http import Http
from anvesh.pipeline import unsent_jobs
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.state import State
from anvesh.titles import JobsResult, TitleFilter, filter_jobs
from anvesh.watch import watch_boards, watched_boards

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
JOBS = [
    {"id": 81917, "title": "Computer Vision Engineer", "url": "/companies/circuithub/jobs/js2U2cL-computer-vision-engineer",
     "location": "UK / Remote (US)", "type": "Full-time", "minExperience": "Any (new grads ok)",
     "visa": "US citizen/visa only", "salaryRange": "£80K - £150K GBP", "skills": ["Torch/PyTorch", "OpenCV"],
     "companyName": "CircuitHub", "createdAt": "2026-12-18T06:00:00Z"},
    {"id": 2, "title": "DevOps Engineer", "url": "/companies/circuithub/jobs/abc-devops", "location": "Bengaluru, KA, IN",
     "type": "Internship", "minExperience": "Any (new grads ok)", "visa": "", "salaryRange": "₹30K - ₹50K",
     "skills": ["Kubernetes"], "companyName": "CircuitHub", "createdAt": 1766037600},
    {"id": 3, "title": "Site Reliability Engineer", "url": "/companies/circuithub/jobs/sre", "location": "Remote",
     "type": "Full-time", "minExperience": "3+ years", "visa": "", "salaryRange": "", "skills": [],
     "companyName": "CircuitHub", "createdAt": "2026-12-18T05:00:00Z"},
]


def page(jobs):
    data = html.escape(json.dumps({"component": "Job", "props": {"company": {}, "jobPostings": jobs}}), quote=True)
    return f'<html><body><div id="app" data-page="{data}"></div></body></html>'


def http_for(pages):
    def handler(request):
        body = pages.get(request.url.path)
        return httpx.Response(200, text=body) if body else httpx.Response(404, text="no")
    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)),
                settings=HttpSettings(backoff_seconds=[0, 0]), sleep=lambda s: None)


def test_yc_page_jobs_are_read_with_experience_visa_and_internship():
    board = _yc("circuithub", http_for({"/companies/circuithub/jobs": page(JOBS)}), "CircuitHub")
    assert board.ats == "yc" and board.verified and len(board.jobs) == 3
    cv, devops, sre = board.jobs
    assert cv.link == "https://www.ycombinator.com/companies/circuithub/jobs/js2U2cL-computer-vision-engineer"
    assert cv.location == "UK / Remote (US)" and "Visa: US citizen/visa only" in cv.summary
    assert devops.title == "DevOps Engineer (Internship)" and devops.published  # epoch date read too
    assert "Experience: 3+ years" in sre.summary and sre.source == "yc:circuithub"
    assert board.url == "https://www.ycombinator.com/companies/circuithub/jobs"


def test_no_jobs_or_no_data_is_no_board():
    assert _yc("x", http_for({"/companies/x/jobs": page([])}), "X") is None
    assert _yc("x", http_for({"/companies/x/jobs": "<html>nothing</html>"}), "X") is None
    assert _yc("x", http_for({}), "X") is None


def test_filters_keep_the_india_internship_and_drop_the_rest():
    board = _yc("circuithub", http_for({"/companies/circuithub/jobs": page(JOBS)}), "CircuitHub")
    profile = Profile(roles=["devops", "sre", "platform", "cloud"], experience_years=1, based_in="india",
                      locations=["india", "remote"], visa=True)
    result = filter_jobs(board.jobs, TitleFilter(profile))
    kept = [s.title for s, _ in result.kept]
    why = {s.title: d.gate for s, d in result.dropped}
    assert kept == ["DevOps Engineer (Internship)"]
    assert why == {"Computer Vision Engineer": "other_role", "Site Reliability Engineer": "years_asked"}


def test_yc_boards_are_not_pinned_so_they_follow_the_cold_schedule(tmp_path):
    extra = [WatchCompany(name="CircuitHub", ats="yc", slug="circuithub", pinned=False),
             WatchCompany(name="Modal", ats="ashby", slug="modal")]
    boards = dict((r["slug"], r) for _, r in watched_boards(None, CareersSettings(), extra))
    assert boards["circuithub"]["pinned"] is False and boards["modal"]["pinned"] is True


def test_same_job_on_yc_and_ashby_in_one_run_is_sent_once():
    a = Signal("yc:acme", "DevOps Engineer", "https://www.ycombinator.com/companies/acme/jobs/1", "YC", None, "GLOBAL",
               kind="job", company="Acme")
    b = Signal("ashby:acme", "DevOps Engineer", "https://jobs.ashbyhq.com/acme/1", "Ashby", None, "GLOBAL",
               kind="job", company="Acme")
    jobs, reposts = unsent_jobs(JobsResult(kept=[(a, None), (b, None)], dropped=[]))
    assert len(jobs) == 1 and reposts == 1


def test_discovery_never_guesses_yc():
    from anvesh.careers import WATCH_ONLY_ATS
    assert "yc" in ATS and "yc" in WATCH_ONLY_ATS
    assert "yc" not in CareersSettings().ats


def test_cold_interval_per_job_system(tmp_path):
    """A cold YC board read 2 days ago is not due (yc: 3 days); a cold Ashby board read 2 days ago is (1 day)."""
    from anvesh.state import to_iso
    from datetime import timedelta
    state = State(tmp_path)
    cache, fetches = state.table("company_boards"), state.table("source_fetches")
    for ats, slug in (("yc", "acme"), ("ashby", "beta")):
        cache.upsert(slug, {"ats": ats, "slug": slug, "name": slug, "verified": True}, now=NOW)
        fetches.upsert(f"board:{ats}:{slug}", {"fetched": to_iso(NOW - timedelta(days=2))}, now=NOW)
    settings = CareersSettings(watch_cold_interval_minutes=1440, watch_cold_interval_per_ats={"yc": 4320},
                               watch_seconds=60)
    http = http_for({"/companies/acme/jobs": page([])})
    result = watch_boards(cache, http, settings, NOW, fetches)
    assert result.due == 1  # only the Ashby board
