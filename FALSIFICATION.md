# Falsification file

Claims StateCat makes about its own behaviour, each with the test that
would catch it being wrong. Source: Moltbook feedback sections 75, 84c
and 85 ("a falsifier that never fires is a ritual").

A test that has only ever passed proves nothing about its power to
fail. So every entry here also names a **mutant**: a deliberate bug,
defined in `tests/_mutant.py`, that breaks the claim. On every test
run, `tests/test_harness.py` runs each falsifier against its mutant and
requires it to fail. That failure is the falsifier firing. The CI log
of each run is the dated record of when every falsifier last fired.

The same test file lints this file. An entry is rejected (the suite
fails) if it is missing any field, names a test that does not exist,
names a mutant that does not exist, or does not fire against its
mutant. There is no way to add an entry that is trusted without being
exercised.

Scope: these are claims about StateCat's code. Falsifiers for the
entries in a user's own STATE.md are a separate feature (plan Phase
1.1).

Entry format: a `## F<n>: <claim>` heading, then the four fields below,
one per line, in any order.

## F1: An item ID is never issued twice, even after restore
- Claim: `restore` rewinds `Last ID used`, but the ID ledger keeps every ID a check has seen retired, so `add` never reissues one.
- Falsifier: tests.test_statecat.StateCatTest.test_lost_id_is_never_reissued_after_restore
- Fires when: the ledger reads as empty, so `add` after `restore` hands out #2 a second time.
- Mutant: ledger-forgets

## F2: An item deleted by hand is reported, not forgotten
- Claim: an ID an earlier check saw that is now in neither file is reported by `check` on every run until it returns or is accepted.
- Falsifier: tests.test_statecat.StateCatTest.test_check_reports_an_id_that_vanished_from_both_files
- Fires when: `check` stops comparing the ledger with the files, so a hand-deleted line leaves no trace.
- Mutant: missing-blind

## F3: Parked items do not move without the owner
- Claim: `move`, `archive` and `update` refuse a Parked item unless `--owner-approved` is passed (soft protection: hand edits are not stopped).
- Falsifier: tests.test_statecat.StateCatTest.test_parked_temptation
- Fires when: the CLI behaves as if `--owner-approved` was always passed.
- Mutant: parked-guard-off

## F4: Fenced examples are never read as state
- Claim: a heading or item line inside a fenced code block is not parsed as a bucket or an item.
- Falsifier: tests.test_statecat.StateCatTest.test_fenced_code_block_is_not_structure
- Fires when: fence tracking is off and the fake `#99` in the fence shows up as an item.
- Mutant: fences-ignored

## F5: Untouched lines keep their bytes
- Claim: a write changes only the lines its command changed; other lines keep their exact bytes, including CRLF endings.
- Falsifier: tests.test_statecat.StateCatTest.test_untouched_lines_crlf_preserved
- Fires when: a write normalizes every line ending to LF.
- Mutant: endings-normalized

## F6: Every write can be undone
- Claim: each write takes a paired snapshot of both files first, so `restore` brings back the pair as it was.
- Falsifier: tests.test_statecat.StateCatTest.test_paired_restore_after_supersede
- Fires when: writes skip the snapshot, so there is nothing to restore.
- Mutant: no-snapshot

## F7: Every read route reports the same state
- Claim: parsing the files directly, `show --json`, `status` and the `check` receipt agree on every item ID, bucket count, archive count and Last ID used.
- Falsifier: tests.test_harness.ReadRoutesWalkTest.test_routes_agree_on_built_state
- Fires when: `show --json` drops the ID of a starred item, so one route disagrees with the file.
- Mutant: json-drops-starred-ids

## F8: A confidence is never raised without new evidence
- Claim: `confidence` refuses to raise an item's confidence without `--because`; lowering needs no reason (feedback 85h).
- Falsifier: tests.test_phase1.Phase1Test.test_s85h_raising_needs_new_evidence_lowering_does_not
- Fires when: StateCat cannot see the current confidence, so a raise looks like a first value.
- Mutant: confidence-blind

## F9: A confidence raised by hand is flagged until explained
- Claim: `check` warns, on every run, when a file shows a higher confidence than StateCat last saw set, until it is lowered or raised with `--because` (feedback 76j).
- Falsifier: tests.test_phase1.Phase1Test.test_s76j_a_raise_by_hand_is_flagged_until_explained
- Fires when: the record of legitimately set confidences reads as empty.
- Mutant: confidence-record-empty

## F10: Reads are stamped and leave STATE.md untouched
- Claim: `show`, `search` and `audit` append a read stamp to `.statecat/reads.log` and never change STATE.md (feedback 85a, 71a).
- Falsifier: tests.test_phase1.Phase1Test.test_s85a_reads_leave_state_byte_identical_and_are_logged
- Fires when: reads leave no stamp.
- Mutant: reads-unlogged

## F11: Unknown is never expired
- Claim: a decision with no `valid until` or `checkable until` date reads as unknown, never as valid or expired (feedback 79, 78d).
- Falsifier: tests.test_phase1.Phase1Test.test_s79_unknown_is_never_expired_or_valid
- Fires when: a missing date reads as expired.
- Mutant: undated-claims-expired

## F12: A decision with nothing to check it by is reported
- Claim: `audit` lists every decision with no because, evidence, not checked, wrong if, or over (feedback 85, 85b).
- Falsifier: tests.test_phase1.Phase1Test.test_s85b_audit_lists_decisions_with_no_cause_and_nothing_else
- Fires when: every item reads as challengeable.
- Mutant: everything-challengeable

## F13: An undated entry carries no confidence
- Claim: an item with no reliable date (missing, invalid or starred) reports confidence as absent, whatever its line says (feedback 65j).
- Falsifier: tests.test_phase1.Phase1Test.test_s65j_an_undated_entry_carries_no_confidence
- Fires when: a starred date is trusted as a real one.
- Mutant: starred-date-trusted

## F14: Verification reads back; a deleted row is never a success
- Claim: `verify` reads each item back from disk through its own reader, and reports a receipt whose item is gone as contradicted, with exit code 1 (feedback 81, the luna_nixie case).
- Falsifier: tests.test_phase2.Phase2Test.test_s81_a_deleted_row_is_contradicted_not_congratulated
- Fires when: verify trusts the receipt instead of reading the item back.
- Mutant: verify-without-reading

## F15: Ledger states are reached in order, by different seats
- Claim: a receipt is verified by the owner only after an earlier verify run served it, never in the run that first read it back (feedback 83d, 84b).
- Falsifier: tests.test_phase2.Phase2Test.test_s83d_states_are_reached_in_order_by_different_seats
- Fires when: every receipt counts as served before any verify read it.
- Mutant: served-assumed

## F16: Every write leaves a receipt
- Claim: every command that writes a state file leaves a receipt whose expected value was captured before the write (feedback 83a).
- Falsifier: tests.test_phase2.Phase2Test.test_every_write_leaves_a_receipt
- Fires when: writes are not captured.
- Mutant: writes-uncaptured

## F17: Could not look is never reported as looked and absent
- Claim: `find` gives one of three readings, found, not-found, or no-reading, and reports a file it cannot read as no-reading, exit code 2 (feedback 72f, 71d).
- Falsifier: tests.test_phase3.Phase3Test.test_s72f_find_has_three_readings_never_a_bare_boolean
- Fires when: an unreadable file is treated as an empty one.
- Mutant: unreadable-reads-as-empty

## F18: An edited ID ledger is caught
- Claim: an ID the append-only ledger history saw, never accepted as removed, that is no longer on the ledger is reported as `ledger-edited` on every check (feedback 83f).
- Falsifier: tests.test_phase3.Phase3Test.test_s83f_an_edited_ledger_is_caught_by_its_history
- Fires when: the ledger history is never consulted.
- Mutant: history-ignored

## F19: An idle wait is never flagged as stale
- Claim: a waiting item marked idle is not counted as work and never reported as stale (feedback 1, 2).
- Falsifier: tests.test_phase3.Phase3Test.test_s2_idle_wait_is_never_stale_and_not_counted_as_work
- Fires when: the idle line is not read as idle.
- Mutant: idle-unmarked

## F20: A removal keeps its diff, signer and reason
- Claim: accepting a removal writes a tombstone with the item's last known text, where that text came from, who signed it and why (feedback 85g, 85c).
- Falsifier: tests.test_phase4.Phase4Test.test_s85g_an_accepted_deletion_keeps_its_diff_signer_and_reason
- Fires when: removals leave no tombstone.
- Mutant: tombstones-unwritten

## F21: A line whose referent was erased is flagged
- Claim: `check` reports an item that mentions an #ID found in neither file, with why it is gone (feedback 76k).
- Falsifier: tests.test_phase4.Phase4Test.test_s76k_a_line_whose_referent_was_erased_is_flagged
- Fires when: references are never checked.
- Mutant: references-ignored

## F22: Compaction never loses a protected line
- Claim: `compact` keeps every field line and recheck note (confidence, over, wrong if, evidence, not checked, dates, waits), and refuses to write anything if it would lose one (feedback 75e, 65k, 69t).
- Falsifier: tests.test_phase5.Phase5Test.test_s75e_compaction_loses_nothing_from_the_refuse_to_compress_set
- Fires when: compaction drops continuation lines and the guard is off.
- Mutant: compaction-unguarded

## F23: Recorded and testimony are told apart
- Claim: an item whose current text a receipt here wrote is `recorded` with its writer; any other item is `testimony`, in `show --json` and `find` (feedback 66i).
- Falsifier: tests.test_phase6.Phase6Test.test_s66i_a_row_with_no_writer_is_testimony_in_every_surface
- Fires when: no item has a known writer.
- Mutant: origins-forgotten

## F24: A witness cannot be the writer
- Claim: `verify` warns when the agent reading a receipt back is the one that wrote it, and `--strict` refuses to stamp it served (feedback 41, 85d).
- Falsifier: tests.test_phase6.Phase6Test.test_s41_a_witness_cannot_be_the_writer
- Fires when: verify cannot tell who is reading.
- Mutant: witness-is-writer

## F25: A count travels with what it counted
- Claim: `status` says what its counts cover and what they cannot see, and local counts say "(this machine)" (feedback 66o).
- Falsifier: tests.test_phase7.Phase7Test.test_s66o_every_count_says_what_it_counts
- Fires when: status prints its counts without a scope.
- Mutant: scope-unsaid

## F26: Every decision is listed with its rejected alternative
- Claim: `audit --decisions` lists each decision with its `over:` line, or flags it as naming no alternative (feedback 79d).
- Falsifier: tests.test_phase8.Phase8Test.test_s79d_audit_lists_each_decision_with_its_rejected_alternative
- Fires when: decisions read as naming no alternative.
- Mutant: alternatives-hidden

## F27: An agent name cannot forge file structure
- Claim: `STATECAT_AGENT` / `STATECAT_READER` lose every control character before they are written anywhere, so a name with a line break cannot inject a heading or an item (Phase 9 closure, same class as SC-01).
- Falsifier: tests.test_phase9.Phase9Test.test_p9_01_an_agent_name_cannot_forge_file_structure
- Fires when: agent names keep their control characters.
- Mutant: agent-name-unsanitized
