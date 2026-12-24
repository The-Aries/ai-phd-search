import unittest
from urllib.error import HTTPError

import spanish_employers as es

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in es.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class ArchiveTest(unittest.TestCase):
    def test_past_and_ended_calls_are_left_out(self):
        config = employer("csic")
        row = '<div class="views-row"><a href="/convocatoria/{0}"><span class="views-field-title">Contrato predoctoral {0}</span></a></div>'
        ad = "<main><h1>Contrato</h1><p>Plazo de presentación {0}</p><p>" + BODY + "</p></main>"
        base = "https://sede.csic.gob.es/convocatoria/"
        ads, listed, failures = config["scan"](reader({
            config["url"]: row.format(1) + row.format(2), config["url"] + "?page=1": "",
            base + "1": ad.format("Cerrado"), base + "2": ad.format("10 días hábiles")}), config, TODAY)
        self.assertEqual(([ad["job_id"] for ad in ads], listed, failures), (["es_csic_2"], 2, []))

    def test_an_archive_needs_a_coming_closing_date(self):
        config = {**employer("citius"), "url": "https://citius.gal/en/talent/job-offers/"}
        card = '<a href="/en/talent/job-offers/public-call-{0}/">Job Offer {1}</a>'
        page = card.format("1", "December 1, 2098 - December 9, 2098") + card.format("2", "December 20, 2098 - January 9, 2099")
        ad = "https://citius.gal/en/talent/job-offers/public-call-2/"
        ads, listed, _ = config["scan"](reader({config["url"]: page, ad: f"<main><h1>Call</h1>{BODY} One predoctoral contract.</main>"}), config, TODAY)
        self.assertEqual(([(ad["job_id"], ad["deadline"]) for ad in ads], listed), ([("es_citius_public-call-2", "2099-01-09")], 2))


if __name__ == "__main__":
    unittest.main()
