"""Readers for recruiting systems that employers in several countries share.

Each scan function has the signature that dutch_employers.scan_employer expects and returns the
doctoral ads, the number of listed ads and the failures.
"""

import datetime as dt
import json
import re
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

import dutch_employers
from dutch_employers import job_posting, plain_text, posting
from european_employers import MIN_TEXT, is_doctoral, text_deadline

_ISO = re.compile(r"\b20\d\d-\d\d-\d\d\b")


def local_day(value, zone):
    """The local date of a timestamp; one without a time zone is in UTC on the boards read here."""
    try:
        moment = dt.datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return (moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)).astimezone(ZoneInfo(zone)).date().isoformat()


def read_all(read, config, rows, failures, today=None):
    """Read the ad behind each doctoral (identifier, url, title, facts) row."""
    result, consecutive = [], 0
    for identifier, url, title, facts in rows:
        if not (config.get("doctoral_view") or is_doctoral(title)):
            continue
        ad = None
        if consecutive < dutch_employers.MAX_AD_FAILURES:
            try:
                ad = config["read_ad"](read(config["ad_url"](url) if config.get("ad_url") else url), config, url, title, today)
                consecutive = 0
                if not ad:
                    failures.append(f"{config['key']}: ad could not be identified: {url}")
            except (OSError, ValueError, KeyError) as err:
                if isinstance(err, HTTPError) and err.code in (404, 410):
                    continue  # Lists can briefly outlive an ad.
                failures.append(f"{config['key']}: {url}: {err}")
                consecutive += 1
                if consecutive == dutch_employers.MAX_AD_FAILURES:
                    failures.append(f"{config['key']}: stopped reading ads after repeated errors")
        ad = ad or {"title": title, "description": "", "deadline": None}
        if ad["title"]:
            fields = {"location": config["city"], **ad, **{key: value for key, value in facts.items() if value}}
            fields.pop("title")
            result.append(posting(config, identifier, url, ad["title"], **fields))
    return result


def section(payload, config, url, listed_title="", today=None):
    """An ad that the site shows in one known element, without a canonical link."""
    soup = BeautifulSoup(payload, "html.parser")
    scope = soup.select_one(config["date_scope"]) if config.get("date_scope") else None
    stated = text_deadline(scope.get_text(" ")) if scope else None
    for tag in soup.select(config["drop"]) if config.get("drop") else ():
        tag.decompose()
    # The selectors are in order of preference.
    texts = (plain_text(str(body)) for body in map(soup.select_one, config["body"].split(", ")) if body)
    text = next((text for text in texts if len(text) >= MIN_TEXT), None)
    if not text:
        return None
    title = listed_title or (soup.h1.get_text(" ", strip=True) if soup.h1 else "")
    return {"title": " ".join(title.split()), "description": text, "deadline": text_deadline(text) or stated}


def card_ads(read, config, today):
    """A list of cards or table rows, each with a link, an optional closing date and an optional status.

    config: card (selector of one ad), id (regular expression with one group, searched in the link),
    title and closing (selectors inside the card), doctoral (wording on the card that marks a PhD ad),
    doctoral_text (wording of the ad itself that marks a PhD position; then every ad is read),
    ended (wording of the ad itself that marks an ended call),
    detail (selector of a cell that a list with equal titles needs to tell its ads apart),
    title_end (wording that follows the title in the same element),
    place and closes (regular expressions for the city and the closing date on the card),
    on_card (true when the card is the whole ad and its link leads to a site that this program does not read),
    recent (true for a newest-first archive of which only the first `pages` pages matter),
    archive (true when the list keeps past calls: only those with a coming closing date count),
    closed (wording on the card that marks an ended call), page (query of page N, counted from `first`),
    empty (wording of a list without ads).
    """
    rows, listed, failures = {}, set(), []
    limit = config.get("pages", dutch_employers.MAX_PAGES) if config.get("page") else 1
    for number in range(limit):
        first, before = config.get("first", 0), len(listed)
        address = config["url"] + (config["page"].format(number + first) if number else "")
        soup = BeautifulSoup(read(address, **config.get("options", {})), "html.parser")
        for card in soup.select(config["card"]):
            links = [card] if card.get("href") else card.select("a[href]")
            link, hit = next(((link, hit) for link in links if (hit := re.search(config["id"], link["href"].strip()))), (None, None))
            if not link:
                continue
            identifier = re.sub(r"[^\w-]+", "-", hit[1])
            listed.add(identifier)
            label = " ".join(card.get_text(" ", strip=True).split())
            if config.get("closed") and re.search(config["closed"], label):
                continue
            heading = card.select_one(config["title"]) if config.get("title") else link
            title = " ".join((heading or link).get_text(" ", strip=True).replace("\N{SOFT HYPHEN}", "").split())
            title = re.split(config["title_end"], title)[0].strip() if config.get("title_end") else title
            if not (is_doctoral(title) or config.get("doctoral_view") or config.get("doctoral_text") or config.get("doctoral") and re.search(config["doctoral"], label)):
                continue
            if config.get("detail") and (more := card.select_one(config["detail"])):
                title += f" ({' '.join(more.get_text(' ', strip=True).split())})"
            cell = card.select_one(config["closing"]) if config.get("closing") else None
            facts = {"deadline": text_deadline("closing date " + cell.get_text(" ", strip=True)) if cell else None}
            if config.get("closes") and (day := re.search(config["closes"], label)):
                facts["deadline"] = text_deadline("closing date " + day[1])
            if config.get("archive") and facts["deadline"] and facts["deadline"] < today:
                continue
            for name in ("location", "institution", "_posted"):
                if config.get(name) and (found := card.select_one(config[name])):
                    facts[name] = " ".join(found.get_text(" ", strip=True).split())
            address = quote(urljoin(config["url"], link["href"].strip()), safe="%/:=&?~#+!$,;'@()*[]")
            if config.get("place") and (place := re.search(config["place"], label)):
                facts["location"] = place[1]
            if config.get("on_card"):
                facts["description"] = plain_text(str(card))
            rows.setdefault(identifier, (identifier, address, title, facts))
        if len(listed) == before:
            break  # Past the end, boards show nothing or their last page again.
        failures = []
        if config.get("page") and not config.get("recent") and number + 1 == limit:
            failures = [f"{config['key']}: the listing page limit was reached; coverage is incomplete"]
    if not listed and not (config.get("empty") and re.search(config["empty"], soup.get_text(" ", strip=True))):
        raise ValueError("no vacancies recognized")
    # The rows already passed the doctoral check, some of them by their card.
    if config.get("on_card"):
        result = [posting(config, key, address, title, **{"location": config["city"], **facts}) for key, address, title, facts in rows.values()]
    else:
        result = read_all(read, {**config, "doctoral_view": True}, rows.values(), failures, today)
    if config.get("doctoral_text"):
        result = [job for job in result if re.search(config["doctoral_text"], job["description"])]
    if config.get("ended"):
        result = [job for job in result if not re.search(config["ended"], job["description"])]
    if config.get("archive"):  # The list keeps past calls without marking them.
        result = [job for job in result if (job["deadline"] or "") >= today]
    return result, len(listed), failures


def cards(key, name, city, url, card, id, **options):
    return {"key": key, "name": name, "city": city, "url": url, "card": card, "id": id, "scan": card_ads, "read_ad": section,
            "body": "main", **options}

# ---------------------------------------------------------------- Oracle Recruiting

def _oracle_api(config, resource):
    return f"https://{urlsplit(config['url']).hostname}/hcmRestApi/resources/latest/{resource}"


def oracle_ads(read, config, today):
    rows, total, offset, failures = {}, None, 0, []
    while total is None or offset < total:
        page = json.loads(read(_oracle_api(config, "recruitingCEJobRequisitions") + "?onlyData=true&expand=requisitionList.secondaryLocations"
                               f"&finder=findReqs;siteNumber={config['site']},limit=100,offset={offset},sortBy=POSTING_DATES_DESC"))["items"][0]
        total, found = page["TotalJobsCount"], page["requisitionList"]
        if not found:
            break
        offset += len(found)
        rows.update((row["Id"], row) for row in found)
    if len(rows) < (total or 0):
        failures.append(f"{config['key']}: {total - len(rows)} ads were not delivered")
    base = config["url"].rsplit("/", 1)[0]
    entries = [(key, f"{base}/job/{key}", " ".join(row["Title"].split()),
                {"_posted": row.get("PostedDate"), "location": (row.get("PrimaryLocation") or "").split(",")[0]})
               for key, row in rows.items()]
    return read_all(read, config, entries, failures, today), len(rows), failures


def read_oracle(payload, config, url, listed_title="", today=None):
    items = json.loads(payload)["items"]
    if not items:
        return None
    row = items[0]
    text = "\n\n".join(filter(None, (plain_text(row.get(field) or "") for field in (
        "ExternalDescriptionStr", "ExternalQualificationsStr", "ExternalResponsibilitiesStr"))))
    # The system stops taking applications at this moment, so it is a real closing date.
    end = row.get("ExternalPostedEndDate")
    closing = local_day(end, config["zone"])
    return {"title": row["Title"], "description": text, "deadline": text_deadline(text) or closing}


def oracle(key, name, city, host, site, zone):
    config = {"key": key, "name": name, "city": city, "site": site, "zone": zone, "scan": oracle_ads, "read_ad": read_oracle,
              "url": f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/requisitions"}
    return {**config, "ad_url": lambda url: _oracle_api(config, "recruitingCEJobRequisitionDetails")
            + f"?expand=all&onlyData=true&finder=ById;Id=%22{url.rsplit('/', 1)[1]}%22,siteNumber={site}"}


# ---------------------------------------------------------------- HR-Manager

def hr_manager_ads(read, config, today):
    """A university page that links to ads on HR-Manager."""
    rows, failures = {}, []
    for link in BeautifulSoup(read(config["url"]), "html.parser").select("a[href*='ApplicationInit.aspx']"):
        url, title = urljoin(config["url"], link["href"]), " ".join(link.get_text(" ", strip=True).split())
        identifier = parse_qs(urlsplit(url).query).get("ProjectId", [""])[0]
        if identifier and title:
            rows.setdefault(identifier, (identifier, url, title, {}))
    if not rows:
        raise ValueError("no vacancies recognized")
    return read_all(read, config, rows.values(), failures, today), len(rows), failures


def hr_manager(key, name, city, url):
    return {"key": key, "name": name, "city": city, "url": url, "scan": hr_manager_ads, "read_ad": section,
            "body": "#AdvertisementInnerContent, #AdvertisementContent"}


# ---------------------------------------------------------------- Laura (rekrytointi.com)

def laura_ads(read, config, today):
    rows, failures = {}, []
    soup = BeautifulSoup(read(config["url"]), "html.parser")
    for link in soup.select("a[href*='jid=']"):
        url, title = urljoin(config["url"], link["href"]), " ".join(link.get_text(" ", strip=True).split())
        identifier = parse_qs(urlsplit(url).query)["jid"][0]
        # Table rows repeat the link on both dates; a card shows the closing date below the title.
        row = link.find_parent("tr") or link.find_parent("h3") and link.find_parent("h3").parent
        dates = _ISO.findall(row.get_text(" ", strip=True)) if row else []
        address = f"https://{urlsplit(url).hostname}/paikat/?o=A_RJ&jid={identifier}"
        if title and not _ISO.match(title):
            rows.setdefault(identifier, (identifier, address, title, {"deadline": dates[-1] if dates else None}))
    if not rows and not soup.select_one("table.results, .no_open_jobs") and not re.search(config.get("empty", r"$^"), soup.get_text(" ")):
        raise ValueError("no vacancies recognized")
    return read_all(read, config, rows.values(), failures, today), len(rows), failures


def laura(key, name, city, url):
    return {"key": key, "name": name, "city": city, "url": url, "scan": laura_ads, "read_ad": section, "body": ".job_description"}


# ---------------------------------------------------------------- TalentAdore

def talentadore_ads(read, config, today):
    jobs = json.loads(read(config["url"]))["jobs"]
    result = []
    for job in jobs:
        if is_doctoral(job["name"]):
            text = plain_text(job["description_html"])
            result.append(posting(config, job["job_token"], job["link"], job["name"], description=text,
                                  location=job.get("city") or config["city"],
                                  deadline=local_day(job.get("due_date"), config["zone"]) or text_deadline(text),
                                  _posted=(job.get("start_date") or "")[:10] or None))
    return result, len(jobs), []


def talentadore_links(read, config, today):
    """A university page that links to ads on TalentAdore."""
    rows, failures = {}, []
    for link in BeautifulSoup(read(config["url"]), "html.parser").select("a[href*='talentadore.com/apply/']"):
        title = " ".join(link.get_text(" ", strip=True).split())
        rows[link["href"].rstrip("/").rsplit("/", 1)[1]] = (link["href"], title)
    if not rows:
        raise ValueError("no vacancies recognized")
    entries = [(key, url, title, {}) for key, (url, title) in rows.items()]
    return read_all(read, config, entries, failures, today), len(rows), failures


def read_talentadore(payload, config, url, listed_title="", today=None):
    soup = BeautifulSoup(payload, "html.parser")
    data = job_posting(soup)
    if not data:
        return None
    text = plain_text(str(data.get("description") or ""))
    if len(text) < MIN_TEXT:
        text = plain_text(str(soup.main or soup.body))
    return {"title": listed_title or data["title"], "description": text, "_posted": str(data.get("datePosted") or "")[:10] or None,
            "deadline": text_deadline(text) or local_day(str(data.get("validThrough") or ""), config["zone"])}


# ---------------------------------------------------------------- Talentsoft

def talentsoft(key, name, city, host, path="job/list-of-all-jobs.aspx", **options):
    return cards(key, name, city, f"https://{host}/{path}?LCID=2057", ".ts-offer-list-item", r"_(\d+)\.aspx",
                 title=".ts-offer-list-item__title-link", page="&page={}", first=1, body="#contenu-ficheoffre", interval=1,
                 **options)
