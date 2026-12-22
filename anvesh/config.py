"""Load and validate the YAML config files."""

import os
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

GOOGLE_NEWS_URL = "https://news.google.com/rss/search"


class ConfigError(RuntimeError):
    """Raised when a config file is missing or invalid. The message says which field is wrong."""


class JsonFields(BaseModel):
    """json_api: which field of each record holds what. Names are the API's own keys."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    title_template: str | None = None  # built from several fields: "{name} (YC {batch}): {one_liner}"
    link: str | None = None
    link_template: str | None = None  # e.g. "https://news.ycombinator.com/item?id={objectID}"
    company: str | None = None
    published: str | None = None  # the POSTED / created date; never an updated/modified field
    summary: str | None = None
    summary_template: str | None = None  # several fields: "Experience: {jobFactSummary.experience}. {sanitizedComment}"
    salary: str | None = None  # pay as stated ("₹12L - ₹21L / yr"); shown in alerts, never converted
    salary_template: str | None = None  # pay from several fields: "{currency} {minSalary} - {maxSalary} {salaryPeriod}"
    timezones: str | None = None  # list of UTC offsets the job hires in (Himalayas: timezoneRestrictions)
    location: str | None = None  # where the job is: jobGeo (jobicy), location (remoteok, arbeitnow)
    remote: str | None = None  # a true/false field saying the job is remote (arbeitnow: remote)
    remote_values: dict[str, bool] = {}  # remote field holds words, not true/false: {remote_not_okay: false};
    # a value not listed = not stated
    slug: str | None = None  # the company's short name at the source (yc-oss: slug), tried as a careers-board slug
    website: str | None = None  # the company's website (yc-oss: website); its domain is tried as a slug
    team_size: str | None = None  # number of people at the company (yc-oss: team_size)

    @model_validator(mode="after")
    def has_a_link(self) -> "JsonFields":
        if not self.link and not self.link_template:
            raise ValueError("fields need link or link_template")
        if not self.title and not self.title_template:
            raise ValueError("fields need title or title_template")
        return self


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in a field name is an error, not ignored

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    adapter: Literal["rss", "json_api", "google_news", "hn_thread", "workday", "email_alerts"]
    kind: Literal["funding", "job", "launch"] = "funding"  # funding goes to the digest; others held for now
    url: str | None = None  # rss and json_api
    query: str | None = None  # google_news
    regions: list[str] = ["IN"]  # google_news: one feed per region
    window: str = "1d"  # google_news: only stories from this period
    region: str = "GLOBAL"  # what the source covers, for reading the digest
    priority: Literal["P1", "P2", "P3"] = "P1"
    status: Literal["documented", "verified", "confirm"] = "confirm"
    enabled: bool = True
    needs: list[str] = []  # environment variables this source cannot run without
    env_params: dict[str, str] = {}  # json_api: query parameter -> environment variable holding its value (API keys:
    # {app_id: ADZUNA_APP_ID}). Added at request time only: never in sources.yaml, the ETag cache, logs or output.
    location_tag: str | None = None  # rss: element holding the job's location (We Work Remotely: region)
    where: dict[str, str] = {}  # json_api: keep only records whose field matches this regex, e.g. {batch: "2025|2026"}
    story_where: dict[str, str] = {}  # json_api funding: records that pass `where` but not this still feed careers
    # discovery (their boards get watched) but never become digest stories, e.g. {batch: "2025|2026"} for yc_hiring
    all_funded: bool = False  # every item is a newly funded startup (YC directory): skip the "raises" patterns
    # 2026-12-18: board watch also reads each item's YC jobs page (ycombinator.com/companies/<slug>/jobs; needs
    # fields.slug). YC startups list roles there, new-grad ones included, often not on any other careers board.
    yc_job_pages: bool = False
    tag: str = ""  # funding: words shown after the headline when a story comes ONLY from such sources, e.g.
    # yc_hiring "new on YC's hiring list" (a company new to a list, not a fresh raise); counted as {listed}
    conditional: bool = True  # send the saved ETag; "304 unchanged" = no items. false for lists that must be
    # read in full every run (yc_hiring: its companies feed the careers discovery queue even when unchanged)
    funded_only: bool = False  # hn_thread: keep only posts mentioning YC / seed / Series A / founding / early stage
    company_prefix: bool = False  # rss: titles look like "Company: Job title" (We Work Remotely); split them
    lag_hours: int = 0  # source publishes late; added to the 24-hour limit
    full_text: bool = False  # jobs: the API sends only a snippet; read each job's own page before sending it
    min_interval_minutes: int = 0  # source's own limit on how often it may be read
    items: str = ""  # json_api: dotted path to the list of records ("jobs", "data", "hits"); "" = top level;
    # list positions are numbers: "props.pageProps.queries.0.data.jobs"
    format: Literal["json", "next_data"] = "json"  # json_api: next_data = an HTML page whose data sits in its
    # <script id="__NEXT_DATA__"> JSON (Next.js sites such as Cutshort); items/fields then read that JSON
    pages: int = Field(1, ge=1, le=50)  # json_api: pages read per run, following cursor_field (newest first)
    cursor_field: str | None = None  # json_api: dotted path to the next page's cursor in a reply ("nextCursor")
    cursor_param: str = "cursor"  # json_api: query parameter that takes that cursor
    until_hours: int | None = Field(None, ge=1)  # json_api paging: stop once a page's jobs are all older than this
    fields: JsonFields | None = None  # json_api: field mapping
    company: str | None = None  # workday: the company's name, shown on its jobs
    searches: list[str] = ["devops", "site reliability", "platform engineer", "cloud"]  # workday: title searches,
    # one request (more if a search has over 20 jobs and pages > 1) each; the title filter decides afterwards
    countries: list[str] = []  # workday: only jobs in these countries (the site's country facet), e.g. ["India"]
    request_gap_seconds: float = Field(4.0, ge=0)  # workday: pause between ANY two Workday requests (all its
    # sites share one limit, so the usual per-host gap is not enough)
    # email_alerts (2026-12-22): job-alert emails in the user's own Gmail (read-only IMAP, app password in env).
    senders: list[str] = []  # From addresses (or parts of them) of the alert emails, e.g. jobalerts-noreply@linkedin.com
    link_pattern: str = ""  # regex on each link in the email; group 1 = the job's id
    link_template: str = ""  # the job's plain link from that id, e.g. https://www.linkedin.com/jobs/view/{id}/
    lookback_hours: int = Field(36, ge=1, le=168)  # emails received in this many hours are read each run
    publisher: str = ""  # shown as the job's source, e.g. "LinkedIn alert"
    notes: str = ""

    @model_validator(mode="after")
    def check_adapter_fields(self) -> "Source":
        if self.adapter == "email_alerts":
            if not self.senders:
                raise ValueError("email_alerts sources need senders (the alert emails' From addresses)")
            try:
                if re.compile(self.link_pattern).groups < 1:
                    raise ValueError("email_alerts link_pattern needs one group: the job's id")
            except re.error as exc:
                raise ValueError(f"link_pattern {self.link_pattern!r} is not a valid regex: {exc}") from exc
            if "{id}" not in self.link_template:
                raise ValueError("email_alerts link_template needs {id}")
            return self
        if self.adapter == "google_news":
            if not self.query:
                raise ValueError("google_news sources need a query")
        elif not self.url:
            raise ValueError(f"{self.adapter} sources need a url")
        for label, rules in (("where", self.where), ("story_where", self.story_where)):
            for field_name, pattern in rules.items():
                try:
                    re.compile(pattern)
                except re.error as exc:
                    raise ValueError(f"{label}.{field_name}: {pattern!r} is not a valid regex: {exc}") from exc
        if self.adapter == "workday":
            from anvesh.adapters.workday import SITE
            if not SITE.match((self.url or "").strip()):  # a wrong address is a config error, not a failed run
                raise ValueError(f"workday url {self.url!r}: want https://<tenant>.wd<N>.myworkdayjobs.com/<site>")
            if not self.searches:
                raise ValueError("workday sources need at least one search")
            return self
        if self.format == "next_data" and (self.adapter != "json_api" or self.pages > 1):
            raise ValueError("format next_data is for json_api sources reading one page (pages: 1)")
        if self.pages > 1 and not self.cursor_field:
            raise ValueError("pages > 1 needs cursor_field (where the reply says how to get the next page)")
        if self.adapter == "json_api" and self.enabled and self.fields is None:
            raise ValueError("json_api sources need `fields` (at least title and link or link_template)")
        if self.env_params:
            if self.adapter != "json_api":
                raise ValueError("env_params is for json_api sources")
            for param, env in self.env_params.items():
                if not re.fullmatch(r"[A-Z][A-Z0-9_]*", env):
                    raise ValueError(f"env_params.{param}: {env!r} must be an environment variable name like MY_KEY")
            self.needs = list(dict.fromkeys([*self.needs, *self.env_params.values()]))  # missing key = skipped
            self.conditional = False  # the ETag cache is saved in state under the full URL: keep keys out of it
        return self

    def query_params(self, extra: dict | None = None) -> dict | None:
        """The url's own query + env_params values + extra (cursor). httpx REPLACES a url's query when params are
        given, so everything is merged here. None when there is nothing to add (the url is used as written)."""
        secrets = {p: os.environ.get(env, "") for p, env in self.env_params.items()}
        if not secrets and not extra:
            return None
        import httpx
        return {**dict(httpx.URL(self.url or "").params.multi_items()), **secrets, **(extra or {})}

    def requests(self, language: str = "en") -> list[tuple[str, str, dict | None]]:
        """Every request this source makes: (label, url, params).

        `language` is the Google News interface language (settings.yaml: google_news.language).
        """
        if self.adapter != "google_news":
            return [(self.name, self.url, self.query_params())]
        return [
            (
                f"{self.name}[{region}]",
                GOOGLE_NEWS_URL,
                {
                    "q": f"{self.query} when:{self.window}",
                    "hl": f"{language}-{region}",
                    "gl": region,
                    "ceid": f"{region}:{language}",
                },
            )
            for region in self.regions
        ]


# Job systems (ATS) Anvesh can read careers boards from (anvesh.careers.ATS).
AtsName = Literal["greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters", "personio", "gem", "keka",
                  "zoho", "breezy", "teamtailor", "rippling", "yc"]


class WatchCompany(BaseModel):
    """A company whose careers board is always watched (sources.yaml watch_companies), found or not."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    ats: AtsName
    slug: str = Field(min_length=1, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    pinned: bool = True  # read every run; False = normal priority/cold schedule (YC job pages: 1,400+ companies)


class CompanyListFields(BaseModel):
    """Where each value is. format cards: an attribute of the card's opening tag, `first:<attr>` = that attribute's
    first value anywhere in the card (first:alt = the logo's alt text), `href` = the first http(s) link in the card,
    `text:<class>` = the text inside the first element with that class (Seedcamp's name and year).
    format next_data / json: dotted paths into each item ("attributes.CompanyWebsite", "links.0.cta_link.0.url").
    format links: not used for name / slug (they come from the link); none of them is required."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    website: str | None = None
    slug: str | None = None
    country: str | None = None
    year: str | None = None
    stage: str | None = None
    size: str | None = None  # employees (for `where`, e.g. CNCF's num_employees_max)
    kind: str | None = None  # company type (for `where`, e.g. CNCF's company_type: for_profit)
    about: str | None = None  # what the company does: stored for company-fit ranking


class CompanyList(BaseModel):
    """An accelerator / VC portfolio page listing its startups (anvesh.company_lists): matching companies go to the
    careers discovery queue, then board watch. Only pages whose robots.txt allows reading.

    format cards: HTML blocks starting with `card` (Antler, SparkLabs). format next_data: the page's __NEXT_DATA__
    JSON, `items` = dotted path to the company list (Elevation, Prime VP). format links: each link matching
    `link_pattern` (one group = the company's slug, e.g. '/portfolio/([a-z0-9][a-z0-9-]*)') is a company; name from
    the slug, no website (Accel, Z47, Kalaari ...). format websites: every link to another site (not social or
    news) is a company's website (Boldstart, Unusual, Work-Bench); `start` / `end` cut out nav and footer.
    format json: the URL answers JSON; `items` = dotted path to the companies, a list or an object whose values are
    the companies (CNCF Landscape's data/full.json, `crunchbase_data`)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    url: str = Field(pattern=r"^https?://")
    enabled: bool = True
    format: Literal["cards", "next_data", "links", "websites", "json"] = "cards"
    card: str | None = None  # cards: text that starts each company's block, e.g. '<article class="company_wrap"'
    items: str | None = None  # next_data: dotted path to the list, e.g. "props.pageProps.pageData.CompanyPageData.data"
    link_pattern: str | None = None  # links: regex with one group = the slug
    skip: list[str] = []  # links: slugs that are not companies (the VC itself, "all", "featured"); websites: domains
    start: str | None = None  # websites: only the page after this text (e.g. '<section id="portfolio"')
    end: str | None = None  # websites: only the page before this text (e.g. '<footer')
    fields: CompanyListFields = Field(default_factory=CompanyListFields)
    where: dict[str, str] = {}  # field -> regex, all must match, e.g. {year: "^20(2[4-9]|[3-9][0-9])$"}
    refresh_hours: int = Field(24, ge=1)  # read the page at most this often
    label: str = ""  # investor name in alerts ("Accel"); default: from `name`
    announce: bool = True  # a company NEW on this page since the last read is sent as a story ("new in X's
    # portfolio": the investor just backed it); the first read of a page only records who is on it

    def display(self) -> str:
        return self.label or " ".join(w if w[:1].isdigit() else w.capitalize() for w in self.name.split("_"))

    def tag(self) -> str:
        return f"new in {self.display()}'s portfolio"

    @model_validator(mode="after")
    def format_needs_its_fields(self) -> "CompanyList":
        if self.format == "cards" and not (self.card and len(self.card) >= 3 and self.fields.name):
            raise ValueError("format cards needs `card` and fields.name")
        if self.format in ("next_data", "json") and not (self.items and self.fields.name):
            raise ValueError(f"format {self.format} needs `items` and fields.name")
        if self.format == "links":
            if not self.link_pattern:
                raise ValueError("format links needs `link_pattern` (one group = the company's slug)")
            try:
                if re.compile(self.link_pattern).groups != 1:
                    raise ValueError("link_pattern needs exactly one group (the slug)")
            except re.error as exc:
                raise ValueError(f"link_pattern {self.link_pattern!r} is not a valid regex: {exc}") from exc
        known = {k for k, v in self.fields.model_dump().items() if v} | (
            {"name", "slug"} if self.format == "links" else {"name", "website"} if self.format == "websites" else set())
        for key, pattern in self.where.items():
            if key not in known:
                raise ValueError(f"where.{key}: not one of the list's fields ({', '.join(sorted(known))})")
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"where.{key}: {pattern!r} is not a valid regex: {exc}") from exc
        return self


class Portfolio(BaseModel):
    """A VC / accelerator job board whose pages link to each portfolio company's own careers board.

    Anvesh reads the board's pages (from its sitemap, or listed by hand), collects the company boards they link
    to (Ashby, Greenhouse, Lever, ...) and board watch reads those. Only for sites whose robots.txt allows it;
    sites that block non-browsers (Getro boards answer 403) are never worked around."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z0-9_]+$")
    enabled: bool = True
    sitemap: str | None = None  # e.g. https://jobs.a16z.com/sitemap.xml
    page_pattern: str | None = None  # regex: which sitemap pages are company job pages
    pages: list[str] = []  # pages to read directly (sites without a sitemap); every board linked is kept
    refresh_days: int = Field(7, ge=1)  # re-read the sitemap and each page this often
    notes: str = ""

    @model_validator(mode="after")
    def has_pages(self) -> "Portfolio":
        if not self.sitemap and not self.pages:
            raise ValueError(f"portfolio {self.name}: needs a sitemap or pages")
        if self.page_pattern:
            try:
                re.compile(self.page_pattern)
            except re.error as exc:
                raise ValueError(f"portfolio {self.name}: page_pattern is not a valid regex: {exc}") from exc
        return self


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[Source]
    watch_companies: list[WatchCompany] = []  # boards always read by board watch (you checked they are right)
    portfolios: list[Portfolio] = []  # VC / accelerator boards whose company boards are collected for board watch
    company_lists: list[CompanyList] = []  # accelerator / VC portfolio pages: their startups go to careers discovery
    workday_per_run: int = Field(4, ge=0)  # at most this many Workday sites read in one run, the longest-waiting
    # first: Workday answers HTTP 429 to GitHub Actions when many of its sites are read at once (2026-12-08)

    @model_validator(mode="after")
    def names_are_unique(self) -> "SourcesConfig":
        seen = set()
        for source in self.sources:
            if source.name in seen:
                raise ValueError(f"duplicate source name: {source.name}")
            seen.add(source.name)
        return self

    def enabled(self) -> list[Source]:
        return [s for s in self.sources if s.enabled]


class HttpSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = Field(15, gt=0)
    retries: int = Field(2, ge=0, le=5)  # extra attempts after the first one
    backoff_seconds: list[float] = [2, 5]  # wait before retry 1, retry 2, ...
    max_retry_after_seconds: float = Field(30, ge=0)  # cap on a server's Retry-After
    min_interval_per_host_seconds: float = Field(1.0, ge=0)  # politeness gap per host
    # per-host gap overrides, e.g. {"boards-api.greenhouse.io": 0.25} for public job-board APIs built for syndication
    host_gaps: dict[str, float] = {}
    project_url: str = "https://github.com/urmi-labs/anvesh"  # shown in the User-Agent
    contact: str = ""  # email in the User-Agent; RADAR_CONTACT env var is used if empty

    @model_validator(mode="after")
    def enough_backoffs(self) -> "HttpSettings":
        if len(self.backoff_seconds) < self.retries:
            raise ValueError(
                f"backoff_seconds needs at least {self.retries} values (one per retry), "
                f"got {len(self.backoff_seconds)}"
            )
        if any(b < 0 for b in self.backoff_seconds):
            raise ValueError("backoff_seconds values cannot be negative")
        return self


class StateSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retention_days: int = Field(120, ge=1)  # records not seen for this long are deleted
    excluded_days: int = Field(7, ge=1)  # dropped jobs (excluded table) are kept this long, for audits


class GoogleNewsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str = Field("en", pattern=r"^[a-z]{2,3}$")  # e.g. en, de, hi


class DigestSettings(BaseModel):
    """How the Telegram digest looks. Placeholders in header: {new} {listed} {stories} {fetched} {sources}.
    {new} = funding news; {listed} = stories only from sources with a `tag` (yc_hiring)."""

    model_config = ConfigDict(extra="forbid")

    header: str = "Anvesh: {new} newly funded startups"
    layout: Literal["spaced", "compact"] = "spaced"  # spaced: a blank line between items, bold headline, details on
    # their own line, contacts in a tap-to-open block; compact: one dense block (the look before 2026-12-04)
    listed_header: str = " · {listed} new on startup lists"  # added to the header when {listed} > 0; "" = never
    group_by_region: bool = True  # a bold region line (IN, GLOBAL, EU ...) before its stories
    region_order: list[str] = ["IN", "REMOTE", "GLOBAL", "US", "EU", "UK"]  # others follow, A-Z
    show_sources: bool = True  # "inc42 +2" after each headline: where it was reported
    show_story_age: bool = True  # "5h ago" after each headline: from the earliest outlet's publish time
    max_stories: int | None = Field(None, ge=1)  # None = all; extra stories wait for the next run
    send_when_empty: bool = False  # send the header even when there is nothing new
    jobs_header: str = "New jobs that fit you: {jobs}"  # bold line before the jobs; placeholder {jobs}
    parts_label: str = " ({part} of {parts})"  # added to the header when the stories need more than one message
    continued_header: str = "Anvesh: funding, {part} of {parts}"  # bold first line of each later story message
    jobs_first: bool = True  # jobs in their own message(s), sent BEFORE the funding news (own notification);
    # false = at the end of the digest
    show_job_age: bool = True  # "5h ago" after each job (from its posted date; nothing if it has none)
    open_now: bool = True  # fitting jobs on startups' careers boards that are older than the 24h rule are sent ONCE,
    # in their own message under open_now_header ("open now, not new"); false = the 24h rule alone, as before
    open_now_header: str = "Open now at startups, not new: {jobs}"  # placeholder {jobs}
    # 2026-12-18: new jobs from these sources (name prefix, e.g. "adzuna" matches adzuna_in_devops) go in their own
    # message AFTER the other new jobs, so big job boards' corporate roles never bury startup jobs. [] = one list.
    board_job_sources: list[str] = []
    board_jobs_header: str = "More new jobs from job boards: {jobs}"  # placeholder {jobs}
    open_now_per_run: int = Field(30, ge=0)  # at most this many a run; the rest wait for later runs (0 = none)
    open_now_per_company: int = Field(3, ge=1)  # at most this many from one company a run, so one big board
    # (OpenAI) cannot fill the message; its other jobs come in later runs
    open_now_max_days: int = Field(60, ge=1)  # skip board jobs posted longer ago than this; undated jobs pass
    job_buttons: bool = False  # 2026-12-22: ✅ applied / ⏭ skip buttons under job alerts, read at the next run (buttons.py)
    open_now_abroad: bool = False  # false: open-now jobs only where the location line clearly names your country,
    # a listed country or a region covering them (unclear and abroad-with-visa jobs stay out); true: same rules as new jobs
    max_backers: int = Field(3, ge=0)  # watchlist names shown after a story ("· Antler, Accel"); 0 = none
    show_salary: bool = True  # pay as the job board states it, when it does (Ashby, Lever); never converted
    show_team_size: bool = True  # "team 12" when the source says how big the company is (YC list)
    founding_team_max: int = Field(10, ge=0)  # "founding" tag: title says Founding, or team at most this; 0 = title only
    silent_first_run: bool = True  # a newly added source's first run is recorded, not sent (no backlog dump)

    @model_validator(mode="after")
    def header_placeholders_exist(self) -> "DigestSettings":
        try:
            self.header.format(new=0, listed=0, stories=0, fetched=0, sources=0)
            self.listed_header.format(new=0, listed=0, stories=0, fetched=0, sources=0)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(
                f"header {self.header!r} / listed_header {self.listed_header!r} has an unknown placeholder {exc}; "
                "use {new} {listed} {stories} {fetched} {sources}"
            ) from exc
        try:
            self.jobs_header.format(jobs=0)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"jobs_header {self.jobs_header!r} has an unknown placeholder {exc}; use {{jobs}}") from exc
        for name in ("parts_label", "continued_header"):
            try:
                getattr(self, name).format(part=1, parts=2)
            except (KeyError, IndexError, ValueError) as exc:
                raise ValueError(f"{name} {getattr(self, name)!r} has an unknown placeholder {exc}; "
                                 "use {part} and {parts}") from exc
        try:
            self.open_now_header.format(jobs=0)
            self.board_jobs_header.format(jobs=0)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"open_now_header {self.open_now_header!r} has an unknown placeholder {exc}; "
                             "use {jobs}") from exc
        return self


class CareersSettings(BaseModel):
    """FS3: look up each new funded startup's careers board and mark the story with roles that fit the profile."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True  # needs profile.yaml; without one, nothing is looked up
    ats: list[AtsName] = [
        "greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters", "personio", "gem",
        "keka", "zoho", "breezy", "teamtailor", "rippling"]  # tried in this order
    recheck_days: int = Field(7, ge=1)  # a found / not-found result is reused this long (state: company_boards)
    max_companies_per_run: int = Field(15, ge=1)  # stories beyond this are sent without a mark
    min_name_length: int = Field(3, ge=1)  # shorter startup names ("M") are never looked up: too ambiguous
    show_not_found: bool = True  # "careers page not found" line; false = say nothing
    max_titles: int = Field(3, ge=1)  # job titles listed per story; the rest as "+N more"
    all_slugs_ats: list[AtsName] = [
        "greenhouse", "ashby"]  # these job systems are tried with every slug guess ...
    other_ats_slugs: int = Field(2, ge=1)  # ... the others only with the first N guesses (fewer requests per company)
    not_found_recheck_days: int = Field(30, ge=1)  # a company with no board found is tried again after this many days
    discover_per_run: int = Field(20, ge=0)  # queued companies (board_queue) looked up per run; 0 = no discovery
    discover_seconds: int = Field(120, ge=0)  # stop discovering after this long in one run (Actions minutes)
    discover_workers: int = Field(4, ge=1, le=16)  # companies looked up at the same time (threads; 1 = one at a time)
    watch_boards: bool = True  # read every found board each run and send its new jobs that fit (board watch)
    watch_unverified: bool = False  # also read "unverified match" boards (may be another company's)
    watch_interval_minutes: int = Field(120, ge=0)  # read each board at most this often
    watch_cold_interval_minutes: int = Field(1440, ge=0)  # boards with no priority: at most this often; 0 = no tiers
    # per job system, e.g. {"yc": 4320}: a rate-limited site's cold boards are read less often (priority boards
    # keep watch_interval_minutes). 2026-12-18: YC answered 429 after ~68 pages at 2 a second.
    watch_cold_interval_per_ats: dict[str, int] = {}
    watch_hot_days: int = Field(30, ge=1)  # priority: a board that had a role that fits you in the last N days
    watch_new_days: int = Field(7, ge=0)  # priority: its company was in a funding story in the last N days
    watch_max_boards: int = Field(300, ge=0)  # boards read per run, least recently read first
    watch_seconds: int = Field(120, ge=0)  # stop reading boards after this long in one run (Actions minutes)
    watch_workers: int = Field(4, ge=1, le=32)  # job systems read at the same time (one thread each; 1 = one board at a time;
    # 2026-12-22: max 8 -> 32: with 14 job systems + extra threads, a cap below the chain count starves the small systems)
    # extra threads for big job systems, e.g. {"ashby": 3}: they share that host's gap (http.host_gaps), so this only
    # helps when the gap there is short; a 429 stops that job system for the run either way
    watch_threads_per_ats: dict[str, int] = {}
    portfolio_pages_per_run: int = Field(40, ge=0)  # VC portfolio pages read per run; 0 = off
    portfolio_seconds: int = Field(90, ge=0)  # stop reading portfolio pages after this long in one run


class EnrichSettings(BaseModel):
    """Company enrichment (E1): website, emails found on the company's own pages, LinkedIn search links."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True  # needs profile.yaml, like the careers marks
    jobs: bool = True  # also under each new job (once per company): website, emails, founders, LinkedIn links
    per_run: int = Field(10, ge=0)  # companies looked up per run (cached ones are free)
    seconds: int = Field(60, ge=0)  # stop looking up after this long in one run (Actions minutes)
    recheck_days: int = Field(30, ge=1)  # a company's result is reused this long (state: company_info)
    tlds: list[str] = []  # OPT-IN, unreliable: <name>.<tld> guesses (matched other companies in testing)
    paths: list[str] = ["/contact", "/about", "/team", "/careers"]  # pages read besides the homepage
    max_emails: int = Field(2, ge=0)  # emails shown per company, best first (founders@, careers@, hello@ ...)
    max_people: int = Field(3, ge=0)  # founders / leaders named in the article or on the site; 0 = off
    github: bool = True  # E3: the company's GitHub ORG profile (contact email, blog = website), with evidence only
    github_calls: int = Field(2, ge=0)  # GitHub API calls per company at most
    github_token_env: str = "GITHUB_TOKEN"  # env var with a token (Actions: github.token); none = 60 calls/hour
    guess_emails: bool = True  # E4: a "⚠️ guessed, not verified" address per person (domain must have MX records)
    show_linkedin: bool = True  # search links the user clicks; LinkedIn and Google are never fetched by Anvesh
    # label -> words searched with the company name in quotes. LinkedIn's own people search ignored the company and
    # returned founders near the user (2026-12-03), so people_search "google" (default) searches
    # site:linkedin.com/in "<company>" <words>: only profiles naming the company. "linkedin" = the old people search.
    linkedin: dict[str, str] = {"founder": '(founder OR "co-founder" OR CEO)',
                                "hiring": '(recruiter OR "talent acquisition" OR "head of people")',
                                "tech": '(CTO OR "head of engineering" OR "engineering manager")'}
    people_search: Literal["google", "linkedin"] = "google"


DEFAULT_INFRA_WORDS = [
    "devops", "sre", "site reliability", "infrastructure", "infra", "platform engineering", "cloud", "kubernetes",
    "k8s", "containers", "observability", "monitoring", "developer tools", "devtools", "developer platform",
    "open source", "gpu", "inference", "ai infrastructure", "compute", "data center", "serverless", "databases",
    "database", "ci/cd", "deployment", "security", "devsecops", "networking", "storage", "edge",
]


class PicksSettings(BaseModel):
    """Founder picks (2026-12-22): once a day, the startups most worth a direct message to a founder (picks.py)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False  # off by default: turn on after a preview (dry-run prints the picks)
    count: int = Field(5, ge=1, le=15)
    window_days: int = Field(14, ge=1, le=60)  # companies in a funding story / new on a list in this many days
    after_utc_hour: int = Field(4, ge=0, le=23)  # first run at or after this UTC hour sends them (4 = 09:47 IST run)
    repeat_days: int = Field(30, ge=1)  # a picked company is not picked again for this long
    fit_days: int = Field(30, ge=1)  # "a role that fits you lately" = a fit stamp this recent
    small_team: int = Field(50, ge=1)
    max_eng: int = Field(30, ge=1)  # more open engineering roles than this = a big company: founders won't answer
    max_team: int = Field(200, ge=1)  # same for a stated team size
    min_score: int = Field(4, ge=0)
    infra_words: list[str] = Field(default_factory=lambda: list(DEFAULT_INFRA_WORDS))
    header: str = "Founder picks today: {count} startups worth a direct message"

    @model_validator(mode="after")
    def check_header(self) -> "PicksSettings":
        try:
            self.header.format(count=1)
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"picks.header: only {{count}} can be used ({exc})") from exc
        return self


class Settings(BaseModel):
    """settings.yaml: how Anvesh behaves. Every field has a default, so the file is optional."""

    model_config = ConfigDict(extra="forbid")

    http: HttpSettings = Field(default_factory=HttpSettings)
    state: StateSettings = Field(default_factory=StateSettings)
    google_news: GoogleNewsSettings = Field(default_factory=GoogleNewsSettings)
    digest: DigestSettings = Field(default_factory=DigestSettings)
    careers: CareersSettings = Field(default_factory=CareersSettings)
    enrich: EnrichSettings = Field(default_factory=EnrichSettings)
    picks: PicksSettings = Field(default_factory=PicksSettings)


# Default funding patterns. Case-insensitive Python regexes, matched against the title.
DEFAULT_INCLUDE = [
    r"\b(raises?|raised|raising)\b",
    r"\b(secures?|secured|bags?|bagged|lands?|landed|nets?|netted|picks up|snags?)\b.*\b(funding|round|investment|seed|series)\b",
    r"\b(pre-?seed|seed|series [a-f]|pre-series [a-f])\b.*\b(round|funding)\b",
    r"\bfunding round\b",
    r"\b(led by|co-led by)\b",
]
DEFAULT_EXCLUDE = [
    r"\bipos?\b|\bdrhp\b|\blisting\b|\bgoes public\b",
    r"\bacqui(re|res|red|ring|sition|sitions)\b|\bbuys\b|\bmerger\b|\bmerges\b",
    r"\bstake (sale|sells?)\b|\bsells? (a |its )?stake\b|\bblock deals?\b|\bsecondary (sale|transaction)\b",
    r"\blay(s|ing)? off\b|\blayoffs?\b|\bjob cuts?\b|\bshuts? down\b",
    r"\b(closes?|closed|launch(es|ed)?|announces?|unveils?)\b.*\bfund\b",
    r"\bfund (i|ii|iii|iv|v|vi)\b|\bvc fund\b|\bcorpus\b",
    # an investor raising money to invest, not a startup (2026-12-04: "T. Rowe Price raises $880M for late-stage
    # startups", "Balderton in talks to raise $1.5B across two funds")
    r"\b(across|two|three|four|new|multiple|several|its|separate) funds\b",
    r"\bfor (its |a |the |their )?([a-z0-9-]+ ){0,2}fund\b",  # "raises $400M for its ninth fund"; not "from growth fund X"
    r"\brais(e|es|ed|ing) \$?[\d.,]+ ?(m|mn|million|b|bn|billion|cr|crore)? ?((?!(to|from|by|with|led|via)\b)[a-z-]+ ){0,2}funds?\b",  # "raises $200M fund"; not "to fund"
    r"\brais(e|es|ed|ing)\b.*\b(for|to (back|invest in|fund)) ([a-z-]+ ){0,2}(startups|founders|companies)\b",
    r"\b(govt|government) (seed )?(grant|funding)\b|\bgrants?\b",
    r"\b(this|last) week\b|\bweekly\b|\bround-?ups?\b|\b(funding|deal|weekly) wrap\b|\bfunding galore\b|\bstartups (raised|raise)\b",
    r"\brais(e|es|ed|ing) ([a-z]+ )?(fears?|concerns?|questions?|eyebrows|alarms?|doubts?|worries|hopes?|red flags?|objections?|awareness|prices?|rates?|tariffs?|taxes|the bar|the stakes|stakes|voices?|welfare|incomes?|wages|salaries|productivity|output|yields?|efficiency|standards|costs?|demand|issues?)\b",  # "raise fears", not money
]


# Default sector patterns (case-insensitive regex, matched against every headline of a story).
DEFAULT_TECH = [
    r"\bai\b|\bai-(powered|native|first|driven|based)\b|\bartificial intelligence\b|\bmachine learning\b|\bllms?\b|\bgenai\b|\bagents?\b|\bagentic\b",
    r"\bsaas\b|\bsoftware\b|\bplatform\b|\bapps?\b|\bcloud\b|\bdata\b|\banalytics\b|\bapis?\b|\bdevelopers?\b|\bdevops\b|\binfrastructure\b|\bopen[- ]source\b",
    r"\bcyber|\bsecurity\b|\bfintech\b|\bhealthtech\b|\bedtech\b|\binsurtech\b|\bproptech\b|\bagritech\b|\bagtech\b|\bdeeptech\b|\bclimate ?tech\b|\bdefen[cs]e tech\b|\btech\b|\btechnology\b",
    r"\brobot(s|ic|ics)?\b|\bautomat(e|es|ed|ion|ing)\b|\bautonomous\b|\bdrones?\b|\bsatellites?\b|\bspace ?tech\b|\baerospace\b|\bjet engines?\b|\bsemiconductors?\b|\bchips?\b|\bquantum\b",
    r"\bblockchain\b|\bcrypto\b|\bweb3\b|\bdigital\b|\bonline\b|\bmarketplace\b|\bmobility\b|\bev\b|\belectric vehicles?\b|\bbatter(y|ies)\b|\bnuclear\b|\breactor\b|\bbookkeeping\b|\bcompliance\b|\bverification\b|\bsourcing\b",
]
DEFAULT_NON_TECH = [
    r"\bpet (food|care|products?)\b|\bfood\b|\bsnacks?\b|\bbeverages?\b|\bdrinks?\b|\bprotein\b|\bcoffee\b|\btea\b|\bwine\b|\bbeer\b|\bspirits\b|\bliquor\b|\brestaurants?\b|\bcafes?\b|\bbakery\b|\bcloud kitchens?\b",
    r"\bapparel\b|\bfashion\b|\bclothing\b|\bfootwear\b|\bjewel(le)?ry\b|\bhandbags?\b|\bcosmetics?\b|\bskincare\b|\bbeauty\b|\bhaircare\b|\bpersonal care\b|\bperiod products?\b|\bmenstrual\b",
    r"\bfurniture\b|\bhome decor\b|\bd2c\b|\bdtc\b|\bconsumer brands?\b|\breal estate\b|\bhotels?\b|\bhospitality\b",
]


def _check_patterns(kind: str, patterns: list[str]) -> None:
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ValueError(f"{kind} pattern {pattern!r} is not a valid regex: {exc}") from exc


class WindowSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hours: int = Field(24, ge=1)  # keep signals published this recently (plus the source's lag_hours)
    undated: Literal["keep", "drop"] = "keep"  # keep = treat as published when first seen


class JobsWindow(BaseModel):
    """Jobs are fresh only: posted in the last `hours` (plus the source's lag_hours). A job with no
    posted date counts from when Anvesh first saw it (seen_jobs), so an undated job is alerted once,
    then dropped as stale."""

    model_config = ConfigDict(extra="forbid")

    hours: int = Field(24, ge=1)


class FundingFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_fields: list[Literal["title", "summary"]] = ["title"]
    include: list[str] = Field(default_factory=lambda: list(DEFAULT_INCLUDE))  # any one must match
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE))  # any one drops it

    @model_validator(mode="after")
    def patterns_compile(self) -> "FundingFilter":
        if not self.match_fields:
            raise ValueError("match_fields needs at least one of: title, summary")
        for kind in ("include", "exclude"):
            _check_patterns(kind, getattr(self, kind))
        return self


class SectorFilter(BaseModel):
    """Keep tech startups only. tech wins over non_tech; a story matching neither is 'unknown'."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    match_fields: list[Literal["title", "summary"]] = ["title", "summary"]
    tech: list[str] = Field(default_factory=lambda: list(DEFAULT_TECH))
    non_tech: list[str] = Field(default_factory=lambda: list(DEFAULT_NON_TECH))
    unknown: Literal["keep", "drop"] = "keep"  # headline says nothing about what the startup does

    @model_validator(mode="after")
    def patterns_compile(self) -> "SectorFilter":
        if not self.match_fields:
            raise ValueError("match_fields needs at least one of: title, summary")
        _check_patterns("tech", self.tech)
        _check_patterns("non_tech", self.non_tech)
        return self


# Words that say nothing about WHICH startup a headline is about. Two headlines only count as
# the same story if they share a word that is not in this list (usually the company name).
DEFAULT_IGNORE_WORDS = """
a an the and or of in on for to with by from at as its it is into via new this that
raises raise raised raising secures secure secured bags bag bagged lands landed nets picks up
snags backs backed funding fund round rounds seed pre-seed pre series follow-on fresh capital
investment investors led co-led startup startups based founder founders co-founder ceo calls
million mn bn billion crore cr lakh rs usd inr eur
ai tech platform company firm develop expand scale help build labs lab health robotics systems
solutions software technologies technology ventures global india indian
""".split()


class DedupeSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Same story if this share of their name words overlap (0..1), even with no amount in the title
    title_similarity: float = Field(0.6, gt=0, le=1)
    # Same story if they share one name word AND the same amount in the same currency
    match_on_amount: bool = True
    # Same story if both headlines name the same startup and their amounts do not disagree (2026-12-04, Pangram)
    match_on_company: bool = True
    ignore_words: list[str] = Field(default_factory=lambda: list(DEFAULT_IGNORE_WORDS))


class WatchEntry(BaseModel):
    """One accelerator or investor to look for in funding stories."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)  # shown in the digest: "· Antler"
    words: list[str] = Field(min_length=1)  # plain words or phrases, matched as whole words, any case
    boost: bool = True  # true = stories naming it go first in their region (accelerators); false = tag only


def _w(name: str, *words: str, boost: bool = True) -> WatchEntry:
    return WatchEntry(name=name, words=list(words), boost=boost)


DEFAULT_WATCHLIST = [
    # accelerators: their startups are the earliest, smallest teams -> boosted
    _w("Y Combinator", "y combinator", "ycombinator", "yc"),
    _w("Techstars", "techstars"),
    _w("Antler", "antler"),
    _w("Entrepreneur First", "entrepreneur first"),
    _w("500 Global", "500 global", "500 startups"),
    _w("Seedcamp", "seedcamp"),
    _w("South Park Commons", "south park commons"),
    _w("a16z speedrun", "speedrun"),
    _w("Plug and Play", "plug and play"),
    _w("SOSV", "sosv"),
    _w("Alchemist", "alchemist accelerator"),
    _w("Peak XV Surge", "peak xv surge", "surge by peak xv", "sequoia surge"),
    _w("Accel Atoms", "accel atoms"),
    _w("100X.VC", "100x.vc", "100xvc", "100x vc"),
    _w("100Unicorns", "100unicorns", "100 unicorns"),
    _w("Google for Startups", "google for startups"),
    _w("Venture Catalysts", "venture catalysts"),
    _w("Indian Angel Network", "indian angel network"),
    # more accelerators (maintainer's list, 2026-12-03)
    _w("AngelPad", "angelpad"),
    _w("SparkLabs", "sparklabs"),
    _w("MassChallenge", "masschallenge"),
    _w("Startupbootcamp", "startupbootcamp"),
    _w("Startup Wise Guys", "startup wise guys"),
    _w("Venturelab", "venturelab"),
    _w("StartupYard", "startupyard"),
    _w("SpinLab", "spinlab"),
    _w("NAVER D2SF", "d2sf", "naver d2 startup factory"),
    _w("Skystar Capital", "skystar capital"),
    _w("Startmate", "startmate"),
    _w("Zeroth", "zeroth.ai", "zeroth ai"),
    _w("AppWorks", "appworks"),
    _w("Start-Up Chile", "start-up chile", "startup chile"),
    _w("Flat6Labs", "flat6labs"),
    _w("ACE Ventures", "ace ventures"),
    _w("AlphaCode", "alphacode"),
    _w("FounderFuel", "founderfuel"),
    _w("NXTP", "nxtp ventures", "nxtp labs", "nxtp"),
    # investors: tagged, not boosted
    _w("a16z", "a16z", "andreessen horowitz", boost=False),
    _w("Sequoia", "sequoia", boost=False),
    _w("Peak XV", "peak xv", boost=False),
    _w("Accel", "accel", boost=False),
    _w("Lightspeed", "lightspeed", boost=False),
    _w("Elevation", "elevation capital", boost=False),
    _w("Blume", "blume ventures", "blume", boost=False),
    _w("Z47", "z47", "matrix partners india", boost=False),
    _w("Nexus", "nexus venture partners", "nexus vp", boost=False),
    _w("General Catalyst", "general catalyst", boost=False),
    _w("Founders Fund", "founders fund", boost=False),
    _w("Index Ventures", "index ventures", boost=False),
    _w("Khosla", "khosla ventures", boost=False),
    _w("Greylock", "greylock", boost=False),
]


class Watchlist(BaseModel):
    """Accelerators and investors named in a funding story are shown after its headline."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    match_fields: list[Literal["title", "summary"]] = ["title", "summary"]
    entries: list[WatchEntry] = Field(default_factory=lambda: list(DEFAULT_WATCHLIST))  # your list replaces this


class RoundupSettings(BaseModel):
    """Weekly funding roundups: one story per startup in the article's deal table (anvesh/roundups.py)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    # regexes on the headline; a matching kept funding story is opened and its tables read
    title_patterns: list[str] = [r"raised .{0,40}\bthis week\b", r"weekly funding (roundup|report|rundown)",
                                 r"funding (roundup|galore)"]
    hosts: list[str] = ["inc42.com"]  # only sites whose robots.txt allows reading articles and that do not block bots
    max_rows: int = Field(60, ge=1)  # startups taken from one article at most

    @model_validator(mode="after")
    def patterns_compile(self) -> "RoundupSettings":
        for pattern in self.title_patterns:
            try:
                re.compile(pattern)
            except re.error as exc:
                raise ValueError(f"roundups.title_patterns: {pattern!r} is not a valid regex: {exc}") from exc
        return self


# Default `story_fit.software` patterns: words that say a startup builds software (so it may hire infra people).
DEFAULT_SOFTWARE = [
    r"\bai\b|\bai-(powered|native|first|driven|based)\b|\bartificial intelligence\b|\bmachine learning\b|\bllms?\b|\bgenai\b|\bagents?\b|\bagentic\b|\binference\b|\bgpus?\b",
    r"\bsaas\b|\bsoftware\b|\bcloud\b|\bdevops\b|\bdevelopers?\b|\bdev ?tools?\b|\bapis?\b|\bopen[- ]source\b|\binfrastructure\b|\bkubernetes\b|\bobservability\b|\bdatabases?\b",
    r"\bdata (infrastructure|platform|stack|pipelines?|engineering|centers?)\b|\banalytics\b|\bcyber|\bsecurity\b|\bfintech\b|\bpayments?\b|\bapps?\b|\bweb3\b|\bblockchain\b",
]


class StoryFitFilter(BaseModel):
    """Which new funding stories are worth a message, judged after their careers board was looked up.

    Needs profile.yaml and careers lookups (settings.yaml careers.enabled). A story with a role that fits you is
    ALWAYS sent, whatever the startup does. The rest, by these switches (all off = every story is sent, as before):
      hide_no_fit    its careers board was read and no role fits you
      hide_unnamed   the headline names no startup ("IIT Bombay startup raises ..."): nothing to look up or contact
      unknown_board  no board found, or not looked up this run: send | match (only if `software` matches) | hide
    Hidden stories are remembered like sent ones (never looked at again) and listed in dry-run; boards that were
    found stay in board watch, so a role that fits later still arrives as a job alert.
    """

    model_config = ConfigDict(extra="forbid")

    hide_no_fit: bool = False
    hide_unnamed: bool = False
    unknown_board: Literal["send", "match", "hide"] = "send"
    match_fields: list[Literal["title", "summary"]] = ["title", "summary"]
    software: list[str] = Field(default_factory=lambda: list(DEFAULT_SOFTWARE))

    @model_validator(mode="after")
    def patterns_compile(self) -> "StoryFitFilter":
        if not self.match_fields:
            raise ValueError("match_fields needs at least one of: title, summary")
        _check_patterns("software", self.software)
        return self

    @property
    def active(self) -> bool:
        return self.hide_no_fit or self.hide_unnamed or self.unknown_board != "send"


class FiltersConfig(BaseModel):
    """filters.yaml: what counts as a match. Every field has a default, so the file is optional."""

    model_config = ConfigDict(extra="forbid")

    window: WindowSettings = Field(default_factory=WindowSettings)
    funding: FundingFilter = Field(default_factory=FundingFilter)
    dedupe: DedupeSettings = Field(default_factory=DedupeSettings)
    sector: SectorFilter = Field(default_factory=SectorFilter)
    story_fit: StoryFitFilter = Field(default_factory=StoryFitFilter)
    jobs: JobsWindow = Field(default_factory=JobsWindow)
    watchlist: Watchlist = Field(default_factory=Watchlist)
    roundups: RoundupSettings = Field(default_factory=RoundupSettings)


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigError(f"{path} not found")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path.name} is not valid YAML: {exc}") from exc
    if data is None:  # empty file, or only comments
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must be a mapping at the top level")
    return data


def _format_errors(file_name: str, exc: ValidationError) -> str:
    lines = [f"{file_name} has {exc.error_count()} problem(s):"]
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        lines.append(f"  {location}: {error['msg']}")
    return "\n".join(lines)


def load_sources(config_dir: str | Path) -> SourcesConfig:
    path = Path(config_dir) / "sources.yaml"
    try:
        return SourcesConfig.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError(_format_errors(path.name, exc)) from exc


def load_settings(config_dir: str | Path) -> Settings:
    """Read settings.yaml if it exists. A missing file means "use every default"."""
    path = Path(config_dir) / "settings.yaml"
    if not path.exists():
        return Settings()
    try:
        return Settings.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError(_format_errors(path.name, exc)) from exc


def load_filters(config_dir: str | Path) -> FiltersConfig:
    """Read filters.yaml if it exists. A missing file means "use every default"."""
    path = Path(config_dir) / "filters.yaml"
    if not path.exists():
        return FiltersConfig()
    try:
        return FiltersConfig.model_validate(_read_yaml(path))
    except ValidationError as exc:
        raise ConfigError(_format_errors(path.name, exc)) from exc
