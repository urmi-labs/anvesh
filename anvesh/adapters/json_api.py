"""JSON APIs (job boards, Hacker News search). One generic adapter driven by sources.yaml:

    items: jobs                 # dotted path to the list of records; "" when the reply IS the list
    fields:
      title: jobTitle           # the API's own key names (or title_template: "{name}: {one_liner}")
      company: companyName
      link: url                 # or link_template: "https://news.ycombinator.com/item?id={objectID}"
      published: pubDate        # the POSTED date. Never map an updated/modified field here.
      summary: jobExcerpt
      location: jobGeo          # where the job is, as written ("Europe", "USA, Canada")
      remote: remote            # a true/false field, if the API has one

Records that are not objects or have no title/link are skipped (Remote OK's first record is a
legal notice). Dates: ISO 8601, RFC 2822, or Unix seconds/milliseconds; read as UTC; a date that
cannot be parsed or is more than 1 hour in the future is treated as missing (design: hard rules).
"""

import json
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx

from anvesh.adapters.base import SourceError, clean_text
from anvesh.config import Source
from anvesh.http import Http
from anvesh.signals import Signal
from anvesh.state import to_iso, utc_now

SUMMARY_CHARS = 4000  # long enough for experience asks and visa sponsorship further down a job ad
FUTURE_TOLERANCE = timedelta(hours=1)


def dig(data, path: str):
    """Follow a dotted path: dig({"a": {"b": [1]}}, "a.b") -> [1]. "" returns data itself."""
    for part in [p for p in path.split(".") if p]:
        if not isinstance(data, dict) or part not in data:
            return None
        data = data[part]
    return data


def parse_date(value, now: datetime | None = None) -> str | None:
    """Any common API date -> UTC ISO string, or None if missing, unreadable or in the future."""
    if value in (None, "", 0):
        return None
    moment = None
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        number = float(value)
        if number > 1e12:  # milliseconds
            number /= 1000
        moment = datetime.fromtimestamp(number, UTC)
    elif isinstance(value, str):
        text = value.strip()
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            try:
                moment = parsedate_to_datetime(text)
            except (TypeError, ValueError):
                return None
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)  # no zone given: the APIs we use publish UTC
    if moment - (now or utc_now()) > FUTURE_TOLERANCE:
        return None
    return to_iso(moment)


def _text(record: dict, key: str | None) -> str:
    if not key:
        return ""
    value = dig(record, key)
    if isinstance(value, list):  # some APIs give locations as a list: ["USA", "Canada"]
        value = ", ".join(str(v) for v in value if v is not None)
    return clean_text(value if isinstance(value, str) else "" if value is None else str(value))


def _count(record: dict, key: str | None) -> int | None:
    """A whole number field (team_size: 12 or "12"); anything else, 0 or missing = None."""
    text = _text(record, key)
    return int(text) if text.isdigit() and int(text) > 0 else None


def _template(template: str, record: dict) -> str:
    """'{name} (YC {batch}): {one_liner}' with the record's values; a missing field becomes ''."""
    values = {k: clean_text(str(v)) for k, v in record.items() if v is not None and not isinstance(v, (dict, list))}
    try:
        text = template.format_map(_Blank(values))
    except (ValueError, IndexError):
        return ""
    return " ".join(text.split()).strip(" :·-")


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


def _flag(record: dict, key: str | None) -> bool | None:
    """A true/false field -> bool; missing or unreadable -> None (not stated)."""
    if not key:
        return None
    value = dig(record, key)
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "yes", "1", "false", "no", "0"):
        return value.strip().lower() in ("true", "yes", "1")
    return None


def parse_records(source: Source, data, now: datetime | None = None) -> list[Signal]:
    records = dig(data, source.items)
    if not isinstance(records, list):
        raise SourceError(f"{source.name}: no list at items path '{source.items}'")
    f = source.fields
    where = {key: re.compile(pattern, re.IGNORECASE) for key, pattern in source.where.items()}
    signals = []
    for record in records:
        if not isinstance(record, dict):
            continue
        if any(not pattern.search(_text(record, key)) for key, pattern in where.items()):
            continue  # `where`: e.g. only recent YC batches
        title = _text(record, f.title) if f.title else _template(f.title_template, record)
        link = _text(record, f.link)
        if not link and f.link_template:
            try:
                link = f.link_template.format_map({k: v for k, v in record.items() if v is not None})
            except (KeyError, ValueError):
                link = ""
        if not title or not link:
            continue
        signals.append(
            Signal(
                source=source.name,
                title=title,
                link=link,
                publisher=source.name,
                published=parse_date(dig(record, f.published), now) if f.published else None,
                region=source.region,
                summary=_text(record, f.summary)[:SUMMARY_CHARS],
                kind=source.kind,
                company=_text(record, f.company),
                location=_text(record, f.location),
                remote=_flag(record, f.remote),
                slug=_text(record, f.slug),
                website=_text(record, f.website),
                team_size=_count(record, f.team_size),
            )
        )
    return signals


def _all_older(signals: list[Signal], cutoff: datetime) -> bool:
    dated = [s.published for s in signals if s.published]
    return bool(dated) and len(dated) == len(signals) and all(datetime.fromisoformat(d.replace("Z", "+00:00")) < cutoff
                                                              for d in dated)


def fetch_json(source: Source, http: Http, now: datetime | None = None) -> list[Signal]:
    try:
        response = http.get(source.url, conditional=source.conditional)
    except httpx.HTTPError as exc:
        raise SourceError(f"{source.name}: {type(exc).__name__}") from exc
    if response.status_code == 304:
        return []
    if response.status_code != 200:
        raise SourceError(f"{source.name}: HTTP {response.status_code}")
    try:
        data = response.json()
    except (json.JSONDecodeError, ValueError) as exc:
        raise SourceError(f"{source.name}: reply is not JSON") from exc
    page = parse_records(source, data)
    signals = list(page)
    cutoff = ((now or datetime.now(UTC)) - timedelta(hours=source.until_hours)) if source.until_hours else None
    for _ in range(source.pages - 1):  # more pages: follow the cursor; a later page failing keeps what we have
        if cutoff is not None and _all_older(page, cutoff):
            break  # newest first: every later page is older still
        cursor = dig(data, source.cursor_field) if source.cursor_field else None
        if not cursor or not isinstance(cursor, (str, int)):
            break
        try:
            response = http.get(source.url, params={source.cursor_param: str(cursor)})
            if response.status_code != 200:
                break
            data = response.json()
            page = parse_records(source, data)
            signals += page
        except (httpx.HTTPError, ValueError, SourceError):
            break
    return signals
