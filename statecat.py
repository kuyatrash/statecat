#!/usr/bin/env python3
"""StateCat v2.0.0a1: one living project state, readable by any agent in one read.

This is a single, dependency-free Python script (Python 3.8+, UTF-8).
It makes no network calls and sends nothing anywhere. All data stays
in the project folder: STATE.md, STATE-ARCHIVE.md, and paired backups
in .statecat/backups/.

Normal output is banner-free and plain, one result per line, so agents
can parse it.

State file format (human-readable, human-editable):

    # Project: My Project
    > About: ...
    > Purpose: ...
    > Key paths: STATE.md, STATE-ARCHIVE.md, .statecat/backups/
    > Last ID used: #5

    ## Decided
    - #3 [2026-10-24] Use a local file, because the owner can read it.

    ## Open
    - #6 [2026-10-26] Do the next thing.

    ## Waiting on human
    - #5 [2026-10-26] Choose the final product name.

    ## Waiting on others
    - #7 [2026-10-26] Wait for the supplier reply.

    ## Parked
    - #4 [2026-10-20] Public launch - do not raise until reopened.

Rules implemented here (StateCat scope, revision 5):
- One plain-number global ID counter, stored in "Last ID used".
  An ID never changes and is never reused, even after archiving,
  superseding, moving buckets, or deleting the top item by hand.
  Allocation also scans both files and never issues a number found
  in either file.
- Decided items are replaced with `supersede`, not `update`:
  the replacement gets a new ID noting "supersedes #N" and the old
  item is archived under its original ID.
- Parked is soft protection, admitted as such. Moving an item out
  of Parked, archiving a parked item, or updating a parked item
  requires --owner-approved. `check --fix` is exempt: it only adds
  IDs and dates and never changes wording.
- Missing ID or missing date on a hand-added line is a warning,
  never a structural break and never a reason to block a write.
  `check --fix` (alias --fix-ids) assigns the next global ID and
  stamps an assigned date marked with an asterisk, e.g. [2026-10-26*].
  A starred date means age unknown: check never treats it as fresh
  and never uses it to flag or clear staleness.
- A waiting item may end its first line with [review YYYY-MM-DD]
  and say ", resolves when ...". On or after that date check
  reports it as due (a warning, never a reason to block a write);
  until then it is never flagged as stale. `recheck` moves the
  review date and adds a dated "still waiting" continuation line,
  keeping the item's own date (when the wait started). StateCat
  only reports a due item; it never acts on one.
- Every `check` overwrites .statecat/last-check.json (time,
  result, sha256 of both files), which `status` reports as an age.
  It records a structural check, not that the entries are true.
- The same receipt keeps every item ID a check has ever seen. An ID
  on that list that is in neither file any more is reported as
  missing until it comes back or `check --accept-missing` drops it,
  and it is never issued again. The list lives outside the state
  files on purpose: a file cannot audit itself.
- Every write is backed up first as a paired snapshot of both
  files. Two-file writes (supersede, archive) write the archive
  first, then STATE.md, each file atomically (temp file, then
  rename). A crash between the two writes leaves a duplicate ID;
  check reports it, naming the archive copy as the stray.
- `restore` restores both files together. Its default target is
  the most recent pre-write snapshot. A snapshot taken to protect
  a restore is a safety snapshot, listed as such, and is never the
  default target, so restoring twice does not flip back.
- Files are opened with newline="" on every platform, so untouched
  lines keep their original line endings byte-for-byte. The CLI
  never reformats, re-wraps, or reorders lines it is not changing.
- 1.6.0: an item may carry indented field lines saying how it
  could be proved wrong (over, wrong if, evidence, not checked),
  a confidence, and for a decision a "valid until" and a
  "checkable until" date. They move with their item. A first
  confidence needs evidence, a raise needs --because, and an item
  with no reliable date has none. No date reads as unknown, never
  expired. show, search and audit stamp reads in
  .statecat/reads.log and never change STATE.md.
- One writer at a time in v1. No cloud, no sync, no UI, no
  installer work, no task management beyond the five buckets.
"""

import argparse
import json
import math
import os
import re
import shutil
import sys
import threading
import time
from datetime import date, timedelta

# difflib, hashlib, shlex and tempfile are imported inside the few
# functions that use them: every run pays for a top-level import, and
# most commands (show, search, pointer) need none of the four. shutil
# stays here: argparse imports it anyway while the parser is built.

VERSION = "2.0.0a1"

STATE = "STATE.md"
ARCHIVE = "STATE-ARCHIVE.md"
BACKUP_ROOT = os.path.join(".statecat", "backups")

BUCKETS = [
    "Decided",
    "Open",
    "Waiting on human",
    "Waiting on others",
    "Parked",
]
VALID_BUCKETS_TEXT = ", ".join(BUCKETS)


def unknown_bucket_message(bucket):
    """Clean error for an unknown bucket, listing the valid ones."""
    return "error: unknown bucket %r; valid buckets: %s\n" % (
        bucket,
        VALID_BUCKETS_TEXT,
    )
# Lowercase / short spellings accepted on the command line.
BUCKET_ALIASES = {
    "decided": "Decided",
    "open": "Open",
    "waiting on human": "Waiting on human",
    "waiting-on-human": "Waiting on human",
    "waiting_human": "Waiting on human",
    "human": "Waiting on human",
    "waiting on others": "Waiting on others",
    "waiting-on-others": "Waiting on others",
    "waiting_others": "Waiting on others",
    "others": "Waiting on others",
    "parked": "Parked",
}

SIZE_LINE_LIMIT = 150
SIZE_BYTE_LIMIT = 10 * 1024
STALE_DAYS = 14
BACKUPS_KEPT = 20

# One writer at a time, enforced with a lock directory. The lock is an
# atomic mkdir under .statecat/, so it works on Unix and Windows alike
# (no fcntl). A lock older than LOCK_STALE_SECONDS is treated as left
# behind by a crashed process and broken. Timeouts are overridable
# with STATECAT_LOCK_TIMEOUT / STATECAT_LOCK_STALE (seconds), mainly
# so tests can use short waits.
LOCK_DIRNAME = "lock"
LOCK_TIMEOUT_SECONDS = 10.0
LOCK_STALE_SECONDS = 60.0
LOCK_POLL_SECONDS = 0.05


def today_str():
    return date.today().isoformat()


def parse_id(text):
    """Accept '12', '#12', 'sc-7f3a' or '#sc-7f3a'. Returns an int for
    a counter ID, a lower-case string for a random ID, or None."""
    if text is None:
        return None
    text = text.strip()
    if text.startswith("#"):
        text = text[1:]
    lowered = text.lower()
    if RANDOM_ID_RE.fullmatch(lowered):
        return lowered
    # ASCII digits only: str.isdigit() also accepts characters
    # like '²' that int() rejects, which used to crash the CLI.
    if not (text.isascii() and text.isdigit()):
        return None
    return _bounded_id(text)


# Item IDs are small counters, never huge numbers: cap the digit
# length so an over-long ID cannot crash the parser (Python
# 3.11+ caps int-string conversion, commonly at 4,300 digits).
MAX_ID_DIGITS = 10


def _bounded_id(digits):
    """int(digits) when the digit string is within the ID length
    cap, else None."""
    if len(digits) > MAX_ID_DIGITS:
        return None
    return int(digits)


# --- 2.0.0: random item IDs ----------------------------------------
# A counter ("Last ID used + 1") hands out the same number on two git
# branches, so a merge gets two different items called #1. New items
# get a random ID instead: "sc-" plus 4 Crockford base32 characters,
# lengthened only when the short form is already taken. Nothing has
# to coordinate, so branches, worktrees and parallel agents never
# clash. Counter IDs (#12) stay valid forever; a file that still has
# a "> Last ID used:" line keeps handing out counters until
# `init --migrate` converts it.
ID_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"  # no i, l, o, u
RANDOM_ID_PREFIX = "sc-"
RANDOM_ID_MIN_LENGTH = 4
RANDOM_ID_MAX_LENGTH = 12
RANDOM_ID_RE = re.compile(r"sc-[0-9a-hjkmnp-tv-z]{4,12}")
# An ID token as it appears after "#" in a file.
ID_TOKEN = r"(?:[0-9]+|sc-[0-9a-hjkmnp-tv-z]{4,12})"


def id_from_token(token):
    """The ID for a token matched by ID_TOKEN, or None when a counter
    is too long to be an ID."""
    if token.startswith(RANDOM_ID_PREFIX):
        return token
    return _bounded_id(token)


def is_item_id(value):
    """True for a value read from JSON that is a valid item ID."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 0
    return isinstance(value, str) and RANDOM_ID_RE.fullmatch(value) is not None


def id_key(item_id):
    """Sort key that orders counter IDs numerically, then random IDs
    alphabetically, so a mix of the two never fails to sort."""
    if isinstance(item_id, int):
        return (0, item_id, "")
    return (1, 0, item_id)


def new_random_id(used):
    """A random ID not in `used`. Starts at 4 characters and adds one
    only after a few clashes, so IDs stay short in small projects."""
    for length in range(RANDOM_ID_MIN_LENGTH, RANDOM_ID_MAX_LENGTH + 1):
        for _attempt in range(8):
            raw = os.urandom(length)
            candidate = RANDOM_ID_PREFIX + "".join(ID_ALPHABET[byte % 32] for byte in raw)
            if candidate not in used:
                return candidate
    raise RuntimeError("could not find an unused random ID")


def _valid_date(text):
    """True when text is a real calendar date, not just
    YYYY-MM-DD shaped. fromisoformat rejects impossible
    months and days (e.g. 2026-99-99) that the shape regex
    accepts."""
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def split_ending(line):
    """Split a raw line (newline='' mode) into (content, ending)."""
    if line.endswith("\r\n"):
        return line[:-2], "\r\n"
    if line.endswith("\n") or line.endswith("\r"):
        return line[:-1], line[-1]
    return line, ""


WAITING_BUCKETS = ("Waiting on human", "Waiting on others")
# A waiting item's review date: "[review YYYY-MM-DD]" as the last
# thing on its first line. Anywhere else it is ordinary text.
REVIEW_MARKER_RE = re.compile(r"\s*\[review ([0-9]{4}-[0-9]{2}-[0-9]{2})\]\s*$")
RESOLVES_WHEN_RE = re.compile(r"\bresolves when\b", re.IGNORECASE)
# A recheck note: an indented continuation line written by `recheck`.
RECHECK_LINE_RE = re.compile(r"^\s+- [0-9]{4}-[0-9]{2}-[0-9]{2} still waiting\b")


def review_marker(text):
    """Split item text into (text without the review marker, review
    date string or None)."""
    match = REVIEW_MARKER_RE.search(text)
    if match is None:
        return text, None
    return text[:match.start()], match.group(1)


def with_review(text, review):
    """Item text with its review marker set to `review` (or removed
    when review is None)."""
    base, _old = review_marker(text)
    if review is None:
        return base
    return "%s [review %s]" % (base, review)


def id_label(item):
    """'#12' for an item with an ID, '#?' for a hand-added line that
    has none yet. A missing ID is a warning, never a crash, so every
    message that may name such an item goes through here."""
    return "#%s" % (item.item_id if item.item_id is not None else "?")


def recheck_count(state, item):
    """How many `recheck` notes sit under an item."""
    return sum(
        1 for index in item.continuation_indices
        if RECHECK_LINE_RE.match(state.lines[index][0])
    )


# --- 1.6.0: what would prove an item wrong ---------------------------
# Field lines are indented continuation lines under an item, like the
# `recheck` notes, so they travel with the file and move, archive and
# compact with their item as one block:
#
#   - #12 [2026-10-26] Use local Markdown files, because the owner reads them.
#     - over: a hosted task manager, because it hides the state
#     - wrong if: the owner stops reading STATE.md
#     - evidence: the owner reviewed STATE.md daily in October
#     - not checked: whether other agents parse it reliably
#     - confidence: 80% (2026-10-26)
#     - valid until: 2027-01-01
#     - checkable until: 2026-12-31
#
# Sources: Moltbook feedback sections 85, 85b, 79d (challengeability),
# 80, 78d, 79 (three kinds of expiry), 85h, 76i, 65j (confidence).
FIELD_RE = re.compile(
    r"^\s+- (evidence|not checked|wrong if|over|confidence|valid until|checkable until|idle|waited|ended by silence|dropped): (.*?)\s*$"
)
CHALLENGE_FIELDS = ("evidence", "not checked", "wrong if", "over")
BECAUSE_RE = re.compile(r"\bbecause\b", re.IGNORECASE)
CONFIDENCE_RE = re.compile(r"^([0-9]{1,3})%(?:\s*\((.*)\))?$")
FIELD_DATE_RE = re.compile(r"^([0-9]{4}-[0-9]{2}-[0-9]{2})$")


def item_fields(parsed, item):
    """An item's field lines: {label: [(value, line_index), ...]}."""
    fields = {}
    for index in item.continuation_indices:
        match = FIELD_RE.match(parsed.lines[index][0])
        if match:
            fields.setdefault(match.group(1), []).append((match.group(2), index))
    return fields


def challenge_of(parsed, item):
    """What the item records about how it could be proved wrong. An item
    with none of evidence (a ', because' rationale counts), not
    checked, wrong if, or over is unchallengeable: accurate or not,
    nothing in it says how to check it."""
    fields = item_fields(parsed, item)
    data = {
        "because": bool(BECAUSE_RE.search(item.text)),
        "evidence": [value for value, _index in fields.get("evidence", [])],
        "not_checked": [value for value, _index in fields.get("not checked", [])],
        "wrong_if": [value for value, _index in fields.get("wrong if", [])],
        "over": [value for value, _index in fields.get("over", [])],
    }
    data["unchallengeable"] = not any(
        data[key] for key in ("because", "evidence", "not_checked", "wrong_if", "over")
    )
    return data


def has_evidence(parsed, item):
    data = challenge_of(parsed, item)
    return data["because"] or bool(data["evidence"])


def reliable_date(item):
    """A real, unstarred date. A starred date's age is unknown."""
    return item.item_date is not None and not item.date_invalid and not item.starred


def confidence_of(parsed, item):
    """{"state": ..., "value": ...}. States: "set"; "unknown" (dated,
    no confidence line); "absent" (no reliable date: an undated entry
    carries no confidence at all, whatever its line says); "invalid"
    (a line that is not N% with N from 0 to 100)."""
    entries = item_fields(parsed, item).get("confidence", [])
    if not reliable_date(item):
        return {"state": "absent", "value": None, "note": None, "lines": len(entries)}
    if not entries:
        return {"state": "unknown", "value": None, "note": None, "lines": 0}
    value_text, _index = entries[-1]
    match = CONFIDENCE_RE.match(value_text)
    if match is None or int(match.group(1)) > 100:
        return {"state": "invalid", "value": None, "note": value_text, "lines": len(entries)}
    return {"state": "set", "value": int(match.group(1)), "note": match.group(2), "lines": len(entries)}


def _dated_field(entries, past, current, today):
    if not entries:
        return {"state": "unknown", "date": None}
    value = entries[-1][0]
    if not FIELD_DATE_RE.match(value) or not _valid_date(value):
        return {"state": "invalid", "date": value}
    return {"state": past if value < today else current, "date": value}


def validity_of(parsed, item, today=None):
    """Two of the three things called expiry, kept apart. "valid until"
    is the claim's own expiry; "checkable until" is when the evidence
    behind it stops being checkable. The third, a read-time predicate,
    is the existing review and stale rules, evaluated at each read and
    never stored. No date is "unknown", never "valid" and never
    "expired"."""
    today = today or today_str()
    fields = item_fields(parsed, item)
    return (
        _dated_field(fields.get("valid until", []), "expired", "valid", today),
        _dated_field(fields.get("checkable until", []), "past deadline", "checkable", today),
    )


class Item:
    """One '- ...' line in a state file."""

    def __init__(self, line_index, content, ending, bucket):
        self.line_index = line_index
        self.content = content
        self.ending = ending
        self.bucket = bucket  # bucket name, or "Archived" in the archive file
        self.item_id = None
        self.item_date = None
        self.date_invalid = False
        self.starred = False
        self.text = ""
        self.continuation_indices = []
        self.parse()

    @property
    def review_date(self):
        """The [review YYYY-MM-DD] date at the end of the item's first
        line, or None. Read-only: text and render() are unchanged."""
        return review_marker(self.text)[1]

    @property
    def review_invalid(self):
        review = self.review_date
        return review is not None and not _valid_date(review)

    @property
    def has_resolves_when(self):
        return RESOLVES_WHEN_RE.search(self.text) is not None

    def parse(self):
        body = self.content
        if not body.startswith("- "):
            return
        rest = body[2:]
        m = re.match(r"#(%s) \[([0-9]{4}-[0-9]{2}-[0-9]{2})(\*)?\] ?(.*)$" % ID_TOKEN, rest)
        if m:
            self.item_id = id_from_token(m.group(1))
            if self.item_id is None:
                self.text = rest
                return
            self.item_date = m.group(2)
            self.date_invalid = not _valid_date(self.item_date)
            self.starred = bool(m.group(3))
            self.text = m.group(4)
            return
        m = re.match(r"#(%s) (.*)$" % ID_TOKEN, rest)
        if m:
            self.item_id = id_from_token(m.group(1))
            if self.item_id is None:
                self.text = rest
                return
            self.text = m.group(2)
            return
        m = re.match(r"\[([0-9]{4}-[0-9]{2}-[0-9]{2})(\*)?\] ?(.*)$", rest)
        if m:
            self.item_date = m.group(1)
            self.date_invalid = not _valid_date(self.item_date)
            self.starred = bool(m.group(2))
            self.text = m.group(3)
            return
        self.text = rest

    def render(self):
        """Render this item back to a content line (no ending)."""
        if self.item_id is not None and self.item_date is not None:
            star = "*" if self.starred else ""
            return "- #%s [%s%s] %s" % (self.item_id, self.item_date, star, self.text)
        if self.item_id is not None:
            return "- #%s %s" % (self.item_id, self.text)
        if self.item_date is not None:
            star = "*" if self.starred else ""
            return "- [%s%s] %s" % (self.item_date, star, self.text)
        return "- %s" % self.text


class StateFile:
    """A parsed STATE.md or STATE-ARCHIVE.md, preserving raw lines."""

    def __init__(self, path, data=None):
        """Parse the file at path, or, when data (bytes) is given,
        parse that as if it were the file's content."""
        self.path = path
        self.lines = []  # list of [content, ending]
        self.items = []  # list of Item
        self.last_id = None
        self.last_id_index = None
        self.unknown_headings = []  # list of (line_index, heading)
        self.orphan_lines = []  # list of (line_index, content)
        self.stray_items = []  # list of (line_index, content): item-like lines outside any bucket
        self.duplicate_headings = []  # list of (line_index, heading)
        self.duplicate_last_id = []  # list of line_index: extra "> Last ID used:" lines
        # First "> Last ID used:" line whose value is not a number:
        # set_last_id rewrites it in place instead of adding a second.
        self.malformed_last_id_index = None
        if data is not None:
            import io
            text = data.decode("utf-8-sig", errors="replace")
            for content, ending in (split_ending(line) for line in io.StringIO(text, newline="").readlines()):
                self.lines.append([content, ending])
        elif os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8-sig", newline="") as handle:
                    raw = handle.readlines()
            except UnicodeDecodeError:
                # A file with invalid UTF-8 must fail cleanly, never
                # with a raw traceback, including for restore: the
                # caller decides the recovery, the user gets a
                # readable error.
                fail_cleanly(
                    "'%s' is not valid UTF-8; fix or remove the bad "
                    "bytes, or run statecat restore" % os.path.basename(path)
                )
            except OSError as exc:
                # A path that exists but cannot be read (a folder
                # named STATE.md, no read permission) must fail
                # cleanly too, never with a raw traceback.
                fail_cleanly(
                    "cannot read '%s' (%s); it must be a readable file"
                    % (os.path.basename(path), exc.strerror or exc)
                )
            for content, ending in (split_ending(line) for line in raw):
                self.lines.append([content, ending])
        self._parse()

    def _parse(self):
        bucket = None
        last_item = None
        fences = FenceTracker()
        seen_headings = set()
        for index, (content, _ending) in enumerate(self.lines):
            # Fenced code blocks are not structure: a heading or
            # list line inside a ``` or ~~~ fence is an example,
            # not a bucket or an item. Skip the fence lines and
            # everything inside them (see FenceTracker).
            if fences.step(content):
                last_item = None
                continue
            if content.startswith("> Last ID used:"):
                if self.last_id is not None:
                    self.duplicate_last_id.append(index)
                value = parse_id(content.split(":", 1)[1])
                if value is not None:
                    self.last_id = value
                    self.last_id_index = index
                elif self.malformed_last_id_index is None:
                    self.malformed_last_id_index = index
                continue
            if content.startswith("## "):
                heading = content[3:].strip()
                if self.path.endswith(ARCHIVE):
                    # Archive file: any section holds archived items.
                    if heading in seen_headings:
                        self.duplicate_headings.append((index, heading))
                    seen_headings.add(heading)
                    bucket = "Archived"
                elif heading in BUCKETS:
                    if heading in seen_headings:
                        self.duplicate_headings.append((index, heading))
                    seen_headings.add(heading)
                    bucket = heading
                else:
                    bucket = None
                    self.unknown_headings.append((index, heading))
                last_item = None
                continue
            if content.startswith("- "):
                if bucket is not None:
                    item = Item(index, content, self.lines[index][1], bucket)
                    self.items.append(item)
                    last_item = item
                else:
                    # An item-like line outside any bucket is
                    # invisible to show, ID allocation, and
                    # duplicate detection, so it must be
                    # flagged instead of silently ignored.
                    self.stray_items.append((index, content))
                    last_item = None
                continue
            if content.startswith((" ", "\t")) and bucket is not None:
                # An indented line immediately after an item (or after
                # that item's continuations) is part of that item, so
                # a hand-wrapped item moves and archives as one block.
                # Any other indented line is an orphan: it is not part
                # of an item, and check must flag it instead of
                # silently ignoring it.
                if (
                    last_item is not None
                    and index
                    == last_item.line_index + len(last_item.continuation_indices) + 1
                ):
                    last_item.continuation_indices.append(index)
                else:
                    self.orphan_lines.append((index, content))
                    last_item = None
                continue
            last_item = None

    def all_ids(self):
        return [item.item_id for item in self.items if item.item_id is not None]

    def find(self, item_id):
        for item in self.items:
            if item.item_id == item_id:
                return item
        return None

    @property
    def counter_mode(self):
        """True for a file that still keeps a "> Last ID used:" line
        (a v1 file): it keeps handing out #1, #2, ... until
        `init --migrate`. Every other file gets random IDs."""
        return self.last_id_index is not None or self.malformed_last_id_index is not None

    def next_id(self, other, reserved=()):
        """Next ID. In counter mode: Last ID used + 1, skipping any ID
        in use and any ID in `reserved` (IDs an earlier check saw,
        which may have been lost from the files since). Otherwise a
        random ID that is in neither file nor in `reserved`."""
        used = set(self.all_ids()) | set(other.all_ids()) | set(reserved)
        if not self.counter_mode:
            return new_random_id(used)
        candidate = (self.last_id or 0) + 1
        while candidate in used:
            candidate += 1
        return candidate

    def set_last_id(self, value):
        """Update the Last ID used line in place, or insert it."""
        if self.last_id_index is None and self.malformed_last_id_index is not None:
            # A "Last ID used" line is there but unreadable: repair
            # that line rather than adding a second one below it.
            self.last_id_index = self.malformed_last_id_index
        if self.last_id_index is not None:
            content = "> Last ID used: #%s" % value
            self.lines[self.last_id_index][0] = content
        else:
            # Insert after the About header lines, else at the top.
            insert_at = 0
            for index, (content, _ending) in enumerate(self.lines):
                if content.startswith("> "):
                    insert_at = index + 1
                elif content.startswith("## "):
                    break
            ending = self.lines[0][1] if self.lines else "\n"
            self.lines.insert(insert_at, ["> Last ID used: #%s" % value, ending])
            # Line indices of later items shift by one, including
            # their continuation lines, which are absolute indices.
            for item in self.items:
                if item.line_index >= insert_at:
                    item.line_index += 1
                item.continuation_indices = [
                    index + 1 if index >= insert_at else index
                    for index in item.continuation_indices
                ]
            self.last_id_index = insert_at
        self.last_id = value

    def dominant_ending(self):
        for _content, ending in self.lines:
            if ending:
                return ending
        return "\n"

    def bucket_range(self, bucket):
        """Return (start_index, end_index) for a bucket section.

        start_index is the heading line; end_index is the next heading
        line, or the end of the file. Headings inside fenced code
        blocks are examples, not structure, so they are skipped
        here just as in _parse.
        """
        start = None
        end = len(self.lines)
        fences = FenceTracker()
        for index, (content, _ending) in enumerate(self.lines):
            if fences.step(content):
                continue
            # Match the heading the way _parse reads it (stripped), so a
            # trailing space an editor left on "## Open " does not make
            # the bucket "missing" while the parser sees it fine.
            if start is None and content.startswith("## ") and content[3:].strip() == bucket:
                start = index
            elif start is not None and content.startswith("## "):
                end = index
                break
        return start, end


FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")


class FenceTracker:
    """Track fenced code blocks line by line, CommonMark-style.

    A fence opens with three or more backticks or tildes. It closes
    only on a line made of the same character, at least as many of
    them as opened it, and nothing else but whitespace, so a ````
    block can show ``` lines and a ~~~ block can show backtick
    fences without either ending it (SC-18). A backtick opener's
    info string may not contain a backtick (that is inline code,
    not a fence). Leading indentation is accepted on any line, as
    it was before, so existing files parse the same. An unclosed
    fence runs to the end of the file.
    """

    def __init__(self):
        self.char = None
        self.length = 0

    def step(self, content):
        """True when this line is a fence line or inside a fence."""
        match = FENCE_OPEN_RE.match(content)
        if self.char is None:
            if match is None:
                return False
            run, info = match.group(1), match.group(2)
            if run[0] == "`" and "`" in info:
                return False
            self.char, self.length = run[0], len(run)
            return True
        if (
            match is not None
            and match.group(1)[0] == self.char
            and len(match.group(1)) >= self.length
            and not match.group(2).strip()
        ):
            self.char, self.length = None, 0
        return True


def read_state_and_archive(directory):
    state = StateFile(os.path.join(directory, STATE))
    archive = StateFile(os.path.join(directory, ARCHIVE))
    return state, archive


def structural_problems(state, archive):
    """Return a list of structural problem strings (not warnings).

    Missing ID and missing date are warnings, not structural problems.
    """
    problems = []
    if not os.path.exists(state.path):
        problems.append("missing file '%s'" % STATE)
    for bucket in BUCKETS:
        if state.bucket_range(bucket)[0] is None:
            problems.append(
                "missing bucket heading '## %s' in %s" % (bucket, STATE)
            )
    for index, heading in state.unknown_headings:
        problems.append(
            "unknown bucket %r on line %d of %s" % (heading, index + 1, STATE)
        )
    for index, _content in state.orphan_lines:
        problems.append(
            "orphan indented line %d in %s is not part of an item; "
            "join it to the item above or remove the indent"
            % (index + 1, STATE)
        )
    for index, _content in state.stray_items:
        problems.append(
            "item-like line %d in %s is outside any bucket; "
            "move it under a bucket heading or delete it"
            % (index + 1, STATE)
        )
    for index, heading in state.duplicate_headings:
        problems.append(
            "duplicate bucket heading '## %s' on line %d of %s; "
            "keep one and move its items under it"
            % (heading, index + 1, STATE)
        )
    for index in state.duplicate_last_id:
        problems.append(
            "duplicate 'Last ID used' on line %d of %s; "
            "remove the extra line"
            % (index + 1, STATE)
        )
    if not os.path.exists(archive.path):
        problems.append(
            "missing file '%s'; restore a snapshot containing it, "
            "or recreate it from templates/%s" % (ARCHIVE, ARCHIVE)
        )
    elif archive.bucket_range("Archived")[0] is None:
        problems.append(
            "missing bucket heading '## Archived' in %s" % ARCHIVE
        )
    for index, _content in archive.orphan_lines:
        problems.append(
            "orphan indented line %d in %s is not part of an item; "
            "join it to the item above or remove the indent"
            % (index + 1, ARCHIVE)
        )
    for index, _content in archive.stray_items:
        problems.append(
            "item-like line %d in %s is outside any bucket; "
            "move it under a bucket heading or delete it"
            % (index + 1, ARCHIVE)
        )
    for index, heading in archive.duplicate_headings:
        problems.append(
            "duplicate bucket heading '## %s' on line %d of %s; "
            "keep one and move its items under it"
            % (heading, index + 1, ARCHIVE)
        )
    for index in archive.duplicate_last_id:
        problems.append(
            "duplicate 'Last ID used' on line %d of %s; "
            "remove the extra line"
            % (index + 1, ARCHIVE)
        )
    # 2.0.0: a merge that stopped half way leaves conflict markers.
    for source, parsed in ((STATE, state), (ARCHIVE, archive)):
        for index, (content, _ending) in enumerate(parsed.lines):
            if content.startswith(("<<<<<<< ", ">>>>>>> ")) or content in ("<<<<<<<", ">>>>>>>"):
                problems.append(
                    "merge conflict marker on line %d of %s; keep both sides' items "
                    "and delete the marker lines" % (index + 1, source)
                )
    # Duplicate IDs: within a file, or across both files.
    locations = {}  # id -> list of (file, bucket, text)
    for source, parsed in ((STATE, state), (ARCHIVE, archive)):
        for item in parsed.items:
            if item.item_id is not None:
                locations.setdefault(item.item_id, []).append(
                    (source, item.bucket, item.text)
                )
    for item_id in sorted(locations, key=id_key):
        found = locations[item_id]
        if len(found) > 1:
            in_state = [loc for loc in found if loc[0] == STATE]
            in_archive = [loc for loc in found if loc[0] == ARCHIVE]
            if in_state and in_archive:
                state_text = in_state[0][2]
                archive_text = in_archive[0][2]
                if state_text == archive_text:
                    problems.append(
                        "duplicate ID #%s in %s and %s; "
                        "the %s copy is the stray, the %s copy is live"
                        % (item_id, STATE, ARCHIVE, ARCHIVE, STATE)
                    )
                else:
                    problems.append(
                        "duplicate ID #%s in %s and %s with different wording; "
                        "the stray cannot be determined automatically, "
                        "use paired restore" % (item_id, STATE, ARCHIVE)
                    )
            else:
                problems.append(
                    "duplicate ID #%s in %s; a merge usually keeps both copies of an "
                    "item moved or edited on two branches: keep the newer line and "
                    "delete the other" % (item_id, found[0][0])
                )
    return problems


def highest_counter_id(state, archive):
    """The highest counter (#12-style) ID in either file, or 0."""
    highest = 0
    for parsed in (state, archive):
        for item_id in parsed.all_ids():
            if isinstance(item_id, int) and item_id > highest:
                highest = item_id
    return highest


def item_age_days(item, today=None):
    """Days since an item's date, or None when its age is unknown
    (no date, starred date, or unparseable date)."""
    if item.item_date is None or item.starred:
        return None
    try:
        year, month, day = (int(part) for part in item.item_date.split("-"))
        item_date = date(year, month, day)
    except ValueError:
        return None
    return ((today or date.today()) - item_date).days


def warnings_for(state, archive, directory=None):
    """Return a list of warning strings (never blocking)."""
    config = load_config(directory) if directory else dict(DEFAULT_CONFIG)
    warnings = []
    if state.last_id is None and state.malformed_last_id_index is not None:
        warnings.append(
            "warning: Last ID used on line %d of %s is not a number like #12; "
            "run check --fix to repair it"
            % (state.malformed_last_id_index + 1, STATE)
        )
    elif state.last_id is not None:
        highest = highest_counter_id(state, archive)
        if highest > state.last_id:
            warnings.append(
                "warning: Last ID used #%s is behind the highest ID in use #%s; "
                "run check --fix to raise it" % (state.last_id, highest)
            )
    for item in state.items:
        if item.item_id is None:
            warnings.append(
                "warning: line %d in %s (%s) has no ID"
                % (item.line_index + 1, STATE, item.bucket)
            )
        if item.date_invalid:
            warnings.append(
                "warning: #%s in %s has an invalid date [%s]; "
                "it is not a real calendar date, so its age is unknown"
                % (
                    item.item_id if item.item_id is not None else "?",
                    STATE,
                    item.item_date,
                )
            )
        if item.item_date is None:
            warnings.append(
                "warning: line %d in %s (%s) has no date"
                % (item.line_index + 1, STATE, item.bucket)
            )
        elif item.starred:
            warnings.append(
                "warning: %s in %s has an assigned date [%s*] "
                "whose age is unknown, not fresh"
                % (id_label(item), STATE, item.item_date)
            )
    for item in archive.items:
        if item.item_id is None:
            warnings.append(
                "warning: line %d in %s has no ID"
                % (item.line_index + 1, ARCHIVE)
            )
        if item.date_invalid:
            warnings.append(
                "warning: #%s in %s has an invalid date [%s]; "
                "it is not a real calendar date, so its age is unknown"
                % (
                    item.item_id if item.item_id is not None else "?",
                    ARCHIVE,
                    item.item_date,
                )
            )
        if item.item_date is None:
            warnings.append(
                "warning: line %d in %s has no date"
                % (item.line_index + 1, ARCHIVE)
            )
    # Size budget.
    try:
        size = os.path.getsize(os.path.join(directory or os.getcwd(), STATE))
    except OSError:
        size = 0
    line_count = len(state.lines)
    if line_count > config["size_lines"] or size > config["size_bytes"]:
        warnings.append(
            "warning: %s is over the size budget (%d lines, %d bytes; "
            "budget %d lines / %d bytes)"
            % (STATE, line_count, size, config["size_lines"], config["size_bytes"])
        )
    # Review dates. Only waiting items use one; a waiting item with a
    # valid review date is judged by that date instead of its age.
    today = date.today()
    reviewed = set()
    for item in state.items:
        review = item.review_date
        if review is None:
            continue
        label = "#%s" % (item.item_id if item.item_id is not None else "?")
        if item.bucket not in WAITING_BUCKETS:
            warnings.append(
                "warning: %s in %s has a review date [review %s]; "
                "only waiting items use one" % (label, item.bucket, review)
            )
            continue
        if item.review_invalid:
            warnings.append(
                "warning: %s in %s has an invalid review date [review %s]; "
                "it is not a real calendar date, so it is ignored"
                % (label, item.bucket, review)
            )
            continue
        review_day = date(*(int(part) for part in review.split("-")))
        if (
            item.item_date is not None
            and not item.date_invalid
            and not item.starred
            and review < item.item_date
        ):
            warnings.append(
                "warning: %s in %s has a review date %s before its own date %s"
                % (label, item.bucket, review, item.item_date)
            )
        reviewed.add(item.line_index)
        if review_day > today:
            continue
        rechecks = recheck_count(state, item)
        deferred = ""
        if rechecks:
            deferred = ", deferred %d time%s" % (rechecks, "" if rechecks == 1 else "s")
        if item.bucket == "Waiting on human":
            note = "owner only, not a prompt to chase; move, archive, or recheck it"
        else:
            note = "not a prompt to chase; move, archive, or recheck it"
        warnings.append(
            "due: %s in %s reached its review date %s%s (%s)"
            % (label, item.bucket, review, deferred, note)
        )
    # Stale waiting items: unstarred dates older than the configured
    # days, for waiting items with no (valid) review date.
    for item in state.items:
        if item.bucket not in WAITING_BUCKETS:
            continue
        if item.line_index in reviewed:
            continue
        if item_fields(state, item).get("idle"):
            # An idle wait is the waiting itself, not work left
            # undone: never flagged as stale (feedback 1, 2, 75b).
            continue
        age = item_age_days(item, today)
        if age is None or age <= config["stale_days"]:
            continue
        if item.bucket == "Waiting on human":
            warnings.append(
                "stale: %s in Waiting on human is %d days old "
                "(owner only, not a prompt to chase)"
                % (id_label(item), age)
            )
        else:
            warnings.append(
                "stale: %s in Waiting on others is %d days old "
                "(not a prompt to chase)"
                % (id_label(item), age)
            )
    # IDs an earlier check saw that are now in neither file. The list
    # is kept outside the state files (in the check receipt), so a
    # line deleted by hand or lost in a bad merge cannot hide itself.
    if directory:
        for item_id in missing_ids(directory, state, archive):
            warnings.append(
                "missing: #%s was in the state files at an earlier check and is "
                "now in neither %s nor %s; restore it, or run check "
                "--accept-missing if it was removed on purpose"
                % (item_id, STATE, ARCHIVE)
            )
    # 1.8.0: an ID that left the ledger with no accept record means
    # the ledger itself was edited (feedback 83f).
    if directory:
        for item_id in ledger_edited_ids(directory):
            warnings.append(
                "ledger-edited: #%s was seen at an earlier check and left the ID ledger "
                "with no accept record; the ledger was edited" % item_id
            )
    # 1.9.0: a line whose referent is gone from both files (76k).
    if directory:
        warnings.extend(dangling_references(directory, state, archive))
    # 1.6.0: confidence and validity. Reports only: never a reason to
    # block a write, and never a prompt to act on the item.
    record = load_confidence_record(directory) if directory else {}
    today_iso = today.isoformat()
    for item in state.items:
        label = id_label(item)
        confidence = confidence_of(state, item)
        if confidence["lines"] > 1:
            warnings.append(
                "warning: %s has %d confidence lines; only the last one counts"
                % (label, confidence["lines"])
            )
        if confidence["state"] == "absent" and confidence["lines"]:
            warnings.append(
                "warning: %s has a confidence line but no reliable date; an undated "
                "entry carries no confidence, so it reads as absent" % label
            )
        elif confidence["state"] == "invalid":
            warnings.append(
                "warning: %s has a confidence that is not a percent from 0 to 100 (%s)"
                % (label, confidence["note"])
            )
        elif confidence["state"] == "set":
            if not has_evidence(state, item):
                warnings.append(
                    "warning: %s claims %d%% confidence but records no evidence "
                    "(no because, no evidence line)" % (label, confidence["value"])
                )
            known = record.get(item.item_id)
            if known is not None and confidence["value"] > known:
                warnings.append(
                    "warning: %s's confidence rose from %d%% to %d%% with no recorded "
                    "evidence; lower it, or raise it with: confidence %s %d --because ..."
                    % (label, known, confidence["value"], label, confidence["value"])
                )
        validity, provenance = validity_of(state, item, today_iso)
        for name, data in (("valid until", validity), ("checkable until", provenance)):
            if data["state"] == "invalid":
                warnings.append(
                    "warning: %s has an invalid %s date %r; it is ignored, so it reads as unknown"
                    % (label, name, data["date"])
                )
            elif data["date"] is not None and item.bucket != "Decided":
                warnings.append(
                    "warning: %s in %s has a %s date; only decisions use one"
                    % (label, item.bucket, name)
                )
        if validity["state"] == "expired" and item.bucket == "Decided":
            warnings.append(
                "expired: %s in Decided was valid until %s; it may no longer hold "
                "(not a prompt to act)" % (label, validity["date"])
            )
        if provenance["state"] == "past deadline" and item.bucket == "Decided":
            warnings.append(
                "unverifiable: %s's evidence was checkable until %s; it can no longer be checked"
                % (label, provenance["date"])
            )
    return warnings


def ensure_dir(path):
    """os.makedirs(path, exist_ok=True), but a file sitting where a
    folder must be (.statecat, .statecat/backups) fails cleanly
    with no write, never with a raw FileExistsError."""
    try:
        os.makedirs(path, exist_ok=True)
    except (FileExistsError, NotADirectoryError):
        fail_cleanly(
            "'%s' must be a folder, but a file is in the way; "
            "move or delete that file and try again" % path
        )
    except OSError as exc:
        # No write permission, a read-only filesystem, a full disk.
        fail_cleanly(
            "cannot create the folder '%s' (%s)" % (path, exc.strerror or exc)
        )


def fail_cleanly(message):
    sys.stderr.write("error: %s\n" % message)
    sys.stderr.write("No files were changed. Fix the problem line or run statecat restore.\n")
    sys.exit(1)


def _current_umask():
    """Current process umask, read without changing it.

    Linux: /proc/self/status reports it race-free. Anything
    else falls back to the os.umask round-trip (set it to its
    own value, which is atomic enough here: the heartbeat
    thread never touches the umask)."""
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("Umask:"):
                    return int(line.split(":", 1)[1].strip(), 8)
    except (OSError, ValueError):
        pass
    mask = os.umask(0)
    os.umask(mask)
    return mask


def _mode_for_write(path):
    """Permission bits for a file being (re)written at path.

    An existing target keeps its own bits (a 0600 state file
    stays 0600 through a rewrite, so a confidential file is
    never silently made world-readable). A new file gets the
    mode the umask allows (0666 & ~umask), never a forced
    0644. Only the rwx bits are preserved or set; setuid,
    setgid and sticky bits are never carried over."""
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        return 0o666 & ~_current_umask()


def _write_target(path):
    """The real file to replace. A symlinked STATE.md is written
    through to its target; replacing the link itself would turn
    it into a regular file and silently stop updating the file it
    pointed to."""
    if os.path.islink(path):
        return os.path.realpath(path)
    return path


# What the running command means to write, captured before each state
# file write, so its receipt holds an expected value that was written
# before the result could be read (feedback 83a). See record_receipt.
PENDING_WRITES = []
# Extra facts a command files with its receipt, such as why compact
# removed each claim from STATE.md (76e, 76f).
RECEIPT_NOTES = {}


def capture_write(filename, data):
    if filename in (STATE, ARCHIVE):
        PENDING_WRITES.append((filename, data))


def atomic_write(path, lines):
    """Write lines ([content, ending] pairs) atomically: temp, then rename.

    The replacement keeps the target's existing permission bits
    when the target exists, and takes the umask's mode for a
    new file, so a restrictive file is never silently opened
    up by a rewrite."""
    import tempfile
    capture_write(os.path.basename(path), "".join(content + ending for content, ending in lines).encode("utf-8"))
    path = _write_target(path)
    directory = os.path.dirname(path) or "."
    handle, tmp_path = tempfile.mkstemp(dir=directory, prefix=".statecat-tmp-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            for content, ending in lines:
                out.write(content + ending)
        os.chmod(tmp_path, _mode_for_write(path))
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def atomic_write_bytes(path, data):
    """Write bytes atomically: temp, then rename. Same permission
    policy as atomic_write: keep the target's bits, umask for
    a new file."""
    import tempfile
    path = _write_target(path)
    directory = os.path.dirname(path) or "."
    handle, tmp_path = tempfile.mkstemp(dir=directory, prefix=".statecat-tmp-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(tmp_path, _mode_for_write(path))
        os.replace(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def backup_root(directory):
    return os.path.join(directory, BACKUP_ROOT)


def _format_seconds(value):
    """A duration in whole seconds, e.g. 60 -> "60s"."""
    return "%ds" % int(round(value))


def _pid_is_alive(pid):
    """True if pid exists, False if definitely dead, None if unknown.

    On POSIX, os.kill(pid, 0) does not send a signal; it only
    checks existence. ProcessLookupError means dead,
    PermissionError means a process exists that we may not
    signal, and any other OSError means liveness cannot be
    established here. On Windows this probe must never run:
    signal.CTRL_C_EVENT is literally 0 there, so os.kill(pid, 0)
    would call GenerateConsoleCtrlEvent and send Ctrl+C to the
    process group instead of probing. Windows therefore always
    returns None (unknown): a Windows lock is only broken after
    the unknown-owner second threshold, ten times the stale
    limit, because its owner's liveness cannot be established.
    """
    if sys.platform == "win32":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError, OverflowError):
        return None
    return True


def _process_start_time(pid):
    """Start time of a process as epoch seconds, or None if unknown.

    Linux only, via /proc: starttime is field 22 of
    /proc/<pid>/stat (clock ticks since boot); boot time is
    btime in /proc/stat. A PID alone cannot identify a
    process: after the owner dies, the OS may hand its PID to
    an unrelated process, and a liveness probe then reports
    the reused PID as alive forever. The start time tells
    the original owner from the reuse. Returns None on any
    failure, and on platforms without /proc (including
    Windows, where liveness is unknown anyway)."""
    if sys.platform == "win32":
        return None
    try:
        with open("/proc/%d/stat" % pid, "r", encoding="utf-8") as handle:
            stat = handle.read()
        # comm is in parens and may contain spaces or parens;
        # the fields after the last ')' start at field 3.
        rparen = stat.rfind(")")
        fields = stat[rparen + 2:].split()
        # fields[0] is state (field 3); starttime is field 22.
        start_ticks = int(fields[19])
        ticks_per_second = os.sysconf("SC_CLK_TCK")
        with open("/proc/stat", "r", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("btime "):
                    boot = int(line.split()[1])
                    break
            else:
                return None
        return boot + start_ticks / ticks_per_second
    except (OSError, ValueError, IndexError):
        return None


# A lock whose owner cannot be determined -- no owner file yet,
# an unreadable owner file, or a liveness check that returns
# indeterminate -- is never abandoned in the normal stale
# window: unknown is not dead. It is only abandoned after this
# many multiples of the stale limit, a second threshold long
# enough that a writer merely paused between creating the lock
# directory and writing its owner file (milliseconds in normal
# operation) has either finished writing or is dead.
UNKNOWN_OWNER_STALE_MULTIPLIER = 10


# Env-override timing warnings are printed once per process, so a
# command that acquires the lock several times does not spam stderr.
_lock_timing_warning_printed = False


# The break guard: an OS advisory lock on .statecat/lock.break that
# serialises everything that may move the lock directory away from
# its path (stale breaking and release). It is an OS lock, not a
# file whose existence means "held", so it can never go stale: the
# kernel drops it when its holder exits or crashes, and the guard
# file itself is never deleted.
LOCK_BREAK_FILENAME = "lock.break"
# Returned by _acquire_break_guard when the filesystem cannot take
# an OS lock at all (some network filesystems). The caller then
# proceeds unguarded, still checking in place and comparing
# identity, rather than stranding every stale lock forever.
_BREAK_GUARD_UNSUPPORTED = "unsupported"


def _try_os_lock(fd):
    """Take an exclusive non-blocking OS lock on fd.

    Returns True when taken, False when another holder has it,
    and raises OSError when this filesystem cannot lock."""
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            # EACCES / EDEADLOCK: the byte is locked by someone else.
            if exc.errno in (13, 36):
                return False
            raise
        return True
    import fcntl
    import errno
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
            return False
        raise
    return True


def _acquire_break_guard(statecat_dir, deadline):
    """Hold the break guard: an open fd, None on timeout, or
    _BREAK_GUARD_UNSUPPORTED when OS locking is unavailable."""
    path = os.path.join(statecat_dir, LOCK_BREAK_FILENAME)
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        return _BREAK_GUARD_UNSUPPORTED
    while True:
        try:
            if _try_os_lock(fd):
                return fd
        except OSError:
            os.close(fd)
            return _BREAK_GUARD_UNSUPPORTED
        if time.monotonic() >= deadline:
            os.close(fd)
            return None
        time.sleep(LOCK_POLL_SECONDS)


def _release_break_guard(guard):
    """Release a guard from _acquire_break_guard (closing the fd
    drops the OS lock on every platform)."""
    if guard is None or guard == _BREAK_GUARD_UNSUPPORTED:
        return
    if sys.platform == "win32":
        import msvcrt
        try:
            os.lseek(guard, 0, os.SEEK_SET)
            msvcrt.locking(guard, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    try:
        os.close(guard)
    except OSError:
        pass


def _dir_identity(path):
    """(device, inode, mtime_ns) of a path without following a
    symlink, or None. mtime is included because a deleted and
    recreated directory can get the same inode number back."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino, info.st_mtime_ns)


class project_lock:
    """Cross-platform write lock for one project, via atomic mkdir.

    Use as a context manager around a whole read-modify-write command:
    the lock is held from before the first read until after the last
    write, so two writers can no longer both read the same Last ID
    used, assign the same next ID, and silently lose one item.
    Read-only commands that report on both state files take the
    lock too, so a reader can never observe the half-finished
    pair left between the two writes of a supersede, archive,
    or compact.

    Ownership: acquiring the lock writes a random owner token
    (PID + uuid) into the lock's owner file. Release and stale
    removal decide in place, then move, then verify: they check
    the lock while it is still at its path (release: is the
    token ours; stale removal: is the owner proved abandoned),
    and only then rename it aside and delete the renamed copy
    if it is still the directory they checked. A lock that is
    not ours, or not proved abandoned, is never moved, because
    moving a live lock aside leaves the path empty and a third
    process could mkdir it and become a second writer. The
    check and the rename run under the break guard (an OS lock
    on .statecat/lock.break, dropped by the kernel if its
    holder dies), so two breakers, or a breaker and a release,
    cannot interleave between one's check and its rename. A
    renamed copy that turns out not to be the checked directory
    is put back if the lock path is free, and never deleted.

    Abandonment is proved, not assumed from age alone, and
    unknown is not dead. A lock whose owner PID is still alive
    is never deleted as stale, however old its directory looks,
    and while a lock is held a daemon heartbeat thread touches
    its directory mtime every few seconds, so a long-running
    but alive writer's lock stays fresh. A stale lock is
    therefore only broken when its directory is old *and* its
    owner is proved dead. A lock whose owner cannot be
    determined -- no owner file yet, an unreadable owner file,
    or a liveness check that returns indeterminate -- is not
    deleted in the normal stale window at all; it is only
    abandoned after ten times the stale limit, a second
    threshold long enough that a writer merely paused between
    creating the lock directory and writing its owner file
    (milliseconds in normal operation) has either finished
    writing or is dead. The owner file itself is created
    exclusively, so a writer whose directory was broken and
    replaced can never write its token into the new owner's
    lock: the exclusive create fails and it waits and retries
    instead. A writer that fails to write its owner file for
    any other reason deletes nothing: the directory at the
    lock path may already be a replacement writer's lock, and
    no check can prove it is still ours, so it is left for
    stale cleanup and the writer fails cleanly. A genuinely
    own directory left behind strands the project until it
    ages past the unknown-owner second threshold, because it
    has no owner file to prove its owner dead.

    Residual limitations, stated honestly: the guard only
    serialises processes running this version; an older
    statecat breaking a lock at the same moment does not take
    it. Restoring a wrongly moved copy is still a check and a
    rename, but a copy is only ever moved after being proved
    abandoned in place, so restore is reached only when an
    owner judged unknown past ten times the stale limit turns
    out to have been merely suspended. A filesystem that
    cannot take OS locks (some network filesystems) runs
    without the guard, still checking in place. A crash
    between rename and delete leaves a renamed leftover for
    stale cleanup, never a deleted live lock. A PID recorded in the owner file can be reused
    by an unrelated process after the owner dies, but the
    owner file also records the owner's process start time,
    and the staleness check compares it with the start time
    of the process now holding that PID: a mismatch proves
    the PID was reused and the owner is dead, so the lock is
    broken instead of stranded. The start time comes from
    /proc, so this only works on Linux; where it is
    unavailable (including Windows, where liveness is always
    unknown) the check falls back to the PID-only probe, and
    a reused PID there still strands the lock until that
    unrelated process exits. The heartbeat does not fix
    that fallback case -- the original owner's heartbeat
    thread died with it, and the unrelated process never
    touches the lock's mtime. The second threshold for unknown
    ownership is likewise not a proof: a writer suspended
    for longer than ten times the stale limit between mkdir
    and its owner write could still lose its lock, and the
    exclusive owner-file create is what keeps that case
    from corrupting the replacement owner's lock. On Windows
    the PID liveness probe is never run at all: signal.CTRL_C_EVENT
    is literally 0 there, so os.kill(pid, 0) would send Ctrl+C to
    the process group instead of probing, so Windows liveness is
    always unknown and a Windows lock is only broken after the
    ten-times stale limit for unknown ownership.
    """

    def __init__(self, directory):
        self.directory = directory
        self.lock_path = os.path.join(directory, ".statecat", LOCK_DIRNAME)
        self.acquired = False
        self.owner_token = None
        self.token_written = False
        self._heartbeat_stop = None
        self._heartbeat_thread = None
        self._heartbeat_interval = 10.0

    def _read_owner_pid_from(self, directory):
        """Owner PID from a lock dir's owner file, or None."""
        try:
            with open(os.path.join(directory, "owner"), "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("pid="):
                        # The line is "pid=<n> time=<stamp>".
                        return int(line.split("=", 1)[1].strip().split()[0])
        except (OSError, ValueError, IndexError):
            pass
        return None

    def _read_owner_start_from(self, directory):
        """Owner process start time (epoch seconds) from a lock
        dir's owner file, or None when it is missing, "unknown",
        or unparsable."""
        try:
            with open(os.path.join(directory, "owner"), "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("start="):
                        value = line.split("=", 1)[1].strip()
                        if value == "unknown":
                            return None
                        return float(value)
        except (OSError, ValueError, IndexError):
            pass
        return None

    def _owner_is_alive(self, directory):
        """True if the lock owner is a live process, False if
        proved dead, None if liveness is unknown.

        A PID alone is not proof: after the owner dies, the OS
        may reuse its PID for an unrelated process, and a plain
        liveness probe then reports the reused PID as alive
        forever. When the owner file records a start time and
        the process now holding that PID started at a different
        time, the PID was reused and the owner is dead. When
        either start time is unavailable, this falls back to
        the PID-only probe (the old behaviour)."""
        pid = self._read_owner_pid_from(directory)
        if pid is None:
            return None
        alive = _pid_is_alive(pid)
        if alive is not True:
            return alive
        recorded = self._read_owner_start_from(directory)
        if recorded is None:
            return True
        current = _process_start_time(pid)
        if current is None:
            return True
        return current == recorded

    def _is_abandoned_dir(self, directory, stale):
        """True only when abandonment is proved, never on unknown ownership.

        Unknown is not dead. A lock whose owner PID cannot be
        determined, or whose liveness cannot be established,
        is never deleted in the normal stale window: it may
        belong to a writer paused between mkdir and writing
        its owner file, and deleting it would let that writer
        resume into a new owner's lock. Such a lock is only
        abandoned after a much longer second threshold
        (UNKNOWN_OWNER_STALE_MULTIPLIER times the stale
        limit), by which time a writer merely paused between
        mkdir and its owner write -- a gap of milliseconds
        in normal operation -- has either finished writing
        or is dead. A lock with a recorded, definitely dead
        owner is abandoned at the normal stale limit; a live
        owner is never abandoned, however old the lock looks.
        """
        if not self._is_stale_dir(directory, stale):
            return False
        alive = self._owner_is_alive(directory)
        if alive is True:
            return False
        if alive is None:
            return self._is_stale_dir(
                directory, stale * UNKNOWN_OWNER_STALE_MULTIPLIER
            )
        return True

    def _heartbeat_loop(self):
        """Touch the lock dir mtime while this lock is held.

        Runs in a daemon thread, stopped in __exit__. It only
        touches the directory while the token on disk still
        matches ours. The token check and the touch are two
        separate steps, so a takeover landing between them
        could make it touch a successor's directory once; it
        never deletes or replaces anything, it only refreshes
        an mtime, and the thread stops on the first such
        mismatch or error.
        """
        while not self._heartbeat_stop.wait(self._heartbeat_interval):
            if not self.acquired:
                return
            try:
                if self._read_owner_token() != self.owner_token:
                    return
                os.utime(self.lock_path, None)
            except OSError:
                return

    def _start_heartbeat(self, stale):
        """Start the heartbeat thread; interval scales with stale."""
        self._heartbeat_interval = min(10.0, max(1.0, stale / 6.0))
        self._heartbeat_stop = threading.Event()
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop, daemon=True
        )
        self._heartbeat_thread.start()

    def _stop_heartbeat(self):
        """Stop the heartbeat thread, if one is running."""
        if self._heartbeat_thread is not None:
            self._heartbeat_stop.set()
            self._heartbeat_thread.join(timeout=2.0)
            self._heartbeat_thread = None
            self._heartbeat_stop = None

    def _lock_age(self):
        try:
            return time.time() - os.path.getmtime(self.lock_path)
        except OSError:
            return 0.0

    def _manual_lock_clear_command(self):
        """Shell command that removes this lock dir by hand.

        POSIX: rm -rf with the path shell-quoted, so a project
        path containing spaces or shell metacharacters pastes
        safely. Windows: rm -rf is not a Windows command, so
        give the PowerShell equivalent instead, with the path
        single-quoted (a single quote in the path is doubled,
        which is PowerShell's escape). Use -LiteralPath, not
        -Path: -Path still interprets wildcards, so a path with
        square brackets could match the wrong thing.
        """
        if sys.platform == "win32":
            quoted = "'" + self.lock_path.replace("'", "''") + "'"
            return "Remove-Item -LiteralPath %s -Recurse -Force" % quoted
        import shlex
        return "rm -rf %s" % shlex.quote(self.lock_path)

    def _lock_held_message(self, stale):
        """Explain a lock that outlasted our wait, with numbers.

        Names the owner PID (or "unknown"), the lock age, the
        stale limit in use, and when the lock is expected to
        clear under the same rules _is_abandoned_dir applies:
        a proved-dead owner clears once the lock ages past
        `stale`; an unknown owner (no owner file, or liveness
        indeterminate, including always on Windows) clears once
        it ages past ten times `stale`; a live owner never
        clears while it is alive. Also says how to clear the
        lock by hand, for when no writer is actually running.

        The opening is worded per ownership state: a dead
        owner is not "another process writing" -- no process
        is writing, the lock was left behind. A live owner
        keeps the writing wording, and an unknown owner stays
        neutral. When the remaining time is under a second,
        the message says the lock should clear on the next
        attempt instead of promising "in about 0 seconds":
        int() would truncate a sub-second remainder to zero,
        and the deadline is checked before another stale
        break is attempted, so this attempt exits without
        removing it and the next attempt does.
        """
        pid = self._read_owner_pid_from(self.lock_path)
        age = self._lock_age()
        pid_text = str(pid) if pid is not None else "unknown"
        if pid is None:
            alive = None
        else:
            alive = self._owner_is_alive(self.lock_path)
        if alive is True:
            opening = (
                "another statecat process is writing in this project; "
                "the lock is held"
            )
            clears = (
                "never while the owner is alive "
                "(owner PID %s is still running)" % pid
            )
        elif alive is False:
            opening = (
                "the lock was left behind by a statecat process that "
                "is no longer running; no process is writing in this "
                "project"
            )
            remaining = stale - age
            if remaining < 0:
                # Already past the threshold: the deadline is
                # checked before another stale break is attempted,
                # so this attempt exits without removing the lock
                # and the next attempt does the cleanup. Do not
                # claim the limit is "less than a second away".
                clears = (
                    "on the next attempt, once the lock ages past the %s stale limit "
                    "(the lock is already past the stale limit; try again now)"
                    % _format_seconds(stale)
                )
            elif remaining < 1.0:
                # Less than a second left would print as "in about
                # 0 seconds" (int() truncates), and this attempt
                # exits without removing the lock anyway: the
                # deadline is checked before another stale break
                # is attempted, so the next attempt does the
                # cleanup. Say that instead of promising zero.
                clears = (
                    "on the next attempt, once the lock ages past the %s stale limit "
                    "(the stale limit is less than a second away; try again now)"
                    % _format_seconds(stale)
                )
            else:
                clears = (
                    "in about %d seconds, once the lock ages past the %s stale limit "
                    "(the owner is dead)"
                    % (int(remaining), _format_seconds(stale))
                )
        else:
            opening = (
                "the lock is held by a statecat process whose owner "
                "cannot be determined; no process is known to be writing"
            )
            limit = stale * UNKNOWN_OWNER_STALE_MULTIPLIER
            remaining = limit - age
            if remaining < 0:
                clears = (
                    "on the next attempt, once the lock ages past the %s unknown-owner limit "
                    "(10x the %s stale limit; the lock is already past the limit; try again now)"
                    % (_format_seconds(limit), _format_seconds(stale))
                )
            elif remaining < 1.0:
                clears = (
                    "on the next attempt, once the lock ages past the %s unknown-owner limit "
                    "(10x the %s stale limit; the limit is less than a second away; try again now)"
                    % (_format_seconds(limit), _format_seconds(stale))
                )
            else:
                clears = (
                    "in about %d seconds, once the lock ages past the %s unknown-owner limit "
                    "(10x the %s stale limit; the owner cannot be determined)"
                    % (int(remaining), _format_seconds(limit), _format_seconds(stale))
                )
        return (
            "error: %s (owner PID %s, lock age %s, stale limit %s).\n"
            "The lock should clear %s.\n"
            "If no writer is actually running, remove the lock directory: %s\n"
            % (opening, pid_text, _format_seconds(age), _format_seconds(stale), clears, self._manual_lock_clear_command())
        )

    def _read_owner_token_from(self, directory):
        try:
            with open(os.path.join(directory, "owner"), "r", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("token="):
                        return line.split("=", 1)[1].strip()
        except (OSError, ValueError):
            # ValueError covers an owner file that is not valid UTF-8.
            pass
        return None

    def _read_owner_token(self):
        return self._read_owner_token_from(self.lock_path)

    def _owns_lock(self):
        return self.owner_token is not None and self._read_owner_token() == self.owner_token

    def _trash_path(self):
        """Unique sibling path for a lock dir moved out of the way."""
        return "%s.gone-%d-%s" % (self.lock_path, os.getpid(), os.urandom(16).hex())

    def _rename_lock_to_trash(self):
        """Atomically move the lock dir aside; return its new path or None.

        os.rename is atomic on one filesystem, so the dir is either
        still at lock_path or wholly at the trash path, never half
        moved. Returns None when the lock dir is already gone.
        """
        trash = self._trash_path()
        try:
            os.rename(self.lock_path, trash)
        except OSError:
            return None
        return trash

    def _restore_trash(self, trash):
        """Move a renamed lock dir back, only if lock_path is free.

        Never renames over an existing lock_path: on POSIX
        os.rename can replace an existing *empty* directory,
        so an unchecked rename could destroy a third writer's
        just-created lock. If lock_path already exists, the
        trash dir is left in place for later stale cleanup.
        Residual race, stated honestly: a mkdir can land in
        the tiny window between the lexists check and the
        rename; that window is a single call sequence, and
        the worst case is the same empty-dir replacement,
        which is why a declined restore is never an error.
        """
        if os.path.lexists(self.lock_path):
            return False
        try:
            os.rename(trash, self.lock_path)
        except OSError:
            return False
        return True

    def _delete_trash(self, trash):
        shutil.rmtree(trash, ignore_errors=True)

    def _is_stale_dir(self, directory, stale):
        """True when a lock dir's mtime is older than the stale limit."""
        try:
            return time.time() - os.path.getmtime(directory) > stale
        except OSError:
            return False

    def _cleanup_orphaned_lock_dirs(self, stale):
        """Remove lock dirs a crashed release left renamed aside.

        Only dirs _is_abandoned_dir judges abandoned are
        removed: a live writer's rename-then-verify window is
        milliseconds, so its trash dir is always fresh and
        never touched here, and a trash dir whose owner is
        unknown is held to the longer second threshold, for
        the same reason as a live lock (see _is_abandoned_dir).
        """
        parent = os.path.dirname(self.lock_path)
        prefix = LOCK_DIRNAME + ".gone-"
        try:
            names = os.listdir(parent)
        except OSError:
            return
        for name in names:
            if not name.startswith(prefix):
                continue
            path = os.path.join(parent, name)
            if os.path.isdir(path) and self._is_abandoned_dir(path, stale):
                shutil.rmtree(path, ignore_errors=True)

    def _resolve_lock_timing(self, config):
        """(timeout, stale) with env overrides fully range-checked.

        STATECAT_LOCK_TIMEOUT / STATECAT_LOCK_STALE override
        .statecat/config, which overrides the defaults, but an
        env value gets the same config_range_error bounds as
        `config set` and JSON (lock_timeout 0.1-3600,
        lock_stale 1-86400, finite only). An unparseable,
        non-finite, or out-of-range env value warns once per
        process and falls back to the config value, so a bad
        env var can never make a writer wait forever or break
        a live lock after a fraction of a second.

        The stale > timeout rule is warning-only here: env
        overrides are an operator/test escape hatch, and the
        test suite deliberately uses timeout 5 / stale 1 to
        make stale break quickly. A stale value that is not
        greater than the timeout warns, and the values are
        kept. The strict rule (reject) applies to `config
        set` and to JSON config, in cmd_config / load_config.
        """
        global _lock_timing_warning_printed
        values = {}
        warned = False
        for env_key, key in (
            ("STATECAT_LOCK_TIMEOUT", "lock_timeout"),
            ("STATECAT_LOCK_STALE", "lock_stale"),
        ):
            raw = os.environ.get(env_key)
            if raw is None:
                values[key] = config[key]
                continue
            try:
                value = float(raw)
            except ValueError:
                if not _lock_timing_warning_printed:
                    sys.stderr.write(
                        "warning: ignoring invalid %s %r; using %s\n"
                        % (env_key, raw, config[key])
                    )
                    warned = True
                values[key] = config[key]
                continue
            range_error = config_range_error(key, value)
            if range_error is not None:
                if not _lock_timing_warning_printed:
                    sys.stderr.write(
                        "warning: ignoring out-of-range %s %r (%s); using %s\n"
                        % (env_key, raw, range_error.strip(), config[key])
                    )
                    warned = True
                values[key] = config[key]
                continue
            values[key] = value
        timeout = values["lock_timeout"]
        stale = values["lock_stale"]
        if stale <= timeout and not _lock_timing_warning_printed:
            sys.stderr.write(
                "warning: lock_stale (%s) is not greater than "
                "lock_timeout (%s); a waiter can have its lock "
                "broken as stale\n" % (stale, timeout)
            )
            warned = True
        if warned:
            _lock_timing_warning_printed = True
        return timeout, stale

    def _break_if_abandoned(self, stale, deadline):
        """Remove the lock at lock_path only if it is proved abandoned.

        Returns True when a lock was removed (the caller retries
        mkdir at once), False otherwise.

        The old order -- rename the lock aside, then check its
        owner, then put it back -- left lock_path empty while a
        live owner's lock sat renamed aside, and a third process
        could mkdir the empty path and become a second writer
        (SC-17). Here the abandonment check runs in place, with
        the lock still at its path, so a live owner's lock is
        never moved. Only a lock already proved abandoned is
        renamed, and the renamed copy is deleted only if it is
        the very directory that was checked (same device, inode,
        mtime and owner token).

        The check and the rename are serialised by the break
        guard, so two breakers cannot interleave: without it, a
        second breaker that checked the same abandoned lock could
        rename away a lock a third process had just acquired.
        Nothing else can replace the lock between the check and
        the rename: a new writer's mkdir fails while the path is
        occupied, and a proved-dead owner never releases. The
        one exception is an owner judged unknown after ten times
        the stale limit that was in fact only suspended; the
        identity check then sees a different directory and puts
        it back instead of deleting it.
        """
        statecat_dir = os.path.dirname(self.lock_path)
        guard = _acquire_break_guard(statecat_dir, deadline)
        if guard is None:
            # Another process is breaking or releasing right now.
            return False
        try:
            before = _dir_identity(self.lock_path)
            if before is None:
                return True  # already gone: retry mkdir
            token = self._read_owner_token_from(self.lock_path)
            if not self._is_abandoned_dir(self.lock_path, stale):
                return False
            trash = self._rename_lock_to_trash()
            if trash is None:
                return True
            if (
                _dir_identity(trash) == before
                and self._read_owner_token_from(trash) == token
            ):
                self._delete_trash(trash)
                return True
            # Not the directory that was checked: put it back,
            # never delete it. If the path is taken, it is left
            # aside for stale cleanup (see _restore_trash).
            self._restore_trash(trash)
            return False
        finally:
            _release_break_guard(guard)

    def __enter__(self):
        # Timeout and staleness: STATECAT_LOCK_TIMEOUT / STATECAT_LOCK_STALE
        # (for tests) override .statecat/config, which overrides defaults.
        config = load_config(self.directory)
        timeout, stale = self._resolve_lock_timing(config)
        ensure_dir(os.path.dirname(self.lock_path))
        self._cleanup_orphaned_lock_dirs(stale)
        deadline = time.monotonic() + timeout
        while True:
            try:
                os.mkdir(self.lock_path)
            except FileExistsError:
                # Check the deadline first: a lock that is
                # restored (live owner, or fresh) must not spin
                # the rename/restore loop forever. A stale
                # break is only attempted while time remains.
                if time.monotonic() >= deadline:
                    sys.stderr.write(self._lock_held_message(stale))
                    sys.stderr.write("No files were changed.\n")
                    sys.exit(1)
                if self._lock_age() > stale:
                    if not self._break_if_abandoned(stale, deadline):
                        time.sleep(LOCK_POLL_SECONDS)
                    continue
                time.sleep(LOCK_POLL_SECONDS)
                continue
            except FileNotFoundError:
                ensure_dir(os.path.dirname(self.lock_path))
                continue
            except OSError as exc:
                # No write permission or a read-only filesystem. Every
                # command that reads the state files takes the lock, so
                # say what is needed instead of printing a traceback.
                sys.stderr.write(
                    "error: cannot create the project lock at %s (%s); "
                    "statecat needs write access to .statecat/, even "
                    "for read-only commands.\n"
                    % (self.lock_path, exc.strerror or exc)
                )
                sys.stderr.write("No files were changed.\n")
                sys.exit(1)
            # mkdir succeeded: write the owner file exclusively.
            # If we lost the race in the window between mkdir
            # and the write (another writer replaced our dir),
            # never touch the directory and never write into
            # it; wait and try again.
            if self._write_owner_file():
                self.acquired = True
                self._start_heartbeat(stale)
                return self
            time.sleep(LOCK_POLL_SECONDS)
            continue

    def _write_owner_file(self):
        """Write our owner file, exclusively; False if we lost the race.

        The owner file is created with mode "x", so it fails
        rather than overwriting an owner file another writer
        already placed in this directory. That closes the
        resume-after-delete interleaving: a writer paused
        between mkdir and the owner write, whose directory was
        broken as stale and replaced, must not write its token
        into the new owner's lock. A generic OSError from the
        create itself is different: the directory at lock_path
        may no longer be ours at all -- it may already be a
        replacement writer's lock -- and no check here can
        prove otherwise. A replacement directory is just as
        empty and fresh as our own, and any identity check
        (age, emptiness, owner file) is a separate operation
        from the delete, so the directory could still be
        swapped between the check and the delete. The only
        correct action is to delete nothing: fail cleanly and
        leave the directory for later stale cleanup. The
        conservative cost is that a genuinely own directory
        left behind strands the project until it ages past
        the unknown-owner second threshold (ten times stale),
        because it has no owner file to prove its owner dead;
        a stranded lock is never a deleted live one.
        Returns True on success, False when the file already
        exists or the directory is gone (the caller retries).
        """
        self.owner_token = "%d-%s" % (os.getpid(), os.urandom(16).hex())
        try:
            with open(os.path.join(self.lock_path, "owner"), "x", encoding="utf-8") as handle:
                handle.write("pid=%d time=%s\n" % (os.getpid(), time.strftime("%Y-%m-%dT%H:%M:%S")))
                start = _process_start_time(os.getpid())
                handle.write("start=%s\n" % (repr(start) if start is not None else "unknown"))
                handle.write("token=%s\n" % self.owner_token)
        except FileExistsError:
            return False
        except FileNotFoundError:
            return False
        except OSError:
            # Delete nothing. The directory at lock_path may be
            # a replacement writer's lock, and nothing proves
            # it is still the directory we created, so removing
            # it could delete another writer's lock. Leave it
            # for stale cleanup and fail cleanly; the error
            # message is now literally true.
            sys.stderr.write(
                "error: could not write the lock ownership file in %s; "
                "no files were changed.\n" % self.lock_path
            )
            sys.exit(1)
        self.token_written = True
        return True

    def __exit__(self, exc_type, exc, tb):
        if self.acquired:
            # Stop the heartbeat first: from here on the lock
            # dir must go stale on its own schedule, and the
            # thread must never touch a dir we have renamed
            # aside or handed to a new owner.
            self._stop_heartbeat()
            # Check in place first: if the lock at lock_path is no
            # longer ours (it was broken and a new owner took it),
            # leave it alone. Renaming someone else's lock aside,
            # even briefly, leaves the path empty for a third
            # writer to take while the new owner still believes it
            # holds the lock (SC-17). The in-place check and the
            # rename run under the break guard, so no breaker can
            # swap the lock between them. The renamed copy is then
            # verified again and only deleted when it is still
            # ours; anything else is put back if lock_path is free.
            # A guard that cannot be had within a couple of
            # seconds is skipped rather than hanging the release.
            statecat_dir = os.path.dirname(self.lock_path)
            guard = _acquire_break_guard(statecat_dir, time.monotonic() + 2.0)
            try:
                if self._owns_lock():
                    trash = self._rename_lock_to_trash()
                    if trash is not None:
                        if self._read_owner_token_from(trash) == self.owner_token:
                            self._delete_trash(trash)
                        else:
                            self._restore_trash(trash)
            finally:
                _release_break_guard(guard)
            self.acquired = False
        return False


CONFIG_FILENAME = "config"
CONFIG_KEYS = {
    "stale_days": int,
    "size_lines": int,
    "size_bytes": int,
    "backups_kept": int,
    "lock_timeout": float,
    "lock_stale": float,
}
DEFAULT_CONFIG = {
    "stale_days": STALE_DAYS,
    "size_lines": SIZE_LINE_LIMIT,
    "size_bytes": SIZE_BYTE_LIMIT,
    "backups_kept": BACKUPS_KEPT,
    "lock_timeout": LOCK_TIMEOUT_SECONDS,
    "lock_stale": LOCK_STALE_SECONDS,
}
# Valid ranges for `config set` (inclusive). Values outside these
# are rejected, never silently stored. stale_days 0 is allowed:
# it just flags every unstarred waiting item as stale.
CONFIG_RANGES = {
    "stale_days": (0, 1000000),
    "size_lines": (1, 1000000),
    "size_bytes": (1, 1000000000),
    "backups_kept": (0, 1000),
    "lock_timeout": (0.1, 3600),
    "lock_stale": (1, 86400),
}


def _coerce_config_value(key, raw):
    """Coerce a config value to its declared type, or raise ValueError.

    Integer keys reject fractional values instead of truncating
    them: int(1.9) is 1 in Python, so a JSON {"stale_days": 1.9}
    used to silently become 1. Integral floats (1.0) and
    integral strings ("5", "5.0") are accepted; anything
    fractional, non-finite, or non-numeric raises ValueError.
    Booleans are rejected too (int(True) is 1). Float keys
    take float(raw), so "nan"/"inf" still parse there and are
    caught downstream by config_range_error's finiteness check.
    Env overrides only cover the two float lock keys, so no
    integer truncation can happen on that path.
    """
    caster = CONFIG_KEYS[key]
    if isinstance(raw, bool):
        raise ValueError("a boolean is not a valid value for %s" % key)
    if caster is int:
        if isinstance(raw, float):
            if not math.isfinite(raw) or raw != int(raw):
                raise ValueError(
                    "%r is not an integer value for %s" % (raw, key)
                )
            return int(raw)
        if isinstance(raw, str):
            try:
                return int(raw.strip())
            except ValueError:
                number = float(raw.strip())
                if not math.isfinite(number) or number != int(number):
                    raise ValueError(
                        "%r is not an integer value for %s" % (raw, key)
                    )
                return int(number)
        return int(raw)
    return caster(raw)


def config_range_error(key, value):
    """Return an error string when value is outside its range, else None.

    Non-finite floats are rejected explicitly: NaN passes every
    plain `<` / `>` comparison, so a bare range check would accept
    it, and a NaN lock timeout would make a writer wait forever.
    Booleans are rejected too: int(True) is 1 in Python, so a JSON
    `true` must never silently become a config value.
    """
    if isinstance(value, bool):
        return "error: %s must be a number, not a boolean (got %s)\n" % (
            key,
            value,
        )
    if isinstance(value, float) and not math.isfinite(value):
        return "error: %s must be a finite number (got %s)\n" % (key, value)
    low, high = CONFIG_RANGES[key]
    if value < low or value > high:
        return "error: %s must be between %s and %s (got %s)\n" % (
            key,
            low,
            high,
            value,
        )
    return None


# A malformed .statecat/config is warned about once per process, so a
# command that loads the config several times does not spam stderr.
_config_warnings_printed = False


def config_path(directory):
    return os.path.join(directory, ".statecat", CONFIG_FILENAME)


def load_config(directory):
    """Effective config: defaults, overlaid with .statecat/config (JSON).

    Unknown keys are ignored; values that do not coerce to the right
    type, or are outside their valid range, fall back to their
    default. A missing file means plain defaults. A malformed JSON
    file warns on stderr (once per process) and falls back to
    defaults, instead of silently ignoring the breakage."""
    global _config_warnings_printed
    config = dict(DEFAULT_CONFIG)
    warnings = []
    try:
        with open(config_path(directory), "r", encoding="utf-8-sig") as handle:
            raw = json.load(handle)
    except OSError:
        return config
    except ValueError:
        warnings.append(
            "warning: .statecat/config is not valid JSON; using defaults"
        )
        raw = None
    if raw is not None:
        if not isinstance(raw, dict):
            warnings.append(
                "warning: .statecat/config is not a JSON object; using defaults"
            )
        else:
            for key, caster in CONFIG_KEYS.items():
                if key in raw:
                    if isinstance(raw[key], bool):
                        warnings.append(
                            "warning: ignoring invalid value for %s in "
                            ".statecat/config; using default %s"
                            % (key, config[key])
                        )
                        continue
                    try:
                        value = _coerce_config_value(key, raw[key])
                    except (TypeError, ValueError, OverflowError) as exc:
                        warnings.append(
                            "warning: ignoring invalid value for %s in "
                            ".statecat/config (%s); using default %s"
                            % (key, exc, config[key])
                        )
                        continue
                    range_error = config_range_error(key, value)
                    if range_error is not None:
                        warnings.append(
                            "warning: ignoring out-of-range value for %s "
                            "in .statecat/config (%s); using default %s"
                            % (key, value, config[key])
                        )
                        continue
                    config[key] = value
    # lock_stale must be greater than lock_timeout, or a waiter
    # can have its lock broken as stale while it is still
    # waiting for it. A JSON file that states an inconsistent
    # pair warns and falls back to the defaults for both lock
    # timings, rather than silently accepting the pair.
    if config["lock_stale"] <= config["lock_timeout"]:
        warnings.append(
            "warning: ignoring lock_stale/lock_timeout pair in "
            ".statecat/config (lock_stale %s is not greater than "
            "lock_timeout %s); using defaults %s / %s"
            % (
                config["lock_stale"],
                config["lock_timeout"],
                DEFAULT_CONFIG["lock_timeout"],
                DEFAULT_CONFIG["lock_stale"],
            )
        )
        config["lock_timeout"] = DEFAULT_CONFIG["lock_timeout"]
        config["lock_stale"] = DEFAULT_CONFIG["lock_stale"]
    if warnings and not _config_warnings_printed:
        for warning in warnings:
            sys.stderr.write(warning + "\n")
        _config_warnings_printed = True
    return config


def save_config(directory, config):
    ensure_dir(os.path.dirname(config_path(directory)))
    atomic_write(config_path(directory), [[json.dumps(config, indent=2), "\n"]])


def cmd_config(args):
    directory = require_root()
    if getattr(args, "action", None) == "set":
        key = args.key
        if key not in CONFIG_KEYS:
            sys.stderr.write(
                "error: unknown config key %r; known keys: %s\n"
                % (key, ", ".join(sorted(CONFIG_KEYS)))
            )
            return 1
        try:
            value = _coerce_config_value(key, args.value)
        except (TypeError, ValueError) as exc:
            sys.stderr.write(
                "error: %r is not a valid value for %s (%s)\n"
                % (args.value, key, exc)
            )
            return 1
        range_error = config_range_error(key, value)
        if range_error is not None:
            sys.stderr.write(range_error)
            return 1
        config = load_config(directory)
        # lock_stale must be greater than lock_timeout, or a
        # waiter can have its lock broken as stale while it is
        # still waiting for it. Reject the pair here, with the
        # order in which to fix it: raise lock_stale first
        # before raising lock_timeout, lower lock_timeout
        # first before lowering lock_stale.
        if key == "lock_stale" and value <= config["lock_timeout"]:
            sys.stderr.write(
                "error: lock_stale (%s) must be greater than "
                "lock_timeout (%s); lower lock_timeout first "
                "or raise lock_stale\n" % (value, config["lock_timeout"])
            )
            return 1
        if key == "lock_timeout" and value >= config["lock_stale"]:
            sys.stderr.write(
                "error: lock_timeout (%s) must be less than "
                "lock_stale (%s); raise lock_stale first or "
                "lower lock_timeout\n" % (value, config["lock_stale"])
            )
            return 1
        config[key] = value
        # Keep keys this version does not know (from a newer StateCat,
        # say) instead of silently dropping them from the file.
        try:
            with open(config_path(directory), "r", encoding="utf-8-sig") as handle:
                existing = json.load(handle)
        except (OSError, ValueError):
            existing = None
        if isinstance(existing, dict):
            existing.update(config)
            config = existing
        save_config(directory, config)
        print("set %s = %s" % (key, value))
        return 0
    print(json.dumps(load_config(directory), indent=2))
    return 0


def list_snapshots(directory):
    """Return [(name, kind, path)] sorted oldest first.

    kind is 'pre-write' or 'safety'. Safety snapshots are named
    'safety-<timestamp>' and are never the default restore target.
    """
    root = backup_root(directory)
    result = []
    try:
        names = os.listdir(root)
    except OSError:
        return result
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            continue
        if name.startswith("safety-"):
            result.append((name, "safety", path))
        else:
            result.append((name, "pre-write", path))
    # Oldest first by the timestamp in the name, so a safety snapshot
    # sorts between the pre-write snapshots taken before and after it.
    result.sort(key=lambda item: (_snapshot_stamp(item[0]), item[0]))
    return result


def _snapshot_stamp(name):
    """The timestamp part of a snapshot name: 'safety-<stamp>' or
    '<stamp>'. The stamp is fixed-width, so it sorts as text."""
    return name[len("safety-"):] if name.startswith("safety-") else name


def prune_snapshots(directory):
    """Keep at most the configured number of snapshots in total,
    counting safety snapshots.

    The most recent pre-write snapshot is never pruned, so the
    restore default always remains available.
    """
    keep = load_config(directory)["backups_kept"]
    snapshots = list_snapshots(directory)
    if len(snapshots) <= keep:
        return
    pre_write = [item for item in snapshots if item[1] == "pre-write"]
    latest_pre = pre_write[-1] if pre_write else None
    excess = len(snapshots) - keep
    deleted = 0
    # list_snapshots is oldest first by the timestamp in each name.
    # Folder mtimes are not used: copying or unpacking a project
    # resets them, and the oldest snapshot must still go first.
    for snapshot in snapshots:
        if deleted >= excess:
            break
        if snapshot == latest_pre:
            continue
        shutil.rmtree(snapshot[2], ignore_errors=True)
        deleted += 1


def take_snapshot(directory, kind):
    """Copy both state files into one timestamped snapshot folder."""
    from datetime import datetime

    root = backup_root(directory)
    ensure_dir(root)
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S%f")
    name = ("safety-" + stamp) if kind == "safety" else stamp
    path = os.path.join(root, name)
    os.makedirs(path)
    for filename in (STATE, ARCHIVE):
        source = os.path.join(directory, filename)
        if os.path.exists(source):
            dest = os.path.join(path, filename)
            with open(source, "rb") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            # A backup of a restrictive file stays restrictive:
            # copy the source's permission bits instead of
            # leaving the umask default on the copy.
            try:
                os.chmod(dest, os.stat(source).st_mode & 0o777)
            except OSError:
                pass
    prune_snapshots(directory)
    return name


def validate_or_fail(state, archive):
    problems = structural_problems(state, archive)
    if problems:
        for problem in problems:
            sys.stderr.write("error: %s\n" % problem)
        sys.stderr.write("No files were changed. Fix the problem line or run statecat restore.\n")
        sys.exit(1)


def find_project_root(start=None):
    """Walk up from start (default cwd) until STATE.md is found."""
    directory = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.exists(os.path.join(directory, STATE)):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def find_restore_root(start=None):
    """Walk up until STATE.md or .statecat/backups is found."""
    directory = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.exists(os.path.join(directory, STATE)) or os.path.isdir(
            os.path.join(directory, BACKUP_ROOT)
        ):
            return directory
        parent = os.path.dirname(directory)
        if parent == directory:
            return None
        directory = parent


def require_root():
    """Return the project root for this command, or exit cleanly."""
    root = find_project_root()
    if root is None:
        sys.stderr.write(
            "error: no %s found in this folder or any parent folder.\n" % STATE
        )
        sys.stderr.write(
            "Run statecat init in your project root; "
            "do not create a second %s in a subfolder.\n" % STATE
        )
        sys.exit(1)
    return root


def reject_newlines(text, label="item text"):
    """Reject \n / \r in item text before any snapshot or write."""
    if text is not None and ("\n" in text or "\r" in text):
        sys.stderr.write(
            "error: %s must be a single line; newlines are not allowed.\n" % label
        )
        sys.stderr.write("No files were changed and no backup was taken.\n")
        sys.exit(1)


def reject_control_chars(text, label="project name"):
    """Reject \r, \n, and other control characters in text that
    is interpolated into Markdown. A newline in a project name
    would become real file structure (headings, fake items), so
    it is refused here instead of written. Control characters
    are any code point below 0x20 or 0x7f (DEL)."""
    if text is not None and any(
        ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text
    ):
        sys.stderr.write(
            "error: %s must be a single line without control "
            "characters (no newlines, carriage returns, or "
            "other control codes).\n" % label
        )
        sys.stderr.write("No files were changed and no backup was taken.\n")
        sys.exit(1)


def template_state(project, counter_ids=False):
    """A new STATE.md. Random IDs unless counter_ids is set: then it
    keeps the v1 "> Last ID used:" line, which is what makes a file
    hand out #1, #2, ... (see StateFile.counter_mode)."""
    header = [
        "# Project: %s" % project,
        "> About: %s project state." % project,
        "> Purpose: Keep the current truth about this project in one file.",
        "> Key paths: STATE.md, STATE-ARCHIVE.md, .statecat/backups/",
    ]
    if counter_ids:
        header.append("> Last ID used: #0")
    return header + [
        "",
        "## Decided",
        "",
        "## Open",
        "",
        "## Waiting on human",
        "",
        "## Waiting on others",
        "",
        "## Parked",
        "",
    ]


ARCHIVE_COUNTER_NOTE = "> Last ID used is stored in STATE.md only."
ARCHIVE_RANDOM_NOTE = "> Item IDs are random (like #sc-7f3a), so git branches never clash."


def template_archive(project, counter_ids=False):
    return [
        "# Project: %s Archive" % project,
        "> Archive for %s. Items here are not part of the one-read load." % project,
        ARCHIVE_COUNTER_NOTE if counter_ids else ARCHIVE_RANDOM_NOTE,
        "",
        "## Archived",
        "",
    ]


def lines_from_contents(contents, ending="\n"):
    return [[content, ending] for content in contents]


POINTER_LINE = (
    "Read STATE.md first, then run python3 statecat.py check "
    "(py statecat.py check on Windows if python3 is not found), "
    "before asking about or working on this project."
)
# Earlier pointer wordings, recognised so install upgrades them in
# place instead of adding a second line, and uninstall removes them.
LEGACY_POINTER_LINES = (
    "Read STATE.md first, then run python3 statecat.py check, "
    "before asking about or working on this project.",
)
POINTER_FILES = ("AGENTS.md", "CLAUDE.md")
POINTER_CREATED_HEADER = "# Project instructions\n\n"


# Where uninstall may delete an AGENTS.md: only one StateCat itself
# created. The name of the file init / pointer --install created is
# recorded here, under .statecat/, so a user's own file that happens
# to hold just the same header and the pointer is never deleted.
POINTER_CREATED_MARKER = "pointer-created"


def is_pointer_line(content):
    stripped = content.lstrip("﻿").strip()
    return stripped == POINTER_LINE or stripped in LEGACY_POINTER_LINES


def _pointer_line_indices(lines):
    """Indices of real pointer lines: a whole line holding exactly a
    pointer wording, outside fenced code. A pointer quoted inside a
    sentence or shown in a code block is documentation, not the
    pointer, so install must not treat it as already installed and
    uninstall must not remove it (SC-13)."""
    fences = FenceTracker()
    found = []
    for index, line in enumerate(lines):
        if fences.step(line.rstrip("\r\n")):
            continue
        if is_pointer_line(line):
            found.append(index)
    return found


def _resolves_inside(directory, path):
    """True when path, with every symlink resolved, is inside directory."""
    root = os.path.normcase(os.path.realpath(directory))
    target = os.path.normcase(os.path.realpath(path))
    return target == root or target.startswith(root.rstrip(os.sep) + os.sep)


def _outside_project_error(directory, path):
    """Error text when writing path would leave the project, else None.

    Hook, pointer and .gitignore writes follow symlinks, so a
    symlinked .claude/, settings.json, AGENTS.md, CLAUDE.md or
    .gitignore that points outside the project would make StateCat
    rewrite a file it has no business touching (SC-11). A link that
    stays inside the project (CLAUDE.md -> AGENTS.md) is fine."""
    if _resolves_inside(directory, path):
        return None
    return (
        "%s resolves to %s, outside this project; refusing to write "
        "through a link that leaves the project. Nothing was changed."
        % (os.path.relpath(path, directory), os.path.realpath(path))
    )


def _read_bytes_if_exists(path):
    """File bytes, or None when the file does not exist. Other read
    errors (a folder in its place, no permission) raise OSError."""
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except FileNotFoundError:
        return None


def _write_if_unchanged(path, expected, data):
    """Atomically replace path with data, but only if its bytes are
    still `expected` (None: it must still not exist). Returns an
    error message, or None on success.

    The StateCat lock keeps two StateCat processes apart, but an
    editor or Claude Code itself can change these files at any time.
    Re-reading just before the replace turns a lost update into a
    clean refusal (SC-08). The re-read and the replace are still two
    steps, so a change landing between them is not caught; the
    window is a single read."""
    try:
        current = _read_bytes_if_exists(path)
    except OSError as exc:
        return "could not re-read %s before writing (%s); nothing was written" % (path, exc)
    if current != expected:
        return (
            "%s changed while StateCat was updating it; nothing was "
            "written. Run the command again." % path
        )
    try:
        atomic_write_bytes(path, data)
    except OSError as exc:
        return "could not write %s: %s" % (path, exc)
    return None


def _record_created_pointer_file(directory, name):
    path = os.path.join(directory, ".statecat", POINTER_CREATED_MARKER)
    try:
        ensure_dir(os.path.dirname(path))
        atomic_write_bytes(path, (name + "\n").encode("utf-8"))
    except OSError:
        # Not fatal: without the marker, uninstall just keeps the file.
        pass


def _created_pointer_file(directory):
    path = os.path.join(directory, ".statecat", POINTER_CREATED_MARKER)
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read().strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def _forget_created_pointer_file(directory):
    try:
        os.unlink(os.path.join(directory, ".statecat", POINTER_CREATED_MARKER))
    except OSError:
        pass


def install_pointer(directory, create=True):
    """Add the read-first pointer line to the project's agent
    instructions file (AGENTS.md, else CLAUDE.md), creating AGENTS.md
    when neither exists and create is true.

    Returns (message, ok): message is a short description of what
    happened, or None when nothing was done; ok is False when the
    pointer could not be installed (the reason is already on stderr)."""
    target = None
    for name in POINTER_FILES:
        path = os.path.join(directory, name)
        if os.path.isfile(path):
            target = path
            break
    if target is None:
        if not create:
            return None, True
        target = os.path.join(directory, "AGENTS.md")
        error = _outside_project_error(directory, target)
        if error is None:
            data = ("%s%s\n" % (POINTER_CREATED_HEADER, POINTER_LINE)).encode("utf-8")
            error = _write_if_unchanged(target, None, data)
        if error:
            sys.stderr.write("warning: could not create AGENTS.md: %s\n" % error)
            return None, False
        _record_created_pointer_file(directory, "AGENTS.md")
        return "created AGENTS.md with pointer", True
    name = os.path.basename(target)
    error = _outside_project_error(directory, target)
    if error:
        sys.stderr.write("warning: %s\n" % error)
        return None, False
    try:
        raw = _read_bytes_if_exists(target)
        # Plain utf-8, not utf-8-sig: a BOM stays in the text as
        # U+FEFF, so writing the text back keeps it.
        content = (raw or b"").decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        sys.stderr.write("warning: could not read %s: %s\n" % (target, exc))
        return None, False
    lines = content.splitlines(True)
    found = _pointer_line_indices(lines)
    if any(lines[index].lstrip("﻿").strip() == POINTER_LINE for index in found):
        return "pointer already in %s" % name, True
    if found:
        # An older wording: replace just the wording, keeping the
        # line's indentation and line ending.
        index = found[0]
        old = lines[index].lstrip("﻿").strip()
        lines[index] = lines[index].replace(old, POINTER_LINE, 1)
        message = "updated pointer in %s" % name
    else:
        newline = "\r\n" if "\r\n" in content else "\n"
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += newline
        lines.append(POINTER_LINE + newline)
        message = "added pointer to %s" % name
    error = _write_if_unchanged(target, raw, "".join(lines).encode("utf-8"))
    if error:
        sys.stderr.write("warning: could not update %s: %s\n" % (name, error))
        return None, False
    return message, True


def ensure_gitignore(directory):
    """Make sure .statecat/ is gitignored, so paired backups are never
    committed. Creates .gitignore when there is none. Returns a short
    message, or None when nothing was done."""
    path = os.path.join(directory, ".gitignore")
    error = _outside_project_error(directory, path)
    if error:
        sys.stderr.write("warning: could not update .gitignore: %s\n" % error)
        return None
    try:
        if os.path.isfile(path):
            # Bytes, not text: only our own ASCII line is added, so a
            # .gitignore in another encoding must not stop init (it
            # used to crash with UnicodeDecodeError after the state
            # files were already created).
            with open(path, "rb") as handle:
                content = handle.read()
            ignored = (b".statecat/", b".statecat", b"/.statecat/", b"/.statecat")
            if any(line.strip() in ignored for line in content.splitlines()):
                return ".statecat/ already in .gitignore"
            newline = b"\r\n" if b"\r\n" in content else b"\n"
            with open(path, "ab") as handle:
                if content and not content.endswith((b"\n", b"\r")):
                    handle.write(newline)
                handle.write(b".statecat/" + newline)
            return "added .statecat/ to .gitignore"
        with open(path, "wb") as handle:
            handle.write(b".statecat/\n")
        return "created .gitignore with .statecat/"
    except OSError as exc:
        sys.stderr.write("warning: could not update .gitignore: %s\n" % exc)
        return None


GITATTRIBUTES_LINES = (b"/STATE.md merge=union", b"/STATE-ARCHIVE.md merge=union")


def ensure_gitattributes(directory):
    """Mark the state files merge=union in .gitattributes, so two git
    branches that each add items merge without a conflict: git keeps
    both sides' lines. Every item is one line with a random ID, so the
    union is almost always right, and check reports what is not (an
    ID kept twice). Returns a short message, or None."""
    path = os.path.join(directory, ".gitattributes")
    error = _outside_project_error(directory, path)
    if error:
        sys.stderr.write("warning: could not update .gitattributes: %s\n" % error)
        return None
    try:
        content = b""
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                content = handle.read()
        present = set(line.strip() for line in content.splitlines())
        missing = [line for line in GITATTRIBUTES_LINES if line not in present]
        if not missing:
            return "state files already merge=union in .gitattributes"
        newline = b"\r\n" if b"\r\n" in content else b"\n"
        with open(path, "ab") as handle:
            if content and not content.endswith((b"\n", b"\r")):
                handle.write(newline)
            for line in missing:
                handle.write(line + newline)
        if content:
            return "added merge=union for the state files to .gitattributes"
        return "created .gitattributes with merge=union for the state files"
    except OSError as exc:
        sys.stderr.write("warning: could not update .gitattributes: %s\n" % exc)
        return None


# init --migrate keeps every old counter ID's new name at the top of
# the archive, one "> ID map:" line each, so "#4" in an old commit,
# note or chat still resolves.
ID_MAP_PREFIX = "> ID map: "
ID_MAP_RE = re.compile(r"^> ID map: #([0-9]+) -> #(sc-[0-9a-hjkmnp-tv-z]{4,12})\s*$")


def legacy_id_map(archive):
    """{old counter ID: new random ID} from an archive's ID map lines."""
    mapping = {}
    for content, _ending in archive.lines:
        match = ID_MAP_RE.match(content)
        if match:
            old = _bounded_id(match.group(1))
            if old is not None:
                mapping[old] = match.group(2)
    return mapping


def _rename_references(content, mapping):
    """Rewrite "#N" mentions of renamed IDs inside one line of item
    text. v1 already reads any #N in an item as a reference to that
    item (see dangling_references), so they are renamed with it."""
    def replace(match):
        old = _bounded_id(match.group(1))
        return "#%s" % mapping[old] if old in mapping else match.group(0)
    return re.sub(r"(?<![0-9A-Za-z_#])#([0-9]{1,%d})\b" % MAX_ID_DIGITS, replace, content)


def cmd_migrate(directory):
    """init --migrate: give every counter ID a random ID, keep the
    old-to-new map in the archive, drop the Last ID used line, and add
    the merge=union rule. Snapshots first, like every other writer."""
    state, archive = read_state_and_archive(directory)
    problems = structural_problems(state, archive)
    if problems:
        for problem in problems:
            print("problem: %s" % problem)
        sys.stderr.write("error: fix the structural problems before migrating.\n")
        return 1
    old_ids = [item_id for parsed in (state, archive) for item_id in parsed.all_ids() if isinstance(item_id, int)]
    if not state.counter_mode and not old_ids:
        print("%s already uses random IDs; nothing to migrate" % STATE)
        message = ensure_gitattributes(directory)
        if message:
            print(message)
        return 0
    used = present_ids(state, archive) | ledger_ids(directory)
    mapping = dict(legacy_id_map(archive))
    for old in sorted(set(old_ids)):
        if old not in mapping:
            mapping[old] = new_random_id(used | set(mapping.values()))
    take_snapshot(directory, "pre-write")
    for parsed in (state, archive):
        for item in parsed.items:
            if isinstance(item.item_id, int):
                item.item_id = mapping[item.item_id]
            item.text = _rename_references(item.text, mapping)
            parsed.lines[item.line_index][0] = item.render()
            for index in item.continuation_indices:
                parsed.lines[index][0] = _rename_references(parsed.lines[index][0], mapping)
    # Drop every "> Last ID used:" line: without one, the file hands
    # out random IDs from now on.
    drop = set(state.duplicate_last_id)
    for index in (state.last_id_index, state.malformed_last_id_index):
        if index is not None:
            drop.add(index)
    state.lines = [line for index, line in enumerate(state.lines) if index not in drop]
    # The archive: swap the header note and add the ID map lines
    # after the "> " header, before the first section.
    ending = archive.dominant_ending()
    existing = set(content for content, _ending in archive.lines if ID_MAP_RE.match(content))
    new_map_lines = [
        ["%s#%d -> #%s" % (ID_MAP_PREFIX, old, new), ending]
        for old, new in sorted(mapping.items())
        if "%s#%d -> #%s" % (ID_MAP_PREFIX, old, new) not in existing
    ]
    insert_at = 0
    for index, (content, _ending) in enumerate(archive.lines):
        if content == ARCHIVE_COUNTER_NOTE:
            archive.lines[index][0] = ARCHIVE_RANDOM_NOTE
        if content.startswith("> "):
            insert_at = index + 1
        elif content.startswith("## "):
            break
    archive.lines[insert_at:insert_at] = new_map_lines
    atomic_write_pair(directory, [
        (STATE, b"".join((content + line_ending).encode("utf-8") for content, line_ending in state.lines)),
        (ARCHIVE, b"".join((content + line_ending).encode("utf-8") for content, line_ending in archive.lines)),
    ])
    # Carry the local ID records over to the new names, so check does
    # not report every old ID as missing.
    renamed = {old: new for old, new in mapping.items() if old in set(old_ids)}
    receipt = read_check_receipt(directory)
    if receipt is not None and isinstance(receipt.get("seen_ids"), list):
        receipt["seen_ids"] = sorted(
            set(renamed.get(value, value) for value in receipt["seen_ids"] if is_item_id(value)),
            key=id_key,
        )
        receipt["last_id"] = None
        try:
            atomic_write_bytes(os.path.join(directory, CHECK_RECEIPT), (json.dumps(receipt, indent=2) + "\n").encode("utf-8"))
        except OSError as exc:
            sys.stderr.write("note: could not update %s (%s)\n" % (CHECK_RECEIPT, exc.strerror or exc))
    if renamed and os.path.exists(os.path.join(directory, LEDGER_HISTORY)):
        append_jsonl(directory, LEDGER_HISTORY, {
            "time": _now_iso(), "event": "accepted", "ids": sorted(renamed), "agent": agent_id(),
            "because": "renamed to random IDs by init --migrate",
        })
        append_jsonl(directory, LEDGER_HISTORY, {"time": _now_iso(), "event": "seen", "ids": sorted(renamed.values())})
    record = load_confidence_record(directory)
    if any(key in renamed for key in record):
        save_confidence_record(directory, {renamed.get(key, key): value for key, value in record.items()})
    print("migrated %d item ID(s) to random IDs; the old-to-new map is at the top of %s" % (len(renamed), ARCHIVE))
    if drop:
        print("removed the Last ID used line from %s" % STATE)
    message = ensure_gitattributes(directory)
    if message:
        print(message)
    if os.path.exists(os.path.join(directory, RECEIPTS)):
        print("note: receipts and verifications in .statecat/ still name the old IDs")
    return 0


def init_refusal(directory):
    """Why init must not run in `directory`, as an error line, or None
    when it may. main() asks before taking the lock, because the lock
    creates .statecat/ and a refused init must leave nothing behind;
    cmd_init asks again under the lock, for two inits racing."""
    parent_root = find_project_root(os.path.dirname(os.path.abspath(directory)))
    if parent_root is not None:
        return (
            "error: %s already exists in parent project root %s; "
            "refusing to create a second state file. "
            "Use that project root instead.\n" % (STATE, parent_root)
        )
    if os.path.exists(os.path.join(directory, STATE)) or os.path.exists(
        os.path.join(directory, ARCHIVE)
    ):
        return "error: %s or %s already exists; refusing to overwrite.\n" % (STATE, ARCHIVE)
    return None


def cmd_init(args):
    if getattr(args, "migrate", False):
        return cmd_migrate(require_root())
    directory = os.getcwd()
    refusal = init_refusal(directory)
    if refusal is not None:
        sys.stderr.write(refusal)
        return 1
    state_path = os.path.join(directory, STATE)
    archive_path = os.path.join(directory, ARCHIVE)
    # A blank name falls back like an omitted one, instead of writing
    # an empty "# Project:" header.
    project = (args.project or "").strip() or os.path.basename(os.path.abspath(directory)) or "My Project"
    # A newline or control character in the project name would
    # be interpolated into STATE.md as real file structure, so
    # it is refused before anything is written.
    reject_control_chars(project, "project name")
    ensure_dir(backup_root(directory))
    counter_ids = getattr(args, "counter_ids", False)
    atomic_write(state_path, lines_from_contents(template_state(project, counter_ids)))
    atomic_write(archive_path, lines_from_contents(template_archive(project, counter_ids)))
    print("created %s" % STATE)
    print("created %s" % ARCHIVE)
    if not getattr(args, "no_pointer", False):
        # A pointer that could not be installed is a warning here,
        # not a failure: the state files were created.
        message, _ok = install_pointer(directory)
        if message:
            print(message)
    if not getattr(args, "no_gitignore", False):
        message = ensure_gitignore(directory)
        if message:
            print(message)
        if not counter_ids:
            # Union merge only suits random IDs: two counter-ID
            # branches would both keep their own "#1" lines.
            message = ensure_gitattributes(directory)
            if message:
                print(message)
    return 0


def uninstall_pointer(directory):
    """Remove every pointer line (current or legacy wording) from
    AGENTS.md and CLAUDE.md.

    A file is deleted only when StateCat recorded creating it and it
    is left holding only the header StateCat wrote (SC-12); a file
    the user made is kept, even if it now holds just that header.
    Returns (messages, ok): ok is False when any file could not be
    read or written (the reason is already on stderr), so the
    command can exit non-zero instead of claiming success (SC-19)."""
    messages = []
    ok = True
    created = _created_pointer_file(directory)
    for name in POINTER_FILES:
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        error = _outside_project_error(directory, path)
        if error:
            sys.stderr.write("warning: %s\n" % error)
            ok = False
            continue
        try:
            raw = _read_bytes_if_exists(path)
            text = (raw or b"").decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            sys.stderr.write("warning: could not read %s: %s\n" % (path, exc))
            ok = False
            continue
        bom = ""
        if text.startswith("﻿"):
            bom, text = "﻿", text[1:]
        lines = text.splitlines(True)
        drop = set(_pointer_line_indices(lines))
        if not drop:
            continue
        remaining = "".join(line for index, line in enumerate(lines) if index not in drop)
        header_only = remaining.replace("\r\n", "\n") in (
            POINTER_CREATED_HEADER, POINTER_CREATED_HEADER.rstrip("\n") + "\n"
        )
        if header_only and created == name:
            try:
                if _read_bytes_if_exists(path) != raw:
                    raise OSError("it changed while StateCat was updating it")
                os.unlink(path)
            except OSError as exc:
                sys.stderr.write("warning: could not remove %s: %s\n" % (name, exc))
                ok = False
                continue
            _forget_created_pointer_file(directory)
            messages.append("removed %s (StateCat created it and it held only the pointer)" % name)
            continue
        error = _write_if_unchanged(path, raw, (bom + remaining).encode("utf-8"))
        if error:
            sys.stderr.write("warning: could not update %s: %s\n" % (name, error))
            ok = False
            continue
        if header_only:
            messages.append("removed pointer from %s (kept the file: StateCat did not create it)" % name)
        else:
            messages.append("removed pointer from %s" % name)
    return messages, ok


def cmd_pointer(args):
    # Like the other commands, act on the project root when run from
    # a subfolder, not on a new AGENTS.md in the subfolder.
    directory = find_project_root() or os.getcwd()
    if getattr(args, "install", False):
        message, ok = install_pointer(directory)
        if message:
            print(message)
        return 0 if ok else 1
    if getattr(args, "uninstall", False):
        messages, ok = uninstall_pointer(directory)
        for message in messages:
            print(message)
        if not messages and ok:
            print("no pointer found in %s" % " or ".join(POINTER_FILES))
        return 0 if ok else 1
    print(POINTER_LINE)
    return 0


# Claude Code SessionStart hook. It runs in a POSIX shell (Git Bash on
# Windows). With statecat.py in the project root it uses the first of
# python3, py, python that is really Python 3.8 or newer: on Windows
# python3 is often a Microsoft Store stub, and an old Python 2 or 3.7
# runs an empty program fine but cannot run StateCat (SC-16). Without
# statecat.py (installed with pip) it runs the installed statecat
# command. show and check run separately, so a failed show no longer
# skips check, and any failure is reported in the hook's own output
# (SC-10). The hook still exits 0 on purpose: Claude Code adds a
# SessionStart hook's stdout to the session only on exit 0, so that
# is the way the agent actually sees "show failed"; a non-zero exit
# would hide the message from the agent instead.
HOOK_COMMAND = (
    'cd "$CLAUDE_PROJECT_DIR" || { echo "statecat hook: could not cd to the project folder"; exit 0; }; '
    "if [ -f statecat.py ]; then S=; for P in python3 py python; do "
    "if $P -c 'import sys; sys.exit(sys.version_info < (3, 8))' 2>/dev/null; "
    'then S="$P statecat.py"; break; fi; done; '
    '[ -n "$S" ] || { echo "statecat hook: no Python 3.8+ found (tried python3, py, python)"; exit 0; }; '
    "else S=statecat; fi; "
    '$S show 2>&1 || echo "statecat hook: show failed (exit $?); STATE.md was not loaded"; '
    '$S check 2>&1 || echo "statecat hook: check failed or reported problems (exit $?)"; '
    "exit 0"
)
HOOK_SETTINGS = os.path.join(".claude", "settings.json")


def hook_entry():
    return {"hooks": [{"type": "command", "command": HOOK_COMMAND}]}


# Every hook command StateCat has ever written or documented, matched
# exactly (after trimming surrounding whitespace) so install can
# upgrade them and uninstall can remove them. Recognition is never by
# substring: a user's own command or wrapper that happens to contain
# "statecat.py show" and "statecat.py check" is theirs, and install
# must not replace it nor uninstall delete it (SC-09). Add the old
# HOOK_COMMAND here whenever HOOK_COMMAND changes.
LEGACY_HOOK_COMMANDS = (
    # 1.3.0 hook --install, with the installed-command fallback.
    'cd "$CLAUDE_PROJECT_DIR" && { if [ -f statecat.py ]; then '
    "P=python3; $P -c '' 2>/dev/null || P=py; $P -c '' 2>/dev/null || P=python; "
    'S="$P statecat.py"; else S=statecat; fi; '
    "$S show && $S check; }; exit 0",
    # hook --install before the installed-command fallback.
    'cd "$CLAUDE_PROJECT_DIR" && { P=python3; $P -c \'\' 2>/dev/null || P=py; '
    "$P -c '' 2>/dev/null || P=python; "
    "$P statecat.py show && $P statecat.py check; }; exit 0",
    # The manual entry from the setup instructions, for statecat
    # versions without a hook command.
    'cd "$CLAUDE_PROJECT_DIR" && python3 statecat.py show && python3 statecat.py check; exit 0',
)


def is_statecat_hook(hook):
    """True only for a hook whose command is exactly one StateCat wrote."""
    command = hook.get("command") if isinstance(hook, dict) else None
    if not isinstance(command, str):
        return False
    command = command.strip()
    return command == HOOK_COMMAND or command in LEGACY_HOOK_COMMANDS


def parse_hook_settings(path, raw):
    """Return (settings, error) from the file's bytes (None: missing,
    which gives {}). Anything that is not a JSON object with an object
    'hooks' and a list 'SessionStart' is an error, so a file we cannot
    safely merge into is never overwritten."""
    if raw is None:
        return {}, None
    try:
        settings = json.loads(raw.decode("utf-8-sig"))
    except ValueError as exc:
        return None, "%s is not valid JSON (%s); fix it by hand, nothing was changed" % (path, exc)
    if not isinstance(settings, dict):
        return None, "%s is not a JSON object; nothing was changed" % path
    hooks = settings.get("hooks", {})
    if not isinstance(hooks, dict):
        return None, "'hooks' in %s is not an object; nothing was changed" % path
    if not isinstance(hooks.get("SessionStart", []), list):
        return None, "'hooks.SessionStart' in %s is not a list; nothing was changed" % path
    return settings, None


def dump_hook_settings(settings, raw):
    """Serialise settings in the existing file's own style, so a hook
    change is a small diff instead of a rewrite of the whole file
    (SC-20): the same indent (spaces or a tab, or one line), line
    endings, final newline, BOM, and non-ASCII characters kept as
    they are rather than escaped. Key order is kept by json itself.
    A new file gets two-space indentation. Layout json cannot
    express -- a short array kept on one line, aligned values, extra
    blank lines -- is still normalised."""
    text = raw.decode("utf-8", "replace") if raw is not None else ""
    bom = text.startswith("﻿")
    body = text[1:] if bom else text
    newline = "\r\n" if "\r\n" in body else "\n"
    indent = 2
    match = re.search(r"\n([ \t]+)\S", body)
    if match:
        whitespace = match.group(1)
        indent = "\t" if whitespace.startswith("\t") else len(whitespace)
    elif body.strip() and "\n" not in body.strip():
        indent = None
    ensure_ascii = "\\u" in body and not any(ord(char) > 127 for char in body)
    out = json.dumps(settings, indent=indent, ensure_ascii=ensure_ascii)
    if body.endswith("\n") or not body:
        out += "\n"
    out = out.replace("\n", newline)
    return (("﻿" if bom else "") + out).encode("utf-8")


def _remove_hooks(settings, pairs):
    """Remove (group, hook) pairs; drop only groups this emptied, never
    ones the user left empty, and then empty SessionStart / hooks."""
    emptied = []
    for group, hook in pairs:
        group["hooks"] = [item for item in group["hooks"] if item is not hook]
        if not group["hooks"]:
            emptied.append(group)
    hooks = settings["hooks"]
    hooks["SessionStart"] = [
        group for group in hooks["SessionStart"]
        if not any(group is empty for empty in emptied)
    ]
    if not hooks["SessionStart"]:
        del hooks["SessionStart"]
    if not hooks:
        del settings["hooks"]


def cmd_hook(args):
    if not (args.install or args.uninstall):
        print(json.dumps({"hooks": {"SessionStart": [hook_entry()]}}, indent=2))
        return 0
    directory = find_project_root() or os.getcwd()
    path = os.path.join(directory, HOOK_SETTINGS)
    error = _outside_project_error(directory, path)
    if error:
        sys.stderr.write("error: %s\n" % error)
        return 1
    try:
        raw = _read_bytes_if_exists(path)
    except OSError as exc:
        sys.stderr.write("error: could not read %s (%s); nothing was changed\n" % (path, exc))
        return 1
    settings, error = parse_hook_settings(path, raw)
    if error:
        sys.stderr.write("error: %s\n" % error)
        return 1
    groups = settings.get("hooks", {}).get("SessionStart", [])
    found = [
        (group, hook)
        for group in groups if isinstance(group, dict) and isinstance(group.get("hooks"), list)
        for hook in group["hooks"] if is_statecat_hook(hook)
    ]
    if args.install:
        current = [pair for pair in found if pair[1]["command"].strip() == HOOK_COMMAND]
        if current:
            # Keep the first current hook; drop duplicates and older
            # StateCat hooks left beside it, so two StateCat hooks
            # never both run (SC-15).
            keep = current[0][1]
            extra = [pair for pair in found if pair[1] is not keep]
            if not extra:
                print("SessionStart hook already in %s" % HOOK_SETTINGS)
                return 0
            _remove_hooks(settings, extra)
            message = "removed %d duplicate or older StateCat hook(s) from %s" % (len(extra), HOOK_SETTINGS)
        elif found:
            # An older StateCat command: upgrade the first, drop the rest.
            found[0][1]["command"] = HOOK_COMMAND
            if found[1:]:
                _remove_hooks(settings, found[1:])
            message = "updated SessionStart hook in %s" % HOOK_SETTINGS
        else:
            settings.setdefault("hooks", {}).setdefault("SessionStart", []).append(hook_entry())
            message = "added SessionStart hook to %s" % HOOK_SETTINGS
    else:
        if not found:
            print("no StateCat SessionStart hook in %s" % HOOK_SETTINGS)
            return 0
        _remove_hooks(settings, found)
        message = "removed SessionStart hook from %s" % HOOK_SETTINGS
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
    except OSError as exc:
        sys.stderr.write("error: could not create %s: %s\n" % (os.path.dirname(path), exc))
        return 1
    error = _write_if_unchanged(path, raw, dump_hook_settings(settings, raw))
    if error:
        sys.stderr.write("error: %s\n" % error)
        return 1
    print(message)
    return 0


def project_name(state):
    """Project name from the '# Project: X' header line, or None."""
    for content, _ending in state.lines:
        if content.startswith("# Project:"):
            return content.split(":", 1)[1].strip() or None
    return None


def item_to_dict(item, parsed=None):
    data = {
        "id": item.item_id,
        "date": item.item_date,
        "starred": item.starred,
        "text": item.text,
    }
    if parsed is not None:
        # Hand-wrapped lines, stripped, so JSON readers see the whole item.
        data["continuation"] = [parsed.lines[index][0].strip() for index in item.continuation_indices]
    if item.bucket in WAITING_BUCKETS:
        data["review"] = item.review_date
        data["resolves_when"] = item.has_resolves_when
        data["rechecks"] = recheck_count(parsed, item) if parsed is not None else 0
    if parsed is not None:
        data["challenge"] = challenge_of(parsed, item)
        confidence = confidence_of(parsed, item)
        data["confidence"] = {"state": confidence["state"], "value": confidence["value"]}
        data["validity"], data["provenance"] = validity_of(parsed, item)
    return data


def cmd_show(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    if getattr(args, "json", False):
        buckets = [args.bucket] if args.bucket else list(BUCKETS)
        if args.bucket:
            bucket = BUCKET_ALIASES.get(args.bucket.strip().lower())
            if bucket is None:
                sys.stderr.write(unknown_bucket_message(args.bucket))
                return 1
            buckets = [bucket]
        reads = last_reads(directory)
        origins = item_origins(directory)
        shown = [item for item in state.items if item.bucket in buckets]
        listed = {}
        for item in shown:
            entry = item_to_dict(item, state)
            # The previous recorded read, or null: no read through the
            # CLI on this machine, which is not the same as never read.
            entry["last_read"] = reads.get(item.item_id)
            entry["origin"] = origin_of(origins, state, item)
            # Two stamps, and the gap is the finding (76a): written
            # after its last read means nobody has read this version.
            entry["unread_since_write"] = written_after_read(entry["origin"].get("written"), entry["last_read"])
            listed.setdefault(item.bucket, []).append(entry)
        data = {
            "project": project_name(state),
            "last_id": state.last_id,
            "last_check": check_receipt_json(directory, state, archive),
            "reads_recorded": "show, search and audit on this machine; opening STATE.md directly leaves no record",
            "buckets": {bucket: listed.get(bucket, []) for bucket in buckets},
        }
        print(json.dumps(data, indent=2))
        record_read(directory, "show --json", [item.item_id for item in shown])
        return 0
    if args.bucket:
        bucket = BUCKET_ALIASES.get(args.bucket.strip().lower())
        if bucket is None:
            sys.stderr.write(unknown_bucket_message(args.bucket))
            return 1
        start, end = state.bucket_range(bucket)
        if start is None:
            sys.stderr.write("error: bucket %r not found in %s\n" % (bucket, STATE))
            return 1
        for content, ending in state.lines[start:end]:
            sys.stdout.write(content + ending)
        record_read(directory, "show", [item.item_id for item in state.items if item.bucket == bucket])
    else:
        for content, ending in state.lines:
            sys.stdout.write(content + ending)
        record_read(directory, "show", [item.item_id for item in state.items])
    return 0


# Every count travels with what it counted and what it cannot see (66o).
COUNT_SCOPE = (
    "Scope: bucket counts are items in STATE.md; Archived is STATE-ARCHIVE.md; "
    "items deleted by hand, erased or never issued are in neither; "
    "counts marked (this machine) come from local records"
)


def cmd_status(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    problems = structural_problems(state, archive)
    warnings = warnings_for(state, archive, directory)
    stale = [warning for warning in warnings if warning.startswith("stale:")]
    due = [warning for warning in warnings if warning.startswith("due:")]
    missing = [warning for warning in warnings if warning.startswith("missing:")]
    receipt = read_check_receipt(directory)
    counts = {bucket: 0 for bucket in BUCKETS}
    for item in state.items:
        if item.bucket in counts:
            counts[item.bucket] += 1
    print("StateCat status: %s" % (project_name(state) or "Unnamed project"))
    print(", ".join("%s: %d" % (bucket, counts[bucket]) for bucket in BUCKETS))
    print("Archived: %d" % len(archive.items))
    if COUNT_SCOPE:
        print(COUNT_SCOPE)
    if due:
        print("Waiting items due for review: %d" % len(due))
    if stale:
        print("Stale waiting items: %d" % len(stale))
    if missing:
        print("Missing item IDs: %d" % len(missing))
    expired = [warning for warning in warnings if warning.startswith("expired:")]
    unverifiable = [warning for warning in warnings if warning.startswith("unverifiable:")]
    if expired:
        print("Expired claims: %d" % len(expired))
    if unverifiable:
        print("Unverifiable claims: %d" % len(unverifiable))
    dropped = [item for item in archive.items if item_fields(archive, item).get("dropped")]
    if dropped:
        print("Dropped actions: %d (in %s)" % (len(dropped), ARCHIVE))
    idle = [item for item in state.items if item.bucket in WAITING_BUCKETS and item_fields(state, item).get("idle")]
    if idle:
        print("Idle waits: %d (not counted as work, never stale)" % len(idle))
    longest = None
    for item in state.items:
        if item.bucket in WAITING_BUCKETS and item.item_id is not None:
            age = item_age_days(item)
            if age is not None and (longest is None or age > longest[1]):
                longest = (item.item_id, age)
    if longest is not None:
        print("Longest wait: #%s, %d day%s" % (longest[0], longest[1], "" if longest[1] == 1 else "s"))
    print("Last ID used: #%s" % (state.last_id if state.last_id is not None else "?"))
    print(describe_check_receipt(directory, receipt))
    if receipt is not None and receipt.get("version") != VERSION:
        # A schema change invalidates what the old check saw.
        print("Last check was by StateCat %s, not %s: run check again" % (receipt.get("version"), VERSION))
    reads = last_reads(directory)
    unread = [item for item in state.items if item.item_id is not None and item.item_id not in reads]
    if unread:
        print("Items with no recorded read: %d (this machine)" % len(unread))
    no_reading = receipts_with_no_reading(directory)
    if no_reading:
        print("Receipts with no reading: %d (this machine; run verify)" % len(no_reading))
    origins = item_origins(directory)
    stale_reads = [
        item for item in state.items
        if item.item_id in reads and written_after_read(origin_of(origins, state, item).get("written"), reads[item.item_id])
    ]
    if stale_reads:
        print("Items changed since their last recorded read: %d (this machine)" % len(stale_reads))
    try:
        size = os.path.getsize(os.path.join(directory, STATE))
    except OSError:
        size = 0
    print("%s: %d lines, %d bytes" % (STATE, len(state.lines), size))
    if problems:
        print("check: %d structural problem(s)" % len(problems))
        return 1
    if warnings:
        print("check: %d warning(s)" % len(warnings))
    else:
        print("check: clean")
    return 0


def item_full_text(parsed, item):
    """An item's text with its hand-wrapped continuation lines joined
    on, so search finds words that sit on a wrapped line."""
    parts = [item.text] + [parsed.lines[index][0].strip() for index in item.continuation_indices]
    return " ".join(part for part in parts if part)


def cmd_search(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    needle = args.text.casefold()
    found = []
    for item in state.items:
        text = item_full_text(state, item)
        if needle in text.casefold():
            found.append((item.bucket, item, text))
    if getattr(args, "archive", False):
        for item in archive.items:
            text = item_full_text(archive, item)
            if needle in text.casefold():
                found.append(("Archived", item, text))
    if not found:
        print("no matches for %r" % args.text)
        return 1
    for bucket, item, text in found:
        item_id = "#%s" % item.item_id if item.item_id is not None else "#?"
        item_date = item.item_date or "no date"
        if item.starred:
            item_date += "*"
        print("- %s [%s] (%s) %s" % (item_id, item_date, bucket, text))
    record_read(directory, "search", [item.item_id for _bucket, item, _text in found])
    return 0


def item_block_lines(state, item):
    """Return the raw lines for an item plus its continuations."""
    end = item.line_index + 1 + len(item.continuation_indices)
    return [list(pair) for pair in state.lines[item.line_index:end]]


def terminate_line_before(state, index, ending):
    """Give the line before index a line ending if it has none (the
    last line of a file saved without a final newline), so an
    inserted line cannot be glued onto it."""
    if index > 0 and not state.lines[index - 1][1]:
        state.lines[index - 1][1] = ending


def insert_block_before_heading(state, index, block_lines):
    """Insert a whole item block, leaving a blank line before a heading."""
    ending = state.dominant_ending()
    terminate_line_before(state, index, ending)
    for offset, pair in enumerate(block_lines):
        # A block taken from the end of a file may have no newline.
        state.lines.insert(index + offset, [pair[0], pair[1] or ending])
    after = index + len(block_lines)
    if after < len(state.lines) and state.lines[after][0].startswith("## "):
        if state.lines[after - 1][0] != "":
            state.lines.insert(after, ["", ending])
    return index


def insert_line_before_heading(state, index, line_content):
    """Insert a line at index, leaving a blank line before a heading.

    Only the inserted lines are new; untouched lines are not
    reformatted, re-wrapped, or reordered.
    """
    ending = state.dominant_ending()
    terminate_line_before(state, index, ending)
    state.lines.insert(index, [line_content, ending])
    if index + 1 < len(state.lines) and state.lines[index + 1][0].startswith("## "):
        if state.lines[index][0] != "":
            state.lines.insert(index + 1, ["", ending])
    return index


def bucket_insert_index(state, start, end):
    """Where a new item goes in the section [start, end): right after
    its last non-blank line, so it joins the item list instead of
    landing after the blank line that separates the section from the
    next heading. In an empty section it goes after the heading's
    blank line, if there is one."""
    index = end
    while index - 1 > start and state.lines[index - 1][0].strip() == "":
        index -= 1
    if index == start + 1 and index < end and state.lines[index][0].strip() == "":
        index += 1
    return index


def delete_item_block(state, item):
    """Delete an item and its continuations. When that leaves two
    blank lines next to each other where the item was, drop one, so
    repeated add/remove cycles do not pile up blank lines. No other
    line is touched."""
    index = item.line_index
    del state.lines[index:index + 1 + len(item.continuation_indices)]
    if (
        0 < index < len(state.lines)
        and state.lines[index - 1][0].strip() == ""
        and state.lines[index][0].strip() == ""
    ):
        del state.lines[index]


def insert_into_bucket(state, bucket, line_content):
    """Insert a line at the end of a bucket's item list."""
    start, end = state.bucket_range(bucket)
    if start is None:
        fail_cleanly("bucket %r not found in %s" % (bucket, STATE))
    index = bucket_insert_index(state, start, end)
    insert_line_before_heading(state, index, line_content)
    return index


def parse_review_arg(text):
    """A --review value as a YYYY-MM-DD string: a real calendar date,
    or Nd for N days from today. Past dates are rejected."""
    raw = (text or "").strip()
    match = re.match(r"^([0-9]{1,5})d$", raw)
    if match:
        return (date.today() + timedelta(days=int(match.group(1)))).isoformat()
    if not re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", raw) or not _valid_date(raw):
        sys.stderr.write(
            "error: --review must be a date like 2026-11-15 or a number of days like 14d (got %r)\n" % text
        )
        sys.exit(1)
    if raw < date.today().isoformat():
        sys.stderr.write("error: --review date %s is in the past\n" % raw)
        sys.exit(1)
    return raw


def parse_since_arg(text):
    """An --since value as a YYYY-MM-DD string: a real calendar date
    that is not in the future."""
    raw = (text or "").strip()
    if not re.match(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", raw) or not _valid_date(raw):
        sys.stderr.write("error: --since must be a date like 2026-11-03 (got %r)\n" % text)
        sys.exit(1)
    if raw > today_str():
        sys.stderr.write("error: --since date %s is in the future\n" % raw)
        sys.exit(1)
    return raw


def waiting_options_or_fail(args, bucket):
    """Validate --review and --resolves-when for a target bucket.
    Returns (review date or None, resolves-when text or None)."""
    review = getattr(args, "review", None)
    resolves_when = getattr(args, "resolves_when", None)
    if (review is not None or resolves_when is not None) and bucket not in WAITING_BUCKETS:
        sys.stderr.write(
            "error: --review and --resolves-when only apply to Waiting on human "
            "and Waiting on others, not %s\n" % bucket
        )
        sys.exit(1)
    if resolves_when is not None:
        reject_newlines(resolves_when, "resolves-when text")
        if not resolves_when.strip():
            sys.stderr.write("error: --resolves-when text must not be empty\n")
            sys.exit(1)
    if review is not None:
        review = parse_review_arg(review)
    return review, resolves_when


def cmd_add(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    bucket = BUCKET_ALIASES.get(args.bucket.strip().lower())
    if bucket is None:
        sys.stderr.write(unknown_bucket_message(args.bucket))
        return 1
    if args.text is None or not args.text.strip():
        sys.stderr.write("error: item text must not be empty\n")
        return 1
    reject_newlines(args.text, "item text")
    if args.because:
        reject_newlines(args.because, "because text")
    review, resolves_when = waiting_options_or_fail(args, bucket)
    since = getattr(args, "since", None)
    if since is not None:
        since = parse_since_arg(since)
    text = args.text
    if args.because:
        text = "%s, because %s" % (text, args.because)
    if resolves_when:
        text = "%s, resolves when %s" % (text, resolves_when)
    if since is not None and since != today_str():
        # Two dates, kept apart: the item's own date is when the thing
        # happened or the wait began, and this says when it was written
        # down, so a late entry does not pass for an early one.
        text = "%s (recorded %s)" % (text, today_str())
    if review:
        if review_marker(text)[1] is not None:
            sys.stderr.write("error: item text already ends with a [review ...] date; drop it or drop --review\n")
            return 1
        text = with_review(text, review)
    extra, confidence = new_item_fields_or_fail(args, bucket)
    if getattr(args, "idle", False):
        if bucket not in WAITING_BUCKETS:
            sys.stderr.write("error: --idle only applies to Waiting on human and Waiting on others\n")
            return 1
        extra.append(IDLE_LINE)
    new_id = state.next_id(archive, ledger_ids(directory))
    take_snapshot(directory, "pre-write")
    if state.counter_mode:
        state.set_last_id(new_id)
    line = "- #%s [%s] %s" % (new_id, since or today_str(), text)
    insert_item_block(state, bucket, line, extra)
    atomic_write(os.path.join(directory, STATE), state.lines)
    if confidence is not None:
        record = load_confidence_record(directory)
        record[new_id] = confidence
        save_confidence_record(directory, record)
    print("added #%s" % new_id)
    return 0


def resolve_legacy_item_arg(directory, args):
    """An old counter ID typed after init --migrate (say `move 3`)
    follows the archive's ID map, so the command and its messages
    use the new random ID. find does this itself."""
    if args.command == "find" or not isinstance(getattr(args, "item", None), str):
        return
    item_id = parse_id(args.item)
    if not isinstance(item_id, int):
        return
    state, archive = read_state_and_archive(directory)
    if state.find(item_id) is not None:
        return
    mapped = legacy_id_map(archive).get(item_id)
    if mapped is not None:
        sys.stderr.write("note: #%d was renamed #%s by init --migrate\n" % (item_id, mapped))
        args.item = mapped


def find_item_or_fail(state, item_id):
    item = state.find(item_id)
    if item is None:
        sys.stderr.write(
            "error: no item #%s in %s; run '%s statecat.py show' "
            "to list items\n" % (item_id, STATE, "py" if sys.platform == "win32" else "python3")
        )
        sys.exit(1)
    return item


def _move_impl(directory, state, archive, item, bucket, new_text=None):
    """Move an item object already located in `state` to `bucket`.

    The item's indented continuations move with it, as one block.
    `new_text` replaces the item's text (used for review markers).
    """
    old_index = item.line_index
    ending = item.ending
    block = item_block_lines(state, item)
    if item.bucket in WAITING_BUCKETS and bucket not in WAITING_BUCKETS:
        block.append([waited_line(item), ending or state.dominant_ending()])
    if new_text is not None:
        item.text = new_text
    new_content = item.render()
    # Update the date on the move.
    new_item = Item(old_index, new_content, ending, bucket)
    new_item.item_date = today_str()
    new_item.starred = False
    rendered = new_item.render()
    block[0] = [rendered, block[0][1]]
    delete_item_block(state, item)
    # Find the target bucket in the shortened file.
    start, end = state.bucket_range(bucket)
    if start is None:
        fail_cleanly("bucket %r not found in %s" % (bucket, STATE))
    insert_block_before_heading(state, bucket_insert_index(state, start, end), block)
    atomic_write(os.path.join(directory, STATE), state.lines)


def cmd_move_real(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    item = find_item_or_fail(state, item_id)
    bucket = BUCKET_ALIASES.get(args.bucket.strip().lower())
    if bucket is None:
        sys.stderr.write(unknown_bucket_message(args.bucket))
        return 1
    if item.bucket == "Parked" and not args.owner_approved:
        sys.stderr.write("error: #%s is Parked; moving out of Parked requires --owner-approved.\n" % item_id)
        return 1
    review, resolves_when = waiting_options_or_fail(args, bucket)
    if item.bucket == bucket:
        print("#%s is already in %s; nothing changed" % (item_id, bucket))
        return 0
    if resolves_when is not None and item.has_resolves_when:
        sys.stderr.write("error: #%s already says what resolves it; use update to reword it\n" % item_id)
        return 1
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    new_text = None
    dropped = None
    if bucket not in WAITING_BUCKETS and item.review_date is not None:
        # A review date only means something on a waiting item.
        dropped = item.review_date
        new_text = with_review(item.text, None)
    elif resolves_when is not None or review is not None:
        base, old_review = review_marker(item.text)
        if resolves_when is not None:
            base = "%s, resolves when %s" % (base, resolves_when)
        new_text = with_review(base, review or old_review)
    _move_impl(directory, state, archive, item, bucket, new_text)
    if dropped:
        print("moved #%s to %s; dropped review date %s" % (item_id, bucket, dropped))
    else:
        print("moved #%s to %s" % (item_id, bucket))
    return 0


def cmd_update(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    item = find_item_or_fail(state, item_id)
    if item.bucket == "Parked" and not args.owner_approved:
        sys.stderr.write("error: #%s is Parked; updating a parked item requires --owner-approved.\n" % item_id)
        return 1
    if args.text is None or not args.text.strip():
        sys.stderr.write("error: item text must not be empty\n")
        return 1
    reject_newlines(args.text, "item text")
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    kept_review = None
    if (
        item.bucket in WAITING_BUCKETS
        and item.review_date is not None
        and review_marker(args.text)[1] is None
    ):
        # Rewording a waiting item keeps its review date.
        kept_review = item.review_date
        item.text = with_review(args.text, kept_review)
    else:
        item.text = args.text
    item.item_date = today_str()
    item.starred = False
    state.lines[item.line_index][0] = item.render()
    atomic_write(os.path.join(directory, STATE), state.lines)
    if kept_review:
        print("updated #%s (kept review date %s)" % (item_id, kept_review))
    else:
        print("updated #%s" % item_id)
    return 0


def cmd_recheck(args):
    """Record 'still waiting' on a waiting item: set its next review
    date and add a dated note under it. The item's own date (when the
    wait started) is never changed."""
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    item = find_item_or_fail(state, item_id)
    if item.bucket not in WAITING_BUCKETS:
        sys.stderr.write(
            "error: recheck only applies to waiting items; #%s is in %s\n"
            % (item_id, item.bucket)
        )
        return 1
    if args.because is None or not args.because.strip():
        sys.stderr.write("error: recheck needs --because: say why it is still waiting\n")
        return 1
    reject_newlines(args.because, "because text")
    review = parse_review_arg(args.review)
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    item.text = with_review(item.text, review)
    state.lines[item.line_index][0] = item.render()
    note = "  - %s still waiting: %s" % (today_str(), args.because.strip())
    insert_at = item.line_index + 1 + len(item.continuation_indices)
    ending = item.ending or state.dominant_ending()
    terminate_line_before(state, insert_at, ending)
    state.lines.insert(insert_at, [note, ending])
    atomic_write(os.path.join(directory, STATE), state.lines)
    rechecks = recheck_count(state, item) + 1
    print(
        "rechecked #%s, next review %s (deferred %d time%s)"
        % (item_id, review, rechecks, "" if rechecks == 1 else "s")
    )
    return 0


def append_to_archive(archive, line_content, ending):
    """Append a line to the Archived section of the archive file."""
    start, end = archive.bucket_range("Archived")
    if start is None:
        fail_cleanly(
            "archive file has no '## Archived' heading; "
            "refusing to create a headerless archive entry"
        )
    insert_line_before_heading(archive, bucket_insert_index(archive, start, end), line_content)


def append_block_to_archive(archive, block_lines):
    """Append a whole item block to the Archived section."""
    start, end = archive.bucket_range("Archived")
    if start is None:
        fail_cleanly(
            "archive file has no '## Archived' heading; "
            "refusing to create a headerless archive entry"
        )
    insert_block_before_heading(archive, bucket_insert_index(archive, start, end), block_lines)


def cmd_supersede(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    item = find_item_or_fail(state, item_id)
    if item.bucket != "Decided":
        sys.stderr.write("error: supersede only applies to Decided items; #%s is in %s\n" % (item_id, item.bucket))
        return 1
    if args.text is None or not args.text.strip():
        sys.stderr.write("error: item text must not be empty\n")
        return 1
    reject_newlines(args.text, "item text")
    if args.because:
        reject_newlines(args.because, "because text")
    new_id = state.next_id(archive, ledger_ids(directory))
    old_content = item.content
    old_ending = item.ending
    new_text = "%s (supersedes #%s)" % (args.text, item_id)
    if args.because:
        new_text = "%s, because %s" % (new_text, args.because)
    extra, confidence = new_item_fields_or_fail(args, "Decided")
    take_snapshot(directory, "pre-write")
    # Archive first, then STATE.md, each atomically.
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    block = item_block_lines(state, item)
    append_block_to_archive(archive, block)
    atomic_write(os.path.join(directory, ARCHIVE), archive.lines)
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    if state.counter_mode:
        state.set_last_id(new_id)
    delete_item_block(state, item)
    new_line = "- #%s [%s] %s" % (new_id, today_str(), new_text)
    insert_item_block(state, "Decided", new_line, extra)
    atomic_write(os.path.join(directory, STATE), state.lines)
    if confidence is not None:
        record = load_confidence_record(directory)
        record[new_id] = confidence
        save_confidence_record(directory, record)
    print("superseded #%s with #%s" % (item_id, new_id))
    return 0


def compact_candidates(state, days):
    """Decided items older than `days`, how many Decided items were
    skipped because their age is unknown (no date, starred date, or
    unparseable date), and how many old ones were skipped because
    they have no ID. Only Decided items are ever compacted: Open and
    waiting items are still live. An item with no ID stays where it
    is: archived items are found by ID, and `check --fix` gives the
    item one first."""
    today = date.today()
    candidates = []
    skipped = 0
    no_id = 0
    for item in state.items:
        if item.bucket != "Decided":
            continue
        age = item_age_days(item, today)
        if age is None:
            skipped += 1
        elif age > days:
            if item.item_id is None:
                no_id += 1
            else:
                candidates.append(item)
    return candidates, skipped, no_id


NO_ID_COMPACT_NOTE = "skipped %d Decided item(s) with no ID; run check --fix to give them one"


def cmd_compact(args):
    if args.older_than < 0:
        sys.stderr.write("error: --older-than must be 0 or more days (got %d)\n" % args.older_than)
        return 1
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    problems = structural_problems(state, archive)
    if problems:
        sys.stderr.write("error: structural problems must be fixed before compact can run.\n")
        return 1
    candidates, skipped, no_id = compact_candidates(state, args.older_than)
    if not candidates:
        print("nothing to compact")
        if skipped:
            print("skipped %d Decided item(s) with unknown age" % skipped)
        if no_id:
            print(NO_ID_COMPACT_NOTE % no_id)
        return 0
    if args.dry_run:
        for item in candidates:
            print("would archive #%s %s" % (item.item_id, item.text))
        if no_id:
            print(NO_ID_COMPACT_NOTE % no_id)
        return 0
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    candidates, _skipped, no_id = compact_candidates(state, args.older_than)
    # Archive in file order, so the archive keeps the items' order,
    # then delete in reverse line order so earlier indices stay valid.
    in_order = sorted(candidates, key=lambda candidate: candidate.line_index)
    protected_before = protected_lines(state) | protected_lines(archive)
    for item in in_order:
        append_block_to_archive(archive, item_block_lines(state, item))
    for item in reversed(in_order):
        delete_item_block(state, item)
    # Refuse to compress what would be annoying to re-derive (65k, 69t,
    # 75e): every field line and recheck note must survive, or nothing
    # is written at all.
    protected_after = protected_lines(lines_as_file(directory, STATE, state.lines)) | protected_lines(
        lines_as_file(directory, ARCHIVE, archive.lines))
    lost = sorted(protected_before - protected_after, key=lambda pair: (pair[0] or 0, pair[1]))
    if lost:
        sys.stderr.write("error: compact would lose %d protected line(s); nothing was written:\n" % len(lost))
        for item_id, content in lost:
            sys.stderr.write("  #%s: %s\n" % (item_id if item_id is not None else "?", content))
        return 1
    RECEIPT_NOTES["removed_from_state"] = {
        str(item.item_id): "Decided item %s days old, past --older-than %d%s" % (
            item_age_days(item), args.older_than, ("; " + args.because) if getattr(args, "because", None) else "")
        for item in in_order
    }
    atomic_write(os.path.join(directory, ARCHIVE), archive.lines)
    atomic_write(os.path.join(directory, STATE), state.lines)
    print("compact: moved %d item(s) to %s, kept %d protected line(s), destroyed 0, downgraded 0 (lossless)"
          % (len(in_order), ARCHIVE, len(protected_after)))
    for item in sorted(candidates, key=lambda candidate: id_key(candidate.item_id)):
        print("archived #%s" % item.item_id)
    if no_id:
        print(NO_ID_COMPACT_NOTE % no_id)
    return 0


def cmd_archive(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    item = find_item_or_fail(state, item_id)
    if item.bucket == "Parked" and not args.owner_approved:
        sys.stderr.write("error: #%s is Parked; archiving a parked item requires --owner-approved.\n" % item_id)
        return 1
    dropped = getattr(args, "dropped", False)
    if dropped and not getattr(args, "because", None):
        sys.stderr.write("error: --dropped needs --because: say why the action was dropped\n")
        return 1
    if dropped and item.bucket == "Decided":
        sys.stderr.write("error: --dropped is for actions, not decisions; supersede a decision instead\n")
        return 1
    if dropped:
        field_text_or_fail(args.because, "because")
    silence = getattr(args, "ended_by_silence", False)
    if silence and item.bucket not in WAITING_BUCKETS:
        sys.stderr.write("error: --ended-by-silence only applies to waiting items; #%s is in %s\n" % (item_id, item.bucket))
        return 1
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    block = item_block_lines(state, item)
    if item.bucket in WAITING_BUCKETS:
        block.append([waited_line(item), item.ending or state.dominant_ending()])
    if dropped:
        # A dropped action gets its own line (85n): lines saved and
        # actions lost are two currencies.
        block.append(["  - dropped: %s (%s)" % (args.because.strip(), today_str()), item.ending or state.dominant_ending()])
    if silence:
        # The errand ended by silence, not announcement (85c): the
        # watcher that noticed signs it, with how long it was silent.
        quiet = silence_days(state, item)
        signer = agent_id()
        note = "  - ended by silence: %s with no word (noticed by %s, %s)" % (
            ("%d day%s" % (quiet, "" if quiet == 1 else "s")) if quiet is not None else "an unknown time",
            signer, today_str())
        block.append([note, item.ending or state.dominant_ending()])
        write_tombstone(directory, item_id, "silence", "ended by silence", "\n".join(line[0] for line in block[:-1]),
                        "the item as archived", {"STATE-ARCHIVE.md": "kept (archived)"}, silence_days=quiet)
    append_block_to_archive(archive, block)
    atomic_write(os.path.join(directory, ARCHIVE), archive.lines)
    state, _archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    delete_item_block(state, item)
    atomic_write(os.path.join(directory, STATE), state.lines)
    print("archived #%s" % item_id)
    return 0


# --- 1.6.0: read stamps, confidence record, and the field commands ---

# Reads are recorded beside the state files, never in them: a read
# must leave STATE.md byte-identical (feedback 85a, 71a, 74f). Only
# reads through `show`, `search` and `audit` on this machine are
# recorded; an agent that opens STATE.md directly leaves no stamp, so
# "no recorded read" never means "never read".
READ_LOG = os.path.join(".statecat", "reads.log")
# The last confidence value StateCat saw set legitimately, per item,
# on this machine. `check` warns when a file says more than this
# without a `confidence` command having raised it (feedback 85h, 76j).
CONFIDENCE_RECORD = os.path.join(".statecat", "confidence.json")


def _now_iso():
    from datetime import datetime
    return datetime.now().astimezone().isoformat(timespec="seconds")


def reader_id():
    """Who is reading: STATECAT_AGENT or STATECAT_READER, else unknown."""
    return agent_id()


def record_read(directory, command, ids):
    """Append one read to the read log. A log that cannot be written
    never fails the read."""
    entry = {
        "time": _now_iso(),
        "reader": reader_id(),
        "command": command,
        "version": VERSION,
        "ids": sorted(set(item_id for item_id in ids if item_id is not None), key=id_key),
    }
    path = os.path.join(directory, READ_LOG)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def last_reads(directory):
    """{item id: {"time", "reader", "version"}} from the read log,
    latest read wins. Bad lines are skipped; no log means {}."""
    result = {}
    try:
        with open(os.path.join(directory, READ_LOG), "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return result
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or not isinstance(entry.get("time"), str):
            continue
        ids = entry.get("ids")
        if not isinstance(ids, list):
            continue
        stamp = {"time": entry["time"], "reader": entry.get("reader"), "version": entry.get("version")}
        for item_id in ids:
            if is_item_id(item_id):
                result[item_id] = stamp
    return result


def load_confidence_record(directory):
    """{item id: last confidence StateCat saw set legitimately}."""
    try:
        with open(os.path.join(directory, CONFIDENCE_RECORD), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    explained = data.get("explained") if isinstance(data, dict) else None
    if not isinstance(explained, dict):
        return {}
    result = {}
    for key, value in explained.items():
        item_id = parse_id(key)
        if item_id is not None and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100:
            result[item_id] = value
    return result


def save_confidence_record(directory, record):
    path = os.path.join(directory, CONFIDENCE_RECORD)
    data = {"version": VERSION, "explained": {str(key): record[key] for key in sorted(record, key=id_key)}}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"))
    except OSError as exc:
        sys.stderr.write(
            "note: could not update %s (%s)\n" % (CONFIDENCE_RECORD, exc.strerror or exc)
        )


def refresh_confidence_record(directory, state, archive):
    """At check: record each item's confidence when it is new or has
    gone down; keep the old value when it went up unexplained, so the
    warning repeats until the raise is explained or undone."""
    record = load_confidence_record(directory)
    present = present_ids(state, archive)
    updated = {item_id: value for item_id, value in record.items() if item_id in present}
    for parsed in (state, archive):
        for item in parsed.items:
            confidence = confidence_of(parsed, item)
            if item.item_id is None or confidence["state"] != "set":
                continue
            known = updated.get(item.item_id)
            if known is None or confidence["value"] <= known:
                updated[item.item_id] = confidence["value"]
    if updated != record:
        save_confidence_record(directory, updated)


def field_text_or_fail(value, label):
    reject_newlines(value, "%s text" % label)
    if not value.strip():
        sys.stderr.write("error: %s text must not be empty\n" % label)
        sys.exit(1)
    return value.strip()


def field_date_or_fail(value, flag):
    raw = (value or "").strip()
    if not FIELD_DATE_RE.match(raw) or not _valid_date(raw):
        sys.stderr.write("error: %s must be a date like 2027-01-31 (got %r)\n" % (flag, value))
        sys.exit(1)
    return raw


def confidence_arg_or_fail(value):
    raw = (value or "").strip()
    if raw.endswith("%"):
        raw = raw[:-1]
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 3 or int(raw) > 100:
        sys.stderr.write("error: confidence must be a whole percent from 0 to 100, like 80 or 80%% (got %r)\n" % value)
        sys.exit(1)
    return int(raw)


def challenge_lines_from_args(args, dated):
    """The evidence / not checked / wrong if / over lines asked for on
    the command line, as content strings."""
    suffix = " (%s)" % today_str() if dated else ""
    lines = []
    # Reading order: what it was chosen over, what would flip it, what
    # it rests on, what was left out.
    for attr, label in (
        ("over", "over"),
        ("wrong_if", "wrong if"),
        ("evidence", "evidence"),
        ("not_checked", "not checked"),
    ):
        for value in getattr(args, attr, None) or []:
            lines.append("  - %s: %s%s" % (label, field_text_or_fail(value, label), suffix))
    return lines


def validity_args_or_fail(args, bucket):
    """[(label, date)] for --valid-until / --checkable-until. They date
    a claim, not a task, so only Decided items take them: StateCat has
    no due dates."""
    pairs = []
    for attr, label, flag in (
        ("valid_until", "valid until", "--valid-until"),
        ("checkable_until", "checkable until", "--checkable-until"),
    ):
        value = getattr(args, attr, None)
        if value is not None:
            pairs.append((label, field_date_or_fail(value, flag)))
    if pairs and bucket != "Decided":
        sys.stderr.write(
            "error: --valid-until and --checkable-until only apply to Decided items; "
            "they date a claim, not a task (StateCat has no due dates)\n"
        )
        sys.exit(1)
    return pairs


def append_lines_to_item(state, item, contents):
    """Add field lines at the end of an item's block."""
    insert_at = item.line_index + 1 + len(item.continuation_indices)
    ending = item.ending or state.dominant_ending()
    terminate_line_before(state, insert_at, ending)
    for offset, content in enumerate(contents):
        state.lines.insert(insert_at + offset, [content, ending])


def insert_item_block(state, bucket, line, extra_lines):
    """Insert an item line and its field lines at the end of a bucket."""
    if not extra_lines:
        insert_into_bucket(state, bucket, line)
        return
    start, end = state.bucket_range(bucket)
    if start is None:
        fail_cleanly("bucket %r not found in %s" % (bucket, STATE))
    block = [[content, ""] for content in [line] + extra_lines]
    insert_block_before_heading(state, bucket_insert_index(state, start, end), block)


def new_item_fields_or_fail(args, bucket):
    """Field lines for a new item from add / supersede flags, and its
    confidence (or None). A confidence needs evidence: a because
    rationale or an --evidence line."""
    lines = challenge_lines_from_args(args, dated=False)
    lines += ["  - %s: %s" % pair for pair in validity_args_or_fail(args, bucket)]
    confidence = getattr(args, "confidence", None)
    if confidence is not None:
        confidence = confidence_arg_or_fail(confidence)
        if not (getattr(args, "because", None) or getattr(args, "evidence", None)):
            sys.stderr.write(
                "error: a confidence needs evidence; add --because or --evidence\n"
            )
            sys.exit(1)
        lines.append("  - confidence: %d%% (%s)" % (confidence, today_str()))
    return lines, confidence


def protected_lines(parsed):
    """{(item id, line)} for every field line and recheck note: the
    refuse-to-compress set."""
    result = set()
    for item in parsed.items:
        for index in item.continuation_indices:
            content = parsed.lines[index][0]
            if FIELD_RE.match(content) or RECHECK_LINE_RE.match(content):
                result.add((item.item_id, content.strip()))
    return result


def lines_as_file(directory, filename, lines):
    """Parse in-memory lines as the file they are about to become."""
    data = "".join(content + ending for content, ending in lines).encode("utf-8")
    return StateFile(os.path.join(directory, filename), data)


def item_or_fail_for_fields(state, args):
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        sys.exit(1)
    item = find_item_or_fail(state, item_id)
    if item.bucket == "Parked" and not args.owner_approved:
        sys.stderr.write(
            "error: #%s is Parked; changing a parked item requires --owner-approved.\n" % item_id
        )
        sys.exit(1)
    return item_id, item


def cmd_annotate(args):
    """Add what would prove an item wrong: evidence, not checked, wrong
    if, over; and, for a decision, when the claim and its evidence
    stop holding. The item's own line is never changed."""
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id, item = item_or_fail_for_fields(state, args)
    added = challenge_lines_from_args(args, dated=True)
    dated = validity_args_or_fail(args, item.bucket)
    if getattr(args, "idle", False):
        if item.bucket not in WAITING_BUCKETS:
            sys.stderr.write("error: --idle only applies to waiting items; #%s is in %s\n" % (item_id, item.bucket))
            return 1
        if not item_fields(state, item).get("idle"):
            added.append(IDLE_LINE)
    if not added and not dated:
        sys.stderr.write(
            "error: annotate needs at least one of --evidence, --not-checked, --wrong-if, "
            "--over, --valid-until, --checkable-until, --idle\n"
        )
        return 1
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    fields = item_fields(state, item)
    for label, value in dated:
        existing = fields.get(label)
        if existing:
            state.lines[existing[-1][1]][0] = "  - %s: %s" % (label, value)
        else:
            added.append("  - %s: %s" % (label, value))
    append_lines_to_item(state, item, added)
    atomic_write(os.path.join(directory, STATE), state.lines)
    print("annotated #%s" % item_id)
    return 0


def cmd_confidence(args):
    """Set an item's confidence. Lowering is always allowed. Setting
    one needs evidence on the item or --because; raising one needs
    --because, which is filed as a dated evidence line."""
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    validate_or_fail(state, archive)
    item_id, item = item_or_fail_for_fields(state, args)
    value = confidence_arg_or_fail(args.value)
    because = args.because
    if because is not None:
        because = field_text_or_fail(because, "because")
    if not reliable_date(item):
        sys.stderr.write(
            "error: #%s has no reliable date (missing, invalid or starred); an undated "
            "entry carries no confidence\n" % item_id
        )
        return 1
    current = confidence_of(state, item)
    base = current["value"] if current["state"] == "set" else None
    known = load_confidence_record(directory).get(item_id)
    raised_from = None
    if base is not None and value > base:
        raised_from = base
    elif known is not None and value > known:
        raised_from = known
    if base is None and known is None and because is None and not has_evidence(state, item):
        sys.stderr.write(
            "error: #%s records no evidence; a confidence needs evidence. Add --because, "
            "or annotate --evidence first\n" % item_id
        )
        return 1
    if raised_from is not None and because is None:
        sys.stderr.write(
            "error: raising #%s's confidence from %d%% to %d%% needs --because: name the "
            "new evidence\n" % (item_id, raised_from, value)
        )
        return 1
    if base == value and raised_from is None and because is None:
        print("#%s is already at %d%%; nothing changed" % (item_id, value))
        return 0
    note = today_str()
    if raised_from is not None:
        note += ", raised from %d%%" % raised_from
    elif base is not None and value < base:
        note += ", lowered from %d%%" % base
    take_snapshot(directory, "pre-write")
    state, archive = read_state_and_archive(directory)
    item = find_item_or_fail(state, item_id)
    line = "  - confidence: %d%% (%s)" % (value, note)
    existing = item_fields(state, item).get("confidence")
    added = []
    if because is not None:
        added.append("  - evidence: %s (%s)" % (because, today_str()))
    if existing:
        state.lines[existing[-1][1]][0] = line
    else:
        added.append(line)
    append_lines_to_item(state, item, added)
    atomic_write(os.path.join(directory, STATE), state.lines)
    record = load_confidence_record(directory)
    record[item_id] = value
    save_confidence_record(directory, record)
    print("confidence #%s: %d%% (%s)" % (item_id, value, note))
    return 0


def cmd_audit(args):
    """List items that say nothing about how they could be proved
    wrong. Decided items by default: decisions are the claims."""
    directory = require_root()
    state, _archive = read_state_and_archive(directory)
    if args.decisions:
        # A decision without its rejected alternative is a stranger's
        # instruction (79d): list every decision with its `over:` line.
        decisions = [item for item in state.items if item.bucket == "Decided"]
        named = 0
        for item in decisions:
            over = challenge_of(state, item)["over"]
            if over:
                named += 1
                print("decision: %s %s; over: %s" % (id_label(item), item.text, " / ".join(over)))
            else:
                print("no alternative: %s %s" % (id_label(item), item.text))
        print("audit: %d of %d decisions name the alternative they were chosen over" % (named, len(decisions)))
        record_read(directory, "audit", [item.item_id for item in decisions])
        return 0
    buckets = BUCKETS if args.all_buckets else ["Decided"]
    items = [item for item in state.items if item.bucket in buckets]
    flagged = [item for item in items if challenge_of(state, item)["unchallengeable"]]
    for item in flagged:
        print("unchallengeable: %s (%s) %s" % (id_label(item), item.bucket, item.text))
    print(
        "audit: %d of %d %s unchallengeable (no because, evidence, not checked, wrong if, or over)"
        % (len(flagged), len(items), "items" if args.all_buckets else "decisions")
    )
    record_read(directory, "audit", [item.item_id for item in flagged])
    return 0


# --- 1.7.0: receipts and the four-state ledger -----------------------
# Feedback 81, 83, 83a, 84, 81f, 83d, 84b, 83g, 71d. A command's
# printed message ("added #5") is its own word and worth nothing as
# proof. Every write instead leaves a receipt whose expected value is
# what the command meant to write, captured before it wrote. A later,
# separate `verify` run reads each item back from disk through its
# own reader and compares. Each receipt then moves through four
# states, each stamped by a different seat:
#   exists     the receipt was written         seat: the writing agent
#   served     a later verify read it back     seat: cli-second-run
#   published  the same lines are in git HEAD  seat: git (n/a outside git)
#   verified   the owner confirmed it          seat: human (--owner-approved)
# All of it is local to this machine (.statecat/ is gitignored).
RECEIPTS = os.path.join(".statecat", "receipts.jsonl")
STAMPS = os.path.join(".statecat", "verifications.jsonl")
LEDGER_STATES = ("exists", "served", "published", "verified")


def clean_agent_name(value):
    """An agent name is written into STATE-ARCHIVE.md (ended by
    silence) and into local logs, so it must never carry a line break
    or other control character that could forge file structure, the
    same hole as a multiline project name (SC-01)."""
    cleaned = "".join("?" if (ord(char) < 32 or ord(char) == 127 or char in "\u0085\u2028\u2029") else char
                      for char in value)
    return cleaned.strip()[:100]


def agent_id():
    """Who is acting: STATECAT_AGENT, else STATECAT_READER, else unknown."""
    for name in ("STATECAT_AGENT", "STATECAT_READER"):
        value = clean_agent_name(os.environ.get(name, ""))
        if value:
            return value
    return "unknown"


def read_jsonl(directory, relative):
    """Dict lines of a local log; bad lines are skipped."""
    entries = []
    try:
        with open(os.path.join(directory, relative), "r", encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()
    except OSError:
        return entries
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def append_jsonl(directory, relative, entry):
    path = os.path.join(directory, relative)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
        return True
    except OSError as exc:
        sys.stderr.write("note: could not append to %s (%s)\n" % (relative, exc.strerror or exc))
        return False


def item_blocks(parsed):
    """{id: {"file", "bucket", "block"}}: each item's first line and
    its continuation lines, as the parser sees them."""
    result = {}
    name = os.path.basename(parsed.path)
    for item in parsed.items:
        if item.item_id is None or item.item_id in result:
            continue
        indices = [item.line_index] + item.continuation_indices
        result[item.item_id] = {
            "file": name,
            "bucket": item.bucket,
            "block": "\n".join(parsed.lines[index][0] for index in indices),
        }
    return result


def locations(state, archive):
    found = item_blocks(archive)
    found.update(item_blocks(state))
    return found


def read_state_bytes(directory):
    data = {}
    for filename in (STATE, ARCHIVE):
        try:
            with open(os.path.join(directory, filename), "rb") as handle:
                data[filename] = handle.read()
        except OSError:
            data[filename] = None
    return data


def _parse_pair(directory, data):
    return (
        StateFile(os.path.join(directory, STATE), data.get(STATE) or b""),
        StateFile(os.path.join(directory, ARCHIVE), data.get(ARCHIVE) or b""),
    )


def record_receipt(directory, command, before):
    """After a write command: one receipt line naming every item whose
    block the command meant to change, and how it meant to leave it
    (None: meant to remove it from both files)."""
    if not PENDING_WRITES:
        return None
    import hashlib
    intended = dict(before)
    for filename, data in PENDING_WRITES:
        intended[filename] = data
    old = locations(*_parse_pair(directory, before))
    new = locations(*_parse_pair(directory, intended))
    expected = {}
    for item_id in sorted(set(old) | set(new), key=id_key):
        if old.get(item_id) != new.get(item_id):
            expected[str(item_id)] = new.get(item_id)
    existing = read_jsonl(directory, RECEIPTS)
    number = 1 + max([entry.get("receipt", 0) for entry in existing if isinstance(entry.get("receipt"), int)] or [0])
    written = sorted(set(filename for filename, _data in PENDING_WRITES))
    entry = {
        "receipt": number,
        "time": _now_iso(),
        "command": command,
        "writer": agent_id(),
        "version": VERSION,
        "expected": expected,
        "files": {filename: hashlib.sha256(intended[filename]).hexdigest() for filename in written},
    }
    if RECEIPT_NOTES:
        entry["notes"] = dict(RECEIPT_NOTES)
    append_jsonl(directory, RECEIPTS, entry)
    return entry


def read_back_from(data, filename, item_id):
    """Find one item in a file's bytes without the main parser: a
    second reader, so a read-back does not share the writer's code.
    Returns {"file", "bucket", "block"} or None."""
    if data is None:
        return None
    import io
    text = data.decode("utf-8-sig", errors="replace")
    lines = [line.rstrip("\r\n") for line in io.StringIO(text, newline="").readlines()]
    heading = None
    fence = None
    prefix = "- #%s " % item_id
    for number, line in enumerate(lines):
        stripped = line.strip()
        if fence is not None:
            run = re.match(r"^(`{3,}|~{3,})\s*$", stripped)
            if run and run.group(1)[0] == fence[0] and len(run.group(1)) >= len(fence):
                fence = None
            continue
        run = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if run and not (run.group(1)[0] == "`" and "`" in run.group(2)):
            fence = run.group(1)
            continue
        if line.startswith("## "):
            heading = line[3:].strip()
            continue
        if line.startswith(prefix) or line == prefix.rstrip():
            block = [line]
            for follower in lines[number + 1:]:
                if not follower.startswith((" ", "\t")):
                    break
                block.append(follower)
            bucket = "Archived" if filename == ARCHIVE else heading
            return {"file": filename, "bucket": bucket, "block": "\n".join(block)}
    return None


def read_back(data_by_file, item_id):
    """The item in STATE.md if it is there, else in the archive."""
    return read_back_from(data_by_file.get(STATE), STATE, item_id) or read_back_from(
        data_by_file.get(ARCHIVE), ARCHIVE, item_id
    )


def git_head_files(directory):
    """(bytes per state file at git HEAD, commit) or (None, reason).
    Files not in HEAD map to None. Outside git, publishing does not
    apply."""
    import subprocess
    if shutil.which("git") is None:
        return None, "git not found"
    def git(*args, text=True):
        # Read-only plumbing, no shell, no prompts, and no fsmonitor
        # hook: a repository's own config must not run anything here.
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        return subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", directory] + list(args),
                              capture_output=True, text=text, env=env, stdin=subprocess.DEVNULL)
    top = git("rev-parse", "--show-toplevel")
    if top.returncode != 0:
        return None, "not a git repo"
    head = git("rev-parse", "HEAD")
    if head.returncode != 0:
        return {}, "no commits"
    root = os.path.realpath(top.stdout.strip())
    files = {}
    for filename in (STATE, ARCHIVE):
        relative = os.path.relpath(os.path.realpath(os.path.join(directory, filename)), root).replace(os.sep, "/")
        shown = git("show", "HEAD:" + relative, text=False)
        files[filename] = shown.stdout if shown.returncode == 0 else None
    return files, head.stdout.strip()[:12]


def describe_place(found):
    if found is None:
        return "in neither file"
    return "in %s (%s)" % (found["bucket"], found["file"])


def receipt_items(receipt):
    expected = receipt.get("expected")
    if not isinstance(expected, dict):
        return {}
    return {parse_id(key): value for key, value in expected.items() if parse_id(key) is not None}


def ledger_for(stamps):
    """{receipt number: {state: stamp}} from the stamp log."""
    ledger = {}
    for stamp in stamps:
        number, state = stamp.get("receipt"), stamp.get("state")
        if isinstance(number, int) and state in LEDGER_STATES:
            ledger.setdefault(number, {}).setdefault(state, stamp)
    return ledger


def cmd_verify(args):
    """Read every receipt's items back from disk and grade it."""
    directory = require_root()
    import hashlib
    receipts = [entry for entry in read_jsonl(directory, RECEIPTS) if isinstance(entry.get("receipt"), int)]
    ledger = ledger_for(read_jsonl(directory, STAMPS))
    current = read_state_bytes(directory)
    if current.get(STATE) is None:
        print("verify: no-reading: %s cannot be read" % STATE)
        return 1
    latest = {}
    last_hash = {}
    for receipt in receipts:
        for item_id in receipt_items(receipt):
            latest[item_id] = receipt["receipt"]
        files = receipt.get("files") if isinstance(receipt.get("files"), dict) else {}
        for filename, digest in files.items():
            last_hash[filename] = (receipt["receipt"], digest)
    git_files, git_note = git_head_files(directory)
    contradicted = 0
    counts = {"read-back": 0, "contradicted": 0, "superseded": 0}
    for receipt in receipts:
        number = receipt["receipt"]
        items = receipt_items(receipt)
        label = "R%d %s" % (number, receipt.get("command", "?"))
        checkable = {item_id: value for item_id, value in items.items() if latest.get(item_id) == number}
        if not checkable:
            counts["superseded"] += 1
            if args.all:
                print("%s: superseded by a later receipt for every item it named" % label)
            continue
        failures = []
        for item_id, expected in sorted(checkable.items(), key=lambda pair: id_key(pair[0])):
            found = read_back(current, item_id)
            if found != expected:
                if expected is None:
                    failures.append("expected #%s gone, found it %s" % (item_id, describe_place(found)))
                elif found is not None and found["bucket"] == expected.get("bucket"):
                    failures.append("expected #%s in %s as written, found it changed" % (item_id, expected.get("bucket")))
                else:
                    failures.append("expected #%s %s, found it %s" % (item_id, describe_place(expected), describe_place(found)))
        ids = ", ".join("#%s" % item_id for item_id in sorted(checkable, key=id_key))
        if failures:
            contradicted += 1
            counts["contradicted"] += 1
            print("%s: contradicted; %s" % (label, "; ".join(failures)))
            continue
        counts["read-back"] += 1
        states = ledger.setdefault(number, {})
        served_before = "served" in states
        writer = receipt.get("writer") or "unknown"
        self_served = writer != "unknown" and writer == agent_id()
        if self_served and not served_before:
            # A witness must not be the writer (41, 85d).
            if args.strict:
                print("%s: read back, but not stamped served: --strict refuses a read-back by its own writer (%s)"
                      % (label, writer))
                continue
            print("warning: %s was read back by its own writer (%s); a different agent should verify it" % (label, writer))
        if not served_before:
            states["served"] = {"receipt": number, "state": "served", "time": _now_iso(),
                                "seat": "cli-second-run", "agent": agent_id(), "route": "read-back from disk"}
            append_jsonl(directory, STAMPS, states["served"])
        if "published" not in states:
            if git_files is None:
                published = "n/a (%s)" % git_note
            else:
                def in_head(item_id, expected):
                    if expected is None:
                        return read_back(git_files, item_id) is None
                    return read_back_from(git_files.get(expected["file"]), expected["file"], item_id) == expected

                if git_files and all(in_head(item_id, expected) for item_id, expected in checkable.items()):
                    states["published"] = {"receipt": number, "state": "published", "time": _now_iso(),
                                           "seat": "git", "route": "HEAD %s" % git_note}
                    append_jsonl(directory, STAMPS, states["published"])
                    published = "yes (HEAD %s)" % git_note
                else:
                    published = "no"
        else:
            published = "yes (%s)" % states["published"].get("route", "")
        publish_ok = "published" in states or git_files is None
        if "verified" not in states and args.owner_approved and served_before and publish_ok:
            states["verified"] = {"receipt": number, "state": "verified", "time": _now_iso(),
                                  "seat": "human", "route": "--owner-approved"}
            append_jsonl(directory, STAMPS, states["verified"])
        verified = "yes (owner)" if "verified" in states else "no"
        print("%s: read-back (cli-second-run) %s; served=yes published=%s verified=%s"
              % (label, ids, published, verified))
    # A file that changed since the last receipt that wrote it, with
    # no receipt since: a hand edit, or a write from another machine.
    unreceipted = []
    for filename, (number, digest) in sorted(last_hash.items()):
        data = current.get(filename)
        if data is not None and hashlib.sha256(data).hexdigest() != digest:
            unreceipted.append(filename)
            print("no receipt: %s changed after R%d and no receipt explains it" % (filename, number))
    if not receipts:
        print("verify: no receipts yet; writes made before 1.7.0, by hand, or on another machine have none")
        return 0
    print(
        "verify: %d read back, %d contradicted, %d superseded, %d file(s) changed with no receipt"
        % (counts["read-back"], counts["contradicted"], counts["superseded"], len(unreceipted))
    )
    return 1 if contradicted else 0


def written_after_read(written, last_read):
    """True when the item was written after its last recorded read,
    False when read since, None when either stamp is missing."""
    from datetime import datetime
    if not written or not last_read:
        return None
    try:
        return datetime.fromisoformat(written) > datetime.fromisoformat(last_read["time"])
    except (TypeError, ValueError, KeyError):
        return None


def receipts_with_no_reading(directory):
    """Receipts that a verify could still read back and none has: the
    third verification state, commissioned but no reading (71d)."""
    receipts = [entry for entry in read_jsonl(directory, RECEIPTS) if isinstance(entry.get("receipt"), int)]
    ledger = ledger_for(read_jsonl(directory, STAMPS))
    latest = {}
    for receipt in receipts:
        for item_id in receipt_items(receipt):
            latest[item_id] = receipt["receipt"]
    return [
        receipt for receipt in receipts
        if "served" not in ledger.get(receipt["receipt"], {})
        and any(latest.get(item_id) == receipt["receipt"] for item_id in receipt_items(receipt))
    ]


def command_label(args):
    item = getattr(args, "item", None)
    return "%s %s" % (args.command, ("#%s" % item.lstrip("#")) if item else "")


def run_recorded(directory, args):
    """Run a command; if it wrote a state file, leave a receipt."""
    before = read_state_bytes(directory)
    del PENDING_WRITES[:]
    RECEIPT_NOTES.clear()
    try:
        return args.func(args)
    finally:
        if PENDING_WRITES:
            record_receipt(directory, command_label(args).strip(), before)
            del PENDING_WRITES[:]
        RECEIPT_NOTES.clear()


# --- 1.8.0: three-valued reads, census, and waits ----------------------
# Feedback 71d, 72f, 76, 61 (found / not-found / no-reading), 82, 82a,
# 84a, 30, 76l (absence needs a census), 83f (an editable witness), 1,
# 2, 75b, 85l (the empty interval and the idle tag).
LEDGER_HISTORY = os.path.join(".statecat", "ledger-history.jsonl")
IDLE_LINE = "  - idle: waiting with nothing to do until it resolves"


def ledger_history(directory):
    """(ids ever seen, ids accepted as removed) from the append-only
    ledger history, or (None, None) when there is no history."""
    if not os.path.exists(os.path.join(directory, LEDGER_HISTORY)):
        return None, None
    seen, accepted = set(), {}
    for entry in read_jsonl(directory, LEDGER_HISTORY):
        ids = [item_id for item_id in entry.get("ids") or [] if is_item_id(item_id)]
        if entry.get("event") == "seen":
            seen.update(ids)
        elif entry.get("event") == "accepted":
            for item_id in ids:
                accepted[item_id] = entry
    return seen, accepted


def ledger_edited_ids(directory):
    """IDs the history saw and never accepted as removed that are not
    on the ledger any more: the ledger was edited in place."""
    seen, accepted = ledger_history(directory)
    if seen is None or read_check_receipt(directory) is None:
        return []
    return sorted(seen - set(accepted) - ledger_ids(directory), key=id_key)


def waited_line(item, today=None):
    """How long a wait lasted, written when it leaves a waiting bucket:
    the interval is the part of a wait that stays legible (85l)."""
    today = today or date.today()
    if not reliable_date(item):
        return "  - waited: unknown (the start date is not known)"
    days = (today - date.fromisoformat(item.item_date)).days
    return "  - waited: %d day%s (%s to %s)" % (days, "" if days == 1 else "s", item.item_date, today.isoformat())


def find_report(directory, item_id):
    """One of three readings for an item: found, not-found (looked in
    both files; with what is known about why), or no-reading (could
    not look). Never a bare yes or no."""
    data = read_state_bytes(directory)
    unreadable = [filename for filename in (STATE, ARCHIVE) if data.get(filename) is None]
    state, archive = _parse_pair(directory, data)
    for parsed in (state, archive):
        item = parsed.find(item_id)
        if item is not None:
            return {"id": item_id, "result": "found", "bucket": item.bucket,
                    "file": os.path.basename(parsed.path), "why": None}
    if unreadable:
        return {"id": item_id, "result": "no-reading", "bucket": None, "file": None,
                "why": "%s cannot be read here" % " and ".join(unreadable)}
    mapped = legacy_id_map(archive).get(item_id) if isinstance(item_id, int) else None
    if mapped is not None:
        for parsed in (state, archive):
            item = parsed.find(mapped)
            if item is not None:
                return {"id": mapped, "result": "found", "bucket": item.bucket,
                        "file": os.path.basename(parsed.path),
                        "why": "#%s was renamed #%s by init --migrate" % (item_id, mapped)}
        item_id = mapped
    seen, accepted = ledger_history(directory)
    tombstone = tombstones_by_id(directory).get(item_id)
    if tombstone is not None:
        why = "erased: tombstone from %s by %s (%s)" % (
            tombstone.get("time", "?"), tombstone.get("signer", "?"), tombstone.get("reason") or "no reason given")
    elif item_id in ledger_ids(directory):
        why = "missing: an earlier check saw it and no tombstone explains it"
    elif accepted and item_id in accepted:
        why = "removed on purpose: accepted %s" % accepted[item_id].get("time", "?")
    elif state.last_id is not None and isinstance(item_id, int) and item_id > state.last_id:
        why = "never issued: Last ID used is #%s" % state.last_id
    else:
        why = "issued, but no check on this machine saw it, so whether it was erased or never written is unknown"
    return {"id": item_id, "result": "not-found", "bucket": None, "file": None, "why": why}


TOMBSTONES = os.path.join(".statecat", "tombstones.jsonl")


def write_tombstone(directory, item_id, kind, reason, before, source, projections=None, silence_days=None):
    """A signed record that an item left both files, with its last
    known text (the diff's before side) and where that text came from.
    A tombstone with no before text says so; it is never invented."""
    reached = {STATE: "absent", ARCHIVE: "absent", "ID ledger": "kept (the ID stays retired)"}
    reached.update(projections or {})
    entry = {
        "id": item_id, "time": _now_iso(), "kind": kind, "signer": agent_id(), "reason": reason,
        "before": before, "before_source": source or "unknown: no receipt or snapshot here holds it",
        "projections": reached, "version": VERSION,
    }
    if silence_days is not None:
        entry["silence_days"] = silence_days
    append_jsonl(directory, TOMBSTONES, entry)


def snapshot_text(directory, name, item_id):
    for snapshot, _kind, path in list_snapshots(directory):
        if snapshot == name:
            data = {}
            for filename in (STATE, ARCHIVE):
                try:
                    with open(os.path.join(path, filename), "rb") as handle:
                        data[filename] = handle.read()
                except OSError:
                    data[filename] = None
            found = read_back(data, item_id)
            return found["block"] if found else None
    return None


def dangling_references(directory, state, archive):
    """Warnings for items that mention an #ID that is in neither file."""
    present = present_ids(state, archive)
    found = []
    for item in state.items:
        text = " ".join([item.text] + [state.lines[index][0] for index in item.continuation_indices])
        tokens = re.findall(r"#([0-9]{1,%d}|sc-[0-9a-hjkmnp-tv-z]{4,12})\b" % MAX_ID_DIGITS, text)
        for referent in sorted(set(id_from_token(token) for token in tokens), key=id_key):
            if referent != item.item_id and referent not in present:
                why = find_report(directory, referent)["why"]
                found.append("dangling: %s refers to #%s, which is in neither file (%s)" % (id_label(item), referent, why))
    return found


def last_known_text(directory, item_id):
    """(text, source) for an item that is gone: the block its newest
    receipt meant to write, else the newest snapshot holding it, else
    (None, None). Text edited by hand after either is not known."""
    for receipt in reversed(read_jsonl(directory, RECEIPTS)):
        if not isinstance(receipt.get("receipt"), int):
            continue
        expected = receipt_items(receipt)
        if item_id in expected and expected[item_id] is not None:
            return expected[item_id].get("block"), "receipt R%d (%s)" % (receipt["receipt"], receipt.get("command", "?"))
    snapshot = snapshot_holding(directory, item_id)
    if snapshot:
        return snapshot_text(directory, snapshot, item_id), "snapshot %s" % snapshot
    return None, None


def silence_days(state, item):
    """Days since the last word on a waiting item: its newest recheck
    note, else its own date. None when neither is a real date."""
    last = item.item_date if reliable_date(item) else None
    for index in item.continuation_indices:
        match = re.match(r"^\s+- ([0-9]{4}-[0-9]{2}-[0-9]{2}) still waiting\b", state.lines[index][0])
        if match and _valid_date(match.group(1)) and (last is None or match.group(1) > last):
            last = match.group(1)
    if last is None:
        return None
    return (date.today() - date.fromisoformat(last)).days


def tombstones_by_id(directory):
    """{item id: latest tombstone}."""
    result = {}
    for entry in read_jsonl(directory, TOMBSTONES):
        item_id = entry.get("id")
        if is_item_id(item_id):
            result[item_id] = entry
    return result


def item_origins(directory):
    """{item id: (writer, receipt number, time)} from the newest
    receipt that wrote each item's current block."""
    origins = {}
    for receipt in read_jsonl(directory, RECEIPTS):
        if not isinstance(receipt.get("receipt"), int):
            continue
        for item_id, expected in receipt_items(receipt).items():
            if expected is not None:
                origins[item_id] = (receipt.get("writer") or "unknown", receipt["receipt"], receipt.get("time"), expected.get("block"))
    return origins


def origin_of(origins, parsed, item):
    """Recorded (a receipt here wrote this exact block, and names its
    writer) or testimony (no writer is known: hand-written, written on
    another machine, or changed since). Feedback 66i, 85d."""
    entry = origins.get(item.item_id)
    block = "\n".join(parsed.lines[index][0] for index in [item.line_index] + item.continuation_indices)
    if entry is None:
        return {"kind": "testimony", "writer": None, "receipt": None, "written": None,
                "why": "no receipt on this machine wrote it"}
    writer, number, when, written_block = entry
    if written_block != block:
        return {"kind": "testimony", "writer": None, "receipt": number, "written": when,
                "why": "changed since receipt R%d wrote it" % number}
    return {"kind": "recorded", "writer": writer, "receipt": number, "written": when, "why": None}


def cmd_find(args):
    directory = require_root()
    item_id = parse_id(args.item)
    if item_id is None:
        sys.stderr.write("error: bad item id %r\n" % args.item)
        return 1
    report = find_report(directory, item_id)
    if report["why"] and report["result"] == "found":
        sys.stderr.write("note: %s\n" % report["why"])
    item_id = report["id"]
    report["seat"] = "this machine's files and records"
    if report["result"] == "found":
        state, archive = read_state_and_archive(directory)
        parsed = state if report["file"] == STATE else archive
        report["origin"] = origin_of(item_origins(directory), parsed, parsed.find(item_id))
    if args.json:
        print(json.dumps(report, indent=2))
    elif report["result"] == "found":
        origin = report["origin"]
        said = ("recorded by %s (R%d)" % (origin["writer"], origin["receipt"]) if origin["kind"] == "recorded"
                else "testimony: %s" % origin["why"])
        print("found: #%s in %s (%s); %s" % (item_id, report["bucket"], report["file"], said))
    elif report["result"] == "not-found":
        print("not-found: #%s is in neither %s nor %s; %s" % (item_id, STATE, ARCHIVE, report["why"]))
    else:
        print("no-reading: #%s: %s" % (item_id, report["why"]))
    if report["result"] == "found":
        record_read(directory, "find", [item_id])
    return {"found": 0, "not-found": 1, "no-reading": 2}[report["result"]]


def snapshot_holding(directory, item_id):
    """Newest snapshot that still holds an item, or None."""
    for name, _kind, path in reversed(list_snapshots(directory)):
        data = {}
        for filename in (STATE, ARCHIVE):
            try:
                with open(os.path.join(path, filename), "rb") as handle:
                    data[filename] = handle.read()
            except OSError:
                data[filename] = None
        if read_back(data, item_id) is not None:
            return name
    return None


def cmd_census(args):
    """Count what should be there against what is, and file each gap
    with whether a reader here can repair it."""
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    receipt = read_check_receipt(directory)
    expected = ledger_ids(directory)
    present = present_ids(state, archive)
    missing = sorted(expected - present, key=id_key)
    edited = ledger_edited_ids(directory)
    _seen, accepted = ledger_history(directory)
    when = receipt.get("time") if receipt else None
    print("census: expected %d (the ID ledger as of %s), present %d, missing %d, closed on purpose %d, ledger-edited %d"
          % (len(expected), when or "no check yet", len(present), len(missing), len(accepted or {}), len(edited)))
    if receipt is None:
        print("census: no-reading: no check has run here, so there is no expected set; run check first")
        return 0
    absences = []
    for item_id in missing + edited:
        snapshot = snapshot_holding(directory, item_id)
        kind = "missing" if item_id in missing else "ledger-edited"
        if snapshot:
            absences.append((0, "absence: #%s %s; reader-repairable: restore %s holds it" % (item_id, kind, snapshot)))
        else:
            absences.append((1, "absence: #%s %s; not reader-repairable: no snapshot here holds it" % (item_id, kind)))
    for _rank, line in sorted(absences):
        print(line)
    for item_id in sorted(accepted or {}, key=id_key):
        entry = accepted[item_id]
        print("closed: #%s accepted as removed %s by %s (%s)" % (
            item_id, entry.get("time", "?"), entry.get("agent", "?"), entry.get("because") or "no reason given"))
    return 0


CHECK_RECEIPT = os.path.join(".statecat", "last-check.json")


def _file_sha256(path):
    """sha256 hex of a file's bytes, or None when it cannot be read."""
    import hashlib
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return None


def read_check_receipt(directory):
    """The last check's receipt (a dict), or None when there is none
    or it is unreadable. A broken receipt is treated as no receipt."""
    try:
        with open(os.path.join(directory, CHECK_RECEIPT), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("time"), str):
        return None
    return data


def receipt_changed_files(directory, receipt):
    """Which state files differ from what the receipt's check saw."""
    changed = []
    for filename, key in ((STATE, "state_sha256"), (ARCHIVE, "archive_sha256")):
        if _file_sha256(os.path.join(directory, filename)) != receipt.get(key):
            changed.append(filename)
    return changed


def _receipt_time(receipt):
    from datetime import datetime
    try:
        return datetime.fromisoformat(receipt["time"])
    except (TypeError, ValueError, KeyError):
        return None


def _format_age(seconds):
    if seconds < 60:
        return "just now"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = int(seconds // size)
            return "%d %s%s ago" % (count, unit, "" if count == 1 else "s")
    return "just now"


def describe_check_receipt(directory, receipt):
    """One 'Last check: ...' line for status."""
    from datetime import datetime
    if receipt is None:
        return "Last check: never recorded"
    when = _receipt_time(receipt)
    if when is None:
        return "Last check: never recorded"
    result = receipt.get("result")
    if result == "warnings":
        count = receipt.get("warnings", 0)
        result = "%s warning%s" % (count, "" if count == 1 else "s")
    elif result == "problems":
        count = receipt.get("problems", 0)
        result = "%s structural problem%s" % (count, "" if count == 1 else "s")
    else:
        result = "clean"
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    age = _format_age(max(0.0, (now - when).total_seconds()))
    changed = receipt_changed_files(directory, receipt)
    if changed:
        since = "%s changed since" % " and ".join(changed)
    else:
        since = "files unchanged since"
    return "Last check: %s, %s, %s, %s" % (when.strftime("%Y-%m-%d %H:%M"), result, age, since)


def check_receipt_json(directory, state, archive):
    """The receipt for show --json, with files_changed_since added.
    The full list of seen IDs is left out; missing_ids is what a
    reader needs from it."""
    receipt = read_check_receipt(directory)
    if receipt is None:
        return None
    data = dict(receipt)
    data.pop("seen_ids", None)
    data["files_changed_since"] = bool(receipt_changed_files(directory, receipt))
    data["missing_ids"] = missing_ids(directory, state, archive)
    data["same_version"] = receipt.get("version") == VERSION
    return data


def present_ids(state, archive):
    """Every item ID in STATE.md or STATE-ARCHIVE.md right now."""
    return set(state.all_ids()) | set(archive.all_ids())


def ledger_ids(directory):
    """Every item ID a check has seen in this project, from the check
    receipt. Empty when there is no receipt or it has no usable list:
    a missing ledger means nothing is known, never that IDs are lost."""
    receipt = read_check_receipt(directory)
    seen = receipt.get("seen_ids") if receipt else None
    if not isinstance(seen, list):
        return set()
    return {value for value in seen if is_item_id(value)}


def missing_ids(directory, state, archive):
    """IDs an earlier check saw that are in neither file now, sorted."""
    return sorted(ledger_ids(directory) - present_ids(state, archive), key=id_key)


def accept_missing_ids(directory, state, archive, because=None):
    """Drop missing IDs from the ledger, for items removed on purpose.
    Returns the IDs dropped. They stay retired: the Last ID used
    counter is already past them. The acceptance is appended to the
    ledger history, so a later check can tell an accepted removal from
    an edited ledger."""
    gone = missing_ids(directory, state, archive)
    receipt = read_check_receipt(directory)
    if not gone or receipt is None:
        return gone
    append_jsonl(directory, LEDGER_HISTORY, {
        "time": _now_iso(), "event": "accepted", "ids": gone, "agent": agent_id(), "because": because,
    })
    record = load_confidence_record(directory)
    for item_id in gone:
        before, source = last_known_text(directory, item_id)
        write_tombstone(directory, item_id, "accepted-missing", because, before, source,
                        {"confidence record": "dropped" if record.pop(item_id, None) is not None else "none",
                         "ID ledger": "dropped (the ID stays retired: Last ID used is past it)"})
    if os.path.exists(os.path.join(directory, CONFIDENCE_RECORD)):
        save_confidence_record(directory, record)
    receipt["seen_ids"] = sorted(present_ids(state, archive), key=id_key)
    path = os.path.join(directory, CHECK_RECEIPT)
    try:
        atomic_write_bytes(path, (json.dumps(receipt, indent=2) + "\n").encode("utf-8"))
    except OSError as exc:
        fail_cleanly("could not update %s (%s)" % (CHECK_RECEIPT, exc.strerror or exc))
    return gone


def write_check_receipt(directory, problems, warnings, state, archive):
    """Record this check in .statecat/last-check.json, overwriting the
    previous one. It records that the files passed (or failed) the
    structural check at this time, not that their entries are true.
    A receipt that cannot be written is a note, never a failure."""
    from datetime import datetime
    if problems:
        result = "problems"
    elif warnings:
        result = "warnings"
    else:
        result = "clean"
    old_seen = ledger_ids(directory)
    if not os.path.exists(os.path.join(directory, LEDGER_HISTORY)):
        # First check with a history: the baseline is everything known.
        newly_seen = old_seen | present_ids(state, archive)
    else:
        newly_seen = present_ids(state, archive) - old_seen
    if newly_seen:
        append_jsonl(directory, LEDGER_HISTORY, {"time": _now_iso(), "event": "seen", "ids": sorted(newly_seen, key=id_key)})
    data = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "result": result,
        "problems": len(problems),
        "warnings": len(warnings),
        "state_sha256": _file_sha256(os.path.join(directory, STATE)),
        "archive_sha256": _file_sha256(os.path.join(directory, ARCHIVE)),
        "last_id": state.last_id,
        "version": VERSION,
        # Every ID any check has seen: the earlier list plus what is
        # in the files now. It only shrinks through --accept-missing.
        "seen_ids": sorted(ledger_ids(directory) | present_ids(state, archive), key=id_key),
    }
    path = os.path.join(directory, CHECK_RECEIPT)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode("utf-8"))
    except OSError as exc:
        sys.stderr.write(
            "note: could not record this check in %s (%s)\n"
            % (CHECK_RECEIPT, exc.strerror or exc)
        )
    refresh_confidence_record(directory, state, archive)


def cmd_check(args):
    directory = require_root()
    state, archive = read_state_and_archive(directory)
    if getattr(args, "accept_missing", False):
        if not getattr(args, "because", None):
            if getattr(args, "strict", False):
                sys.stderr.write("error: --strict: --accept-missing needs --because; a deletion without a reason cannot be audited\n")
                return 1
            print("note: no --because given; the tombstones record no reason")
        accepted = accept_missing_ids(directory, state, archive, getattr(args, "because", None))
        if accepted:
            print(
                "accepted %d missing item ID(s): %s"
                % (len(accepted), ", ".join("#%s" % item_id for item_id in accepted))
            )
        else:
            print("no missing item IDs to accept")
    problems = structural_problems(state, archive)
    warnings = warnings_for(state, archive, directory)
    for problem in problems:
        print("problem: %s" % problem)
    for warning in warnings:
        print(warning)
    if getattr(args, "fix", False) or getattr(args, "fix_ids", False):
        if problems:
            sys.stderr.write("error: structural problems must be fixed before --fix can run.\n")
            return 1
        # --fix is exempt from the Parked guard: it only adds IDs/dates.
        # Fix in memory first and snapshot only when there is something
        # to write: a no-op --fix used to add an identical snapshot each
        # run, pushing real ones out of backups_kept and making the
        # no-op copy the default restore target. The lock is held, so
        # the files on disk are still the ones read here.
        fixed = []
        today = today_str()
        for item in list(state.items):
            changed = False
            if item.item_id is None:
                new_id = state.next_id(archive, ledger_ids(directory))
                item.item_id = new_id
                if state.counter_mode:
                    state.set_last_id(new_id)
                changed = True
            if item.item_date is None:
                item.item_date = today
                item.starred = True
                changed = True
            if changed:
                state.lines[item.line_index][0] = item.render()
                fixed.append(item.item_id)
        # Raise a drifted counter to the highest ID actually in use.
        # Random-ID files have no counter to fix.
        highest = highest_counter_id(state, archive)
        counter_fixed = False
        if not state.counter_mode:
            pass
        elif state.last_id is None:
            # The Last ID used line itself is missing: restore it
            # from the highest ID in use (or #0 when there are none),
            # instead of reporting "nothing to fix".
            state.set_last_id(highest)
            counter_fixed = True
        elif highest > state.last_id:
            state.set_last_id(highest)
            counter_fixed = True
        if fixed or counter_fixed:
            take_snapshot(directory, "pre-write")
            atomic_write(os.path.join(directory, STATE), state.lines)
            for fixed_id in fixed:
                print("fixed #%s" % fixed_id)
            if counter_fixed:
                print("fixed Last ID used to #%s" % highest)
        else:
            print("check: nothing to fix")
        # The receipt describes the files as they are now, after the fix.
        state, archive = read_state_and_archive(directory)
        write_check_receipt(
            directory,
            structural_problems(state, archive),
            warnings_for(state, archive, directory),
            state,
            archive,
        )
        return 0
    write_check_receipt(directory, problems, warnings, state, archive)
    if problems:
        print("check: %d structural problem(s)" % len(problems))
        return 1
    if warnings:
        print("check: %d warning(s)" % len(warnings))
        return 0
    print("check: clean")
    return 0


def find_snapshot(snapshots, name):
    """Find one snapshot by exact name or unique prefix.

    Returns (name, kind, path), or None when there is no match.
    Raises ValueError on an ambiguous prefix."""
    match = None
    for candidate in snapshots:
        if candidate[0] == name:
            return candidate
        if candidate[0].startswith(name):
            if match is not None:
                raise ValueError("ambiguous snapshot %r" % name)
            match = candidate
    return match


def snapshot_is_complete(target_path, target_name):
    """Validate a snapshot BEFORE anything is overwritten.

    Both files must be present and parse as UTF-8. A snapshot that
    fails here is refused with a clean error and nothing is
    restored, instead of silently skipping the missing file while
    printing success. Structural problems in a snapshot do not
    fail validation: restoring a broken snapshot still warns after
    the restore, as before.
    """
    for filename in (STATE, ARCHIVE):
        path = os.path.join(target_path, filename)
        if not os.path.exists(path):
            sys.stderr.write(
                "error: snapshot %r is incomplete: %s is missing; "
                "nothing was restored.\n" % (target_name, filename)
            )
            return False
    # Parsing both files also rejects invalid UTF-8, via StateFile,
    # before any file is touched.
    StateFile(os.path.join(target_path, STATE))
    StateFile(os.path.join(target_path, ARCHIVE))
    return True


def atomic_write_pair(directory, data_by_filename):
    """Write both state files as a pair: stage both temp files
    first, then rename both back-to-back. That cannot make two
    renames truly atomic, but no file I/O happens between them,
    so the window in which a crash could leave a mixed pair is
    just the two renames. Each file keeps its own target's
    permission bits (umask for a new file), like atomic_write."""
    import tempfile
    staged = []
    for filename, data in data_by_filename:
        capture_write(filename, data)
    try:
        for filename, data in data_by_filename:
            target = _write_target(os.path.join(directory, filename))
            tmp_dir = os.path.dirname(target) or "."
            handle, tmp_path = tempfile.mkstemp(dir=tmp_dir, prefix=".statecat-tmp-")
            with os.fdopen(handle, "wb") as out:
                out.write(data)
            os.chmod(tmp_path, _mode_for_write(target))
            staged.append((tmp_path, target))
        for tmp_path, target in staged:
            os.replace(tmp_path, target)
    except BaseException:
        for tmp_path, _target in staged:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def _available_snapshots_text(snapshots):
    if not snapshots:
        return "no snapshots are available"
    return "available snapshots: %s" % ", ".join(
        name for name, _kind, _path in snapshots
    )


def cmd_restore(args):
    directory = find_restore_root()
    if directory is None:
        if args.list:
            print("no snapshots")
            return 0
        sys.stderr.write(
            "error: no %s or .statecat/backups found in this folder or any "
            "parent folder; no snapshots to restore.\n" % STATE
        )
        return 1
    snapshots = list_snapshots(directory)
    if args.list:
        if not snapshots:
            print("no snapshots")
            return 0
        for name, kind, _path in snapshots:
            print("%s %s" % (name, kind))
        return 0
    if args.snapshot:
        try:
            match = find_snapshot(snapshots, args.snapshot)
        except ValueError as exc:
            sys.stderr.write("error: %s\n" % exc)
            return 1
        if match is None:
            sys.stderr.write("error: no snapshot %r\n" % args.snapshot)
            sys.stderr.write("%s\n" % _available_snapshots_text(snapshots))
            return 1
        target_name, _kind, target_path = match
    else:
        pre_write = [item for item in snapshots if item[1] == "pre-write"]
        if not pre_write:
            sys.stderr.write("error: no pre-write snapshot to restore\n")
            return 1
        target_name, _kind, target_path = pre_write[-1]
    if not snapshot_is_complete(target_path, target_name):
        return 1
    # Read the target before the safety snapshot: taking it prunes
    # the oldest snapshots, and at the backups_kept limit the oldest
    # one can be the very snapshot being restored.
    data_by_filename = []
    for filename in (STATE, ARCHIVE):
        with open(os.path.join(target_path, filename), "rb") as handle:
            data_by_filename.append((filename, handle.read()))
    # Safety snapshot next; it is never the default target.
    take_snapshot(directory, "safety")
    before = read_state_bytes(directory)
    atomic_write_pair(directory, data_by_filename)
    print("restored %s" % target_name)
    # Roll back the state, never the evidence (76b): an item the
    # restore takes out of both files gets a tombstone with its text.
    old = locations(*_parse_pair(directory, before))
    new = locations(*_parse_pair(directory, dict(data_by_filename)))
    for item_id in sorted(set(old) - set(new), key=id_key):
        write_tombstone(directory, item_id, "restore", "rolled back by restore to %s" % target_name,
                        old[item_id]["block"], "the files just before the restore")
        print("tombstone: #%s (rolled back; its text is kept in %s)" % (item_id, TOMBSTONES))
    # Verify what was restored: a snapshot can itself carry structural
    # problems, and installing it silently would trade one broken
    # state for another.
    state, archive = read_state_and_archive(directory)
    problems = structural_problems(state, archive)
    if problems:
        print("warning: restored files have structural problems:")
        for problem in problems:
            print("problem: %s" % problem)
    gone = missing_ids(directory, state, archive)
    if gone:
        print(
            "note: %d item ID(s) seen at an earlier check are not in the restored "
            "files; check reports them until you run check --accept-missing"
            % len(gone)
        )
    return 0


def cmd_diff(args):
    import difflib
    directory = require_root()
    snapshots = list_snapshots(directory)
    if args.snapshot:
        try:
            match = find_snapshot(snapshots, args.snapshot)
        except ValueError as exc:
            sys.stderr.write("error: %s\n" % exc)
            return 1
        if match is None:
            sys.stderr.write("error: no snapshot %r\n" % args.snapshot)
            sys.stderr.write("%s\n" % _available_snapshots_text(snapshots))
            return 1
        target_name, _kind, target_path = match
    else:
        pre_write = [item for item in snapshots if item[1] == "pre-write"]
        if not pre_write:
            sys.stderr.write("error: no pre-write snapshot to diff against\n")
            return 1
        target_name, _kind, target_path = pre_write[-1]
    state, archive = read_state_and_archive(directory)
    changed = False
    for filename, current in ((STATE, state.lines), (ARCHIVE, archive.lines)):
        snapshot_file = os.path.join(target_path, filename)
        if not os.path.exists(snapshot_file):
            continue
        try:
            # utf-8-sig, like StateFile reads the current files, so a
            # BOM alone never shows up as a changed first line.
            with open(snapshot_file, "r", encoding="utf-8-sig", newline="") as handle:
                old = handle.readlines()
        except UnicodeDecodeError:
            fail_cleanly(
                "snapshot %s file %s is not valid UTF-8" % (target_name, filename)
            )
        new = [content + ending for content, ending in current]
        diff = list(difflib.unified_diff(
            old, new,
            fromfile="%s/%s" % (target_name, filename),
            tofile=filename,
        ))
        if diff:
            changed = True
            for line in diff:
                sys.stdout.write(line if line.endswith("\n") else line + "\n")
    if not changed:
        print("no differences")
    return 0


def add_challenge_arguments(p, validity=True):
    """The field flags shared by add, supersede and annotate."""
    p.add_argument("--evidence", action="append", metavar="TEXT",
                   help="What evidence the item rests on (repeatable)")
    p.add_argument("--not-checked", dest="not_checked", action="append", metavar="TEXT",
                   help="What was not checked or was left out (repeatable)")
    p.add_argument("--wrong-if", dest="wrong_if", action="append", metavar="TEXT",
                   help="What would show it is wrong (repeatable)")
    p.add_argument("--over", action="append", metavar="TEXT",
                   help="The rejected alternative, and why it lost (repeatable)")
    if validity:
        p.add_argument("--valid-until", dest="valid_until", metavar="DATE",
                       help="Decided items: the claim's own expiry, YYYY-MM-DD")
        p.add_argument("--checkable-until", dest="checkable_until", metavar="DATE",
                       help="Decided items: when the evidence stops being checkable, YYYY-MM-DD")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="statecat",
        description=(
            "StateCat v2.0.0a1: one living project state, readable by any agent "
            "in one read. Local only, plain Markdown, no network calls."
        ),
    )
    parser.add_argument("--version", action="version", version="statecat " + VERSION)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="Create STATE.md, STATE-ARCHIVE.md, and .statecat/backups/")
    p.add_argument("project", nargs="?", help="Project name for the About header")
    p.add_argument("--no-pointer", action="store_true", help="Do not install the read-first pointer line")
    p.add_argument("--no-gitignore", action="store_true", help="Do not edit .gitignore or .gitattributes")
    p.add_argument("--counter-ids", action="store_true", help="Use #1, #2, ... instead of random IDs (only safe if you never branch)")
    p.add_argument("--migrate", action="store_true", help="Convert an existing project's #1, #2, ... IDs to random IDs")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("pointer", help="Print the read-first pointer line, or install/uninstall it")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help="Append the pointer line to AGENTS.md (or CLAUDE.md)")
    group.add_argument("--uninstall", action="store_true", help="Remove the pointer line from AGENTS.md and CLAUDE.md")
    p.set_defaults(func=cmd_pointer)

    p = sub.add_parser("hook", help="Print the Claude Code SessionStart hook, or install/uninstall it")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--install", action="store_true", help="Add the hook to .claude/settings.json, keeping other settings")
    group.add_argument("--uninstall", action="store_true", help="Remove the StateCat hook from .claude/settings.json")
    p.set_defaults(func=cmd_hook)

    p = sub.add_parser("show", help="Print the full state, or one bucket")
    p.add_argument("bucket", nargs="?", help="Bucket name, e.g. Open")
    p.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of Markdown")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("status", help="Print a compact summary: counts, stale items, size, check result")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("search", help="Search item text (case-insensitive substring); exits 1 when nothing matches",
                         description="Search item text (case-insensitive substring). Exits 1 when nothing matches.")
    p.add_argument("text", help="Text to find")
    p.add_argument("--archive", action="store_true", help="Also search STATE-ARCHIVE.md")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("add", help="Add a dated line to a bucket")
    p.add_argument("bucket", help="Bucket name")
    p.add_argument("text", help="Item text")
    p.add_argument("--because", help="Rationale, appended as ', because ...'")
    p.add_argument("--resolves-when", dest="resolves_when", help="Waiting items: what resolves it, appended as ', resolves when ...'")
    p.add_argument("--review", help="Waiting items: when to look again, YYYY-MM-DD or Nd (days from today)")
    p.add_argument("--since", help="Date it happened or the wait began (YYYY-MM-DD, not in the future), when you record it later; the line also says when it was recorded")
    add_challenge_arguments(p)
    p.add_argument("--confidence", metavar="PERCENT", help="Confidence, 0-100; needs --because or --evidence")
    p.add_argument("--idle", action="store_true", help="Waiting items: a wait with nothing to do, not counted as work")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("move", help="Move an item to another bucket by ID")
    p.add_argument("item", help="Item ID, e.g. 12")
    p.add_argument("bucket", help="Target bucket name")
    p.add_argument("--owner-approved", action="store_true", help="Required to move out of Parked")
    p.add_argument("--resolves-when", dest="resolves_when", help="Into a waiting bucket: what resolves it")
    p.add_argument("--review", help="Into a waiting bucket: when to look again, YYYY-MM-DD or Nd")
    p.set_defaults(func=cmd_move_real)

    p = sub.add_parser("update", help="Replace an item's wording by ID")
    p.add_argument("item", help="Item ID, e.g. 12")
    p.add_argument("text", help="New wording")
    p.add_argument("--owner-approved", action="store_true", help="Required for a parked item")
    p.set_defaults(func=cmd_update)

    p = sub.add_parser("recheck", help="Record 'still waiting' on a waiting item and set its next review date")
    p.add_argument("item", help="Waiting item ID, e.g. 4")
    p.add_argument("--review", required=True, help="Next review date, YYYY-MM-DD or Nd (days from today)")
    p.add_argument("--because", help="Why it is still waiting (required)")
    p.set_defaults(func=cmd_recheck)

    p = sub.add_parser("supersede", help="Replace a Decided item with a new ID, archiving the old one")
    p.add_argument("item", help="Decided item ID, e.g. 3")
    p.add_argument("text", help="Replacement wording")
    p.add_argument("--because", help="Rationale, appended as ', because ...'")
    add_challenge_arguments(p)
    p.add_argument("--confidence", metavar="PERCENT", help="Confidence, 0-100; needs --because or --evidence")
    p.set_defaults(func=cmd_supersede)

    p = sub.add_parser("annotate", help="Add what would prove an item wrong: evidence, not checked, wrong if, over")
    p.add_argument("item", help="Item ID, e.g. 12")
    add_challenge_arguments(p)
    p.add_argument("--idle", action="store_true", help="Waiting items: mark the wait idle, not counted as work")
    p.add_argument("--owner-approved", action="store_true", help="Required for a parked item")
    p.set_defaults(func=cmd_annotate)

    p = sub.add_parser("find", help="Say whether an item is found, not found (and why), or could not be read")
    p.add_argument("item", help="Item ID, e.g. 12")
    p.add_argument("--json", action="store_true", help="Print the reading as JSON")
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("census", help="Count the IDs that should exist against the ones that do, and file each gap")
    p.set_defaults(func=cmd_census)

    p = sub.add_parser("confidence", help="Set an item's confidence; raising it needs --because (new evidence)")
    p.add_argument("item", help="Item ID, e.g. 12")
    p.add_argument("value", help="Percent, 0-100, e.g. 80 or 80%%")
    p.add_argument("--because", help="The new evidence; required to set a first confidence on an item with none, and to raise one")
    p.add_argument("--owner-approved", action="store_true", help="Required for a parked item")
    p.set_defaults(func=cmd_confidence)

    p = sub.add_parser("verify", help="Read every write's receipt back from disk and grade it")
    p.add_argument("--owner-approved", dest="owner_approved", action="store_true",
                   help="The owner confirms receipts an earlier verify already read back")
    p.add_argument("--all", action="store_true", help="Also list receipts superseded by later ones")
    p.add_argument("--strict", action="store_true", help="Refuse to stamp served when the reader is the receipt's own writer")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("audit", help="List decisions that say nothing about how they could be proved wrong")
    p.add_argument("--unchallengeable", action="store_true", help="The unchallengeable report (the default, and the only one so far)")
    p.add_argument("--all-buckets", dest="all_buckets", action="store_true", help="Audit every bucket, not only Decided")
    p.add_argument("--decisions", action="store_true", help="List every decision with its rejected alternative, or flag it missing")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser("archive", help="Move an item to STATE-ARCHIVE.md by ID")
    p.add_argument("item", help="Item ID, e.g. 12")
    p.add_argument("--ended-by-silence", dest="ended_by_silence", action="store_true",
                   help="Waiting items: the wait ended with no word; record how long it was silent, signed by you")
    p.add_argument("--dropped", action="store_true", help="The action was dropped, not done; needs --because")
    p.add_argument("--because", help="With --dropped: why it was dropped")
    p.add_argument("--owner-approved", action="store_true", help="Required for a parked item")
    p.set_defaults(func=cmd_archive)

    p = sub.add_parser("compact", help="Archive Decided items older than N days")
    p.add_argument("--older-than", type=int, default=90, metavar="DAYS", help="Archive Decided items older than this (default 90)")
    p.add_argument("--dry-run", action="store_true", help="List what would be archived, without writing")
    p.add_argument("--because", help="Why, filed with the reason for each claim in the compact receipt")
    p.set_defaults(func=cmd_compact)

    p = sub.add_parser("config", help="Show the effective .statecat/config, or set one key")
    p.add_argument("action", nargs="?", choices=["set"], help="Use 'set' to change one key")
    p.add_argument("key", nargs="?", help="Config key, e.g. stale_days")
    p.add_argument("value", nargs="?", help="New value for the key")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("check", help="Report structural problems and warnings")
    p.add_argument("--fix", action="store_true", help="Assign missing IDs and starred dates (Parked-guard exempt)")
    p.add_argument("--fix-ids", dest="fix_ids", action="store_true", help="Alias for --fix")
    p.add_argument("--accept-missing", dest="accept_missing", action="store_true",
                   help="Stop reporting IDs that an earlier check saw and that were removed on purpose")
    p.add_argument("--because", help="With --accept-missing: why they were removed, kept in the ledger history and tombstones")
    p.add_argument("--strict", action="store_true", help="Refuse what default mode only warns about (--accept-missing without --because)")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("restore", help="Restore a paired snapshot of both files")
    p.add_argument("snapshot", nargs="?", help="Snapshot name, or omit for the most recent pre-write snapshot")
    p.add_argument("--list", action="store_true", help="List snapshots")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("diff", help="Show the unified diff between a snapshot and the current files")
    p.add_argument("snapshot", nargs="?", help="Snapshot name, or omit for the most recent pre-write snapshot")
    p.set_defaults(func=cmd_diff)

    return parser


def use_utf8_output():
    """State files are UTF-8, so output is too. On Windows a piped
    stdout (an agent, a hook, `| cat`) defaults to the ANSI code
    page, and printing any item with a character outside it, such
    as a check mark, crashed with UnicodeEncodeError."""
    for stream in (sys.stdout, sys.stderr):
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if encoding != "utf8":
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, ValueError, OSError):
                pass


def main(argv=None):
    use_utf8_output()
    parser = build_parser()
    args = parser.parse_args(argv)
    # Write commands run whole read-modify-write cycles under the
    # project lock, so two writers cannot silently lose an item.
    # Read-only commands that report on both state files (show,
    # status, search, check, diff) take the lock too: a
    # supersede / archive / compact writes STATE-ARCHIVE.md
    # first and STATE.md second, and a reader in between would
    # otherwise see the same ID in both files. The lock is
    # exclusive, so a reader may wait briefly for a writer to
    # finish (up to the lock timeout); that is the price of
    # never reporting an inconsistent pair. Commands that read
    # neither state file (pointer, config show, restore --list)
    # stay unlocked.
    # init and config set are writers too, and used to bypass the
    # lock: two agents init-ing the same empty directory could
    # interleave and leave STATE.md and STATE-ARCHIVE.md with
    # different project headers, and two simultaneous config
    # sets could each read the same old JSON and lose the other.
    # init has no STATE.md yet, so it cannot use require_root:
    # its lock lives in .statecat/ under the current directory,
    # which the lock creates itself, and the lock does not
    # depend on the state files existing. The second init still
    # fails cleanly inside the lock, once the first has created
    # the files, instead of overwriting them.
    if args.command in (
        "add", "move", "update", "recheck", "supersede", "archive", "compact",
        "annotate", "confidence",
        "show", "status", "search", "check", "diff", "audit", "verify", "find", "census",
    ):
        directory = require_root()
        with project_lock(directory):
            resolve_legacy_item_arg(directory, args)
            return run_recorded(directory, args)
    if args.command == "init" and getattr(args, "migrate", False):
        directory = require_root()
        with project_lock(directory):
            return run_recorded(directory, args)
    if args.command == "init":
        refusal = init_refusal(os.getcwd())
        if refusal is not None:
            sys.stderr.write(refusal)
            return 1
        with project_lock(os.getcwd()):
            return run_recorded(os.getcwd(), args)
    # pointer and hook --install/--uninstall read, edit and replace
    # AGENTS.md / CLAUDE.md / .claude/settings.json, so two of them at
    # once could each read the old file and one would lose the
    # other's change (SC-08, SC-14). They take the project lock; their
    # writes also refuse when the file changed under them, for
    # editors and Claude Code, which do not take the lock.
    if args.command in ("pointer", "hook") and (
        getattr(args, "install", False) or getattr(args, "uninstall", False)
    ):
        with project_lock(find_project_root() or os.getcwd()):
            return args.func(args)
    if args.command == "config" and getattr(args, "action", None) == "set":
        directory = require_root()
        with project_lock(directory):
            return args.func(args)
    if args.command == "restore" and not args.list:
        directory = find_restore_root()
        if directory is not None:
            with project_lock(directory):
                return run_recorded(directory, args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
