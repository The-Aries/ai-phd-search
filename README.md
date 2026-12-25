# AI PhD Search

A tool for discovering and tracking PhD positions, inspired by [`ai-job-search`](https://github.com/ai-job-search-dev/ai-job-search).

Run the local Python CLI (`ai_phd_search.py`) to discover and track positions. The optional chat skills support profile-based matching and application research.

---

## Architecture

```
┌────────────────────────────────────────────────────────────────────────┐
│                              Chat Interface                            │
│  /ai-phd-search [setup|find|match|summary]  |  /phd-researcher <id>    │
│        (or shorthand / natural language: "/find", "research project")  │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                        Agent Skills (.agents/)                         │
│   • ai-phd-search: Profile onboarding, matching, and pipeline tracking │
│   • phd-researcher: Project breakdown, supervisor lookup, reading lists│
│   • portal-scraper: Scraper for university and CDT project pages       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                    Python Engine (ai_phd_search.py)                    │
│   Web scraping, description cleaner, deadline extraction, local storage│
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                                    ▼
                             jobs.db (SQLite)
```

* **The Engine (`ai_phd_search.py`)**: A Python CLI that scrapes academic job boards (FindAPhD, jobs.ac.uk), strips enquiry forms and boilerplate from project descriptions, extracts application deadlines, and stores listings in a local SQLite relational database (`jobs.db`).
* **The Skills (`.agents/skills/`)**:
  * **`ai-phd-search`**: Handles profile setup, matches positions against your preferences, and manages your application pipeline.
  * **`phd-researcher`**: Researches project details, decodes technical jargon, looks up supervisor publications, and suggests preparatory reading.
  * **`portal-scraper`**: Scrapes bespoke university, CDT, or DTP project portals.

---

## Commands

You can interact with your AI assistant using the skill slash commands, shorthand prompts, or natural language:

| Skill Command (`/` Autocomplete) | Shorthand / Natural Language | Description |
| :--- | :--- | :--- |
| **`/ai-phd-search setup`** | `/setup` or *"Set up my profile"* | Sets up your research profile through a short chat interview (background, topics, funding, and search URLs). |
| **`/ai-phd-search find`** | `/find` or *"Find new positions"* | Scrapes new listings from configured job boards. |
| **`/ai-phd-search match`** | `/match` or *"Match unreviewed jobs"* | Evaluates unreviewed positions against your profile, categorising matches and rejections. |
| **`/ai-phd-search summary`** | `/summary` or *"Show my summary"* | Shows application counts and active positions sorted by deadline. |
| **`/phd-researcher <id>`** | `/research <id>` or *"Research project `<id>`"* | Breaks down project requirements, decodes jargon, looks up supervisor publications, and suggests relevant papers to read. |
| **`/portal-scraper <url>`** | `/scrape-portal <url>` or *"Scrape university portal"* | Scrapes bespoke university, CDT, or DLA project catalogues and safely ingests them into the search engine. |

> **Note:** Typing `/` in your editor's chat box will autocomplete the three skills (`/ai-phd-search`, `/phd-researcher`, `/portal-scraper`), to which you pass subcommands like `setup`, `find`, `match`, or `summary`. You can also type the shorthand commands (`/find`, `/match`, etc.) or plain English directly in chat.

---

## Getting Started

### Prerequisites
* **Python 3.10+**
* **Google Chrome**: The scraper uses your system installation of Google Chrome (`channel="chrome"`) to pass anti-bot checks on FindAPhD. Make sure Google Chrome is installed in your standard Applications folder (or run `patchright install chrome` after installing dependencies).

### 1. Installation
Clone the repository, create a virtual environment, and install dependencies:

```bash
git clone https://github.com/cristobalchumaceiro/ai-phd-search.git
cd ai-phd-search
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Run with Any AI Coding Assistant
Open this repository in your AI coding assistant of choice (**Google Antigravity**, **Claude Code**, **Cursor**, **Windsurf**, or **Codex**).

* **Universal Agent Compatibility:** The repository includes configuration files ([`AGENTS.md`](AGENTS.md) and [`CLAUDE.md`](CLAUDE.md)) that provide safe, pre-approved execution boundaries and guide your assistant through the application lifecycle.
* **Commands & Prompts:**
  * **Skills (`/` menu):** `/ai-phd-search`, `/phd-researcher`, and `/portal-scraper` are auto-discovered from `.agents/skills/`.
  * **Subcommands & Natural Language:** Pass a subcommand (`/ai-phd-search find`), use shorthand (`/find`, `/match`, `/summary`), or ask in plain English:
    * *"Set up my research profile"*
    * *"Find new PhD positions"*
    * *"Match unreviewed positions against my profile"*
    * *"Research project `<job_id>`"*
    * *"Show my application summary"*

*(Optional)*: Drop your CV or academic transcripts into the `docs/` folder beforehand so the assistant can read your background automatically during profile setup.

The assistant will help configure your preferences, funding criteria, and search queries into `user_profile.md`. Everything in `docs/`, `user_profile.md`, and `jobs.db` is git-ignored to keep your data private.

---

## Search by Region

The default UK search still uses its configured FindAPhD and jobs.ac.uk feeds.
The [Netherlands sync](#netherlands-job-data-sync-without-an-agent) uses the
[AcademicTransfer PhD search](https://www.academictransfer.com/en/jobs/?function_types=1)
and the career sites of Dutch universities, medical centers and research institutes.
The [Switzerland sync](#switzerland-job-data-sync-without-an-agent) reads Swiss
universities, research institutes and hospitals directly.
Germany mode combines three kinds of sources:

- The [Max Planck Society's official jobs RSS](https://www.mpg.de/feeds/jobs.rss).
- The public [Akademische-Jobs.de doctoral board](https://akademische-jobs.de/phd-doktorand/).
  University identities are matched against the official [HRK Hochschulkompass download](https://hs-kompass.de/kompass/xml/download_hochschule.htm).
- Configured official university career listings. See the included
  [source catalog](de-university-sources.json) for website selectors and manual notes.
  Set personal overrides in `de-university-sources.local.json` in the data directory.

```bash
./.venv/bin/python ai_phd_search.py scrape --region de
./.venv/bin/python ai_phd_search.py scrape --region de --de-source universities --verify-details 20
./.venv/bin/python ai_phd_search.py list --region de --status unreviewed --full
./.venv/bin/python ai_phd_search.py list --region de --verified-only
./.venv/bin/python ai_phd_search.py list --region de --verified-only --json
./.venv/bin/python ai_phd_search.py summary
./.venv/bin/python ai_phd_search.py de-coverage --gaps
./.venv/bin/python ai_phd_search.py scrape --region uk
```

Every `scrape --region de` is a new online check of the selected sources, not a replay of
the clone or of `jobs.db`. The default also fetches the latest publisher-provided HRK
list and rewrites the coverage files. It exits after each run; it need not stay open.
Data changes are picked up when you run it again, not pushed continuously in
between. Individual sources may themselves take time to publish updates.

`--max-pages N` limits aggregate pagination for a quick, incomplete check. The
default of zero follows public pagination up to its safety ceiling.
`--verify-details N` reads up to N aggregate details to find original publisher
links (default 8, zero skips). The budget rotates across candidates that still
lack an original link.
`--verify-official N` checks up to N German university ad URLs on known employer
domains (default 12; 0 skips); it prioritizes older checks and gives some of the
budget to previously seen ads that dropped out of listings. These bounds are not
a promise that every discovery has an open/closed determination. `--de-source
maxplanck` only checks the Max Planck feed and its original ads. Germany mode
does not require Chrome, an account, a personal profile or an API key.
A Germany-only installation needs
`./.venv/bin/python -m pip install 'beautifulsoup4>=4.12.0'`.

Use `/ai-phd-search find Germany` or “Find PhD positions in Germany” in chat.
Germany runs update the title, deadline and description when the source provides
new evidence. The list shows when entries were last seen and original ads were
checked. A current-looking aggregate candidate is not the same as a checked
original ad with a stated deadline. `--verified-only` filters to those employer
ads with a recorded successful check and a deadline that has not passed; check the
displayed timestamp and open the employer page before applying. Source errors
appear in `summary` and do not close vacancies. Disappearance from a listing or a
404 alone leaves availability unconfirmed. An explicit closure, a 410 on the
verified ad URL, or a known past deadline hides the ad from the default list
without deleting it. Use `--include-expired` for the retained records. Channel
expiry in the Ulm BITE widget is a publication window. Application deadlines
come from the advert.
Shortlists, application statuses, research notes, timeline and manually edited
metadata remain independent of live source results. `Germany` and `United Kingdom`
also work as region values.

**Coverage denominator.** The HRK directory and
[Destatis student statistics](https://www.destatis.de/DE/Themen/Gesellschaft-Umwelt/Bildung-Forschung-Kultur/Hochschulen/Publikationen/_publikationen-innen-hochschulen-studierende-endg.html)
have different reference dates and inclusion criteria. In the 2025/26 winter
workbook, group cross-state branches in table 21311-12 by headquarters as in
21311-24. The 421 institutions matched 387 of 392 December 2026 HRK entries
in a name and location review, leaving 34 statistics-only and five HRK-only
entries. This estimate is not a shared official identifier mapping.
Doctoral rights alone do not identify all joint or industry positions.

**Screening.** Run `list --region de` or add `--json` for a per-job
`overview`. Check the title, institution, deadline and URL alongside the
subject tags, posting date, start, term, short excerpt and industry signal.
Posting dates may be those of the listing platform. A term can describe a
contract rather than the time to degree. Missing fields are unknown. An
industry phrase is a review cue, not confirmation of industrial sponsorship.
Open the original URL where available. Use `overview.listing_url` as a
fallback. Only `--verified-only` requires an employer-verified future or
current deadline. The default list can include unverified links.

The German section of Akademische-Jobs.de also supplies selected medical
employers via `medical_centres`. Count these separately from HRK schools.
Charité's public job search is checked independently via `other_boards`,
using four doctoral search terms with pagination and explicit title checks.
The private report stores these routes separately. A title-only check can
miss jobs advertised under generic research staff titles.

To retry just one configured employer, run
`./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region de --de-source universities --de-board charite`.
Substitute an HRK board ID such as `283` for a configured university. This
updates the selected postings and logs a separate source attempt. It leaves
the national coverage snapshot and discovery queue intact.

The private `de-coverage.csv` and `de-coverage.json` record doctorate rights,
directory matches, discovered candidates, reached boards, failures and manual
routes. An aggregate search route counts as completed only after the doctoral
board reaches the end of pagination. A matched employer may have zero hits.
Institutional career boards are a second source. Explicit doctoral titles and
dedicated doctoral categories drive discovery. Research-assistant roles that
mention a doctorate only in a PDF, cooperative doctorates, institute and hospital
boards, and departmental notices can require manual review.

The HTTP client checks robots directives, paces requests per host and stops
requesting a host for the run after an HTTP 403, 429 or 503. `summary` shows
the latest source and detail-check outcomes. The database retains the history of
these attempts. A single German refresh owns the selected data directory at a
time. Keep validation separate from personal data by passing
`--data-dir /path/to/isolated-directory` before the subcommand.

### Structured listing export

`list --region de --json` returns versioned JSON on stdout and opens the database
read-only. It shares the text listing's region, status and deadline filters.
`jobs[].id` identifies the tracked record. `jobs[].url` is the current preferred
link. `postings` contains source-specific IDs, listing or ad URLs and timestamps.
`evidence` records visibility and the latest employer check separately from
application status. Apply official evidence to the preferred URL only when it
matches `evidence.official_url`. Inspect the original ad when
`needs_full_description` is true or the last check is stale. Aggregate details
can supply a publisher-provided excerpt while the flag remains true. An absent
value is represented by JSON `null`.

### Enrich German employer adverts

The detail budget resolves links from the aggregate listing. The employer
budget checks trusted original URLs and prioritizes jobs that still lack the
full text. To backfill a local collection, increase both budgets explicitly.
Pass `--employer-host` to focus the employer budget on a trusted hostname.
Use `--missing-description-only` to focus checks on tracked jobs with incomplete text.
For a reviewed vacancy link that the aggregate page omits, use the
`original_links` map in the selected data directory's
`de-university-sources.local.json`. Its keys are aggregate IDs and its values
are official HTTPS vacancy links. The usual publisher-domain checks still apply.
When the publisher labels a different title than the aggregate, add its
verified title or distinctive advert heading under `original_match_titles`
for the corresponding `original_links` entry.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/isolated-directory scrape --region de --de-source universities --verify-details 80 --verify-official 80
```

Install Poppler and put `pdftotext` on `PATH` to extract text-based employer
PDFs. On Nix, prefix the command with `nix shell nixpkgs#poppler-utils -c`.
The check associates a PDF with the matching advert title or a vacancy-number
wrapper that links directly to the document. Scans, unreadable pages, ambiguous
matches, access restrictions and unsupported layouts remain pending manual
review. A readable document can supply full text without a stated deadline.
The coverage JSON records detail outcomes and, when available, the linked PDF
URL and the reason a document still needs review. The Witten/Herdecke
employer portal is hosted by Softgarden, confirmed on the university's careers
page. [Witten/Herdecke vacancies](https://www.uni-wh.de/ueber-uns/karriere/stellenangebote)

The export omits application notes, statuses, supervisors and timeline entries.
Titles and other editable metadata can contain personal edits. Treat the export
as local data. The [HRK download terms](https://www.hochschulkompass.de/hochschulen/downloads.html)
restrict the free roster to personal use. Verify publisher reuse terms before
redistributing any vacancy text.

For another region, add a licensed roster where useful, a source catalog, and
adapters that return stable source IDs, listing URLs and separate employer
evidence. Reuse the read contract and test pagination, closure, outages and
application history before implementing region-specific automation.

---

## Scheduled Runs & Daily Automation

### All countries in one daily run

`daily_sync.py` refreshes the 16 countries below one after another, without an agent or a browser:

```bash
./.venv/bin/python daily_sync.py --data-dir /path/to/data
./.venv/bin/python daily_sync.py --data-dir /path/to/data --region no --region se
```

- `DATA/sync/status.md` lists the sources read, those not or only partly read, and new positions.
- `DATA/sync/REGION.log` is the last log of a region. One region that fails or takes more than 90 minutes
  does not stop the others.
- The exit code is 1 when a region ends without a result or a source could not be read for three days, so a
  site that changes its layout does not go unnoticed. Single ads that cannot be read do not count.
  Delete a source from `DATA/sync/state.json` after removing it from the code.
- The United Kingdom is not included, because its sources need a browser. Doctoral programmes are lists
  that are renewed once a season.

On Linux, a systemd user timer can start it. Put `pdftotext` (Poppler) on the `PATH` of the service:

```ini
# ~/.config/systemd/user/ai-phd-search-sync.service
[Service]
Type=oneshot
WorkingDirectory=/path/to/ai-phd-search
ExecStart=/path/to/ai-phd-search/.venv/bin/python daily_sync.py
TimeoutStartSec=6h

# ~/.config/systemd/user/ai-phd-search-sync.timer
[Timer]
OnCalendar=*-*-* 05:30:00
Persistent=true

[Install]
WantedBy=timers.target
```

Enable it with `systemctl --user enable --now ai-phd-search-sync.timer`. `loginctl enable-linger` keeps it
running without a login.

### Dashboard

```bash
./.venv/bin/python dashboard/server.py --data-dir /path/to/data
```

Open `http://127.0.0.1:8780/`. The page is in Chinese. It lists open positions with filters, the doctoral programmes,
the user's applications with what is due in the next 14 days, and the sources that the last sync could not read.

- The server listens on this computer only and refuses requests from other websites. It has no login, so do not
  bind it to another address. From another computer, use `ssh -N -L 8780:127.0.0.1:8780 HOST`.
- Status, next step, notes and an own closing date are stored in `jobs.db`. The sync does not write to them, and a
  position with such a record stays visible after its ad is gone.
- A programme that is saved becomes a record in the same table, so it stays when the lists are made again.
- `DATA/dashboard-keywords.json` holds the words that mark a position as close to the user's interests. Edit them on the page.
- The broad field of a position is guessed from words in its title or text.

### Germany job data sync without an agent

Run the Germany CLI from the repository root. It discovers postings, follows
supported original URLs, fetches employer descriptions, and updates the chosen
SQLite database in one run. It needs no model, prompt, chat session, profile or
browser. In a scheduler, use the same command with absolute paths and set a
daily interval. Keep the same data directory across runs so the scraper can
resume its link and employer checks.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region de --verify-details 24 --verify-official 36
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region de --json
```

Set `pdftotext` on the scheduler's `PATH` for PDF text extraction. On NixOS,
`nix shell nixpkgs#poppler-utils -c` can prefix the first command.
The detail budget rotates through aggregate links. The employer budget covers
new or incomplete postings and reserves room for rechecking previously reviewed
ones. A partial aggregate scan retains the previous queue for the unread pages.
The command runs once and exits. A scheduler supplies subsequent runs.

Use the process exit status to detect an incomplete discovery run. Inspect
`summary` and `de-coverage.json` in the same data directory for publisher
check errors, restrictions and enrichment counts. One listing run can use all of
its budget while leaving jobs pending. A summary page, unavailable source,
unsupported layout or inaccessible PDF can still leave a job without full text.
Reviewed per-job link overrides are optional local data.

### Netherlands job data sync without an agent

Run from the repository root with a persistent data directory. Each invocation
uses the same SQLite job and application history as the German sync. It uses
public HTTP and needs no model, browser or account.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region nl
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region nl --nl-source employers
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region nl --nl-source employers --nl-employer nioz --nl-employer zuyd
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region nl --full
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region nl --verified-only --json
```

Use `list --region nl` to see the employer link first and AcademicTransfer as
a fallback. With `--json`, read `overview.preferred_url` for the same choice.
The original `url` stays unchanged for workflow compatibility. `overview`
also exposes the topic from the title, a short excerpt, posting date, start,
term, employer link observation time and an industry collaboration cue.
The posting date can be the platform publication date. A missing value is
unknown. Date and term hints come from English and Dutch wording, and an
extension can be conditional. Employer links can come from public feeds
without a separate read of the page. A stored link does not prove availability.

One run combines two kinds of sources:

- **AcademicTransfer.** The search API behind the public website is read to the
  last page in English and Dutch. The run reports `partial` when the number of ads
  differs from the reported total or a page fails.
- **Employer career sites.** Official job feeds, sitemaps and vacancy lists of the
  employers in `dutch_employers.py`. This finds positions that never reach
  AcademicTransfer and supplies full text and the original employer link.

The public [Dutch government vacancy sitemap](https://www.werkenvoornederland.nl/sitemap-vacatures.xml)
is an additional employer route. Use `--nl-source employers --nl-employer rijk`
to refresh just this source. Government listings use the stated hiring
organisation and treat “Solliciteer voor” as an exclusive date. Shortened
titles may also match by a unique long final phrase plus employer and deadline.

An employer ad joins an AcademicTransfer job when the employer and a unique title
agree, or when the employer's text contains the opening that AcademicTransfer
quotes. The job keeps one record with both links in `postings`. Employer-only ads
become jobs of their own. Ads that could match several jobs are logged and not
imported. A Dutch and an English version with different text are joined only by the
employer's vacancy number, which AcademicTransfer shows on the ad page itself. Such a
pair can appear twice until `--verify-details` has read that page, or permanently when
the employer's ad does not state the number.

AcademicTransfer files some postdoc positions under PhD. Ads whose title names only a
postdoc are skipped and counted in the log.

LUMC states only the number of days left to apply. The closing date is calculated from
that count, including the last day. AcademicTransfer stores some closing dates as the following midnight. When the
employer states a date exactly one day earlier, the employer's date is used.

`--verify-details N` sets how many AcademicTransfer ad pages are read per run
(default 8). Unchecked ads without full text come first, then the oldest checks.
Its robots rules ask for ten seconds between requests, so 40 ads take about seven
minutes. Employer sites have their own pace of at least two seconds per host.
`--verified-only` lists ads whose own page was read and whose stated deadline has
not passed. An AcademicTransfer job reaches that state when this rotation gets to it.

A missing listing or a temporary 404 does not close an ad. An explicit HTTP 410 or
a passed deadline hides it from the default list without deleting it. Statuses,
notes and manually edited fields are never overwritten. A run exits with a nonzero
status when any source or ad check failed. Use `summary` for the latest outcomes.
The JSON output is intended for local use. Check the publishers' terms before
redistributing any vacancy text.

Use `--nl-employer KEY` with `--nl-source employers` to validate selected
boards without fetching AcademicTransfer or the other employer sources.
A targeted run has its own source outcome in `summary`.

**Coverage.** The [institution audit](nl-institution-coverage.tsv) records the
Dutch DUO/RIO snapshot and the outcome for each institution. The December 2026
[DUO address file](https://duo.nl/open_onderwijsdata/hoger-onderwijs/adressen/hogescholen-en-universiteiten.jsp)
contains 18 research universities and 36 universities of applied sciences. The
[NVAO overview](https://www.nvao.net/files/attachments/.14666/NVAO-SAR-ENQA-Review-2026.pdf#page=11)
includes the transnational University of Limburg as a nineteenth research
university. It is included separately and its Maastricht recruitment route is
already linked. The [DUO recognition register](https://onderwijsdata.duo.nl/datasets/overzicht-erkenningen-ho)
adds 62 institution codes with an `ACTUEEL` record at a named Dutch study
location and two Dutch providers that were confirmed independently, including
Saba in the Caribbean Netherlands. The 119 codes
are the audit denominator, including separate codes
where the register lists affiliated or related providers. Published programme
recognition establishes institution scope, while the actual job advertisement
determines whether it belongs in the search.

The adapters check 14 of 19 government-funded research universities, two of
36 applied-sciences institutions, two of 64 other recognised institutions,
all seven university medical centers and ten of twelve research institutes
in the audit. An automated row means a source was configured. Its actual
availability and vacancy count are reported on each run. A manual or unresolved
row cannot establish that the institution has no open PhD position. The
explicit-empty rows reflect a statement on the inspected vacancy page.

The Hague University of Applied Sciences lists a mixed PhD/postdoc opening
with a doctoral track that explicitly accepts master's graduates. IHE Delft
lists a PhD post with registration at Wageningen. These follow the same
source and deduplication rules as university vacancies. Research vacancies
at teaching-focused schools are included if the text advertises a PhD track.
A general doctoral admissions page or a vacancy that only requires an earned
PhD does not itself constitute an open PhD position.

Employer sites are filtered by title or by the employer's own PhD category.
Physician-researcher and combined training posts ("arts-onderzoeker", "AIOTHO") are
imported when their text promises a PhD track, not when it is only an option. Any other
PhD position whose title does not say so is found only through AcademicTransfer. For
Utrecht University and Radboud University the English vacancy list is read, so ads
published only in Dutch also depend on AcademicTransfer. Erasmus University
publishes some school-wide calls on AcademicTransfer and the individual projects on
its own site, so both can appear. Its vacancy list also changes order between pages,
which can hide a few ads from a run. The list is then read a second time, and the run
reports `partial` with the number of ads still not shown.

### Switzerland job data sync without an agent

Switzerland has no national portal that permits automated reading, so each
employer's own career site is read. The sync uses the same SQLite jobs and
application history as the German and Dutch syncs, over public HTTP.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region ch
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region ch --employer ethz --employer epfl
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region ch --urgent
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region ch --verified-only --json
```

A full run takes a few minutes. Hosts are read in parallel and each host gets
at least two seconds between requests. `overview` has the topic, a short excerpt,
posting date, start, term and an industry collaboration cue. Missing values stay empty.

- **Titles.** German, French, Italian and English doctoral titles are recognized.
  Assistant posts ("Assistenz", "assistant diplômé") are included only when their
  text offers the holder an own dissertation. Some offer it as an option.
- **Deadlines.** Career centers keep an end of publication that can be weeks or years
  after the closing date, even on rolling calls. Only a date stated in the ad is stored.
- **Languages.** A German and an English copy of one ad are joined when the employer
  uses one vacancy number, or when the same office published both at the same time.
- **USI** publishes calls as PDF files on a host that refuses automated reading. The
  link is kept, without text, and marked for manual verification.

An ad that disappears from a list is checked on its own page and is not closed by
absence alone. Statuses, notes and manual edits are kept. The run exits with a nonzero
status when a source or ad failed.

**Coverage.** The [institution audit](ch-institution-coverage.tsv) follows the
[swissuniversities list](https://www.swissuniversities.ch/en/topics/studying/accredited-swiss-higher-education-institutions)
of accredited institutions, read in December 2026: 12 universities, 10 universities of
applied sciences, 18 institutions of teacher education and 14 others. Ten of the 12
universities are read. Geneva answers with a captcha page and Lausanne excludes automated
readers, so both need a browser. PhD positions at applied sciences and teacher education
institutions generally run with a partner university that awards the degree.
Research institutes and hospitals were added by hand and are not a complete list.

### Norway, Austria, Iceland and Sweden

These countries use the same command, options and evidence rules as the Swiss sync.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region no
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region at --employer tuwien
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data list --region se --urgent
```

- **Norway** (`no`, [audit](no-institution-coverage.tsv) after the
  [NOKUT list](https://www.nokut.no/en/higher-education/higher-education-institutions/)).
  Jobbnorge carries nearly all universities and offers a public interface. The portal of
  the labour administration NAV adds research institutes, hospitals and private colleges.
  It limits requests and may answer HTTP 429; the run then reports `nav: failed`.
  Jobbnorge keeps the text of closed ads, so an ad that leaves its list is shown as
  unconfirmed, not as removed.
- **Austria** (`at`, [audit](at-institution-coverage.tsv) after the
  [OeAD list](https://studyinaustria.at/en/study/institutions)). Each employer's own site is
  read. Most posts are "University Assistant (prae doc)", so the institute is added to the
  title. German and English copies of one Vienna post are joined by its job number. BOKU and
  Leoben publish PDF files: possible PhD posts among them are reported for a manual check.
  Several universities, among them Graz, TU Graz, Linz, Salzburg and Klagenfurt, need a browser.
- **Iceland** (`is`, [audit](is-institution-coverage.tsv)). The state portal Starfatorg covers
  the state universities, hospitals and institutes. Reykjavik University is read directly.
  Few positions are open at any time.
- **Sweden** (`se`, [audit](se-institution-coverage.tsv) after the
  [UHR list](https://www.uhr.se/en/start/recognition-of-foreign-qualifications/enic-naric-sweden/higher-education-institutions-in-sweden/)).
  The national job portal misses many posts, so 24 universities are read on their own boards
  and the portal adds every other employer. The English version of an ad is used when
  there is one. A full run takes several minutes.

### More Western European countries

Denmark, Finland, Luxembourg, Belgium, France, Ireland, Spain, Italy and Portugal use the same
command, options and evidence rules as the Swiss sync.

```bash
./.venv/bin/python ai_phd_search.py --data-dir /path/to/data scrape --region dk
```

- **Denmark** (`dk`, [audit](dk-institution-coverage.tsv)). Seven universities and the Aarhus
  School of Architecture are read on their own sites. The University of Copenhagen refers to the
  national portal Jobnet, whose data need a login. Of Aarhus, the schools of natural sciences,
  technical sciences and arts are read.
- **Finland** (`fi`, [audit](fi-institution-coverage.tsv) after the
  [ministry's list](https://okm.fi/en/universities)). Ten universities and VTT are read. Turku,
  Lapland and the University of the Arts do not admit automated readers. Language copies of one
  Helsinki post are joined.
- **Luxembourg** (`lu`, [audit](lu-institution-coverage.tsv)). The university, LISER and LIH are
  read. The university seldom states a deadline, so those posts are shown without one.
- **Belgium** (`be`, [audit](be-institution-coverage.tsv)). The five Flemish universities, UCLouvain,
  ULB and two institutes are read. ULB's full texts are PDF files that refuse automated readers,
  so only its short texts are stored. Liège and Mons are not covered.
- **France** (`fr`, [audit](fr-institution-coverage.tsv) after the
  [ministry's open data](https://data.enseignementsup-recherche.gouv.fr/)). CNRS, CEA, Inria and
  other organisations are read directly. The national board of ABG adds universities; its copies of
  offers from these organisations and its theses abroad are left out. Most doctoral schools publish
  only on ADUM, which excludes automated readers, so many university theses are missing.
- **Ireland** (`ie`, [audit](ie-institution-coverage.tsv)). jobs.ac.uk, Cork and Tyndall are read.
  Few Irish universities keep a readable list of PhD posts.
- **Spain** (`es`, [audit](es-institution-coverage.tsv) after the
  [CRUE list](https://www.crue.org/universidades/)). CSIC, two universities and twelve research
  centres are read. The calls of most universities are missing.
- **Italy** (`it`, [audit](it-institution-coverage.tsv) after the
  [ministry's open data](https://dati-ustat.mur.gov.it/dataset/metadati)). The ministry's register of
  doctoral calls serves all universities. A call can stand for one topic or for a whole
  programme with many places.
- **Portugal** (`pt`, [audit](pt-institution-coverage.tsv)). Only Porto and four institutes can be
  read. Most calls appear on EURAXESS and ERACareers, which do not admit automated readers.

### North America, the Middle East and Asia-Pacific: programmes instead of posts

Universities in these countries mostly admit doctoral students by programme and year, so there
are few single posts to synchronise. The `programmes` command searches a list of doctoral
programmes in **all fields**:

```bash
./.venv/bin/python ai_phd_search.py programmes --region us --field neuroscience
./.venv/bin/python ai_phd_search.py programmes --region ca --open
```

| Region | Source of the list | Closing dates |
|---|---|---|
| `us` | [IPEDS](https://nces.ed.gov/ipeds/datacenter/), research doctorates awarded in 2024 | Berkeley, Case Western, Duke, Purdue, Rutgers, UT Austin, Wisconsin-Madison and Yale |
| `ca` | [Statistics Canada, table 37-10-0278](https://www150.statcan.gc.ca/n1/tbl/csv/37100278-eng.zip), 2024 | British Columbia, Carleton, Concordia, McMaster, Memorial and Waterloo |
| `ae` | [Commission for Academic Accreditation](https://www.caa.ae/Pages/Programs/All.aspx), active PhD programmes | none |
| `qa` | Hamad Bin Khalifa University only | Hamad Bin Khalifa University |
| `sa` | KAUST only | KAUST |
| `hk` | The universities' own pages | all listed universities; City University refuses automated reading |
| `sg` | The universities' own pages | Nanyang Technological University and SUTD; only the computing schools of the National University and of Singapore Management University |
| `cn` | [National catalogue of doctoral admissions](https://yz.chsi.com.cn/bsmlcx/) | none |
| `tw` | [Ministry of Education, students by department](https://data.gov.tw/dataset/9622), departments with doctoral students | none |
| `mo` | The universities' own pages | University of Macau and University of Saint Joseph |
| `au` | [Course search of the Australian Government](https://search.studyaustralia.gov.au/courses) | none; many universities work with scholarship rounds or admit all year |

- A US or Canadian programme that awarded no doctorate in 2024 is missing. Statistics Canada
  rounds its numbers to multiples of three.
- Programmes of a university with closing dates appear twice: once under the official field name
  and once under the university's own name.
- "Check the closing date by hand" means that the date is unknown, not that the programme is open.
  `programme-manual-checks.tsv` holds the page to start from and the reason for the larger universities:
  `blocked` (the site refuses automated reading), `by department`, `not found` (no list of dates found),
  `status only` (open or closed, no date), `partly read`, `unreachable`, `yearly notice` (dates are announced
  in a notice every year), `scholarship rounds` or `rolling` (no fixed date).
- Fields in mainland China and Taiwan are in Chinese, so search for `计算机` or `資訊`. The Chinese catalogue
  names its year; it is the catalogue that was online when the list was made.
- The Australian course search has no doctorate of some universities, such as Adelaide, Macquarie and Newcastle;
  the command names their pages. Other universities enter one PhD for all fields.
- "Main round until ...; later applications only if places remain" means that the date is that of a clearing round.
- Dates are for an autumn start and, where a university separates them, for international
  applicants. A final date is taken before a priority date, so check funding deadlines on the page.
- Most universities name day and month only. The year follows from the current admission season.
- The lists say nothing about funding, except for the University of British Columbia. The US list
  includes universities that teach mostly online, such as Liberty and Walden.
- Purdue is incomplete: its site closes the connection after a few pages, so only 7 programmes were read.
- Qatar University and the other Saudi universities are not covered.

`python doctoral_programmes.py REGION [FILE ...]` writes a list again from the downloaded register.
`hk`, `sg`, `mo`, `cn` and `au` need no file; `cn` takes about an hour because it reads one page a second.
If a university cannot be read completely, its earlier rows stay, the problem is printed and the exit code is 1.

### Personal matching and digest

With `user_profile.md` configured, the chat skills can also generate a personal
match assessment and a digest.

You can use a simple prompt like *"Run `/find` and `/match` and show me today's digest"*, or use the deterministic 4-step prompt below for unattended daily runs:

```markdown
Read `.agents/skills/ai-phd-search/SKILL.md` first, then execute the deterministic 4-step daily PhD discovery and matching pipeline:

1. Step 1 (`scrape`):
   Execute `./.venv/bin/python ai_phd_search.py scrape` (allow unsandboxed browser execution for Chrome).

2. Step 2 (`list --status unreviewed --full`):
   Execute `./.venv/bin/python ai_phd_search.py list --status unreviewed --full`.
   - Circuit Breaker: If `0 found`, skip Step 3, run `./.venv/bin/python ai_phd_search.py list --urgent`, and output the "When No New Positions Are Found" tabular template from `.agents/skills/ai-phd-search/SKILL.md`.

3. Step 3 (`update` & `supervisor` per unreviewed job):
   Read `user_profile.md` once. Evaluate each unreviewed job against `user_profile.md` and update directly via `./.venv/bin/python ai_phd_search.py update <job_id> --status <pending|rejected> --reason "<rationale>" [--deadline YYYY-MM-DD] [--institution "<inst>"] [--location "<loc>"]`.
   - Assign `pending` to all machine-accepted matches (never `shortlisted`, noting any caveats in `--reason`) and batch common rejections together (`update <id1> <id2> --status rejected --reason "..."`).
   - Link named supervisors via `./.venv/bin/python ai_phd_search.py supervisor <job_id> ...`.

4. Step 4 (`list --urgent` & Morning Digest):
   Run `./.venv/bin/python ai_phd_search.py list --urgent` and render the Morning Digest adhering strictly to the Standard Output Template and formatting rules in `.agents/skills/ai-phd-search/SKILL.md`. Follow all guidelines in `AGENTS.md` (zero raw SQL, zero temp files).
```

---

## CLI Reference

While users typically interact through the **Chat Commands** above, the local Python engine (`ai_phd_search.py`) can also be run directly from the terminal. It acts as both a standalone CLI and a deterministic interface for autonomous AI agents:

```bash
# 1. Scrape new jobs from configured boards
./.venv/bin/python ai_phd_search.py scrape

# 2. Inspect unreviewed positions with full descriptions (agent pipeline)
./.venv/bin/python ai_phd_search.py list --status unreviewed --full

# 3. View active applications sorted by nearest deadline
./.venv/bin/python ai_phd_search.py list --urgent

# 4. List or search academic supervisor profiles
./.venv/bin/python ai_phd_search.py list --supervisors [--search "UCL"]

# 5. Display details, multi-portal postings, supervisors, and timeline for a position
./.venv/bin/python ai_phd_search.py show <job_id>

# 6. Update status, deadline, title, research notes, institution, location, or timeline note
./.venv/bin/python ai_phd_search.py update <job_id> [<job_id> ...] --status applied --note "Submitted online application"

# 7. Add or enrich a supervisor profile and link to a job
./.venv/bin/python ai_phd_search.py supervisor <job_id> --name "Prof Jane Doe" --title "Professor" --institution "UCL"

# 8. Print summary counts by status and scrape history
./.venv/bin/python ai_phd_search.py summary

# 9. Ingest bespoke portal scrape results
./.venv/bin/python ai_phd_search.py ingest <path_to_json>

# 10. Merge cross-platform duplicate jobs (combines postings, supervisors & timeline)
./.venv/bin/python ai_phd_search.py merge <keep_job_id> <duplicate_job_id>

# 11. Delete a job (cascades to timeline and links)
./.venv/bin/python ai_phd_search.py delete <job_id>
```

---

## Security & Privacy

Because this is an agentic workflow that runs terminal commands, scrapes external web pages, and reads your local academic profile (`docs/`, `user_profile.md`, `jobs.db`), please review [SECURITY.md](SECURITY.md) for details on data handling and agentic risk boundaries.

## Contributing

Contributions of all kinds are welcome! Please see [CONTRIBUTING.md](CONTRIBUTING.md) for local setup instructions and development guidelines.

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
