import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import finnish_employers as fi

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in fi.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class AaltoTest(unittest.TestCase):
    def test_the_card_names_both_dates(self):
        config = employer("aalto")
        card = ('<div><h3><a href="/en/open-positions/{0}">{1}</a></h3><p>Posted on: 1.12.2098</p><p>Closes on: 7.2.2099</p></div>')
        ad = "https://www.aalto.fi/en/open-positions/haptics"
        listing = card.format("haptics", "Doctoral Researcher in Haptics") + card.format("chef", "Lecturer")
        ads, listed, failures = fi.aalto_ads(reader({
            config["url"] + "?page=0": listing, config["url"] + "?page=1": "",
            ad: f"<main><h1>Doctoral Researcher in Haptics</h1><p>{BODY}</p></main>"}), config, TODAY)
        self.assertEqual([(ad["job_id"], ad["deadline"], ad["_posted"]) for ad in ads], [("fi_aalto_haptics", "2099-02-07", "2098-12-01")])
        self.assertEqual((listed, failures), (2, []))


class HelsinkiTest(unittest.TestCase):
    def test_language_copies_become_one_ad(self):
        lines = ("Monimuotoinen ja yhdenvertainen opiskelu- ja työkulttuuri.\nTästä linkistä pääset lukemaan.\nYHDESSÄ!\n#helsinkiunicareers",
                 "A diverse and equitable study and work culture.\nClick this link to read.\nTOGETHER!\n#HelsinkiUniCareers")
        jobs = [{**fi.dutch_employers.posting(employer("helsinki"), number, f"https://jobs.helsinki.fi/job/{number}/", "Doctoral Researcher",
                                                 description=f"{BODY}\n{line}")} for number, line in enumerate(lines)]
        with patch.object(fi.european_employers, "discover", return_value=(jobs, {}, [])):
            job, = fi.dutch_employers.merge_copies(fi.discover(())[0])
        self.assertEqual([key for key, _ in job["_aliases"]], ["fi_helsinki_1"])


class LauraTest(unittest.TestCase):
    config = employer("abo")

    def test_the_last_date_of_a_row_is_the_closing_date(self):
        row = ('<tr><td><a href="?o=A_RJ&jid=5">2098-12-01</a></td><td><a href="?o=A_RJ&jid=5">Doctoral Researcher in Touch</a></td>'
               '<td><a href="?o=A_RJ&jid=5">2099-01-29</a></td></tr>')
        ads, listed, failures = self.config["scan"](reader({
            self.config["url"]: f'<table class="results">{row}</table>',
            "https://abo.rekrytointi.com/paikat/?o=A_RJ&jid=5": f'<div class="job_description">{BODY}</div>'}), self.config, TODAY)
        self.assertEqual([(ad["title"], ad["deadline"]) for ad in ads], [("Doctoral Researcher in Touch", "2099-01-29")])
        self.assertEqual((listed, failures), (1, []))

    def test_an_empty_board_differs_from_an_unknown_page(self):
        scan = self.config["scan"]
        self.assertEqual(scan(reader({self.config["url"]: '<p class="no_open_jobs">None</p>'}), self.config, TODAY), ([], 0, []))
        with self.assertRaises(ValueError):
            scan(reader({self.config["url"]: "<p>Maintenance</p>"}), self.config, TODAY)


if __name__ == "__main__":
    unittest.main()
