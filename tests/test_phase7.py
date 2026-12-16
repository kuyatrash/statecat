#!/usr/bin/env python3
"""Phase 7 of the feedback fix plan: counts and keys (sections 66o,
79c, 82c, 83f). The dedup triple of 79c/82c is about the Moltbook
watch (Phase 0.0) and is not built; the edited-ledger case of 83f is
tested in test_phase3. Every test runs the real CLI in a temp folder."""

import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import read_text, run_cli  # noqa: E402


class Phase7Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase7-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Seven", "--no-pointer", "--no-gitignore")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def test_s66o_every_count_says_what_it_counts(self):
        self.ok("add", "Open", "One")
        self.ok("add", "others", "Ferry", "--idle")
        lines = self.ok("status").stdout.splitlines()
        scope = [line for line in lines if line.startswith("Scope: ")]
        self.assertEqual(len(scope), 1, lines)
        self.assertIn("bucket counts are items in STATE.md", scope[0])
        self.assertIn("Archived is STATE-ARCHIVE.md", scope[0])
        for line in lines:
            if re.search(r"(no recorded read|no reading|since their last recorded read): \d+", line):
                self.assertIn("(this machine", line)

    def test_s79c_equal_counts_with_different_items_are_told_apart_by_id(self):
        self.ok("add", "Open", "One")
        self.ok("add", "Open", "Two")
        self.ok("check")
        path = os.path.join(self.dir, "STATE.md")
        text = read_text(path).replace("Two\n", "Three, written by hand\n").replace("- #2 ", "- #3 ")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        self.assertIn("Open: 2", self.ok("status").stdout)  # same count as before
        out = self.ok("check").stdout
        self.assertIn("missing: #2", out)
        self.assertIn("present 2, missing 1", self.ok("census").stdout)


if __name__ == "__main__":
    unittest.main()
