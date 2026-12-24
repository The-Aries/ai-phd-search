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


class UniversityPagesTest(unittest.TestCase):
    today = datetime.date(2098, 12, 24)

    def dates(self, rows):
        return [(row["field"], row["deadline"]) for row in rows]

    def test_season_dates(self):
        for text, day in {"January, 10": "2099-01-10", "Fall only; Dec. 21": "2098-12-21", "February 1st": "2099-02-01", "Sept. 1": "2098-09-01",
                          "May 1": "2099-05-01", "March 5, 2097": "2097-03-05", "Rolling": "", "marching 12": "", "February 30": ""}.items():
            self.assertEqual(dp._season_date(text, self.today), day, text)

    def test_austin_prefers_the_final_autumn_date(self):
        row = "<tr><td><a href='https://x.edu/'>{} (612900)</a></td><td></td><td></td><td></td><td>{}</td><td>{}</td></tr>"
        page = "<table>" + "".join(row.format(*cells) for cells in (
            ("Astronomy", "M.A., Ph.D.", "Fall only; Dec. 1 (priority deadline), Jan. 2 (final deadline)"), ("Law", "Ph.D.", "Fall: Dec. 3; Spring: Oct. 1"),
            ("Art", "M.F.A.", "Fall only; Dec. 1"), ("Music", "Ph.D.", "Currently not accepting applications"))) + "</table>"
        self.assertEqual(self.dates(dp.austin_programmes(lambda url: page, self.today)), [("Astronomy", "2099-01-02"), ("Law", "2098-12-03")])

    def test_wisconsin_reads_each_programme(self):
        listing = "<li><a href='/graduate/x/law-phd/'><h3>Law, PhD</h3></a></li><li><a href='/graduate/x/law-ma/'><h3>Law, MA</h3></a></li>"
        ad = "<table><tr><td>Fall Deadline</td><td>December 15</td></tr><tr><td>Spring Deadline</td><td>October 1</td></tr></table>"
        self.assertEqual(self.dates(dp.wisconsin_programmes(lambda url: listing if url == dp.WISCONSIN else ad, self.today)), [("Law", "2098-12-15")])

    def test_rutgers_reads_every_directory_page_and_skips_masters(self):
        def read(url):
            if url.startswith(dp.RUTGERS):
                return "<a href='/academics/programs/{0}'>{0}</a>".format({"0": "Law", "1": "Art"}.get(url[-1], "Art"))
            row = "<tr><td>{}</td><td>May, 1</td><td>December, 15</td></tr>"
            return "<table>" + row.format("Ph.D." if url.endswith("Law") else "MA") + "</table>"
        self.assertEqual(self.dates(dp.rutgers_programmes(read, self.today)), [("Law", "2098-12-15")])

    def test_purdue_uses_international_row_and_campus(self):
        card = "<div class='program-card' data-category='{}'><h2>{}</h2><a href='/{}'> Admission Requirements </a></div>"
        listing = card.format("residential doctoral west-lafayette", "Physics", "p") + card.format("residential masters west-lafayette", "Art", "a")
        ad = ("<table><tr><td></td><td>Fall</td><td>Spring</td></tr><tr><td>U.S. Citizen</td><td>May 1</td><td>Rolling</td></tr>"
              "<tr><td>International</td><td>January 5</td><td>June 1</td></tr></table>")
        by_degree = ("<table><tr><td>Residential</td></tr><tr><td>Program</td><td>Fall</td></tr><tr><td>Prof. MS</td><td>April 15</td></tr><tr><td>PhD</td><td>December 1*</td></tr>"
                     "<tr><td>Online</td></tr><tr><td>Program</td><td>Fall</td></tr><tr><td>PhD</td><td>August 1</td></tr></table>")
        unclear = "<table><tr><td>Fall</td></tr><tr><td>May 1</td></tr><tr><td>June 1</td></tr></table>"
        for page, day in ((ad, "2099-01-05"), (by_degree, "2098-12-01"), (unclear, ""), ("", "")):
            self.assertEqual(self.dates(dp.purdue_programmes(lambda url: listing if url == dp.PURDUE else page, self.today)), [("Physics", day)])

    def test_case_western_ignores_masters_dates(self):
        row = "<tr><td>{}</td><td>{}</td></tr>"
        page = "<table>" + "".join(row.format(*cells) for cells in (
            ("Anthropology ( MA ) ( PhD )", "MA - August 2, 2099 PhD - January 8, 2099 CBM * - August 2, 2099"),
            ("Engineering ( MS ) ( PhD )", "MS - July 15, 2099 PhD Priority - December 15, 2098. Final - March 5, 2099 CBM * - July 15, 2099"),
            ("Musicology ( PhD )", "December 15, 2098"), ("Astronomy ( PhD )", "[NOT ACCEPTING 2099 APPLICATIONS]"))) + "</table>"
        self.assertEqual(self.dates(dp.case_programmes(lambda url: page)),
                         [("Anthropology", "2099-01-08"), ("Engineering", "2099-03-05"), ("Musicology", "2098-12-15")])

    def test_canadian_pages_use_autumn_and_international_dates(self):
        link = "<a href='{}'>{}</a>"
        cases = (
            (dp.waterloo_programmes, dp.WATERLOO, link.format("/p", "Law - Doctor of Philosophy (PhD)"),
             "<li>June 1 (for admission in January)</li><li>December 1 (for admission in September of the following year)</li>", "2098-12-01"),
            (dp.concordia_programmes, dp.CONCORDIA, link.format("/academics/graduate/law-phd.html", "Law (PhD)"),
             "Application deadlines FALL February 1 (Canadian resident) January 15 (U.S. and international) WINTER June 1", "2099-01-15"),
            (dp.carleton_programmes, dp.CARLETON, link.format("/program/law-doctoral-programs/", "Law"), "Application Deadline: International: January 20; Domestic: May 1 Length: 4 years", "2099-01-20"),
            (dp.mcmaster_programmes, dp.MCMASTER, link.format("/program/law/#program-details", "Program Details"),
             "<div class='card'><h3>Law (MA)</h3><dl><dt>Typical Deadline</dt><dd>May 1</dd></dl></div><div class='card'><h3>Law (PhD)</h3><dl><dt>Typical Deadline</dt>"
             "<dd>January admission Domestic - September 30 International - August 15 September admission Domestic - March 1 International - February 2</dd></dl></div>", "2099-02-02"))
        for reader, directory, listing, ad, day in cases:
            with self.subTest(reader.__name__):
                self.assertEqual(self.dates(reader(lambda url: listing if url == directory else ad, self.today)), [("Law", day)])

    def test_memorial_leaves_out_other_terms(self):
        row = "<tr><td>{}</td><td>{}</td><td>{}</td></tr>"
        page = "<table>" + "".join(row.format(*cells) for cells in (
            ("Folklore (MA, MA (co-op), PhD)", "January 15", "Fall"), ("Fisheries (PhD)", "January 15", "Spring"), ("Chemistry (PhD)", "March 1 (Canadian)", "Fall"),
            ("Theory (PhD)", "No Set Deadline", "Fall, Winter"), ("Data (MDSc)", "January 15", "Fall"))) + "</table>"
        self.assertEqual(self.dates(dp.memorial_programmes(lambda url: page, self.today)), [("Folklore", "2099-01-15"), ("Theory", "")])

    def test_unreadable_university_keeps_its_rows_and_is_reported(self):
        def blocked():
            yield new
            raise OSError("HTTP Error 403")
        new = dp._row("us", "Yale University", "Art", deadline="2099-01-01", source="Yale")
        old = (dp._row("us", "Yale University", "Law", source="Yale"), dp._row("us", "Yale University", "Art", source="Yale"), dp._row("us", "X", "Law", source="IPEDS"))
        with patch.object(dp, "load", return_value=old):
            rows, problem = dp._university("us", "Yale", blocked())
        self.assertEqual((rows, problem), ([new, old[0]], "Yale: HTTP Error 403; 1 rows read, 1 earlier rows kept"))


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

    def test_programmes_without_a_date_say_where_to_look(self):
        output = io.StringIO()
        with patch.object(dp, "load", return_value=self.rows), patch.object(dp, "manual_checks", return_value={"Y": ("blocked", "https://y.edu/")}), redirect_stdout(output):
            app.command_programmes("ca", "robotics")
        self.assertIn("check the closing date by hand (blocked): https://y.edu/", output.getvalue())
        self.assertEqual(output.getvalue().count("by hand"), 2)

    def test_manual_checks_name_listed_institutions(self):
        for region in ("us", "ca", "ae"):
            self.assertLessEqual(dp.manual_checks(region).keys(), {row["institution"] for row in dp.load(region)})


if __name__ == "__main__":
    unittest.main()
