#!/usr/bin/env python3
"""Phase 4 of the feedback fix plan: tombstones with signers, and
deletion as a write to every projection (sections 85c, 85g, 76b, 77c,
82e, 76k). Every test runs the real CLI in a temp folder."""

import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import TODAY, read_text, run_cli, run_cli_env  # noqa: E402


class Phase4Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase4-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Four", "--no-pointer", "--no-gitignore")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def tombstones(self):
        path = os.path.join(self.dir, ".statecat", "tombstones.jsonl")
        if not os.path.exists(path):
            return []
        return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]

    def drop_line(self, prefix):
        path = os.path.join(self.dir, "STATE.md")
        lines = read_text(path).splitlines(True)
        kept, dropping = [], False
        for line in lines:
            if line.startswith(prefix):
                dropping = True
                continue
            if dropping and line.startswith((" ", "\t")):
                continue
            dropping = False
            kept.append(line)
        self.assertLess(len(kept), len(lines))
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.writelines(kept)

    def test_s85g_an_accepted_deletion_keeps_its_diff_signer_and_reason(self):
        self.ok("add", "Open", "Bake the test batch", "--confidence", "40", "--evidence", "x")
        self.ok("check")
        self.drop_line("- #1 ")
        result = run_cli_env(self.dir, {"STATECAT_AGENT": "agent-c"}, "check", "--accept-missing",
                             "--because", "baked already")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.tombstones(), "no tombstone was written")
        stone = self.tombstones()[-1]
        self.assertEqual((stone["id"], stone["kind"], stone["signer"], stone["reason"]),
                         (1, "accepted-missing", "agent-c", "baked already"))
        self.assertTrue(stone["before"].startswith("- #1 [%s] Bake the test batch" % TODAY))
        self.assertIn("confidence: 40%", stone["before"])
        self.assertEqual(stone["before_source"], "receipt R2 (add)")
        self.assertEqual(stone["projections"]["confidence record"], "dropped")
        self.assertIn("dropped", stone["projections"]["ID ledger"])

    def test_a_deletion_without_a_reason_is_noted_and_refused_under_strict(self):
        self.ok("add", "Open", "One")
        self.ok("check")
        self.drop_line("- #1 ")
        strict = run_cli(self.dir, "check", "--accept-missing", "--strict")
        self.assertEqual(strict.returncode, 1)
        self.assertIn("--strict: --accept-missing needs --because", strict.stderr)
        self.assertEqual(self.tombstones(), [])
        loose = self.ok("check", "--accept-missing").stdout
        self.assertIn("note: no --because given; the tombstones record no reason", loose)
        self.assertIsNone(self.tombstones()[-1]["reason"])

    def test_a_tombstone_never_invents_its_before_text(self):
        self.ok("add", "Open", "One")
        self.ok("check")
        self.drop_line("- #1 ")
        shutil.rmtree(os.path.join(self.dir, ".statecat", "backups"))
        os.remove(os.path.join(self.dir, ".statecat", "receipts.jsonl"))
        self.ok("check", "--accept-missing", "--because", "gone")
        stone = self.tombstones()[-1]
        self.assertIsNone(stone["before"])
        self.assertEqual(stone["before_source"], "unknown: no receipt or snapshot here holds it")

    def test_s76b_restore_rolls_back_the_state_and_keeps_the_evidence(self):
        self.ok("add", "Open", "Keep")
        self.ok("add", "Open", "Rolled back")
        out = self.ok("restore").stdout
        self.assertIn("tombstone: #2 (rolled back", out)
        stone = self.tombstones()[-1]
        self.assertEqual((stone["id"], stone["kind"]), (2, "restore"))
        self.assertEqual(stone["before"], "- #2 [%s] Rolled back" % TODAY)

    def test_s85c_an_errand_ended_by_silence_is_signed_by_its_watcher(self):
        self.ok("add", "others", "Supplier reply", "--since", "2026-11-01")
        result = run_cli_env(self.dir, {"STATECAT_AGENT": "watcher"}, "archive", "#1", "--ended-by-silence")
        self.assertEqual(result.returncode, 0, result.stderr)
        archive = read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        self.assertRegex(archive, r"  - ended by silence: \d+ days? with no word \(noticed by watcher, %s\)" % TODAY)
        stone = self.tombstones()[-1]
        self.assertEqual((stone["kind"], stone["signer"]), ("silence", "watcher"))
        self.assertIsInstance(stone["silence_days"], int)
        self.ok("add", "Open", "Bake")
        refused = run_cli(self.dir, "archive", "#2", "--ended-by-silence")
        self.assertNotEqual(refused.returncode, 0)

    def test_s77c_never_written_and_erased_are_different_nulls(self):
        self.ok("add", "Open", "One")
        self.ok("check")
        self.drop_line("- #1 ")
        self.ok("check", "--accept-missing", "--because", "duplicate")
        erased = run_cli(self.dir, "find", "1").stdout
        self.assertIn("erased: tombstone from", erased)
        self.assertIn("(duplicate)", erased)
        self.assertIn("never issued", run_cli(self.dir, "find", "2").stdout)

    def test_s76k_a_line_whose_referent_was_erased_is_flagged(self):
        self.ok("add", "Open", "Bake")
        self.ok("add", "Open", "Ice the cake after #1")
        self.ok("check")
        self.drop_line("- #1 ")
        self.ok("check", "--accept-missing", "--because", "baked")
        out = self.ok("check").stdout
        self.assertIn("dangling: #2 refers to #1, which is in neither file (erased: tombstone", out)
        # A supersede note points into the archive, which is not dangling.
        self.ok("add", "Decided", "Use files", "--because", "x")
        self.ok("supersede", "#3", "Use two files", "--because", "y")
        self.assertNotIn("refers to #3", self.ok("check").stdout)


if __name__ == "__main__":
    unittest.main()
