"""Small durable task directory; ACPX and Hermes remain the execution owners."""
from __future__ import annotations
import dataclasses
import hashlib
import json
import os
import posixpath
import re
import sqlite3
import uuid
from pathlib import Path
from contextlib import closing, contextmanager


@dataclasses.dataclass(frozen=True)
class Origin:
    profile: str
    session_id: str
    session_key: str
    platform: str = 'cli'
    chat_id: str = ''
    thread_id: str = ''

    def key(self):
        return json.dumps(dataclasses.asdict(self), sort_keys=True)


def capture_origin(get_env, profile):
    sid = get_env('HERMES_SESSION_ID', '')
    key = get_env('HERMES_SESSION_KEY', '') or sid
    if not sid or not key:
        raise ValueError('No host session identity; use a live Hermes session')
    return Origin(profile, sid, key, get_env('HERMES_SESSION_PLATFORM','') or 'cli',
                  get_env('HERMES_SESSION_CHAT_ID',''), get_env('HERMES_SESSION_THREAD_ID',''))


_ANSI_ESCAPE_RE = re.compile(r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?|\x1b[@-Z\\-_]')
_CONTROL_BIDI_RE = re.compile(r'[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]')


def sanitize_label(value, default='unknown', max_len=160):
    """Strip ANSI/control/bidi characters, collapse whitespace, and cap length."""
    if not isinstance(value, str):
        return default
    cleaned = _ANSI_ESCAPE_RE.sub('', value)
    cleaned = _CONTROL_BIDI_RE.sub(lambda m: ' ' if m.group(0) in '\t\n\r\x0b\x0c' else '', cleaned)
    cleaned = ' '.join(cleaned.split())[:max_len].strip()
    return cleaned or default


def normalize_group(group):
    """Validate and sanitize an optional task group label."""
    if group is None:
        return None
    if not isinstance(group, str):
        raise ValueError('group must be a non-empty string')
    cleaned = sanitize_label(group, default='', max_len=128)
    if not cleaned:
        raise ValueError('group must be a non-empty string')
    return cleaned


def build_origin_context(*, surface='unknown', platform='unknown', source=None,
                         chat_type=None, chat_name=None, topic_name=None, session_name=None):
    """Build sanitized non-authoritative origin context without altering Origin."""
    clean_chat = sanitize_label(chat_name)
    clean_topic = sanitize_label(topic_name)
    clean_session = sanitize_label(session_name)
    display_name = next(
        (item for item in (clean_topic, clean_chat, clean_session) if item != 'unknown'),
        'unknown',
    )
    return {
        'surface': sanitize_label(surface),
        'platform': sanitize_label(platform),
        'source': sanitize_label(source),
        'chat_type': sanitize_label(chat_type),
        'chat_name': clean_chat,
        'topic_name': clean_topic,
        'session_name': clean_session,
        'display_name': display_name,
    }


def capture_origin_context(get_env, origin, *, surface='hermes-native'):
    """Capture sanitized Hermes host context strictly from in-memory env vars."""
    return build_origin_context(
        surface=surface,
        platform=origin.platform,
        source=get_env('HERMES_SESSION_SOURCE', ''),
        chat_type=get_env('HERMES_SESSION_CHAT_TYPE', ''),
        chat_name=get_env('HERMES_SESSION_CHAT_NAME', ''),
        topic_name=get_env('HERMES_SESSION_TOPIC_NAME', ''),
        session_name=get_env('HERMES_SESSION_TITLE', ''),
    )


def build_runtime_links(task):
    """Project already-recorded session/process linkage identifiers from a task dict."""
    native_exit = task.get('native_owner_exit')
    return {
        'task_id': task.get('id'),
        'session': task.get('session'),
        'turn': task.get('turn'),
        'control_epoch': task.get('control_epoch', 1),
        'launch_id': task.get('launch_id'),
        'process_id': task.get('process_id') or None,
        'runner_pid': task.get('runner_pid') or None,
        'acpx_record_id': task.get('acpx_record_id'),
        'acpx_session_id': task.get('acpx_session_id'),
        'native_session_id': task.get('native_session_id'),
        'native_predecessor_session_id': task.get('native_predecessor_session_id'),
        'native_owner_exit_pid': native_exit.get('pid') if isinstance(native_exit, dict) else None,
        'backend_request_id': task.get('backend_request_id'),
        'device': task.get('device'),
        'cwd': task.get('cwd'),
    }


_PUBLIC_SURFACE_PROFILES = {
    'standalone': {
        'omit_keys': frozenset({'native_snapshot'}),
        'scrub_close_receipt': False,
        'scrub_runner_loss_actor': False,
        'host_binding': None,
        'recursive_runtime_links': False,
    },
    'hermes-native': {
        'omit_keys': frozenset({'prompt', 'reply_commands', 'native_snapshot'}),
        'scrub_close_receipt': False,
        'scrub_runner_loss_actor': False,
        'host_binding': None,
        'recursive_runtime_links': True,
    },
    'omp-extension': {
        'omit_keys': frozenset({'origin', 'prompt', 'reply_commands', 'controller', 'native_snapshot'}),
        'scrub_close_receipt': True,
        'scrub_runner_loss_actor': True,
        'host_binding': 'omp-extension',
        'recursive_runtime_links': True,
    },
}


def project_public_task(value, *, surface='standalone'):
    """Project task payloads into a read-only surface-specific public view."""
    if not isinstance(surface, str) or surface not in _PUBLIC_SURFACE_PROFILES:
        raise ValueError(f'Unknown public task surface: {surface}')
    profile = _PUBLIC_SURFACE_PROFILES[surface]
    omit_keys = profile['omit_keys']
    scrub_close_receipt = profile['scrub_close_receipt']
    scrub_runner_loss_actor = profile['scrub_runner_loss_actor']
    host_binding = profile['host_binding']
    recursive_runtime_links = profile['recursive_runtime_links']
    close_receipt_projector = None
    if scrub_close_receipt:
        try:
            from .recovery import public_close_receipt as close_receipt_projector
        except ImportError:
            from recovery import public_close_receipt as close_receipt_projector

    def project(node):
        if isinstance(node, list):
            return [project(item) for item in node]
        if not isinstance(node, dict):
            return node
        projected = {}
        for key, item in node.items():
            if key in omit_keys:
                continue
            if scrub_close_receipt and key == 'close_receipt':
                projected[key] = close_receipt_projector(item)
            elif scrub_runner_loss_actor and key == 'runner_loss' and isinstance(item, dict):
                projected[key] = {k: v for k, v in item.items() if k != 'actor'}
            else:
                projected[key] = project(item)
        if host_binding is not None and 'id' in node:
            projected['host_binding'] = host_binding
        if recursive_runtime_links and 'id' in node and 'session' in node and 'turn' in node:
            projected['runtime_links'] = build_runtime_links(node)
        if host_binding is not None and 'controller' in node:
            projected['controller'] = {'host_binding': host_binding}
        return projected

    return project(value)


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


# Actions that never take a write hold. Every CLI and bridge entry point resolves
# read-only mode from this one set so a new read action cannot be missed in one host.
READ_ONLY_ACTIONS = frozenset({'list', 'status', 'events', 'recovery_status'})

# States in which a task still occupies its write hold. Waiting loops keep polling
# and uncertain dispatch receipts are fenced; both must agree on this set.
ACTIVE_STATES = frozenset({'queued', 'running', 'cancelling'})

# Permission commands that have not reached the host yet. Cancellation and release
# rewrite exactly these to not_sent/unknown; a delivered command is never rewritten.
UNDELIVERED_PERMISSION_STATES = frozenset({'pending', 'decided', 'send_started'})

# States in which a turn is settled without an unknown outcome: the task may be
# continued, handed to another controller, or reported as a clean exit.
SETTLED_STATES = frozenset({'completed', 'waiting_reply', 'cancelled'})


class Store:
    read_only = False

    def __init__(self, path, *, read_only=False):
        self.path = Path(path)
        self.read_only = bool(read_only)
        if self.read_only:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, owner TEXT, data TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS events (task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))')
        os.chmod(self.path, 0o600)

    @contextmanager
    def ro_connect(self):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro',
                                     uri=True, timeout=15)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            yield db

    @contextmanager
    def connect(self):
        if self.read_only:
            with self.ro_connect() as db:
                yield db
            return
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, origin, device, agent, cwd, prompt, write, resource='', device_key=None, skills=None,
               *, initiating_surface=None, group=None, origin_context=None):
        group = normalize_group(group)
        surface = initiating_surface or 'unknown'
        context = (origin_context if isinstance(origin_context, dict) else
                   build_origin_context(surface=surface, platform=origin.platform, source=origin.platform))
        task_id = uuid.uuid4().hex[:16]
        data = dict(id=task_id, session='call-'+task_id, origin=dataclasses.asdict(origin),
                    device=device, device_key=device_key or device, agent=agent, cwd=cwd, prompt=prompt, write=write,
                    resource=resource, state='queued', turn=1, process_id='', question_id='', questions=[], answers={},
                    controller=dataclasses.asdict(origin), control_epoch=1, initiating_surface=surface,
                    group=group, origin_context=context)
        if surface == 'standalone':
            # Persist the pre-launch facts in the first commit, not in a later
            # preparation transaction that an interrupted caller may never reach.
            data.update(needs_session=True, acpx_created=False, session_creation_attempted=False)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._check_writers(db, data)
            if skills is not None:
                try:
                    from .skills import snapshot
                except ImportError:
                    from skills import snapshot
                data['skills'] = snapshot(skills, self.path, task_id)
            db.execute('INSERT INTO tasks VALUES (?,?,?)', (task_id, origin.key(), json.dumps(data)))
        return data

    @staticmethod
    def _check_writers(db, task):
        if not task['write']:
            return
        def norm(value):
            return posixpath.normpath(value.replace(chr(92), '/')).rstrip('/').casefold()
        for row in db.execute('SELECT data FROM tasks WHERE id != ?', (task['id'],)):
            other = json.loads(row['data'])
            active_cancel_resume = (
                other['state'] == 'cancelled'
                and (other.get('intervention', {}).get('status') == 'pending'
                     or bool(other.get('native_resume_session_id'))
                     or (other.get('agy_swarm') == 'native'
                         and bool(other.get('native_session_id'))
                         and not other.get('native_cleanup', {}).get('session_unloaded'))
                     or (other.get('backend') == 'oar'
                         and bool(other.get('oar_turn_started'))
                         and not other.get('oar_cleanup', {}).get('process_exited')))
            )
            if (not other['write'] or other.get('resource_state') in {'released', 'superseded'}
                    or (other['state'] not in {'queued','running','waiting_reply','cancelling','closing','unknown'}
                        and not active_cancel_resume)):
                continue
            shared = task['resource'] and task['resource'] == other['resource']
            left, right = norm(task['cwd']), norm(other['cwd'])
            overlaps = task.get('device_key',task['device']) == other.get('device_key',other['device']) and (left == right or left.startswith(right+'/') or right.startswith(left+'/'))
            if shared or overlaps:
                raise ValueError('Workspace is already owned by task '+other['id'])

    def _has_conflicting_writer(self, db, task):
        if not task.get('write'):
            return False
        probe = dict(task, state='unknown')
        probe.pop('resource_state', None)
        try:
            self._check_writers(db, probe)
            return False
        except ValueError:
            return True

    @staticmethod
    def _target_commands(task, status):
        # JSON reloads separate intervention from commands; update both explicitly.
        for command_id, entry in task.get('commands', {}).items():
            if (entry.get('target_turn') == task['turn']
                    and entry.get('status') in {'queued', 'target_started'}):
                entry['status'] = status
                if task.get('intervention', {}).get('command_id') == command_id:
                    task['intervention']['status'] = status

    @staticmethod
    def _save(db, task):
        raw_current = db.execute('SELECT data FROM tasks WHERE id=?', (task['id'],)).fetchone()[0]
        current = json.loads(raw_current)
        if current['state'] == 'closed' or current.get('release_epoch'):
            raise ValueError('Task is permanently fenced')
        cur_turn = current.get('turn')
        turn_fenced = (
            (type(current.get('turn_fenced')) is int and type(cur_turn) is int and current['turn_fenced'] >= cur_turn)
            or TurnFence.has_fence_row(db, task['id'], cur_turn)
        )
        if turn_fenced:
            raw_new = json.dumps(task)
            if raw_new == raw_current or task == current:
                return
            pre_fence_diag = (
                current.get('state') == 'unknown'
                and task.get('state') == 'unknown'
                and not current.get('release_epoch')
                and not task.get('release_epoch')
                and isinstance(task.get('close_diagnostic'), dict)
                and {k: v for k, v in task.items() if k != 'close_diagnostic'}
                == {k: v for k, v in current.items() if k != 'close_diagnostic'}
            )
            if not pre_fence_diag:
                raise ValueError('Task turn is fenced')
        if (('backend' in current or current.get('launch_id') or current['state'] != 'queued')
                and task.get('backend') != current.get('backend')):
            raise ValueError('Task backend is immutable once bound')
        if current['turn'] != task['turn']:
            task.pop('close_diagnostic',None)
            task.pop('runner_identity',None)
        if task.get('backend') == 'oar' and current['turn'] != task['turn']:
            task['oar_previous_cleanup_verified'] = bool(current.get('oar_cleanup', {}).get('process_exited') is True)
            task['oar_turn_started'] = False
            for key in ('oar_cleanup', 'native_input', 'interaction_seq', 'native_interaction_next',
                        'oar_outside_turn_activity', 'oar_steer_audit'):
                task.pop(key, None)
        if task.get('agy_swarm') == 'native' and current['turn'] != task['turn']:
            if current.get('native_cleanup', {}).get('session_unloaded') is True:
                task['native_predecessor_session_id'] = current.get('native_session_id')
                task.pop('native_session_id', None)
                task.pop('native_resume_session_id', None)
                task.pop('native_capabilities', None)
                task['needs_session'] = True
            for key in ('native_result', 'native_cleanup', 'native_cancel', 'native_snapshot',
                        'native_workers', 'native_roster', 'native_prompt_submitted', 'native_phase', 'native_observation',
                        'native_input', 'interaction_seq', 'native_interaction_next', 'native_cancel_id',
                        'native_unload_observation', 'native_owner_exit', 'native_cancel_cleanup', 'native_permission'):
                task.pop(key, None)
        db.execute('UPDATE tasks SET data=? WHERE id=?', (json.dumps(task), task['id']))

    def update(self, task_id, **changes):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()[0])
            task.update(changes)
            self._save(db, task)
        return task

    def claim_launch(self, task_id, turn, epoch=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()[0])
            if (task['turn'] != turn or task['state'] != 'queued'
                    or (epoch is not None and task.get('control_epoch', 1) != epoch)
                    or task.get('launch_turn') == turn):
                raise ValueError('Turn already launched or not queued')
            task.update(launch_turn=turn, launch_id=uuid.uuid4().hex)
            self._save(db, task)
        return task

    def finish_launch(self, task_id, turn, launch_id, process_id=None):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()[0])
            if (task['state'] != 'closed' and not task.get('release_epoch')
                    and not (type(task.get('turn_fenced')) is int and turn <= task['turn_fenced'])
                    and not TurnFence.has_fence_row(db, task_id, turn)
                    and task['turn'] == turn and task.get('launch_id') == launch_id):
                if process_id is not None:
                    task['process_id'] = process_id
                elif task['state'] in ACTIVE_STATES:
                    # A missing dispatch receipt is uncertain, never permission to replay.
                    self._target_commands(task, 'target_unknown')
                    task['state'] = 'unknown'
                self._save(db, task)
        return task

    def event(self, task_id, token, kind, text='', **metadata):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()
            task = json.loads(row[0])
            event_turn = metadata.get('turn', task['turn'])
            if task['state'] == 'closed' or task.get('release_epoch'):
                return False
            if type(task.get('turn_fenced')) is int and type(event_turn) is int and event_turn <= task['turn_fenced']:
                return False
            if type(event_turn) is int and TurnFence.has_fence_row(db, task_id, event_turn):
                return False
            if event_turn != task['turn']:
                return False
            if metadata.get('quiet_notice') and task['state'] != 'running':
                return False
            if db.execute('SELECT 1 FROM events WHERE task=? AND token=?', (task_id, token)).fetchone():
                return False
            if kind == 'question':
                complete = getattr(text, 'identity_complete', True)
                if not complete:
                    metadata['question_note'] = 'Question exceeded line buffer; complete identity unavailable; answer each token separately.'
                label = re.match(r'^(Q[1-9][0-9]*) \S', text) if complete else None
                if label:
                    # Logical identity is explicit and turn-scoped, never inferred from wording.
                    fingerprint = hashlib.sha256(text.encode('utf-8')).hexdigest()
                    metadata.update(turn=task['turn'], question_label=label[1],
                                    question_sha256=fingerprint, question_length=len(text))
                    prior = [json.loads(row[0]) for row in db.execute(
                        "SELECT data FROM events WHERE task=? AND json_extract(data,'$.turn')=? "
                        "AND json_extract(data,'$.question_label')=? AND json_extract(data,'$.kind')='question'",
                        (task_id, task['turn'], label[1]))
                        if json.loads(row[0]).get('interaction_seq', 0) == metadata.get('interaction_seq', 0)]
                    if any(event.get('question_sha256') == fingerprint and
                           event.get('question_length') == len(text) for event in prior):
                        return False
                    if prior:
                        metadata['question_note'] = 'Question label reused with different or unverified body; answer each token separately.'
            # Dedupe happens before mutating task state.
            event = dict(token=token, kind=kind, text=text[:8000], **metadata)
            inserted = db.execute('INSERT OR IGNORE INTO events VALUES (?,?,?)', (task_id, token, json.dumps(event)))
            if not inserted.rowcount:
                return False
            if kind == 'skill':
                parts = text.split(None, 2)
                ids = {s['id'] for s in task.get('skills', [])}
                if (len(parts) >= 2 and parts[0] in ids and
                        parts[1] in {'read', 'adopted', 'not_adopted', 'not_applicable', 'unavailable'}):
                    task.setdefault('skill_reports', {}).setdefault(str(task['turn']), {})[parts[0]] = dict(
                        status=parts[1], reason=parts[2][:4000] if len(parts) == 3 else '', token=token)
                    self._save(db, task)
            if kind == 'question':
                task['question_id'] = token
                task.setdefault('questions', []).append(token)
                if task['state'] == 'queued':
                    task['state'] = 'waiting_reply'
                self._save(db, task)
        return inserted.lastrowid

    @staticmethod
    def _native_binding(task):
        return dict(turn=task['turn'], launch_id=task.get('launch_id'), epoch=task.get('control_epoch', 1))

    @staticmethod
    def _validate_question_binding(question_id, question_ids, *, allow_empty_scalar=False):
        if question_id is not None and question_ids is not None:
            raise ValueError('question_id and question_ids are mutually exclusive')
        if question_id is not None:
            if not isinstance(question_id, str):
                raise ValueError('question_id must be a string')
            if not allow_empty_scalar and question_id == '':
                raise ValueError('question_id must be nonempty')
            return [question_id] if question_id != '' else []
        if question_ids is not None:
            if not isinstance(question_ids, list) or not question_ids:
                raise ValueError('question_ids must be a nonempty list of strings')
            for qid in question_ids:
                if not isinstance(qid, str) or qid == '':
                    raise ValueError('question_ids elements must be nonempty strings')
            if len(set(question_ids)) != len(question_ids):
                raise ValueError('question_ids must not contain duplicates')
            return list(question_ids)
        return []

    @staticmethod
    def _load_question_events(db, task, bound_ids):
        pending = task.get('questions', [])
        metas = []
        for qid in bound_ids:
            if qid not in pending:
                raise ValueError('Requires an unanswered question_id matching exact raw bytes')
            row = db.execute('SELECT data FROM events WHERE task=? AND token=?', (task['id'], qid)).fetchone()
            event = json.loads(row[0]) if row else {}
            if event.get('kind') != 'question' or event.get('turn', task['turn']) != task['turn']:
                raise ValueError('Original question event unavailable; do not guess answer binding')
            metas.append(dict(
                id=qid,
                label=event.get('question_label'),
                interaction_seq=event.get('interaction_seq', 0),
                text=event['text'],
                sha256=event.get('question_sha256'),
                length=event.get('question_length'),
            ))
        return metas

    @staticmethod
    def _command_bound_question_ids(entry):
        if entry.get('question_ids') is not None:
            return set(entry['question_ids'])
        if entry.get('question_id') is not None:
            return {entry['question_id']}
        return set()

    def dialogue(self, task_id, origin, prompt='', *, expected_turn, command_id, question_id=None,
                 question_ids=None, blocker_interaction_seq=None, target_command_id=None, withdraw=False):
        if type(expected_turn) is not int or expected_turn < 1 or not isinstance(command_id, str) or not command_id.strip():
            raise ValueError('dialogue requires expected_turn and stable command_id')
        if type(withdraw) is not bool:
            raise ValueError('withdraw must be boolean')
        if blocker_interaction_seq is not None and (type(blocker_interaction_seq) is not int or blocker_interaction_seq < 0):
            raise ValueError('blocker_interaction_seq must be a non-negative integer')
        if target_command_id is not None:
            if not isinstance(target_command_id, str) or not target_command_id.strip():
                raise ValueError('target_command_id must be nonempty')
            if target_command_id == command_id:
                raise ValueError('command_id must differ from target_command_id')
        if withdraw:
            if not target_command_id:
                raise ValueError('withdraw requires target_command_id')
            if (isinstance(prompt, str) and prompt.strip()) or (not isinstance(prompt, str) and prompt is not None):
                raise ValueError('withdraw does not accept prompt')
            if question_id is not None or question_ids is not None or blocker_interaction_seq is not None:
                raise ValueError('withdraw does not accept question_id, question_ids, or blocker_interaction_seq')
            bound_ids = []
        else:
            if not isinstance(prompt, str) or not prompt.strip():
                raise ValueError('dialogue requires nonempty prompt')
            if blocker_interaction_seq is not None and (question_id is not None or question_ids is not None):
                raise ValueError('blocker_interaction_seq is mutually exclusive with question_id and question_ids')
            bound_ids = self._validate_question_binding(question_id, question_ids, allow_empty_scalar=False)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._owned(db, task_id, origin)
            # Dialogue never admits a new controller, including ended-owner transfer.
            controller = Origin(**task.get('controller', task['origin'])).key()
            same = getattr(self, '_same_principal', self._allows)
            if not same(controller, origin):
                raise PermissionError('Dialogue belongs to the current controller')
            if withdraw:
                intent = dict(withdraw=True, target_command_id=target_command_id, expected_turn=expected_turn)
            else:
                intent = dict(prompt=prompt, expected_turn=expected_turn, question_id=question_id)
                if question_ids is not None:
                    intent['question_ids'] = sorted(question_ids)
                if blocker_interaction_seq is not None:
                    intent['blocker_interaction_seq'] = blocker_interaction_seq
                if target_command_id is not None:
                    intent['target_command_id'] = target_command_id
            expected_kind = 'dialogue_withdraw' if withdraw else 'dialogue'
            commands = task.setdefault('commands', {})
            old = commands.get(command_id)
            if old is not None:
                if old.get('kind') != expected_kind or old.get('intent') != intent:
                    raise ValueError('command_id already used with different parameters')
                return task
            self._check_intent(task, expected_turn)
            cap = task.get('native_input', {})
            binding = self._native_binding(task)
            if (task.get('release_epoch') or task['state'] != 'running'):
                raise ValueError('Native dialogue unavailable or fenced; retain HOLD')
            if (task['agent'] != 'agy' or (task.get('agy_swarm') != 'native' and task.get('backend') != 'oar')
                    or not task.get('runner_pid') or not binding['launch_id']
                    or not cap.get('accepting') or any(cap.get(k) != v for k,v in binding.items())):
                raise ValueError('Native dialogue unsupported: no live bound owner input capability')
            target = None
            if target_command_id is not None:
                target = commands.get(target_command_id)
                if not target or target.get('kind') != 'dialogue':
                    raise ValueError('Target dialogue command_id not found')
                if any(target.get(k) != v for k, v in binding.items()):
                    raise ValueError('Target dialogue is from a different turn or binding')
                if target.get('status') != 'accepted':
                    raise ValueError('Target dialogue is no longer accepted and cannot be modified')
            if withdraw:
                target['status'] = 'withdrawn'
                commands[command_id] = dict(kind='dialogue_withdraw', command_id=command_id, intent=intent,
                    target_command_id=target_command_id, status='returned', **binding)
                self._save(db, task)
                return task
            bound_metas = self._load_question_events(db, task, bound_ids) if bound_ids else []
            if bound_ids:
                bound_set = set(bound_ids)
                if any(c.get('kind') == 'dialogue' and c.get('command_id') != target_command_id
                       and (self._command_bound_question_ids(c) & bound_set)
                       and c.get('status') in {'accepted', 'claimed', 'send_started', 'returned'}
                       for c in commands.values()):
                    raise ValueError('Question already has an admitted answer')
            if blocker_interaction_seq is not None:
                blockers = task.get('native_observation', {}).get('question_blockers') or []
                if not any(isinstance(b, dict) and b.get('interaction_seq') == blocker_interaction_seq
                           and b.get('reason') == 'incomplete_question' for b in blockers):
                    raise ValueError('Requires an active incomplete_question blocker matching blocker_interaction_seq')
                if any(c.get('kind') == 'dialogue' and c.get('command_id') != target_command_id
                       and type(c.get('blocker_interaction_seq')) is int
                       and c.get('blocker_interaction_seq') == blocker_interaction_seq
                       and all(c.get(k) == v for k, v in binding.items())
                       and c.get('status') in {'accepted', 'claimed', 'send_started', 'returned'}
                       for c in commands.values()):
                    raise ValueError('Blocker already has an admitted supersede dialogue')
            if target is not None:
                target['status'] = 'superseded'
            seq = task.get('native_interaction_next', task.get('interaction_seq', 0))+1
            task['native_interaction_next'] = seq
            if question_ids is not None:
                record = dict(kind='dialogue', command_id=command_id, intent=intent,
                    prompt=prompt, question_id=None, question=None,
                    question_ids=list(question_ids), questions=bound_metas,
                    status='accepted', interaction_seq=seq, **binding)
            else:
                question = bound_metas[0] if bound_metas else None
                record = dict(kind='dialogue', command_id=command_id, intent=intent,
                    prompt=prompt, question_id=question_id, question=question,
                    status='accepted', interaction_seq=seq, **binding)
            if blocker_interaction_seq is not None:
                record['blocker_interaction_seq'] = blocker_interaction_seq
            commands[command_id] = record
            self._save(db, task)
        return task

    def permission(self, task_id, origin, *, expected_turn, command_id, permission_id, script_sha256, decision):
        if not isinstance(command_id, str) or not command_id.strip() or decision not in {'allow_once', 'reject_once'}:
            raise ValueError('Permission requires stable command_id and single-use decision')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._owned(db, task_id, origin)
            same = getattr(self, '_same_principal', self._allows)
            if not same(Origin(**task.get('controller',task['origin'])).key(), origin):
                raise PermissionError('Permission belongs to current controller')
            self._check_intent(task, expected_turn)
            if type(expected_turn) is not int:
                raise ValueError('Permission requires expected_turn')
            intent = dict(permission_id=permission_id, script_sha256=script_sha256, decision=decision, expected_turn=expected_turn)
            old = task.get('commands', {}).get(command_id)
            if old:
                if old.get('kind')!='permission' or old.get('intent')!=intent:
                    raise ValueError('Permission command conflict')
                return task
            entry = task.get('native_permission', {})
            if (task['state']!='running' or not task.get('native_input',{}).get('accepting')
                    or task.get('native_input',{}).get('settling') or entry.get('status')!='pending' or entry.get('id')!=permission_id
                    or entry.get('script_sha256')!=script_sha256
                    or any(entry.get(k)!=v for k,v in self._native_binding(task).items())):
                raise ValueError('Permission identity stale or unavailable')
            entry.update(status='decided', decision=decision, command_id=command_id)
            task.setdefault('commands', {})[command_id] = dict(kind='permission', intent=intent, status='decided')
            self._save(db, task)
        return task

    def native_permission_open(self, task_id, turn, launch_id, epoch, entry):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            if (task['state']!='running' or not task.get('native_input',{}).get('accepting')
                    or task.get('native_input',{}).get('settling')
                    or task.get('native_permission', {}).get('status') in UNDELIVERED_PERMISSION_STATES):
                raise ValueError('Native permission admission unavailable')
            task['native_permission'] = dict(entry, status='pending', **self._native_binding(task))
            self._save(db, task)

    def native_permission_state(self, task_id, turn, launch_id, epoch, permission_id, status):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            entry = task.get('native_permission', {})
            if status=='send_started' and (task['state']!='running' or not task.get('native_input',{}).get('accepting')
                    or task.get('native_input',{}).get('settling')):
                raise ValueError('Cancelled permission cannot authorize a send')
            expected = {'send_started':'decided', 'returned':'send_started'}
            if entry.get('id')!=permission_id or entry.get('status')!=expected.get(status):
                raise ValueError('Native permission send stale')
            entry['status'] = status
            if entry.get('command_id'):
                task['commands'][entry['command_id']]['status'] = status
            self._save(db, task)

    def _native_owned(self, db, task_id, turn, launch_id, epoch):
        task = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()[0])
        if (self._native_binding(task) != dict(turn=turn, launch_id=launch_id, epoch=epoch)
                or task.get('release_epoch')
                or (type(task.get('turn_fenced')) is int and turn <= task['turn_fenced'])
                or TurnFence.has_fence_row(db, task_id, turn)
                or task['state'] not in {'running', 'cancelling'}):
            raise ValueError('Native owner identity is stale or fenced')
        return task

    def native_prompt_begin(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=self._native_owned(db,task_id,turn,launch_id,epoch)
            if task['state']!='running': return False
            task.update(native_phase='foreground',native_prompt_submitted=True)
            self._save(db,task)
            return True

    def native_cleanup_owner(self, task_id, turn, launch_id, epoch):
        token = uuid.uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            db.execute('CREATE TABLE IF NOT EXISTS native_cleanup_receipts (task TEXT, turn INTEGER, launch TEXT, epoch INTEGER, token_hash TEXT, receipt TEXT, PRIMARY KEY(task,turn,launch,epoch))')
            db.execute('INSERT INTO native_cleanup_receipts VALUES (?,?,?,?,?,?)',
                (task_id, turn, launch_id, epoch, hashlib.sha256(token.encode()).hexdigest(), '{}'))
        return token

    def native_cancel_seal(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            if task['state'] != 'cancelling':
                raise ValueError('Native cancellation not requested')
            task.setdefault('native_input', {})['accepting'] = False
            task.setdefault('native_cancel_id', uuid.uuid4().hex)
            for entry in task.get('commands', {}).values():
                if entry.get('kind')=='dialogue' and entry.get('status')=='accepted':
                    entry['status']='not_sent'
            self._save(db, task)
        return task

    def native_cleanup_commit(self, task_id, turn, launch_id, epoch, token, receipt):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            row = db.execute('SELECT token_hash,receipt FROM native_cleanup_receipts WHERE task=? AND turn=? AND launch=? AND epoch=?',
                (task_id,turn,launch_id,epoch)).fetchone()
            if (not row or row['token_hash'] != hashlib.sha256(token.encode()).hexdigest() or row['receipt'] != '{}'
                    or any(receipt.get(k)!=v for k,v in dict(task=task_id,turn=turn,launch_id=launch_id,epoch=epoch,
                        session_id=task.get('native_session_id')).items()) or receipt.get('session_unloaded') is not True):
                raise ValueError('Native cleanup owner evidence mismatch')
            if receipt.get('kind')=='verified-cancellation' and (task['state']!='cancelling'
                    or task.get('native_cancel_id')!=receipt.get('cancel_id')):
                raise ValueError('Native cleanup cancel intent mismatch')
            task['native_cleanup'] = receipt
            if receipt.get('kind')=='native-mode-settled' and receipt.get('mode')=='dynamic':
                task['native_phase'] = 'settled' if receipt.get('outcome')=='completed' else 'unknown'
            db.execute('UPDATE native_cleanup_receipts SET receipt=? WHERE task=? AND turn=? AND launch=? AND epoch=?',
                (json.dumps(receipt),task_id,turn,launch_id,epoch))
            self._save(db, task)
            if receipt.get('kind')=='verified-cancellation':
                task.setdefault('native_input',{})['accepting']=False
                if task.get('native_observation'): task['native_observation']['input_available']=False
                task['native_phase']='cancelled'
            if receipt.get('kind')=='verified-cancellation':
                self._finish_turn(db,task,'cancelled',0,'cancelled',
                    'Cancellation cleanup verified; business result not claimed')

    def native_owner_diagnostics(self, task_id, turn, launch_id, epoch, **diagnostic):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=json.loads(db.execute('SELECT data FROM tasks WHERE id=?',(task_id,)).fetchone()[0])
            if (self._native_binding(task)!=dict(turn=turn,launch_id=launch_id,epoch=epoch)
                    or task['state']=='closed' or task.get('release_epoch')
                    or (type(task.get('turn_fenced')) is int and turn <= task['turn_fenced'])
                    or TurnFence.has_fence_row(db, task_id, turn)): return False
            task.update(diagnostic)
            self._save(db,task)
            return True

    def native_begin_unload(self, task_id, turn, launch_id, epoch, observation, *, fence_pending_intervention=False):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = json.loads(db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()[0])
            if (self._native_binding(task) != dict(turn=turn, launch_id=launch_id, epoch=epoch)
                    or task['state'] == 'closed' or task.get('release_epoch')
                    or (type(task.get('turn_fenced')) is int and turn <= task['turn_fenced'])
                    or TurnFence.has_fence_row(db, task_id, turn)):
                return 'stale'
            if fence_pending_intervention and task.get('intervention', {}).get('status') == 'pending':
                return 'pending_intervention'
            task['native_unload_observation'] = observation
            self._save(db, task)
            return 'ok'

    def native_cancel_notice(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_cleanup_receipts'").fetchone(): return None
            row=db.execute('SELECT receipt FROM native_cleanup_receipts WHERE task=? AND turn=? AND launch=? AND epoch=?',
                (task_id,turn,launch_id,epoch)).fetchone()
            if not row or json.loads(row[0]).get('kind')!='verified-cancellation': return None
            event_row=db.execute('SELECT rowid,data FROM events WHERE task=? AND token=?',
                (task_id,str(turn)+':settled')).fetchone()
            if not event_row: return None
            event=json.loads(event_row['data'])
            if event.get('kind')!='cancelled': return None
            db.execute('CREATE TABLE IF NOT EXISTS native_cancel_notices (task TEXT, turn INTEGER, launch TEXT, epoch INTEGER, PRIMARY KEY(task,turn,launch,epoch))')
            claimed=db.execute('INSERT OR IGNORE INTO native_cancel_notices VALUES (?,?,?,?)',(task_id,turn,launch_id,epoch))
            if not claimed.rowcount: return None
            return dict(seq=event_row['rowid'],**event)

    @staticmethod
    def native_cleanup_verified(db, task):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_cleanup_receipts'").fetchone():
            return None
        row = db.execute('SELECT receipt FROM native_cleanup_receipts WHERE task=? AND turn=? AND launch=? AND epoch=?',
            (task['id'],task['turn'],task.get('launch_id'),task.get('control_epoch',1))).fetchone()
        receipt = json.loads(row[0]) if row else {}
        if (not receipt or receipt != task.get('native_cleanup') or receipt.get('session_id')!=task.get('native_session_id')
                or receipt.get('session_unloaded') is not True):
            return None
        return receipt

    def oar_cleanup_owner(self, task_id, turn, launch_id, epoch):
        token = uuid.uuid4().hex
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._native_owned(db, task_id, turn, launch_id, epoch)
            db.execute('CREATE TABLE IF NOT EXISTS oar_cleanup_receipts (task TEXT, turn INTEGER, launch TEXT, epoch INTEGER, token_hash TEXT, receipt TEXT, PRIMARY KEY(task,turn,launch,epoch))')
            db.execute('INSERT INTO oar_cleanup_receipts VALUES (?,?,?,?,?,?)',
                       (task_id, turn, launch_id, epoch, hashlib.sha256(token.encode()).hexdigest(), '{}'))
        return token

    def oar_cleanup_commit(self, task_id, turn, launch_id, epoch, token, receipt):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            row = db.execute('SELECT token_hash,receipt FROM oar_cleanup_receipts WHERE task=? AND turn=? AND launch=? AND epoch=?',
                             (task_id, turn, launch_id, epoch)).fetchone()
            expected_sid = (task.get('oar_session') or {}).get('session_id')
            if (not row or row['token_hash'] != hashlib.sha256(token.encode()).hexdigest() or row['receipt'] != '{}'
                    or not expected_sid
                    or any(receipt.get(k) != v for k, v in dict(task=task_id, turn=turn, launch_id=launch_id, epoch=epoch,
                                                                 session_id=expected_sid).items())
                    or receipt.get('process_exited') is not True
                    or receipt.get('session_closed') is not True
                    or receipt.get('arbitraryDetachedDescendantsProven') is not False):
                raise ValueError('OAR cleanup owner evidence mismatch')
            task['oar_cleanup'] = receipt
            db.execute('UPDATE oar_cleanup_receipts SET receipt=? WHERE task=? AND turn=? AND launch=? AND epoch=?',
                       (json.dumps(receipt), task_id, turn, launch_id, epoch))
            self._save(db, task)

    @staticmethod
    def oar_cleanup_verified(db, task):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='oar_cleanup_receipts'").fetchone():
            return None
        row = db.execute('SELECT receipt FROM oar_cleanup_receipts WHERE task=? AND turn=? AND launch=? AND epoch=?',
                         (task['id'], task['turn'], task.get('launch_id'), task.get('control_epoch', 1))).fetchone()
        receipt = json.loads(row[0]) if row else {}
        expected_sid = (task.get('oar_session') or {}).get('session_id')
        if (not receipt or receipt != task.get('oar_cleanup') or not expected_sid
                or receipt.get('session_id') != expected_sid
                or receipt.get('turn') != task.get('turn')
                or receipt.get('launch_id') != task.get('launch_id')
                or receipt.get('epoch') != task.get('control_epoch', 1)
                or receipt.get('process_exited') is not True
                or receipt.get('session_closed') is not True
                or receipt.get('arbitraryDetachedDescendantsProven') is not False):
            return None
        return receipt

    def native_input_open(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            if task['state']=='cancelling':
                return
            if task.get('native_input'):
                raise ValueError('Native input owner already registered; do not replay')
            task.update(native_input=dict(accepting=True, **self._native_binding(task)), interaction_seq=0, native_interaction_next=0)
            self._save(db, task)

    def native_dialogue_claim(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            if task['state'] != 'running' or not task.get('native_input', {}).get('accepting'):
                return None
            commands = [c for c in task.get('commands', {}).values() if c.get('kind') == 'dialogue'
                        and all(c.get(k) == v for k,v in self._native_binding(task).items())]
            if any(c['status'] in {'claimed', 'send_started', 'unknown'} for c in commands):
                return None
            entry = next((c for c in commands if c['status'] == 'accepted'), None)
            if entry is None:
                return None
            entry['status'] = 'claimed'
            task['interaction_seq'] = entry['interaction_seq']
            task.pop('native_result', None)
            self._save(db, task)
            return dict(entry)

    def native_dialogue_state(self, task_id, turn, launch_id, epoch, command_id, status):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            entry = task['commands'][command_id]
            expected = {'send_started':'claimed', 'returned':'send_started', 'cancelled':'send_started'}
            if (status not in expected or entry['status'] != expected[status]
                    or (status == 'send_started' and task['state'] != 'running')
                    or any(entry.get(k) != v for k,v in self._native_binding(task).items())):
                raise ValueError('Native dialogue transition is stale')
            entry['status'] = status
            if status == 'returned':
                bound = entry.get('question_ids')
                if bound is None:
                    bound = [entry['question_id']] if entry.get('question_id') is not None else []
                pending = task.get('questions', [])
                changed = False
                for qid in bound:
                    if qid in pending:
                        task.setdefault('answers', {})[qid] = entry['prompt']
                        pending.remove(qid)
                        changed = True
                if changed:
                    task['question_id'] = pending[0] if pending else ''
            self._save(db, task)

    def native_input_seal(self, task_id, turn, launch_id, epoch, interaction_seq):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            if (task['state'] != 'running' or task.get('interaction_seq', 0) != interaction_seq
                    or task.get('native_permission',{}).get('status') in {'pending','decided','send_started','unknown'}
                    or task.get('questions') or any(c.get('kind') == 'dialogue'
                        and c.get('turn') == turn and c['status'] in {'accepted','claimed','send_started','unknown'}
                        for c in task.get('commands', {}).values())):
                return False
            task['native_input']['accepting'] = False
            task['native_input']['settling'] = True
            self._save(db, task)
            return True

    def native_input_end(self, task_id, turn, launch_id, epoch):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._native_owned(db, task_id, turn, launch_id, epoch)
            task.setdefault('native_input', {})['accepting'] = False
            if task.get('native_observation'):
                task['native_observation']['input_available'] = False
            permission = task.get('native_permission', {})
            if permission.get('status') in UNDELIVERED_PERMISSION_STATES:
                permission['status'] = 'unknown' if permission['status']=='send_started' else 'not_sent'
                if permission.get('command_id'):
                    task['commands'][permission['command_id']]['status'] = permission['status']
            for entry in task.get('commands', {}).values():
                if entry.get('kind') == 'dialogue' and all(entry.get(k) == v for k,v in self._native_binding(task).items()):
                    if entry['status'] in {'claimed','send_started'}:
                        entry['status'] = 'unknown'
                    elif entry['status'] == 'accepted':
                        entry['status'] = 'not_sent'
            self._save(db, task)

    def reply(self, task_id, origin, question_id=None, prompt='', *, question_ids=None,
              clear_timeout=False, require_question=False, expected_turn=None, command_id=None):
        if type(clear_timeout) is not bool:
            raise ValueError('clear_timeout must be boolean')
        bound_ids = self._validate_question_binding(question_id, question_ids, allow_empty_scalar=True)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._owned(db, task_id, origin)
            replay = task.get('reply_commands', {}).get(command_id) if command_id else None
            intent = dict(prompt=prompt, question_id=question_id, expected_turn=expected_turn,
                          clear_timeout=clear_timeout)
            if question_ids is not None:
                intent['question_ids'] = sorted(question_ids)
            if replay is not None:
                if replay != intent:
                    raise ValueError('command_id already used with different parameters')
                return task
            self._check_intent(task, expected_turn)
            self._admit_controller(task, origin, expected_turn, command_id)
            if command_id:
                task.setdefault('reply_commands', {})[command_id] = intent
            if (task['state'] not in {'waiting_reply','completed'}
                    or task.get('intervention', {}).get('status') == 'pending'):
                raise ValueError('Previous turn is not settled or intervention is pending')
            questions = task.get('questions', [])
            if not questions and (task.get('control_epoch', 1) > 1 or task.get('continuation_version', 1) >= 2) and (expected_turn is None or not command_id):
                raise ValueError('Versioned continuation requires expected_turn and command_id')
            if require_question and (not bound_ids or not isinstance(prompt, str) or not prompt.strip()):
                raise ValueError('Reply requires an unanswered question_id in a settled turn')
            if questions and not bound_ids:
                raise ValueError('Reply must name the pending question_id')
            if not questions and bound_ids:
                raise ValueError('Reply must name a pending question_id')
            if bound_ids:
                self._load_question_events(db, task, bound_ids)
            if clear_timeout:
                task['clear_timeout_pending'] = True
            if questions:
                for qid in bound_ids:
                    task.setdefault('answers', {})[qid] = prompt
                    questions.remove(qid)
                if questions:
                    task['question_id'] = questions[0]
                    self._save(db, task)
                    return task
                answers = list(task['answers'].items())
                prompt = answers[0][1] if len(answers)==1 else '\n'.join(k+': '+v for k,v in answers)
            task.update(turn=task['turn']+1, prompt=prompt, state='queued', question_id='', process_id='')
            task.update(questions=[], answers={})
            if task.pop('clear_timeout_pending', False):
                task['timeout'] = None
            self._check_writers(db, task)
            self._save(db, task)
        return task

    def _allows(self, owner, origin):
        return owner == origin.key()

    def _same_principal(self, owner, origin):
        return self._allows(owner, origin)

    def _release_authorized(self, task, origin):
        if (origin.profile not in {'standalone', 'omp-extension'}
                and not self._same_principal(Origin(**task['origin']).key(), origin)):
            raise PermissionError('Task belongs to another Hermes session/topic')
        return task

    @staticmethod
    def _check_intent(task, expected_turn):
        if expected_turn is not None and (type(expected_turn) is not int or expected_turn != task['turn']):
            raise ValueError('Observed turn is stale')

    def _admit_controller(self, task, origin, expected_turn, command_id):
        if not self._allows(Origin(**task.get('controller', task['origin'])).key(), origin):
            raise PermissionError('Task belongs to another controller')

    def _owned(self,db,task_id,origin):
        row=db.execute('SELECT * FROM tasks WHERE id=?',(task_id,)).fetchone()
        if not row:
            raise PermissionError('Task belongs to another Hermes session/topic')
        task = json.loads(row['data'])
        if not self._allows(Origin(**task.get('controller', task['origin'])).key(), origin):
            raise PermissionError('Task belongs to another controller')
        return task

    @staticmethod
    def _prepare_legacy_hermes_session(db, task):
        fields = ('needs_session', 'acpx_created', 'session_creation_attempted')
        if any(key in task for key in fields) or task.get('acpx_record_id'):
            return
        # Only this runner-authored first-turn event proves creation was never
        # attempted. Missing fields, a cancelled state or no process ID do not.
        proven = False
        if task['turn'] == 1 and task['state'] == 'cancelled':
            for row in db.execute('SELECT data FROM events WHERE task=?', (task['id'],)):
                event = json.loads(row[0])
                if (event.get('turn') == 1 and event.get('kind') == 'cancelled'
                        and event.get('text') == 'Cancelled before provider launch'):
                    proven = True
                    break
        if not proven:
            raise ValueError('Legacy session creation is unverified; intervention refused. Use a new start after reconciling the old task.')
        task.update(needs_session=True, acpx_created=False, session_creation_attempted=False)

    def intervene(self, task_id, origin, prompt, command_id=None, *, legacy_hermes=False, clear_timeout=False,
                  expected_turn=None):
        if type(clear_timeout) is not bool:
            raise ValueError('clear_timeout must be boolean')
        if not prompt.strip():
            raise ValueError('Nonempty intervention required')
        command_id = command_id or str(uuid.uuid4())
        launch = False
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._owned(db, task_id, origin)
            commands = task.setdefault('commands', {})
            if command_id in commands:
                if (commands[command_id]['prompt'] != prompt or
                        commands[command_id].get('clear_timeout', False) != clear_timeout
                        or commands[command_id].get('expected_turn') != expected_turn):
                    raise ValueError('command_id already used with different parameters')
                if (self._same_principal(Origin(**task.get('controller', task['origin'])).key(), origin)
                        and not task.get('release_epoch')
                        and not (type(task.get('turn_fenced')) is int and task['turn'] <= task['turn_fenced'])
                        and not TurnFence.has_fence_row(db, task_id, task['turn'])
                        and task.get('intervention', {}).get('command_id') == command_id
                        and task['intervention'].get('status') == 'pending'
                        and commands[command_id].get('status') == 'pending'
                        and task['intervention'].get('source_turn') == task['turn']
                        and task['state'] in SETTLED_STATES):
                    self._resume_intervention(db, task, task['intervention'])
                    self._save(db, task)
                    return task, True
                return task, False
            if task.get('agy_swarm')=='native' and task['state']=='running' and task.get('native_input',{}).get('settling'):
                raise ValueError('Native owner is settling; inspect final outcome before intervention')
            if (task.get('agy_swarm') == 'native' and task['state'] in {'running', 'cancelling'}
                    and task.get('native_unload_observation', {}).get('attempted')):
                raise ValueError('Native owner is unloading session; inspect final outcome before intervention')
            self._check_intent(task, expected_turn)
            self._admit_controller(task, origin, expected_turn, command_id)
            if task.get('intervention', {}).get('status') == 'pending':
                raise ValueError('Another intervention is pending; wait or cancel it first')
            if task['state'] not in {'queued', 'running', 'cancelling', 'cancelled', 'completed', 'waiting_reply'}:
                raise ValueError('Task fate is not settled; intervention refused')
            if task['state'] == 'queued' and clear_timeout:
                # A queued turn may already have a native process with a captured deadline.
                raise ValueError('Cannot clear timeout while queued; wait for settlement or cancel before continuing')
            if legacy_hermes:
                self._prepare_legacy_hermes_session(db, task)
            if task['state'] == 'queued':
                self._target_commands(task, 'superseded')
            entry = dict(command_id=command_id, prompt=prompt, source_turn=task['turn'],
                         status='pending', clear_timeout=clear_timeout, expected_turn=expected_turn)
            commands[command_id] = entry
            task['intervention'] = entry
            if task['state'] == 'queued':
                task['prompt'] = prompt
                entry.update(status='queued', target_turn=task['turn'])
            elif task['state'] in {'running', 'cancelling'}:
                # The existing runner owns cancel transport and settlement confirmation.
                task['state'] = 'cancelling'
            else:
                self._resume_intervention(db, task, entry)
                launch = True
            self._save(db, task)
        return task, launch

    def _resume_intervention(self, db, task, entry):
        task.update(turn=task['turn']+1, state='queued', prompt=entry['prompt'],
                    process_id='', runner_pid=0, question_id='', questions=[], answers={})
        task.pop('clear_timeout_pending', None)
        if entry.get('clear_timeout', False):
            task['timeout'] = None
        entry.update(status='queued', target_turn=task['turn'])
        task['commands'][entry['command_id']] = entry
        self._check_writers(db, task)

    def advance_intervention(self, task_id, origin):
        launch = False
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task = self._owned(db, task_id, origin)
            entry = task.get('intervention', {})
            if (entry.get('status') == 'pending' and entry['source_turn'] == task['turn']
                    and not (type(task.get('turn_fenced')) is int and task['turn'] <= task['turn_fenced'])
                    and not TurnFence.has_fence_row(db, task_id, task['turn'])
                    and task['state'] in SETTLED_STATES):
                self._resume_intervention(db, task, entry)
                self._save(db, task)
                launch = True
        return task, launch

    def request_cancel(self,task_id,origin):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=self._owned(db,task_id,origin)
            if task.get('agy_swarm')=='native' and task['state']=='running' and task.get('native_input',{}).get('settling'):
                raise ValueError('Native owner is settling; inspect final outcome before cancellation')
            entry = task.get('intervention', {})
            if entry.get('status') in {'pending', 'queued'}:
                entry['status'] = 'withdrawn'
                task['commands'][entry['command_id']] = entry
            task.pop('clear_timeout_pending', None)
            if task['state'] in {'cancelled', 'queued'}:
                unloaded_native = bool(task.get('native_cleanup', {}).get('session_unloaded'))
                unsettled_native = (
                    bool(task.get('native_resume_session_id'))
                    or (task.get('agy_swarm') == 'native'
                        and bool(task.get('native_session_id'))
                        and not unloaded_native)
                )
                if unsettled_native:
                    self._target_commands(task, 'withdrawn')
                    task.update(state='unknown', prompt='')
                else:
                    task.pop('native_resume_session_id', None)
                    if task['state'] == 'queued':
                        task.update(state='cancelled', prompt='')
            elif task['state']=='running':task['state']='cancelling'
            if (task.get('agy_swarm')=='native' or task.get('backend')=='oar') and task['state']=='cancelling':
                task.setdefault('native_input', {})['accepting']=False
                if task.get('agy_swarm')=='native':
                    task.setdefault('native_cancel_id',uuid.uuid4().hex)
            self._save(db,task)
        return task

    def begin_close(self,task_id,origin):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=self._owned(db,task_id,origin)
            if task['state'] not in {'completed','waiting_reply','cancelled','unknown'}:
                raise ValueError('Task is not settled for closing')
            entry = task.get('intervention', {})
            if entry.get('status') == 'pending':
                entry['status'] = 'withdrawn'
                task['commands'][entry['command_id']] = entry
            task.pop('native_resume_session_id', None)
            task.pop('clear_timeout_pending', None)
            self._target_commands(task, 'target_unknown')
            if task['state'] in {'completed','cancelled'} and self._has_conflicting_writer(db,task):
                task['resource_state']='superseded'
            task['state']='closing'
            self._save(db,task)
        return task

    def finish_close(self,task_id,turn,success):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=json.loads(db.execute('SELECT data FROM tasks WHERE id=?',(task_id,)).fetchone()[0])
            if task['turn']!=turn or task['state']!='closing':return False
            task.update(state='closed' if success else 'unknown',prompt='')
            if success:
                task.pop('resource_state', None)
            self._save(db,task)
        return True

    def finish_turn(self,task_id,turn,state,rc,stop_reason,note=None,*,text=None,answer_tail=''):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            task=json.loads(db.execute('SELECT data FROM tasks WHERE id=?',(task_id,)).fetchone()[0])
            if (task.get('release_epoch') or task['turn']!=turn
                    or (type(task.get('turn_fenced')) is int and turn <= task['turn_fenced'])
                    or TurnFence.has_fence_row(db, task_id, turn)
                    or task['state'] not in {'running','cancelling'}):return False
            return self._finish_turn(db,task,state,rc,stop_reason,note,text=text,answer_tail=answer_tail)

    def _finish_turn(self,db,task,state,rc,stop_reason,note=None,*,text=None,answer_tail=''):
        task_id,turn=task['id'],task['turn']
        if state=='completed' and task['question_id']:state='waiting_reply'
        task.update(state=state,exit_code=rc,stop_reason=stop_reason,runner_pid=0,prompt='')
        status = ('target_completed' if state in {'completed', 'waiting_reply'}
                  and rc == 0 and stop_reason == 'end_turn' else
                  'target_cancelled' if state == 'cancelled' else 'target_unknown')
        self._target_commands(task, status)
        if task.get('skills'):
            reports = task.get('skill_reports', {}).get(str(turn), {})
            task['skill_report_missing'] = [s['id'] for s in task['skills']
                                            if s['mode'] == 'required' and s['id'] not in reports]
            task['skill_verification'] = 'unverified' if task['skill_report_missing'] else 'reported'
        task.pop('settlement_note',None)
        if note:task['settlement_note']=note
        cleanup = self.native_cleanup_verified(db, task)
        auto_release = (state == 'unknown' and cleanup and cleanup.get('kind') == 'fresh-no-prompt'
                and cleanup.get('fresh') is True and cleanup.get('baseline_empty') is True
                and cleanup.get('no_prompt') is True and not task.get('native_prompt_submitted')
                and task.get('native_owner_exit', {}).get('returncode') is not None)
        if auto_release:
            task['resource_state'] = 'released'
        event = dict(token=str(turn)+':settled', kind=state,
                     text=(text if text is not None else note or 'Prompt exited '+str(rc))[:8000],
                     turn=turn, question_ids=task.get('questions', []), answer_tail=answer_tail)
        try:
            from .recovery import recovery_card
        except ImportError:
            from recovery import recovery_card
        event['recovery'] = recovery_card(task, self.path)
        if task.get('intervention', {}).get('status') == 'pending':
            event['next_action'] = 'Retry intervene with the same command_id (Hermes/OMP/CLI) or call wait (CLI/OMP) to resume the authorized intervention'
        if state == 'unknown' and task['agent'] in {'agy','omp'}:
            event.update(attention_required=True, notification_scope='originating-session',
                         next_action=task['agent'].upper()+' outcome unknown. Do not replay automatically. '+event['recovery']['next_action'],
                         delivery='event-generated; host receipt and consumption unverified')
        inserted = db.execute('INSERT INTO events VALUES (?,?,?)',(task_id,event['token'],json.dumps(event)))
        event['seq'] = inserted.lastrowid
        event['recovery']['seq'] = inserted.lastrowid
        self._save(db,task)
        if auto_release:
            try:
                from .release import release_resources
            except ImportError:
                from release import release_resources
            release_resources(db, task, source='preprompt-failure', actor=task['controller'])
        return event

    def events(self, task_id, origin, after=0):
        self.get(task_id, origin)
        with self.ro_connect() as db:
            return [dict(seq=r['rowid'], **json.loads(r['data'])) for r in db.execute(
                'SELECT rowid,data FROM events WHERE task=? AND rowid>? ORDER BY rowid', (task_id, after))]

    def list(self, origin, group=None):
        target = normalize_group(group)
        if self.read_only and not self.path.exists():
            return []
        with self.ro_connect() as db:
            tasks = [json.loads(r['data']) for r in db.execute('SELECT data FROM tasks WHERE owner=?', (origin.key(),))]
        if target is not None:
            return [t for t in tasks if t.get('group') == target]
        return tasks

    def recovery_snapshot(self, task_id, origin=None):
        if self.read_only and not self.path.exists():
            raise KeyError('Unknown call-cli task')
        with self.ro_connect() as db:
            db.execute('BEGIN')
            row = db.execute('SELECT data FROM tasks WHERE id=?', (task_id,)).fetchone()
            if row is None:
                raise KeyError('Unknown call-cli task')
            raw_task = json.loads(row[0])
            task = dict(raw_task) if isinstance(raw_task, dict) else {}
            if origin is not None:
                task = self._release_authorized(task, origin)
            task['id'] = task_id
            receipt = None
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='release_fences'").fetchone():
                fence = db.execute('SELECT receipt FROM release_fences WHERE task=?', (task_id,)).fetchone()
                if fence:
                    receipt = json.loads(fence[0])
            return task, receipt

    def release_target(self, task_id, origin):
        return self.get(task_id, origin)

    def get(self, task_id, origin=None):
        if self.read_only and not self.path.exists():
            raise KeyError('Unknown call-cli task')
        with self.ro_connect() as db:
            row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row:
            raise KeyError('Unknown call-cli task')
        if origin is not None and not self._allows(row['owner'], origin):
            raise PermissionError('Task belongs to another Hermes session/topic')
        return json.loads(row['data'])
