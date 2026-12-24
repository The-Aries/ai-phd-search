import datetime as dt
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.client import IncompleteRead
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import ai_phd_search as app
import german_universities as de
from german_vacancy_checks import check_university_ads, identify_official
from test_german_universities import BOARD1, BOARD2, DIRECTORY, PAGE2, ROSTER

TODAY = dt.date(2026, 12, 23)
VACANCY = {
    "job_id": "academicde_1", "source": de.SOURCE, "title": "PhD Position",
    "url": "https://jobs.example.edu/vacancy", "_publisher_host": "jobs.example.edu",
    "description": "Discovered in a listing", "needs_full_description": True,
    "institution": "Universität Beispiel", "location": "Germany", "deadline": "2099-01-30",
}


def source_html(title="PhD Position", deadline="2099-01-31", description="<p>Updated official description.</p>"):
    return '<script type="application/ld+json">' + json.dumps({
        "@type": "JobPosting", "title": title, "description": description, "validThrough": deadline,
    }) + '</script>'


class GermanEvidenceTests(unittest.TestCase):
    def identify(self, body):
        return identify_official(body, VACANCY["title"], TODAY, de.normalized, de.calendar_date)

    def test_exact_ad_not_http_success_or_similar_related_ad(self):
        self.assertEqual(self.identify("<main>Job Portal</main>")["result"], "not_verified")
        self.assertEqual(self.identify(b"%PDF-1.7\n...")["result"], "manual_pdf")
        self.assertEqual(self.identify(source_html(title="Unrelated PhD Position"))["result"], "not_verified")
        self.assertEqual(self.identify(source_html())["result"], "verified_open")
        self.assertEqual(self.identify(source_html(deadline=None))["result"], "official_page_no_deadline")
        self.assertEqual(self.identify(source_html(deadline="2026-12-22"))["result"], "deadline_passed")
        self.assertEqual(self.identify(source_html(description="Applications are closed."))["result"], "applications_closed")
        self.assertEqual(self.identify("<main><h1>PhD Position</h1>Bewerbungsfrist: 31.01.2099</main>")["result"],
                         "verified_open")

    def test_distinguishes_removed_link_missing_failure_and_robots(self):
        for code, expected in ((410, "removed"), (404, "link_unavailable"), (429, "check_failed"), (503,"check_failed")):
            def read(url, host, *, exact_path):
                self.assertEqual(host, "jobs.example.edu")
                self.assertTrue(exact_path)
                raise HTTPError(url, code, "test", {}, None)
            checks, _ = check_university_ads([VACANCY], read, 1, {}, TODAY, de.normalized, de.calendar_date)
            self.assertEqual(checks[VACANCY["job_id"]]["result"], expected)
        self.assertIsNone(de.publisher_host("https://example.edu.attacker.example/vacancy",
                         {"homepage": "https://www.example.edu"}))
        self.assertIsNone(de.publisher_host("https://careers.unverified.example/vacancy",
                         {"homepage": "https://www.example.edu"}))

    def test_truncated_http_body_is_a_failed_check(self):
        reader = de.PublicReader(min_interval=0)
        with patch.object(reader.opener, "open") as opener:
            response = opener.return_value.__enter__.return_value
            response.read.side_effect = [b"User-agent: *\n", IncompleteRead(b"partial")]
            checks, counts = check_university_ads(
                [VACANCY], reader, 1, {}, TODAY, de.normalized, de.calendar_date,
            )
        self.assertEqual(checks[VACANCY["job_id"]]["result"], "check_failed")
        self.assertEqual(counts, {"check_failed": 1})

    def test_reads_german_and_english_named_deadlines_from_the_ad(self):
        for label in ("Bewerbungsschluss: 28. Februar 2099", "Apply by February 28, 2099"):
            result = self.identify(f"<main><article><h1>PhD Position</h1><p>{label}</p></article></main>")
            self.assertEqual(result["deadline"], "2099-02-28")
            self.assertIn(label, result["description"])

    def test_tum_job_uses_title_outside_article_and_full_publisher_body(self):
        body = "Responsibilities, applicant qualifications and working conditions. " * 4
        html = (f'<main><header class="job-hero"><h1>PhD Position</h1></header><article>{body}</article>'
                '<aside>Bewerbungsfrist: 31.01.2099</aside></main>')
        result = identify_official(html, "PhD Position", TODAY, de.normalized, de.calendar_date,
                                   url="https://jobs.tum.de/stellen/100-phd-position")
        self.assertEqual(result["format"], "html")
        self.assertEqual(result["description"], body.strip())
        self.assertEqual(result["deadline"], "2099-01-31")

    def test_tum_legacy_article_matches_vacancy_heading_and_deadline(self):
        body = "Responsibilities, applicant qualifications and working conditions. " * 4
        html = (f'<h1>Technical University of Munich</h1><div id="news-content"><h1>PhD Position</h1>'
                f'<p>{body}</p><p>The deadline for applications is 31 January 2099.</p></div>')
        result = identify_official(html, "PhD Position", TODAY, de.normalized, de.calendar_date,
                                   url="https://jobs.mytum.de/jobs/wissenschaftler/NewsArticle_20990101_120000.html")
        self.assertEqual(result["result"], "verified_open")
        self.assertEqual(result["deadline"], "2099-01-31")
        self.assertIn(body.strip(), result["description"])

    def test_application_form_is_not_fetched_as_an_advert(self):
        host = "stellenausschreibungen.uni-wuppertal.de"
        row = {**VACANCY, "url": f"https://{host}/qisserver/rds?moduleParameter=bwmapplication&jobadid=6350",
               "_publisher_host": host}
        def unexpected_read(*args, **kwargs):
            self.fail("An identified submission form should not be fetched")
        results, _ = check_university_ads([row], unexpected_read, 1, {}, TODAY, de.normalized, de.calendar_date)
        self.assertEqual(results[row["job_id"]]["result"], "application_form_only")

    def test_wuppertal_detail_checks_deadline_without_claiming_full_text(self):
        html = ('<div class="content_max_portal_qis"><div class="sva_sas_detailpage_short_desc">'
                'PhD Position</div><table><tr><th>Bewerbungsende</th><td>31.01.2099</td></tr></table></div>')
        result = identify_official(html, "PhD Position", TODAY, de.normalized, de.calendar_date,
                                   url="https://stellenausschreibungen.uni-wuppertal.de/qisserver/rds?next=DetailView.vm")
        self.assertEqual(result["deadline"], "2099-01-31")
        self.assertFalse(result["description"])

    def test_enrichment_does_not_starve_routine_publisher_rechecks(self):
        incomplete = [
            {**VACANCY, "job_id": f"incomplete-{number}", "url": f"https://jobs.example.edu/{number}"}
            for number in range(5)
        ]
        existing = {**VACANCY, "job_id": "routine", "url": "https://jobs.example.edu/routine"}
        checks, _ = check_university_ads(
            [*incomplete, existing], lambda *args, **kwargs: source_html(), 2,
            {existing["url"]: "2026-12-01T10:00:00+00:00"}, TODAY, de.normalized, de.calendar_date,
            incomplete_ids={j["job_id"] for j in incomplete},
        )
        self.assertIn("routine", checks)
        self.assertEqual(len(checks), 2)

    def test_browser_challenge_is_recognized_once_per_publisher(self):
        other = {**VACANCY, "job_id": "second", "url": "https://jobs.example.edu/second"}
        checks, outcomes = check_university_ads(
            [VACANCY, other], lambda *args, **kwargs: "<main><h1>Making sure you're not a bot!</h1></main>",
            2, {}, TODAY, de.normalized, de.calendar_date,
        )
        self.assertEqual(outcomes, {"access_restricted": 1})
        self.assertEqual(len(checks), 1)

    def test_rwth_named_ad_can_supply_full_text_from_a_main_without_article(self):
        html = ('<main id="main"><div class="main-headline"><h1>PhD Position</h1></div>'
                + '<p>Project, applicant qualifications and working conditions. </p>' * 5 + '</main>')
        result = identify_official(html, "PhD Position", TODAY, de.normalized, de.calendar_date,
                                   url="https://www.rwth-aachen.de/go/id/kbag/file/V000011684/")
        self.assertEqual(result["format"], "html")
        self.assertIn("working conditions", result["description"])

    def test_pdf_requires_title_or_an_identified_employer_wrapper(self):
        pdf = b"%PDF-1.7\n"
        ad = ("PhD Position\n" + "Responsibilities, qualifications and application instructions. " * 4
              + "\nBewerbung bis zum 31.01.2099")
        url = "https://www.verw.tu-dresden.de/StellAus/stelle.asp?id=13092"
        wrapper = '<h2>Stellenausschreibung ID 13092</h2><a href="/StellAus/download.asp?file=folder\\advert.pdf">PDF</a>'
        with patch("german_vacancy_checks.shutil.which", return_value="/test/pdftotext"), \
             patch("german_vacancy_checks.subprocess.run") as converter:
            converter.return_value.stdout = ad.encode() + b"\f"
            direct = self.identify(pdf)
            mismatch = identify_official(pdf, "Different position", TODAY, de.normalized, de.calendar_date)
            def read(link, host):
                self.assertIn("folder%5Cadvert.pdf", link)
                self.assertEqual(host, "www.verw.tu-dresden.de")
                return pdf
            linked = identify_official(wrapper, "Published listing title", TODAY, de.normalized,
                                       de.calendar_date, url=url, read=read)
            converter.return_value.stdout = ad.encode() + b"\f\f"
            image_page = self.identify(pdf)
        self.assertEqual(direct["format"], "pdf")
        self.assertEqual(direct["deadline"], "2099-01-31")
        self.assertEqual(mismatch["reason"], "pdf_title_mismatch")
        self.assertEqual(linked["format"], "pdf")
        self.assertIn("document_url", linked)
        self.assertEqual(image_page["result"], "manual_pdf")


class GermanLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        for key, value in {"DATA_DIR": self.directory.name, "DB_PATH": Path(self.directory.name) / "jobs.db"}.items():
            patcher = patch.object(app, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def list_de(self, **opts):
        out = io.StringIO()
        with redirect_stdout(out):
            app.command_list(region="de", **opts)
        return out.getvalue()

    def test_official_subject_and_date_win_without_losing_platform_link(self):
        platform = {**VACANCY, "_listing_url": "https://akademische-jobs.de/job/test/",
                    "_posted": "2026-12-11", "_subjects": "Computer Science"}
        employer = {**VACANCY, "source": de.DIRECT_SOURCE, "job_id": "deuni_test",
                    "_posted": "2026-12-10", "_subjects": "Medicine"}
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [employer, platform])
        info = json.loads(self.list_de(json_output=True))["jobs"][0]["overview"]
        self.assertEqual((info["subjects"], info["posted"]), ("Medicine", "2026-12-10"))
        self.assertEqual(info["listing_url"], platform["_listing_url"])

    def test_search_filters_german_jobs(self):
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [VACANCY])
        self.assertIn(VACANCY["title"], self.list_de(search=VACANCY["title"].upper()))
        self.assertIn("No matching jobs", self.list_de(search="nonexistent phrase"))

    def test_board_cli_keeps_national_audit_and_reuses_job(self):
        report = Path(app.DATA_DIR) / "de-coverage.json"
        report.write_text("{}", encoding="utf-8")
        args = ["app", "scrape", "--region", "de", "--de-source", "universities", "--de-board", "charite"]
        job = {**VACANCY, "source": de.DIRECT_SOURCE, "job_id": "deuni_sample"}
        with patch("sys.argv", args), patch.object(de, "selected_board", return_value=([job], {})), redirect_stdout(io.StringIO()):
            app.main()
            app.main()
        self.assertEqual(len(json.loads(self.list_de(json_output=True))["jobs"]), 1)
        self.assertEqual(report.read_text(), "{}")

    def test_changed_deadline_description_and_manual_application_fields(self):
        key = VACANCY["job_id"]
        with app.db_session() as conn:
            self.assertEqual(app.refresh_de_jobs(conn, [VACANCY]), (1, 0))
        self.assertIn("source candidate", self.list_de())
        self.assertNotIn(VACANCY["url"], self.list_de(verified_only=True))
        with redirect_stderr(io.StringIO()):
            app.command_update(key, status="applied", note="Sent on Monday", title="My custom label",
                               research_notes="My private notes", location="Preferred campus")
        with app.db_session() as conn:
            check = {"url": VACANCY["url"], "result": "verified_open", "deadline": "2099-01-31",
                     "description": "The fixed official description"}
            self.assertEqual(app.refresh_de_jobs(conn, [VACANCY], {key: check}), (0, 1))
            self.assertEqual(app.refresh_de_jobs(conn, [VACANCY], {key: check}), (0, 1))
            self.assertEqual(len(app.get_job_postings(conn, key)), 1)
            row = app.get_job(conn, key)
            self.assertEqual((row["deadline"], row["description"]), ("2099-01-31", "The fixed official description"))
            self.assertEqual((row["status"], row["title"], row["location"], row["research_notes"]),
                             ("applied", "My custom label", "Preferred campus", "My private notes"))
            self.assertEqual(app.get_timeline(conn, key)[0]["note"], "Sent on Monday")
        self.assertIn("official ad checked", self.list_de(verified_only=True))

    def test_absence_404_and_outage_do_not_close_official_closure_hides_not_deletes(self):
        key, url = VACANCY["job_id"], VACANCY["url"]
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [VACANCY], {key: {"url": url, "result": "verified_open", "deadline": "2099-01-31"}})
            observed = conn.execute("SELECT last_seen_at FROM de_job_refresh").fetchone()[0]
            app.refresh_de_jobs(conn, [])
            app.record_de_source(conn, de.SOURCE, "failed")
            self.assertEqual(conn.execute("SELECT last_seen_at FROM de_job_refresh").fetchone()[0], observed)
            app.refresh_de_jobs(conn, [], {key: {"url": url, "result": "link_unavailable"}})
        self.assertIn("status unconfirmed", self.list_de())
        self.assertNotIn(url, self.list_de(verified_only=True))
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [], {key: {"url": url, "result": "check_failed"}})
        self.assertIn("official check failed", self.list_de())
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [], {key: {"url": url, "result": "applications_closed"}})
            app.refresh_de_jobs(conn, [VACANCY], {key: {"url": url, "result": "check_failed"}})
            self.assertIsNotNone(app.get_job(conn, key))
        self.assertNotIn(url, self.list_de())
        self.assertIn("applications are closed", self.list_de(include_expired=True))
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [VACANCY], {key: {"url": url, "result": "verified_open", "deadline": "2099-03-01"}})
        self.assertIn(url, self.list_de(verified_only=True))

    def test_max_planck_refreshes_title_and_description_and_marks_deadline_passed(self):
        url = "https://www.mpg.de/100001/phd"
        entry = {"source": app.germany.SOURCE, "job_id": "mpg_100001", "url": url, "title": "PhD position 1",
                 "description": "Old description", "deadline": "2099-01-30", "_official_result": "verified_open"}
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [entry])
            app.refresh_de_jobs(conn, [{**entry, "title": "PhD position corrected", "description": "New description"}])
            self.assertEqual(app.get_job(conn, entry["job_id"])["title"], "PhD position corrected")
            self.assertEqual(app.get_job(conn, entry["job_id"])["description"], "New description")
            app.refresh_de_jobs(conn, [{**entry, "deadline": "2025-01-31", "_official_result": "deadline_passed"}])
        self.assertNotIn(url, self.list_de())
        self.assertIn("official deadline has passed", self.list_de(include_expired=True))

    def test_two_runs_read_hrk_and_all_sources_again_and_update_db(self):
        seen = []
        pages = {de.HRK: ROSTER, de.DIRECTORY: DIRECTORY, de.BOARD: BOARD1, PAGE2: BOARD2}
        cfg = {"aliases": {}, "boards": {}, "manual": {}}
        def fetch(url, *args, **kwargs):
            seen.append(url)
            return pages[url]
        with patch.object(de, "_config", return_value=cfg), patch.object(de, "PublicReader", return_value=fetch),                 redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            app.command_scrape_german_universities(verify_details=0, verify_official=0)
            pages[de.BOARD] = BOARD1.replace("30.01.2027", "31.01.2027")
            app.command_scrape_german_universities(verify_details=0, verify_official=0)
        self.assertEqual(seen, [de.HRK, de.DIRECTORY, de.BOARD, PAGE2] * 2)
        with app.db_session() as conn:
            self.assertEqual(app.get_job(conn, "academicde_1")["deadline"], "2027-01-31")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)

    def test_expired_listing_updates_existing_candidate_without_backfilling(self):
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [VACANCY])
            expired = {**VACANCY, "deadline": "2000-01-01"}
            unseen = {**expired, "job_id": "academicde_2", "url": "https://jobs.example.edu/expired"}
            self.assertEqual(app.refresh_de_jobs(conn, [expired, unseen]), (0, 1))
            self.assertEqual(app.get_job(conn, VACANCY["job_id"])["deadline"], "2000-01-01")
            self.assertIsNone(app.get_job(conn, "academicde_2"))
        self.assertNotIn(VACANCY["url"], self.list_de())
        self.assertIn(VACANCY["url"], self.list_de(include_expired=True))

    def test_official_deadline_and_description_win_over_next_direct_listing(self):
        row = {**VACANCY, "source": de.DIRECT_SOURCE, "job_id": "deuni_1"}
        check = {"url": row["url"], "result": "verified_open", "deadline": "2099-02-17",
                 "description": "Original description"}
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [row], {row["job_id"]: check})
            app.refresh_de_jobs(conn, [{**row, "deadline": "2099-01-20"}])
            record = app.get_job(conn, row["job_id"])
        self.assertEqual(record["deadline"], check["deadline"])
        self.assertEqual(record["description"], check["description"])

    def test_json_cli_preserves_both_links_and_does_not_export_workflow_data(self):
        row = {**VACANCY, "_listing_url": "https://akademische-jobs.de/job/one/",
               "_subjects": "Physics", "_posted": "2026-12-01"}
        with app.db_session() as conn:
            app.refresh_de_jobs(conn, [row])
            app.update_job(conn, row["job_id"], research_notes="private notes")
            app.add_timeline(conn, row["job_id"], "application sent")
        before = Path(app.DB_PATH).stat().st_mtime_ns
        out = io.StringIO()
        with patch("sys.argv", ["ai_phd_search.py", "list", "--region", "de", "--json"]), redirect_stdout(out):
            app.main()
        export = json.loads(out.getvalue())
        self.assertEqual(export["schema_version"], 1)
        self.assertEqual(export["jobs"][0]["url"], row["url"])
        self.assertEqual(export["jobs"][0]["postings"][0]["url"], row["_listing_url"])
        self.assertEqual(export["jobs"][0]["overview"]["subjects"], "Physics")
        self.assertEqual(export["jobs"][0]["overview"]["posted"], "2026-12-01")
        self.assertNotIn("private notes", out.getvalue())
        self.assertNotIn("application sent", out.getvalue())
        self.assertEqual(Path(app.DB_PATH).stat().st_mtime_ns, before)
