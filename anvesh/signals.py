"""Signal: one item found by a source (a news story, a launch post, a job post)."""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Signal:
    source: str  # source name from sources.yaml, e.g. "inc42"
    title: str  # headline, cleaned of HTML and extra spaces
    link: str  # URL of the story
    publisher: str  # who published it, e.g. "Inc42 Media"
    published: str | None  # UTC ISO time (state.to_iso), None if the feed gave no date
    region: str  # what the source covers (IN, US, EU, GLOBAL, REMOTE ...)
    summary: str = ""  # plain-text description from the feed, may be empty
    kind: str = "funding"  # funding | job | launch, from the source's `kind` in sources.yaml
    company: str = ""  # job sources name the company directly; empty for news
    location: str = ""  # job sources: where the job is, as the source wrote it ("Europe", "Berlin, Germany")
    remote: bool | None = None  # job sources that say so explicitly (arbeitnow); None = not stated
    slug: str = ""  # the company's own short name at the source (yc-oss slug "trigger-dev"); helps find its careers board
    website: str = ""  # the company's website (yc-oss website); its domain is tried as a careers-board slug
    team_size: int | None = None  # people at the company, when the source says (yc-oss team_size)
    timezones: tuple[float, ...] = ()  # UTC offsets the job hires in (Himalayas timezoneRestrictions); () = not stated
    salary: str = ""  # pay as the job board states it ("$150K – $200K", "USD 90,000–120,000 per year"); never converted
    queue_only: bool = False  # failed the source's story_where: the company goes to careers discovery, never a story

    def to_dict(self) -> dict:
        return asdict(self)
