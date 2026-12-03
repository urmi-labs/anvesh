"""json_api env_params: API keys come from the environment at request time and are never saved or printed."""

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import yaml

from anvesh.adapters.json_api import fetch_json
from anvesh.config import Source
from anvesh.http import Http
from anvesh.state import State

URL = "https://api.adzuna.com/v1/api/jobs/in/search/1?title_only=devops&sort_by=date&results_per_page=50"
FIXTURE = (Path(__file__).parent / "fixtures" / "adzuna_in_sample.json").read_text()


def adzuna(**kw):
    example = yaml.safe_load((Path(__file__).parent.parent / "config" / "sources.example.yaml").read_text())
    data = next(s for s in example["sources"] if s["name"] == "adzuna_in_devops")
    return Source.model_validate({**data, "url": URL, "enabled": True, **kw})


def test_env_vars_become_needs_and_turn_off_the_etag_cache():
    s = adzuna()
    assert s.needs == ["ADZUNA_APP_ID", "ADZUNA_APP_KEY"] and s.conditional is False


def test_env_param_must_name_an_env_var():
    with pytest.raises(ValueError, match="environment variable name"):
        adzuna(env_params={"app_key": "my-secret-key"})  # the key itself pasted in: refused


def test_params_merge_the_urls_own_query(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "id1")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key1")
    p = adzuna().query_params({"cursor": "c2"})
    assert p == {"title_only": "devops", "sort_by": "date", "results_per_page": "50", "app_id": "id1",
                 "app_key": "key1", "cursor": "c2"}
    plain = Source(name="x", adapter="json_api", url="https://x.example/api?a=1", fields={"title": "t", "link": "l"})
    assert plain.query_params() is None and plain.query_params({"cursor": "c"}) == {"a": "1", "cursor": "c"}


def test_fetch_sends_keys_keeps_query_parses_fields_and_saves_nothing(monkeypatch, tmp_path):
    monkeypatch.setenv("ADZUNA_APP_ID", "id1")
    monkeypatch.setenv("ADZUNA_APP_KEY", "key1")
    sent = []

    def handler(request):
        sent.append(request.url)
        return httpx.Response(200, text=FIXTURE, headers={"content-type": "application/json", "ETag": '"e1"'})

    cache = State(tmp_path).table("http_cache")
    http = Http(client=httpx.Client(transport=httpx.MockTransport(handler)), cache=cache, user_agent="t",
                sleep=lambda s: None)
    jobs = fetch_json(adzuna(), http, datetime(2026, 12, 3, 3, 0, tzinfo=UTC))
    assert sent[0].params["app_key"] == "key1" and sent[0].params["title_only"] == "devops"
    assert [(j.title, j.company, j.location, j.published) for j in jobs] == [
        ("DevOps Engineer", "Lupa Labs", "Pune, Maharashtra", "2026-12-03T02:14:09Z"),
        ("Site Reliability Engineer", "Acme Fintech", "Bengaluru, Karnataka", "2026-12-02T21:40:00Z")]
    assert jobs[0].link == "https://www.adzuna.in/details/5012345678"  # by id: no per-search token
    assert "key1" not in "".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())  # not in state


def test_missing_key_means_skipped_not_failed(monkeypatch):
    from anvesh.check import check_source
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    [result] = check_source(adzuna(), Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: 1/0))))
    assert result.verdict == "SKIP" and "ADZUNA_APP_ID" in result.reason


def test_a_future_created_date_counts_as_undated():
    # live 2026-12-03 03:47Z: some Adzuna `created` values were 07:05Z (hours ahead); first seen decides freshness
    from anvesh.adapters.json_api import parse_date
    now = datetime(2026, 12, 3, 3, 47, tzinfo=UTC)
    assert parse_date("2026-12-03T07:05:34Z", now) is None
    assert parse_date("2026-12-03T00:50:59Z", now) == "2026-12-03T00:50:59Z"


def test_example_has_five_title_searches_sharing_one_key():
    example = yaml.safe_load((Path(__file__).parent.parent / "config" / "sources.example.yaml").read_text())
    adz = [s for s in example["sources"] if s["name"].startswith("adzuna_in_")]
    assert len(adz) == 5 and all("title_only=" in s["url"] and "what_or" not in s["url"] for s in adz)
