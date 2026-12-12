import httpx
import pytest

from anvesh.telegram import MAX_LEN, Telegram, TelegramError, split_text


def test_short_text_is_one_chunk():
    assert split_text("hello") == ["hello"]


def test_empty_text_gives_no_chunks():
    assert split_text("") == []


def test_long_text_splits_at_line_breaks():
    line = "x" * 100
    text = "\n".join([line] * 100)  # about 10,100 characters
    chunks = split_text(text)
    assert len(chunks) == 3
    assert all(len(c) <= MAX_LEN for c in chunks)
    assert all(c.startswith("x") and c.endswith("x") for c in chunks)


def test_text_without_line_breaks_is_hard_cut():
    chunks = split_text("y" * 9000)
    assert [len(c) for c in chunks] == [4096, 4096, 808]


def test_missing_env_raises(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    with pytest.raises(TelegramError, match="TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID"):
        Telegram.from_env()


def test_rejected_message_raises():
    def handler(request):
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(TelegramError, match="chat not found"):
        Telegram("token", "123", client=client).send("hi")


def test_sent_message_has_chat_and_text():
    seen = []

    def handler(request):
        seen.append(request.content.decode())
        return httpx.Response(200, json={"ok": True, "result": {}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    Telegram("token", "123", client=client).send("hello")
    assert "chat_id=123" in seen[0] and "text=hello" in seen[0]


@pytest.fixture
def no_sleep(monkeypatch):
    waits = []
    monkeypatch.setattr("anvesh.telegram.time.sleep", waits.append)
    return waits


def _flaky(responses):
    """Transport that returns/raises the given items in order and counts calls."""
    calls = []

    def handler(request):
        item = responses[len(calls)]
        calls.append(request)
        if isinstance(item, Exception):
            raise item
        return item

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


def test_connection_reset_is_retried(no_sleep):
    ok = httpx.Response(200, json={"ok": True, "result": {}})
    client, calls = _flaky([httpx.ReadError("[Errno 104] Connection reset by peer"), ok])
    Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 2 and 3 in no_sleep


def test_network_error_every_time_raises_after_three_tries(no_sleep):
    reset = httpx.ReadError("[Errno 104] Connection reset by peer")
    client, calls = _flaky([reset, reset, reset])
    with pytest.raises(httpx.ReadError):
        Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 3


def test_429_waits_retry_after_then_sends(no_sleep):
    busy = httpx.Response(429, json={"ok": False, "description": "Too Many Requests: retry after 17",
                                     "parameters": {"retry_after": 17}})
    ok = httpx.Response(200, json={"ok": True, "result": {}})
    client, calls = _flaky([busy, ok])
    Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 2 and 17 in no_sleep


def test_429_with_long_retry_after_gives_up(no_sleep):
    busy = httpx.Response(429, json={"ok": False, "description": "Too Many Requests",
                                     "parameters": {"retry_after": 600}})
    client, calls = _flaky([busy])
    with pytest.raises(TelegramError, match="HTTP 429"):
        Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 1


def test_server_error_is_retried(no_sleep):
    ok = httpx.Response(200, json={"ok": True, "result": {}})
    client, calls = _flaky([httpx.Response(502, text="Bad Gateway"), ok])
    Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 2


def test_bad_request_is_not_retried(no_sleep):
    bad = httpx.Response(400, json={"ok": False, "description": "Bad Request: message is too long"})
    client, calls = _flaky([bad, bad, bad])
    with pytest.raises(TelegramError, match="too long"):
        Telegram("token", "123", client=client).send("hi")
    assert len(calls) == 1
