"""Full job text for snippet-only sources (Adzuna), 2026-12-04: EY '6 to 8 years', SAP '12+ years'."""

import httpx

from anvesh.fulltext import full_text_check, job_text
from anvesh.http import Http
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.titles import TitleFilter

ME = TitleFilter(Profile.model_validate({"roles": ["devops", "sre", "platform", "cloud"], "experience_years": 1,
                                         "based_in": "india", "locations": ["india", "remote"], "visa": True}))
EY = ("<html><body><h1>DE-Cloud Infrastructure and DevOps Engineer-GDSF02</h1><p>At EY, you'll have the chance"
      " ...</p><h3>To qualify for the role, you must have</h3><ul><li>BE/B.Tech/MCA with a sound industry experience"
      " of 6 to 8 years</li></ul><h2>Similar jobs</h2><a>Senior DevOps Lead</a></body></html>")
JUNIOR = ("<html><body><h1>DevOps Engineer</h1><p>We hire freshers with 0-1 years of experience in AWS.</p>"
          "<h2>Similar jobs</h2><p>Lead SRE, 8+ years of experience</p></body></html>")
LDJSON = ('<html><script type="application/ld+json">{"@type": "JobPosting", "title": "SRE", "description":'
          ' "&lt;p&gt;Remote. You must be based in the United States.&lt;/p&gt;"}</script><body>x</body></html>')


def job(link, source="adzuna_in_devops", summary="At EY, you'll have the chance ..."):
    return Signal(source, "DevOps Engineer", link, "Adzuna", None, "IN", summary, kind="job", company="Co",
                  location="Chennai, Tamil Nadu", remote=False)


def http(log):
    pages = {"/details/1": EY, "/details/2": JUNIOR, "/details/3": LDJSON}

    def handler(request):
        log.append(request.url.path)
        page = pages.get(request.url.path)
        return httpx.Response(200, text=page) if page else httpx.Response(404)

    return Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)


def test_job_text_stops_at_similar_jobs_and_reads_json_ld():
    assert "6 to 8 years" in job_text(EY) and "Senior DevOps Lead" not in job_text(EY)
    assert job_text(LDJSON) == "Remote. You must be based in the United States."


def test_full_text_drops_what_the_snippet_hid():
    log = []
    jobs = [job("https://www.adzuna.in/details/1"), job("https://www.adzuna.in/details/2", summary="x"),
            job("https://www.adzuna.in/details/9"), job("https://x.example/a", source="jobicy")]
    keep, dropped = full_text_check(jobs, {"adzuna_in_devops"}, ME, http(log))
    assert [j.link for j, _ in dropped] == ["https://www.adzuna.in/details/1"]
    assert "6+ years" in dropped[0][1] or "6 to 8 years" in dropped[0][1]
    assert [j.link for j in keep] == ["https://www.adzuna.in/details/2", "https://www.adzuna.in/details/9",
                                      "https://x.example/a"]  # 404 page: sent as it was; other sources: not read
    assert "/a" not in log  # only full_text sources are read


def test_full_text_residency_from_json_ld():
    remote = Signal("adzuna_in_sre", "SRE", "https://www.adzuna.in/details/3", "Adzuna", None, "IN", "Remote.",
                    kind="job", company="Co", location="Remote", remote=True)
    keep, dropped = full_text_check([remote], {"adzuna_in_sre"}, ME, http([]))
    assert keep == [] and "must be based in the United States" in dropped[0][1]


def test_page_limit():
    jobs = [job(f"https://www.adzuna.in/details/{i}") for i in (1, 1, 1)]
    log = []
    keep, dropped = full_text_check(jobs, {"adzuna_in_devops"}, ME, http(log), limit=1)
    assert len(log) == 1 and len(dropped) == 1 and len(keep) == 2


def test_expert_title_is_senior():
    assert ME.decide("Platform Engineering Expert").kept is False
