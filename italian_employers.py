"""PhD calls in Italy from the ministry's national register of doctoral calls.

Universities announce their admission calls there, so one public list serves all of them.
"""

import functools
import re
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from european_employers import configured, discover, text_deadline
from recruiting_boards import read_all, section

SOURCE = "italian_employer"
TIMEZONE = ZoneInfo("Europe/Rome")


def institution(label):
    """Write out the register's abbreviations: "Univ. PERUGIA" is the University of Perugia."""
    kind, _, name = label.partition(" ")
    if kind == "Politecnico":
        return f"Politecnico di {name.removeprefix('di ').title()}"
    if kind == "Univ." and name.isupper():
        return f"University of {name.title()}"
    label = re.sub(r"[\s-]+[A-Z]{4,}$", "", label)
    return re.sub(r"^Univ\. ", "Università ", re.sub(r"^Sc\.Sup\. ", "Scuola Superiore ", label))


def register_calls(read, config, today):
    rows, failures = {}, []
    for link in BeautifulSoup(read(config["url"]), "html.parser").select(".result a[href*='/id_fellow/']"):
        entry = link.find_parent("p")
        closing, owner = entry.select_one("em"), entry.select_one("strong")
        key, title = link["href"].rsplit("/", 1)[1], " ".join(link.get_text(" ", strip=True).split())
        rows[key] = (key, urljoin(config["url"], link["href"]), title, {
            "deadline": text_deadline("scadenza bando " + closing.get_text(" ", strip=True)) if closing else None,
            "institution": institution(" ".join(owner.get_text(" ", strip=True).split())) if owner else None})
    if not rows:
        raise ValueError("no calls recognized")
    return read_all(read, config, rows.values(), failures, today), len(rows), failures


def read_call(payload, config, url, listed_title="", today=None):
    ad = section(payload, config, url, listed_title, today)
    if ad:
        ad["description"] = ad["description"].partition("Descrizione del bando\n")[2] or ad["description"]
        place = re.search(r"\bCittà\s+([^\n]{2,40})", ad["description"])
        ad["location"] = place[1].strip().title() if place else ""
        ad["deadline"] = None  # The list names it; the page also names the dates of other calls.
        hit = re.search(r"Data di scadenza del bando\s+(\d\d)/(\d\d)/(20\d\d)", ad["description"])
        if hit:
            ad["deadline"] = "-".join(reversed(hit.groups()))
        day = re.search(r"Data del bando\s+(\d\d)/(\d\d)/(20\d\d)", ad["description"])
        ad["_posted"] = "-".join(reversed(day.groups())) if day else None
    return ad


EMPLOYERS = configured("it", SOURCE, (
    {"key": "mur", "name": "Ministry of University and Research", "scan": register_calls, "read_ad": read_call, "doctoral_view": True,
     "url": "https://bandi.mur.gov.it/doctorate.php/public/cercaFellowship?jf_comp_status_id=2-3&azione=cerca", "body": "#content, #main, body",
     "drop": "header, footer, nav, form, #header, #footer", "interval": 1},
    {"key": "ht", "name": "Human Technopole", "city": "Milan", "kind": "feed", "url": "https://careers.humantechnopole.it/googlefeed.xml"},
))

overview = functools.partial(european_employers.overview, country="Italy")
