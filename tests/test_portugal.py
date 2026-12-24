import unittest
from urllib.error import HTTPError

import portuguese_employers as pt

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in pt.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class CardTest(unittest.TestCase):
    def test_a_card_is_the_whole_ad_when_its_link_leads_elsewhere(self):
        config = {**employer("isr"), "url": "https://www.isr.uc.pt/opportunities?page=0"}
        card = ('<div data-slot="card"><a href="https://example.org/jobs/{0}">See</a><div data-slot="card-content">{1}</div>'
                "<p>December 1, 2098 - {2}</p></div>")
        page = (card.format(1, "Call to hire one PhD Student Researcher", "January 10, 2099") + card.format(2, "PhD Student", "December 9, 2098")
                + card.format(3, "Technician", "January 10, 2099"))
        ads, listed, failures = config["scan"](reader({config["url"]: page}), config, TODAY)
        self.assertEqual([(ad["job_id"], ad["deadline"], ad["url"]) for ad in ads], [("pt_isr_1", "2099-01-10", "https://example.org/jobs/1")])
        self.assertEqual((listed, failures), (3, []))


if __name__ == "__main__":
    unittest.main()
