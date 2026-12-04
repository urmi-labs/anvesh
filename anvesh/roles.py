"""Built-in role families: which job titles belong to which kind of role.

Users pick families in profile.yaml (roles: [devops, sre]); they never write title words or regex.
The catalogue is maintained here, by the project. Words are plain: "full stack" also matches
"Full-Stack", "fullstack" and "full/stack", and a final "s" is allowed ("Engineers").
"""

import difflib
import re

# family -> title words. A title can match several families ("Data Platform Engineer": data + platform);
# the title filter decides what that means. Generic software titles live in backend.
FAMILIES: dict[str, list[str]] = {
    "devops": [
        "devops", "dev ops", "devsecops", "release engineer", "build engineer", "build and release",
        "ci cd", "infrastructure", "infra",
        "system administrator", "sysadmin", "linux administrator", "linux engineer",  # not "systems administrator":
        # that is usually a business-apps admin ("Salesforce Business Systems Administrator")
    ],
    "sre": ["sre", "site reliability", "reliability engineer", "production engineer", "observability engineer"],
    "platform": [
        "platform engineer", "platform engineering", "developer productivity", "developer experience", "devex",
        "kubernetes engineer", "k8s engineer",
    ],
    "cloud": [
        "cloud engineer", "cloud architect", "cloud infrastructure", "cloud operations", "cloudops",
        "cloud administrator", "cloud developer", "aws engineer", "azure engineer", "gcp engineer",
    ],
    "security": [
        "security", "appsec", "infosec", "cybersecurity", "cyber security", "soc analyst",
        "penetration tester", "pentester",
    ],
    "backend": [
        "backend", "back end", "server side", "api engineer", "api developer", "software engineer",
        "software developer", "sde", "swe", "programmer", "java developer", "python developer",
        "golang developer", "go developer", "node developer", "nodejs developer", "ruby developer",
        "php developer", "dotnet developer", "net developer",
    ],
    "frontend": [
        "frontend", "front end", "ui engineer", "ui developer", "react developer", "react engineer",
        "angular developer", "vue developer", "web developer",
    ],
    "fullstack": ["full stack", "mern", "mean stack"],
    "mobile": ["mobile", "android", "ios", "flutter", "react native", "kotlin developer", "swift developer"],
    "data": [
        "data engineer", "data platform", "data analyst", "data scientist", "data architect", "analytics engineer",
        "business intelligence", "bi developer", "bi analyst", "etl", "big data", "database administrator",
        "dba", "data warehouse",
    ],
    "ml": [
        "machine learning", "ml engineer", "ai engineer", "ai ml", "deep learning", "computer vision", "nlp",
        "llm engineer", "applied scientist", "research scientist", "ai researcher",
    ],
    "mlops": ["mlops", "ml ops", "llmops", "ml platform", "ml infrastructure", "ai infrastructure", "ai infra"],
    "qa": [
        "qa", "quality assurance", "test engineer", "tester", "sdet", "test automation", "quality engineer",
    ],
    "design": ["designer", "ux", "ui ux", "product design", "graphic design"],
    "product": [
        "product manager", "product owner", "product management", "apm", "associate product manager",
        "product lead", "product analyst",
    ],
    "sales": [
        "sales", "account executive", "account manager", "business development", "bdr", "sdr", "presales",
    ],
    "support": [
        "support", "customer success", "helpdesk", "help desk", "service desk", "customer experience",
    ],
}

# Business products whose admins/developers are called "platform" or "cloud" engineers ("Veeva Platform Engineer",
# "Salesforce Marketing Cloud Engineer"): product work, not infrastructure. Not plain "oracle" (Oracle Cloud
# Infrastructure is infra) or "adobe"/"dynamics" (too broad).
PRODUCT_PLATFORMS = [
    "veeva", "salesforce", "sfdc", "servicenow", "sap", "workday", "pega", "pegasystems", "oracle ebs",
    "oracle fusion", "d365", "dynamics 365", "guidewire", "sitecore", "adobe experience", "aem", "hubspot", "appian", "mulesoft", "sharepoint",
    "power platform", "outsystems", "mendix", "marketing cloud", "commerce cloud", "netsuite", "zoho", "duck creek",
]

# "<X> Platform Engineer" titles that are data, integration, identity, IT or ML work, not infrastructure
# (2026-12-04 review: Data Visualization / Data / Integration / IAM / Client (ChromeOS) / NLP-AI Platform Engineer).
NOT_INFRA_PLATFORMS = [
    "data", "visualization", "visualisation", "bi", "analytics", "integration", "integrations", "iam", "identity",
    "client", "chromeos", "endpoint", "desktop", "it systems", "nlp",
]

# A family word that means something else when one of these words is also in the title. The match is ignored
# (the title may still match another word of the family). Maintained by the project, like FAMILIES.
VETOES: dict[str, list[str]] = {
    # SRE at Meta, but also factory / test / media work: "M&S Test Case Development and Production Engineer/Analyst"
    "production engineer": [
        "analyst", "test", "testing", "test case", "m&s", "manufacturing", "mechanical", "process", "plant",
        "quality", "chemical", "assembly", "video", "media", "broadcast", "audio", "film", "content",
    ],
    "infrastructure": [
        "civil", "construction", "structural", "highway", "road", "rail", "railway", "water", "utilities",
        "electrical", "transport", "bridge", "sales", "finance", "investment",
    ],
    "infra": ["civil", "construction", "sales"],
    # a software build engineer, not an aircraft / vehicle / site build ("Airframe Build Engineer", Astro Mechanica)
    "build engineer": [
        "airframe", "aircraft", "aerospace", "vehicle", "automotive", "mechanical", "hardware", "construction",
        "site", "prototype", "assembly", "manufacturing", "composite",
    ],
    "platform engineer": PRODUCT_PLATFORMS + NOT_INFRA_PLATFORMS,
    "platform engineering": PRODUCT_PLATFORMS + NOT_INFRA_PLATFORMS,
    # "Process Manager - Monitoring and Event Management (DevOps/SRE)": ITIL process management, not engineering
    "devops": ["process manager"],
    "dev ops": ["process manager"],  # "dev ops" also matches "DevOps" (separators are optional)
    "sre": ["process manager"],
    "cloud engineer": PRODUCT_PLATFORMS,
    "cloud developer": PRODUCT_PLATFORMS,
    "cloud architect": PRODUCT_PLATFORMS,
    "cloud administrator": PRODUCT_PLATFORMS,
}

# Common ways people write a family name. Used only for "did you mean ...?", never silently applied.
ALIASES: dict[str, str] = {
    "site reliability": "sre", "site reliability engineering": "sre", "full stack": "fullstack",
    "full-stack": "fullstack", "front end": "frontend", "front-end": "frontend", "back end": "backend",
    "back-end": "backend", "machine learning": "ml", "ai": "ml", "ai/ml": "ml", "infra": "devops",
    "infrastructure": "devops", "devsecops": "devops", "android": "mobile", "ios": "mobile",
    "ux": "design", "ui/ux": "design", "testing": "qa", "data science": "data", "aws": "cloud",
    "kubernetes": "platform", "pm": "product", "customer support": "support",
}


def word_pattern(word: str) -> str:
    """A plain word or phrase -> a safe regex: case-insensitive, whole words, flexible separators."""
    parts = [re.escape(part) for part in re.split(r"[\s\-_/.]+", word.strip().lower()) if part]
    if not parts:
        raise ValueError("empty word")
    return r"(?<![a-z0-9])" + r"[\s\-_/.]*".join(parts) + r"s?(?![a-z0-9])"


def compile_words(words: list[str]) -> re.Pattern | None:
    """One compiled pattern matching any of the words, or None for an empty list."""
    if not words:
        return None
    return re.compile("|".join(f"(?:{word_pattern(w)})" for w in words), re.IGNORECASE)


_FAMILY_PATTERNS = {family: [(w, re.compile(word_pattern(w), re.IGNORECASE)) for w in words] for family, words in FAMILIES.items()}
_VETO_PATTERNS = {word: compile_words(vetoes) for word, vetoes in VETOES.items()}


def veto_in(word: str, title: str) -> str:
    """The word in the title that cancels family word `word` ("analyst" for "production engineer"), or ''."""
    pattern = _VETO_PATTERNS.get(word)
    hit = pattern.search(title) if pattern else None
    return hit.group(0) if hit else ""


def families_in(title: str) -> dict[str, str]:
    """Every family the title belongs to -> the first word that matched (and was not vetoed). {} = no family."""
    found: dict[str, str] = {}
    for family, patterns in _FAMILY_PATTERNS.items():
        for word, pattern in patterns:
            if pattern.search(title) and not veto_in(word, title):
                found[family] = word
                break
    return found


def vetoed_in(title: str) -> list[tuple[str, str]]:
    """(family word, veto word) for every family word in the title that a veto cancelled: for `anvesh explain`."""
    out = []
    for patterns in _FAMILY_PATTERNS.values():
        for word, pattern in patterns:
            if pattern.search(title) and (veto := veto_in(word, title)):
                out.append((word, veto))
    return out


def suggest(name: str) -> str | None:
    """The family someone probably meant, or None."""
    name = " ".join(name.lower().split())
    if name in ALIASES:
        return ALIASES[name]
    close = difflib.get_close_matches(name, list(FAMILIES), n=1, cutoff=0.6)
    return close[0] if close else None


def check_role_names(roles: list[str]) -> None:
    """Raise ValueError naming every unknown role, with a suggestion where there is one."""
    problems = []
    for role in roles:
        if role in FAMILIES:
            continue
        guess = suggest(role)
        problems.append(f"'{role}' is not a role family" + (f" (did you mean {guess}?)" if guess else ""))
    if problems:
        raise ValueError("; ".join(problems) + f". Families: {', '.join(FAMILIES)}")
