import os
import sys
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch, MagicMock
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ai_phd_search


class TrackerTestCase(unittest.TestCase):
    """Base class: every test runs against a fresh temporary jobs.db."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.test_db_path = os.path.join(self.tmp_dir.name, "jobs.db")
        self.db_patcher = patch('ai_phd_search.DB_PATH', self.test_db_path)
        self.db_patcher.start()
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(conn, "job1", "Test Job 1", "http://job1", source="portal")
            ai_phd_search.insert_job(conn, "job2", "Test Job 2", "http://job2", source="portal", status="applied")

    def tearDown(self):
        self.db_patcher.stop()
        self.tmp_dir.cleanup()

    def job(self, job_id):
        with ai_phd_search.db_session() as conn:
            return ai_phd_search.get_job(conn, job_id)

    def query(self, sql, params=()):
        with ai_phd_search.db_session() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]


class TestSchemaAndDataLayer(TrackerTestCase):

    def test_schema_creates_all_tables(self):
        names = {r["name"] for r in self.query("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("jobs", "supervisors", "job_supervisors", "timeline", "scrape_runs"):
            self.assertIn(table, names)

    def test_schema_is_created_atomically(self):
        path = os.path.join(self.tmp_dir.name, "broken.db")
        with patch('ai_phd_search.SCHEMA', ai_phd_search.SCHEMA + "CREATE TABLE broken (;"):
            with self.assertRaises(sqlite3.OperationalError):
                ai_phd_search.connect_db(path)
        with closing(sqlite3.connect(path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0], 0)

    def test_foreign_keys_enabled(self):
        with ai_phd_search.db_session() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_insert_job_ignores_duplicates_and_sets_timestamps(self):
        with ai_phd_search.db_session() as conn:
            self.assertFalse(ai_phd_search.insert_job(conn, "job1", "Dup", "http://dup"))
        job = self.job("job1")
        self.assertEqual(job["title"], "Test Job 1")
        self.assertTrue(job["created_at"])
        self.assertEqual(job["created_at"], job["updated_at"])

    def test_infer_source(self):
        self.assertEqual(ai_phd_search.infer_source("p1", "https://www.findaphd.com/x"), "findaphd")
        self.assertEqual(ai_phd_search.infer_source("123", "https://www.jobs.ac.uk/job/123"), "jobsacuk")
        self.assertEqual(ai_phd_search.infer_source("trees_775", "https://trees-dla.ac.uk/p"), "portal:trees")

    def test_clean_supervisor_name(self):
        self.assertEqual(ai_phd_search.clean_supervisor_name("Prof. Mat Disney"), "Mat Disney")
        self.assertEqual(ai_phd_search.clean_supervisor_name("Assoc Prof Yukun Hu"), "Yukun Hu")
        self.assertEqual(ai_phd_search.clean_supervisor_name("D John Marsham"), "John Marsham")
        self.assertEqual(ai_phd_search.clean_supervisor_name("Drew Smith"), "Drew Smith")

    def test_parse_supervisor_entries_string_formats(self):
        raw = [
            "Prof Tim Heaton < T.Heaton@leeds.ac.uk >",
            "Dr Nadhir Ben Rached < N.BenRached@leeds.ac.uk > (University of Leeds, Mathematics), "
            "George Datseris < G.Datseris@exeter.ac.uk > (University of Exeter, Mathematics and Statistics), "
            "Lorenzo Tomassini < L.F.Tomassini@leeds.ac.uk > (University of Leeds, School of Mathematics (and Met Office))",
            "Prof Jason Lowe (University of Leeds; Met Office, School of Earth, Environment & Sustainability)",
        ]
        entries = ai_phd_search.parse_supervisor_entries(raw, default_institution="University of Leeds")
        self.assertEqual([e["name"] for e in entries], [
            "Prof Tim Heaton", "Dr Nadhir Ben Rached", "George Datseris", "Lorenzo Tomassini", "Prof Jason Lowe",
        ])
        self.assertEqual(entries[0]["institution"], "University of Leeds")
        self.assertEqual(entries[0]["academic_title"], "Professor")
        self.assertEqual(entries[2]["institution"], "University of Exeter")
        self.assertEqual(entries[2]["email"], "G.Datseris@exeter.ac.uk")
        self.assertEqual(entries[3]["department"], "School of Mathematics (and Met Office)")
        self.assertEqual(entries[4]["institution"], "University of Leeds")
        self.assertEqual(entries[4]["department"], "School of Earth, Environment & Sustainability")

    def test_parse_supervisor_entries_dict_format(self):
        raw = [{"name": "Tamsin Edwards", "department": "Geography", "university": "King's College London",
                "email": "tamsin.edwards@kcl.ac.uk", "profile_url": "https://kcl.ac.uk/te"}]
        entry = ai_phd_search.parse_supervisor_entries(raw)[0]
        self.assertEqual(entry["institution"], "King's College London")
        self.assertEqual(entry["profile_url"], "https://kcl.ac.uk/te")

    def test_supervisor_profile_shared_across_jobs(self):
        with ai_phd_search.db_session() as conn:
            a = ai_phd_search.upsert_supervisor(conn, "Dr Jane Doe", "UCL")
            b = ai_phd_search.upsert_supervisor(conn, "Prof Jane Doe", "ucl", email="j.doe@ucl.ac.uk")
            ai_phd_search.link_supervisor(conn, "job1", a)
            ai_phd_search.link_supervisor(conn, "job2", b)
            ai_phd_search.link_supervisor(conn, "job2", b)
        self.assertEqual(a, b)
        sups = self.query("SELECT * FROM supervisors")
        self.assertEqual(len(sups), 1)
        self.assertEqual(sups[0]["email"], "j.doe@ucl.ac.uk")
        self.assertEqual(len(self.query("SELECT * FROM job_supervisors")), 2)

    def test_supervisor_without_institution_is_upgraded(self):
        with ai_phd_search.db_session() as conn:
            a = ai_phd_search.upsert_supervisor(conn, "Stephen Pates")
            b = ai_phd_search.upsert_supervisor(conn, "Stephen Pates", "University College London")
            c = ai_phd_search.upsert_supervisor(conn, "Dr Stephen Pates")
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertEqual(self.query("SELECT institution FROM supervisors")[0]["institution"], "University College London")

    def test_fold_description_and_primary_institution(self):
        folded = ai_phd_search.fold_description("Main.", "Train here.", "")
        self.assertEqual(folded, "Main.\n\nTraining:\n\nTrain here.")
        self.assertEqual(ai_phd_search.primary_institution(["University of Leeds  (School of Earth)"]), "University of Leeds")
        self.assertIsNone(ai_phd_search.primary_institution([]))

    def test_job_postings_created_and_queried(self):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(conn, "canon1", "Canon Job", "http://canon")
            ai_phd_search.add_job_posting(conn, "canon1", "portal:unrisk", "unrisk_1", "http://unrisk/1")

            self.assertEqual(ai_phd_search.get_canonical_job_id(conn, "canon1"), "canon1")
            self.assertEqual(ai_phd_search.get_canonical_job_id(conn, "unrisk_1"), "canon1")

            self.assertEqual(ai_phd_search.get_job(conn, "unrisk_1")["id"], "canon1")
            self.assertEqual(ai_phd_search.get_job(conn, "canon1")["title"], "Canon Job")

            postings = ai_phd_search.get_job_postings(conn, "unrisk_1")
            self.assertEqual(len(postings), 2)
            self.assertEqual({p["external_id"] for p in postings}, {"canon1", "unrisk_1"})


class TestAIPhDSearchCLI(TrackerTestCase):

    def test_clean_stale_singleton_locks_dead_pid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            lock_path = os.path.join(temp_dir, "SingletonLock")
            sock_path = os.path.join(temp_dir, "SingletonSocket")
            cookie_path = os.path.join(temp_dir, "SingletonCookie")

            os.symlink("fakehost-999999", lock_path)
            with open(sock_path, "w") as f:
                f.write("socket")
            with open(cookie_path, "w") as f:
                f.write("cookie")

            self.assertTrue(os.path.islink(lock_path))
            self.assertTrue(os.path.exists(sock_path))
            self.assertTrue(os.path.exists(cookie_path))

            cleaned = ai_phd_search._clean_stale_singleton_locks(temp_dir, force=False)
            self.assertTrue(cleaned)
            self.assertFalse(os.path.exists(lock_path))
            self.assertFalse(os.path.exists(sock_path))
            self.assertFalse(os.path.exists(cookie_path))

            # When force=True, cleans without needing dead pid symlink
            with open(lock_path, "w") as f:
                f.write("lock")
            with open(sock_path, "w") as f:
                f.write("socket")
            cleaned_force = ai_phd_search._clean_stale_singleton_locks(temp_dir, force=True)
            self.assertTrue(cleaned_force)
            self.assertFalse(os.path.exists(lock_path))
            self.assertFalse(os.path.exists(sock_path))

    def test_command_update_status_and_note(self):
        ai_phd_search.command_update("job2", status="interviewing", note="Got an interview!")
        job = self.job("job2")
        self.assertEqual(job["status"], "interviewing")
        with ai_phd_search.db_session() as conn:
            timeline = ai_phd_search.get_timeline(conn, "job2")
        self.assertEqual(len(timeline), 1)
        self.assertEqual(timeline[0]["note"], "Got an interview!")
        self.assertTrue(timeline[0]["timestamp"])

    def test_validate_status(self):
        self.assertEqual(ai_phd_search.validate_status("pending"), "pending")
        self.assertEqual(ai_phd_search.validate_status("Pending"), "pending")
        self.assertEqual(ai_phd_search.validate_status("SHORTLISTED"), "shortlisted")
        self.assertIsNone(ai_phd_search.validate_status(None))

        with patch('sys.stderr', new_callable=io.StringIO) as mock_stderr, self.assertRaises(SystemExit) as cm:
            ai_phd_search.validate_status("manual_review")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Error: Invalid status 'manual_review'.", mock_stderr.getvalue())
        self.assertIn("Valid statuses: unreviewed, pending, shortlisted, preparing, contacted, applied, interviewing, offer, unsuccessful, rejected.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_update_invalid_status(self, mock_stderr):
        with self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_update("job1", status="bad_status")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Error: Invalid status 'bad_status'.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_list_invalid_status(self, mock_stderr):
        with self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_list(status="bad_status")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Error: Invalid status 'bad_status'.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_update_batch_atomic_success(self, mock_stderr):
        ai_phd_search.command_update(["job1", "job2"], status="rejected", reason="Out of research scope")
        job1 = self.job("job1")
        job2 = self.job("job2")
        self.assertEqual(job1["status"], "rejected")
        self.assertEqual(job1["reason"], "Out of research scope")
        self.assertEqual(job2["status"], "rejected")
        self.assertEqual(job2["reason"], "Out of research scope")
        self.assertIn("Successfully updated 2 jobs: job1, job2.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_update_batch_atomic_rollback_on_missing_id(self, mock_stderr):
        initial_job1 = self.job("job1")
        self.assertEqual(initial_job1["status"], "unreviewed")

        with self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_update(["job1", "missing_job_xyz"], status="rejected", reason="Out of scope")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Error: Job ID 'missing_job_xyz' not found.", mock_stderr.getvalue())

        # job1 must remain untouched (atomic rollback)
        job1_after = self.job("job1")
        self.assertEqual(job1_after["status"], "unreviewed")
        self.assertIsNone(job1_after["reason"])

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_update_batch_deduplicates_repeated_ids(self, mock_stderr):
        ai_phd_search.command_update(["job1", "job1"], status="pending", note="Evaluated once")
        with ai_phd_search.db_session() as conn:
            timeline = ai_phd_search.get_timeline(conn, "job1")
        self.assertEqual(len(timeline), 1)
        self.assertIn("Successfully updated job 'job1'.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_cli_main_update_multi_id(self, mock_stderr):
        test_argv = ["ai_phd_search.py", "update", "job1", "job2", "--status", "Pending"]
        with patch.object(sys, 'argv', test_argv):
            ai_phd_search.main()
        self.assertEqual(self.job("job1")["status"], "pending")
        self.assertEqual(self.job("job2")["status"], "pending")
        self.assertIn("Successfully updated 2 jobs: job1, job2.", mock_stderr.getvalue())

    @patch('sys.stderr', new_callable=io.StringIO)
    def test_command_update_invalid_job(self, mock_stderr):
        with self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_update("nonexistent_job", status="rejected", note="")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Error: Job ID 'nonexistent_job' not found.", mock_stderr.getvalue())

    def test_command_update_deadline(self):
        ai_phd_search.command_update("job1", deadline="2026-11-23")
        job = self.job("job1")
        self.assertEqual(job["deadline"], "2026-11-23")

    def test_command_update_research_notes_and_institution(self):
        ai_phd_search.command_update("job1", research_notes="Decoded methodology", institution="UCL", location="London")
        job = self.job("job1")
        self.assertEqual(job["research_notes"], "Decoded methodology")
        self.assertEqual(job["institution"], "UCL")
        self.assertEqual(job["location"], "London")

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_supervisor_and_supervisors(self, mock_stdout):
        ai_phd_search.command_supervisor(
            "job1",
            name="Prof Jane Doe",
            academic_title="Professor",
            email="jane.doe@ucl.ac.uk",
            institution="UCL",
            department="Computer Science",
            profile_url="https://ucl.ac.uk/jd",
            notes="Expert in ML",
        )
        with ai_phd_search.db_session() as conn:
            sups = ai_phd_search.get_job_supervisors(conn, "job1")
        self.assertEqual(len(sups), 1)
        self.assertEqual(sups[0]["name"], "Jane Doe")
        self.assertEqual(sups[0]["academic_title"], "Professor")
        self.assertEqual(sups[0]["institution"], "UCL")

        ai_phd_search.command_supervisors()
        output = mock_stdout.getvalue()
        self.assertIn("Jane Doe", output)
        self.assertIn("Professor", output)
        self.assertIn("UCL", output)
        self.assertIn("Expert in ML", output)

        # Test list --supervisors and supervisor --list aliases
        ai_phd_search.command_list(supervisors=True, search="Jane")
        self.assertIn("Jane Doe", mock_stdout.getvalue())

        ai_phd_search.command_supervisor(list_mode=True, search="UCL")
        self.assertIn("UCL", mock_stdout.getvalue())

    def test_command_delete(self):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.add_timeline(conn, "job1", "Initial contact")
        ai_phd_search.command_delete("job1")
        self.assertIsNone(self.job("job1"))
        self.assertEqual(len(self.query("SELECT * FROM timeline WHERE job_id = 'job1'")), 0)
        self.assertEqual(len(self.query("SELECT * FROM job_supervisors WHERE job_id = 'job1'")), 0)
        with patch('sys.stderr', new_callable=io.StringIO), self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_delete("job1")
        self.assertEqual(cm.exception.code, 1)

    def test_command_merge(self):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(conn, "jobA", "Messy Long Title " * 10, "http://findaphd/A", source="findaphd")
            ai_phd_search.insert_job(conn, "jobB", "Clean Title", "http://portal/B", source="portal:custom", institution="UCL")
            ai_phd_search.add_timeline(conn, "jobA", "Found on FindAPhD")
            ai_phd_search.add_timeline(conn, "jobB", "Found on Portal")
            s_id = ai_phd_search.upsert_supervisor(conn, "Jane Doe", "UCL")
            ai_phd_search.link_supervisor(conn, "jobB", s_id)

        ai_phd_search.command_merge("jobA", "jobB")

        self.assertIsNone(self.query("SELECT * FROM jobs WHERE id = 'jobB'") or None)
        job_a = self.job("jobA")
        self.assertEqual(job_a["title"], "Clean Title")
        self.assertEqual(job_a["institution"], "UCL")
        self.assertEqual(self.job("jobB")["id"], "jobA")
        postings = self.query("SELECT * FROM job_postings WHERE job_id = 'jobA'")
        self.assertEqual(len(postings), 2)
        timeline = self.query("SELECT * FROM timeline WHERE job_id = 'jobA'")
        self.assertEqual(len(timeline), 3)
        sups = self.query("SELECT * FROM job_supervisors WHERE job_id = 'jobA'")
        self.assertEqual(len(sups), 1)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_show_with_multiple_postings(self, mock_stdout):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.add_job_posting(conn, "job1", "portal:partner", "partner_1", "http://partner/1")
        ai_phd_search.command_show("partner_1")
        output = mock_stdout.getvalue()
        self.assertIn("JOB ID: job1", output)
        self.assertIn("ALIAS:  partner_1", output)
        self.assertIn("POSTINGS & URLS:", output)
        self.assertIn("http://job1", output)
        self.assertIn("http://partner/1", output)

    @patch('ai_phd_search.scrape_jobsacuk')
    @patch('ai_phd_search.scrape_findaphd')
    @patch('ai_phd_search.sync_playwright')
    def test_command_scrape(self, mock_playwright, mock_findaphd, mock_jobsacuk):
        mock_p = MagicMock()
        mock_playwright.return_value.__enter__.return_value = mock_p
        mock_context = mock_p.chromium.launch_persistent_context.return_value

        ai_phd_search.command_scrape()

        mock_findaphd.assert_called_once()
        mock_jobsacuk.assert_called_once()
        mock_context.close.assert_called_once()

    @patch('sys.stderr', new_callable=io.StringIO)
    @patch('ai_phd_search.sync_playwright')
    def test_command_scrape_surfaces_system_chrome_error(self, mock_playwright, mock_stderr):
        mock_p = MagicMock()
        mock_playwright.return_value.__enter__.return_value = mock_p
        mock_p.chromium.launch_persistent_context.side_effect = RuntimeError(
            "Sandbox denied Mach port lookup for Google Chrome.app"
        )

        with self.assertRaises(RuntimeError) as cm:
            ai_phd_search.command_scrape()

        self.assertIn("Sandbox denied Mach port lookup", str(cm.exception))
        self.assertIn("Failed to launch system Google Chrome", mock_stderr.getvalue())
        self.assertNotIn("Falling back to bundled chromium", mock_stderr.getvalue())

    @patch('ai_phd_search.time.sleep')
    @patch('ai_phd_search._clean_stale_singleton_locks')
    @patch('ai_phd_search.scrape_jobsacuk')
    @patch('ai_phd_search.scrape_findaphd')
    @patch('ai_phd_search.sync_playwright')
    def test_command_scrape_retries_once_on_singleton_collision(
        self, mock_playwright, mock_findaphd, mock_jobsacuk, mock_clean_locks, mock_sleep
    ):
        mock_p = MagicMock()
        mock_playwright.return_value.__enter__.return_value = mock_p
        mock_context = MagicMock()

        mock_p.chromium.launch_persistent_context.side_effect = [
            RuntimeError("BrowserType.launch_persistent_context: Opening in existing browser session."),
            mock_context,
        ]

        ai_phd_search.command_scrape()

        self.assertEqual(mock_p.chromium.launch_persistent_context.call_count, 2)
        mock_clean_locks.assert_any_call(ai_phd_search.BROWSER_PROFILE_DIR, force=True)
        mock_sleep.assert_called_once_with(1)
        mock_findaphd.assert_called_once()
        mock_jobsacuk.assert_called_once()
        mock_context.close.assert_called_once()

    def test_wait_for_cloudflare_no_challenge(self):
        mock_page = MagicMock()
        mock_page.title.return_value = "Normal PhD Results Page"
        mock_page.content.return_value = "<html><body><h1>PhD Projects</h1></body></html>"
        self.assertTrue(ai_phd_search.wait_for_cloudflare(mock_page, timeout_ms=5000))

    @patch('time.sleep')
    def test_wait_for_cloudflare_clears(self, mock_sleep):
        mock_page = MagicMock()
        mock_page.frames = []
        # Title transitions from challenge to verification screen to normal
        mock_page.title.side_effect = [
            "Just a moment...",
            "www.findaphd.com",
            "Computer Science PhD Projects",
            "Computer Science PhD Projects",
        ]
        mock_page.content.side_effect = [
            "<html><body>Performing security verification. Verification successful. Waiting for www.findaphd.com to respond</body></html>",
            "<html><body><h1>Computer Science PhD Projects</h1></body></html>",
        ]
        result = ai_phd_search.wait_for_cloudflare(mock_page, timeout_ms=3000)
        self.assertTrue(result)

    @patch('time.sleep')
    def test_wait_for_cloudflare_timeout(self, mock_sleep):
        mock_page = MagicMock()
        mock_page.frames = []
        mock_page.title.return_value = "Just a moment..."
        mock_page.evaluate.return_value = None
        result = ai_phd_search.wait_for_cloudflare(mock_page, timeout_ms=500)
        self.assertFalse(result)

    @patch('time.sleep')
    def test_wait_for_cloudflare_waits_passively_first_two_checks_and_throttles_clicks(self, mock_sleep):
        mock_frame = MagicMock()
        mock_frame.url = "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/turnstile"
        mock_checkbox = MagicMock()
        mock_checkbox.count.return_value = 1
        mock_frame.locator.return_value = mock_checkbox

        # Clears after 2 passive loop checks (initial check + loop check 0 + loop check 1 -> clears on check 2)
        mock_page = MagicMock()
        mock_page.frames = [mock_frame]
        mock_page.title.side_effect = [
            "Just a moment...",  # initial check
            "Just a moment...",  # loop attempt 0 (passive #1)
            "Just a moment...",  # loop attempt 1 (passive #2)
            "PhD Results",       # loop attempt 2 -> cleared before clicking
        ]
        mock_page.content.return_value = "<html><body><h1>PhD Results</h1></body></html>"

        self.assertTrue(ai_phd_search.wait_for_cloudflare(mock_page, timeout_ms=10000))
        mock_checkbox.first.click.assert_not_called()

        # Stays challenged through attempts 0, 1, 2, 3 and clears on attempt 4 -> clicks once (at attempt 2, skipped at attempt 3)
        mock_checkbox.first.click.reset_mock()
        mock_page_active = MagicMock()
        mock_page_active.frames = [mock_frame]
        mock_page_active.title.side_effect = [
            "Just a moment...",  # initial check
            "Just a moment...",  # loop attempt 0 (passive #1)
            "Just a moment...",  # loop attempt 1 (passive #2)
            "Just a moment...",  # loop attempt 2 (click #1)
            "Just a moment...",  # loop attempt 3 (throttled passive check)
            "PhD Results",       # loop attempt 4 -> cleared
        ]
        mock_page_active.content.return_value = "<html><body><h1>PhD Results</h1></body></html>"

        self.assertTrue(ai_phd_search.wait_for_cloudflare(mock_page_active, timeout_ms=10000))
        self.assertEqual(mock_checkbox.first.click.call_count, 1)

    @patch('ai_phd_search.wait_for_cloudflare', return_value=False)
    @patch('ai_phd_search.get_target_url', return_value="https://www.findaphd.com/search")
    def test_scrape_findaphd_page1_cloudflare_failure_closes_page_and_skips_scrape_runs(
        self, mock_get_target_url, mock_wait_cf
    ):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.log_scrape_run(conn, "findaphd", "https://www.findaphd.com/search", 15, 218, 0)

        mock_browser = MagicMock()
        mock_context = mock_browser.new_context.return_value
        mock_page = mock_context.new_page.return_value

        with ai_phd_search.db_session() as conn:
            with self.assertRaises(RuntimeError):
                ai_phd_search.scrape_findaphd(conn, mock_browser)

        mock_page.close.assert_called_once()
        mock_context.close.assert_called_once()
        runs = self.query("SELECT total_found FROM scrape_runs WHERE source = 'findaphd'")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["total_found"], 218)

    @patch('ai_phd_search.get_target_url', return_value="https://www.jobs.ac.uk/search")
    def test_scrape_jobsacuk_closes_page_on_goto_error(self, mock_get_target_url):
        mock_browser = MagicMock()
        mock_context = mock_browser.new_context.return_value
        mock_page = mock_context.new_page.return_value
        mock_page.goto.side_effect = TimeoutError("Page.goto: Timeout 30000ms exceeded.")

        with ai_phd_search.db_session() as conn:
            with self.assertRaises(TimeoutError):
                ai_phd_search.scrape_jobsacuk(conn, mock_browser)

        mock_page.close.assert_called_once()
        mock_context.close.assert_called_once()

    @patch('sys.stderr', new_callable=io.StringIO)
    @patch('ai_phd_search.scrape_jobsacuk')
    @patch('ai_phd_search.scrape_findaphd')
    @patch('ai_phd_search.sync_playwright')
    def test_command_scrape_isolates_board_failures_commits_healthy_board_and_closes_browser(
        self, mock_playwright, mock_findaphd, mock_jobsacuk, mock_stderr
    ):
        mock_p = MagicMock()
        mock_playwright.return_value.__enter__.return_value = mock_p
        mock_context = mock_p.chromium.launch_persistent_context.return_value

        mock_findaphd.side_effect = RuntimeError("FindAPhD failed to clear Cloudflare on page 1")

        def healthy_jobsacuk(conn, _ctx):
            ai_phd_search.insert_job(conn, "jobs_ok_1", "Healthy PhD Job", "https://www.jobs.ac.uk/job/1", source="jobsacuk")
            ai_phd_search.log_scrape_run(conn, "jobsacuk", "https://www.jobs.ac.uk/search", 1, 19, 1)
            return (19, 1)

        mock_jobsacuk.side_effect = healthy_jobsacuk

        with self.assertRaises(SystemExit) as cm:
            ai_phd_search.command_scrape()

        self.assertEqual(cm.exception.code, 1)
        mock_findaphd.assert_called_once()
        mock_jobsacuk.assert_called_once()
        mock_context.close.assert_called_once()
        self.assertIsNotNone(self.job("jobs_ok_1"))
        runs = self.query("SELECT total_found FROM scrape_runs WHERE source = 'jobsacuk'")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["total_found"], 19)
        self.assertIn("[FAILED: findaphd]", mock_stderr.getvalue())

    @patch('ai_phd_search.cffi_requests', None)
    @patch('time.sleep')
    @patch('ai_phd_search.get_target_url')
    def test_scrape_findaphd_multi_page(self, mock_get_target_url, mock_sleep):
        mock_get_target_url.return_value = "https://www.findaphd.com/search"
        mock_browser = MagicMock()
        mock_page = MagicMock()
        mock_browser.new_page.return_value = mock_page
        mock_browser.new_context.return_value.new_page.return_value = mock_page
        mock_browser.cookies.return_value = []
        mock_page.title.return_value = "PhD Results"
        mock_page.evaluate.return_value = "Sample project description text."

        pages = {
            1: '<html><body><a href="/phds/project/proj1?p1">Project 1</a><a href="/phds/project/proj2?p2">Project 2</a></body></html>',
            2: '<html><body><a href="/phds/project/proj3?p3">Project 3</a></body></html>',
        }
        current_page = [1]
        def fake_goto(url, *args, **kwargs):
            if "PG=2" in url:
                current_page[0] = 2
            elif "PG=3" in url:
                current_page[0] = 3
        mock_page.goto.side_effect = fake_goto
        mock_page.content.side_effect = lambda: pages.get(current_page[0], '<html><body><div>No results</div></body></html>')

        with ai_phd_search.db_session() as conn:
            ai_phd_search.scrape_findaphd(conn, mock_browser)

        jobs = {r["id"]: r for r in self.query("SELECT * FROM jobs")}
        self.assertIn("p1", jobs)
        self.assertIn("p2", jobs)
        self.assertIn("p3", jobs)

    def test_command_ingest(self):
        new_jobs = [
            {
                "id": "trees_999",
                "title": "Trees Ingested Project",
                "url": "https://trees.ac.uk/project/999",
                "description": "Novel forestry research.",
                "institutions": ["University of Leeds (School of Earth)"],
                "supervisors": ["Prof Alan Turing < a.turing@leeds.ac.uk > (University of Leeds, Computing)"]
            }
        ]
        with tempfile.NamedTemporaryFile(mode='w', delete=False) as tmp_ingest:
            json.dump(new_jobs, tmp_ingest)
            tmp_ingest_path = tmp_ingest.name

        try:
            ai_phd_search.command_ingest(tmp_ingest_path)
            job = self.job("trees_999")
            self.assertIsNotNone(job)
            self.assertEqual(job["title"], "Trees Ingested Project")
            self.assertEqual(job["institution"], "University of Leeds")
            self.assertEqual(job["status"], "unreviewed")
            with ai_phd_search.db_session() as conn:
                sups = ai_phd_search.get_job_supervisors(conn, "trees_999")
            self.assertEqual(len(sups), 1)
            self.assertEqual(sups[0]["name"], "Alan Turing")
            self.assertEqual(sups[0]["email"], "a.turing@leeds.ac.uk")
        finally:
            if os.path.exists(tmp_ingest_path):
                os.remove(tmp_ingest_path)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_summary(self, mock_stdout):
        ai_phd_search.command_summary()
        output = mock_stdout.getvalue()
        self.assertIn("Total Jobs in Database: 2", output)
        self.assertIn("unreviewed", output)
        self.assertIn("applied", output)
        self.assertNotIn("Last Scrape", output)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_summary_multi_source(self, mock_stdout):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.log_scrape_run(conn, "findaphd", "http://findaphd", 3, 78, 5)
            ai_phd_search.log_scrape_run(conn, "jobsacuk", "http://jobsacuk", 1, 5, 1)
        ai_phd_search.command_summary()
        output = mock_stdout.getvalue()
        self.assertIn("findaphd", output)
        self.assertIn("78 found, 5 new", output)
        self.assertIn("jobsacuk", output)
        self.assertIn("5 found, 1 new", output)

    @patch('sys.stderr', new_callable=io.StringIO)
    @patch('ai_phd_search.scrape_jobsacuk')
    @patch('ai_phd_search.scrape_findaphd')
    @patch('ai_phd_search.sync_playwright')
    def test_command_scrape_aggregated_telemetry(self, mock_playwright, mock_findaphd, mock_jobsacuk, mock_stderr):
        mock_p = MagicMock()
        mock_playwright.return_value.__enter__.return_value = mock_p
        mock_context = mock_p.chromium.launch_persistent_context.return_value
        mock_findaphd.return_value = (78, 5)
        mock_jobsacuk.return_value = (5, 1)

        ai_phd_search.command_scrape()
        self.assertIn("Scraping complete: 83 scraped (78 findaphd, 5 jobsacuk), 6 new ingested.", mock_stderr.getvalue())

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_list(self, mock_stdout):
        ai_phd_search.command_list()
        output = mock_stdout.getvalue()
        self.assertIn("Test Job 1", output)
        self.assertIn("Test Job 2", output)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_list_urgent(self, mock_stdout):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(conn, "later_job", "Later Job", "http://later", deadline="2027-01-15")
            ai_phd_search.insert_job(conn, "urgent_job", "Urgent Job", "http://urgent", deadline="2026-11-23")

        ai_phd_search.command_list(status="unreviewed", urgent=True)
        output = mock_stdout.getvalue()
        self.assertIn("Sorted by Nearest Deadline", output)
        urgent_idx = output.find("Urgent Job")
        later_idx = output.find("Later Job")
        no_deadline_idx = output.find("Test Job 1")
        self.assertTrue(urgent_idx < later_idx < no_deadline_idx)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_list_includes_institution_location_and_full_description(self, mock_stdout):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(
                conn, "full_job", "Full Description Job", "http://full_job",
                institution="Imperial College London", location="London",
                deadline="2027-01-20", description="Detailed research into quantum algorithms.\nSecond line of description."
            )

        # 1. Summary mode (full=False)
        ai_phd_search.command_list(status="unreviewed", full=False)
        out_summary = mock_stdout.getvalue()
        self.assertIn("Institution: Imperial College London", out_summary)
        self.assertIn("(London)", out_summary)
        self.assertIn("Deadline: 2027-01-20", out_summary)
        self.assertIn("Deadline: Unstated", out_summary)
        self.assertNotIn("Detailed research into quantum algorithms.", out_summary)

        # 2. Full mode (full=True)
        mock_stdout.truncate(0)
        mock_stdout.seek(0)
        ai_phd_search.command_list(status="unreviewed", full=True)
        out_full = mock_stdout.getvalue()
        self.assertIn("Institution: Imperial College London", out_full)
        self.assertIn("(London)", out_full)
        self.assertIn("Deadline: 2027-01-20", out_full)
        self.assertIn("Description:\n    Detailed research into quantum algorithms.\n    Second line of description.", out_full)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_show(self, mock_stdout):
        ai_phd_search.command_show("job1")
        output = mock_stdout.getvalue()
        self.assertIn("JOB ID: job1", output)
        self.assertIn("TITLE:  Test Job 1", output)
        self.assertIn("STATUS: unreviewed", output)

    @patch('sys.stdout', new_callable=io.StringIO)
    def test_command_show_with_deadline(self, mock_stdout):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.update_job(conn, "job1", deadline="2026-11-23")
        ai_phd_search.command_show("job1")
        output = mock_stdout.getvalue()
        self.assertIn("DEADLINE: 2026-11-23", output)

    def test_sanitise_html_text(self):
        sample_html = """
        <html>
            <head><title>PhD Project</title></head>
            <body>
                <header>FindAPhD Header Navigation Sign in</header>
                <div class="phd-sections__description">
                    <h2>Project Description</h2>
                    <p>10 fully funded 4-year interdisciplinary PhD positions.</p>
                    <p>Applications close 23 November 2026.</p>
                </div>
                <div class="phd-enquiry-form">
                    <h3>Register your interest for this PhD</h3>
                    <select><option>Afghanistan (+93)</option><option>Zimbabwe (+263)</option></select>
                </div>
                <footer>Copyright 2026 FindAPhD</footer>
            </body>
        </html>
        """
        clean = ai_phd_search.sanitise_html_text(sample_html)
        self.assertNotIn("Afghanistan", clean)
        self.assertNotIn("Zimbabwe", clean)
        self.assertNotIn("Sign in", clean)
        self.assertNotIn("Copyright 2026", clean)
        self.assertIn("10 fully funded 4-year interdisciplinary PhD positions.", clean)
        self.assertIn("Applications close 23 November 2026.", clean)

    def test_sanitise_html_text_unwraps_inline_tags_and_preserves_breaks(self):
        html = """
        <div class="phd-sections__description">
            <p>Apply by 27<sup>th</sup> January 2027 to the <a href="https://qmul.ac.uk/deri"><strong>Digital Environment Research Institute</strong></a> (<span>DERI</span>).<br>Second line after explicit line break.</p>
        </div>
        """
        clean = ai_phd_search.sanitise_html_text(html)
        self.assertIn("Apply by 27th January 2027 to the Digital Environment Research Institute (DERI).", clean)
        self.assertIn("Second line after explicit line break.", clean)
        self.assertNotIn("27\n\nth", clean)
        self.assertNotIn("th\n\nJanuary", clean)

    def test_sanitise_html_text_strips_findaphd_program_boilerplate(self):
        html = """
        <html>
            <body>
                <div class="page-wrapper">
                    <div class="top-notice">FREE PhD Study Fair - London 2026 | REGISTER NOW</div>
                    <nav class="breadcrumb"><a href="/">Home</a> > <a href="/phds">PhDs</a></nav>
                    <div class="phd-programme-description">
                        <h2>President’s PhD Scholarships at Imperial College London</h2>
                        <p>Outstanding applicants are invited to apply for a PhD scholarship.</p>
                        <h3>All PhD Opportunities Pages</h3>
                        <ul>
                            <li><a href="/phds/agriculture">Agriculture (1)</a></li>
                            <li><a href="/phds/biology">Biological Sciences (24)</a></li>
                            <li><a href="/phds/vet">Veterinary Sciences (35)</a></li>
                        </ul>
                        <p>Further details on eligibility and awards.</p>
                        <div class="cta-buttons">
                            <a href="https://example.com/apply">Apply Online</a>
                            <a href="https://example.com/website">Visit website</a>
                        </div>
                    </div>
                </div>
            </body>
        </html>
        """
        clean = ai_phd_search.sanitise_html_text(html)
        self.assertNotIn("FREE PhD Study Fair", clean)
        self.assertNotIn("All PhD Opportunities Pages", clean)
        self.assertNotIn("Agriculture (1)", clean)
        self.assertNotIn("Veterinary Sciences (35)", clean)
        self.assertNotIn("Apply Online", clean)
        self.assertNotIn("Visit website", clean)
        self.assertIn("President’s PhD Scholarships at Imperial College London", clean)
        self.assertIn("Outstanding applicants are invited to apply for a PhD scholarship.", clean)
        self.assertIn("Further details on eligibility and awards.", clean)

    def test_extract_findaphd_metadata_program_fallback(self):
        # 1. Fallback via h1 "at <Institution>" pattern (including curly apostrophe)
        h1_html = """
        <html><body>
            <div class="phd-programme-description">
                <h1>President’s PhD Scholarships at King’s College London</h1>
                <p>Programme description content.</p>
            </div>
        </body></html>
        """
        meta1 = ai_phd_search.extract_findaphd_metadata(h1_html)
        self.assertEqual(meta1["institution"], "King’s College London")

        # 2. Fallback via programme institution selectors
        sel_html = """
        <html><body>
            <div class="instProgDesc">
                <span class="phd-programme__institution">Queen Mary University of London</span>
                <h2>Doctoral Training Programme</h2>
            </div>
        </body></html>
        """
        meta2 = ai_phd_search.extract_findaphd_metadata(sel_html)
        self.assertEqual(meta2["institution"], "Queen Mary University of London")

        # 3. Guard against false-positive non-institution headings ("at Scale", generic h3)
        non_inst_html = """
        <html><body>
            <div class="instProgDesc">
                <h1>Machine Learning for Weather Forecasting at Scale</h1>
                <h3>What the Scholarship Covers</h3>
                <p>Full tuition and stipend.</p>
            </div>
        </body></html>
        """
        meta3 = ai_phd_search.extract_findaphd_metadata(non_inst_html)
        self.assertIsNone(meta3["institution"])

    def test_extract_findaphd_header_metadata_and_sanitise(self):
        findaphd_html = """
        <html>
            <body>
                <div class="phd-header page-content">
                    <h1 class="phd-header__phd-title">Assessing In-Orbit Servicing Adoption in Low Earth Orbit</h1>
                    <span itemprop="provider">
                        <h2>
                            <a class="phd-header__institution" href="/phds/ucl">University College London</a>
                            <a class="phd-header__department" href="/phds/mssl">Department of Space &amp; Climate Physics</a>
                        </h2>
                    </span>
                </div>
                <div class="key-info__outer">
                    <div class="key-info">
                        <span class="key-info__content">Dr Chekfoung Tan</span>
                        <span class="key-info__content"><i class="fa-regular fa-calendar key-info__icon"></i>Friday, January 22, 2027</span>
                        <span class="key-info__content"><i class="fa-regular fa-wallet key-info__icon"></i>Competition Funded PhD Project (Students Worldwide)</span>
                    </div>
                </div>
                <div class="phd-sections phd-sections__description">
                    <p>Low Earth Orbit (LEO) is now a commercially dominated regime.</p>
                </div>
            </body>
        </html>
        """
        meta = ai_phd_search.extract_findaphd_metadata(findaphd_html)
        self.assertEqual(meta["institution"], "University College London")
        self.assertEqual(meta["department"], "Department of Space & Climate Physics")
        self.assertEqual(meta["supervisors"], ["Dr Chekfoung Tan"])
        self.assertEqual(meta["deadline"], "2027-01-22")
        self.assertEqual(meta["funding"], "Competition Funded PhD Project (Students Worldwide)")

        clean = ai_phd_search.sanitise_html_text(findaphd_html)
        self.assertIn("Institution: University College London", clean)
        self.assertIn("Department: Department of Space & Climate Physics", clean)
        self.assertIn("Supervisors: Dr Chekfoung Tan", clean)
        self.assertIn("Funding: Competition Funded PhD Project (Students Worldwide)", clean)
        self.assertIn("Low Earth Orbit (LEO) is now a commercially dominated regime.", clean)
        self.assertEqual(ai_phd_search.parse_deadline(clean), "2027-01-22")

    @patch('ai_phd_search.cffi_requests', None)
    @patch('time.sleep')
    @patch('ai_phd_search.get_target_url')
    def test_scrape_findaphd_links_header_supervisors_and_institution(self, mock_get_target_url, mock_sleep):
        mock_get_target_url.return_value = "https://www.findaphd.com/search"
        mock_browser = MagicMock()
        mock_page = MagicMock()
        mock_browser.new_context.return_value.new_page.return_value = mock_page
        mock_page.title.return_value = "PhD Results"

        search_html = '<html><body><a href="/phds/project/ios?p200813">In-Orbit Servicing</a></body></html>'
        detail_html = """
        <html><body>
            <div class="phd-header">
                <a class="phd-header__institution">University College London</a>
                <a class="phd-header__department">Department of Space &amp; Climate Physics</a>
            </div>
            <div class="key-info">
                <span class="key-info__content">Dr Chekfoung Tan</span>
                <span class="key-info__content"><i class="fa-regular fa-calendar"></i>Friday, January 22, 2027</span>
            </div>
            <div class="phd-sections__description"><p>Detailed space sustainability research.</p></div>
        </body></html>
        """
        state = {"url": ""}
        mock_page.goto.side_effect = lambda url, *a, **kw: state.update({"url": url})
        def fake_content():
            if "p200813" in state["url"]:
                return detail_html
            if "PG=2" in state["url"]:
                return "<html><body>No results</body></html>"
            return search_html
        mock_page.content.side_effect = fake_content

        with ai_phd_search.db_session() as conn:
            ai_phd_search.scrape_findaphd(conn, mock_browser)
            sups = ai_phd_search.get_job_supervisors(conn, "p200813")

        job = self.job("p200813")
        self.assertEqual(job["institution"], "University College London")
        self.assertEqual(job["deadline"], "2027-01-22")
        self.assertEqual(len(sups), 1)
        self.assertEqual(sups[0]["name"], "Chekfoung Tan")
        self.assertEqual(sups[0]["institution"], "University College London")
        self.assertEqual(sups[0]["department"], "Department of Space & Climate Physics")

    def test_clean_job_title(self):
        raw = "More details BHF 4-yr PhD Programme: Next Generation Human Models of Cardiovascular Disease Read more Funded PhD Programme"
        cleaned = ai_phd_search.clean_job_title(raw)
        self.assertEqual(cleaned, "BHF 4-yr PhD Programme: Next Generation Human Models of Cardiovascular Disease")

        soup = BeautifulSoup('<div><a href="/p1"><h3>Clean Title From Heading</h3>More details</a></div>', "html.parser")
        link = soup.find("a")
        self.assertEqual(ai_phd_search.clean_job_title(link_elem=link), "Clean Title From Heading")

    def test_parse_deadline(self):
        self.assertEqual(ai_phd_search.parse_deadline("Applications close 23 November 2026 at 09:00 (GMT)"), "2026-11-23")
        self.assertEqual(ai_phd_search.parse_deadline("Application Deadline: 15 January 2027"), "2027-01-15")
        self.assertEqual(ai_phd_search.parse_deadline("Closing Date: 31st March 2027"), "2027-03-31")
        self.assertEqual(ai_phd_search.parse_deadline("23 November 2026 at 09:00 (GMT): Online applications close"), "2026-11-23")
        self.assertEqual(ai_phd_search.parse_deadline("Apply by: 2026-12-01"), "2026-12-01")
        self.assertEqual(ai_phd_search.parse_deadline("Closes: 10/02/2027"), "2027-02-10")
        self.assertIsNone(ai_phd_search.parse_deadline("Contact the department for further details."))

    def test_findaphd_programme_end_to_end_sanitise_and_deadline(self):
        program_html = """
        <html>
            <body>
                <div class="promo-banner">FREE PhD Study Fair</div>
                <div class="phd-programme-description">
                    <h1>President’s PhD Scholarships at Imperial College London</h1>
                    <p>Applicants who apply by 23:59 (UK time)<br><br>2 November 2026 will be considered for Round 1.</p>
                    <div class="dept-sub-fac">
                        <h3>All PhD Opportunities Pages</h3>
                        <ul><li>Biological Sciences (10)</li></ul>
                    </div>
                    <a href="#">Apply Online</a>
                </div>
            </body>
        </html>
        """
        meta = ai_phd_search.extract_findaphd_metadata(program_html)
        self.assertEqual(meta["institution"], "Imperial College London")

        clean = ai_phd_search.sanitise_html_text(program_html)
        self.assertIn("Institution: Imperial College London", clean)
        self.assertNotIn("FREE PhD Study Fair", clean)
        self.assertNotIn("All PhD Opportunities Pages", clean)
        self.assertNotIn("Apply Online", clean)

        dl = ai_phd_search.parse_deadline(clean)
        self.assertEqual(dl, "2026-11-02")

    def test_parse_deadline_hardened(self):
        # 1. Time / timezone parenthetical and line break across multi-round text
        multi_round = (
            "Applicants who apply by 23:59 (UK time)\n\n2 November 2026 will be considered for Round 1. "
            "Later applications may be considered by 11 January 2027 for Round 2."
        )
        self.assertEqual(ai_phd_search.parse_deadline(multi_round), "2026-11-02")

        # 2. Line breaks between deadline label and date
        self.assertEqual(
            ai_phd_search.parse_deadline("Application Deadline:\n\n27th January 2027"),
            "2027-01-27",
        )

        # 3. Weekday name prefix before DD Month YYYY
        self.assertEqual(
            ai_phd_search.parse_deadline("Closing Date: Wednesday, 27 January 2027"),
            "2027-01-27",
        )

        # 4. Split ordinal suffix ("27 th")
        self.assertEqual(
            ai_phd_search.parse_deadline("Applications close by 27 th January 2027"),
            "2027-01-27",
        )

        # 5. Bounded bridge: unrelated dates in subsequent paragraphs are not matched
        unrelated = (
            "The application deadline has not been set yet. The department was founded\n\n"
            "on 12 May 2021 by a consortium of researchers."
        )
        self.assertIsNone(ai_phd_search.parse_deadline(unrelated))

    def test_parse_deadline_until_variants(self):
        self.assertEqual(
            ai_phd_search.parse_deadline("This project is open for applications until 22nd January 2027"),
            "2027-01-22"
        )
        self.assertEqual(
            ai_phd_search.parse_deadline("Applications until 15 March 2027"),
            "2027-03-15"
        )
        self.assertEqual(
            ai_phd_search.parse_deadline("Applications until: 2027-01-22"),
            "2027-01-22"
        )
        self.assertEqual(
            ai_phd_search.parse_deadline("This project is open until 10/02/2027"),
            "2027-02-10"
        )

    def test_insert_job_auto_sanitises_and_parses_deadline(self):
        with ai_phd_search.db_session() as conn:
            ai_phd_search.insert_job(
                conn,
                "auto_cleaned_job",
                "More details AI in Healthcare Read more",
                "http://cleaned",
                description="Project about AI.\nDeadline: 2026-12-15\nMore details about the project.",
            )
        job = self.job("auto_cleaned_job")
        self.assertEqual(job["title"], "AI in Healthcare")
        self.assertEqual(job["deadline"], "2026-12-15")

    def test_set_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            custom_dir = os.path.join(tmp_dir, "isolated_e2e")
            ai_phd_search.set_data_dir(custom_dir)
            self.assertEqual(ai_phd_search.PROFILE_PATH, os.path.join(custom_dir, "user_profile.md"))
            self.assertEqual(ai_phd_search.DB_PATH, os.path.join(custom_dir, "jobs.db"))
            self.assertEqual(ai_phd_search.BROWSER_PROFILE_DIR, os.path.join(custom_dir, ".browser_profile"))
            ai_phd_search.DB_PATH = self.test_db_path


if __name__ == '__main__':
    unittest.main()
