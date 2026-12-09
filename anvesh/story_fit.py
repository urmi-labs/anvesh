"""Story fit: send a funding story only when it can lead somewhere for you (filters.yaml story_fit).

Runs after the careers lookup (careers.mark_stories), before contacts are looked up, so hidden stories cost no
lookups. A story whose startup has a role that fits you is always sent. Otherwise:
  no_fit       board read, no role fits         -> hidden if hide_no_fit
  unnamed      no startup name in the headline  -> hidden if hide_unnamed
  not software no board found / not looked up   -> unknown_board: send, match (`software` patterns), or hide
"""

import re

from anvesh.config import StoryFitFilter
from anvesh.dedupe import Story, story_key

NO_FIT = "no role fits you"
UNNAMED = "no startup named"
NOT_SOFTWARE = "no board, not software"
NO_BOARD = "no board"


def hide_reason(story: Story, mark, settings: StoryFitFilter, software: list[re.Pattern]) -> str | None:
    """Why this story is not worth a message, or None to send it. mark: careers.Mark (None = not marked)."""
    if mark is None:
        return None  # careers lookups are off: nothing to judge by
    if mark.board is not None:
        if mark.fits:
            return None
        return NO_FIT if settings.hide_no_fit else None
    if mark.company is None:
        if settings.hide_unnamed:
            return UNNAMED
    if settings.unknown_board == "hide":
        return NO_BOARD
    if settings.unknown_board == "match":
        signals = story.signals or [story.signal]
        text = " \n ".join(getattr(s, f) or "" for s in signals for f in settings.match_fields)
        if not any(p.search(text) for p in software):
            return NOT_SOFTWARE
    return None


def fit_stories(stories: list[Story], marks: dict, settings: StoryFitFilter) -> tuple[list[Story], list[tuple[Story, str]]]:
    """(stories to send, [(hidden story, reason)]), order kept."""
    if not settings.active:
        return list(stories), []
    software = [re.compile(p, re.IGNORECASE) for p in settings.software]
    send, hidden = [], []
    for story in stories:
        reason = hide_reason(story, marks.get(story_key(story)), settings, software)
        (hidden.append((story, reason)) if reason else send.append(story))
    return send, hidden
