import datetime
import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import ai_phd_search as app

sys.path.insert(0, str(Path(app.__file__).parent / "dashboard"))
import server

TODAY = datetime.date.today()
LATER = (TODAY + datetime.timedelta(days=30)).isoformat()


class DashboardCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        previous = app.DATA_DIR
        self.addCleanup(lambda: app.set_data_dir(previous))
        self.dashboard = server.Dashboard(folder.name)

    def ad(self, key="no_uio_1", **fields):
        return {"job_id": key, "source": app.norwegian_employers.SOURCE, "title": "PhD in robotics", "url": f"https://uio.no/{key}", "deadline": LATER,
                "institution": "UiO", "description": "Text", **fields}

    def sync(self, *ads, checks=None):
        with app.db_session() as conn:
            app.refresh_regional_jobs(conn, ads, checks, region="no")

    def listed(self, key="no_uio_1"):
        return next((job for job in self.dashboard.jobs()["jobs"] if job["id"] == key), None)


class RecordsTest(DashboardCase):
    MINE = {"status": "preparing", "next_step": "Mail the supervisor", "next_date": "2099-01-05", "notes": "Two references", "deadline": "2099-02-01"}

    def test_a_sync_changes_the_ad_but_not_what_the_user_entered(self):
        self.sync(self.ad())
        self.dashboard.save("no_uio_1", dict(self.MINE))
        self.sync(self.ad(title="PhD in soft robotics", deadline="2098-01-01"))
        job = self.dashboard.job("no_uio_1")
        self.assertEqual({name: job[name] for name in self.MINE}, self.MINE)
        self.assertEqual(job["title"], "PhD in soft robotics")

    def test_a_removed_ad_stays_only_when_the_user_worked_on_it(self):
        self.sync(self.ad(), self.ad("no_uio_2"))
        self.dashboard.save("no_uio_1", {"notes": "Asked for a new link"})
        self.sync(checks={key: {"result": "removed", "url": f"https://uio.no/{key}", "deadline": None} for key in ("no_uio_1", "no_uio_2")})
        self.assertTrue(self.listed()["closed"])
        self.assertEqual(self.listed()["notes"], "Asked for a new link")
        self.assertIsNone(self.listed("no_uio_2"))

    def test_saving_one_field_leaves_the_others(self):
        self.sync(self.ad())
        self.dashboard.save("no_uio_1", dict(self.MINE))
        self.dashboard.save("no_uio_1", {"notes": ""})
        job = self.dashboard.job("no_uio_1")
        self.assertEqual((job["next_step"], job["notes"], job["status"]), ("Mail the supervisor", "", "preparing"))
        self.assertEqual([entry["note"] for entry in job["timeline"]], ["status: unreviewed -> preparing", f"deadline: {LATER} -> 2099-02-01"])

    def test_merging_duplicates_keeps_both_notes(self):
        self.sync(self.ad(), self.ad("no_uio_2"))
        self.dashboard.save("no_uio_1", {"notes": "First"})
        self.dashboard.save("no_uio_2", {"notes": "Second", "next_step": "Call"})
        with app.db_session() as conn:
            app.merge_job_rows(conn, "no_uio_1", "no_uio_2")
        job = self.dashboard.job("no_uio_1")
        self.assertEqual((job["notes"], job["next_step"]), ("First\n\nSecond", "Call"))

    def test_an_automatic_merge_does_not_absorb_a_job_with_a_plan(self):
        self.sync(self.ad())
        with app.db_session() as conn:
            self.assertFalse(app.is_tracked(conn, "no_uio_1"))
            app.save_application(conn, "no_uio_1", next_step="Read the ad")
            self.assertTrue(app.is_tracked(conn, "no_uio_1"))

    def test_wrong_values_are_refused_and_change_nothing(self):
        self.sync(self.ad())
        for changes in ({}, {"title": "x"}, {"status": "gone"}, {"next_date": "tomorrow"}, {"notes": 3}, {"status": "applied", "deadline": "2099-02-30"}):
            with self.assertRaises(server.Refused):
                self.dashboard.save("no_uio_1", dict(changes))
        self.assertEqual(self.listed()["status"], "unreviewed")

    def test_a_programme_keeps_its_record_when_the_list_no_longer_holds_it(self):
        row = {**dict.fromkeys(server.doctoral_programmes.COLUMNS, ""), "region": "cn", "institution": "X大学", "field": "认知神经科学", "url": "https://x.cn/"}
        key = server.programme_key(row)
        with patch.object(server.doctoral_programmes, "load", return_value=(row,)):
            self.dashboard.track_programme(key)
            self.dashboard.save(key, {"deadline": LATER, "status": "applied"})
            self.assertEqual(self.dashboard.track_programme(key)["status"], "applied")
            self.assertEqual(self.dashboard.programmes("cn")["rows"][0]["status"], "applied")
        job = self.listed(key)
        self.assertEqual((job["title"], job["region"], job["programme"], job["deadline"]), ("认知神经科学", "cn", True, LATER))
        with self.assertRaises(server.Refused):
            self.dashboard.track_programme("programme_cn_000000000000")


class ListTest(DashboardCase):
    def test_the_first_sync_of_a_country_is_not_news(self):
        day = lambda ago: f"{TODAY - datetime.timedelta(days=ago)}T05:00:00+00:00"
        with app.db_session() as conn:
            for key, ago in {"first": 3, "later": 1}.items():
                app.insert_job(conn, key, "PhD", f"https://uio.no/{key}", source=app.norwegian_employers.SOURCE, created_at=day(ago))
        self.assertEqual((self.listed("first")["new"], self.listed("later")["new"]), (False, True))

    def test_keywords_mark_near_positions(self):
        self.sync(self.ad(), self.ad("no_uio_2", title="PhD in painting"))
        self.dashboard.save_keywords([" robot ", "AI", "", "AI"])
        self.assertEqual(self.dashboard.keywords(), ["robot", "AI"])
        self.assertEqual((self.listed()["near"], self.listed("no_uio_2")["near"]), (True, False))
        self.assertTrue(server.interest_pattern(["神经"]).search("认知神经科学"))

    def test_fields_come_from_the_title_before_the_text(self):
        self.assertEqual(server.guess_fields("PhD in economics", "", "robot robot robot"), ["经济与管理"])
        self.assertEqual(server.guess_fields("PhD position", "", "robot software algorithm"), ["计算机与人工智能"])
        self.assertEqual(server.guess_fields("PhD position"), [])

    def test_sources_name_what_was_not_read(self):
        folder = self.dashboard.data_dir / "sync"
        folder.mkdir()
        (folder / "no.log").write_text("[Norway] uio: complete, 3 listed, 1 PhD\n[Norway] nav: failed, 0 listed, 0 PhD\n")
        (folder / "state.json").write_text(json.dumps({"no": {"uio": TODAY.isoformat(), "nav": "2020-01-01"}}))
        norway = next(item for item in self.dashboard.sources()["regions"] if item["region"] == "no")
        self.assertEqual((norway["sources"], norway["problems"]), (2, [{"name": "NAV", "outcome": "failed", "last": "2020-01-01", "stale": True}]))


class ServerTest(DashboardCase):
    def setUp(self):
        super().setUp()
        handler = type("Handler", (server.Handler,), {"dashboard": self.dashboard})
        web = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = web.server_address[1]
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.addCleanup(web.server_close)
        self.addCleanup(web.shutdown)

    def ask(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, json.dumps(body) if body is not None else None, {name.replace("_", "-"): value for name, value in headers.items()})
        answer = connection.getresponse()
        return answer.status, answer.read()

    def test_pages_and_data_are_served(self):
        self.sync(self.ad())
        for path in ("/", "/app.js", "/style.css", "/api/jobs", "/api/job?id=no_uio_1", "/api/programmes?region=hk", "/api/sources"):
            self.assertEqual(self.ask("GET", path)[0], 200, path)
        self.assertEqual(self.ask("GET", "/../jobs.db")[0], 404)

    def test_only_this_computer_and_this_page_may_write(self):
        self.sync(self.ad())
        change = {"id": "no_uio_1", "status": "applied"}
        self.assertEqual(self.ask("POST", "/api/job", change, Content_Type="application/json", Origin="https://evil.example")[0], 403)
        self.assertEqual(self.ask("GET", "/api/jobs", Host="evil.example:80")[0], 403)
        self.assertEqual(self.ask("POST", "/api/job", change, Content_Type="text/plain")[0], 415)
        self.assertEqual(self.listed()["status"], "unreviewed")
        self.assertEqual(self.ask("POST", "/api/job", change, Content_Type="application/json")[0], 200)
        self.assertEqual(self.listed()["status"], "applied")

    def test_a_busy_database_is_reported(self):
        with patch.object(self.dashboard, "save", side_effect=server.sqlite3.OperationalError("database is locked")):
            status, body = self.ask("POST", "/api/job", {"id": "x", "status": "applied"}, Content_Type="application/json")
        self.assertEqual(status, 503)
        self.assertIn("没有保存", json.loads(body)["error"])


if __name__ == "__main__":
    unittest.main()
