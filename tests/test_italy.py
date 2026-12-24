import unittest
from urllib.error import HTTPError

import italian_employers as it

TODAY = "2099-01-01"
BODY = "We study tactile sensing for robots and build new sensors together with partners. " * 6


def employer(key):
    return next(config for config in it.EMPLOYERS if config["key"] == key)


def reader(pages):
    def read(url, *_, **options):
        if url not in pages:
            raise HTTPError(url, 404, "Not Found", {}, None)
        return pages[url].encode()
    return read


class RegisterTest(unittest.TestCase):
    def test_a_call_names_its_university_dates_and_city(self):
        config = employer("mur")
        link = "/doctorate.php/public/fellowship/id_fellow/321"
        entry = f'<div class="result"><p><a href="{link}">TOUCH IN ROBOTS</a> <strong>Politecnico MILANO</strong> <em>14/01/2099</em></p></div>'
        ad = (f"<div id='content'><p>Menu</p><h2>Descrizione del bando</h2><p>{BODY}</p><p>Città MILANO</p><p>Data del bando 02/12/2098</p>"
              "<p>Data di scadenza del bando 14/01/2099</p></div>")
        (call,), listed, failures = it.register_calls(reader({config["url"]: entry, "https://bandi.mur.gov.it" + link: ad}), config, TODAY)
        self.assertEqual((call["job_id"], call["institution"], call["location"], call["deadline"], call["_posted"]),
                         ("it_mur_321", "Politecnico di Milano", "Milano", "2099-01-14", "2098-12-02"))
        self.assertTrue(call["description"].startswith("We study"))
        self.assertEqual((listed, failures), (1, []))

    def test_abbreviations_are_written_out(self):
        for label, name in (("Univ. PERUGIA", "University of Perugia"), ("Univ. Bocconi MILANO", "Università Bocconi"), ("LUMSA - ROMA", "LUMSA"),
                            ("Sc.Sup. S.Anna PISA", "Scuola Superiore S.Anna"), ("Gran Sasso Science Institute", "Gran Sasso Science Institute")):
            self.assertEqual(it.institution(label), name)


if __name__ == "__main__":
    unittest.main()
