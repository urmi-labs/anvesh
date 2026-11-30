"""Accelerators and investors named in a funding story (filters.yaml `watchlist`).

Each entry is a name plus plain words matched as whole words in the story's headlines (and summaries, by
default), across every outlet that reported it. Entries with boost: true (accelerators) move the story to the
top of its region in the digest; the others are only shown ("· Antler, Accel").
"""

import re

from anvesh.config import Watchlist


class Backers:
    def __init__(self, watchlist: Watchlist):
        self.watchlist = watchlist
        self.patterns = [
            (entry, re.compile(r"(?<![a-z0-9])(?:" + "|".join(
                r"\s+".join(map(re.escape, w.lower().split())) for w in entry.words) + r")(?![a-z0-9])",
                re.IGNORECASE))
            for entry in watchlist.entries
        ]

    def of(self, story) -> list:
        """The watchlist entries a story names, boosted ones first, in list order."""
        if not self.watchlist.enabled:
            return []
        texts = []
        for signal in story.signals or [story.signal]:
            if "title" in self.watchlist.match_fields:
                texts.append(signal.title)
            if "summary" in self.watchlist.match_fields:
                texts.append(signal.summary)
        text = " ".join(t for t in texts if t)
        found = [entry for entry, pattern in self.patterns if pattern.search(text)]
        names = {e.name for e in found}
        # "Peak XV Surge" says more than "Peak XV": drop a name contained in another found name
        found = [e for e in found if not any(e.name != o and e.name in o for o in names)]
        return sorted(found, key=lambda e: not e.boost)
