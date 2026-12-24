import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import european_employers
import recruiting_boards as boards
from german_universities import PublicReader

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def configured(config):
    return european_employers.configured("xx", "test", (config,))[0]


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class CardsTest(unittest.TestCase):
    def scan(self, site, **options):
        config = configured(boards.cards("x", "X", "City", "https://x.org/jobs", "li", r"/job/(\d+)", **options))
        return config["scan"](reader(site), config, TODAY)

    card = '<li><a href="/job/{0}">{1}</a></li>'
    ad = f"<main><h1>Ad</h1><p>{BODY}</p></main>"

    def test_paging_stops_when_a_page_repeats(self):
        first, second = self.card.format(1, "PhD in Touch"), self.card.format(2, "PhD in Vision")
        ads, listed, failures = self.scan({"https://x.org/jobs": first, "https://x.org/jobs?p=1": second, "https://x.org/jobs?p=2": second,
                                           "https://x.org/job/1": self.ad, "https://x.org/job/2": self.ad}, page="?p={}")
        self.assertEqual((len(ads), listed, failures), (2, 2, []))

    def test_a_page_limit_is_reported(self):
        pages = {"https://x.org/jobs": self.card.format(1, "Chef"), "https://x.org/jobs?p=1": self.card.format(2, "Chef")}
        self.assertIn("coverage is incomplete", self.scan(pages, page="?p={}", pages=2)[2][0])

    def test_an_unknown_page_is_an_error_and_an_empty_list_is_not(self):
        with self.assertRaises(ValueError):
            self.scan({"https://x.org/jobs": "<p>No jobs</p>"})
        self.assertEqual(self.scan({"https://x.org/jobs": "<p>No jobs</p>"}, empty="No jobs"), ([], 0, []))

    def test_the_ad_can_decide_what_is_a_phd_position(self):
        pages = {"https://x.org/jobs": self.card.format(1, "Touch") + self.card.format(2, "Vision"),
                 "https://x.org/job/1": self.ad.replace("<p>", "<p>Position PhD Student ", 1), "https://x.org/job/2": self.ad}
        self.assertEqual([ad["title"] for ad in self.scan(pages, doctoral_text="Position PhD Student")[0]], ["Touch"])

    def test_an_unreadable_ad_is_kept_and_reported(self):
        ads, _, failures = self.scan({"https://x.org/jobs": self.card.format(1, "PhD in Touch"), "https://x.org/job/1": "<main></main>"})
        self.assertEqual((ads[0]["title"], ads[0]["description"], len(failures)), ("PhD in Touch", "", 1))


class OracleTest(unittest.TestCase):
    def test_list_and_ad_come_from_the_public_interface(self):
        config = configured(boards.oracle("x", "X", "City", "x.oraclecloud.com", "CX_1", "Europe/Copenhagen"))
        listing = {"items": [{"TotalJobsCount": 2, "requisitionList": [
            {"Id": "7", "Title": "PhD in Touch", "PostedDate": "2098-12-01", "PrimaryLocation": "Odense, Denmark"}, {"Id": "8", "Title": "Chef"}]}]}
        ad = {"items": [{"Title": "PhD in Touch", "ExternalDescriptionStr": f"<p>{BODY}</p>", "ExternalPostedEndDate": "2099-02-01T22:59:00+00:00"}]}

        def read(url, *_, **options):
            return json.dumps(ad if "Details" in url else listing if "offset=0" in url else {"items": [{"TotalJobsCount": 2, "requisitionList": []}]}).encode()
        ads, listed, failures = config["scan"](read, config, TODAY)
        self.assertEqual([(ad["location"], ad["_posted"], ad["deadline"]) for ad in ads], [("Odense", "2098-12-01", "2099-02-01")])
        self.assertEqual((listed, failures), (2, []))


class WordingTest(unittest.TestCase):
    def test_doctoral_titles_in_the_new_languages(self):
        for title in ("Väitöskirjatutkija, Hyvä sisäilma", "Doctoraat in de Pedagogische Wetenschappen", "Contratos predoctorales", "Thèse en robotique"):
            self.assertTrue(european_employers.is_doctoral(title), title)
        for title in ("PhD Programme Operations Associate", "Research fellowship for PhD holders", "Thèse de master"):
            self.assertFalse(european_employers.is_doctoral(title), title)

    def test_deadlines_in_the_new_languages(self):
        for text in ("Hakuaika päättyy viimeistään 15. tammikuuta 2099", "Fecha límite: 15 de enero de 2099", "Prazo: 15 de janeiro de 2099",
                     "Solliciteer uiterlijk op 15 januari 2099", "Application deadline: 15/01/2099"):
            self.assertEqual(european_employers.text_deadline(text), "2099-01-15", text)
        self.assertIsNone(european_employers.text_deadline("Date de publication : 15/01/2099"))

    def test_only_the_length_of_the_job_is_a_term(self):
        def term(text):
            return european_employers.overview({"title": "PhD in Touch", "description": text, "url": "https://x.org/1", "deadline": None}, country="X")["duration"]
        self.assertIsNone(term("The PhD includes secondments for a typical total duration of 2-3 months."))
        self.assertIsNone(term("Doctoral research has been a main area of this center for 25 years."))
        self.assertIsNone(term("For the PhD position you must have a two-year master's degree."))
        self.assertEqual(term("Secondments last 2-3 months. The PhD position is a fixed-term contract of 36 months."), "36 months")
        self.assertEqual(term("A full-time position as a doctoral fellow, consisting of an initial period of 12 months."), "initial 12 months")


class ReaderTest(unittest.TestCase):
    def requests(self, answers):
        reader, seen = PublicReader(0), []

        def read(url, headers=None, data=None):
            seen.append((url, data))
            answer = answers[url]
            if isinstance(answer, str):
                raise HTTPError(url, 301, "Moved", {"Location": answer}, None)
            return answer
        return patch.object(reader, "_read", read), reader, seen

    def test_a_moved_robots_file_still_counts(self):
        active, reader, _ = self.requests({"https://x.org/robots.txt": "/en/robots.txt", "https://x.org/en/robots.txt": b"User-agent: *\nDisallow: /private",
                                           "https://x.org/jobs": b"ok"})
        with active:
            self.assertEqual(reader("https://x.org/jobs"), b"ok")
            with self.assertRaises(PermissionError):
                reader("https://x.org/private")

    def test_a_query_can_be_sent(self):
        active, reader, seen = self.requests({"https://x.org/robots.txt": b"", "https://x.org/search": b"{}"})
        with active:
            reader("https://x.org/search", data=b"q")
        self.assertEqual(seen[-1], ("https://x.org/search", b"q"))


if __name__ == "__main__":
    unittest.main()
