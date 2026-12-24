"""Coverage audit and PhD discovery for German higher-education institutions.

HRK data is for this personal installation only; the database/report is not shipped.
Akademische-Jobs.de is a discovery source, not a completeness or availability oracle.
"""

import csv
import datetime as dt
import hashlib
import io
import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
import germany
import german_vacancy_checks

HRK = "https://hs-kompass.de/kompass/xml/download/hs_liste.txt"
BASE = "https://akademische-jobs.de"
DIRECTORY = BASE + "/hochschulen/"
BOARD = BASE + "/phd-doktorand/"
SOURCE = "academicde"
DIRECT_SOURCE = "german_university"
UA = "AI-PhD-Search/1.1"
LIMIT = 4 * 1024 * 1024


def safe_url(url, host=None):
    parts = urlsplit(url)
    if (
        parts.scheme != "https" or not parts.hostname or parts.netloc != parts.hostname
        or (host and parts.hostname != host)
    ):
        raise ValueError(f"Untrusted public HTTPS address: {url}")
    return urlunsplit(("https", parts.netloc, parts.path or "/", parts.query, ""))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class PublicReader:
    """Bounded, sequential, robots-aware reads of configured public sources."""

    def __init__(self, min_interval=0.65):
        self.opener = build_opener(_NoRedirect)
        self.last = {}
        self.robots = {}
        self.blocked = set()
        self.min_interval = min_interval

    def _read(self, url, headers=None, data=None):
        host = urlsplit(url).hostname
        if host in self.blocked:
            raise PermissionError(f"Requests deferred for {host} after a publisher error")
        rules = self.robots.get(host)
        wait = max(self.min_interval, rules.crawl_delay(UA) or 0) if rules else self.min_interval
        time.sleep(max(0, wait - (time.monotonic() - self.last.get(host, 0))))
        self.last[host] = time.monotonic()
        try:
            with self.opener.open(Request(url, data, {"User-Agent": UA, **(headers or {})}), timeout=12) as result:
                data = result.read(LIMIT + 1)
        except HTTPError as err:
            if err.code in (403, 429, 503):
                self.blocked.add(host)
            raise
        except HTTPException as err:
            raise OSError(f"Incomplete or invalid HTTP response from {host}") from err
        if len(data) > LIMIT:
            raise ValueError("Source exceeded response-size limit")
        return data

    def __call__(self, url, host=None, *, headers=None, data=None, exact_path=False):
        url = safe_url(url, host)
        host = urlsplit(url).hostname
        if host not in self.robots:
            robots_url = f"https://{host}/robots.txt"
            rules = RobotFileParser(robots_url)
            try:
                try:
                    text = self._read(robots_url)
                except HTTPError as err:
                    # RFC 9309 asks readers to follow a moved robots.txt.
                    if err.code not in (301, 302, 307, 308) or not err.headers.get("Location"):
                        raise
                    text = self._read(safe_url(urljoin(robots_url, err.headers["Location"]), host))
                rules.parse(text.decode("utf-8", "replace").splitlines())
            except HTTPError as err:
                if err.code not in (404, 410):
                    raise
                rules.allow_all = True
            self.robots[host] = rules
        seen = set()
        while url not in seen and len(seen) < 4:
            seen.add(url)
            if not self.robots[host].can_fetch(UA, url):
                raise PermissionError(f"robots.txt excludes {url}")
            try:
                return self._read(url, headers, data)
            except HTTPError as err:
                if err.code not in (301, 302, 303, 307, 308) or not err.headers.get("Location"):
                    raise
                target = safe_url(urljoin(url, err.headers["Location"]), host)
                if exact_path and (
                    urlsplit(target).path.rstrip("/") != urlsplit(url).path.rstrip("/")
                    or urlsplit(target).query != urlsplit(url).query
                ):
                    raise ValueError("Publisher redirected to a different ad or a generic page")
                url = target
        raise ValueError("Too many redirects")


def normalized(text):
    text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    text = unicodedata.normalize("NFKD", text)
    return " ".join(re.findall(r"[a-z0-9]+", text.encode("ascii", "ignore").decode()))


def calendar_date(value):
    if not isinstance(value, str):
        return None
    for pattern, fmt in ((r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"), (r"\d{1,2}\.\d{1,2}\.\d{4}", "%d.%m.%Y")):
        m = re.search(pattern, value)
        if m:
            try:
                return dt.datetime.strptime(m[0], fmt).date()
            except ValueError:
                return None
    german = ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
              "August", "September", "Oktober", "November", "Dezember")
    months_en = ("January", "February", "March", "April", "May", "June", "July",
                 "August", "September", "October", "November", "December")
    words = re.fullmatch(r"(\d{1,2})\.?\s+([^\W\d_]+)\s+(\d{4})", value.strip())
    english = re.fullmatch(r"([^\W\d_]+)\s+(\d{1,2}),?\s+(\d{4})", value.strip())
    if words or english:
        day, month, year = words.groups() if words else (english[2], english[1], english[3])
        for index, names in enumerate(zip(german, months_en), 1):
            if month.casefold() in {name.casefold() for name in names}:
                try:
                    return dt.date(int(year), index, int(day))
                except ValueError:
                    return None
    return None


def parse_hrk(payload):
    try:
        table = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        table = payload.decode("cp1252")
    records = csv.DictReader(io.StringIO(table), delimiter="\t")
    required = ("Hs-Nr.", "Hochschulname", "Hochschultyp", "Promotionsrecht")
    if not records.fieldnames or any(key not in records.fieldnames for key in required):
        raise ValueError("Unexpected HRK directory columns; not constructing a coverage denominator")
    institutions = {}
    incomplete = 0
    for row in records:
        identifier = (row["Hs-Nr."] or "").strip()
        name = (row["Hochschulname"] or "").strip()
        if not identifier.isdigit() or not name:
            incomplete += 1
            continue
        if identifier in institutions:
            raise ValueError(f"Duplicate HRK identifier: {identifier}")
        rights = (row["Promotionsrecht"] or "").strip()
        rights_code = {
            "Ja": "yes", "Nein": "no", "Ja, zeitlich und fachlich begrenzt": "limited"
        }.get(rights, "unknown")
        homepage = (row.get("Home Page") or "").strip()
        if homepage and "://" not in homepage:
            homepage = "https://" + homepage
        institutions[identifier] = {
            "hrk_id": identifier, "institution": name,
            "short_name": (row.get("Hochschulkurzname") or "").strip(),
            "official_alias": (row.get("Adressname der Hochschule") or "").strip(),
            "kind": (row["Hochschultyp"] or "").strip(),
            "state": (row.get("Bundesland") or "").strip(),
            "city": (row.get("Ort (Hausanschrift)") or "").strip(),
            "homepage": homepage,
            "doctoral_rights": rights_code,
            "cooperative_doctorates": "not_in_hrk_export",
            "aggregator_profile": "", "official_board": "", "official_board_status": "not_configured",
            "official_board_error": "",
            "aggregate_candidates": 0, "primary_links": 0, "direct_candidates": 0, "manual_check": "",
        }
    if not institutions:
        raise ValueError("HRK directory contains no institution records")
    return institutions, incomplete


def parse_directory(payload):
    soup = BeautifulSoup(payload, "html.parser")
    for section in soup.select(".akjobs-institutions-section-heading"):
        if not section.get_text(" ", strip=True).startswith("Hochschulen in Deutschland "):
            continue
        grid = section.find_next_sibling("div", class_="akjobs-institutions-grid")
        if grid is None:
            break
        profiles = []
        for card in grid.select("a.institution-card[href]"):
            try:
                url = safe_url(card["href"], "akademische-jobs.de")
            except ValueError:
                continue
            def field(cls):
                node = card.select_one(f".institution-{cls}")
                return node.get_text(" ", strip=True) if node else ""
            profiles.append({"url": url, "name": field("full-name"), "short": field("short-name"),
                             "city": field("location")})
        if profiles:
            return profiles
    raise ValueError("German university directory section is missing or empty")


def institution_lookup(institutions, profiles, aliases=None):
    by_name = defaultdict(set)
    by_short = defaultdict(set)
    for key, row in institutions.items():
        by_name[normalized(row["institution"])].add(key)
        for label in (row["short_name"], row["official_alias"]):
            if label:
                by_short[normalized(label)].add(key)
    by_company = defaultdict(set)
    counts = Counter()
    for profile in profiles:
        name = normalized(profile["name"])
        short = normalized(profile["short"])
        explicit = (aliases or {}).get(urlsplit(profile["url"]).path)
        candidates = (
            {str(explicit)} if explicit and str(explicit) in institutions else
            (by_name.get(name) or by_short.get(name) or by_name.get(short) or by_short.get(short) or set())
        )
        if len(candidates) != 1:
            counts["unmatched_profiles"] += 1
            continue
        key = next(iter(candidates))
        row = institutions[key]
        row["aggregator_profile"] = profile["url"]
        for label in {name, short} - {""}:
            by_company[label].add(key)
    return {name: next(iter(keys)) for name, keys in by_company.items() if len(keys) == 1}, counts


def parse_listing_page(payload, companies, today, *, include_expired=False):
    soup = BeautifulSoup(payload, "html.parser")
    grid = soup.select_one(".akjobs-hub-listings__grid")
    if grid is None:
        raise ValueError("Missing the public doctoral listing grid")
    cards = grid.select("article.akjobs-job-card[data-job-id]")
    if not cards:
        raise ValueError("Empty doctoral listing grid without an explicit empty result")
    rows = []
    counts = Counter()
    for card in cards:
        title_link = card.select_one(".akjobs-job-card__title a[href]")
        comp = card.select_one(".akjobs-job-card__company")
        if not title_link or not comp:
            counts["unparseable"] += 1
            continue
        counts["scanned_cards"] += 1
        key = companies.get(normalized(comp.get_text(" ", strip=True)))
        if not key:
            counts["unmapped_or_foreign_cards"] += 1
            continue
        title = title_link.get_text(" ", strip=True)
        if not germany.is_doctoral(title):
            counts["no_explicit_doctoral_title"] += 1
            continue
        badges = card.select_one(".akjobs-job-card__badges")
        badge_text = badges.get_text(" ", strip=True) if badges else ""
        deadline = german_vacancy_checks.deadline_from_text(badge_text, calendar_date)
        if deadline and deadline < today:
            counts["expired_cards"] += 1
            if not include_expired:
                continue
        identifier = card["data-job-id"]
        if not identifier.isdigit():
            counts["unparseable"] += 1
            continue
        try:
            url = safe_url(urljoin(BOARD, title_link["href"]), "akademische-jobs.de")
        except ValueError:
            counts["unparseable"] += 1
            continue
        published = card.select_one(".akjobs-job-card__date")
        posted = calendar_date(published.get_text(strip=True)) if published else None
        subjects = [tag.get_text(" ", strip=True) for tag in card.select(".akjobs-badge--fachgebiet")]
        rows.append((key, identifier, title, url, deadline, posted, subjects))
    next_page = soup.select_one("a.next.page-numbers[href]")
    next_url = safe_url(urljoin(BOARD, next_page["href"]), "akademische-jobs.de") if next_page else None
    if next_url and not re.fullmatch(r"/phd-doktorand/page/[1-9]\d*/", urlsplit(next_url).path):
        raise ValueError(f"Unexpected doctoral pagination address: {next_url}")
    return rows, next_url, counts


def read_original(payload, today, homepage='', *, include_expired=False, trusted_hosts=()):
    soup = BeautifulSoup(payload, "html.parser")
    postings = list(germany._job_postings(payload))
    if not postings:
        raise ValueError("Posting has no structured JobPosting metadata")
    record = postings[0]
    excerpt = BeautifulSoup(str(record.get("description") or ""), "html.parser").get_text("\n", strip=True)
    addresses = [
        item.get("address", {}) for item in germany._as_list(record.get("jobLocation"))
        if isinstance(item, dict)
    ]
    countries = {germany._country(a) for a in addresses if isinstance(a, dict)} - {""}
    if not countries:
        raise ValueError("Posting has no stated country")
    if not countries.intersection(germany.GERMANY):
        return None
    deadline = calendar_date(record.get("validThrough"))
    if deadline and deadline < today and not include_expired:
        return None
    candidates = {}
    for link in soup.select("main a[href]"):
        if link.find_parent(class_="akjobs-related-jobs"):
            continue
        label = normalized(link.get_text(" ", strip=True))
        original = label.startswith(("original stellenanzeige", "zur original stellenanzeige",
                                     "original job posting", "view original job posting"))
        apply = label.startswith(("zur bewerbung", "jetzt bewerben", "apply now", "apply online"))
        if not original and not apply:
            continue
        try:
            url = safe_url(urljoin(BASE, link["href"]))
        except ValueError:
            continue
        host = urlsplit(url).hostname
        if host == "akademische-jobs.de" or german_vacancy_checks.is_application_form(url):
            continue
        trusted = publisher_host(url, {"homepage": homepage}, trusted_hosts=trusted_hosts)
        if original or trusted:
            priority = 0 if original and trusted else 1 if original else 2
            candidates[url] = min(priority, candidates.get(url, priority))
    return min(candidates, key=candidates.get) if candidates else "", deadline, excerpt


def direct_board_jobs(payload, config, institution, today, *, include_expired=False, page_url=None):
    """Generic opt-in adapter for official institutional HTML listings."""
    soup = BeautifulSoup(payload, "html.parser")
    entries = soup.select(config["link_selector"])
    if not entries:
        no_jobs = config.get("empty_text")
        if no_jobs and no_jobs.casefold() in soup.get_text(" ", strip=True).casefold():
            return []
        raise ValueError("Official listing selector returned no anchors")
    jobs = []
    for link in entries:
        title = link.get_text(" ", strip=True)
        if not title or not link.get("href"):
            continue
        if not germany.is_doctoral(title) and not (config.get("doctoral_category") and not germany.POSTDOC.search(title)):
            continue
        try:
            url = safe_url(urljoin(page_url or config["url"], link["href"]))
        except ValueError:
            continue
        container = link.find_parent(config.get("deadline_container", "li"))
        text = container.get_text(" ", strip=True) if container else ""
        deadline = german_vacancy_checks.deadline_from_text(text, calendar_date)
        if deadline and deadline < today and not include_expired:
            continue
        job_id = "deuni_" + hashlib.sha256(url.encode()).hexdigest()[:20]
        jobs.append({
            "job_id": job_id, "title": title, "url": url, "source": DIRECT_SOURCE,
            "institution": institution["institution"], "location": f'{institution["city"]}, Germany',
            "deadline": deadline.isoformat() if deadline else None,
            "description": "",
            "needs_full_description": True,
        })
    return list({job["url"]: job for job in jobs}.values())


def bite_board_jobs(read, config, institution, today):
    """Read published channel zero using the exact university widget configuration."""
    widget = read(config["widget"], "cs-assets.b-ite.com").decode("utf-8")
    token = re.search(r"""["']([0-9a-f]{40})["']""", widget)
    if not token:
        raise ValueError("Current public BITE widget identifier was not found")
    query = urlencode([
        ("apikey", token[1]), ("channel", "0"),
        ("custom_field1[filter][enable]", "true"),
        ("custom_field1[filter][value]", config["category"]),
        ("language[filter][enable]", "true"), ("language[filter][value]", "de"),
        ("columns[]", "title"),
    ])
    try:
        payload = read(
            "https://jobs.b-ite.com/adsapi/jobads?" + query,
            "jobs.b-ite.com", headers={"X-BITE-Origin": config["url"]},
        )
        records = json.loads(payload).get("advertisements")
    except (OSError, ValueError, AttributeError) as err:
        # Do not log the embedded publisher identifier.
        raise ValueError(f"Public BITE jobs request failed: {type(err).__name__}") from None
    if not isinstance(records, list):
        raise ValueError("Public BITE response did not contain advertisements")
    jobs = {}
    for item in records:
        if not isinstance(item, dict) or item.get("custom_field1") != config["category"]:
            continue
        title = item.get("title") or ""
        if not germany.is_doctoral(title):
            continue
        try:
            url = safe_url(item.get("url", {}).get("href", ""), config["posting_host"])
        except (ValueError, AttributeError):
            continue
        # Channel expiry is the publisher's listing window, not an application deadline.
        publication_end = calendar_date(item.get("channel0EndDate"))
        if publication_end and publication_end < today:
            continue
        jobs[url] = {
            "job_id": "deuni_" + hashlib.sha256(url.encode()).hexdigest()[:20],
            "_publication_schedule_only": True,
            "title": title, "url": url, "source": DIRECT_SOURCE,
            "institution": institution["institution"], "location": f'{institution["city"]}, Germany',
            "deadline": None,
            "description": "",
            "needs_full_description": True,
        }
    return list(jobs.values())


def read_direct_board(read, config, institution, today):
    first = safe_url(config["url"])
    base = urlsplit(first)
    seen, jobs = set(), {}
    url = first
    while url:
        if url in seen or len(seen) == 10:
            raise ValueError("Official listing pagination loop or safety ceiling")
        seen.add(url)
        content = read(url)
        for job in direct_board_jobs(content, config, institution, today, include_expired=True, page_url=url):
            jobs[job["url"]] = job
        selector = config.get("next_selector")
        node = BeautifulSoup(content, "html.parser").select_one(selector) if selector else None
        url = safe_url(urljoin(url, node["href"]), base.hostname) if node and node.get("href") else None
        if url and urlsplit(url).path != base.path:
            raise ValueError("Official pagination changed listing paths")
    return list(jobs.values())


def charite_jobs(read, config, today):
    """Use the public search form, counting distinct results per query."""
    jobs = {}
    for term in ("PhD", "Doktorand", "doctoral", "Promotionsstelle"):
        seen = set()
        for page in range(1, 21):
            url = config["url"] + "?" + urlencode({
                "tx_kesearch_pi1[sword]": term, "tx_kesearch_pi1[page]": page,
            })
            soup = BeautifulSoup(read(url), "html.parser")
            total = soup.select_one(".result_txt strong")
            empty = soup.select_one(".col-8 > p")
            if not total and not seen and empty and "Leider gibt es keine Stellenangebote" in empty.get_text():
                break
            if not total or not total.get_text(strip=True).isdigit():
                raise ValueError(f"Unknown Charité search result for {term}")
            before = len(seen)
            for link in soup.select('.result-list-item a[href^="/stellenangebote/detail/"]'):
                title = link.select_one("h2")
                if not title:
                    raise ValueError("Missing Charité vacancy title")
                seen.add(link["href"])
                link.clear()
                link.append(title)
                for job in direct_board_jobs(str(link), {**config, "link_selector": "a"},
                                             config, today, include_expired=True):
                    jobs[job["url"]] = job
            if len(seen) == int(total.get_text(strip=True)):
                break
            if len(seen) == before:
                raise ValueError(f"Incomplete Charité search for {term}")
        else:
            raise ValueError("Charité pagination limit")
    return list(jobs.values())


def board_jobs(read, config, record, today):
    if config.get("adapter") == "charite":
        return charite_jobs(read, config, today)
    if config.get("adapter") == "bite_jobs":
        return bite_board_jobs(read, config, record, today)
    return read_direct_board(read, config, record, today)


def selected_board(data_dir, key, budget):
    """Refresh a single configured board without replacing national discovery state."""
    options = _config(data_dir)
    read = PublicReader()
    today = dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    if key in options["boards"]:
        config = options["boards"][key]
        record = parse_hrk(read(HRK))[0].get(key)
        if not record:
            raise ValueError(f"Unknown HRK ID: {key}")
    elif key in options["other_boards"]:
        config = options["other_boards"][key]
        record = {**config, "homepage": config["url"]}
    else:
        raise ValueError(f"Unconfigured German board: {key}")
    jobs = board_jobs(read, config, record, today)
    for job in jobs:
        job["_publisher_host"] = publisher_host(job["url"], record, config)
    checks, _ = german_vacancy_checks.check_university_ads(
        jobs, read, budget, {}, today, normalized, calendar_date)
    apply_listing_info(jobs, checks)
    return jobs, checks


def apply_listing_info(jobs, checks):
    for job in jobs:
        evidence = checks.get(job["job_id"], {})
        if evidence.get("subjects"):
            job["_subjects"] = evidence["subjects"]
        if evidence.get("posted"):
            job["_posted"] = evidence["posted"]


def _config(data_dir):
    base = Path(__file__).with_name("de-university-sources.json")
    local = Path(data_dir) / "de-university-sources.local.json"
    combined = {"aliases": {}, "boards": {}, "manual": {}, "publisher_hosts": {},
                "other_boards": {}, "medical_centres": {}, "original_links": {}, "original_match_titles": {}}
    for path in (base, local):
        if path.exists():
            settings = json.loads(path.read_text(encoding="utf-8"))
            for group in combined:
                combined[group].update(settings.get(group, {}))
    return combined


def publisher_host(job_url, institution, board=None, *, trusted_hosts=()):
    target = urlsplit(safe_url(job_url)).hostname
    if target in trusted_hosts:
        return target
    domains = {
        (urlsplit(institution["homepage"]).hostname or "").removeprefix("www."),
        ((urlsplit(board["url"]).hostname or "").removeprefix("www.") if board else ""),
        (board.get("posting_host", "") if board else ""),
    } - {""}
    return target if any(target == h or target.endswith("." + h) for h in domains) else None


def run(data_dir, *, max_pages=0, verify_details=0, verify_official=0, reader=None,
        today=None, known_ids=None, last_checks=None, previous_ads=(), tracked_ids=(),
        detail_attempts=None, detail_excluded=(), detail_outcomes=None, incomplete_ids=(),
        employer_hosts=(), missing_description_only=False):
    """Keep distinct counts for official roster, aggregate discovery and direct verification."""
    read = reader or PublicReader()
    today = today or dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    known_ids = known_ids or {}
    tracked_ids = set(tracked_ids) | set(known_ids)
    detail_attempts = detail_attempts or {}
    incomplete_ids = set(incomplete_ids)
    employer_hosts = set(employer_hosts)
    checked_at = dt.datetime.now(dt.timezone.utc).isoformat()
    options = _config(data_dir)
    roster_url = HRK
    institutions, malformed = parse_hrk(read(roster_url))
    failures, aggregated, direct = [], [], []
    counts = Counter()
    discovered = {}
    centres = {}
    employers = dict(institutions)
    try:
        profiles = parse_directory(read(DIRECTORY))
        counts["german_aggregator_profiles"] = len(profiles)
        # Separate employers, including joint university hospitals, are not extra HRK schools.
        aliases = dict(options["aliases"])
        for profile in profiles:
            path = urlsplit(profile["url"]).path
            slug = path.rstrip("/").split("/")[-1]
            host = options.get("medical_centres", {}).get(slug)
            if not host or not profile["name"] or path in aliases:
                continue
            aliases[path] = slug
            centres[slug] = {
                "institution": profile["name"], "short_name": profile["short"], "official_alias": "",
                "city": profile["city"], "homepage": "https://" + host,
                "aggregate_candidates": 0, "primary_links": 0,
            }
        employers.update(centres)
        companies, line_counts = institution_lookup(employers, profiles, aliases)
        counts.update(line_counts)
        url, seen_pages = BOARD, set()
        while url and (max_pages == 0 or len(seen_pages) < max_pages):
            if url in seen_pages or len(seen_pages) >= 100:
                raise ValueError("Pagination loop or safety ceiling reached")
            rows, next_url, card_counts = parse_listing_page(read(url), companies, today, include_expired=True)
            seen_pages.add(url)
            counts["aggregate_pages"] += 1
            counts.update(card_counts)
            for key, number, title, link, deadline, posted, subjects in rows:
                job_id = "academicde_" + number
                if deadline and deadline < today and job_id not in tracked_ids:
                    continue
                discovered.setdefault(job_id, (key, title, link, deadline, posted, subjects))
            url = next_url
        counts["aggregate_truncated"] = int(bool(url))
    except (OSError, ValueError) as err:
        failures.append(f"Aggregate directory/board: {err}")
        counts["aggregate_truncated"] = 1

    if counts["aggregate_truncated"]:
        # A partial scan provides no evidence about records on unread pages.
        next_attempts = dict(detail_attempts)
        next_outcomes = dict(detail_outcomes or {})
        excluded = set(detail_excluded)
    else:
        next_attempts = {key: value for key, value in detail_attempts.items() if key in discovered}
        next_outcomes = {key: value for key, value in (detail_outcomes or {}).items() if key in discovered}
        excluded = set(detail_excluded).intersection(discovered)
    for job_id in sorted(discovered, key=lambda key: detail_attempts.get(key, "")):
        key, title, link, deadline, posted, subjects = discovered[job_id]
        record = employers[key]
        domain = (urlsplit(record["homepage"]).hostname or "").removeprefix("www.")
        trusted = options.get("publisher_hosts", {}).get(domain, ())
        excerpt = ""
        publisher_title = None
        orig = known_ids.get(job_id, "")
        try:
            orig = safe_url(orig) if orig else ""
        except ValueError:
            orig = ""
        override = options.get("original_links", {}).get(job_id)
        if override:
            try:
                if publisher_host(override, record, options["boards"].get(key), trusted_hosts=trusted):
                    orig = safe_url(override)
                    candidate_title = options.get("original_match_titles", {}).get(job_id)
                    if isinstance(candidate_title, str) and len(normalized(candidate_title)) >= 25:
                        publisher_title = candidate_title
                    next_outcomes[job_id] = "original_link"
                else:
                    failures.append(f"{job_id}: ignored original-link override on an untrusted host")
            except ValueError:
                failures.append(f"{job_id}: ignored invalid original-link override")
        if not orig and (not deadline or deadline >= today) and counts["detail_requests"] < verify_details:
            counts["detail_requests"] += 1
            next_attempts[job_id] = checked_at
            try:
                result = read_original(read(link), today, record["homepage"],
                                       include_expired=True, trusted_hosts=trusted)
            except (OSError, ValueError) as err:
                counts["details_failed"] += 1
                next_outcomes[job_id] = "detail_failed"
                failures.append(f"{job_id}: {err}")
                if isinstance(err, HTTPError) and err.code in (403, 429, 503):
                    verify_details = 0
            else:
                if result is None:
                    counts["details_excluded_after_check"] += 1
                    excluded.add(job_id)
                    next_outcomes[job_id] = "outside_germany"
                else:
                    excluded.discard(job_id)
                    orig, exact_deadline, excerpt = result
                    deadline = exact_deadline or deadline
                    next_outcomes[job_id] = "original_link" if orig else "no_usable_original_link"
        if job_id in excluded or (deadline and deadline < today and job_id not in tracked_ids):
            continue
        original = bool(orig and orig != link and urlsplit(orig).hostname != "akademische-jobs.de")
        if not deadline or deadline >= today:
            record["aggregate_candidates"] += 1
            record["primary_links"] += int(original)
        aggregated.append({
            "_listing_url": link,
            "_posted": posted.isoformat() if posted else None,
            "_subjects": ", ".join(dict.fromkeys(subjects)),
            "_publisher_title": publisher_title,
            "_publisher_host": publisher_host(orig, record, options["boards"].get(key),
                                              trusted_hosts=trusted) if original else None,
            "job_id": job_id, "title": title, "url": orig or link, "source": SOURCE,
            "institution": record["institution"], "location": f'{record["city"]}, Germany',
            "deadline": deadline.isoformat() if deadline else None, "needs_full_description": True,
            "description": excerpt,
        })

    counts["aggregate_without_original"] = sum(
        job["url"] == job["_listing_url"] and (not job["deadline"] or job["deadline"] >= today.isoformat())
        for job in aggregated
    )

    for key, note in options["manual"].items():
        if key in institutions:
            institutions[key]["manual_check"] = note

    other_boards = {}
    for key, config in options.get("other_boards", {}).items():
        other_boards[key] = {"institution": config["institution"], "city": config["city"],
                             "homepage": config["url"], "official_board_error": ""}
    for key, config in {**options["boards"], **options.get("other_boards", {})}.items():
        if key not in institutions and key not in other_boards:
            failures.append(f"Official board {key}: HRK ID not found in current directory")
            continue
        record = other_boards.get(key) or institutions[key]
        record["official_board"] = config["url"]
        try:
            listing = board_jobs(read, config, record, today)
        except (OSError, ValueError) as err:
            record["official_board_status"] = "unavailable"
            record["official_board_error"] = str(err)
            failures.append(f"Official board {record['institution']}: {err}")
            continue
        record["official_board_status"] = "reached_listing"
        listing = [j for j in listing if not j["deadline"] or j["deadline"] >= today.isoformat()
                   or j["job_id"] in tracked_ids]
        record["direct_candidates"] = sum(not j["deadline"] or j["deadline"] >= today.isoformat() for j in listing)
        for job in listing:
            job["_publisher_host"] = publisher_host(job["url"], record, config)
        direct.extend(listing)

    employer_checks = {}
    if verify_official:
        last_checks = last_checks or {}
        current = {job["url"] for job in direct + aggregated}
        known_institutions = {row["institution"]: (key, row) for key, row in employers.items()}
        prior_jobs = []
        for job in previous_ads:
            if job["url"] in current or job["institution"] not in known_institutions:
                continue
            if missing_description_only and job["job_id"] not in incomplete_ids:
                continue
            key, row = known_institutions[job["institution"]]
            domain = (urlsplit(row["homepage"]).hostname or "").removeprefix("www.")
            trusted = options.get("publisher_hosts", {}).get(domain, ())
            try:
                host = publisher_host(job["url"], row, options["boards"].get(key), trusted_hosts=trusted)
            except ValueError:
                continue
            if host and (not employer_hosts or host in employer_hosts):
                prior_jobs.append({**job, "_publisher_host": host})
        # Reserve a small bounded share to re-check links that dropped out of listings.
        previous_budget = min(len(prior_jobs), max(1, verify_official // 4)) if prior_jobs else 0
        if verify_official > 1:
            previous_budget = min(previous_budget, verify_official - 1)
        elif direct or aggregated:
            previous_budget = 0
        blocked_hosts = set()
        previous, previous_totals = german_vacancy_checks.check_university_ads(
            prior_jobs, read, previous_budget, last_checks, today, normalized, calendar_date, blocked_hosts,
        )
        # A platform title may append a campus or strip part of the employer title.
        direct_urls = {job["url"] for job in direct if job["_publisher_host"]}
        fresh, fresh_totals = german_vacancy_checks.check_university_ads(
            [j for j in direct + aggregated if (j["source"] == DIRECT_SOURCE or j["url"] not in direct_urls)
             and (missing_description_only or not j["deadline"]
                                                or j["deadline"] >= today.isoformat())
             and (not employer_hosts or j["_publisher_host"] in employer_hosts)
             and (not missing_description_only or j["job_id"] in incomplete_ids)],
            read, verify_official - len(previous), last_checks, today, normalized, calendar_date,
            blocked_hosts, incomplete_ids=incomplete_ids,
        )
        employer_checks = {**previous, **fresh}
        counts.update({f"official_ad_{key}": val for key, val in
                       (Counter(previous_totals) + Counter(fresh_totals)).items()})
    apply_listing_info(direct + aggregated, employer_checks)
    counts["employer_descriptions_fetched"] = sum(bool(x.get("description")) for x in employer_checks.values())
    counts["employer_pdf_descriptions_fetched"] = sum(
        bool(x.get("description")) and x.get("format") == "pdf" for x in employer_checks.values()
    )
    metadata = {
        "checked_at": checked_at,
        "roster_source": roster_url, "aggregator_directory": DIRECTORY,
        "roster_entries": len(institutions), "raw_nonrecord_rows": malformed,
        "doctoral_rights": dict(Counter(x["doctoral_rights"] for x in institutions.values())),
        "institution_types": dict(Counter(x["kind"] for x in institutions.values())),
        "counts": dict(counts), "failures": failures,
        "employer_checks": employer_checks,
        "employer_hosts_filter": sorted(employer_hosts),
        "detail_attempts": next_attempts,
        "detail_outcomes": next_outcomes,
        "detail_excluded": sorted(excluded),
        "other_boards": list(other_boards.values()),
        "medical_centres": list(centres.values()),
        "institutions": list(institutions.values()),
    }
    for row in institutions.values():
        row["search_tier"] = search_tier(row, metadata)
    return aggregated, direct, metadata


def write_report(data_dir, result):
    path = Path(data_dir) / "de-coverage.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    path_csv = path.with_suffix(".csv")
    temp_csv = path.with_suffix(".csv.tmp")
    rows = result["institutions"]
    with temp_csv.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    temp_csv.replace(path_csv)


def coverage_summary(report, output=None):
    output = output or sys.stdout
    institutions = report["institutions"]
    groups = [
        ("All HRK institutions", institutions),
        ("HRK universities", [x for x in institutions if x["kind"] == "Universitäten"]),
        ("Doctoral rights (general/limited)", [x for x in institutions if x["doctoral_rights"] in {"yes", "limited"}]),
    ]
    print(f"Germany coverage audit: {report['checked_at']} (UTC)", file=output)
    for label, rows in groups:
        profile = sum(bool(x["aggregator_profile"]) for x in rows)
        actual = sum(bool(x["aggregate_candidates"] or x["direct_candidates"]) for x in rows)
        official = sum(x["official_board_status"] == "reached_listing" for x in rows)
        prim = sum(bool(x["primary_links"]) for x in rows)
        manual = sum(bool(x["manual_check"]) for x in rows)
        tiers = Counter(search_tier(x, report) for x in rows)
        active = tiers["official_board"] + tiers["aggregate_board"]
        print(f"{label}: {len(rows)} roster / {profile} matched profiles / {active} with completed automated search routes / {tiers['aggregate_partial']} partial aggregate routes / {tiers['manual']} manual routes / {actual} with PhD candidates / {prim} with aggregate original links / {official} official boards checked / {manual} manual notes", file=output)
    print(f'HRK doctorate rights: {report["doctoral_rights"]}; cooperative routes not in this download.', file=output)
    print(f'Board pages read: {report["counts"].get("aggregate_pages", 0)}; '
          f'pagination incomplete: {bool(report["counts"].get("aggregate_truncated"))}; '
          f'failures: {len(report["failures"])}.', file=output)
    detail_counts = {k.removeprefix("official_ad_"): v for k, v in report["counts"].items()
                     if k.startswith("official_ad_")}
    if detail_counts:
        outcomes = ", ".join(f"{key}={value}" for key, value in sorted(detail_counts.items()))
        print(f"University ad checks (bounded): {outcomes}.", file=output)
    if "aggregate_without_original" in report["counts"]:
        counts = report["counts"]
        print(f"Automatic enrichment: {counts.get('detail_requests', 0)} aggregate detail requests; "
              f"{counts['aggregate_without_original']} current aggregate records still without a publisher link; "
              f"{counts.get('employer_descriptions_fetched', 0)} employer descriptions retrieved "
              f"({counts.get('employer_pdf_descriptions_fetched', 0)} PDFs).", file=output)
    print("A profile match is not proof of complete vacancies. A zero-hit school is not proof of no vacancies.", file=output)


def search_tier(row, report):
    """Derive a current-run tier for coverage reports created by older releases."""
    if "search_tier" in row:
        return row["search_tier"]
    if row["official_board_status"] == "reached_listing":
        return "official_board"
    if not row["aggregator_profile"]:
        return "manual"
    counts = report["counts"]
    if not counts.get("aggregate_truncated"):
        return "aggregate_board"
    return "aggregate_partial" if counts.get("aggregate_pages") else "manual"


_START = re.compile(
    r"\b(?:start(?:ing)? date|expected start|starts?|starting|beginning|commencing|as of|"
    r"eintrittsdatum|eintrittstermin|beginn|stellenantritt|einstellungstermin|zum|ab)"
    r"\s*[:–-]?\s*(?:dem |ist |is |on |from |in |at the |zum )?"
    r"(\d{1,2}\.\d{1,2}\.20\d\d|20\d\d-\d\d-\d\d|"
    r"(?:approx\. |\d{1,2}\.? )?(?:jan\w*|feb\w*|märz|march|april|may|mai|jun[ie]|jul[yi]|august|"
    r"september|o[kc]tober|november|de[cz]ember),? (?:\d{1,2},? )?20\d\d|"
    r"as soon as possible|earliest possible date|nächstmöglichst|anfang 20\d\d|"
    r"(?:nächst|frühest)möglich(?:en (?:zeitpunkt|termin))?|sofort)\b", re.I)
_TERM = re.compile(
    r"\b(?:for (?:a (?:period|duration) of )?|duration(?: of)?[: ]+(?:fixed-term, )?|"
    r"fixed term of |initially limited to |befristet \(|befristung: |befristeter vertrag über |"
    r"promotionsstellen über |zeitraum von |(?:für|auf) (?:die dauer von |zunächst )?|laufzeit(?: von)?[: ]+)"
    r"((?:maximal |bis zu )?(?:\d{1,2}(?:[.,]\d)?|two|three|four|five|zwei|drei|vier|fünf)"
    r"[ -](?:months?|years?|jahre?n?|monate?n?))\b", re.I)
_RESEARCH = re.compile(
    r"\b(?:in (?:this|your) (?:phd |research )?project|the aim of (?:this|the) (?:phd |research )?project|"
    r"your (?:research|tasks|project|responsibilities)|the (?:phd candidate|successful candidate) will|"
    r"im rahmen (?:des|dieses) (?:promotions|forschungs)?projekt\w*|in (?:diesem|ihrem) projekt|"
    r"die stelle ist teil|ziel (?:des|dieses) (?:promotions|forschungs)?projekt\w*|"
    r"ihre aufgaben|aufgabenbeschreibung|forschungsthema|projektbeschreibung)\b", re.I)
_INDUSTRY = re.compile(
    r"\b(?:industrial (?:ph\.?d\.?|doctorate)|industriepromotion|industry partners?|industrial partners?|"
    r"industriepartner\w*|in (?:collaboration|cooperation) with (?:the )?industry|"
    r"(?:kooperation|zusammenarbeit) mit (?:der industrie|[^.]{1,60} GmbH))\b", re.I)


_SHORT_TERM = re.compile(r"(?:one|two|een|één|twee|zwei|1|2|1[.,]5|2[.,]5)[ -](?:year|jaar|jahr)|(?:6|12|18|24|30)[ -](?:month|maand|monat)", re.I)
_EXTENSION = re.compile(r"exten(?:d|sion)|renew|verleng|resterende|verlänger|weiterbeschäftig|insgesamt", re.I)


def contract_term(duration, following):
    """Mark a short first contract whose ad goes on to mention an extension."""
    if _SHORT_TERM.match(duration) and _EXTENSION.search(following[:160]):
        return "initial " + duration
    return duration


def overview(job, listing=None):
    """Extract evidence for quick screening without filling gaps with guesses."""
    listing = listing or {}
    title = job["title"] or ""
    body = " ".join((job["description"] or "").split())
    text = title + " " + body
    start = None
    for hit in _START.finditer(text):
        context = text[max(0, hit.start()-25):hit.start()]
        if re.search(r"(?:bis|deadline|bewerbungsfrist|bewerbungsschluss|apply by|end date)[: ]*$", context, re.I):
            continue
        value = hit[1]
        day = calendar_date(value)
        start = day.isoformat() if day else value
        break
    term = _TERM.search(text)
    end = re.search(r"bis zum \d{1,2}\.\d{1,2}\.20\d\d befristet|befristet bis (?:zum )?\d{1,2}\.\d{1,2}\.20\d\d", text, re.I)
    cooperation = _INDUSTRY.search(text)
    summary = body.removeprefix(title).strip(" -:|")
    focus = _RESEARCH.search(summary)
    if focus and len(summary) - focus.start() > 100:
        summary = summary[focus.start():]
    return {
        "country": "Germany", "subjects": listing.get("subjects") or None,
        "posted": listing.get("posted"), "start": start,
        "duration": (contract_term(term[1], text[term.end():]) if term
                     else (end[0] if end else None)),
        "industry_signal": cooperation[0] if cooperation else None,
        "summary": (summary[:260] + ("…" if len(summary) > 260 else "")) or None,
        "listing_url": listing.get("url") or job["url"],
    }
