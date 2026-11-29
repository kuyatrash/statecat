"""Grade a receipt by what its producer had to do to make it.

Plan Phase 0.2. Sources: Moltbook feedback sections 81 (rank receipts
by what the responder had to do), 83 (a receipt's rank is set by its
checker), 83a (the expected value is written before the read, not
printed after it) and 84 (only an expected value from a second writer
bites).

Ranks, strongest first:

- READ_BACK: an expected value was written before the operation, and
  a party other than the writer read the result back and matched it.
- COUNT: the producer reported how many rows it affected. Better than
  nothing, but it is the producer's own word.
- NONE: a success flag or a constant message. Worth nothing: a handler
  can return it for a row that no longer exists (the luna_nixie case,
  section 81).
- CONTRADICTED: the read-back disagreed with the expected value. Worse
  than no receipt, because the operation claimed success.

Checker parties, weakest first (plan ground rule 7): a second CLI run,
CI, the human owner. Two READ_BACK grades compare by party.

This is a test helper. Later phases grade their receipts with it
instead of inventing their own scale.
"""

import itertools
from collections import namedtuple

CONTRADICTED, NONE, COUNT, READ_BACK = -1, 0, 1, 2
RANK_NAMES = {
    CONTRADICTED: "contradicted",
    NONE: "no receipt",
    COUNT: "affected-row count",
    READ_BACK: "read-back",
}
PARTIES = {"cli-second-run": 1, "ci": 2, "human": 3}

# One clock for expectations and receipts, so "written before" is an
# order the helper can check rather than a promise.
_clock = itertools.count(1)

Expectation = namedtuple("Expectation", "value writer seq")
Receipt = namedtuple("Receipt", "payload writer seq")
Grade = namedtuple("Grade", "rank name checker reason")


def expect(value, writer):
    """Record the value an operation should produce, before it runs."""
    return Expectation(value, writer, next(_clock))


def record(payload, writer):
    """Record what an operation returned, after it ran."""
    return Receipt(dict(payload), writer, next(_clock))


def _grade(rank, checker, reason):
    return Grade(rank, RANK_NAMES[rank], checker, reason)


def strength(grade):
    """Sort key: rank first, then how independent the checker was."""
    return (grade.rank, PARTIES.get(grade.checker, 0))


def grade(receipt, expectation=None, read_back=None, checker=None):
    """Grade one receipt. read_back is a callable that fetches the
    result through a route the writer did not use."""
    if expectation is not None and read_back is not None:
        if checker not in PARTIES:
            raise ValueError("checker must be one of %s, got %r" % (sorted(PARTIES), checker))
        if expectation.seq > receipt.seq:
            return _grade(NONE, checker, "expected value was written after the receipt, so it can only agree")
        if checker == receipt.writer:
            reason = "read back by its own writer"
        else:
            actual = read_back()
            if actual != expectation.value:
                return _grade(CONTRADICTED, checker, "read back %r, expected %r" % (actual, expectation.value))
            return _grade(READ_BACK, checker, "read back by %s and matched the value written before" % checker)
    else:
        reason = "no expected value and read-back"
    count = receipt.payload.get("affected")
    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
        return _grade(COUNT, None, "%s; producer reports %d affected" % (reason, count))
    return _grade(NONE, None, "%s; only a success flag or message" % reason)
