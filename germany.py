"""German PhD discovery via the Max Planck Society's public job feed."""

import datetime as dt
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

SOURCE = "maxplanck"
FEED = "https://www.mpg.de/feeds/jobs.rss"
GERMANY = {"de", "deu", "germany", "deutschland"}
DOCTORAL = re.compile(
    r"\b(?:ph\.?\s*d\.?|(?:pre[- ]?)?doctoral[ -](?:student|candidate|position|researcher|program(?:me)?|fellow|scholarship)s?"
    r"|doktorand\w*|promotions(?:stelle|stipendium|programm)\w*"
    r"|(?:qualifikationsziel|möglichkeit zur|gelegenheit zur|ziel der)\s+promotion)\b", re.I
)
POSTDOC = re.compile(r"\b(?:post[- ]?doc(?:toral)?\w*|postdoktorand\w*)\b", re.I)
DEGREE_REQUIRED = re.compile(r"\b(?:ph\.?\s*d\.?\s+(?:is\s+)?required|required\s+ph\.?\s*d\.?)\b", re.I)


def mpg_url(url):
    """Use only the publisher's HTTPS host, stripping tracking parameters."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != "www.mpg.de":
        raise ValueError(f"Unexpected Max Planck URL: {url}")
    return urlunsplit(("https", parts.netloc, parts.path, "", ""))


def is_doctoral(title):
    return bool(DOCTORAL.search(DEGREE_REQUIRED.sub("", title))) and not POSTDOC.search(title)


def listing_candidates(payload):
    try:
        channel = ET.fromstring(payload).find("channel")
    except ET.ParseError as exc:
        raise ValueError("Invalid Max Planck RSS response") from exc
    if channel is None:
        raise ValueError("Expected a Max Planck RSS channel")
    candidates = {}
    for item in channel.findall("item"):
        title = html.unescape(item.findtext("title", "")).strip()
        if not is_doctoral(title):
            continue
        try:
            url = mpg_url(item.findtext("link", "").strip())
        except ValueError:
            continue
        # The numeric article ID or job hash, rather than the mutable title slug,
        # is stable between scans and across the German/English listing.
        post_id = re.match(r"^/(\d+|job-[a-f0-9]+)(?:/|$)", urlsplit(url).path)
        if post_id:
            candidates.setdefault(f"mpg_{post_id[1]}", url)
    return candidates


def _as_list(value):
    return value if isinstance(value, list) else [value]


def _job_postings(payload):
    soup = BeautifulSoup(payload, "html.parser")
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (ValueError, TypeError):
            continue
        for item in _as_list(data):
            if isinstance(item, dict):
                for record in [item, *_as_list(item.get("@graph", []))]:
                    if isinstance(record, dict) and "JobPosting" in _as_list(record.get("@type")):
                        yield record


def _country(address):
    value = address.get("addressCountry", "")
    if isinstance(value, dict):
        value = value.get("identifier") or value.get("name", "")
    return str(value).strip().lower()


def parse_job(job_id, url, payload, today, *, include_expired=False):
    postings = list(_job_postings(payload))
    if not postings:
        raise ValueError("No structured JobPosting metadata on the official posting")
    for posting in postings:
        title = html.unescape(str(posting.get("title") or "")).strip()
        if not is_doctoral(title):
            continue
        addresses = [
            place["address"] for place in _as_list(posting.get("jobLocation"))
            if isinstance(place, dict) and isinstance(place.get("address"), dict)
            and _country(place["address"]) in GERMANY
        ]
        if not addresses:
            continue
        raw_deadline = posting.get("validThrough")
        deadline = None
        if isinstance(raw_deadline, str):
            try:
                deadline = dt.date.fromisoformat(raw_deadline[:10])
            except ValueError:
                pass
        if deadline and deadline < today and not include_expired:
            continue
        cities = sorted({str(a["addressLocality"]) for a in addresses if a.get("addressLocality")})
        org = posting.get("hiringOrganization")
        description = BeautifulSoup(str(posting.get("description") or ""), "html.parser").get_text("\n", strip=True)
        return {
            "job_id": job_id,
            "title": title,
            "url": url,
            "source": SOURCE,
            "description": description, "needs_full_description": not bool(description),
            "deadline": deadline.isoformat() if deadline else None,
            "institution": org.get("name") if isinstance(org, dict) else None,
            "location": f"{' / '.join(cities)}, Germany" if cities else "Germany",
        }
    return None


def discover(fetch=None, pause=time.sleep, today=None, previous_ads=()):
    """Return verified listings and per-ad failures, with no writes to the ATS."""
    if fetch is None:
        from german_universities import PublicReader
        read = PublicReader()
        def fetch(url):
            return read(mpg_url(url), exact_path=url != FEED)
    today = today or dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    candidates = listing_candidates(fetch(FEED))
    absent = [j for j in previous_ads if j["job_id"] not in candidates]
    urls = {**candidates, **{j["job_id"]: mpg_url(j["url"]) for j in absent[:12]}}
    jobs, failures = [], []
    pages = 1
    for job_id, url in urls.items():
        pause(0.5)
        pages += 1
        try:
            job = parse_job(job_id, url, fetch(url), today, include_expired=True)
        except HTTPError as exc:
            if exc.code in (404, 410) and exc.geturl() == url:
                jobs.append({
                    "job_id": job_id, "url": url, "source": SOURCE,
                    "_official_result": "removed" if exc.code == 410 else "link_unavailable",
                })
                if exc.code == 404:
                    failures.append(f"{job_id}: official link unavailable (HTTP 404)")
            else:
                failures.append(f"{job_id}: {exc}")
                if exc.code in (403, 429, 503):
                    break
            continue
        except (OSError, ValueError) as exc:
            failures.append(f"{job_id}: {exc}")
            continue
        if job:
            deadline = job.get("deadline")
            job["_official_result"] = (
                ("deadline_passed" if deadline < today.isoformat() else "verified_open")
                if deadline else "official_page_no_deadline"
            )
            job["_not_listed"] = job_id not in candidates
            jobs.append(job)
    return jobs, failures, pages
