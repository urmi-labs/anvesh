"""filters.yaml watchlist: accelerators and investors named in funding stories."""

from datetime import UTC, datetime

from anvesh.config import DigestSettings, FiltersConfig, Watchlist, load_filters
from anvesh.dedupe import Story
from anvesh.digest import build_messages
from anvesh.signals import Signal
from anvesh.watchlist import Backers

NOW = datetime(2026, 11, 30, 6, 0, tzinfo=UTC)


def story(title, summary="", source="inc42"):
    s = Signal(source, title, f"https://news.example/{abs(hash(title))}", source, None, "IN", summary)
    return Story(s, [source], signals=[s])


def names(title, summary="", watchlist=None):
    return [b.name for b in Backers(watchlist or Watchlist()).of(story(title, summary))]


def test_finds_accelerators_and_investors():
    assert names("Antler-backed Kyma raises $2M led by Accel") == ["Antler", "Accel"]  # boosted first
    assert names("Lupa raises seed", "The YC W26 startup ...") == ["Y Combinator"]
    assert names("Zeta secures $5M from Peak XV Surge") == ["Peak XV Surge"]  # not also "Peak XV"
    assert names("Acme raises $10M from Andreessen Horowitz") == ["a16z"]


def test_whole_words_only():
    assert names("Accelerated growth: Kyma raises $2M") == []  # not Accel
    assert names("Yclip raises $1M") == []  # not YC
    assert names("Revenue surge helps Zeta raise $5M") == []  # "surge" alone is not Peak XV Surge


def test_match_fields_and_off():
    assert names("Kyma raises $2M", "backed by Antler", Watchlist(match_fields=["title"])) == []
    assert names("Antler-backed Kyma raises", watchlist=Watchlist(enabled=False)) == []


def test_digest_tags_and_boosts():
    plain = story("Acme raises $5M seed round")
    antler = story("Kyma raises $2M", "Kyma, part of Antler's latest cohort, ...")
    accel = story("Zeta raises $8M led by Accel")
    counts = {"new": 3, "stories": 3, "fetched": 3, "sources": 1}
    [message], _ = build_messages([plain, accel, antler], counts, DigestSettings(layout="compact"), watchlist=Watchlist())
    lines = [line for line in message.text.split("\n") if line.startswith("•")]
    assert "Kyma raises $2M</a> · Antler" in lines[0]  # boosted to the top
    assert "Acme raises $5M seed round</a> · inc42" in lines[1]  # investors are not boosted: order kept
    assert "Zeta raises $8M led by Accel</a> · Accel" in lines[2]
    [kept], held = build_messages([plain, accel, antler], counts, DigestSettings(layout="compact", max_stories=1),
                                  watchlist=Watchlist())
    assert "Kyma" in kept.text and held == 2  # the boosted story is never the one held back


def test_max_backers():
    s = story("Kyma raises $2M from Accel, Lightspeed, Sequoia and Antler")
    counts = {"new": 1, "stories": 1, "fetched": 1, "sources": 1}
    [m], _ = build_messages([s], counts, DigestSettings(layout="compact", max_backers=2), watchlist=Watchlist())
    assert "· Antler, Sequoia ·" in m.text  # boosted first, then watchlist order
    [m], _ = build_messages([s], counts, DigestSettings(layout="compact", max_backers=0), watchlist=Watchlist())
    assert "Antler" not in m.text.split("</a>")[1]


def test_example_filters_file_has_the_default_list(tmp_path):
    import shutil
    from pathlib import Path
    shutil.copy(Path(__file__).parent.parent / "config" / "filters.example.yaml", tmp_path / "filters.yaml")
    assert load_filters(tmp_path).watchlist == FiltersConfig().watchlist


def test_more_accelerators_are_tagged():
    from anvesh.config import FiltersConfig
    from anvesh.dedupe import Story
    from anvesh.signals import Signal
    from anvesh.watchlist import Backers
    finder = Backers(FiltersConfig().watchlist)
    def names(title):
        s = Signal("x", title, "https://x.example/a", "p", None, "GLOBAL")
        return [b.name for b in finder.of(Story(s, ["x"], signals=[s]))]
    assert names("Lupa Labs raises $2M after Startmate and Flat6Labs programmes") == ["Startmate", "Flat6Labs"]
    assert names("Start-Up Chile backs Lupa") == ["Start-Up Chile"]
    assert names("Spacecraft startup raises from NAVER D2SF") == ["NAVER D2SF"]
    assert names("Ace raises $3M to grow its ventures") == []  # "ace ventures" only as the phrase
