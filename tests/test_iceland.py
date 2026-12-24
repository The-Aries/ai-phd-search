import json
import unittest
from urllib.error import HTTPError

import icelandic_employers as ice

TODAY = "2099-01-01"
STATE, REYKJAVIK = ice.EMPLOYERS


def page(key, value, body=""):
    data = json.dumps({"props": {"pageProps": {key: value}}})
    return f'<main>{body}</main><script id="__NEXT_DATA__" type="application/json">{data}</script>'.encode()


def reader(pages):
    def read(url):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url]
    return read


class StatePortalTest(unittest.TestCase):
    row = {"id": "x-1", "title": "Doktorsnemi í stjarneðlisfræði", "institutionName": "Háskóli Íslands",
           "applicationDeadlineFrom": "10.12.2098", "applicationDeadlineTo": "12.02.2099",
           "locations": [{"title": "Höfuðborgarsvæðið"}]}
    ad = {"title": "Doktorsnemi í stjarneðlisfræði", "applicationDeadlineTo": "12.02.2099",
          "applicationHref": "https://radningarkerfi.orri.is/?s=77"}
    english = ('<div class="starf"><h2><a href="https://radningarkerfi.orri.is/?s=77">PhD student in astrophysics</a></h2>'
               "<p>We build detectors.</p></div>").encode()

    def test_the_english_version_is_joined_by_its_number(self):
        ads, listed, failures = ice.state_ads(reader({
            STATE["url"]: page("vacancies", [self.row, {**self.row, "id": "x-2", "title": "Hjúkrunarfræðingur"}]),
            ice.AD.format("x-1"): page("vacancy", self.ad, "<h1>Doktorsnemi í stjarneðlisfræði</h1><p>Staðan er til þriggja ára.</p>"),
            STATE["english"]: self.english}), STATE, TODAY)
        self.assertEqual((len(ads), listed, failures), (1, 2, []))
        self.assertEqual((ads[0]["title"], ads[0]["institution"], ads[0]["location"], ads[0]["deadline"]),
                         ("PhD student in astrophysics", "University of Iceland", "Reykjavik", "2099-02-12"))
        self.assertIn("We build detectors.", ads[0]["description"])

    def test_a_missing_english_page_is_reported_and_the_ad_kept(self):
        ads, _, failures = ice.state_ads(reader({
            STATE["url"]: page("vacancies", [self.row]),
            ice.AD.format("x-1"): page("vacancy", self.ad, "<h1>Doktorsnemi í stjarneðlisfræði</h1><p>Texti</p>")}), STATE, TODAY)
        self.assertEqual((ads[0]["title"], len(failures)), (self.row["title"], 1))

    def test_an_unknown_page_is_an_error(self):
        with self.assertRaises(ValueError):
            ice.state_ads(reader({STATE["url"]: b"<html></html>"}), STATE, TODAY)


class ReykjavikTest(unittest.TestCase):
    def test_the_doctoral_version_of_an_ad_is_used(self):
        rows = [{"id": 5, "url": "https://jobs.example/5", "deadline": None, "languages": [
                    {"language": "is", "title": "Doktorsnemi", "description": "<p>Texti</p>"},
                    {"language": "en", "title": "PhD student in robotics", "description": "<p>Apply by 3 March 2099</p>"}]},
                {"id": 6, "url": "https://jobs.example/6", "deadline": None, "languages": [
                    {"language": "en", "title": "Professor", "description": ""}]}]
        ads, listed, _ = ice.reykjavik_ads(reader({REYKJAVIK["url"]: json.dumps(rows).encode()}), REYKJAVIK, TODAY)
        self.assertEqual([(ad["job_id"], ad["title"], ad["deadline"]) for ad in ads],
                         [("is_ru_5", "PhD student in robotics", "2099-03-03")])
        self.assertEqual(listed, 2)


if __name__ == "__main__":
    unittest.main()
