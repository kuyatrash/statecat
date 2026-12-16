#!/usr/bin/env python3
"""Phase 8 of the feedback fix plan: decision records and the dropped
seek (sections 79d, 85b, 81a, 85n, 76e, 76f). Every test runs the
real CLI in a temp folder."""

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import read_text, run_cli  # noqa: E402


class Phase8Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase8-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Eight", "--no-pointer", "--no-gitignore")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def test_s79d_audit_lists_each_decision_with_its_rejected_alternative(self):
        self.ok("add", "Decided", "Use files", "--over", "a database, because it hides state")
        self.ok("add", "Decided", "Ship weekly", "--because", "x")
        out = self.ok("audit", "--decisions").stdout.splitlines()
        self.assertEqual(out, [
            "decision: #1 Use files; over: a database, because it hides state",
            "no alternative: #2 Ship weekly, because x",
            "audit: 1 of 2 decisions name the alternative they were chosen over",
        ])

    def test_s85n_a_dropped_action_gets_its_own_findable_line(self):
        self.ok("add", "Open", "Seek a second supplier")
        refused = run_cli(self.dir, "archive", "#1", "--dropped")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("--dropped needs --because", refused.stderr)
        self.ok("archive", "#1", "--dropped", "--because", "the first supplier delivered")
        archive = read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        self.assertIn("  - dropped: the first supplier delivered", archive)
        self.assertIn("found: #1 in Archived", run_cli(self.dir, "find", "1").stdout)
        self.assertIn("#1", self.ok("search", "first supplier delivered", "--archive").stdout)
        self.assertIn("Dropped actions: 1", self.ok("status").stdout)
        self.ok("add", "Decided", "Use files")
        self.assertNotEqual(run_cli(self.dir, "archive", "#2", "--dropped", "--because", "x").returncode, 0)

    def test_s76f_compaction_files_a_reason_for_each_claim_it_removes(self):
        self.ok("add", "Decided", "Old one", "--since", "2026-01-01")
        self.ok("add", "Decided", "Old two", "--since", "2026-01-02")
        self.ok("compact", "--older-than", "30", "--because", "quarterly tidy")
        receipt = json.loads(read_text(os.path.join(self.dir, ".statecat", "receipts.jsonl")).splitlines()[-1])
        reasons = receipt["notes"]["removed_from_state"]
        self.assertEqual(sorted(reasons), ["1", "2"])
        self.assertIn("past --older-than 30; quarterly tidy", reasons["1"])


if __name__ == "__main__":
    unittest.main()
