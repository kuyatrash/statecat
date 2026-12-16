#!/usr/bin/env python3
"""Phase 6 of the feedback fix plan: reader versus writer (sections
85d, 66f, 41, 66i, 76a). Every test runs the real CLI in a temp folder."""

import json
import os
import time
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import read_text, run_cli, run_cli_env  # noqa: E402


class Phase6Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase6-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.as_agent("writer", "init", "--counter-ids", "Phase Six", "--no-pointer", "--no-gitignore")

    def as_agent(self, agent, *args):
        result = run_cli_env(self.dir, {"STATECAT_AGENT": agent}, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def item(self, item_id):
        data = json.loads(self.as_agent("reader", "show", "--json").stdout)
        return [entry for items in data["buckets"].values() for entry in items if entry["id"] == item_id][0]

    def test_s66i_a_row_with_no_writer_is_testimony_in_every_surface(self):
        self.as_agent("writer", "add", "Open", "Bake")
        path = os.path.join(self.dir, "STATE.md")
        text = read_text(path).replace("## Open\n", "## Open\n- #7 [2026-11-01] Written by hand\n", 1)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        self.assertEqual(self.item(1)["origin"]["kind"], "recorded")
        self.assertEqual(self.item(1)["origin"]["writer"], "writer")
        self.assertEqual(self.item(7)["origin"]["kind"], "testimony")
        self.assertIn("recorded by writer (R2)", run_cli(self.dir, "find", "1").stdout)
        self.assertIn("testimony: no receipt on this machine wrote it", run_cli(self.dir, "find", "7").stdout)
        # Changed by hand after its receipt: testimony again.
        text = read_text(path).replace("Bake\n", "Bake rye\n")
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        self.assertIn("changed since receipt R2", self.item(1)["origin"]["why"])

    def test_s41_a_witness_cannot_be_the_writer(self):
        self.as_agent("writer", "add", "Open", "Bake")
        strict = self.as_agent("writer", "verify", "--strict").stdout
        self.assertIn("not stamped served: --strict refuses a read-back by its own writer (writer)", strict)
        loose = self.as_agent("writer", "verify").stdout
        self.assertIn("warning: R2 add was read back by its own writer (writer)", loose)
        stamps = read_text(os.path.join(self.dir, ".statecat", "verifications.jsonl"))
        self.assertIn('"agent": "writer"', stamps)
        other = self.as_agent("auditor", "verify").stdout
        self.assertNotIn("own writer", other)

    def test_s76a_the_gap_between_write_and_read_is_reported(self):
        self.as_agent("writer", "add", "Open", "Bake")
        self.assertIsNone(self.item(1)["unread_since_write"])  # no read yet: unknown
        self.assertFalse(self.item(1)["unread_since_write"])   # read since it was written
        time.sleep(1.1)  # stamps have one-second resolution
        self.as_agent("writer", "update", "#1", "Bake rye")
        status = self.as_agent("reader", "status").stdout  # status is not a read
        self.assertIn("Items changed since their last recorded read: 1 (this machine)", status)


if __name__ == "__main__":
    unittest.main()
