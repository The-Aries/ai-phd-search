"""PhD vacancies in France from the research organisations and the national thesis board of ABG."""

import functools
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import european_employers
from european_employers import configured
from german_universities import normalized
from recruiting_boards import cards, read_all, section, talentsoft

SOURCE = "french_employer"
TIMEZONE = ZoneInfo("Europe/Paris")
_SITEMAP = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def cnrs_ads(read, config, today):
    """CNRS lists its offers by contract type in its sitemap; "Doctorant" is the doctoral contract."""
    addresses = [loc.text.strip() for loc in ET.fromstring(read(config["url"]).decode("utf-8-sig").strip()).iter(f"{_SITEMAP}loc") if loc.text]
    rows, failures = [], []
    for address in addresses:
        path = urlsplit(address if "//" in address else f"https://{address}").path
        if hit := re.fullmatch(r"/Offres/Doctorant/([\w-]+)/Default\.aspx", path):
            rows.append((hit[1], f"https://emploi.cnrs.fr{path}", "", {}))
    if not rows:
        raise ValueError("no doctoral offers in the sitemap")
    return read_all(read, config, rows, failures, today), len(addresses), failures


def read_cnrs(payload, config, url, listed_title="", today=None):
    ad = section(payload, config, url, "", today)
    if ad:
        ad["title"] = re.sub(r"\s+(?:Nouveau|New)$", "", ad["title"])
        place = re.search(r"\n([A-ZÉÈÀÂÔ' -]{3,}) • ", ad["description"])
        laboratory = re.search(r"L'unité\s+([^\n]{4,90})", ad["description"])
        ad.update(location=place[1].strip().title() if place else "", institution=f"CNRS, {laboratory[1].strip()}" if laboratory else "CNRS")
    return ad


CEA_TITLE = 104  # The site cuts longer titles here.


def read_cea(payload, config, url, listed_title="", today=None):
    ad = section(payload, config, url, listed_title, today)
    if ad:
        site = re.search(r"\nSite\n([^\n]{3,40})", ad["description"])
        ad["location"] = site[1].strip() if site else ""
        if len(listed_title) >= CEA_TITLE:
            ad["title"] += "…"
    return ad


def read_abg(payload, config, url, listed_title="", today=None):
    ad = section(payload, config, url, listed_title, today)
    if ad:
        ad["description"] = ad["description"].partition("Topic description\n")[2] or ad["description"]
    return ad


def _titles(job):
    """Openings of a job's titles: ABG joins the French and the English one with " // ", CEA repeats the French one in the ad."""
    french = re.search(r"\nSujets de thèse\n([^\n]+)", job["description"] or "")
    titles = [job["title"], *job["title"].split(" // "), french[1] if french else ""]
    return {title[:60] for title in map(normalized, titles) if len(title) >= 10}


def discover(employers, reader=None, tracked=(), today=None):
    """Read all sources; ABG repeats many offers that their own organisations also publish."""
    jobs, checks, reports = european_employers.discover(employers, reader, tracked, today)
    board = [job for job in jobs if job["job_id"].startswith("fr_abg_")]
    direct = set().union(*(_titles(job) for job in jobs if job not in board))
    left_out = []
    for job in board:
        job["institution"] = re.sub(r"\s+Thesis$", "", job["institution"])
        place = [part.strip() for part in job["location"].split(",") if part.strip()]
        if _titles(job) & direct or len(place) > 1 and place[-1] != "France":  # The board also lists theses abroad.
            left_out.append(job)
        job["location"] = re.sub(r"(?i)\s+cedex.*", "", place[0]) if place else ""
    for report in reports:
        if report["key"] == "abg":
            report["phd"] -= len(left_out)
    return [job for job in jobs if job not in left_out], checks, reports


EMPLOYERS = configured("fr", SOURCE, (
    {"key": "cnrs", "name": "CNRS", "url": "https://emploi.cnrs.fr/Sitemaps/OffresSiteMapProviderResult.ashx", "scan": cnrs_ads,
     "read_ad": read_cnrs, "doctoral_view": True, "body": "main", "interval": 1},
    cards("abg", "ABG", "", "https://emploi.abg.asso.fr/en/candidatOffres/recherche", ".it_offre", r"id_offre/(\d+)/", title="h2",
          page="/page/{}", first=1, pages=60, doctoral=r"\bThesis topic\b", options={"headers": {"X-Requested-With": "XMLHttpRequest"}},
          institution=".societe", location=".adresse", _posted=".l_date", body=".offrePage", interval=1, read_ad=read_abg),
    talentsoft("ceathese", "CEA", "", "www.theses-postdocs.cea.fr", "offre-de-emploi/liste-toutes-offres.aspx", doctoral_view=True, read_ad=read_cea),
    cards("inria", "Inria", "", "https://jobs.inria.fr/public/classic/en/offres", ".job-card", r"/offres/(20\d\d-\d+)", title="h2", doctoral_text=r"Fonction\s*:\s*PhD", interval=1,
          place=r"Town/city\s*:\s*(.+?)\s+(?:Inria|Starting|Theme|Deadline|Level|Contract|Fonction)"),
    talentsoft("cirad", "CIRAD", "Montpellier", "recrutement.cirad.fr"),
    talentsoft("pasteur", "Institut Pasteur", "Paris", "emploi.pasteur.fr"),
    talentsoft("brgm", "BRGM", "Orléans", "brgm-recrute.talent-soft.com"),
    cards("curie", "Institut Curie", "Paris", "https://institut-curie.org/job-offers", "a.testing-job-title", r"/job/([\w-]+)", body="#job"),
    cards("eurecom", "EURECOM", "Sophia Antipolis", "https://www.eurecom.fr/en/eurecom/job-opportunities/job-opportunities", "a[href*='/en/job/']",
          r"/en/job/([\w-]+)", doctoral_text=r"Position\s+PhD Student", body=".region-content section.content, .main-container"),
    cards("ifpen", "IFP Energies nouvelles", "Rueil-Malmaison", "https://theses.ifpen.fr/theses?field_statut_target_id=11", "a[href*='/these/']",
          r"/these/([\w-]+)", doctoral_view=True, empty="Sujets de thèses"),
))


def overview(job, posted=None):
    info = european_employers.overview(job, posted, country="France")
    ready = re.search(r"Disponibilité du poste\s+(\d\d)/(\d\d)/(20\d\d)", job["description"] or "")
    return {**info, "start": "-".join(reversed(ready.groups()))} if ready else info
