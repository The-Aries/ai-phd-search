"""PhD vacancies published on Swiss employers' own public career sites.

Switzerland has no national portal that may be read automatically, so every employer is read
directly. The page reader itself is shared with the Dutch employers.
"""

import datetime as dt
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import dutch_employers
import german_universities
import netherlands
from dutch_employers import plain_text, posting
from german_universities import PublicReader, normalized

SOURCE = "swiss_employer"
TIMEZONE = ZoneInfo("Europe/Zurich")
MIN_TEXT = 300
PAGE_SIZE = 100

# ---------------------------------------------------------------- doctoral titles

_POSTDOC = re.compile(r"\bpost[-\s]?(?:doc|doktor|dott)[\w·:*()-]*", re.I)
_LOCAL = re.compile(
    r"\b(?:doktorand|doktorier|doktorats?(?:stelle|assist)?|promotionsstelle|dissertation|pr[aä]e?[- ]?doc|predoctoral"
    r"|doctorant|doctorat|dottorand|dottorato|assistant[\w·.()-]*\s+dipl[oô]m)", re.I)
_SUPPORT = re.compile(
    r"\bph\.?d[\s-]+(?:office\w*|coordinator|program\w* (?:officer|manager|coordinator)|advis\w+|council|support)\b"
    r"|\bprofess(?:or|eur)|\bp[oô]le doctorant|\b(?:koordinat|leiter|leitung|manager)\w*\b.*\b(?:doktorat|doctoral (?:school|program))", re.I)
# Assistant posts are often PhD positions, but only the text says so.
POSSIBLE = re.compile(r"\bassisten[tz](?!\w*[aä]rzt)|\bassistant|\bwissenschaftliche\W?r? mitarbeit|\bcollaborat\w+[\w·-]* scientifique", re.I)
_TRACK = re.compile(
    r"\b(?:eigenen? (?:dissertation|promotion|doktorarbeit)|(?:verfassen|erstellung|arbeit an|anfertigung)[^.]{0,40} dissertation"
    r"|dissertation (?:zu |wird |kann )?(?:verfass|erarbeit)\w*|dissertationsprojekt|möglichkeit (?:zur|einer) (?:promotion|dissertation)"
    r"|(?:zum|im) doktorat\b|doktoratsstud\w+|(?:pursue|pursuing|complete|write|writing|working (?:on|towards)|work (?:on|towards))"
    r"(?: \w+){0,3} (?:ph\.?d|doctora(?:te|l)|dissertation)|enrol\w*[^.]{0,40}(?:ph\.?d|doctoral)"
    r"|(?:your|own) (?:ph\.?d|doctoral|dissertation)|(?:rédaction|réalis\w+|préparer|rédiger)[^.]{0,40}thèse|thèse de doctorat"
    r"|tesi di dottorato)\b", re.I)
_FINISHED = re.compile(
    r"\b(?:abgeschlossene\w*|completed|hold(?:s|ing)?|obtained|excellent|titulaire|requires?|abschluss|recent(?:ly)?)\b"
    r"[^.]{0,45}(?:ph\.?d|doctora|dokt|promotion|dissertation)", re.I)


def is_doctoral(title):
    """Whether a title offers a PhD position in any of the languages Swiss employers use."""
    if netherlands.is_non_phd_doctorate(title) or _SUPPORT.search(title):
        return False
    rest = _POSTDOC.sub(" ", title)
    return bool(netherlands.DOCTORAL.search(rest) or _LOCAL.search(rest))


def states_track(text):
    """Whether an assistant ad says that the holder writes a dissertation, not that one is required."""
    return any(_TRACK.search(part) and not _FINISHED.search(part)
               for part in re.split(r"(?<=[.!?;])\s+|\n+", text))


# ---------------------------------------------------------------- closing dates

_MONTHS = {name: number for number, names in enumerate((
    "january januar janvier gennaio jan jänner", "february februar février fevrier febbraio feb",
    "march märz mars marzo mar mrz", "april avril aprile apr", "may mai maggio", "june juni juin giugno jun",
    "july juli juillet luglio jul", "august août aout agosto aug", "september septembre settembre sept sep",
    "october oktober octobre ottobre oct okt", "november novembre nov", "december dezember décembre decembre dicembre dec dez",
), 1) for name in names.split()}
_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = re.compile(
    rf"(?P<iso>20\d\d-\d\d-\d\d)|\b(?P<d>\d{{1,2}})(?:st|nd|rd|th|er)?[.\s]*(?:of\s+)?(?P<m>{_NAMES}|(?<=\.)\d{{1,2}})\b[.,]?\s*(?P<y>20\d\d)"
    rf"|\b(?P<m2>{_NAMES})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>20\d\d)", re.I)
# The words directly before the date and the wider sentence must both speak of applying.
_UNTIL = re.compile(
    r"(?:\bby|\buntil|\bbefore|\btill|\bthan|\bbis|\bzum|\bam|\bjusqu['’]au|\bavant le|\btard le|\bau|\bentro(?: il)?"
    r"|(?:\bdeadline|closing date|frist|schluss|\bd[ée]lai|\bscadenza)[^.:;]{0,30}|\bis|\bon|\bdate|\bpostulation|\bcandidature|\bscadenza)"
    r"(?:\s+(?:the|le|il|der|den|spätestens|and including))?\s*[:–-]?\s*(?:\w+day,?\s+|\w+tag,?\s+(?:den\s+)?|(?:lun|mar|mercre|jeu|vendre)di\s+)?$", re.I)
_APPLY = re.compile(r"appl(?:y|ic)|submi|online|e-?mail|@|\bsend|deadline|closing|bewerb|candidat|postul|dossier|d[ée]lai|scadenza|unterlagen|einreich|\bsenden|\brichten|lebenslauf", re.I)
# Words near the date that make it another date. EPFL also names the intake dates of its doctoral schools.
_OTHER = re.compile(r"befrist|fixed.term|contract|start|begin|eintritt|antritt|entrée|interview|gespräch|review|"
                    r"limited|employment|funded|next deadline", re.I)
_CLOSING = re.compile(r"deadline|bewerbungs|closing|d[ée]lai|scadenza", re.I)


def _iso(match):
    if match["iso"]:
        values = match["iso"].split("-")
    else:
        month = (match["m"] or match["m2"]).casefold()
        values = match["y"] or match["y2"], _MONTHS.get(month, month), match["d"] or match["d2"]
    try:
        return dt.date(*map(int, values)).isoformat()
    except ValueError:
        return None


def text_deadline(text):
    """A closing date that the ad states in words."""
    text = " ".join(text.split())
    for match in _DATE.finditer(text):
        lead = text[max(0, match.start() - 170):match.start()]
        near = lead[-45:]
        other, closing = ([hit.end() for hit in words.finditer(near)][-1:] or [0] for words in (_OTHER, _CLOSING))
        if _UNTIL.search(lead) and _APPLY.search(lead) and (not other[0] or closing[0] > other[0]):
            value = _iso(match)
            if value:
                return value
    return None


# ---------------------------------------------------------------- readers

def read_ad(payload, config, url, listed_title="", today=None):
    soup = BeautifulSoup(payload, "html.parser")
    data = dutch_employers.job_posting(soup)
    canonical = soup.select_one("link[rel~=canonical][href]")
    path = unquote(urlsplit(url).path).rstrip("/")
    same = False
    if canonical:
        target = unquote(urlsplit(urljoin(url, canonical["href"])).path).rstrip("/")
        ours, theirs = (re.fullmatch(config["id"], value) for value in (urlsplit(url).path, target))
        same = target == path or bool(ours and theirs and ours[1] == theirs[1])
    heading = soup.select_one(config.get("heading", "h1"))
    title = heading.get_text(" ", strip=True) if heading else html.unescape(str(data.get("title") or ""))
    if same and config.get("keep_title"):
        title = listed_title or title
    if not title or not (same or (listed_title and normalized(title) == normalized(listed_title))):
        return None
    parts = []
    for field in ("description", "responsibilities", "qualifications", "skills", "jobBenefits"):
        value = data.get(field)
        text = plain_text(html.unescape(value)) if isinstance(value, str) else ""
        if text and not any(text in part for part in parts):
            parts.append(text)
    body = (soup.select_one(config["body"]) if config.get("body") else None) or soup.main or soup.body or soup
    for tag in body.select(", ".join(filter(None, ("header, footer, [role=navigation]", config.get("drop"))))):
        tag.decompose()
    shown = plain_text(str(body))
    text = "\n\n".join(parts)
    if len(text) < MIN_TEXT or (config.get("body") and len(shown) >= MIN_TEXT):
        text = shown
    posted = str(data.get("datePosted") or "")[:10] or None
    address = data.get("jobLocation")
    address = address.get("address") if isinstance(address, dict) else None
    city = str(address.get("addressLocality") or "") if isinstance(address, dict) else ""
    return {"title": title, "description": text if len(text) >= MIN_TEXT else "", "_posted": posted,
            "location": city or config.get("city", ""),
            # validThrough is only the end of publication here, even on ads that recruit on a rolling basis.
            "deadline": text_deadline(text) or text_deadline(shown)}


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
_COMMON = {"prefix": "ch", "source": SOURCE, "is_doctoral": is_doctoral, "text_deadline": text_deadline,
           "read_ad": read_ad, "possible": POSSIBLE, "states_track": states_track}
EMPLOYERS = tuple({**_COMMON, **employer} for employer in _EMPLOYERS)


def discover(employers=EMPLOYERS, reader=None, tracked=(), today=None):
    """Read hosts in parallel; employers that share a recruiting host take turns."""
    hosts = {}
    for config in employers:
        hosts.setdefault(urlsplit(config["url"]).hostname, []).append(config)

    def scan(group):
        read = reader or PublicReader(min_interval=2)
        return [dutch_employers.scan_employer(config, read, (), tracked, today) for config in group]

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = [result for group in pool.map(scan, hosts.values()) for result in group]
    cities = {config["key"]: config["city"] for config in employers}
    for job in (job for jobs, _, _ in results for job in jobs):
        if len(job["location"]) < 3:  # Some feeds give only the country code.
            job["location"] = cities[job["job_id"].split("_")[1]]
    checks = {key: check for _, found, _ in results for key, check in found.items()}
    order = [config["key"] for config in employers]
    reports = sorted((report for _, _, report in results), key=lambda report: order.index(report["key"]))
    return [job for jobs, _, _ in results for job in jobs], checks, reports


# ---------------------------------------------------------------- overview

_TERM = re.compile(
    r"\b((?:(?:up to|max\.?|maximal|maximum) )?(?:\d(?:[.,]5)?|\d\d|one|two|three|four|five|drei|vier|trois|quatre)(?:\s*[-–]\s*\d)?"
    r"[ -]?(?:years?|jahren?|ans|anni|months|monate|mois|mesi))\b(?! (?:of )?(?:\w+ )?(?:experience|old|erfahrung))", re.I)
_TERM_CONTEXT = re.compile(r"fixed.term|temporary|contract|duration|befrist|position|funded|funding|dur[ée]e|doctora|dokt|ph\.?d|employment", re.I)


_STATED_START = re.compile(
    r"\b(?:start(?:ing)? date|stellenantritt|eintritt|entry into service|date d'entrée en fonction|entrée en fonction|entrata in servizio)"
    r"\s*:?\s*(?:is |per |ab |from |starting by |dès le )*[:\s]*([^\n]{3,60})", re.I)


def _start_value(text):
    """The phrase that names the start, without the sentence that follows it."""
    value = re.split(r"(?<!\d)\.\s+(?=[A-ZÄÖÜ])|[;(\xa0]|,\s*befristet|, ending", text)[0].strip(" .,:-")
    known = re.search(rf"20\d\d|\b(?:{_NAMES})\b|possible|sofort|immediate|flexible|vereinbarung|agree|arrange|convenir|accordo|concordare",
                      value, re.I)
    return value if known and re.match(r"\w{2}|\d", value) else None


def overview(job, posted=None):
    """Screening facts taken from the ad itself; anything not found stays empty."""
    info = german_universities.overview(job, {"posted": posted})
    text = " ".join((job["description"] or "").split())
    stated = _STATED_START.search(job["description"] or "")
    start = _start_value(stated[1]) if stated else None
    start = start or info["start"] or dutch_employers.employment_start(text)
    if not start:
        # "suchen wir per 1. April 2027" is the usual Swiss wording.
        hit = next((hit for hit in _DATE.finditer(text) if re.search(r"\b(?:per|ab|dès le)\s*$", text[:hit.start()][-12:])), None)
        start = hit[0] if hit else None
    day = _DATE.fullmatch(start) if start else None
    start = (_iso(day) if day else None) or start
    duration = info["duration"] or dutch_employers.employment_duration(text)
    if not duration:
        duration = next((term[1] for term in _TERM.finditer(text)
                         if _TERM_CONTEXT.search(text[max(0, term.start() - 70):term.end() + 25])), None)
    topic = re.sub(r"^(?:\W*\b(?:fully|funded|open|two|three|several|\d+|ph\.?d|doctoral|doktorand\w*|doktorierend\w*|in|positions?|students?|"
                   r"candidates?|researchers?|stelle|on|the|field|of|for|at|für|im|am|a|and|or|assistant|research)\b[:.)*/]*)+\W*", "",
                   job["title"] or "", flags=re.I)
    return {**info, "country": "Switzerland", "topic": topic if len(topic) > 6 else job["title"],
            "start": start, "duration": duration, "listing_url": job["url"]}
