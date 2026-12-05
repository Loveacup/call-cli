"""Standalone online collaboration coordinator (POSIX control host).

Client IDs are local capability handles, not authenticated native CLI identities.
Only public runner events are retained; no raw subprocess logs are captured here.
"""
from __future__ import annotations
import hashlib
import json
import os
import pwd
import re
import socket
import uuid
import sqlite3
import subprocess
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
if __package__:
    from .origin import Origin
    from .bridge import (Store, build_origin_context, build_runtime_links, project_public_task,
                         READ_ONLY_ACTIONS, ACTIVE_STATES, SETTLED_STATES, normalize_group)
    from .runner import control as runner_control
    from .updates import device_lock, file_lock
    from .backend_contract import ModelSelectionError
    from .backends import BACKENDS, prepare_start
    from .recovery import _runner_inactive
    from .git_worktree import (WorktreeError, check_managed_worktree, cleanup_worktree,
                               converge_worktree_to_target, prepare_sibling_worktree)
    from .transport import device_identity
else:
    from origin import Origin
    from bridge import (Store, build_origin_context, build_runtime_links, project_public_task,
                        READ_ONLY_ACTIONS, ACTIVE_STATES, SETTLED_STATES, normalize_group)
    from runner import control as runner_control
    from updates import device_lock, file_lock
    from backend_contract import ModelSelectionError
    from backends import BACKENDS, prepare_start
    from recovery import _runner_inactive
    from git_worktree import (WorktreeError, check_managed_worktree, cleanup_worktree,
                              converge_worktree_to_target, prepare_sibling_worktree)
    from transport import device_identity

DEFAULT_DB = Path.home()/'.hermes/plugin-data/call-cli/tasks.sqlite3'


_polling: ContextVar[bool] = ContextVar('collab_polling', default=False)
_wait_deadline: ContextVar[float | None] = ContextVar('collab_wait_deadline', default=None)


def prepare_isolation(cwd, task_id):
    """Prepare the sibling checkout and return its task cwd and isolation metadata."""
    path = Path(cwd)
    if not path.is_absolute():
        raise ValueError('isolate requires an absolute local cwd')
    try:
        path = path.resolve()
        root = Path(subprocess.run(
            ['git', '-C', str(path), 'rev-parse', '--show-toplevel'],
            check=True, capture_output=True, text=True,
        ).stdout.rstrip('\n')).resolve()
        relative = path.relative_to(root)
        current = subprocess.run(
            ['git', '-C', str(root), 'symbolic-ref', '--quiet', 'HEAD'],
            capture_output=True, text=True,
        )
        target_ref = current.stdout.rstrip('\n')
        if current.returncode != 0 or not target_ref.startswith('refs/heads/'):
            raise ValueError('isolate requires a named local target branch')
        suffix = task_id[:8]
        prepared = prepare_sibling_worktree(
            root, root.with_name(f'{root.name}-wt-{suffix}'),
            branch=f'call/{suffix}', start_point=target_ref,
            target_subdir='' if path == root else relative.as_posix(),
        )
    except subprocess.CalledProcessError as exc:
        raise ValueError(f'git rev-parse --show-toplevel failed: {exc.stderr.strip()}') from exc
    except (OSError, WorktreeError) as exc:
        raise ValueError(f'Cannot prepare isolated worktree: {exc}') from exc
    return prepared['cwd'], {
        'repo_root': prepared['repo_root'],
        'worktree': prepared['worktree_root'],
        'branch': prepared['branch'],
        'subdir': prepared['relative_subdir'],
        'base_commit': prepared['base_commit'],
        'target_branch': target_ref.removeprefix('refs/heads/'),
    }


def create_start_task(store, origin, device, agent, cwd, prompt, write, resource, *, isolate=False, **fields):
    """Persist the isolation coordinates in the initial task insert, before launch."""
    if not isinstance(isolate, bool):
        raise ValueError('isolate must be a boolean')
    if not isolate:
        return store.create(origin, device, agent, cwd, prompt, write, resource,
                            device_key=device_identity(device), **fields)
    if write is not True or device != 'local':
        raise ValueError('isolate requires write=True and device=local')
    task_id = uuid.uuid4().hex[:16]
    cwd, isolation = prepare_isolation(cwd, task_id)
    try:
        return store.create(origin, device, agent, cwd, prompt, write, resource,
                            device_key=device_identity(device), task_id=task_id, isolation=isolation, **fields)
    except Exception as exc:
        try:
            with _isolation_repo_lock(isolation['repo_root']):
                result = _clean_isolation_checkout(isolation)
        except (OSError, WorktreeError) as rollback:
            raise ValueError(f'{exc}; isolated worktree rollback failed: {rollback}') from exc
        if not result['cleaned'] or not result['branch_deleted']:
            detail = '; '.join(result['retain_reasons']) or result['branch_retain_reason']
            raise ValueError(f'{exc}; isolated worktree rollback incomplete: {detail}') from exc
        raise


@contextmanager
def _isolation_repo_lock(repo_root):
    common = subprocess.run(
        ['git', '-C', repo_root, 'rev-parse', '--path-format=absolute', '--git-common-dir'],
        capture_output=True, text=True,
    )
    if common.returncode != 0:
        raise WorktreeError('cannot locate the recorded repository Git directory')
    # All linked checkouts and all local host/DB processes share this lock.
    path = Path(common.stdout.rstrip('\n')).resolve() / 'call-cli-worktree.lock'
    with file_lock(path, exclusive=True):
        yield


def _isolation_coordinates(task):
    isolation = task.get('isolation')
    if (task['device'] != 'local' or not isinstance(isolation, dict)
            or not all(isinstance(isolation.get(key), str) and isolation[key] for key in
                       ('repo_root', 'worktree', 'branch', 'base_commit', 'target_branch'))):
        raise ValueError('task has no complete local worktree isolation record (including base_commit and target_branch)')
    return isolation


def _retained_worktree(reason):
    return dict(cleaned=False, branch_deleted=False, disposition='retained_with_reason', retain_reasons=[reason])


def _clean_isolation_checkout(isolation):
    worktree, branch = isolation['worktree'], isolation['branch']
    checkout = check_managed_worktree(isolation['repo_root'], worktree, branch)
    if checkout is None:
        return dict(cleaned=True, branch_deleted=True, disposition='already_absent', retain_reasons=[])
    base = isolation['base_commit']
    target_ref = base if checkout['head'] == base else f"refs/heads/{isolation['target_branch']}"
    result = cleanup_worktree(worktree, target_ref=target_ref, delete_branch=True)
    # Close proves only retention safety, not independent business verification.
    result.pop('verified')
    return result


def close_isolated_worktree(store, task, receipt):
    """After session close, remove only the recorded checkout with no unique work."""
    if 'isolation' not in task:
        return None
    if receipt['state'] != 'released' or task['state'] != 'closed' or not _runner_inactive(task):
        return _retained_worktree('session close or runner inactivity not confirmed')
    try:
        isolation = _isolation_coordinates(task)
        with _isolation_repo_lock(isolation['repo_root']), store.connect() as db:
            # Exclude new writers in this DB until Git has finished removing the checkout.
            db.execute('BEGIN IMMEDIATE')
            if store._has_conflicting_writer(db, dict(task, cwd=isolation['worktree'])):
                return _retained_worktree('active writer owns the worktree or a subdirectory')
            return _clean_isolation_checkout(isolation)
    except (ValueError, WorktreeError, OSError) as exc:
        return _retained_worktree(str(exc))
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc):
            raise
        return _retained_worktree('task database is busy; retry close to recheck worktree safety')


def converge_task(store, origin, task_id, *, expected_turn=None, verify_cmd=None):
    """Explicitly harvest and integrate one settled isolated task into its saved target."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError('converge requires exact task_id')
    observed = store.get(task_id, origin)
    isolation = _isolation_coordinates(observed)
    repo_root, worktree = isolation['repo_root'], isolation['worktree']
    with _isolation_repo_lock(repo_root), store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        task = store._owned(db, task_id, origin)
        store._check_intent(task, observed['turn'] if expected_turn is None else expected_turn)
        if task.get('isolation') != isolation:
            raise ValueError('task isolation changed while waiting to converge')
        if (task['state'] not in ('completed', 'cancelled', 'closed') or not _runner_inactive(task)
                or task.get('native_resume_session_id') or task.get('intervention', {}).get('status') == 'pending'):
            raise ValueError('converge requires a settled task without an active runner or pending continuation')
        if store._has_conflicting_writer(db, dict(task, cwd=worktree)):
            raise ValueError('active writer owns the isolated worktree')
        if store._has_conflicting_writer(db, dict(task, cwd=repo_root, resource='')):
            raise ValueError('active writer owns the integration target')
        if check_managed_worktree(repo_root, worktree, isolation['branch']) is None:
            raise ValueError('task worktree and branch are already absent')
        return converge_worktree_to_target(
            worktree, target_dir=repo_root,
            base_commit=isolation['base_commit'], target_branch=isolation['target_branch'],
            verify_cmd=verify_cmd,
        )


def _cli_principal():
    """Two local CLI invocations by the same OS user share one principal.

    There is no host session lineage to prove this for CLI clients. The private
    coordinator database is the trust boundary; the override is for testing.
    """
    return os.environ.get('CALL_CLI_PRINCIPAL') or f'{socket.gethostname()}:{pwd.getpwuid(os.geteuid()).pw_name}'


def _client_digest(client):
    return hashlib.sha256(client.encode()).hexdigest()


@contextmanager
def request_scope(*, polling=False, timeout=None):
    """Bind the polling flags the collaboration layer reads for one request.

    Hosts that stream a wait (the OMP bridge and the CLI entry point) must not
    touch these context variables directly; this is the one supported way to
    scope them for a single request.
    """
    polling_token = _polling.set(polling)
    deadline_token = _wait_deadline.set(
        time.monotonic() + min(5, max(0, timeout)) if polling and timeout is not None else None)
    try:
        yield
    finally:
        _wait_deadline.reset(deadline_token)
        _polling.reset(polling_token)


class _Store(Store):
    @contextmanager
    def connect(self):
        with super().connect() as db:
            if _polling.get():
                db.execute('PRAGMA busy_timeout=0')
            yield db

    @contextmanager
    def ro_connect(self):
        with super().ro_connect() as db:
            if _polling.get():
                db.execute('PRAGMA busy_timeout=0')
            yield db

    def _can_access_task(self, task, origin):
        previous = Origin(**task.get('controller', task['origin']))
        if previous == origin:
            return True
        return (previous._same_cli_principal(origin)
                and (task['state'] in SETTLED_STATES or task['state'] in {'unknown', 'closed'})
                and _runner_inactive(task))

    def get(self, task_id, origin=None):
        if origin is None or origin.profile != 'standalone':
            return super().get(task_id, origin)
        task = super().get(task_id)
        if not self._can_access_task(task, origin):
            raise PermissionError('Task belongs to another controller')
        return task

    def list(self, origin, group=None):
        if origin.profile != 'standalone':
            return super().list(origin, group)
        target = normalize_group(group)
        if self.read_only and not self.path.exists():
            return []
        with self.ro_connect() as db:
            rows = db.execute('''SELECT data FROM tasks WHERE CASE WHEN json_valid(owner) THEN
                json_extract(owner, '$.profile') = 'standalone'
                AND json_extract(owner, '$.platform') = ? ELSE 0 END''', (origin.platform,))
            tasks = []
            for row in rows:
                task = json.loads(row['data'])
                if (target is None or task.get('group') == target) and self._can_access_task(task, origin):
                    tasks.append(task)
            return tasks

    def _release_authorized(self, task, origin):
        # The public facade validates a device-local client/host capability first.
        if origin.profile not in {'standalone', 'omp-extension'}:
            raise PermissionError('Local recovery capability required')
        previous = task.get('controller', task.get('origin', {}))
        if (origin.profile == previous.get('profile') == 'standalone'
                and previous.get('session_key') != previous.get('session_id')
                and (origin.session_key == origin.session_id
                     or previous.get('session_key') != origin.session_key)):
            raise PermissionError("Recovery requires the task's CLI principal")
        return task

    def release_target(self, task_id, origin):
        return self._release_authorized(self.get(task_id), origin)


def _public_task_with_links(task):
    """Standalone public projection plus the top-level runtime links its readers rely on.

    `Collaboration.public` deliberately omits these links, so this stays a separate
    helper rather than a flag on the projection itself.
    """
    return dict(project_public_task(task, surface='standalone'), runtime_links=build_runtime_links(task))


class Collaboration:
    def __init__(self, db=DEFAULT_DB, *, launch=None, control=None, lock=None, read_only=False):
        self.store = _Store(db, read_only=read_only)
        self.launch = launch or self._launch
        self.control = control or runner_control
        self.lock = lock or device_lock
        if not read_only:
            has_clients = False
            if self.store.path.exists():
                with self.store.ro_connect() as conn:
                    has_clients = bool(conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='clients'"
                    ).fetchone())
            if not has_clients:
                with self.store.connect() as conn:
                    conn.execute('CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, declared_runtime TEXT NOT NULL)')

    def _launch(self, task):
        import subprocess
        import sys
        return subprocess.Popen([sys.executable, str(Path(__file__).with_name('runner.py')),
                                 '--db', str(self.store.path), '--task', task['id'],
                                 '--turn', str(task['turn']), '--launch-id', task['launch_id'],
                                 '--epoch', str(task.get('control_epoch', 1))],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, close_fds=True,
                                start_new_session=True)

    def _dispatch(self, task):
        task = self.store.claim_launch(task['id'], task['turn'], task.get('control_epoch', 1))
        try:
            self.launch(task)
        except Exception as exc:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                current = self.store._owned(db, task['id'], Origin(**task.get('controller', task['origin'])))
                if current['turn'] == task['turn'] and current['state'] == 'queued':
                    current.update(state='unknown', launch_error=type(exc).__name__)
                    self.store._target_commands(current, 'target_unknown')
                    self.store._save(db, current)

    def connect(self, runtime):
        if runtime not in {'omp', 'codex', 'pi', 'hermes'}:
            raise ValueError('runtime must be omp, codex, pi or hermes')
        client = dict(client_id=str(uuid.uuid4()), declared_runtime=runtime)
        with self.store.connect() as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, declared_runtime TEXT NOT NULL)')
            # The audit session ID may be public; it must not be a reusable handle.
            conn.execute('INSERT INTO clients VALUES (?,?)', ('sha256:' + _client_digest(client['client_id']), runtime))
        return client

    def start(self, client, *, prompt, cwd, device='local', agent='codex',
              remote_shell='posix', write=False, resource='', timeout=None, model=None, effort=None,
              agy_approval=None, agy_swarm=None, agy_worker_model=None, agy_mode=None, skills=None,
              group=None, backend=None, isolate=False, _origin_context=None):
        origin = self.origin(client)
        if remote_shell not in {'posix', 'powershell'}:
            raise ValueError('Invalid agent or remote shell')
        if backend == 'oar' and device != 'local':
            raise ValueError('OAR backend is supported only on device=local')
        if (not prompt.strip() or not cwd or (timeout is not None and
                (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= 86400))):
            raise ValueError('Nonempty prompt/cwd and optional timeout in (0,86400] required')
        fields = prepare_start(agent, model, effort, agy_approval,
                               agy_swarm=agy_swarm, agy_worker_model=agy_worker_model, agy_mode=agy_mode,
                               backend=backend)
        if fields.get('agy_swarm') == 'native' and timeout is not None:
            raise ValueError('Native swarm has no hard execution deadline; use explicit off for legacy timeout')
        from pathlib import PurePosixPath, PureWindowsPath
        path_type=Path if device=='local' else (PureWindowsPath if remote_shell=='powershell' else PurePosixPath)
        if not path_type(cwd).is_absolute():
            raise ValueError('cwd must be absolute on the execution device; disable shell path conversion')
        surface = 'omp-extension' if origin.profile == 'omp-extension' else 'standalone'
        context = (_origin_context if isinstance(_origin_context, dict) else
                   build_origin_context(surface=surface, platform=origin.platform, source=origin.platform))
        task = create_start_task(
            self.store, origin, device, agent, cwd, prompt, write, resource,
            isolate=isolate, skills=skills, initiating_surface=surface, group=group, origin_context=context,
        )
        task = self.store.update(task['id'], shell=remote_shell, timeout=timeout,
                                 needs_session=True, acpx_created=False, session_creation_attempted=False,
                                 **fields)
        self._dispatch(task)
        return self.status(client, task['id'])

    @staticmethod
    def public(task):
        return project_public_task(task, surface='standalone')

    def status(self, client, task_id):
        origin = self.origin(client)
        task = self.store.get(task_id, origin)
        from recovery import recovery_card
        host = 'omp-extension' if origin.profile == 'omp-extension' else 'standalone'
        return dict(_public_task_with_links(task),
                    recovery=recovery_card(task, self.store.path, host=host))

    def events(self, client, task_id, after=0):
        return self.store.events(task_id, self.origin(client), after)

    def list(self, client, group=None):
        return [_public_task_with_links(t)
                for t in self.store.list(self.origin(client), group=group)]

    def recovery_status(self, client, task_id):
        if not isinstance(task_id, str) or not task_id.strip():
            raise ValueError('recovery_status requires exact task_id')
        from recovery import diagnostic_projection, resource_recovery_projection
        origin = self.origin(client)
        task, receipt = self.store.recovery_snapshot(task_id, origin)
        return {
            'resource_recovery': resource_recovery_projection(task, receipt),
            'diagnostic': diagnostic_projection(task),
        }

    def intervene(self, client, task_id, prompt, *, command_id=None, clear_timeout=False, expected_turn=None):
        task, launch = self.store.intervene(task_id, self.origin(client), prompt, command_id,
                                           clear_timeout=clear_timeout, expected_turn=expected_turn)
        if launch:
            self._dispatch(task)
        return self.status(client, task_id)

    def permission(self, client, task_id, **args):
        self.store.permission(task_id, self.origin(client), **args)
        return self.status(client, task_id)

    def dialogue(self, client, task_id, prompt='', *, expected_turn, command_id, question_id=None,
                 question_ids=None, blocker_interaction_seq=None, target_command_id=None, withdraw=False):
        self.store.dialogue(task_id, self.origin(client), prompt, expected_turn=expected_turn,
                            command_id=command_id, question_id=question_id, question_ids=question_ids,
                            blocker_interaction_seq=blocker_interaction_seq,
                            target_command_id=target_command_id, withdraw=withdraw)
        return self.status(client, task_id)

    def _advance(self, client, task_id):
        task, launch = self.store.advance_intervention(task_id, self.origin(client))
        if launch or (task['state'] == 'queued' and task.get('launch_turn') != task['turn']):
            try:
                self._dispatch(task)
            except ValueError:
                pass  # Another bounded poll may have claimed this exact turn.
        return self.status(client, task_id)

    def wait(self, client, task_id, *, after=0, timeout=5):
        import time
        deadline = _wait_deadline.get()
        if deadline is None:
            deadline = time.monotonic() + min(5, max(0, timeout))
        token = _polling.set(True)
        try:
            while True:
                busy = False
                try:
                    task = self._advance(client, task_id)
                    events = self.events(client, task_id, after)
                except sqlite3.OperationalError as exc:
                    if 'locked' not in str(exc):
                        raise
                    busy = True
                    # An exclusive SQLite commit can also briefly block reads.
                    # Never wait 15 seconds or invent a state when it is unreadable.
                    task, events = None, []
                    try:
                        task = self.status(client, task_id)
                        events = self.events(client, task_id, after)
                    except sqlite3.OperationalError as read_exc:
                        if 'locked' not in str(read_exc):
                            raise
                remaining = deadline-time.monotonic()
                if busy or events or task['state'] not in ACTIVE_STATES or remaining <= 0:
                    return dict(task=task, events=events, after=events[-1]['seq'] if events else after, busy=busy)
                time.sleep(min(.05, remaining))
        finally:
            _polling.reset(token)

    def reply(self, client, task_id, question_id=None, prompt='', *, question_ids=None,
              clear_timeout=False, expected_turn=None, command_id=None):
        task = self.store.reply(task_id, self.origin(client), question_id, prompt,
                                question_ids=question_ids, clear_timeout=clear_timeout,
                                require_question=True, expected_turn=expected_turn, command_id=command_id)
        if task['state'] == 'queued' and task.get('launch_turn') != task['turn']:
            self._dispatch(task)
        return self.status(client, task_id)

    def cancel(self, client, task_id):
        self.store.request_cancel(task_id, self.origin(client))
        return self.status(client, task_id)

    def settle_lost_runner(self, client, task_id, *, expected_turn):
        from release import settle_lost_runner
        from recovery import lost_runner_settlement_projection
        origin = self.origin(client)
        receipt = settle_lost_runner(self.store, origin, task_id, expected_turn)
        task, release_receipt = self.store.recovery_snapshot(task_id, origin)
        return lost_runner_settlement_projection(task, receipt, release_receipt, task_id=task_id)

    def release_only(self, client, task_id, *, expected_turn, abandon=False):
        from release import release_only_task
        from recovery import recovery_card, public_close_receipt
        origin = self.origin(client)
        receipt = release_only_task(self.store, origin, task_id, expected_turn, abandon=abandon)
        task = self.store.release_target(task_id, origin)
        host = 'omp-extension' if origin.profile == 'omp-extension' else 'standalone'
        return dict(_public_task_with_links(task),
                    recovery=recovery_card(task, host=host), close_receipt=public_close_receipt(receipt))

    def converge(self, client, task_id, *, expected_turn=None):
        return converge_task(self.store, self.origin(client), task_id, expected_turn=expected_turn)

    def close(self, client, task_id):
        from release import close_task
        origin = self.origin(client)
        receipt = close_task(self.store, origin, task_id)
        current = self.store.get(task_id, origin)
        if receipt['state'] == 'released':
            from skills import cleanup
            cleanup(self.store, current)
        from recovery import public_close_receipt
        result = dict(self.status(client, task_id), close_receipt=public_close_receipt(receipt))
        worktree_cleanup = close_isolated_worktree(self.store, current, receipt)
        if worktree_cleanup is not None:
            result['worktree_cleanup'] = worktree_cleanup
        return result

    def origin(self, client):
        if not self.store.path.exists() or client.startswith('sha256:'):
            raise PermissionError('Unknown client handle')
        with self.store.ro_connect() as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clients'").fetchone():
                raise PermissionError('Unknown client handle')
            digest = _client_digest(client)
            row = conn.execute('SELECT declared_runtime FROM clients WHERE id=?', ('sha256:' + digest,)).fetchone()
            if row:
                return Origin('standalone', digest, _cli_principal(), row[0])
            # Legacy handles still authorize their exact original session. No
            # principal can be inferred from an old task's random ID.
            row = conn.execute('SELECT declared_runtime FROM clients WHERE id=?', (client,)).fetchone()
        if not row:
            raise PermissionError('Unknown client handle')
        return Origin('standalone', client, client, row[0])


_GENERIC_FAILURE = 'Action failed; inspect owned task status before retrying'
#: Absolute paths that must never reach a caller on another host.
_ABSOLUTE_PATH = re.compile(r'/(?:Users|home|Volumes|private|tmp|var|opt)/[^\s\'"]*')


def public_message(exc):
    """What a caller outside this host is allowed to see about a failure.

    A ValueError is a rejected argument or a refused transition: its text names the rule,
    which is exactly what the caller needs to fix the call. Everything else — I/O, sqlite,
    unexpected failures — is replaced, because that text routinely carries absolute paths,
    process identity or upstream transport noise.

    Paths are scrubbed even from a ValueError, since a rule added later may interpolate one.
    """
    if isinstance(exc, ModelSelectionError):
        return str(exc)
    if isinstance(exc, ValueError):
        return _ABSOLUTE_PATH.sub('<path>', str(exc))
    return _GENERIC_FAILURE


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', default=str(DEFAULT_DB))
    parser.add_argument('--client', help='Capability handle returned by connect, not a native session ID')
    sub = parser.add_subparsers(dest='action', required=True)
    connect = sub.add_parser('connect')
    connect.add_argument('--runtime', choices=['omp', 'codex', 'pi', 'hermes'], required=True,
                         help='Declared caller runtime (not verified native provenance)')
    start = sub.add_parser('start')
    start.add_argument('--device', default='local')
    start.add_argument('--agent', choices=list(BACKENDS), default='codex')
    start.add_argument('--model', help='AGY oc/oa/on/4c/4a/4h/4n/g4c/g4a/g4h/g4n: bare=single, s=Swarm, t=Teamwork; omitted=ocs. Advertised IDs supported; shorthand/mode conflicts reject')
    start.add_argument('--effort', help='Exact advertised thought_level for AGY; standalone OC/OA/ON have no effort option')
    start.add_argument('--agy-approval', choices=['skip-permissions', 'approve-all', 'approve-reads'],
                       help='AGY only: default native-skip uses skip-permissions; approve-all/approve-reads keep explicit non-skip gates')
    start.add_argument('--agy-swarm', choices=['native', 'off'], help='AGY route override for advertised IDs; must match shorthand (bare=off, s/t=native)')
    start.add_argument('--agy-mode', choices=['single', 'swarm', 'teamwork', 'dynamic'], help='Explicit AGY execution mode; native modes require their advertised command')
    start.add_argument('--agy-worker-model', help='Optional native worker-model preference forwarded to AGY; no per-member completion gate')
    start.add_argument('--backend', choices=['acpx', 'oar'], default=None,
                       help='Explicit execution backend override (AGY local only for oar; omitted preserves default routing)')
    start.add_argument('--cwd', required=True)
    start.add_argument('--remote-shell', choices=['posix', 'powershell'], default='posix')
    start.add_argument('--write', action='store_true',
                       help='Reserve exclusive Call-CLI single-writer workspace/resource lock for this task')
    start.add_argument('--resource', default='')
    start.add_argument('--isolate', action='store_true', help='Start a local writer in a sibling Git worktree')
    start.add_argument('--timeout', type=lambda value: None if value == 'none' else float(value),
                       help='Uncommon explicit hard execution limit in seconds, not a review reminder; omitted or none means no execution deadline')
    start.add_argument('--prompt', required=True)
    start.add_argument('--group', help='Optional lightweight task group label')
    start.add_argument('--skill', action='append', default=[], metavar='MODE=PATH', help='Snapshot a coordinator-side skill directory')
    start.add_argument('--target-skill', action='append', default=[], metavar='MODE=PATH', help='Snapshot an existing execution-device skill directory')
    start.add_argument('--skills-json', help='JSON array of selections including optional source provenance')
    list_parser = sub.add_parser('list')
    list_parser.add_argument('--group', help='Filter listed tasks within this client origin by group label')
    for action in ['status', 'events', 'wait', 'reply', 'dialogue', 'permission', 'intervene', 'cancel', 'close', 'converge', 'settle_lost_runner', 'release_only', 'recovery_status']:
        p = sub.add_parser(action)
        p.add_argument('--task', required=True)
        if action == 'converge':
            p.add_argument('--expected-turn', type=int, help='Observed turn; reject a stale convergence intent')
        if action == 'settle_lost_runner':
            p.add_argument('--expected-turn', type=int, required=True,
                           help='Observed active turn for proving runner death and fencing stale writes before release_only')
        if action == 'release_only':
            p.add_argument('--expected-turn', type=int, required=True,
                           help='Observed turn of the task whose resource reservation is being recovered')
            p.add_argument('--abandon', action='store_true', help='Explicitly release ownership without stop proof after reviewing active-work risk')
        if action in {'events', 'wait'}:
            p.add_argument('--after', type=int, default=0)
        if action == 'wait':
            p.add_argument('--timeout', type=float, default=5)
        if action in {'reply', 'intervene'}:
            p.add_argument('--prompt', required=True)
            p.add_argument('--clear-timeout', action='store_true',
                           help='Clear inherited execution limit on the next settled continuation')
            p.add_argument('--expected-turn', type=int, help='Observed turn being answered; rejects stale intent when supplied')
            p.add_argument('--command-id', help='Stable intent ID; reuse unchanged for retry-safe submission')
        if action == 'reply':
            p.add_argument('--question-id')
            p.add_argument('--question-ids', nargs='+', action='extend', default=None)
        if action == 'dialogue':
            p.add_argument('--prompt', default='')
            p.add_argument('--expected-turn', type=int, required=True)
            p.add_argument('--command-id', required=True)
            p.add_argument('--question-id')
            p.add_argument('--question-ids', nargs='+', action='extend', default=None)
            p.add_argument('--blocker-interaction-seq', type=int, default=None)
            p.add_argument('--target-command-id')
            p.add_argument('--withdraw', action='store_true')
        if action == 'permission':
            p.add_argument('--expected-turn', type=int, required=True)
            p.add_argument('--command-id', required=True)
            p.add_argument('--permission-id', required=True)
            p.add_argument('--script-sha256', required=True)
            p.add_argument('--decision', choices=['allow_once','reject_once'], required=True)
    opts = vars(parser.parse_args(argv))
    action, db, client = opts.pop('action'), opts.pop('db'), opts.pop('client')
    try:
        with request_scope(polling=action == 'wait', timeout=opts.get('timeout')):
            if action != 'connect' and not client:
                raise ValueError('--client is required for this action')
            c = Collaboration(db, read_only=(action in READ_ONLY_ACTIONS))
            if action == 'start':
                skills = json.loads(opts.pop('skills_json') or '[]')
                if not isinstance(skills, list):
                    raise ValueError('--skills-json must be an array')
                for key, location in [('skill', 'origin'), ('target_skill', 'target')]:
                    for value in opts.pop(key):
                        mode, sep, path = value.partition('=')
                        if not sep:
                            raise ValueError('Use MODE=PATH for skill selections')
                        skills.append(dict(mode=mode, path=path, location=location))
                if skills:
                    opts['skills'] = skills
            if action == 'connect':
                result = c.connect(**opts)
            else:
                if not client:
                    raise ValueError('--client is required for this action')
                if 'task' in opts:
                    opts['task_id'] = opts.pop('task')
                result = getattr(c, action)(client, **opts)
            print(json.dumps(result, ensure_ascii=False))
            return 0
    except Exception as exc:
        if action == 'wait' and isinstance(exc, sqlite3.OperationalError) and 'locked' in str(exc):
            print(json.dumps(dict(task=None, events=[], after=opts.get('after', 0), busy=True)))
            return 0
        # Avoid raw transport exception messages, stderr and environment leakage; a rejected
        # argument or refused transition keeps its own wording so the caller can fix the call.
        print(json.dumps(dict(error=type(exc).__name__, message=public_message(exc))))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
