import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

import austrian_employers as at

TODAY = "2099-01-01"
BODY = "You work on tactile sensing for robots and write your own dissertation in our group. " * 6


def employer(key):
    return next(config for config in at.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class ViennaTest(unittest.TestCase):
    def test_both_languages_of_a_post_become_one_ad_with_month_first_dates_read_right(self):
        ads = [
            {"job_id": "at_univie_1", "url": "https://x/1", "title": "Universitätsassistent*in Praedoc (AT)", "deadline": None,
             "description": f"Universität Wien\n47 Fakultät für Psychologie\nStellen ID:\n6357\n{BODY}\nBewerbungsfrist:\n14.01.2099"},
            {"job_id": "at_univie_2", "url": "https://x/2", "title": "University assistant predoctoral (AT)", "deadline": None,
             "description": f"University of Vienna\n47 Faculty of Psychology\nJob ID:\n6357\n{BODY}\n"
                            "Application deadline:\n01/02/2099 (MM-DD-YYYY)"},
            {"job_id": "at_univie_3", "url": "https://x/3", "title": "University assistant predoctoral (AT)", "deadline": None,
             "description": f"University of Vienna\n11 Faculty of Physics\nJob ID:\n6400\n{BODY}"}]
        with patch.object(at.dutch_employers, "feed_postings", return_value=(ads, 3, [])):
            found, listed, _ = at.vienna_ads(None, employer("univie"), TODAY)
        self.assertEqual([(ad["title"], ad["deadline"]) for ad in found], [
            ("University assistant predoctoral – Faculty of Psychology", "2099-01-02"),
            ("University assistant predoctoral – Faculty of Physics", None)])
        self.assertEqual((listed, found[0]["_aliases"]), (3, [("at_univie_1", "https://x/1")]))


class PortalTest(unittest.TestCase):
    config = employer("tuwien")

    def page(self, jobs, total=None):
        data = {"RegionsViewModel": None, "Jobs": jobs, "TotalJobsCount": total or len(jobs),
                "Pagination": {"DisplayPagination": False}}
        return f"<script>new JobList({{}}, {json.dumps(data)});</script>"

    def job(self, number, title, place="BWF: 14.01.2099 | Institute of Robotics"):
        return {"Id": number, "Title": title, "SubTitle": "Vienna", "Location": place}

    def test_deadline_and_institute_come_from_the_list(self):
        url = "https://jobs.tuwien.ac.at/Job/7"
        jobs = [self.job(7, "University Assistant Prae-Doc (all genders)"), self.job(8, "Techniker_in"),
                self.job(9, "University Assistant Prae-Doc (all genders)", "ON HOLD | Institute of Physics")]
        ad = f'<link rel="canonical" href="{url}"><div id="content"><h1>University Assistant Prae-Doc (all genders)</h1>{BODY}</div>'
        ads, listed, failures = at.portal_ads(reader({self.config["url"]: self.page(jobs), url: ad}), self.config, TODAY)
        self.assertEqual([(ad["title"], ad["deadline"]) for ad in ads],
                         [("University Assistant Prae-Doc (all genders) – Institute of Robotics", "2099-01-14")])
        self.assertEqual((listed, failures), (3, []))

    def test_missing_rows_and_an_unknown_page_are_reported(self):
        _, _, failures = at.portal_ads(reader({self.config["url"]: self.page([self.job(8, "Techniker_in")], 5)}), self.config, TODAY)
        self.assertEqual(failures, ["tuwien: 4 ads were not delivered"])
        with self.assertRaises(ValueError):
            at.portal_ads(reader({self.config["url"]: "<html></html>"}), self.config, TODAY)


class PagedTest(unittest.TestCase):
    def test_reads_every_linked_page_and_stops_at_the_last(self):
        config, seen = employer("muw"), []
        base = config["url"]

        def scan(read, page, employers, today):
            read(page["url"])
            seen.append(page["url"])
            return [{"job_id": page["url"]}], 2, [], 0
        pages = {base: 'href="/x/page-2/" href="/x/page-3/"', base + "page-2/": "", base + "page-3/": 'href="/x/page-3/"'}
        with patch.object(at.dutch_employers, "list_postings", side_effect=scan):
            ads, listed, _ = at.paged_ads(reader(pages), config, TODAY)
        self.assertEqual((seen, len(ads), listed), (list(pages), 3, 6))


class PdfTest(unittest.TestCase):
    def scan(self, title, document):
        config = employer("boku")
        page = f'<a href="/fileadmin/data/H01000/mitteilungsblatt-jobs/2099/RN1.pdf">{title}</a>'
        with patch.object(at, "_read_pdf", return_value=document):
            return at.pdf_ads(reader({config["url"]: page,
                                      "https://boku.ac.at/fileadmin/data/H01000/mitteilungsblatt-jobs/2099/RN1.pdf": "%PDF"}), config, TODAY)

    def test_a_readable_file_gives_text_and_date(self):
        config = employer("boku")
        url = "https://boku.ac.at/fileadmin/data/H01000/mitteilungsblatt-jobs/2099/RN1.pdf"
        page = f'<a href="{url}">Universitätsassistent*in ohne Doktorat</a>'

        def scan(closing):
            text = f"{BODY}\nBewerbungsfrist: {closing}\n".encode()
            with (patch("german_vacancy_checks.shutil.which", return_value="pdftotext"),
                  patch("german_vacancy_checks.subprocess.run", return_value=SimpleNamespace(stdout=text))):
                return at.pdf_ads(reader({config["url"]: page, url: "%PDF"}), config, TODAY)

        ads, _, failures = scan("31.01.2099")
        self.assertEqual(([ad["deadline"] for ad in ads], failures), (["2099-01-31"], []))
        self.assertIn("dissertation", ads[0]["description"])
        self.assertEqual(scan("31.12.2098")[::2], ([], []))

    def test_an_unread_file_is_kept_only_when_its_title_names_a_phd_post(self):
        ads, _, failures = self.scan("Wissenschaftliche*r Mitarbeiter*in ohne Doktorat", {})
        self.assertEqual((ads[0]["_unread"], failures), ("manual_pdf", []))
        ads, _, failures = self.scan("Universitätsassistent*in", {})
        self.assertEqual((ads, len(failures)), ([], 1))
        self.assertEqual(self.scan("Wissenschaftliche*r Mitarbeiter*in mit Doktorat", {})[::2], ([], []))


class BusinessUniversityTest(unittest.TestCase):
    def test_a_stale_year_in_the_text_is_corrected_from_the_page(self):
        url = "https://jobs.wu.ac.at/Associate-eng-j9.html"
        data = {"@type": "JobPosting", "title": "Research and Teaching Associate", "validThrough": "2099-01-06"}
        page = (f'<link rel="canonical" href="{url}"><script type="application/ld+json">{json.dumps(data)}</script><main>'
                f"<h1>Research and Teaching Associate</h1><p>Institute for Robotics</p><p>{BODY}</p>"
                "<p>Please submit your application by January 6, 2098.</p></main>")
        ad = at.read_business_ad(page.encode(), employer("wu"), url)
        self.assertEqual((ad["deadline"], ad["title"]), ("2099-01-06", "Research and Teaching Associate – Institute for Robotics"))


class WordingTest(unittest.TestCase):
    def test_austrian_titles(self):
        for title in ("Universitätsassistent*in Praedoc", "University Assistants Predoc", "University Assistant Prae-Doc",
                      "Universitätsassistent:in - Dissertationsstelle", "PhD-Stelle / PhD Position (m/w/d)"):
            self.assertTrue(at.is_doctoral(title), title)
        self.assertFalse(at.is_doctoral("Wissenschaftliche:n Mitarbeiter:in mit PhD – Postdoc"))


if __name__ == "__main__":
    unittest.main()
