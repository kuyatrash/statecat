#!/usr/bin/env python3
"""Phase 5 of the feedback fix plan: compaction safety (sections 75e,
66e, 65k, 69t, 82e). Every test runs the real CLI in a temp folder."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import ROOT, read_bytes, read_text, run_cli, run_cli_env  # noqa: E402


def protected(directory):
    """Every field line and recheck note in both files, by item."""
    found = set()
    for name in ("STATE.md", "STATE-ARCHIVE.md"):
        current = None
        for line in read_text(os.path.join(directory, name)).splitlines():
            match = re.match(r"^- #(\d+) ", line)
            if match:
                current = int(match.group(1))
            elif line.startswith("  - ") and current is not None:
                found.add((current, line.strip()))
    return found


class Phase5Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase5-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Five", "--no-pointer", "--no-gitignore")
        self.ok("add", "Decided", "Use files", "--since", "2026-01-02", "--because", "one read",
                "--over", "a database, because it hides state", "--wrong-if", "two writers collide",
                "--evidence", "a month of use", "--not-checked", "Windows", "--confidence", "70",
                "--valid-until", "2027-01-01", "--checkable-until", "2026-12-31")
        self.ok("add", "Decided", "Ship weekly", "--since", "2026-01-03", "--because", "x",
                "--wrong-if", "users ask for monthly")
        self.ok("add", "Decided", "Recent decision", "--because", "y", "--over", "z")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def test_s75e_compaction_loses_nothing_from_the_refuse_to_compress_set(self):
        before = protected(self.dir)
        self.assertGreater(len(before), 8)
        out = self.ok("compact", "--older-than", "30").stdout
        self.assertEqual(protected(self.dir), before)
        self.assertIn("compact: moved 2 item(s) to STATE-ARCHIVE.md", out)
        self.assertIn("destroyed 0, downgraded 0 (lossless)", out)
        archive = read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        self.assertIn("  - confidence: 70%", archive)
        self.assertIn("  - over: a database, because it hides state", archive)

    def test_s66e_compaction_is_signed_and_its_receipt_reads_back(self):
        result = run_cli_env(self.dir, {"STATECAT_AGENT": "compactor"}, "compact", "--older-than", "30")
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = [line for line in read_text(os.path.join(self.dir, ".statecat", "receipts.jsonl")).splitlines()][-1]
        self.assertIn('"command": "compact"', receipt)
        self.assertIn('"writer": "compactor"', receipt)
        self.assertRegex(self.ok("verify").stdout, r"R\d+ compact: read-back \(cli-second-run\) #1, #2;")

    def test_a_lossy_compaction_is_refused_and_writes_nothing(self):
        state = read_bytes(os.path.join(self.dir, "STATE.md"))
        archive = read_bytes(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        # Plant the fault directly: a compaction that drops field lines.
        result = subprocess.run(
            [sys.executable, os.path.join(ROOT, "tests", "_mutant.py"), "lossy-blocks", "compact", "--older-than", "30"],
            cwd=self.dir, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("error: compact would lose", result.stderr)
        self.assertIn("#1: - confidence: 70%", result.stderr)
        self.assertEqual(read_bytes(os.path.join(self.dir, "STATE.md")), state)
        self.assertEqual(read_bytes(os.path.join(self.dir, "STATE-ARCHIVE.md")), archive)


if __name__ == "__main__":
    unittest.main()
