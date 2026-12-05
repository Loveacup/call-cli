"""The release fence: a durable guard that freezes a task once its ownership is released.

A released task must not be silently reanimated. The fence is enforced in SQL — the
triggers below abort any write to a fenced task or its events — so it holds even
against stale code holding an old connection.

This module owns the fence's schema and the minimal "release the resources" transition.
It lives outside `release` because `bridge` has to apply that transition inside its own
`BEGIN IMMEDIATE` transaction: sharing the connection is the whole point, and a separate
transaction would leave published events with an un-released task.
"""
from __future__ import annotations

import json
import time

try:
    from .ledger import refresh_coordination_ledger
    from .turn_fence import TurnFence
except ImportError:
    from ledger import refresh_coordination_ledger
    from turn_fence import TurnFence


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


class ReleaseFence:
    """Schema, the resource-only release transition, and the canonical publish path."""

    @staticmethod
    def install(db):
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_fences'").fetchone():
            TurnFence.sync_triggers(db)
            return
        statements = [
            '''CREATE TABLE IF NOT EXISTS release_fences (
                task TEXT PRIMARY KEY, epoch INTEGER NOT NULL, data TEXT NOT NULL,
                receipt TEXT NOT NULL DEFAULT '{}')''',
            '''CREATE TABLE IF NOT EXISTS release_confirmations (
                nonce TEXT PRIMARY KEY, binding TEXT NOT NULL, expires REAL NOT NULL,
                consumed INTEGER NOT NULL DEFAULT 0)''',
            'CREATE TABLE IF NOT EXISTS task_revisions (task TEXT PRIMARY KEY, revision INTEGER NOT NULL)',
        ]
        # Only explicitly enrolled targets are counted. DELETE keeps enrollment,
        # so recreation cannot reset a confirmation's revision to zero.
        for name, operation, identity in (
                ('release_revision', 'UPDATE', 'OLD'),
                ('release_revision_insert', 'INSERT', 'NEW'),
                ('release_revision_delete', 'DELETE', 'OLD')):
            statements.append(f'''CREATE TRIGGER IF NOT EXISTS {name} AFTER {operation} ON tasks
                WHEN EXISTS (SELECT 1 FROM task_revisions WHERE task={identity}.id)
                BEGIN UPDATE task_revisions SET revision=revision+1 WHERE task={identity}.id; END''')
        statements.extend([
                '''CREATE TRIGGER IF NOT EXISTS release_task_update BEFORE UPDATE ON tasks
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.id)
                  AND (NEW.id IS NOT OLD.id OR NEW.owner IS NOT OLD.owner OR NEW.data IS NOT
                       (SELECT data FROM release_fences WHERE task=OLD.id))
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
                '''CREATE TRIGGER IF NOT EXISTS release_task_delete BEFORE DELETE ON tasks
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.id)
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
                '''CREATE TRIGGER IF NOT EXISTS release_task_insert BEFORE INSERT ON tasks
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task=NEW.id)
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
                '''CREATE TRIGGER IF NOT EXISTS release_event_insert BEFORE INSERT ON events
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task=NEW.task)
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
                '''CREATE TRIGGER IF NOT EXISTS release_event_update BEFORE UPDATE ON events
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task IN (OLD.task, NEW.task))
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
                '''CREATE TRIGGER IF NOT EXISTS release_event_delete BEFORE DELETE ON events
                WHEN EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.task)
                BEGIN SELECT RAISE(ABORT, 'Task release fenced'); END''',
        ])
        for statement in statements:
            db.execute(statement)
        TurnFence.sync_triggers(db)

    @staticmethod
    def publish(db, task, receipt):
        # Only the canonical fence projection can cross the SQL trigger. Old Store
        # connections cannot change metadata, owner or state, even with stale code.
        raw = json.dumps(task)
        db.execute('UPDATE release_fences SET data=?,receipt=? WHERE task=?',
                   (raw, canonical(receipt), task['id']))
        db.execute('UPDATE tasks SET data=? WHERE id=?', (raw, task['id']))

    @staticmethod
    def resources(db, task, *, source, actor, risk=None):
        """Release coordination ownership only; preserve business/native observations."""
        ReleaseFence.install(db)
        row = db.execute('SELECT receipt FROM release_fences WHERE task=?', (task['id'],)).fetchone()
        previous = json.loads(row[0]) if row else {}
        if previous.get('state') == 'released':
            return previous
        for entry in task.get('commands', {}).values():
            if entry.get('status') in {'pending', 'queued', 'target_started', 'accepted', 'claimed'}:
                entry['status'] = 'release-revoked'
        if task.get('intervention', {}).get('status') in {'pending', 'queued', 'target_started'}:
            task['intervention']['status'] = 'release-revoked'
        refresh_coordination_ledger(db, task)
        business_state = task['state']
        if source == 'explicit-abandonment' and business_state == 'unknown':
            task.update(state='closed', prompt='', runner_pid=0)
        task.update(resource_state='released', release_epoch=task.get('release_epoch', 1))
        receipt = dict(previous, state='released', phase='resource-only', operation=source,
            source=source, task=task['id'], turn=task['turn'], actor=actor,
            business_state=business_state, resource_state='released', released_at=time.time(),
            external_close_attempted=any(a.get('operation') == 'close' for a in previous.get('attempts', [])),
            arbitraryDetachedDescendantsProven=False,
            risk=risk or 'Native session or detached work may still be active; release is not stop or business success')
        if not row:
            db.execute('INSERT INTO release_fences VALUES (?,?,?,?)',
                       (task['id'], task['release_epoch'], json.dumps(task), canonical(receipt)))
        ReleaseFence.publish(db, task, receipt)
        return receipt
