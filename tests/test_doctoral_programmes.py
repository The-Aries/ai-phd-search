import datetime
import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import ai_phd_search as app
import doctoral_programmes as dp


class RegisterTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def archive(self, name, text):
        with zipfile.ZipFile(self.folder / f"{name}.zip", "w") as files:
            files.writestr(f"{name}.csv", text)
        return self.folder / f"{name}.zip"

    def test_us_keeps_research_doctorates_of_every_field(self):
        schools = self.archive("HD2024", "UNITID,INSTNM,CITY,STABBR,WEBADDR\n1,X University,Ulm,OH,www.x.edu/\n")
        lines = ["1,14.4201,1,17,3", "1,38.0101,1,17,2", "1,14.42,1,17,3", "1,99,1,17,5", "1,51.1201,1,18,90", "1,11.0101,2,17,1", "1,11.0101,1,17,0"]
        awards = self.archive("C2024_a", "UNITID,CIPCODE,MAJORNUM,AWLEVEL,CTOTALT\n" + "\n".join(lines))
        codes = self.folder / "cip.csv"
        codes.write_text('"CIPCode","CIPTitle"\n="14.4201","Mechatronics, Robotics, and Automation Engineering."\n="38.0101","Philosophy."\n')
        rows = list(dp.us_programmes(schools, awards, codes))
        self.assertEqual([(row["field"], row["degrees"], row["year"], row["url"]) for row in rows], [
            ("Mechatronics, Robotics, and Automation Engineering", 3, "2024", "https://www.x.edu/"), ("Philosophy", 2, "2024", "https://www.x.edu/")])

    def test_canada_uses_universities_of_the_latest_year(self):
        head = "REF_DATE,GEO,Field of study,Program type,Credential type,Institution type,VALUE\n"
        line = '{},"{}",{},Graduate program (third cycle),Degree (includes applied degree),"Total, institution type",{}\n'
        table = self.folder / "ca.csv"
        table.write_text(head + line.format(2022, "X University, Ontario", "Philosophy [38.01]", 3) + line.format(2023, "X University, Ontario", "Philosophy [38.01]", 6)
                         + line.format(2023, "Ontario", "Philosophy [38.01]", 60) + line.format(2023, "X University, Ontario", "Philosophy and religion [38.]", 6))
        self.assertEqual([(row["institution"], row["city"], row["degrees"]) for row in dp.ca_programmes(table)], [("X University", "Ontario", 6)])

    def test_emirates_leave_out_professional_and_inactive_degrees(self):
        row = "<tr>" + "<td><a href='/p?GUID=1'>{}</a></td><td></td><td>X UNIVERSITY</td><td></td><td>{}</td><td></td><td>Dubai</td><td>Law</td><td>{}</td></tr>"
        page = self.folder / "caa.html"
        page.write_text(row.format("DOCTOR OF PHILOSOPHY IN LAW", "Doctor of Philosophy", "Active") + row.format("DOCTOR OF PHARMACY", "Doctorate", "Active")
                        + row.format("DOCTOR OF PHILOSOPHY IN ART", "Doctor of Philosophy", "Inactive"))
        self.assertEqual([(row["institution"], row["field"]) for row in dp.ae_programmes(page)], [("X University", "Law")])

    def test_kaust_has_one_closing_date(self):
        page = b"<p>APPLICATIONS FOR FALL 2099 ADMISSION: 3 JANUARY 2099</p><a href='/en/study/division-programs#cs'>Computer Science (CS)</a>"
        row, = dp.sa_programmes(lambda url: page)
        self.assertEqual((row["field"], row["deadline"]), ("Computer Science", "2099-01-03"))

    def test_hamad_bin_khalifa_names_programmes_in_a_table(self):
        page = b"<p>deadline for international graduate applicants 01 Feb 2099</p><table><td>PhD in Sustainable Energy</td><td>Physics</td></table>"
        rows = list(dp.qa_programmes(lambda url: page if "/cse/" in url else b"<p>nothing</p>"))
        self.assertEqual([(row["field"], row["deadline"]) for row in rows], [("Sustainable Energy", "2099-02-01")])

    def test_british_columbia_uses_the_date_for_international_applicants(self):
        base = dp.UBC
        ad = (b"<p>$40,000 Minimum funding per year Canadian Applicants Application Deadline 20 January 2099 "
              b"International Applicants Application Deadline 8 January 2099</p>")
        listing = b"<table><td><a href='/prospective-students/graduate-degree-programs/phd-law'>Doctor of Philosophy in Law (PhD)</a></td></table>"
        row, = dp.ubc_programmes(lambda url: listing if url.startswith(base + "?") else ad)
        self.assertEqual((row["field"], row["deadline"], row["funding"]), ("Law", "2099-01-08", "CAD 40,000 per year"))


class ClosingDateTest(unittest.TestCase):
    def test_berkeley_lists_doctoral_rows_only(self):
        row = '<tr class="degrees--{}"><td>{}</td><td>(Fall Term)<br/> December 1, 2098</td></tr>'
        page = "<table>" + row.format("doctoral-phd", "Anthropology PhD") + row.format("masters-professional", "Law LLM") + "</table>"
        self.assertEqual([(item["field"], item["deadline"]) for item in dp.berkeley_programmes(lambda url: page)], [("Anthropology", "2098-12-01")])

    def test_yale_dates_take_their_year_from_the_season(self):
        item = ('<li class="program-listing__item"><a class="arrow-link" href="/p/x">{}</a><span class="date">{}</span><ul><li>{}</li></ul></li>')
        page = item.format("Law", "December 15*", "PhD - Doctor of Philosophy") + item.format("Physics", "January 2", "PhD - Doctor of Philosophy") + item.format("Art", "January 2", "MA") + item.format("Statistics", 'MS - January 9</span><span class="date">PhD - December 1*', "PhD - Doctor of Philosophy")
        for today in (datetime.date(2098, 12, 24), datetime.date(2099, 2, 1)):
            self.assertEqual([(row["field"], row["deadline"]) for row in dp.yale_programmes(lambda url: page, today)],
                             [("Law", "2098-12-15"), ("Physics", "2099-01-02"), ("Statistics", "2098-12-01")])

    def test_duke_skips_masters_and_closed_programmes(self):
        table = "<table><tr><td>{}</td><td>Deadline</td></tr><tr><td>Physics</td><td>01/05/2099<sup>1</sup></td></tr><tr><td>History</td><td>Not accepting</td></tr></table>"
        page = table.format("Master's Programs") + table.format("Ph.D. Programs")
        self.assertEqual([(row["field"], row["deadline"]) for row in dp.duke_programmes(lambda url: page)], [("Physics", "2099-01-05")])


class SearchTest(unittest.TestCase):
    rows = tuple(dp._row("ca", school, field, degrees=degrees, deadline=day) for school, field, degrees, day in (
        ("X", "Robotics Engineering", "3", ""), ("Y", "Robotics Engineering", "9", ""), ("Z", "Law", "1", "2000-01-01"), ("X", "Law", "", "2999-01-01")))

    def test_all_fields_are_listed_and_filters_narrow_them(self):
        with patch.object(dp, "load", return_value=self.rows):
            self.assertEqual(len(dp.search("ca")), 4)
            self.assertEqual([row["institution"] for row in dp.search("ca", "engineering robotics")], ["Y", "X"])
            self.assertEqual([row["institution"] for row in dp.search("ca", open_on="2099-01-01")], ["X"])
            output = io.StringIO()
            with redirect_stdout(output):
                app.command_programmes("ca", limit=1)
            self.assertIn("4 programmes in Canada; 1 shown.", output.getvalue())


if __name__ == "__main__":
    unittest.main()
