"""PhD vacancies in Iceland from the state job portal, the University of Iceland and Reykjavik University.

All state universities, hospitals and research institutes publish on Starfatorg. Ads are mostly in
Icelandic there; the University of Iceland also shows an English version on its own site.
"""

import functools
import json
import re
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, is_doctoral, text_deadline

SOURCE = "icelandic_employer"
TIMEZONE = ZoneInfo("Atlantic/Reykjavik")
AD = "https://island.is/starfatorg/{}"
NAMES = {
    "Háskóli Íslands": "University of Iceland", "Háskólinn á Akureyri": "University of Akureyri",
    "Landbúnaðarháskóli Íslands": "Agricultural University of Iceland", "Háskólinn á Hólum": "Hólar University",
    "Landspítali": "Landspitali University Hospital", "Veðurstofa Íslands": "Icelandic Meteorological Office",
    "Náttúrufræðistofnun": "Natural Science Institute of Iceland",
}


def _find(data, key):
    """The first value stored under a key anywhere in the page's own data."""
    if isinstance(data, dict):
        if data.get(key):
            return data[key]
        data = data.values()
    elif not isinstance(data, list):
        return None
    return next(filter(None, (_find(value, key) for value in data)), None)


def _page_data(payload, key):
    script = BeautifulSoup(payload, "html.parser").select_one("script#__NEXT_DATA__")
    return _find(json.loads(script.string), key) if script else None


def _day(value):
    match = re.fullmatch(r"(\d\d)\.(\d\d)\.(\d{4})", value or "")
    return "-".join(reversed(match.groups())) if match else None


def read_state_ad(payload, config, url, listed_title="", today=None):
    ad = _page_data(payload, "vacancy")
    main = BeautifulSoup(payload, "html.parser").main
    if not isinstance(ad, dict) or not main:
        return None
    text = plain_text(str(main))
    # The facts repeat above the ad, which starts at the second occurrence of its title.
    text = text.split(ad["title"], 2)[-1].strip()
    return {"title": ad["title"], "description": text, "deadline": _day(ad.get("applicationDeadlineTo")),
            "_posted": _day(ad.get("applicationDeadlineFrom")), "_apply": ad.get("applicationHref") or ""}


def university_ads(read, address):
    """English ads of the University of Iceland as {recruiting number: (title, text)}."""
    result = {}
    for card in BeautifulSoup(read(address), "html.parser").select("div.starf"):
        link = card.select_one("h2 a[href*='orri.is']")
        if link:
            result[link["href"].rsplit("=", 1)[-1]] = (link.get_text(" ", strip=True), plain_text(str(card)))
    return result


def state_ads(read, config, today):
    rows = _page_data(read(config["url"]), "vacancies")
    if not rows:
        raise ValueError("no vacancies recognized")
    failures, english = [], {}
    try:
        english = university_ads(read, config["english"])
    except (OSError, ValueError) as err:
        failures.append(f"{config['key']}: English ads unavailable: {err}")
    result, used = [], set()
    for row in rows:
        if not is_doctoral(row["title"]):
            continue
        url, ad = AD.format(row["id"]), {}
        try:
            ad = read_state_ad(read(url), config, url, row["title"]) or {}
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: {url}: {err}")
        number = ad.get("_apply", "").rsplit("=", 1)[-1]
        title, text = english.get(number, (row["title"], ""))
        used.add(number)
        places = [place["title"] for place in row.get("locations") or () if place.get("title")]
        result.append(posting(
            config, row["id"], url, title, institution=NAMES.get(row["institutionName"], row["institutionName"] or "Iceland"),
            location=", ".join(places).replace("Höfuðborgarsvæðið", "Reykjavik"),
            description="\n\n".join(filter(None, (text, ad.get("description")))),
            deadline=_day(row.get("applicationDeadlineTo")), _posted=_day(row.get("applicationDeadlineFrom"))))
    for number, (title, text) in english.items():
        if number not in used and is_doctoral(title):
            result.append(posting(config, f"hi-{number}", f"https://radningarkerfi.orri.is/?s={number}", title,
                                  institution=NAMES["Háskóli Íslands"], location="Reykjavik", description=text,
                                  deadline=text_deadline(text)))
    return result, len(rows), failures


def reykjavik_ads(read, config, today):
    """Reykjavik University's board reads one public JSON file."""
    rows = json.loads(read(config["url"]))
    if not isinstance(rows, list):
        raise ValueError("unrecognized job list")
    result = []
    for row in rows:
        versions = sorted(row["languages"], key=lambda version: version["language"] != "en")
        version = next((version for version in versions if is_doctoral(version["title"])), None)
        if version:
            text = plain_text(version["description"])
            result.append(posting(config, row["id"], row["url"], version["title"], location=config["city"],
                                  description=text, deadline=(row.get("deadline") or "")[:10] or text_deadline(text)))
    return result, len(rows), []


def read_reykjavik(payload, config, url, listed_title="", today=None):
    row = next((row for row in json.loads(payload) if row["url"] == url), None)
    return row and {"title": listed_title, "deadline": (row.get("deadline") or "")[:10] or None,
                    "description": plain_text(row["languages"][0]["description"])}


_RU = "https://static-jobs-api.50skills.app/public/ru/jobs.json"
EMPLOYERS = configured("is", SOURCE, (
    {"key": "starfatorg", "name": "Starfatorg", "url": "https://island.is/starfatorg", "scan": state_ads,
     "english": "https://english.hi.is/about-ui/working-ui/vacancies", "read_ad": read_state_ad},
    {"key": "ru", "name": "Reykjavik University", "city": "Reykjavik", "url": _RU, "scan": reykjavik_ads,
     "read_ad": read_reykjavik, "ad_url": lambda url: _RU},
))

overview = functools.partial(european_employers.overview, country="Iceland")
