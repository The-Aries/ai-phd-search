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
import zipfile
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
    return " ".join(tag.get_text(" ", strip=True).split())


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
    """Yale names day and month only; the year follows from the admission season, which starts in autumn."""
    autumn = today.year - (today.month < 7)
    for item in _soup(read, YALE).select("li.program-listing__item"):
        link, day = item.select_one("a.arrow-link"), " ".join(map(_words, item.select(".date")))
        if "Doctor of Philosophy" not in _words(item):
            continue
        month = re.search(r"(?:PhD - |^)([A-Z][a-z]+ \d{1,2})", day)
        year = autumn + (not re.match(r"Sep|Oct|Nov|Dec", month[1])) if month else ""
        yield _row("us", "Yale University", _words(link), city="New Haven, CT", url=urljoin(YALE, link["href"]), source="Yale",
                   deadline=text_deadline(f"closing date {month[1]}, {year}") or "" if month else "")


def duke_programmes(read):
    for table in _soup(read, DUKE).select("table"):
        rows = [row.select("td") for row in table.select("tr")]
        if not rows or not re.search(r"Ph\.?D|Doctoral", _words(rows[0][0])):
            continue
        for name, closing in (cells[:2] for cells in rows[1:] if len(cells) >= 2):
            day = re.match(r"(\d\d)/(\d\d)/(20\d\d)", _words(closing))
            if day:  # A programme without a date does not admit students this year.
                yield _row("us", "Duke University", _words(name), city="Durham, NC", url=DUKE, source="Duke", deadline=f"{day[3]}-{day[1]}-{day[2]}")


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


def main(region, *files):
    read = PublicReader(min_interval=1)
    builders = {"us": lambda: [*us_programmes(*files), *berkeley_programmes(read), *yale_programmes(read, datetime.date.today()), *duke_programmes(read)], "ca": lambda: [*ca_programmes(*files), *ubc_programmes(read)],
                "ae": lambda: ae_programmes(*files), "qa": lambda: qa_programmes(read), "sa": lambda: sa_programmes(read)}
    print("%d programmes at %d institutions" % write(region, list(builders[region]())))


if __name__ == "__main__":
    main(*sys.argv[1:])
