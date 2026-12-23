#!/usr/bin/env python3
"""Phase 2 of the feedback fix plan: receipts, the four-state ledger,
and verification that reads back (sections 81, 83, 83a, 83d, 84,
84b, 71d). Every test runs the real CLI in a temp folder."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import receipts  # noqa: E402
from test_statecat import TODAY, read_text, run_cli, run_cli_env  # noqa: E402


class Phase2Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase2-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.ok("init", "--counter-ids", "Phase Two", "--no-pointer", "--no-gitignore")

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def receipts(self):
        path = os.path.join(self.dir, ".statecat", "receipts.jsonl")
        if not os.path.exists(path):
            return []
        return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]

    def state_path(self):
        return os.path.join(self.dir, "STATE.md")

    def hand_edit(self, old, new):
        text = read_text(self.state_path())
        self.assertIn(old, text)
        with open(self.state_path(), "w", encoding="utf-8", newline="") as handle:
            handle.write(text.replace(old, new))

    def test_s81_a_deleted_row_is_contradicted_not_congratulated(self):
        # luna_nixie: the handler said "success" for a row already gone.
        self.ok("add", "Open", "Answer the open challenge")
        self.hand_edit("- #1 [%s] Answer the open challenge\n" % TODAY, "")
        result = run_cli(self.dir, "verify")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("contradicted; expected #1 in Open (STATE.md), found it in neither file", result.stdout)
        self.assertIn("no receipt: STATE.md changed after R2", result.stdout)
        self.assertNotIn("served=yes", result.stdout)

    def test_s83a_expected_value_is_written_before_the_read(self):
        # Graded with the shared Phase 0 helper: the printed message is
        # no receipt; the receipt, read back by a second run, is.
        expectation = receipts.expect("- #1 [%s] Bake bread" % TODAY, writer="cli-write")
        result = self.ok("add", "Open", "Bake bread")
        self.assertEqual(receipts.grade(receipts.record({"message": result.stdout}, "cli-write")).rank, receipts.NONE)
        entry = self.receipts()[-1]
        self.assertEqual(entry["command"], "add")
        self.assertEqual(entry["expected"], {"1": {"file": "STATE.md", "bucket": "Open",
                                                   "block": "- #1 [%s] Bake bread" % TODAY}})
        receipt = receipts.record(entry, "cli-write")

        def read_back():
            verified = self.ok("verify").stdout
            self.assertIn("R2 add: read-back (cli-second-run) #1", verified)
            return [line for line in read_text(self.state_path()).splitlines() if line.startswith("- #1 ")][0]

        grade = receipts.grade(receipt, expectation, read_back=read_back, checker="cli-second-run")
        self.assertEqual(grade.rank, receipts.READ_BACK, grade.reason)

    def test_every_write_leaves_a_receipt(self):
        self.ok("add", "Decided", "Use files", "--because", "x")
        self.ok("add", "Open", "Bake")
        for args in (("move", "#2", "Waiting on human"), ("update", "#2", "Bake rye"),
                     ("annotate", "#1", "--wrong-if", "y"), ("confidence", "#1", "50"),
                     ("supersede", "#1", "Use two files", "--because", "z"), ("archive", "#2")):
            self.ok(*args)
        self.hand_edit("## Open\n", "## Open\n- Hand line\n")
        self.ok("check", "--fix")
        self.ok("restore")
        commands = [entry["command"] for entry in self.receipts()]
        self.assertEqual(commands, ["init", "add", "add", "move #2", "update #2", "annotate #1", "confidence #1",
                                    "supersede #1", "archive #2", "check", "restore"])
        supersede = self.receipts()[7]["expected"]
        self.assertEqual(supersede["1"]["file"], "STATE-ARCHIVE.md")
        self.assertEqual(supersede["3"]["bucket"], "Decided")

    def test_s83d_states_are_reached_in_order_by_different_seats(self):
        self.ok("add", "Open", "Bake")
        status = self.ok("status").stdout
        self.assertIn("Receipts with no reading: 1 (this machine; run verify)", status)
        first = self.ok("verify", "--owner-approved").stdout
        # Served in this run, so the owner cannot also verify it in this run.
        self.assertIn("R2 add: read-back (cli-second-run) #1; served=yes published=n/a (not a git repo) verified=no", first)
        self.assertNotIn("Receipts with no reading", self.ok("status").stdout)
        second = self.ok("verify", "--owner-approved").stdout
        self.assertIn("verified=yes (owner)", second)
        stamps = [json.loads(line) for line in
                  read_text(os.path.join(self.dir, ".statecat", "verifications.jsonl")).splitlines()]
        self.assertEqual([(stamp["state"], stamp["seat"]) for stamp in stamps if stamp["receipt"] == 2],
                         [("served", "cli-second-run"), ("verified", "human")])

    @unittest.skipIf(shutil.which("git") is None, "git is not installed")
    def test_s84b_published_means_the_same_lines_are_in_git_head(self):
        def git(*args):
            return subprocess.run(["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@t",
                                   "-c", "commit.gpgsign=false"] + list(args), capture_output=True, text=True)
        self.assertEqual(git("init", "-q").returncode, 0)
        self.ok("add", "Open", "Bake")
        git("add", "STATE.md", "STATE-ARCHIVE.md")
        self.assertEqual(git("commit", "-q", "-m", "state").returncode, 0)
        self.ok("add", "Open", "Not committed yet")
        out = self.ok("verify").stdout
        self.assertRegex(out, r"R2 add: read-back \(cli-second-run\) #1; served=yes published=yes \(HEAD [0-9a-f]+\)")
        self.assertIn("R3 add: read-back (cli-second-run) #2; served=yes published=no", out)
        # Unpublished: the owner cannot verify it, even after it was served.
        self.assertIn("published=no verified=no", self.ok("verify", "--owner-approved").stdout)

    def test_s71d_receipt_with_no_reading_is_its_own_state(self):
        self.ok("add", "Open", "One")
        self.ok("add", "Open", "Two")
        self.assertIn("Receipts with no reading: 2", self.ok("status").stdout)

    def test_a_hand_edit_is_reported_as_no_receipt(self):
        self.ok("add", "Open", "One")
        self.ok("verify")
        self.hand_edit("One\n", "One, edited by hand\n")
        out = run_cli(self.dir, "verify").stdout
        self.assertIn("R2 add: contradicted; expected #1 in Open as written, found it changed", out)
        self.assertIn("no receipt: STATE.md changed after R2 and no receipt explains it", out)

    def test_receipts_name_their_writer(self):
        result = run_cli_env(self.dir, {"STATECAT_AGENT": "agent-a"}, "add", "Open", "One")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.receipts()[-1]["writer"], "agent-a")

    def test_no_receipts_is_said_plainly(self):
        shutil.rmtree(os.path.join(self.dir, ".statecat"))
        out = self.ok("verify").stdout
        self.assertIn("no receipts yet", out)


if __name__ == "__main__":
    unittest.main()
