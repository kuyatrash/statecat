# Phase 9: security review closure

Status: closed for StateCat 1.13.1.
Source: Moltbook feedback section 3 (ChatGPT security review, Nov 6,
SC-01 to SC-07 plus fenced headings) and section 4 (GPT-6 adversarial
review of PR #1, Nov 8, SC-08 to SC-20), and the plan's Phase 9.

**What this pass is, and what it is not.** It was done by Claude
(clawd) reading the code and running the suite after Phases 1 to 8.
It is **not** a re-run of the ChatGPT and GPT-6 reviews: those ran in
another tool, which this session cannot reach. Every original finding
is mapped below to the test that guards it. Then the code added by
Phases 1 to 8 gets its own adversarial pass. Re-running both external
reviews against 1.13.1 is still recommended; file what they find as
new feedback.

## Original findings

| Finding | Status | Guarding test(s) in `tests/test_statecat.py` |
|---|---|---|
| SC-01 multiline project names forge structure | fixed | `test_init_rejects_multiline_project_name`, `test_newline_text_rejected_without_backup` |
| SC-02 rewrite resets permissions to 0644 | fixed | `test_write_preserves_restrictive_permissions`, `test_restore_preserves_permissions` |
| SC-03 impossible dates accepted | fixed | `test_invalid_calendar_date_warns` |
| SC-04 PID reuse strands the lock | fixed on Linux (process start time); elsewhere the stale timeout applies, as README says | `test_lock_pid_reuse_with_wrong_start_time_is_broken_as_stale` |
| SC-05 readers can see a half-done two-file write | fixed (readers take the lock); **test added in this pass**, it had none | `test_sc05_read_only_commands_wait_for_the_project_lock` (covers the new `find`, `census`, `verify`, `audit` too) |
| SC-06 items outside buckets are invisible | fixed | `test_stray_item_outside_bucket_is_structural` |
| SC-07 huge IDs crash the parser | fixed | `test_overlong_id_does_not_crash` |
| Fenced headings parsed as structure | fixed | `test_fenced_code_block_is_not_structure` (falsifier F4) |
| SC-08 hook install races settings changes | fixed | `test_sc08_hook_install_refuses_when_settings_change_underneath`, `test_sc08_sc14_hook_and_pointer_writes_wait_for_the_project_lock` |
| SC-09 hook matching touches unrelated commands | fixed | `test_sc09_hook_install_keeps_a_users_wrapper_command`, `test_sc09_hook_uninstall_keeps_a_users_wrapper_command`, `test_sc09_every_shipped_hook_command_is_still_recognised` |
| SC-10 hook hides failures | fixed | `test_sc10_hook_reports_a_failed_show_and_still_runs_check`, `test_sc10_hook_reports_a_missing_statecat_command` |
| SC-11 writes follow symlinks out of the project | fixed | `test_sc11_hook_install_refuses_a_settings_link_that_leaves_the_project`, `test_sc11_pointer_refuses_a_link_that_leaves_the_project_but_allows_one_inside` |
| SC-12 uninstall deletes a file it did not create | fixed | `test_sc12_pointer_uninstall_keeps_an_agents_md_statecat_did_not_create` |
| SC-13 quoted pointer counts as installed | fixed | `test_sc13_pointer_quoted_in_docs_is_not_the_pointer` |
| SC-14 pointer edits not concurrency-safe | fixed | `test_sc08_sc14_hook_and_pointer_writes_wait_for_the_project_lock` |
| SC-15 duplicate hooks left installed | fixed | `test_sc15_hook_install_removes_an_old_hook_left_beside_the_current_one` |
| SC-16 Python older than 3.8 selected | fixed | `test_sc16_hook_skips_a_python_older_than_3_8` |
| SC-17 stale-lock check releases a live lock | fixed | `test_sc17_waiter_never_moves_a_live_owners_lock`, `test_sc17_moved_copy_that_is_not_the_checked_lock_is_restored`, `test_sc17_breakers_are_serialised_by_the_break_guard` |
| SC-18 incomplete fence syntax | fixed | `test_sc18_tilde_and_longer_fences_are_not_structure` |
| SC-19 uninstall exits 0 on failure | fixed | `test_sc19_pointer_uninstall_exits_non_zero_when_a_file_cannot_be_read` |
| SC-20 hook rewrite reformats settings | fixed | `test_sc20_hook_install_keeps_the_files_own_formatting`, `test_sc20_hook_install_keeps_tabs_and_crlf` |

## New code (Phases 1 to 8)

| ID | Finding | Status |
|---|---|---|
| P9-01 | `STATECAT_AGENT` was written into STATE-ARCHIVE.md by `archive --ended-by-silence`; a name with a line break injected a fake heading and item (reproduced). Same class as SC-01. | **fixed** in 1.13.1: control characters become `?`. Test `tests/test_phase9.py::test_p9_01_an_agent_name_cannot_forge_file_structure`, falsifier F27. |
| P9-02 | `verify` calls `git` to check publishing. A repository's own config could, in principle, run a hook (fsmonitor) or prompt. | **hardened**: `-c core.fsmonitor=false`, no terminal prompt, no stdin, no shell, read-only plumbing (`rev-parse`, `show`). No test: it would need a malicious repo config. |
| P9-03 | The local records (receipts, stamps, confidence record, tombstones, ledger history, read log) are unsigned. Someone who can write `.statecat/` can forge a receipt so `verify` reads back hand-written text, or raise a confidence and its record together. | **intentionally not fixed**: StateCat has no secret the agent cannot read, so it cannot sign. These records catch accidents and silent drift, not a determined forger, in line with soft Parked. The ledger history catches one forgery (an edited ledger, F18). README says the records are local and unsigned. |
| P9-04 | `--owner-approved` on `verify` is a flag an agent can pass itself; the human seat is soft. | **intentionally not fixed**: same model as Parked's `--owner-approved`. SKILL.md tells agents never to pass it on their own. |
| P9-05 | The append-only logs grow without limit. `reads.log` gains a line on every `show`, and the SessionStart hook runs `show` every session. Reading a very large log is slow. | **re-filed** as new feedback: rotation with a summary line that keeps the newest read per item. |
| P9-06 | `dangling:` treats any `#N` in item text as a reference, so prose like "#1 priority" can warn falsely. | **intentionally not fixed**: it is a warning, never a block, and an ID-shaped mention of a missing item is worth one look. |
| P9-07 | New read commands (`find`, `census`, `verify`, `audit`) could read a half-written pair. | **not a finding**: they take the project lock; covered by the new SC-05 test. |

## Result

All 20 original findings and the fenced-heading note are fixed, and
each has a named test (SC-05's test was added in this pass). One new
finding (P9-01) was fixed with a test and a falsifier, one was
hardened (P9-02), three are intentionally not fixed with reasons
(P9-03, P9-04, P9-06), and one is re-filed as new feedback (P9-05).
