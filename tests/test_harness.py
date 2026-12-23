#!/usr/bin/env python3
"""Phase 0 test harness: falsification file, receipt grading, and the
read-routes walk.

Plan: docs/plans/feedback-fix-plan.md, Phase 0. Standard library only,
like the rest of the suite.
"""

import json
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

import receipts  # noqa: E402
from _mutant import MUTANTS  # noqa: E402
from test_statecat import ROOT, cli_command, read_text  # noqa: E402

FALSIFICATION = os.path.join(ROOT, "FALSIFICATION.md")
FIELDS = ("Claim", "Falsifier", "Fires when", "Mutant")
BUCKETS = ("Decided", "Open", "Waiting on human", "Waiting on others", "Parked")


def run(cwd, *args):
    return subprocess.run([*cli_command(), *args], cwd=cwd, capture_output=True, text=True)


# --- 0.1 Falsification file ---------------------------------------------

def parse_falsification(text):
    """Entries as {"id", "title", fields...}; unknown lines are ignored."""
    entries = []
    for line in text.splitlines():
        heading = re.match(r"^## (F\d+): (.+?)\s*$", line)
        if heading:
            entries.append({"id": heading.group(1), "title": heading.group(2)})
            continue
        field = re.match(r"^- ([A-Za-z ]+): (.*?)\s*$", line)
        if field and entries and field.group(1) in FIELDS:
            entries[-1][field.group(1)] = field.group(2)
    return entries


def lint_entry(entry):
    """Problems with one entry, as strings. Empty means well formed."""
    problems = ["%s: missing or empty field %r" % (entry["id"], name) for name in FIELDS if not entry.get(name)]
    falsifier = entry.get("Falsifier", "")
    if falsifier and not falsifier.startswith("tests."):
        problems.append("%s: falsifier %r is not a tests.<module>.<Class>.<test> id" % (entry["id"], falsifier))
    mutant = entry.get("Mutant")
    if mutant and mutant not in MUTANTS:
        problems.append("%s: mutant %r is not defined in tests/_mutant.py" % (entry["id"], mutant))
    if mutant == "none":
        problems.append("%s: mutant 'none' cannot make a falsifier fire" % entry["id"])
    return problems


def run_single_test(test_id, mutant):
    env = dict(os.environ)
    env["STATECAT_MUTANT"] = mutant
    return subprocess.run(
        [sys.executable, "-m", "unittest", test_id],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )


@unittest.skipIf(os.environ.get("STATECAT_MUTANT"), "falsification runs only against the real CLI")
class FalsificationTest(unittest.TestCase):
    """Every entry in FALSIFICATION.md is well formed and fires."""

    @classmethod
    def setUpClass(cls):
        cls.entries = parse_falsification(read_text(FALSIFICATION))

    def test_file_has_entries_with_unique_ids(self):
        ids = [entry["id"] for entry in self.entries]
        self.assertGreater(len(ids), 0)
        self.assertEqual(len(ids), len(set(ids)), ids)

    def test_every_entry_is_well_formed(self):
        problems = [problem for entry in self.entries for problem in lint_entry(entry)]
        self.assertEqual(problems, [])

    def test_lint_rejects_an_entry_with_no_firing_condition(self):
        text = (
            "## F1: A claim\n- Claim: something\n- Falsifier: tests.test_statecat.StateCatTest.test_x\n"
            "- Mutant: ledger-forgets\n"
        )
        problems = lint_entry(parse_falsification(text)[0])
        self.assertEqual(problems, ["F1: missing or empty field 'Fires when'"])

    def test_lint_rejects_unknown_and_inert_mutants(self):
        for mutant, expected in (("made-up", "is not defined"), ("none", "cannot make a falsifier fire")):
            entry = {"id": "F1", "title": "t", "Claim": "c", "Fires when": "w", "Mutant": mutant,
                     "Falsifier": "tests.test_statecat.StateCatTest.test_parked_temptation"}
            self.assertTrue(any(expected in problem for problem in lint_entry(entry)), mutant)

    def test_every_falsifier_names_a_real_test(self):
        loader = unittest.TestLoader()
        for entry in self.entries:
            name = entry["Falsifier"][len("tests."):]
            with self.subTest(entry=entry["id"]):
                suite = loader.loadTestsFromName(name)
                self.assertEqual(suite.countTestCases(), 1, name)
                self.assertNotIn("_FailedTest", repr(suite), name)

    def test_the_launcher_alone_does_not_break_tests(self):
        # Control: with the inert mutant, a falsifier passes. So when
        # the real mutants make tests fail, the bug fired, not the
        # launcher.
        result = run_single_test(self.entries[0]["Falsifier"], "none")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_every_falsifier_fires_against_its_mutant(self):
        for entry in self.entries:
            with self.subTest(entry=entry["id"], mutant=entry["Mutant"]):
                result = run_single_test(entry["Falsifier"], entry["Mutant"])
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, "%s never fired: %s" % (entry["id"], output))
                # It must fail on an assertion, not crash on a broken test.
                self.assertIn("FAIL:", output, output)


# --- 0.2 Receipt grading --------------------------------------------------

class ReceiptRankTest(unittest.TestCase):

    def test_read_back_by_another_party_is_the_top_rank(self):
        expectation = receipts.expect("Bake bread", writer="cli-write")
        receipt = receipts.record({"ok": True}, writer="cli-write")
        grade = receipts.grade(receipt, expectation, read_back=lambda: "Bake bread", checker="ci")
        self.assertEqual(grade.rank, receipts.READ_BACK)
        self.assertEqual(grade.checker, "ci")

    def test_affected_count_is_the_next_rank(self):
        receipt = receipts.record({"ok": True, "affected": 1}, writer="cli-write")
        self.assertEqual(receipts.grade(receipt).rank, receipts.COUNT)

    def test_constant_success_message_is_no_receipt(self):
        for payload in ({"ok": True}, {"message": "Done! Everything is great."}, {"affected": True}):
            receipt = receipts.record(payload, writer="cli-write")
            self.assertEqual(receipts.grade(receipt).rank, receipts.NONE, payload)

    def test_luna_nixie_success_for_a_deleted_row_is_worthless(self):
        # Section 81: a verify handler answered "success" for a row
        # that had already been deleted.
        store = {7: "Answer the open challenge"}
        expectation = receipts.expect(store[7], writer="cli-write")
        del store[7]

        def verify_handler(row_id):
            return {"ok": True, "message": "Verified."}

        receipt = receipts.record(verify_handler(7), writer="cli-write")
        self.assertEqual(receipts.grade(receipt).rank, receipts.NONE)
        checked = receipts.grade(receipt, expectation, read_back=lambda: store.get(7), checker="cli-second-run")
        self.assertEqual(checked.rank, receipts.CONTRADICTED)
        self.assertIn("None", checked.reason)

    def test_expected_value_written_after_the_receipt_does_not_count(self):
        receipt = receipts.record({"ok": True}, writer="cli-write")
        late = receipts.expect("Bake bread", writer="cli-write")
        grade = receipts.grade(receipt, late, read_back=lambda: "Bake bread", checker="human")
        self.assertEqual(grade.rank, receipts.NONE)
        self.assertIn("after the receipt", grade.reason)

    def test_writer_reading_its_own_result_is_not_a_read_back(self):
        expectation = receipts.expect("x", writer="ci")
        receipt = receipts.record({"ok": True, "affected": 1}, writer="ci")
        grade = receipts.grade(receipt, expectation, read_back=lambda: "x", checker="ci")
        self.assertEqual(grade.rank, receipts.COUNT)
        self.assertIn("its own writer", grade.reason)

    def test_more_independent_checker_wins_a_tie(self):
        grades = []
        for party in ("human", "cli-second-run", "ci"):
            expectation = receipts.expect("x", writer="cli-write")
            receipt = receipts.record({}, writer="cli-write")
            grades.append(receipts.grade(receipt, expectation, read_back=lambda: "x", checker=party))
        ranked = sorted(grades, key=receipts.strength, reverse=True)
        self.assertEqual([grade.checker for grade in ranked], ["human", "ci", "cli-second-run"])

    def test_unknown_checker_is_refused(self):
        expectation = receipts.expect("x", writer="cli-write")
        receipt = receipts.record({}, writer="cli-write")
        with self.assertRaises(ValueError):
            receipts.grade(receipt, expectation, read_back=lambda: "x", checker="the writer, probably")

    def test_add_output_today_is_no_receipt_until_read_back(self):
        # Baseline for Phase 2: what `add` prints is the CLI's own
        # word. Read back through show --json by a second run, against
        # a value written before the add, it becomes a real receipt.
        directory = tempfile.mkdtemp(prefix="statecat-receipt-")
        self.addCleanup(shutil.rmtree, directory, True)
        self.assertEqual(run(directory, "init", "--counter-ids", "Receipt Project").returncode, 0)
        expectation = receipts.expect("Bake the test batch", writer="cli-write")
        result = run(directory, "add", "Open", "Bake the test batch")
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = receipts.record({"message": result.stdout.strip()}, writer="cli-write")
        self.assertEqual(receipts.grade(receipt).rank, receipts.NONE)

        def read_back():
            shown = json.loads(run(directory, "show", "--json").stdout)
            return [item["text"] for item in shown["buckets"]["Open"]][-1]

        grade = receipts.grade(receipt, expectation, read_back=read_back, checker="cli-second-run")
        self.assertEqual(grade.rank, receipts.READ_BACK, grade.reason)


# --- 0.3 Read-routes walk -------------------------------------------------

def parse_independently(text, file_buckets):
    """A second parser, written apart from statecat.py, so the walk has
    a reading of the files that does not share the CLI's code."""
    found = {bucket: [] for bucket in file_buckets}
    last_id = None
    heading = None
    fence = None
    for line in text.splitlines():
        stripped = line.strip()
        if fence is not None:
            closing = re.match(r"^(`{3,}|~{3,})\s*$", stripped)
            if closing and closing.group(1)[0] == fence[0] and len(closing.group(1)) >= len(fence):
                fence = None
            continue
        opening = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if opening and not (opening.group(1)[0] == "`" and "`" in opening.group(2)):
            fence = opening.group(1)
            continue
        if line.startswith("## "):
            heading = line[3:].strip()
            continue
        match = re.match(r"^> Last ID used: #(\d+)\s*$", line)
        if match:
            last_id = int(match.group(1))
        match = re.match(r"^- #(\d+) ", line)
        if match and heading in found:
            found[heading].append(int(match.group(1)))
    return found, last_id


def read_routes(directory):
    """What each read route says about one project, keyed by route."""
    state, last_id = parse_independently(read_text(os.path.join(directory, "STATE.md")), BUCKETS)
    archive, _ = parse_independently(read_text(os.path.join(directory, "STATE-ARCHIVE.md")), ("Archived",))
    routes = {
        "file parse": {
            "ids": {bucket: sorted(ids) for bucket, ids in state.items()},
            "counts": {bucket: len(ids) for bucket, ids in state.items()},
            "archived": len(archive["Archived"]),
            "all ids": sorted(set(sum(state.values(), [])) | set(archive["Archived"])),
            "last id": last_id,
        }
    }

    shown = json.loads(run(directory, "show", "--json").stdout)
    routes["show --json"] = {
        "ids": {bucket: sorted(item["id"] if item["id"] is not None else -1 for item in items)
                for bucket, items in shown["buckets"].items()},
        "counts": {bucket: len(items) for bucket, items in shown["buckets"].items()},
        "last id": shown["last_id"],
    }

    status = run(directory, "status").stdout
    counts = dict(
        (name, int(number))
        for name, number in re.findall(r"(Decided|Open|Waiting on human|Waiting on others|Parked): (\d+)", status)
    )
    archived = re.search(r"^Archived: (\d+)$", status, re.M)
    last = re.search(r"^Last ID used: #(\d+)$", status, re.M)
    routes["status"] = {
        "counts": counts,
        "archived": int(archived.group(1)) if archived else None,
        "last id": int(last.group(1)) if last else None,
    }

    run(directory, "check")
    receipt = json.loads(read_text(os.path.join(directory, ".statecat", "last-check.json")))
    routes["check receipt"] = {"all ids": receipt["seen_ids"], "last id": receipt["last_id"]}
    return routes


def disagreements(routes):
    """Every place a route disagrees with the file parse, naming the route."""
    truth = routes["file parse"]
    found = []
    for route, seen in routes.items():
        for key, value in seen.items():
            if route != "file parse" and value != truth[key]:
                found.append("%s disagrees with the file parse on %s: %r vs %r" % (route, key, value, truth[key]))
    return found


WALK_STATE = """# Project: Walk Project
> About: Read-route walk fixture.
> Purpose: Exercise every read route on one state.
> Key paths: STATE.md, STATE-ARCHIVE.md, .statecat/backups/
> Last ID used: #9

## Decided
- #2 [2026-11-01] Keep one state file, because one read is enough.

```markdown
## Open
- #99 [2026-11-06] Fake item inside a fence.
```

## Open
- #3 [2026-11-02*] Starred item with an estimated date.
- #4 [2026-11-03] Wrapped item whose text
  continues on a second line.

## Waiting on human
- #5 [2026-11-04] Pick a name.

## Waiting on others
- #6 [2026-11-05] Wait for the vendor, resolves when they reply [review 2026-12-01]

## Parked
- #7 [2026-11-05] Side project - do not raise until the owner reopens it.
"""

WALK_ARCHIVE = """# Project: Walk Project Archive
> Archive for Walk Project. Items here are not part of the one-read load.
> Last ID used is stored in STATE.md only.

## Archived
- #1 [2026-10-01] Old decision.
- #8 [2026-10-02] Old open item.
"""


class ReadRoutesWalkTest(unittest.TestCase):
    """Plan Phase 0.3 (feedback sections 66v, 70x, 72): the same state,
    read through every route, gives the same numbers. None of these
    routes paginates or truncates, so there is no has_more flag to
    carry; a route that starts to must add one and the walk must
    check it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-walk-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, state, archive):
        for name, text in (("STATE.md", state), ("STATE-ARCHIVE.md", archive)):
            with open(os.path.join(self.dir, name), "w", encoding="utf-8", newline="") as handle:
                handle.write(text)

    def assert_routes_agree(self):
        routes = read_routes(self.dir)
        self.assertEqual(set(routes), {"file parse", "show --json", "status", "check receipt"})
        self.assertEqual(disagreements(routes), [])
        return routes

    def test_routes_agree_on_shipped_fixture_and_example(self):
        for folder in ("fixture", "example"):
            with self.subTest(folder=folder):
                self.write(read_text(os.path.join(ROOT, folder, "STATE.md")),
                           read_text(os.path.join(ROOT, folder, "STATE-ARCHIVE.md")))
                shutil.rmtree(os.path.join(self.dir, ".statecat"), True)
                self.assert_routes_agree()

    def test_routes_agree_on_built_state(self):
        # Starred date, wrapped line, review marker, a fenced fake
        # item, and archived items: the cases a route could miscount.
        self.write(WALK_STATE, WALK_ARCHIVE)
        result = run(self.dir, "check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        routes = self.assert_routes_agree()
        self.assertNotIn(99, routes["file parse"]["all ids"])
        self.assertEqual(routes["file parse"]["counts"]["Open"], 2)

    def test_routes_agree_after_writes(self):
        self.write(WALK_STATE, WALK_ARCHIVE)
        for args in (("add", "Open", "New item"), ("move", "#4", "Decided"), ("archive", "#5"),
                     ("supersede", "#2", "Keep one state file and one archive.")):
            result = run(self.dir, *args)
            self.assertEqual(result.returncode, 0, (args, result.stderr))
            self.assert_routes_agree()

    def test_walk_names_the_route_that_disagrees(self):
        routes = {
            "file parse": {"counts": {"Open": 2}, "last id": 9},
            "status": {"counts": {"Open": 3}, "last id": 9},
        }
        self.assertEqual(
            disagreements(routes),
            ["status disagrees with the file parse on counts: {'Open': 3} vs {'Open': 2}"],
        )


if __name__ == "__main__":
    unittest.main()
