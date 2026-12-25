"""Doctoral programmes of countries that admit students by programme and year instead of by advertised post.

Every field is included. The official registers change once a year, so their rows are kept in
<region>-doctoral-programmes.tsv; `python doctoral_programmes.py REGION [FILE ...]` writes them again.
"""

import csv
import datetime
import functools
import html
import io
import json
import re
import sys
import time
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode, urljoin

from bs4 import BeautifulSoup

from european_employers import text_deadline
from german_universities import PublicReader, normalized

REGIONS = {"us": "United States", "ca": "Canada", "ae": "United Arab Emirates", "qa": "Qatar", "sa": "Saudi Arabia",
           "hk": "Hong Kong", "sg": "Singapore", "cn": "Mainland China", "tw": "Taiwan", "mo": "Macau", "au": "Australia"}
COLUMNS = ("region", "institution", "city", "field_code", "field", "degrees", "year", "deadline", "funding", "url", "source", "note")
FOLDER = Path(__file__).resolve().parent
BERKELEY = "https://grad.berkeley.edu/admissions/choosing-your-program/list/"
YALE = "https://gsas.yale.edu/programs-of-study"
DUKE = "https://gradschool.duke.edu/admissions/application-deadlines"
AUSTIN = "https://graduate.utexas.edu/degrees-programs"
WISCONSIN = "https://guide.wisc.edu/graduate/"
RUTGERS = "https://grad.rutgers.edu/academics/graduate-programs"
PURDUE = "https://www.purdue.edu/academics/ogsps/program-search/"
CASE = "https://case.edu/gradstudies/prospective-students/deadlines"
WATERLOO = "https://uwaterloo.ca/future-graduate-students/programs"
MCMASTER = "https://gs.mcmaster.ca/programs/"
CONCORDIA = "https://www.concordia.ca/academics/graduate.html"
CARLETON = "https://graduate.carleton.ca/programs/doctoral-programs/"
MEMORIAL = "https://www.mun.ca/become/graduate/apply-to-memorial/application-deadlines/"
UBC = "https://www.grad.ubc.ca/prospective-students/graduate-degree-programs"
KAUST = "https://www.kaust.edu.sa/en/study/applying-to-kaust"
HKU = "https://www.hku.hk/faculties/"
HKU_DATES = "https://gradsch.hku.hk/prospective_students/application/application_period"
CUHK = "https://www.gs.cuhk.edu.hk/admissions/admissions/application-deadline"
HKUST = "https://prog-crs.hkust.edu.hk/pgprog/"
POLYU = "https://www.polyu.edu.hk/study/pg/research-postgraduate"
HKBU = "https://gs.hkbu.edu.hk/admission/research-postgraduate-programmes"
LINGNAN = "https://www.ln.edu.hk/rpg/admission"
EDUHK = "https://gs.eduhk.hk/prospective/rpg/"
HKMU = "https://admissions.hkmu.edu.hk/rpg/"
NTU = "https://www.ntu.edu.sg/admissions/graduate/research-programmes"
NIE = "https://www.ntu.edu.sg/nie/admissions/graduate-education-admissions/graduate-programmes-application-exercise"
NUS_COMPUTING = "https://www.comp.nus.edu.sg/programmes/pg/{}/application/"
SMU_COMPUTING = "https://computing.smu.edu.sg/phd/online-application"
SUTD = "https://www.sutd.edu.sg/programme-listing/sutd-phd-programme/application/"
UM = "https://grs.um.edu.mo/index.php/prospective-students/doctoral-degrees-programmes/"
MUST = "https://www.must.edu.mo/en/sgs/admission/doctoral"
USJ = "https://www.usj.edu.mo/en/faculties/doctoral-school/"
CHSI = "https://yz.chsi.com.cn/bsmlcx/cx/"
STUDY_AUSTRALIA = "https://search.studyaustralia.gov.au/courses"
HBKU = "https://www.hbku.edu.qa/{}/admission-requirements"


def _row(region, institution, field, **facts):
    return {**dict.fromkeys(COLUMNS, ""), "region": region, "institution": institution, "field": field, **facts}


def _table(archive):
    """The data file of an IPEDS archive; a revised file replaces the first release."""
    files = zipfile.ZipFile(archive)
    name = max((name for name in files.namelist() if name.lower().endswith(".csv")), key=lambda name: "_rv" in name.lower())
    return csv.DictReader(io.StringIO(files.read(name).decode("utf-8-sig", "replace")))


def _soup(read, url):
    return BeautifulSoup(read(url), "html.parser")


def _words(tag):
    return " ".join(tag.get_text(" ", strip=True).replace("\u200b", "").split())


_DAY = r"(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b\.?,? ?\d{1,2}(?:st|nd|rd|th)?\b(?:, ?20\d\d)?"


def _season_date(text, today):
    """First day named in the text; without a year it belongs to the current admission season for an autumn start."""
    found = re.search(r"([A-Z][a-z]{2})[a-z]*\.?,? ?(\d{1,2})(?:[a-z]{2})?(?:, ?(20\d\d))?", found[0]) if (found := re.search(_DAY, text)) else None
    if not found:
        return ""
    month = datetime.datetime.strptime(found[1], "%b").month
    try:
        return datetime.date(int(found[3] or today.year - (today.month < 7) + (month < 9)), month, int(found[2])).isoformat()
    except ValueError:
        return ""


def _pages(read, links):
    """(name, address, page) of every programme; a page that is gone gives an empty one."""
    for url, name in links.items():
        try:
            yield name, url, _soup(read, url)
        except urllib.error.HTTPError as error:
            if error.code not in (404, 410):
                raise
            yield name, url, BeautifulSoup("", "html.parser")


def field_names(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return {row["CIPCode"].strip('="'): row["CIPTitle"].strip().rstrip(".") for row in csv.DictReader(handle)}


def us_programmes(institutions, completions, codes):
    """Fields in which each institution awarded research doctorates (IPEDS award level 17)."""
    names, schools = field_names(codes), {row["UNITID"]: row for row in _table(institutions)}
    year = re.search(r"C(20\d\d)", zipfile.ZipFile(completions).namelist()[0], re.I)[1]
    for row in _table(completions):
        code, awarded = row["CIPCODE"].strip(), int(row["CTOTALT"] or 0)
        if row["AWLEVEL"].strip() != "17" or row["MAJORNUM"].strip() != "1" or not awarded or not re.fullmatch(r"\d\d\.\d{4}", code) or code.startswith("99"):
            continue
        school = schools[row["UNITID"]]
        site = school["WEBADDR"].strip()
        yield _row("us", school["INSTNM"], names.get(code, code), city=f"{school['CITY']}, {school['STABBR']}", field_code=code, degrees=awarded, year=year,
                   url=site if site.startswith("http") else f"https://{site}", source="IPEDS")


def berkeley_programmes(read):
    for row in _soup(read, BERKELEY).select("tr.degrees--doctoral-phd"):
        name, closing = (_words(cell) for cell in row.select("td")[:2])
        yield _row("us", "University of California-Berkeley", name.removesuffix(" PhD"), city="Berkeley, CA", url=BERKELEY, source="UC Berkeley",
                   deadline=text_deadline(f"closing date {closing.rpartition(')')[2]}") or "")


def yale_programmes(read, today):
    for item in _soup(read, YALE).select("li.program-listing__item"):
        link, days = item.select_one("a.arrow-link"), " ".join(map(_words, item.select(".date")))
        if "Doctor of Philosophy" in _words(item):
            yield _row("us", "Yale University", _words(link), city="New Haven, CT", url=urljoin(YALE, link["href"]), source="Yale",
                       deadline=_season_date(days.partition("PhD - ")[2] or days, today))


def duke_programmes(read):
    for table in _soup(read, DUKE).select("table"):
        rows = [row.select("td") for row in table.select("tr")]
        if not rows or not re.search(r"Ph\.?D|Doctoral", _words(rows[0][0])):
            continue
        for name, closing in (cells[:2] for cells in rows[1:] if len(cells) >= 2):
            day = re.match(r"(\d\d)/(\d\d)/(20\d\d)", _words(closing))
            if day:  # A programme without a date does not admit students this year.
                yield _row("us", "Duke University", _words(name), city="Durham, NC", url=DUKE, source="Duke", deadline=f"{day[3]}-{day[1]}-{day[2]}")


def austin_programmes(read, today):
    for row in _soup(read, AUSTIN).select("tr"):
        cells = row.select("td")
        if len(cells) < 6 or "Ph.D." not in _words(cells[4]) or "not accepting" in _words(cells[5]):
            continue
        days, link = _words(cells[5]).partition("Spring:")[0], cells[0].a
        final = re.search(rf"({_DAY}) \(final", days)
        yield _row("us", "The University of Texas at Austin", re.sub(r"\s*\(\d+\)$", "", _words(cells[0])), city="Austin, TX", source="UT Austin",
                   url=urljoin(AUSTIN, link["href"]) if link else AUSTIN, deadline=_season_date(final[1] if final else days, today))


def wisconsin_programmes(read, today):
    links = {urljoin(WISCONSIN, link["href"]): _words(link.h3).removesuffix(", PhD")
             for link in _soup(read, WISCONSIN).select("li a[href]") if link.h3 and _words(link.h3).endswith(", PhD")}
    for name, url, page in _pages(read, links):
        day = next((_words(row) for row in page.select("tr") if _words(row).startswith("Fall Deadline")), "")
        yield _row("us", "University of Wisconsin-Madison", name, city="Madison, WI", url=url, source="UW-Madison", deadline=_season_date(day, today))


def rutgers_programmes(read, today):
    links = {}
    for number in range(20):
        found = {urljoin(RUTGERS, link["href"]): _words(link) for link in _soup(read, f"{RUTGERS}?page=%2C%2C{number}").select("a[href*='/academics/programs/']")
                 if _words(link)}
        if found.keys() <= links.keys():
            break
        links |= found
    for name, url, page in _pages(read, links):
        rows = [[_words(cell) for cell in row.select("td")] for row in page.select("tr")]
        if row := next((row for row in rows if len(row) > 2 and row[0].startswith("Ph.D")), None):
            yield _row("us", "Rutgers University-New Brunswick", name, city="New Brunswick, NJ", url=url, source="Rutgers", deadline=_season_date(row[2], today))


def purdue_programmes(read, today):
    links = {}
    for card in _soup(read, PURDUE).select("div.program-card"):
        link = card.find("a", string=re.compile("Admission Requirements"))
        kinds = card["data-category"].split()
        if link and "doctoral" in kinds and "west-lafayette" in kinds and "residential" in kinds:
            links[urljoin(PURDUE, link["href"])] = _words(card.h2)
    for name, url, page in _pages(read, links):
        rows = [[_words(cell) for cell in row.select("td, th")] for row in page.select("tr")]
        starts = [index for index, row in enumerate(rows) if "Fall" in row] or [len(rows)]
        fall = rows[starts[0]].index("Fall") if starts[0] < len(rows) else 0
        rows = [row for row in rows[starts[0] + 1:starts[1] if len(starts) > 1 else None] if len(row) > fall and re.search(_DAY, row[fall])]
        wanted = [row for word in ("International", "PhD", "Doctor") for row in rows if word in " ".join(row)] or rows[:len(rows) == 1]
        row = wanted[0] if wanted else None
        yield _row("us", "Purdue University-Main Campus", name, city="West Lafayette, IN", url=url, source="Purdue",
                   deadline=_season_date(row[fall], today) if row else "")


def case_programmes(read):
    """The last closing date for the PhD in autumn; an earlier priority date is not kept."""
    for row in _soup(read, CASE).select("tr"):
        cells = [_words(cell) for cell in row.select("td")]
        if len(cells) < 2 or "PhD" not in cells[0]:
            continue
        label, days = "", []
        for text, day in re.findall(r"(.*?)((?:[A-Z][a-z]+) ?\d{1,2}, 20\d\d)", cells[1]):
            label = text if re.search(r"\b(?:M[A-Z]+|PhD|CBM)\b", text) else label
            if not label or "PhD" in label:
                days.append(text_deadline(f"closing date {day}") or "")
        if days:
            yield _row("us", "Case Western Reserve University", cells[0].partition(" (")[0], city="Cleveland, OH", url=CASE, source="Case Western", deadline=max(days))


def waterloo_programmes(read, today):
    links = {}
    for link in _soup(read, WATERLOO).select("a[href]"):
        if name := re.fullmatch(r"(.+) - Doctor of Philosophy \(PhD\)", _words(link)):
            links[urljoin(WATERLOO, link["href"])] = name[1]
    for name, url, page in _pages(read, links):
        day = re.search(rf"({_DAY}) ?\(for admission in September", _words(page))
        yield _row("ca", "University of Waterloo", name, city="Ontario", url=url, source="Waterloo", deadline=_season_date(day[1], today) if day else "")


def mcmaster_programmes(read, today):
    links = {urljoin(MCMASTER, link["href"]).partition("#")[0]: "" for link in _soup(read, MCMASTER).select("a[href*='/program/']")}
    for _, url, page in _pages(read, links):
        for card in page.select("div.card"):
            name = re.fullmatch(r"(.+) \(Ph\.?D\.?\)", _words(card.h3)) if card.h3 else None
            if name:
                term = next((_words(term.find_next("dd")) for term in card.select("dt") if _words(term) == "Typical Deadline"), "")
                term = term.partition("September admission")[2] or term
                yield _row("ca", "McMaster University", name[1], city="Ontario", url=url, source="McMaster",
                           deadline=_season_date(term.partition("International")[2] or term, today))


def concordia_programmes(read, today):
    links = {}
    for link in _soup(read, CONCORDIA).select("a[href*='/academics/graduate/']"):
        if name := re.fullmatch(r"(.+) \(PhD\)", _words(link)):
            links[urljoin(CONCORDIA, link["href"])] = name[1]
    for name, url, page in _pages(read, links):
        fall = re.search(r"Application deadlines FALL (.*?)(?:WINTER|SUMMER|Priority)", _words(page))
        day = re.search(rf"({_DAY}) \(U\.S\. and international\)", fall[1]) if fall else None
        yield _row("ca", "Concordia University", name, city="Quebec", url=url, source="Concordia",
                   deadline=_season_date(day[1] if day else fall[1], today) if fall else "")


def carleton_programmes(read, today):
    links = {urljoin(CARLETON, link["href"]): _words(link) for link in _soup(read, CARLETON).select("a[href*='-doctoral-programs/']") if _words(link)}
    for name, url, page in _pages(read, links):
        day = re.search(rf"Application Deadline: (?:International: )?({_DAY})", _words(page))
        yield _row("ca", "Carleton University", name, city="Ontario", url=url, source="Carleton", deadline=_season_date(day[1], today) if day else "")


def memorial_programmes(read, today):
    """Rows for an autumn start only; dates for Canadians and paused programmes are left out."""
    seen = set()
    for row in _soup(read, MEMORIAL).select("tr"):
        cells = [_words(cell) for cell in row.select("td")]
        if len(cells) < 3 or "PhD" not in cells[0] or "Fall" not in cells[2] or re.search(r"\(Canadian|paused|numbered", " ".join(cells)):
            continue
        name = re.sub(r"\s*\((?:[^()]|\([^()]*\))*\)", "", cells[0]).partition("*")[0].strip()
        if name not in seen:
            seen.add(name)
            yield _row("ca", "Memorial University of Newfoundland", name, city="Newfoundland and Labrador", url=MEMORIAL, source="Memorial",
                       deadline=_season_date(cells[1], today))


def ca_programmes(table):
    """Fields in which each university awarded doctorates, from Statistics Canada table 37-10-0278 cut to the third cycle."""
    with open(table, encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["VALUE"] and float(row["VALUE"]) > 0]
    year = max(row["REF_DATE"] for row in rows)
    for row in rows:
        field = re.fullmatch(r"(.+) \[(\d\d\.\d\d)\]", row["Field of study"])
        place = row["GEO"].rpartition(", ")
        if (field and place[0] and row["REF_DATE"] == year and row["Credential type"].startswith("Degree")
                and row["Institution type"].startswith("Total") and "third cycle" in row["Program type"]):
            yield _row("ca", place[0], field[1], city=place[2], field_code=field[2], degrees=int(float(row["VALUE"])), year=year, source="Statistics Canada")


def ubc_programmes(read):
    """UBC names the closing date and the lowest funding of each programme."""
    found = {}
    for page in range(20):
        before = len(found)
        for link in BeautifulSoup(read(f"{UBC}?page={page}"), "html.parser").select("td a[href*='/graduate-degree-programs/']"):
            title = " ".join(link.get_text(" ", strip=True).split())
            found[urljoin(UBC, link["href"])] = title
        if len(found) == before:
            break
    for url, title in found.items():
        if name := re.fullmatch(r"Doctor of Philosophy in (.+) \(PhD\)", title):
            text = " ".join(BeautifulSoup(read(url), "html.parser").get_text(" ").split())
            closing = re.search(r"International Applicants Application Deadline (\d{1,2} \w+ 20\d\d)", text)
            funding = re.search(r"(\$[\d,]+) Minimum funding per year", text)
            yield _row("ca", "University of British Columbia", name[1], city="British Columbia", url=url, source="UBC",
                       deadline=text_deadline(f"closing date {closing[1]}") or "" if closing else "", funding=f"CAD {funding[1][1:]} per year" if funding else "")


def ae_programmes(page):
    """Active programmes that the Commission for Academic Accreditation lists as Doctor of Philosophy."""
    for row in BeautifulSoup(Path(page).read_bytes(), "html.parser").select("tr"):
        cells = [" ".join(cell.get_text(" ", strip=True).split()) for cell in row.select("td")]
        if len(cells) < 9 or cells[8] != "Active" or not re.search(r"doctor of philosophy|\bph\.?d", f"{cells[0]} {cells[4]}", re.I):
            continue
        field = re.sub(r"^(?:DOCTOR OF PHILOSOPHY|PH\.?D\.?)(?: DEGREE)?(?: IN)?\s*", "", cells[0], flags=re.I) or cells[7]
        yield _row("ae", cells[2].title(), field.capitalize(), city=cells[6], url=urljoin("https://www.caa.ae/", row.a["href"]), source="CAA")


def sa_programmes(read):
    """KAUST has one closing date for all programmes; other Saudi universities are not covered."""
    soup = BeautifulSoup(read(KAUST), "html.parser")
    closing = re.search(r"ADMISSION:\s*(\d{1,2} \w+ 20\d\d)", " ".join(soup.get_text(" ").split()), re.I)
    seen = {}
    for link in soup.select("a[href*='/study/division-programs#']"):
        seen.setdefault(urljoin(KAUST, link["href"]), re.sub(r"\s*\([^)]*\)$", "", " ".join(link.get_text(" ", strip=True).split())))
    for url, field in seen.items():
        yield _row("sa", "King Abdullah University of Science and Technology (KAUST)", field, city="Thuwal", url=url, source="KAUST",
                   deadline=text_deadline(f"closing date {closing[1]}") or "" if closing else "")


def qa_programmes(read):
    """Hamad Bin Khalifa University has one closing date for international applicants; Qatar University is not covered."""
    for college in ("cse", "chss", "chls", "cis"):
        soup = _soup(read, HBKU.format(college))
        closing = re.search(r"international graduate applicants (\d{1,2} \w+ 20\d\d)", _words(soup))
        found = {match[1] for text in soup.stripped_strings
                 if (match := re.match(r"PhD in ((?:[A-Z]\w+|and|of)(?: (?:[A-Z]\w+|and|of))*)", " ".join(text.split())))}
        for field in sorted(found):
            yield _row("qa", "Hamad Bin Khalifa University", field, city="Doha", url=HBKU.format(college), source="HBKU",
                       deadline=text_deadline(f"closing date {closing[1]}") or "" if closing else "")


_DMY = r"\d{1,2} [A-Z][a-z]+ 20\d\d"
_LATE = "main round until {}; later applications only if places remain"


def _date(text):
    """The date in a text that holds a day, a month and a year, or an empty string."""
    return text_deadline(f"closing date {text}") or ""


def _find(pattern, text):
    found = re.search(pattern, text)
    return found[1] if found else ""


def _rounds(text, main, late):
    """Closing date and note of a university with a main round and one for the places that remain."""
    first, last = _date(_find(main, text)), _date(_find(late, text))
    return {"deadline": last or first, "note": _LATE.format(first) if first and last else ""}


def hku_programmes(read):
    """HKU offers the PhD in every faculty and department, with the same rounds."""
    soup = _soup(read, HKU)
    names = dict.fromkeys(name for tag in soup.select("span.cmp-list-with-category__listing__name")
                          if re.match(r"(?:Department|School|Division|Academic Unit) of ", name := _words(tag)))
    names |= dict.fromkeys(f"Faculty: {link['href'].rstrip('/').rpartition('/')[2].replace('-', ' ')}" for link in soup.select("a.btn-cta[href*='/academics/faculties/']"))
    rounds = _rounds(_words(_soup(read, HKU_DATES)), rf"Main Round [^–]*– ({_DMY})", rf"Clearing Round [^–]*– ({_DMY})")
    for name in names:
        yield _row("hk", "The University of Hong Kong", re.sub(r"^(?:Department|Division) of ", "", name), city="Hong Kong", url=HKU_DATES, source="HKU", **rounds)


def cuhk_programmes(read):
    for heading in _soup(read, CUHK).select("h3"):
        if _words(heading) == "Research Programmes":
            for title in heading.parent.select("div.title-bg"):
                if name := _find(r"PhD in (.+)", _words(title)):
                    text = _words(title.find_next_sibling("div"))
                    facts = _rounds(text, rf"Main Round: ({_DMY})", rf"Clearing Round: ({_DMY})")
                    yield _row("hk", "The Chinese University of Hong Kong", name, city="Hong Kong", url=CUHK, source="CUHK", **{**facts, "deadline": facts["deadline"] or _date(text)})


def hkust_programmes(read, today):
    """Programmes for the coming autumn, with the date for full-time applicants from outside Hong Kong."""
    start = today.year + (today.month > 8)
    listing = _soup(read, f"{HKUST}print_result.php?degree[]=PHD&year={start}-{start % 100 + 1}")
    links = {urljoin(HKUST, link["href"]): _words(link.select_one(".program-name")) for link in listing.select("li.program a[href]")
             if "PhD" in _words(link.select_one(".program-degree"))}
    for name, url, page in _pages(read, links):
        autumn = _find(r"Fall Term Intake(.*?)(?:Spring Term Intake|$)", _words(page))
        yield _row("hk", "The Hong Kong University of Science and Technology", name, city="Hong Kong", url=url, source="HKUST",
                   deadline=_date(_find(r"Non-local Applicants.{0,20}?Full-time: (\d{1,2} \w+ 20\d\d)", autumn)))


def polyu_programmes(read):
    for card in _soup(read, POLYU).select("a.programme"):
        name, _, degrees = _words(card.select_one(".title")).rpartition(" - ")
        if "PhD" in degrees and "Sept" in _words(card.select_one(".programmes-code-and-entry-description")):
            yield _row("hk", "The Hong Kong Polytechnic University", name.removeprefix("Department of "), city="Hong Kong", url=urljoin(POLYU, card["href"]), source="PolyU",
                       deadline=_date(_find(r"Application Deadline: (\d{1,2} \w+ 20\d\d)", _words(card))))


def hkbu_programmes(read):
    names = {}
    for link in _soup(read, HKBU).select("a[href*='/programmes/doctor-of-philosophy']"):
        names[link["href"]] = names.get(link["href"], "") + link.get_text()
    text = _words(_soup(read, f"{HKBU}/application/admission-timeline"))
    rounds = _rounds(text, rf"1 ?st deadline: ({_DMY})", rf"2 ?nd deadline: ({_DMY})")
    for url, name in names.items():
        yield _row("hk", "Hong Kong Baptist University", " ".join(name.split()), city="Hong Kong", url=url, source="HKBU", **rounds)


def lingnan_programmes(read):
    text = _words(_soup(read, LINGNAN))
    rounds = _rounds(text, rf"Main Round .{{0,40}}? to ({_DMY})", rf"1 ?st Clearing Round .{{0,40}}? to ({_DMY})")
    pay = _find(r"Postgraduate Studentship with a monthly stipend of (HK\$[\d,]+)", text)
    for item in _soup(read, f"{LINGNAN}/list-of-programmes").find_all(["li", "p", "td"]):
        if (name := _find(r"^(?:MPhil/)?PhD in ([^#(]+)", _words(item))) and not item.find(["li", "p"]):
            yield _row("hk", "Lingnan University", name.strip(), city="Hong Kong", url=f"{LINGNAN}/list-of-programmes", source="Lingnan",
                       funding=f"{pay} per month" if pay else "", **rounds)


def eduhk_programmes(read):
    autumn = _find(r"Sep 20\d\d Intake(.{0,80})", _words(_soup(read, EDUHK)))
    yield _row("hk", "The Education University of Hong Kong", "All fields", city="Hong Kong", url=EDUHK, source="EdUHK",
               deadline=_date(_find(rf"({_DMY})", autumn)))


def hkmu_programmes(read):
    closing = _date(_find(rf"Full-time MPhil, PhD.{{0,60}}?Autumn Term Application period: [^-]*- ({_DMY})", _words(_soup(read, HKMU))))
    offers = _find(r"The Doctor of Philosophy is offered by(.*?)Master of Philosophy", _words(_soup(read, f"{HKMU}programmes/")))
    for name in re.findall(r"• ([^•/]+?)(?= •| /|$)", offers.strip()):
        yield _row("hk", "Hong Kong Metropolitan University", name, city="Hong Kong", url=f"{HKMU}programmes/", source="HKMU", deadline=closing)


def ntu_programmes(read, today):
    """NTU names its schools and their dates for August; the National Institute of Education has its own."""
    def day(text):
        return _season_date(re.sub(r"(\d{1,2}) ([A-Z][a-z]+)", r"\2 \1", text), today)

    tables = [[[_words(cell) for cell in row.select("td, th")] for row in table.select("tr")] for table in _soup(read, NTU).select("table") if not table.table]
    general, own, schools = "", {}, []
    for rows in tables:
        head = " ".join(rows[0]) if rows else ""
        if "Opening of Application Portal" in head:
            general = next(day(row[-1]) for row in rows if row[0].startswith("August"))
        elif "Application Deadline" in head:
            for row in rows[1:]:
                if row[0].startswith("January"):
                    break
                for name in re.split(r"(?<=\)) |(?<=LKCMedicine) ", row[-2]):
                    own[name.strip()] = day(row[-1])
        elif head.startswith("Schools:"):
            schools = [row[0] for row in rows[1:]]
    own = {name.replace("LKCMedicine", "Lee Kong Chian School of Medicine"): value for name, value in own.items()}
    for name in dict.fromkeys([*schools, *own]):
        yield _row("sg", "Nanyang Technological University", name, city="Singapore", url=NTU, source="NTU", deadline=own.get(name, general))
    text = _words(_soup(read, NIE))
    yield _row("sg", "Nanyang Technological University", "National Institute of Education (arts, education and sciences)", city="Singapore", url=NIE, source="NTU",
               deadline=_date(_find(rf"Doctor of Philosophy Programmes \d{{1,2}} \w+ to ({_DMY})", text)))


def nus_programmes(read, today):
    """Only the School of Computing can be read; the other sites of the university refuse automated reading."""
    for code, name in {"phdcs": "Computer Science", "phdis": "Information Systems"}.items():
        url = NUS_COMPUTING.format(code)
        day = re.search(r"August Intake: (\d{1,2}) ([A-Z][a-z]+)", _words(_soup(read, url)))
        yield _row("sg", "National University of Singapore", name, city="Singapore", url=url, source="NUS", deadline=_season_date(f"{day[2]} {day[1]}", today) if day else "")


def smu_programmes(read):
    """Only the School of Computing and Information Systems can be read."""
    closing = _date(_find(rf"\(August 20\d\d\) application is open from {_DMY} to ({_DMY})", _words(_soup(read, SMU_COMPUTING))))
    for name in ("Computer Science", "Information Systems"):
        yield _row("sg", "Singapore Management University", name, city="Singapore", url=SMU_COMPUTING, source="SMU", deadline=closing)


def sutd_programmes(read):
    closing = _date(_find(rf"September 20\d\d intake is open from {_DMY} to ({_DMY})", _words(_soup(read, SUTD))))
    yield _row("sg", "Singapore University of Technology and Design", "All fields", city="Singapore", url=SUTD, source="SUTD", deadline=closing)


def um_programmes(read):
    """The second batch is the last one for an autumn start; scholarships close earlier."""
    soup = _soup(read, UM)
    text = _words(soup)
    closing = _date(_find(rf"({_DMY}) \(2nd batch\)", text))
    grant = _date(_find(rf"Teaching Research Assistant PhD Programmes {_DMY} – ({_DMY})", text))
    links = {_words(link): link["href"] for link in soup.select("table a[href]")}
    names = dict.fromkeys(found for table in soup.select("table") for line in table.stripped_strings if (found := _find(r"^PhD in (.+)", " ".join(line.split()))))
    for name in names:
        yield _row("mo", "University of Macau", name, city="Macau", url=links.get(f"PhD in {name}", UM), source="UM", deadline=closing,
                   note=f"scholarship applications until {grant}" if grant else "")


def must_programmes(read):
    names = {_find(r"^Doctor of Philosophy (?:in|of) ([^\[#]+)", _words(row.find(["td", "th"]))).strip() for row in _soup(read, MUST).select("table tr") if row.find(["td", "th"])}
    for name in sorted(names - {""}):
        yield _row("mo", "Macau University of Science and Technology", name, city="Macau", url=MUST, source="MUST")


def usj_programmes(read):
    """The university names its doctorates after the field instead of calling them PhD."""
    closing = _date(_find(rf"Application Period: {_DMY} – ({_DMY})", _words(_soup(read, "https://www.usj.edu.mo/en/"))))
    names = _find(r"Doctoral Programmes The USJ(.*?)Faculty Members", _words(_soup(read, USJ)))
    for name in dict.fromkeys(re.findall(r"Doctor of ((?:(?!Faculty|School|Institute|Doctor)\S+ ?)+)", names)):
        yield _row("mo", "University of Saint Joseph", name.strip(), city="Macau", url=USJ, source="USJ", deadline=closing)


def _patient(read, url):
    """Read one of many pages; a dropped connection gets two more tries after a pause."""
    for pause in (20, 60, 0):
        try:
            return read(url)
        except urllib.error.HTTPError:
            raise
        except OSError:
            if not pause:
                raise
            time.sleep(pause)


def _chsi(read, page, **query):
    """Every entry of a list in the national catalogue, 20 to a page."""
    start = 0
    while start is not None:
        answer = json.loads(_patient(read, f"{CHSI}{page}?{urlencode({**query, 'start': start})}"))
        if not answer["flag"]:
            raise ValueError(f"{page}: {answer['msg']}")
        yield from answer["msg"]["list"]
        start = answer["msg"]["startOfNextPage"] if answer["msg"]["nextPageAvailable"] else None


def cn_programmes(read):
    """Majors of the national catalogue of doctoral admissions, once per institution; the catalogue has no closing dates."""
    year = re.search(r'curYear: "(20\d\d)"', _patient(read, f"{CHSI}dwIndex?{urlencode({'dwmc': '清华大学', 'xxfs': 1})}").decode())[1]
    schools = {}
    for word in ("大学", "院", "所", "中心", "党校", "公司"):
        schools |= {school["dwdm"]: school for school in _chsi(read, "listZsdw", dwmc=word, zymc="", dsxm="", xxfs=1, yjfxmc="", sfyjsy="false")}
    for code, school in schools.items():
        majors = {major["zydm"]: major["zymc"] for major in _chsi(read, "listYxsAndZyCollected", dwdm=code)}
        for major, name in majors.items():
            yield _row("cn", school["dwmc"], name, city=school["ssmc"], field_code=major, year=year, url=f"{CHSI}zymlIndex?dwdm={code}", source="CHSI")


def tw_programmes(table):
    """Departments with doctoral students in the latest year of the Ministry of Education's enrolment file."""
    with open(table, encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["等級別"].startswith("D") and int(row["總計"])]
    year, students = max(row["學年度"] for row in rows), {}
    for row in rows:
        if row["學年度"] == year:
            key = row["學校名稱"], row["科系代碼"], row["科系名稱"], row["縣市名稱"].partition(" ")[2]
            students[key] = students.get(key, 0) + int(row["總計"])
    for (school, code, name, city), number in students.items():
        yield _row("tw", school, name, city=city, field_code=code, year=int(year) + 1911, source="Taiwan MOE", note=f"{number} doctoral students")


def _philosophy_field(name):
    """The field in the name of a PhD course, such as "Law" in "Doctor of Philosophy (Law) Research"."""
    field = re.sub(r"^(?:Doctor of Philosophy|Ph\.?D)\b(?: \(PhD\))?(?: in\b| of\b)?[\s,:-]*", "", name)
    field = re.sub(r"^\(((?:[^()]|\([^()]*\))*)\)(?: Research$)?", lambda found: found[1].strip(), field)
    return re.sub(r"^and (?=(?:Master|Graduate) )", "combined with ", field) or "All fields"


def au_programmes(read):
    """Doctor of Philosophy courses in the course search of the Australian Government."""
    page, last = 1, 1
    while page <= last:
        found = re.search(r'data-page="([^"]*)"', _patient(read, f"{STUDY_AUSTRALIA}?level_of_study=postgraduate&page={page}").decode())
        courses = json.loads(html.unescape(found[1]))["props"]["courses"]
        last, page = -(-courses["meta"]["total"] // 10), page + 1
        for course in courses["data"]:
            name = " ".join(course["name"].split())
            if not re.search(r"Doctor of Philosophy|\bPh\.?D\b", name) or not course["qualification"]["name"].startswith("Doctor"):
                continue
            places = [site for site in course["sites"] if site["state_name_full"]]
            yield _row("au", course["organisation"]["name"], _philosophy_field(name), city=places[0]["state_name_full"] if places else "", source="Study Australia",
                       url=f"https://search.studyaustralia.gov.au/course/{course['slug']}/{course['id']}")


@functools.cache
def load(region):
    with open(FOLDER / f"{region}-doctoral-programmes.tsv", encoding="utf-8", newline="") as handle:
        return tuple({**dict.fromkeys(COLUMNS, ""), **row} for row in csv.DictReader(handle, delimiter="\t"))


@functools.cache
def manual_checks(region):
    """Where to look up closing dates by hand: {institution: (reason, address)}."""
    with open(FOLDER / "programme-manual-checks.tsv", encoding="utf-8", newline="") as handle:
        return {row["institution"]: (row["reason"], row["url"]) for row in csv.DictReader(handle, delimiter="\t") if row["region"] == region}


def _key(text):
    """Text to compare; Chinese names keep their characters."""
    return normalized(text) if text.isascii() else f"{normalized(text)} {text.casefold()}"


def search(region, words="", institution="", open_on=None):
    """Programmes whose field holds every word, largest first; open_on keeps those with a later closing date."""
    wanted, school = ([normalized(word) or word for word in text.split()] for text in (words, institution))
    rows = [row for row in load(region) if all(word in _key(row["field"]) for word in wanted) and all(word in _key(row["institution"]) for word in school)
            and (not open_on or row["deadline"] >= open_on)]
    return sorted(rows, key=lambda row: (row["deadline"] or "9999", -int(row["degrees"] or 0), row["institution"], row["field"]))


def write(region, rows):
    rows = sorted(rows, key=lambda row: (row["institution"], row["field_code"], row["field"], row["url"]))
    if not rows:
        raise ValueError(f"no programmes for {region}")
    with open(FOLDER / f"{region}-doctoral-programmes.tsv", "w", encoding="utf-8", newline="") as handle:
        table = csv.DictWriter(handle, COLUMNS, delimiter="\t", lineterminator="\n")
        table.writeheader()
        table.writerows(rows)
    return len(rows), len({row["institution"] for row in rows})


def _university(region, source, rows):
    """Rows of one university; what its site did not deliver this time stays as it was in the last list."""
    found, problem = [], ""
    try:
        found.extend(rows)
        problem = "" if found else "no programmes found"
    except (OSError, ValueError) as error:
        problem = str(error)
    if not problem:
        return found, ""
    read = {(row["url"], row["field"]) for row in found}
    known = load(region) if (FOLDER / f"{region}-doctoral-programmes.tsv").exists() else ()
    kept = [row for row in known if row["source"] == source and (row["url"], row["field"]) not in read]
    return found + kept, f"{source}: {problem}; {len(found)} rows read, {len(kept)} earlier rows kept"


def main(region, *files):
    today = datetime.date.today()
    read = functools.partial(PublicReader, min_interval=1)
    registers = {"us": us_programmes, "ca": ca_programmes, "ae": ae_programmes, "tw": tw_programmes}
    universities = {
        "us": {"UC Berkeley": berkeley_programmes(read()), "Yale": yale_programmes(read(), today), "Duke": duke_programmes(read()),
               "UT Austin": austin_programmes(read(), today), "UW-Madison": wisconsin_programmes(read(), today),
               "Rutgers": rutgers_programmes(read(), today), "Purdue": purdue_programmes(PublicReader(min_interval=3), today), "Case Western": case_programmes(read())},
        "ca": {"UBC": ubc_programmes(read()), "Waterloo": waterloo_programmes(read(), today), "McMaster": mcmaster_programmes(read(), today),
               "Concordia": concordia_programmes(read(), today), "Carleton": carleton_programmes(read(), today), "Memorial": memorial_programmes(read(), today)},
        "qa": {"HBKU": qa_programmes(read())}, "sa": {"KAUST": sa_programmes(read())},
        "cn": {"CHSI": cn_programmes(read())}, "au": {"Study Australia": au_programmes(read())},
        "hk": {"HKU": hku_programmes(read()), "CUHK": cuhk_programmes(read()), "HKUST": hkust_programmes(read(), today), "PolyU": polyu_programmes(read()),
               "HKBU": hkbu_programmes(read()), "Lingnan": lingnan_programmes(read()), "EdUHK": eduhk_programmes(read()), "HKMU": hkmu_programmes(read())},
        "sg": {"NTU": ntu_programmes(read(), today), "NUS": nus_programmes(read(), today), "SMU": smu_programmes(read()), "SUTD": sutd_programmes(read())},
        "mo": {"UM": um_programmes(read()), "MUST": must_programmes(read()), "USJ": usj_programmes(read())}}.get(region, {})
    rows = list(registers[region](*files)) if region in registers else []
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda item: _university(region, *item), universities.items()))
    problems = [problem for _, problem in results if problem]
    print("%d programmes at %d institutions" % write(region, rows + [row for found, _ in results for row in found]))
    print(*problems, sep="\n", end="\n" if problems else "")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
