import json
import unittest
from urllib.error import HTTPError

import belgian_employers as be

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in be.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class LeuvenTest(unittest.TestCase):
    config = employer("kuleuven")

    def scan(self, passes, total):
        """Serve the pages in the order in which the service returned them; the last answer repeats."""
        answers = [json.dumps({"total_nb_hits": total, "hits": [
            {"_source": {"id": number, "applyBefore": "20990215", "city": "Leuven", "posting": {"title": f"PhD {number}"}}} for number in page]})
            for page in passes]

        def read(url, *_, data=None, headers=None):
            if url.startswith(self.config["url"]):
                self.assertTrue(data)
                return (answers.pop(0) if len(answers) > 1 else answers[0]).encode()
            return f"<main><h1>PhD</h1><p>{BODY}</p></main>".encode()
        return be.leuven_ads(read, self.config, TODAY)

    def test_a_second_pass_finds_what_moved_between_pages(self):
        ads, listed, failures = self.scan([[1, 2], [2], [], [3, 1]], 3)
        self.assertEqual(({ad["job_id"] for ad in ads}, listed, failures), ({"be_kuleuven_1", "be_kuleuven_2", "be_kuleuven_3"}, 3, []))
        self.assertEqual(ads[0]["deadline"], "2099-02-15")

    def test_ads_that_never_arrive_are_reported(self):
        self.assertEqual(self.scan([[1, 2], []], 3)[2], ["kuleuven: 1 ads were not delivered"])


class GhentTest(unittest.TestCase):
    def test_the_department_tells_equal_titles_apart(self):
        config = employer("ugent")
        row = ('<tr><td><a href="https://www.ugent.be/en/work/scientific/doctoral-fellow-{0}">Doctoral fellow</a></td><td>Department {0}</td>'
               "<td>x</td><td>15-02-2099</td></tr>")
        ads, _, _ = config["scan"](reader({config["url"]: f"<table>{row.format(1)}{row.format(2)}</table>"}), config, TODAY)
        self.assertEqual(ads, [])  # Both ads are gone: the list can briefly outlive an ad.
        pages = {f"https://www.ugent.be/en/work/scientific/doctoral-fellow-{n}": f'<div id="content"><p>{BODY}</p></div>' for n in (1, 2)}
        ads, _, _ = config["scan"](reader({config["url"]: f"<table>{row.format(1)}{row.format(2)}</table>", **pages}), config, TODAY)
        self.assertEqual([ad["title"] for ad in ads], ["Doctoral fellow (Department 1)", "Doctoral fellow (Department 2)"])


class BrusselsTest(unittest.TestCase):
    def test_the_short_text_is_kept_when_the_file_may_not_be_read(self):
        config = employer("ulb")
        page = ('<div><h2><a href="https://www.ulb.be/x/7422.pdf">Doctoral student in haptics</a></h2><p>Deadline: 15/02/2099</p></div>'
                '<div><h2><a href="https://www.ulb.be/x/1.pdf">Professeur</a></h2></div>')
        ads, listed, _ = be.brussels_ads(reader({config["url"]: page}), config, TODAY)
        self.assertEqual([(ad["job_id"], ad["deadline"]) for ad in ads], [("be_ulb_7422", "2099-02-15")])
        self.assertEqual(listed, 2)


if __name__ == "__main__":
    unittest.main()
