import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import ai_phd_search as app
import dutch_employers as employers
import german_universities
import netherlands as nl


KEY = "academictransfer_123"
PATH = "/en/jobs/123/phd-in-sensor-design/"
AD = f"https://{nl.HOST}{PATH}"
TITLE = "PhD in Sensor Design"
TODAY = "2099-01-01"
DUTCH_DATE = "2099-01-31"
EXCERPT = ("Develop new sensors with our team in a four year project that combines optical measurements, "
           "embedded software and field experiments…")


def ad_page(url=AD, requirements="Experience is helpful.", closing="2099-01-30T23:30:00Z"):
    return f"""
    <link rel="canonical" href="{url}">
    <section><h1>{TITLE}</h1>
      <span>Deadline <time datetime="{closing}">31 Jan</time></span>
      <div>
        <section><h2><span>Job description</span></h2><p>Develop new sensors.</p></section>
        <section><h2>Requirements</h2><p>{requirements}</p></section>
      </div>
      <aside>Other vacancies</aside>
    </section>
    """


def vacancy(number=123, title=TITLE, language="en", **fields):
    slug = german_universities.normalized(title).replace(" ", "-")
    return {"external_id": number, "title": title, "language_code": language, "is_active": True,
            "absolute_url": f"https://{nl.HOST}/{language}/jobs/{number}/{slug}/", "organisation": 7,
            "city": "Delft", "end_date": "2099-01-31T23:59:59+01:00", "excerpt": EXCERPT, **fields}


class FakeApi:
    """Serve the paginated search API per interface language, plus employer names."""

    def __init__(self, en, nl_rows=None, total=None, names=None):
        self.rows = {"en": en, "nl": en if nl_rows is None else nl_rows}
        self.total, self.requests = total, []
        self.names = names or {"id": 7, "name": "TUD", "translations": [
            {"language_code": "nl", "name": "TU voorbeeld"}, {"language_code": "en", "name": "Example University"}]}

    def __call__(self, url, host=None, *, headers=None, exact_path=False):
        language, query = headers["Accept-Language"], parse_qs(urlsplit(url).query)
        if "/organisations/" in url:
            return json.dumps({"count": 1, "next": None, "results": [self.names]})
        offset = int(query["offset"][0])
        self.requests.append((language, offset))
        rows = self.rows[language]
        page = rows[offset:offset + nl.PAGE_SIZE]
        more = offset + nl.PAGE_SIZE < len(rows)
        return json.dumps({"count": self.total or len(rows), "results": page,
                           "next": nl.vacancies_url(offset + nl.PAGE_SIZE) if more else None})


class AcademicTransferTests(unittest.TestCase):
    def test_every_page_is_read_in_both_languages(self):
        api = FakeApi([vacancy(n, f"PhD project {n}") for n in range(120)])
        jobs, report = nl.list_vacancies(api)
        self.assertEqual(len(jobs), 120)
        self.assertEqual(api.requests, [(lang, offset) for lang in ("en", "nl") for offset in (0, 50, 100)])
        self.assertEqual(report["pages"], 6)
        self.assertFalse(report["limited"] or report["failures"])

    def test_language_merge_is_a_union_that_prefers_each_ads_own_language(self):
        shared_en = vacancy(1, "PhD in Optics", "en")
        shared_nl = vacancy(2, "Promovendus Optica", "nl")
        api = FakeApi([shared_en, {**shared_nl, "title": "English view"}, vacancy(3, "PhD only in English")],
                      [{**shared_en, "title": "Dutch view"}, shared_nl, vacancy(4, "Promovendus alleen NL", "nl")])
        jobs = {job["job_id"]: job["title"] for job in nl.list_vacancies(api)[0]}
        self.assertEqual(jobs, {
            "academictransfer_1": "PhD in Optics", "academictransfer_2": "Promovendus Optica",
            "academictransfer_3": "PhD only in English", "academictransfer_4": "Promovendus alleen NL"})

    def test_postdoc_only_ads_are_left_out(self):
        jobs, report = nl.list_vacancies(FakeApi([
            vacancy(1, "Postdoctoral Researcher Imaging"), vacancy(2, "PhD/Postdoc in Optics"), vacancy(3, "Arts-onderzoeker")]))
        self.assertEqual([job["job_id"] for job in jobs], ["academictransfer_2", "academictransfer_3"])
        self.assertEqual((report["postdocs"], report["failures"]), (["academictransfer_1"], []))

    def test_capped_or_short_listing_is_not_reported_as_complete(self):
        rows = [vacancy(n, f"PhD project {n}") for n in range(120)]
        jobs, report = nl.list_vacancies(FakeApi(rows), max_pages=1)
        self.assertEqual((len(jobs), report["limited"], report["failures"]), (50, True, []))
        _, report = nl.list_vacancies(FakeApi(rows[:3], total=5))
        self.assertTrue(report["limited"])
        self.assertIn("en: read 3 of 5 reported jobs", report["failures"])

    def test_repeated_page_or_changed_filters_stop_pagination(self):
        rows = [vacancy(n, f"PhD project {n}") for n in range(nl.PAGE_SIZE)]

        def page(following):
            return lambda *a, **k: json.dumps({"count": 200, "results": rows, "next": following})

        jobs, tally, limited, failures = nl.api_listing(page(nl.vacancies_url(50)), "en", 0)
        self.assertEqual((len(jobs), tally["pages"], limited), (50, 1, True))
        self.assertIn("repeated vacancy IDs", failures[0])
        changed = nl.vacancies_url(50).replace("function_types=9", "function_types=1")
        self.assertIn("changed the filters", nl.api_listing(page(changed), "en", 0)[3][0])

    def test_later_page_failure_keeps_earlier_ads_but_total_failure_raises(self):
        api = FakeApi([vacancy(n, f"PhD project {n}") for n in range(60)])

        def flaky(url, *args, **kwargs):
            if "offset=50" in url:
                raise OSError("connection reset")
            return api(url, *args, **kwargs)

        jobs, report = nl.list_vacancies(flaky)
        self.assertEqual((len(jobs), report["limited"], len(report["failures"])), (50, True, 2))
        with self.assertRaises(ValueError):
            nl.list_vacancies(lambda *a, **k: "<main>Access temporarily unavailable</main>")
        empty, report = nl.list_vacancies(FakeApi([]))
        self.assertEqual((empty, report["failures"]), ([], []))

    def test_public_employer_name_replaces_internal_code(self):
        self.assertEqual(nl.list_vacancies(FakeApi([vacancy()]))[0][0]["institution"], "Example University")
        bare = {"id": 7, "name": "Example", "translations": []}
        self.assertEqual(nl.list_vacancies(FakeApi([vacancy()], names=bare))[0][0]["institution"], "Example")

    def test_same_id_other_language_preserves_sections_and_ignores_related_ads(self):
        dutch = AD.replace("/en/jobs/", "/nl/jobs/")
        check = nl.parse_ad(ad_page(dutch), KEY, AD, TODAY)
        self.assertEqual((check["result"], check["deadline"]), ("verified_open", DUTCH_DATE))
        self.assertIn("Develop new sensors.", check["description"])
        self.assertIn("Experience is helpful.", check["description"])
        self.assertNotIn("Other vacancies", check["description"])
        self.assertEqual(nl.parse_ad(ad_page(AD.replace("/123/", "/456/")), KEY, AD, TODAY)["result"], "not_verified")
        self.assertIsNone(nl.ad_link(PATH + "apply/"))
        self.assertIsNone(nl.ad_link("//other.example" + PATH))

    def test_detail_budget_goes_to_missing_text_then_stalest(self):
        def ad(number, full, checked=None):
            return {"job_id": f"academictransfer_{number}", "url": f"https://{nl.HOST}/en/jobs/{number}/phd/",
                    "deadline": None, "needs_full_description": not full, "official_checked_at": checked}

        ads = [ad(1, True), ad(2, False, "2099-01-01"), ad(3, False), ad(4, True, "2098-01-01")]
        read = []

        def reader(url, *args, **kwargs):
            read.append(int(url.split("/")[5]))
            raise OSError("offline")

        nl.verify_ads(reader, ads, 3, TODAY)
        self.assertEqual(read, [3, 1, 4])


def job_ad(url, title=TITLE, description="Full text. " * 80, valid="2099-01-31T22:59:59Z"):
    data = {"@type": "JobPosting", "title": title, "description": f"<p>{description}</p>", "validThrough": valid}
    return (f'<link rel="canonical" href="{url}"><h1>{title}</h1>'
            f'<script type="application/ld+json">{json.dumps(data)}</script>')


class SiteReader:
    def __init__(self, pages):
        self.pages, self.requests = pages, []

    def __call__(self, url, host=None, *, headers=None, exact_path=False):
        self.requests.append(url)
        page = self.pages.get(url, 404)
        if isinstance(page, int):
            raise HTTPError(url, page, "publisher response", {}, None)
        if isinstance(page, Exception):
            raise page
        return page.encode()


class DutchEmployerTests(unittest.TestCase):
    def test_an_error_in_one_reader_is_reported_as_a_failed_source(self):
        def scan(read, config, today):
            raise TypeError("wrong type")
        jobs, _, report = employers.scan_employer({"key": "example", "name": "Example", "scan": scan}, lambda *_, **__: b"", today=TODAY)
        self.assertEqual((jobs, report["outcome"], report["failures"]), ([], "failed", ["example: TypeError: wrong type"]))

    base = "https://jobs.example.nl"

    def scan(self, config, pages, **options):
        reader = SiteReader(pages)
        jobs, checks, report = employers.scan_employer(
            {"key": "example", "name": "Example University", **config}, reader, today=TODAY, **options)
        return jobs, checks, report, reader

    def test_configured_keys_are_unique_and_cannot_be_confused(self):
        keys = [config["key"] for config in employers.EMPLOYERS]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertFalse([key for key in keys if "_" in key])

    def test_public_service_identity_and_exclusive_deadline(self):
        org = "Example ministry"
        url = "https://www.werkenvoornederland.nl/vacatures/duaal-phd-ai-OM-2026-6097"
        config = next(c for c in employers.EMPLOYERS if c["key"] == "rijk")
        data = {"@type": "JobPosting", "hiringOrganization": {"name": org}, "validThrough": "2027-01-11"}
        html = (f'<script type="application/ld+json">{json.dumps(data)}</script>'
                f'<link rel="canonical" href="{url}"><h1>Duaal PhD AI: Transformatie van complexe softwaresystemen</h1>'
                '<span class="vacancy-publication-end">Solliciteer voor 11 januari 2027</span>')
        jobs, _, report, _ = self.scan(config, {
            config["url"]: f"<urlset><url><loc>{url}</loc></url></urlset>", url: html})
        self.assertEqual(report["outcome"], "complete")
        self.assertEqual((jobs[0]["institution"], jobs[0]["deadline"]), (org, "2027-01-10"))
        other = {"job_id": KEY, "institution": org, "deadline": "2027-01-10",
                 "title": "Duaal promotietraject AI-ondersteunde transformatie van complexe softwaresystemen"}
        self.assertEqual(employers.match_postings([other], jobs)[0], {jobs[0]["job_id"]: KEY})
        self.assertFalse(employers.match_postings([{**other, "institution": "Other ministry"}], jobs)[0])
        self.assertFalse(employers.match_postings([{**other, "deadline": None}], jobs)[0])
        self.assertFalse(employers.match_postings([other, {**other, "job_id": "other"}], jobs)[0])

    def test_titles(self):
        for title in ("PhD position in Optics", "Promovendus Optica", "PhD/Postdoc in Neuroimaging",
                      "A postdoc or PhD-student in NeuroAI", "vacatures phd postdoc in neuroimaging", "Two PhDs in Optics"):
            self.assertTrue(employers.is_doctoral(title), title)
        for title in ("Postdoc for a PhD graduate", "Medewerker PhD Office", "PhD coordinator", "Lecturer"):
            self.assertFalse(employers.is_doctoral(title), title)

    def test_only_labelled_application_deadlines_are_read(self):
        for text, date in (
            ("The deadline for applications is January 1, 2099.", "2099-01-01"),
            ("Please apply no later than 15 January 2099 via the button", "2099-01-15"),
            ("Only applications received before 31 December 2098 can be considered", "2098-12-31"),
            ("The deadline for submissions is 11th January 2099; late", "2099-01-11"),
            ("Reageren op deze vacature kan tot 23 januari 2099.", "2099-01-23"),
            ("Reageer t/m 31-12-2098 4322", "2098-12-31"),
            ("Solliciteren kan tot en met: 01-02-2099", "2099-02-01"),
            ("Closing date: 2099-01-15", "2099-01-15"),
            ("Starting date 1 April 2099. Interviews on 23 February 2099.", None),
            ("Deadline: 31 February 2099", None),
        ):
            self.assertEqual(employers.text_deadline(text), date, text)

    def test_feed_keeps_full_text_and_ignores_channel_expiry(self):
        feed = f"""<rss xmlns:g="http://base.google.com/ns/1.0"><channel>
          <item><title>{TITLE} (Delft, NL)</title><link>{self.base}/job/a/11/</link><g:id>11</g:id>
            <g:location>Delft, NL</g:location><g:expiration_date>2099-03-01</g:expiration_date>
            <description><![CDATA[&lt;p&gt;Develop sensors.&lt;/p&gt;&lt;p&gt;Second part.&lt;/p&gt;]]></description></item>
          <item><title>Postdoc (Delft, NL)</title><link>{self.base}/job/b/12/</link><g:id>12</g:id>
            <g:location>Delft, NL</g:location><description>x</description></item></channel></rss>"""
        table = (f'<table><tr class="data-row"><td><a href="/job/a/11/">{TITLE}</a></td>'
                 '<td headers="hdrShifttype">31 Jan 2099</td></tr></table>')
        config = {"kind": "feed", "url": f"{self.base}/feed.xml"}
        jobs, _, report, _ = self.scan(config, {config["url"]: feed})
        self.assertEqual((report["listed"], report["phd"], report["outcome"]), (2, 1, "complete"))
        self.assertEqual((jobs[0]["job_id"], jobs[0]["title"], jobs[0]["location"]), ("nl_example_11", TITLE, "Delft"))
        self.assertEqual(jobs[0]["description"], "Develop sensors.\nSecond part.")
        self.assertIsNone(jobs[0]["deadline"])
        config.update(dates=self.base + "/all/{}/", step=25)
        jobs = self.scan(config, {config["url"]: feed, f"{self.base}/all/0/": table})[0]
        self.assertEqual(jobs[0]["deadline"], DUTCH_DATE)

    def test_result_pages_are_followed_until_nothing_new_appears(self):
        ads = {n: f"{self.base}/ads/{n}" for n in (1, 2, 3)}
        config = {"kind": "list", "url": f"{self.base}/ads", "page": "page={}", "id": r"/ads/(\d+)"}
        pages = {f"{config['url']}?page={n}": "".join(f'<a href="/ads/{i}"><h3>PhD {i}</h3></a>' for i in ids)
                 for n, ids in enumerate(((1, 2), (3,), (3,)))}
        pages.update({url: job_ad(url, f"PhD {n}") for n, url in ads.items()})
        jobs, _, report, reader = self.scan(config, pages)
        self.assertEqual([job["job_id"] for job in jobs], ["nl_example_1", "nl_example_2", "nl_example_3"])
        self.assertEqual({job["deadline"] for job in jobs}, {DUTCH_DATE})
        self.assertNotIn(f"{config['url']}?page=3", reader.requests)
        self.assertEqual(self.scan(config, {f"{config['url']}?page=0": "<p>Loading</p>"})[2]["outcome"], "failed")

    def test_ads_hidden_by_a_reordered_list_are_reread_or_reported(self):
        config = {"kind": "list", "url": f"{self.base}/ads", "page": "page={}", "id": r"/ads/(\d+)"}

        def scan(*passes):
            queue = [ids for numbers in passes for ids in (*numbers, ())]

            def read(url, *args, **options):
                if "?page=" in url:
                    return "".join(f'<a href="/ads/{i}">PhD {i}</a>' for i in queue.pop(0))
                return job_ad(url, f"PhD {url.rsplit('/', 1)[1]}")
            jobs, _, report = employers.scan_employer({"key": "example", "name": "Example", **config}, read, today=TODAY)
            return len(jobs), report["outcome"], len(queue)
        self.assertEqual(scan([(1, 2), (3, 4)]), (4, "complete", 0))
        self.assertEqual(scan([(1, 2), (2, 3)], [(1, 2), (3, 4)]), (4, "complete", 0))
        self.assertEqual(scan([(1, 2), (2, 3)], [(1, 2), (2, 3)]), (3, "partial", 0))

    def test_ids_survive_slashes_in_ad_titles(self):
        umcg = next(config for config in employers.EMPLOYERS if config["key"] == "umcg")
        self.assertRegex("/-/vacatures/phd-in-pet/ct-imaging/10419-02s000abcd", f"^{umcg['id']}$")

    def test_sitemap_prefers_english_copy_and_skips_stale_or_untitled_ads(self):
        english, dutch = f"{self.base}/en/vacancies/phd-optics-5", f"{self.base}/vacatures/phd-optica-5"
        stale, plain = f"{self.base}/vacatures/promovendus-weg-6", f"{self.base}/vacatures/cell-biology-of-ageing-7"
        sitemap = ('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                   + "".join(f"<url><loc>{u}</loc></url>" for u in (english, dutch, stale, plain)) + "</urlset>")
        config = {"kind": "sitemap", "url": f"{self.base}/sitemap.xml", "id": r"/(?:en/vacancies|vacatures)/.+-(\d+)"}
        pages = {config["url"]: sitemap, english: job_ad(english), plain: job_ad(plain, "Cell biology of ageing")}
        jobs, _, report, _ = self.scan(config, pages)
        self.assertEqual([job["url"] for job in jobs], [english])
        self.assertEqual((report["stale"], report["outcome"]), (1, "complete"))
        jobs = self.scan(config, pages, known={"cell biology of ageing 7"})[0]
        self.assertEqual([job["_hinted"] for job in jobs], [False, True])

    def test_wrong_utf16_declaration_is_tolerated(self):
        url = f"{self.base}/vacatures/phd-a"
        config = {"kind": "sitemap", "url": f"{self.base}/rss", "id": r"/vacatures/([^/]+)"}
        rss = f'<?xml version="1.0" encoding="utf-16"?><rss><channel><item><title>PhD A</title><link>{url}</link></item></channel></rss>'
        self.assertEqual(self.scan(config, {config["url"]: rss, url: job_ad(url)})[2]["phd"], 1)

    def test_redirected_or_unrelated_page_is_not_accepted_as_the_ad(self):
        config = {"name": "Example", "key": "example"}
        url = f"{self.base}/ads/1"
        self.assertIsNone(employers.read_ad(job_ad(f"{self.base}/ads", "All vacancies"), config, url, TITLE))
        teaser = employers.read_ad(job_ad(url, description="Only a teaser."), config, url)
        self.assertEqual((teaser["title"], teaser["description"]), (TITLE, ""))

    def test_displayed_date_can_override_a_shifted_structured_date(self):
        url = f"{self.base}/ads/1"
        page = job_ad(url, valid="2099-02-01T13:00:00+0100") + "<main>Reageer t/m 31-01-2099</main>"
        self.assertEqual(employers.read_ad(page, {"body": "main"}, url)["deadline"], "2099-02-01")
        self.assertEqual(employers.read_ad(page, {"body": "main", "text_date": True}, url)["deadline"], DUTCH_DATE)

    def test_countdown_gives_a_stable_deadline_and_stays_out_of_the_text(self):
        url = f"{self.base}/ads/1"
        config = {"body": "main", "days_left": ".left"}
        results = []
        for today, days in (("2099-01-01", 31), ("2099-01-31", 1)):
            page = (f'<link rel="canonical" href="{url}"><h1>{TITLE}</h1><main><p class="left">Je hebt nog {days} dag(en)'
                    f' om te solliciteren</p>{"Full text. " * 80}</main>')
            results.append(employers.read_ad(page, config, url, today=today))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["deadline"], DUTCH_DATE)
        self.assertNotIn("dag(en)", results[0]["description"])

    def test_research_posts_need_a_promised_phd_track(self):
        texts = {1: "Je doorloopt een volledig promotietraject.", 2: "Er is een mogelijkheid om te promoveren.",
                 3: "Je werkt op de polikliniek."}
        config = {"kind": "list", "url": f"{self.base}/ads", "id": r"/ads/(\d+)"}
        title = "Arts-onderzoeker Cardiologie"
        pages = {config["url"]: "".join(f'<a href="/ads/{n}">{title}</a>' for n in texts)}
        pages.update({f"{self.base}/ads/{n}": job_ad(f"{self.base}/ads/{n}", title, "Work. " * 150 + text)
                      for n, text in texts.items()})
        jobs = self.scan(config, pages)[0]
        self.assertEqual([(job["job_id"], job["_hinted"]) for job in jobs], [("nl_example_1", False)])
        self.assertFalse(employers.RESEARCH_POST.search("AIOS Radiologie"))

    def test_vacancy_number_pairs_translated_ads_only_when_unique(self):
        jobs = {"academictransfer_1": {"institution": "LUMC"}, "academictransfer_2": {"institution": "LUMC"}}
        posts = [{"job_id": "nl_lumc_d-27-mv-jh-08-phd-student", "institution": "LUMC"}]
        checks = {"academictransfer_1": {"reference": "D.27.MV.JH.08"}, "academictransfer_2": {"reference": "D.27.MV.JH.0"}}
        expected = {posts[0]["job_id"]: "academictransfer_1"}
        self.assertEqual(employers.match_references(checks, jobs, posts, {}), expected)
        self.assertEqual(employers.match_references(checks, jobs, posts, expected), {})
        checks["academictransfer_2"] = checks["academictransfer_1"]
        self.assertEqual(employers.match_references(checks, jobs, posts, {}), {})

    def test_repeated_errors_stop_one_employer_without_hiding_the_failure(self):
        config = {"kind": "list", "url": f"{self.base}/ads", "id": r"/ads/(\d+)"}
        pages = {config["url"]: "".join(f'<a href="/ads/{n}">PhD {n}</a>' for n in range(9))}
        pages.update({f"{self.base}/ads/{n}": 503 for n in range(9)})
        _, _, report, reader = self.scan(config, pages)
        self.assertEqual((len(reader.requests), report["outcome"]), (1 + employers.MAX_AD_FAILURES, "partial"))

    def test_unlisted_tracked_ads_are_rechecked_not_closed_by_absence(self):
        config = {"kind": "list", "url": f"{self.base}/ads", "id": r"/ads/(\d+)"}
        tracked = [{"job_id": f"nl_example_{n}", "url": f"{self.base}/ads/{n}", "title": TITLE} for n in (1, 2, 3, 4)]
        pages = {config["url"]: '<a href="/ads/9">Lecturer</a>', tracked[0]["url"]: job_ad(tracked[0]["url"]),
                 tracked[1]["url"]: 404, tracked[2]["url"]: 410, tracked[3]["url"]: OSError("offline")}
        checks = self.scan(config, pages, tracked=tracked)[1]
        self.assertEqual([checks[ad["job_id"]]["result"] for ad in tracked],
                         ["verified_open", "link_unavailable", "removed", "check_failed"])
        pages[config["url"]] = 503
        self.assertEqual(self.scan(config, pages, tracked=tracked)[1], {})

    def test_recruitee_offers(self):
        config = {"kind": "recruitee", "url": f"{self.base}/api/offers/"}
        offer = {"id": 5, "title": TITLE, "status": "published", "close_at": "2099-01-31 22:59:59 UTC",
                 "careers_url": f"{self.base}/o/phd", "description": "<p>Work.</p>", "requirements": "<p>MSc.</p>"}
        jobs = self.scan(config, {config["url"]: json.dumps({"offers": [offer, {**offer, "title": "Technician"}]})})[0]
        self.assertEqual([(job["deadline"], job["description"]) for job in jobs], [(DUTCH_DATE, "Work.\nMSc.")])


def listed(number, title, employer="Example University", description=""):
    return {"job_id": f"academictransfer_{number}", "title": title, "institution": employer, "description": description}


def posted(number, title, employer="Example University", description=""):
    return {"job_id": f"nl_example_{number}", "title": title, "institution": employer, "description": description,
            "url": f"https://jobs.example.nl/ads/{number}"}


class MatchingTests(unittest.TestCase):
    def test_unique_titles_match_despite_publisher_wording(self):
        pairs, ambiguous = employers.match_postings(
            [listed(1, "PhD candidate: Sensor Design"), listed(2, "PhD in Optics", "Other University")],
            [posted(1, "PhD position in Sensor Design (1.0 FTE)"), posted(2, "PhD in Optics")])
        self.assertEqual((pairs, ambiguous), ({"nl_example_1": "academictransfer_1"}, []))

    def test_copied_opening_does_not_match_different_employers(self):
        pairs, _ = employers.match_postings(
            [listed(1, "PhD Sensors", "Example Medical Center", EXCERPT)],
            [posted(1, "Promovendus sensoren", description="About us. " + EXCERPT.replace("…", " and more."))])
        self.assertEqual(pairs, {})

    def test_identical_titles_are_split_by_text_or_reported_never_guessed(self):
        other = EXCERPT.replace("sensors", "lasers")
        jobs = [listed(1, "PhD student", description=EXCERPT), listed(2, "PhD student", description=other)]
        pairs, ambiguous = employers.match_postings(jobs, [
            posted(1, "PhD student", description=other), posted(2, "PhD student", description=EXCERPT)])
        self.assertEqual(pairs, {"nl_example_1": "academictransfer_2", "nl_example_2": "academictransfer_1"})
        self.assertFalse(ambiguous)
        self.assertEqual(employers.match_postings(jobs, [posted(3, "PhD student")]), ({}, ["nl_example_3"]))

    def test_earlier_link_wins_while_the_listed_ad_is_known(self):
        jobs = [listed(1, "PhD in Optics"), listed(2, "Renamed")]
        linked = {"nl_example_1": "academictransfer_2"}
        self.assertEqual(employers.match_postings(jobs, [posted(1, "PhD in Optics")], linked)[0], linked)

    def test_identical_copies_become_aliases(self):
        copies = [posted(2, "PhD in Optics", description="Same text"), posted(1, "PhD in Optics", description="Same text"),
                  posted(3, "PhD in Optics", description="Another project"), posted(4, "PhD in Optics"),
                  posted(5, "PhD in Optics")]
        unique = employers.merge_copies(copies)
        self.assertEqual([ad["job_id"] for ad in unique], [f"nl_example_{n}" for n in (1, 3, 4, 5)])
        self.assertEqual(unique[0]["_aliases"], [("nl_example_2", copies[0]["url"])])

    def test_only_a_following_midnight_is_corrected(self):
        self.assertEqual(employers.employer_deadline("2099-01-30", "2099-01-31"), "2099-01-30")
        for stated in (None, "2099-01-20", "2099-01-31", "2099-02-01", "2099-06-30"):
            self.assertEqual(employers.employer_deadline(stated, "2099-01-31"), "2099-01-31")


class CoverageSourceTests(unittest.TestCase):
    def test_non_phd_doctorate_is_excluded_but_mixed_call_can_qualify(self):
        self.assertFalse(employers.is_doctoral("Professional Doctorate in Design"))
        self.assertFalse(employers.is_doctoral("Engineering Doctorate in Energy"))
        self.assertTrue(employers.is_doctoral("PhD or EngD in Energy"))

    def test_paginated_board_reports_limit_even_if_all_pages_have_distinct_ads(self):
        config = {"key": "example", "name": "Example University", "kind": "list",
                  "url": "https://example.nl/jobs", "id": r"/jobs/(\d+)", "page": "page={}"}

        def read(url):
            n = url.rsplit("=", 1)[-1]
            return f'<a href="/jobs/{n}">PhD {n}</a>'

        with patch.object(employers, "MAX_PAGES", 2):
            rows, missing = employers.list_links(read, config)
        self.assertEqual(len(rows), 2)
        self.assertIsNone(missing)

    def test_named_embedded_vacancies_distinguish_empty_from_unavailable(self):
        config = next(item for item in employers.EMPLOYERS if item["key"] == "ihe")
        table = {"data": [], "meta": {"name": config["view"], "state": {"firstPage": True, "lastPage": True}}}
        read = lambda url: "<script>" + json.dumps(table) + "</script>"
        self.assertEqual(employers.list_links(read, config), ({}, 0))
        table["data"] = [{"link": "/vacancy-publication/optics", "columns": {"KnWCITitl": {"value": "PhD in Optics"}}}]
        self.assertIn("optics", employers.list_links(read, config)[0])
        table["meta"]["state"]["lastPage"] = False
        with self.assertRaisesRegex(ValueError, "paginated"):
            employers.list_links(read, config)


class RefreshTests(unittest.TestCase):
    """Drive the real command against an isolated database."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patcher in (patch.object(app, "DATA_DIR", folder.name), patch.object(app, "DB_PATH", f"{folder.name}/jobs.db"),
                        patch.object(german_universities, "PublicReader", return_value=self.read),
                        patch.object(employers, "discover", side_effect=self.employer_sites)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.rows, self.document, self.postings, self.checks = [vacancy()], ad_page(), [], {}
        self.employer_outcome = "complete"

    def read(self, url, host=None, **options):
        if host == nl.API_HOST:
            return FakeApi(self.rows)(url, host, **options)
        if isinstance(self.document, int):
            raise HTTPError(url, self.document, "publisher response", {}, None)
        return self.document

    def employer_sites(self, **options):
        self.tracked = options["tracked"]
        report = {"key": "example", "outcome": self.employer_outcome, "listed": 9, "phd": len(self.postings),
                  "stale": 0, "failures": [] if self.employer_outcome == "complete" else ["example: offline"]}
        return [dict(post) for post in self.postings], self.checks, [report]

    def refresh(self, **options):
        with redirect_stderr(io.StringIO()):
            return app.command_scrape_netherlands(**{"verify_details": 1, **options})

    def update(self, *args, **options):
        with redirect_stderr(io.StringIO()):
            app.command_update(*args, **options)

    def jobs(self, **options):
        capture = io.StringIO()
        with redirect_stdout(capture):
            app.command_list(region="nl", json_output=True, **options)
        return json.loads(capture.getvalue())["jobs"]

    def employer_ad(self, number=1, title=TITLE, text="Employer text. " * 50, deadline="2099-01-31"):
        return {**posted(number, title, description=text), "source": employers.SOURCE, "location": "", "deadline": deadline}

    def test_refresh_protects_manual_fields_and_distinguishes_404_from_closure(self):
        self.assertTrue(self.refresh())
        self.assertEqual(len(self.jobs()), 1)
        self.update([KEY], status="shortlisted", title="My title", note="Keep my notes")
        self.document = ad_page(requirements="Changed requirements.", closing="2099-02-02T18:00:00Z")
        self.assertTrue(self.refresh())
        record, = self.jobs(verified_only=True, status="shortlisted")
        self.assertEqual((record["id"], record["title"], record["deadline"]), (KEY, "My title", "2099-02-02"))
        self.assertIn("Changed requirements.", record["description"])
        self.assertEqual(len(record["postings"]), 1)
        self.document = 404
        self.assertFalse(self.refresh())
        record, = self.jobs()
        self.assertEqual(record["evidence"]["official_result"], "link_unavailable")
        self.assertIn("Changed requirements.", record["description"])
        self.document = 410
        self.assertTrue(self.refresh())
        self.assertFalse(self.jobs())
        record, = self.jobs(include_expired=True, status="shortlisted")
        self.assertEqual(record["evidence"]["official_result"], "removed")
        show = io.StringIO()
        with redirect_stdout(show):
            app.command_show(KEY)
        self.assertIn("Keep my notes", show.getvalue())

    def test_overview_prefers_employer_and_keeps_platform_and_different_dates(self):
        self.rows = [vacancy(start_date="2026-11-30T23:30:00Z")]
        self.postings = [self.employer_ad(text="Starting date: 1 April 2027. Industry partner. " * 20)]
        self.assertTrue(self.refresh(verify_details=0))
        job, = self.jobs()
        info = job["overview"]
        self.assertEqual(info["preferred_url"], self.postings[0]["url"])
        self.assertEqual(info["listing_url"], AD)
        self.assertEqual((info["posted"], info["start"]), ("2026-12-01", "2027-04-01"))
        self.assertEqual(info["industry_signal"], "Industry partner")
        self.assertEqual(len(self.jobs(search="INDUSTRY partner")), 1)
        self.assertFalse(self.jobs(search="nonexistent phrase"))
        self.assertEqual(job["url"], AD)

    def test_overview_does_not_invent_contract_or_start(self):
        self.assertIsNone(employers.employment_start("Applications will be reviewed starting January 8, 2027."))
        self.assertIsNone(employers.employment_start("Apply as soon as possible."))
        self.assertEqual(employers.employment_start("De startdatum is 1 maart 2027"), "2027-03-01")
        self.assertEqual(employers.employment_start("Starting in June 2027"), "2027-06")
        self.assertIsNone(employers.employment_duration("Travel for 3 months to the UK."))
        self.assertEqual(employers.employment_duration(
            "A 4-year period of employment. An initial 1,5 year contract."), "4-year")
        self.assertEqual(employers.employment_duration(
            "Een jaarcontract, daarna mogelijk verlengd met 3 jaar."), "1 year + possible 3-year extension")
        self.assertEqual(employers.employment_duration(
            "A 12-month contract with the prospect of a 3 year extension."), "initial 12-month")
        self.assertEqual(employers.employment_duration("A 4-year contract. No extension."), "4-year")

    def test_text_list_reports_closure_even_when_an_employer_link_exists(self):
        self.postings = [self.employer_ad()]
        self.assertTrue(self.refresh())
        self.document = 410
        self.refresh()
        output = io.StringIO()
        with redirect_stdout(output):
            app.command_list(region="nl", include_expired=True)
        self.assertIn("Employer link last seen", output.getvalue())
        self.assertIn("AcademicTransfer page: removed", output.getvalue())

    def test_matched_ad_adds_link_text_and_stated_deadline_without_a_second_job(self):
        self.postings = [self.employer_ad(deadline="2099-01-30")]
        for _ in range(2):
            self.assertTrue(self.refresh(verify_details=0))
            record, = self.jobs()
            self.assertEqual((record["id"], record["url"], record["deadline"]), (KEY, AD, "2099-01-30"))
            self.assertTrue(record["description"].startswith("Employer text."))
            self.assertFalse(record["needs_full_description"])
            self.assertEqual({p["url"] for p in record["postings"]}, {AD, self.postings[0]["url"]})

    def test_employer_only_run_updates_the_text_of_paired_ads(self):
        self.refresh(source="academictransfer", verify_details=0)
        self.postings = [self.employer_ad()]
        self.assertTrue(self.refresh(source="employers"))
        initial, = self.jobs()
        self.assertFalse(initial["needs_full_description"])
        self.assertIn("Employer text.", initial["description"])
        self.postings[0]["description"] = "Updated official text. " * 40
        self.assertTrue(self.refresh(verify_details=0))
        updated, = self.jobs()
        self.assertEqual(updated["id"], KEY)
        self.assertIn("Updated official text.", updated["description"])

    def test_employer_only_ad_is_verified_updated_and_keeps_manual_state(self):
        self.postings = [self.employer_ad(2, "PhD in Optics")]
        self.assertTrue(self.refresh())
        self.update(["nl_example_2"], status="applied", note="Sent")
        self.postings[0].update(deadline="2099-02-15", description="Revised text. " * 50)
        self.assertTrue(self.refresh())
        record, = self.jobs(status="applied", verified_only=True)
        self.assertEqual((record["id"], record["deadline"]), ("nl_example_2", "2099-02-15"))
        self.assertTrue(record["description"].startswith("Revised text."))
        self.assertEqual(len(self.jobs()), 2)

    def test_later_copy_with_a_smaller_id_joins_the_tracked_ad(self):
        self.postings = [self.employer_ad(5, "PhD in Optics")]
        self.refresh()
        self.update(["nl_example_5"], status="shortlisted")
        self.postings.append(self.employer_ad(2, "PhD in Optics"))
        self.refresh()
        record, = self.jobs(status="shortlisted")
        self.assertEqual({p["external_id"] for p in record["postings"]}, {"nl_example_2", "nl_example_5"})
        self.assertEqual(len(self.jobs()), 2)

    def test_unlisted_employer_ad_is_closed_only_by_its_own_page(self):
        self.postings = [self.employer_ad(2, "PhD in Optics")]
        self.refresh()
        url, self.postings = self.postings[0]["url"], []
        self.refresh()
        self.assertEqual([ad["job_id"] for ad in self.tracked], ["nl_example_2"])
        self.assertEqual(len(self.jobs()), 2)
        self.checks = {"nl_example_2": {"url": url, "result": "removed"}}
        self.refresh()
        self.assertEqual([job["id"] for job in self.jobs()], [KEY])
        self.refresh()
        self.assertEqual(self.tracked, [])

    def test_ad_first_seen_at_employer_joins_its_later_academictransfer_copy(self):
        self.rows, self.postings = [], [self.employer_ad()]
        self.refresh()
        self.update(["nl_example_1"], status="contacted")
        self.rows = [vacancy()]
        self.refresh()
        record, = self.jobs()
        self.assertEqual(record["id"], "nl_example_1")
        self.assertEqual({p["external_id"] for p in record["postings"]}, {"nl_example_1", KEY})
        self.assertEqual(len(self.jobs(status="contacted")), 1)

    def test_two_existing_jobs_merge_unless_both_carry_user_work(self):
        self.postings = [self.employer_ad(title="PhD on something else")]
        self.refresh()
        self.assertEqual(len(self.jobs()), 2)
        self.update([KEY], note="Mine")
        self.update(["nl_example_1"], note="Also mine")
        self.postings[0]["title"] = TITLE
        self.assertFalse(self.refresh())
        self.assertEqual(len(self.jobs()), 2)

        with app.db_session() as conn:
            conn.execute("DELETE FROM timeline WHERE job_id = 'nl_example_1'")
        self.assertTrue(self.refresh())
        self.assertEqual([job["id"] for job in self.jobs()], [KEY])

    def test_translated_ad_joins_by_vacancy_number_even_after_a_separate_import(self):
        self.postings = [self.employer_ad(title="Promovendus sensoren", text="Referentie D.27.MV.JH.08. " * 40)]
        self.assertTrue(self.refresh(verify_details=0))
        self.assertEqual(len(self.jobs()), 2)
        self.document = ad_page().replace("<span>Deadline", "<span>Vacancy ID D.27.MV.JH.08</span><span>Deadline")
        self.assertTrue(self.refresh())
        job, = self.jobs()
        self.assertEqual({post["external_id"] for post in job["postings"]}, {KEY, "nl_example_1"})
        self.assertTrue(self.refresh(verify_details=0))
        self.assertEqual(len(self.jobs()), 1)

    def test_ambiguous_ads_are_reported_and_not_imported(self):
        self.rows = [vacancy(1, "PhD student", excerpt=""), vacancy(2, "PhD student", excerpt="")]
        self.postings = [self.employer_ad(title="PhD student")]
        self.assertFalse(self.refresh(verify_details=0))
        self.assertEqual({job["source"] for job in self.jobs()}, {nl.SOURCE})

    def test_one_source_failing_keeps_the_other_and_reports_failure(self):
        self.postings, self.employer_outcome = [self.employer_ad(2, "PhD in Optics")], "partial"
        self.assertFalse(self.refresh())
        self.assertEqual(len(self.jobs()), 2)
        self.employer_outcome = "complete"
        with patch.object(nl, "list_vacancies", side_effect=ValueError("offline")):
            self.assertFalse(self.refresh())
        self.assertEqual(len(self.jobs()), 2)

    def test_command_line_routes_the_dutch_options(self):
        arguments = ["ai_phd_search.py", "scrape", "--region", "netherlands", "--nl-source", "employers", "--max-pages", "2"]
        with patch("sys.argv", arguments), patch.object(app, "command_scrape_netherlands", return_value=False) as run:
            with self.assertRaises(SystemExit) as stopped:
                app.main()
        run.assert_called_once_with(2, 8, "employers")
        self.assertEqual(stopped.exception.code, 1)

    def test_targeted_cli_reads_selected_employer_and_logs_separately(self):
        arguments = ["ai_phd_search.py", "scrape", "--region", "nl", "--nl-source", "employers",
                     "--nl-employer", "nioz"]
        config = next(item for item in employers.EMPLOYERS if item["key"] == "nioz")
        report = {"key": "nioz", "outcome": "complete", "listed": 3, "phd": 0, "stale": 0, "failures": []}
        with patch("sys.argv", arguments), patch.object(employers, "discover", return_value=([], {}, [report])) as discover:
            with patch.object(nl, "list_vacancies") as listing, redirect_stderr(io.StringIO()):
                app.main()
            listing.assert_not_called()
        self.assertEqual(discover.call_args.kwargs["employers"], (config,))
        summary = io.StringIO()
        with redirect_stdout(summary):
            app.command_summary()
        self.assertIn("Netherlands last attempt (dutch_employer:nioz)", summary.getvalue())
        self.assertNotIn("last attempt (dutch_employer):", summary.getvalue())

    def test_source_selection(self):
        self.postings = [self.employer_ad(2, "PhD in Optics")]
        self.assertTrue(self.refresh(source="academictransfer"))
        self.assertEqual([job["id"] for job in self.jobs()], [KEY])
        self.assertTrue(self.refresh(source="employers"))
        self.assertEqual({job["id"] for job in self.jobs()}, {KEY, "nl_example_2"})


if __name__ == "__main__":
    unittest.main()
