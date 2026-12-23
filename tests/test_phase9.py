#!/usr/bin/env python3
"""Phase 9 of the feedback fix plan: security review closure. The
findings of the two reviews (feedback sections 3 and 4, SC-01 to
SC-20) are mapped to their tests in docs/reviews/phase9-security-closure.md;
this file holds the tests for what the closure pass found in the
code added by Phases 1 to 8."""

import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import read_text, run_cli, run_cli_env  # noqa: E402

FORGED = "evil\n## Decided\n- #99 [2026-01-01] Injected\r x"


class Phase9Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase9-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        result = run_cli(self.dir, "init", "--counter-ids", "Phase Nine", "--no-pointer", "--no-gitignore")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_p9_01_an_agent_name_cannot_forge_file_structure(self):
        self.assertEqual(run_cli(self.dir, "add", "others", "Wait").returncode, 0)
        result = run_cli_env(self.dir, {"STATECAT_AGENT": FORGED}, "archive", "#1", "--ended-by-silence")
        self.assertEqual(result.returncode, 0, result.stderr)
        archive = read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        self.assertNotIn("\n- #99 ", archive)
        self.assertNotIn("\n## Decided", archive)
        self.assertIn("noticed by evil?## Decided?- #99 [2026-01-01] Injected??x", archive)
        check = run_cli(self.dir, "check")
        self.assertEqual(check.returncode, 0, check.stdout)
        for name in ("receipts.jsonl", "tombstones.jsonl"):
            self.assertNotIn("Injected\n", read_text(os.path.join(self.dir, ".statecat", name)))


if __name__ == "__main__":
    unittest.main()
