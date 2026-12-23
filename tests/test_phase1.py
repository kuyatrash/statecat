#!/usr/bin/env python3
"""Phase 1 of the feedback fix plan (docs/plans/feedback-fix-plan.md):
challengeability fields, read stamps, the three kinds of expiry, and
confidence. Each test is named after the feedback section it answers.
Standard library only; every test runs the real CLI in a temp folder.
"""

import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from test_statecat import read_bytes, read_text, run_cli, run_cli_env  # noqa: E402


class Phase1Test(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-phase1-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        result = self.cli("init", "--counter-ids", "Phase One", "--no-pointer", "--no-gitignore")
        self.assertEqual(result.returncode, 0, result.stderr)

    def cli(self, *args):
        return run_cli(self.dir, *args)

    def ok(self, *args):
        result = self.cli(*args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def state(self):
        return read_text(os.path.join(self.dir, "STATE.md"))

    def write_state(self, text):
        with open(os.path.join(self.dir, "STATE.md"), "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    def shown(self, item_id):
        data = json.loads(self.ok("show", "--json").stdout)
        for items in data["buckets"].values():
            for item in items:
                if item["id"] == item_id:
                    return item
        self.fail("#%d not in show --json" % item_id)

    def reads(self):
        path = os.path.join(self.dir, ".statecat", "reads.log")
        if not os.path.exists(path):
            return []
        return [json.loads(line) for line in read_text(path).splitlines() if line.strip()]

    # --- 1.1 challengeability ------------------------------------------

    def test_s85_fields_round_trip_through_show_and_compact(self):
        self.ok("add", "Decided", "Use Markdown files", "--since", "2026-01-05",
                "--because", "the owner reads them",
                "--evidence", "the owner read it daily", "--not-checked", "other agents",
                "--wrong-if", "the owner stops reading it", "--over", "a hosted tracker, because it hides state",
                "--confidence", "70")
        item = self.shown(1)
        self.assertEqual(item["challenge"]["evidence"], ["the owner read it daily"])
        self.assertEqual(item["challenge"]["not_checked"], ["other agents"])
        self.assertEqual(item["challenge"]["wrong_if"], ["the owner stops reading it"])
        self.assertEqual(item["challenge"]["over"], ["a hosted tracker, because it hides state"])
        self.assertFalse(item["challenge"]["unchallengeable"])
        self.assertEqual(item["confidence"], {"state": "set", "value": 70})
        self.ok("compact", "--older-than", "30")
        archive = read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))
        block = archive[archive.index("- #1 "):]
        for line in ("  - evidence: the owner read it daily", "  - not checked: other agents",
                     "  - wrong if: the owner stops reading it", "  - over: a hosted tracker",
                     "  - confidence: 70%"):
            self.assertIn(line, block)
        self.assertNotIn("#1 ", self.state())

    def test_s85b_audit_lists_decisions_with_no_cause_and_nothing_else(self):
        self.ok("add", "Decided", "Ship on Fridays")
        self.ok("add", "Decided", "Use SQLite", "--because", "it is one file")
        self.ok("add", "Decided", "Keep the CLI small", "--wrong-if", "users ask for a GUI twice")
        self.ok("add", "Open", "Write the README")
        out = self.ok("audit").stdout.splitlines()
        self.assertEqual(out, [
            "unchallengeable: #1 (Decided) Ship on Fridays",
            "audit: 1 of 3 decisions unchallengeable (no because, evidence, not checked, wrong if, or over)",
        ])
        out = self.ok("audit", "--all-buckets").stdout
        self.assertIn("unchallengeable: #4 (Open) Write the README", out)
        self.assertIn("audit: 2 of 4 items unchallengeable", out)
        self.assertTrue(self.shown(1)["challenge"]["unchallengeable"])
        self.assertFalse(self.shown(2)["challenge"]["unchallengeable"])

    def test_s79d_annotate_adds_the_rejected_alternative_and_leaves_other_lines_alone(self):
        self.ok("add", "Decided", "Use Markdown files")
        self.ok("add", "Open", "Write the README")
        before = self.state().splitlines(True)
        self.ok("annotate", "#1", "--over", "a hosted tracker, because it hides state",
                "--wrong-if", "the owner stops reading it")
        after = self.state().splitlines(True)
        day = self.shown(1)["date"]
        at = before.index("- #1 [%s] Use Markdown files\n" % day) + 1
        self.assertEqual(after, before[:at] + [
            "  - over: a hosted tracker, because it hides state (%s)\n" % day,
            "  - wrong if: the owner stops reading it (%s)\n" % day,
        ] + before[at:])
        self.assertFalse(self.shown(1)["challenge"]["unchallengeable"])

    def test_annotate_respects_parked_and_needs_a_field(self):
        self.ok("add", "Parked", "Launch party")
        result = self.cli("annotate", "#1", "--evidence", "x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("owner-approved", result.stderr)
        self.ok("annotate", "#1", "--evidence", "x", "--owner-approved")
        result = self.cli("annotate", "#1", "--owner-approved")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("needs at least one of", result.stderr)

    # --- 1.2 read dates ----------------------------------------------------

    def test_s85a_reads_leave_state_byte_identical_and_are_logged(self):
        self.ok("add", "Decided", "Use Markdown files", "--because", "one file")
        self.ok("add", "Open", "Write the README")
        before = read_bytes(os.path.join(self.dir, "STATE.md"))
        self.assertIsNone(self.shown(1)["last_read"])  # this read is logged after it prints
        env = {"STATECAT_READER": "agent-b"}
        for args in (("show",), ("show", "Open"), ("search", "README"), ("audit", "--all-buckets")):
            result = run_cli_env(self.dir, env, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(read_bytes(os.path.join(self.dir, "STATE.md")), before)
        commands = [entry["command"] for entry in self.reads()]
        self.assertEqual(commands, ["show --json", "show", "show", "search", "audit"])
        self.assertEqual(self.reads()[3]["ids"], [2])
        last = self.shown(2)["last_read"]
        self.assertEqual(last["reader"], "agent-b")
        self.assertEqual(last["version"], "2.0.0a1")

    def test_s85a_no_recorded_read_is_reported_not_called_never_read(self):
        self.ok("add", "Open", "One")
        self.ok("add", "Open", "Two")
        self.assertIn("Items with no recorded read: 2", self.ok("status").stdout)
        self.ok("search", "One")
        self.assertIn("Items with no recorded read: 1", self.ok("status").stdout)
        data = json.loads(self.ok("show", "--json").stdout)
        self.assertIn("leaves no record", data["reads_recorded"])

    def test_s85e_a_check_by_another_version_is_reported(self):
        self.ok("check")
        path = os.path.join(self.dir, ".statecat", "last-check.json")
        receipt = json.loads(read_text(path))
        receipt["version"] = "1.5.5"
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(receipt, handle)
        self.assertIn("Last check was by StateCat 1.5.5, not 2.0.0a1: run check again", self.ok("status").stdout)
        self.assertFalse(json.loads(self.ok("show", "--json").stdout)["last_check"]["same_version"])

    def test_unwritable_or_broken_read_log_never_fails_a_read(self):
        self.ok("add", "Open", "One")
        log = os.path.join(self.dir, ".statecat", "reads.log")
        with open(log, "w", encoding="utf-8") as handle:
            handle.write("not json\n{\"time\": 5}\n")
        self.assertIsNone(self.shown(1)["last_read"])
        os.remove(log)
        os.makedirs(log)  # a folder where the log should be: appending fails
        result = self.cli("show")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("One", result.stdout)

    # --- 1.3 expiry ----------------------------------------------------------

    def test_s79_unknown_is_never_expired_or_valid(self):
        self.ok("add", "Decided", "Use Markdown files", "--because", "one file")
        item = self.shown(1)
        self.assertEqual(item["validity"], {"state": "unknown", "date": None})
        self.assertEqual(item["provenance"], {"state": "unknown", "date": None})
        self.assertNotIn("expired:", self.ok("check").stdout)

    def test_s78d_expired_claim_and_past_evidence_deadline_are_reported(self):
        self.ok("add", "Decided", "Prices hold", "--because", "the vendor said so",
                "--valid-until", "2026-01-31", "--checkable-until", "2026-02-28")
        self.ok("add", "Decided", "Keep the CLI small", "--because", "x", "--valid-until", "2999-01-01")
        out = self.ok("check").stdout
        self.assertIn("expired: #1 in Decided was valid until 2026-01-31", out)
        self.assertIn("unverifiable: #1's evidence was checkable until 2026-02-28", out)
        self.assertNotIn("#2", out)
        self.assertEqual(self.shown(1)["validity"], {"state": "expired", "date": "2026-01-31"})
        self.assertEqual(self.shown(2)["validity"], {"state": "valid", "date": "2999-01-01"})
        status = self.ok("status").stdout
        self.assertIn("Expired claims: 1", status)
        self.assertIn("Unverifiable claims: 1", status)

    def test_validity_dates_are_for_decisions_only(self):
        result = self.cli("add", "Open", "Write the README", "--valid-until", "2027-01-01")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no due dates", result.stderr)
        self.ok("add", "Decided", "Use Markdown files")
        self.ok("annotate", "#1", "--valid-until", "2027-01-01")
        self.ok("annotate", "#1", "--valid-until", "2028-01-01")
        self.assertEqual(self.state().count("valid until:"), 1)
        self.assertEqual(self.shown(1)["validity"]["date"], "2028-01-01")

    def test_invalid_hand_written_dates_read_as_invalid_not_expired(self):
        self.ok("add", "Decided", "Use Markdown files")
        self.write_state(self.state().replace("Use Markdown files\n", "Use Markdown files\n  - valid until: someday\n"))
        self.assertEqual(self.shown(1)["validity"]["state"], "invalid")
        out = self.ok("check").stdout
        self.assertIn("invalid valid until date 'someday'", out)
        self.assertNotIn("expired:", out)

    # --- 1.4 confidence ------------------------------------------------------

    def test_s76i_confidence_needs_evidence(self):
        result = self.cli("add", "Decided", "Use Markdown files", "--confidence", "90")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("needs evidence", result.stderr)
        self.ok("add", "Decided", "Use Markdown files")
        result = self.cli("confidence", "#1", "90")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("records no evidence", result.stderr)
        self.ok("confidence", "#1", "90", "--because", "measured in October")
        self.assertIn("  - evidence: measured in October", self.state())
        self.assertEqual(self.shown(1)["confidence"]["value"], 90)
        for bad in ("101", "-5", "high", "80.5"):
            self.assertNotEqual(self.cli("confidence", "#1", bad).returncode, 0, bad)

    def test_s85h_raising_needs_new_evidence_lowering_does_not(self):
        self.ok("add", "Decided", "Use Markdown files", "--because", "one file", "--confidence", "60")
        result = self.cli("confidence", "#1", "80")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("from 60% to 80% needs --because", result.stderr)
        self.assertEqual(self.shown(1)["confidence"]["value"], 60)
        self.assertIn("lowered from 60%", self.ok("confidence", "#1", "40").stdout)
        self.assertIn("raised from 40%", self.ok("confidence", "#1", "75", "--because", "a second source").stdout)
        self.assertEqual(self.state().count("confidence:"), 1)
        self.assertEqual(self.shown(1)["confidence"]["value"], 75)

    def test_s76j_a_raise_by_hand_is_flagged_until_explained(self):
        self.ok("add", "Decided", "Use Markdown files", "--because", "one file", "--confidence", "60")
        self.ok("check")
        self.write_state(self.state().replace("confidence: 60%", "confidence: 95%"))
        warning = "#1's confidence rose from 60% to 95% with no recorded evidence"
        self.assertIn(warning, self.ok("check").stdout)
        self.assertIn(warning, self.ok("check").stdout)  # it repeats
        result = self.cli("confidence", "#1", "95")
        self.assertNotEqual(result.returncode, 0)  # still a raise from what StateCat saw set
        self.ok("confidence", "#1", "95", "--because", "re-measured")
        self.assertNotIn("rose from", self.ok("check").stdout)

    def test_s76b_restore_of_a_higher_confidence_is_flagged(self):
        self.ok("add", "Decided", "Use Markdown files", "--because", "one file", "--confidence", "80")
        self.ok("confidence", "#1", "30")
        self.ok("restore")
        self.assertEqual(self.shown(1)["confidence"]["value"], 80)
        self.assertIn("rose from 30% to 80%", self.ok("check").stdout)

    def test_s65j_an_undated_entry_carries_no_confidence(self):
        self.ok("add", "Decided", "Dated, because x")
        self.write_state(self.state().replace(
            "## Open\n", "## Open\n- #7 [2026-11-01*] Starred, because y\n  - confidence: 40%\n", 1))
        self.assertEqual(self.shown(7)["confidence"], {"state": "absent", "value": None})
        self.assertEqual(self.shown(1)["confidence"], {"state": "unknown", "value": None})
        self.assertIn("#7 has a confidence line but no reliable date", self.ok("check").stdout)
        result = self.cli("confidence", "#7", "50", "--because", "z")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no reliable date", result.stderr)

    def test_s85h_no_sequence_of_other_commands_raises_a_confidence(self):
        # Property test: compaction, moves, rewording, rechecks, fixes and
        # annotations never change a confidence; only `confidence` does.
        self.ok("add", "Decided", "A", "--because", "a", "--confidence", "70", "--since", "2026-01-01")
        self.ok("add", "Decided", "B", "--because", "b", "--confidence", "40")
        self.ok("add", "Open", "C", "--evidence", "c", "--confidence", "55")
        self.ok("add", "others", "D", "--because", "d", "--confidence", "65", "--review", "5d")
        commands = [
            ("compact", "--older-than", "30"), ("check",), ("check", "--fix"),
            ("move", "#3", "Waiting on human"), ("move", "#3", "Open"),
            ("update", "#3", "C, reworded"), ("recheck", "#4", "--review", "9d", "--because", "no reply"),
            ("annotate", "#2", "--wrong-if", "it breaks"), ("add", "Open", "E"),
            ("supersede", "#2", "B2", "--because", "b2"), ("archive", "#5"),
        ]
        rng = random.Random(1128)

        def confidences():
            values = {}
            for name in ("STATE.md", "STATE-ARCHIVE.md"):
                current = None
                for line in read_text(os.path.join(self.dir, name)).splitlines():
                    match = re.match(r"^- #(\d+) ", line)
                    if match:
                        current = int(match.group(1))
                    match = re.match(r"^\s+- confidence: (\d+)%", line)
                    if match and current is not None:
                        values[current] = int(match.group(1))
            return values

        before = confidences()
        for _step in range(20):
            self.cli(*rng.choice(commands))
            now = confidences()
            for item_id, value in now.items():
                self.assertLessEqual(value, before.get(item_id, value), (item_id, now, before))
            before.update(now)


if __name__ == "__main__":
    unittest.main()
