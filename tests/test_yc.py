"""FS4: YC directory (yc-oss hiring.json) as a source of newly funded startups."""

from datetime import UTC, datetime

import httpx
import pytest

from anvesh.adapters.json_api import parse_records
from anvesh.careers import mark_stories
from anvesh.config import CareersSettings, FiltersConfig, Source
from anvesh.dedupe import Story
from anvesh.filters import apply_filters
from anvesh.http import Http

NOW = datetime(2026, 11, 29, 16, 0, tzinfo=UTC)
RECORDS = [
    {"name": "Acme", "slug": "acme", "one_liner": "Infrastructure for AI agents", "batch": "Winter 2026",
     "url": "https://www.ycombinator.com/companies/acme", "website": "https://acme.dev", "isHiring": True},
    {"name": "Oldco", "slug": "oldco", "one_liner": "Payroll", "batch": "Summer 2012",
     "url": "https://www.ycombinator.com/companies/oldco", "isHiring": True},
    {"name": "Nolinerco", "slug": "nolinerco", "one_liner": None, "batch": "Fall 2025",
     "url": "https://www.ycombinator.com/companies/nolinerco", "isHiring": True},
]


def yc_source(**changes):
    data = {"name": "yc_hiring", "adapter": "json_api", "url": "https://yc-oss.github.io/api/companies/hiring.json",
            "region": "GLOBAL", "all_funded": True, "items": "", "where": {"batch": "2025|2026"},
            "fields": {"title_template": "{name} (YC {batch}): {one_liner}", "link": "url", "company": "name",
                       "summary": "one_liner"}}
    data.update(changes)
    return Source.model_validate(data)


def test_title_template_and_where():
    signals = parse_records(yc_source(), RECORDS, NOW)
    assert [s.title for s in signals] == ["Acme (YC Winter 2026): Infrastructure for AI agents",
                                          "Nolinerco (YC Fall 2025)"]  # missing one_liner: no dangling ":"
    assert signals[0].company == "Acme" and signals[0].link == "https://www.ycombinator.com/companies/acme"
    assert signals[0].published is None  # undated: counts from first seen; seen memory stops repeats


def test_all_funded_skips_raises_patterns_only_for_that_source():
    signals = parse_records(yc_source(), RECORDS, NOW)
    kept = apply_filters(signals, [yc_source()], FiltersConfig(), NOW).kept
    assert len(kept) == 2
    plain = yc_source(all_funded=False)
    assert apply_filters(signals, [plain], FiltersConfig(), NOW).kept == []  # no "raises" in the title


def test_config_checks():
    with pytest.raises(ValueError, match="title or title_template"):
        yc_source(fields={"link": "url"})
    with pytest.raises(ValueError, match="not a valid regex"):
        yc_source(where={"batch": "(2025"})


def test_careers_uses_company_field_not_headline():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(404)

    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), user_agent="t", sleep=lambda s: None)
    [signal] = parse_records(yc_source(), RECORDS[:1], NOW)
    marks = mark_stories([Story(signal, ["yc_hiring"], signals=[signal])], None, http, CareersSettings())
    [mark] = marks.values()
    assert mark.company == "Acme" and mark.board is None
    assert "/v1/boards/acme" in calls  # looked up by the company field, not a word from the headline


def test_story_where_marks_older_batches_queue_only():
    """2026-12-10: older YC companies still hiring feed careers discovery but never become stories."""
    signals = parse_records(yc_source(where={}, story_where={"batch": "2025|2026"}), RECORDS, NOW)
    assert [(s.company, s.queue_only) for s in signals] == [("Acme", False), ("Oldco", True), ("Nolinerco", False)]
    assert all(not s.queue_only for s in parse_records(yc_source(), RECORDS, NOW))  # no story_where: as before
    with pytest.raises(ValueError, match="story_where.batch"):
        yc_source(story_where={"batch": "(2025"})
