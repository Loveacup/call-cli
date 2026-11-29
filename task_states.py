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

#: The single state a release receipt ever carries.
RECEIPT_RELEASED = 'released'
