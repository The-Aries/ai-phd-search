"""Public AcademicTransfer search API and vacancy pages."""

import datetime as dt
import json
import re
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from german_universities import safe_url

SOURCE = "academictransfer"
HOST = "www.academictransfer.com"
BOARD = f"https://{HOST}/en/jobs/?function_types=1"
API_HOST = "api.academictransfer.com"
API_ROOT = f"https://{API_HOST}/api/v1/"
VACANCIES = f"{API_ROOT}vacancies/"
SEARCH_FILTERS = {
    "boost_spotlights": "true", "function_types": ["9", "22"], "is_active": "true",
    "search": "", "smcv": "false", "smrp": "false", "vacancy_type": "scientific",
}
PAGE_SIZE = 50
TIMEZONE = ZoneInfo("Europe/Amsterdam")
AD_PATH = re.compile(r"/(?:en|nl)/jobs/(\d+)/[^/]+/?")
DOCTORAL = re.compile(r"\b(?:ph\.?\s*d(?:['’]?s)?\.?|doctoral|doctorate|promovend(?:us|a|i)|promotietraject)\b", re.I)
REFERENCE = re.compile(r"(?:Vacancy ID|Vacature[- ]?ID|Vacaturenummer):?\s+(\S+)", re.I)
POSTDOC = re.compile(r"\bpost[-\s]?(?:doc\w*|doctoral)\b", re.I)


def is_non_phd_doctorate(title):
    """Exclude practice or engineering doctorates unless an academic PhD is also offered."""
    professional = re.search(r"\b(?:professional doctorate|engineering doctorate|engd|pdeng)\b", title, re.I)
    phd = re.search(r"\b(?:ph\.?\s*d\.?|promovend(?:us|a|i)|promotietraject)\b", title, re.I)
    return bool(professional and not phd)


def ad_link(href):
    if not href:
        return None
    parts = urlsplit(urljoin(BOARD, href))
    match = AD_PATH.fullmatch(parts.path)
    if parts.scheme != "https" or parts.netloc != HOST or not match:
        return None
    if "%" in parts.path or "\\" in parts.path or parts.path.rstrip("/").endswith(("/apply", "/..", "/.")):
        return None
    return f"{SOURCE}_{match[1]}", f"https://{HOST}{parts.path.rstrip('/')}/"


def local_date(value):
    if not isinstance(value, str):
        return None
    try:
        timestamp = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if timestamp.tzinfo:
        return timestamp.astimezone(TIMEZONE).date().isoformat()
    return None


def deadline_in(scope):
    for timestamp in scope.select("time[datetime]"):
        label = timestamp.parent.get_text(" ", strip=True)
        if not re.match(r"^(?:deadline|closing date|sluitingsdatum)\b", label, re.I):
            continue
        date = local_date(timestamp["datetime"])
        if date:
            return date
    return None


def parse_ad(payload, key, url, today):
    soup = BeautifulSoup(payload, "html.parser")
    canonical = soup.select_one("link[rel~=canonical][href]")
    canonical_link = ad_link(canonical["href"]) if canonical else None
    if not canonical_link or canonical_link[0] != key:
        return {"result": "not_verified", "url": url}
    title = soup.find("h1")
    scope = title.find_parent("section") if title else None
    if not scope:
        return {"result": "not_verified", "url": url}
    description = ""
    for container in scope.find_all("div", recursive=False):
        sections = container.find_all("section", recursive=False)
        if not sections:
            continue
        heading = sections[0].find("h2", recursive=False)
        if heading and heading.get_text(" ", strip=True).casefold() in {
            "job description", "functieomschrijving", "functie",
        }:
            body = sections[0].get_text(" ", strip=True)
            if body != heading.get_text(" ", strip=True):
                description = "\n\n".join(section.get_text("\n", strip=True) for section in sections)
            break
    deadline = deadline_in(scope)
    result = "official_page_no_deadline"
    if deadline:
        result = "deadline_passed" if deadline < today else "verified_open"
    reference = next(filter(None, (REFERENCE.fullmatch(span.get_text(" ", strip=True))
                                   for span in scope.select("span"))), None)
    return {"result": result, "url": url, "deadline": deadline, "description": description,
            "reference": reference[1] if reference else None}


def api_response(reader, url, language):
    data = json.loads(reader(url, API_HOST, exact_path=True,
                             headers={"Accept": "application/json", "Accept-Language": language}))
    if (not isinstance(data, dict) or type(data.get("count")) is not int or data["count"] < 0
            or not isinstance(data.get("results"), list) or "next" not in data):
        raise ValueError("unrecognized AcademicTransfer API response")
    return data


def vacancies_url(offset):
    return VACANCIES + "?" + urlencode({**SEARCH_FILTERS, "limit": PAGE_SIZE, "offset": offset}, doseq=True)


def parse_vacancy(row):
    if not isinstance(row, dict):
        raise ValueError("invalid vacancy record")
    link = ad_link(row.get("absolute_url"))
    title = row.get("title")
    if (not link or link[0] != f"{SOURCE}_{row.get('external_id')}" or not isinstance(title, str)
            or not title.strip() or row.get("is_active") is not True):
        raise ValueError("invalid active vacancy identity")
    return {
        "job_id": link[0], "source": SOURCE, "url": link[1], "title": title.strip(),
        "_posted": local_date(row.get("start_date")),
        "_organisation": row.get("organisation"), "_language": row.get("language_code"),
        "location": row.get("city") or "", "deadline": local_date(row.get("end_date")),
        "description": row.get("excerpt") or "", "needs_full_description": True,
    }


def api_listing(reader, language, max_pages):
    offset = pages = 0
    expected = None
    jobs = {}
    failures = []
    while True:
        try:
            data = api_response(reader, vacancies_url(offset), language)
            parsed = [parse_vacancy(row) for row in data["results"]]
            keys = {job["job_id"] for job in parsed}
            if len(keys) != len(parsed) or (keys and keys <= jobs.keys()):
                raise ValueError("a search page repeated vacancy IDs")
            if expected is not None and (expected != data["count"] or keys & jobs.keys()):
                failures.append(f"{language}: total or ordering changed during pagination")
            expected = data["count"]
            pages += 1
            jobs.update((job["job_id"], job) for job in parsed)
            after = offset + len(parsed)
            if data["next"] is None:
                if len(jobs) != expected:
                    failures.append(f"{language}: read {len(jobs)} of {expected} reported jobs")
                return jobs, {"pages": pages, "found": len(jobs), "reported": expected}, bool(failures), failures
            if not isinstance(data["next"], str) or not parsed:
                raise ValueError("invalid next vacancy page")
            target = urlsplit(safe_url(data["next"], API_HOST))
            expected_target = urlsplit(vacancies_url(after))
            if target.path != expected_target.path or parse_qs(target.query, keep_blank_values=True) != parse_qs(
                expected_target.query, keep_blank_values=True,
            ):
                raise ValueError("next vacancy page changed the filters or offset")
            if max_pages and pages >= max_pages:
                return jobs, {"pages": pages, "found": len(jobs), "reported": expected}, True, failures
            offset = after
        except (OSError, ValueError) as err:
            failures.append(f"{language}: vacancy page at offset {offset}: {err}")
            return jobs, {"pages": pages, "found": len(jobs), "reported": expected}, True, failures


def organisation_names(reader, ids):
    result = {}
    for offset in range(0, len(ids), PAGE_SIZE):
        keys = ids[offset:offset + PAGE_SIZE]
        url = API_ROOT + "organisations/?" + urlencode({"id": keys, "limit": PAGE_SIZE}, doseq=True)
        data = api_response(reader, url, "en")
        if data["next"] is not None:
            raise ValueError("unexpected organisation pagination")
        for row in data["results"]:
            if row.get("id") not in keys:
                continue
            # The top-level name is often an internal code such as "TUE"; prefer the public English name.
            translated = {item.get("language_code"): item.get("name") for item in row.get("translations") or ()}
            name = translated.get("en") or translated.get("nl") or row.get("name")
            if isinstance(name, str) and name.strip():
                result[row["id"]] = name.strip()
    return result


def list_vacancies(reader, max_pages=0):
    """All current doctoral ads from the public search API, merged over both interface languages."""
    jobs = {}
    failures = []
    limited = False
    languages = {}
    for language in ("en", "nl"):
        parsed, tally, incomplete, errors = api_listing(reader, language, max_pages)
        for key, job in parsed.items():
            if key not in jobs or job["_language"] == language:
                jobs[key] = job
        languages[language] = tally
        failures.extend(errors)
        limited |= incomplete
    pages = sum(tally["pages"] for tally in languages.values())
    if not pages:
        raise ValueError("; ".join(failures))
    # AcademicTransfer also files some postdoc positions, which require a finished PhD, under PhD.
    postdocs = [key for key, job in jobs.items()
                if POSTDOC.search(job["title"]) and not DOCTORAL.search(job["title"])]
    other_doctorates = [key for key, job in jobs.items() if is_non_phd_doctorate(job["title"])]
    for key in set(postdocs + other_doctorates):
        del jobs[key]
    ids = sorted({job["_organisation"] for job in jobs.values() if type(job["_organisation"]) is int})
    try:
        names = organisation_names(reader, ids)
    except (OSError, ValueError) as err:
        failures.append(f"employer metadata unavailable: {err}")
        names = {}
    for job in jobs.values():
        job["institution"] = names.get(job["_organisation"])
    return list(jobs.values()), {
        "pages": pages, "limited": limited, "languages": languages, "failures": failures,
        "postdocs": postdocs,
    }


def verify_ads(reader, ads, budget, today):
    """Read up to budget ads: never-checked ads without full text first, then the stalest checks.

    Unchecked ads marked "unpaired" lead, since their page can reveal the employer's vacancy number.
    """
    active = (ad for ad in ads if not ad.get("deadline") or ad["deadline"] >= today)
    ranked = sorted(active, key=lambda ad: (
        ad.get("official_checked_at") or "", not ad.get("unpaired"), not ad.get("needs_full_description"), ad["job_id"],
    ))
    checks = {}
    failures = []
    for ad in ranked[:budget]:
        key, link = ad["job_id"], ad["url"]
        if ad_link(link) != (key, link):
            continue
        try:
            check = parse_ad(reader(link, HOST, exact_path=True), key, link, today)
        except HTTPError as err:
            result = {410: "removed", 404: "link_unavailable"}.get(err.code, "check_failed")
            check = {"url": link, "result": result}
        except (OSError, ValueError):
            check = {"url": link, "result": "check_failed"}
        if check["result"] in {"not_verified", "link_unavailable", "check_failed"}:
            failures.append(f"{key}: {check['result']}")
        elif not check.get("description") and check["result"] not in {"removed", "deadline_passed"}:
            failures.append(f"{key}: no complete description identified")
        checks[key] = check
    return checks, failures
