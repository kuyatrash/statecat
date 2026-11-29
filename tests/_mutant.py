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


def _confidence_blind(sc):
    """StateCat cannot see an item's current or recorded confidence, so
    every new value looks like a first one."""
    sc.confidence_of = lambda parsed, item: {"state": "unknown", "value": None, "note": None, "lines": 0}
    sc.load_confidence_record = lambda directory: {}


def _confidence_record_empty(sc):
    """The record of legitimately set confidences reads as empty."""
    sc.load_confidence_record = lambda directory: {}


def _reads_unlogged(sc):
    """Reads leave no stamp."""
    sc.record_read = lambda directory, command, ids: None


def _undated_claims_expired(sc):
    """A claim with no expiry date reads as expired, not unknown."""
    original = sc._dated_field

    def dated_field(entries, past, current, today):
        if not entries:
            return {"state": past, "date": None}
        return original(entries, past, current, today)

    sc._dated_field = dated_field


def _everything_challengeable(sc):
    """Every item reads as saying how it could be proved wrong."""
    original = sc.challenge_of

    def challenge_of(parsed, item):
        data = original(parsed, item)
        data["unchallengeable"] = False
        return data

    sc.challenge_of = challenge_of


def _starred_date_trusted(sc):
    """A starred (assigned, age unknown) date is trusted as real."""
    sc.reliable_date = lambda item: item.item_date is not None and not item.date_invalid


class _MatchesAnything(object):
    def __eq__(self, other):
        return True

    def __ne__(self, other):
        return False


def _verify_without_reading(sc):
    """verify trusts the receipt instead of reading the item back."""
    sc.read_back = lambda data_by_file, item_id: _MatchesAnything()


def _served_assumed(sc):
    """Every receipt counts as served before any verify read it."""
    original = sc.ledger_for

    def ledger_for(stamps):
        ledger = original(stamps)
        for entry in sc.read_jsonl(sc.find_project_root() or ".", sc.RECEIPTS):
            if isinstance(entry.get("receipt"), int):
                ledger.setdefault(entry["receipt"], {}).setdefault("served", {"state": "served"})
        return ledger

    sc.ledger_for = ledger_for


def _writes_uncaptured(sc):
    """Writes are not captured, so they leave no receipt."""
    sc.capture_write = lambda filename, data: None


def _unreadable_reads_as_empty(sc):
    """A file that cannot be read is treated as an empty one."""
    original = sc.read_state_bytes

    def read_state_bytes(directory):
        return {name: (data if data is not None else b"") for name, data in original(directory).items()}

    sc.read_state_bytes = read_state_bytes


def _history_ignored(sc):
    """The ledger history is never consulted."""
    sc.ledger_history = lambda directory: (None, None)


def _idle_unmarked(sc):
    """--idle writes a line that the parser does not read as idle."""
    sc.IDLE_LINE = "  - note: idle"


def _tombstones_unwritten(sc):
    """Removals leave no tombstone."""
    sc.write_tombstone = lambda *args, **kwargs: None


def _references_ignored(sc):
    """References to an erased item are never checked."""
    sc.dangling_references = lambda directory, state, archive: []


def _lossy_blocks(sc):
    """Compaction moves only an item's first line, dropping the rest."""
    original = sc.item_block_lines
    sc.item_block_lines = lambda state, item: original(state, item)[:1]


def _compaction_unguarded(sc):
    """A lossy compaction with the refuse-to-compress guard off."""
    _lossy_blocks(sc)
    sc.protected_lines = lambda parsed: set()


def _origins_forgotten(sc):
    """No item has a known writer, so nothing is ever recorded."""
    sc.item_origins = lambda directory: {}


def _witness_is_writer(sc):
    """verify cannot tell who is reading."""
    sc.agent_id = lambda: "unknown"


def _scope_unsaid(sc):
    """status prints its counts without saying what they count."""
    sc.COUNT_SCOPE = ""


def _alternatives_hidden(sc):
    """Every decision reads as naming no alternative."""
    original = sc.challenge_of

    def challenge_of(parsed, item):
        data = original(parsed, item)
        data["over"] = []
        return data

    sc.challenge_of = challenge_of


def _agent_name_unsanitized(sc):
    """Agent names keep their control characters."""
    sc.clean_agent_name = lambda value: value.strip()[:100]


MUTANTS = {
    "none": _none,
    "ledger-forgets": _ledger_forgets,
    "missing-blind": _missing_blind,
    "parked-guard-off": _parked_guard_off,
    "fences-ignored": _fences_ignored,
    "endings-normalized": _endings_normalized,
    "no-snapshot": _no_snapshot,
    "json-drops-starred-ids": _json_drops_starred_ids,
    "confidence-blind": _confidence_blind,
    "confidence-record-empty": _confidence_record_empty,
    "reads-unlogged": _reads_unlogged,
    "undated-claims-expired": _undated_claims_expired,
    "everything-challengeable": _everything_challengeable,
    "starred-date-trusted": _starred_date_trusted,
    "verify-without-reading": _verify_without_reading,
    "served-assumed": _served_assumed,
    "writes-uncaptured": _writes_uncaptured,
    "unreadable-reads-as-empty": _unreadable_reads_as_empty,
    "history-ignored": _history_ignored,
    "idle-unmarked": _idle_unmarked,
    "tombstones-unwritten": _tombstones_unwritten,
    "references-ignored": _references_ignored,
    "lossy-blocks": _lossy_blocks,
    "compaction-unguarded": _compaction_unguarded,
    "origins-forgotten": _origins_forgotten,
    "witness-is-writer": _witness_is_writer,
    "scope-unsaid": _scope_unsaid,
    "alternatives-hidden": _alternatives_hidden,
    "agent-name-unsanitized": _agent_name_unsanitized,
}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in MUTANTS:
        sys.stderr.write("usage: _mutant.py MUTANT [args...]; known: %s\n" % ", ".join(sorted(MUTANTS)))
        return 2
    MUTANTS[sys.argv[1]](statecat)
    return statecat.main(sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
