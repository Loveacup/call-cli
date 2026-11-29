"""Durable turn-level SQLite fence.

Extracted from `bridge` so that `release` can install and query fences without
importing the store module. The class is self-contained: it touches only the
connection it is handed and declares no dependencies beyond the standard library.
"""


class TurnFence:
    """Durable turn-level SQLite fence installed lazily by Step 1 lost-runner settlement."""

    @staticmethod
    def _has_table(db, name):
        return bool(db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone())

    @classmethod
    def has_fence_row(cls, db, task_id, turn=None):
        if not cls._has_table(db, 'turn_fences'):
            return False
        if type(turn) is int:
            return bool(db.execute(
                'SELECT 1 FROM turn_fences WHERE task=? AND turn>=? LIMIT 1', (task_id, turn)
            ).fetchone())
        return bool(db.execute(
            'SELECT 1 FROM turn_fences WHERE task=? LIMIT 1', (task_id,)
        ).fetchone())

    @classmethod
    def _release_fences_has_data(cls, db):
        if not cls._has_table(db, 'release_fences'):
            return False
        return any(row[1] == 'data' for row in db.execute('PRAGMA table_info(release_fences)'))

    @classmethod
    def sync_triggers(cls, db):
        if not cls._has_table(db, 'turn_fences'):
            return
        has_release_data = cls._release_fences_has_data(db)
        release_publish_allow = (
            'AND NOT EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.id AND data IS NEW.data)'
            if has_release_data else ''
        )
        not_released_guard = (
            'AND NOT EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.id)'
            if has_release_data else ''
        )
        db.execute('DROP TRIGGER IF EXISTS turn_fence_task_update')
        db.execute(f'''CREATE TRIGGER turn_fence_task_update BEFORE UPDATE ON tasks
            WHEN EXISTS (SELECT 1 FROM turn_fences WHERE task=OLD.id)
              AND (
                CASE
                  WHEN OLD.data IS NULL OR NOT json_valid(OLD.data) THEN 1
                  WHEN json_type(OLD.data) != 'object' THEN 1
                  WHEN json_type(OLD.data, '$.turn') != 'integer' THEN 1
                  ELSE EXISTS (
                    SELECT 1 FROM turn_fences
                    WHERE task=OLD.id AND turn=json_extract(OLD.data, '$.turn')
                  )
                END
              )
              AND NOT (NEW.id IS OLD.id AND NEW.owner IS OLD.owner AND NEW.data IS OLD.data)
              {release_publish_allow}
              AND NOT (
                NEW.id IS OLD.id AND NEW.owner IS OLD.owner
                {not_released_guard}
                AND CASE
                  WHEN OLD.data IS NULL OR NEW.data IS NULL
                    OR NOT json_valid(OLD.data) OR NOT json_valid(NEW.data) THEN 0
                  WHEN json_type(OLD.data) != 'object' OR json_type(NEW.data) != 'object' THEN 0
                  WHEN json_extract(OLD.data, '$.state') != 'unknown'
                    OR json_extract(NEW.data, '$.state') != 'unknown' THEN 0
                  WHEN json_extract(OLD.data, '$.release_epoch') IS NOT NULL
                    OR json_extract(NEW.data, '$.release_epoch') IS NOT NULL THEN 0
                  WHEN json_type(NEW.data, '$.close_diagnostic') != 'object' THEN 0
                  ELSE json(json_remove(NEW.data, '$.close_diagnostic')) IS json(json_remove(OLD.data, '$.close_diagnostic'))
                END = 1
              )
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''')

    @classmethod
    def install(cls, db):
        db.execute('''CREATE TABLE IF NOT EXISTS turn_fences (
            task TEXT NOT NULL,
            turn INTEGER NOT NULL,
            launch_id TEXT NOT NULL DEFAULT '',
            epoch INTEGER NOT NULL DEFAULT 1,
            reason TEXT NOT NULL,
            receipt TEXT NOT NULL,
            fenced_at REAL NOT NULL,
            PRIMARY KEY (task, turn)
        )''')
        statements = [
            '''CREATE TRIGGER IF NOT EXISTS turn_fence_task_delete BEFORE DELETE ON tasks
            WHEN EXISTS (SELECT 1 FROM turn_fences WHERE task=OLD.id)
              AND (
                CASE
                  WHEN OLD.data IS NULL OR NOT json_valid(OLD.data) THEN 1
                  WHEN json_type(OLD.data) != 'object' THEN 1
                  WHEN json_type(OLD.data, '$.turn') != 'integer' THEN 1
                  ELSE EXISTS (
                    SELECT 1 FROM turn_fences
                    WHERE task=OLD.id AND turn=json_extract(OLD.data, '$.turn')
                  )
                END
              )
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''',
            '''CREATE TRIGGER IF NOT EXISTS turn_fence_task_insert BEFORE INSERT ON tasks
            WHEN EXISTS (SELECT 1 FROM turn_fences WHERE task=NEW.id)
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''',
            '''CREATE TRIGGER IF NOT EXISTS turn_fence_event_insert BEFORE INSERT ON events
            WHEN EXISTS (SELECT 1 FROM turn_fences WHERE task=NEW.task)
              AND (
                CASE
                  WHEN NEW.data IS NULL OR NOT json_valid(NEW.data) THEN 1
                  WHEN json_type(NEW.data) != 'object' THEN 1
                  WHEN json_type(NEW.data, '$.turn') IS NULL THEN (
                    SELECT CASE
                      WHEN data IS NULL OR NOT json_valid(data) THEN 1
                      WHEN json_type(data) != 'object' THEN 1
                      WHEN json_type(data, '$.turn') != 'integer' THEN 1
                      ELSE json_extract(data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=NEW.task)
                    END FROM tasks WHERE id=NEW.task
                  ) IS NOT 0
                  WHEN json_type(NEW.data, '$.turn') != 'integer' THEN 1
                  ELSE json_extract(NEW.data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=NEW.task)
                END
              )
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''',
            '''CREATE TRIGGER IF NOT EXISTS turn_fence_event_update BEFORE UPDATE ON events
            WHEN (
              EXISTS (SELECT 1 FROM turn_fences WHERE task=OLD.task)
              AND (
                NEW.task IS NOT OLD.task
                OR CASE
                     WHEN OLD.data IS NULL OR NOT json_valid(OLD.data) THEN 1
                     WHEN json_type(OLD.data) != 'object' THEN 1
                     WHEN json_type(OLD.data, '$.turn') != 'integer' THEN 1
                     ELSE json_extract(OLD.data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=OLD.task)
                   END
                OR CASE
                     WHEN NEW.data IS NULL OR NOT json_valid(NEW.data) THEN 1
                     WHEN json_type(NEW.data) != 'object' THEN 1
                     WHEN json_type(NEW.data, '$.turn') != 'integer' THEN 1
                     ELSE json_extract(NEW.data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=OLD.task)
                   END
              )
            ) OR (
              EXISTS (SELECT 1 FROM turn_fences WHERE task=NEW.task)
              AND CASE
                    WHEN NEW.data IS NULL OR NOT json_valid(NEW.data) THEN 1
                    WHEN json_type(NEW.data) != 'object' THEN 1
                    WHEN json_type(NEW.data, '$.turn') != 'integer' THEN 1
                    ELSE json_extract(NEW.data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=NEW.task)
                  END
            )
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''',
            '''CREATE TRIGGER IF NOT EXISTS turn_fence_event_delete BEFORE DELETE ON events
            WHEN EXISTS (SELECT 1 FROM turn_fences WHERE task=OLD.task)
              AND CASE
                WHEN OLD.data IS NULL OR NOT json_valid(OLD.data) THEN 1
                WHEN json_type(OLD.data) != 'object' THEN 1
                WHEN json_type(OLD.data, '$.turn') != 'integer' THEN 1
                ELSE json_extract(OLD.data, '$.turn') <= (SELECT MAX(turn) FROM turn_fences WHERE task=OLD.task)
              END
            BEGIN SELECT RAISE(ABORT, 'Task turn fenced'); END''',
        ]
        for stmt in statements:
            db.execute(stmt)
        cls.sync_triggers(db)
