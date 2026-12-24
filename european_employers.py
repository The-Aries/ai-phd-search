"""Shared reader for countries whose PhD vacancies are read from employers' own public sites.

It holds the wording of doctoral titles, closing dates and contract terms in the languages these
employers use. The page reader itself is shared with the Dutch employers.
"""

import datetime as dt
import html
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import unquote, urljoin, urlsplit

from bs4 import BeautifulSoup

import dutch_employers
import german_universities
import netherlands
from dutch_employers import plain_text
from german_universities import PublicReader, normalized

MIN_TEXT = 300

# ---------------------------------------------------------------- doctoral titles

_POSTDOC = re.compile(r"\bpost[-\s]?(?:doc|doktor|dott)[\w·:*()-]*", re.I)
_LOCAL = re.compile(
    r"\b(?:\w*doktorand|doktorier|doktorats?(?:stelle|assist)?|promotionsstelle|dissertation|pr(?:ae?|ä|e)[- ]?doc|predoctoral"
    r"|doctorant|doctorat|dottorand|dottorato|assistant[\w·.()-]*\s+dipl[oô]m"
    r"|\w*stipendiat(?!\w*post)|doktorgrad|forskarstuderande|väitöskirjatutkij\w*|tohtorikoulutettav\w*|doctoraat(?:s[bo]\w+)?|doctorand(?:us|a|o|i|e)?|doctorado|doutora(?:mento|nd[oa]|l)|(?<!master )(?<!mémoire )th[eè]se(?! de master)|doktors(?:nem|verkefn|n[aá]m)|doav[vt]+[ie]r?gr[aá]da)", re.I)
_SUPPORT = re.compile(
    r"\bph\.?d[\s-]+(?:office\w*|coordinator|program\w* (?:officer|manager|coordinator|operations|assistant)|advis\w+|council|support)\b"
    r"|\bprofess(?:or|eur)|\b(?:mit|med|with) (?:doktorat|doktorgrad|ph\.?d)|\bph\.?d[- ]holder|\bdoktorand(?:ombud|handled)|\bph\.?d[\s-]+ombud|\bp[oô]le doctorant|\b(?:koordinat|leiter|leitung|manager)\w*\b.*\b(?:doktorat|doctoral (?:school|program))", re.I)
# Assistant posts are often PhD positions, but only the text says so.
POSSIBLE = re.compile(r"\bresearch and teaching associate|\bassisten[tz](?!\w*[aä]rzt)|\bassistant|\bwissenschaftliche\W?r? mitarbeit|\bcollaborat\w+[\w·-]* scientifique", re.I)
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
    """Whether a title offers a PhD position in any of the languages these employers use."""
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
    "january januar januari janúar janvier gennaio jan jänner tammikuuta tammikuu enero janeiro",
    "february februar februari febrúar février fevrier febbraio feb helmikuuta helmikuu febrero fevereiro",
    "march märz mars marzo mar mrz maaliskuuta maaliskuu maart marts março marco",
    "april avril apríl aprile apr huhtikuuta huhtikuu abril abr",
    "may mai maj maí maggio toukokuuta toukokuu mayo maio mei",
    "june juni júní juin giugno jun kesäkuuta kesäkuu junio junho",
    "july juli júlí juillet luglio jul heinäkuuta heinäkuu julio julho",
    "august août augusti ágúst aout agosto aug elokuuta elokuu augustus",
    "september septembre settembre sept sep syyskuuta syyskuu septiembre setembro",
    "october oktober október octobre ottobre oct okt lokakuuta lokakuu octubre outubro",
    "november novembre nóvember nov marraskuuta marraskuu noviembre novembro",
    "december dezember desember décembre decembre dicembre dec dez joulukuuta joulukuu diciembre dezembro",
), 1) for name in names.split()}
_NAMES = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE = re.compile(
    rf"(?P<iso>20\d\d-\d\d-\d\d)|\b(?P<slash>\d{{1,2}}/\d{{1,2}}/20\d\d)|\b(?P<d>\d{{1,2}})(?:st|nd|rd|th|er)?[.\s]*(?:(?:of|de)\s+)?(?P<m>{_NAMES}|(?<=\.)\d{{1,2}})\b[.,]?\s*(?:del?\s+)?(?P<y>20\d\d)"
    rf"|\b(?P<m2>{_NAMES})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>20\d\d)", re.I)
# The words directly before the date and the wider sentence must both speak of applying.
_UNTIL = re.compile(
    r"(?:\bby|\buntil|\bbefore|\btill|\bthan|\bbis|\bzum|\bam|\bjusqu['’]au|\bavant le|\btard le|\bau|\bentro(?: il)?|\binnen|\bsenast(?: den)?|\bsenest(?: den)?|\bviimeistään|\buiterlijk(?: op)?|\btot(?: en met)?|\bhasta(?: el)?|\bantes del?|\baté(?: ao?)?(?: dia)?|\bpäättyy|\btil og med"
    r"|(?:\bdeadline|closing date|frist|schluss|\bd[ée]lai|\bscadenza|\bfrestur|\bfecha l[ií]mite|\bplazo|\bprazo|\bdate limite|\bhakuaika|\bscade)[^.:;]{0,30}|\bis|\bends?|\bon|\bdate|\bpostulation|\bcandidature|\bscadenza)"
    r"(?:\s+(?:the|le|il|der|den|spätestens|and including))?\s*[:–-]?\s*(?:\w+day,?\s+|\w+tag,?\s+(?:den\s+)?|(?:lun|mar|mercre|jeu|vendre|same)di\s+|dimanche\s+)?$", re.I)
_APPLY = re.compile(r"appl(?:y|ic)|submi|online|e-?mail|@|\bsend|deadline|closing|bewerb|candidat|postul|dossier|d[ée]lai|scadenza|unterlagen|einreich|søk|ansök|umsókn|\bsenden|\brichten|lebenslauf|ansøg|\bhaku|\bhake|sollicit|solicit|limite|límite|prazo|plazo|bando", re.I)
# Words near the date that make it another date. EPFL also names the intake dates of its doctoral schools.
_OTHER = re.compile(r"befrist|fixed.term|contract|start|begin|eintritt|antritt|entrée|interview|gespräch|review|"
                    r"limited|employment|funded|next deadline|publi(?:cation|shed|cación|cação)|posted|ouverture", re.I)
_CLOSING = re.compile(r"deadline|bewerbungs|closing|d[ée]lai|scadenza|date limite|fecha l[ií]mite|prazo|plazo", re.I)


def _iso(match):
    if match["iso"]:
        values = match["iso"].split("-")
    elif match["slash"]:
        values = match["slash"].split("/")[::-1]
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


WORDING = {"is_doctoral": is_doctoral, "text_deadline": text_deadline, "read_ad": read_ad, "possible": POSSIBLE,
           "states_track": states_track}


def configured(region, source, employers):
    """Complete the short employer entries of one country."""
    return tuple({**WORDING, "prefix": region, "source": source, "city": "", **employer} for employer in employers)


def discover(employers, reader=None, tracked=(), today=None):
    """Read hosts in parallel; employers that share a recruiting host take turns."""
    hosts = {}
    for config in employers:
        hosts.setdefault(urlsplit(config["url"]).hostname, []).append(config)

    def scan(group):
        read = reader or PublicReader(min_interval=min(config.get("interval", 2) for config in group))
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
    r"\b((?:(?:up to|max\.?|maximal|maximum) )?(?:\d(?:[.,]5)?|\d\d|one|two|three|four|five|drei|vier|trois|quatre|tre|fire|fyra|þriggja|fjögurra)(?:\s*[-–]\s*\d)?"
    r"[ -]?(?:years?|jahren?|ans|anni|år|ára|months|monate|mois|mesi))\b(?! (?:of )?(?:\w+ )?(?:experience|old|erfahrung))", re.I)
_NOT_TERM = re.compile(r"\bafter\s*$|au moins\s*$|level of experience|secondment|\bstays?\b|more than|exceed|preceding|immediately before|until the msc", re.I)
_TERM_CONTEXT = re.compile(r"fixed.term|temporary|contract|duration|befrist|position|funded|funding|dur[ée]e|doctora|dokt|ph\.?d|employment|anställning|stilling|styrkt|periode", re.I)


_STATED_START = re.compile(
    r"\b(?:start(?:ing)? date|stellenantritt|eintritt|entry into service|date d'entrée en fonction|entrée en fonction|entrata in servizio|tiltredelse|oppstart(?:sdato)?|startdato|tillträde|startdatum)"
    r"\s*:?\s*(?:is |per |ab |from |starting by |dès le |er |fra |från |den |i |senest )*[:\s]*([^\n]{3,60})", re.I)


def _start_value(text):
    """The phrase that names the start, without the sentence that follows it."""
    value = re.split(r"(?<!\d)\.\s+(?=[A-ZÄÖÜ])|[;(\xa0]|,\s*befristet|, ending", text)[0].strip(" .,:-")
    # Keep "1. Februar 2099 oder nach Vereinbarung", but not a new clause after the date.
    day = _DATE.search(value) or re.search(rf"\b(?:{_NAMES}|spring|summer|autumn|fall|q[1-4](?: of)?)\s+20\d\d", value, re.I)
    soon = re.search(r"as soon as possible|snarest mulig|sofort|flexible", value, re.I)
    if day and not (soon and soon.start() < day.start()) and not re.match(r"\s*(?:oder|or|ou|o|eller)\b", value[day.end():]):
        value = day[0]
    known = re.search(rf"20\d\d|\b(?:{_NAMES})\b|possible|sofort|immediate|flexible|vereinbarung|agree|arrange|convenir|accordo|concordare|snarest|avtale|överens|omgående",
                      value, re.I)
    value = re.sub(r"^(?:är|sker|er|den|of|by)\s+(?:den\s+)?", "", value, flags=re.I)
    return value if known and re.match(r"\w{2}|\d", value) else None


def _is_term(text, term, start):
    """Whether a period is the length of the job and not of a stay abroad, a degree or the history of an institute."""
    if re.match(r"(?:[7-9]|\d\d)\D*(?:year|jahr|ans?\b|år|ár)", term, re.I):
        return False
    return start < 0 or not (_NOT_TERM.search(text[max(0, start - 70):start]) or re.match(r"\W*(?:master|msc|of the full)", text[start + len(term):], re.I))


def overview(job, posted=None, *, country):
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
    # A date years before the deadline tells the history of the institute.
    if start and re.match(r"20\d\d-", start) and "deadline" in job.keys() and job["deadline"] and int(start[:4]) < int(job["deadline"][:4]) - 1:
        start = None
    duration = next((term for term in (info["duration"], dutch_employers.employment_duration(text)) if term and _is_term(text, term, text.find(term))), None)
    if not duration:
        duration = next((term[1] for term in _TERM.finditer(text) if _is_term(text, term[1], term.start())
                         and _TERM_CONTEXT.search(text[max(0, term.start() - 70):term.end() + 25])), None)
    if duration and re.search(r"initial (?:period|term|contract|duration) of(?: up to)?\s*$", text[:max(0, text.find(duration))][-40:], re.I):
        duration = f"initial {duration}"
    topic = re.sub(r"^(?:\W*\b(?:fully|funded|open|two|three|several|\d+|ph\.?d|doctoral|doktorand\w*|doktorierend\w*|in|positions?|students?|"
                   r"candidates?|researchers?|stelle|on|the|field|of|for|at|für|im|am|a|and|or|assistant|research)\b[:.)*/]*)+\W*", "",
                   job["title"] or "", flags=re.I)
    return {**info, "country": country, "topic": topic if len(topic) > 6 else job["title"],
            "start": start, "duration": duration, "listing_url": job["url"]}
