import json
import unittest
from urllib.error import HTTPError

import danish_employers as dk

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in dk.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class AalborgTest(unittest.TestCase):
    row = {"id": 7, "types": ["phd"], "title": "Stipend in Robotics", "description": f"<p>{BODY}</p>",
           "deadline": "2099-02-01T23:59:00", "cities": ["cph"]}

    def scan(self, rows):
        return dk.aalborg_ads(reader({dk.AALBORG: json.dumps(rows)}), employer("aau"), TODAY)

    def test_the_category_marks_a_phd_post(self):
        ads, listed, _ = self.scan([self.row, {**self.row, "id": 8, "types": ["vip"], "title": "Professor", "cities": []}])
        self.assertEqual([(ad["job_id"], ad["deadline"], ad["location"]) for ad in ads], [("dk_aau_7", "2099-02-01", "Copenhagen")])
        self.assertEqual(listed, 2)

    def test_an_unknown_answer_is_an_error(self):
        with self.assertRaises(ValueError):
            self.scan([{"id": 7}])


class AarhusTest(unittest.TestCase):
    def test_project_pages_below_the_open_calls_are_read(self):
        config = {**employer("au"), "more": ()}
        ad = "https://phd.nat.au.dk/for-applicants/open-calls/february-2099/touch-in-robots"
        ads, listed, failures = dk.aarhus_calls(reader({
            config["url"]: f'<a href="{ad}">Touch in robots</a><a href="{ad}">Read</a><a href="/for-applicants/">Guide</a>',
            ad: f'<div id="au_content"><h1>Touch in robots</h1><p>{BODY} Application deadline: 1 February 2099</p></div>'}), config, TODAY)
        self.assertEqual([(ad["title"], ad["deadline"]) for ad in ads], [("Touch in robots", "2099-02-01")])
        self.assertEqual((listed, failures), (1, []))


if __name__ == "__main__":
    unittest.main()
