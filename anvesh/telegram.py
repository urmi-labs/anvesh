"""Send messages to a Telegram chat through the Bot API."""

import json
import os
import time

import httpx

API_BASE = "https://api.telegram.org"
MAX_LEN = 4096  # Telegram's limit for one message
SEND_GAP_SECONDS = 1.1  # Telegram advises about one message a second per chat
RETRY_WAITS = (3, 10)  # seconds before the 2nd and 3rd try after a network error, 429 or 5xx
MAX_RETRY_AFTER = 60  # follow Telegram's retry_after only up to this; longer = give up, next run sends it


class TelegramError(RuntimeError):
    """Raised when Telegram is not configured or rejects a message."""


def split_text(text: str, limit: int = MAX_LEN) -> list[str]:
    """Split text into chunks of at most `limit` characters, cutting at line breaks when possible."""
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks


class Telegram:
    def __init__(self, token: str, chat_id: str, client: httpx.Client | None = None):
        self.token = token
        self.chat_id = chat_id
        self.client = client or httpx.Client(timeout=15)
        self._last_sent = 0.0

    @classmethod
    def from_env(cls) -> "Telegram":
        """Build a sender from TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID."""
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")
        missing = [name for name, value in (("TELEGRAM_BOT_TOKEN", token), ("TELEGRAM_CHAT_ID", chat_id)) if not value]
        if missing:
            raise TelegramError(f"missing environment variables: {', '.join(missing)}")
        return cls(token, chat_id)

    def send(self, text: str, parse_mode: str | None = None, split: bool = True,
             reply_markup: dict | None = None) -> None:
        """Send text, split into several messages if it is too long.

        parse_mode="HTML" lets the text use <a href>, <b>; the caller must escape everything else.
        split=False sends text as one message: use it for HTML the caller already packed to size,
        because split_text counts raw characters and could cut through a tag.
        """
        chunks = split_text(text) if split else [text]
        for n, chunk in enumerate(chunks):
            wait = SEND_GAP_SECONDS - (time.monotonic() - self._last_sent)
            if wait > 0:
                time.sleep(wait)
            data = {
                "chat_id": self.chat_id,
                "text": chunk,
                "link_preview_options": json.dumps({"is_disabled": True}),
            }
            if parse_mode:
                data["parse_mode"] = parse_mode
            if reply_markup and n == len(chunks) - 1:  # buttons go under the last part
                data["reply_markup"] = json.dumps(reply_markup)
            self._post(data)

    def call(self, method: str, data: dict) -> dict | list | bool:
        """Any other Bot API method (getUpdates, answerCallbackQuery, editMessageReplyMarkup): one try, the
        reply's `result`; TelegramError if Telegram says no. The token is never part of an error message."""
        try:
            response = self.client.post(f"{API_BASE}/bot{self.token}/{method}", data=data)
        except httpx.TransportError as exc:
            raise TelegramError(f"{method} failed: {type(exc).__name__}") from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code == 200 and body.get("ok"):
            return body.get("result")
        raise TelegramError(f"{method} failed: HTTP {response.status_code}, {body.get('description', 'no description')}")

    def _post(self, data: dict) -> None:
        """One sendMessage, tried up to 1 + len(RETRY_WAITS) times.

        Retried: network errors (connection reset, timeout), HTTP 429 (waits Telegram's retry_after) and 5xx.
        Not retried: other 4xx (bad HTML, too long, chat not found): the same request would fail again.
        A reset after Telegram already took the message can make the retry send it twice; that is rarer and
        cheaper than a whole run failing and the message waiting 3 hours for the next run.
        """
        for attempt in range(len(RETRY_WAITS) + 1):
            last = attempt == len(RETRY_WAITS)
            try:
                response = self.client.post(f"{API_BASE}/bot{self.token}/sendMessage", data=data)
            except httpx.TransportError:
                self._last_sent = time.monotonic()
                if last:
                    raise
                time.sleep(RETRY_WAITS[attempt])
                continue
            self._last_sent = time.monotonic()
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code == 200 and body.get("ok"):
                return
            description = body.get("description", "no description")
            error = TelegramError(f"sendMessage failed: HTTP {response.status_code}, {description}")
            if last or not (response.status_code == 429 or response.status_code >= 500):
                raise error
            wait = RETRY_WAITS[attempt]
            if response.status_code == 429:
                retry_after = (body.get("parameters") or {}).get("retry_after")
                if isinstance(retry_after, (int, float)):
                    if retry_after > MAX_RETRY_AFTER:
                        raise error
                    wait = max(wait, retry_after)
            time.sleep(wait)
