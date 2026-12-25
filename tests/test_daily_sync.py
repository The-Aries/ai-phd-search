import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ai_phd_search as app
import daily_sync as sync

TODAY = datetime.date(2098, 12, 25)


class DailySyncTest(unittest.TestCase):
    def test_all_regions_without_a_browser_are_scheduled(self):
        self.assertEqual(set(sync.NAMES), set(app.EVIDENCE_REGIONS))
        self.assertEqual(sync.NAMES, app.REGION_NAMES)

    def test_log_gives_the_outcome_of_every_source(self):
        log = ("[Norway] uio: complete, 12 listed, 4 PhD\n[Norway] ntnu: partial, 9 listed, 1 PhD\n[Norway] nav: failed, 0 listed, 0 PhD\n"
               "[Norway] 5 PhD ads, 3 new ingested, 2 existing checked.\n[Norway] nav: HTTP Error 429: Too Many Requests\n")
        self.assertEqual(sync.read_log(log), ({"uio": "complete", "ntnu": "partial", "nav": "failed"}, 3))

    def test_german_and_dutch_boards_are_sources_too(self):
        log = ("[Germany] Max Planck Society: 6 doctoral listings, 1 new ingested, 5 existing checked.\n[Germany] academicde: 0 candidates, 0 new ingested, 0 existing refreshed.\n"
               "[Netherlands] AcademicTransfer: 90 doctoral listings from 4 API pages; 2 postdoc-only ads skipped.\n")
        self.assertEqual(sync.read_log(log), ({"Max Planck Society": "complete", "academicde": "failed", "AcademicTransfer": "complete"}, 1))

    def test_a_source_is_stale_after_days_without_a_reading(self):
        state = {"no": {"uio": "2098-12-22", "nav": "2098-12-22"}}
        sync.record(state, "no", {"uio": "partial", "nav": "failed", "new": "failed"}, TODAY)
        self.assertEqual(state, {"no": {"uio": "2098-12-25", "nav": "2098-12-22", "new": "2098-12-25"}})
        self.assertEqual(sync.stale(state, TODAY), [("no", "nav", "2098-12-22")])

    def test_a_region_that_hangs_is_stopped_and_keeps_its_log(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sync.subprocess, "run", side_effect=sync.subprocess.TimeoutExpired("x", 5)):
            self.assertIn("Stopped after 5 seconds", sync.run("no", Path(folder), folder, 5))

    def test_one_broken_region_does_not_stop_the_others(self):
        logs = {"no": "Traceback", "se": "[Sweden] kth: complete, 3 listed, 2 PhD\n[Sweden] 2 PhD ads, 2 new ingested, 0 existing checked."}
        with tempfile.TemporaryDirectory() as folder, patch.object(sync, "run", side_effect=lambda region, *_: logs[region]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(sync.main(["--data-dir", folder, "--region", "no", "--region", "se"]), 1)
            status = (Path(folder) / "sync/status.md").read_text(encoding="utf-8")
            self.assertIn("| Norway | no result, see log |", status)
            self.assertIn("| Sweden | 1 of 1 |  | 2 |", status)
            self.assertEqual(list(json.loads((Path(folder) / "sync/state.json").read_text())["se"]), ["kth"])
            self.assertEqual(sync.main(["--data-dir", folder, "--region", "se"]), 0)


if __name__ == "__main__":
    unittest.main()
