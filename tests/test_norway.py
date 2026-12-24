import json
import unittest
from urllib.error import HTTPError

import dutch_employers
import norwegian_employers as no

TODAY = "2099-01-01"
TEXT = "Stillingen er for tre år. Vi søker en stipendiat i robotikk. " * 8


def row(number, title, employer="Universitetet i Oslo", deadline="24.01.2099", kind="Vitenskapelig"):
    return {"id": number, "title": title, "employer": employer, "department": "Institutt for informatikk",
            "deadline": deadline, "publicationDate": "10.12.2098", "jobType": {"name": kind},
            "link": f"https://www.jobbnorge.no/ledige-stillinger/stilling/{number}",
            "locations": [{"isPrimary": True, "area": "Oslo", "municipality": "Oslo - Oslo"}]}


def text(body=TEXT):
    return json.dumps({"components": [{"heading": "Om stillingen", "text": f"<p>{body}</p>"}]}).encode()


def reader(pages):
    def read(url):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url]
    return read


class JobbnorgeTest(unittest.TestCase):
    config = no.EMPLOYERS[0]

    def scan(self, rows, pages):
        return no.jobbnorge_ads(reader({no.JOBS: json.dumps({"jobs": rows}).encode(), **pages}), self.config, TODAY)

    def test_norwegian_and_english_titles_and_portal_deadline(self):
        ads, listed, failures = self.scan(
            [row(1, "Stipendiat i robotikk"), row(2, "PhD Research Fellow in Robotics"), row(3, "Postdoktor i fysikk"),
             row(4, "Stipendiat i kjemi", deadline="31.12.2098")],
            {no.AD_TEXT.format(1, 1): text(), no.AD_TEXT.format(2, 2): text()})
        self.assertEqual([ad["job_id"] for ad in ads], ["no_jobbnorge_1", "no_jobbnorge_2"])
        self.assertEqual((listed, failures), (4, []))
        self.assertEqual((ads[0]["deadline"], ads[0]["location"], ads[0]["institution"]),
                         ("2099-01-24", "Oslo", "Universitetet i Oslo"))

    def test_an_ad_in_another_language_is_found_through_its_language_list(self):
        ads, _, failures = self.scan([row(5, "Stipendiat i nynorsk")], {
            no.AD_LANGUAGES.format(5): b'{"activeLanguages": [15]}', no.AD_TEXT.format(5, 15): text()})
        self.assertEqual(failures, [])
        self.assertIn("robotikk", ads[0]["description"])

    def test_an_unreadable_ad_is_kept_and_reported(self):
        ads, _, failures = self.scan([row(6, "Stipendiat i musikk")], {})
        self.assertEqual((len(ads), ads[0]["description"], len(failures)), (1, "", 1))

    def test_an_unknown_list_is_an_error(self):
        with self.assertRaises(ValueError):
            self.scan([], {})


    def test_an_ad_that_left_the_list_is_neither_confirmed_nor_called_removed(self):
        ad = {"url": row(7, "x")["link"], "title": "Stipendiat"}
        read = reader({no.AD_LANGUAGES.format(7): b'{"activeLanguages": [1]}'})
        self.assertEqual(dutch_employers.recheck(read, self.config, ad, TODAY)["result"], "not_verified")


class NavTest(unittest.TestCase):
    def test_only_employers_outside_jobbnorge_are_added_once(self):
        def hit(identifier, title, employer, medium="Stillingsregistrering"):
            return {"_source": {"uuid": identifier, "title": title, "businessName": employer, "medium": medium,
                                "status": "ACTIVE", "published": "2098-12-10T08:00:00",
                                "properties": {"applicationdue": ""}, "locationList": [{"city": "BERGEN"}]}}
        hits = [hit("a", "Stipendiat i havteknologi", "NORCE"), hit("b", "Stipendiat i havteknologi", "NORCE", "Webcruiter"),
                hit("c", "Stipendiat i jus", "Universitetet i Oslo"), hit("d", "Stipendiat i jus", "Annen", "jobbnorge")]
        listing = json.dumps({"hits": {"total": {"value": len(hits)}, "hits": hits}}).encode()
        page = "<main><p>Om stillingen</p><p>Doktorgrad</p><p>Om bedriften</p></main>".encode()

        def read(url):
            return (json.dumps({"jobs": [row(1, "Stipendiat")]}).encode() if url == no.JOBS
                    else listing if "/api/search" in url else page)
        ads, listed, failures = no.nav_ads(read, no.EMPLOYERS[1], TODAY)
        self.assertEqual([(ad["job_id"], ad["location"]) for ad in ads], [("no_nav_a", "Bergen")])
        self.assertEqual([alias[0] for alias in ads[0]["_aliases"]], ["no_nav_b"])
        self.assertEqual((listed, failures), (4, []))


class WordingTest(unittest.TestCase):
    def test_nordic_titles(self):
        for title in ("Stipendiat i rettsvitenskap", "Doktorgradsstipendiater", "Industridoktorand inom AI",
                      "Plats som samverkansdoktorand", "2 Doavttirgrádastipendiáhttavirggi"):
            self.assertTrue(no.is_doctoral(title), title)
        for title in ("Postdoktor i fysikk", "Doktorandombud", "Forsker med doktorgrad"):
            self.assertFalse(no.is_doctoral(title), title)

    def test_term_and_start(self):
        facts = no.overview({"title": "Stipendiat", "url": "https://x.no", "description":
                             "Stillingen er for en periode på fire år. Ønsket oppstart 1. august 2099, etter avtale."})
        self.assertEqual((facts["country"], facts["duration"]), ("Norway", "fire år"))


if __name__ == "__main__":
    unittest.main()
