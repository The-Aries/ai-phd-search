"""PhD vacancies published on Dutch employers' own public career sites."""

import datetime as dt
import html
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

import netherlands
from german_universities import PublicReader, contract_term, normalized

SOURCE = "dutch_employer"
MIN_FULL_TEXT = 600
MAX_PAGES = 30
MAX_AD_FAILURES = 3

# kind "feed":    SuccessFactors job feed that already contains every full ad.
#      "list":    server-rendered result pages; "page" is the query for page/offset n.
#      "sitemap": the site's own sitemap or RSS feed, for boards whose result list needs JavaScript.
#      "recruitee": the public offers feed behind a Recruitee career site.
# "id" captures a stable vacancy ID from the ad path. "body" is only needed where the ad has no
# complete schema.org JobPosting. "phd" marks cards the employer itself categorizes as PhD, and
# "date" is the card's closing-date element and "days_left" the ad's countdown to its
# closing date. "text_date" prefers the date shown on the page.
# Other countries reuse this reader. "prefix", "source", "is_doctoral", "text_deadline", "read_ad",
# "possible", "states_track" and "scan" replace the Dutch defaults. "ad_host" names a separate host
# for the ads. "phd_text", "posted" and "place" are patterns for the text of a card: the employer's
# PhD category, the posting date and the city.
EMPLOYERS = (
    {"key": "rijk", "name": "Rijksoverheid", "kind": "sitemap",
     "url": "https://www.werkenvoornederland.nl/sitemap-vacatures.xml",
     "id": r"/vacatures/[^/]+-([A-Z0-9]+-\d{4}-\d+)", "body": "main"},
    {"key": "tudelft", "name": "Delft University of Technology (TU Delft)", "kind": "feed",
     "url": "https://careers.tudelft.nl/sitemal.xml",
     "dates": "https://careers.tudelft.nl/go/All-jobs/9021002/{}/?q=&sortColumn=referencedate&sortDirection=desc",
     "step": 100},
    {"key": "leiden", "name": "Leiden University", "kind": "feed",
     "url": "https://careers.universiteitleiden.nl/sitemal.xml"},
    {"key": "maastricht", "name": "Maastricht University (UM)", "kind": "feed",
     "url": "https://vacancies.maastrichtuniversity.nl/sitemal.xml",
     "dates": "https://vacancies.maastrichtuniversity.nl/go/All-jobs/8842002/{}/", "step": 25},
    {"key": "knaw", "name": "Royal Netherlands Academy of Arts and Sciences (KNAW)", "kind": "feed",
     "url": "https://vacatures.knaw.nl/sitemal.xml"},
    {"key": "tue", "name": "Eindhoven University of Technology (TU/e)", "kind": "list",
     "url": "https://tue.varbi.com/en/", "id": r"/en/what:job/jobID:(\d+)/", "body": ".content-wrap",
     "card": "tr", "date": ".pos-ends"},
    {"key": "eur", "name": "Erasmus University Rotterdam (EUR)", "kind": "list",
     "url": "https://www.eur.nl/en/working-at-eur/vacancies/overview", "page": "page={}",
     "id": r"/en/working-at-eur/vacancies/(?!overview$)([^/]+)", "body": "main"},
    {"key": "rug", "name": "University of Groningen", "kind": "list",
     "url": "https://werkenbij.rug.nl/en/all-vacancies/", "id": r"/vacature/([^/]+)/",
     "body": "main, #content", "card": ".vacature", "phd": r'functiesoort_en="PhD"'},
    {"key": "radboud", "name": "Radboud University", "kind": "list",
     "url": "https://www.ru.nl/en/working-at/job-opportunities",
     "id": r"/en/working-at/job-opportunities/([^/]+)", "body": ".region--content"},
    {"key": "uva", "name": "University of Amsterdam (UvA)", "kind": "sitemap",
     "url": "https://werkenbij.uva.nl/sitemap.xml", "id": r"/(?:en/vacancies|vacatures)/.+-(\d+)"},
    {"key": "utwente", "name": "University of Twente (UT)", "kind": "list",
     "url": "https://utwentecareers.nl/en/vacancies/", "id": r"/en/vacancies/(\d+)/[^/]+/",
     "card": "li[data-category]", "phd": r'data-category="PR"'},
    {"key": "uu", "name": "Utrecht University", "kind": "list",
     "url": "https://www.uu.nl/en/organisation/working-at-utrecht-university/jobs",
     "id": r"/en/organisation/working-at-utrecht-university/jobs/([^/]+)"},
    {"key": "vu", "name": "Vrije Universiteit Amsterdam (VU)", "kind": "sitemap",
     "url": "https://werkenbij.vu.nl/sitemap.xml", "id": r"/vacatures/.+-(\d+)"},
    {"key": "amsterdamumc", "name": "Amsterdam UMC", "kind": "sitemap",
     "url": "https://werkenbij.amsterdamumc.org/sitemap.xml", "id": r"/(?:nl|en)/vacatures/[^/]+/([^/]+)"},
    {"key": "erasmusmc", "name": "Erasmus MC (University Medical Center Rotterdam)", "kind": "sitemap",
     "url": "https://www.werkenbijerasmusmc.nl/sitemap.xml", "id": r"/(?:vacature|en/vacancy)/(\d+)/[^/]+",
     "body": "main", "text_date": True},  # Its structured date is one day after the displayed one.
    {"key": "lumc", "name": "Leiden University Medical Center (LUMC)", "kind": "sitemap",
     "url": "https://www.lumc.nl/rss/vacatures", "id": r"/over-het-lumc/werken-bij/vacatures/([^/]+)/", "body": "main",
     "days_left": ".vacature-expiration-date"},
    {"key": "mumc", "name": "Maastricht Universitair medisch Centrum+ (MUMC+)", "kind": "list",
     "url": "https://www.werkenbijmumc.nl/vacatures", "page": "page={}", "id": r"/vacatures/(\d+)"},
    {"key": "radboudumc", "name": "Radboud University Medical Center (Radboudumc)", "kind": "sitemap",
     "url": "https://www.werkenbijradboudumc.nl/sitemap.xml", "id": r"/vacatures/.+-(\d+)"},
    {"key": "umcg", "name": "University Medical Centre Groningen (UMCG)", "kind": "list",
     "url": "https://werkenbijumcg.nl/vacatures", "page": "delta=100&start={}", "first": 1,
     "id": r"/-/vacatures/.+/([\w-]+)"},
    {"key": "umcu", "name": "University Medical Center Utrecht (UMC Utrecht)", "kind": "sitemap",
     "url": "https://www.werkenbijumcutrecht.nl/sitemap.xml", "id": r"/vacatures/(?:.+/)?[^/]+-(\d{4}-\d+)"},
    {"key": "cwi", "name": "Centrum Wiskunde en Informatica (CWI)", "kind": "list",
     "url": "https://www.cwi.nl/en/jobs/vacancies/", "id": r"/en/jobs/vacancies/(\d+)/", "body": "main.content"},
    {"key": "amolf", "name": "AMOLF", "kind": "list",
     "url": "https://www.amolf.nl/careers/vacancy-overview/", "id": r"/vacancy/(\d+)/", "body": "main"},
    {"key": "arcnl", "name": "ARCNL", "kind": "list",
     "url": "https://www.arcnl.nl/careers/vacancies/", "id": r"/jobs/(\d+)/", "body": "main"},
    {"key": "astron", "name": "ASTRON", "kind": "recruitee", "url": "https://astron1.recruitee.com/api/offers/"},
    {"key": "nioz", "name": "Royal Netherlands Institute for Sea Research (NIOZ)", "kind": "recruitee",
     "url": "https://workingat.nioz.nl/api/offers/"},
    {"key": "zuyd", "name": "Zuyd Hogeschool", "kind": "recruitee",
     "url": "https://werkenbijzuyd.nl/api/offers/"},
    {"key": "differ", "name": "DIFFER", "kind": "list",
     "url": "https://www.differ.nl/vacancies", "id": r"/vacancies/(\d+)", "body": "section.section-main"},
    {"key": "nikhef", "name": "Nikhef", "kind": "list",
     "url": "https://jobs.nikhef.nl/", "id": r"/jobs/.+-(\d+)/", "body": "article.job"},
    {"key": "sron", "name": "SRON", "kind": "list",
     "url": "https://werkenbijsron.nl/en/our-vacancies/", "id": r"/en/vacancies/([^/]+)/", "body": "main"},
    {"key": "wur", "name": "Wageningen University & Research", "kind": "list",
     "url": "https://www.wur.nl/en/jobs/phd-jobs", "id": r"/en/vacancy/([^/]+)/?",
     "count": r"Our PhD & EngD vacancies \((\d+)\)", "text_date": True},
    {"key": "pthu", "name": "Protestant Theological University", "kind": "list",
     "url": "https://www.pthu.nl/over-pthu/vacatures/", "id": r"/over-pthu/vacatures/([^/]+)/",
     "body": "main", "empty": r"momenteel (?:zijn er )?geen vacatures|op dit moment (?:zijn er )?geen vacatures"},
    {"key": "nyenrode", "name": "Nyenrode Business Universiteit", "kind": "list",
     "url": "https://nyenrode-business-universiteit.heeft-vacatures.eu/", "id": r"/vacature-(\d+)\.html",
     "card": ".job", "title": "h3", "date": ".job_closing_date", "body": "main"},
    {"key": "thehagueuas", "name": "De Haagse Hogeschool", "kind": "list",
     "url": "https://werkenbijdehaagse.nl/nl/vacatureoverzicht/",
     "id": r"/nl/vacatures/[^/]+-(\d+)/", "body": ".type-job .elementor-widget-theme-post-content", "date_scope": ".type-job", "text_date": True},
    {"key": "ihe", "name": "IHE Delft Institute for Water Education", "kind": "embedded",
     "url": "https://join.un-ihe.org/", "view": "Vacancy publications OutSite",
     "id": r"/vacancy-publication/([^/]+)/?", "body": "main", "text_date": True},
    {"key": "uvh", "name": "University of Humanistic Studies", "kind": "embedded",
     "url": "https://werkenbij.uvh.nl/vacaturebeschrijvingen-promovendus/overzicht",
     "view": "Vacaturebeschrijvingen Promovendus", "id": r"/vacaturebeschrijvingen-promovendus/([^/]+)/?",
     "body": "main", "doctoral_view": True},
    {"key": "tno", "name": "TNO", "kind": "list",
     "url": "https://www.tno.nl/en/careers/vacancies/", "page": "pager_page={}",
     "id": r"/en/careers/vacancies/(\d{4}/\d{2}/[^/]+)/", "body": "main"},
)

# Physician-researcher and combined training posts are often, but not always, PhD positions.
RESEARCH_POST = re.compile(r"\b(?:arts|anios|junior)\b.*\bonderzoeker\b|\baio(?:t(?:ho|o))?\b|\boio\b", re.I)
PHD_TRACK = re.compile(r"\bpromotie[- ]?(?:traject|onderzoek)\b|\bacademische promotie\b|\bpromoveren\b|\bph\.?d[- ]traject", re.I)
OPTIONAL = re.compile(r"\b(?:eventue\w+|mogelijk(?:heid|heden)?|optie\w*|kun je)\b", re.I)

MONTHS = {name: number for number, names in enumerate((
    "january januari jan", "february februari feb", "march maart mar mrt", "april apr", "may mei",
    "june juni jun", "july juli jul", "august augustus aug", "september sept sep",
    "october oktober oct okt", "november nov", "december dec"), 1) for name in names.split()}
_DATE = (r"(?P<iso>\d{4}-\d{2}-\d{2})|(?P<d>\d{1,2})(?:st|nd|rd|th)?[\s/.-]+(?:of\s+)?(?P<m>[a-z]+|\d{1,2})[,.]?[\s/.-]+(?P<y>\d{4})"
         r"|(?P<m2>[a-z]+)\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{4})")
# A labelled application deadline only: starting dates and interview dates must never match.
DEADLINE = re.compile(
    r"\b(?:(?:application |the )?deadline(?: for (?:this |the )?(?:applications?|applying|vacancy|submissions?))?(?: is| was)?(?: on)?"
    r"|can be sent by|apply up to and including|closing date(?: for applications)?(?: is)?|closes on|(?:please )?apply (?:by|before|until|no later than|not later than)"
    r"|applications? (?:received |submitted |should be submitted |must be submitted )?(?:until|by|before|no later than)|sluit(?:ingsdatum(?: is)?| op)|deadline voor sollicit\w+(?: is)?"
    r"|(?:solliciteer|reageer|solliciteren|reageren)(?: op deze vacature)?(?: kan)?(?: uiterlijk)?(?: voor| tot(?: en met| uiterlijk)?| uiterlijk| t/m)?)"
    r"\s*[:\-–]?\s*(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+|(?:maan|dins|woens|donder|vrij|zater|zon)dag\s+)?(?:" + _DATE + ")",
    re.I)


def is_doctoral(title):
    """Whether a title names a PhD position rather than a postdoc or PhD support staff."""
    if netherlands.is_non_phd_doctorate(title):
        return False
    if not netherlands.DOCTORAL.search(title) or re.search(
        r"\bph\.?d[\s-]+(?:office\w*|coordinator|programme (?:officer|manager|coordinator)|advis\w+|council|support)\b", title, re.I,
    ):
        return False
    return not netherlands.POSTDOC.search(title) or bool(re.search(
        r"ph\.?d\s+post-?\s?doc|ph\.?d\W*(?:\w+\W+)?(?:/|\bor\b|\band\b|\bof\b|\ben\b|&)\s*post-?\s?doc|post-?\s?doc\w*\s*(?:/|\bor\b|\band\b|\bof\b|\ben\b|&)\s*(?:a\s+)?ph\.?d", title, re.I))


def states_phd_track(text):
    """Whether an ad's text promises a PhD track rather than only mentioning one as an option."""
    return any(PHD_TRACK.search(sentence) and not OPTIONAL.search(sentence)
               for sentence in re.split(r"(?<=[.!?])\s+|\n{2,}", text))


def subject(title):
    """A title without the wording that differs between copies of one ad ("PhD position in", "1.0 FTE")."""
    words = re.sub(r"\(?\b\d+[.,]\d+\s*fte\b\)?|\(?\b[mfvx](?:\s*/\s*[mfvx]){1,3}\b\)?", " ", title, flags=re.I)
    words = re.sub(r"^(?:\W*\b(?:fully|funded|vacancy|phd|ph\.d\.?|doctoral|promovend(?:us|a)|positions?|positie|candidates?|kandidaat|"
                   r"students?|researcher|project|in|on|the|a|for|within)\b)+", " ", normalized(words))
    return normalized(words) or normalized(title)


def _matched_date(match):
    if match["iso"]:
        values = match["iso"].split("-")
    else:
        month = (match["m"] or match["m2"]).casefold()
        values = (match["y"] or match["y2"], MONTHS.get(month, month), match["d"] or match["d2"])
    try:
        return dt.date(*map(int, values)).isoformat()
    except ValueError:
        return None


def text_deadline(text):
    for match in DEADLINE.finditer(text):
        value = _matched_date(match)
        if value:
            return value
    return None


def plain_text(markup):
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup.select("script, style, noscript, nav, form, svg"):
        tag.decompose()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(
        line for line in (part.strip() for part in soup.get_text("\n").splitlines()) if line))


def posting(config, identifier, url, title, **fields):
    return {"job_id": f"{config.get('prefix', 'nl')}_{config['key']}_{identifier}",
            "source": config.get("source", SOURCE), "url": url,
            "title": " ".join(title.split()), "institution": config["name"], "location": "", **fields}


def read_dates(read, config):
    """Closing dates that a SuccessFactors result table shows but its feed omits."""
    dates = {}
    for page in range(MAX_PAGES):
        url = config["dates"].format(page * config["step"])
        soup = BeautifulSoup(read(url), "html.parser")
        found = {}
        for row in soup.select("tr.data-row"):
            anchor, cell = row.select_one("a[href*='/job/']"), row.select_one("td[headers~=hdrShifttype]")
            match = re.search(r"/(\d+)/?$", anchor["href"]) if anchor else None
            date = text_deadline("closing date " + cell.get_text(" ", strip=True)) if cell else None
            if match and date:
                found[match[1]] = date
        if not found.keys() - dates.keys():
            break
        dates.update(found)
        if len(soup.select("tr.data-row")) < config["step"]:
            break
    return dates


def feed_postings(read, config):
    host = urlsplit(config["url"]).hostname
    try:
        channel = ET.fromstring(read(config["url"])).find("channel")
    except ET.ParseError as err:
        raise ValueError(f"unrecognized job feed: {err}") from err
    if channel is None:
        raise ValueError("unrecognized job feed")
    space = "{http://base.google.com/ns/1.0}"
    result, listed = [], 0
    for item in channel.findall("item"):
        listed += 1
        url, identifier = item.findtext("link") or "", item.findtext(space + "id") or ""
        location = item.findtext(space + "location") or ""
        title = (item.findtext("title") or "").removesuffix(f"({location})").strip()
        if urlsplit(url).hostname != host or not identifier.isdigit():
            raise ValueError("invalid job feed item")
        if config.get("is_doctoral", is_doctoral)(title):
            # The feed double-escapes its markup. Its expiration_date is always 30 days ahead: a
            # channel expiry, not an application deadline.
            description = plain_text(html.unescape(item.findtext("description") or ""))
            if normalized(description) == normalized(title):
                description = ""
            result.append(posting(config, identifier, url, title, location=location.split(",")[0],
                                  description=description, deadline=config.get("text_deadline", text_deadline)(
                                      " ".join(description.split()))))
    failures = []
    if result and config.get("dates"):
        try:
            dates = read_dates(read, config)
            for job in result:
                job["deadline"] = dates.get(job["job_id"].rsplit("_", 1)[1]) or job["deadline"]
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: closing dates unavailable: {err}")
    return result, listed, failures


def list_links(read, config):
    """Vacancy links as {identifier: (url, listed title, categorized as PhD, closing date, card facts)} and how many are missing.

    Some boards reorder ads between page requests, so an ad repeats on one page while another is
    never shown. The number of rows then exceeds the number of ads: read the pages once more.
    """
    links, missing = read_pages(read, config)
    if missing:
        again, rows_missing = read_pages(read, config)
        if rows_missing is None:
            links.update(again)
            return links, None
        total = max(len(links) + missing, len(again) + rows_missing)
        links.update({key: value for key, value in again.items() if key not in links})
        missing = max(0, total - len(links))
    return links, missing


def embedded_vacancies(payload, config):
    """Read the named public recruitment table already embedded in the page."""
    source = payload.decode("utf-8-sig") if isinstance(payload, bytes) else payload
    decoder = json.JSONDecoder()
    for match in re.finditer(r'\{\s*"data"\s*:\s*\[', source):
        data, _ = decoder.raw_decode(source, match.start())
        meta = data.get("meta") or {}
        if meta.get("name") != config["view"]:
            continue
        if not (meta.get("state") or {}).get("firstPage") or not (meta.get("state") or {}).get("lastPage"):
            raise ValueError("the public vacancy table is paginated")
        return data["data"]
    raise ValueError("the public vacancy table was not found")


def read_pages(read, config):
    host = config.get("ad_host") or urlsplit(config["url"]).hostname
    pattern = re.compile(config["id"])
    links, rows, previous = {}, 0, None
    reached_limit = False
    for page in range(MAX_PAGES if config.get("page") else 1):
        url = config["url"]
        if config.get("page"):
            url += "?" + config["page"].format(page + config.get("first", 0))
        payload = read(url)
        found = {}
        if config["kind"] == "embedded":
            vacancies = embedded_vacancies(payload, config)
            if not vacancies:
                return {}, 0
            entries = []
            for item in vacancies:
                columns = item.get("columns") or {}
                title = (columns.get("KnWCITitl") or columns.get("U007") or columns.get("U001") or {}).get("value")
                if not isinstance(title, str) or not item.get("link"):
                    raise ValueError("vacancy table row has no title or link")
                entries.append((item["link"], title, None))
        elif config["kind"] == "sitemap":
            try:
                # Decode first: LUMC declares UTF-16 but sends UTF-8.
                root = ET.fromstring(payload.decode("utf-8-sig") if isinstance(payload, bytes) else payload)
            except ET.ParseError as err:
                raise ValueError(f"unrecognized sitemap: {err}") from err
            entries = [((loc.text or "").strip(), "", None) for loc in root.findall("{*}url/{*}loc")]
            entries += [((item.findtext("link") or "").strip(), item.findtext("title") or "", None)
                        for item in root.findall("channel/item")]
        else:
            soup = BeautifulSoup(payload, "html.parser")
            entries = [(a["href"], (a.select_one("h1, h2, h3, b, .title") or a).get_text(" ", strip=True), a)
                       for a in soup.select("a[href]")]
        for href, title, anchor in entries:
            target = urlsplit(urljoin(url, href))
            match = pattern.fullmatch(target.path)
            if target.scheme != "https" or target.hostname != host or not match:
                continue
            card = anchor.css.closest(config["card"]) if anchor is not None and config.get("card") else None
            if card and config.get("title"):
                label = card.select_one(config["title"])
                if label:
                    title = label.get_text(" ", strip=True)
            tagged = config.get("doctoral_view", False) or bool(
                card and config.get("phd") and re.search(config["phd"], str(card).split(">", 1)[0]))
            if card and config.get("phd_text"):
                tagged = tagged or bool(re.search(config["phd_text"], card.get_text(" ", strip=True)))
            cell = card.select_one(config["date"]) if card and config.get("date") else None
            closing = text_deadline("closing date " + cell.get_text(" ", strip=True)) if cell else None
            facts, label = {}, " ".join(card.get_text(" ", strip=True).split()) if card else ""
            if day := config.get("posted") and re.search(config["posted"], label):
                facts["_posted"] = "-".join(reversed(day.groups()))
            if place := config.get("place") and re.search(config["place"], label):
                facts["location"] = place[1]
            query = f"?{target.query}" if target.query else ""
            old = found.get(match[1])
            # Prefer the English copy when a sitemap lists one vacancy in two languages.
            if not old or (config["kind"] == "sitemap" and "/en/" in target.path):
                found[match[1]] = (f"https://{host}{target.path}{query}", title, tagged, closing, facts)
        if config.get("count"):
            expected = next(filter(None, (re.fullmatch(config["count"], h.get_text(" ", strip=True))
                                         for h in soup.select("h2"))), None)
            if not expected or int(expected[1]) != len(found):
                raise ValueError("the vacancy list did not contain its advertised number of jobs")
            if not found:
                return {}, 0
        if not found and config.get("empty") and re.search(config["empty"], soup.get_text(" ", strip=True), re.I):
            return {}, 0
        if config["kind"] == "embedded" and len(found) != len(vacancies):
            raise ValueError("unrecognized vacancy URL in the public table")
        if not found or found.keys() == previous:
            break  # Past the end, boards show either nothing or their last page again.
        rows, previous = rows + len(found), found.keys()
        links.update({key: value for key, value in found.items() if key not in links})
    else:
        reached_limit = bool(config.get("page"))
    if not links:
        raise ValueError("no vacancy links recognized")
    return links, None if reached_limit else rows - len(links)


def job_posting(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or "", strict=False)
        except ValueError:
            continue
        for item in data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else ():
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def read_ad(payload, config, url, listed_title="", today=None):
    soup = BeautifulSoup(payload, "html.parser")
    counted = None
    for element in soup.select(config["days_left"]) if config.get("days_left") else ():
        # The count includes the closing day. Drop it from the text, which would otherwise change daily.
        days = re.search(r"\b(\d+) dag", element.get_text(" "))
        if days and today and int(days[1]):
            counted = (dt.date.fromisoformat(today) + dt.timedelta(days=int(days[1]) - 1)).isoformat()
        element.decompose()
    data = job_posting(soup)
    heading = soup.h1.get_text(" ", strip=True) if soup.h1 else ""
    title = heading or html.unescape(str(data.get("title") or ""))
    canonical = soup.select_one("link[rel~=canonical][href]")
    same = canonical and unquote(urlsplit(urljoin(url, canonical["href"])).path).rstrip("/") == unquote(
        urlsplit(url).path).rstrip("/")
    if not title or not (same or (listed_title and normalized(title) == normalized(listed_title))):
        return None
    body = soup.select_one(config["body"]) if config.get("body") else None
    candidates = [plain_text(html.unescape(str(data.get("description") or "")))]
    if len(candidates[0]) < MIN_FULL_TEXT or config.get("body"):
        candidates.append(plain_text(str(body)) if body else "")
    description = max(candidates, key=len)
    valid = str(data.get("validThrough") or "")
    structured = valid if re.fullmatch(r"\d{4}-\d{2}-\d{2}", valid) else netherlands.local_date(valid)
    date_scope = soup.select_one(config["date_scope"]) if config.get("date_scope") else body
    shown = text_deadline(" ".join((date_scope or soup).get_text(" ").split()))
    posted = str(data.get("datePosted") or "")
    posted = posted if re.fullmatch(r"\d{4}-\d{2}-\d{2}", posted) else netherlands.local_date(posted)
    extra = {}
    if config.get("key") == "rijk":
        org = data.get("hiringOrganization")
        if not isinstance(org, dict) or not str(org.get("name") or "").strip():
            raise ValueError("Government ad lacks a hiring organisation")
        extra["_organisation_name"] = org["name"].strip()
        end = soup.select_one(".vacancy-publication-end")
        if end and re.match(r"Solliciteer voor ", end.get_text(strip=True), re.I):
            exclusive = text_deadline(end.get_text(strip=True))
            if exclusive:
                structured = (dt.date.fromisoformat(exclusive) - dt.timedelta(days=1)).isoformat()
    return {**extra, "title": title, "_posted": posted, "description": description if len(description) >= MIN_FULL_TEXT else "",
            "deadline": (shown or structured) if config.get("text_date") else (structured or shown or counted)}


def list_postings(read, config, known=(), today=None):
    is_phd, find_ad = config.get("is_doctoral", is_doctoral), config.get("read_ad", read_ad)
    research_post = config.get("possible", RESEARCH_POST)
    links, missing = list_links(read, config)
    result, failures, stale, consecutive = [], [], 0, 0
    if missing is None:
        failures.append(f"{config['key']}: the listing page limit was reached; coverage is incomplete")
    elif missing:
        failures.append(f"{config['key']}: the list changed order between pages; {missing} ads were not shown")
    for identifier, (url, listed_title, tagged, closing, facts) in links.items():
        path = unquote(urlsplit(url).path).rstrip("/")
        slug = re.sub(r"[-_/]+", " ", path)
        doctoral = tagged or is_phd(listed_title) or is_phd(slug)
        # AcademicTransfer also categorizes ads as PhD whose title does not say so.
        hinted = not doctoral and bool({normalized(listed_title), normalized(path.rsplit("/", 1)[-1])} & set(known))
        possible = not doctoral and bool(research_post.search(listed_title) or research_post.search(slug))
        if not (doctoral or hinted or possible):
            continue
        try:
            ad = find_ad(read(url), config, url, listed_title, today)
            consecutive = 0
        except HTTPError as err:
            if err.code in (404, 410):
                stale += 1  # Listings and sitemaps can briefly outlive an ad.
                continue
            failures.append(f"{config['key']}: {url}: {err}")
            ad, consecutive = None, consecutive + 1
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: {url}: {err}")
            ad, consecutive = None, consecutive + 1
        else:
            if not ad:
                failures.append(f"{config['key']}: ad could not be identified: {url}")
        if consecutive >= MAX_AD_FAILURES:
            failures.append(f"{config['key']}: stopped after repeated errors")
            break
        if ad and possible and config.get("states_track", states_phd_track)(ad["description"]):
            tagged, hinted = True, False
        if (ad and not netherlands.is_non_phd_doctorate(ad["title"])
                and (hinted or tagged or is_phd(ad["title"]) or is_phd(slug))):
            ad["deadline"] = ad["deadline"] or closing
            ad.update(facts)
            employer = {**config, "name": ad.pop("_organisation_name", config["name"])}
            result.append(posting(employer, identifier.replace("/", "-"), url, **ad, _hinted=hinted))
    return result, len(links), failures, stale


def recruitee_postings(read, config):
    data = json.loads(read(config["url"]))
    offers = data.get("offers") if isinstance(data, dict) else None
    if not isinstance(offers, list):
        raise ValueError("unrecognized Recruitee feed")
    result = []
    for offer in offers:
        if offer.get("status") == "published" and is_doctoral(str(offer.get("title") or "")):
            closing = str(offer.get("close_at") or "").replace(" UTC", "+00:00")
            result.append(posting(
                config, offer["id"], offer["careers_url"], offer["title"], deadline=netherlands.local_date(closing),
                description=plain_text(f"{offer.get('description') or ''}\n{offer.get('requirements') or ''}")))
    return result, len(offers)


def recheck(read, config, ad, today):
    """Check a tracked ad that its employer no longer lists; absence alone never closes it."""
    try:
        # A public page that only loads its text with JavaScript names the address of that text.
        address = config["ad_url"](ad["url"]) if config.get("ad_url") else ad["url"]
        found = config.get("read_ad", read_ad)(read(address), config, ad["url"], ad["title"], today)
    except HTTPError as err:
        return {"url": ad["url"], "result": {410: "removed", 404: "link_unavailable"}.get(err.code, "check_failed")}
    except (OSError, ValueError):
        return {"url": ad["url"], "result": "check_failed"}
    if not found:
        return {"url": ad["url"], "result": "not_verified"}
    return ad_check({"url": ad["url"], **found}, today)


def ad_check(ad, today):
    deadline = ad.get("deadline")
    result = "official_page_no_deadline" if not deadline else "deadline_passed" if deadline < today else "verified_open"
    return {"result": result, "url": ad["url"], "deadline": deadline, "description": ad.get("description") or ""}


def scan_employer(config, reader=None, known=(), tracked=(), today=None):
    """Return current ads, checks of tracked ads that disappeared, and a report."""

    reader = reader or PublicReader(min_interval=2)

    def read(url, **options):
        return reader(url, urlsplit(url).hostname, exact_path=True, **options)

    today = today or dt.datetime.now(netherlands.TIMEZONE).date().isoformat()
    failures, stale = [], 0
    try:
        if config.get("scan"):
            jobs, listed, failures = config["scan"](read, config, today)
        elif config["kind"] == "feed":
            jobs, listed, failures = feed_postings(read, config)
        elif config["kind"] == "recruitee":
            jobs, listed = recruitee_postings(read, config)
        else:
            jobs, listed, failures, stale = list_postings(read, config, known, today)
    except (OSError, ValueError) as err:
        return [], {}, {"key": config["key"], "outcome": "failed", "listed": 0, "phd": 0, "stale": 0,
                        "failures": [f"{config['key']}: {err}"]}
    except Exception as err:  # An error in the reader of one source must not lose the other sources of the country.
        return [], {}, {"key": config["key"], "outcome": "failed", "listed": 0, "phd": 0, "stale": 0,
                        "failures": [f"{config['key']}: {type(err).__name__}: {err}"]}
    current = {job["job_id"] for job in jobs}
    checks = {ad["job_id"]: recheck(read, config, ad, today) for ad in tracked
              if ad["job_id"].startswith(f"{config.get('prefix', 'nl')}_{config['key']}_") and ad["job_id"] not in current}
    return jobs, checks, {"key": config["key"], "outcome": "partial" if failures else "complete", "listed": listed,
                  "phd": len(jobs), "stale": stale, "failures": failures}


def discover(employers=EMPLOYERS, reader=None, known=(), tracked=(), today=None):
    """Read all employers in parallel; every host still gets sequential, rate-limited requests."""
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda config: scan_employer(config, reader, known, tracked, today), employers))
    checks = {}
    for _, found, _ in results:
        checks.update(found)
    return [job for jobs, _, _ in results for job in jobs], checks, [report for _, _, report in results]


def employer_deadline(stated, listed):
    """The date to store when AcademicTransfer gives a closing date as the following midnight."""
    if stated and listed and dt.date.fromisoformat(listed) - dt.date.fromisoformat(stated) == dt.timedelta(days=1):
        return stated
    return listed


def merge_copies(postings):
    """Fold ads an employer published twice with identical text, keeping the other links as aliases."""
    unique = {}
    for post in sorted(postings, key=lambda item: item["job_id"]):
        text = normalized(post.get("description") or "")
        first = unique.setdefault((post["institution"], subject(post["title"]), text or post["job_id"]), post)
        if first is not post:
            first.setdefault("_aliases", []).append((post["job_id"], post["url"]))
    return list(unique.values())


def match_postings(jobs, postings, linked=None):
    """Pair employer ads with AcademicTransfer ads: {employer id: AcademicTransfer id}.

    A pair needs the same employer plus a title that is unique on both sides, or the opening text
    that AcademicTransfer copied from the employer. Ambiguous ads are returned, never guessed.
    """
    linked = linked or {}
    current = {job["job_id"]: job for job in jobs}
    pairs = {post["job_id"]: linked[post["job_id"]] for post in postings if linked.get(post["job_id"]) in current}
    used = set(pairs.values())
    texts = {post["job_id"]: normalized(post.get("description") or "") for post in postings}
    openings = {}
    for key, job in current.items():
        opening = normalized(re.sub(r"\S*(?:…|\.\.\.)\s*$", "", job.get("excerpt") or job.get("description") or ""))
        openings[key] = opening[:160] if len(opening) >= 80 else None
    by_opening = {}
    for post in postings:
        hits = [key for key, opening in openings.items()
                if current[key]["institution"] == post["institution"]
                and opening and opening in texts[post["job_id"]]]
        by_opening[post["job_id"]] = hits
    opening_counts = {}
    for hits in by_opening.values():
        for key in hits:
            opening_counts[key] = opening_counts.get(key, 0) + 1
    titles = {}
    for side, records in (("at", jobs), ("employer", postings)):
        for record in records:
            titles.setdefault((record["institution"], subject(record["title"])), {}).setdefault(side, []).append(record["job_id"])
    # The government shortens titles. Require the same employer, closing day
    # and a unique long final phrase on both sides, never a shared introduction.
    def government_key(ad):
        words = normalized(ad["title"]).split()
        phrase = " ".join(words[-4:])
        if len(words) >= 4 and len(phrase) >= 26 and ad.get("deadline"):
            return ad["institution"], ad["deadline"], phrase

    government = {}
    public_ads = [post for post in postings if post["job_id"].startswith("nl_rijk_")]
    for side, records in (("at", jobs if public_ads else []), ("employer", public_ads)):
        for ad in records:
            identity = government_key(ad)
            if identity:
                government.setdefault(identity, {}).setdefault(side, []).append(ad["job_id"])
    ambiguous = []
    for post in postings:
        key = post["job_id"]
        if key in pairs:
            continue
        group = titles[(post["institution"], subject(post["title"]))]
        same_title = [k for k in group.get("at", ()) if k not in used]
        hits = [k for k in by_opening[key] if k not in used]
        both = [k for k in hits if k in same_title]
        choice = None
        if len(both) == 1:
            choice = both[0]
        elif len(same_title) == 1 and len(group["employer"]) == 1:
            choice = same_title[0]
        elif len(hits) == 1 and opening_counts[hits[0]] == 1:
            choice = hits[0]
        if choice:
            pairs[key] = choice
            used.add(choice)
        elif key.startswith("nl_rijk_"):
            same = government.get(government_key(post), {})
            candidates = same.get("at", [])
            if len(candidates) == 1 and len(same.get("employer", [])) == 1 and candidates[0] not in used:
                pairs[key] = candidates[0]
                used.add(candidates[0])
            elif same_title or hits or candidates:
                ambiguous.append(key)
        elif same_title or hits:
            ambiguous.append(key)
    return pairs, ambiguous


def match_references(checks, jobs, postings, pairs):
    """Pair ads by the employer's own vacancy number, which AcademicTransfer shows on the ad page."""
    found = {}
    for post in postings:
        if post["job_id"] in pairs:
            continue
        text = f" {normalized(post['job_id'])} {normalized(post.get('description') or '')} "
        hits = []
        for key, check in checks.items():
            code = normalized(check.get("reference") or "")
            if (key not in pairs.values() and key in jobs and jobs[key]["institution"] == post["institution"]
                    and len(code) >= 6 and re.search(r"\d", code) and f" {code} " in text):
                hits.append(key)
        if len(hits) == 1:
            found[post["job_id"]] = hits[0]
    return {key: hit for key, hit in found.items() if list(found.values()).count(hit) == 1}


# Screening hints come from the vacancy itself. Never use start_date from the
# search API as an employment date, or a mobility rule as the contract term.
_START = re.compile(
    r"\b(?:start(?:ing)? date|startdatum|ingangsdatum|aanvangsdatum|starting|starts?|starten)"
    r"(?: of this employment| for this position will be| (?:for|of) (?:this|the) (?:phd )?position| (?:van|voor) deze positie)?\s*[:(,–-]?\s*(?:(?:is|per|on|in|of|vanaf|op|from|which is ultimately) )?"
    r"(?:bij voorkeur |in )?(?:" + _DATE + r"|(?P<month>[a-z]+ 20\d\d)|(?P<flex>as soon as possible|zo spoedig mogelijk|"
    r"in overleg|flexible|in consultation|asap))\b", re.I)
_LENGTH = r"(?:one|two|three|four|five|een|één|twee|drie|vier|vijf|[1-6](?:[.,]5)?|12|18|24|30|36|42|48|60)[ -](?:years?|months?|jaar|maanden)"
_TOTAL = re.compile(r"\b(?:total of|totaal(?: van)?|totale duur van|full period of|duration of contract is) ("
                    + _LENGTH + r")\b|\b(" + _LENGTH + r") period of employment", re.I)
_TERM = re.compile(
    r"\b(?:(?:for |voor |of |van )?(?:a period of |a duration of |a duration up to |the duration of |"
    r"de duur van |een periode van |een duur van |a maximum of |maximaal )|for |voor |duration: |contract: |temporary position of )"
    r"(" + _LENGTH + r")\b|\b(" + _LENGTH + r") (?:fully funded |full.time )?(?:phd|project|contract|position|appointment|aanstelling)\b", re.I)
_INDUSTRY = re.compile(
    r"\b(?:industr(?:y|ial) partners?|industrial PhD|in collaboration with industry|industrial doctorate|"
    r"industriepartners?|bedrijfspartners?|samenwerking met (?:de industrie|het bedrijfsleven))\b", re.I)
_FOCUS = re.compile(
    r"\b(?:dit onderzoek richt zich op|job description|project description|your project|your research|what will you do|"
    r"functieomschrijving|wat ga je doen|het onderzoek|jouw onderzoek|about the project)\b\s*[:?]?", re.I)


def employment_start(text):
    for match in _START.finditer(text):
        if re.search(r"reviewed|interviews?|applications?|selection|sollicitaties?|salar(?:y|is)",
                     text[max(0, match.start()-48):match.start()].split(". ")[-1], re.I):
            continue
        if match["flex"]:
            return match["flex"]
        if match["month"]:
            month, year = match["month"].lower().split()
            if month in MONTHS:
                return f"{year}-{MONTHS[month]:02d}"
            continue
        date = _matched_date(match)
        if date:
            return date
    return None


def employment_duration(text):
    total = _TOTAL.search(text)
    if total:
        return total[1] or total[2]
    # Keep conditional extensions distinct from guaranteed employment.
    staged = re.search(
        r"(?:temporary position of |initially |first |initial )(?:one|1) year.{0,220}?"
        r"(?:renewal for another|extended for another|extension (?:of|for)) (?:three|3) years"
        r"|jaarcontract.{0,140}?verlengd met (?:3|drie) jaar", text, re.I)
    if staged:
        return "1 year + possible 3-year extension"
    for term in _TERM.finditer(text):
        lead = text[max(0, term.start()-42):term.start()].split(". ")[-1]
        if re.search(r"travel|secondment|internship|visit|mobility|abroad|previous|experience", lead, re.I):
            continue
        duration = term[1] or term[2]
        if re.search(r"up to|maximum of|maximaal", term[0], re.I):
            return "up to " + duration
        if re.search(r"initial(?:ly)?|first|eerst|temporary position of", lead + term[0], re.I):
            return "initial " + duration
        return contract_term(duration, text[term.end():])
    return None


def overview(job, postings, posted=None):
    """Keep the original workflow URL and expose the preferred reading link separately."""
    links = sorted(postings, key=lambda p: p["scraped_at"], reverse=True)
    employer = next((p for p in links if p["source"] == SOURCE), None)
    platform = next((p for p in links if p["source"] == netherlands.SOURCE), None)
    title = job["title"] or ""
    body = " ".join((job["description"] or "").split())
    text = title + " " + body
    start = employment_start(body)
    duration = employment_duration(text)
    signal = _INDUSTRY.search(text)
    focus = _FOCUS.search(body[:3200])
    summary = body[focus.end():].strip() if focus and len(body)-focus.end() > 90 else body
    summary = summary.removeprefix(title).strip(" :-|") or body
    topic = re.sub(r"^(?:(?:fully funded|ph\.?d\.?|doctoral|promovendus|promovenda|candidate|"
                   r"kandidaat|position|positie|student|project|researcher|in|on|for|within|op het gebied van)\b[ :–-]*)+", "", title, flags=re.I)
    if re.fullmatch(r"\(?[mfxv/]+\)?", topic, re.I):
        topic = title
    return {
        "country": "Netherlands", "topic": topic.strip(" :–-") or title,
        "posted": posted, "start": start, "duration": duration,
        "industry_signal": signal[0] if signal else None,
        "summary": (summary[:280] + ("…" if len(summary) > 280 else "")) or None,
        "employer_url": employer["url"] if employer else None,
        "employer_seen_at": employer["scraped_at"] if employer else None,
        "listing_url": platform["url"] if platform else None,
        "preferred_url": employer["url"] if employer else job["url"],
    }
