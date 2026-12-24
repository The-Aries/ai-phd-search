"""PhD vacancies in Finland from the universities' own career sites and VTT."""

import functools
import re
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import dutch_employers
import european_employers
from european_employers import configured
from german_universities import calendar_date
from recruiting_boards import laura, read_all, read_talentadore, section, talentadore_ads, talentadore_links
from swedish_employers import varbi

SOURCE = "finnish_employer"
TIMEZONE = ZoneInfo("Europe/Helsinki")


def aalto_ads(read, config, today):
    """Aalto's list names the category, posting date and closing date of each ad."""
    rows, failures = {}, []
    for page in range(dutch_employers.MAX_PAGES):
        soup, before = BeautifulSoup(read(f"{config['url']}?page={page}"), "html.parser"), len(rows)
        for link in soup.select("a[href*='/open-positions/']"):
            card = link
            while card.parent and "Closes on" not in card.get_text(" "):
                card = card.parent
            facts = " ".join(card.get_text(" ", strip=True).split())
            closing, posted = (re.search(label + r":\s*(\d{1,2}\.\d{1,2}\.\d{4})", facts) for label in ("Closes on", "Posted on"))
            title = link.get_text(" ", strip=True)
            if title and facts.count("Posted on:") <= 1:
                rows.setdefault(link["href"].rsplit("/", 1)[1], (urljoin(config["url"], link["href"]), title, {
                    name: calendar_date(match[1]).isoformat() for name, match in (("deadline", closing), ("_posted", posted)) if match}))
        if len(rows) == before:
            break
    if not rows:
        raise ValueError("no vacancies recognized")
    return read_all(read, config, [(key, *row) for key, row in rows.items()], failures, today), len(rows), failures


# Helsinki publishes one ad per site language; only these standard closing lines differ between the copies.
_CLOSING_LINES = re.compile(r"\n[^\n]*(?:Monimuotoinen ja yhdenvertainen|A diverse and equitable study|En mångfaldig och jämlik)[^\n]*"
                            r"|\n[^\n]*\n[^\n]*!\s*#helsinkiunicareers\s*$", re.I)


def discover(employers, reader=None, tracked=(), today=None):
    jobs, checks, reports = european_employers.discover(employers, reader, tracked, today)
    for job in jobs:
        if job["job_id"].startswith("fi_helsinki_"):
            job["description"] = _CLOSING_LINES.sub("", job["description"])
    return jobs, checks, reports


EMPLOYERS = configured("fi", SOURCE, (
    {"key": "helsinki", "name": "University of Helsinki", "city": "Helsinki", "kind": "feed", "url": "https://jobs.helsinki.fi/googlefeed.xml"},
    {"key": "aalto", "name": "Aalto University", "city": "Espoo", "scan": aalto_ads, "read_ad": section, "body": "main",
     "url": "https://www.aalto.fi/en/open-positions"},
    laura("tuni", "Tampere University", "Tampere", "https://www.tuni.fi/en/tau/work-with-us/open-positions"),
    varbi("oulunyliopisto", "University of Oulu", "Oulu"),
    varbi("uef", "University of Eastern Finland", "Joensuu / Kuopio"),
    {"key": "jyu", "name": "University of Jyväskylä", "city": "Jyväskylä", "zone": "Europe/Helsinki", "scan": talentadore_links, "read_ad": read_talentadore,
     "url": "https://www.jyu.fi/en/about-us/work-with-us/current-vacancies-at-the-university-of-jyvaskyla"},
    {"key": "lut", "name": "LUT University", "city": "Lappeenranta", "zone": "Europe/Helsinki", "scan": talentadore_ads, "read_ad": read_talentadore,
     "url": "https://ats.talentadore.com/positions/ky3C8S2/json?v=4&language=en&tags=&notTags=&businessUnits=&notBusinessUnits=&display_description=job_ad&categories=tags_and_extras"},
    laura("abo", "Åbo Akademi University", "Turku", "https://abo.rekrytointi.com/paikat/index.php?o=A_LOJ&list=1&key=&lang=en"),
    {**laura("uva", "University of Vaasa", "Vaasa", "https://uva.rekrytointi.com/paikat/?o=A_LOJ&list=6&lang=en"), "empty": "no open|Open jobs"},
    laura("hanken", "Hanken School of Economics", "Helsinki", "https://hanken.rekrytointi.com/paikat/index.php?o=A_LOJ&list=1&lang=en"),
    {"key": "vtt", "name": "VTT Technical Research Centre of Finland", "city": "Espoo", "zone": "Europe/Helsinki", "scan": talentadore_links,
     "read_ad": read_talentadore, "url": "https://www.vttresearch.com/en/careers/come-and-build-future-vtt"},
))

overview = functools.partial(european_employers.overview, country="Finland")
