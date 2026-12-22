# Anvesh — project guide for Claude Code

Free, open-source radar for newly funded tech startups and the roles they hire for, with Telegram alerts.
Runs on GitHub Actions free tier. No paid APIs.

## Two repos
- This repo (public, urmi-labs/anvesh): code, tests, example configs. Never put personal data here.
- Private data repo (../anvesh-data): real sources.yaml, profile.yaml (later), secrets, the scheduled
  workflow (.github/workflows/radar.yml), the `state` branch, and the design docs in docs/.
  It installs this package with `pip install git+https://github.com/urmi-labs/anvesh@main`.
- Design spec: ../anvesh-data/docs/anvesh-job-board.pdf (main design) and Source_catalogue.pdf.
  Read them before planning a new phase. Deviations already agreed are listed below.

## Rules
- Nothing user-specific is hardcoded. Roles, locations, seniority, thresholds, scores, sources, limits,
  wording and retention live in YAML config with sensible defaults. Only fixed external facts
  (e.g. Telegram's 4096-char limit) stay in code. Every config gets a documented `config/*.example.yaml`
  and a test that the example is valid.
- Every module gets tests that run offline (httpx.MockTransport, tmp_path, fake clocks). `pytest -q` must pass before commit.
- All network access goes through anvesh/http.py (per-host rate limit, retries, ETag cache, User-Agent).
- Never fake a browser User-Agent or bypass bot protection. If a feed 403s, use a google_news `site:` query or disable it.
- Times are UTC ISO strings via state.to_iso / from_iso.
- Secrets only from environment variables; never print or log tokens or URLs containing them.
- `dry-run` never sends to Telegram and never writes state.

## How to work with me (the maintainer)
- I build this in ~30-minute sessions. Work one small step at a time and stop at a checkpoint
  (tests pass / command output looks right) before moving on.
- Explain briefly what each new piece of code does and why, so I understand and can extend it.
- Ask before committing or pushing. Commit messages: short, imperative, describe the change.
- Prefer exact commands and complete files over partial snippets when showing me something.
- At the end of each session, update the Status and Next sections of this file.

## Agreed deviations from the design doc
- Python package is `anvesh` (CLI `anvesh ...`), not `radar`.
- sources.yaml is one flat list of sources with an `adapter` field (rss | json_api | google_news), not per-type sections.
- Action versions: actions/checkout@v7, actions/setup-python@v7.
- finsmes, devops_com and eu_startups read via Google News (direct feeds 403; eu_startups only from
  GitHub Actions IPs, so always test a new direct feed with a workflow run, not just from home). SEC Form D disabled until Phase 4 (403 with our User-Agent). tech_eu also via Google News (403 from Actions).
- Added sources: hn_jobs, hn_launches.
- Trigger: runs are started by cron-job.org calling the workflow_dispatch API (see Session 15b), not by
  GitHub's `schedule` (it skipped slots). GitHub Actions still runs everything; only the alarm clock changed.
  Keep `schedule` in radar.yml as a harmless second trigger. Change run times on cron-job.org, not in radar.yml.

## Agreed product design (2026-11-28, decided with the maintainer; overrides the design doc where different)
Profile (profile.yaml, filled by `anvesh init`, editable later):
- Users answer questions, never write regex. Required: roles (built-in role FAMILIES: devops, sre, platform,
  cloud, security, backend, frontend, fullstack, mobile, data, ml, mlops, qa, design, product, sales, support),
  experience_years, based_in (country), locations (countries and/or "remote"), visa (bool).
  Optional (`init --detailed`, Enter skips): stack (tools), work_mode, company_stage, avoid_industries,
  avoid_companies, min_salary. Optional `advanced:` keep/exclude words for power users (e.g. mlops keep).
- Role families: a title matching a family the user did NOT pick is dropped (no exclude list to write).
  Seniority derives from experience_years (1 -> drop Senior/Staff/Lead/Principal/II/III and >2 years asked).
- `anvesh explain "<title>"` says why a title is kept or dropped. Typos: "did you mean devops?".
anvesh init (terminal, no LLM): 5 essentials (roles, experience, country, where to work, visa), then optional
  details (stack, work mode, company stage, industries/companies to avoid, salary), then Telegram setup
  (hidden token input, find chat id, test message, `gh secret set`, commit+push profile). Each answer echoes
  its effect (✓ ...). Re-run uses current answers as defaults; `anvesh profile` / `anvesh profile set k v`.
  Later options: Telegram interview with buttons (needs the Worker), free-text via user's own free LLM key.
Salary: min_salary is a LIST of {currency, amount, period(year|month)}; user picks the currency, no FX
  conversion, no margins. Compare only jobs in a currency the user set (top of the job's range, same period;
  month x12, hour x2080). Other currency -> pass, show salary as stated "(no USD minimum set)". Not stated ->
  pass, "Salary: not stated". init offers a minimum for a new currency when a country is added.
Location: countries + "remote" only, NO cities. Remote jobs restricted elsewhere ("Remote (US only)",
  "must reside in EU") are dropped for users based elsewhere; worldwide/APAC/own-country remote passes;
  unclear location passes and is shown as written. Abroad onsite only if visa allows and the job sponsors.
Company enrichment (after jobs reach Telegram): per funded startup show name, what it does, website, careers
  page + open roles (ATS detection, matches marked), and 2-3 people (founder, hiring/talent lead, technical)
  each with title, email + label, LinkedIn button. "Find before guess": company site team/about/contact,
  company GitHub commit emails, the article, personal site/HN/X; then pattern guess (learn the pattern from
  any found email; check the domain has MX). LinkedIn = search link by default (never scrape LinkedIn);
  exact profile URL only via a search API free quota if one exists at build time. Optional user-provided
  key for a paid provider (e.g. Hunter) / free verifier quota, off by default.
HARD RULE, emails: every email is shown with how it was found and is never presented as more than it is:
  "found on <exact page>" | "verified by <service>" (only with the user's key) | "⚠️ guessed, not verified"
  (fixed text, not configurable) | "LinkedIn only" when no email. Guessed addresses are never sent to
  automatically; Phase 3b drafts to a guessed address require explicit confirmation with the warning shown.
  A test fails the build if any email renders without its label. README states Anvesh has no contact
  database. (Antijob shows "Checked" emails from paid data; we cannot match that for free and must not pretend.)
Open-source onboarding (launch phase, after the maintainer has used it a while; agreed 2026-11-28). Goal: a
  new user only needs to understand "Anvesh checks for new startups a few times a day and messages you".
  - Template repo (anvesh-template: workflow, example configs, state branch ready) -> "Use this template".
  - `anvesh init` does all setup: profile questions, Telegram (hidden token, chat id, test message), GitHub
    secrets via gh, commit+push. Users never edit YAML or run gh secret set themselves.
  - Timing: default = GitHub `schedule` (zero setup; README says plainly runs may be late or skipped and
    nothing is lost, because of the 36h look-back + seen memory). Optional "exact timing?" question: init
    creates the cron-job.org job itself via its REST API (https://api.cron-job.org, Bearer API key from the
    user's cron-job.org Settings): URL, 4 headers, body, timezone, schedule from a plain choice (4x/day or
    every 2h); then a test dispatch must return 204 and a run must start. The user pastes 2 things: the
    cron-job.org API key (used once, never saved) and a GitHub fine-grained token (only their data repo,
    Actions read+write). GitHub has no API to create tokens, so init opens the token page and lists the 3
    settings; this one step stays manual. Neither key is ever written to the repo.
  - README in plain words: one picture (alarm clock -> GitHub runs Anvesh -> Telegram), 3 setup steps,
    a "What if..." section (no message today, run failed, change roles, stop it).
  - Every error says what to do next (e.g. "Telegram rejected the token - run anvesh init and paste it again").
Freshness stays the differentiator: Antijob listed matches posted 5-47 days ago; Anvesh keeps the 24h rule
  for jobs (funding news window is 36h in the maintainer's private filters.yaml).

## Status
Phase 0 done (2026-11-27): telegram.py, state.py, http.py, config.py, check.py, CLI with run / dry-run /
check-sources / report. 28 sources, 0 failing. Private workflow runs manually and saves state.
Session 10 done (2026-11-27): settings.yaml (http timeout/retries/backoff/Retry-After cap/per-host gap,
project_url, contact; state.retention_days; google_news.language). Optional file, all defaults in
config.py Settings; CLI loads it and passes it down. 45 tests.
Session 11 done (2026-11-27): anvesh/signals.py (frozen Signal dataclass), anvesh/adapters/ (fetch()
dispatcher, base.py SourceError + clean_text, rss.py for rss and google_news via feedparser, ETag 304 -> []).
Live-checked on inc42, entrackr, finsmes. json_api adapter not built yet. 54 tests.
Session 12 done (2026-11-28): filters.yaml (optional; defaults in config.py FiltersConfig): window.hours 24
+ source.lag_hours, window.undated keep|drop (keep = counts as published when first seen; dedupe stops
repeats), funding.match_fields (title by default), include/exclude regex lists (user list replaces default;
exclude wins). anvesh/filters.py (in_window, FundingMatcher, apply_filters with drop counts by reason).
Excludes IPO/listing, M&A, stake sales/block deals, layoffs/shutdowns, VC fund closes, weekly roundups.
Live-checked on 6 sources: 0 misses, roundup false positive fixed. anvesh/pipeline.py (collect: broken
source never stops the run, missing `needs` env = skipped; run_pass; summary_line). run / dry-run now
fetch all enabled sources with the ETag cache, filter, print kept signals; run sends only a status line
to Telegram until the digest exists. Sources whose adapter is not built (json_api) are reported as skipped,
not failed. Full dry-run on private config: 468 fetched, 120 kept, but only ~35 distinct stories
(gnews_funding repeats each link per region; same raise also via finsmes/eu_startups/inc42). Non-tech raises
(pet food, beverages) pass the regex on purpose; the later classification step drops them. 90 tests.
Session 13 done (2026-11-28): anvesh/dedupe.py. Layer 1: normalise_link (lowercase host, no utm_/fbclid/
gclid/ref, no #fragment, no trailing /), repeats dropped. Layer 2: name_words = title words minus
dedupe.ignore_words (amounts and 's removed); amounts() parses $9 Mn / $9M / €9.48 million / ₹2.5 Crore /
Rs / USD / $490K / A$ into (currency, whole units). Same story = share >=1 name word AND (overlap >=
title_similarity 0.6 OR same amount+currency). Currencies never converted (converting merged M with
nextesy in testing). Story keeps the direct publisher link over news.google.com, sources, also_in().
SeenStories reads state table seen_stories (links + fingerprints); pipeline.run_pass returns Pass
(collected, filtered, stories, new, already_seen). run does NOT call remember() yet: stories are marked
seen only after the digest really delivers them. Live dry-run: 115 kept -> 32 stories, 0 wrong merges
(nextesy 3x by design). tests/fixtures/funding_titles_2026-11-28.txt pins 46 titles -> 33. 112 tests.
Session 14 done (2026-11-28): anvesh/digest.py. story_line: headline is the <a href> (HTML mode, only
& < > escaped), "· source +N". build_messages: header (settings digest.header with {new} {stories}
{fetched} {sources}; bad placeholder = config error), grouped by region in digest.region_order, packed by
visible_length() (Telegram counts visible text in UTF-16 units; hidden hrefs free), region heading repeated
on a continued message; max_stories holds the rest back; send_when_empty. deliver(): send each message
with split=False, remember its stories only after it went out; stops at first failure (none lost, none
twice). run: missing Telegram secrets = exit 1 without saving state; saves runs.delivered/held_back.
LIVE 2026-11-28 via private workflow: 31 stories in 1 Telegram message; second run 0 new / 30 seen, nothing
sent. eu_startups 403 from Actions -> google_news. 128 tests.
Session 15 (2026-11-28): Collected.ok lists sources that answered (304 counts); all_sources_failed() ->
run / dry-run exit 1 (a blind run must not look like a quiet day). Private radar.yml: schedule
"17 2,7,11,15 * * *" (07:47/12:47/16:47/20:47 IST) + workflow_dispatch with a test_alert input that fails
on purpose; existing concurrency group radar (cancel-in-progress false) stops overlapping runs on the
state branch; last step "Alert on failure" (if: failure(), plain curl, works even if install broke) sends
one Telegram line with the run URL. 130 tests.
Session 16 (2026-11-28): anvesh/sector.py, filters.yaml `sector:` (enabled, match_fields title+summary,
tech / non_tech regex lists, unknown keep|drop). Classified from ALL merged headlines (Story.signals):
tech wins over non_tech; only non_tech is dropped; unknown kept by default. Pass.sector holds kept/dropped;
dry-run lists "not tech, dropped" lines; summary shows "N stories, M not tech". Funding exclude now also
drops government grants. On the 2026-11-28 fixture: drops exactly pet food, protein water, period products;
0 tech misclassified. 144 tests.
Session 17 (2026-11-28): Source.kind funding|job|launch (default funding); Signal.kind + Signal.company.
anvesh/adapters/json_api.py: generic, driven by sources.yaml `items` (dotted path, "" = top-level list) and
`fields` (title, link or link_template, company, published, summary; published must be the POSTED date).
parse_date: ISO / RFC 2822 / epoch s or ms, naive = UTC, unreadable or >1h in the future = missing.
Enabled json_api without fields = config error. Mappings for remoteok, jobicy, arbeitnow(_uk), hn_jobs,
hn_launches; yc_hiring (needs a daily diff) and hn_whoishiring (jobs are comments) disabled. wwr_devops is
kind job. Pipeline: only kind funding goes to filters/dedupe/sector/digest; job + launch go to Pass.held,
counted in the summary ("held (no role filter yet): job=N launch=N"); dry-run prints 3 samples per held
source to check mappings. Nothing from jobs is sent yet. 165 tests.
Session 15b (2026-11-28): GitHub's schedule trigger skipped the first slots (16:47, 20:47; workflow active,
file valid), so runs are now started by cron-job.org (account Asia/Kolkata, job "Anvesh Radar", crontab
"47 7,12,16,20 * * *" (replaced in Session 19c), POST https://api.github.com/repos/Adityapradhan14/anvesh-data/actions/workflows/radar.yml/dispatches,
headers Accept application/vnd.github+json, Authorization Bearer <fine-grained PAT>, X-GitHub-Api-Version 2022-11-28,
Content-Type application/json, body {"ref":"main"}; failure email on). PAT "anvesh-cron-trigger": only
anvesh-data, Actions read+write (+ Metadata read), NO expiry (maintainer's choice; tiny scope). If it ever leaks: revoke it in GitHub settings, generate a new one and paste it into the job's
Authorization header. GitHub's own schedule stays as a second trigger; concurrency + seen memory make a
double run harmless (second one: 0 new). Test run 204, run succeeded.

Session 18a (2026-11-29): anvesh/profile.py (Profile: roles, experience_years, based_in, locations, visa +
optional stack/work_mode/company_stage/avoid_*/min_salary list/advanced keep|exclude|unmatched; load_profile ->
None if no file), config/profile.example.yaml (role-neutral). anvesh/roles.py: 17 FAMILIES of plain title
words (word_pattern: whole words, flexible separators, optional plural), families_in(title), ALIASES +
difflib "did you mean"; profile roles must be known families. anvesh/titles.py: TitleFilter.decide(title) ->
Decision(kept, gate, word, family, min_years, .reason). Order: advanced.exclude -> seniority (SENIORITY table
from experience_years: II 2y, Senior/Lead 3y, III 4y, Staff/Principal/Architect 5y, IV 6y, Director/Head
of/VP/Chief 8y; keep can NOT rescue) -> advanced.keep -> families. AGREED 2026-11-29 "your pick wins": kept if
ANY picked family matches; dropped only if all matched families are unpicked; no family -> advanced.unmatched
(drop). devops family includes bare "infrastructure"/"infra". `anvesh explain [--config DIR] "title" ...`
(exit 0 all kept / 1 any dropped / 2 no or bad profile). Pipeline: with profile.yaml, kind job -> Pass.jobs
(JobsResult kept/dropped + dropped_by_gate); launches stay held; summary "jobs: N fit your profile, dropped
gate=n"; runs table jobs_kept/jobs_dropped; dry-run prints every fitting job (max 50) + 3 dropped per gate.
Jobs still NOT sent (Session 19). No 24h/years-in-summary rules yet (18b). Maintainer's private profile:
roles [devops, sre, platform, cloud], experience 1, advanced.keep [mlops]. Live dry-run 2026-11-29: 741 jobs ->
13 fit (dropped no_role 232, other_role 145, seniority 351); all 47 infra-looking seniority drops correct.
Fixes after it: Source.company_prefix (rss: "Company: Title" split into company + title; set on wwr_devops,
else company words like "Keeper Security" were judged as the role); devops family no longer has "systems
administrator" (kept "Salesforce Business Systems Administrator"). 241 tests.

Session 18b (2026-11-29): hard rules for jobs, run after the title filter, in order years -> freshness.
anvesh/years.py years_asked(*texts) -> YearsAsked(years, phrase): "3+", "3-5", "3 to 5", "at least/minimum
(of)/min./over/more than N", word numbers, decimals rounded down; counts only with experience/exp within 6 words;
>20 ignored; smallest ask wins. TitleFilter.check_years drops (gate years_asked) if ask > experience_years +
advanced.years_slack (default 1); keep words cannot rescue. Freshness (filters.yaml jobs.hours, default 24, separate
from the funding window, + source lag_hours): posted date decides (too_old); no date -> first_seen from state
table seen_jobs (stale). Only jobs passing title + years go into seen_jobs. record_excluded: state table
`excluded` = every dropped job (title, company, source, link, gate, word, reason), insert-only unless the reason
changes, pruned after settings state.excluded_days (default 7). dry-run saves neither table. Live 2026-11-29:
741 jobs -> 4 fit (years_asked 4, too_old 4: all correct). Not handled: German "Jahre Berufserfahrung";
sources without descriptions (hn_jobs) are judged on title only. 275 tests.

Session 19a (2026-11-29): jobs reach Telegram. digest.job_line '• <a>Title</a> · Company · 5h ago ·
source'; jobs section after the stories under settings digest.jobs_header ("New jobs that fit you: {jobs}");
jobs-only runs start with that heading; heading repeated when jobs continue in a new message; show_job_age.
pipeline.unsent_jobs: kept jobs without `sent` in seen_jobs, one per normalised link, newest posted first,
undated after. deliver(remember_job=...) sets seen_jobs.sent only after its message went out. runs.jobs_sent.
Note: a source answering 304 (ETag unchanged) gives no signals, so manual runs close together fetch fewer
sources; its jobs were judged in the earlier run. 289 tests.

Session 19b (2026-11-29): first-run silence: state table `sources` (every answering source, incl. 304);
pipeline.first_run_sources -> sources answering for the first time; their new stories / jobs are remembered
as if sent (seen_stories / seen_jobs sent+silenced) and NOT sent; summary "first run of X: N stories, M jobs
recorded, not sent". If the table does not exist yet, every source is seeded without silence (fresh installs
get a full first digest; existing installs do not go quiet once). settings digest.silent_first_run (true).
Repost check: seen_jobs now stores company; unsent_jobs skips a job whose job_fingerprint (company|title words)
equals a SENT job's, under a new link; returns (jobs, reposts); summary "(N new, R reposts)". 295 tests.
Private config (2026-11-29, re-enabled in Session 21): arbeitnow + arbeitnow_uk enabled: false — EU onsite jobs (Karlsruhe, Munich,
Paris) passed the role filter while profile locations are [india, remote]. Re-enable after the location
session ("abroad onsite only if visa allows and the job sponsors"). With only remote boards, 0 jobs fit on
2026-11-29: the remote boards rarely list junior infra roles, so FS3 (careers pages of funded startups) is
the most valuable next source work.

Session 19c (2026-11-29): min_interval_minutes enforced: state table `source_fetches` (last fetch time per
source, written when a fetch is attempted; separate from `sources` so first-run seeding is unaffected);
pipeline.too_soon -> collect skips the source with "fetched N min ago, source allows one fetch per M min"
(counted as skipped, not failed). dry-run prints every skipped source with its reason. Schedule: cron-job.org
crontab "47 7,9,11,13,15,17,19,21,23 * * *" (07:47 ... 23:47 IST, 9 runs/day; cron-job.org rejects the
"7-23/2" step form, so hours are listed), changed by the maintainer on cron-job.org 2026-11-29;
radar.yml schedule left as is (second trigger). Session 19 complete. 297 tests.

Session 21 (2026-11-29, location filter; agreed 2026-11-29 after a "Remote, Europe" Nebius job reached the
maintainer): step 1 done — Signal.location + Signal.remote; json_api fields location / remote (bool field),
lists joined "USA, Canada"; rss Source.location_tag (WWR: region); SUMMARY_CHARS 600 -> 4000 (sponsorship and
experience asks sit further down job ads); job_line shows location; dry-run shows it or "location not
stated". Mappings: remoteok location, jobicy jobGeo, arbeitnow(_uk) location + remote, wwr_devops region.
Step 2 done — anvesh/locations.py: COUNTRIES (canonical name + aliases; no risky 2-letter aliases
except us/uk/gb), REGIONS (europe, eu, north america, latam, emea, middle east, africa, asia, apac, oceania ->
member countries), ANYWHERE words, parse_places(text) -> Places(places, anywhere, unknown; unclear if neither),
covers(places, country), known_place(name), SOURCE_REGIONS (source region code -> place, fallback when a job's
location is unclear). Built from the real texts of jobicy/remoteok/WWR on 2026-11-29 (52 distinct; mostly
US/Europe-only on jobicy + remoteok, 113 "Anywhere in the World" on WWR). Step 3 done — TitleFilter.check_location (gate location, Decision.note = plain reason), after years, before
freshness: unclear location -> source region code (SOURCE_REGIONS, e.g. arbeitnow EU) -> still unclear = keep;
anywhere = keep; remote (Signal.remote, else source region REMOTE, else "remote" in text) -> keep if it covers
based_in or a listed country/region, else drop "remote, limited to X"; onsite -> keep if a listed country, else
keep only if visa: true AND mentions_sponsorship(title, summary) (negations win: "cannot offer visa sponsorship",
"must have the right to work"), else drop. AGREED 2026-11-29: visa: true = open to relocating to ANY country that
sponsors; locations stays [india, remote]. work_mode remote/onsite applied here. Profile based_in must be a
catalogue country and locations catalogue places or "remote" (did you mean; "cities are not used"). Live dry-run 2026-11-29: location=4 (Nebius "remote, limited to
Europe"; arbeitnow Karlsruhe + Paris "onsite ..., no visa sponsorship mentioned"), 0 fit. arbeitnow +
arbeitnow_uk re-enabled in the private config. 358 tests.

FS3 (2026-11-29): careers-page jobs of funded startups, shown as marks under each funding story
("✓ 2 roles fit you: DevOps Engineer, SRE (Lever)" / "no roles fit you" / "careers page not found"); later maybe
digest.only_with_matching_roles (early startups often hire without posting, so marks first).
Step 1 done — anvesh/companies.py company_name(title): word before the funding verb (even lowercase) + earlier
capitalised words until a DESCRIPTORS word (startup, fintech, nationalities, possessives, "-based"); lowercase
CONNECTORS allowed inside ("On the House"); "Name, description, Raises" -> first part; "X backs startup Y in" -> Y;
adverb before the verb skipped; pronoun/descriptor/roundup -> None (never a guess). story_company(titles) votes
across a story's headlines. tests/test_companies.py pins 27 real headlines. Step 2 done — anvesh/careers.py find_board(name, http, cache, now) -> Board(ats, slug,
verified, jobs as kind-job Signals, url, label): slug_candidates ('Lupa Robotics' -> luparobotics, lupa-robotics, lupa;
names < 3 letters or digits-only are never looked up), tries Greenhouse -> Lever -> Ashby per slug (public keyless
APIs; Greenhouse also /boards/<slug> for the name). Verified = Greenhouse board name contains the name as whole
words, or (Lever/Ashby) the name appears in a job's title/text; else label "<ATS>, unverified match". Lever/Ashby
boards with 0 jobs = not found (an empty answer proves nothing). State table company_boards caches board or none,
rechecked after 7 days; network errors are not cached. Not live-tested from the dev sandbox (no network): check
real boards on the maintainer's machine. Live 2026-11-29 on the maintainer's machine:
GitLab (Greenhouse, 244 jobs), Palantir (Lever, 305), Ashby (Ashby, 79) found and verified; Embo verified on Ashby
(9 jobs); Trella, Sooner not found. Step 3 done — settings `careers:` (CareersSettings: enabled, ats order,
recheck_days, max_companies_per_run 15, min_name_length 3, show_not_found, max_titles 3). careers.mark_stories:
for each story to send (after first-run silence) story_company -> find_board -> board jobs judged by TitleFilter
decide + check_years + check_location (NOT freshness) -> Mark(company, board, fits, looked_up). digest.mark_line
under the story: "  ↳ ✓ N roles fit you (Ashby[, unverified match]): <a>title</a>, ... +N more" | "  ↳ no roles
fit you · <a board>N open</a> (ATS)" | "  ↳ careers page not found" | nothing (name unclear / too short / over
the limit). Summary "careers: N looked up, B boards, F with roles that fit". Only with profile.yaml. dry-run
does the lookups too (state not saved). Step 4 live dry-run 2026-11-29: 4 looked up (Trella, Lute, Sooner, Verra),
0 boards: young startups often use other careers tools. Fix after it: verb-less headlines "Embo Funding: $110M
Seed Round ..." -> Embo (companies._NO_VERB). FS3 first version DONE, pushed.
FS3 more ATS (2026-11-29): Workable (apply.workable.com/api/v1/widget/accounts/<slug>, name -> verified),
Recruitee (<slug>.recruitee.com/api/offers/, company_name), SmartRecruiters (api.smartrecruiters.com/v1/companies/
<slug>/postings; unknown companies answer 200 + empty list = not a board; company.name), Personio
(<slug>.jobs.personio.de/xml, XML <position>, no name -> verified by job texts; > 3 MB or no <position> = not a
board). Wildcard subdomains answering an HTML page are not boards. Default careers.ats order: greenhouse, lever,
ashby, workable, recruitee, smartrecruiters, personio. Built from documented formats; live-verify each on the
maintainer's machine (known boards: workable careers, recruitee yourcompany, smartrecruiters smartrecruiters,
personio personio / dental21).
FS3 Gem (2026-12-01): 8th ATS — api.gem.com/job_board/v0/<slug>/job_posts/ (keyless JSON list; absolute_url,
title, content_plain, first_published_at, location.name, location_type remote|in_office|hybrid; no company name ->
verified by job texts; 404/empty = no board). Live shape checked on jobs.gem.com/nominal (84 roles). Last in
careers.ats; portfolio.py picks up jobs.gem.com/<slug> links. Not-found records now save "tried" (the ATS list);
a record missing an ATS in careers.ats (old records = the first 7) is re-tried at once on the missing ATS only,
keeping its old "checked" time. Private settings.yaml with its own careers.ats list must add gem by hand.
FS1+FS2 session (2026-11-29): step 1 done — funding story lines show "· 5h ago" from story_published (earliest
publish time among the story's headlines; settings digest.show_story_age); seen_stories records keep "published";
dry-run prints "age of new stories by source, median (count)" (the per-source lag log). Step 2 done — 22 candidate
feeds checked from the maintainer's machine 2026-11-29 (Sunday). Added (200, funding headlines pass): techfundingnews,
tech_eu, sifted, wamda (MENA), betakit (CA), startupdaily_au (AU), geekwire (US). Left out: 403/429/503 (techinasia,
e27, venturebeat, dealstreetasia, finsmes direct: never get around bot blocks), 404 (entrackr, vccircle,
startupnews.fyi), stale or no funding (siliconcanals, disrupt_africa, uktn, techcabal, alleywatch), techcrunch_venture
(dup of techcrunch). eu_startups direct works from home but is blocked from Actions -> stays google_news. First run of
each new source is silent (Session 19b). Actions run 2026-11-29: tech_eu direct feed 403 from Actions (like
eu_startups) -> google_news "site:tech.eu (raises OR funding OR secures)", regions [GB]; the other 6 answered.
First run silenced the 6 new feeds plus arbeitnow(_uk) (paused when `sources` was seeded). FS1+FS2 DONE.
FS4 YC directory (2026-11-29): json_api gained fields.title_template ("{name} (YC {batch}): {one_liner}", missing
fields blank, no dangling ":"), Source.where (field -> regex, all must match), Source.all_funded (filters skip the
funding patterns for that source; window still applies; undated = first seen). careers uses Signal.company when set.
yc_hiring enabled: yc-oss companies/hiring.json (1,477 records on 2026-11-29; fields name, slug, one_liner, batch
"Winter 2026", url = YC page, website, long_description, status, regions, isHiring), where batch 2025|2026 +
status Active. First run silent (records all), later only companies new to the list. Update the years in `where`
as batches go by.
Live 2026-11-29: first run of yc_hiring recorded 449 companies silently; dry-run careers on YC companies found
boards for 7 of 15 (YC startups mostly use Ashby/Lever/Greenhouse). 427 tests at end of day 2026-11-29.

Session 22 (2026-11-30): seen memory bug fixed. SeenStories.check(story, now) = match() + refresh last_seen of the
matched record; pipeline.run_pass uses check() instead of match(). A story still in the feeds (YC company on
hiring.json) is refreshed every run, so retention_days pruning only removes stories nobody repeats any more.
dry-run state is read_only, so nothing is saved there. 429 tests.
Session 23 (2026-11-30, board watch step a): better slug guesses. Signal.slug + Signal.website; json_api fields
slug / website (yc_hiring maps both). careers.domain_stem(website): www dropped, country second level skipped
(acme.co.in -> acme), label before a SHARED_HOSTS host (acme.vercel.app -> acme), the shared host itself
(ycombinator.com, linkedin.com ...) -> "". slug_candidates(name, min_length, slug, website): source slug, domain
stem, then the name slugs as before; a short name with a usable slug/website is now looked up. careers._tries:
settings careers.all_slugs_ats (default greenhouse, ashby) get every guess, the other ATS only the first
careers.other_ats_slugs (default 2). find_board / mark_stories pass slug + website. Cache key unchanged (name).
Private config: add `slug: slug, website: website` to yc_hiring fields (done by the maintainer). 447 tests.
Session 24 (2026-11-30, board watch step b): anvesh/discovery.py. enqueue(): every kind-funding signal with a
company (yc_hiring, incl. silenced first-run records) and every tech story's company (sector.kept, incl. already
seen) goes into state table board_queue (key careers.company_key(name); name, slug, website, source); refreshed
each time it is seen, so it expires with retention_days once no source lists it; names with no usable slug skipped.
pending(): queued companies without a fresh company_boards record (careers.is_fresh: found recheck_days 7,
not found careers.not_found_recheck_days 30), never checked first, newest queued first. discover(): at most
careers.discover_per_run (20) per run within careers.discover_seconds (120, saves Actions minutes; fake clock in
tests), find_board caches results. run_pass(board_queue, discover_boards): after the marks; dry-run only counts
("discovery skipped (runs only in run): N companies waiting"). Summary "; discovery: N looked up, B boards found,
W waiting[, out of time]". Jobs from discovered boards are NOT sent yet (step c). 454 tests.
Session 24b (2026-11-30): first live run: "discovery: 3 looked up, 1 boards found, 0 waiting", queue only 6 (news).
Cause: yc-oss had not been rebuilt since 2026-11-28 05:35 GMT (not daily!), so every run sent the saved ETag, got
304 and no records -> YC companies never reached board_queue. Fix: Source.conditional (default true); false =
no ETag sent, full body every run (rss + json_api). yc_hiring: conditional false (~2.6 MB per run; seen memory
still stops repeats). Private config needs `conditional: false` on yc_hiring. Also checked 2026-11-30 09:00 IST:
finsmes / eu_startups / tech_eu / devops_com google_news 0 items for when:1d and 2d (newest indexed: Fri 27 Nov,
eu-startups Mon 01:45 UTC but no "raises"); 7d has 13-42. Weekend gap (US Thanksgiving), not a broken query:
re-check on a weekday before changing their window. 455 tests.
Live after 24b: "discovery: 20 looked up, 8 boards found, 425 waiting" (run 1m22s).
Session 25 (2026-11-30, board watch step c): anvesh/watch.py. watched_boards(): company_boards records with a
board (verified only unless careers.watch_unverified). watch_boards(): boards not read in the last
careers.watch_interval_minutes (120; state source_fetches key "board:<ats>:<slug>"), never-read first then least
recently read, at most watch_max_boards (300) within watch_seconds (120); network error = counted, retried next run.
run_pass: watched jobs join the other kind-job signals BEFORE filter_jobs (title, years, location, 24h, seen_jobs,
reposts). A board read for the first time (Watch.first_time) has its new jobs silenced like a first-run source.
dry-run reads boards too (state not saved). Summary "; watch: R of D due boards read (F first time, recorded
silently), J jobs[, N failed][, out of time]". company_boards records now store `name` (old ones fall back to the
key in title case). Verification: careers.name_words drops trailing legal words (Inc, Ltd, LLC, GmbH, Pvt ...) so
"Lupa Labs Inc" matches job texts saying "Lupa Labs". Check live how many found boards are unverified (they are
not watched); if many real ones, consider treating a board found via the source's own slug / website domain as
verified. 461 tests.
Live after 25: "watch: 8 of 8 due boards read (8 first time, recorded silently), 21 jobs"; "discovery: 20 looked up,
9 boards found, 405 waiting"; company_boards: 18 boards (13 verified), 28 not found; run 1m30s.
Session 25b (2026-11-30): the 5 unverified boards were all Workable slugs owned by OTHER companies with 0 jobs
(10x-dental = Cognizant, contrario = Atlas Sourcing; a made-up slug gives 404). They stopped the search, so the
real board on another ATS was never tried. Fix in find_board: a verified board ends the search; an unverified
board WITH jobs is only a fallback (used if no verified one is found); an unverified EMPTY board is never a
result. company_boards records store `jobs` (count); is_fresh treats unverified records without `jobs` (saved
before this fix) as stale, so those companies are looked up again by discovery. 462 tests.
Live after 25b: "watch: 5 of 5 due boards read (5 first time), 49 jobs"; "discovery: 20 looked up, 8 boards
found, 390 waiting" (the 5 Workable records re-queued).
Session 26 (2026-11-30, board watch step d): sources.yaml `watch_companies: [{name, ats, slug}]` (WatchCompany:
ats one of the 7, slug URL-safe). watch.watched_boards(extra) puts them first, trusted as verified, and skips the
same ats:slug from company_boards (read once). run_pass watches them even without company_boards. Example file
ends with an empty list + commented examples; the maintainer's list (from that repo's sources.json, checked on his
machine first) lives only in anvesh-data. 465 tests.
Live after 26: maintainer added 16 watch_companies (all answered with jobs, checked 2026-11-30); "watch: 23 of 23
due boards read (23 first time, recorded silently), 872 jobs"; "discovery: 20 looked up, 9 boards found, 370 waiting".
Session 27 (2026-11-30, board watch step e): Signal.team_size + Signal.salary. json_api fields team_size (whole
number > 0, else None); yc_hiring maps team_size; board_queue records keep it; watch_boards(queue=) gives watched
jobs the company's team_size. Salary as stated, never converted: Ashby compensation.compensationTierSummary (or
scrapeableCompensationSalarySummary), Lever salaryRange via careers.lever_salary ("USD 90,000–120,000 per year").
digest.job_line adds salary, "team N", "founding" (digest.is_founding: whole word Founding in the title, or
team_size <= digest.founding_team_max, default 10, 0 = title only); settings digest.show_salary /
show_team_size. Salary FILTER (profile min_salary) still later. Private config: add team_size: team_size to
yc_hiring fields. BOARD WATCH (1b) DONE. 471 tests.
Live 2026-11-30: private settings.yaml created (careers.discover_per_run 60, discover_seconds 300 to clear the YC
backlog): "discovery: 60 looked up, 17 boards found, 310 waiting", run 5m10s; watch 31 boards.
Session 28 (2026-11-30, HN who is hiring, FS9 / Next 1c): anvesh/adapters/hn_thread.py, adapter `hn_thread`
(kind job). url = hn.algolia search_by_date tags=story,author_whoishiring; thread_id() = newest hit titled "Who is
hiring" (skips "Who wants to be hired?" / Freelancer); items/<id> -> one Signal per TOP-LEVEL comment (replies and
deleted comments skipped). parse_post(first line before <p>): split on "|"; first part = company; parts with
remote/onsite/hybrid/anywhere words or a known place = location (unknown cities kept as written); role part =
first non-place part with a role family or ROLE_WORDS; job type / pay / links (JOB_TERMS) are neither; no "|" ->
title = the whole first line. remote from the whole line (remote -> True unless "no remote"; onsite/hybrid ->
False). summary = whole comment (years, visa, emails stay in the text; enrichment later). published = comment
time (24h rule). Both requests never conditional. Source.funded_only (hn_thread): only YC / seed / Series A /
founding / early stage posts. Example source hn_whoishiring enabled with min_interval_minutes 120. Private config
needs the same block (was json_api, disabled). 483 tests.
Session 28b (2026-11-30): live check on the November thread: 236 posts, 5 kept; 3 wrong. Fixes:
locations.US_CITY_STATE: "City, ST" with an UPPER-CASE US state code -> united states (DE and IN left out: Germany /
India), used by every source's location check (Zefr Los Angeles onsite, United Risk New York hybrid now dropped).
hn_thread: "|" parts longer than MAX_PART (80) are prose, never a field (LiveKit's run-on sentence had matched
"infrastructure"); a part naming a known role family is preferred over a generic role word; with no role part the
title is the non-place parts. Known gap: time-zone limits ("Hiring GMT-8 to GMT+2", PostHog) are not read. 487 tests.
Live 2026-11-30: hn_whoishiring first run (November thread: 236 posts, 2 fit before 24h); 50 boards watched;
discovery 190 waiting.
Session 29 (2026-11-30, VC portfolio boards, Next 2). Research from the maintainer's machine 2026-11-30:
Getro boards (jobs.techstars.com, jobs.accel.com, jobs.blume.vc) answer 403 to non-browsers -> OUT (no bypass).
Consider boards (jobs.sequoiacap.com, jobs.lsvp.com, jobs.bvp.com): page is a JS shell; POST /api-boards/search-jobs
answers 412 {"error":"INVALID_CSRF"} (needs a browser session token) -> OUT for now. jobs.peakxv.com: no such host.
jobs.a16z.com: robots Allow /, sitemap.xml 730 locs incl. /jobs/<company> for ~708 companies; each such page links
to exactly one company board (patch -> jobs.ashbyhq.com/patch.io, anduril -> boards.greenhouse.io/andurilindustries).
jobs.greylock.com: robots Allow /, no sitemap, /jobs page links 13 boards. Built anvesh/portfolio.py: sources.yaml
`portfolios: [{name, sitemap + page_pattern | pages, refresh_days 7, enabled}]`. harvest(): sitemap re-read every
refresh_days (marker record "sitemap:<name>"), matching pages queued in state table portfolio_pages; each run reads
careers.portfolio_pages_per_run (40) due pages within careers.portfolio_seconds (90), never-read first.
board_links(html): Ashby / Greenhouse (boards, job-boards, embed ?for=) / Lever / Workable / Recruitee /
SmartRecruiters / Personio links (NOT_SLUGS skipped); sitemap pages keep their most-linked board, hand-listed pages
keep all. portfolio_boards() -> WatchCompany list added to board watch's extra (trusted: the VC links it).
watch.watched_boards de-duplicates ats:slug case-insensitively (ElevenLabs = elevenlabs). Jobs are never read
from the VC site. dry-run reads nothing (counts waiting). Summary "; portfolios: [sitemap read: a16z, ]N pages
read, B with a board, W waiting". Private config needs the portfolios block. 496 tests.
Live 2026-11-30: "portfolios: sitemap read: a16z, 40 pages read, 27 with a board, 668 waiting"; watch 38 new boards
(7052 jobs, silent); run 6m34s (Actions minutes: watch them until both backlogs clear).
Session 30 (2026-11-30, accelerator watchlist, Next 3 part A): filters.yaml `watchlist` (Watchlist: enabled,
match_fields [title, summary], entries [{name, words (plain, whole words, any case), boost}]; DEFAULT_WATCHLIST in
config.py: 18 accelerators boost true, 14 investors boost false; a user list replaces it; filters.example.yaml lists
the defaults and a test checks they are equal). anvesh/watchlist.py Backers.of(story): entries named across all the
story's signals; boosted first; a name contained in another found name is dropped (Peak XV inside Peak XV Surge).
digest: story_line shows up to digest.max_backers (3) names after the headline; build_messages(watchlist=) moves
stories naming a boosted entry first (before max_stories, so they are never held back); region grouping still
applies after. Part B (splitting cohort / roundup articles into one story per startup) NOT built: check first how
often such articles appear and whether the outlets' robots.txt allow reading article pages. 502 tests.
Live 2026-11-30: watchlist on 6 weekend stories: 1 tagged (Astrobase · Peak XV), no wrong tags.
Session 31 (2026-11-30, Next 3 part B, roundups). Checked on the maintainer's machine: Google News 30 days ~27
"weekly funding" + ~16 cohort articles; robots.txt of inc42, entrackr, yourstory, startuptalky do not block
article pages, BUT yourstory.com answers curl with a Cloudflare "Just a moment..." challenge -> not used. Inc42's
weekly "Indian Startups Raised About $X This Week" has one deal table (Date, Name, Sector, Subsector, Business
Model, Funding Round Size, Funding Round Type, Investors, Lead Investor; 15 rows on 2026-11-28 incl. $270K-$550K
seed deals with no story of their own). anvesh/roundups.py: filters.yaml `roundups` (RoundupSettings: enabled,
title_patterns regexes, hosts [inc42.com], max_rows 60). expand() runs on funding signals BEFORE apply_filters (the
default funding exclude drops roundups as one story): a matching signal on an allowed host is fetched once (rows
cached in state table `roundups`), table_rows() reads every table whose header has a startup-name column (rows with
a different cell count, like "Source: Inc42", skipped; "–" = empty), each row -> Signal title "Lawvek raises $550K
(Pre-Seed)", company = name, link = article?startup=<name>, summary = sector/model/investors + roundup title. No
table or fetch failed -> the article stays one signal. Rows then go through window, funding patterns, dedupe (merges
with the outlet's own story: same name + amount), tech filter, seen memory, marks and the discovery queue.
Fixture tests/fixtures/inc42_roundup_2026-11-28.html = the real table, trimmed. Cohort articles ("startups
selected for ...") NOT parsed yet: none in the feeds on 2026-11-30; add when a sample page exists. 510 tests.
Live 2026-11-30: expand() on the real page: 1 roundup, 15 startups, 0 failed.
Session 32 (2026-11-30, Next 4 Himalayas): json_api cursor paging: Source.pages (1..50), cursor_field (dotted path to
the next cursor), cursor_param ("cursor"); validator: pages > 1 needs cursor_field. Page 1 as before (ETag allowed);
later pages never conditional; a later page failing keeps what was read; null/missing cursor stops. Example source
himalayas (https://himalayas.app/jobs/api, docs read 2026-11-30: cursor paging since 2026-08-21, 20 jobs/page,
totalCount ~120k with 60-day expiry -> ~170 new jobs per 2 h, so pages 10; fields title, guid (Himalayas page),
companyName, pubDate (Unix s), description, locationRestrictions (list joined; empty = worldwide); region REMOTE).
Not mapped yet: seniority array, timezoneRestrictions, salary fields. Private config needs the block. 515 tests.
Session 32b: live 2026-11-30 05:19Z: 10 pages = 200 jobs spanning only 02:37-03:04Z (bursts; nothing newer for 2 h),
0 fit. Docs: no search/filter parameters, sorted newest first. Added Source.until_hours (json_api paging): stop when
every job on a page is older than now - until_hours (all dated). himalayas: pages 50, until_hours 3. 516 tests.
Live 2026-11-30 (checked by hand): Himalayas cursor works (120 unique of 120), but pubDate is a batch IMPORT time
(20 jobs within 1-3 s around 02:38Z; 1000 jobs spanned 29 min). Following bursts costs 50 requests for mostly
aggregated jobs, so the private config uses pages 10 + until_hours 3 (example file still says 50: lower it next
time it is touched). seen_jobs (guid) stops re-imported jobs repeating. 0 of 200 fit the maintainer's profile.

End of day 2026-11-30, live state: private settings.yaml careers.discover_per_run 60 / discover_seconds 300 (YC
backlog ~130 waiting at 10:30 IST, clears in ~2 runs); portfolios a16z (668 pages waiting, ~2 days at 40/run) +
greylock; ~90 boards watched incl. 16 watch_companies; hn_whoishiring live (December thread 2026-12-01 ~21:30 IST);
himalayas live; runs take 5-7 min until the backlogs clear (watch GitHub Actions minutes: 2000/month).

Session 33 (2026-12-02, tool for Next A/B/D): check-sources --only a,b (named sources only, also disabled ones;
unknown name = exit 2), --window 7d (google_news look-back for this check only; sources.yaml unchanged; must
look like 12h / 1d / 7d), and every OK rss / google_news line ends "newest 5h ago" (check.newest_item: newest
published/updated date via feedparser). Use it for the weekday Google News re-check (B) and new feed checks (D):
add a candidate as enabled: false in sources.yaml, then check-sources --only <name>. 530 tests.
Live 2026-12-02 (Next A + B checked from the maintainer's machine): discovery 0 waiting, portfolios 0 waiting (both
backlogs cleared); runs 3-4 min; December so far 18 runs ~76 billable min -> ~1,180 min/month of 2,000. BUT board
watch is now the bottleneck: "watch: 146 of 373 due boards read, out of time" (118 of 341, 150 of 490): ~400-490
boards, ~150 read per 120 s, so each board is read every ~6-8 h instead of 2 h. Google News on a weekday:
finsmes 27 / eu_startups 7 / tech_eu 13 items in 1d, newest 2m-1h old -> keep (last week's 0 was Thanksgiving);
devops_com 0 in 1-2 days, 1 in 7 days -> disabled (example + private config). gh run view --log prints nothing for
these runs; read logs with gh api repos/<owner>/anvesh-data/actions/runs/<id>/logs (zip) instead.
Session 34 (2026-12-02, board watch speed): settings careers.watch_workers (default 4, 1-32 since 2026-12-22): watch_boards groups the
due boards by job system (ats) and reads the groups in parallel threads, each group in order; every job system is a
different site, so the per-site gap is kept. Results and state writes stay in the main thread, in the old order.
http.py _wait_for_host is thread-safe (one lock per host: same host takes turns, different hosts never wait).
watch_workers 1 = old behaviour. 533 tests.
Live after 34 (2026-12-02): workers alone -> "221 of 346 due boards read, out of time" (~1.85 boards/s). Private
settings.yaml now careers.watch_seconds 200 + watch_max_boards 450 (300 was below the 340-490 due), discovery
overrides removed (defaults). Next run: "watch: 127 of 127 due boards read", 2.9 min (catch-up run). Expect ~350
due per normal run (~190 s), runs ~5 min, ~1,400 Actions min/month. Cheaper fallback: watch_interval_minutes 240.
Next C research (2026-12-02, from the maintainer's machine, our User-Agent): Instahyre = 403 Cloudflare "Just a
moment" -> OUT. Hirist (hirist.tech -> hirist.com): robots allows /c/ pages, but /c/devops-sre-jobs embeds no jobs
in __NEXT_DATA__ (loaded by browser JS later) -> parked. Cutshort: robots allows /jobs/ and /job/ (blocks /view/j/,
/vj/, /apply/, /profile/); /jobs/devops-jobs = Next.js page, __NEXT_DATA__ ...pageData.jobs = 50 jobs (headline,
publicUrl, companyDetails.name, expRange, salaryRangeText, locationsText, remoteType, sanitizedComment,
jobFactSummary.postedDate = the job page's JobPosting datePosted); NOT sorted newest first; sitemap_jobs.xml has
45,258 jobs (lastmod is a modified time, not used); sitemap_listings.xml lists /jobs/<role>-jobs[-in-<city>] pages.
Session 35 (2026-12-02, Cutshort): json_api `format: next_data` (Source.format json|next_data; next_data = HTML page,
data from <script id="__NEXT_DATA__">; only json_api with pages 1). dig() takes list positions ("queries.0").
Templates take dotted paths ("{jobFactSummary.experience}"; PLACEHOLDER regex replaces str.format; list/object
values -> ""). JsonFields gain summary_template, salary (-> Signal.salary, shown as stated) and remote_values
(word -> bool, unlisted word = not stated). check-sources counts next_data records. Example source cutshort_devops
(region IN: city locations are read as India; summary "Experience: 8 - 15 years. ..." feeds the years rule).
Fixture tests/fixtures/cutshort_devops_2026-12-02.html. Example himalayas pages 50 -> 10. 542 tests.

Session 36 (2026-12-02, quick wins from G): (1) profile avoid_industries / avoid_companies now work (they were
parsed but unused). anvesh/industries.py: INDUSTRIES (13: crypto, gambling, gaming, defense, adtech, tobacco, alcohol,
fintech, healthtech, biotech, edtech, ecommerce, proptech -> plain words, roles.word_pattern), ALIASES + "did you mean"
(profile error for unknown names), Avoid.hit/story/job. Stories: after the tech filter, any merged headline/summary/
company naming one -> Pass.avoided (story, reason), not sent, not marked, not queued for discovery; summary "N avoided";
dry-run prints "avoided (<reason>)". Jobs: gate `avoided` after the title, BEFORE years; title + company name only
(descriptions mention "blockchain a plus" / "fintech clients"). Not covered: a job at an avoided-industry company whose
title and name say nothing (e.g. DevOps at CoinDCX) unless the company is in avoid_companies. (2) clean_text repairs
double-encoded UTF-8 (fix_mojibake: cp1252 then latin-1, only if the WHOLE text re-decodes; "SÃO PAULO" untouched):
the Remote OK "â" titles. (3) notify_empty needs no code: settings digest.send_when_empty: true already sends the
header line (counts) when nothing is new. 549 tests.

Session 37 (2026-12-02, salary filter from G): anvesh/salary.py parse_pay(text) -> Pay(currency, top, period,
period_stated): symbols (CA$/A$/S$/US$ before $, ₹ € £ ¥), ISO codes, Rs/LPA/lakh/crore words; amounts with K/M/L/LPA/
lakh/Cr units, top of the range; period from /yr, per year, a year, p.a., LPA, CTC | /mo, per month | /hr, hourly. No
period stated = yearly (Ashby summaries; monthly/hourly pay is labelled). No currency or no amount -> None (passes).
below_minimum(text, profile.min_salary): only a minimum in the SAME currency; job top x (1|12|2080) vs minimum x (1|12);
never converted. TitleFilter.check_salary -> gate `salary` after location, before freshness. Careers marks under
stories do not apply it yet. Display notes from the design ("(no USD minimum set)", "Salary: not stated") not built:
alerts show salary as stated (digest.show_salary). Maintainer's profile has no min_salary yet (filter off). 566 tests.

Session 38 (2026-12-02, time-zone limits from G): anvesh/timezones.py ranges_in(text): only explicit UTC/GMT offsets —
ranges ("GMT-8 to GMT+2", "between UTC−3 and UTC+3", "UTC+05:30 - UTC+08:00", "GMT to GMT+3") and plus/minus ("UTC+1 ±
3"); a single offset or zone names (EST, CET) are NOT read. Signal.timezones (tuple of offsets; json_api field
`timezones`, Himalayas timezoneRestrictions). Profile utc_offset (optional) else COUNTRY_UTC[based_in] (single-zone
countries only; US/CA/AU/BR/MX/ID need utc_offset, else no check); advanced.timezone_slack (1 h). TitleFilter.
check_timezone -> gate `timezone` after location, before salary; skipped for remote False (onsite). Read from title +
location + summary. json_api salary_template (Himalayas "{currency} {minSalary} - {maxSalary} {salaryPeriod}" ->
"USD 90000 - 120000 annual", parse_pay reads annual/hourly). Example himalayas: where {seniority: "^$|entry|mid"},
timezones, salary_template. Private config: add the same 3 lines to himalayas. 579 tests.

Session 39 (2026-12-02, enrichment E1 of E1-E4): anvesh/enrich.py + settings `enrich:` (EnrichSettings: enabled,
per_run 10, seconds 60, recheck_days 30, tlds [com, ai, io, co, in], paths [/contact, /about, /team, /careers],
max_emails 2, show_linkedin, linkedin {label: search words}). For each story SENT (after marks): company name (mark /
Signal.company / story_company) -> website: Signal.website ("from <source>", trusted) else <name>.<tld> guesses kept
only if <title>/og:site_name contains the name (careers._same_name) and is not parked ("matched by name");
homepage + paths, each only if robots.txt allows (Robots: robots.txt via Http; 404 = allowed, unreachable host =
skip); emails_in(): mailto + text addresses AT the company domain, SKIP (privacy@, noreply@ ...), images out, ranked
founders@ > careers@ > jobs@ > hello@ ...; Cloudflare-protected addresses NOT decoded. enrich.Email(address, how
found|verified|guessed, where); email_label() is the only renderer (GUESSED_LABEL fixed text). State table
company_info (per company_key). digest.contact_line under the mark line: "↳ 🌐 site (matched by name) · ✉️ a@x
(found on x/careers) · LinkedIn: founder, hiring, tech" (people-search URLs, never fetched). Http.get gained
per-call retries/timeout (guesses: 0 retries, 8 s). HARD RULE test tests/test_enrich.py builds a digest with all 3
email kinds and fails if any address lacks its label. README "Contacts and emails". dry-run looks up too (state
not saved). 587 tests.
Session 39b (live check 2026-12-02 22:30 on the maintainer's machine): Resend (given site) support@ + zeno@ (about
page); PostHog sales@; Chowdeck hello@ plus a broken "u003ehello@" (JSON-escaped text) -> emails_in decodes \uXXXX
first. Astrobase -> astrobase.com and Lute -> lute.co were "matched by name" only, likely OTHER companies -> a guessed
website now also needs a TOPIC word on its page: topic_words(news, name) = headline/summary words minus name words
and GENERIC funding/place words; mentions_topic() checks the page text (singular/plural). No topic words = no guess.
Given websites (yc-oss) skip the check. 589 tests.
Live re-check 22:35: Astrobase -> astrobase.in (the rocket startup; .com skipped), Chowdeck clean hello@, Lute (no
topic words) -> no guess, PostHog + Resend unchanged. GENERIC gained platform/product/solution/service, compass
words, co-founder/founder/ceo/former/team (seen as weak topics). 589 tests.
Session 40 (2026-12-02, enrichment E2 people): anvesh/people.py people_in(text, company, found_on): sentence patterns
only — "founded (in YYYY) by A and B" (co-founder each; one name = founder), "<titles> Name" ("co-founder and CEO
Rohit Sharma"), "Name, (the|its) (company's) <titles>"; names = 2-3 capitalised words, STOP words (funding, places,
months, titles, said) trimmed from the ends, company-name words never part of a name; clean_title ("Co-Founder and
Chief Executive Officer" -> "co-founder & CEO"); a later specific title replaces a plain founder title; rank_people:
CEO/founders first, then CTO/COO/CPO, settings enrich.max_people (3). Text searched: every merged headline+summary,
the first DIRECT publisher link's page (never news.google.com; robots.txt checked), and the startup's own pages from
E1 (page_text drops scripts/styles). People found even when no website is found. company_info records now carry
"v": 2 (RECORD_VERSION); older records are looked up again. digest.people_line under the contact line: "↳ 👤 <a
LinkedIn search 'Name Company'>Name</a> title · ... (named on inc42.com)". 604 tests.
Session 40b (live check 2026-12-02 22:40 on Inc42 articles): Baaz showed "Zypp Electric (co-founder & CEO)",
Akash Gupta (Zypp's CEO) and Aravind Sanka (Rapido co-founder) — investors with THEIR companies' titles. Fix: a
title counts only for this startup — a capitalised word / possessive right before the title ("Rapido co-founder X",
"Rapido's X") or "of/at <Word>" after it ("X, co-founder of Rapido") that is not this company's name (or The/Its/
Said ...) skips the match; "Name, title" now needs the comma; a sentence end before the title is no company.
companies.DESCRIPTORS gained brand(s), label, app, chain, marketplace, player, manufacturer ("D2C Perfume Brand Secret
Alchemist Raises" -> Secret Alchemist). 611 tests.
Session 41 (2026-12-02, enrichment E4 guesses): anvesh/guess.py. name_parts ("Asha K. Rao" -> asha, rao; non a-z
-> no guess), PATTERNS (first, first.last, firstlast, f.last, flast, first_last, first.l, last), learn_pattern from a
found address matching a known person, DEFAULT_PATTERN first ("first (common pattern)"), has_mx via Cloudflare DoH
JSON (type 15; Status != 0 -> False; failed lookup -> None = no guesses). person_emails: a person's own FOUND address
beats a guess; guesses only with mx True. company_info people entries carry "email" {address, how, where|pattern};
RECORD_VERSION 3. settings enrich.guess_emails (true; false keeps found ones). digest.people_line adds "✉️ address
(<email_label>)" per person; the HARD RULE test now covers every address occurrence incl. the people line.
E3 CHANGED 2026-12-02 (agreed): GitHub's Acceptable Use Policies (section 7) forbid using GitHub information,
API included, to send unsolicited emails to users -> commit emails are NEVER read (maintainer asked for a loophole;
none will be built; doing it by hand for one company is his own call). E3 now = a GitHub org's own public profile
(contact email, blog = website) for the company, labelled "found on github.com/<org>". 616 tests.
Session 41b (2026-12-02 22:55, live check on LatAm List): name guesses avra.com (a Dubai coal trader) and stilo.com
(Ottawa XML software) passed the name + topic-word check for a Brazilian AI startup and a Mexican startup -> their
founders got guessed addresses at the WRONG companies. Name-guessing is now OFF (enrich.tlds default []; opt-in,
documented as unreliable). Website evidence, strongest first: the source's own field ("from <source>"); a link IN the
funding article whose domain is the company name (enrich.linked_website: <name>, <name-with-dashes>, get/try/use/
join/go/hello/with + name, name + hq/app/ai/labs/inc/io; publisher's own host and social/news/database hosts
NOT_COMPANY_SITES skipped; "linked from <article host>"); else no website = no site emails and no guessed founder
emails (names + LinkedIn links still show). RECORD_VERSION 4 drops records made with guesses. No scheduled run had
E1-E4 before this fix (last run 21:47, E1 pushed ~22:25), so no wrong address reached Telegram. 619 tests.
Live re-check 22:58: Stilo -> stilo.io and Avra -> avra.ai, both "linked from latamlist.com" (correct), site emails
contacto@ / careers@ / hello@, founders' guesses at the right domains; no-website companies get names only. Bug:
"Bruno Alano Researcher (CTO)" from the about page -> people.STOP gained job / page words (Researcher, Engineer,
Partner, Advisor, Team, About, Senior ...) and rank_people merges a name that extends another ("Bruno Alano" +
"Bruno Alano Researcher" = one person, shorter name, more specific title). 620 tests.
Next for enrichment: [E3 DONE Session 45, contacts for jobs DONE Session 44]. Old plan line
kept for history: E3 GitHub org public commit emails (found on <commit URL>), E4 pattern guess with MX check
(GUESSED_LABEL; never sent to automatically). Also: contacts for jobs from watched boards (company known).

Jobs reality check (2026-12-02 23:05, state branch): 61 runs, 5 jobs ever SENT (Nebius, Glimpse, Supabase Storage
Platform, LMArena, Pythian), each one line at the end of a digest -> the maintainer never noticed them. 132 jobs passed
title/years/location; 127 were older than 24h when first seen (Sarvam, Supabase, GitLab roles on boards first read
Nov 30). DECIDED 2026-12-02 by the maintainer: TIMING IS THE USP — the 24h rule stays everywhere, careers-board jobs
included ("I need jobs as soon as they are posted"). Do not propose longer windows or catch-ups again.
CHANGED 2026-12-07 (Session 60, maintainer said yes): careers-board jobs past 24h are sent once as "open now,
not new" in their own message; every other source keeps the strict 24h rule.
Session 42: settings digest.jobs_first (true): jobs go in their own message(s), sent BEFORE the funding news, so each
job run notifies by itself (false = old place at the end). 621 tests.

Session 43 (2026-12-03, first enrichment alert reviewed): every YC company showed "👤 Matching Resources co-founder ✉️
matching@<domain> (⚠️ guessed)" — ycombinator.com's menu "Co-Founder Matching Resources" read as title + name; and
"Alex Tung Co-Founder" (hyphenated title word not trimmed). people.STOP gained site-menu words (Matching, Resources,
Library, Program, School, Jobs, Careers, Blog, Login ...); people._stop(): a hyphenated word is a stop word if any part
is ("Co-Founder"; "Jean-Pierre" stays); STOP lookup is case-insensitive (CEO = Ceo). 624 tests.
Morning checks 2026-12-03: Cutshort sitemap rebuilt once a day (newest lastmod 23:27Z ~ 05:00 IST); 56 new job URLs in
that rebuild, 5 grep "infra" hits, only 1 a junior-passable infra title (SRE Production Support, VY Systems = staffing
agency). Run check: watch "358 of 497 due boards read, out of time", run 5m56s (9 runs/day x 6 min ~ 1,670 Actions
min/month: too close to 2,000).
Session 43b (2026-12-03): people.listed_founders(html, page): founders a page lists as DATA — ycombinator.com/companies/
<slug> has data-page="{props.company.founders: [{full_name, title "Founder/CEO", linkedin_url, is_active}]}" (robots
allows /companies/<slug>; only /companies?* blocked). Former founders skipped; linkedin kept only if it is a
linkedin.com/in/ URL. enrich: on the article page, listed founders replace the sentence patterns for that page.
Person.linkedin + company_info people "linkedin"; digest.people_line links the name to that exact profile (found on the
YC page, LinkedIn never fetched), else the people search as before. RECORD_VERSION 5 (drops the "Matching Resources"
records). Investor check: "Name, CEO, Impact Fund Denmark" (comma, then a capitalised word that is not this company,
a place or a stop word) = someone else's title (FarMart showed IFU's CEO; it came from the yourstory FEED summary —
the article page itself is Cloudflare-blocked, 5.7 KB). FOUNDED_BY: a comma list must end with "and X" and stops there
("founded by A and B, Secret Alchemist makes" no longer adds the company). clean_title splits "/". crunchbase_news:
direct feed 403 from home and Actions (first seen 2026-12-03 run) -> google_news "site:news.crunchbase.com (raises OR
funding)" in the example; private config needs the same. 630 tests.
Session 43c (2026-12-03, H4): sources.yaml `tag` (funding sources): yc_hiring tag "new on YC's hiring list" (a company
new to the list, not a fresh raise: Tinfoil/Cactus are Spring 2025). digest.story_tag: a story gets the tag only when
EVERY source of it has one (also reported as news = news). build_messages(tags=): tagged stories show "· <tag>" after
the headline, come after the news inside their region, and the header counts them apart: {new} = news, {listed} =
tagged; settings digest.listed_header (" · {listed} new on startup lists", appended when listed > 0; "" = off);
placeholders checked. Private config: add the tag line to yc_hiring (push anvesh first). 634 tests.
Session 43d (2026-12-03): manual run 2m44s, "watch: 143 of 143 due boards read", 0 failed. It sent "AI math
breakthroughs raise fears of cracking encryption" (ettech) as funding: include "\braises?\b" matched. New default
funding exclude: raise/raises/raised/raising + (new|more|serious|fresh)? fears/concerns/questions/eyebrows/alarm/
doubts/worries/hopes/red flags/objections/awareness/prices/rates/tariffs/taxes/the bar/stakes/voices. Accepted loss:
a real raise headline that ALSO says "raising hopes" is dropped (exclude wins). 2026-11-28 fixture unchanged. A private
filters.yaml with its own funding.exclude list must add the line by hand (user list replaces defaults). 641 tests.
Session 44 (2026-12-03, contacts for jobs): enrich.enrich_jobs(jobs, ..., queue): for each new job SENT, the FIRST
job of each company gets a Contact (job link -> Contact); website = job.website or its board_queue record's website;
board_queue records now keep `link` (where the company was seen: YC page / funding article), read like a story's
article (YC founders with LinkedIn, sentence patterns elsewhere). Not queued (watch_companies, portfolio boards) =
no website, LinkedIn search links only. enrich._Lookups: one per-run budget (per_run, seconds) and the company_info
cache shared by jobs and stories; jobs are looked up FIRST. Pass.job_contacts; build_messages(job_contacts=) puts
contact_line + people_line under that job. settings enrich.jobs (true). 643 tests.
Session 45 (2026-12-03, E3 GitHub org profile): anvesh/github_org.py. fetch_org: api.github.com/orgs/<org> (type
Organization only; 404/403/429/network = None; retries 0), token from env settings enrich.github_token_env
(GITHUB_TOKEN; Actions needs `GITHUB_TOKEN: ${{ github.token }}` in the run step's env; without it 60 calls/h per IP),
never printed or stored. orgs_linked(html): github.com/<org>[/repo] links minus NOT_ORGS. find_org evidence rules: an
org linked from the company's OWN pages = trusted; linked from the article or guessed (domain_stem) = only if the
org's blog is on the company's domain; no website = an org linked from the article whose name/login is the company
name gives its blog as the website ("from github.com/<org>", blog on NOT_COMPANY_SITES ignored). At most
enrich.github_calls (2) per company. org_email (no noreply/privacy...) joins the found emails as "found on
github.com/<org>"; record["github"] = org URL. RECORD_VERSION 6. Commit emails and member profiles are never read
(AUP section 7). README updated. 651 tests.
Session 46 (2026-12-03, J1 + J2): example source fourdayweek (live 2026-12-03: 100 jobs, newest ~50 h old = their
48 h delay; mostly US onsite engineering -> expect few fits; first run silent). Source.env_params {query param: ENV_VAR}
(json_api only; values must be env var NAMES): the vars join `needs` (missing = skipped, not failed), conditional is
forced false (the ETag cache is saved in state under the full URL), values added only at request time, never printed.
Source.query_params(extra): httpx REPLACES a url's query when params are given, so the url's own query + env values
+ cursor are merged (also fixes cursor paging on urls that have a query). check-sources uses it too. Example source
adzuna_in (enabled: false; /jobs/in/search/1, what_or devops sre kubernetes platform cloud infrastructure,
max_days_old 2, sort_by date, 50 per page; fields title, redirect_url, company.display_name, created, description,
location.display_name; salaries not mapped: often Adzuna estimates). Fixture tests/fixtures/adzuna_in_sample.json is
built from Adzuna's documented response shape, NOT a live reply: check field names on the first live call. Private
setup: free key, gh secrets ADZUNA_APP_ID / ADZUNA_APP_KEY, the two env lines in radar.yml's run step. 656 tests.
Session 46b (live 2026-12-03 03:47Z with the maintainer's key): what_or matched words anywhere in the ad (Deutsche
Bank ops roles); title_only per term is clean ("Jr DevOps/SRE Engineer - SWF", "Software Engineer I (Devops)"). 2-day
counts: devops 75, sre 12, site reliability 15, platform engineer 42, cloud engineer 59 -> example now has 5 sources
adzuna_in_devops / _sre / _site_reliability / _platform / _cloud (title_only, 50 newest each; 45 calls/day). Link =
link_template https://www.adzuna.in/details/{id}: redirect_url carries a per-search token (se=), so one job from two
searches would get two links and two alerts. Some `created` values are hours AHEAD of now (07:05Z at 03:47Z; maybe
IST labelled Z): parse_date drops > 1 h future -> undated -> first-seen freshness; title_only results had normal
past times. Live reply keys: adref, category, company, contract_time, created, description, id, latitude, location,
longitude, redirect_url, salary_is_predicted, title. 658 tests.
Live 2026-12-03 09:25 IST (private config: 5 adzuna_in_* sources + fourdayweek, gh secrets ADZUNA_APP_ID/KEY, env in
radar.yml run step): "jobs: 42 fit your profile (0 new)" (was 1-3 before Adzuna); "first run of adzuna_in_* ,
fourdayweek: 32 jobs recorded, not sent"; run 51 s. Session 47 (2026-12-03, J3): 19 accelerators added to
DEFAULT_WATCHLIST + filters.example.yaml (AngelPad, SparkLabs, MassChallenge, Startupbootcamp, Startup Wise Guys,
Venturelab, StartupYard, SpinLab, NAVER D2SF, Skystar Capital, Startmate, Zeroth, AppWorks, Start-Up Chile, Flat6Labs,
ACE Ventures, AlphaCode, FounderFuel, NXTP), boost true. The watchlist only TAGS/BOOSTS stories that already arrive:
it adds no startups. A private filters.yaml with its own watchlist must add them by hand. 659 tests.
Session 48 (2026-12-03, J7 first list): anvesh/company_lists.py + sources.yaml `company_lists: [{name, url, card,
fields {name, website (default href), country, year}, where {field: regex}, refresh_hours 24, enabled}]`.
parse_cards splits the page at `card`; fields read attributes of the card's opening tag, `href` = first http(s) link
in the card. read_lists: due lists only (state table company_lists, "read" time), robots.txt checked (enrich.Robots),
matching rows -> discovery.enqueue as kind-funding Signals (company, website, link = the company's OWN site, so
enrich_jobs reads that, never the list page), refreshed each read. dry-run: counts due lists, reads none. Pass.lists;
summary "; lists: R read, C companies, M match, A new to discovery[, failed: ...]". Antler checked 2026-12-03 from
the maintainer's machine: robots allows /portfolio, 2.2 MB static HTML (Astro), 1,075 cards in the HTML (38 flagged
"later" but present), data attributes data-ph-capture-attribute-company / data-filter-country / -sectors / -lastround
/ -fundraisingstatus / -year / -fund + <a class="company_visual" href=site>; 1,065 with a site; years 2018-2026 (588
from 2024); India 84 (74 from 2023). Example entry antler, where year >= 2024. Fixture: 4 real cards. Startmate (13
links) and Techstars (70) load most companies by JS -> not usable as-is; Seedcamp / 500 URLs still to find. 667 tests.
Session 48b (2026-12-03, J7 more lists): company_lists formats cards | next_data (items dotted path; fields dotted per
item, json_api dig/next_data) | links (link_pattern, one group = slug; name_from_slug "the-whole-truth" -> "The Whole
Truth"; `skip` slugs; no website). Cards fields gain first:<attr> (first value anywhere in the card). fields all
optional per format (validator: cards needs card + name, next_data items + name, links link_pattern with 1 group);
new field keys slug, stage. Website optional: no website = queued by name + slug (discovery tries the slug first),
link "" (enrich_jobs reads nothing; LinkedIn links only). A list read with 0 companies = failed "page layout
changed?". Probe of ~30 portfolio pages 2026-12-03 from the maintainer's machine (probe_portfolios.sh + _2.py):
USABLE and added to the example: elevation 116 (next_data, Sanity), prime_vp 54 (next_data, Strapi), sparklabs 75
(cards, alt), accel 152 / z47 72 / kalaari 71 / stellaris 53 / speedrun 79 / south_park_commons 30 (links) = 702,
verified on the saved pages. All stages kept (later-stage startups hire juniors more). NOT usable as-is: wrong URL
(404 / generic) Peak XV, Blume, Lightspeed, Chiratae, 100X.VC, Seedcamp, Flat6Labs, AppWorks, AngelPad; JS-loaded
Startmate, Nexus (9), 500, EF, MassChallenge, Venture Catalysts, Plug and Play, Alchemist; SOSV mostly biotech. 674 tests.
Backlog note: Antler 576 + these ~700 -> ~1,250 queued; discovery 20/run = ~7 days; temporary private override
careers.discover_per_run 60 + discover_seconds 300 clears it in ~2-3 days (remove afterwards, as on 2026-11-30).
Schedule 2026-12-03 (private, cron-job.org): every 3 h, 06:47-21:47 IST ("47 6,9,12,15,18,21 * * *"), was 2-hourly
07:47-23:47; private careers.watch_interval_minutes 170 (every run reads every board).
Session 49 (2026-12-03 evening, maintainer's review: "garbage" LinkedIn results): LinkedIn's own people search for
'"Bionomic" founder OR CEO' returned unrelated founders near the maintainer (Pune) and used up his free monthly
search limit. Now enrich.linkedin_links(name, searches, how): ("company", LinkedIn COMPANY search) first, then per
label a GOOGLE search site:linkedin.com/in "<company>" <words> (only profiles naming the company; no LinkedIn search
limit); person_search(person, company): Google site:linkedin.com/in "<person>" "<company>" for 👤 names (exact
profile still wins: YC). settings enrich.people_search google (default) | linkedin (old behaviour); default words
founder (founder OR "co-founder" OR CEO), hiring (recruiter OR "talent acquisition" OR "head of people"), tech
(CTO OR "head of engineering" OR "engineering manager"). contact_line: "LinkedIn: company · on LinkedIn via Google:
founder, hiring, tech". Funding exclude "raise + non-money noun" now allows one word between and adds welfare,
incomes, wages, salaries, productivity, output, yields, efficiency, standards, costs, demand, issues ("could raise
welfare: IFPRI" was sent 2026-12-03); NOT growth / revenue / risk / interest (real raises: "growth capital",
"revenue-based financing", "risk capital"). 46 saved real titles unchanged. 676 tests.
Session 50 (2026-12-04, run #76 failed 06:56 IST): "sendMessage failed: HTTP 400, Bad Request: ENTITIES_TOO_LONG",
"delivered 0 of 16 stories and 14 of 14 jobs". Telegram allows at most 100 entities (links, bold, auto-linked
emails/URLs) per message; since Session 49 each story/job carries ~5-8 links (careers titles, 🌐, LinkedIn company +
3 Google searches, 👤 names), so 16 stories fit in 4096 characters but not in 100 entities. digest.entity_count(text)
(opening tags + emails/bare URLs in the visible text) and digest.fits(current, block, limit): a message is now
packed by length AND by MAX_ENTITIES = 90 (margin of 10), for stories and jobs alike. Nothing was lost: deliver()
remembers only sent messages, so the 16 stories come again next run. 679 tests.
Session 50b (2026-12-04, run 47257713230 at 08:45 IST with Session 50 live): still ENTITIES_TOO_LONG, "delivered 0 of
17 stories". So the cap is NOT 100 entities as counted by entity_count (Telegram's docs give no number: "too many
styled message entities"). Instead of guessing a number: deliver() now reacts to the rejection. If send fails with
ENTITIES_TOO_LONG / "message is too long" / "text is too long", the message is cut at its "• " lines (each story/job
keeps its ↳ lines; _items checks bullets == stories + jobs, else no split) into two halves, each sent the same way,
down to one item; one item still too big goes without its ↳ lines (_bare). Other errors (429, network) are not
split. Each split logs "Telegram said too big (N entities, M chars)" to stderr: read those lines to learn the real
limit, then MAX_ENTITIES can be set to match (fewer rejected sends). 683 tests.
Session 50c (2026-12-04 08:45 IST run 47259310699, green): "Telegram said too big (55 entities, 2229 chars)": rejected
at 55 by our count, so the cap is not a plain entity count (maybe total hidden-URL length; Google News links are long).
Split-and-retry handles it; collect more "too big" lines before tuning MAX_ENTITIES.
Session 51 (2026-12-04, alert-quality review of the 46 jobs sent 2026-12-03/04): 7 were junk, all now dropped, the
other 39 unchanged (replayed against state seen_jobs). 1) roles.VETOES: a family word that means another job when
another word is in the title is ignored: "production engineer" + analyst/test/M&S/manufacturing/media...;
"infrastructure"/"infra" + civil/construction/sales...; "build engineer" + airframe/aircraft/vehicle/hardware...;
"platform engineer(ing)" and cloud engineer/developer/architect/administrator + PRODUCT_PLATFORMS (Veeva, Salesforce,
SAP, ServiceNow, Workday, Pega, Guidewire, AEM, D365, ...; not plain oracle/adobe/dynamics: OCI is infra).
`anvesh explain` prints "ignored 'word': 'veto' in the title means another kind of job" (roles.vetoed_in).
2) gate `clearance` (TitleFilter.check_clearance, locations.clearance_needed, after years, before location): an ad
needing US citizenship / green card / ITAR / TS/SCI / Secret / public trust / polygraph, or UK SC/DV/NPPV / UK
nationals, is dropped unless based_in is that country; a clearance with no country named is dropped unless the
job's location covers based_in. "no clearance required" / "citizenship not required" / "do not need a clearance"
do not count. For the ARiA "Linux Infrastructure Engineer / ISSO" (HN, onsite Madison VA) kind of job.
3) years in a TITLE need no "experience" word (years_asked(summary, title=title)): "SRE/Devops ... - 7 to 10 years".
4) SENIORITY: principle (misspelling), engineer 2/3/4, devops/sre/infrastructure/platform/cloud manager.
Users still add their own drop words in profile advanced.exclude. 710 tests.
Session 51b (2026-12-04, maintainer: "if they are not related to my job profile then why keep?"): roles.NOT_INFRA_PLATFORMS
vetoes "platform engineer(ing)" next to data, visualization, bi, analytics, integration, iam, identity, client,
chromeos, endpoint, desktop, it systems, nlp. So "Data Platform Engineer" is now data only (other_role, dropped for
an infra profile; the old "your pick wins" keep is overridden by this decision). devops / dev ops / sre vetoed by
"process manager" (ITIL process roles). Replayed on the 46 sent jobs: 13 dropped, 33 kept, all infra. Still kept on
purpose: AI Platform Engineer, Cloud & AI Platform Engineer, Storage Platform Engineer, Enterprise Platform Engineer.
711 tests.
Session 52 (2026-12-04): techfundingnews direct /feed/ 403 to GitHub Actions since 2026-12-03 -> private sources.yaml
google_news "site:techfundingnews.com (raises OR funding OR secures)" (23 items/7d, pushed). J4 probe from the
maintainer's machine (~/ats-probe): KEKA hr.keka.com robots.txt "Disallow: / Allow: /careers/";
/careers/api/jobs/default/active = JSON list (41 jobs: id, title, publishedOn, publishedSinceDays, jobLocations
[{city, state, countryCode, countryName}], experience, description, salaryRange, skillNames, jobNumber);
/careers/api/organization/default/careerportalinfo (990 B; name field not seen yet: _keka_name tries common keys,
else job-text check). BUILT: careers._keka (ATS "keka", last in settings careers.ats; job link
https://<slug>.keka.com/careers/jobdetails/<id>; posted = publishedOn; portfolio BOARD_LINKS finds <slug>.keka.com/careers).
Only /careers/ paths are requested (test). Not-found records get Keka tried once (untried, partial).
ZOHO RECRUIT: careers.zohorecruit.com/jobs/Careers is a 2.6 KB JS shell; /jobs/Careers/rss is the same shell (no feed);
robots.txt allows /recruit/Portal.na, ViewJob.na, PortalDetail.na, /recruit/downloadrssfeed: next probe = find the
downloadrssfeed parameters (career site "save search as RSS"). DARWINBOX: /robots.txt answers the SPA HTML (no robots
file), /ms/candidate/careers is a 951 B shell with no script names found: next probe = the JS bundle / XHR it calls;
no public API documented (their APIs need a key + basic auth). 716 tests.
Session 52b (2026-12-04, J4 Zoho Recruit): real tenant selah.zohorecruit.in (careers.zohorecruit.com does not exist:
Zoho answers unknown tenants 200 + "does not exist" page). robots.txt allows /jobs/*, /careers, Portal.na ...;
/recruit/downloadrssfeed and /recruit/sitemapfeed redirect to Zoho SIGN-IN (out); /jobs/Careers/rss needs a saved
search id. /jobs/Careers (1.7 MB) carries the jobs as HTML-escaped JSON in a hidden <input value="[...]"> (records:
id, Posting_Title, Job_Opening_Name, City, State?, Country, Remote_Job, Work_Experience "4-5 years", Job_Type,
Job_Description (excerpt), Date_Opened "2026-08-10", Publish, Keep_on_Career_Site); <title>Jobs at <company></title>.
BUILT careers._zoho (ATS "zoho", after keka): slug = whole host (selah.zohorecruit.in); a guessed slug tries .in then
.com; only *.zohorecruit.(in|com|eu|com.au|jp) hosts. Job link https://<host>/jobs/Careers/<id>/<Title-With-Dashes>.
published = None ON PURPOSE: Date_Opened is a bare recruiter date, often before posting, so freshness counts from
first seen (board watch reads every run). Summary "Work experience: N years." for the years rule. Publish false /
Keep_on_Career_Site false skipped. MAX_ZOHO_BYTES 6 MB. Portfolio BOARD_LINKS finds <host>.zohorecruit.<tld>.
DARWINBOX: still open: non-browser UA gets a 951 B link-preview stub; waiting for the job-list XHR URL from the
maintainer's browser (devtools). Park if it needs a token/login. 722 tests.
Session 53 (2026-12-04): DARWINBOX PARKED (maintainer moved on; resume only with the job-list XHR URL from devtools).
J7 lists added to the PRIVATE sources.yaml (pushed 1783981; robots.txt allows all): peak_xv (links,
peakxv.com/our-companies, 432), nexus (links, nexusvp.com/companies, 40; /portfolio redirects home), three_one_four
(links, 3one4capital.com/portfolio -> /portfolio-companies/<slug>, 64), india_quotient (cards
'class="collection-item-13 w-dyn-item"', name first:id, website href, 122). Not readable: Blume (/startups = fund
filters + Cloudflare challenge script), Lightspeed (no public list), Chiratae (/companies/ 85 websites but "captcha" on
the page: check later), 100X.VC (no list URL). 09:47 IST run: lists 4 read, 658 companies, 572 new to discovery;
discovery 2,063 waiting (incl. not-found companies getting their one Keka + Zoho try), ~57/run -> ~6 days with the
TEMPORARY discover lines; run 9.5 min ~ 1,700 Actions min/month at 6 runs/day: maintainer to check Billing usage;
if tight, watch_interval_minutes 350 (boards every 6 h). clearance gate dropped 13 jobs in its first run.
Fixes from the 09:47 alert: 1) funding exclude (DEFAULT_EXCLUDE + config/filters.example.yaml + private filters.yaml,
whose list REPLACES the defaults): "(across|two|three|new|its...) funds", "for (its|a|the)? <0-2 words> fund",
"raise(s) $N <0-2 words not to/from/by/with/led/via> fund(s)", "raise ... for|to back|to invest in <0-2 words>
startups|founders|companies". Replayed on all 709 seen stories: drops exactly Balderton, Khosla, T. Rowe Price; keeps
"Zepto raises $200M from growth fund Motilal Oswal", "raises $5M to fund expansion". 2) enrich.SKIP adds template
placeholders (name@, firstname.lastname@, email@, you@, example@ ...: "name@rogerhealthcare.com" was shown).
3) company_lists.parse_cards: a card name that is an id ("convin-ai") -> name_from_slug ("Convin Ai"). 735 tests.
Session 54 (2026-12-04, maintainer: digest "congested", wants items clearly apart): settings digest.layout
spaced (DEFAULT) | compact (the old look). spaced: blank line between stories / jobs / region blocks; headline
"• <b><a>Title</a></b>"; meta on its own line "<i>16h ago · techcrunch +2</i>" (digest._headline, used by story_line
and job_line); region heading with an icon ("<b>🌍 GLOBAL</b>", REGION_ICONS); website / emails / LinkedIn / 👤 people
one per line inside a collapsed "<blockquote expandable>" (digest.details; contact_parts / people_parts;
contact_line / people_line keep the compact form). The "↳ ✓ N roles fit you" mark line stays visible. Splitting
(_items) now ends an item at a blank line, so it works for both layouts; _bare drops the details block too. Old
format tests pinned to layout="compact"; new spaced tests. Telegram supports <blockquote expandable> in HTML mode
(Bot API 7.4+). 737 tests.
Session 54b (2026-12-04): digest.MAX_ENTITIES 90 -> 50 (rejected at 55 this morning); stress test (25 stories with full
contact blocks + 20 jobs, fake cap 55): 0 rejected sends, all delivered once. deliver(): a "can't parse entities" /
"can't find end tag" / "unsupported start tag" error on a message with a details block resends it once via
without_quotes() (blocks opened up as "  ↳" lines, the compact look) and logs it; other parse errors fail as before.
Check the 12:47 IST run log for "could not parse" (would mean <blockquote expandable> is refused). 739 tests.
Session 55 (2026-12-04): manual run 47269630641 (10:22 IST): spaced layout accepted by Telegram (no "could not parse").
It re-sent Pangram: "Pangram Raises $50M in Series A Funding" (finsmes, sent 2026-12-03 21:47 IST, words {pangram} +
$50M) vs "Pangram raises Series A to catch AI writing" (gnews, words {pangram, catch, writing}, no amount): overlap
1/3 < title_similarity 0.6, amount rule needs both amounts. NEW dedupe rule (filters dedupe.match_on_company, default
true): same story when both headlines name the same startup (Fingerprint.company = companies.company_name, lowercase,
3+ letters) and their amounts do not disagree (both stated and no overlap = two raises). story_record prints keep
"company"; SeenStories works it out from the remembered title for older records. Replayed on the 710 seen stories:
8 newly merged pairs, all real repeats (Pangram, Talenteo, FoodMarble x2, Olivaw x3, planqc), no wrong merge; the
46-title live sample still gives 33 stories. Also: an empty careers board reads "careers board (Workable), no open
jobs right now" instead of "no roles fit you · 0 open". 743 tests.
Session 56 (2026-12-04 afternoon): runs 12:47 / 15:47 green, no "too big" / "could not parse". Found: GitHub's own
schedule fired late (12:17 IST) on top of cron-job.org -> removed from private radar.yml (workflow_dispatch only);
board watch "383 of 669 due boards read, out of time" -> private settings.yaml watch_seconds 320, watch_workers 8,
watch_max_boards 800, TEMPORARY discover_seconds 300 -> 180 (fresh jobs before backlog; pushed 6335959).
J4 probe 3 (maintainer's machine, ~/ats-probe3): BREEZY <slug>.breezy.hr/json = JSON list (id, friendly_id, name,
url, published_date, type{name}, location{name, city, state{name}, country{name}, is_remote}, locations[],
department, salary, company{name}); TEAMTAILOR <slug>.teamtailor.com/jobs.rss = RSS with pubDate (career.teamtailor.com:
16 items); RIPPLING ats.rippling.com/api/v2/board/<slug>/jobs = {items[id, name, url, department, locations, language],
page, pageSize, totalItems, totalPages}, NO date. robots.txt allows all three. PINPOINT: robots.txt DISALLOWS
postings.json -> not built. BAMBOOHR: vendor tenant redirects home; needs a real company to probe. HOMERUN: HTML only.
BUILT careers._breezy (verify by company.name), _teamtailor (verify by channel title minus "- Jobs", else job
texts; location from any <...location|city|country> child, remote from title/place/remote* tags unless none/false),
_rippling (pages 0..totalPages-1, max 10; published None -> first seen; verify by job texts). ATS order ends
keka, zoho, breezy, teamtailor, rippling. Portfolio BOARD_LINKS for all three. 748 tests.
Session 56b: live check on vendor boards: breezy (3 jobs, dates ok; verified False = vendor board names itself
"Breezy"), teamtailor career (16, verified, "Chicago, United States", exact pubDate), rippling (verified, 200 =
the 10-page cap, mostly the SAME title once per city). _rippling now merges entries with the same title into one
job whose location lists every place ("New York, NY; San Francisco, CA"), so Telegram shows an opening once. 749 tests.
Session 57 (2026-12-04, maintainer: make sure "remote" that is really "remote USA / UK / Europe only" is dropped, and
only entry-level jobs come through). 35-case audit with his real profile found 6 wrong keeps, all fixed:
1) locations.REGIONS "americas" (North America + LATAM). 2) timezones: zone names are now read in three hiring-window
forms only: "CET ±2h" (NAMED_PLUS_MINUS), "EST to PST" / "(EST/PST)" (NAMED_RANGE, GMT/UTC excluded: exact rules
exist), "US time zones" / "European working hours" (REGION_ZONE -> REGION_HOURS); a bare zone name still counts for
nothing (meeting times). 3) locations.residency_required(title, summary): phrases like "must be based / located /
reside in X", "only accepting candidates located in X", "open to candidates based in X", "(legally) authorized /
eligible to work in X", "right to work / work authorization / work permit in X", "X residents / citizens /
candidates only"; X goes through parse_places (unrecognised = ignored, lists with commas / "or" kept whole); the
"... only" form tries shorter endings ("Open to EU citizens only" -> EU). TitleFilter.check_location now = location
line (_check_location_line) + this: drop "the ad says '<phrase>'" when X does not cover based_in / locations; a
sponsored visa lets an onsite job through, never a remote one. Checked for false drops ("must be based in the US or
India", "in our Bangalore office", "10am PST", "overlap with EST"): kept. 4) SENIORITY 2: mid-level, mid level,
mid-senior, intermediate (not bare "mid": "Mid Market"). tests/test_location_traps.py holds all cases. 811 tests.
Session 58 (2026-12-04 evening, maintainer: "filtering is still wrong", "only Adzuna?"). Sent so far: 55 jobs, 40
Adzuna, 15 others (jobicy 3, ashby careers 3, hn 3, himalayas 2, wwr 2, 4dayweek 1, arbeitnow_uk 1): Adzuna is the
only India search, global boards mostly fail location / seniority. Wrong sends: EY "DE-Cloud Infrastructure and
DevOps Engineer-GDSF02" (ad: "industry experience of 6 to 8 years", Senior Technology Lead) and SAP "Platform
Engineering Expert" (12+ years): Adzuna's API description is a ~500-char SNIPPET. NEW anvesh/fulltext.py +
Source.full_text (bool): for NEW jobs about to be sent from such a source, the job's own page (link) is read once
(max 60 a run, live runs only), job_text() = JSON-LD JobPosting description, else visible text cut at "Similar jobs";
check_years + check_clearance + check_location run again on it; a failing job is not sent and is upserted in
seen_jobs as sent+silenced with "dropped": reason (never read again); unreadable page = sent as before. Logged as
"full text: dropped '<title>' (<company>): <reason>". Private sources.yaml: full_text: true on the 5 adzuna_in_*
sources (robots.txt for www.adzuna.in/details/ checked on the maintainer's machine first). SENIORITY 5 adds
"expert". 816 tests.
Session 58b: www.adzuna.in answers 403 (919 B) to a non-browser user agent, robots.txt included -> full_text switched
OFF for the adzuna_in_* sources (no browser disguise, ever). The feature stays for sources that allow their pages.
Adzuna senior leaks (asks below the ~500-char snippet) remain possible; title seniority words still apply.

Session 59 (2026-12-07, freeze triage). Sent 2026-12-03..07: 128 jobs: Adzuna 110 (devops 47, cloud 27, platform 18,
site reliability 13, sre 5), ashby careers 5, hn 3, wwr 3, jobicy 2, arbeitnow_uk 2, arbeitnow 1, himalayas 1,
4dayweek 1. About 34 were IT services / consulting / staffing employers. Maintainer chose to drop those: NEW
profile.avoid_employers (jobs only, whole words on the hiring company's name; funding stories untouched, unlike
avoid_companies). His list lives in private profile.yaml (~65 names + consulting/staffing/recruitment words).
Checked against 7,737 company names in state: no false hits. 818 tests.

Session 60 (2026-12-07, maintainer: "why am I not seeing jobs from other boards / accelerator pages?"). Since
2026-12-03 the careers boards had 402 infra-titled jobs: 275 too senior, 31 asking 4+ years, ~65 other role/location,
30 too old; and ~136 FITTING board jobs were never sent because they were already open (24h rule) when first read.
DECIDED by the maintainer: exception to the 2026-12-02 timing rule for CAREERS BOARDS ONLY (source "<ats>:<slug>"):
NEW pipeline.open_now_jobs: board jobs that pass every check except the 24h rule (gate too_old / stale), never sent
(link or company+title), posted within digest.open_now_max_days (60; undated pass) are sent ONCE in their own
message(s) under digest.open_now_header ("Open now at startups, not new: N"), right after the new jobs, capped by
open_now_per_run (30) and open_now_per_company (3); the rest wait ("open now: X to send, Y waiting" in the summary).
Job boards and searches (Adzuna, remote boards, HN) keep the strict 24h rule. A board's FIRST read is no longer
silent (its fresh jobs are new; older ones go to open now). Private profile.yaml advanced.exclude: non-engineering and
off-profile words (program/product/project manager, marketing, recruiter, sales, partnerships, mechanical/electrical
engineer, manager, full stack, frontend, android, ios, mobile, billing, embedded, firmware, data infrastructure, data
platform ...): of the 136 held board jobs 104 still fit; the 7 earlier sends it would drop were all junk. 821 tests.

Session 61 (2026-12-07). The first open-now batch (25 jobs) was useless to the maintainer: nearly all onsite in
San Francisco / New York / London at $200K+. Cause: city-only locations were "unclear" and unclear places are KEPT,
and open now was shipped without a preview on real data. Fixes: locations.CITIES (~250 tech cities + US and Indian
states) read in JOB locations only (_JOB_NAMES; profile.yaml still takes countries/regions only); names inside a longer
part are found ("San Francisco (United States)", "Boston Area"); "AMER" = americas. NEW digest.open_now_abroad
(false): open-now jobs only when TitleFilter.clearly_mine (location names India / a listed country / a covering region
/ anywhere; unclear or abroad-with-sponsorship -> out). Side effect, intended: city-only US/UK onsite jobs are now
dropped for new jobs too unless the ad offers sponsorship. Private repo: digest.open_now false until a PREVIEW run
(radar workflow input `preview`: dry run, open_now on, watch_interval 0, no state saved) shows a clean list;
profile exclude + "research engineer". RULE: preview any change that adds a new kind of alert before it sends.

Session 62 (2026-12-07): Darwinbox built and REVERTED: every request (Python and curl, maintainer's machine) got
403 "Attention Required! | Cloudflare". Blocked: do not retry.
Session 63 (2026-12-08). Workday job sites (GCCs and large product companies), against the earlier "skip
enterprise ATS" note: the maintainer targets GCCs too, and most use Workday. NEW adapter `workday` (one source =
one company's site): POST https://<host>/wday/cxs/<tenant>/<site>/jobs {appliedFacets, limit 20, offset,
searchText}. Source fields: url (the site as opened), company, searches (default devops, site reliability,
platform engineer, cloud), countries (["India"] -> one facet-list request, then the country facet on every
search; none there -> 1 request total). Keeps "Posted Today/Yesterday" only (day precision; lag_hours 12 in the
private config). No description in the search answer (summary = requisition id). Checked on the maintainer's
machine 2026-12-08: 200 + jobs (nvidia), no robots.txt. Http.post_json added. Private config: 20 companies,
status confirm until the preview run shows each one works.

Session 64 (2026-12-08). Funding stories split over several messages are numbered: first header gets
digest.parts_label (" (1 of 2)"), later ones start with digest.continued_header ("Anvesh: funding, 2 of 2");
PART_ROOM 40 chars kept free per message for it. One message: no numbers. Private config: adzuna_in_platform off
(mostly SAP/Veeva/data platform jobs; its good ones also come via the cloud search). Workday: 4 of 20 sites on
(nvidia, mastercard, salesforce, equifax); the rest got HTTP 429 from GitHub Actions (Workday limits by IP
across its sites) and comcast 422 (wrong site): NEXT = space Workday requests + read a few companies per run.

Session 65 (2026-12-08). Workday pacing: adapter waits Source.request_gap_seconds (4) between ANY two Workday
requests (module-level clock, all sites), and pipeline.workday_turn reads at most SourcesConfig.workday_per_run (4)
due Workday sites a run, never-read first, then longest since last read; the rest are "skipped: waiting its turn".
Private config: 19 sites on, min_interval_minutes 1000 (about daily); comcast off (422, wrong site name).

Session 66 (2026-12-08). company_lists cards: new field spec `text:<class>` (text inside the first element with
that class). Seedcamp (Europe, 326 companies, robots.txt allows all) added in the private config: card
'<div class="company__item mix', name text:company__item__name, website href, year text:company__item__year,
where year 2023+. Page structure from the maintainer's curl (the build sandbox cannot reach it).

Session 67 (2026-12-08). Maintainer: startups are the USP, investor lists were added ad hoc, never swept. NEW
company_lists format `websites` (every <a href> to another site = a company website; VC's own site, social/news
SKIP_SITES and `skip` domains left out; `start`/`end` cut nav/footer; name from link text or domain). NEW command
`anvesh check-lists [--only a,b]`: reads lists now (robots respected, state untouched), prints companies / kept /
sample: run it before turning a list on. Private config: 15 candidate lists (Indian + infra VCs), enabled false
until check-lists shows real companies. Not readable: Essence VC (JS only), Entrepreneur First (no websites, load
more), Kae Capital (no list on /portfolio). Still to fix: yc_hiring keeps only 2025/26 batches (older hiring
companies should go to discovery only, without digest stories).

Session 68 (2026-12-09, maintainer: "few funding stories are irrelevant to me", "a lot of them in morning"). The
09:47 IST run sent 26 stories (overnight backlog): D2C lunchbox, scooter rentals, metals, energy, robotics,
diagnostics, a Tamil Nadu school scheme. Of 26: 6 had a careers board (0 fitting), 16 no board, 4 no name.
DECIDED by the maintainer: hide stories whose board was read and no role fits; stories with an unnamed startup are
noise. NEW filters.yaml story_fit (config.StoryFitFilter, anvesh/story_fit.py), after mark_stories and BEFORE
enrichment (hidden stories cost no lookups): a story with a fitting role is ALWAYS sent (any industry; the 2026-12-02
"no avoid_industries" decision stands); hide_no_fit; hide_unnamed; unknown_board send|match|hide, match = only when
`software` patterns (DEFAULT_SOFTWARE: AI/LLM/agents/inference/GPU, SaaS/software/cloud/devops/developer/API/open
source/infrastructure/kubernetes/observability/database, data infra, analytics, cyber/security, fintech, payments,
apps, web3) hit title+summary. Hidden stories: Pass.hidden (story, reason), remembered in seen_stories like sent ones,
"[dry-run] hidden (...)", summary "; hidden stories: N (reason n, ...)". Defaults all off (open-source users unchanged);
private filters.yaml turns all three on with unknown_board: match. Replay of the 30 stories of 2026-12-09 on headlines
only: 7 sent, 22 hidden. Also companies.company_name: a capitalised "AI" after a name word is part of the name
("Inco AI", "Overland AI", "Mistral AI"; "Swiss AI" stays None); a single lowercase word after "a/an" or another
lowercase non-descriptor word is not a name ("A crypto wunderkind raised" -> None). 853 tests.
Same day, found while checking: runs take 11-12 min against timeout-minutes 12; 4 of 7 runs 2026-12-08/09 were
"cancelled" just after sending (state was saved, nothing lost), and 6 runs/day x ~12 min ~= 2,100 min/month, over the
2,000 free minutes. Private repo: timeout 14, watch_seconds 320->240, discover_seconds 180->90 (~9 min/run).

Session 69 (2026-12-10). Runs moved (2026-12-09) to the PUBLIC runner Adityapradhan14/anvesh-runner (free Actions
minutes): it checks out private anvesh-data with a read-write deploy key (secret DATA_DEPLOY_KEY), runs, pushes state;
public log = counts + failing source names only, full log in anvesh-data state branch last_run.log. cron-job.org
dispatches the runner's radar.yml; its token now covers only anvesh-runner. Confirmed 7/7 scheduled runs green
(~8 min). Budgets raised (private settings.yaml): watch_seconds 420, watch_max_boards 1200 (944 due), discover_seconds
420, discover_per_run 80; runner timeout-minutes 25. Workday: dell OFF (422 then HTML 429 block page, also from home
IP); paypal/redhat 429 = per-IP limit, retried on their next turn (fetch time is recorded before the read).
company_lists: amplify (/portfolio/company, 133) and decibel (/companies, 39) ON; speciale_invest (/portfolioall) and
arkam (arkamvc.com/portfolio) answer 200 with no company links (JS or inner pages), info_edge_ventures
(infoedgeventures.in/companies) 404 to non-browsers, fireside consumer-only: all OFF. Code: websites-format names drop
arrows/marks around link text ("achira.ai →") and a link text equal to the domain is named from the domain
("Achira"); mailchi.mp in SKIP_SITES. 854 tests.

Session 70 (2026-12-10). Source.story_where (json_api): records that pass `where` but fail story_where get
Signal.queue_only: run_pass keeps them out of roundups/filters/stories, enqueue still queues their company, so
their careers boards are discovered and watched. yc_hiring: where {status: ^Active$}, story_where {batch:
"2025|2026"}: older YC companies still hiring (~1,000+) feed discovery without digest stories. 856 tests.

Session 71 (2026-12-10). Investor-list sweep. check-lists on all 26 lists: 25 OK; unusual now 403 (off,
private config). New candidates tested (robots respected): Blume, Chiratae, Battery disallow in robots.txt;
BVP, Redpoint, First Round (12), Lightspeed (no list page), 100X.VC (404) not readable; ADDED khosla (websites,
115), felicis (websites, 205), index_ventures (links, 336). websites names: "(opens in new tab)" notes removed and
any domain-like link text ("vark.io/") is named from the site's domain. 857 tests.

Session 72 (2026-12-10, maintainer: cover investors in India, US, Europe, Middle East, not ad-hoc picks). NEW
`anvesh scout-lists [--region IN|US|EU|ME|IL] [--candidates FILE] [--out scouted_lists.yaml]` (anvesh/scout.py):
per investor home page (robots.txt respected, Http per-host gap, state untouched): portfolio-looking links on the
home page + guesses (/portfolio, /companies ...), each read once and tried as `websites` and as `links`
(/<part>/<slug>, pagination words dropped); best reading with >= 15 companies wins and is written as a
company_lists entry with enabled: false (a person checks the sample first). Investors already in company_lists /
portfolios are skipped by domain. config/vc_candidates.yaml: 214 investors (IN 53, US 71, EU 54, ME 22, IL 14).
862 tests. First sweep IN (2026-12-10): 53 investors -> ok 15, robots 16, no list 17 (mostly JS-built pages:
Orios, Lightbox, Waterbridge, Upekkha, Beenext, Omnivore, YourNest, Java, IPV), unreachable 5. Placeholder link texts
("Text Link", "Know More", "Talk to us") now named from the domain; Physis removed (domain parked). 863 tests.
Same day: vc_candidates.yaml batch 2 (146 more, `batch: 2`; `scout-lists --batch 2`): Indian angel networks,
incubators (IIT/IIM, T-Hub), corporate VCs (NVentures, Cisco, Intel, CapitalG), infra/security seed funds, SEA,
Canada, Australia/NZ, Japan/Korea, more Europe and Middle East: 359 candidates. Link text "Blog" is generic (Zerodha
on Rainmatter); forms.gle skipped. 865 tests.
Full sweep result (2026-12-10, both batches, all regions): ~360 investors -> ~128 readable lists added to the private
config (left out after looking at samples: Vertex Israel (nav links), Heartcore (stealth slugs), Peak Capital
(/founders lists other VCs), btov (press links), IITM Pravartak (events)). "Visit X" link texts named X. 866 tests.
Discovery queue is now ~10k+ companies: next work is parallel discovery (find_board per company in worker threads;
Http keeps the per-host gap), and raising discover_seconds while minutes are free.

Session 73 (2026-12-10, maintainer: "do what Antijob / Backdoor do: know when a VC funds a company"). Portfolio
newcomers are funding stories: company_lists state keeps `members` (website domain, else slug, else name); a member
new since the last read becomes Signal "<Company> gets backing from <Investor>" (summary/tag "new in <Investor>'s
portfolio", published = now). First read with members = record only; > max(15, 25%) new at once = "reshuffled",
recorded, not sent; a name that left and comes back is not new. read_lists now runs BEFORE dedupe (pipeline), so a
newcomer also in the news merges into the news story (no tag), and story fit / careers marks / founder contacts
apply as for any story. CompanyList `label`, `announce` (default true). Summary: "N new in portfolios". 871 tests.

Session 74 (2026-12-11). Parallel discovery: careers.discover_workers (default 4, max 16) threads look up queued
companies at once (discovery.py). Each thread takes the next queue position under one lock (the time budget is
checked there, so no new company starts after discover_seconds; ones already started finish); company_boards
writes go through a lock (_Locked); probed/found are reported in queue order. Http's per-host gap already held
across threads (watch). Limit to expect: shared API hosts (Greenhouse, Ashby: every slug guess) at the 1 s gap,
so ~0.3-0.5 companies/s, not workers x. Before: ~110 per 900 s run, 13,278 waiting (2026-12-11). Private settings
for the backlog: discover_workers 6, discover_per_run 1000, discover_seconds 1800; runner timeout-minutes 60.
discover_workers 1 = old behaviour. 874 tests.
Same day: Workday 429s (2026-12-11 06:47: barclays, citi, deutschebank, hp, all on the FIRST request, so the
runner's shared IP is limited, not our pace; 21:47 had 0, 18:47 had 2). Pace left as is. collect() now puts the
old source_fetches record back after a Workday "HTTP 429" (_undo_fetch), so workday_turn picks that site first next
run instead of a cycle later (its jobs would pass the 24h rule). Other errors (500, 422) still use the turn. 875 tests.
Session 75 (2026-12-12). Telegram retry. The 2026-12-11 21:47 run failed only at delivery: sendMessage got
"[Errno 104] Connection reset by peer", 0 of 1 jobs delivered, run exit 1 (the job went out at 06:47 next run).
Telegram._post now tries each message up to 3 times: network errors (httpx.TransportError) and 5xx after 3 s,
then 10 s; 429 waits Telegram's parameters.retry_after (up to 60 s, longer = raise, next run sends it). Other 4xx
are not retried (deliver() still handles too-big / can't-parse). A reset after Telegram took the message can send
it twice: accepted, rarer than a lost run. 881 tests.

Session 76 (2026-12-13). Board watch priority. The 2026-12-13 run: "watch: 996 of 2257 due boards read, out of
time", 29,723 jobs read, 18 fit; discovery adds ~158 boards per run, so reading every board each run cannot last.
watch.is_priority: a board is read every watch_interval_minutes if pinned (watch_companies), never read, first read
in the last watch_new_days (7; new / newly funded), or showed a role that fits in the last watch_hot_days (30);
every other board at most every watch_cold_interval_minutes (1440 = once a day; 0 = no tiers, the old behaviour).
Due boards: priority first, then least recently read. watch.mark_fits (pipeline, after filter_jobs) stamps "fit" on
source_fetches "board:<ats>:<slug>" for boards read this run with a kept job or one dropped only by too_old / stale.
No backfill: boards get "fit" as they are read. Summary: "watch: N of N due boards read (N first time), N priority
due, ...". Private config (maintainer, same day): workday_barclays / deutschebank / nvidia / workday off (429 every
run, enterprises), speedinvest list off (403). 886 tests.

Session 77 (2026-12-15). Board priority fix. The 2026-12-15 12:47 IST run: "watch: 922 of 3048 due boards read,
2732 priority due, out of time"; discovery 4 waiting (backlog cleared). Cause: "new" meant "first read in the last
watch_new_days", and the investor-list backlog (Dec 11-14) had just been read for the first time, so almost every
board was "new". Now "new" = its company was in a funding STORY in the last watch_new_days: discovery.enqueue sets
board_queue `fresh` (run time) for story companies (news, portfolio newcomers, new YC hiring-list entries); company
list rows never set it. watch.is_priority takes the board_queue record (queued). Never-read boards stay priority
(read once). No backfill: `fresh` appears as stories arrive (36 h window), so expect "priority due" to drop to
pinned + hot (fit, 30 d) + never read + ~a week of story companies on the first run. 887 tests.

Session 78 (2026-12-15). (a) WEBSITE CHECK tried and NOT kept: found rate by queue source was 42-48% for US
investors (8VC, IVP, Index), YC 41%, Indian 6-23% (We Founder Circle 6%, Indian Angel Network 7%, Peak XV 23%);
11,201 not found vs 3,679 found (keka 137, zoho 34). Built sitecheck.py (homepage + careers pages -> a link to a
job system we read), live test from the maintainer's machine: 0/40 Indian not-found companies, 1/40 others
(Inworld, Ashby). Of the 40 Indian sites: LinkedIn linked on 30, 18 no careers page, careers pages = email or
LinkedIn; one ATS (anscer: Zoho Recruit on its own domain career.anscer.com), Reczee 1, careerspage.io 1, Google
Forms 2. Conclusion: slug guessing already finds what is findable; early Indian startups hire via LinkedIn
(off-limits). Patch not pushed; do not rebuild. (b) LIST NAMES: company_lists.clean_name (parse_page, every row
with a website). " # " tag lists cut first ("Youappi # Ad # Asia M&A" -> Youappi); words are cut back to the
longest leading words found in the domain stem ONLY when the cut part is list junk (LIST_JUNK: #, (, Acquired,
Exited, Closed, IPO, M&A, Fund N): "Brysk Fund 2 Acquired Exited Closed" -> Brysk, while "Sova Health" /
"Outbound Aerospace" stay whole (a first version cut those: checked on the live queue, 1,189 of 14,884 names).
No Latin letters ("タイミー") or a 3+ word tagline with no word in the domain ("Payroll API for LatAm") -> name
from the domain (Timee, Palenca). Queue keys come from names, so cleaned names enter the queue as new companies
(fresh slug guesses); old junk-name records expire with state.retention_days. 888 tests.

Session 79 (2026-12-15). Company-fit ranking, part 1: DATA ONLY (no message yet). Why: early startups (above all
Indian ones) often post no job Anvesh can read, so a daily "Founder picks" list of founders to contact is the
way to reach them. Recorded now: board_queue `about` (headlines + summaries of the company's funding story, one
line, <= 400 chars) and `region`, set with `fresh` (story companies only); source_fetches "board:<ats>:<slug>"
`eng` (engineering roles on the board: any family but design/product/sales/support), `mine` (up to 5 titles in
the user's role families at ANY level: Senior DevOps = an infra team), `roles_at` (watch.mark_roles, after
mark_fits). Maintainer's profile.yaml gained stack: [kubernetes, docker, terraform, aws, linux, github actions]
(unused until part 2). 890 tests.

Session 80 (2026-12-15). CNCF LANDSCAPE as a company list. landscape.cncf.io/data/full.json (4 MB, robots.txt
none = allowed, page meta index/follow): 2,460 products in `items`, and `crunchbase_data` = an object keyed by
Crunchbase link with 1,152 companies (name, homepage_url, country, num_employees_max, company_type, description).
The GitHub landscape.yml has only product sites + Crunchbase slugs (ansible.com for Red Hat): not used. NEW list
format `json` (company_lists.parse_json; `items` may be an object: its values); fields size / kind / about;
list rows' `about` (and yc-oss one-liners: any funding signal's summary) stored on board_queue for ranking.
Example + private config: where kind ^for_profit$, size ^(|5|10|50|100|250|500)$ (unknown size kept), weekly,
announce false. 892 tests.

**2026-12-17 crash fix + optional steps.** The 06:47 IST run crashed in enrich_company: the website-label dict built
"linked from <host>" eagerly, so a list company with a given website and no article link hit registered_host(None)
and the run sent nothing (state not saved, no jobs lost). Fixed (lazy label; registered_host(None) -> ""). Then
pipeline.optional_step: portfolios, board_watch, mark_fits/mark_roles, roundups, company_lists, full_text,
careers_marks, story_fit, contacts (per company in _Lookups.contact too), enqueue, discovery, open_now now fail alone:
traceback to the private log, `FAIL step:<name>: ...`, the run goes on with an empty result. Core steps (collect,
filters, dedupe, sector, job filter, delivery) still fail the run. After delivery + state save, any step failure =
exit 3 so the runner's alert fires; runner alert text names the crashed steps ("jobs were still sent"). 896 tests.

**2026-12-17 board watch speed (Session 82).** Every run said "out of time" (due 1,269 -> 2,994). Measured on the
12:47 IST state: all ~600 priority boards were read within 3 h (tiers work), but ~300 cold boards were 24-48 h unread
(205 Ashby), so their new jobs could miss the 24h rule. Cause: one thread per job system behind the 1 s host gap;
Ashby 421 boards / 420 s (gap-bound, 1,392 boards), Greenhouse 213 (2 requests a board). Added http.host_gaps
(per-host gap) and careers.watch_threads_per_ats (N interleaved chains per job system; they share the host gap).
Private: ashby 3 threads @ 0.4 s, greenhouse 3 @ 0.25 s (Greenhouse documents its Job Board API as cached, not rate
limited; Ashby publishes no limit for its posting API). Bug fixed on the way: a 429 made the board function return
None, so watch marked the board READ (12 h unseen) and discovery cached "no board" for 30 days. Now Http remembers a
final 429 per thread (throttled); watch stops that job system for the run, the board stays due ("429 from ashby
(stopped for this run)" in the summary); find_board returns None without caching. 900 tests.
CHECK next runs: watch line without "out of time" (or due falling), no "429 from"; cold boards read within ~12 h.
Result 2026-12-18: 12:47 IST read 2,071 of 2,071 due boards, no 429, ~14.5 min (private watch_max_boards 2500).

**2026-12-18 per-source review (Session 83).** 304 jobs sent since Dec 3; since Dec 9 (filters settled) 137:
Adzuna 105 (77%, mostly MNC/GCC roles, few startups), greenhouse 8, ashby 7, keka 4, recruitee+teamtailor 5,
jobicy+arbeitnow 6, HN/WWR/himalayas/4dayweek/workday 0-1 each. Senior/years leaks since Dec 9: 0. Decisions: keep
security-infra titles (DevSecOps internship); keep Adzuna but in its own message; keep quiet sources (cheap). Built:
digest.board_job_sources (source-name prefixes) + board_jobs_header: those new jobs go in their own message after the
other new jobs (private: [adzuna, workday]). Private profile: excludes sap, iam, identity, cpq, oracle ebs/fusion/apps,
salesforce, servicenow (dropped 10 of 309 sent, all ERP/IAM); avoid_employers + unisys, kyndryl (7 Kyndryl jobs had
leaked). 903 tests.

**2026-12-18 YC job pages (Session 84).** Jack & Jill sent YC/Indian startup internships and entry-level jobs
Anvesh never saw (traced 11: none were dropped by filters; all missing from sources). YC: Anvesh read YC's hiring
list (yc-oss, 1,472 companies) only to look for other careers boards, never YC's own jobs page. Probe 2026-12-18:
ycombinator.com/companies/<slug>/jobs has data-page="{props: {jobPostings: [{title, url, location, type,
minExperience, visa, salaryRange, skills, createdAt, companyName ...}]}}"; robots.txt allows it (only
/companies?* disallowed), no crawl-delay. Built: careers._yc ("yc" job system; Internship type -> "(Internship)" in
the title; Type/Experience/Visa/Role/Skills in the summary so the years + location rules read them); WATCH_ONLY_ATS
{"yc"} (discovery never guesses it); Source.yc_job_pages: board watch reads the YC page of every item of that
source (needs fields.slug); WatchCompany.pinned (False for YC: normal priority/cold schedule, not every run);
unsent_jobs dedupes company+title within a run too (YC page + Ashby board = sent once). Private: yc_hiring
yc_job_pages true, watch_threads_per_ats yc 2, host_gaps www.ycombinator.com 0.5. Also private keep words:
kubernetes, observability, cloud support engineer (tested on dropped jobs since Dec 11). 909 tests.
First run (17:15 IST manual): "429 from yc" after 68 pages at 2 threads x 0.5 s (the stop worked; regular boards
were simply not due 88 min after the last run, not starved). Added careers.watch_cold_interval_per_ats; private now
yc 1 thread, gap 2.0 s (~210 pages a run), yc cold 4320 min (3 days, ~80 a run); fitting YC boards stay priority.
India/remote jobs found late still go out once as open-now. 910 tests.
CHECK: no "429 from yc"; the 1,472 YC boards get their first read over ~7 runs; YC jobs in alerts.
NEXT (sources plan): job-alert email reader (LinkedIn/Naukri/Internshala/Wellfound/Instahyre alerts in Gmail,
user's own inbox: no scraping), then the missing Indian ATS (Spyne/Circles/NetApp/Akamai had "no board"), then
Founder picks, then applied/skip buttons.

**2026-12-22 job-alert emails (Session 85).** NEW adapter `email_alerts` (anvesh/adapters/email_alerts.py): the
user's own Gmail over IMAP (imap.gmail.com, app password; env GMAIL_USER + GMAIL_APP_PASSWORD, spaces stripped,
never printed), All Mail selected READ-ONLY, BODY.PEEK fetch (nothing marked read), only messages FROM `senders`
received in `lookback_hours` (36; IMAP SINCE by day, then by Date header), at most 60 a run. Each link matching
`link_pattern` (group 1 = job id) is one job, link = `link_template` with the id (tracking redirects -> plain job
page, so seen_jobs/reposts work); title = longest link text for that id; company / location = the next text
lines; published = email time (24h rule). Plain-text alerts: blocks of lines ending in a URL. check-sources on such
a source logs in and prints jobs found + 2 samples. Example linkedin_alerts (enabled false). Parsers built from a
LinkedIn-shaped sample, NOT a real email yet: check on real alerts (Naukri / Internshala senders and link patterns
still to add from the maintainer's inbox). Runner radar.yml passes the two secrets. 930 tests.
SKIPPED by the maintainer the same day ("I already get the emails, it's double"): code stays, no private source;
turn on only if alert emails get too noisy to read.
**2026-12-22 Founder picks (Session 86, company-fit ranking part 2).** anvesh/picks.py + settings `picks:`
(PicksSettings, enabled false by default). Candidates: board_queue `fresh` in window_days (14). Score: infra_words
in `about` (+2 each, max 6; a word inside another hit counts once), profile.stack words (+1, max 3), board `mine`
infra titles (+3, +1 more each, max 6), a fit stamp within fit_days (+4), `eng` (+1, 5+ = +2), region IN (+2),
team_size <= small_team (+1), company_info people (+1). Needs an infra signal; left out: eng > max_eng (30) or
team_size > max_team (200) (big companies: founders don't answer), profile avoid_* (avoider), picked within
repeat_days (30), score < min_score (4); one board counts once. Sent once a day by the first run at or after
after_utc_hour (4) in its own message after the alerts (__main__.send_picks; state table picks_sent: per company
`picked`, record "day" = date; no picks = day still marked). Each pick: linked name (funding article / YC page), why,
careers board + engineering roles, up to 3 infra titles, contacts via enrich _Lookups + digest.details (HARD RULE
emails). A crash is step "picks" (exit 3 after delivery). NEW `anvesh preview-picks [--show N]`: ranked list from
saved state, no lookups, nothing sent. Preview on 2026-12-22 state: 74 candidates; top Dedalus Labs, SF Tensor,
Tinfoil, Ajax, Plaud (before the big-company cut: Perplexity, SpaceX, Databricks, ClickHouse). Few Indian picks:
716 of 772 fresh companies are GLOBAL (mostly YC). 935 tests.
**2026-12-22 applied/skip buttons (Session 87).** anvesh/buttons.py, settings digest.job_buttons (false default).
Job messages get inline_keyboard rows [✅ <company>] [⏭ skip] (label: company, + title when the message has 2+ jobs
at that company; max 40 rows); callback_data "a:<id>" / "s:<id>", id = sha1(normalised link)[:12] (64-byte limit).
deliver(keyboard=) builds each message's (and each split half's) buttons; send(text, markup). Telegram.send
reply_markup (last chunk) and Telegram.call(method, data) (one try, token never in errors). After a job's message
went out: state job_buttons id -> link/title/company/source/label. No server is always on, so the NEXT live run
(first thing in cmd_run) calls getUpdates (allowed_updates callback_query, offset in state `telegram`), records taps
in state `tracker` (status applied|skipped), answers the query (usually "too old": ignored) and edits that row to one
"✅ applied · <label>" / "⏭ skipped · <label>" button (callback "done", ignored). Other chats' and unknown taps
skipped; failure = step "buttons" (exit 3 after delivery), taps wait at Telegram (24 h). Needs no webhook on the bot.
NEW `anvesh tracker [--days 30]`: applied jobs + per source group (adzuna, careers boards (<ats>), others)
sent / applied / skipped. 941 tests.
2026-12-22 watch finding: workers = watch_workers + extra threads (8 + 5 = 13) < 19 chains (14 job systems + extra
Ashby/Greenhouse threads); longest chains start first and never end inside watch_seconds, so small systems (Workable,
Lever, Gem ...) were starved and 6 more Ashby threads made it worse (423 vs 685). watch_workers max 8 -> 32; private 24.
Ashby itself is slow (~6 s per board per thread on 2026-12-22 18:47 IST: 371 boards in 720 s on 3 threads).
Other 2026-12-22: watch threads ashby 6 / greenhouse 4 (private), exclude presales, avoid MyCareernet, Monk's Hill off.

## Next
Handoff 2026-12-21 (claude.ai chat, patches via git am). Start here:
0. [BUILT 2026-12-21] "Member of Technical Staff"/MTS no longer counts as Staff level (a replay rescued ~75 infra
   titles: Perplexity, Fireworks, Modal, Cohere, YC companies); any "manager"/"mgr" title is seniority 5; job_fingerprint
   drops board words at the end of a company name (India, Pvt, Ltd, Careers ...) so Adzuna repeats are one job.
   Private profile: exclude electrical, instrumentation. Check the next runs: MTS infra jobs arriving, no repeats.
1. Watch and discovery are "out of time" every run (2026-12-21 01:17 UTC: 1,988 of 2,289 due boards read; discovery
   2,270 waiting) at ~16 min a run. Decide: more budget (public runner, minutes are free) or fewer cold boards.
2. Company list monk_s_hill_ventures: "no companies found (page layout changed?)" -> fix or drop.
3. [BUILT Session 85, SKIPPED by the maintainer] Job-alert email reader: code only, no private source.
4. Careers systems for "no board" companies (Spyne, Circles, NetApp, Akamai): find what they use; add the most common.
5. [BUILT Session 86] Founder picks: private settings picks.enabled true after the maintainer's OK on the preview.
6. [BUILT Session 87] Applied/skip buttons: private digest.job_buttons true. After ~2 weeks: `anvesh tracker`
   to cut sources that never lead to an application.
7. Careers systems for "no board" companies (item 4).
Done 2026-12-18: YC job pages in board watch (yc job system, yc_job_pages, watch_cold_interval_per_ats), job-board
   jobs in their own message (board_job_sources), per-host gaps / 429 never a read, optional_step wrappers.
Handoff 2026-12-15 (end): 0'. Check the 15:47 IST run (Session 77: priority due in the hundreds, no "out of time",
   0 failed). 1. COMPANY-FIT RANKING part 2 (after ~2-3 days of part-1 data): candidates = board_queue `fresh`
   in the last picks.window_days (14) + boards with eng > 0; score: profile.stack words and infra terms (cloud,
   devops, kubernetes, GPU, AI infra, developer tools, observability ...) in `about` + `mine` titles, eng > 0,
   a fit lately, region IN / remote, team <= 50, founders known (company_info people); require some infra
   signal. Daily Telegram "Founder picks": top picks.count (5) once a day at the first run after
   picks.after_utc_hour (4 = the 09:47 IST run), each: why it scored, funding link, board link + eng count,
   founders/LinkedIn/emails via enrich _Lookups + digest contact_line/people_line (email HARD RULE); state
   table picks_sent: not again for picks.repeat_days (30). All in settings `picks:`. [CNCF Landscape DONE Session 80]
Handoff 2026-12-15: 0''. [BUILT Session 77] Check the next runs: "N priority due" far below 2,732 and no
   "out of time" on watch. Private settings: discovery backlog is cleared (4 waiting), so discover_per_run 200,
   discover_seconds 420, discover_workers back to default, runner timeout-minutes 40; drop the TEMPORARY comment.
   Also: earlier runs' logs printed no summary line via `gh run view --log` (only the newest did): find out why;
   and which 3 sources failed in the 2026-12-15 06:47 UTC run. Then company-fit ranking, then CNCF Landscape.
Handoff 2026-12-13: 0'. [BUILT Session 76] BOARD PRIORITY. Check "N priority due" and that
   "out of time" goes away on watch within a day; the 2026-12-13 run read 996 of 2,257 due. Next big item: company-fit
   ranking (skills in profile.yaml vs company category; daily "Founder picks"), then CNCF Landscape as a source.
Handoff 2026-12-10 (claude.ai chat, patches via git am). Start here:
0. [BUILT Session 74] PARALLEL DISCOVERY. Check: "discovery: N looked up" well above ~110, "waiting" falling from
   13,278 (2026-12-11 06:47 run), run time under the runner timeout. When waiting is near 0: private settings back to
   discover_per_run 200 / discover_seconds 420 and runner timeout-minutes 40.
1. Check the first runs with the new budgets: watch "N of N due boards read" (no "out of time"), discovery ~60/run
   and "waiting" falling from 2,716, run time well under 25 min. Remove the TEMPORARY discovery comment once waiting -> 0.
2. [DONE Session 74] Workday 429: blocked sites keep their turn. If one site 429s many runs in a row, turn it off
   (like dell) rather than slowing every site.
3. Per-source junk review from a week of real alerts (relevant vs junk per source); cut junk sources.
4. [DONE Session 70] yc_hiring story_where (private config: move batch from where to story_where).
5. [Sweep 1 DONE Session 71] More investor lists: next candidates to test the same way: Matrix US, Insight, Accel US
   (accel list is global?), Elevation done; Indian: Chiratae/Blume blocked by robots; 100X.VC needs its real page.
Older handoffs below.

Handoff 2026-12-03 (claude.ai chat, patches via git am). Start here:
J. Job board triage 2026-12-03 (maintainer's list of ~170 boards/ATS + accelerators). Decided:
   J1. [DONE Session 46] 4dayweek.io: free public no-auth JSON API (api/v2/jobs, posted_at, company.website, 60 req/min, listings
       appear up to 48 h late -> lag_hours 48). Example source `fourdayweek` added (config only). Live check pending.
   J2. [BUILT Session 46, waiting for the maintainer's key] Adzuna: official free key (app_id + app_key), India covered (/jobs/in/search), `created` date, max_days_old,
       sort_by=date. Terms (developer.adzuna.com/docs/terms_of_service, read 2026-12-03) PERMIT personal job search;
       commercial use needs a licence; attribution: label listings "Adzuna" linked to the local Adzuna site. Legal
       route to the Indian volume of boards we cannot read (Naukri, Indeed ...). Needs code: keys as request params
       from env (never in http_cache state, logs or check-sources output). Maintainer registers a key first.
   J3. [DONE Session 47] Watchlist: add accelerators missing from DEFAULT_WATCHLIST: AngelPad, SparkLabs, MassChallenge,
       Startupbootcamp, Startup Wise Guys, Venturelab, StartupYard, SpinLab, NAVER D2SF, Skystar Capital, Startmate,
       Zeroth, AppWorks, Start-Up Chile, Flat6Labs, ACE Ventures, AlphaCode, FounderFuel, NXTP; "500 Startups" as a
       word for 500 Global. Their portfolio job boards are mostly Getro (403) -> not read.
   DECIDED 2026-12-03: sources are enough for now (42 jobs fit after Adzuna). Freeze new sources ~1 week; judge from
   real alerts (relevant vs junk per source), cut junk sources, add only to fill a gap the data shows. Exceptions
   worth doing: Indian ATS (J4: Keka, Zoho Recruit, Darwinbox first) and accelerator PORTFOLIO LISTS (J7).
   J7. [Antler DONE Session 48; others: check one by one] Accelerator portfolio lists -> board_queue (more startups, like yc-oss): per accelerator, check on the
       maintainer's machine for a public portfolio list (robots allowed, readable without a browser, no bot wall);
       company name + website -> discovery -> board watch. Getro job boards stay out (403).
   J4. More ATS for careers detection (Indian first: Keka, Zoho Recruit, Darwinbox) (startups use them): Breezy HR, BambooHR, Teamtailor, Pinpoint, Rippling,
       Homerun. Verify each public endpoint on the maintainer's machine first. Skip enterprise (Workday, iCIMS,
       SuccessFactors, Oracle, Avature, Eightfold) and agency tools (Bullhorn, CEIPAL, Manatal, Recruit CRM, Zoho).
   J5. Jooble: free key by form; a competitor claims 500 lifetime requests per key. Apply, confirm the real limit
       before building.
   J6. Maybe later: Working Nomads (public JSON), Hasjob (Indian startup board, check if alive).
   OUT: LinkedIn, Naukri, Indeed, Glassdoor, Foundit, Wellfound, Instahyre (403), Apna, Shine, TimesJobs, Internshala,
   ZipRecruiter, Monster, Dice, Built In, Levels.fyi etc.: no public API, terms forbid automated reading or bot
   protection -> never. Government / nursing / retail / academic / clearance / country-only non-tech boards: not
   relevant to the profile. Already covered: Remote OK, WWR, Himalayas, Jobicy, HN, YC, arbeitnow, 8 ATS.
H2, H3, H5 DONE in Session 43b (H5 = crunchbase_news 403); H4 DONE in Session 43c. H1 applied 2026-12-03.
H1. Board watch cost: private settings.yaml careers.watch_interval_minutes 240 (the fallback from Session 34; boards
   were already read only every ~3 h because of "out of time"). Expect ~250 due per run, runs ~4 min, ~1,100 min/month.
H2. Investor-as-founder: FarMart showed "Lars Bo Bertram CEO" (CEO of IFU, the Danish investor). Get the sentence from
   the yourstory article on the maintainer's machine, then extend people.py's other-company checks to cover it.
H3. YC founders: ycombinator.com/companies/<slug> lists the real founders (name, title, LinkedIn). Save one page on
   the maintainer's machine, check robots.txt and where the founders sit in the HTML/JSON, then read them there
   ("found on ycombinator.com") instead of sentence patterns.
H4. Wording: yc_hiring companies are NEW TO THE HIRING LIST, not newly funded (Tinfoil, Cactus: Spring 2025), yet the
   header says "N newly funded startups". Label them (e.g. "YC, hiring") or count them separately in the header.
H5. Find which source failed in the 2026-12-03 runs ("1 failed") and why.
C1. Cutshort: PARKED 2026-12-03 (with C2 Hirist). One daily rebuild = ~56 new jobs, ~1 junior infra title, from a
   staffing agency; a ~24h sitemap lag works against the timing USP. Re-count only if India job yield stays near 0.
   Earlier findings, kept for reference: listing pages are
   USELESS for the 24h rule: /jobs/devops-jobs shows a fixed 50 of 951 live jobs, posted Oct 5 - Nov 30 (0 in 48 h);
   queryKey ["jobListData", "devops-jobs"] takes no sort/page parameter. So cutshort_devops is NOT added to the
   private config (example stays as a format: next_data sample). remoteType words: remote_not_okay, remote_only.
   sitemap_jobs.xml: 8.4 MB, 45,258 job URLs, lastmod = edits (5,022 "changed" in 24 h), newest lastmod
   2026-12-01T23:29Z when read 2026-12-02 16:25Z and unchanged 11 min later -> looks rebuilt about once a day.
   Job pages carry a schema.org JobPosting (ld+json): title, datePosted (= posted), description, skills,
   experienceRequirements.monthsOfExperience (96 = 8 y), hiringOrganization.name (the POSTER: agency VY Systems,
   not client Mphasis; identifier.name same), jobLocation.address.addressCountry IN + addressLocality,
   baseSalary {currency INR, value.minValue/maxValue, unitText YEAR}, employmentType, validThrough.
   Plan if the yield is real: generic adapter `sitemap_jobposting` (kind job): read the sitemap (ETag), remember
   every URL in a state table (first run silent: record only), each later run only NEW URLs; guess the title from
   the URL slug and drop with TitleFilter.decide before any page fetch; fetch at most N pages per run (per-host gap),
   read JobPosting -> Signal (published datePosted, summary "Experience: N years. " + description, location from
   addressCountry, remote from jobLocationType TELECOMMUTE, salary as stated). lag_hours ~24 if the sitemap is
   daily. Probe files on the maintainer's machine: ~/cutshort-probe/urls_now.txt (2026-12-02 21:54 IST).
C2. Hirist (parked): only if Cutshort is not enough — check whether the page's own job API answers without login
   or bot checks (rules: no bypass, robots allowed).
D. News feeds, checked 2026-12-02 22:00 IST from the maintainer's machine (/tmp/feedcheck.py: status, items, newest
   age, funding-looking titles): latamlist 200, newest 17h, 9/10 funding -> ADDED (rss, region LATAM). Via google_news,
   Google News 7d (2026-12-02): techpoint_africa 14, kr_asia 15, ctech 54 items (mostly raises) -> ADDED (enabled);
   menabytes 0 -> stays enabled: false (direct feed's newest item is from 2025). All 4 added to the private config.
   Note: check-sources on the code repo needs --config with sources.yaml; the example is sources.example.yaml.
   Skipped: laffaz (fresh but 1/50 funding), strictlyvc (feed stale since 2020), nextbillion (not funding news),
   disrupt_africa (stale, as in FS2), techcrunch startups category (inside techcrunch/feed already).
   Part 2 (2026-12-02 22:05, /tmp/feedcheck2.py): startuptalky was already a source (fresh, 2/15 funding). ADDED
   indianstartupnews (/feed 404 -> google_news, 32 items/7d), business_standard (RSS 403 -> google_news, 20/7d),
   livemint (direct feeds ~0 funding -> google_news, 75/7d). Skipped: PitchBook (RSS 403 bot check; Google News 8/7d,
   mostly fund closes, which the funding filter drops anyway). Many Indian raises appear in 4-6 outlets (Astrobase):
   dedupe merges them, the extra outlets mainly add small deals and earlier publish times. D DONE.
E, F, G below are unchanged (A, A2, B, D done 2026-12-02).

Handoff 2026-11-30 (claude.ai chat, patches via git am). Done today: seen refresh, board watch (1b a-e), HN who is
hiring (1c), VC portfolios (2: a16z + greylock), watchlist + Inc42 roundups (3), Himalayas (4, first part).
Start the next session here, in this order:
A. Check how the live state settled: discovery waiting -> 0, portfolios waiting -> 0, run time back to ~4-5 min,
   Actions minutes used this month (Settings -> Billing). If tight: lower watch_max_boards / cron to every 3 h.
B. Google News site: queries (finsmes, eu_startups, tech_eu, devops_com) returned 0 items for 1-2 days over the
   US Thanksgiving weekend; re-check on a weekday (newest item date per site). If still stale, disable them.
C. Item 4 rest: Indian job boards (Cutshort, Instahyre, Hirist): check from the maintainer's machine for public
   feeds / JSON (robots.txt, no bot protection), like the VC board check. Wellfound + LinkedIn stay off-limits.
D. Item 5: more news feeds (Laffaz, NextBillion, MENAbytes, Techpoint Africa, KrASIA, LatamList, Calcalist Ctech,
   StrictlyVC) with the FS2 feed check.
E. Cohort articles (item 3 rest): when a "startups selected for <accelerator>" article appears, save its page and
   build a parser like roundups.py (likely lists, not tables).
F. Session 20: `anvesh init` (only before open-sourcing).
G. Later: company enrichment (email HARD RULE), [salary filter DONE Session 37],
   [time zones + Himalayas fields DONE Session 38]. [notify_empty = digest.send_when_empty;
   crypto/web3 exclusion = profile avoid_industries: both done Session 36]

Older plan items, kept for reference:
1. [DONE Session 22] seen memory refresh.
1b. BOARD WATCH (added 2026-11-30 after comparing with hemant2ai/Freshly-Funded-Startups-Hiring, MIT, a public
   board doing the same idea without profiles or alerts; its 1,743 roles on 2026-11-29 came almost all from this).
   Gap: careers boards are looked up only for stories being SENT (max 15/run). The 449 YC companies recorded silently
   on 2026-11-29, and every company already seen, are never checked again, so their new DevOps/SRE openings are missed.
   Plan, one step per session:
   a) [DONE Session 23] Slugs: careers.slug_candidates also takes the source's own slug and the website's domain stem
      (resend.com -> resend; yc-oss has `slug` and `website`). Order: given slug, domain stem, name slugs. To limit
      requests, Lever/Workable/Recruitee/SmartRecruiters/Personio try only the first 2 candidates; Greenhouse/Ashby all.
      json_api fields gain `slug` and `website`, passed on Signal (new optional fields).
   b) [DONE Session 24, defaults 20/run + 120 s, not the 40 planned] Discovery queue: every company with a name (funding stories, yc_hiring records incl. silenced ones) is queued
      in state table `board_queue`; each run probes at most settings careers.discover_per_run (default 40) not yet in
      company_boards, newest first. Found -> company_boards (recheck_days 7); not found -> recheck after
      careers.not_found_recheck_days (default 30) so we don't hammer 404s. yc_hiring filter like theirs: optional
      `where` on team_size (yc-oss field `team_size`, e.g. <= 80) via a new numeric where form `{team_size: "<=80"}`.
   c) [DONE Session 25 as anvesh/watch.py in run_pass, not a sources.yaml adapter] Watch source: new adapter `boards` (kind job, no URL): each run re-reads every FOUND board in company_boards
      (respecting min_interval_minutes per board, default 120, and the per-host gap in http.py), emits its jobs as
      kind-job Signals with company set. They go through the normal job path: TitleFilter, years, location, 24h
      freshness (Greenhouse updated_at is NOT the posted date: use first_published if present, else first_seen),
      seen_jobs, repost check. First run of the watch source silent (19b) so it doesn't dump hundreds of old jobs.
      settings careers.watch_max_boards (default 300) caps a run; dry-run prints boards read and jobs found per ATS.
   d) [DONE Session 26] Optional `watch_companies:` list in sources.yaml ({name, ats, slug}) for companies the user always wants watched
      (seed in the PRIVATE config only, never in code): infra-heavy VC-backed boards from that repo's sources.json —
      ashby: e2b, firecrawl, composio, triggerdev, resend, sarvam, modal, posthog, supabase, linear, cursor, replit,
      elevenlabs, cognition; greenhouse: vercel, grafanalabs. Verify each on the maintainer's machine first.
   e) [DONE Session 27] Extras from the same data: yc-oss team_size shown in the mark/job line ("· team 12"); a "founding" tag when the
      title says Founding or team <= 10; Ashby compensation (already requested with includeCompensation=true but not
      parsed: read compensation.compensationTierSummary / summaryComponents) stored on Signal.salary for the salary
      filter later, shown as stated.
1c. [DONE Session 28] HN "WHO IS HIRING" ADAPTER (FS9, moved up; that repo uses it for founder contacts). New adapter `hn_thread`:
   find the latest thread via https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring (title starts
   "Ask HN: Who is hiring"), read https://hn.algolia.com/api/v1/items/<id>, one kind-job Signal per top-level comment:
   title = role part of the first line (posts are "Company | Role | Location | Remote/Onsite | ..."; if no role part,
   title = first 120 chars), company = first part, location/remote parsed from the other parts with locations.py,
   summary = whole comment (years + visa checks work on it), published = comment created_at (comments arrive all month,
   so the 24h rule works), link = https://news.ycombinator.com/item?id=<comment id>. Optional source flag
   funded_only (keep comments mentioning YC/seed/series A/founding, as that repo does). Emails in a comment are kept
   for enrichment with label "found on <comment link>" (HARD RULE). Thread changes monthly: new thread = new source
   items, not a first-run silence. Fixture test with a saved thread JSON.
1d. Later, for open-source users (from the same repo; not needed for the maintainer): optional Slack/Discord webhook
   and RSS output as other alert channels next to Telegram; a GitHub issue form to suggest a source/company. Skipped
   on purpose: their web portal/CSV, hand-typed stage labels, equity/dilution simulator, link checker (we alert
   within 24h). Their funding feeds (TechCrunch, TechFundingNews, Inc42, Sifted, EU-Startups) are all covered already.
2. [PARTLY DONE Session 29: a16z + greylock via portfolio.py; Getro 403 and Consider CSRF are out; more
   non-Getro/Consider VC boards can be added as `portfolios` entries after the same robots/sitemap check]
   VC / accelerator PORTFOLIO JOB BOARDS (biggest new source, researched 2026-11-29): most VCs and accelerators run a
   job board of all their portfolio companies' openings, usually powered by Getro or Consider. Examples:
   jobs.a16z.com (~690 companies, ~18k jobs), jobs.techstars.com (Getro, ~4.3k jobs), jobs.sequoiacap.com,
   jobs.accel.com, jobs.lsvp.com (Lightspeed), jobs.bvp.com, jobs.greylock.com, jobs.kleinerperkins.com,
   jobs.khoslaventures.com, jobs.ggvc.com, jobs.venrock.com, Antler / Entrepreneur First portfolio boards; an Airtable
   list ("Tech Industry Portfolio Job Boards and Talent Networks") has ~300 such boards. Getro's official Network API
   needs the NETWORK's bearer key (not usable by us). TODO: find whether these boards' pages load jobs from a public
   JSON endpoint the page itself calls (no login, no bot-protection bypass); if yes, add a `getro` / `consider` adapter
   and judge jobs with TitleFilter like any job source. If not public, skip — never scrape around protection.
   Indian boards to look for: Peak XV, Accel India, Lightspeed India, Blume, Elevation, Matrix/Z47, Nexus.
3. [Part A watchlist DONE Session 30; part B: weekly roundup tables DONE Session 31 (Inc42); cohort articles
   not yet: need a sample page] ACCELERATOR COHORTS (FS6 + FS7 together): cohorts are announced as one news article listing many startups
   (e.g. Peak XV Surge 12: 18 startups, Sep 2026; Google for Startups Accelerator India 2026: 20 startups; Antler India
   cohorts; Accel Atoms; 100X.VC classes; a16z speedrun; Techstars demo days; EF). Plan: watchlist.yaml of accelerator
   names -> a funding story mentioning one is marked/boosted; and a parser that splits "Meet the N startups ..." /
   "funding roundup" articles (Inc42, Entrackr weekly, StartupTalky daily roundup) into one story per startup.
   India accelerators to cover: Peak XV Surge, Accel Atoms (AI, Atoms X), Antler India, 100X.VC, 100Unicorns,
   Lightspeed India Ascends, Google for Startups Accelerator India, Venture Catalysts, Indian Angel Network.
   Global: YC (done via yc-oss), Techstars, Antler, Entrepreneur First, 500 Global, Seedcamp, South Park Commons,
   a16z speedrun, Pioneer, Plug and Play, SOSV/HAX, Alchemist, Neo.
4. [Himalayas DONE Session 32] More JOB BOARDS: Himalayas (free public no-auth JSON API: https://himalayas.app/jobs/api, 20 per request, refreshed
   daily, has seniority/timezone/location restrictions; their terms: do not resubmit jobs to other job sites — Anvesh
   only alerts its own user, so OK; credit + link back). Remotive: SKIP (tiny feed ~15 jobs, 24h delay, max 4
   fetches/day, conflicting terms/robots). Working Nomads (check API). India: Cutshort, Instahyre, Hirist — check for
   public feeds; Wellfound and LinkedIn are off-limits (terms).
5. More NEWS candidates to run through the feed check (same script as FS2): Laffaz (India + MENA funding),
   NextBillion, MENAbytes, Techpoint Africa, KrASIA, LatamList, Calcalist Ctech (Israel), Mint / Business Standard
   startups RSS, StrictlyVC, PitchBook news. Blocked from home or Actions = google_news site: query or skip.
6. Session 20: `anvesh init` / `anvesh profile` (setup Q&A for other users; see Agreed product design + onboarding).
7. Later: company enrichment (people to contact, email labels HARD RULE), salary filter, SEC Form D (FS5, 403 so far),
   Companies House (FS8), HN who-is-hiring (FS9), optional digest.only_with_matching_roles, notify_empty,
   funding exclusion words (crypto/web3) in config, `where` years for yc_hiring to bump each new year.
Watch: [mojibake FIXED Session 36]. Region per story (Indian raises via gnews_funding show as GLOBAL).
Scheduled runs with many new YC/news startups can take a few minutes (careers lookups); check run times.

## Backlog — sources & alert quality (after Session 18a)
Labels FS1–FS9 are separate from the session numbers; slot them in as sessions after 18a. Every source is toggleable under `sources:` in config, nothing hardcoded.

### Alert quality (quick wins)  [FS1 age + lag DONE 2026-11-29; notify_empty and exclusion words open]
- FS1: Show item age in every Telegram alert (e.g. `· 20h ago`) using published_at.
- FS1: Store `published_at` and `first_seen_at` per item; log the lag per source (Google News lag seen: ~20h on 2026-11-28 Rialto/Lemon item).
- FS1: Optional `notify_empty: false` (default off) → one-line "HH:MM run: 0 new" message when enabled.
- FS1: Exclusion keywords for funding items too (e.g. crypto/web3), set in config.

### Sources
- FS2 [DONE 2026-11-29, see Status]: Direct RSS feeds (faster than Google News, which stays as a catch-all backup): Entrackr, Inc42, YourStory, VCCircle, ET Startups, TechCrunch venture, Crunchbase News, EU-Startups, Tech.eu, Sifted, UKTN, Tech in Asia, e27, TechCabal. Check each feed URL with `curl -sI` before adding. Keep dedup across sources.
- FS3 [DONE 2026-11-29: 7 ATS, marks under stories]: ATS job check per funded startup — keyless public JSON:
  - Greenhouse `https://boards-api.greenhouse.io/v1/boards/<board>/jobs`
  - Lever `https://api.lever.co/v0/postings/<company>?mode=json` (EU: api.eu.lever.co; ≤1 req/s)
  - Ashby `https://api.ashbyhq.com/posting-api/job-board/<board>?includeCompensation=true`
  - later: Workable, Recruitee, SmartRecruiters
  - Guess slug from name/domain, try each ATS, keep infra/DevOps/SRE roles posted <24h, non-senior; use Ashby compensation for salary filter.
- FS4 [DONE 2026-11-29 via yc-oss hiring.json, not Algolia]: YC directory via its public Algolia index (what ycombinator.com/companies calls). Query per batch (1,000-hit cap returns empty, not error). Use hiring flag; add Work at a Startup + Launch HN (hn.algolia.com/api).
- FS5: SEC EDGAR Form D daily index (US). Own parser, no paid wrappers; set User-Agent with email as SEC requires. Drop pooled investment funds (~2/3 of filings). Index lands after NY close → morning run reads previous day. Needs tech classifier.
- FS6 [next, see Next #3]: Accelerator/VC `watchlist.yaml` (YC, Antler, Seedcamp, Techstars, 500 Global, EF, SPC, Peak XV Surge, 100X.VC, Accel Atoms, Lightspeed India, Blume, Venture Catalysts, IAN) → boost confidence when mentioned. Optional blog feeds: antler.co/blog, seedcamp.com/views/feed.
- FS7 [next, see Next #3]: Parse weekly funding reports (Entrackr/Inc42 "this week" posts) into individual startups instead of one item.
- FS8: UK Companies House API (free key) — SH01 share allotments.
- FS9: HN "Who is hiring?" monthly thread; Product Hunt launches (nice-to-have).

### Avoid
Paid: Crunchbase API, Tracxn, Dealroom, PitchBook, CB Insights, X API. Against terms: scraping Wellfound, LinkedIn, X.

### Ops note
- GitHub `schedule:` in radar.yml fired late (2026-11-28 18:59Z, ~4h). Keep it as agreed (harmless second trigger: concurrency + seen memory -> second run sends 0 new). Do not remove.
