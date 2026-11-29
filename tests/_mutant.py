#!/usr/bin/env python3
"""Run the StateCat CLI with one deliberate bug (a "mutant") applied.

Used only by the falsification tests in tests/test_harness.py. Each
entry in FALSIFICATION.md names a test and a mutant from MUTANTS
below. The harness runs that test with STATECAT_MUTANT set, which
makes run_cli in tests/test_statecat.py launch this file instead of
statecat.py. The test must fail: that is the falsifier firing. A
falsifier that cannot fire against a known bug is a ritual, not a
check (feedback section 85).

Usage: python3 tests/_mutant.py MUTANT [statecat arguments...]

Nothing here is imported by statecat.py or shipped to users.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import statecat  # noqa: E402  (path set above)


def _none(sc):
    """No bug. Proves the launcher itself does not break tests."""


def _ledger_forgets(sc):
    """The ID ledger reads as empty, so a lost ID can be reissued."""
    sc.ledger_ids = lambda directory: set()


def _missing_blind(sc):
    """check never reports an ID that vanished from both files."""
    sc.missing_ids = lambda directory, state, archive: []


def _parked_guard_off(sc):
    """Every command behaves as if --owner-approved was passed."""
    original = sc.build_parser

    def build_parser():
        parser = original()
        parse_args = parser.parse_args

        def patched(*args, **kwargs):
            namespace = parse_args(*args, **kwargs)
            if hasattr(namespace, "owner_approved"):
                namespace.owner_approved = True
            return namespace

        parser.parse_args = patched
        return parser

    sc.build_parser = build_parser


def _fences_ignored(sc):
    """Fenced code blocks are parsed as real headings and items."""
    sc.FenceTracker.step = lambda self, content: False


def _endings_normalized(sc):
    """Every write rewrites line endings to LF, touched or not."""
    original = sc.atomic_write

    def atomic_write(path, lines):
        return original(path, [(content, "\n" if ending else ending) for content, ending in lines])

    sc.atomic_write = atomic_write


def _no_snapshot(sc):
    """Writes skip the paired snapshot they promise to take first."""
    sc.take_snapshot = lambda directory, kind: "skipped"


def _json_drops_starred_ids(sc):
    """show --json reports a starred item with no ID."""
    original = sc.item_to_dict

    def item_to_dict(item, parsed=None):
        data = original(item, parsed)
        if data.get("starred"):
            data["id"] = None
        return data

    sc.item_to_dict = item_to_dict


MUTANTS = {
    "none": _none,
    "ledger-forgets": _ledger_forgets,
    "missing-blind": _missing_blind,
    "parked-guard-off": _parked_guard_off,
    "fences-ignored": _fences_ignored,
    "endings-normalized": _endings_normalized,
    "no-snapshot": _no_snapshot,
    "json-drops-starred-ids": _json_drops_starred_ids,
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in MUTANTS:
        sys.stderr.write("usage: _mutant.py MUTANT [args...]; known: %s\n" % ", ".join(sorted(MUTANTS)))
        return 2
    MUTANTS[sys.argv[1]](statecat)
    return statecat.main(sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
