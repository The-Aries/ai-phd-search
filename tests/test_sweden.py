import json
import unittest
from urllib.error import HTTPError

import swedish_employers as se

TODAY = "2099-01-01"


def employer(key):
    return next(config for config in se.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class VarbiTest(unittest.TestCase):
    config = employer("kth")

    def scan(self, rows, items):
        board = "".join(f'<tr><td><a href="{self.config["url"]}what:job/jobID:{number}/">{title}</a></td>'
                        f'<td class="pos-town">Stockholm</td><td class="pos-ends">{day}</td></tr>' for number, title, day in rows)
        feed = "".join(f"<item><title>{title}</title><link>{self.config['url']}what:job/jobID:{number}/</link>"
                       "<description>We build robots.</description><pubDate>Thu, 10 Dec 2098 08:00:00 +0100</pubDate></item>"
                       for number, title in items)
        return se.varbi_ads(reader({self.config["url"]: f"<table>{board}</table>",
                                    self.config["url"] + "what:rssfeed/": f"<rss><channel>{feed}</channel></rss>"}), self.config, TODAY)

    def test_list_facts_and_feed_text_are_joined(self):
        ads, listed, failures = self.scan([(1, "Doctoral student in haptics", "2099-01-20"), (2, "Postdoc", "2099-01-20")],
                                          [(1, "Doctoral student in haptics"), (2, "Postdoc")])
        self.assertEqual([(ad["job_id"], ad["deadline"], ad["location"], ad["_posted"]) for ad in ads],
                         [("se_kth_1", "2099-01-20", "Stockholm", "2098-12-10")])
        self.assertEqual((listed, failures), (2, []))

    def test_the_english_version_replaces_the_swedish_text(self):
        url, base = self.config["url"] + "what:job/jobID:5/", self.config["url"]
        english = "We study touch in robots and build new sensors with partners. " * 8
        ads, _, failures = se.varbi_ads(reader({
            base: f'<table><tr><td><a href="{url}">PhD student in haptics</a></td><td class="pos-ends">2099-01-20</td></tr></table>',
            base + "what:rssfeed/": f"<rss><channel><item><title>Doktorand i haptik</title><link>{url}</link>"
                                    "<description>Vi bygger robotar.</description></item></channel></rss>",
            url: f'<main><h1>PhD student in haptics</h1><div class="job-desc">{english}</div></main>'}), self.config, TODAY)
        self.assertEqual((ads[0]["title"], ads[0]["description"].split(".")[0], failures),
                         ("PhD student in haptics", "We study touch in robots and build new sensors with partners", []))

    def test_only_a_missing_phd_ad_counts_as_a_gap(self):
        self.assertEqual(self.scan([(3, "MFA Interaction Design Autumn", "2099-01-20")], [(2, "Postdoc")])[2], [])
        self.assertEqual(len(self.scan([(4, "Doktorand i fysik", "2099-01-20")], [(2, "Postdoc")])[2]), 1)


class ReachmeeTest(unittest.TestCase):
    config = employer("mdu")

    def ad(self, number, title, reference, town=" Västerås"):
        return f"<h1>{title}{town}</h1><main class='ad'><p>Reference number {reference}</p><p>Work on robots.</p></main>"

    def scan(self, ads):
        base = "https://web103.reachmee.com/ext/I018/1151/job?site=6&job_id="
        board = "".join(f'<tr><td><a href="{base}{number}">{title}</a></td><td>2099-02-01</td></tr>' for number, title, _ in ads)
        return se.reachmee_ads(reader({self.config["url"]: f"<table>{board}</table>",
                                       **{f"{base}{number}": self.ad(number, title, reference) for number, title, reference in ads}}),
                               self.config, TODAY)

    def test_two_languages_of_one_post_become_the_english_ad(self):
        ads, listed, failures = self.scan([(1, "Doktorand i datavetenskap", "2099/10"), (2, "PhD student in Computer Science", "2099/10"),
                                           (3, "Doktorand i kemi", "2099/11")])
        self.assertEqual([ad["title"] for ad in ads], ["PhD student in Computer Science", "Doktorand i kemi"])
        self.assertEqual((ads[0]["_aliases"][0][0], listed, failures), ("se_mdu_1", 3, []))

    def test_different_posts_under_one_number_stay_separate(self):
        ads, *_ = self.scan([(1, "Doktorand i ekonomi: hälsa", "2099/12"), (2, "Doktorand i ekonomi: klimat", "2099/12")])
        self.assertEqual(len(ads), 2)

    def test_another_ad_behind_the_link_is_not_used(self):
        self.assertIsNone(se.read_reachmee(self.ad(1, "Professor", "1").encode(), self.config, "https://x", "Doktorand i kemi"))


class OverviewTest(unittest.TestCase):
    def facts(self, text):
        return se.overview({"title": "PhD student", "url": "https://x.se", "deadline": "2099-01-20", "description": text})

    def test_renewal_steps_are_not_the_term(self):
        steps = ("A new position is for a maximum of one year. The employment may be renewed for a maximum of two years at a time. "
                 "Application documents are archived for two years after the appointment.")
        self.assertIsNone(self.facts(steps)["duration"])
        self.assertEqual(self.facts(steps + " The position is a fixed-term appointment of four years.")["duration"], "four years")

    def test_an_old_date_is_not_the_start(self):
        self.assertIsNone(self.facts("The department was reorganised. Start date: 1 January 2090")["start"])
        self.assertEqual(self.facts("Start date: 1 March 2099")["start"], "2099-03-01")


class PortalTest(unittest.TestCase):
    def test_employers_read_directly_are_left_out(self):
        def hit(number, employer_name, title):
            return {"id": str(number), "headline": title, "employer": {"name": employer_name}, "webpage_url": f"https://ad/{number}",
                    "workplace_address": {"municipality": "Lund"}, "description": {"text": "Text"},
                    "application_deadline": "2099-01-31T23:59:59", "publication_date": "2098-12-01T10:00:00"}
        hits = [hit(1, "Lunds universitet", "Doktorand i fysik"), hit(2, "Saab AB", "Industridoktorand"), hit(3, "Saab AB", "Tekniker")]

        def read(url):
            found = [] if se.DOCTORAL_POSTS in url else hits
            return json.dumps({"total": {"value": len(found)}, "hits": found}).encode()
        ads, listed, failures = se.portal_ads(read, employer("portal"), TODAY)
        self.assertEqual([(ad["institution"], ad["deadline"], ad["location"]) for ad in ads], [("Saab AB", "2099-01-31", "Lund")])
        self.assertEqual((listed, failures), (3, []))

    def test_a_removed_ad_is_not_read(self):
        self.assertIsNone(se.read_portal(b'{"removed": true}', None, "https://ad/1"))


if __name__ == "__main__":
    unittest.main()
