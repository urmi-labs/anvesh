"""Find the startup's name in a funding headline.

"Egyptian Logistics Startup Trella Raises USD 22M ..." -> "Trella". The word right before the funding
verb is the name's last word (even lowercase: "nextesy raises"); earlier capitalised words are added
until a description word ("startup", "Fintech", "French", "Zurich-based", "Munich's") or a lowercase word.
When nothing sensible is found ("... as it raises $20M") the answer is None, never a guess.
"""

import re
from collections import Counter

VERBS = r"raises|raised|raising|secures|secured|bags|bagged|lands|landed|nets|netted|snags|closes|closed|picks up|gets"
_VERB = re.compile(rf"\b(?:{VERBS})\b", re.IGNORECASE)
# Headlines with no verb: "Embo Funding: $110M Seed Round ...", "Verra Seed Round: ..."
_NO_VERB = re.compile(
    r"^((?:[A-Z0-9][\w.&'-]*)(?:\s+[A-Z0-9][\w.&'-]*){0,3})\s+"
    r"(?:Funding|Seed Round|Pre-Seed Round|Series [A-F](?: Round)?|Investment)\b\s*[:—–-]"
)
_BACKS = re.compile(r"\bbacks?\b.*?\b(?:startup|company|firm)\s+(.+?)\s+(?:in|with|at|for)\b", re.IGNORECASE)

# Words that describe a startup but are never its name.
DESCRIPTORS = set("""
startup startups company companies firm platform venture unicorn maker provider developer operator
brand brands label app chain marketplace player manufacturer
ai saas b2b b2c d2c fintech edtech healthtech medtech insurtech proptech agritech agtech legaltech regtech
deeptech deep-tech cleantech climatetech climate-tech biotech foodtech spacetech defencetech defensetech
its their
founder co-founder cofounder ceo cto ex
profitable stealth bootstrapped
uae uk us usa eu emea gcc
american british english french german dutch swiss italian spanish portuguese polish czech austrian belgian
irish swedish norwegian danish finnish estonian latvian lithuanian ukrainian romanian bulgarian greek turkish
israeli egyptian nigerian kenyan african south north east west emirati saudi indian chinese japanese korean
singaporean indonesian vietnamese thai filipino australian canadian mexican brazilian argentine chilean
colombian european asian latin
""".split())
PRONOUNS = {"it", "they", "he", "she", "this", "which", "who", "that", "also", "now", "just"}
CONNECTORS = {"the", "of", "and", "&", "on", "for", "de", "a"}  # inside names: "On the House", "Bank of X"


def _strip(token: str) -> str:
    return token.strip(" ,:;\"'“”‘’()[]—–-")


def _is_descriptor(token: str) -> bool:
    low = token.lower()
    if low in DESCRIPTORS:
        return True
    if re.search(r"[’']s?$", token):  # possessive: "Munich's", "Biswas’", "China's"
        return True
    if low.endswith("-based") or low.endswith("-born") or "-" in low and low.split("-")[0] in DESCRIPTORS:
        return True  # "Zurich-based", "British-Ukrainian"
    return False


def company_name(title: str) -> str | None:
    """The startup's name in one funding headline, or None if it cannot be told."""
    backs = _BACKS.search(title)
    verb = _VERB.search(title)
    if backs and (verb is None or backs.start() < verb.start()):
        name = _strip(backs.group(1))
        return name or None
    if verb is None:
        bare = _NO_VERB.match(title.strip())
        if bare and not any(_is_descriptor(t) for t in bare.group(1).split()):
            return bare.group(1)
        return None
    before = title[: verb.start()].rstrip()
    if before.endswith(","):  # "Nextesy, Swiss AI Startup with Balkan Roots, Raises": name is the first part
        first = _strip(before.split(",")[0])
        words = first.split()
        if 0 < len(words) <= 4 and (words[0][0].isupper() or words[0][0].isdigit() or len(words) == 1):
            return first
        return None
    tokens = [t for t in before.split() if _strip(t)]
    while tokens and _strip(tokens[-1]).lower().endswith("ly") and _strip(tokens[-1]).islower():
        tokens.pop()  # "M reportedly raises"
    if not tokens:
        return None
    last = tokens[-1]
    word = _strip(last)
    rest = tokens[:-1]
    name = [word]
    if word == "AI" and rest and not rest[-1].endswith((",", ":", ";")):
        # "Inco AI raises", "French startup Mistral AI raises": a capitalised "AI" after a name word is part of it
        prev = _strip(rest[-1])
        if prev and (prev[0].isupper() or prev[0].isdigit()) and not _is_descriptor(rest[-1]):
            name, last, rest = [prev, word], rest[-1], rest[:-1]
    if not word or word.lower() in PRONOUNS or len(name) == 1 and _is_descriptor(last) or last.endswith((",", ":")):
        return None
    if len(name) == 1 and word.islower() and rest:
        prev = _strip(rest[-1])
        if prev.lower() in ("a", "an") or prev.islower() and not _is_descriptor(rest[-1]):
            return None  # "A crypto wunderkind raised": a lowercase description, not a name
    for token in reversed(rest):
        if token.endswith((",", ":", ";")) or token in ("—", "–", "-", "|"):
            break  # "Crypto VC funding: Rialto raises"
        clean = _strip(token)
        if clean in CONNECTORS:  # lowercase only: a capitalised "On" is a name word
            name.insert(0, clean)  # kept only if a capitalised word comes before it (checked below)
            continue
        if not clean or _is_descriptor(token) or not clean[0].isupper() and not clean[0].isdigit():
            break
        name.insert(0, clean)
    while len(name) > 1 and name[0] in CONNECTORS:
        name.pop(0)  # "startup the Foo" -> "Foo"; "On the House" keeps its capitalised "On"
    return " ".join(name)


def story_company(titles: list[str]) -> str | None:
    """The name most of a story's headlines agree on (several outlets report one raise)."""
    names = [n for n in (company_name(t) for t in titles) if n]
    if not names:
        return None
    counts = Counter(n.lower() for n in names)
    best = max(counts, key=lambda low: (counts[low], -len(low)))
    return next(n for n in names if n.lower() == best)
