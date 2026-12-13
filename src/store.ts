import { DatabaseSync } from 'node:sqlite';
import { closeSync, mkdirSync, openSync, readFileSync, realpathSync, statSync } from 'node:fs';
import { basename, dirname, join, relative, resolve, isAbsolute } from 'node:path';
import { homedir } from 'node:os';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { CliError } from './guard.js';
import { fences } from './fences.js';
import { canonicalPath } from './snapshot.js';

import type { AgyMode, Command, CommandKind, CommandStatus, EventRow, RuntimeEvent, Status, Task } from './types.js';

export function statePath(): string {
  return process.env.CALL_CLI_DB || join(homedir(), '.config', 'call-cli', 'state.sqlite3');
}

export function processStart(pid: number): string | null {
  if (!Number.isSafeInteger(pid) || pid < 1) return null;
  if (process.platform === 'linux') {
    try {
      const stat = readFileSync('/proc/' + pid + '/stat', 'utf8');
      const fields = stat.slice(stat.lastIndexOf(')') + 2).split(' ');
      return fields[0] !== 'Z' ? fields[19] || null : null;
    } catch {
      return null;
    }
  }
  if (process.platform === 'win32') {
    const command = '(Get-Process -Id ' + pid + ' -ErrorAction Stop).StartTime.ToUniversalTime().Ticks';
    let result = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', command], {
      encoding: 'utf8', timeout: 8000, windowsHide: true,
    });
    if (result.error && 'code' in result.error && result.error.code === 'ENOENT') {
      result = spawnSync('pwsh', ['-NoProfile', '-NonInteractive', '-Command', command], {
        encoding: 'utf8', timeout: 8000, windowsHide: true,
      });
    }
    return result.status === 0 && /^\d+$/.test(result.stdout.trim()) ? result.stdout.trim() : null;
  }
  const result = spawnSync('ps', ['-p', String(pid), '-o', 'stat=', '-o', 'lstart='], {
    encoding: 'utf8', timeout: 2000, env: { ...process.env, LC_ALL: 'C' },
  });
  const text = result.status === 0 ? result.stdout.trim() : '';
  return text && !text.startsWith('Z') ? text.replace(/^\S+\s+/, '') : null;
}

export function ownsProcess(task: Pick<Task, 'pid' | 'pid_start_time'>): boolean {
  return processStart(task.pid) === task.pid_start_time;
}

const schema = `
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  scene TEXT NOT NULL,
  member TEXT NOT NULL,
  model TEXT,
  effort TEXT,
  mode TEXT,
  agy_mode TEXT CHECK (agy_mode IN ('single','swarm') OR agy_mode IS NULL),
  cwd TEXT NOT NULL,
  access TEXT NOT NULL CHECK (access IN ('read','write')),
  tier TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued','running','completed','failed','abandoned')),
  prompt TEXT NOT NULL,
  before TEXT NOT NULL,
  parent TEXT REFERENCES jobs(id),
  round INTEGER NOT NULL,
  turn INTEGER NOT NULL DEFAULT 1,
  pid INTEGER NOT NULL,
  pid_start_time TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  finished_at INTEGER,
  native_id TEXT,
  response TEXT,
  error TEXT,
  shutdown_confirmed INTEGER NOT NULL DEFAULT 0 CHECK (shutdown_confirmed IN (0,1)),
  close_requested INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE TABLE IF NOT EXISTS writers (
  cwd TEXT PRIMARY KEY,
  task_id TEXT NOT NULL UNIQUE REFERENCES jobs(id)
) STRICT;
CREATE TABLE IF NOT EXISTS job_events (
  seq INTEGER PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES jobs(id),
  turn INTEGER NOT NULL,
  payload TEXT NOT NULL
) STRICT;
CREATE INDEX IF NOT EXISTS job_events_task_seq ON job_events(task_id, seq);
CREATE TABLE IF NOT EXISTS control_commands (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL REFERENCES jobs(id),
  kind TEXT NOT NULL CHECK (kind IN ('steer','intervene','answer')),
  body TEXT NOT NULL,
  question_id TEXT,
  status TEXT NOT NULL CHECK (status IN ('accepted','dispatched','observed_delivered','rejected','unsent')),
  error TEXT,
  observed_seq INTEGER REFERENCES job_events(seq),
  accepted_at INTEGER NOT NULL,
  dispatched_at INTEGER,
  settled_at INTEGER
) STRICT;
CREATE INDEX IF NOT EXISTS commands_by_task ON control_commands(task_id, accepted_at);
CREATE TABLE IF NOT EXISTS turn_fences (
  task_id TEXT NOT NULL REFERENCES jobs(id),
  turn INTEGER NOT NULL,
  fenced_at INTEGER NOT NULL,
  reason TEXT NOT NULL,
  PRIMARY KEY(task_id, turn)
) STRICT;
CREATE TABLE IF NOT EXISTS release_fences (
  task_id TEXT PRIMARY KEY REFERENCES jobs(id),
  fenced_at INTEGER NOT NULL,
  report TEXT NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS remote_routes (
  task_id TEXT PRIMARY KEY,
  alias TEXT NOT NULL,
  created_at INTEGER NOT NULL
) STRICT;
CREATE TABLE IF NOT EXISTS failed_scopes (
  key TEXT PRIMARY KEY,
  until_ms INTEGER NOT NULL,
  failed_at INTEGER NOT NULL
) STRICT;
`;

function overlaps(a: string, b: string): boolean {
  const inside = (root: string, child: string) => {
    const rel = relative(root, child);
    return !rel || (!isAbsolute(rel) && !/^\.\.(?:[\\/]|$)/.test(rel));
  };
  return inside(a, b) || inside(b, a);
}

type Reservation = Pick<Task, 'scene' | 'member' | 'tier' | 'model' | 'effort' |
  'mode' | 'cwd' | 'access' | 'prompt' | 'before' | 'parent' | 'round'> & { agy_mode?: AgyMode | null };

export class Store {
  readonly db: DatabaseSync;

  readonly path: string;

  constructor(path = statePath()) {
    this.path = path === ':memory:' ? path : resolve(path);
    path = this.path;
    if (path !== ':memory:') {
      mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
      let canonical: string;
      try {
        canonical = realpathSync(path);
      } catch (error) {
        if (!(error instanceof Error && 'code' in error && error.code === 'ENOENT')) throw error;
        canonical = join(realpathSync(dirname(path)), basename(path));
      }
      const legacy = join(homedir(), '.hermes', 'plugin-data', 'call-cli', 'tasks.sqlite3');
      let legacyCanonical = legacy;
      try {
        legacyCanonical = realpathSync(legacy);
      } catch (error) {
        if (!(error instanceof Error && 'code' in error && error.code === 'ENOENT')) throw error;
      }
      const newStat = statSync(canonical, { throwIfNoEntry: false });
      const legacyStat = statSync(legacyCanonical, { throwIfNoEntry: false });
      const sameFile = Boolean(newStat && legacyStat && newStat.ino !== 0 &&
        newStat.dev === legacyStat.dev && newStat.ino === legacyStat.ino);
      const samePath = process.platform === 'win32'
        ? canonical.toLowerCase() === legacyCanonical.toLowerCase() || path.toLowerCase() === legacy.toLowerCase()
        : canonical === legacyCanonical || path === legacy;
      if (samePath || sameFile) {
        throw new CliError('Use a separate v2 state database');
      }
      closeSync(openSync(path, 'a', 0o600));
    }
    this.db = new DatabaseSync(path);
    this.db.exec('PRAGMA busy_timeout=15000; PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;');
    this.transaction(() => {
      const existing = this.db.prepare('PRAGMA table_info(turn_fences)').all();
      if (existing.length && !existing.some(row => row.name === 'task_id' && row.pk === 1)) {
        this.db.exec('ALTER TABLE turn_fences RENAME TO turn_fences_v2_draft');
      }
      const experimental = this.db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='job_turn_fences'").get();
      if (experimental && !this.db.prepare('PRAGMA table_info(turn_fences)').all().length) {
        this.db.exec('ALTER TABLE job_turn_fences RENAME TO turn_fences');
      }
      this.db.exec(schema);
      if (!this.db.prepare('PRAGMA table_info(jobs)').all().some(row => row.name === 'shutdown_confirmed')) {
        this.db.exec('ALTER TABLE jobs ADD COLUMN shutdown_confirmed INTEGER NOT NULL DEFAULT 0');
      }
      if (!this.db.prepare('PRAGMA table_info(jobs)').all().some(row => row.name === 'agy_mode')) {
        this.db.exec('ALTER TABLE jobs ADD COLUMN agy_mode TEXT');
      }
      if (!this.db.prepare('PRAGMA table_info(failed_scopes)').all().some(row => row.name === 'failed_at')) {
        this.db.exec('ALTER TABLE failed_scopes ADD COLUMN failed_at INTEGER NOT NULL DEFAULT 0');
      }
      this.db.exec(fences);
    });
  }

  dispose(): void {
    this.db.close();
  }

  transaction<T>(operation: () => T): T {
    this.db.exec('BEGIN IMMEDIATE');
    try {
      const value = operation();
      this.db.exec('COMMIT');
      return value;
    } catch (error) {
      this.db.exec('ROLLBACK');
      throw error;
    }
  }

  task(id: string): Task {
    const row = this.db.prepare('SELECT * FROM jobs WHERE id=?').get(id) as unknown as Task | undefined;
    if (!row) throw new CliError('Unknown task ' + id);
    return row;
  }

  isReleased(id: string): boolean {
    return Boolean(this.db.prepare('SELECT 1 FROM release_fences WHERE task_id=?').get(id));
  }

  holdsWriterLock(id: string): boolean {
    return Boolean(this.db.prepare('SELECT 1 FROM writers WHERE task_id=?').get(id));
  }

  listTasks(all = false, limit = 50): { rows: Array<{ task: Task; holds_writer_lock: boolean }>; has_more: boolean } {
    const raw = this.db.prepare(`
      SELECT j.*, EXISTS(SELECT 1 FROM writers w WHERE w.task_id=j.id) AS holds_writer_lock
      FROM jobs j LEFT JOIN release_fences r ON r.task_id=j.id
      WHERE (? = 1 OR r.task_id IS NULL)
      ORDER BY j.created_at DESC, j.rowid DESC
      LIMIT ?
    `).all(all ? 1 : 0, limit + 1) as unknown as Array<Task & { holds_writer_lock: number }>;
    const has_more = raw.length > limit;
    const rows = raw.slice(0, limit).map(({ holds_writer_lock, ...task }) => ({
      task,
      holds_writer_lock: Boolean(holds_writer_lock),
    }));
    return { rows, has_more };
  }

  active(): Task[] {
    return this.db.prepare(`
      SELECT j.* FROM jobs j LEFT JOIN release_fences r ON r.task_id=j.id
      WHERE r.task_id IS NULL AND j.status IN ('queued','running')
      ORDER BY j.created_at
    `).all() as unknown as Task[];
  }

  reserve(input: Reservation): Task {
    const cwd = canonicalPath(input.cwd);
    const started = processStart(process.pid);
    if (!started) throw new CliError('Cannot establish process identity');
    return this.transaction(() => {
      if (input.parent) {
        const parent = this.task(input.parent);
        if (input.access === 'write' && !this.isReleased(parent.id)) {
          throw new CliError('Close parent task first before resuming write task');
        }
        const resumed = this.db.prepare('SELECT id FROM jobs WHERE parent=? LIMIT 1').get(parent.id);
        if (resumed) throw new CliError('Session round already resumed by ' + String(resumed.id));
      }
      if (input.access === 'write') {
        const owners = this.db.prepare('SELECT cwd, task_id FROM writers').all() as unknown as
          Array<{ cwd: string; task_id: string }>;
        const other = owners.find(row => overlaps(row.cwd, cwd));
        if (other) throw new CliError('Writer already reserved: ' + other.task_id);
      }
      const id = 'cc_' + randomUUID().replaceAll('-', '').slice(0, 16);
      this.db.prepare(`
        INSERT INTO jobs(id, scene, member, tier, model, effort, mode, agy_mode, cwd, access,
          status, prompt, before, parent, round, pid, pid_start_time, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)
      `).run(id, input.scene, input.member, input.tier, input.model, input.effort, input.mode,
        input.agy_mode ?? null, cwd, input.access, input.prompt, input.before, input.parent,
        input.round, process.pid, started, Date.now());
      if (input.access === 'write') this.db.prepare('INSERT INTO writers VALUES (?, ?)').run(cwd, id);
      return this.task(id);
    });
  }

  adopt(id: string, launcherPid: number): Task {
    const started = processStart(process.pid);
    if (!started) throw new CliError('Cannot establish runner identity');
    const update = this.db.prepare(`
      UPDATE jobs SET pid=?, pid_start_time=?, status='running'
      WHERE id=? AND pid=? AND status='queued' AND close_requested=0
    `).run(process.pid, started, id, launcherPid);
    if (!update.changes) throw new CliError('Task reservation is no longer available');
    return this.task(id);
  }

  setSession(task: Task, nativeId: string, tier: Task['tier']): void {
    this.db.prepare(`
      UPDATE jobs SET native_id=?, tier=? WHERE id=? AND pid=? AND pid_start_time=? AND status='running'
    `).run(nativeId, tier, task.id, task.pid, task.pid_start_time);
  }

  event(task: Task, event: RuntimeEvent): number | null {
    const row = this.db.prepare(`
      INSERT INTO job_events(task_id, turn, payload)
        SELECT id, turn, ? FROM jobs
        WHERE id=? AND turn=? AND pid=? AND pid_start_time=? AND status='running'
          AND NOT EXISTS (SELECT 1 FROM turn_fences f WHERE f.task_id=jobs.id AND f.turn=jobs.turn)
      RETURNING seq
    `).get(JSON.stringify(event), task.id, task.turn, task.pid, task.pid_start_time);
    return row ? Number(row.seq) : null;
  }

  events(id: string, after = 0): EventRow[] {
    return this.db.prepare('SELECT seq,payload FROM job_events WHERE task_id=? AND seq>? ORDER BY seq')
      .all(id, after).map(row => ({ seq: Number(row.seq), event: JSON.parse(String(row.payload)) as RuntimeEvent }));
  }

  eventsPage(id: string, after = 0, limit = 100): {
    task_id: string;
    events: Array<{ seq: number; turn: number; event: RuntimeEvent }>;
    next_after: number;
    has_more: boolean;
  } {
    this.task(id);
    const raw = this.db.prepare('SELECT seq,turn,payload FROM job_events WHERE task_id=? AND seq>? ORDER BY seq LIMIT ?')
      .all(id, after, limit + 1);
    const has_more = raw.length > limit;
    const events = raw.slice(0, limit).map(row => ({
      seq: Number(row.seq),
      turn: Number(row.turn),
      event: JSON.parse(String(row.payload)) as RuntimeEvent,
    }));
    const next_after = events.length ? events[events.length - 1].seq : after;
    return { task_id: id, events, next_after, has_more };
  }

  nextTurn(task: Task, reason: string): Task {
    return this.transaction(() => {
      const next = this.db.prepare(`
        UPDATE jobs SET turn=turn+1 WHERE id=? AND pid=? AND pid_start_time=? AND turn=?
          AND status='running' AND close_requested=0
      `).run(task.id, task.pid, task.pid_start_time, task.turn);
      if (!next.changes) throw new CliError('Cannot advance a fenced turn');
      this.fence(task, reason);
      return this.task(task.id);
    });
  }

  private fence(task: Task, reason: string): void {
    this.db.prepare('INSERT OR IGNORE INTO turn_fences VALUES (?, ?, ?, ?)')
      .run(task.id, task.turn, Date.now(), reason);
  }

  requestClose(id: string): void {
    this.db.prepare("UPDATE jobs SET close_requested=1 WHERE id=? AND status IN ('queued','running')").run(id);
  }

  finish(task: Task, status: Exclude<Status, 'running' | 'queued'>, response: string | null, error: string | null, shutdownConfirmed = true): boolean {
    return this.transaction(() => {
      const result = this.db.prepare(`
        UPDATE jobs SET status=?, response=?, error=?, finished_at=?, shutdown_confirmed=?
        WHERE id=? AND turn=? AND pid=? AND pid_start_time=? AND status IN ('queued','running')
      `).run(status, response, error, Date.now(), Number(shutdownConfirmed), task.id, task.turn, task.pid, task.pid_start_time);
      if (!result.changes) return false;
      this.fence(task, status);
      this.db.prepare(`
        UPDATE control_commands SET status='unsent', settled_at=?, error=?
        WHERE task_id=? AND status IN ('accepted','dispatched')
      `).run(Date.now(), 'Turn ended without a matching user_message', task.id);
      return true;
    });
  }

  release<T>(id: string, createReport: (task: Task) => T, abandon = false): T {
    return this.transaction(() => {
      const old = this.db.prepare('SELECT report FROM release_fences WHERE task_id=?').get(id);
      if (old) return JSON.parse(String(old.report)) as T;
      const task = this.task(id);
      if (task.status === 'queued' || task.status === 'running') throw new CliError('Task still owns its turn');
      if (task.access === 'write' && !task.shutdown_confirmed && !abandon) {
        throw new CliError('The writer has no confirmed shutdown. Review the native process and use close --abandon to release.');
      }
      const report = createReport(task);
      this.db.prepare('INSERT INTO release_fences VALUES (?, ?, ?)').run(id, Date.now(), JSON.stringify(report));
      this.db.prepare('DELETE FROM writers WHERE task_id=?').run(id);
      return report;
    });
  }

  command(id: string): Command | undefined {
    return this.db.prepare('SELECT * FROM control_commands WHERE id=?').get(id) as unknown as Command | undefined;
  }

  commands(taskId: string, status?: CommandStatus): Command[] {
    return this.db.prepare(`
      SELECT * FROM control_commands WHERE task_id=? AND (? IS NULL OR status=?)
        ORDER BY accepted_at,rowid
    `).all(taskId, status ?? null, status ?? null) as unknown as Command[];
  }

  accept(id: string, taskId: string, kind: CommandKind, body: string, questionId: string | null,
    rejection: string | null): Command {
    return this.transaction(() => {
      const old = this.command(id);
      if (old) {
        if (old.task_id !== taskId || old.kind !== kind || old.body !== body || old.question_id !== questionId) {
          throw new CliError('command_id was already used with a different payload');
        }
        return old;
      }
      const task = this.task(taskId);
      const inactive = task.close_requested || !['queued', 'running'].includes(task.status);
      const reason = rejection ?? (inactive ? 'Task has no active runner' : null);
      const now = Date.now();
      this.db.prepare(`
        INSERT INTO control_commands(id, task_id, kind, body, question_id, status, error, accepted_at, settled_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
      `).run(id, taskId, kind, body, questionId, reason ? 'rejected' : 'accepted', reason, now, reason ? now : null);
      return this.command(id)!;
    });
  }

  dispatch(task: Task, id: string): boolean {
    return Boolean(this.db.prepare(`
      UPDATE control_commands SET status='dispatched', dispatched_at=?
      WHERE id=? AND task_id=? AND status='accepted' AND EXISTS (
        SELECT 1 FROM jobs WHERE id=? AND pid=? AND pid_start_time=? AND turn=?
          AND status='running' AND close_requested=0
      )
    `).run(Date.now(), id, task.id, task.id, task.pid, task.pid_start_time, task.turn).changes);
  }

  settle(task: Task, id: string, status: 'observed_delivered' | 'rejected' | 'unsent',
    error: string | null, observedSeq: number | null = null): boolean {
    return this.transaction(() => {
      if (status === 'observed_delivered') {
        const evidence = this.db.prepare('SELECT payload FROM job_events WHERE task_id=? AND seq=?')
          .get(task.id, observedSeq);
        const event = evidence ? JSON.parse(String(evidence.payload)) as RuntimeEvent : undefined;
        if (event?.kind !== 'user_message' || event.input_id !== id) return false;
      }
      return Boolean(this.db.prepare(`
        UPDATE control_commands SET status=?, settled_at=?, error=?, observed_seq=?
        WHERE id=? AND task_id=? AND status='dispatched' AND EXISTS (
          SELECT 1 FROM jobs WHERE id=? AND pid=? AND pid_start_time=? AND turn=? AND status='running'
        )
      `).run(status, Date.now(), error, observedSeq, id, task.id, task.id,
        task.pid, task.pid_start_time, task.turn).changes);
    });
  }

  route(id: string): string | undefined {
    const route = this.db.prepare('SELECT alias FROM remote_routes WHERE task_id=?').get(id);
    return typeof route?.alias === 'string' ? route.alias : undefined;
  }

  rememberRoute(id: string, alias: string): void {
    this.transaction(() => {
      const previous = this.route(id);
      if (previous && previous !== alias) throw new CliError('Remote task identifier conflicts with a known route');
      if (this.db.prepare('SELECT id FROM jobs WHERE id=?').get(id)) {
        throw new CliError('Remote task identifier conflicts with a local task');
      }
      this.db.prepare('INSERT OR IGNORE INTO remote_routes VALUES (?, ?, ?)').run(id, alias, Date.now());
    });
  }

  cooldown(key: string): number {
    return Number(this.db.prepare('SELECT until_ms FROM failed_scopes WHERE key=?').get(key)?.until_ms ?? 0);
  }

  recordFailure(key: string, milliseconds: number): void {
    const now = Date.now();
    this.db.prepare(`
      INSERT INTO failed_scopes (key,until_ms,failed_at) VALUES (?, ?, ?) ON CONFLICT(key)
      DO UPDATE SET until_ms=max(until_ms,excluded.until_ms), failed_at=max(failed_at,excluded.failed_at)
    `).run(key, now + milliseconds, now);
  }

  clearFailure(key: string, startedAt: number): void {
    this.db.prepare('DELETE FROM failed_scopes WHERE key=? AND failed_at<=?').run(key, startedAt);
  }
}
