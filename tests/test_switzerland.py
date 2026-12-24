import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.error import HTTPError

import ai_phd_search as app
import swiss_employers as ch

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in ch.EMPLOYERS if config["key"] == key)


def ad_page(url, title, body=BODY, data=None):
    script = f'<script type="application/ld+json">{json.dumps(data)}</script>' if data else ""
    return (f'<link rel="canonical" href="{url}">{script}<main><h1>{title}</h1><p>{body}</p></main>').encode()


class Site:
    """Serve fixed pages; anything else is a 404."""

    def __init__(self, pages):
        self.pages, self.read = pages, []

    def __call__(self, url, host=None, *, exact_path=False, **_):
        self.read.append(url)
        page = self.pages.get(url)
        if page is None:
            raise HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(page, Exception):
            raise page
        return page


class WordingTest(unittest.TestCase):
    def test_doctoral_titles_in_four_languages(self):
        for title in ("PhD position in Robotics", "Doktorand/-in Bodenchemie (w/m/d)", "Zwei Doktorierendenstellen",
                      "Assistant-e doctorant-e en droit", "Assistant·e diplômé·e", "Dottorando in Intelligenza Artificiale",
                      "Promotionsstelle am Institut", "Postdoc/PhD on data analytics", "PhD or Postdoc position"):
            self.assertTrue(ch.is_doctoral(title), title)
        for title in ("Postdoktorand:in in Physik", "Postdoktorand*in (100%)", "Postdoctoral Researcher", "Professor PhD",
                      "PhD Program Coordinator", "Laborantin"):
            self.assertFalse(ch.is_doctoral(title), title)

    def test_assistant_needs_an_own_dissertation(self):
        self.assertTrue(ch.states_track("Sie arbeiten an Ihrer eigenen Dissertation."))
        self.assertTrue(ch.states_track("La rédaction d'une thèse de doctorat est attendue."))
        self.assertFalse(ch.states_track("Sie haben eine abgeschlossene Promotion oder Dissertation."))
        self.assertFalse(ch.states_track("You hold a PhD in physics."))

    def test_deadlines_are_closing_dates_only(self):
        for text, day in (
            ("Please submit your application by 20 January 2099.", "2099-01-20"),
            ("Send it online by the 17th of January 2099.", "2099-01-17"),
            ("Application deadline is January 21, 2099", "2099-01-21"),
            ("Bewerbung bis zum 31. Januar 2099 an uns", "2099-01-31"),
            ("Délai de postulation : 15 janvier 2099", "2099-01-15"),
            ("Applications by 10.01.2099", "2099-01-10"),
        ):
            self.assertEqual(ch.text_deadline(text), day, text)
        for text in ("The contract is limited until 31.12.2099.", "Applications welcome. Starting date is 1 April 2099",
                     "Stellenantritt am 1. Februar 2099. Bewerbungen an uns", "Interviews will be held online on 3 February 2099"):
            self.assertIsNone(ch.text_deadline(text), text)

    def test_the_nearest_word_decides_about_a_date(self):
        self.assertIsNone(ch.text_deadline("Submit a complete application by one of these deadlines. Start date: 1 September 2099"))
        self.assertIsNone(ch.text_deadline("Apply to the doctoral school (next deadline: 15 December 2099)"))
        self.assertEqual(ch.text_deadline("Start as soon as possible. Application deadline: 5 March 2099"), "2099-03-05")

    def test_start_is_read_from_the_facts_of_the_ad(self):
        job = {"title": "PhD in Haptics", "url": "https://x.ch", "description": "Stellenantritt 01.04.2099\nAufgaben"}
        self.assertEqual(ch.overview(job)["start"], "2099-04-01")
        job["description"] = "Starting date: per 1. Februar 2099 oder nach Vereinbarung\nEmployment: full-time"
        self.assertEqual(ch.overview(job)["start"], "1. Februar 2099 oder nach Vereinbarung")


class ReaderTest(unittest.TestCase):
    def center_row(self, key, title, language="en", **fields):
        return {"viewkey": key, "title": title, "language": language, "attributes": {}, "start_date": "2098-12-10T08:00:00",
                "end_date": "2099-02-28T22:00:00", "links": {"directlink": f"https://jobs.uzh.ch/offene-stellen/x/{key}"},
                "szas": {"sza_tasks": f"<p>{BODY}</p>", "sza_department": "Institute X", "sza_email": "x@uzh.ch",
                         "sza_starting_date": "1 March 2099"}, **fields}

    def center(self, rows, total=None, pages=()):
        address = "https://ohws.prospective.ch/public/v1/medium/1002007/jobs?lang=de&offset={}&limit=100"
        pages = {**dict(pages), **{address.format(start): json.dumps({"total": total or len(rows), "jobs": rows[start:start + 100]}).encode()
                 for start in (0, 100, len(rows))}}
        return ch.prospective_ads(Site(pages), employer("uzh"), TODAY)

    def test_career_center_reads_all_pages_and_reports_missing_ads(self):
        rows = [self.center_row(f"k{n}", "PhD position", szas={"sza_tasks": f"{n} {BODY}"}) for n in range(130)]
        ads, listed, failures = self.center(rows)
        self.assertEqual((len(ads), listed), (130, 130))
        self.assertTrue(all("404" in text for text in failures))  # No ad pages are served here.
        self.assertIn("uzh: 1 ads were not delivered", self.center(rows, total=131)[2])

    def test_career_center_folds_translations_but_not_sibling_posts(self):
        pair = [self.center_row("de1", "Doktorand:in Robotik", "de"), self.center_row("en1", "PhD in Robotics")]
        ads, _, _ = self.center(pair, pages={pair[1]["links"]["directlink"]: ad_page(
            pair[1]["links"]["directlink"], "PhD in Robotics", BODY + "Apply by 31 January 2099.")})
        self.assertEqual(ads[0]["deadline"], "2099-01-31")  # From the ad page, not the feed's end of publication.
        self.assertEqual([ad["job_id"] for ad in ads], ["ch_uzh_en1"])
        self.assertEqual(ads[0]["_aliases"], [("ch_uzh_de1", "https://jobs.uzh.ch/offene-stellen/x/de1")])
        self.assertIn("Starting date: 1 March 2099", ads[0]["description"])
        siblings = [self.center_row("a", "PhD in Robotics"), self.center_row("b", "PhD in Vision")]
        self.assertEqual(len(self.center(siblings)[0]), 2)

    def test_employer_category_finds_untitled_phd_but_not_postdoc(self):
        tag = {"10": ["Doktorierende"]}
        ads, _, _ = self.center([self.center_row("a", "Research position", attributes=tag),
                                 self.center_row("b", "Postdoc position", attributes=tag),
                                 self.center_row("c", "Accountant")])
        self.assertEqual([ad["job_id"] for ad in ads], ["ch_uzh_a"])

    def test_list_reader_uses_the_separate_ad_host_and_trusts_only_stated_deadlines(self):
        key = "2dc3b1c0-1111-4222-8333-444455556666"
        ad = f"https://jobs.bfh.ch/offene-stellen/phd/{key}"
        data = {"@type": "JobPosting", "title": "PhD Candidate", "datePosted": "2098-12-10", "validThrough": "2099-01-31"}
        site = Site({"https://www.bfh.ch/en/about-bfh/careers/jobs/": f'<a href="{ad}">PhD Candidate</a>'.encode(),
                     ad: ad_page(ad, "PhD Candidate", data=data)})
        jobs, checks, reports = ch.discover((employer("bfh"),), reader=site, today=TODAY)
        self.assertEqual([(job["job_id"], job["deadline"], job["_posted"]) for job in jobs],
                         [(f"ch_bfh_{key}", None, "2098-12-10")])  # validThrough is only an end of publication here.
        self.assertEqual(reports[0]["outcome"], "complete")

    def test_eth_city_and_posting_date_come_from_the_list(self):
        ad = "https://jobs.ethz.ch/job/view/A1"
        card = """<a href="/job/view/A1"><h3>Doctoral position in Imaging</h3><div>100%, Basel, fixed-term</div>
          <div>23.12.2098 | Doctoral position</div></a>""".encode()
        site = Site({"https://jobs.ethz.ch/": card, ad: ad_page(ad, "Doctoral position in Imaging")})
        jobs, _, _ = ch.discover((employer("ethz"),), reader=site, today=TODAY)
        self.assertEqual((jobs[0]["location"], jobs[0]["_posted"]), ("Basel", "2098-12-23"))

    def test_usi_calls_keep_the_pdf_link_without_inventing_text(self):
        page = """<div class="text_container"><p>USI<br>Faculty of Economics<br>PhD Student Positions<br>
          <a href="https://content.usi.ch/a/idep-phd-2099.pdf">Call (pdf, 1 Kb)</a></p>
          <p>USI<br>Lecturer<br><a href="https://content.usi.ch/a/lecturer.pdf">Bando</a></p></div>""".encode()
        ads, listed, _ = ch.usi_ads(Site({employer("usi")["url"]: page}), employer("usi"), TODAY)
        self.assertEqual((listed, [ad["title"] for ad in ads]), (2, ["PhD Student Positions – Faculty of Economics"]))
        self.assertEqual((ads[0]["description"], ads[0]["deadline"], ads[0]["_unread"]), ("", None, "manual_pdf"))

    def test_fribourg_reads_the_ad_text_behind_the_list(self):
        config = employer("unifr")
        page = """<li class="list-group-item" id="7"><h4>Assistant-e diplômé-e en droit</h4></li>
          <li class="list-group-item" id="8"><h4>Concierge</h4></li>
          <script>url: "//webapps.unifr.ch/sp/ws/ab12/detail/fr/"+id</script>""".encode()
        detail = json.dumps({"content": f"<p>{BODY} Délai de postulation : 15 janvier 2099</p>"}).encode()
        site = Site({config["url"]: page, "https://webapps.unifr.ch/sp/ws/ab12/detail/fr/7": detail})
        ads, listed, failures = ch.fribourg_ads(site, config, TODAY)
        self.assertEqual((listed, failures, [ad["deadline"] for ad in ads]), (2, [], ["2099-01-15"]))


class SyncTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        previous = app.DATA_DIR
        self.addCleanup(app.set_data_dir, previous)
        app.set_data_dir(folder.name)

    def job(self, **fields):
        return {**ch.posting(employer("ethz"), "A", "https://jobs.ethz.ch/job/view/A", "PhD in Haptics", location="Zurich",
                             description=BODY, deadline="2099-02-01", _posted="2098-12-20"), **fields}

    def sync(self, jobs, checks=None, outcome="complete"):
        report = {"key": "ethz", "outcome": outcome, "listed": 9, "phd": len(jobs), "stale": 0,
                  "failures": [] if outcome == "complete" else ["ethz: broken"]}
        with patch.object(ch, "discover", return_value=(jobs, checks or {}, [report])), redirect_stderr(io.StringIO()):
            return app.command_scrape_employers("ch")

    def rows(self, **options):
        output = io.StringIO()
        with redirect_stdout(output):
            app.command_list(region="ch", json_output=True, **options)
        return json.loads(output.getvalue())["jobs"]

    def test_second_run_updates_without_duplicates_and_keeps_the_application(self):
        self.assertTrue(self.sync([self.job()]))
        with redirect_stdout(io.StringIO()):
            app.command_update("ch_ethz_A", status="shortlisted", note="Write to the group")
        self.assertTrue(self.sync([self.job(deadline="2099-03-01", description=BODY + "Changed.")]))
        row, = self.rows(status="shortlisted")
        self.assertEqual(row["deadline"], "2099-03-01")
        self.assertIn("Changed.", row["description"])
        self.assertEqual((row["overview"]["country"], row["overview"]["posted"]), ("Switzerland", "2098-12-20"))

    def test_absence_keeps_an_ad_and_a_removal_hides_it(self):
        self.sync([self.job()])
        self.sync([])
        self.assertEqual(len(self.rows()), 1)
        self.sync([], {"ch_ethz_A": {"url": "https://jobs.ethz.ch/job/view/A", "result": "removed"}})
        self.assertEqual(self.rows(), [])
        self.assertEqual(len(self.rows(include_expired=True)), 1)

    def test_unread_ad_is_never_reported_as_verified(self):
        self.sync([self.job(description="", deadline=None, _unread="manual_pdf")])
        self.assertEqual(self.rows()[0]["evidence"]["official_result"], "manual_pdf")
        self.assertEqual(self.rows(verified_only=True), [])

    def test_a_failed_source_makes_the_run_fail(self):
        self.assertFalse(self.sync([self.job()], outcome="partial"))

    def test_text_list_and_search(self):
        self.sync([self.job(description=BODY + " Fixed-term contract for 4 years. Starting date: 1 March 2099")])
        for word, found in (("haptics", True), ("chemistry", False)):
            output = io.StringIO()
            with redirect_stdout(output):
                app.command_list(region="ch", search=word)
            self.assertEqual("Switzerland | " in output.getvalue(), found)


if __name__ == "__main__":
    unittest.main()
