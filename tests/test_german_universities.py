import datetime
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import ai_phd_search as app
import german_universities as de

TODAY = datetime.date(2026, 12, 23)
ROSTER = (
    "Hs-Nr.\tHochschulname\tHochschulkurzname\tAdressname der Hochschule\tHochschultyp\t"
    "Promotionsrecht\tBundesland\tOrt (Hausanschrift)\tHome Page\n"
    "10\tUniversität Beispiel\tBeispiel U\tUni Beispiel\tUniversitäten\tJa\tBerlin\tBerlin\twww.example.edu\n"
    "20\tHochschule A\tA H\tHS A\tFachhochschulen / HAW\tNein\tBerlin\tBerlin\twww.a.example.edu\n"
).encode("cp1252")
DIRECTORY = """<h3 class="akjobs-institutions-section-heading">Hochschulen in Deutschland (1)</h3>
<div class="akjobs-institutions-grid"><a class="institution-card" href="https://akademische-jobs.de/hochschulen/beispiel/">
<div class="institution-full-name">Universität Beispiel</div><div class="institution-short-name">Uni Beispiel</div></a></div>
<h3 class="akjobs-institutions-section-heading">Hochschulen in Österreich (1)</h3><div class="akjobs-institutions-grid"></div>
"""


def card(number, org, title, deadline="30.01.2027"):
    return f"""<article class="akjobs-job-card" data-job-id="{number}">
    <h3 class="akjobs-job-card__title"><a href="{de.BASE}/job/test-{number}/">{title}</a></h3>
    <div class="akjobs-job-card__company">{org}</div>
    <div class="akjobs-job-card__badges">Frist: {deadline}</div>
    </article>"""


PAGE2 = de.BASE + "/phd-doktorand/page/2/"
BOARD1 = '<div class="akjobs-hub-listings__grid">' + (
    card(1, "Uni Beispiel", "PhD Position")
    + card(2, "Uni Beispiel", "Postdoc (PhD required)")
    + card(3, "Foreign University", "PhD Position")
    + card(4, "Uni Beispiel", "PhD Position", "01.01.2026")
) + f'</div><a class="next page-numbers" href="{PAGE2}">Next</a>'
BOARD2 = '<div class="akjobs-hub-listings__grid">' + card(1, "Uni Beispiel", "PhD Position") + '</div>'


class GermanUniversitiesTests(unittest.TestCase):
    def test_hrk_independent_rights_and_country_directory(self):
        rows, invalid = de.parse_hrk(ROSTER)
        self.assertEqual(invalid, 0)
        self.assertEqual(rows["10"]["kind"], "Universitäten")
        self.assertEqual(rows["10"]["doctoral_rights"], "yes")
        self.assertEqual(rows["20"]["doctoral_rights"], "no")
        self.assertEqual(rows["20"]["cooperative_doctorates"], "not_in_hrk_export")
        directory = de.parse_directory(DIRECTORY)
        self.assertEqual(len(directory), 1)
        lookup, counts = de.institution_lookup(rows, directory)
        self.assertEqual(lookup["uni beispiel"], "10")
        self.assertEqual(counts["unmatched_profiles"], 0)

    def test_rejects_postdoc_expired_and_unmapped(self):
        found, next_, counts = de.parse_listing_page(BOARD1, {"uni beispiel": "10"}, TODAY)
        self.assertEqual(len(found), 1)
        self.assertEqual(next_, PAGE2)
        self.assertEqual(counts["no_explicit_doctoral_title"], 1)
        self.assertEqual(counts["unmapped_or_foreign_cards"], 1)
        self.assertEqual(counts["expired_cards"], 1)
        with self.assertRaises(ValueError):
            de.parse_listing_page("<html>challenge</html>", {}, TODAY)

    def test_medical_employer_does_not_inflate_roster(self):
        directory = DIRECTORY.replace("beispiel/", "clinic/").replace("Uni Beispiel", "Clinic")
        directory = directory.replace("Universität Beispiel", "Example Clinic")
        board = BOARD2.replace("Uni Beispiel", "Clinic").replace(
            "Frist:", '<span class="akjobs-badge--fachgebiet">Biologie</span> Frist:'
        ).replace("<h3", '<div class="akjobs-job-card__date">20.12.2026</div><h3')
        cfg = {"aliases": {}, "boards": {}, "manual": {}, "medical_centres": {"clinic": "clinic.de"}}
        pages = {de.HRK: ROSTER, de.DIRECTORY: directory, de.BOARD: board}
        with tempfile.TemporaryDirectory() as path, patch.object(de, "_config", return_value=cfg):
            jobs, _, report = de.run(path, reader=pages.__getitem__, today=TODAY)
        self.assertEqual(report["roster_entries"], 2)
        self.assertEqual(report["medical_centres"][0]["aggregate_candidates"], 1)
        self.assertEqual(jobs[0]["institution"], "Example Clinic")
        self.assertEqual((jobs[0]["_posted"], jobs[0]["_subjects"]), ("2026-12-20", "Biologie"))

    def test_screening_distinguishes_start_deadline_and_term(self):
        job = {"title": "PhD", "url": "https://uni.de/ad",
               "description": "Bewerbung bis zum 15.01.2027. Beginn: 01.03.2027 für drei Jahre mit Industriepartner."}
        result = de.overview(job)
        self.assertEqual(result["start"], "2027-03-01")
        self.assertEqual(result["duration"], "drei Jahre")
        self.assertTrue(result["industry_signal"])
        result = de.overview({**job, "description": "Apply by 12 March 2027."})
        self.assertIsNone(result["start"])
        self.assertIsNone(result["industry_signal"])

    def test_short_first_contract_is_not_shown_as_the_whole_term(self):
        job = {"title": "PhD", "url": "https://uni.de/ad"}
        for text, expected in (
            ("Die Stelle ist befristet auf 1 Jahr. Eine Weiterbeschäftigung von 2 Jahren ist vorgesehen.", "initial 1 Jahr"),
            ("Befristet auf 1 Jahr.", "1 Jahr"),
            ("Contract for 3 years. An extension is possible.", "3 years"),
        ):
            self.assertEqual(de.overview({**job, "description": text})["duration"], expected)

    def test_charite_pagination_title_and_empty_state(self):
        cfg = {"url": "https://karriere.charite.de/stellenangebote",
               "institution": "Charité", "city": "Berlin"}

        def reader(url):
            if "PhD" not in url:
                return '<div class="col-8"><p>Leider gibt es keine Stellenangebote</p></div>'
            page = url[-1]
            title = "PhD in biology" if page == "1" else "Postdoktorand"
            return ('<div class="result_txt"><strong>2</strong></div>'
                    f'<div class="result-list-item"><a href="/stellenangebote/detail/{page}">'
                    f'<h2>{title}</h2>Other PhD applicants</a></div>')

        jobs = de.charite_jobs(reader, cfg, TODAY)
        self.assertEqual([j["title"] for j in jobs], ["PhD in biology"])
        with self.assertRaises(ValueError):
            de.charite_jobs(lambda _: reader("PhD1"), cfg, TODAY)
        with self.assertRaises(ValueError):
            de.charite_jobs(lambda _: '<div id="js-nosearchresults-text">Leider gibt es keine Stellenangebote</div>',
                            cfg, TODAY)

    def test_pagination_unique_id_and_coverage_status(self):
        pages = {de.HRK: ROSTER, de.DIRECTORY: DIRECTORY, de.BOARD: BOARD1, PAGE2: BOARD2}
        cfg = {"aliases": {}, "boards": {}, "manual": {"20": "Manual route"}}
        with tempfile.TemporaryDirectory() as path, patch.object(de, "_config", return_value=cfg):
            jobs, official, report = de.run(path, reader=pages.__getitem__, today=TODAY)
            self.assertEqual([x["job_id"] for x in jobs], ["academicde_1"])
            self.assertEqual(official, [])
            self.assertEqual(report["counts"]["aggregate_pages"], 2)
            self.assertFalse(report["counts"]["aggregate_truncated"])
            self.assertEqual(report["institutions"][1]["manual_check"], "Manual route")
            de.write_report(path, report)
            self.assertTrue((Path(path)/"de-coverage.json").exists())
            self.assertTrue((Path(path)/"de-coverage.csv").exists())
            _, _, capped = de.run(
                path, max_pages=1, reader=pages.__getitem__, today=TODAY,
                detail_attempts={"academicde_999": "2026-12-22"},
                detail_outcomes={"academicde_999": "detail_failed"},
            )
            self.assertTrue(capped["counts"]["aggregate_truncated"])
            self.assertEqual(capped["detail_attempts"]["academicde_999"], "2026-12-22")
            self.assertEqual(capped["detail_outcomes"]["academicde_999"], "detail_failed")
            self.assertEqual(capped["institutions"][0]["search_tier"], "aggregate_partial")
            self.assertEqual(report["institutions"][0]["search_tier"], "aggregate_board")

    def test_only_accepts_original_supported_attribution(self):
        with self.assertRaises(ValueError):
            de.safe_url("https://fakeuser@akademische-jobs.de/foo")
        def ad(country, deadline):
            return """<script type="application/ld+json">""" + json.dumps({
                "@type": "JobPosting", "jobLocation": {"address": {"addressCountry": country}},
                "validThrough": deadline,
            }) + """</script><main><a href="https://jobs.example.edu/a">Zur Bewerbung</a></main>"""
        self.assertEqual(de.read_original(ad("DE","2027-01-30"), TODAY, "https://www.example.edu"), (
            "https://jobs.example.edu/a", datetime.date(2027,1,30), ""
        ))
        self.assertIsNone(de.read_original(ad("CH", "2027-01-30"), TODAY))
        self.assertIsNone(de.read_original(ad("DE", "2025-01-30"), TODAY))
        self.assertEqual(de.read_original(ad("DE", "2027-01-30"), TODAY)[0], "")
        self.assertEqual(de.read_original(
            ad("DE", "2027-01-30"), TODAY, trusted_hosts=("jobs.example.edu",),
        )[0], "https://jobs.example.edu/a")
        original_label = ad("DE", "2027-01-30").replace("Zur Bewerbung", "Zur Original-Stellenanzeige ↗")
        self.assertEqual(de.read_original(original_label, TODAY)[0], "https://jobs.example.edu/a")

    def test_curated_original_and_title_require_trusted_publisher(self):
        pages = {de.HRK: ROSTER, de.DIRECTORY: DIRECTORY, de.BOARD: BOARD1, PAGE2: BOARD2}
        job_id = "academicde_1"
        cfg = {
            "aliases": {}, "boards": {}, "manual": {},
            "original_links": {job_id: "https://jobs.example.edu/advert"},
            "original_match_titles": {job_id: "Published doctoral title with a distinctive reference"},
        }
        with tempfile.TemporaryDirectory() as path, patch.object(de, "_config", return_value=cfg):
            jobs, _, _ = de.run(path, reader=pages.__getitem__, today=TODAY)
            self.assertEqual(jobs[0]["url"], cfg["original_links"][job_id])
            self.assertEqual(jobs[0]["_publisher_title"], cfg["original_match_titles"][job_id])
            cfg["original_links"][job_id] = "https://unrelated.example/advert"
            jobs, _, report = de.run(path, reader=pages.__getitem__, today=TODAY)
            self.assertEqual(jobs[0]["url"], "https://akademische-jobs.de/job/test-1/")
            self.assertIsNone(jobs[0]["_publisher_title"])
            self.assertIn("untrusted host", report["failures"][0])

    def test_official_link_selector_dedups_and_validates_deadline(self):
        page = """<article><h3><a href="/abc">Doctoral Researcher</a></h3>Frist 1.2.2027</article>
        <article><h3><a href="/abc">Doctoral Researcher</a></h3>Frist 1.2.2027</article>
        <article><h3><a href="/expired">Promotionsstelle</a></h3>Frist 30.1.2025</article>"""
        jobs = de.direct_board_jobs(page, {"link_selector":"h3 a", "url":"https://example.edu/jobs",
                                           "deadline_container":"article"},
                                    {"city":"Berlin","institution":"University"}, TODAY)
        self.assertEqual(len(jobs),1)
        self.assertEqual(jobs[0]["deadline"],"2027-02-01")
        self.assertEqual(jobs[0]["url"],"https://example.edu/abc")

    def test_bite_public_only_and_expired(self):
        cfg = {"widget":"https://cs-assets.b-ite.com/uni/jobs.js", "url":"https://uni.example.edu/jobs",
               "category":"wissenschaftlich", "posting_host":"jobs.example.edu"}
        def reader(url, *args, **kwargs):
            if url == cfg["widget"]:
                return b'var publicJobId = "0123456789012345678901234567890123456789";'
            self.assertIn("channel=0", url)
            self.assertEqual(kwargs["headers"]["X-BITE-Origin"], cfg["url"])
            return json.dumps({"advertisements":[
                {"title":"Doktorand", "custom_field1":"wissenschaftlich",
                 "channel0EndDate":"2027-01-01", "url":{"href":"https://jobs.example.edu/job"}},
                {"title":"PhD Candidate", "custom_field1":"wissenschaftlich",
                 "channel0EndDate":"2025-01-01", "url":{"href":"https://jobs.example.edu/expired"}},
                {"title":"PhD Candidate", "custom_field1":"administrative",
                 "channel0EndDate":"2027-01-01", "url":{"href":"https://jobs.example.edu/other"}},
            ]})
        jobs=de.bite_board_jobs(reader,cfg,{"city":"Berlin","institution":"University"},TODAY)
        self.assertEqual(len(jobs),1)
        self.assertIsNone(jobs[0]["deadline"])

    def test_cli_preserves_uk_and_dedups_official_links(self):
        row={"job_id":"academicde_1","title":"PhD Position","url":"https://example.edu/job",
             "source":de.SOURCE,"deadline":"2099-12-30"}
        other={**row,"job_id":"deuni_1","source":de.DIRECT_SOURCE}
        report={"roster_source":de.HRK,"checked_at":"2026-12-23","counts":{"aggregate_pages":1},
                "failures":[],"doctoral_rights":{},"institutions":[{
                     "kind":"Universitäten","doctoral_rights":"yes","aggregator_profile":de.DIRECTORY,
                     "aggregate_candidates":1,"direct_candidates":1,"primary_links":1,"official_board":"https://example.edu",
                     "official_board_status":"reached_listing","manual_check":""}]}
        with tempfile.TemporaryDirectory() as path, patch.object(app,"DATA_DIR",path), \
             patch.object(app,"DB_PATH",str(Path(path)/"jobs.db")), \
             patch.object(de,"run",return_value=([row],[other],report)), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with app.db_session() as conn:
                app.insert_job(conn,"uk-demo","UK PhD","https://www.findaphd.com/demo", source="findaphd")
            self.assertTrue(app.command_scrape_german_universities())
            self.assertTrue(app.command_scrape_german_universities())
            with app.db_session() as conn:
                self.assertEqual(app.get_canonical_job_id(conn,"academicde_1"),"deuni_1")
            out = io.StringIO()
            with redirect_stdout(out):
                app.command_list(region="de")
            self.assertIn("PhD Position",out.getvalue())
            self.assertNotIn("UK PhD",out.getvalue())

    def test_exact_url_merge_never_overwrites_two_tracked_records(self):
        with tempfile.TemporaryDirectory() as path, patch.object(app,"DB_PATH",str(Path(path)/"jobs.db")):
            with app.db_session() as conn:
                # A shortlist status survives merge into the already tracked record.
                app.insert_job(conn,"saved","First PhD","https://example.edu/unique",source=de.SOURCE,status="shortlisted")
                app.insert_job(conn,"copy","First PhD","https://example.edu/unique",source=de.DIRECT_SOURCE)
                app.insert_job(conn,"held","Second PhD","https://example.edu/conflict",source=de.SOURCE,status="pending")
                app.insert_job(conn,"applied","Second PhD","https://example.edu/conflict",source=de.DIRECT_SOURCE,status="applied")
                self.assertEqual(app.merge_german_url_duplicates(conn),(1,1))
                self.assertEqual(app.get_canonical_job_id(conn,"copy"),"saved")
                self.assertEqual(app.get_job(conn,"saved")["status"],"shortlisted")
                self.assertEqual(app.get_job(conn,"held")["status"],"pending")
                self.assertEqual(app.get_job(conn,"applied")["status"],"applied")
