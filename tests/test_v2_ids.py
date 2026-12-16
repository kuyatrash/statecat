#!/usr/bin/env python3
"""StateCat v2: random item IDs that git branches can never clash on,
the merge=union rule for the state files, conflict-marker checks,
and init --migrate for v1 projects. Every test runs the real CLI in a
temp folder."""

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

from test_statecat import read_text, run_cli  # noqa: E402

RANDOM_ID = r"#sc-[0-9a-hjkmnp-tv-z]{4,12}"


class V2IdsTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="statecat-v2-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def ok(self, *args):
        result = run_cli(self.dir, *args)
        self.assertEqual(result.returncode, 0, (args, result.stdout, result.stderr))
        return result

    def state(self):
        return read_text(os.path.join(self.dir, "STATE.md"))

    def archive(self):
        return read_text(os.path.join(self.dir, "STATE-ARCHIVE.md"))

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.dir, "-c", "user.name=t", "-c", "user.email=t@t",
             "-c", "commit.gpgsign=false"] + list(args),
            capture_output=True, text=True)

    def test_new_projects_use_random_ids(self):
        self.ok("init", "Fresh", "--no-pointer")
        self.assertNotIn("Last ID used", self.state())
        self.assertIn("Item IDs are random", self.archive())
        first = re.search(RANDOM_ID, self.ok("add", "Open", "One").stdout).group(0)
        second = re.search(RANDOM_ID, self.ok("add", "Open", "Two").stdout).group(0)
        self.assertNotEqual(first, second)
        self.assertIn("- %s " % first, self.state())
        self.ok("move", first, "Decided")
        self.ok("supersede", first, "One, take two")
        self.assertIn(first, self.archive())
        self.assertIn("clean", self.ok("check").stdout)

    def test_ids_are_case_insensitive_and_hash_optional(self):
        self.ok("init", "Case", "--no-pointer")
        new_id = re.search(RANDOM_ID, self.ok("add", "Open", "One").stdout).group(0)
        self.ok("move", new_id[1:].upper(), "Decided")
        self.assertIn("found: %s in Decided" % new_id, self.ok("find", new_id[1:]).stdout)

    def test_init_writes_gitattributes_once(self):
        self.ok("init", "Attrs", "--no-pointer")
        attrs = read_text(os.path.join(self.dir, ".gitattributes"))
        self.assertIn("/STATE.md merge=union", attrs)
        self.assertIn("/STATE-ARCHIVE.md merge=union", attrs)
        self.ok("init", "--migrate")
        self.assertEqual(read_text(os.path.join(self.dir, ".gitattributes")).count("/STATE.md merge=union"), 1)

    def test_no_gitignore_skips_gitattributes(self):
        self.ok("init", "Bare", "--no-pointer", "--no-gitignore")
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".gitattributes")))

    def test_counter_ids_keeps_v1_numbering(self):
        self.ok("init", "--counter-ids", "Old school", "--no-pointer")
        self.assertIn("> Last ID used: #0", self.state())
        self.assertIn("added #1", self.ok("add", "Open", "One").stdout)
        self.assertIn("Last ID used: #1", self.state())

    @unittest.skipIf(shutil.which("git") is None, "git is not installed")
    def test_two_branches_adding_items_merge_cleanly(self):
        self.ok("init", "Branchy", "--no-pointer")
        self.assertEqual(self.git("init", "-q", "-b", "main").returncode, 0)
        self.ok("add", "Decided", "Base decision")
        self.git("add", "-f", "STATE.md", "STATE-ARCHIVE.md", ".gitattributes")
        self.assertEqual(self.git("commit", "-q", "-m", "base").returncode, 0)
        self.git("checkout", "-q", "-b", "side")
        self.ok("add", "Open", "From the side branch")
        self.git("commit", "-q", "-a", "-m", "side")
        self.git("checkout", "-q", "main")
        self.ok("add", "Open", "From main")
        self.git("commit", "-q", "-a", "-m", "main")
        merged = self.git("merge", "-q", "--no-edit", "side")
        self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
        text = self.state()
        self.assertIn("From the side branch", text)
        self.assertIn("From main", text)
        self.assertNotIn("<<<<<<<", text)
        self.assertIn("clean", self.ok("check").stdout)

    def test_check_reports_conflict_markers(self):
        self.ok("init", "Conflicted", "--no-pointer")
        self.ok("add", "Open", "One")
        path = os.path.join(self.dir, "STATE.md")
        text = self.state().replace("## Open\n", "## Open\n<<<<<<< HEAD\n- #sc-aaaa [2026-01-01] Mine\n"
                                    "=======\n- #sc-bbbb [2026-01-01] Theirs\n>>>>>>> side\n", 1)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        result = run_cli(self.dir, "check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("merge conflict marker", result.stdout + result.stderr)

    def test_check_reports_a_duplicate_random_id(self):
        self.ok("init", "Dupes", "--no-pointer")
        new_id = re.search(RANDOM_ID, self.ok("add", "Open", "One").stdout).group(0)
        path = os.path.join(self.dir, "STATE.md")
        text = self.state().replace("## Parked\n", "## Parked\n- %s [2026-01-01] Copy\n" % new_id, 1)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        result = run_cli(self.dir, "check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(new_id, result.stdout + result.stderr)

    def test_migrate_renames_counter_ids_and_keeps_old_ones_working(self):
        self.ok("init", "--counter-ids", "Legacy", "--no-pointer", "--no-gitignore")
        self.ok("add", "Decided", "Keep the old stall")
        self.ok("add", "Open", "Bake bread, see #1")
        self.ok("supersede", "1", "Move to the new stall")
        result = self.ok("init", "--migrate")
        self.assertIn("migrated", result.stdout)
        state, archive = self.state(), self.archive()
        self.assertNotIn("Last ID used", state)
        self.assertIsNone(re.search(r"^- #\d+ ", state + archive, re.M))
        mapping = dict(re.findall(r"^> ID map: #(\d+) -> (%s)$" % RANDOM_ID, archive, re.M))
        self.assertEqual(sorted(mapping), ["1", "2", "3"])
        # The "see #1" mention follows the rename.
        self.assertIn("see %s" % mapping["1"], state)
        self.assertIn("clean", self.ok("check").stdout)
        # Old numbers still work, and say what they became.
        moved = self.ok("move", "2", "Decided")
        self.assertIn("moved %s" % mapping["2"], moved.stdout)
        self.assertIn("renamed", moved.stderr)
        self.assertIn("found: %s" % mapping["1"], self.ok("find", "1").stdout)
        self.assertRegex(self.ok("add", "Open", "After").stdout, "added " + RANDOM_ID)
        self.assertIn("nothing to migrate", self.ok("init", "--migrate").stdout)

    def test_migrate_needs_a_project(self):
        result = run_cli(self.dir, "init", "--migrate")
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
