"""PhD vacancies published on Austrian employers' own public career sites.

Most Austrian PhD positions are advertised as university assistant posts ("prae doc") whose titles
are identical, so the title kept here also names the institute.
"""

import datetime as dt
import functools
import json
import re
from urllib.parse import parse_qs, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import dutch_employers
import european_employers
from dutch_employers import plain_text, posting
from european_employers import (
    _POSTDOC, POSSIBLE, configured, discover, is_doctoral, read_ad, states_track, text_deadline,
)
from german_universities import calendar_date, normalized
from german_vacancy_checks import _read_pdf

SOURCE = "austrian_employer"
TIMEZONE = ZoneInfo("Europe/Vienna")
_UNIT = re.compile(r"^(?:\d+ )((?:Department|Institute?|Institut|Faculty|Fakultät|Cent(?:re|er)|Zentrum|Research|Vienna|Doctoral)\b[^\n|]{3,90})$", re.M)
_PDF_POSSIBLE = re.compile(r"assistent|projektmitarbeit|wissenschaftliche\W?r? mitarbeit", re.I)
_WITHOUT_DOCTORATE = re.compile(r"\bohne Doktorat\b", re.I)


def _day(value):
    found = calendar_date(value or "")
    return found.isoformat() if found else None


def _named(title, unit):
    """'University Assistant Prae-Doc' alone does not tell one ad from the next."""
    unit = " ".join((unit or "").split())
    return title if not unit or normalized(unit) in normalized(title) else f"{title} – {unit}"


def vienna_ads(read, config, today):
    """Vienna's feed holds a German and an English ad of the same post, joined by its job number."""
    ads, listed, failures = dutch_employers.feed_postings(read, config)
    posts = {}
    for ad in ads:
        # English ads state MM/DD/YYYY and say so.
        text = ad["description"] = re.sub(r"\b(\d\d)/(\d\d)/(20\d\d)\b(?:\s*\(MM-DD-YYYY\))?", r"\3-\1-\2", ad["description"])
        ad["deadline"] = text_deadline(text)
        unit, number = _UNIT.search(text[:2500]), re.search(r"\b(?:Job|Stellen)[ -]ID:?\s*(\d+)", text)
        ad["title"] = _named(ad["title"].removesuffix("(AT)").strip(), unit and unit[1])
        english = "University of Vienna" in text
        posts.setdefault(number[1] if number else ad["job_id"], []).append((not english, ad["job_id"], ad))
    result = []
    for copies in posts.values():
        (_, _, keep), *others = sorted(copies, key=lambda copy: copy[:2])
        keep["deadline"] = keep["deadline"] or next((ad["deadline"] for _, _, ad in others if ad["deadline"]), None)
        if others:
            keep["_aliases"] = [(ad["job_id"], ad["url"]) for _, _, ad in others]
        result.append(keep)
    return result, listed, failures


def _read_all(read, config, today, rows, failures, body=None):
    """Read the ad behind each (identifier, url, title, unit, facts) row that may offer a PhD."""
    result = []
    for identifier, url, title, unit, facts in rows:
        doctoral = is_doctoral(title)
        if not doctoral and (_POSTDOC.search(title) or not POSSIBLE.search(title)):
            continue
        ad = None
        try:
            ad = (body or read_ad)(read(url), config, url, title, today)
            if not ad:
                failures.append(f"{config['key']}: ad could not be identified: {url}")
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: {url}: {err}")
        text = ad["description"] if ad else ""
        if doctoral or states_track(text):
            facts = {"location": config["city"], "deadline": None, **facts}
            facts["deadline"] = facts["deadline"] or (ad["deadline"] if ad else None)
            result.append(posting(config, identifier, url, _named(title, unit), description=text, **facts))
    return result


def portal_ads(read, config, today):
    """The job portal of TU Wien and AIT keeps its whole list as data inside the page."""
    page = read(config["url"]).decode("utf-8", "replace")
    start = page.find('{"RegionsViewModel"', page.find("new JobList("))
    if start < 0:
        raise ValueError("no vacancy list recognized")
    data, _ = json.JSONDecoder().raw_decode(page[start:])
    jobs, rows, failures = data["Jobs"], [], []
    if data["Pagination"]["DisplayPagination"] or len(jobs) != data["TotalJobsCount"]:
        failures.append(f"{config['key']}: {data['TotalJobsCount'] - len(jobs)} ads were not delivered")
    for job in jobs:
        place = job["Location"] or ""
        closing = re.match(r"BWF:\s*(\d\d\.\d\d\.\d{4})\s*\|\s*", place)
        unit = place[closing.end():] if closing else job["SubTitle"]
        if re.match(r"unsolicited|initiativ", job["Title"], re.I) or place.startswith("ON HOLD"):
            continue
        rows.append((job["Id"], urljoin(config["url"], f"/Job/{job['Id']}"), job["Title"], unit,
                     {"deadline": _day(closing[1])} if closing else {"location": place or config["city"]}))
    return _read_all(read, config, today, rows, failures), len(jobs), failures


def innsbruck_ads(read, config, today):
    rows, failures = [], []
    for row in BeautifulSoup(read(config["url"]), "html.parser").select("tr"):
        link, cell = row.select_one("a[href*='karriereportal.details']"), row.select_one(".bewerbungsende")
        if link:
            identifier = parse_qs(urlsplit(link["href"]).query)["asg_id_in"][0]
            unit = row.select_one("td:nth-of-type(2) a, td:nth-of-type(2) div")
            rows.append((identifier, urljoin(config["url"], link["href"]), " ".join(link.get_text(" ", strip=True).split()),
                         unit.get_text(" ", strip=True) if unit else "",
                         {"deadline": _day(cell.get_text(" ", strip=True)) if cell else None}))
    if not rows:
        raise ValueError("no vacancies recognized")
    return _read_all(read, config, today, rows, failures, read_section), len(rows), failures


def read_section(payload, config, url, listed_title="", today=None):
    """An ad without a canonical link: the site shows it in one known element."""
    body = BeautifulSoup(payload, "html.parser").select_one(config["body"])
    text = plain_text(str(body)) if body else ""
    if len(text) < european_employers.MIN_TEXT:
        return None
    return {"title": listed_title, "description": text, "deadline": text_deadline(text)}


def graz_medical_ads(read, config, today):
    rows, failures = [], []
    for section in config["sections"]:
        address = config["url"] + section
        for card in BeautifulSoup(read(address), "html.parser").select(".jobportal_42_job_div"):
            link = card.select_one("a[href*='job=']")
            facts = " ".join(card.get_text(" ", strip=True).split())
            unit = re.search(r"^(?:Das|Die|Der)\s+(.+?)\s+sucht\b", facts)
            closing = re.search(r"Bewerbungsfrist:\s*(\d\d\.\d\d\.\d{4})", facts)
            identifier = parse_qs(urlsplit(link["href"]).query)["job"][0]
            rows.append((identifier, urljoin(address, link["href"]), card.select_one(".jobportal_42_jobtitle").get_text(" ", strip=True),
                         unit and unit[1], {"deadline": _day(closing[1]) if closing else None}))
    if not rows:
        raise ValueError("no vacancies recognized")
    return _read_all(read, config, today, rows, failures, read_section), len(rows), failures


def paged_ads(read, config, today):
    """A list whose further pages have their own path."""
    ads, listed, failures, last, number = {}, 0, [], 1, 0
    while number < min(last, dutch_employers.MAX_PAGES):
        number += 1
        address = config["url"] if number == 1 else f"{config['url']}page-{number}/"
        payload = read(address)
        last = max(last, *map(int, re.findall(rb"/page-(\d+)/", payload)), 1)
        found, count, problems, _ = dutch_employers.list_postings(
            lambda url: payload if url == address else read(url), {**config, "kind": "list", "url": address}, (), today)
        ads.update((ad["job_id"], ad) for ad in found)
        listed, failures = listed + count, failures + problems
    return list(ads.values()), listed, failures


def pdf_ads(read, config, today):
    """Lists of PDF files. A file that cannot be read here is kept only as a link to verify."""
    soup = BeautifulSoup(read(config["url"]), "html.parser")
    links = {urljoin(config["url"], a["href"]): " ".join(a.get_text(" ", strip=True).split())
             for a in soup.select("a[href]") if re.search(config["id"], a["href"])}
    if not links:
        raise ValueError("no calls recognized")
    result, failures = [], []
    for url, title in links.items():
        # BOKU marks posts without a doctorate ("ohne Doktorat") in the title or the file name.
        named = is_doctoral(title) or bool(_WITHOUT_DOCTORATE.search(title)) or "_oD" in url
        if not named and (_POSTDOC.search(title) or not _PDF_POSSIBLE.search(title) or re.search(r"\bmit Doktorat", title)):
            continue
        found = {}
        try:
            found = _read_pdf(read(url), title, dt.date.fromisoformat(today), normalized, calendar_date, identified=True)
        except (OSError, ValueError) as err:
            if named:
                failures.append(f"{config['key']}: {url}: {err}")
        if found.get("result") in ("applications_closed", "deadline_passed"):
            continue
        text = found.get("description") or ""
        if text and not (is_doctoral(title) or states_track(" ".join(text.split()))):
            continue
        if not text and not named:
            # Only the file says whether the post is for a PhD, so it is reported, not stored.
            failures.append(f"{config['key']}: possible PhD position, open the PDF: {config['label'](title)}: {url}")
            continue
        fields = {} if text else {"_unread": "manual_pdf"}
        result.append(posting(config, re.search(config["id"], url)[1], url, config["label"](title), description=text,
                              location=config["city"], deadline=text_deadline(text) or found.get("deadline"), **fields))
    return result, len(links), failures


def read_business_ad(payload, config, url, listed_title="", today=None):
    """WU's text can carry last year's date while its page announces the same day of this year."""
    ad = read_ad(payload, config, url, listed_title, today)
    if ad:
        shown = str(dutch_employers.job_posting(BeautifulSoup(payload, "html.parser")).get("validThrough") or "")[:10]
        if ad["deadline"] and shown[4:] == ad["deadline"][4:]:
            ad["deadline"] = shown
        unit = re.search(r"^(?:Institute?|Department|Research Institute)\b.{4,90}$", ad["description"], re.M)
        ad["title"] = _named(ad["title"], unit and unit[0])
    return ad


def _leoben_title(text):
    unit = re.search(r"\bAm (.+?) gelangt", text)
    post = re.search(r"(Universitätsassistent|Projektmitarbeiter)", text)
    return _named(post[0] if post else text, unit and unit[1])


EMPLOYERS = configured("at", SOURCE, (
    {"key": "univie", "name": "University of Vienna", "city": "Vienna", "kind": "feed", "scan": vienna_ads,
     "url": "https://jobs.univie.ac.at/sitemal.xml"},
    {"key": "tuwien", "name": "TU Wien", "city": "Vienna", "scan": portal_ads, "url": "https://jobs.tuwien.ac.at/Jobs",
     "id": r"/Job/(\d+)", "body": "#content"},
    {"key": "uibk", "name": "University of Innsbruck", "city": "Innsbruck", "scan": innsbruck_ads, "body": ".KPDetails",
     "url": "https://lfuonline.uibk.ac.at/public/karriereportal.home?lang=de", "read_ad": read_section},
    {"key": "wu", "name": "WU Vienna University of Economics and Business", "city": "Vienna", "kind": "list",
     "url": "https://jobs.wu.ac.at/stellenangebote.html", "id": r"/.+-j(\d+)\.html",
     "read_ad": read_business_ad},
    {"key": "muw", "name": "Medical University of Vienna", "city": "Vienna", "scan": paged_ads, "body": "main", "keep_title": True,
     "url": "https://karriere.meduniwien.ac.at/bewerbung/offene-stellen/",
     "id": r"/(?:bewerbung|karriere)/offene-stellen/(?:.+/)?((?!page-)[a-z][\w-]+(?:/\d\d)?)/?"},
    {"key": "mug", "name": "Medical University of Graz", "city": "Graz", "scan": graz_medical_ads,
     "url": "https://www.medunigraz.at/en/job-openings/", "body": ".frame-type-mugxslt_contentelement", "read_ad": read_section,
     "sections": ("academic-university-staff-non-medical", "academic-university-staff-medical", "scientific-support")},
    {"key": "imed", "name": "Medical University of Innsbruck", "city": "Innsbruck", "kind": "list",
     "url": "https://i-med.onboard.org/de/career", "id": r"/jobs/(\w+)"},
    {"key": "boku", "name": "BOKU University", "city": "Vienna", "scan": pdf_ads,
     "url": "https://boku.ac.at/pers/interne-jobboerse", "id": r"/mitteilungsblatt-jobs/(20\d\d/\w+)\.pdf",
     "label": lambda title: title},
    {"key": "leoben", "name": "Montanuniversität Leoben", "city": "Leoben", "scan": pdf_ads,
     "url": "https://www.unileoben.ac.at/jobs/", "id": r"/cms01/([0-9A-F]{32})/", "label": _leoben_title},
    {"key": "mdw", "name": "mdw – University of Music and Performing Arts Vienna", "city": "Vienna", "kind": "list",
     "url": "https://www.mdw.ac.at/bewerbungsportal/", "id": r"/bewerbungsportal/mittelbau/(\d+)", "body": "#pageContent, main"},
    {"key": "ufg", "name": "University of Arts Linz", "city": "Linz", "kind": "list", "body": ".news-leftcol",
     "url": "https://www.kunstuni-linz.at/aktuelles/jobs", "id": r"/aktuelles/jobs/jobs-detail/([\w-]+)"},
    {"key": "klu", "name": "Karl Landsteiner University", "city": "Krems", "kind": "list",
     "url": "https://www.kl.ac.at/de/universitaet/karriere-der-klu/wissenschaftliche-stellen-lehre-und-forschung",
     "id": r"/de/([\w-]{25,})", "body": "main"},
    {"key": "ceu", "name": "Central European University (CEU)", "city": "Vienna", "kind": "feed",
     "url": "https://careers.ceu.edu/sitemal.xml"},
    {"key": "ait", "name": "AIT Austrian Institute of Technology", "city": "Vienna", "scan": portal_ads,
     "url": "https://jobs.ait.ac.at/Jobs", "id": r"/Job/(\d+)", "body": "#content"},
    {"key": "sal", "name": "Silicon Austria Labs", "city": "Graz", "kind": "list",
     "url": "https://career.silicon-austria-labs.com/", "id": r"/.+-j(\d+)\.html"},
    {"key": "joanneum", "name": "JOANNEUM RESEARCH", "city": "Graz", "kind": "list", "body": "main",
     "url": "https://www.joanneum.at/karriere/stellenmarkt-uebersicht/", "id": r"/jobs/([\w-]+)/"},
    {"key": "perutz", "name": "Max Perutz Labs", "city": "Vienna", "kind": "list", "body": "main",
     "url": "https://www.maxperutzlabs.ac.at/news/open-positions", "id": r"/news/open-positions/l/([\w-]+)"},
))

overview = functools.partial(european_employers.overview, country="Austria")
