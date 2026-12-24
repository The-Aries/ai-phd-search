"""Doctoral programmes of countries that admit students by programme and year instead of by advertised post.

Every field is included. The official registers change once a year, so their rows are kept in
<region>-doctoral-programmes.tsv; `python doctoral_programmes.py REGION [FILE ...]` writes them again.
"""

import csv
import datetime
import functools
import io
import re
import sys
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from european_employers import text_deadline
from german_universities import PublicReader, normalized

REGIONS = {"us": "United States", "ca": "Canada", "ae": "United Arab Emirates", "qa": "Qatar", "sa": "Saudi Arabia"}
COLUMNS = ("region", "institution", "city", "field_code", "field", "degrees", "year", "deadline", "funding", "url", "source")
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


@functools.cache
def load(region):
    with open(FOLDER / f"{region}-doctoral-programmes.tsv", encoding="utf-8", newline="") as handle:
        return tuple(csv.DictReader(handle, delimiter="\t"))


@functools.cache
def manual_checks(region):
    """Where to look up closing dates by hand: {institution: (reason, address)}."""
    with open(FOLDER / "programme-manual-checks.tsv", encoding="utf-8", newline="") as handle:
        return {row["institution"]: (row["reason"], row["url"]) for row in csv.DictReader(handle, delimiter="\t") if row["region"] == region}


def search(region, words="", institution="", open_on=None):
    """Programmes whose field holds every word, largest first; open_on keeps those with a later closing date."""
    wanted, school = normalized(words).split(), normalized(institution)
    rows = [row for row in load(region) if all(word in normalized(row["field"]) for word in wanted) and school in normalized(row["institution"])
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
    registers = {"us": us_programmes, "ca": ca_programmes, "ae": ae_programmes}
    universities = {
        "us": {"UC Berkeley": berkeley_programmes(read()), "Yale": yale_programmes(read(), today), "Duke": duke_programmes(read()),
               "UT Austin": austin_programmes(read(), today), "UW-Madison": wisconsin_programmes(read(), today),
               "Rutgers": rutgers_programmes(read(), today), "Purdue": purdue_programmes(PublicReader(min_interval=3), today), "Case Western": case_programmes(read())},
        "ca": {"UBC": ubc_programmes(read()), "Waterloo": waterloo_programmes(read(), today), "McMaster": mcmaster_programmes(read(), today),
               "Concordia": concordia_programmes(read(), today), "Carleton": carleton_programmes(read(), today), "Memorial": memorial_programmes(read(), today)},
        "qa": {"HBKU": qa_programmes(read())}, "sa": {"KAUST": sa_programmes(read())}}.get(region, {})
    rows = list(registers[region](*files)) if region in registers else []
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda item: _university(region, *item), universities.items()))
    problems = [problem for _, problem in results if problem]
    print("%d programmes at %d institutions" % write(region, rows + [row for found, _ in results for row in found]))
    print(*problems, sep="\n", end="\n" if problems else "")
    return bool(problems)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
