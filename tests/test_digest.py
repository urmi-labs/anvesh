import httpx

from anvesh.config import DigestSettings, Settings, load_settings
from anvesh.dedupe import Story, story_key
from anvesh.digest import build_messages, story_line, visible_length
from anvesh.signals import Signal
from anvesh.telegram import Telegram, TelegramError

COUNTS = {"new": 3, "stories": 3, "fetched": 40, "sources": 5}


def story(title, region="IN", source="inc42", link="https://inc42.com/a", also=()):
    s = Signal(source, title, link, "Pub", None, region)
    return Story(s, [source, *also])


def test_line_hides_link_behind_escaped_title():
    line = story_line(story("Munich's R&D <AI> startup raises $5M", link="https://x.example/?a=1&b=2"), DigestSettings(layout="compact"))
    assert line == ('• <a href="https://x.example/?a=1&amp;b=2">Munich\'s R&amp;D &lt;AI&gt; startup raises $5M</a>'
                    " · inc42")


def test_line_counts_other_sources():
    line = story_line(story("M raises $9 Mn", also=("finsmes", "gnews")), DigestSettings(layout="compact"))
    assert line.endswith(" · inc42 +2")
    assert " · " not in story_line(story("M raises"), DigestSettings(layout="compact", show_sources=False))


def test_grouped_by_region_in_configured_order():
    stories = [story("A raises", "GLOBAL"), story("B raises", "IN"), story("C raises", "EU"), story("D raises", "IN")]
    [msg], held = build_messages(stories, COUNTS, DigestSettings(layout="compact"))
    assert held == 0
    assert msg.text.startswith("<b>Anvesh: 3 newly funded startups</b>")
    order = [line for line in msg.text.splitlines() if line.startswith("<b>") and "Anvesh" not in line]
    assert order == ["<b>IN</b>", "<b>GLOBAL</b>", "<b>EU</b>"]
    assert [s.signal.title for s in msg.stories] == ["B raises", "D raises", "A raises", "C raises"]


def test_ungrouped_keeps_source_order():
    stories = [story("A raises", "GLOBAL"), story("B raises", "IN")]
    [msg], _ = build_messages(stories, COUNTS, DigestSettings(layout="compact", group_by_region=False))
    assert "<b>IN</b>" not in msg.text
    assert [s.signal.title for s in msg.stories] == ["A raises", "B raises"]


def test_hidden_links_do_not_count_toward_the_limit():
    stories = [story(f"Startup{i} raises $5M seed round", link=f"https://news.google.com/rss/articles/{'x' * 300}{i}")
               for i in range(40)]
    [msg], _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"))  # ~13,000 raw chars, ~1,700 visible
    assert len(msg.text) > 4096 and visible_length(msg.text) < 4096
    assert len(msg.stories) == 40


def test_visible_length_counts_like_telegram():
    assert visible_length('<b>Hi</b> <a href="https://very.long/link">A &amp; B</a>') == len("Hi A & B")
    assert visible_length("🚀") == 2  # UTF-16: an emoji is two units


def test_long_digest_splits_and_every_story_lands_in_exactly_one_message():
    stories = [story(f"Startup{i} raises a big seed round to build " + "y" * 120) for i in range(40)]
    messages, _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"))
    assert len(messages) > 1
    assert all(visible_length(m.text) <= 4096 for m in messages)
    assert sum(len(m.stories) for m in messages) == 40
    parts = len(messages)
    assert messages[0].text.startswith(f"<b>Anvesh: 3 newly funded startups (1 of {parts})</b>")
    for number, m in enumerate(messages[1:], 2):  # each later message says which part it is, then the region
        assert m.text.startswith(f"<b>Anvesh: funding, {number} of {parts}</b>\n<b>IN</b>")
    assert all("{part}" not in m.text and "0 of 0" not in m.text for m in messages)


def test_one_message_has_no_part_numbers():
    [msg], _ = build_messages([story("Acme raises $2M")], COUNTS, DigestSettings(layout="compact"))
    assert "(1 of" not in msg.text and "funding," not in msg.text


def test_max_stories_holds_the_rest_back():
    stories = [story(f"S{i} raises") for i in range(5)]
    [msg], held = build_messages(stories, COUNTS, DigestSettings(layout="compact", max_stories=2))
    assert held == 3 and len(msg.stories) == 2
    assert "3 more next run" in msg.text


def test_nothing_new_sends_nothing_unless_asked():
    assert build_messages([], COUNTS, DigestSettings(layout="compact")) == ([], 0)
    [msg], _ = build_messages([], {**COUNTS, "new": 0}, DigestSettings(layout="compact", send_when_empty=True))
    assert msg.text == "<b>Anvesh: 0 newly funded startups</b>" and msg.stories == []


def test_header_wording_is_config(tmp_path):
    (tmp_path / "settings.yaml").write_text('digest:\n  header: "{new} new / {fetched} read"\n')
    settings = load_settings(tmp_path)
    [msg], _ = build_messages([story("A raises")], COUNTS, settings.digest)
    assert msg.text.startswith("<b>3 new / 40 read</b>")
    assert load_settings(tmp_path).http == Settings().http


def test_telegram_sends_parse_mode():
    sent = []

    def handler(request):
        sent.append(dict(httpx.QueryParams(request.content.decode())))
        return httpx.Response(200, json={"ok": True})

    tg = Telegram("t0k", "42", client=httpx.Client(transport=httpx.MockTransport(handler)))
    tg.send("<b>hi</b>", parse_mode="HTML")
    tg.send("plain")
    tg.send("<a href=\"x\">" + "z" * 5000 + "</a>", parse_mode="HTML", split=False)
    assert sent[0]["parse_mode"] == "HTML" and "parse_mode" not in sent[1]
    assert len(sent) == 3 and sent[2]["text"].endswith("</a>")  # one message, tag intact


def test_bad_header_placeholder_is_a_config_error(tmp_path):
    import pytest

    from anvesh.config import ConfigError

    (tmp_path / "settings.yaml").write_text('digest:\n  header: "{nw} new"\n')
    with pytest.raises(ConfigError, match="unknown placeholder"):
        load_settings(tmp_path)


def test_deliver_remembers_only_what_went_out():
    from anvesh.digest import Message, deliver
    from anvesh.telegram import TelegramError

    a, b, c = story("A raises"), story("B raises"), story("C raises")
    messages = [Message("one", [a, b]), Message("two", [c])]
    sent, remembered = [], []

    def send(text):
        if text == "two":
            raise TelegramError("sendMessage failed: HTTP 429")
        sent.append(text)

    delivered, error = deliver(messages, send, remembered.append)
    assert sent == ["one"] and remembered == [a, b]
    assert delivered == 2 and isinstance(error, TelegramError)


def test_deliver_all_ok():
    from anvesh.digest import Message, deliver

    remembered = []
    delivered, error = deliver([Message("one", [story("A raises")])], lambda t: None, remembered.append)
    assert (delivered, error, len(remembered)) == (1, None, 1)


TAGS = {"yc_hiring": "new on YC's hiring list"}


def test_list_entries_are_tagged_counted_apart_and_come_after_the_news():
    # 2026-12-03: Tinfoil / Cactus (YC Spring 2025) were sent under "9 newly funded startups"
    stories = [story("Tinfoil (YC Spring 2025): Encrypted AI", "GLOBAL", source="yc_hiring", link="https://yc.example/tinfoil"),
               story("Acme raises $5M", "GLOBAL", source="techcrunch", link="https://tc.example/acme"),
               story("FarMart raises $35M", "IN", source="yourstory", link="https://ys.example/farmart")]
    [msg], _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"), tags=TAGS)
    assert msg.text.startswith("<b>Anvesh: 2 newly funded startups · 1 new on startup lists</b>")
    assert msg.text.index("Acme") < msg.text.index("Tinfoil")  # news first inside GLOBAL
    assert "Encrypted AI</a> · new on YC's hiring list · yc_hiring" in msg.text
    assert "Acme raises $5M</a> · techcrunch" in msg.text  # news has no tag


def test_a_list_entry_also_in_the_news_is_news():
    s = story("Tinfoil raises $10M", "GLOBAL", source="yc_hiring", also=("techcrunch",))
    [msg], _ = build_messages([s], COUNTS, DigestSettings(layout="compact"), tags=TAGS)
    assert msg.text.startswith("<b>Anvesh: 1 newly funded startups</b>")
    assert "hiring list" not in msg.text


def test_no_tags_keeps_the_old_header_and_listed_header_can_be_off():
    [msg], _ = build_messages([story("A raises")], COUNTS, DigestSettings(layout="compact"))
    assert msg.text.startswith("<b>Anvesh: 3 newly funded startups</b>")  # counts as given
    s = story("Tinfoil (YC Spring 2025): AI", "GLOBAL", source="yc_hiring")
    [msg], _ = build_messages([s], COUNTS, DigestSettings(layout="compact", listed_header=""), tags=TAGS)
    assert msg.text.startswith("<b>Anvesh: 0 newly funded startups</b>")


def test_listed_header_placeholders_are_checked():
    import pytest
    with pytest.raises(ValueError, match="listed_header"):
        DigestSettings(layout="compact", listed_header=" · {lsited} on lists")


def test_entity_count_sees_tags_and_auto_linked_emails():
    from anvesh.digest import entity_count
    text = '<b>Hi</b> <a href="https://a.example">A</a> ✉️ careers@acme.ai · see https://acme.ai/jobs'
    assert entity_count(text) == 4  # <b>, <a>, the email, the bare URL


def test_many_links_split_before_telegrams_100_entity_limit():
    # short lines: far under 4096 characters, but 150 links would be ENTITIES_TOO_LONG in one message
    from anvesh.digest import MAX_ENTITIES, entity_count
    stories = [story(f"S{i} raises", link=f"https://x.example/{i}") for i in range(150)]
    messages, _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"))
    assert len(messages) > 1
    assert all(entity_count(m.text) <= MAX_ENTITIES for m in messages)
    assert sum(len(m.stories) for m in messages) == 150


def test_many_job_links_split_too():
    from anvesh.digest import MAX_ENTITIES, entity_count
    jobs = [Signal("adzuna", f"SRE {i}", f"https://jobs.example/{i}", "Co", None, "IN") for i in range(150)]
    messages, _ = build_messages([], COUNTS, DigestSettings(layout="compact"), jobs=jobs)
    assert len(messages) > 1
    assert all(entity_count(m.text) <= MAX_ENTITIES for m in messages)
    assert sum(len(m.jobs) for m in messages) == 150


def _picky_telegram(max_links):
    """A fake Telegram that rejects any message with more than max_links <a> tags, like ENTITIES_TOO_LONG."""
    sent = []

    def send(text):
        if text.count("<a ") > max_links:
            raise TelegramError("sendMessage failed: HTTP 400, Bad Request: ENTITIES_TOO_LONG")
        sent.append(text)
    return send, sent


def test_deliver_splits_a_message_telegram_calls_too_big():
    from anvesh.digest import deliver
    stories = [story(f"S{i} raises", link=f"https://x.example/{i}") for i in range(17)]
    messages, _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"))
    send, sent = _picky_telegram(5)
    remembered, logs = [], []
    delivered, error = deliver(messages, send, remembered.append, log=logs.append)
    assert error is None and delivered == 17 and len(remembered) == 17
    assert len(sent) > 1 and all(t.count("<a ") <= 5 for t in sent)
    titles = [line for t in sent for line in t.splitlines() if line.startswith("• ")]
    assert len(titles) == 17 and len(set(titles)) == 17  # every story once, none twice
    assert sent[0].startswith("<b>Anvesh") and logs


def test_deliver_splits_jobs_and_keeps_their_contact_lines():
    from anvesh.digest import deliver
    jobs = [Signal("adzuna", f"SRE {i}", f"https://jobs.example/{i}", "Co", None, "IN") for i in range(6)]
    [msg], _ = build_messages([], COUNTS, DigestSettings(layout="compact"), jobs=jobs)
    msg.text = "\n".join(line + ('\n  ↳ <a href="https://l.example">company</a>' if line.startswith("• ") else "")
                         for line in msg.text.split("\n"))
    send, sent = _picky_telegram(4)
    got = []
    delivered, error = deliver([msg], send, lambda s: None, remember_job=got.append)
    assert error is None and len(got) == 6
    assert sum(t.count("  ↳") for t in sent) == 6  # ↳ lines stay with their job


def test_one_story_still_too_big_goes_without_its_extra_lines():
    from anvesh.digest import Message, deliver
    s = story("Big raises")
    text = '<b>IN</b>\n• <a href="https://x.example">Big raises</a>\n  ↳ ' + ", ".join(
        f'<a href="https://l.example/{i}">l{i}</a>' for i in range(9))
    send, sent = _picky_telegram(3)
    remembered = []
    delivered, error = deliver([Message(text, [s])], send, remembered.append)
    assert error is None and delivered == 1 and "↳" not in sent[0] and "Big raises" in sent[0]


def test_other_errors_are_not_split():
    from anvesh.digest import deliver
    stories = [story(f"S{i} raises") for i in range(4)]
    messages, _ = build_messages(stories, COUNTS, DigestSettings(layout="compact"))
    calls = []

    def send(text):
        calls.append(text)
        raise TelegramError("sendMessage failed: HTTP 429")
    delivered, error = deliver(messages, send, lambda s: None)
    assert delivered == 0 and isinstance(error, TelegramError) and len(calls) == 1


# --- spaced layout (Session 54, default): blank line between items, bold headline, meta line, details collapsed ---

def test_spaced_story_layout():
    from datetime import UTC, datetime

    from anvesh.enrich import Contact

    s = story("Baseten raises $3B", region="GLOBAL", source="techcrunch", also=("siliconangle",))
    s2 = story("Roger raises $30M", region="GLOBAL", link="https://inc42.com/b")
    contact = Contact(company="Baseten", website="https://www.baseten.co/",
                      linkedin=[("company", "https://www.linkedin.com/search/results/companies/?keywords=Baseten")])
    [msg], _ = build_messages([s, s2], COUNTS, DigestSettings(), contacts={story_key(s): contact},
                              now=datetime.now(UTC))
    assert msg.text.startswith("<b>Anvesh: 3 newly funded startups</b>\n\n<b>🌍 GLOBAL</b>\n\n• <b><a href=")
    assert "</a></b>\n<i>techcrunch +1</i>\n<blockquote expandable>🌐 " in msg.text
    assert "</blockquote>\n\n• <b><a href=\"https://inc42.com/b\">Roger raises $30M</a></b>" in msg.text


def test_spaced_messages_still_split_story_by_story():
    from anvesh.digest import Message, _halves

    stories = [story(f"S{i} raises", link=f"https://x.example/{i}") for i in range(4)]
    [msg], _ = build_messages(stories, COUNTS, DigestSettings())
    msg.text = msg.text.replace("</i>", "</i>\n<blockquote expandable>🌐 a\nLinkedIn: b</blockquote>")
    first, second = _halves(msg)
    assert [s.signal.title for s in first.stories] == ["S0 raises", "S1 raises"]
    assert second.text.startswith("• <b>") and second.text.count("<blockquote") == 2
    assert first.text.count("• ") == 2 and second.text.count("• ") == 2


def test_parse_error_resends_without_collapsed_blocks():
    from anvesh.digest import Message, deliver, without_quotes

    text = '• <b><a href="https://x">A raises</a></b>\n<i>inc42</i>\n<blockquote expandable>🌐 a.ai\nLinkedIn: b</blockquote>'
    assert without_quotes(text).endswith("<i>inc42</i>\n  ↳ 🌐 a.ai\n  ↳ LinkedIn: b")
    sent, logs, remembered = [], [], []

    def send(t):
        if "<blockquote" in t:
            raise TelegramError("sendMessage failed: HTTP 400, Bad Request: can't parse entities: unsupported start tag")
        sent.append(t)
    delivered, error = deliver([Message(text, [story("A raises")])], send, remembered.append, log=logs.append)
    assert error is None and delivered == 1 and len(remembered) == 1
    assert "↳ 🌐 a.ai" in sent[0] and logs


def test_parse_error_without_quotes_is_not_retried():
    from anvesh.digest import Message, deliver
    calls = []

    def send(t):
        calls.append(t)
        raise TelegramError("sendMessage failed: HTTP 400, Bad Request: can't parse entities")
    delivered, error = deliver([Message("• <b>x</b>", [story("A raises")])], send, lambda s: None)
    assert delivered == 0 and isinstance(error, TelegramError) and len(calls) == 1
