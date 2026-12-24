"""PhD vacancies in Sweden from the universities' own boards and the national job portal.

The Public Employment Service (Arbetsförmedlingen) carries full ads of many employers, but several
universities publish only part of their posts there. Universities with a readable board are therefore
read directly, and the portal adds every other employer.
"""

import json
import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import european_employers
from dutch_employers import plain_text, posting
from european_employers import configured, discover, is_doctoral, text_deadline
from german_universities import normalized

SOURCE = "swedish_employer"
TIMEZONE = ZoneInfo("Europe/Stockholm")
SEARCH = "https://jobsearch.api.jobtechdev.se/search?{}&limit=100&offset={}"
DOCTORAL_POSTS = "occupation-group=NNK9_F1o_pK5"
WORDS = ("doktorand", "industridoktorand", "doctoral student", "PhD student", "PhD position")
_REFERENCE = re.compile(r"\b(?:Reference number|Referensnummer)\s*:?\s*(\S[^\n]{3,40})")
_SWEDISH = re.compile(r"doktorand", re.I)
_NOT_THE_TERM = re.compile(
    r"at a time|i taget|åt gången|renew|archiv|arkiv|licentiat|maximum of one year|högst ett år|initially|inledningsvis"
    r"|(?:first|de första) (?:one|two|två) (?:years|åren)|(?:up to|maximum of|max(?:imalt)?|högst) (?:5|five|fem) (?:years|år)|per year", re.I)
_ISO = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def varbi_ads(read, config, today):
    """A Varbi board: the list shows town and closing date, its feed the full text."""
    soup = BeautifulSoup(read(config["url"]), "html.parser")
    facts = {}
    for row in soup.select("tr"):
        link = row.select_one("a[href*='jobID:']")
        if link:
            town, end = row.select_one(".pos-town"), row.select_one(".pos-ends")
            closing = _ISO.search(end.get_text(" ", strip=True)) if end else None
            facts[re.search(r"jobID:(\d+)", link["href"])[1]] = (
                town.get_text(" ", strip=True) if town else "", closing[0] if closing else None, link.get_text(" ", strip=True))
    try:
        channel = ET.fromstring(read(config["url"] + "what:rssfeed/")).find("channel")
    except ET.ParseError as err:
        raise ValueError(f"unrecognized job feed: {err}") from err
    if channel is None:
        raise ValueError("unrecognized job feed")
    result, seen, failures = [], set(), []
    for item in channel.findall("item"):
        url, title = item.findtext("link") or "", item.findtext("title") or ""
        match = re.search(r"jobID:(\d+)", url)
        if not match:
            raise ValueError("invalid job feed item")
        seen.add(match[1])
        if not is_doctoral(title):
            continue
        town, closing, listed_title = facts.get(match[1], ("", None, ""))
        text = plain_text(item.findtext("description") or "")
        # The feed only has the Swedish ad. A different title in the English list means an English version.
        if is_doctoral(listed_title) and not listed_title.startswith("KOPIA AV") and normalized(listed_title) != normalized(title):
            try:
                ad = european_employers.read_ad(read(url), config, url, listed_title, today)
                if ad:
                    title, text = listed_title, ad["description"]
            except (OSError, ValueError) as err:
                failures.append(f"{config['key']}: {url}: {err}")
        published = item.findtext("pubDate")
        result.append(posting(config, match[1], url, title, location=town or config["city"], description=text,
                              deadline=closing or text_deadline(text), _posted=parsedate_to_datetime(published).date().isoformat() if published else None))
    # The list also carries study programmes and internships, which the feed leaves out.
    missing = [number for number, (_, _, title) in facts.items() if number not in seen and is_doctoral(title)]
    if missing:
        failures.append(f"{config['key']}: {len(missing)} listed PhD ads are missing from the feed")
    return result, len(seen | facts.keys()), failures


def read_reachmee(payload, config, url, listed_title="", today=None):
    soup = BeautifulSoup(payload, "html.parser")
    heading, body = soup.select_one("#jobad-heading, h1"), soup.select_one("main.ad") or soup.body
    # The heading may add the town after the title.
    if not heading or not body or not normalized(listed_title) or not normalized(
            heading.get_text(" ", strip=True)).startswith(normalized(listed_title)):
        return None
    for tag in body.select(".share, .jobad-header"):
        tag.decompose()
    text = plain_text(str(body))
    return {"title": listed_title, "description": text, "deadline": text_deadline(text)}


def join_languages(ads):
    """One post advertised in Swedish and English: keep the English ad and the other one's link."""
    posts, result = {}, []
    for ad in ads:
        number = _REFERENCE.search(ad["description"])
        posts.setdefault((number[1], ad["deadline"]) if number else ad["job_id"], []).append(ad)
    for copies in posts.values():
        swedish = [ad for ad in copies if _SWEDISH.search(ad["title"])]
        if len(copies) == 2 and len(swedish) == 1:
            keep = next(ad for ad in copies if ad is not swedish[0])
            keep["_aliases"] = [(swedish[0]["job_id"], swedish[0]["url"])]
            copies = [keep]
        result += copies
    return result


def reachmee_ads(read, config, today):
    """A ReachMee board; some universities keep separate lists for Swedish and English ads."""
    rows, failures = {}, []
    for address in (config["url"], *config.get("more", ())):
        soup = BeautifulSoup(read(address), "html.parser")
        links = soup.select("a[href*='job_id=']")
        if not links and not soup.select_one("table"):
            raise ValueError("no vacancy list recognized")
        for link in links:
            row, identifier = link.find_parent("tr"), re.search(r"job_id=(\d+)", link["href"])[1]
            title = " ".join(link.get_text(" ", strip=True).split())
            if title:
                closing = _ISO.search(row.get_text(" ", strip=True)) if row else None
                rows.setdefault(identifier, (urljoin(address, link["href"]), title, closing[0] if closing else None))
    result = []
    for identifier, (url, title, closing) in rows.items():
        if not is_doctoral(title):
            continue
        ad = None
        try:
            ad = read_reachmee(read(url), config, url, title)
            if not ad:
                failures.append(f"{config['key']}: ad could not be identified: {url}")
        except (OSError, ValueError) as err:
            failures.append(f"{config['key']}: {url}: {err}")
        result.append(posting(config, identifier, url, title, location=config["city"],
                              description=ad["description"] if ad else "",
                              deadline=closing or (ad["deadline"] if ad else None)))
    return join_languages(result), len(rows), failures


def portal_ads(read, config, today):
    """Doctoral ads of employers whose own board is not read directly."""
    rows, failures = {}, []
    for query in (DOCTORAL_POSTS, *(f"q={quote(word)}" for word in WORDS)):
        seen, total = 0, None
        while total is None or seen < total:
            data = json.loads(read(SEARCH.format(query, seen)))
            total = data["total"]["value"]
            if not data["hits"]:
                if total > seen:
                    failures.append(f"{config['key']}: {total - seen} results for {query} were not delivered")
                break
            seen += len(data["hits"])
            rows.update((row["id"], (row, query == DOCTORAL_POSTS or rows.get(row["id"], (None, False))[1]))
                        for row in data["hits"])
    direct = {normalized(name) for source in EMPLOYERS for name in (source["name"], *source.get("names", ()))}
    result = []
    for identifier, (row, tagged) in rows.items():
        title, employer = row["headline"], row["employer"].get("name") or ""
        if normalized(employer) in direct or not (tagged or is_doctoral(title)):
            continue
        place = (row.get("workplace_address") or {}).get("municipality") or ""
        result.append(posting(
            config, identifier, row["webpage_url"], title, institution=employer, location=place,
            description=plain_text(row["description"].get("text_formatted") or row["description"]["text"]),
            deadline=(row.get("application_deadline") or "")[:10] or None,
            _posted=(row.get("publication_date") or "")[:10] or None))
    return result, len(rows), failures


def read_portal(payload, config, url, listed_title="", today=None):
    row = json.loads(payload)
    if row.get("removed"):
        return None
    return {"title": row["headline"], "description": plain_text(row["description"]["text"]),
            "deadline": (row.get("application_deadline") or "")[:10] or None}


def _varbi(key, name, city, *names):
    return {"key": key, "name": name, "city": city, "names": names, "url": f"https://{key}.varbi.com/en/",
            "scan": varbi_ads, "body": ".job-desc", "id": r"/\w+/what:job/jobID:(\d+)/?"}


def _reachmee(key, name, city, customer, site, *names, host=103, more=()):
    def address(place):
        return f"https://web{host}.reachmee.com/ext/{customer}/main?site={place[0]}&validator={place[1]}&lang=UK"
    return {"key": key, "name": name, "city": city, "names": names, "url": address(site),
            "more": tuple(map(address, more)), "scan": reachmee_ads, "read_ad": read_reachmee}


EMPLOYERS = configured("se", SOURCE, (
    _varbi("kth", "KTH Royal Institute of Technology", "Stockholm", "Kungliga Tekniska Högskolan"),
    _varbi("lu", "Lund University", "Lund", "Lunds Universitet"),
    _varbi("uu", "Uppsala University", "Uppsala", "Uppsala Universitet"),
    _varbi("su", "Stockholm University", "Stockholm", "Stockholms Universitet"),
    _varbi("umu", "Umeå University", "Umeå", "Umeå Universitet"),
    _varbi("ki", "Karolinska Institutet", "Stockholm", "Karolinska Institutet"),
    _varbi("kau", "Karlstad University", "Karlstad", "Karlstads Universitet"),
    _varbi("miun", "Mid Sweden University", "Sundsvall", "Mittuniversitetet"),
    _varbi("hogskolanigavle", "University of Gävle", "Gävle", "Högskolan i Gävle"),
    _varbi("hh", "Halmstad University", "Halmstad", "Högskolan i Halmstad"),
    _varbi("hhs", "Stockholm School of Economics", "Stockholm", "Handelshögskolan i Stockholm"),
    _varbi("ju", "Jönköping University", "Jönköping", "Stiftelsen Högskolan i Jönköping"),
    _varbi("hkr", "Kristianstad University", "Kristianstad", "Högskolan Kristianstad"),
    _varbi("hv", "University West", "Trollhättan", "Högskolan Väst"),
    _varbi("fhs", "Swedish Defence University", "Stockholm", "Försvarshögskolan"),
    _reachmee("chalmers", "Chalmers University of Technology", "Gothenburg", "I003/304",
              (5, "a72aeedd63ec10de71e46f8d91d0d57c"), "Chalmers Tekniska Högskola AB", "Chalmers Tekniska Högskola"),
    _reachmee("liu", "Linköping University", "Linköping", "I011/853", (7, "d7a66c13be778ef950c393a904293789"),
              "Linköpings Universitet", more=((6, "c5f766a55eafbb016232008485a24b49"),)),
    _reachmee("gu", "University of Gothenburg", "Gothenburg", "I005/1035", (7, "9b89bead79bb7258ad55c8d75228e5b7"),
              "Göteborgs Universitet", more=((6, "3038fcf1516ea1184a6da70a891f87da"),)),
    _reachmee("ltu", "Luleå University of Technology", "Luleå", "I003/583", (5, "68a0c61034f021baa4299701b2dc5325"),
              "Luleå Tekniska Universitet"),
    _reachmee("slu", "Swedish University of Agricultural Sciences (SLU)", "Uppsala", "I017/1114",
              (6, "107666e3b6b77a48547b7422cbb04714"), "Sveriges Lantbruksuniversitet"),
    _reachmee("oru", "Örebro University", "Örebro", "I003/354", (12, "fe5113edcdf298b951d93f1ee85f632e"),
              "Örebro Universitet", more=((5, "43a1fbd05a0e84d542a937e3454d48f8"),)),
    _reachmee("mdu", "Mälardalen University", "Västerås", "I018/1151", (6, "b794921ef43b510ae6e5f2dee2761c1b"),
              "Mälardalens Universitet"),
    _reachmee("mau", "Malmö University", "Malmö", "I005/1015", (6, "df9f5539db53eab37b3e3087d2a2669b"),
              "Malmö Universitet"),
    _reachmee("bth", "Blekinge Institute of Technology", "Karlskrona", "I002/1363",
              (6, "dba74fd90a05039edb55593ed955cbc5"), "Blekinge Tekniska Högskola", host=106),
    {"key": "portal", "name": "Arbetsförmedlingen", "url": "https://jobsearch.api.jobtechdev.se/", "scan": portal_ads,
     "read_ad": read_portal, "interval": 1,
     "ad_url": lambda url: "https://jobsearch.api.jobtechdev.se/ad/" + url.rsplit("/", 1)[1]},
))

def overview(job, posted=None):
    """Swedish ads quote the law: one year first, then renewals of two years. That is not the term."""
    facts = european_employers.overview(job, posted, country="Sweden")
    text = "\n".join(sentence for sentence in re.split(r"(?<=[.!?])\s+|\n", job["description"] or "") if not _NOT_THE_TERM.search(sentence))
    facts["duration"] = european_employers.overview({**dict(job), "description": text}, posted, country="Sweden")["duration"]
    return facts
