"""json_api format next_data: Next.js pages (Cutshort) read from their __NEXT_DATA__ JSON.

Fixture: the shape of https://cutshort.io/jobs/devops-jobs on 2026-12-02 (first record = the real first job,
description shortened; two more made-up records for junior / unknown remote values)."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from anvesh.adapters.base import SourceError
from anvesh.adapters.json_api import dig, fetch_json, next_data
from anvesh.check import run_check
from anvesh.config import Source, SourcesConfig
from anvesh.http import Http
from anvesh.years import years_asked

PAGE = (Path(__file__).parent / "fixtures" / "cutshort_devops_2026-12-02.html").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
CUTSHORT = {
    "name": "cutshort_devops",
    "adapter": "json_api",
    "format": "next_data",
    "kind": "job",
    "url": "https://cutshort.io/jobs/devops-jobs",
    "region": "IN",
    "items": "props.pageProps.dehydratedState.queries.0.state.data.data.pageData.jobs",
    "fields": {
        "title": "headline",
        "link": "publicUrl",
        "company": "companyDetails.name",
        "published": "jobFactSummary.postedDate",
        "summary_template": "Experience: {jobFactSummary.experience}. {sanitizedComment}",
        "salary": "salaryRangeText",
        "location": "locationsText",
        "remote": "remoteType",
        "remote_values": {"remote_not_okay": False, "fully_remote": True},
        "website": "companyDetails.links.website",
    },
}


def http_serving(body, status=200):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, text=body)))
    return Http(client=client, user_agent="t", sleep=lambda s: None)


def test_dig_takes_list_positions():
    data = {"a": [{"b": 1}, {"b": 2}]}
    assert dig(data, "a.1.b") == 2
    assert dig(data, "a.5.b") is None and dig(data, "a.x") is None


def test_next_data_extracts_the_json():
    assert next_data(PAGE)["page"] == "/jobs/[slug]"
    with pytest.raises(SourceError, match="no __NEXT_DATA__"):
        next_data("<html><body>plain page</body></html>")
    with pytest.raises(SourceError, match="not valid JSON"):
        next_data('<script id="__NEXT_DATA__" type="application/json">{broken</script>')


def test_cutshort_page_becomes_job_signals():
    signals = fetch_json(Source.model_validate(CUTSHORT), http_serving(PAGE), now=NOW)
    first, junior, other = signals
    assert first.title == "DevOps Engineer" and first.company == "Mphasis"  # the client, not the recruiter
    assert first.published == "2026-11-30T09:47:14Z" and first.kind == "job"
    assert first.salary == "₹12L - ₹21L / yr" and first.location == "Delhi, Gurugram, Noida"
    assert first.remote is False and first.website == "https://mphasis.com"
    assert first.summary.startswith("Experience: 8 - 15 years. 🚀 We're Hiring")
    assert "<p>" not in first.summary
    assert junior.remote is True and junior.summary == "Experience: 0 - 2 years. Kubernetes, Terraform & AWS."
    assert other.remote is None  # a value not in remote_values = not stated
    assert other.salary == "" and other.website == ""


def test_experience_in_the_summary_feeds_the_years_rule():
    first, junior, _ = fetch_json(Source.model_validate(CUTSHORT), http_serving(PAGE), now=NOW)
    assert years_asked(first.title, first.summary).years == 8
    assert years_asked(junior.title, junior.summary).years == 0


def test_page_without_next_data_is_a_source_error():
    with pytest.raises(SourceError, match="cutshort_devops: page has no __NEXT_DATA__"):
        fetch_json(Source.model_validate(CUTSHORT), http_serving("<html>Just a moment...</html>"), now=NOW)


def test_wrong_items_path_is_a_source_error():
    bad = {**CUTSHORT, "items": "props.pageProps.nothing"}
    with pytest.raises(SourceError, match="no list at items path"):
        fetch_json(Source.model_validate(bad), http_serving(PAGE), now=NOW)


def test_next_data_only_for_single_page_json_api():
    with pytest.raises(ValidationError, match="next_data is for json_api"):
        Source.model_validate({"name": "x", "adapter": "rss", "url": "https://x.com", "format": "next_data"})
    with pytest.raises(ValidationError, match="next_data is for json_api"):
        Source.model_validate({**CUTSHORT, "pages": 2, "cursor_field": "next"})


def test_check_sources_counts_next_data_records():
    config = SourcesConfig.model_validate({"sources": [CUTSHORT]})
    [ok] = run_check(config, http_serving(PAGE), echo=lambda s: None)
    assert (ok.verdict, ok.items) == ("OK", 3)
    [bad] = run_check(config, http_serving("<html>no data</html>"), echo=lambda s: None)
    assert bad.verdict == "FAIL" and "no __NEXT_DATA__" in bad.reason


def test_dotted_title_template():
    source = Source.model_validate({**CUTSHORT, "fields": {**CUTSHORT["fields"], "title": None,
                                                           "title_template": "{headline} at {companyDetails.name}"}})
    first = fetch_json(source, http_serving(PAGE), now=NOW)[0]
    assert first.title == "DevOps Engineer at Mphasis"
