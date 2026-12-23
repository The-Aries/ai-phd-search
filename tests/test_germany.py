import datetime
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import ai_phd_search as app
import germany

TODAY = datetime.date(2026, 12, 23)
DETAIL_URL = "https://www.mpg.de/100001/phd-position"
ID = "mpg_100001"
RSS = b"""<rss><channel>
    <item><title>PhD position</title><link>https://www.mpg.de/100001/phd-position?tag=1</link></item>
    <item><title>Doktorand (m/w/d)</title><link>https://www.mpg.de/100001/new-slug</link></item>
    <item><title>Postdoctoral researcher (PhD required)</title><link>https://www.mpg.de/100002/postdoc</link></item>
    <item><title>PhD position</title><link>https://other.example/100003/phd</link></item>
    <item><title>Scientific Software Developer</title><link>https://www.mpg.de/100004/ssd</link></item>
</channel></rss>"""


def job_html(country="DE", deadline="2027-01-19", title="PhD Position"):
    return '<script type="application/ld+json">' + json.dumps({
        "@type": "JobPosting",
        "title": title,
        "validThrough": deadline,
        "description": "<p>Example project.</p>",
        "hiringOrganization": {"name": "Example University"},
        "jobLocation": {"address": {"addressCountry": country, "addressLocality": "Berlin"}},
    }) + "</script>"


class GermanySourceTests(unittest.TestCase):
    def test_feed_type_and_canonical_dedup(self):
        self.assertEqual(germany.listing_candidates(RSS), {ID: DETAIL_URL})
        with self.assertRaisesRegex(ValueError, "RSS"):
            germany.listing_candidates(b"<html>not a feed</html>")

    def test_parse_location_deadline_and_type(self):
        result = germany.parse_job(ID, DETAIL_URL, job_html(), TODAY)
        self.assertEqual(result["location"], "Berlin, Germany")
        self.assertEqual(result["description"], "Example project.")
        self.assertEqual(result["deadline"], "2027-01-19")
        self.assertIsNone(germany.parse_job(ID, DETAIL_URL, job_html(country="GB"), TODAY))
        self.assertIsNone(germany.parse_job(ID, DETAIL_URL, job_html(country=""), TODAY))
        self.assertIsNone(germany.parse_job(ID, DETAIL_URL, job_html(deadline="2026-12-22"), TODAY))
        self.assertIsNotNone(germany.parse_job(ID, DETAIL_URL, job_html(deadline="2026-12-23"), TODAY))
        self.assertIsNone(germany.parse_job(ID, DETAIL_URL, job_html(title="Postdoc, PhD required"), TODAY))

    def test_missing_structured_data_is_not_reported_as_no_results(self):
        with self.assertRaisesRegex(ValueError, "JobPosting"):
            germany.parse_job(ID, DETAIL_URL, "<html>unexpected page</html>", TODAY)

    def test_discovery_uses_public_feed_and_detail(self):
        pages = {germany.FEED: RSS, DETAIL_URL: job_html().encode()}
        jobs, failures, count = germany.discover(fetch=pages.__getitem__, pause=lambda _: None, today=TODAY)
        self.assertEqual([x["job_id"] for x in jobs], [ID])
        self.assertEqual(failures, [])
        self.assertEqual(count, 2)

    def test_detail_errors_are_reported(self):
        def fetch(url):
            if url == germany.FEED:
                return RSS
            raise OSError("network down")
        jobs, failures, _ = germany.discover(fetch=fetch, pause=lambda _: None, today=TODAY)
        self.assertFalse(jobs)
        self.assertEqual(failures, [f"{ID}: network down"])

    def test_rechecks_dropped_ads_without_counting_them_as_listed(self):
        pages = {germany.FEED: b"<rss><channel/></rss>", DETAIL_URL: job_html().encode()}
        jobs, failures, count = germany.discover(
            fetch=pages.__getitem__, pause=lambda _: None, today=TODAY,
            previous_ads=[{"job_id": ID, "url": DETAIL_URL}],
        )
        self.assertTrue(jobs[0]["_not_listed"])
        self.assertEqual(failures, [])
        self.assertEqual(count, 2)

    def test_recognizes_doctoral_qualification_titles_without_degree_requirements(self):
        self.assertTrue(germany.is_doctoral("Wissenschaftliche Mitarbeit mit Qualifikationsziel Promotion"))
        self.assertTrue(germany.is_doctoral("Pre-doctoral Researcher"))
        self.assertFalse(germany.is_doctoral("Research Fellow (PhD required)"))


class RegionCliTests(unittest.TestCase):
    def test_default_and_explicit_routes(self):
        with (tempfile.TemporaryDirectory() as directory,
              patch.object(app, "DATA_DIR", directory),
              patch.object(app, "command_scrape") as uk,
              patch.object(app, "command_scrape_germany") as de,
              patch.object(app, "command_scrape_german_universities", return_value=True) as uni):
            for argv in (["scrape"], ["scrape", "--region", "UK"], ["scrape", "--region", "Germany"]):
                with patch("sys.argv", ["ai_phd_search.py", *argv]):
                    app.main()
            self.assertEqual(uk.call_count, 2)
            self.assertEqual(de.call_count, 1)
            uni.assert_called_once_with(0, 8, 12, employer_hosts=[], missing_description_only=False)
            with patch("sys.argv", ["ai_phd_search.py", "scrape", "--region", "global"]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    app.main()
            self.assertEqual(exc.exception.code, 2)

    def test_persistence_repeat_and_region_filtered_view(self):
        german = germany.parse_job(ID, DETAIL_URL, job_html(), TODAY)
        with tempfile.TemporaryDirectory() as directory, patch.object(app, "DB_PATH", Path(directory) / "jobs.db"):
            with app.db_session() as conn:
                app.insert_job(conn, "uk_test", "UK Test PhD", "https://www.findaphd.com/example", source="findaphd")
            results = io.StringIO()
            with patch.object(germany, "discover", return_value=([german], [], 2)), redirect_stderr(results):
                app.command_scrape_germany()
                with app.db_session() as conn:
                    app.update_job(conn, ID, status="pending")
                app.command_scrape_germany()
            self.assertIn("1 new ingested", results.getvalue())
            self.assertIn("0 new ingested", results.getvalue())
            with app.db_session() as conn:
                self.assertEqual(app.get_job(conn, ID)["status"], "pending")
            de = io.StringIO()
            with redirect_stdout(de):
                app.command_list(region="de")
            self.assertIn("Berlin, Germany", de.getvalue())
            self.assertNotIn("UK Test PhD", de.getvalue())
            uk = io.StringIO()
            with redirect_stdout(uk):
                app.command_list(region="uk")
            self.assertIn("UK Test PhD", uk.getvalue())
            self.assertNotIn("Berlin, Germany", uk.getvalue())
