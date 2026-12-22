"""Applied / skip buttons under job alerts, and the tracker they fill (2026-12-22).

Every job message gets one row per job: [✅ <company>] [⏭ skip]. A tap is a Telegram callback query. Anvesh has
no server that is always on, so taps wait at Telegram (kept 24 h; runs are 3 h apart) and the NEXT run reads them
with getUpdates (offset saved in state table `telegram`, so each tap is read once), records them in state table
`tracker` and changes that row to "✅ applied · <company>" / "⏭ skipped · <company>". Reading taps needs no
webhook on the bot (getUpdates and a webhook cannot both be used).
State tables: job_buttons (button id -> job; ids are short hashes because callback data is at most 64 bytes),
tracker (button id -> status applied|skipped, at, job), telegram (key "offset").
"""

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime

from anvesh.dedupe import normalise_link
from anvesh.state import to_iso

MAX_ROWS = 40  # Telegram allows 100 buttons per message: 2 per job, with room to spare
LABEL = 28  # characters of company (and title) on a button
DONE = "done"  # callback data of a row already answered: ignored


@dataclass
class Taps:
    applied: list[str] = field(default_factory=list)  # "Company · title"
    skipped: list[str] = field(default_factory=list)
    unknown: int = 0  # taps on buttons Anvesh has no record of (older than state retention)

    def text(self) -> str:
        return f"buttons: {len(self.applied)} applied, {len(self.skipped)} skipped" + (
            f", {self.unknown} unknown" if self.unknown else "")


def button_id(link: str) -> str:
    return hashlib.sha1(normalise_link(link).encode()).hexdigest()[:12]


def _short(text: str, n: int = LABEL) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def label(job, jobs) -> str:
    """The company; with the title too when the message has two jobs at that company (or no company)."""
    same = sum(1 for j in jobs if (j.company or "").lower() == (job.company or "").lower())
    if job.company and same == 1:
        return _short(job.company)
    return _short(f"{job.company} · {job.title}" if job.company else job.title)


def keyboard(jobs) -> dict | None:
    """inline_keyboard with one [✅ label] [⏭ skip] row per job (None when the message has no jobs)."""
    rows = []
    for job in list(jobs)[:MAX_ROWS]:
        bid = button_id(job.link)
        rows.append([{"text": f"✅ {label(job, jobs)}", "callback_data": f"a:{bid}"},
                     {"text": "⏭ skip", "callback_data": f"s:{bid}"}])
    return {"inline_keyboard": rows} if rows else None


def remember_button(table, job, jobs, now: datetime) -> None:
    """Called when a job's message went out: button id -> what the job was."""
    table.upsert(button_id(job.link), {"link": normalise_link(job.link), "title": job.title, "company": job.company,
                                       "source": job.source, "label": label(job, jobs), "sent": to_iso(now)}, now=now)


def _answered_row(markup: dict, data: str, text: str) -> dict | None:
    """The message's keyboard with the tapped job's row replaced by one 'done' button (None: row not found)."""
    rows = (markup or {}).get("inline_keyboard") or []
    bid = data.split(":", 1)[-1]
    out, hit = [], False
    for row in rows:
        if any(b.get("callback_data", "").endswith(f":{bid}") for b in row):
            out.append([{"text": text, "callback_data": DONE}])
            hit = True
        else:
            out.append(row)
    return {"inline_keyboard": out} if hit else None


def read_taps(telegram, buttons, tracker, offsets, now: datetime) -> Taps:
    """Read the taps waiting at Telegram since the last run, record them, update the rows. Raises TelegramError
    only if getUpdates itself fails (then nothing is marked read: the next run tries again)."""
    taps = Taps()
    record = offsets.get("offset") or {}
    updates = telegram.call("getUpdates", {"offset": record.get("value", 0), "timeout": 0,
                                           "allowed_updates": json.dumps(["callback_query"])}) or []
    last = None
    for update in updates:
        last = max(last or 0, update.get("update_id", 0))
        query = update.get("callback_query") or {}
        message = query.get("message") or {}
        data = query.get("data", "")
        if str((message.get("chat") or {}).get("id")) != str(telegram.chat_id) or data == DONE or ":" not in data:
            continue  # another chat, or a row already answered
        kind, bid = data.split(":", 1)
        job = buttons.get(bid)
        status = {"a": "applied", "s": "skipped"}.get(kind)
        if job is None or status is None:
            taps.unknown += 1
            continue
        tracker.upsert(bid, {"status": status, "at": to_iso(now), "tapped": message.get("date"), **{
            k: job.get(k, "") for k in ("link", "title", "company", "source", "sent")}}, now=now)
        name = f"{job.get('company') or '?'} · {job.get('title', '')}"
        (taps.applied if status == "applied" else taps.skipped).append(name)
        text = f"✅ applied · {job.get('label', '')}" if status == "applied" else f"⏭ skipped · {job.get('label', '')}"
        for method, payload in (
                ("answerCallbackQuery", {"callback_query_id": query.get("id", ""), "text": text}),
                ("editMessageReplyMarkup", {"chat_id": telegram.chat_id, "message_id": message.get("message_id"),
                                            "reply_markup": json.dumps(_answered_row(message.get("reply_markup"), data, text) or {})})):
            try:
                telegram.call(method, payload)  # an old tap ("query is too old") or an old message: fine
            except Exception:  # noqa: BLE001 - feedback only; the tap is already recorded
                pass
    if last is not None:
        offsets.upsert("offset", {"value": last + 1}, now=now)
    return taps


def source_group(source: str) -> str:
    """'adzuna_in_devops' -> 'adzuna', 'ashby:acme' -> 'careers boards (ashby)', 'yc:x' -> 'careers boards (yc)'."""
    if ":" in source:
        return f"careers boards ({source.split(':', 1)[0]})"
    return source.split("_", 1)[0] if source.startswith("adzuna") else source


def tracker_report(tracker, seen_jobs, days: int, now: datetime) -> str:
    """Applied jobs, then per source: jobs sent, applied, skipped (the last `days` days)."""
    from datetime import timedelta

    from anvesh.state import from_iso

    since = now - timedelta(days=days)
    sent: dict[str, int] = {}
    for record in seen_jobs.records.values():
        if record.get("sent") and not record.get("silenced") and from_iso(record["sent"]) >= since:
            group = source_group(record.get("source", "?"))
            sent[group] = sent.get(group, 0) + 1
    applied, counts = [], {}
    for record in tracker.records.values():
        if not record.get("at") or from_iso(record["at"]) < since:
            continue
        group = source_group(record.get("source", "?"))
        counts.setdefault(group, {"applied": 0, "skipped": 0})[record["status"]] += 1
        if record["status"] == "applied":
            applied.append(f"  {record['at'][:10]}  {record.get('company') or '?'} · {record.get('title', '')}\n"
                           f"              {record.get('link', '')}")
    lines = [f"Applied in the last {days} days: {len(applied)}"] + sorted(applied, reverse=True)
    lines.append("\nBy source (sent / applied / skipped):")
    for group in sorted(set(sent) | set(counts), key=lambda g: -sent.get(g, 0)):
        c = counts.get(group, {"applied": 0, "skipped": 0})
        lines.append(f"  {group:<32} {sent.get(group, 0):>4} / {c['applied']:>3} / {c['skipped']:>3}")
    return "\n".join(lines)
