#!/usr/bin/env python3
"""Phase 3 of the feedback fix plan: three-valued reads, the census,
an editable witness, and waits (sections 72f, 71d, 82, 82a, 76l, 83f,
1, 2, 75b, 85l). Every test runs the real CLI in a temp folder."""

import json
import os
from datetime import date
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import TODAY, read_text, run_cli  # noqa: E402


class Phase3Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase3-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Three", "--no-pointer", "--no-gitignore")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def path(self, name):
        return os.path.join(self.dir, name)

    def drop_line(self, prefix):
        lines = read_text(self.path("STATE.md")).splitlines(True)
        kept = [line for line in lines if not line.startswith(prefix)]
        self.assertEqual(len(kept), len(lines) - 1)
        with open(self.path("STATE.md"), "w", encoding="utf-8", newline="") as handle:
            handle.writelines(kept)

    def edit_ledger(self, drop):
        path = self.path(os.path.join(".statecat", "last-check.json"))
        receipt = json.loads(read_text(path))
        receipt["seen_ids"] = [item_id for item_id in receipt["seen_ids"] if item_id != drop]
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle)

    # --- 3.1 ---------------------------------------------------------------

    def test_s72f_find_has_three_readings_never_a_bare_boolean(self):
        self.ok("add", "Open", "Bake")
        found = run_cli(self.dir, "find", "1")
        self.assertEqual(found.returncode, 0)
        self.assertTrue(found.stdout.startswith("found: #1 in Open (STATE.md); recorded by unknown (R2)"), found.stdout)
        never = run_cli(self.dir, "find", "9")
        self.assertEqual(never.returncode, 1)
        self.assertIn("not-found: #9 is in neither STATE.md nor STATE-ARCHIVE.md; never issued", never.stdout)
        os.remove(self.path("STATE-ARCHIVE.md"))
        no_reading = run_cli(self.dir, "find", "7")
        self.assertEqual(no_reading.returncode, 2)
        self.assertIn("no-reading: #7: STATE-ARCHIVE.md cannot be read here", no_reading.stdout)
        # Found in STATE.md is still a real finding with the archive gone.
        self.assertEqual(run_cli(self.dir, "find", "1").returncode, 0)
        data = json.loads(run_cli(self.dir, "find", "7", "--json").stdout)
        self.assertEqual(data["result"], "no-reading")
        self.assertIn("seat", data)

    def test_s77c_missing_and_never_issued_are_different_absences(self):
        self.ok("add", "Open", "Keep")
        self.ok("add", "Open", "Lose me")
        self.ok("check")
        self.drop_line("- #2 ")
        self.assertIn("missing: an earlier check saw it", run_cli(self.dir, "find", "2").stdout)
        self.assertIn("never issued", run_cli(self.dir, "find", "3").stdout)

    # --- 3.2 ---------------------------------------------------------------

    def test_s82_census_tells_a_closed_cut_from_a_dropped_row(self):
        for text in ("One", "Two", "Three"):
            self.ok("add", "Open", text)
        self.ok("check")
        self.drop_line("- #1 ")
        self.ok("check", "--accept-missing", "--because", "duplicate of #2")
        self.drop_line("- #3 ")
        out = self.ok("census").stdout
        self.assertIn("present 1, missing 1, closed on purpose 1", out)
        self.assertIn("absence: #3 missing", out)
        self.assertIn("closed: #1 accepted as removed", out)
        self.assertIn("(duplicate of #2)", out)

    def test_s76l_absences_are_sorted_by_whether_a_reader_can_repair_them(self):
        self.ok("add", "Open", "Repairable")
        self.ok("add", "Open", "Gone for good")
        self.ok("check")
        self.drop_line("- #1 ")
        self.drop_line("- #2 ")
        # Make #2 unrepairable: remove every snapshot that holds it.
        backups = self.path(os.path.join(".statecat", "backups"))
        for name in os.listdir(backups):
            state = read_text(os.path.join(backups, name, "STATE.md"))
            if "- #2 " in state:
                shutil.rmtree(os.path.join(backups, name))
        out = self.ok("census").stdout.splitlines()
        absences = [line for line in out if line.startswith("absence:")]
        self.assertEqual(len(absences), 2, out)
        self.assertIn("#1 missing; reader-repairable: restore", absences[0])
        self.assertIn("#2 missing; not reader-repairable", absences[1])

    def test_s83f_an_edited_ledger_is_caught_by_its_history(self):
        self.ok("add", "Open", "Keep")
        self.ok("add", "Open", "Hide me")
        self.ok("check")
        self.drop_line("- #2 ")
        self.edit_ledger(drop=2)  # the witness rewritten to agree
        out = self.ok("check").stdout
        self.assertNotIn("missing: #2", out)
        self.assertIn("ledger-edited: #2 was seen at an earlier check and left the ID ledger with no accept record", out)
        self.assertIn("ledger-edited: #2", self.ok("check").stdout)  # it repeats
        self.assertIn("absence: #2 ledger-edited", self.ok("census").stdout)

    def test_census_with_no_check_says_there_is_no_expected_set(self):
        self.ok("add", "Open", "One")
        self.assertIn("no-reading: no check has run here", self.ok("census").stdout)

    # --- 3.3 ---------------------------------------------------------------

    def test_s2_idle_wait_is_never_stale_and_not_counted_as_work(self):
        self.ok("add", "others", "Ferry to Mykines", "--idle", "--since", "2026-01-01")
        self.ok("add", "others", "Supplier reply", "--since", "2026-01-01")
        out = self.ok("check").stdout
        self.assertNotIn("#1", out)
        self.assertIn("stale: #2", out)
        status = self.ok("status").stdout
        self.assertIn("Idle waits: 1 (not counted as work, never stale)", status)
        self.assertIn("Stale waiting items: 1", status)
        self.assertNotEqual(run_cli(self.dir, "add", "Open", "Bake", "--idle").returncode, 0)

    def test_s85l_a_closed_wait_records_how_long_it_lasted(self):
        self.ok("add", "others", "Ferry", "--idle", "--since", "2026-11-01")
        self.ok("add", "human", "Pick a name", "--since", "2026-11-20")
        self.ok("move", "#1", "Open")
        self.ok("archive", "#2")
        days = (date.fromisoformat(TODAY) - date(2026, 11, 1)).days
        state = read_text(self.path("STATE.md"))
        self.assertIn("  - waited: %d day%s (2026-11-01 to %s)" % (days, "" if days == 1 else "s", TODAY), state)
        self.assertIn("  - waited: ", read_text(self.path("STATE-ARCHIVE.md")))
        # A move between the two waiting buckets does not close the wait.
        self.ok("add", "others", "Vendor", "--since", "2026-11-01")
        self.ok("move", "#3", "human")
        self.assertEqual(read_text(self.path("STATE.md")).count("waited:"), 1)

    def test_s75b_a_wait_with_no_start_date_records_an_unknown_duration(self):
        self.ok("add", "others", "Ferry")
        text = read_text(self.path("STATE.md")).replace("- #1 [%s] Ferry" % TODAY, "- #1 [%s*] Ferry" % TODAY)
        with open(self.path("STATE.md"), "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        self.ok("move", "#1", "Open")
        self.assertIn("  - waited: unknown (the start date is not known)", read_text(self.path("STATE.md")))


if __name__ == "__main__":
    unittest.main()
