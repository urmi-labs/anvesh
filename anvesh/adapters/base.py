"""Shared pieces for all adapters."""

import html
import re

TAG = re.compile(r"<[^>]+>")
SPACES = re.compile(r"\s+")
# UTF-8 bytes that were read as Latin-1 / Windows-1252 somewhere upstream: "â€”" or "â\x80\x94" for "—",
# "Ã©" for "é". Remote OK titles had these on 2026-11-29 ("Senior Account Manager â Environmental").
MOJIBAKE = re.compile("[\u00c2-\u00f4][\u0080-\u00bf\u0152-\u2122]")


class SourceError(RuntimeError):
    """A source could not be read this run (bad status, not a feed, network failure)."""


def fix_mojibake(text: str) -> str:
    """Undo UTF-8 text that was decoded as Latin-1 / Windows-1252 ('â€”' -> '—'). The text is changed only
    if ALL of it re-decodes as valid UTF-8, so real accents ("SÃO PAULO", "café") are left alone."""
    if not MOJIBAKE.search(text):
        return text
    for codec in ("cp1252", "latin-1"):
        try:
            return text.encode(codec).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


def clean_text(text: str | None) -> str:
    """Strip HTML tags and entities, repair double-encoded UTF-8, and collapse whitespace to single spaces."""
    if not text:
        return ""
    return SPACES.sub(" ", fix_mojibake(html.unescape(TAG.sub(" ", text)))).strip()
