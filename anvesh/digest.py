"""Turn the run's new stories and jobs into Telegram messages (HTML mode).

Funding stories come first (grouped by region), then a "New jobs that fit you: N" section.

Each story is one line: the headline is the link, so long news.google.com URLs never show as text.
Messages are packed to at most Telegram's 4096 characters as Telegram counts them (visible text only;
hidden hrefs do not count) and at most MAX_ENTITIES formatting entities (links, bold, auto-linked emails and URLs;
Telegram rejects more than 100 with ENTITIES_TOO_LONG), and each Message knows which stories it carries, so the caller can remember
exactly the stories that were delivered. Send them with split=False: a raw split could cut a tag.
"""

import html
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from anvesh.config import CareersSettings, DigestSettings
from anvesh.dedupe import Story, story_key
from anvesh.signals import Signal
from anvesh.state import from_iso
from anvesh.telegram import MAX_LEN, TelegramError


TAG = re.compile(r"<[^>]+>")
OPEN_TAG = re.compile(r"<(?!/)[^>]+>")
AUTO_LINK = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+|https?://\S+")
MAX_ENTITIES = 50  # Telegram's real cap is lower than its documented 100 for us: run 47259310699 (2026-12-04) was
# rejected at 55 by entity_count; anything still too big is split by deliver()


def entity_count(text: str) -> int:
    """Entities Telegram will see: every opening tag (<a>, <b>...) plus emails and bare URLs in the
    visible text, which Telegram turns into links on its own."""
    plain = html.unescape(TAG.sub("", text))
    return len(OPEN_TAG.findall(text)) + len(AUTO_LINK.findall(plain))


def fits(current: str, block: str, limit: int) -> bool:
    """Does block fit after current in one message, by length and by entity count?"""
    return (visible_length(current) + 1 + visible_length(block) <= limit
            and entity_count(current) + entity_count(block) <= MAX_ENTITIES)


def visible_length(text: str) -> int:
    """Length as Telegram counts it: tags and hidden hrefs removed, entities decoded,
    in UTF-16 code units (an emoji counts 2)."""
    plain = html.unescape(TAG.sub("", text))
    return len(plain.encode("utf-16-le")) // 2


@dataclass
class Message:
    text: str
    stories: list[Story] = field(default_factory=list)
    jobs: list[Signal] = field(default_factory=list)


def story_published(story: Story) -> str | None:
    """When the news first came out: the earliest publish time among the story's headlines."""
    dates = [s.published for s in (story.signals or [story.signal]) if s.published]
    return min(dates) if dates else None


def story_tag(story: Story, tags: dict[str, str] | None) -> str:
    """The source tag when EVERY source of the story has one (yc_hiring alone: "new on YC's hiring list"); a story
    also reported as news is news, so no tag."""
    names = story.sources or [story.signal.source]
    if not tags or not all(tags.get(n) for n in names):
        return ""
    return tags[names[0]]


def story_line(story: Story, settings: DigestSettings, now: datetime | None = None, backers=(), tag: str = "") -> str:
    """'• <a href="link">Headline</a> · new on YC's hiring list · Antler, Accel · 5h ago · inc42 +2'"""
    link = html.escape(story.signal.link, quote=True)
    title = f'<a href="{link}">{html.escape(story.signal.title, quote=False)}</a>'
    meta = []
    if tag:
        meta.append(html.escape(tag, quote=False))
    names = [b.name for b in backers][: settings.max_backers]
    if names:
        meta.append(html.escape(", ".join(names), quote=False))
    if settings.show_story_age and now is not None:
        age = age_text(story_published(story), now)
        if age:
            meta.append(age)
    if settings.show_sources:
        others = len(story.also_in())
        meta.append(html.escape(story.signal.source, quote=False) + (f" +{others}" if others else ""))
    return _headline(title, meta, settings)


def _headline(title: str, meta: list[str], settings: DigestSettings) -> str:
    """compact: '• <a>Title</a> · a · b'; spaced: '• <b><a>Title</a></b>' and '<i>a · b</i>' on the next line."""
    if settings.layout == "compact":
        return " · ".join([f"• {title}", *meta])
    return f"• <b>{title}</b>" + (f"\n<i>{' · '.join(meta)}</i>" if meta else "")


def mark_line(mark, careers: CareersSettings | None = None) -> str:
    """The line under a funding story about the startup's open roles ('' = no line).

    '  ↳ ✓ 2 roles fit you (Ashby): <a>Platform Engineer</a>, <a>SRE</a>'
    '  ↳ no roles fit you · <a>9 open</a> (Ashby)'   '  ↳ careers page not found'
    """
    careers = careers or CareersSettings()
    if mark is None or not mark.looked_up:
        return ""
    board = mark.board
    if board is None:
        return "  ↳ careers page not found" if careers.show_not_found else ""
    label = html.escape(board.label, quote=False)
    if not mark.fits:
        url = html.escape(board.url, quote=True)
        if not board.jobs:  # "0 open" read oddly (Pangram, 2026-12-04)
            return f'  ↳ <a href="{url}">careers board</a> ({label}), no open jobs right now'
        return f'  ↳ no roles fit you · <a href="{url}">{len(board.jobs)} open</a> ({label})'
    shown = mark.fits[: careers.max_titles]
    titles = ", ".join(
        f'<a href="{html.escape(j.link, quote=True)}">{html.escape(j.title, quote=False)}</a>' for j in shown)
    more = f" +{len(mark.fits) - len(shown)} more" if len(mark.fits) > len(shown) else ""
    count = len(mark.fits)
    return f"  ↳ ✓ {count} role{'s' if count != 1 else ''} fit you ({label}): {titles}{more}"


def contact_parts(contact) -> list[str]:
    """Website, emails and LinkedIn searches of a company, one item each ([] = nothing known)."""
    from anvesh.enrich import email_label, short_url

    if contact is None:
        return []
    parts = []
    if contact.website:
        site = f'🌐 <a href="{html.escape(contact.website, quote=True)}">{html.escape(short_url(contact.website), quote=False)}</a>'
        if contact.website_how == "matched by name":
            site += " (matched by name)"
        parts.append(site)
    for email in contact.emails:
        parts.append(f"✉️ {html.escape(email.address, quote=False)} ({html.escape(email_label(email), quote=False)})")
    if contact.linkedin:
        def link(label, url):
            return f'<a href="{html.escape(url, quote=True)}">{html.escape(label, quote=False)}</a>'
        company = [link(lb, u) for lb, u in contact.linkedin if lb == "company"]
        google = [link(lb, u) for lb, u in contact.linkedin if lb != "company" and "google." in u]
        other = [link(lb, u) for lb, u in contact.linkedin if lb != "company" and "google." not in u]
        text = "LinkedIn: " + ", ".join(company + other)
        if google:
            text += " · on LinkedIn via Google: " + ", ".join(google)
        parts.append(text)
    return parts


def contact_line(contact) -> str:
    """'  ↳ 🌐 acme.ai · ✉️ careers@acme.ai (found on acme.ai/careers) · LinkedIn: founder, hiring, tech'.
    Every email goes through enrich.email_label (HARD RULE: no email without how it was found)."""
    parts = contact_parts(contact)
    return "  ↳ " + " · ".join(parts) if parts else ""


def people_line(contact) -> str:
    """'  ↳ 👤 Asha Rao co-founder & CEO · Vikram Shah CTO (named on inc42.com)': each name links to the LinkedIn
    profile the page itself listed (YC founders), else to a search for "name" "company" (Google on LinkedIn
    profiles by default; LinkedIn and Google are never fetched)."""
    parts, hosts = people_parts(contact)
    if not parts:
        return ""
    return "  ↳ 👤 " + " · ".join(parts) + f" (named on {html.escape(', '.join(hosts), quote=False)})"


def people_parts(contact) -> tuple[list[str], list[str]]:
    """(one item per person: linked name, title, email with its label), (hosts where they were named)."""
    from anvesh.enrich import email_label, person_search, registered_host

    if contact is None or not contact.people:
        return [], []
    parts, hosts = [], []
    for person in contact.people:
        url = getattr(person, "linkedin", "") or person_search(person.name, contact.company,
                                                               getattr(contact, "search", "google"))
        part = (f'<a href="{html.escape(url, quote=True)}">{html.escape(person.name, quote=False)}</a> '
                f"{html.escape(person.title, quote=False)}")
        email = getattr(contact, "person_emails", {}).get(person.name)
        if email is not None:  # HARD RULE: the address always with its label
            part += f" ✉️ {html.escape(email.address, quote=False)} ({html.escape(email_label(email), quote=False)})"
        parts.append(part)
        host = registered_host(person.found_on)
        if host not in hosts:
            hosts.append(host)
    return parts, hosts


def details(contact, settings: DigestSettings) -> str:
    """Contacts and people under a story or job ('' = none). compact: the two '  ↳' lines; spaced: one line each
    inside a collapsed <blockquote expandable> (tap to open), so the list stays easy to scan."""
    if settings.layout == "compact":
        return "\n".join(x for x in (contact_line(contact), people_line(contact)) if x)
    lines = contact_parts(contact)
    people, hosts = people_parts(contact)
    lines += [f"👤 {p}" for p in people]
    if people:
        lines[-1] += f" (named on {html.escape(', '.join(hosts), quote=False)})"
    return "<blockquote expandable>" + "\n".join(lines) + "</blockquote>" if lines else ""


def age_text(published: str | None, now: datetime) -> str:
    """'5h ago', '2d ago', 'just now'; '' when the job has no posted date."""
    if published is None:
        return ""
    hours = int((now - from_iso(published)).total_seconds() // 3600)
    if hours < 1:
        return "just now"
    return f"{hours}h ago" if hours < 48 else f"{hours // 24}d ago"


def is_founding(job: Signal, team_max: int = 10) -> bool:
    """An early-team role: the title says Founding, or the company is tiny (team_size <= team_max)."""
    if re.search(r"\bfounding\b", job.title, re.IGNORECASE):
        return True
    return bool(team_max) and job.team_size is not None and job.team_size <= team_max


def job_line(job: Signal, settings: DigestSettings, now: datetime) -> str:
    """'• <a href="link">DevOps Engineer</a> · Knack · Anywhere · 5h ago · wwr_devops'"""
    link = html.escape(job.link, quote=True)
    title = f'<a href="{link}">{html.escape(job.title, quote=False)}</a>'
    parts = []
    if job.company:
        parts.append(html.escape(job.company, quote=False))
    if job.location:
        parts.append(html.escape(job.location, quote=False))
    if settings.show_salary and job.salary:
        parts.append(html.escape(job.salary, quote=False))
    if settings.show_team_size and job.team_size:
        parts.append(f"team {job.team_size}")
    if is_founding(job, settings.founding_team_max):
        parts.append("founding")
    age = age_text(job.published, now) if settings.show_job_age else ""
    if age:
        parts.append(age)
    if settings.show_sources:
        parts.append(html.escape(job.source, quote=False))
    return _headline(title, parts, settings)


def _add(messages: list[Message], block: str, restart: str, limit: int, sep: str = "\n") -> Message:
    """Append block (after sep) to the last message, or start a new one with `restart` if it would not fit."""
    current = messages[-1] if messages else None
    if current is None or not fits(current.text, sep + block, limit):
        current = Message(restart)
        messages.append(current)
    else:
        current.text += sep + block
    return current


def _sep(settings: DigestSettings) -> str:
    return "\n" if settings.layout == "compact" else "\n\n"


REGION_ICONS = {"IN": "🇮🇳", "GLOBAL": "🌍", "REMOTE": "🌐", "US": "🇺🇸", "EU": "🇪🇺", "UK": "🇬🇧", "ASIA": "🌏",
                "LATAM": "🌎", "MENA": "🌍", "AFRICA": "🌍", "SG": "🇸🇬", "IL": "🇮🇱"}


def region_heading(region: str, settings: DigestSettings) -> str:
    icon = REGION_ICONS.get(region, "") if settings.layout == "spaced" else ""
    return f"<b>{icon + ' ' if icon else ''}{html.escape(region, quote=False)}</b>"


def _region_rank(region: str, order: list[str]) -> tuple[int, str]:
    return (order.index(region), "") if region in order else (len(order), region)


PART_ROOM = 40  # characters kept free in each story message for the part numbers


def _number_parts(messages: list[Message], header: str, continued: str, settings: DigestSettings) -> None:
    """Stories split over several messages: the first heading gets settings.parts_label ("(1 of 2)") and each
    later message starts with settings.continued_header, so a split never looks like missing stories."""
    parts = len(messages)
    for number, message in enumerate(messages, 1):
        if parts == 1:
            message.text = message.text.replace(continued, "", 1)
            continue
        label = html.escape(settings.parts_label.format(part=number, parts=parts), quote=False)
        if number == 1:
            message.text = message.text.replace(header, header.replace("</b>", label + "</b>", 1), 1)
        else:
            heading = html.escape(settings.continued_header.format(part=number, parts=parts), quote=False)
            message.text = message.text.replace(continued, f"<b>{heading}</b>{_sep(settings)}", 1)


def build_messages(stories: list[Story], counts: dict, settings: DigestSettings,
                   limit: int = MAX_LEN, jobs: list[Signal] | None = None,
                   now: datetime | None = None, marks: dict | None = None,
                   careers: CareersSettings | None = None, watchlist=None,
                   contacts: dict | None = None, tags: dict[str, str] | None = None,
                   job_contacts: dict | None = None,
                   open_now: list[Signal] | None = None) -> tuple[list[Message], int]:
    """Messages to send, and how many stories were held back by max_stories.

    job_contacts: job link -> enrich.Contact, shown under that job (the first job of each company).
    tags: source name -> tag (sources.yaml `tag`). Tagged stories (only from such sources) show the tag, come after
    the news inside their region, and are counted as {listed}; counts["new"] becomes the news count.

    jobs: new jobs that fit the profile, sent after the stories under settings.jobs_header.
    open_now: older jobs that fit, open on startups' careers boards (sent once), in their own message(s) under
    settings.open_now_header, right after the new jobs: new jobs keep the first notification.
    watchlist: filters.yaml watchlist; named accelerators / investors are shown, boosted ones go first.
    """
    jobs = list(jobs or [])
    prefixes = tuple(getattr(settings, "board_job_sources", None) or ())
    board_jobs = [j for j in jobs if prefixes and j.source.startswith(prefixes)]
    jobs = [j for j in jobs if not (prefixes and j.source.startswith(prefixes))]  # startups' and other jobs first
    open_msgs = _jobs_section([], board_jobs, settings, limit, now, job_contacts, header=settings.board_jobs_header)
    open_msgs += _jobs_section([], list(open_now or []), settings, limit, now, header=settings.open_now_header)
    backers = {}
    if watchlist is not None:
        from anvesh.watchlist import Backers
        finder = Backers(watchlist)
        backers = {story_key(s): finder.of(s) for s in stories}
        # stable: boosted stories first (so max_stories never holds them back), the rest keep their order
        stories = sorted(stories, key=lambda s: not any(b.boost for b in backers[story_key(s)]))
    shown = stories[: settings.max_stories] if settings.max_stories else list(stories)
    held_back = len(stories) - len(shown)
    if not shown and not jobs and not open_msgs and not settings.send_when_empty:
        return [], held_back
    if not shown and (jobs or open_msgs):
        return _jobs_section([], jobs, settings, limit, now, job_contacts) + open_msgs, held_back

    tagged = {story_key(s): story_tag(s, tags) for s in stories}
    listed = sum(1 for s in stories if tagged[story_key(s)])
    counts = {**counts, "new": len(stories) - listed, "listed": listed} if tags else {"listed": 0, **counts}
    text = settings.header.format(**counts)
    if counts["listed"] and settings.listed_header:
        text += settings.listed_header.format(**counts)
    header = "<b>" + html.escape(text, quote=False) + "</b>"
    if held_back:
        header += f"\n{held_back} more next run"
    if settings.group_by_region:
        # stable sort: inside one region, stories keep the order the sources gave them
        shown.sort(key=lambda s: (_region_rank(s.signal.region, settings.region_order), bool(tagged[story_key(s)])))
    else:
        shown.sort(key=lambda s: bool(tagged[story_key(s)]))  # news first, list entries after

    messages = [Message(header)]
    region = None
    room = limit - PART_ROOM  # space kept for "(1 of 2)" / the continued-message heading added afterwards
    continued = "<b>" + html.escape(settings.continued_header.format(part=0, parts=0), quote=False) + "</b>" + _sep(settings)
    for story in shown:
        line = story_line(story, settings, now, backers.get(story_key(story), ()), tagged[story_key(story)])
        extra = mark_line((marks or {}).get(story_key(story)), careers)
        if extra:
            line += "\n" + extra
        more = details((contacts or {}).get(story_key(story)), settings)
        if more:
            line += "\n" + more
        heading = region_heading(story.signal.region, settings) if settings.group_by_region else ""
        new_region = settings.group_by_region and story.signal.region != region
        region = story.signal.region
        sep = _sep(settings)
        block = (f"\n{heading}" if settings.layout == "compact" else heading) + sep + line if new_region else line
        current = messages[-1]
        if not fits(current.text, sep + block, room):
            # start a new message; repeat the region heading so the stories keep their context
            current = Message(continued + (f"{heading}{sep}{line}" if heading else line))
            messages.append(current)
        else:
            current.text += sep + block
        current.stories.append(story)
    _number_parts(messages, header, continued, settings)
    if settings.jobs_first and jobs:  # timing is the point: a job gets its own message and notification, first
        return _jobs_section([], jobs, settings, limit, now, job_contacts) + open_msgs + messages, held_back
    return _jobs_section(messages, jobs, settings, limit, now, job_contacts) + open_msgs, held_back


def _jobs_section(messages: list[Message], jobs: list[Signal], settings: DigestSettings,
                  limit: int, now: datetime | None, contacts: dict | None = None,
                  header: str | None = None) -> list[Message]:
    """Add the jobs after any stories. The heading is repeated if the jobs continue in a new message.
    header: the heading template (default settings.jobs_header; open-now jobs use settings.open_now_header)."""
    if not jobs:
        return messages
    now = now or datetime.now().astimezone()
    template = settings.jobs_header if header is None else header
    heading = "<b>" + html.escape(template.format(jobs=len(jobs)), quote=False) + "</b>"
    first = True
    for job in jobs:
        line = job_line(job, settings, now)
        more = details((contacts or {}).get(job.link), settings)  # once per company (enrich_jobs)
        if more:
            line += "\n" + more
        sep = _sep(settings)
        block = (f"\n{heading}{sep}{line}" if messages else f"{heading}{sep}{line}") if first else line
        current = _add(messages, block, f"{heading}{sep}{line}", limit, sep if not first or messages else "")
        current.jobs.append(job)
        first = False
    return messages


TOO_BIG = ("ENTITIES_TOO_LONG", "message is too long", "text is too long")
CANT_PARSE = ("can't parse entities", "can't find end tag", "unsupported start tag", "unexpected end tag")
QUOTE = re.compile(r"<blockquote(?: expandable)?>(.*?)</blockquote>", re.DOTALL)


def without_quotes(text: str) -> str:
    """The message with every details block opened up as plain '  ↳' lines (the compact look), for when
    Telegram cannot parse <blockquote expandable>."""
    return QUOTE.sub(lambda m: "\n".join("  ↳ " + line for line in m.group(1).split("\n")), text)


def _items(message: Message) -> tuple[list[str], list[list[str]]] | None:
    """Cut a message into its lead-in lines and one group of lines per story / job, in order.

    Each story and job starts with a "• " line; the lines right after it (meta, "↳" lines, a details block) are
    its own; a blank line ends it, and a heading after that belongs to the next item. Works for both layouts.
    None if the bullets do not match the message's stories + jobs one to one (never split blind)."""
    lead: list[str] = []
    items: list[list[str]] = []
    pending: list[str] = []
    open_item = False
    for line in message.text.split("\n"):
        if line.startswith("• "):
            items.append(pending + [line])
            pending, open_item = [], True
        elif open_item and line.strip():
            items[-1].append(line)
        elif items:
            pending.append(line)
            open_item = False
        else:
            lead.append(line)
    if pending and items:
        items[-1].extend(pending)
    if len(items) != len(message.stories) + len(message.jobs):
        return None
    return lead, items


def _halves(message: Message) -> list[Message] | None:
    """Two smaller messages with the same stories and jobs, or None if it cannot be split (one item)."""
    cut = _items(message)
    if cut is None:
        return None
    lead, items = cut
    owners = [("story", s) for s in message.stories] + [("job", j) for j in message.jobs]
    if len(items) < 2:
        return None
    mid = len(items) // 2
    parts = []
    for i, (chunk, own) in enumerate(((items[:mid], owners[:mid]), (items[mid:], owners[mid:]))):
        lines = (lead if i == 0 else []) + [line for item in chunk for line in item]
        while lines and not lines[0].strip():
            lines.pop(0)
        parts.append(Message("\n".join(lines),
                             [o for kind, o in own if kind == "story"], [o for kind, o in own if kind == "job"]))
    return parts


def _bare(message: Message) -> Message | None:
    """The message's one story or job with only its main line (no ↳ lines), or None if already bare."""
    cut = _items(message)
    if cut is None or len(cut[1]) != 1:
        return None
    lead, [item] = cut
    keep, inside = [], False  # drop "↳" lines and the details block: headline + meta only
    for line in item:
        inside = inside or line.startswith("<blockquote")
        if not inside and not line.startswith("  ↳"):
            keep.append(line)
        inside = inside and "</blockquote>" not in line
    lines = lead + keep
    text = "\n".join(lines)
    return None if text == message.text else Message(text, message.stories, message.jobs)


def deliver(
    messages: list[Message],
    send: Callable[[str], None],
    remember: Callable[[Story], None],
    remember_job: Callable[[Signal], None] | None = None,
    log: Callable[[str], None] | None = None,
    keyboard: Callable[[Message], dict | None] | None = None,
) -> tuple[int, Exception | None]:
    """Send messages in order. After each one goes out, remember its stories and jobs.

    If Telegram says a message is too big (ENTITIES_TOO_LONG / too long), it is split in half and each half sent,
    again and again down to one story or job; a single one that is still too big goes without its ↳ lines.
    Stops at the first other failure and returns (stories delivered, the error). Stories and jobs of the
    failed and later messages are not remembered, so the next run sends them again: none lost, none twice.
    keyboard(message) -> buttons for that message (applied/skip per job, buttons.py) or None; with it, send is
    called as send(text, markup). Split halves get their own jobs' buttons.
    """
    delivered = 0

    def one(message: Message) -> Exception | None:
        nonlocal delivered
        try:
            markup = keyboard(message) if keyboard is not None else None
            send(message.text, markup) if keyboard is not None else send(message.text)
        except (TelegramError, httpx.HTTPError) as exc:
            if any(word in str(exc).lower() for word in CANT_PARSE) and QUOTE.search(message.text):
                if log is not None:
                    log(f"Telegram could not parse the message ({exc}): sending it without the collapsed blocks")
                return one(Message(without_quotes(message.text), message.stories, message.jobs))
            if not any(word in str(exc) for word in TOO_BIG):
                return exc
            smaller = _halves(message) or ([_bare(message)] if _bare(message) else None)
            if smaller is None:
                return exc
            if log is not None:
                log(f"Telegram said too big ({entity_count(message.text)} entities, "
                    f"{visible_length(message.text)} chars): sending it as {len(smaller)} smaller message(s)")
            for part in smaller:
                error = one(part)
                if error is not None:
                    return error
            return None
        for story in message.stories:
            remember(story)
        if remember_job is not None:
            for job in message.jobs:
                remember_job(job)
        delivered += len(message.stories)
        return None

    for message in messages:
        error = one(message)
        if error is not None:
            return delivered, error
    return delivered, None
