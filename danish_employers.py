"""PhD vacancies in Denmark from the universities' own career sites.

The national job portal Jobnet requires a login for its data, so every university is read directly.
"""

import functools
import json
import re
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, is_doctoral, text_deadline
from recruiting_boards import hr_manager, oracle, read_all, section
from swedish_employers import varbi

SOURCE = "danish_employer"
TIMEZONE = ZoneInfo("Europe/Copenhagen")
AALBORG = "https://www.aaudxp-data.aau.dk/api/v1/vacancies"
_CALL = re.compile(r"/(?:open-calls/[a-z]+-20\d\d/[\w-]+|open-and-specific-calls/phd-call-20\d\d-\d+|apply-here/saeropslag/[\w-]+)/?$")


def aalborg_ads(read, config, today):
    """Aalborg's site loads all its vacancies, with their text, from one public address."""
    rows = json.loads(read(config["url"]))
    if not isinstance(rows, list) or not all(row.get("id") and "types" in row for row in rows):
        raise ValueError("unrecognized vacancy list")
    result = []
    for row in rows:
        if "phd" in row["types"] or is_doctoral(row["title"]):
            text = plain_text(row["description"] or "")
            result.append(posting(config, row["id"], f"https://www.vacancies.aau.dk/phd-positions/show-vacancy/vacancyId/{row['id']}",
                                  row["title"], description=text, deadline=(row.get("deadline") or "")[:10] or text_deadline(text),
                                  location={"cph": "Copenhagen", "ebj": "Esbjerg"}.get(*(row["cities"][:1] or [""]), "Aalborg")))
    return result, len(rows), []


def aarhus_calls(read, config, today):
    """The graduate schools of Aarhus publish each project as a page below their open calls."""
    rows, failures = {}, []
    for address in (config["url"], *config["more"]):
        soup = BeautifulSoup(read(address), "html.parser")
        for link in soup.select("a[href]"):
            url = urljoin(address, link["href"])
            if _CALL.search(url) and link.get_text(strip=True):
                rows[url] = max(rows.get(url, ""), " ".join(link.get_text(" ", strip=True).split()), key=len)
    if not rows:
        raise ValueError("no open calls recognized")
    entries = [(url.rstrip("/").rsplit("/", 1)[1][:80], url, title, {}) for url, title in rows.items()]
    return read_all(read, config, entries, failures, today), len(rows), failures


def cbs_ads(read, config, today):
    rows, failures = [], []
    for link in BeautifulSoup(read(config["url"]), "html.parser").select("a[href*='/vacant-positions/'], a[href*='/ledige-stillinger/']"):
        card = link.find_parent(class_="card-content")
        heading, closing = card and card.select_one("h2"), card and card.select_one("time[datetime]")
        if heading:
            title = heading.get_text("", strip=True).replace("\N{SOFT HYPHEN}", "")
            rows.append((link["href"].rstrip("/").rsplit("/", 1)[1], urljoin(config["url"], link["href"]), title,
                         {"deadline": closing["datetime"][:10] if closing else None}))
    if not rows:
        raise ValueError("no vacancies recognized")
    return read_all(read, config, rows, failures, today), len(rows), failures


EMPLOYERS = configured("dk", SOURCE, (
    oracle("dtu", "Technical University of Denmark (DTU)", "Kongens Lyngby", "efzu.fa.em2.oraclecloud.com", "CX_1", "Europe/Copenhagen"),
    oracle("sdu", "University of Southern Denmark", "Odense", "fa-eosd-saasfaprod1.fa.ocs.oraclecloud.com", "CX_1001", "Europe/Copenhagen"),
    {"key": "aau", "name": "Aalborg University", "city": "Aalborg", "url": AALBORG, "scan": aalborg_ads},
    {"key": "au", "name": "Aarhus University", "city": "Aarhus", "scan": aarhus_calls, "read_ad": section, "doctoral_view": True,
     "url": "https://phd.nat.au.dk/for-applicants/open-calls/", "more": ("https://phd.arts.au.dk/applicants/open-and-specific-calls/", "https://phd.tech.au.dk/for-applicants/apply-here/"), "body": "#au_content"},
    {"key": "cbs", "name": "Copenhagen Business School", "city": "Copenhagen", "scan": cbs_ads, "read_ad": section, "body": "main",
     "url": "https://www.cbs.dk/en/about-cbs/job-and-career/vacant-positions"},
    hr_manager("itu", "IT University of Copenhagen", "Copenhagen", "https://en.itu.dk/About-ITU/Vacancies"),
    hr_manager("ruc", "Roskilde University", "Roskilde", "https://ruc.dk/en/working-roskilde-university"),
    varbi("aarch", "Aarhus School of Architecture", "Aarhus"),
))

overview = functools.partial(european_employers.overview, country="Denmark")
