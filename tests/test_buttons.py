"""Applied / skip buttons: keyboard, reading taps at the next run, tracker report (fake Telegram, offline)."""

import json
from datetime import datetime, timezone

from anvesh.buttons import DONE, button_id, keyboard, read_taps, remember_button, source_group, tracker_report
from anvesh.digest import Message, deliver
from anvesh.signals import Signal
from anvesh.state import State

NOW = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)


def job(title, company, link, source="ashby:acme") -> Signal:
    return Signal(source=source, title=title, link=link, publisher="", published=None, region="IN",
                  kind="job", company=company)


A = job("DevOps Engineer", "Acme", "https://jobs.ashbyhq.com/acme/1?utm_source=x")
B = job("SRE", "Acme", "https://jobs.ashbyhq.com/acme/2")
C = job("Cloud Engineer", "Nimbus Cloud Infrastructure Private Limited", "https://www.adzuna.in/details/9",
        source="adzuna_in_cloud")


def test_keyboard_rows_and_labels():
    board = keyboard([A, B, C])
    rows = board["inline_keyboard"]
    assert len(rows) == 3 and all(len(r) == 2 for r in rows)
    assert rows[0][0]["text"] == "✅ Acme · DevOps Engineer"  # two Acme jobs: title added
    assert rows[2][0]["text"].startswith("✅ Nimbus Cloud") and rows[2][0]["text"].endswith("…")
    assert rows[0][0]["callback_data"] == f"a:{button_id(A.link)}" and rows[0][1]["callback_data"].startswith("s:")
    assert all(len(b["callback_data"].encode()) <= 64 for r in rows for b in r)
    assert button_id(A.link) == button_id("https://jobs.ashbyhq.com/acme/1")  # tracking params do not matter
    assert keyboard([]) is None


def test_deliver_passes_each_messages_buttons():
    sent = []
    deliver([Message("jobs 1", jobs=[A]), Message("news", stories=[])], send=lambda t, m=None: sent.append((t, m)),
            remember=lambda s: None, keyboard=lambda m: keyboard(m.jobs))
    assert sent[0][1]["inline_keyboard"][0][0]["text"] == "✅ Acme" and sent[1][1] is None


class FakeTelegram:
    chat_id = "42"

    def __init__(self, updates):
        self.updates, self.calls = updates, []

    def call(self, method, data):
        self.calls.append((method, data))
        if method == "getUpdates":
            return self.updates
        if method == "answerCallbackQuery":
            raise RuntimeError("query is too old")  # taps are read hours later: must not matter
        return True


def tap(update_id, data, chat="42", markup=None):
    return {"update_id": update_id, "callback_query": {"id": f"q{update_id}", "data": data, "message": {
        "message_id": 7, "date": 1766390000, "chat": {"id": int(chat)}, "reply_markup": markup}}}


def test_read_taps_records_updates_rows_and_offset(tmp_path):
    state = State(str(tmp_path))
    buttons, tracker, offsets = state.table("job_buttons"), state.table("tracker"), state.table("telegram")
    remember_button(buttons, A, [A, B], NOW)
    remember_button(buttons, C, [C], NOW)
    markup = keyboard([A, B])
    fake = FakeTelegram([tap(10, f"a:{button_id(A.link)}", markup=markup), tap(11, f"s:{button_id(C.link)}"),
                         tap(12, "a:unknownid"), tap(13, DONE), tap(14, f"a:{button_id(A.link)}", chat="99")])
    taps = read_taps(fake, buttons, tracker, offsets, NOW)
    assert taps.applied == ["Acme · DevOps Engineer"] and taps.skipped == [
        "Nimbus Cloud Infrastructure Private Limited · Cloud Engineer"] and taps.unknown == 1
    assert taps.text() == "buttons: 1 applied, 1 skipped, 1 unknown"
    assert tracker.get(button_id(A.link))["status"] == "applied"
    assert tracker.get(button_id(A.link))["link"] == "https://jobs.ashbyhq.com/acme/1"
    assert offsets.get("offset")["value"] == 15  # every update read once, the other chat's too
    edit = next(d for m, d in fake.calls if m == "editMessageReplyMarkup")
    rows = json.loads(edit["reply_markup"])["inline_keyboard"]
    assert rows[0] == [{"text": "✅ applied · Acme · DevOps Engineer", "callback_data": DONE}]
    assert rows[1][1]["text"] == "⏭ skip"  # the other job's row untouched
    first = next(d for m, d in fake.calls if m == "getUpdates")
    assert first["offset"] == 0 and json.loads(first["allowed_updates"]) == ["callback_query"]


def test_no_updates_keeps_offset(tmp_path):
    state = State(str(tmp_path))
    offsets = state.table("telegram")
    offsets.upsert("offset", {"value": 50}, now=NOW)
    fake = FakeTelegram([])
    read_taps(fake, state.table("job_buttons"), state.table("tracker"), offsets, NOW)
    assert offsets.get("offset")["value"] == 50 and fake.calls[0][1]["offset"] == 50


def test_tracker_report(tmp_path):
    state = State(str(tmp_path))
    seen, tracker = state.table("seen_jobs"), state.table("tracker")
    for link, source in (("l1", "ashby:acme"), ("l2", "adzuna_in_devops"), ("l3", "adzuna_in_cloud")):
        seen.upsert(link, {"sent": "2026-12-21T01:00:00Z", "source": source}, now=NOW)
    seen.upsert("l4", {"sent": "2026-12-21T01:00:00Z", "silenced": True, "source": "ashby:acme"}, now=NOW)
    tracker.upsert("x", {"status": "applied", "at": "2026-12-21T04:00:00Z", "company": "Acme", "title": "SRE",
                         "link": "l1", "source": "ashby:acme"}, now=NOW)
    report = tracker_report(tracker, seen, 30, NOW)
    assert "Applied in the last 30 days: 1" in report and "Acme · SRE" in report
    assert "adzuna" in report and "   2 /   0 /   0" in report
    assert "careers boards (ashby)" in report and "   1 /   1 /   0" in report
    assert source_group("yc:dedalus") == "careers boards (yc)"


def test_telegram_sends_markup_and_call_hides_token():
    import httpx
    import pytest

    from anvesh.telegram import Telegram, TelegramError

    seen = []

    def handler(request):
        seen.append((request.url.path, dict(httpx.QueryParams(request.content.decode()))))
        if request.url.path.endswith("/getUpdates"):
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        return httpx.Response(200, json={"ok": True, "result": {}})

    bot = Telegram("SECRET123", "42", client=httpx.Client(transport=httpx.MockTransport(handler)))
    bot.send("hi", parse_mode="HTML", split=False, reply_markup=keyboard([A]))
    assert json.loads(seen[0][1]["reply_markup"])["inline_keyboard"][0][0]["text"] == "✅ Acme"
    with pytest.raises(TelegramError) as info:
        bot.call("getUpdates", {"offset": 0})
    assert "SECRET123" not in str(info.value) and "401" in str(info.value)
