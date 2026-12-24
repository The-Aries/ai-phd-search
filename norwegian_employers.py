"""PhD vacancies in Norway from Jobbnorge and the national job portal of NAV.

Nearly all universities publish on Jobbnorge, which offers a public interface. NAV adds employers
that use another recruiting system, such as research institutes, hospitals and private colleges.
"""

import functools
import json
import re
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, is_doctoral
from german_universities import normalized

SOURCE = "norwegian_employer"
TIMEZONE = ZoneInfo("Europe/Oslo")

JOBS = "https://publicapi.jobbnorge.no/v3/Jobs"
AD_TEXT = "https://id.jobbnorge.no/api/joblisting?jobId={}&languageId={}"
AD_LANGUAGES = "https://id.jobbnorge.no/api/joblisting/languages?jobId={}&templateId=0"
LANGUAGES = {"no": 1, "en": 2}
SEARCH = "https://arbeidsplassen.nav.no/stillinger/api/search?q={}&size={}&from={}"
WORDS = ("stipendiat", "phd", "doktorgrad", "doctoral")
PAGE_SIZE = 100
_POSITION = re.compile(r"stipendiat|stipendi[aá]h", re.I)
_OTHER_POST = re.compile(r"post.?do[ck]|professor|amanuensis|forsker\b|researcher\b", re.I)
_TRACK = re.compile(r"doktorgrad|ph\.?\s?d", re.I)


def _day(value):
    """'24.01.2027' as an ISO date; 'Løpende' (rolling) has none."""
    match = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", value or "")
    return "-".join(reversed(match.groups())) if match else None


def read_text(payload):
    """The ad behind a Jobbnorge page, which loads its text separately."""
    parts = json.loads(payload)["components"]
    return "\n\n".join(filter(None, (
        f"{part.get('heading') or ''}\n{plain_text(part.get('text') or '')}".strip() for part in parts)))


def jobbnorge_text(read, identifier, title):
    english = is_doctoral(title) and not _POSITION.search(title)
    try:
        payload = read(AD_TEXT.format(identifier, LANGUAGES["en" if english else "no"]))
    except HTTPError as err:
        if err.code != 404:
            raise
        # The ad is only published in another language, for example New Norwegian or Sami.
        languages = json.loads(read(AD_LANGUAGES.format(identifier)))["activeLanguages"]
        payload = read(AD_TEXT.format(identifier, languages[0]))
    return read_text(payload)


def jobbnorge_rows(read):
    rows = json.loads(read(JOBS)).get("jobs")
    if not rows or not all(row.get("id") and row.get("title") for row in rows):
        raise ValueError("unrecognized Jobbnorge list")
    return rows


def jobbnorge_ads(read, config, today):
    rows = jobbnorge_rows(read)
    result, failures = [], []
    for row in rows:
        title, kind = " ".join(row["title"].split()), (row.get("jobType") or {}).get("name") or ""
        # Job types are written by each employer; the title decides unless it is in Sami or names no position.
        if not (is_doctoral(title) or (_POSITION.search(kind) and not _OTHER_POST.search(title))):
            continue
        deadline = _day(row.get("deadline"))
        if deadline and deadline < today:
            continue
        text = ""
        try:
            text = jobbnorge_text(read, row["id"], title)
        except (OSError, ValueError, KeyError) as err:
            failures.append(f"{config['key']}: {row['link']}: {err}")
        place = next((place for place in row.get("locations") or () if place.get("isPrimary")), {})
        unit = row.get("department")
        result.append(posting(
            config, row["id"], row["link"], title, institution=row["employer"], deadline=deadline,
            location=place.get("area") or (place.get("municipality") or "").split(" - ")[0],
            description="\n\n".join(filter(None, (unit, text))) if text else "",
            _posted=_day(row.get("publicationDate"))))
    return result, len(rows), failures


def nav_text(payload, config, url, listed_title="", today=None):
    soup = BeautifulSoup(payload, "html.parser")
    lines = plain_text(str(soup.main or soup)).splitlines()
    try:
        start = lines.index("Om stillingen") + 1
    except ValueError:
        return None
    end = next((number for number, line in enumerate(lines) if number > start
                and line in ("Om bedriften", "Del annonsen", "Annonsedata")), len(lines))
    text = "\n".join(lines[start:end])
    due = re.search(r"Søk senest\s+\w+\s+(\d{1,2})\.\s+(\w+)(?:\s+(20\d\d))?", " ".join(lines))
    deadline = european_employers.text_deadline(f"deadline {due[1]}. {due[2]} {due[3]}") if due and due[3] else None
    return {"title": listed_title, "description": text, "deadline": deadline or european_employers.text_deadline(text)}


def nav_ads(read, config, today):
    """Ads of employers that do not publish on Jobbnorge at all."""
    covered = {normalized(re.sub(r"\(.*?\)", "", row["employer"])) for row in jobbnorge_rows(read)}
    rows, failures = {}, []
    for word in WORDS:
        seen, total = 0, None
        while total is None or seen < total:
            hits = json.loads(read(SEARCH.format(word, PAGE_SIZE, seen)))["hits"]
            total = hits["total"]["value"]
            if not hits["hits"]:
                if total > seen:
                    failures.append(f"{config['key']}: {total - seen} results for '{word}' were not delivered")
                break
            seen += len(hits["hits"])
            rows.update((hit["_source"]["uuid"], hit["_source"]) for hit in hits["hits"])
    result = {}
    for identifier, row in rows.items():
        title = " ".join(row["title"].split())
        names = [row.get("businessName") or "", (row.get("employer") or {}).get("name") or ""]
        tagged = (any(_POSITION.search(item["name"]) for item in row.get("categoryList") or ())
                  and not _OTHER_POST.search(title))
        if (row.get("medium") == "jobbnorge" or row.get("status") != "ACTIVE" or not (is_doctoral(title) or tagged)
                or any(normalized(re.sub(r"\(.*?\)", "", name)) in covered for name in names)):
            continue
        url = f"https://arbeidsplassen.nav.no/stillinger/stilling/{identifier}"
        text = ""
        try:
            text = (nav_text(read(url), config, url, title) or {}).get("description") or ""
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: {url}: {err}")
        if not is_doctoral(title) and not _TRACK.search(text):
            continue
        due = _day((row.get("properties") or {}).get("applicationdue"))
        place = next(iter(row.get("locationList") or ()), {})
        ad = posting(config, identifier, url, title, institution=names[0] or names[1], deadline=due,
                     location=(place.get("city") or "").title(), description=text,
                     _posted=(row.get("published") or "")[:10] or None)
        # One employer can send the same ad to NAV through two systems.
        first = result.setdefault((normalized(title), due), ad)
        if first is not ad:
            first.setdefault("_aliases", []).append((ad["job_id"], ad["url"]))
    return list(result.values()), len(rows), failures


def no_recheck(payload, config, url, listed_title="", today=None):
    """Jobbnorge keeps the text of closed ads, so nothing confirms an ad that left the list."""


EMPLOYERS = configured("no", SOURCE, (
    {"key": "jobbnorge", "name": "Jobbnorge", "url": JOBS, "scan": jobbnorge_ads, "interval": 1,
     "read_ad": no_recheck,
     "ad_url": lambda url: AD_LANGUAGES.format(url.rsplit("/", 1)[1])},
    {"key": "nav", "name": "NAV", "url": "https://arbeidsplassen.nav.no/stillinger", "scan": nav_ads, "interval": 4,
     "read_ad": nav_text},
))

overview = functools.partial(european_employers.overview, country="Norway")
