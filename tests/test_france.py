import unittest
from urllib.error import HTTPError

import french_employers as fr
from unittest.mock import patch

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in fr.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class CnrsTest(unittest.TestCase):
    def test_doctoral_offers_come_from_the_sitemap(self):
        config = employer("cnrs")
        urls = "".join(f"<url><loc>https://emploi.cnrs.fr/Offres/{path}/Default.aspx</loc></url>" for path in ("Doctorant/UMR1-A-001", "CDD/UMR1-A-002"))
        ads, listed, failures = fr.cnrs_ads(reader({
            config["url"]: f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
            "https://emploi.cnrs.fr/Offres/Doctorant/UMR1-A-001/Default.aspx":
                f"<main><h1>Thèse en robotique Nouveau</h1><p>GRENOBLE • temps plein</p><p>{BODY}</p><h2>L'unité</h2><p>Institut NEEL</p></main>"}),
            config, TODAY)
        self.assertEqual([(ad["title"], ad["location"], ad["institution"]) for ad in ads],
                         [("Thèse en robotique", "Grenoble", "CNRS, Institut NEEL")])
        self.assertEqual((listed, failures), (2, []))


class NationalBoardTest(unittest.TestCase):
    def test_copies_and_theses_abroad_are_left_out(self):
        def job(identifier, title, location="Paris , France", description=""):
            return {"job_id": identifier, "title": title, "institution": "CEA Thesis", "location": location, "description": description}
        jobs = [job("fr_ceathese_1", "Touch in robots", description="\nSujets de thèse\nLe toucher des robots\n"),
                job("fr_abg_1", "Le toucher des robots // Touch"), job("fr_abg_4", "Toucher // Touch in robots"),
                job("fr_abg_2", "Haptique", "Montréal, Canada"), job("fr_abg_3", "Vision des robots", "Grenoble cedex 1 , France")]
        reports = [{"key": "abg", "phd": 4}, {"key": "ceathese", "phd": 1}]
        with patch.object(fr.european_employers, "discover", return_value=(jobs, {}, reports)):
            kept, _, reports = fr.discover(())
        self.assertEqual([(job["job_id"], job["institution"], job["location"]) for job in kept][1:], [("fr_abg_3", "CEA", "Grenoble")])
        self.assertEqual([report["phd"] for report in reports], [1, 1])


class OverviewTest(unittest.TestCase):
    def test_the_date_of_availability_is_the_start(self):
        text = "Disponibilité du poste\n01/10/2099\nTeleworking after 6 months of employment"
        info = fr.overview({"title": "Touch in robots", "description": text, "url": "https://example.org/1", "deadline": None})
        self.assertEqual((info["start"], info["duration"]), ("2099-10-01", None))


if __name__ == "__main__":
    unittest.main()
