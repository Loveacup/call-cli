"""The task state vocabulary.

Every state a task can hold, declared once. The literals stay inline at their call sites
on purpose — `task['state'] == 'cancelling'` reads better than a constant — but the gate
in `test_task_states` asserts that no other literal is ever assigned to a task's state, so
a typo like 'canceled' fails the build instead of silently creating an unreachable state.

Note this is the *task* state machine. A release receipt also carries a `state` field, but
that one only ever holds 'released'; the two are different concepts that happen to share a
key name.
"""
from __future__ import annotations

QUEUED = 'queued'
RUNNING = 'running'
CANCELLING = 'cancelling'
CLOSING = 'closing'
CLOSED = 'closed'
COMPLETED = 'completed'
CANCELLED = 'cancelled'
UNKNOWN = 'unknown'
WAITING_REPLY = 'waiting_reply'

#: Every state a task may hold.
ALL_TASK_STATES = frozenset({
    QUEUED, RUNNING, CANCELLING, CLOSING, CLOSED,
    COMPLETED, CANCELLED, UNKNOWN, WAITING_REPLY,
})

#: States in which a runner is expected to be making progress.
ACTIVE_STATES = frozenset({QUEUED, RUNNING, CANCELLING})

#: States a turn has already reached its outcome in. `waiting_reply` counts: the turn is
#: settled even though the session is still open for the next one.
SETTLED_STATES = frozenset({COMPLETED, WAITING_REPLY, CANCELLED})

#: The states a release receipt ever carries. A receipt tracks a different thing than a
#: task does: it records whether the *resources* were handed back, and 'unknown' there
#: means the attempt could not be verified. Two machines, two vocabularies, one key name.
RECEIPT_RELEASED = 'released'
RECEIPT_NOT_PREPARED = 'not_prepared'
RECEIPT_UNKNOWN = 'unknown'

#: Every state a release receipt may hold.
RECEIPT_STATES = frozenset({RECEIPT_RELEASED, RECEIPT_NOT_PREPARED, RECEIPT_UNKNOWN})
