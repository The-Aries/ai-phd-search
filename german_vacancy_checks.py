"""Conservative checks of ads already discovered in public German sources."""

import re
import shutil
import subprocess
from collections import Counter, defaultdict, deque
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urljoin, urlsplit

from bs4 import BeautifulSoup

import germany


# An explicit application-deadline field, not arbitrary job dates or start dates.
DEADLINE = re.compile(
    r"\b(?:Bewerbungsfrist|Bewerbungsschluss|Bewerbungsende|Frist|application deadline|deadline for applications|apply (?:by|no later than)|"
    r"bitte bewerben Sie sich bis(?: spätestens)?|Bewerbung(?:en)? bis|applications? (?:by|until))"
    r"\s*[:\-–]?\s*(?:bis(?: zum)?\s+|zum\s+|(?:is|was)\s+)?"
    r"(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.?\s+[^\W\d_]+\s+\d{4}|"
    r"[^\W\d_]+\s+\d{1,2},?\s+\d{4})", re.I,
)


def deadline_from_text(text, calendar_date):
    match = DEADLINE.search(text)
    return calendar_date(match[1]) if match else None


CLOSED = re.compile(
    r"applications? (?:are|is) (?:now )?closed|no longer accepting applications|"
    r"die Bewerbungsfrist (?:ist )?(?:bereits )?abgelaufen|"
    r"(?:diese|die) (?:Stelle|Stellenausschreibung) ist nicht mehr verfügbar",
    re.I,
)


HTML_LAYOUTS = {
    "jobs.tum.de": ("main .job-hero h1", "main article", "main"),
    "jobs.mytum.de": ("#news-content h1, #news-content h2", "#news-content", None),
    "job-portal.lmu.de": (".__bjp-jobofferWrapper h1", ".__bjp-jobofferWrapper", None),
    "ovgu.b-ite.careers": (".__bjp-jobofferWrapper h1", ".__bjp-jobofferWrapper", None),
    "recruitingapp-5456.de.umantis.com": (".publTitle h1", ".wrapper .content", None),
    "www.uni-due.de": (".card-body p", ".card-body.textpicBanner", None),
    "mhh.jobs.hr.cloud.sap": (".jobColumnOne .joblayouttoken", ".jobColumnOne", None),
    "careers.uni-stuttgart.de": ("h1", "#jobDisplay", None),
    "uni-freiburg.de": ("main#main-content h1", "main#main-content", None),
    "www.rwth-aachen.de": ("main#main .main-headline h1", "main#main", None),
    "www.leuphana.de": ("main .news h1", "main .news .col-16.col-lg-12", None),
    "www.uni-hannover.de": (".luhjobs.singleview h1, .luhjobs.singleview h2", ".luhjobs.singleview", None),
    "www.uni-bayreuth.de": ("main section h1, main section h2", "main .col-12.col-lg-8", None),
}
DRESDEN_HOST = "www.verw.tu-dresden.de"
PDF_REFERENCE_PATTERNS = {
    "jobportal.uni-koeln.de": r"\bWiss\d{4}-\d{2}\b",
    "www.th-rosenheim.de": r"\b20\d{2}-\d{3}\b",
    "www.uni-saarland.de": r"\bW\d{4}\b",
    "tu-freiberg.de": r"\bMultiMAM-\d{9}\b",
}


def is_application_form(url):
    parts = urlsplit(url)
    if parts.hostname != "stellenausschreibungen.uni-wuppertal.de" or parts.path != "/qisserver/rds":
        return False
    fields = parse_qs(parts.query)
    return ("bwmapplication" in fields.get("moduleParameter", ())
            or "bwm/bewerbung.vm" in fields.get("next", ()))


def _is_pdf(payload):
    return isinstance(payload, bytes) and payload.lstrip().startswith(b"%PDF-")


def _read_pdf(payload, title, today, normalize, calendar_date, *, identified=False, host=None):
    tool = shutil.which("pdftotext")
    if not tool:
        return {"result": "manual_pdf", "reason": "pdftotext_unavailable"}
    try:
        output = subprocess.run(
            [tool, "-enc", "UTF-8", "-l", "13", "-", "-"], input=payload,
            capture_output=True, timeout=8, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {"result": "manual_pdf", "reason": "pdf_extraction_failed"}
    if len(output) > 250_000 or output.count(b"\f") >= 13:
        return {"result": "manual_pdf", "reason": "pdf_exceeds_extraction_limit"}
    pages = output.decode("utf-8", "replace").removesuffix("\f").split("\f")
    if any(len(" ".join(page.split())) < 32 for page in pages):
        return {"result": "manual_pdf", "reason": "pdf_page_without_readable_text"}
    description = "\n\n".join(page.strip() for page in pages)
    compact = " ".join(re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", description).split())
    if len(compact) < 160:
        return {"result": "manual_pdf", "reason": "pdf_insufficient_text"}
    if not identified:
        expected = normalize(title)
        document = normalize(compact)
        anchors = [expected] if expected else []
        if host == "www.isw.uni-stuttgart.de" and " im bereich " in expected:
            subject = expected.split(" im bereich ", 1)[1]
            if len(subject) >= 25:
                anchors.append(subject)
        if host == "jobportal.uni-koeln.de" and " economics of energy " in expected:
            anchors.append(expected.split(" economics of energy ", 1)[0])
        pattern = PDF_REFERENCE_PATTERNS.get(host)
        reference = re.search(pattern, title, re.I) if pattern else None
        reference_found = reference and f" {normalize(reference[0])} " in f" {document} "
        if not reference_found and not any(anchor in document for anchor in anchors):
            return {"result": "manual_pdf", "reason": "pdf_title_mismatch"}
    if CLOSED.search(compact):
        return {"result": "applications_closed"}
    return {**_result(deadline_from_text(compact, calendar_date), today, description), "format": "pdf"}


def _dresden_document(soup, url):
    parts = urlsplit(url)
    if parts.hostname != DRESDEN_HOST or parts.path.lower() != "/stellaus/stelle.asp":
        return None
    ids = parse_qs(parts.query).get("id", [])
    if len(ids) != 1 or not ids[0].isdigit():
        return None
    label = re.compile(rf"(?:Vacancy ID|Stellenausschreibung(?:snummer|\s+ID)?)\s*:?\s*{ids[0]}", re.I)
    if not any(label.fullmatch(h.get_text(" ", strip=True)) for h in soup.select("h1, h2, h3")):
        return None
    links = set()
    for link in soup.select("a[href]"):
        target = urlsplit(urljoin(url, link["href"]))
        files = parse_qs(target.query).get("file", [])
        if (target.scheme == "https" and target.netloc == DRESDEN_HOST
                and target.path.lower() == "/stellaus/download.asp"
                and len(files) == 1 and files[0].lower().endswith(".pdf")):
            query = quote(target.query, safe="=&%+")
            links.add(target._replace(query=query, fragment="").geturl())
    return links.pop() if len(links) == 1 else None


def identify_official(payload, title, today, normalize, calendar_date, *, url="", read=None):
    """Only assert availability where the original ad gives a recognizable deadline."""
    host = urlsplit(url).hostname
    if _is_pdf(payload):
        return _read_pdf(payload, title, today, normalize, calendar_date, host=host)
    soup = BeautifulSoup(payload, "html.parser")
    if any(normalize(h.get_text(" ", strip=True)) == "making sure you re not a bot" for h in soup.select("h1")):
        return {"result": "access_restricted", "reason": "publisher_browser_challenge"}
    document = _dresden_document(soup, url) if host == DRESDEN_HOST and read else None
    if document:
        try:
            # The vacancy wrapper established identity. The same-host download
            # may redirect from its handler to the actual document.
            pdf = read(document, host)
        except (OSError, ValueError):
            result = {"result": "manual_pdf", "reason": "linked_pdf_unavailable"}
        else:
            result = (_read_pdf(pdf, title, today, normalize, calendar_date, identified=True) if _is_pdf(pdf)
                      else {"result": "manual_pdf", "reason": "linked_document_not_pdf"})
        if result["result"] == "manual_pdf" and soup.body:
            text = soup.body.get_text("\n", strip=True)
            compact = " ".join(text.split())
            if (len(compact) >= 800 and re.search(r"\b(Aufgaben|Responsibilities|Requirements|Voraussetzungen)\b", compact, re.I)
                    and re.search(r"\b(Bewerbung|Apply|Application)\b", compact, re.I)):
                html_deadline = deadline_from_text(compact, calendar_date)
                result = {**_result(html_deadline, today, text), "format": "html", "reason": result["reason"]}
        return {**result, "document_url": document}
    expected = normalize(title)
    if host == "stellenausschreibungen.uni-wuppertal.de" and not is_application_form(url):
        heading = soup.select_one(".sva_sas_detailpage_short_desc")
        summary = soup.select_one(".content_max_portal_qis")
        if heading and summary and expected and normalize(heading.get_text(" ", strip=True)) == expected:
            return _result(deadline_from_text(summary.get_text(" ", strip=True), calendar_date), today)
    layout = HTML_LAYOUTS.get(host)
    if layout and expected:
        heading, body, dates = layout
        content = soup.select_one(body)
        headings = [normalize(h.get_text(" ", strip=True)) for h in soup.select(heading)]
        if content and _layout_identity_matches(host, url, expected, headings, content, normalize):
            text = content.get_text("\n", strip=True)
            if len(text) >= 160:
                date_scope = soup.select_one(dates) if dates else content
                labels = " ".join(date_scope.stripped_strings)
                if CLOSED.search(labels):
                    return {"result": "applications_closed"}
                deadline = deadline_from_text(labels, calendar_date)
                if not deadline:
                    for posting in germany._job_postings(payload):
                        if normalize(str(posting.get("title") or "")) == expected:
                            deadline = calendar_date(posting.get("validThrough"))
                            if deadline:
                                break
                return {**_result(deadline, today, text), "format": "html"}
    for record in germany._job_postings(payload):
        raw_title = BeautifulSoup(str(record.get("title") or ""), "html.parser").get_text(" ", strip=True)
        if not raw_title or normalize(raw_title) != normalize(title):
            continue
        deadline = calendar_date(record.get("validThrough")) if isinstance(record.get("validThrough"), str) else None
        desc = BeautifulSoup(str(record.get("description") or ""), "html.parser").get_text("\n", strip=True)
        if CLOSED.search(desc):
            return {"result": "applications_closed"}
        if not deadline:
            deadline = deadline_from_text(desc, calendar_date)
        if host == "karriere.charite.de":
            labels = {}
            for node in soup.select("p"):
                text = " ".join(node.stripped_strings)
                for label in ("Fachgebiet", "Eintrittsdatum"):
                    if text.startswith(label):
                        labels[label] = text[len(label):].strip()
            date = calendar_date(record.get("datePosted"))
            detail = [s for s in soup.stripped_strings if "bis zum" in s and "befristet" in s]
            if labels.get("Eintrittsdatum"):
                detail.insert(0, "Eintrittsdatum: " + labels["Eintrittsdatum"])
            return {**_result(deadline, today, "\n".join([desc, *detail])),
                    "subjects": labels.get("Fachgebiet"), "posted": date.isoformat() if date else None}
        return _result(deadline, today, desc)
    content = soup.select_one("main article, main [itemprop=description]") or soup.select_one("main")
    if not content:
        return {"result": "not_verified"}
    titles = content.select("h1, h2")
    if not expected or not any(normalize(h.get_text(" ", strip=True)) == expected for h in titles):
        return {"result": "not_verified"}
    content_text = content.get_text(" ", strip=True)
    if CLOSED.search(content_text):
        return {"result": "applications_closed"}
    description = content.get_text("\n", strip=True) if content.name == "article" else ""
    return _result(deadline_from_text(content_text, calendar_date), today, description)


def _layout_identity_matches(host, url, expected, headings, content, normalize):
    if expected in headings:
        return True
    if host == "ovgu.b-ite.careers":
        return " application" in expected and any(
            len(published) >= 50 and expected.startswith(published + " faculty ") for published in headings
        )
    if host == "www.uni-bayreuth.de" and len(headings) >= 2:
        return expected.removesuffix(" bewerbungsfrist") == " ".join(headings[:2])
    if host == "www.uni-due.de":
        if len(expected) >= 35 and any(published.startswith(expected + " tv l ") for published in headings):
            return True
        parts = urlsplit(url)
        references = parse_qs(parts.query).get("kennziffer", [])
        if (parts.path == "/karriere/stelle.php" and len(references) == 1
                and re.fullmatch(r"\d{2,5}-\d{2}", references[0])):
            code = normalize(references[0])
            return f"kennziffer {code} " in f"{normalize(content.get_text(' ', strip=True))} "
    return False


def _result(deadline, today, description=""):
    return {
        "result": (
            "deadline_passed" if deadline and deadline < today else
            "verified_open" if deadline else "official_page_no_deadline"
        ),
        "deadline": deadline.isoformat() if deadline else None,
        "description": description,
    }


def check_university_ads(jobs, read, budget, last_checks, today, normalize, calendar_date,
                         blocked_hosts=None, *, incomplete_ids=()):
    """Check only the verified publisher domains prepared by the directory adapter."""
    eligible = {job["job_id"]: job for job in jobs if job.get("_publisher_host")}
    # Round-robin publisher hosts so a large single board cannot consume the budget.
    # Within each host, recheck least recently probed ads, then prefer explicit listings.
    def oldest(job):
        return (last_checks.get(job["url"], ""), job.get("deadline") or "9999-12-31",
                job["source"] != "german_university", job["job_id"])

    def across_hosts(items):
        by_host = defaultdict(deque)
        for job in sorted(items, key=oldest):
            by_host[job["_publisher_host"]].append(job)
        queues = deque(by_host.values())
        while queues:
            next_host = queues.popleft()
            yield next_host.popleft()
            if next_host:
                queues.append(next_host)

    def scheduled_checks():
        if budget < 2:
            yield from across_hosts(eligible.values())
            return
        enrichment, routine = [], []
        for job in eligible.values():
            lane = enrichment if job["job_id"] in incomplete_ids or not last_checks.get(job["url"]) else routine
            lane.append(job)
        queues = [across_hosts(enrichment), across_hosts(routine)]
        # Reserve routine rechecks even when the description backlog is large.
        while any(queues):
            for lane in (0, 1, 0, 0):
                if queues[lane] is None:
                    continue
                job = next(queues[lane], None)
                if job is None:
                    queues[lane] = None
                else:
                    yield job

    results, counts, seen_urls = {}, Counter(), set()
    if blocked_hosts is None:
        blocked_hosts = set()
    for job in scheduled_checks():
        if len(results) >= budget:
            break
        url, host = job["url"], job["_publisher_host"]
        if url in seen_urls or host in blocked_hosts:
            continue
        seen_urls.add(url)
        try:
            # Prevent a redirect to a different vacancy or generic page confirming this ad.
            if is_application_form(url):
                result = {"result": "application_form_only"}
            else:
                result = identify_official(
                    read(url, host, exact_path=True), job.get("_publisher_title") or job["title"],
                    today, normalize, calendar_date, url=url, read=read,
                )
        except HTTPError as err:
            if err.code in (404, 410) and err.geturl() == url:
                result = {"result": "removed" if err.code == 410 else "link_unavailable"}
            else:
                result = {"result": "check_failed", "reason": f"http_{err.code}"}
                if err.code in (403, 429, 503):
                    blocked_hosts.add(host)
        except (OSError, ValueError) as err:
            result = {"result": "check_failed", "reason": type(err).__name__}
        if result["result"] == "access_restricted":
            blocked_hosts.add(host)
        counts[result["result"]] += 1
        results[job["job_id"]] = {**result, "url": url}
    return results, dict(counts)
