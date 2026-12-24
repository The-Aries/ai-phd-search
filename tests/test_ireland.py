import unittest
from urllib.error import HTTPError

import irish_employers as ie

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in ie.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class NationalBoardTest(unittest.TestCase):
    config = employer("jobsac")

    def test_northern_ireland_is_left_out_and_the_deadline_beside_the_text_is_used(self):
        card = ('<div class="j-search-result__result"><a href="/job/{0}/x">Studentships: Various</a>'
                '<div class="j-search-result__employer">{1}</div><div>Location: {2} Salary: Not stated</div></div>')
        page = card.format("AAA1", "University of Galway", "Galway,") + card.format("AAA2", "Queen's", "Belfast,")
        ad = f'<body><h1>PhD</h1><p>Closing date: 4 February 2099</p><div id="job-description">{BODY}</div></body>'
        ads, listed, failures = self.config["scan"](reader({self.config["url"]: page, "https://www.jobs.ac.uk/job/AAA1/x": ad}), self.config, TODAY)
        self.assertEqual([(ad["job_id"], ad["institution"], ad["location"], ad["deadline"]) for ad in ads],
                         [("ie_jobsac_AAA1", "University of Galway", "Galway", "2099-02-04")])
        self.assertEqual((listed, failures), (2, []))


if __name__ == "__main__":
    unittest.main()
