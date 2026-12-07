"""profile.yaml avoid_industries / avoid_companies: stories and jobs naming them are dropped."""

from datetime import UTC, datetime

import httpx
import pytest
from pydantic import ValidationError

from anvesh.config import FiltersConfig, SourcesConfig
from anvesh.http import Http
from anvesh.industries import INDUSTRIES, Avoid
from anvesh.pipeline import run_pass, summary_line
from anvesh.profile import Profile
from anvesh.signals import Signal
from anvesh.titles import TitleFilter, filter_jobs

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
BASE = {"roles": ["devops", "sre"], "experience_years": 1, "based_in": "india", "locations": ["india", "remote"],
        "visa": False}
FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>Feed</title>
<item><title>Chainly raises $5M seed to build a blockchain payments rail</title><link>https://n.example/1</link>
<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title>Acme AI raises $8M Series A for cloud cost software</title><link>https://n.example/2</link>
<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title>BetKing raises $3M seed</title><link>https://n.example/3</link>
<description>The sports betting app ...</description>
<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item>
<item><title>Nimbus raises $2M for its developer platform</title><link>https://n.example/4</link>
<pubDate>Wed, 02 Dec 2026 08:00:00 GMT</pubDate></item>
</channel></rss>"""


def profile(**extra):
    return Profile.model_validate({**BASE, **extra})


def job(title, company="Acme", summary=""):
    return Signal(source="board", title=title, link=f"https://j.example/{title}", publisher="board",
                  published=None, region="IN", summary=summary, kind="job", company=company)


def test_unknown_industry_is_a_profile_error_with_a_suggestion():
    with pytest.raises(ValidationError, match=r"'web3' is not an industry Anvesh knows \(did you mean crypto\?\)"):
        profile(avoid_industries=["web3"])
    assert profile(avoid_industries=["Crypto", "gambling"]).avoid_industries == ["crypto", "gambling"]


def test_words_are_whole_words():
    avoid = Avoid(["crypto"], [])
    assert avoid.hit("Blockchain DevOps Engineer") == "industry you avoid: crypto ('blockchain')"
    assert avoid.hit("NFTs for artists") == "industry you avoid: crypto ('nft')"
    assert avoid.hit("Cryptography Engineer") is None  # 'crypto' is a whole word only
    assert not Avoid([], [])


def test_every_industry_word_compiles():
    for name in INDUSTRIES:
        Avoid([name], []).hit("x")


def test_jobs_dropped_by_title_or_company_not_description():
    tf = TitleFilter(profile(avoid_industries=["crypto"], avoid_companies=["Binance"]))
    result = filter_jobs([
        job("DevOps Engineer", company="Binance"),
        job("Blockchain Infrastructure Engineer"),
        job("DevOps Engineer", summary="Nice to have: blockchain experience"),
    ], tf)
    assert [s.title for s, _ in result.kept] == ["DevOps Engineer"]
    reasons = [d.reason for _, d in result.dropped]
    assert reasons == ["dropped: company you avoid: binance",
                       "dropped: industry you avoid: crypto ('blockchain')"]
    assert result.dropped_by_gate() == {"avoided": 2}


def test_stories_naming_an_avoided_industry_or_company_are_not_sent():
    http = Http(client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=FEED))),
                user_agent="t", sleep=lambda s: None)
    sources = SourcesConfig.model_validate({"sources": [{"name": "news", "adapter": "rss",
                                                         "url": "https://n.example/feed"}]})
    me = profile(avoid_industries=["crypto", "gambling"], avoid_companies=["nimbus"])
    result = run_pass(sources, FiltersConfig(), http, NOW, profile=me)
    assert [s.signal.title for s in result.new] == ["Acme AI raises $8M Series A for cloud cost software"]
    assert [r for _, r in result.avoided] == ["industry you avoid: crypto ('blockchain')",
                                              "industry you avoid: gambling ('betting')",  # from the summary
                                              "company you avoid: nimbus"]
    assert "3 avoided" in summary_line(result)
    plain = run_pass(sources, FiltersConfig(), http, NOW, profile=profile())
    assert len(plain.new) == 4 and plain.avoided == []


def test_avoid_employers_checks_only_the_hiring_company():
    tf = TitleFilter(profile(avoid_employers=["Infosys", "consulting", "bsr & co"]))
    assert tf.check_avoid(job("Site Reliability Engineer", company="Infosys")).note == "employer you avoid: infosys"
    assert tf.check_avoid(job("DevOps Engineer", company="GeekSoft Consulting")).note == "employer you avoid: consulting"
    assert tf.check_avoid(job("Cloud DevOps Consultant", company="BSR & Co")).note == "employer you avoid: bsr & co"
    # the title is not checked, and whole words only
    assert tf.check_avoid(job("DevOps Engineer (ex-Infosys team)", company="Acme")) is None
    assert tf.check_avoid(job("DevOps Engineer", company="Infosystems Labs")) is None


def test_avoid_employers_leave_funding_stories_alone():
    avoid = Avoid([], [])  # the story check is built without employers
    assert not avoid
    assert Avoid([], [], ["infosys"]).hit("Ex-Infosys founders raise $3M") is None
