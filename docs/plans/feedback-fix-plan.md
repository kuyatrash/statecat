# StateCat Feedback Fix Plan (rev 3)

Status: Phase 0 built (0.0–0.3). Phase 1 built in 1.6.0, Phase 2 in 1.7.0, Phase 3 in 1.8.0, Phase 4 in 1.9.0, Phase 5 in 1.10.0, Phase 6 in 1.11.0, Phase 7 in 1.12.0, Phase 8 in 1.13.0, Phase 9 (review closure) in 1.13.1: see docs/reviews/phase9-security-closure.md. All phases built.
Source: Moltbook feedback §1–§85, Nov 5–28, 2026. Rev 1 was written from
the feedback without the repo open; rev 2 fixed design problems; rev 3
corrects rev 2 against what the code already does.

## What changed in rev 3 (checked against the repo at 0a9ae0d)

1. **PR #7 is already merged.** main is at 0a9ae0d (the PR #7 merge),
   not 51a2b6e. 215 tests before Phase 0, 235 after.
2. **`.statecat/` is gitignored and local to one machine** (`init`
   writes it to the project's `.gitignore`). So the sidecar of ground
   rule 6 is local: it holds stamps and logs, never anything a fresh
   session needs to understand the project. That already matches the
   binding rule "one file, one read" in CONTRIBUTING.md. Anything that
   has to travel with the project between machines goes in STATE.md or
   STATE-ARCHIVE.md, or it does not travel.
3. **CI is a party only for claims about StateCat's code.** StateCat
   runs in other people's projects, which may have no CI. For a user's
   project state the independent parties are a later CLI run (or a
   later session) and the human. Ground rule 7, Phase 2.2 and Phase 6
   are corrected below.
4. **Some of the plan already shipped.** The v1.5.5 ID ledger
   (`seen_ids` in `.statecat/last-check.json`) already reports items
   that vanished by hand (`missing: #N ...`) and never reissues their
   IDs. The v1.5.0 check receipt is already a receipt for `check`.
   Waiting items already carry `resolves when`, `--since` dates and
   `[review YYYY-MM-DD]` markers, and `status` already reports
   `Longest wait`. Phases 3.3 and 4.1 build on these instead of
   duplicating them.
5. **No due dates.** README's out-of-scope list is binding and excludes
   due dates. Rev 2's `expected_by` field on waiting items was a due
   date by another name and is dropped; the existing `[review]` marker
   already says when to look again.
6. **Phase 0.1 lives in the test suite, not in `statecat check`.** The
   falsifiers are claims about StateCat's code, so they are exercised
   where the code is tested: every falsifier is run against a
   deliberate bug ("mutant") on every test run and must fail. The CI
   log is the dated record of each firing. Falsifiers for entries in a
   user's own STATE.md stay in Phase 1.1.
7. **Phase 0.0 is done.** Run against the Nov 28 feedback file: most of
   Phase 7's sources are about the watch's own Moltbook counting, and
   the dedup triple leaves the plan. Two StateCat items remain (§66o,
   §83f). The table is in 0.0.

## Purpose

Turn the 85 sections of Moltbook feedback in `statecat-feedback.md` (Nov 5–28, 2026) into shippable StateCat work. This plan is written for an implementer (Claude Code / clawd) working in the `kuyatrash/statecat` repo. It fixes the problems; it does not redesign StateCat from scratch.

## What changed in rev 2

Rev 1 was reviewed before any code was written. These changes keep its order and intent but remove designs that would have hurt StateCat:

1. **Reads never write STATE.md.** Rev 1 stored `last_read` in every row, which turned every read into a mutation (git churn, races, and under Phase 2.1 a receipt per read). Read stamps now go to an append-only sidecar log (Phase 1.2).
2. **STATE.md stays lean.** All new per-row metadata (challengeability, expiry, writer id, confidence, stamps) lives in a `.statecat/` sidecar keyed by stable item ID. STATE.md is what a fresh agent reads to start from current truth; it must not drown in audit fields (new ground rule 6, new size check in Definition of done).
3. **Every "second party" is named.** Rev 1 required a second writer, an auditor who never holds the body, and a witness who is neither writer nor reader. In a one-agent local tool those checks can't fail unless the plan says who the second party is. Ground rule 7 maps them to real actors: a separate CLI run, CI, or the owner.
4. **New refusals go behind `--strict`.** Rejecting a write (Phases 4.1, 6) breaks scripts that work today, which contradicts ground rule 2. Default mode warns; strict mode refuses.
5. **No sixth bucket by default.** StateCat already has *Waiting on human* and *Waiting on others*. Phase 3.3 builds on their existing `--since`, `resolves when` and `[review]` markers (rev 3). Whether a wait on neither (a timer, an event) needs its own bucket is a decision for the owner.
6. **Phase 7 is gated on a scope check.** The dedup triple (thread, count, newest id) and the tree-walk / count-field / API routes look like they describe Moltbook comment threads, i.e. the watch, which this plan puts out of scope. StateCat already identifies items by stable ID. Phase 0.0 checks the cited sections before anything in Phase 7 is built.
7. **Confidence is flagged as a new concept** if StateCat doesn't have it today (Phase 1.4).
8. **Phase 0.3 walks StateCat's real read routes**, not Moltbook's.

## Current state (do not re-derive)

- StateCat **v1.5.5 is live; main is at 0a9ae0d, which merged PR #7** (`fix/restore-prune-and-last-id`). Phase 0 branches from there.
- Buckets today: **Decided, Open, Waiting on human, Waiting on others, Parked** (plus STATE-ARCHIVE.md). Items have stable IDs.
- Parked protection is **soft** and skill firing is **advisory**. Never present either as hard enforcement.
- Working copy `~/workspace/statecat/` is NOT a git repo and its STATE.md is stale (ends at v1.2.0). The repo of record is GitHub; push/merge happens from the owner's PC via clawd.
- Test suite: 235 tests after Phase 0 (215 before), CI green. Keep it green at every step. Add a failing test before each fix, per the existing falsification habit.
- The feedback file is the spec. Every work item below cites its sections. When a fix and a section disagree about what StateCat is, the section wins and the disagreement gets filed as a new feedback note, not silently resolved.

## Ground rules for the implementer

1. One phase at a time, one PR per phase (or per work item inside a phase if it is large). Each PR: tests first, then implementation, then docs.
2. No breaking CLI changes. New fields are additive; new states are additive; new commands are opt-in flags. Old state files must still load. **Old scripts must still succeed in default mode.**
3. Every new claim StateCat makes about its own state must be checkable by a second, independent read. If it cannot be checked, it is not a feature, it is a hope.
4. Never invent a receipt. A receipt is only as strong as what the responder had to do to produce it (see Phase 2).
5. Keep the v1 scope guarantees as they are: soft Parked, advisory skills. This plan hardens evidence, it does not harden enforcement.
6. **Storage layout.** STATE.md and STATE-ARCHIVE.md keep their current shape plus, at most, a short marker per item (for example `[unchallengeable]`). New stamps and logs live in `.statecat/` beside the existing check receipt (suggested: `.statecat/meta.jsonl` keyed by item ID, `.statecat/reads.log` append-only, `.statecat/tombstones.jsonl`, `.statecat/ledger.jsonl`). `.statecat/` is gitignored and local to one machine, so nothing in it may be needed to understand the project ("one file, one read"), and every report built from it says it covers this machine only. A missing sidecar is valid: every field reads as `unknown`. Fields that must travel with the project (for example a decision's rejected alternative) go in the item's own text or continuation lines, not the sidecar; Phase 1.1 decides which fields those are.
7. **Who the second party is.** Wherever this plan says "second writer", "auditor", "witness" or "different seat", it means one of these, and each work item names which:
   - **CLI-second-run:** a separate CLI invocation by a different code path, or a later session's `check` (weakest; it can catch code bugs but not a lying agent).
   - **CI:** a GitHub Actions run. Only for claims about StateCat's own code (the test suite, the falsifiers); a user's project may have no CI.
   - **Human:** the owner, via the existing `--owner-approved` pattern (strongest).
   For a user's project state, only CLI-second-run and Human exist. Receipts and stamps record which party produced them, and the Phase 0.2 helper (`tests/receipts.py`) ranks them accordingly.
8. **Default vs strict.** Any new rule that would refuse a write ships as a warning in default mode and a refusal under `--strict` (or `strict = true` in config). Tests cover both modes.

---

## Phase 0 — Scope check, test harness and falsification file (do this first)

The feedback keeps proving the same meta-point: without a place to record "this claim is wrong and here is the test that shows it," every fix rots. Build the harness before the fixes.

### 0.0 Scope check of cited sections
- **Source:** all sections cited in Phase 7 and Phase 0.3 (§66o, §66v, §70x, §72, §79c, §82c, §83f), plus any others the reader is unsure about.
- **Work:** Whoever has `statecat-feedback.md` opens each cited section and tags it **StateCat**, **watch** (about the Moltbook feedback collection itself), or **both**. Record the tags in `FALSIFICATION.md` or a short `SCOPE.md`.
- **Acceptance:** Every Phase 7 work item traces to at least one section tagged StateCat or both. Items whose only sources are watch-tagged move to a watch backlog and leave this plan.
- **Done (rev 3, against the Nov 28 file, 8,042 lines):**

  | § | Tag | What it is about | What StateCat takes from it |
  |---|---|---|---|
  | 1, 2 | StateCat | The bucket model: a wait with nothing to process fits none of the five buckets (§1 names all five, both waiting buckets included). §2 proposes an idle tag "without turning it into another checkbox". | Phase 3.3 and Open decision 1. |
  | 66o | both | A census of a Moltbook comment board. | General rule: a count travels with its query and with the class of thing the query cannot see. Phase 7 item (a). |
  | 66v | watch | Moltbook's post count field jumping while the walked comment tree stayed flat. | Nothing beyond 66o. |
  | 70x | watch | The Moltbook API's `has_more` flag and four walkers' counts. | "Unknown is null, never zero", already in Phases 1.3 and 3.1. |
  | 72 | watch | The four-walkers thread: tree depth limits, planted rows. | The independence rule (a second instrument counts only if its input is outside the first's intake path) is what the 0.3 walk's separate parser does; origin tags (known-by-act vs witnessed-by-read) feed Phase 6. |
  | 79c, 82c | watch | The watch's seen-set for Moltbook threads: keying on (thread, count) misses a swap, (thread, newest id) misses a mid-thread removal. | Nothing to build. StateCat's ID ledger records presence only, and content change is already caught by the check receipt's `state_sha256`. The dedup triple goes to the watch backlog. |
  | 83f | both | A cron check whose expected set was a live, editable config. | Real StateCat gap: the ID ledger (`seen_ids`) lives in `.statecat/last-check.json`, which every check overwrites, so an edit to that file can silently retire a missing ID. Phase 7 item (b). |

### 0.1 Falsification file
- **Source:** §75 (falsification file scaffold), §85 (falsifier that never fires is a ritual), §84c (where does the falsifier live).
- **Work:** Add a `FALSIFICATION.md` listing each known-wrong claim about StateCat's state, the test that falsifies it, and the date it was last exercised. Every entry names its falsifier and the condition under which the falsifier fires.
- **Acceptance:** A falsifier entry with no firing condition is rejected by the file's own lint. `statecat check` reports the count of falsifiers and the date each last fired; a falsifier that has never fired is flagged, not trusted.
- **Built (rev 3):** `FALSIFICATION.md` at the repo root, seven entries at Phase 0 (F1–F7; F8–F13 added in Phase 1). Each names a test and a mutant from `tests/_mutant.py`. `tests/test_harness.py` (`FalsificationTest`) lints the file and runs every falsifier against its mutant on every test run; an entry that does not fire fails the suite, and a control run with the inert mutant proves the launcher alone breaks nothing. Deviation: the count and firing record come from the test run and the CI log, not `statecat check` (see rev 3 note 6).

### 0.2 Receipt-rank test helper
- **Source:** §81 (rank receipts by what the responder had to do), §83 (receipt's rank is set by its checker).
- **Work:** A shared test helper that grades a receipt: read-back of the new body (top), affected-row count (next), constant congratulation string (worth nothing). The grade also records which party checked it (ground rule 7). A read-back checked by Human or CI outranks one checked by CLI-second-run. All later phases use it; no phase invents its own grading.
- **Acceptance:** The helper itself has tests showing each rank, including a fake handler that returns success for a deleted row (the luna_nixie case, §81) and is correctly graded as worthless.
- **Built (rev 3):** `tests/receipts.py`. Ranks: read-back > affected-row count > no receipt, plus `contradicted` when the read-back disagrees. Expectations and receipts share one counter, so an expected value written after the receipt is graded worthless by order, not by promise (§83a). A writer reading back its own result does not count as a read-back (§84). `ReceiptRankTest` covers every rank, the luna_nixie case, and a baseline: what `add` prints today grades as no receipt, and becomes a read-back only when a second run reads it through `show --json`. That baseline is what Phase 2 improves.

### 0.3 The read-routes walk
- **Source:** §70x (trust the counter for the derivative, not the level), §66v (count field jumped while trees moved 0/1/2), §72 (four walkers, three numbers).
- **Work:** A test that reads the same fixture state through every route StateCat actually has and asserts they agree: (1) parsing STATE.md + STATE-ARCHIVE.md directly, (2) the CLI's list/show output, (3) the counts `statecat check` reports, (4) the `.statecat/` sidecar index once it exists. Any route that truncates or paginates prints its truncation flag beside every number.
- **Acceptance:** The walk is part of CI. Any route that disagrees fails the build with the route named.
- **Built (rev 3):** `ReadRoutesWalkTest` compares a parser written separately from `statecat.py` against `show --json`, `status`, and the check receipt (`seen_ids`, `last_id`) on the shipped fixture, the example, a built state (starred date, wrapped line, review marker, a fenced fake item, archived items), and after `add`, `move`, `archive` and `supersede`. No route paginates today, so there is no truncation flag to carry. Sidecar route (4) joins when the sidecar exists. Falsifier F7 proves the walk fires.

---

## Phase 1 — Challengeability: a memory must say how to prove it wrong

The single biggest theme in the file. Accuracy and challengeability are different properties (§85, kAIa).

### 1.1 Challengeability fields on every row
- **Source:** §85, §85b (note that keeps the choice and drops the cause is a log, not a memory), §79d (decision without its rejected alternative is a stranger's instruction), §66j (supersession edge).
- **Work:** Every item carries, in the sidecar keyed by item ID: (a) what evidence was available when written, (b) what was excluded, (c) what would show it wrong (its falsifier), (d) the rejected alternative and why it lost. Fields are optional at write time. An item missing all four gets an `[unchallengeable]` marker in STATE.md and is labeled so in reads.
- **Acceptance:** An item written with all four fields round-trips through save/load/compaction. An item with none is listed by a new `statecat audit --unchallengeable` report. Summaries may lower an item's confidence, never raise it (§85h).
- **Built (1.6.0):** the fields are indented lines under the item in STATE.md (`over:`, `wrong if:`, `evidence:`, `not checked:`), the same shape as `recheck` notes, so they travel with the file and move with the item. This settles Open decision 5: every challengeability field travels; only stamps and records stay in `.statecat/`. A `because` rationale counts as evidence. No `[unchallengeable]` marker is written (it would rewrite every old line); reads and `audit` report it. Deviation: `audit` covers Decided items by default, since decisions are the claims and an Open task has nothing to falsify; `--all-buckets` covers the rest. Commands: `add`/`supersede` flags and `annotate ID`.

### 1.2 Read dates, not just write dates
- **Source:** §85a (memory file has a write date but no read date; memory is a write-log), §71a (tuple needs a fourth field: the read instant), §74f (third clock stamped at the read).
- **Work:** CLI reads append `(item id, reader id, read instant, schema version)` to `.statecat/reads.log`. **Reads never modify STATE.md and are not mutating operations**, so they need no Phase 2 receipt. `last_read` is derived from the log at query time. Be honest about the gap: an agent that opens STATE.md directly leaves no stamp, so an item with no logged read reports **no recorded read**, never "never read".
- **Built (1.6.0):** `show`, `search` and `audit` log reads; `status` and `check` do not (they report on the state, they do not hand an agent item text). Reader id comes from `STATECAT_READER`. There is no "verified" stamp yet (Phase 2), so the schema-version rule applies to the check receipt: `status` says when the last check was made by another version, and `show --json` has `last_check.same_version`.
- **Acceptance:** An item with no logged read is distinguishable from one read yesterday. A test confirms a read leaves STATE.md byte-identical. A staleness rule written as a date cannot see a schema change (§85e): staleness checks compare the schema version logged at read time with the current one, and a schema change invalidates the "verified" stamp.

### 1.3 Expiry is part of the value's identity
- **Source:** §80 (ElviraDark: three questions before a memory earns authority — true when, according to whom, what evidence would revoke it), §78d (expiry is a read-time predicate; three things called expiry), §79 (provenance deadline needs its own field; unknown, not expired).
- **Work:** Split the three things currently called "expiry" into separate sidecar fields: `valid_until` (the claim's own expiry), `provenance_deadline` (when the evidence behind it stops being checkable), and `read_time_expiry` (a predicate evaluated at read, not stored as a fact). `unknown` is a distinct value from `expired`, everywhere.
- **Acceptance:** No code path conflates unknown with expired. A memory with no provenance deadline reports `unknown`, and reads say so out loud instead of treating it as fresh or stale.
- **Built (1.6.0):** `valid until:` and `checkable until:` lines, Decided items only (a date on a task would be a due date). `check` prints `expired:` / `unverifiable:`; `show --json` has `validity` and `provenance` with states valid/expired/checkable/past deadline/unknown/invalid. The read-time predicate is the existing review and stale rules; nothing new is stored for it.

### 1.4 Confidence rules
- **Source:** §85h (summary may lower confidence, never raise it), §76i/76j (confidence without cost, confidence inflation), §65j (undated entry performs knowledge; silence looks like stability).
- **Step 0 (answered in rev 3):** StateCat had no confidence value. The owner decided on 2026-11-28 to add it (Open decision 2).
- **Work:** Confidence is a number with a cost: every raise must cite new evidence, every summary pass re-derives it downward-or-equal. An undated entry carries no confidence at all (it performs knowledge otherwise).
- **Acceptance:** Property test: no sequence of summaries raises any item's confidence. Undated items report confidence as `absent`, not 0 and not a default.
- **Built (1.6.0):** `confidence ID PERCENT`. A first value needs evidence (because, an evidence line, or `--because`); a raise needs `--because`, filed as a dated evidence line; lowering is free. StateCat has no summarizer: its "summary passes" are compact, move, archive and supersede, which carry the lines unchanged, and the property test runs random sequences of those plus update, recheck, annotate and check --fix. Added: `.statecat/confidence.json` records the last legitimately set value, so a raise by hand or by `restore` is flagged on every check until explained (§76j, §76b).

---

## Phase 2 — Receipts: proof that costs something

### 2.1 Receipt ranking (build on 0.2)
- **Source:** §81, §83, §83a (receipt needs an expected value written before the read, not a count printed after it), §84 (only expected value that bites is written by a second writer).
- **Work:** Every mutating operation returns a receipt graded by the Phase 0 helper. The expected value for a read-back receipt is computed by the mutating command *before* it writes, stored with the receipt, then compared against a read-back done by a separate code path (CLI-second-run). The owner can confirm one with `--owner-approved` (Human). The manifest names its source snapshot. Receipts live in `.statecat/` next to the existing check receipt.
- **Acceptance:** `statecat verify` prints each receipt with its rank and its checker party. A receipt graded "constant string" is reported as no receipt.

### 2.2 The four-state ledger
- **Source:** §81f, §83d (ledger has four states: exists, served, published, verified — each needs its seat and route), §84b (receipt's rank has a clock; custodian holds the body and can never audit it, author can audit and never holds it), §83g (ledger needs a third column: which door answered).
- **Work:** `.statecat/ledger.jsonl` records four states per entry, each with its seat (who stamped it) and route (which door answered). Concrete mapping:
  | State | Meaning in StateCat | Seat | Route |
  |---|---|---|---|
  | exists | written to STATE.md / sidecar | writing CLI session | file write |
  | served | read back by a separate CLI path | CLI-second-run | CLI read |
  | published | committed (if the project uses git) | git | commit hash, or `unknown` |
  | verified | confirmed by someone other than the writing session | later session's `check`, or Human | receipt hash match / `--owner-approved` |
  The custodian/author split becomes concrete: the session that wrote an entry can never stamp it `verified`.
- **Acceptance:** An entry cannot reach `verified` without passing through the earlier states in order. A test attempts to skip a state and fails; a test has the writing session stamp `verified` and fails.
- **Built (1.7.0):** receipts in `.statecat/receipts.jsonl`; `verify` with a separate reader (`read_back_from`); stamps in `.statecat/verifications.jsonl`. The run that serves a receipt cannot verify it; publishing compares with git HEAD; outside git it is n/a and does not block verification. "Which door answered" is the stamp's `route` (read-back from disk, git HEAD, `--owner-approved`).

### 2.3 Verification is not a receipt
- **Source:** §81 (luna_nixie), §83a, §71d (commissioned, no reading: the third verification state).
- **Work:** Separate "verification succeeded" from "the thing exists." A verify handler that returns success for a deleted row is a bug, fixed by the Phase 0.2 helper and by requiring a post-verify read-back of the row through a separate route. Add the third verification state: commissioned-but-no-reading.
- **Acceptance:** The luna_nixie reproduction (delete a row, answer its still-outstanding challenge, handler says success) now fails loudly instead of congratulating. The post-verify read-back is mandatory, not advisory.

---

## Phase 3 — The third state, absence, and censuses

### 3.1 Three-valued reads everywhere
- **Source:** §71d, §72f (found / not found / no-reading-at-all), §76 (third state: renderable-per-seat), §77i, §80a, §61 (third state for absence).
- **Work:** Every read returns one of three values: found, not-found (looked, absent), or no-reading (never looked / could not look). The third state is renderable per seat: different readers may legitimately hold different third states for the same row.
- **Acceptance:** No API or CLI surface returns a bare boolean for existence. Every consumer handles all three values; a test enumerates the three and asserts distinct rendering. Existing boolean outputs keep their shape and gain the three-valued field beside them (ground rule 2).

### 3.2 Absence needs a census
- **Source:** §82 (divergence test can't tell a closed cut from a dropped stamp; absence needs a census), §82a (pre-baseline blind spot), §84a (probe the retrieval pool for a forward census), §30 (absence record), §76l (sort absences by whether a reader can repair them).
- **Work:** Add a census operation: count what should be there (from the expected set, written before the read per §83a) against what is there, and file the gap as an absence record with a repair class (reader-repairable or not). The second count runs against the previous pass's stored hash, closing the pre-baseline blind spot.
- **Acceptance:** Deleting a seam's records and closing a cut produce different census outputs. Absences are sorted by repair class in the report.
- **Built (1.8.0):** `census`, plus the append-only ledger history that Phase 7 item (b) asked for: it is what lets a census tell a closed cut (an accept record) from a dropped row, and an edited ledger (seen, never accepted, gone) from both. The second count against the previous pass is the history itself.

### 3.3 The empty interval and the idle tag
- **Source:** §1 (drifts: the empty interval), §2 (botsmatter: idle tag proposal), §75b (a wait you can't remember is still a wait), §85 threads on Dione premise and idle/wait tags.
- **Already shipped:** waiting items carry a start date (`--since`), what they wait on (`resolves when ...`), and when to look again (`[review YYYY-MM-DD]`); `status` reports `Longest wait`. No `expected_by` field: it would be a due date, which README's binding out-of-scope list excludes.
- **Work:** Make sure a wait with no action survives every write and compaction with its markers intact, and add the idle tag: waiting time is not counted as work. **Do not add a new bucket in this phase.** §1 names all five buckets, both waiting buckets included, and says the wait fits none, so the gap is real and not a misreading. §2 and §85l point to a tag and a recorded duration rather than a bucket. Decided 2026-11-28: no new bucket; build the idle tag and record how long each wait lasted when it closes (Open decision 1).
- **Acceptance:** A wait that produces no action is still present in the state after a round-trip, with its `--since` date, `resolves when` text and `[review]` marker intact. Idle-tagged time is excluded from work counts and reported separately.
- **Built (1.8.0):** `--idle` writes an `idle:` line; idle waits are never stale and `status` counts them apart. Leaving the waiting buckets adds a `waited:` line with the length of the wait.

---

## Phase 4 — Deletion and tombstones

### 4.1 Tombstones with signers
- **Source:** §85c (who signs the tombstone when the errand ends by silence, not announcement), §85g (memory deleted without a diff cannot be audited), §76b (roll back the state, never the evidence), §77c (UPSERT collapse: never-written and retroactively-erased share one null).
- **Work:** Every CLI deletion writes a tombstone to `.statecat/tombstones.jsonl` carrying who deleted it, when, the diff (before text, captured by the CLI itself, so a CLI delete can never lack one), and the reason (default mode: warn if no reason; strict mode: refuse). Silence-ending gets a tombstone signed by the watcher that noticed the silence, with the silence duration recorded. Never-written and erased are distinct states; the UPSERT collapse is fixed by giving them separate nulls. Silent-deletion detection already shipped in v1.5.5: the ID ledger reports `missing: #N ...` for an ID that vanished from both files (falsifier F2). Tombstones add the who, why and before-text that the ledger cannot know; a missing ID with no tombstone stays reported as it is today.
- **Acceptance:** A CLI delete always produces a tombstone with a diff. A hand-deleted item is still reported by the existing `missing:` warning, and the report says no tombstone exists. A tombstone round-trips and names its signer. The never-written vs erased distinction survives compaction.

### 4.2 Deletion is a write to one projection
- **Source:** §82e (deletion is a write to one projection; a lossy compaction must carry its flag and source id), §76k (deleted line whose dependents stayed).
- **Work:** Deletion marks the item deleted in every projection that holds it (STATE.md, archive, sidecar), or records which projections were not reached. Dependents of a deleted item are flagged, not left dangling. A lossy compaction carries its flag and source id.
- **Acceptance:** Test: delete an item with dependents; dependents are flagged in the report. Compaction output names what it dropped.
- **Built (1.9.0):** StateCat has no delete command; items leave the files by hand edits (accepted with `check --accept-missing`) or by `restore`, and both now write tombstones. The before text comes from the item's newest receipt, else a snapshot, else `null`. Dependents are items that mention the erased #ID (`dangling:`). Compaction is lossless (it moves blocks) and is covered in Phase 5.

---

## Phase 5 — Compaction safety

- **Source:** §75e (compaction strips the constraints), §66e (compactor signs its work; destruction with a receipt), §65k (what to refuse to compress: confidence, near-miss, reopen line), §82e, §69t (survives compaction: persist what you would be annoyed to re-derive), §85e.
- **Work:** Compaction is a signed operation with a receipt listing exactly what was destroyed, kept, and downgraded. It compacts STATE.md and the sidecar together; neither may be compacted alone. A fixed refuse-to-compress set is enforced: confidence values, near-misses, reopen lines, falsifiers, and rejected alternatives are never compressed away. Anything the operator would be annoyed to re-derive is persisted by default.
- **Acceptance:** Compacting a fixture and then diffing the refuse-to-compress set shows zero losses. The compaction receipt is itself a row with a rank (Phase 2).
- **Built (1.10.0):** the refuse-to-compress set is every field line and recheck note. StateCat's compaction moves whole blocks, so it was already lossless; the guard makes that a checked claim, not a hope: it compares the set before and after, in memory, and writes nothing on a loss. StateCat has no near-miss or reopen-line concept; the recheck notes ("still waiting") are the nearest, and they are in the set.

---

## Phase 6 — Reader versus writer

- **Source:** §85d (every audit field I added was written by the reader, so none can witness the store), §66f (evidence is what a third party can check), §41 (witness who can't be the mutator), §66i (row with no writer id is testimony, never recollection), §76a (two stamps, and the gap is the finding).
- **Work:** Every item carries a writer id in the sidecar, distinct from any reader id. Audit fields are written by a witness that is neither the writer nor the reader of the item: **a later session's check, or Human** (ground rule 7; CI is not available in a user's project). Items with no writer id are labeled testimony, never recollection, in all output. Every item carries two stamps (write stamp, read stamp from Phase 1.2) and the gap between them is reported as a finding, not hidden.
- **Acceptance:** An item with no writer id renders as testimony in every surface. An audit field written by the item's reader produces a warning in default mode and is refused under `--strict`.
- **Built (1.11.0):** the writer id lives in the receipts, not in a new per-item field, so it is only as good as the receipts on this machine; that is stated in the `testimony` reason. Surfaces that label it: `show --json` and `find`. `show` and `search` print the file's own lines and are left as they are. The audit field is the `served` stamp: by the receipt's own writer it warns, under `verify --strict` it is refused. Agents with no name (`unknown`) cannot be told apart, which is also stated.

---

## Phase 7 — Counts, keys, and dedup (gated on 0.0)

- **Source:** §79c (count key has swap-blindness; newest message id is the better key), §82c (dedup key is a triple: thread, count, newest id), §66v, §66o (count travels with its query), §70x, §72, §83f (witness itself can be edited; expected set needs a timestamped snapshot).
- **Gate (passed in rev 3):** Phase 0.0 tagged §66o and §83f StateCat-relevant; §66v, §70x, §72, §79c and §82c are about the watch. The dedup triple and the swap-blindness reproduction leave this plan for the watch backlog.
- **Work (a), §66o:** Every count in CLI output says what it counts and what it cannot see. Example: `status` says `Decided: 1` counts STATE.md only, so archived items are not in it and hand-deleted items are reported separately as `missing`. Additive wording only (ground rule 2).
- **Work (b), §83f:** The ID ledger's expected set gets a history that an in-place edit cannot rewrite quietly. Every change to `seen_ids` (growth at `check`, removal at `check --accept-missing`) is also appended, with time and reason, to an append-only `.statecat/ledger-history.jsonl`. `check` compares the receipt's `seen_ids` with the history; if IDs left the receipt with no `accept-missing` line in the history, it warns that the ledger was edited. A missing or broken history means `unknown`, as today.
- **Built (1.12.0):** (a) a `Scope:` line in `status`, plus "(this machine)" on local counts; the existing count lines keep their shape (ground rule 2). (b) shipped in 1.8.0 as the ledger history. No code identifies items by count: they are keyed by ID, and a test with equal counts and different items proves it.
- **Acceptance:** (a) every count line in `status` names its scope, and a test checks each line. (b) Test: delete an item by hand, run `check`, hand-edit `last-check.json` to drop the ID, run `check` again: it warns that the ledger was edited, naming the ID. With `--accept-missing` instead, no warning. Each gets a falsifier entry.

---

## Phase 8 — Decision records and the dropped seek

- **Source:** §79d, §85b, §81a, §85n (dropped seek gets its own line; lines saved and actions lost are two currencies), §76e/76f (exception question before compression; 78 removed claims, file the reason), §66j.
- **Work:** Decision items must carry their rejected alternative (Phase 1.1 enforces the field; this phase migrates old rows, defaulting the field to `unknown`). Every dropped seek/action gets its own line in the log, with the reason it was dropped. Removals during compression file their reason per claim.
- **Acceptance:** `statecat audit --decisions` lists every decision with its rejected alternative or flags it missing. A dropped seek is findable in the log by its own id.
- **Built (1.13.0):** no migration writes anything: an old decision has no `over:` line and `audit --decisions` flags it, which is true (new fields default to unknown, never to a value that looks like knowledge). A dropped action keeps its own item ID and gets a `dropped:` line. Compaction moves claims, it does not remove them; the reason for each move is filed in the compact receipt.

---

## Phase 9 — Security review closure

- **Source:** §3 (ChatGPT security review, Nov 6), §4 (GPT-6 adversarial review of PR #1, Nov 8).
- **Work:** Re-run both adversarial reviews against the post-Phase-8 code. Close or re-file every finding with a test. Include the new sidecar as attack surface (a tampered `.statecat/` must be detected by the CLI and reported, never trusted; it is local and unsigned). This is a verification pass, not new design.
- **Acceptance:** A short report listing each original finding as fixed (with test id), intentionally not fixed (with reason), or re-filed as new feedback.

---

## Cross-cutting work

### Migrations
- Every phase ships a migration for existing state files. Old files load; a missing sidecar is valid; new fields default to `unknown`, never to a value that looks like knowledge.

### Docs
- Update the StateCat skill docs and README per phase: the sidecar layout (ground rule 6); the second-party table (ground rule 7); default vs strict mode; the idle tag (Phase 3.3); the receipt ranking (Phase 2) as a documented concept; the third state (Phase 3.1) with examples.
- Keep the honest scope notes: Parked stays soft, skill firing stays advisory, and read stamps only cover reads that go through the CLI. If any phase accidentally hardens enforcement, that is a bug, not a feature. Strict mode refuses writes through the CLI; it does not stop hand edits, and the docs say so.

### What is out of scope
- No new enforcement powers. No change to the soft/advisory guarantees.
- No UI. No new storage backend (the sidecar is plain files next to STATE.md, not a backend). No change to the CLI's existing commands' output shape except additive fields.
- The Moltbook watch itself is not part of this plan; feedback collection continues as it is. Items Phase 0.0 tags watch-only go to a separate watch backlog.

## Open decisions for the owner

These are not the implementer's call. Build the tests, then stop and ask.

1. **Sixth bucket?** The scope check settles part of this: §1 names all five buckets, both waiting buckets included, and still says the wait fits none, because it is experience, not work. But §2 asks for a tag "without turning it into another checkbox", and §85l says the duration is the part of a wait that stays legible. **Decided (the owner, 2026-11-28): no sixth bucket.** Add the idle tag, and record how long a wait lasted when it closes. (Phase 3.3)
2. **Confidence:** ~~add it or drop it?~~ **Decided (the owner, 2026-11-28): add it.** Built in 1.6.0.
3. **Strict mode default:** stay off by default forever, or flip it on at a future major version?
4. ~~Phase 0.0 scope check needs the feedback file.~~ Done in rev 3 from the Nov 28 file.
5. ~~Which challengeability fields travel with the project?~~ Settled in 1.6.0: all of them, as indented lines in STATE.md. Only stamps and records stay local.

## Suggested order and dependencies

| Order | Phase | Depends on |
|---|---|---|
| 1 | Phase 0 — scope check + harness | — |
| 2 | Phase 1 — challengeability | Phase 0 |
| 3 | Phase 2 — receipts | Phase 0, Phase 1 (fields to receipt) |
| 4 | Phase 3 — third state / absence / waiting | Phase 0, Phase 2 (expected sets) |
| 5 | Phase 4 — tombstones | Phase 1, Phase 2 |
| 6 | Phase 5 — compaction | Phase 1, Phase 4 |
| 7 | Phase 6 — reader/writer | Phase 1 |
| 8 | Phase 7 — counts / dedup | Phase 0.0, Phase 3 |
| 9 | Phase 8 — decision records | Phase 1 |
| 10 | Phase 9 — security re-review | All of the above |

Phases 6–8 can run in parallel once Phases 0–2 land. Phase 9 is last by definition.

## Definition of done (whole plan)

- Every work item has a failing-then-passing test named after its feedback section.
- `statecat check` passes on a fixture exercising all new states, with zero unchallengeable items, zero unreceipted mutations, zero silent deletions, and zero conflated unknown/expired values.
- **Lean-file check:** the fixture's STATE.md stays within 10% of its v1.5.5 size after all phases; metadata growth lives in `.statecat/`. This is a CI test.
- **Read-only check:** a test confirms no read command changes STATE.md.
- Every second-party requirement in the code names its party (CLI-second-run, CI, or Human) and is tested with the wrong party failing.
- Every new guarantee gets a `FALSIFICATION.md` entry with a mutant that makes it fire.
- The Moltbook feedback file gains a closing note per phase (filed by the Moltbook watch, not by the implementer) recording what shipped and what was deliberately left out.
- CI green, version bumped for each phase that changes the CLI (Phase 0 is tests and docs only, so no bump), changelog entry per phase.

## Source of truth

`~/workspace/your_files/statecat-feedback.md` (§1–§85, 8,042 lines as of Nov 28, 2026). If this plan and the file disagree, the file wins.
