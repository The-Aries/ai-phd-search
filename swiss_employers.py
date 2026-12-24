"""PhD vacancies published on Swiss employers' own public career sites.

Switzerland has no national portal that may be read automatically, so every employer is read
directly.
"""

import functools
import html
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from dutch_employers import plain_text, posting
from european_employers import _POSTDOC, POSSIBLE, configured, discover, is_doctoral, read_ad, states_track, text_deadline

SOURCE = "swiss_employer"
TIMEZONE = ZoneInfo("Europe/Zurich")
PAGE_SIZE = 100

# ---------------------------------------------------------------- readers

_FIELDS = (("sza_department", "Department"), ("sza_starting_date", "Starting date"), ("sza_employment_type", "Employment"))
_BODY = ("sza_introduction", "sza_tasks", "sza_requirements", "sza_benefits", "sza_application", "sza_contact")


def prospective_ads(read, config, today):
    """Read a Prospective career center through the JSON feed behind its public page."""
    rows, total = [], None
    while total is None or len(rows) < total:
        data = json.loads(read(f"https://ohws.prospective.ch/public/v1/medium/{config['medium']}/jobs"
                               f"?lang=de&offset={len(rows)}&limit={PAGE_SIZE}"))
        if not isinstance(data.get("jobs"), list) or not isinstance(data.get("total"), int):
            raise ValueError("unrecognized career center feed")
        total = data["total"]
        if not data["jobs"]:
            break
        rows += data["jobs"]
    failures = [] if len(rows) >= total else [f"{config['key']}: {total - len(rows)} ads were not delivered"]
    ads = {}
    for row in rows:
        title, details = " ".join(row["title"].split()), row.get("szas") or {}
        categories = {value for values in (row.get("attributes") or {}).values() for value in values}
        text = "\n\n".join(filter(None, (plain_text(html.unescape(str(details.get(field) or ""))) for field in _BODY)))
        tagged = "Doktorierende" in categories and not _POSTDOC.search(title)
        if not (is_doctoral(title) or tagged or (POSSIBLE.search(title) and not _POSTDOC.search(title) and states_track(text))):
            continue
        url, known = row["links"]["directlink"], None
        if config.get("body"):
            # The feed leaves out the application section, which holds the closing date.
            try:
                known = read_ad(read(url), config, url, title, today)
                if not known:
                    failures.append(f"{config['key']}: ad could not be identified: {url}")
            except (OSError, ValueError) as err:
                failures.append(f"{config['key']}: {url}: {err}")
        shown = known["description"] if known else ""
        facts = [f"{label}: {plain_text(html.unescape(str(details[field])))}" for field, label in _FIELDS if details.get(field)]
        ads[row["viewkey"]] = posting(
            config, row["viewkey"], url, title, _posted=(row.get("start_date") or "")[:10] or None,
            location=next((city for city in (details.get("sza_workplace.city"), details.get("sza_location.city"))
                           if city and not re.search(r"\d|str", city)), config["city"]),
            description="\n".join(facts) + "\n\n" + (shown or text), deadline=known["deadline"] if known else text_deadline(text),
            _pair=(details.get("sza_department"), details.get("sza_email") or details.get("sza_contact"),
                   row.get("start_date", "")[:10], row.get("end_date", "")[:10], details.get("sza_starting_date") and
                   details.get("sza_pensum.max")), _language=row.get("language"))
    return fold_translations(list(ads.values())), len(rows), failures


def fold_translations(ads):
    """Keep one job for an ad published at the same time by the same office in two languages."""
    groups = {}
    for ad in ads:
        pair, language = ad.pop("_pair"), ad.pop("_language")
        groups.setdefault(pair if all(pair[:2]) else ad["job_id"], []).append((language, ad))
    result = []
    for group in groups.values():
        languages = [language for language, _ in group]
        if len(group) == 2 and set(languages) == {"de", "en"}:
            keep, other = (ad for _, ad in sorted(group, key=lambda item: item[0] != "en"))
            keep["_aliases"] = [(other["job_id"], other["url"])]
            keep["deadline"] = keep["deadline"] or other["deadline"]
            result.append(keep)
        else:
            result += [ad for _, ad in group]
    return result


def usi_ads(read, config, today):
    """USI lists each call as a paragraph with a PDF; its file host does not serve programs."""
    soup = BeautifulSoup(read(config["url"]), "html.parser")
    calls = [p for p in soup.select(".text_container p") if p.select_one("a[href$='.pdf']")]
    if not calls:
        raise ValueError("no calls recognized")
    result = []
    for call in calls:
        link = call.select_one("a[href$='.pdf']")
        lines = [line for line in call.get_text("\n", strip=True).splitlines() if line != link.get_text(strip=True)]
        if lines and is_doctoral(lines[-1]):
            unit = lines[-2] if len(lines) > 1 else config["name"]
            identifier = urlsplit(link["href"]).path.rsplit("/", 1)[-1].removesuffix(".pdf")
            result.append(posting(config, identifier, link["href"], f"{lines[-1]} – {unit}", location=config["city"],
                                  description="", deadline=None, _unread="manual_pdf"))
    return result, len(calls), []


def fribourg_ads(read, config, today):
    """Fribourg opens each ad inside its list page from a public JSON address named in that page."""
    page = read(config["url"]).decode("utf-8", "replace")
    rows = BeautifulSoup(page, "html.parser").select("li.list-group-item[id]")
    detail = re.search(r'url:\s*"//(webapps\.unifr\.ch/sp/ws/\w+/detail/fr/)"', page)
    if not rows or not detail:
        raise ValueError("no vacancies recognized")
    result, failures = [], []
    for row in rows:
        title = row.select_one("h4").get_text(" ", strip=True)
        if not (is_doctoral(title) or (POSSIBLE.search(title) and not _POSTDOC.search(title))):
            continue
        try:
            text = plain_text(str(json.loads(read(f"https://{detail[1]}{row['id']}"))["content"]))
        except (OSError, ValueError, KeyError) as err:
            failures.append(f"{config['key']}: {row['id']}: {err}")
            text = ""
        if is_doctoral(title) or states_track(text):
            result.append(posting(config, row["id"], f"{config['url']}#{row['id']}", title, location=config["city"],
                                  description=text, deadline=text_deadline(text)))
    return result, len(rows), failures


# ---------------------------------------------------------------- employers

def _refline(key, name, city, customer, **options):
    return {"key": key, "name": name, "city": city, "kind": "list", "body": "body",
            "url": f"https://apply.refline.ch/{customer}/search.html?form.buttons.listAll=1",
            "id": rf"/{customer}/(\d+)/pub/\d+/index\.html", **options}


def _center(key, name, city, medium, **options):
    return {**options, "key": key, "name": name, "city": city, "medium": medium, "scan": prospective_ads,
            "url": "https://ohws.prospective.ch/", "id": r"/[^/]+/[^/]+/([0-9a-f-]{36})"}


_HOSTED = r"/offene-stellen/[^/]+/([0-9a-f-]{36})"
_EMPLOYERS = (
    {"key": "ethz", "name": "ETH Zurich", "city": "Zurich", "kind": "list", "url": "https://jobs.ethz.ch/",
     "id": r"/job/view/(\w+)", "card": "a", "place": r"%, ([^,|]+), (?:fixed|perm)",
     "posted": r"\b(\d\d)\.(\d\d)\.(20\d\d)\b"},
    {"key": "epfl", "name": "EPFL", "city": "Lausanne", "kind": "feed", "url": "https://careers.epfl.ch/sitemal.xml"},
    _center("uzh", "University of Zurich", "Zurich", 1002007, body="main", drop="#benefits, #ueberUZH, .printOnly"),
    _center("unibe", "University of Bern", "Bern", 1001892, body="main", drop="#stepstone, #about"),
    {"key": "unibas", "name": "University of Basel", "city": "Basel", "kind": "list",
     "url": "https://jobs.unibas.ch/?lang=en&offset=0&limit=500", "id": _HOSTED, "card": ".job", "title": ".job-title-text",
     "phd_text": r"(?<!Post-)Doktorand/in|(?<!Post-)(?<!Post)PhD (?:student|candidate)"},
    {"key": "unisg", "name": "University of St. Gallen", "city": "St. Gallen", "kind": "list",
     "url": "https://jobs.unisg.ch/?lang=en&offset=0&limit=500", "id": _HOSTED, "body": "#content", "drop": "#benefits"},
    {"key": "unilu", "name": "University of Lucerne", "city": "Lucerne", "kind": "list", "heading": "h1 .title",
     "url": "https://www.unilu.ch/en/university/personnel/human-resources-department/vacancies/",
     "id": r"/en/university/personnel/human-resources-department/vacancies/[^/]+-(\d+)/?"},
    {"key": "unine", "name": "University of Neuchâtel", "city": "Neuchâtel", "kind": "list", "body": "body",
     "url": "https://recruitingapp-3040.umantis.com/Jobs/3?lang=fre&CompanyID=32&Reset=G&DesignID=10012",
     "id": r"/Vacancies/(\d+)/Description/\d+"},
    {"key": "unifr", "name": "University of Fribourg", "city": "Fribourg", "scan": fribourg_ads,
     "url": "https://www.unifr.ch/sp/fr/postes-vacants.html", "id": r"/sp/fr/(postes-vacants)\.html"},
    {"key": "usi", "name": "Università della Svizzera italiana (USI)", "city": "Lugano", "scan": usi_ads,
     "url": "https://www.usi.ch/en/university/work-with-us/job-opportunities", "id": r"/.+/([^/]+)\.pdf"},
    {"key": "unidistance", "name": "UniDistance Suisse", "city": "Brig", "kind": "list",
     "url": "https://unidistance.ch/en/career", "id": r"/en/career/detail/([^/]+)"},
    {"key": "psi", "name": "Paul Scherrer Institute (PSI)", "city": "Villigen", "kind": "list",
     "page": "field_psi_segments_target_id=194&page={}", "doctoral_view": True,
     "url": "https://www.psi.ch/en/hr/job-opportunities", "id": r"/en/hr/job-opportunities/(\d+)-[^/]+",
     "card": "a.content-item__inner",
     "posted": r"\b(\d\d)\.(\d\d)\.(20\d\d)\b"},
    _refline("empa", "Empa", "Dübendorf", 673276),
    _refline("eawag", "Eawag", "Dübendorf", 673277),
    _refline("wsl", "Swiss Federal Institute WSL", "Birmensdorf", 273855),
    _refline("fhnw", "University of Applied Sciences and Arts Northwestern Switzerland (FHNW)", "Windisch", 655298),
    _refline("sib", "SIB Swiss Institute of Bioinformatics", "Lausanne", 499599),
    {"key": "zhaw", "name": "Zurich University of Applied Sciences (ZHAW)", "city": "Winterthur", "kind": "list",
     "url": "https://www.zhaw.ch/en/jobs/vacant-positions",
     "id": r"/(?:en|de)/jobs/(?:job-offers|stellenangebote)/job-detail/([0-9a-f-]{36})",
     "body": "main"},
    {"key": "bfh", "name": "Bern University of Applied Sciences (BFH)", "city": "Bern", "kind": "list",
     "url": "https://www.bfh.ch/en/about-bfh/careers/jobs/", "ad_host": "jobs.bfh.ch", "id": _HOSTED,
     "body": ".container", "drop": ".hiddenPrint, .similar-section"},
    {"key": "fhgr", "name": "University of Applied Sciences of the Grisons (FHGR)", "city": "Chur", "kind": "list",
     "url": "https://jobs.fhgr.ch/Jobs/All?lang=ger", "id": r"/Vacancies/(\d+)/Description/\d+", "body": "body"},
    {"key": "phsg", "name": "St. Gallen University of Teacher Education (PHSG)", "city": "St. Gallen", "kind": "list",
     "url": "https://stellen-phsg.ch/stellenangebote.html", "id": r"/.+-j(\d+)\.html"},
    _refline("phzh", "Zurich University of Teacher Education (PH Zürich)", "Zurich", 590724),
    {"key": "hepbejune", "name": "HEP-BEJUNE", "city": "Delémont", "kind": "list",
     "url": "https://recrutement.hep-bejune.ch/", "id": r"/jobs/([^/]+)/"},
    {"key": "supsi", "name": "SUPSI", "city": "Lugano", "kind": "list", "keep_title": True, "card": "a", "title": "h4", "heading": "h2[role=heading]",
     "url": "https://www.supsi.ch/lavora-con-noi", "id": r"/(?:en/)?(bando\d+_\d+)"},
    {"key": "heig", "name": "HEIG-VD (HES-SO)", "city": "Yverdon-les-Bains", "kind": "list",
     "url": "https://jobs.heig-vd.ch/jobs", "id": r"/jobs/(\d+)-[^/]+"},
    {"key": "hevs", "name": "HES-SO Valais-Wallis", "city": "Sion", "kind": "list",
     "url": "https://www.hevs.ch/en/job-offers/", "id": r"/en/recruitee/.+-(\d+)"},
    {"key": "swisstph", "name": "Swiss Tropical and Public Health Institute (Swiss TPH)", "city": "Allschwil", "kind": "list",
     "url": "https://jobs.swisstph.ch/Jobs/All", "id": r"/Vacancies/(\d+)/Description/\d+", "body": "body"},
    {"key": "idiap", "name": "Idiap Research Institute", "city": "Martigny", "kind": "list",
     "url": "https://www.idiap.ch/en/careers/", "ad_host": "careers.werecruit.io", "id": r"/en/idiap/offers/(.+)",
     "body": ".single-offre", "drop": ".apply"},
    {"key": "csem", "name": "CSEM", "city": "Neuchâtel", "kind": "list", "url": "https://www.csem.ch/en/jobs/",
     "id": r"/en/jobs/(\d+)/?"},
    {"key": "cern", "name": "CERN", "city": "Geneva", "kind": "list", "url": "https://careers.cern/jobs/",
     "id": r"/jobs/([^/]+)/"},
    {"key": "usb", "name": "University Hospital Basel", "city": "Basel", "kind": "feed",
     "url": "https://jobs.unispital-basel.ch/sitemal.xml"},
    _center("usz", "University Hospital Zurich", "Zurich", 1001134, body="body"),
    _center("balgrist", "Balgrist University Hospital", "Zurich", 1002177, body="body"),
)
EMPLOYERS = configured("ch", SOURCE, _EMPLOYERS)


overview = functools.partial(european_employers.overview, country="Switzerland")
