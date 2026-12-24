"""PhD vacancies in Belgium from the universities' and research institutes' own career sites."""

import functools
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import dutch_employers
import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, is_doctoral, text_deadline
from recruiting_boards import cards, read_all, section

SOURCE = "belgian_employer"
TIMEZONE = ZoneInfo("Europe/Brussels")
LEUVEN = "https://icts-p-fii-toep-component-filter2.cloud.icts.kuleuven.be/api/projects/Jobsite_phd/search"
QUERY = json.dumps({"_locale": "en", "environment": "production", "release": ""}).encode()


def leuven_ads(read, config, today):
    """KU Leuven's list of PhD vacancies loads from the address that its own page names."""
    rows, total, failures = {}, None, []
    # The service returns equal hits in changing order, so a second pass finds what moved between pages.
    for _ in range(2):
        for page in range(dutch_employers.MAX_PAGES):
            data = json.loads(read(f"{config['url']}?page={page}", data=QUERY, headers={"Content-Type": "application/json"}))
            total = data["total_nb_hits"]
            for hit in data["hits"]:
                row = hit["_source"]
                closing = re.fullmatch(r"(\d{4})(\d\d)(\d\d)", row.get("applyBefore") or "")
                rows[row["id"]] = (row["id"], f"https://www.kuleuven.be/personeel/jobsite/jobs/{row['id']}?lang=en", row["posting"]["title"],
                                   {"deadline": "-".join(closing.groups()) if closing else None, "location": row.get("city")})
            if not data["hits"] or len(rows) >= total:
                break
        if len(rows) >= total:
            break
    if len(rows) < (total or 0):
        failures.append(f"{config['key']}: {total - len(rows)} ads were not delivered")
    return read_all(read, config, rows.values(), failures, today), len(rows), failures


def brussels_ads(read, config, today):
    """ULB lists each scientific post with a short text; the full ad is a PDF that automated readers may not open."""
    result, listed = [], 0
    for link in BeautifulSoup(read(config["url"]), "html.parser").select("h2 > a[href$='.pdf']"):
        listed += 1
        block, title = link.find_parent("h2").parent, " ".join(link.get_text(" ", strip=True).split())
        if is_doctoral(title):
            text = plain_text(str(block))
            result.append(posting(config, urlsplit(link["href"]).path.rsplit("/", 1)[1].removesuffix(".pdf"), link["href"], title,
                                  description=text, deadline=text_deadline(text), location=config["city"]))
    if not listed:
        raise ValueError("no vacancies recognized")
    return result, listed, []


EMPLOYERS = configured("be", SOURCE, (
    {"key": "kuleuven", "name": "KU Leuven", "city": "Leuven", "url": LEUVEN, "scan": leuven_ads, "read_ad": section, "doctoral_view": True,
     "body": "main, #content, body", "drop": "header, footer, nav, .nav, #sidebar, em.text-muted"},
    cards("ugent", "Ghent University", "Ghent", "https://www.ugent.be/en/work/scientific", "tr", r"/work/scientific/([\w-]+)$",
          closing="td:nth-of-type(4)", detail="td:nth-of-type(2)", body="#content"),
    {"key": "vub", "name": "Vrije Universiteit Brussel", "city": "Brussels", "kind": "feed", "url": "https://jobs.vub.be/googlefeed.xml"},
    {"key": "ucl", "name": "UCLouvain", "city": "Louvain-la-Neuve", "kind": "feed", "url": "https://jobs.uclouvain.be/googlefeed.xml"},
    cards("uantwerpen", "University of Antwerp", "Antwerp", "https://www.uantwerpen.be/en/jobs/vacancies/academic-staff/", "li", r"^\?q=(\d+)",
          body="main, #content, body", drop="header, footer, nav"),
    cards("uhasselt", "Hasselt University", "Hasselt", "https://www.uhasselt.be/en/about-hasselt-university/working-at-hasselt-university/vacancies",
          ".vacancy-item", r"/vacancies/detail/(\d+)", title="h3.heading", body="main, body", drop="header, footer, nav"),
    {"key": "ulb", "name": "Université libre de Bruxelles", "city": "Brussels", "scan": brussels_ads,
     "url": "https://www.ulb.be/fr/vacances-d-emplois-academiques-et-scientifiques/liste-complete-des-vacances-academiques-et-scientifiques"},
    cards("vib", "VIB", "Ghent", "https://jobs.vib.be/jobs", "a[href*='IntegratedJobDetails']", r"[?&]id=(\d+)", body="body", drop="header, footer, nav"),
    cards("itm", "Institute of Tropical Medicine Antwerp", "Antwerp", "https://www.itg.be/en/jobs-and-research-opportunities", ".list--job",
          r"/jobs-and-research-opportunities/([\w-]+)$", title="h2"),
))

overview = functools.partial(european_employers.overview, country="Belgium")
