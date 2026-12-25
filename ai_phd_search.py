import argparse
import json
import time
import sys
import re
import os
import random
import sqlite3
import datetime
from contextlib import contextmanager
from pathlib import Path
from bs4 import BeautifulSoup

import belgian_employers
import danish_employers
import doctoral_programmes
import dutch_employers
import finnish_employers
import french_employers
import germany
import german_universities
import irish_employers
import italian_employers
import luxembourgish_employers
import netherlands
import austrian_employers
import icelandic_employers
import norwegian_employers
import portuguese_employers
import spanish_employers
import swedish_employers
import swiss_employers
try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("AI_PHD_SEARCH_DATA_DIR") or SCRIPT_DIR
DB_FILENAME = "jobs.db"
PROFILE_PATH = os.path.join(DATA_DIR, "user_profile.md")
DB_PATH = os.path.join(DATA_DIR, DB_FILENAME)
BROWSER_PROFILE_DIR = os.path.join(DATA_DIR, ".browser_profile")

# Countries read from employers' own sites and national job portals by the same command.
EMPLOYER_REGIONS = {"ch": swiss_employers, "no": norwegian_employers,
                    "at": austrian_employers, "is": icelandic_employers, "se": swedish_employers,
                    "dk": danish_employers, "fi": finnish_employers, "lu": luxembourgish_employers,
                    "be": belgian_employers, "fr": french_employers, "ie": irish_employers,
                    "es": spanish_employers, "it": italian_employers, "pt": portuguese_employers}

REGION_SOURCES = {
    "uk": ("findaphd", "jobsacuk"),
    "de": (germany.SOURCE, german_universities.SOURCE, german_universities.DIRECT_SOURCE),
    "nl": (netherlands.SOURCE, dutch_employers.SOURCE),
    **{region: (module.SOURCE,) for region, module in EMPLOYER_REGIONS.items()},
}
EVIDENCE_REGIONS = ("de", "nl", *EMPLOYER_REGIONS)
EVIDENCE_SOURCES = tuple(source for region in EVIDENCE_REGIONS for source in REGION_SOURCES[region])
REGION_NAMES = {"de": "Germany", "nl": "Netherlands", "ch": "Switzerland", "no": "Norway",
                "at": "Austria", "is": "Iceland", "se": "Sweden",
                "dk": "Denmark", "fi": "Finland", "lu": "Luxembourg",
                "be": "Belgium", "fr": "France", "ie": "Ireland",
                "es": "Spain", "it": "Italy", "pt": "Portugal"}
REGION_ZONES = {"nl": netherlands.TIMEZONE, **{region: module.TIMEZONE for region, module in EMPLOYER_REGIONS.items()}}


def region_zone(region):
    return REGION_ZONES.get(region, germany.ZoneInfo("Europe/Berlin"))


def source_region(source):
    """The evidence region that a source, or one part of it such as "source:key", belongs to."""
    return next((region for region in EVIDENCE_REGIONS if source.split(":", 1)[0] in REGION_SOURCES[region]), "de")


def parse_region(value):
    aliases = {
        "uk": "uk", "gb": "uk", "united kingdom": "uk",
        "de": "de", "germany": "de", "deutschland": "de",
        "nl": "nl", "netherlands": "nl", "nederland": "nl",
        "ch": "ch", "switzerland": "ch", "schweiz": "ch", "suisse": "ch",
        "no": "no", "norway": "no", "norge": "no",
        "at": "at", "austria": "at", "österreich": "at",
        "is": "is", "iceland": "is", "ísland": "is",
        "se": "se", "sweden": "se", "sverige": "se",
        "dk": "dk", "denmark": "dk", "danmark": "dk",
        "fi": "fi", "finland": "fi", "suomi": "fi",
        "lu": "lu", "luxembourg": "lu", "luxemburg": "lu",
        "be": "be", "belgium": "be", "belgië": "be", "belgique": "be",
        "fr": "fr", "france": "fr",
        "ie": "ie", "ireland": "ie", "éire": "ie",
        "es": "es", "spain": "es", "españa": "es",
        "it": "it", "italy": "it", "italia": "it",
        "pt": "pt", "portugal": "pt",
    }
    normalized = aliases.get(value.strip().lower())
    if not normalized:
        names = ", ".join(f"{region} ({name})" for region, name in REGION_NAMES.items())
        raise argparse.ArgumentTypeError(f"supported regions: uk (United Kingdom), {names}")
    return normalized


def set_data_dir(data_dir):
    global DATA_DIR, PROFILE_PATH, DB_PATH, BROWSER_PROFILE_DIR
    DATA_DIR = os.path.abspath(data_dir)
    os.makedirs(DATA_DIR, exist_ok=True)
    PROFILE_PATH = os.path.join(DATA_DIR, "user_profile.md")
    DB_PATH = os.path.join(DATA_DIR, DB_FILENAME)
    BROWSER_PROFILE_DIR = os.path.join(DATA_DIR, ".browser_profile")

# ---------------------------------------------------------------------------
# SQLite storage layer (jobs.db)
#
# All SQL lives in this module. Agents must interact with the database only
# through the CLI subcommands defined in main(), never through raw SQL.
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id                      TEXT PRIMARY KEY,
    source                  TEXT NOT NULL,
    title                   TEXT NOT NULL,
    url                     TEXT NOT NULL,
    institution             TEXT,
    location                TEXT,
    deadline                TEXT,
    description             TEXT,
    needs_full_description  INTEGER NOT NULL DEFAULT 0,
    status                  TEXT NOT NULL DEFAULT 'unreviewed',
    reason                  TEXT,
    research_notes          TEXT,
    created_at              TEXT NOT NULL,
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS supervisors (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    name                    TEXT NOT NULL COLLATE NOCASE,
    academic_title          TEXT,
    email                   TEXT,
    institution             TEXT NOT NULL DEFAULT '' COLLATE NOCASE,
    department              TEXT,
    profile_url             TEXT,
    research_notes          TEXT,
    UNIQUE(name, institution)
);

CREATE TABLE IF NOT EXISTS job_supervisors (
    job_id                  TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    supervisor_id           INTEGER NOT NULL REFERENCES supervisors(id) ON DELETE CASCADE,
    PRIMARY KEY (job_id, supervisor_id)
);

CREATE TABLE IF NOT EXISTS timeline (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id                  TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    timestamp               TEXT NOT NULL,
    note                    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS applications (
    job_id                  TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    next_step               TEXT NOT NULL DEFAULT '',
    next_date               TEXT NOT NULL DEFAULT '',
    notes                   TEXT NOT NULL DEFAULT '',
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scrape_runs (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    ran_at                  TEXT NOT NULL,
    source                  TEXT NOT NULL,
    search_url              TEXT NOT NULL,
    pages_scanned           INTEGER NOT NULL,
    total_found             INTEGER NOT NULL,
    new_jobs_added          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS job_postings (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id                  TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source                  TEXT NOT NULL,
    external_id             TEXT NOT NULL,
    url                     TEXT NOT NULL,
    scraped_at              TEXT NOT NULL,
    UNIQUE(source, external_id)
);

CREATE TABLE IF NOT EXISTS nl_listing_info (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    posted TEXT NOT NULL,
    PRIMARY KEY (source, external_id),
    FOREIGN KEY (source, external_id) REFERENCES job_postings(source, external_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS de_listing_info (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    posted TEXT,
    subjects TEXT,
    PRIMARY KEY (source, external_id),
    FOREIGN KEY (source, external_id) REFERENCES job_postings(source, external_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS de_job_refresh (
    job_id                      TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    last_seen_at                TEXT,
    last_employer_listed_at     TEXT,
    official_url                TEXT,
    official_checked_at         TEXT,
    official_result             TEXT,
    official_deadline           TEXT,
    metadata_rank               INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS de_manual_job_fields (
    job_id                      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    field                       TEXT NOT NULL,
    PRIMARY KEY (job_id, field)
);
CREATE TABLE IF NOT EXISTS de_source_refresh (
    source                      TEXT PRIMARY KEY,
    checked_at                  TEXT NOT NULL,
    outcome                     TEXT NOT NULL,
    found                       INTEGER
);
CREATE TABLE IF NOT EXISTS de_source_attempts (
    id                          INTEGER PRIMARY KEY,
    source                      TEXT NOT NULL,
    checked_at                  TEXT NOT NULL,
    outcome                     TEXT NOT NULL,
    found                       INTEGER
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_timeline_job ON timeline(job_id);
CREATE INDEX IF NOT EXISTS idx_job_supervisors_sup ON job_supervisors(supervisor_id);
CREATE INDEX IF NOT EXISTS idx_job_postings_job ON job_postings(job_id);
CREATE INDEX IF NOT EXISTS idx_job_postings_ext ON job_postings(external_id);
"""

JOB_COLUMNS = (
    "source", "title", "url", "institution", "location", "deadline", "description",
    "needs_full_description", "status", "reason", "research_notes",
)
SUPERVISOR_COLUMNS = ("academic_title", "email", "department", "profile_url", "research_notes")

VALID_STATUSES = (
    "unreviewed", "pending", "shortlisted", "preparing", "contacted",
    "applied", "interviewing", "offer", "unsuccessful", "rejected",
)

def validate_status(status):
    if status is None:
        return None
    norm = status.strip().lower()
    if norm not in VALID_STATUSES:
        print(
            f"Error: Invalid status '{status}'. Valid statuses: {', '.join(VALID_STATUSES)}.",
            file=sys.stderr,
        )
        sys.exit(1)
    return norm

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()

def connect_db(path=None):
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # One transaction: committing each CREATE separately costs seconds on spinning disks.
    conn.executescript(f"BEGIN;{SCHEMA}COMMIT;")
    conn.execute(
        "INSERT OR IGNORE INTO job_postings (job_id, source, external_id, url, scraped_at) "
        "SELECT j.id, j.source, j.id, j.url, j.created_at FROM jobs j "
        "WHERE NOT EXISTS (SELECT 1 FROM job_postings p WHERE p.source=j.source AND p.external_id=j.id)"
    )
    conn.commit()
    return conn

@contextmanager
def db_session(path=None):
    """Opens jobs.db, commits on success, rolls back on error, always closes."""
    conn = connect_db(path)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def read_db_session():
    conn = sqlite3.connect(Path(DB_PATH).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("BEGIN")
        yield conn
    finally:
        conn.close()

def infer_source(job_id, url=""):
    lower_url = (url or "").lower()
    if "findaphd.com" in lower_url:
        return "findaphd"
    if "jobs.ac.uk" in lower_url:
        return "jobsacuk"
    prefix = job_id.split("_", 1)[0] if "_" in job_id else ""
    return f"portal:{prefix}" if prefix else "portal"

def get_canonical_job_id(conn, any_id):
    """Resolves any job_id or external posting id to the canonical job id."""
    if not any_id:
        return None
    row = conn.execute("SELECT id FROM jobs WHERE id = ?", (any_id,)).fetchone()
    if row:
        return row["id"]
    row = conn.execute("SELECT job_id FROM job_postings WHERE external_id = ?", (any_id,)).fetchone()
    if row:
        return row["job_id"]
    return any_id

def job_exists(conn, any_id):
    canon_id = get_canonical_job_id(conn, any_id)
    return conn.execute("SELECT 1 FROM jobs WHERE id = ?", (canon_id,)).fetchone() is not None

def insert_job(conn, job_id, title, url, source=None, description="", status="unreviewed",
               deadline=None, needs_full_description=False, institution=None, location=None,
               reason=None, created_at=None, updated_at=None, infer_deadline=True):
    """Inserts a job if its id is new. Also registers its primary posting in job_postings."""
    created = created_at or now_iso()
    src = source or infer_source(job_id, url)
    clean_title = clean_job_title(title) if title else ""
    dl = deadline or (parse_deadline(description or "") if infer_deadline else None)
    cur = conn.execute(
        "INSERT OR IGNORE INTO jobs (id, source, title, url, institution, location, deadline, description, "
        "needs_full_description, status, reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            job_id, src, clean_title or title or "", url or "", institution, location,
            dl, description or "", 1 if needs_full_description else 0, status or "unreviewed",
            reason, created, updated_at or created,
        ),
    )
    if cur.rowcount == 1:
        conn.execute(
            "INSERT OR IGNORE INTO job_postings (job_id, source, external_id, url, scraped_at) VALUES (?, ?, ?, ?, ?)",
            (job_id, src, job_id, url or "", created),
        )
        return True
    return False

def add_job_posting(conn, job_id, source, external_id, url, scraped_at=None):
    canon_id = get_canonical_job_id(conn, job_id)
    cur = conn.execute(
        "INSERT OR IGNORE INTO job_postings (job_id, source, external_id, url, scraped_at) VALUES (?, ?, ?, ?, ?)",
        (canon_id, source, external_id, url, scraped_at or now_iso()),
    )
    return cur.rowcount == 1

def update_job(conn, job_id, **fields):
    """Updates whitelisted job columns and bumps updated_at. Returns True if the job exists."""
    canon_id = get_canonical_job_id(conn, job_id)
    fields = {k: v for k, v in fields.items() if k in JOB_COLUMNS}
    if not fields:
        return job_exists(conn, canon_id)
    if "needs_full_description" in fields:
        fields["needs_full_description"] = 1 if fields["needs_full_description"] else 0
    assignments = ", ".join(f"{col} = ?" for col in fields)
    cur = conn.execute(
        f"UPDATE jobs SET {assignments}, updated_at = ? WHERE id = ?",
        (*fields.values(), now_iso(), canon_id),
    )
    return cur.rowcount == 1

def delete_job(conn, job_id):
    canon_id = get_canonical_job_id(conn, job_id)
    return conn.execute("DELETE FROM jobs WHERE id = ?", (canon_id,)).rowcount == 1

APPLICATION_FIELDS = ("next_step", "next_date", "notes")


def get_application(conn, job_id):
    """The user's own plan for a job; no refresh writes to it."""
    row = conn.execute("SELECT next_step, next_date, notes FROM applications WHERE job_id = ?", (job_id,)).fetchone()
    return dict(row) if row else dict.fromkeys(APPLICATION_FIELDS, "")


def save_application(conn, job_id, **fields):
    values = {**get_application(conn, job_id), **{name: fields[name] for name in APPLICATION_FIELDS if name in fields}}
    conn.execute("INSERT OR REPLACE INTO applications (next_step, next_date, notes, job_id, updated_at) VALUES (?, ?, ?, ?, ?)",
                 (*(values[name] for name in APPLICATION_FIELDS), job_id, now_iso()))


def lock_fields(conn, job_id, fields):
    """Keep values that the user has set from being replaced by the next refresh."""
    if any(row["source"] in EVIDENCE_SOURCES for row in get_job_postings(conn, job_id)):
        conn.executemany("INSERT OR IGNORE INTO de_manual_job_fields VALUES (?, ?)",
                         [(job_id, field) for field in DE_MANAGED_FIELDS if field in fields])


def job_region(source):
    """Region code of a source, or None when no region claims it."""
    if source.startswith("programme:"):
        return source.partition(":")[2]
    return next((region for region in EVIDENCE_REGIONS if source.split(":", 1)[0] in REGION_SOURCES[region]), None)


def all_jobs(conn):
    """Every job with the user's plan, the state of its ad and the start of its text."""
    return [dict(row) for row in conn.execute(
        "SELECT j.id, j.source, j.title, j.url, j.institution, j.location, j.deadline, j.status, j.created_at, "
        "substr(j.description, 1, 1500) AS excerpt, a.next_step, a.next_date, a.notes, "
        "CASE WHEN r.official_url = j.url THEN r.official_result END AS ad_state, "
        "(SELECT group_concat(i.subjects, '; ') FROM job_postings p JOIN de_listing_info i USING(source, external_id) "
        "WHERE p.job_id = j.id) AS subjects "
        "FROM jobs j LEFT JOIN applications a ON a.job_id = j.id LEFT JOIN de_job_refresh r ON r.job_id = j.id"
    )]


def job_overview(conn, job):
    """Start, duration and summary of one job as the regional exports give them."""
    region = job_region(job["source"])
    if region not in EVIDENCE_REGIONS:
        return {}
    if region == "nl":
        row = conn.execute("SELECT i.posted FROM job_postings p JOIN nl_listing_info i USING(source, external_id) "
                           "WHERE p.job_id = ? ORDER BY p.scraped_at DESC", (job["id"],)).fetchone()
        return dutch_employers.overview(job, get_job_postings(conn, job["id"]), row["posted"] if row else None)
    row = conn.execute("SELECT p.url, i.posted, i.subjects FROM job_postings p JOIN de_listing_info i USING(source, external_id) "
                       "WHERE p.job_id = ? ORDER BY i.posted DESC", (job["id"],)).fetchone()
    info = dict(row) if row else {}
    return german_universities.overview(job, info or None) if region == "de" else EMPLOYER_REGIONS[region].overview(job, info.get("posted"))


def add_timeline(conn, job_id, note, timestamp=None, touch=True):
    canon_id = get_canonical_job_id(conn, job_id)
    ts = timestamp or now_iso()
    conn.execute("INSERT INTO timeline (job_id, timestamp, note) VALUES (?, ?, ?)", (canon_id, ts, note))
    if touch:
        conn.execute("UPDATE jobs SET updated_at = ? WHERE id = ?", (now_iso(), canon_id))

def get_job(conn, job_id):
    canon_id = get_canonical_job_id(conn, job_id)
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (canon_id,)).fetchone()
    return dict(row) if row else None

def get_job_postings(conn, job_id):
    canon_id = get_canonical_job_id(conn, job_id)
    rows = conn.execute(
        "SELECT source, external_id, url, scraped_at FROM job_postings WHERE job_id = ? ORDER BY id",
        (canon_id,),
    ).fetchall()
    return [dict(r) for r in rows]

def get_timeline(conn, job_id):
    canon_id = get_canonical_job_id(conn, job_id)
    rows = conn.execute("SELECT timestamp, note FROM timeline WHERE job_id = ? ORDER BY id", (canon_id,)).fetchall()
    return [dict(r) for r in rows]

def get_job_supervisors(conn, job_id):
    canon_id = get_canonical_job_id(conn, job_id)
    rows = conn.execute(
        "SELECT s.* FROM supervisors s JOIN job_supervisors js ON js.supervisor_id = s.id "
        "WHERE js.job_id = ? ORDER BY s.id",
        (canon_id,),
    ).fetchall()
    return [dict(r) for r in rows]

def log_scrape_run(conn, source, search_url, pages_scanned, total_found, new_jobs_added):
    conn.execute(
        "INSERT INTO scrape_runs (ran_at, source, search_url, pages_scanned, total_found, new_jobs_added) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (now_iso(), source, search_url, pages_scanned, total_found, new_jobs_added),
    )

# --- Supervisor normalisation ------------------------------------------------

HONORIFIC_RE = re.compile(r"^(?:(?:assoc(?:iate)?\.?\s+)?prof(?:essor)?\.?|dr\.?|mr\.?|mrs\.?|ms\.?|miss|d)\s+", re.I)

def clean_supervisor_name(name):
    """Strips honorifics (Dr, Prof, Assoc Prof, ...) so 'Dr A Smith' and 'A Smith' map to one profile."""
    name = re.sub(r"\s+", " ", name or "").strip(" ,;")
    previous = None
    while previous != name:
        previous = name
        name = HONORIFIC_RE.sub("", name).strip()
    return name

def honorific_title(name):
    lowered = (name or "").strip().lower()
    if re.match(r"^assoc(?:iate)?\.?\s+prof", lowered):
        return "Associate Professor"
    if re.match(r"^prof(?:essor)?\.?\s", lowered):
        return "Professor"
    return None

def upsert_supervisor(conn, name, institution=None, **fields):
    """Creates or enriches a supervisor profile keyed on (name, institution). Returns the supervisor id."""
    clean_name = clean_supervisor_name(name)
    if not clean_name:
        return None
    inst = re.sub(r"\s+", " ", institution or "").strip()
    fields = {
        k: (v.strip() if isinstance(v, str) else v)
        for k, v in fields.items()
        if k in SUPERVISOR_COLUMNS and v not in (None, "")
    }

    row = conn.execute("SELECT id FROM supervisors WHERE name = ? AND institution = ?", (clean_name, inst)).fetchone()
    if not row and inst:
        # Upgrade a profile previously stored without an institution
        row = conn.execute("SELECT id FROM supervisors WHERE name = ? AND institution = ''", (clean_name,)).fetchone()
        if row:
            conn.execute("UPDATE supervisors SET institution = ? WHERE id = ?", (inst, row["id"]))
    if not row and not inst:
        # Reuse an existing profile when the name is unambiguous
        matches = conn.execute("SELECT id FROM supervisors WHERE name = ?", (clean_name,)).fetchall()
        if len(matches) == 1:
            row = matches[0]

    if row:
        if fields:
            assignments = ", ".join(f"{col} = ?" for col in fields)
            conn.execute(f"UPDATE supervisors SET {assignments} WHERE id = ?", (*fields.values(), row["id"]))
        return row["id"]

    columns = ["name", "institution", *fields.keys()]
    placeholders = ", ".join("?" for _ in columns)
    cur = conn.execute(
        f"INSERT INTO supervisors ({', '.join(columns)}) VALUES ({placeholders})",
        (clean_name, inst, *fields.values()),
    )
    return cur.lastrowid

def link_supervisor(conn, job_id, supervisor_id):
    canon_id = get_canonical_job_id(conn, job_id)
    conn.execute(
        "INSERT OR IGNORE INTO job_supervisors (job_id, supervisor_id) VALUES (?, ?)",
        (canon_id, supervisor_id),
    )

SUPERVISOR_STRING_RE = re.compile(
    r"\s*(?P<name>[^<(,]+?)\s*"
    r"(?:<\s*(?P<email>[^<>]+?)\s*>)?\s*"
    r"(?:\((?P<aff>(?:[^()]|\([^()]*\))*)\))?\s*"
    r"(?:,|$)"
)

def _split_affiliation(aff):
    if not aff:
        return None, None
    parts = aff.split(",", 1)
    inst = parts[0].split(";")[0].strip()
    dept = parts[1].strip() if len(parts) > 1 else None
    return inst or None, dept or None

def parse_supervisor_entries(raw, default_institution=None):
    """Normalises supervisor data from portals/ingest files into dicts.

    Accepts a list of dicts ({name, email, university|institution, department, profile_url})
    or strings like 'Dr A Smith < a@uni.ac.uk > (Uni, Dept), B Jones < b@uni.ac.uk >'.
    """
    if not raw:
        return []
    if isinstance(raw, (str, dict)):
        raw = [raw]
    entries = []
    for item in raw:
        if isinstance(item, dict):
            name = item.get("name", "")
            if clean_supervisor_name(name):
                entries.append({
                    "name": name,
                    "email": item.get("email"),
                    "institution": item.get("institution") or item.get("university") or default_institution,
                    "department": item.get("department"),
                    "profile_url": item.get("profile_url") or item.get("url"),
                    "academic_title": item.get("academic_title") or honorific_title(name),
                })
        elif isinstance(item, str):
            text = item.strip()
            pos = 0
            while pos < len(text):
                match = SUPERVISOR_STRING_RE.match(text, pos)
                if not match or match.end() == pos:
                    break
                pos = match.end()
                name = match.group("name")
                if not clean_supervisor_name(name):
                    continue
                inst, dept = _split_affiliation(match.group("aff"))
                entries.append({
                    "name": name,
                    "email": match.group("email"),
                    "institution": inst or default_institution,
                    "department": dept,
                    "academic_title": honorific_title(name),
                })
    return entries

def link_supervisors_for_job(conn, job_id, raw_supervisors, default_institution=None):
    linked = 0
    for entry in parse_supervisor_entries(raw_supervisors, default_institution):
        sup_id = upsert_supervisor(
            conn,
            entry["name"],
            entry.get("institution"),
            email=entry.get("email"),
            department=entry.get("department"),
            profile_url=entry.get("profile_url"),
            academic_title=entry.get("academic_title"),
        )
        if sup_id:
            link_supervisor(conn, job_id, sup_id)
            linked += 1
    return linked

def primary_institution(institutions):
    """Returns the first institution name, stripping trailing '(Department)' qualifiers."""
    if isinstance(institutions, str):
        institutions = [institutions]
    for inst in institutions or []:
        name = re.sub(r"\s*\(.*\)\s*$", "", inst or "")
        name = re.sub(r"\s+", " ", name).strip()
        if name:
            return name
    return None

def fold_description(description, training=None, trajectory=None):
    """Folds portal-specific Training / Career Trajectory sections into the main description."""
    parts = [(description or "").strip()]
    if training and training.strip():
        parts.append("Training:\n\n" + training.strip())
    if trajectory and trajectory.strip():
        parts.append("Career Trajectory:\n\n" + trajectory.strip())
    return "\n\n".join(p for p in parts if p)

def get_target_url(key):
    try:
        with open(PROFILE_PATH, "r") as f:
            content = f.read()
            match = re.search(r"\*\*" + key + r":\*\*\s*(https?://[^\s]+)", content)
            if match and "Coming Soon" not in match.group(1):
                return match.group(1).strip()
    except Exception:
        pass
    return None

MONTHS_MAP = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12
}

DEADLINE_KEYWORDS_RE = re.compile(
    r"(?:deadline|closing date|closes|apply by|applications?\s+close|applications?\s+until|open\s+(?:for\s+applications\s+)?until)",
    re.I,
)

DEADLINE_DATE_RE = re.compile(
    r"(?:"
    r"(?P<iso>\d{4}-\d{2}-\d{2})"
    r"|"
    r"(?P<day>\d{1,2})[ \t]*(?:st|nd|rd|th)?[ \t]+(?P<month>[A-Za-z]+)[ \t]+(?P<year>202\d)"
    r"|"
    r"(?P<month_mdy>[A-Za-z]+)[ \t]+(?P<day_mdy>\d{1,2})[ \t]*(?:st|nd|rd|th)?,?[ \t]+(?P<year_mdy>202\d)"
    r"|"
    r"(?P<day_sl>\d{1,2})/(?P<month_sl>\d{1,2})/(?P<year_sl>202\d)"
    r")",
    re.I,
)

DEADLINE_REV_RE = re.compile(
    r"(\d{1,2})[ \t]*(?:st|nd|rd|th)?[ \t]+([A-Za-z]+)[ \t]+(202\d)[^.\n]{0,45}?(?:deadline|closing date|applications close|closes)",
    re.I,
)

def _is_valid_deadline_bridge(bridge):
    if len(bridge) > 45 or bridge.count("\n") > 2:
        return False
    if re.search(r"(?<!\b[ap]\.m)\.\s+[A-Z]", bridge, re.I) or bridge.strip().endswith("."):
        return False
    return True

def _parse_date_match(m):
    iso = m.group("iso")
    if iso:
        return iso
    if m.group("day") and m.group("month") and m.group("year"):
        day = int(m.group("day"))
        month = MONTHS_MAP.get(m.group("month").lower())
        year = int(m.group("year"))
        if month and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
    if m.group("month_mdy") and m.group("day_mdy") and m.group("year_mdy"):
        day = int(m.group("day_mdy"))
        month = MONTHS_MAP.get(m.group("month_mdy").lower())
        year = int(m.group("year_mdy"))
        if month and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
    if m.group("day_sl") and m.group("month_sl") and m.group("year_sl"):
        day = int(m.group("day_sl"))
        month = int(m.group("month_sl"))
        year = int(m.group("year_sl"))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
    return None

def parse_deadline(text):
    """Parses standard UK PhD application closing dates into ISO YYYY-MM-DD.
    Returns None if no unambiguous deadline date is detected.
    """
    if not text:
        return None

    candidates = []

    # 1. Forward search: deadline keywords followed by bounded bridge and date
    for m in DEADLINE_KEYWORDS_RE.finditer(text):
        sub = text[m.end():m.end() + 100]
        for m_date in DEADLINE_DATE_RE.finditer(sub):
            bridge = sub[:m_date.start()]
            if not _is_valid_deadline_bridge(bridge):
                continue
            iso = _parse_date_match(m_date)
            if iso:
                candidates.append(iso)
                break

    # 2. Reverse pattern: Date first then deadline keyword on same line
    m_rev = DEADLINE_REV_RE.search(text)
    if m_rev:
        day = int(m_rev.group(1))
        month = MONTHS_MAP.get(m_rev.group(2).lower())
        year = int(m_rev.group(3))
        if month and 1 <= day <= 31:
            candidates.append(f"{year:04d}-{month:02d}-{day:02d}")

    return min(candidates) if candidates else None

INLINE_TAGS = (
    "a", "strong", "b", "em", "i", "u", "span", "sup", "sub",
    "small", "mark", "abbr", "code", "font",
)

INSTITUTION_KEYWORD_RE = re.compile(
    r"\b(?:University|College|Institute|School\s+of|Faculty\s+of|Academy|Conservatoire|Polytechnic|Centre|Center)\b",
    re.I,
)

def extract_findaphd_metadata(html_or_soup):
    """Extracts structured header and key-info badges (institution, department,
    supervisors, closing date, funding) from FindAPhD project and programme pages.
    """
    soup = html_or_soup if hasattr(html_or_soup, "select_one") else BeautifulSoup(html_or_soup or "", "html.parser")
    inst_el = soup.select_one(
        ".phd-header__institution, .phd-programme__institution, .programme-header__institution, "
        ".phd-institution, .instProgDesc .inst-name"
    )
    dept_el = soup.select_one(".phd-header__department, .phd-programme__department, .programme-header__department")
    institution = inst_el.get_text(" ", strip=True) if inst_el else None
    department = dept_el.get_text(" ", strip=True) if dept_el else None

    if not institution:
        # Fallback to heading pattern: e.g. "President’s PhD Scholarships at Imperial College London"
        h_el = soup.select_one("h1, .phd-header__phd-title, .phd-programme-description h1, .phd-programme-description h2")
        if h_el:
            h_text = h_el.get_text(" ", strip=True)
            m_at = re.search(r"\bat\s+(?:the\s+)?([A-Z][A-Za-z0-9'’&.,\-\s]+?)(?:\s*\(.*?\))?$", h_text)
            if m_at:
                candidate = re.sub(r"\s+", " ", m_at.group(1)).strip(" .,;")
                if candidate and INSTITUTION_KEYWORD_RE.search(candidate):
                    institution = candidate

    supervisors = []
    closing_text = None
    funding = None
    for span in soup.select(".key-info .key-info__content"):
        text = re.sub(r"\s+", " ", span.get_text(" ", strip=True)).strip()
        if not text:
            continue
        icon_classes = " ".join(" ".join(i.get("class", [])) for i in span.find_all("i")).lower()
        if "fa-calendar" in icon_classes:
            closing_text = text
        elif any(k in icon_classes for k in ("fa-wallet", "fa-pound", "fa-sterling", "fa-coins", "fa-money")):
            funding = text
        elif not icon_classes or "fa-user" in icon_classes:
            links = [a.get_text(" ", strip=True) for a in span.find_all("a") if a.get_text(" ", strip=True)]
            candidates = links if links else [s.strip() for s in re.split(r"\s*,\s*", text) if s.strip()]
            for cand in candidates:
                low = cand.lower()
                if any(bad in low for bad in ("funded", "project", "students", "year round", "deadline")):
                    continue
                if clean_supervisor_name(cand):
                    supervisors.append(cand)

    deadline = parse_deadline(f"Closing Date: {closing_text}") if closing_text else None
    return {
        "institution": institution or None,
        "department": department or None,
        "supervisors": supervisors,
        "closing_text": closing_text,
        "deadline": deadline,
        "funding": funding,
    }

def sanitise_html_text(html_content):
    """Sanitises raw HTML by decomposing non-content tags (form, select, option,
    nav, footer, header, script, style, modals, cookies) and returning clean body text.
    Preserves structured FindAPhD header/key-info fields placed outside .phd-sections__description.
    """
    if not html_content:
        return ""
    soup = BeautifulSoup(html_content, "html.parser")
    for tag in soup.select(
        "form, select, option, nav, footer, header, script, style, noscript, "
        ".modal, [class*='modal'], [id*='modal'], [class*='cookie'], [id*='cookie'], "
        ".breadcrumb, [class*='breadcrumb'], [class*='promo-banner'], [class*='study-fair'], "
        "[class*='studyfair'], .phd-enquiry-form"
    ):
        tag.decompose()

    for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        if "All PhD Opportunities Pages" in heading.get_text(" ", strip=True):
            nxt = heading.find_next_sibling()
            if nxt and nxt.name in ("ul", "ol"):
                nxt.decompose()
            heading.decompose()

    meta = extract_findaphd_metadata(soup)
    header_lines = []
    if meta["institution"]:
        header_lines.append(f"Institution: {meta['institution']}")
    if meta["department"]:
        header_lines.append(f"Department: {meta['department']}")
    if meta["supervisors"]:
        header_lines.append(f"Supervisors: {', '.join(meta['supervisors'])}")
    if meta["closing_text"]:
        header_lines.append(f"Closing Date: {meta['closing_text']}")
    if meta["funding"]:
        header_lines.append(f"Funding: {meta['funding']}")

    desc_elem = soup.select_one(
        ".phd-sections__description, .phd-project-description, .project-description, "
        ".phd-programme-description, .programme-description, .course-description, .instProgDesc, "
        ".dept-desc, article, main"
    )
    if not desc_elem:
        desc_elem = soup.find("body") or soup

    for br in desc_elem.find_all("br"):
        br.replace_with("\n")
    for inline in desc_elem.find_all(INLINE_TAGS):
        inline.unwrap()
    desc_elem.smooth()

    raw_lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in desc_elem.get_text("\n").splitlines()]
    lines = []
    in_subject_dir = False
    for ln in raw_lines:
        if not ln:
            continue
        if ln == "All PhD Opportunities Pages":
            in_subject_dir = True
            continue
        if in_subject_dir:
            if re.match(r"^[A-Za-z][A-Za-z ,&\-]+\(\d+\)$", ln):
                continue
            in_subject_dir = False
        if re.search(r"^(?:FREE\s+)?PhD\s+Study\s+Fair\b|^\|\s*REGISTER\s+NOW\b", ln, re.I):
            continue
        if re.match(r"^(?:Apply Online|Visit website)$", ln, re.I):
            continue
        lines.append(ln)

    cleaned_text = "\n\n".join(lines)
    cut_idx = cleaned_text.find("Register your interest for this PhD")
    if cut_idx != -1:
        cleaned_text = cleaned_text[:cut_idx].strip()
    if header_lines:
        header_block = "\n".join(header_lines)
        return f"{header_block}\n\n{cleaned_text}" if cleaned_text else header_block
    return cleaned_text

def clean_job_title(raw_title="", link_elem=None, card=None):
    """Extracts a clean, concise project title, stripping boilerplate buttons
    ("More details", "Read more"), institution names, and card fragments.
    """
    title = ""
    if link_elem:
        heading = link_elem.find(["h1", "h2", "h3", "h4", "h5"])
        if heading:
            title = heading.get_text(" ", strip=True)
        elif hasattr(link_elem, "get") and "phd-result__title" in link_elem.get("class", []):
            title = link_elem.get_text(" ", strip=True)

    if not title and card:
        card_title_elem = card.select_one(".phd-result__title, h3, h4")
        if card_title_elem:
            title = card_title_elem.get_text(" ", strip=True)

    if not title:
        title = raw_title or (link_elem.get_text(" ", strip=True) if link_elem else "")

    title = re.sub(r"\s+", " ", title).strip()

    prefixes = [
        r"^more\s+details\s*",
        r"^read\s+more\s*",
        r"^view\s+programme\s*",
        r"^find\s+out\s+more\s*",
    ]
    suffixes = [
        r"\s*more\s+details$",
        r"\s*read\s+more$",
        r"\s*view\s+programme$",
        r"\s*find\s+out\s+more$",
        r"\s*Funded\s+PhD\s+Programme.*$",
    ]

    changed = True
    while changed:
        changed = False
        for p in prefixes:
            new_title = re.sub(p, "", title, flags=re.I).strip()
            if new_title != title:
                title = new_title
                changed = True
        for s in suffixes:
            new_title = re.sub(s, "", title, flags=re.I).strip()
            if new_title != title:
                title = new_title
                changed = True

    return title

def is_cloudflare_blocked_text(text):
    if not text:
        return True
    lower = text.lower()
    return any(
        ind in lower
        for ind in [
            "just a moment",
            "attention required",
            "checking your browser",
            "sorry, you have been blocked",
            "enable javascript and cookies to continue",
            "performing security verification",
            "verification successful. waiting for",
            "verifying you are human",
            "performance and security by\n\ncloudflare",
            "performance and security by cloudflare",
        ]
    )

def _is_page_on_cloudflare(page_obj):
    challenge_indicators = [
        "just a moment",
        "attention required",
        "checking your browser",
        "security verification",
    ]
    try:
        curr_title = (page_obj.title() or "").strip().lower()
    except Exception:
        return True

    if (
        not curr_title
        or curr_title in ("www.findaphd.com", "findaphd.com")
        or any(indicator in curr_title for indicator in challenge_indicators)
    ):
        return True

    try:
        html = page_obj.content()
        if isinstance(html, str) and is_cloudflare_blocked_text(html):
            return True
    except Exception:
        pass

    return False

def _safe_close(obj):
    if obj is not None:
        try:
            obj.close()
        except Exception:
            pass

def wait_for_cloudflare(page_obj, timeout_ms=45000):
    if not _is_page_on_cloudflare(page_obj):
        return True

    print("[AntiBot] Cloudflare challenge detected. Waiting for clearance (or click the checkbox in Chrome)...", file=sys.stderr)
    start_time = time.time()
    attempt = 0
    while time.time() - start_time < (timeout_ms / 1000):
        if not _is_page_on_cloudflare(page_obj):
            print("[AntiBot] Cloudflare challenge cleared.", file=sys.stderr)
            time.sleep(2)
            return True

        # Wait passively on first 2 checks so non-interactive Turnstile can auto-resolve untouched
        if attempt >= 2 and attempt % 2 == 0:
            try:
                for frame in page_obj.frames:
                    if "challenges.cloudflare.com" in frame.url:
                        for selector in ["input[type='checkbox']", ".ctp-checkbox-label", "#challenge-stage", "body"]:
                            elem = frame.locator(selector)
                            if elem.count() > 0:
                                elem.first.click(timeout=1000)
                                break
            except Exception:
                pass

        attempt += 1
        time.sleep(1.5)

    print("[AntiBot] Warning: Cloudflare challenge did not resolve within timeout.", file=sys.stderr)
    return False

def scrape_findaphd(conn, browser_or_context):
    base_url = get_target_url("FindAPhD_URL")
    if not base_url:
        print("Warning: FindAPhD_URL not found, skipping.", file=sys.stderr)
        return (0, 0)

    owns_context = False
    if hasattr(browser_or_context, "new_context"):
        context = browser_or_context.new_context()
        owns_context = True
    else:
        context = browser_or_context

    page_obj = context.new_page()
    try:
        page = 1
        pages_scanned = 0
        new_total = 0
        seen_this_run = set()
        while True:
            url = base_url if page == 1 else f"{base_url}&PG={page}"
            print(f"[FindAPhD] Scraping search page {page}...", file=sys.stderr)
            page_obj.goto(url, wait_until="domcontentloaded")
            try:
                page_obj.wait_for_load_state("load", timeout=10000)
            except Exception:
                pass
            page_obj.wait_for_timeout(2000)

            # Cloudflare Turnstile challenge gate
            cleared = wait_for_cloudflare(page_obj, timeout_ms=45000)
            if not cleared:
                print(f"[FindAPhD] Cloudflare challenge unresolved on page {page}. Halting scraper.", file=sys.stderr)
                break
            pages_scanned += 1

            html = None
            for attempt in range(3):
                try:
                    html = page_obj.content()
                    break
                except Exception:
                    page_obj.wait_for_timeout(2000)
            if html is None:
                html = page_obj.content()

            soup = BeautifulSoup(html, "html.parser")
            results = soup.find_all("a", href=lambda x: x and ("/phds/project/" in x or "/phds/program" in x))

            if not results:
                page_title = page_obj.title().lower()
                if any(ind in page_title for ind in ["just a moment", "attention required", "checking your browser"]):
                    print(f"[FindAPhD] Blocked by Cloudflare on page {page}. Stopping pagination.", file=sys.stderr)
                else:
                    print(f"[FindAPhD] No results found on page {page}. Stopping pagination.", file=sys.stderr)
                break

            page_job_ids = set()
            new_on_page = 0
            for link_elem in results:
                href = link_elem["href"]
                job_url = href if href.startswith("http") else f"https://www.findaphd.com{href if href.startswith('/') else '/' + href}"
                card = link_elem.find_parent("div", class_=lambda x: x and "row" in x)
                title = clean_job_title(link_elem.text, link_elem=link_elem, card=card)
                if not title:
                    continue
                job_id = href.split("?")[-1] if "?" in href else href.strip("/")
                snippet = card.text.strip().replace("\n", " ") if card else "No snippet available."

                page_job_ids.add(job_id)
                if insert_job(
                    conn, job_id, title, job_url, source="findaphd", description=snippet,
                    deadline=parse_deadline(snippet), needs_full_description=True,
                ):
                    new_on_page += 1
            conn.commit()
            new_total += new_on_page

            if not page_job_ids or page_job_ids.issubset(seen_this_run):
                print(f"[FindAPhD] No new listings on page {page} compared to current session. Reached end of pagination.", file=sys.stderr)
                break

            print(f"[FindAPhD] Page {page}: {len(page_job_ids)} listings found ({new_on_page} new to database).", file=sys.stderr)
            seen_this_run.update(page_job_ids)
            page += 1

        if pages_scanned == 0:
            raise RuntimeError("FindAPhD failed to clear Cloudflare on page 1")

        log_scrape_run(conn, "findaphd", base_url, pages_scanned, len(seen_this_run), new_total)
        conn.commit()

        # Initialise fast curl_cffi session with persistent browser cookies if available
        curl_session = None
        if cffi_requests:
            try:
                cookies = {c['name']: c['value'] for c in context.cookies()}
                ua = page_obj.evaluate("navigator.userAgent")
                curl_session = cffi_requests.Session(impersonate="chrome131")
                curl_session.cookies.update(cookies)
                curl_session.headers.update({"User-Agent": ua})
            except Exception as e:
                print(f"[FindAPhD] Warning: Could not initialise curl_cffi session ({e}), falling back to browser.", file=sys.stderr)

        def _apply_findaphd_detail(job_id, raw_html):
            desc_text = sanitise_html_text(raw_html)
            if not desc_text or is_cloudflare_blocked_text(desc_text):
                return False
            meta = extract_findaphd_metadata(raw_html)
            fields = {"description": desc_text, "needs_full_description": False}
            if meta["institution"]:
                fields["institution"] = meta["institution"]
            dl = meta["deadline"] or parse_deadline(desc_text)
            if dl:
                fields["deadline"] = dl
            update_job(conn, job_id, **fields)
            if meta["supervisors"]:
                sup_entries = [
                    {"name": s, "institution": meta["institution"], "department": meta["department"]}
                    for s in meta["supervisors"]
                ]
                link_supervisors_for_job(conn, job_id, sup_entries, default_institution=meta["institution"])
            conn.commit()
            return True

        rows = conn.execute(
            "SELECT id, url, status, description, needs_full_description FROM jobs WHERE url LIKE '%findaphd%' ORDER BY rowid"
        ).fetchall()
        for row in rows:
            needs_desc = (
                (row["status"] == "unreviewed" and row["needs_full_description"])
                or is_cloudflare_blocked_text(row["description"] or "")
            )
            if not needs_desc:
                continue
            job_id, job_url = row["id"], row["url"]
            print(f"[FindAPhD] Fetching full description for {job_url}...", file=sys.stderr)
            description_extracted = False

            # Fast Description Fetching via TLS Fingerprinting (curl_cffi)
            if curl_session:
                try:
                    time.sleep(random.uniform(0.5, 1.5))
                    resp = curl_session.get(job_url, timeout=12)
                    if resp.status_code == 200 and not is_cloudflare_blocked_text(resp.text):
                        description_extracted = _apply_findaphd_detail(job_id, resp.text)
                    elif resp.status_code in (403, 503):
                        curl_session = None
                except Exception as e:
                    print(f"[FindAPhD] curl_cffi fetch failed ({e}), falling back to browser...", file=sys.stderr)
                    curl_session = None

            # Fallback to browser navigation if curl_cffi did not extract description
            if not description_extracted:
                try:
                    time.sleep(random.uniform(1.5, 3.0))
                    page_obj.goto(job_url, wait_until="domcontentloaded")
                    wait_for_cloudflare(page_obj, timeout_ms=20000)
                    try:
                        page_obj.wait_for_selector(".phd-sections__description, .phd-project-description, .project-description, .phd-programme-description, .programme-description, .course-description, .instProgDesc", timeout=4000)
                    except Exception:
                        pass
                    page_obj.evaluate("window.scrollBy(0, 500)")
                    time.sleep(0.5)
                    _apply_findaphd_detail(job_id, page_obj.content())
                except Exception as e:
                    print(f"[FindAPhD] Failed to fetch {job_url}: {e}", file=sys.stderr)

        return (len(seen_this_run), new_total)
    finally:
        _safe_close(page_obj)
        if owns_context:
            _safe_close(context)

def scrape_jobsacuk(conn, browser_or_context):
    base_url = get_target_url("JobsAcUk_URL")
    if not base_url:
        print("Warning: JobsAcUk_URL not found, skipping.", file=sys.stderr)
        return (0, 0)

    owns_context = False
    if hasattr(browser_or_context, "new_context"):
        context = browser_or_context.new_context()
        owns_context = True
    else:
        context = browser_or_context

    page_obj = context.new_page()
    try:
        start_index = 1
        pages_scanned = 0
        new_jobs = {}
        seen_this_run = set()

        while True:
            url = base_url if start_index == 1 else f"{base_url}&pageSize=25&startIndex={start_index}"
            print(f"[JobsAcUk] Scraping search page (startIndex {start_index})...", file=sys.stderr)
            page_obj.goto(url, wait_until="domcontentloaded")
            time.sleep(random.uniform(3, 6))
            pages_scanned += 1

            links = page_obj.locator('a[href^="/job/"]').all()
            if not links:
                print(f"[JobsAcUk] No results found on startIndex {start_index}. Stopping pagination.", file=sys.stderr)
                break

            page_job_ids = set()
            new_on_page = 0
            for link in links:
                href = link.get_attribute("href")
                title = link.inner_text().strip()
                if not href or not title:
                    continue
                full_url = f"https://www.jobs.ac.uk{href}"
                job_id = href.split('/')[2] if len(href.split('/')) > 2 else href
                page_job_ids.add(job_id)
                if job_id not in new_jobs and not job_exists(conn, job_id):
                    new_jobs[job_id] = {"title": title, "url": full_url}
                    new_on_page += 1

            if not page_job_ids or page_job_ids.issubset(seen_this_run):
                print(f"[JobsAcUk] StartIndex {start_index} contains only previously seen listings from current session. Reached end of pagination.", file=sys.stderr)
                break

            print(f"[JobsAcUk] StartIndex {start_index}: {len(page_job_ids)} listings found ({new_on_page} new to database).", file=sys.stderr)
            seen_this_run.update(page_job_ids)
            start_index += 25

        for job_id, job in new_jobs.items():
            print(f"[JobsAcUk] Fetching full description for {job['url']}...", file=sys.stderr)
            description, deadline = "Failed to fetch.", None
            try:
                page_obj.goto(job["url"], wait_until="domcontentloaded")
                page_obj.evaluate("window.scrollBy(0, 500)")
                time.sleep(random.uniform(2, 4))
                page_obj.evaluate("window.scrollBy(0, 500)")
                clean_desc = sanitise_html_text(page_obj.content())
                description = clean_desc if clean_desc else "Failed to extract description."
                deadline = parse_deadline(clean_desc)
            except Exception as e:
                print(f"[JobsAcUk] Failed to fetch {job['url']}: {e}", file=sys.stderr)
            insert_job(conn, job_id, job["title"], job["url"], source="jobsacuk", description=description, deadline=deadline)
            conn.commit()
            time.sleep(random.uniform(5, 10))

        log_scrape_run(conn, "jobsacuk", base_url, pages_scanned, len(seen_this_run), len(new_jobs))
        conn.commit()

        return (len(seen_this_run), len(new_jobs))
    finally:
        _safe_close(page_obj)
        if owns_context:
            _safe_close(context)

def _clean_stale_singleton_locks(profile_dir, force=False):
    """Removes stale Chrome SingletonLock/Socket/Cookie files in profile_dir.
    On macOS/Linux, SingletonLock is a symlink whose target ends with '-<pid>'.
    If force=False, only removes locks when the target PID is no longer alive.
    """
    lock_path = os.path.join(profile_dir, "SingletonLock")
    should_clean = force
    if not should_clean and (os.path.islink(lock_path) or os.path.exists(lock_path)):
        try:
            target = os.readlink(lock_path)
            pid_str = target.rsplit("-", 1)[-1]
            pid = int(pid_str)
            os.kill(pid, 0)  # Checks if process exists; raises OSError if dead
        except (OSError, ValueError):
            should_clean = True

    if should_clean:
        for name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            p = os.path.join(profile_dir, name)
            if os.path.islink(p) or os.path.exists(p):
                try:
                    os.unlink(p)
                except OSError:
                    pass
    return should_clean

def sync_playwright():
    """Load the browser backend only for the existing UK scraper."""
    try:
        from patchright.sync_api import sync_playwright as factory
    except ImportError:
        from playwright.sync_api import sync_playwright as factory
    return factory()


def command_scrape():
    user_data_dir = BROWSER_PROFILE_DIR
    os.makedirs(user_data_dir, exist_ok=True)
    _clean_stale_singleton_locks(user_data_dir, force=False)
    launch_kwargs = {
        "user_data_dir": user_data_dir,
        "headless": False,
        "no_viewport": True,
    }

    failed_boards = []
    res_find = (0, 0)
    res_jobs = (0, 0)

    with db_session() as conn, sync_playwright() as p:
        try:
            browser_or_context = p.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
        except Exception as chrome_err:
            err_msg = str(chrome_err)
            if "Opening in existing browser session" in err_msg or "ProcessSingleton" in err_msg:
                print(
                    "[Scraper] Detected stale Chrome profile lock in .browser_profile; cleaning up and retrying once...",
                    file=sys.stderr,
                )
                _clean_stale_singleton_locks(user_data_dir, force=True)
                time.sleep(1)
                try:
                    browser_or_context = p.chromium.launch_persistent_context(channel="chrome", **launch_kwargs)
                except Exception as retry_err:
                    print(f"[Scraper] Error: Failed to launch system Google Chrome: {retry_err}", file=sys.stderr)
                    raise
            else:
                print(f"[Scraper] Error: Failed to launch system Google Chrome: {chrome_err}", file=sys.stderr)
                raise

        try:
            try:
                res_find = scrape_findaphd(conn, browser_or_context)
            except Exception as find_err:
                failed_boards.append("findaphd")
                print(f"[Scraper] Error scraping FindAPhD: {find_err}", file=sys.stderr)
            try:
                res_jobs = scrape_jobsacuk(conn, browser_or_context)
            except Exception as jobs_err:
                failed_boards.append("jobsacuk")
                print(f"[Scraper] Error scraping jobs.ac.uk: {jobs_err}", file=sys.stderr)
        finally:
            _safe_close(browser_or_context)

    failed_suffix = f" [FAILED: {', '.join(failed_boards)}]" if failed_boards else ""
    if (
        isinstance(res_find, tuple) and len(res_find) == 2
        and isinstance(res_jobs, tuple) and len(res_jobs) == 2
    ):
        found_f, new_f = res_find
        found_j, new_j = res_jobs
        total_found = found_f + found_j
        total_new = new_f + new_j
        print(
            f"Scraping complete: {total_found} scraped ({found_f} findaphd, {found_j} jobsacuk), "
            f"{total_new} new ingested.{failed_suffix}",
            file=sys.stderr,
        )
    else:
        print(f"Scraping complete.{failed_suffix}", file=sys.stderr)

    if failed_boards:
        sys.exit(1)

DE_CLOSED = ("deadline_passed", "removed", "applications_closed")
DE_MANAGED_FIELDS = ("title", "deadline", "institution", "location")


def record_de_source(conn, source, outcome, found=None):
    attempt = (source, now_iso(), outcome, found)
    conn.execute(
        "INSERT INTO de_source_refresh VALUES (?, ?, ?, ?) ON CONFLICT(source) DO UPDATE SET "
        "checked_at=excluded.checked_at, outcome=excluded.outcome, found=excluded.found",
        attempt,
    )
    conn.execute(
        "INSERT INTO de_source_attempts (source, checked_at, outcome, found) VALUES (?, ?, ?, ?)", attempt,
    )


@contextmanager
def de_refresh_guard(label="Germany"):
    """Keep simultaneous refreshes from publishing competing coverage snapshots."""
    directory = Path(DATA_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".de-refresh.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as err:
            print(f"[{label}] Cannot acquire refresh lock for {directory}: {err}", file=sys.stderr)
            sys.exit(1)
        yield


def refresh_de_jobs(conn, jobs, official_checks=None):
    return refresh_regional_jobs(conn, jobs, official_checks, region="de")


def refresh_regional_jobs(conn, jobs, official_checks=None, *, region):
    """Refresh evidence and source fields without touching the application workflow."""
    added = refreshed = 0
    when = now_iso()
    today = datetime.datetime.now(region_zone(region)).date().isoformat()
    sources = REGION_SOURCES[region]
    official_checks = official_checks or {}
    for job in jobs:
        external, source, url = job["job_id"], job["source"], job["url"]
        existing = get_job(conn, external)
        check = official_checks.get(external)
        if not check and job.get("_official_result"):
            check = {"result": job["_official_result"], "url": url, "deadline": job.get("deadline")}
        has_metadata = bool(job.get("title"))
        listed = has_metadata and not job.get("_not_listed")
        authoritative = source != german_universities.SOURCE
        if not existing and listed:
            marks = ",".join("?" for _ in sources)
            exact = conn.execute(
                f"SELECT * FROM jobs WHERE url = ? AND source IN ({marks}) ORDER BY rowid LIMIT 1",
                (url, *sources),
            ).fetchone()
            existing = dict(exact) if exact else None
        if not existing:
            if (not listed or (check and check["result"] in DE_CLOSED)
                    or (job.get("deadline") and job["deadline"] < today)):
                continue  # Do not backfill never-tracked, closed advertisements.
            added += int(insert_job(conn, infer_deadline=False,
                                    **{k: v for k, v in job.items() if not k.startswith("_")}))
            existing = get_job(conn, external)
            new = True
        else:
            new = False
        key = existing["id"]
        prior = conn.execute("SELECT * FROM de_job_refresh WHERE job_id = ?", (key,)).fetchone()
        if not prior:
            conn.execute("INSERT INTO de_job_refresh (job_id) VALUES (?)", (key,))
            if not new and existing["updated_at"] != existing["created_at"]:
                # An old CLI could change several fields without per-field history.
                # Preserve everything it might have edited, rather than silently erase it.
                conn.executemany("INSERT OR IGNORE INTO de_manual_job_fields VALUES (?, ?)",
                                 [(key, field) for field in DE_MANAGED_FIELDS])
        prior = dict(prior) if prior else {}
        old_rank = prior.get("metadata_rank", 2 if existing["source"] != german_universities.SOURCE else 1)
        if listed:
            source_url = job.get("_listing_url", url)
            add_job_posting(conn, key, source, external, source_url, scraped_at=when)
            if region in ("de", *EMPLOYER_REGIONS) and (job.get("_posted") or job.get("_subjects")):
                conn.execute(
                    "INSERT INTO de_listing_info VALUES (?, ?, ?, ?) ON CONFLICT(source, external_id) "
                    "DO UPDATE SET posted=COALESCE(excluded.posted,posted), "
                    "subjects=COALESCE(excluded.subjects,subjects)",
                    (source, external, job.get("_posted"), job.get("_subjects") or None),
                )
            conn.execute("UPDATE job_postings SET url = ?, scraped_at = ? WHERE source = ? AND external_id = ?",
                         (source_url, when, source, external))
            conn.execute(
                "UPDATE de_job_refresh SET last_seen_at = ?, last_employer_listed_at = "
                "COALESCE(?, last_employer_listed_at) WHERE job_id = ?",
                (when, when if authoritative else None, key),
            )
        # Source evidence ranks do not depend on which alias is canonical.
        rank = 2 if authoritative else 1
        fields = {}
        if has_metadata:
            fields = {
                k: job[k] for k in DE_MANAGED_FIELDS
                if job.get(k) and (authoritative or rank >= old_rank or not existing[k])
            }
            if (authoritative or rank >= old_rank) and (
                not url.startswith("https://akademische-jobs.de/")
                or existing["url"].startswith("https://akademische-jobs.de/")
            ):
                fields["url"] = url
            if (job.get("description") and (rank >= old_rank or authoritative or not existing["description"])
                    and (not job.get("needs_full_description") or existing["needs_full_description"]
                         or not existing["description"])):
                fields.update(description=job["description"],
                              needs_full_description=bool(job.get("needs_full_description")))
            # The employer ad's deadline wins over a stale listing timestamp.
            if prior.get("official_url") == fields.get("url", existing["url"]) and prior.get("official_deadline"):
                fields.pop("deadline", None)
            elif (job.get("_publication_schedule_only") and existing["source"] == source
                  and existing["url"] == url):
                # Older BITE scans stored channel expiry as an application deadline.
                fields["deadline"] = None
        if check:
            _write_de_official_check(conn, key, check, when, fields)
        locked = {r[0] for r in conn.execute(
            "SELECT field FROM de_manual_job_fields WHERE job_id = ?", (key,),
        )}
        changed = {k: v for k, v in fields.items() if k not in locked and v != existing[k]}
        if changed:
            update_job(conn, key, **changed)
        if has_metadata or check:
            upgraded = 3 if check and (check.get("deadline") or check.get("description")) else 0
            conn.execute("UPDATE de_job_refresh SET metadata_rank = ? WHERE job_id = ?",
                         (max(old_rank, rank if has_metadata else 0, upgraded), key))
        refreshed += int(not new)
    # A previously known ad can be verified without being present on a listing page.
    listed_ids = {j["job_id"] for j in jobs}
    for external, check in official_checks.items():
        if external in listed_ids:
            continue
        record = get_job(conn, external)
        if record and record["url"] == check["url"]:
            conn.execute("INSERT OR IGNORE INTO de_job_refresh (job_id) VALUES (?)", (record["id"],))
            fields = {}
            _write_de_official_check(conn, record["id"], check, when, fields)
            locked = {r[0] for r in conn.execute(
                "SELECT field FROM de_manual_job_fields WHERE job_id = ?", (record["id"],),
            )}
            changed = {k: v for k, v in fields.items() if k not in locked and v != record[k]}
            if changed:
                update_job(conn, record["id"], **changed)
            if check.get("deadline") or check.get("description"):
                conn.execute("UPDATE de_job_refresh SET metadata_rank = 3 WHERE job_id = ?", (record["id"],))
            refreshed += 1
    return added, refreshed


def _write_de_official_check(conn, key, check, when, fields):
    old = conn.execute("SELECT * FROM de_job_refresh WHERE job_id = ?", (key,)).fetchone()
    same_url = old["official_url"] == check["url"]
    result = check["result"]
    previous = old["official_result"] if same_url else None
    if previous in DE_CLOSED and result not in ("verified_open", *DE_CLOSED):
        # A transient or inconclusive later check does not reopen a confirmed closure.
        if check.get("description"):
            fields.update(description=check["description"], needs_full_description=False)
        return
    deadline = check.get("deadline")
    conn.execute(
        "UPDATE de_job_refresh SET official_url = ?, official_checked_at = ?, official_result = ?, "
        "official_deadline = ? WHERE job_id = ?",
        (check["url"], when, result, deadline or (old["official_deadline"] if same_url else None), key),
    )
    if deadline:
        fields["deadline"] = deadline
    if check.get("description"):
        fields.update(description=check["description"], needs_full_description=False)


def command_scrape_germany():
    with db_session() as conn:
        previous_ads = [dict(row) for row in conn.execute(
            "SELECT p.external_id AS job_id, p.url FROM job_postings p JOIN jobs j ON j.id=p.job_id "
            "LEFT JOIN de_job_refresh d ON j.id=d.job_id WHERE p.source=? "
            "AND p.url LIKE 'https://www.mpg.de/%' AND "
            "(d.official_result IS NULL OR d.official_result NOT IN (?, ?, ?)) "
            "ORDER BY d.official_checked_at, p.external_id", (germany.SOURCE, *DE_CLOSED),
        )]
    try:
        jobs, failures, pages = germany.discover(previous_ads=previous_ads)
    except (OSError, ValueError) as err:
        with db_session() as conn:
            record_de_source(conn, germany.SOURCE, "failed")
        print(f"[Germany] Max Planck source unavailable: {err}", file=sys.stderr)
        sys.exit(1)

    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        added, refreshed = refresh_de_jobs(conn, jobs)
        found = sum(bool(j.get("title")) and not j.get("_not_listed")
                    and j.get("_official_result") not in DE_CLOSED for j in jobs)
        log_scrape_run(conn, germany.SOURCE, germany.FEED, pages, found, added)
        record_de_source(conn, germany.SOURCE, "partial" if failures else "complete", found)

    summary = f"[Germany] Max Planck Society: {found} doctoral listings, {added} new ingested, {refreshed} existing checked."
    print(summary if not failures else f"{summary} Partial results; some listings failed.", file=sys.stderr)
    for failure in failures:
        print(f"[Germany] {failure}", file=sys.stderr)
    if failures:
        sys.exit(1)


def is_tracked(conn, key):
    """Whether the user has worked on this job, so an automatic merge must not absorb it."""
    row = conn.execute("SELECT status, reason, research_notes FROM jobs WHERE id = ?", (key,)).fetchone()
    return row["status"] != "unreviewed" or bool(row["reason"] or row["research_notes"]) or any(
        conn.execute(f"SELECT 1 FROM {table} WHERE job_id = ? LIMIT 1", (key,)).fetchone()
        for table in ("timeline", "job_supervisors", "de_manual_job_fields", "applications")
    )


def merge_german_url_duplicates(conn):
    # Match exact original URLs, never title guesses. Leave two tracked rows intact.
    sources = REGION_SOURCES["de"]
    placeholders = ",".join("?" for _ in sources)
    groups = conn.execute(
        f"SELECT url FROM jobs WHERE source IN ({placeholders}) AND url LIKE 'https://%' "
        "GROUP BY url HAVING COUNT(*) > 1", sources,
    ).fetchall()
    merged = conflicts = 0
    for group in groups:
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE url = ? AND source IN ({placeholders}) ORDER BY rowid",
            (group["url"], *sources),
        ).fetchall()
        tracked_rows = [row for row in rows if is_tracked(conn, row["id"])]
        if len(tracked_rows) > 1:
            conflicts += 1
            continue
        keep = tracked_rows[0] if tracked_rows else min(
            rows, key=lambda row: (row["source"] == german_universities.SOURCE, row["created_at"])
        )
        for row in rows:
            if row["id"] != keep["id"]:
                merge_job_rows(conn, keep["id"], row["id"])
                merged += 1
    return merged, conflicts


def command_scrape_german_board(key, budget):
    source = "german_board:" + key
    try:
        jobs, checks = german_universities.selected_board(DATA_DIR, key, budget)
    except (ValueError, OSError) as exc:
        print(f"[Germany] {source}: {exc}", file=sys.stderr)
        with db_session() as conn:
            record_de_source(conn, source, "failed")
        return False
    partial = any(c["result"] in ("check_failed", "access_restricted") for c in checks.values())
    with db_session() as conn:
        added, refreshed = refresh_de_jobs(conn, jobs, checks)
        record_de_source(conn, source, "partial" if partial else "complete", len(jobs))
    print(f"[Germany] {source}: {added} new, {refreshed} refreshed, {len(checks)} ads checked.")
    return not partial


def command_scrape_german_universities(max_pages=0, verify_details=8, verify_official=12, *,
                                      employer_hosts=(), missing_description_only=False):
    output = Path(DATA_DIR)
    output.mkdir(parents=True, exist_ok=True)
    previous_report = {}
    try:
        with (output / "de-coverage.json").open(encoding="utf-8") as file:
            recovered = json.load(file)
            if isinstance(recovered, dict):
                previous_report = recovered
    except (OSError, ValueError):
        pass
    with db_session() as conn:
        tracked_ids = {row[0] for row in conn.execute(
            "SELECT external_id FROM job_postings WHERE source IN (?, ?)",
            (german_universities.SOURCE, german_universities.DIRECT_SOURCE),
        )}
        incomplete_ids = {row[0] for row in conn.execute(
            "SELECT p.external_id FROM job_postings p JOIN jobs j ON j.id=p.job_id "
            "WHERE p.source IN (?, ?) AND j.needs_full_description=1",
            (german_universities.SOURCE, german_universities.DIRECT_SOURCE),
        )}
        old_links = {
            row["id"]: row["url"] for row in conn.execute(
                "SELECT jp.external_id AS id, j.url FROM job_postings jp JOIN jobs j ON j.id = jp.job_id "
                "WHERE jp.source = ? AND j.url NOT LIKE ?",
                (german_universities.SOURCE, "https://akademische-jobs.de/%"),
            )
        }
        last_checks = {r[0]: r[1] for r in conn.execute(
            "SELECT official_url, MAX(official_checked_at) FROM de_job_refresh "
            "WHERE official_url IS NOT NULL GROUP BY official_url",
        )}
        today = datetime.datetime.now(germany.ZoneInfo("Europe/Berlin")).date().isoformat()
        prior_ads = [dict(r) for r in conn.execute(
            "SELECT j.id AS job_id, j.source, j.url, j.title, j.institution, j.deadline "
            "FROM jobs j LEFT JOIN de_job_refresh d ON j.id = d.job_id WHERE j.source IN (?, ?) "
            "AND ((? AND j.needs_full_description=1) OR ((j.deadline IS NULL OR j.deadline >= ?) "
            "AND (d.official_result IS NULL OR d.official_result NOT IN (?, ?, ?)))) AND j.url NOT LIKE ?",
            (german_universities.SOURCE, german_universities.DIRECT_SOURCE, missing_description_only, today,
             *DE_CLOSED, "https://akademische-jobs.de/%"),
        )]
    try:
        aggregate, direct, report = german_universities.run(
            output, max_pages=max_pages, verify_details=verify_details, verify_official=verify_official,
            known_ids=old_links, last_checks=last_checks, previous_ads=prior_ads, tracked_ids=tracked_ids,
            detail_attempts=previous_report.get("detail_attempts"),
            detail_excluded=previous_report.get("detail_excluded", ()),
            detail_outcomes=previous_report.get("detail_outcomes"),
            incomplete_ids=incomplete_ids,
            employer_hosts=employer_hosts,
            missing_description_only=missing_description_only,
        )
    except (OSError, ValueError) as err:
        with db_session() as conn:
            record_de_source(conn, "hrk", "failed")
            record_de_source(conn, german_universities.DIRECT_SOURCE, "not_run")
            record_de_source(conn, german_universities.SOURCE, "not_run")
            record_de_source(conn, "aggregate_details", "not_run")
            record_de_source(conn, "employer_ads", "not_run")
        print(f"[Germany] University roster check failed: {err}", file=sys.stderr)
        return False

    failures = report["failures"]
    checks = report.pop("employer_checks", {})
    direct_ids = {j["job_id"] for j in direct}
    boards = report["institutions"] + report.get("other_boards", [])
    report["employer_checks"] = {key: {k: v for k, v in value.items() if k != "description"}
                                 for key, value in checks.items()}
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        record_de_source(conn, "hrk", "complete", report.get("roster_entries"))
        detail_count = report["counts"].get("detail_requests", 0)
        record_de_source(conn, "aggregate_details",
                         "partial" if report["counts"].get("details_failed") else
                         "complete" if detail_count else "not_run", detail_count)
        record_de_source(conn, "employer_ads",
                         "partial" if (report["counts"].get("official_ad_check_failed")
                                       or report["counts"].get("official_ad_access_restricted")) else
                         "complete" if checks else "not_run", len(checks))
        for source, url, pages, outcome, jobs, subset in (
            (german_universities.DIRECT_SOURCE, report["roster_source"],
             sum(bool(row["official_board"]) for row in boards),
             "partial" if any(row["official_board_status"] == "unavailable"
                              for row in boards) else "complete",
             direct, {i: x for i, x in checks.items() if i in direct_ids}),
            (german_universities.SOURCE, german_universities.BOARD, report["counts"].get("aggregate_pages", 0),
             ("failed" if not report["counts"].get("aggregate_pages") else
              "partial" if report["counts"].get("aggregate_truncated") else "complete"),
             aggregate, {i: x for i, x in checks.items() if i not in direct_ids}),
        ):
            added, refreshed = refresh_de_jobs(conn, jobs, subset)
            found = sum(not j.get("deadline") or j["deadline"] >= today for j in jobs)
            if pages:
                log_scrape_run(conn, source, url, pages, found, added)
            record_de_source(conn, source, outcome, found if pages else None)
            print(f"[Germany] {source}: {found} candidates, {added} new ingested, {refreshed} existing refreshed.",
                  file=sys.stderr)
        merged, conflicts = merge_german_url_duplicates(conn)
        report["counts"]["merged_exact_urls"] = merged
        report["counts"]["duplicate_groups_requiring_review"] = conflicts
        if merged or conflicts:
            print(f"[Germany] {merged} exact-URL duplicates merged; {conflicts} tracked groups left for review.", file=sys.stderr)

    try:
        german_universities.write_report(output, report)
    except OSError as err:
        print(f"[Germany] Jobs refreshed, but coverage report could not be written: {err}", file=sys.stderr)
        return False
    german_universities.coverage_summary(report)
    for failure in failures:
        print(f"[Germany] {failure}", file=sys.stderr)
    return not failures


def link_dutch_postings(conn, pairs, listed):
    """Attach paired ads to one job before refreshing; two jobs the user already works on stay separate."""
    conflicts = []
    for external, key in pairs.items():
        employer_job, listed_job = get_job(conn, external), get_job(conn, key)
        if employer_job and not listed_job:
            add_job_posting(conn, employer_job["id"], netherlands.SOURCE, key, listed[key]["url"])
        elif employer_job and listed_job and employer_job["id"] != listed_job["id"]:
            keep, other = listed_job["id"], employer_job["id"]
            if is_tracked(conn, other):
                if is_tracked(conn, keep):
                    conflicts.append(external)
                    continue
                keep, other = other, keep
            merge_job_rows(conn, keep, other)
    return conflicts


def ambiguity(key):
    return f"{key}: could match several AcademicTransfer ads; not imported"


def command_scrape_netherlands(max_pages=0, verify_details=8, source="all", *, employer_keys=()):
    today = datetime.datetime.now(netherlands.TIMEZONE).date().isoformat()
    marks = ",".join("?" for _ in DE_CLOSED)
    with db_session() as conn:
        known_ads = [dict(row) for row in conn.execute(
            "SELECT p.source, p.external_id AS job_id, p.job_id AS canonical, p.url, j.url AS job_url, j.title, "
            "j.institution, j.deadline, j.description, j.needs_full_description, d.official_checked_at, "
            f"COALESCE(d.official_result IN ({marks}), 0) AS closed "
            "FROM job_postings p JOIN jobs j ON j.id = p.job_id LEFT JOIN de_job_refresh d ON d.job_id = j.id "
            "WHERE p.source IN (?, ?)", (*DE_CLOSED, *REGION_SOURCES["nl"]),
        )]
    stored = {ad["job_id"]: ad for ad in known_ads if ad["source"] == netherlands.SOURCE}
    stored_employer = {ad["job_id"]: ad for ad in known_ads if ad["source"] == dutch_employers.SOURCE}

    jobs, checks, failures, runs = [], {}, [], []
    reader = german_universities.PublicReader(min_interval=10)
    if source in ("all", "academictransfer"):
        try:
            jobs, report = netherlands.list_vacancies(reader, max_pages)
            failures += report["failures"]
            outcome = "partial" if report["failures"] else "limited" if report["limited"] else "complete"
            runs.append((netherlands.SOURCE, netherlands.BOARD, report["pages"], len(jobs), outcome))
            print(f"[Netherlands] AcademicTransfer: {len(jobs)} doctoral listings from {report['pages']} API pages; "
                  f"{len(report['postdocs'])} postdoc-only ads skipped.",
                  file=sys.stderr)
        except (OSError, ValueError) as err:
            failures.append(f"AcademicTransfer unavailable: {err}")
            runs.append((netherlands.SOURCE, netherlands.BOARD, 0, 0, "failed"))
    listed = {**stored, **{job["job_id"]: job for job in jobs}}

    postings, pairs, hidden = [], {}, set()
    if source in ("all", "employers"):
        titles = {german_universities.normalized(ad["title"]) for ad in listed.values()}
        tracked = [ad for ad in stored_employer.values() if ad["job_url"] == ad["url"] and not ad["closed"]]
        selected = tuple(config for config in dutch_employers.EMPLOYERS if config["key"] in employer_keys)
        scope = {"employers": selected} if employer_keys else {}
        found, checks, reports = dutch_employers.discover(known=titles, tracked=tracked, today=today, **scope)
        postings = dutch_employers.merge_copies(found)
        by_job = {}
        for key, ad in stored.items():
            by_job.setdefault(ad["canonical"], key)
        linked = {key: by_job[ad["canonical"]] for key, ad in stored_employer.items() if ad["canonical"] in by_job}
        pairs, ambiguous = dutch_employers.match_postings(list(listed.values()), postings, linked)
        # Ads that may duplicate a listed job, or are PhD positions only by AcademicTransfer's category.
        hidden = {post["job_id"] for post in postings if post["job_id"] in ambiguous
                  or (post.get("_hinted") and post["job_id"] not in pairs)}
        for item in reports:
            keys = [post["job_id"] for post in postings if post["job_id"].startswith(f"nl_{item['key']}_")]
            matched = sum(key in pairs for key in keys)
            print(f"[Netherlands] {item['key']}: {item['outcome']}, {item['listed']} listed, {len(keys)} PhD, "
                  f"{matched} also on AcademicTransfer, {sum(key not in pairs and key not in hidden for key in keys)} "
                  f"employer-only", file=sys.stderr)
            failures += item["failures"]
        failures += map(ambiguity, ambiguous)
        states = {item["outcome"] for item in reports}
        outcome = "complete" if states == {"complete"} else "failed" if states == {"failed"} else "partial"
        runs.append((dutch_employers.SOURCE, "employer career sites", len(reports), len(postings), outcome))

    texts = {pairs[post["job_id"]]: post for post in postings if post["job_id"] in pairs}
    if source == "employers":
        jobs = [{"job_id": key, "source": netherlands.SOURCE, "url": stored[key]["job_url"],
                 "title": stored[key]["title"], "deadline": stored[key]["deadline"], "_not_listed": True}
                for key, post in texts.items() if key in stored and post.get("description")]
    for job in jobs:
        post = texts.get(job["job_id"])
        if post:
            job["deadline"] = dutch_employers.employer_deadline(post.get("deadline"), job["deadline"])
            if post["description"]:
                job.update(description=post["description"], needs_full_description=False)
    if source != "employers":
        candidates = {key: ad for key, ad in stored.items() if not ad["closed"]}
        unpaired = {post["institution"] for post in postings if post["job_id"] not in pairs}
        for job in jobs:
            old = stored.get(job["job_id"], {})
            candidates[job["job_id"]] = {
                **old, **job, "unpaired": job["job_id"] not in texts and job["institution"] in unpaired,
                "needs_full_description": job["needs_full_description"]
                and old.get("needs_full_description", True)}
        ad_checks, errors = netherlands.verify_ads(reader, candidates.values(), verify_details, today)
        failures += errors
        for key, check in ad_checks.items():
            if key in texts:
                if check.get("deadline"):
                    check["deadline"] = dutch_employers.employer_deadline(texts[key].get("deadline"), check["deadline"])
                if check.get("description") and texts[key]["description"]:
                    check["description"] = texts[key]["description"]
        references = dutch_employers.match_references(ad_checks, listed, postings, pairs)
        pairs.update(references)
        hidden -= references.keys()
        failures = [text for text in failures if text not in {ambiguity(key) for key in references}]
        checks.update(ad_checks)

    new_ads = [post for post in postings if post["job_id"] not in pairs and post["job_id"] not in hidden]
    for post in new_ads:
        post["needs_full_description"] = not post["description"]
        checks[post["job_id"]] = dutch_employers.ad_check(post, today)
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conflicts = link_dutch_postings(conn, pairs, listed)
        failures += [f"{key}: matches a second job with your own notes; merge them manually" for key in conflicts]
        for post in new_ads:
            # A new copy of a tracked ad must not become a second job.
            copy = next(filter(None, (get_job(conn, key) for key, _ in post.get("_aliases", ()))), None)
            if copy and not get_job(conn, post["job_id"]):
                add_job_posting(conn, copy["id"], dutch_employers.SOURCE, post["job_id"], post["url"])
        added, refreshed = {}, 0
        for name, ads in ((netherlands.SOURCE, jobs), (dutch_employers.SOURCE, new_ads)):
            own = {key: check for key, check in checks.items()
                   if key.startswith("nl_") == (name == dutch_employers.SOURCE)}
            added[name], existing = refresh_regional_jobs(conn, ads, own, region="nl")
            refreshed += existing
        for post in postings:
            target = get_job(conn, pairs.get(post["job_id"], post["job_id"]))
            if not target or post["job_id"] in hidden or post["job_id"] in conflicts:
                continue
            for external, url in [(post["job_id"], post["url"]), *post.get("_aliases", ())]:
                add_job_posting(conn, target["id"], dutch_employers.SOURCE, external, url)
                conn.execute("UPDATE job_postings SET url = ?, scraped_at = ? WHERE source = ? AND external_id = ?",
                             (url, now_iso(), dutch_employers.SOURCE, external))
        for ad in jobs + postings:
            if ad.get("_posted"):
                conn.execute(
                    "INSERT INTO nl_listing_info SELECT source, external_id, ? FROM job_postings "
                    "WHERE source = ? AND external_id = ? ON CONFLICT(source, external_id) "
                    "DO UPDATE SET posted = excluded.posted", (ad["_posted"], ad["source"], ad["job_id"]),
                )
        for name, address, pages, count, outcome in runs:
            source_name = name
            if employer_keys and name == dutch_employers.SOURCE:
                keys = ",".join(sorted(set(employer_keys)))
                source_name += f":{keys}"
                address += f" ({keys})"
            log_scrape_run(conn, source_name, address, pages, count, added[name])
            record_de_source(conn, source_name, outcome, count)
    print(f"[Netherlands] {sum(added.values())} new ingested, {refreshed} existing checked, {len(pairs)} employer links matched, "
          f"{len(new_ads)} employer-only ads.", file=sys.stderr)
    for failure in failures:
        print(f"[Netherlands] {failure}", file=sys.stderr)
    return not failures


def command_scrape_employers(region, employer_keys=()):
    module, country = EMPLOYER_REGIONS[region], REGION_NAMES[region]
    source = module.SOURCE
    today = datetime.datetime.now(module.TIMEZONE).date().isoformat()
    marks = ",".join("?" for _ in DE_CLOSED)
    with db_session() as conn:
        tracked = [dict(row) for row in conn.execute(
            "SELECT j.id AS job_id, j.url, j.title FROM jobs j JOIN job_postings p "
            "ON p.job_id = j.id AND p.external_id = j.id LEFT JOIN de_job_refresh d ON d.job_id = j.id "
            f"WHERE p.source = ? AND COALESCE(d.official_result NOT IN ({marks}), 1)", (source, *DE_CLOSED),
        )]
    employers = tuple(config for config in module.EMPLOYERS
                      if not employer_keys or config["key"] in employer_keys)
    found, checks, reports = module.discover(employers, tracked=tracked, today=today)
    ads = dutch_employers.merge_copies(found)
    failures = [text for item in reports for text in item["failures"]]
    for item in reports:
        count = sum(ad["job_id"].startswith(f"{region}_{item['key']}_") for ad in ads)
        print(f"[{country}] {item['key']}: {item['outcome']}, {item['listed']} listed, {count} PhD", file=sys.stderr)
    for ad in ads:
        ad["needs_full_description"] = not ad["description"]
        checks[ad["job_id"]] = dutch_employers.ad_check(ad, today)
        if ad.get("_unread"):  # Listed by the employer, but the ad itself could not be opened.
            checks[ad["job_id"]]["result"] = ad["_unread"]
    with db_session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for ad in ads:
            # A new language copy of a tracked ad must not become a second job.
            copy = next(filter(None, (get_job(conn, key) for key, _ in ad.get("_aliases", ()))), None)
            if copy and not get_job(conn, ad["job_id"]):
                add_job_posting(conn, copy["id"], source, ad["job_id"], ad["url"])
        added, refreshed = refresh_regional_jobs(conn, ads, checks, region=region)
        for ad in ads:
            target = get_job(conn, ad["job_id"])
            for external, url in ad.get("_aliases", ()) if target else ():
                add_job_posting(conn, target["id"], source, external, url)
        states = {item["outcome"] for item in reports}
        outcome = "complete" if states == {"complete"} else "failed" if states == {"failed"} else "partial"
        suffix = ":" + ",".join(sorted(set(employer_keys))) if employer_keys else ""
        log_scrape_run(conn, source + suffix, "employer career sites", len(reports), len(ads), added)
        record_de_source(conn, source + suffix, outcome, len(ads))
    print(f"[{country}] {len(ads)} PhD ads, {added} new ingested, {refreshed} existing checked.", file=sys.stderr)
    for failure in failures:
        print(f"[{country}] {failure}", file=sys.stderr)
    return not failures


def command_programmes(region, field="", institution="", only_open=False, limit=50):
    today = datetime.date.today().isoformat() if only_open else None
    rows = doctoral_programmes.search(region, field, institution, today)
    checks = doctoral_programmes.manual_checks(region)
    for row in rows[:limit or None]:
        reason, page = checks.get(row["institution"], ("", ""))
        by_hand = "check the closing date by hand" + (f" ({reason}): {page}" if page else "")
        facts = (row["institution"], row["field"], row["city"], f"{row['degrees']} doctorates in {row['year']}" if row["degrees"] else "",
                 f"closes {row['deadline']}" if row["deadline"] else by_hand, row["note"], row["funding"], row["url"])
        print(" | ".join(filter(None, facts)))
    listed = {row["institution"] for row in doctoral_programmes.load(region)}
    for name, (reason, page) in checks.items():
        if (name not in listed or reason == "partly read") and (not institution or institution.casefold() in name.casefold()):
            print(f"{name} | look up its other programmes by hand ({reason}): {page}")
    print(f"{len(rows)} programmes in {doctoral_programmes.REGIONS[region]}; {min(len(rows), limit or len(rows))} shown.")


def _supervisor_label(sup):
    return sup["name"] + (f" ({sup['institution']})" if sup.get("institution") else "")

def command_update(job_ids, status=None, note=None, deadline=None, title=None,
                   reason=None, research_notes=None, institution=None, location=None):
    raw_ids = [job_ids] if isinstance(job_ids, str) else list(job_ids)
    job_id_list = list(dict.fromkeys(raw_ids))
    if not job_id_list:
        print("Error: Must provide at least one job ID to update.", file=sys.stderr)
        sys.exit(1)

    if not any([status, note, deadline, title, reason, research_notes, institution, location]):
        print("Error: Must provide at least one of --status, --note, --deadline, --title, --reason, "
              "--research-notes, --institution, or --location to update.", file=sys.stderr)
        sys.exit(1)

    norm_status = validate_status(status)

    with db_session() as conn:
        for jid in job_id_list:
            if not job_exists(conn, jid):
                print(f"Error: Job ID '{jid}' not found.", file=sys.stderr)
                sys.exit(1)

        fields = {}
        if norm_status:
            fields["status"] = norm_status
        if title:
            fields["title"] = clean_job_title(title)
        if deadline:
            fields["deadline"] = parse_deadline(deadline) or deadline
        if reason:
            fields["reason"] = reason
        if research_notes:
            fields["research_notes"] = research_notes
        if institution:
            fields["institution"] = institution
        if location:
            fields["location"] = location

        for jid in job_id_list:
            update_job(conn, jid, **fields)
            key = get_canonical_job_id(conn, jid)
            lock_fields(conn, key, fields)
            if note:
                add_timeline(conn, jid, note)

    if len(job_id_list) == 1:
        print(f"Successfully updated job '{job_id_list[0]}'.", file=sys.stderr)
    else:
        ids_str = ", ".join(job_id_list)
        print(f"Successfully updated {len(job_id_list)} jobs: {ids_str}.", file=sys.stderr)

def command_supervisor(job_id=None, name=None, academic_title=None, email=None, institution=None,
                       department=None, profile_url=None, notes=None, list_mode=False, search=None):
    if list_mode or (not job_id and not name):
        command_supervisors(search=search)
        return
    if not job_id:
        print("Error: Must provide a job_id to link a supervisor (or use --list to list supervisors).", file=sys.stderr)
        sys.exit(1)
    if not name:
        print("Error: --name must contain a supervisor name.", file=sys.stderr)
        sys.exit(1)
    with db_session() as conn:
        if not job_exists(conn, job_id):
            print(f"Error: Job ID '{job_id}' not found.", file=sys.stderr)
            sys.exit(1)
        sup_id = upsert_supervisor(
            conn, name, institution,
            academic_title=academic_title, email=email, department=department,
            profile_url=profile_url, research_notes=notes,
        )
        if not sup_id:
            print("Error: --name must contain a supervisor name.", file=sys.stderr)
            sys.exit(1)
        link_supervisor(conn, job_id, sup_id)
    print(f"Saved supervisor '{clean_supervisor_name(name)}' (id {sup_id}) and linked to job '{job_id}'.", file=sys.stderr)

def command_supervisors(search=None):
    with db_session() as conn:
        params = []
        where = ""
        if search:
            like = f"%{search}%"
            where = ("WHERE s.name LIKE ? OR s.institution LIKE ? OR s.department LIKE ? "
                     "OR s.email LIKE ? OR s.research_notes LIKE ?")
            params = [like] * 5
        rows = conn.execute(
            "SELECT s.*, GROUP_CONCAT(js.job_id, ', ') AS job_ids FROM supervisors s "
            f"LEFT JOIN job_supervisors js ON js.supervisor_id = s.id {where} "
            "GROUP BY s.id ORDER BY s.name",
            params,
        ).fetchall()

    header = f"Supervisors matching '{search}'" if search else "All Supervisors"
    print(f"\n=== {header} ({len(rows)} found) ===")
    for s in rows:
        title = f" — {s['academic_title']}" if s["academic_title"] else ""
        affiliation = ", ".join(x for x in (s["institution"], s["department"]) if x)
        print(f"\n[{s['id']}] {s['name']}{title}")
        if affiliation:
            print(f"  Affiliation: {affiliation}")
        if s["email"]:
            print(f"  Email: {s['email']}")
        if s["profile_url"]:
            print(f"  Profile: {s['profile_url']}")
        print(f"  Jobs: {s['job_ids'] or 'none'}")
        if s["research_notes"]:
            notes = s["research_notes"].replace("\n", " ")
            print(f"  Research Notes: {notes[:200]}{'...' if len(notes) > 200 else ''}")
    print()

def command_delete(job_id):
    with db_session() as conn:
        if not delete_job(conn, job_id):
            print(f"Error: Job ID '{job_id}' not found.", file=sys.stderr)
            sys.exit(1)
    print(f"Deleted job '{job_id}' (timeline and supervisor links removed; supervisor profiles kept).", file=sys.stderr)

def merge_job_rows(conn, k_id, d_id):
    # Preserve the linked postings, supervisors and entry history.
    keep_job = get_job(conn, k_id)
    dup_job = get_job(conn, d_id)
    locked = {row[0] for row in conn.execute(
        "SELECT field FROM de_manual_job_fields WHERE job_id = ?", (k_id,),
    )}

    # 1. Transfer postings
    conn.execute(
        "INSERT OR IGNORE INTO job_postings (job_id, source, external_id, url, scraped_at) VALUES (?, ?, ?, ?, ?)",
        (k_id, dup_job["source"], d_id, dup_job["url"], dup_job.get("created_at") or now_iso()),
    )
    conn.execute("UPDATE job_postings SET job_id = ? WHERE job_id = ?", (k_id, d_id))

    # 2. Transfer supervisors
    dup_sups = conn.execute("SELECT supervisor_id FROM job_supervisors WHERE job_id = ?", (d_id,)).fetchall()
    for sup_row in dup_sups:
        link_supervisor(conn, k_id, sup_row["supervisor_id"])

    conn.execute(
        "INSERT OR IGNORE INTO de_manual_job_fields SELECT ?, field FROM de_manual_job_fields WHERE job_id = ?",
        (k_id, d_id),
    )
    kept, moved = get_application(conn, k_id), get_application(conn, d_id)
    if any(moved.values()):
        both = "\n\n".join(dict.fromkeys(filter(None, (kept["notes"], moved["notes"]))))
        save_application(conn, k_id, **{name: kept[name] or moved[name] for name in ("next_step", "next_date")}, notes=both)
    keep_refresh = conn.execute("SELECT * FROM de_job_refresh WHERE job_id = ?", (k_id,)).fetchone()
    dup_refresh = conn.execute("SELECT * FROM de_job_refresh WHERE job_id = ?", (d_id,)).fetchone()
    if dup_refresh and not keep_refresh:
        conn.execute("UPDATE de_job_refresh SET job_id = ? WHERE job_id = ?", (k_id, d_id))
    elif dup_refresh:
        fields = ("last_seen_at", "last_employer_listed_at", "metadata_rank")
        latest = [max(keep_refresh[name] or "", dup_refresh[name] or "") or None for name in fields]
        latest[2] = max(keep_refresh["metadata_rank"], dup_refresh["metadata_rank"])
        verified = max((keep_refresh, dup_refresh), key=lambda row: (
            row["official_url"] == keep_job["url"], row["official_checked_at"] or "",
        ))
        conn.execute(
            "UPDATE de_job_refresh SET last_seen_at = ?, last_employer_listed_at = ?, metadata_rank = ?, "
            "official_url = ?, official_checked_at = ?, official_result = ?, official_deadline = ? WHERE job_id = ?",
            (*latest, *(verified[name] for name in
               ("official_url", "official_checked_at", "official_result", "official_deadline")), k_id),
        )

    # 3. Transfer timeline entries, deduplicating identical notes
    existing_notes = {r["note"].strip() for r in get_timeline(conn, k_id)}
    dup_timeline = get_timeline(conn, d_id)
    for t in dup_timeline:
        if t["note"].strip() not in existing_notes:
            add_timeline(conn, k_id, t["note"], timestamp=t["timestamp"], touch=False)
            existing_notes.add(t["note"].strip())

    # 4. Enrich fields on keep_job if dup_job has cleaner or more complete data
    fields = {}
    if len(keep_job["title"]) > 100 and len(dup_job["title"]) < len(keep_job["title"]):
        fields["title"] = dup_job["title"]
    if not keep_job["institution"] and dup_job["institution"]:
        fields["institution"] = dup_job["institution"]
    if not keep_job["location"] and dup_job["location"]:
        fields["location"] = dup_job["location"]
    if not keep_job["deadline"] and dup_job["deadline"]:
        fields["deadline"] = dup_job["deadline"]
    if not keep_job["research_notes"] and dup_job["research_notes"]:
        fields["research_notes"] = dup_job["research_notes"]
    if keep_job["url"] == dup_job["url"] and not dup_job["needs_full_description"] and dup_job["description"]:
        if keep_job["needs_full_description"] or not keep_job["description"]:
            fields.update(description=dup_job["description"], needs_full_description=False)
    fields = {name: value for name, value in fields.items() if name not in locked}
    if fields:
        update_job(conn, k_id, **fields)

    add_timeline(conn, k_id, f"Merged duplicate job '{d_id}' into '{k_id}'")

    # 5. Delete duplicate job row
    conn.execute("DELETE FROM jobs WHERE id = ?", (d_id,))

def command_merge(keep_id, duplicate_id):
    with db_session() as conn:
        k_id = get_canonical_job_id(conn, keep_id)
        d_id = get_canonical_job_id(conn, duplicate_id)
        if not k_id or not job_exists(conn, k_id):
            print(f"Error: Target job '{keep_id}' not found.", file=sys.stderr)
            sys.exit(1)
        if not d_id or not job_exists(conn, d_id):
            print(f"Error: Duplicate job '{duplicate_id}' not found.", file=sys.stderr)
            sys.exit(1)
        if k_id == d_id:
            print(f"Error: '{keep_id}' and '{duplicate_id}' already resolve to the same job ('{k_id}').", file=sys.stderr)
            sys.exit(1)

        merge_job_rows(conn, k_id, d_id)

    print(f"Successfully merged job '{duplicate_id}' into canonical job '{keep_id}'.", file=sys.stderr)

def command_ingest(file_path):
    if not os.path.exists(file_path):
        print(f"Error: Ingest file '{file_path}' not found.", file=sys.stderr)
        sys.exit(1)

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
    except Exception as e:
        print(f"Error reading ingest file: {e}", file=sys.stderr)
        sys.exit(1)

    if isinstance(raw_data, list):
        jobs_dict = {}
        for item in raw_data:
            job_id = item.get("id") or item.get("url", "")
            if job_id:
                jobs_dict[job_id] = item
    elif isinstance(raw_data, dict):
        jobs_dict = raw_data
    else:
        print("Error: Ingest data must be a JSON object or array of objects.", file=sys.stderr)
        sys.exit(1)

    added_count = 0
    with db_session() as conn:
        for job_id, job in jobs_dict.items():
            if job_exists(conn, job_id):
                continue
            desc = fold_description(job.get("description", ""), job.get("training"), job.get("trajectory"))
            institution = job.get("institution") or primary_institution(job.get("institutions"))
            insert_job(
                conn, job_id, job.get("title", ""), job.get("url", ""),
                source=job.get("source"), description=desc,
                deadline=job.get("deadline") or parse_deadline(desc),
                institution=institution, location=job.get("location"),
            )
            link_supervisors_for_job(conn, job_id, job.get("supervisors"), default_institution=institution)
            added_count += 1
        total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    print(f"Ingested {added_count} new jobs into database (total database size: {total}).", file=sys.stderr)

def command_summary():
    with db_session() as conn:
        total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        counts = conn.execute(
            "SELECT status, COUNT(*) AS n FROM jobs GROUP BY status ORDER BY n DESC, status"
        ).fetchall()
        last_runs = conn.execute(
            "SELECT ran_at, source, total_found, new_jobs_added FROM scrape_runs "
            "WHERE id IN (SELECT MAX(id) FROM scrape_runs GROUP BY source) ORDER BY source"
        ).fetchall()
        sup_count = conn.execute("SELECT COUNT(*) FROM supervisors").fetchone()[0]
        de_sources = conn.execute("SELECT * FROM de_source_refresh ORDER BY source").fetchall()

    print(f"\n{'='*20} AI PhD Search Summary {'='*20}")
    print(f"Total Jobs in Database: {total}")
    print(f"Supervisor Profiles: {sup_count}")
    for lr in last_runs:
        print(f"Last Scrape ({lr['source']}): {lr['ran_at'][:19]} "
              f"({lr['total_found']} found, {lr['new_jobs_added']} new)")
    for r in de_sources:
        region_name = REGION_NAMES[source_region(r["source"])]
        print(f"{region_name} last attempt ({r['source']}): {r['checked_at']} | {r['outcome']}")
    print(f"{'-'*55}")
    for row in counts:
        print(f"  • {row['status']:<18} : {row['n']} jobs")
    print(f"{'='*55}\n")

def _print_de_refresh(row, url, today, deadline=None):
    if not row:
        print("  Evidence: not yet refreshed")
        return
    same_url = row["official_url"] == url
    result = row["official_result"] if same_url else None
    platform = netherlands.ad_link(url)

    if row["official_deadline"] and same_url and row["official_deadline"] < today and result not in DE_CLOSED:
        result = "deadline_passed"
    label = {
        "verified_open": "official ad checked; stated deadline has not passed",
        "deadline_passed": "official deadline has passed",
        "removed": "official ad marked gone (HTTP 410)",
        "applications_closed": "official ad says applications are closed",
        "link_unavailable": "official link not found (HTTP 404); status unconfirmed",
        "check_failed": "official check failed; status unconfirmed",
        "not_verified": "official page did not confirm availability",
        "manual_pdf": "official PDF requires manual verification",
        "application_form_only": "application form link; original advert unverified",
        "access_restricted": "publisher requires a browser challenge; original advert unverified",
        "official_page_no_deadline": "official ad reached; deadline unstated",
    }.get(result, "seen on official listing" if row["last_employer_listed_at"] else "source candidate; not verified open")
    if platform:
        label = ("AcademicTransfer listing only, availability unconfirmed" if not result
                 else f"AcademicTransfer page: {result}")
    if deadline and deadline < today and result not in DE_CLOSED:
        label += " | recorded deadline has passed"
    print(f"  Evidence: {label}"
          + (f" | last seen: {row['last_seen_at']}" if row["last_seen_at"] else "")
          + (f" | last official check: {row['official_checked_at']}" if same_url and row["official_checked_at"] else ""))


def command_list(status=None, urgent=False, supervisors=False, search=None, full=False, region=None,
                 include_expired=False, verified_only=False, json_output=False):
    if supervisors:
        command_supervisors(search=search)
        return
    norm_status = validate_status(status)
    today = datetime.datetime.now(region_zone(region)).date().isoformat()
    export = {"schema_version": 1, "region": region, "as_of_date": today, "jobs": []}
    if json_output and not Path(DB_PATH).exists():
        print(json.dumps(export, ensure_ascii=False))
        return
    with (read_db_session() if json_output else db_session()) as conn:
        de_evidence = region in EVIDENCE_REGIONS and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='de_job_refresh'"
        ).fetchone()
        if norm_status:
            where, params = "WHERE status = ?", [norm_status]
        else:
            where, params = "WHERE status != 'rejected'", []
        if region:
            sources = REGION_SOURCES[region]
            placeholders = ",".join("?" for _ in sources)
            where += (
                " AND EXISTS (SELECT 1 FROM job_postings jp "
                f"WHERE jp.job_id = jobs.id AND jp.source IN ({placeholders}))"
            )
            params.extend(sources)
        if region in EVIDENCE_REGIONS and not include_expired:
            where += " AND (deadline IS NULL OR deadline >= ?)"
            params.append(today)
            if de_evidence:
                where += (" AND NOT EXISTS (SELECT 1 FROM de_job_refresh d "
                          "WHERE d.job_id = jobs.id AND d.official_url = jobs.url AND "
                          "(d.official_result IN ('deadline_passed', 'removed', 'applications_closed') OR d.official_deadline < ?))")
                params.append(today)
        if region in EVIDENCE_REGIONS and verified_only and de_evidence:
            where += (" AND EXISTS (SELECT 1 FROM de_job_refresh d WHERE d.job_id = jobs.id "
                      "AND d.official_url = jobs.url AND d.official_result = 'verified_open' "
                      "AND d.official_deadline >= ?)")
            params.append(today)
        elif region in EVIDENCE_REGIONS and verified_only:
            where += " AND 0"
        order = "ORDER BY deadline IS NULL, deadline ASC, rowid" if urgent else "ORDER BY rowid"
        rows = conn.execute(f"SELECT * FROM jobs {where} {order}", params).fetchall()
        listings = {}
        if region in ("de", *EMPLOYER_REGIONS) and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='de_listing_info'"
        ).fetchone():
            for item in conn.execute(
                "SELECT p.job_id, p.source, p.url, i.posted, i.subjects FROM job_postings p "
                "JOIN de_listing_info i USING(source, external_id) ORDER BY p.source = ?, i.posted",
                (german_universities.DIRECT_SOURCE,),
            ):
                info = listings.setdefault(item["job_id"], {})
                for field in ("posted", "subjects"):
                    if item[field]:
                        info[field] = item[field]
                if "url" not in info or item["source"] == german_universities.SOURCE:
                    info["url"] = item["url"]
        if region == "nl" and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nl_listing_info'"
        ).fetchone():
            for item in conn.execute(
                "SELECT p.job_id, i.posted FROM job_postings p JOIN nl_listing_info i USING(source, external_id) "
                "ORDER BY p.source = ?, p.scraped_at", (dutch_employers.SOURCE,),
            ):
                listings[item["job_id"]] = item["posted"]
        matches = []
        for row in rows:
            refresh = conn.execute(
                "SELECT * FROM de_job_refresh WHERE job_id = ?", (row["id"],),
            ).fetchone() if de_evidence else None
            if region in EVIDENCE_REGIONS and search and not any(
                search.casefold() in (row[field] or "").casefold()
                for field in ("title", "institution", "location", "description")
            ):
                continue
            if json_output:
                job = {key: row[key] for key in ("id", "source", "title", "url", "institution",
                                                "location", "deadline", "description")}
                job["needs_full_description"] = bool(row["needs_full_description"])
                job["postings"] = [dict(p) for p in get_job_postings(conn, row["id"])]
                job["evidence"] = {key: refresh[key] for key in (
                    "last_seen_at", "last_employer_listed_at", "official_url", "official_checked_at",
                    "official_result", "official_deadline",
                )} if refresh else None
                if region == "de":
                    job["overview"] = german_universities.overview(job, listings.get(row["id"]))
                elif region == "nl":
                    job["overview"] = dutch_employers.overview(job, job["postings"], listings.get(row["id"]))
                elif region in EMPLOYER_REGIONS:
                    job["overview"] = EMPLOYER_REGIONS[region].overview(job, listings.get(row["id"], {}).get("posted"))
                export["jobs"].append(job)
                continue
            sups = get_job_supervisors(conn, row["id"])
            latest = conn.execute(
                "SELECT note, timestamp FROM timeline WHERE job_id = ? ORDER BY id DESC LIMIT 1", (row["id"],)
            ).fetchone()
            info = dutch_employers.overview(row, get_job_postings(conn, row["id"]), listings.get(row["id"])) if region == "nl" else None
            matches.append((row, sups, latest, refresh, info))

    if json_output:
        print(json.dumps(export, ensure_ascii=False))
        return
    urgent_tag = " [Sorted by Nearest Deadline]" if urgent else ""
    header = f"Jobs with Status '{norm_status}'{urgent_tag}" if norm_status else f"Active Tracked Jobs (Excluding Rejected){urgent_tag}"
    region_tag = f" [Region sources: {region.upper()}]" if region else ""
    print(f"\n=== {header}{region_tag} ({len(matches)} found) ===")
    if not matches:
        print("No matching jobs found.\n")
        return

    for row, sups, latest, refresh, info in matches:
        print(f"\n[{row['id']}] {row['title'] or 'Untitled'}")
        inst_str = f" | Institution: {row['institution']}" if row["institution"] else ""
        loc_str = f" ({row['location']})" if row["location"] else ""
        dl_str = f" | Deadline: {row['deadline']}" if row["deadline"] else " | Deadline: Unstated"
        url = info["preferred_url"] if info else row["url"]
        print(f"  Status: {row['status']}{inst_str}{loc_str}{dl_str} | URL: {url}")
        if info:
            print("  Netherlands | " + " | ".join(
                f"{label}: {info[key] or 'Unknown'}" for label, key in (
                    ("Posted", "posted"), ("Start", "start"), ("Term", "duration"),
                    ("Industry signal", "industry_signal"))
            ))
            if info["summary"] and not full:
                print(f"  {info['summary']}")
            if info["listing_url"] and info["listing_url"] != url:
                print(f"  AcademicTransfer: {info['listing_url']}")
        if region in ("de", *EMPLOYER_REGIONS):
            if region == "de":
                info = german_universities.overview(row, listings.get(row["id"]))
            else:
                info = EMPLOYER_REGIONS[region].overview(row, listings.get(row["id"], {}).get("posted"))
            print(f"  {REGION_NAMES[region]} | " + " | ".join(
                f"{label}: {info[key] or 'Unknown'}" for label, key in (
                    ("Field", "subjects" if region == "de" else "topic"), ("Posted", "posted"), ("Start", "start"),
                    ("Term", "duration"), ("Industry signal", "industry_signal"))
            ))
            if info["summary"] and not full:
                print(f"  {info['summary']}")
            if info["listing_url"] != row["url"]:
                print(f"  Listing: {info['listing_url']}")
        if region == "nl" and info["employer_url"] and info["employer_url"] != row["url"]:
            print(f"  Employer link last seen: {info['employer_seen_at']}")
            if refresh and refresh["official_result"]:
                _print_de_refresh(refresh, row["url"], today, row["deadline"])
        elif region in EVIDENCE_REGIONS:
            _print_de_refresh(refresh, row["url"], today, row["deadline"])
        if sups:
            print(f"  Supervisors: {', '.join(_supervisor_label(s) for s in sups)}")
        if row["reason"]:
            print(f"  Reason: {row['reason']}")
        if latest:
            print(f"  Latest Note: {latest['note']} ({latest['timestamp'][:10]})")
        if full and row["description"]:
            print(f"  Description:\n    " + "\n    ".join(row["description"].splitlines()))
    print()

def command_show(job_id):
    with db_session() as conn:
        j = get_job(conn, job_id)
        if not j:
            print(f"Error: Job ID '{job_id}' not found in database.", file=sys.stderr)
            sys.exit(1)
        canon_id = j["id"]
        postings = get_job_postings(conn, canon_id)
        sups = get_job_supervisors(conn, canon_id)
        timeline = get_timeline(conn, canon_id)
        refresh = conn.execute("SELECT * FROM de_job_refresh WHERE job_id = ?", (canon_id,)).fetchone()

    print(f"\n{'='*70}")
    print(f"JOB ID: {canon_id}")
    if job_id != canon_id:
        print(f"ALIAS:  {job_id}")
    print(f"TITLE:  {j['title']}")
    print(f"STATUS: {j['status']}")
    print(f"SOURCE: {j['source']}")
    if any(row["source"] in EVIDENCE_SOURCES for row in postings):
        zone = region_zone(next(source_region(row["source"]) for row in postings if row["source"] in EVIDENCE_SOURCES))
        _print_de_refresh(refresh, j["url"],
                          datetime.datetime.now(zone).date().isoformat(), j["deadline"])
    if j["institution"]:
        print(f"INSTITUTION: {j['institution']}")
    if j["location"]:
        print(f"LOCATION: {j['location']}")
    if j["deadline"]:
        print(f"DEADLINE: {j['deadline']}")
    if postings and len(postings) > 1:
        print("\nPOSTINGS & URLS:")
        for p in postings:
            print(f"  • [{p['source']}] (id: {p['external_id']}) {p['url']}")
    else:
        print(f"URL:    {j['url']}")
    if j["reason"]:
        print(f"REASON: {j['reason']}")

    if sups:
        print("\nSUPERVISORS:")
        for s in sups:
            details = [f"[{s['id']}] {s['name']}"]
            if s["academic_title"]:
                details.append(s["academic_title"])
            affiliation = ", ".join(x for x in (s["institution"], s["department"]) if x)
            if affiliation:
                details.append(affiliation)
            details.append(f"Email: {s['email'] or 'N/A'}")
            print(f"  • {' | '.join(details)}")
            if s["profile_url"]:
                print(f"    Profile: {s['profile_url']}")
            if s["research_notes"]:
                print(f"    Research Notes: {s['research_notes']}")

    if timeline:
        print("\nTIMELINE:")
        for t in timeline:
            print(f"  • [{t['timestamp'][:19]}] {t['note']}")

    if j["research_notes"]:
        print(f"\nRESEARCH NOTES:\n{j['research_notes']}")

    if j["description"]:
        print(f"\nDESCRIPTION:\n{j['description']}")
    print(f"{'='*70}\n")

def main():
    parser = argparse.ArgumentParser(description="AI PhD Search CLI")
    parser.add_argument("--data-dir", help="Directory for user_profile.md, jobs.db, and .browser_profile (useful for isolated E2E tests)")
    subparsers = parser.add_subparsers(dest="command", required=True)

    scrape_cmd = subparsers.add_parser("scrape", help="Fetch live jobs and refresh the local database")
    scrape_cmd.add_argument(
        "--region", type=parse_region, default="uk", metavar="{" + ",".join(("uk", *EVIDENCE_REGIONS)) + "}",
        help="Country to read (default: uk)",
    )

    scrape_cmd.add_argument(
        "--de-source", choices=("all", "universities", "maxplanck"), default="all",
        help="German sources to refresh; only used with --region de",
    )
    scrape_cmd.add_argument("--de-board", help="Refresh only one official German board by HRK ID or key")
    scrape_cmd.add_argument(
        "--nl-source", choices=("all", "academictransfer", "employers"), default="all",
        help="Dutch sources to refresh; only used with --region nl",
    )
    scrape_cmd.add_argument(
        "--nl-employer", action="append", default=[], metavar="KEY",
        choices=tuple(config["key"] for config in dutch_employers.EMPLOYERS),
        help="Read one Dutch employer with --region nl --nl-source employers; repeat for more",
    )
    scrape_cmd.add_argument(
        "--employer", action="append", default=[], metavar="KEY",
        help="Read one source of --region " + ", ".join(EMPLOYER_REGIONS) + "; repeat for more",
    )
    scrape_cmd.add_argument("--max-pages", type=int, default=0,
                            help="Cap German university aggregate or AcademicTransfer API pages (0 means uncapped)")
    scrape_cmd.add_argument("--verify-details", type=int, default=8,
                            help="Fetch up to N German aggregate or Dutch vacancy details (default 8; 0 skips)")
    scrape_cmd.add_argument("--verify-official", type=int, default=12,
                            help="Check up to N trusted employer ads per German university run (default 12; 0 skips)")
    scrape_cmd.add_argument("--employer-host", action="append", default=[],
                            help="Restrict German employer checks to an exact trusted hostname; repeat to add hosts")
    scrape_cmd.add_argument("--missing-description-only", action="store_true",
                            help="Check employer pages only for tracked German jobs still missing the full description")
    coverage_cmd = subparsers.add_parser("de-coverage", help="Display the last German national university coverage audit")
    coverage_cmd.add_argument("--gaps", action="store_true", help="List institutions without an automated vacancy source")
    subparsers.add_parser("de-dedupe", help="Merge exact duplicate German postings while preserving tracked entries")

    update_cmd = subparsers.add_parser("update", help="Update a job's fields and/or add a timeline note")
    update_cmd.add_argument("job_ids", nargs="+", metavar="job_id", help="One or more job IDs to update")
    update_cmd.add_argument("--status", help="New status for the job")
    update_cmd.add_argument("--note", help="Note to append to the job's timeline")
    update_cmd.add_argument("--deadline", help="Application deadline date (YYYY-MM-DD)")
    update_cmd.add_argument("--title", help="Updated clean title for the job")
    update_cmd.add_argument("--reason", help="Fit / evaluation rationale")
    update_cmd.add_argument("--research-notes", dest="research_notes", help="Project research notes from /research (replaces existing)")
    update_cmd.add_argument("--institution", help="Host institution")
    update_cmd.add_argument("--location", help="City / campus")

    sup_cmd = subparsers.add_parser("supervisor", help="Create, enrich, or list supervisor profiles")
    sup_cmd.add_argument("job_id", nargs="?", default=None, help="The ID of the job this supervisor is attached to")
    sup_cmd.add_argument("--name", help="Supervisor name (honorifics like Dr/Prof are stripped)")
    sup_cmd.add_argument("--title", dest="academic_title", help="Academic title, e.g. Professor, Lecturer")
    sup_cmd.add_argument("--email", help="Email address")
    sup_cmd.add_argument("--institution", help="University / organisation")
    sup_cmd.add_argument("--department", help="Department / school")
    sup_cmd.add_argument("--url", dest="profile_url", help="Staff page or Google Scholar URL")
    sup_cmd.add_argument("--notes", help="Research interests, lab, key publications (replaces existing)")
    sup_cmd.add_argument("--list", action="store_true", help="List supervisor profiles and their linked jobs")
    sup_cmd.add_argument("--search", help="Filter supervisors by name, institution, department, email, or notes")

    sups_cmd = subparsers.add_parser("supervisors", help="List supervisor profiles and their linked jobs (alias for 'list --supervisors')")
    sups_cmd.add_argument("--search", help="Filter by name, institution, department, email, or notes")

    delete_cmd = subparsers.add_parser("delete", help="Delete a job (cascades to its timeline and supervisor links)")
    delete_cmd.add_argument("job_id", help="The ID of the job to delete")

    merge_cmd = subparsers.add_parser("merge", help="Merge a duplicate job into a canonical job")
    merge_cmd.add_argument("keep_id", help="Canonical job ID to keep")
    merge_cmd.add_argument("duplicate_id", help="Duplicate job ID to merge and delete")

    ingest_cmd = subparsers.add_parser("ingest", help="Ingest external or portal jobs into database as unreviewed")
    ingest_cmd.add_argument("jobs_file", help="JSON file containing jobs to ingest")

    subparsers.add_parser("summary", help="Print summary counts of all jobs in the database by status")

    programmes_cmd = subparsers.add_parser("programmes", help="Search doctoral programmes of countries that admit by programme, in all fields")
    programmes_cmd.add_argument("--region", required=True, choices=sorted(doctoral_programmes.REGIONS))
    programmes_cmd.add_argument("--field", default="", help="Words that the field of study must contain")
    programmes_cmd.add_argument("--institution", default="", help="Part of the institution's name")
    programmes_cmd.add_argument("--open", action="store_true", help="Only programmes with a known closing date that has not passed")
    programmes_cmd.add_argument("--limit", type=int, default=50, help="Rows to print; 0 prints all")

    list_cmd = subparsers.add_parser("list", help="List jobs filtered by status (defaults to all non-rejected jobs)")
    list_cmd.add_argument("--status", help="Status to filter by (e.g. pending, shortlisted, applied)")
    list_cmd.add_argument("--urgent", action="store_true", help="Sort active jobs by nearest application deadline")
    list_cmd.add_argument("--supervisors", action="store_true", help="List supervisor profiles instead of jobs")
    list_cmd.add_argument("--search", help="Filter supervisors, or non-UK jobs by title, employer, location and description")
    list_cmd.add_argument("--include-expired", action="store_true", help="Include known-closed/expired non-UK postings")
    list_cmd.add_argument("--verified-only", action="store_true",
                          help="Show non-UK ads verified at the source with an unexpired stated deadline")
    list_cmd.add_argument("--full", action="store_true", help="Include full project description and complete metadata for each listed job")
    list_cmd.add_argument("--json", action="store_true", help="Export listing data and source evidence as versioned JSON")
    list_cmd.add_argument(
        "--region", type=parse_region, metavar="{uk,de,nl,ch}",
        help="Show jobs imported from the selected region's configured sources",
    )

    show_cmd = subparsers.add_parser("show", help="Show complete record, supervisors, and timeline for a specific job")
    show_cmd.add_argument("job_id", help="The ID of the job to display")

    args = parser.parse_args()
    if args.data_dir:
        set_data_dir(args.data_dir)

    if args.command == "scrape":
        if min(args.max_pages, args.verify_details, args.verify_official) < 0:
            parser.error("--max-pages, --verify-details and --verify-official must be nonnegative")
        if args.de_board and (args.region != "de" or args.de_source != "universities"
                              or args.employer_host or args.missing_description_only or args.max_pages):
            parser.error("--de-board requires --region de --de-source universities without other filters")
        if args.nl_employer and (args.region != "nl" or args.nl_source != "employers"):
            parser.error("--nl-employer requires --region nl --nl-source employers")
        if args.employer:
            keys = {config["key"] for config in getattr(EMPLOYER_REGIONS.get(args.region), "EMPLOYERS", ())}
            if unknown := set(args.employer) - keys:
                parser.error(f"--employer {', '.join(sorted(unknown))}: --region {args.region} has "
                             + (", ".join(sorted(keys)) or "no such option"))
        if args.region == "de":
            with de_refresh_guard():
                if args.de_board:
                    if not command_scrape_german_board(args.de_board, args.verify_official):
                        sys.exit(1)
                    return
                ok = True
                if args.de_source in ("all", "maxplanck"):
                    try:
                        command_scrape_germany()
                    except SystemExit as err:
                        ok = err.code == 0
                if args.de_source in ("all", "universities"):
                    ok = command_scrape_german_universities(
                        args.max_pages, args.verify_details, args.verify_official, employer_hosts=args.employer_host,
                        missing_description_only=args.missing_description_only,
                    ) and ok
                if not ok:
                    sys.exit(1)
        elif args.region == "nl":
            with de_refresh_guard("Netherlands"):
                scope = {"employer_keys": args.nl_employer} if args.nl_employer else {}
                if not command_scrape_netherlands(args.max_pages, args.verify_details, args.nl_source, **scope):
                    sys.exit(1)
        elif args.region in EMPLOYER_REGIONS:
            with de_refresh_guard(REGION_NAMES[args.region]):
                if not command_scrape_employers(args.region, args.employer):
                    sys.exit(1)
        else:
            command_scrape()
    elif args.command == "de-dedupe":
        with db_session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            merged, conflicts = merge_german_url_duplicates(conn)
        print(f"Merged {merged} exact-URL duplicates; {conflicts} tracked groups left for review.")
    elif args.command == "de-coverage":
        report_path = os.path.join(DATA_DIR, "de-coverage.json")
        try:
            with open(report_path, encoding="utf-8") as file:
                report = json.load(file)
            german_universities.coverage_summary(report)
            hrk = None
            if Path(DB_PATH).exists():
                with read_db_session() as conn:
                    if conn.execute("SELECT 1 FROM sqlite_master WHERE name='de_source_refresh'").fetchone():
                        hrk = conn.execute("SELECT * FROM de_source_refresh WHERE source = 'hrk'").fetchone()
            if hrk and hrk["outcome"] == "failed":
                print(f"Latest HRK refresh attempt failed at {hrk['checked_at']}; showing older report.")
            if args.gaps:
                for row in report["institutions"]:
                    if german_universities.search_tier(row, report) in ("aggregate_board", "official_board"):
                        continue
                    check = row["manual_check"] or row["homepage"] or "No public URL verified"
                    print(f'{row["hrk_id"]} | {row["institution"]} | rights: {row["doctoral_rights"]} | {check}')
        except (OSError, ValueError) as err:
            print(f"No usable coverage report: {err}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "update":
        command_update(args.job_ids, args.status, args.note, args.deadline, args.title,
                       args.reason, args.research_notes, args.institution, args.location)
    elif args.command == "supervisor":
        command_supervisor(args.job_id, args.name, args.academic_title, args.email, args.institution,
                           args.department, args.profile_url, args.notes,
                           list_mode=args.list, search=args.search)
    elif args.command == "supervisors":
        command_supervisors(args.search)
    elif args.command == "delete":
        command_delete(args.job_id)
    elif args.command == "merge":
        command_merge(args.keep_id, args.duplicate_id)
    elif args.command == "ingest":
        command_ingest(args.jobs_file)
    elif args.command == "summary":
        command_summary()
    elif args.command == "programmes":
        command_programmes(args.region, args.field, args.institution, args.open, args.limit)
    elif args.command == "list":
        if args.json and (args.supervisors or not args.region):
            parser.error("--json requires --region and exports jobs only")
        if args.verified_only and args.region not in EVIDENCE_REGIONS:
            parser.error("--verified-only requires --region de, nl or ch")
        command_list(
            args.status, args.urgent, supervisors=args.supervisors,
            search=args.search, full=args.full, region=args.region, include_expired=args.include_expired,
            verified_only=args.verified_only, json_output=args.json,
        )
    elif args.command == "show":
        command_show(args.job_id)

if __name__ == "__main__":
    main()
