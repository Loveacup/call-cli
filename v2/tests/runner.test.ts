import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { HOST_SESSION_VARS } from '../src/guard.js';
import { Store } from '../src/store.js';
import { runTask } from '../src/runner.js';
import { Pulse } from '../src/pulse.js';
import { closeReport } from '../src/ledger.js';
import { takeSnapshot } from '../src/snapshot.js';
import { AcpSession, type AcpProfile } from '../src/runtimes/acp.js';
import { Wire } from '../src/runtimes/wire.js';
import type { Member } from '../src/registry.js';
import type { ManagedRuntime, ManagedSession, OpenOptions } from '../src/runtimes/types.js';
import type { Task, Tier } from '../src/types.js';

const faultFixture = join(import.meta.dirname, '../../tests/acp-fault.fixture.mjs');
const cliEntrypoint = join(import.meta.dirname, '../src/cli.js');

function shellQuote(value: string): string {
  return "'" + value.replaceAll("'", "'\\''") + "'";
}

function assertProcessGone(pid: number, label: string): void {
  assert.throws(
    () => {
      process.kill(pid, 0);
    },
    (error: unknown) => error instanceof Error && 'code' in error && error.code === 'ESRCH',
    label + ' (pid ' + String(pid) + ') must be dead with ESRCH',
  );
}

async function runCli(
  args: string[],
  env: NodeJS.ProcessEnv,
): Promise<{ code: number | null; stdout: string; stderr: string }> {
  const child = spawn(process.execPath, [cliEntrypoint, ...args], {
    env,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stdout = '';
  let stderr = '';
  child.stdout.on('data', chunk => { stdout += String(chunk); });
  child.stderr.on('data', chunk => { stderr += String(chunk); });
  const [code] = await once(child, 'close') as [number | null];
  return { code, stdout, stderr };
}

function isAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error instanceof Error && 'code' in error && error.code === 'EPERM';
  }
}

function forceKill(pid: number | null | undefined): void {
  if (!pid || pid <= 1 || pid === process.pid) return;
  try {
    if (process.platform !== 'win32') process.kill(-pid, 'SIGKILL');
  } catch {
    // Process group already gone.
  }
  try {
    process.kill(pid, 'SIGKILL');
  } catch {
    // Process already gone.
  }
}

function readRecordedPids(file: string): { rootPid?: number; grandchildPid?: number } {
  if (!existsSync(file)) return {};
  try {
    return JSON.parse(readFileSync(file, 'utf8')) as { rootPid?: number; grandchildPid?: number };
  } catch {
    return {};
  }
}

function sandbox(t: { after: (fn: () => void) => void }) {
  const dir = mkdtempSync(join(tmpdir(), 'call-cli-runner-test-'));
  const cwd = join(dir, 'project');
  mkdirSync(cwd);
  const store = new Store(join(dir, 'state.sqlite3'));
  t.after(() => {
    store.dispose();
    rmSync(dir, { recursive: true, force: true });
  });
  return { dir, cwd, store };
}

function createAdoptedTask(
  store: Store,
  cwd: string,
  tier: Tier = 'T1_live_steer',
  access: Task['access'] = 'read',
): Task {
  const reserved = store.reserve({
    scene: 'check',
    member: 'fault-test',
    model: null,
    effort: null,
    mode: null,
    cwd,
    access,
    tier,
    prompt: 'Run fault regression',
    before: JSON.stringify(takeSnapshot(cwd)),
    parent: null,
    round: 1,
  });
  return store.adopt(reserved.id, process.pid);
}

function memberForSession(id: string, tier: Tier, open: (options: OpenOptions) => Promise<ManagedSession>): Member {
  const runtime: ManagedRuntime = {
    id,
    tier,
    installation: async () => ({ kind: 'installed', version: '1.0.0' }),
    open,
    listModels: async () => [],
  };
  return { id, runtime, tier, refs: {} };
}

function acpMember(profile: AcpProfile, argv: string[]): Member {
  return memberForSession(profile.id, profile.tier, async options => {
    const session = new AcpSession(profile, options, argv);
    try {
      await session.initialize();
      return session;
    } catch (error) {
      await session.dispose();
      throw error;
    }
  });
}

async function waitForFile(file: string, timeoutMs = 4000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (existsSync(file)) return;
    await delay(20);
  }
  throw new Error('Timed out waiting for fixture state file: ' + file);
}

test('P1-1: runTask reaps SIGTERM-ignoring grandchild MCP server and confirms shutdown', async t => {
  const { dir, cwd, store } = sandbox(t);
  const stateFile = join(dir, 'grandchild.json');
  t.after(() => {
    const { rootPid, grandchildPid } = readRecordedPids(stateFile);
    forceKill(grandchildPid);
    forceKill(rootPid);
  });

  const profile: AcpProfile = {
    id: 'fault-grandchild',
    binary: process.execPath,
    tier: 'T1_live_steer',
    args: () => [faultFixture, 'grandchild', stateFile],
    wireOptions: { stdinGraceMs: 80, termGraceMs: 120, killGraceMs: 1000, pollMs: 15 },
  };
  const member = acpMember(profile, [faultFixture, 'grandchild', stateFile]);
  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'write');

  const finished = await runTask(store, task, process.env, false, undefined, {
    registry: { get: () => member },
  });

  const { rootPid, grandchildPid } = readRecordedPids(stateFile);
  assert.ok(rootPid && rootPid > 1, 'root pid should be recorded');
  assert.ok(grandchildPid && grandchildPid > 1, 'grandchild pid should be recorded');
  assert.equal(isAlive(rootPid), false, 'root process must be dead after runTask');
  assert.equal(isAlive(grandchildPid), false, 'grandchild process must be dead after runTask');
  assert.equal(finished.status, 'completed');
  assert.equal(finished.shutdown_confirmed, 1);
  assert.match(finished.response ?? '', /grandchild spawned/);
});

test('P1-1: Wire.close rejects on unconfirmed shutdown and runner persists shutdown_confirmed=0', async t => {
  const { cwd, store } = sandbox(t);
  const wire = new Wire(
    process.execPath,
    ['-e', 'setTimeout(() => {}, 2000)'],
    cwd,
    process.env,
    () => {},
    () => {},
    {
      stdinGraceMs: 20,
      termGraceMs: 20,
      killGraceMs: 40,
      pollMs: 10,
      // Simulate a process group that refuses to disappear on kill(-pid, 0) checks.
      signalTarget: (target, sig) => {
        if (sig === 0) return;
        process.kill(target, sig);
      },
    },
  );
  await assert.rejects(() => wire.close(), /shutdown could not be confirmed/i);

  const member = memberForSession('unconfirmed-dispose', 'T1_live_steer', async options => ({
    id: 'fake-session',
    tier: 'T1_live_steer',
    models: [],
    async prompt() {
      options.observe({ kind: 'text_delta', ts: Date.now(), text: 'done' });
      options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
    },
    async deliver() { return { landed: 'rejected', reason: 'not used' }; },
    async abort() {},
    async dispose() {
      throw new Error('Native process shutdown could not be confirmed');
    },
  }));

  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'write');
  const finished = await runTask(store, task, process.env, false, undefined, {
    registry: { get: () => member },
  });
  assert.equal(finished.shutdown_confirmed, 0);
  assert.equal(finished.status, 'failed');
  assert.match(finished.error ?? '', /shutdown could not be confirmed/i);
  assert.throws(() => store.release(finished.id, row => closeReport(store, row)), /no confirmed shutdown/);
});

test('P1-2: hung ACP ignoring session/cancel still runs dispose, kills process tree, and preserves abandoned', async t => {
  const { dir, cwd, store } = sandbox(t);
  const stateFile = join(dir, 'hung.json');
  t.after(() => {
    const { rootPid, grandchildPid } = readRecordedPids(stateFile);
    forceKill(grandchildPid);
    forceKill(rootPid);
  });

  const profile: AcpProfile = {
    id: 'fault-hung',
    binary: process.execPath,
    tier: 'T1_live_steer',
    args: () => [faultFixture, 'ignore-cancel', stateFile],
    abortTimeoutMs: 120,
    wireOptions: { stdinGraceMs: 80, termGraceMs: 150, killGraceMs: 1000, pollMs: 15 },
  };
  const member = acpMember(profile, [faultFixture, 'ignore-cancel', stateFile]);
  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'write');

  const running = runTask(store, task, process.env, true, undefined, {
    registry: { get: () => member },
    deadlineMs: 10_000,
  });

  await waitForFile(stateFile);
  // Wait until grandchild is also written once session/prompt starts.
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline && !readRecordedPids(stateFile).grandchildPid) {
    await delay(20);
  }
  const { rootPid, grandchildPid } = readRecordedPids(stateFile);
  assert.ok(rootPid && isAlive(rootPid), 'hung root process should be alive before close_requested');
  assert.ok(grandchildPid && isAlive(grandchildPid), 'grandchild process should be alive before close_requested');

  store.requestClose(task.id);
  const finished = await running;

  assert.equal(finished.status, 'abandoned', 'secondary abort timeout error must not overwrite abandoned status');
  assert.equal(finished.shutdown_confirmed, 1, 'dispose must run and confirm process tree shutdown');
  assert.match(finished.error ?? '', /ACP cancellation was not observed/);
  assert.equal(isAlive(rootPid), false, 'hung root process must be killed by dispose');
  assert.equal(isAlive(grandchildPid), false, 'hung grandchild process must be killed by dispose');
});

test('P2-1: rejected T2 intervene does not set initialSettled early or kill active initial turn', async t => {
  const { cwd, store } = sandbox(t);
  const profile: AcpProfile = {
    id: 'fault-t2-no-load',
    binary: process.execPath,
    tier: 'T2_cancel_resume',
    args: () => [faultFixture, 't2-no-load'],
    wireOptions: { stdinGraceMs: 80, termGraceMs: 150, killGraceMs: 1000, pollMs: 15 },
  };
  const member = acpMember(profile, [faultFixture, 't2-no-load']);
  const task = createAdoptedTask(store, cwd, 'T2_cancel_resume', 'read');

  const running = runTask(store, task, process.env, true, undefined, {
    registry: { get: () => member },
    deadlineMs: 10_000,
  });

  // Wait until the initial prompt has emitted its first chunk and is still mid-turn.
  const deadline = Date.now() + 3000;
  while (Date.now() < deadline && !store.events(task.id).some(row => row.event.kind === 'text_delta')) {
    await delay(15);
  }

  store.accept('cmd_t2_reject', task.id, 'intervene', 'Switch task now', null, null);
  const finished = await running;

  assert.equal(finished.status, 'completed');
  assert.equal(finished.shutdown_confirmed, 1);
  assert.equal(finished.response, 'initial-part-1 initial-part-2');
  const cmd = store.command('cmd_t2_reject');
  assert.equal(cmd?.status, 'rejected');
  assert.match(cmd?.error ?? '', /loadSession unavailable/);
});

test('P2-2 & P2-3: pending question without trailing newline is detected on turn_done and expires explicitly', async t => {
  const { cwd, store } = sandbox(t);

  // Unit check for P2-3 on Pulse directly.
  const pulse = new Pulse(1000);
  pulse.apply({ kind: 'text_delta', ts: 1001, text: 'Intro line\nCALLCLI_QUESTION:' }, 1);
  pulse.apply({ kind: 'text_delta', ts: 1002, text: ' continue?' }, 2);
  assert.deepEqual(pulse.questionIds(), []);
  pulse.apply({ kind: 'turn_done', ts: 1003, text: 'end_turn' }, 3);
  assert.equal(pulse.shape(1004), 'waiting_input');
  assert.deepEqual(pulse.questionIds(), ['q_3']);
  // Ensure tail buffer was cleared so subsequent text does not falsely re-trigger.
  pulse.apply({ kind: 'user_message', ts: 1005, id: 'q_3', input_id: 'ans_1' }, 4);
  pulse.apply({ kind: 'text_delta', ts: 1006, text: 'All done.' }, 5);
  pulse.apply({ kind: 'turn_done', ts: 1007, text: 'end_turn' }, 6);
  assert.deepEqual(pulse.questionIds(), []);
  assert.notEqual(pulse.shape(1008), 'waiting_input');

  // End-to-end runner check for P2-2 + P2-3: no trailing newline question times out with question_wait_expired.
  const profile: AcpProfile = {
    id: 'fault-question',
    binary: process.execPath,
    tier: 'T1_live_steer',
    args: () => [faultFixture, 'question-no-newline'],
    wireOptions: { stdinGraceMs: 80, termGraceMs: 150, killGraceMs: 1000, pollMs: 15 },
  };
  const member = acpMember(profile, [faultFixture, 'question-no-newline']);
  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');

  const finished = await runTask(store, task, process.env, true, undefined, {
    registry: { get: () => member },
    questionWaitMs: 60,
    deadlineMs: 10_000,
  });

  assert.equal(finished.status, 'failed');
  assert.equal(finished.shutdown_confirmed, 1);
  assert.match(finished.error ?? '', /question_wait_expired/);
  const report = store.release(finished.id, row => closeReport(store, row));
  assert.equal(report.status, 'failed');
  assert.match(report.error ?? '', /question_wait_expired/);
});

test('P1-new: independent __runner completes SIGTERM->SIGKILL escalation for detached SIGTERM-ignoring grandchild', {
  skip: process.platform === 'win32',
}, async () => {
  const dir = mkdtempSync(join(tmpdir(), 'call-cli-e2e-detached-'));
  const cwd = join(dir, 'project');
  const binDir = join(dir, 'bin');
  const cfgDir = join(dir, 'config');
  const dbPath = join(dir, 'state.sqlite3');
  const stateFile = join(dir, 'detached-grandchild.json');
  mkdirSync(cwd, { recursive: true });
  mkdirSync(binDir, { recursive: true });
  mkdirSync(cfgDir, { recursive: true });

  const shimPath = join(binDir, 'hermes');
  writeFileSync(shimPath, [
    '#!/bin/sh',
    'if [ "$1" = "--version" ]; then',
    '  echo "hermes 1.0.0"',
    '  exit 0',
    'fi',
    'exec ' + [process.execPath, faultFixture, 'detached-grandchild', stateFile].map(shellQuote).join(' '),
    '',
  ].join('\n'));
  chmodSync(shimPath, 0o755);

  const cleanEnv: NodeJS.ProcessEnv = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => !HOST_SESSION_VARS.test(name) && !name.startsWith('CALL_CLI_')),
  );
  cleanEnv.PATH = binDir + delimiter + (cleanEnv.PATH ?? '');
  cleanEnv.HOME = dir;
  cleanEnv.CALL_CLI_DB = dbPath;
  cleanEnv.CALL_CLI_CONFIG_DIR = cfgDir;

  let runnerPid: number | undefined;
  let store: Store | undefined;
  try {
    const started = await runCli(
      ['start', 'work', cwd, 'Run detached grandchild E2E', '--to', 'hermes', '--allow-dirty', '--json'],
      cleanEnv,
    );
    assert.equal(started.code, 0, 'cli start failed: ' + started.stderr + ' ' + started.stdout);
    const launch = JSON.parse(started.stdout) as { task_id: string; runner_pid: number };
    assert.ok(launch.task_id, 'task_id should be returned');
    assert.ok(launch.runner_pid > 1, 'runner_pid should be returned');
    runnerPid = launch.runner_pid;

    // Wait for the independent detached __runner process to finish and exit on its own.
    const waitDeadline = Date.now() + 12_000;
    while (Date.now() < waitDeadline && isAlive(runnerPid)) {
      await delay(40);
    }
    assert.equal(isAlive(runnerPid), false, 'independent __runner should exit after Wire.close() finishes');

    const { rootPid, grandchildPid } = readRecordedPids(stateFile);
    assert.ok(rootPid && rootPid > 1, 'fixture root pid must be recorded');
    assert.ok(grandchildPid && grandchildPid > 1, 'detached grandchild pid must be recorded');
    assertProcessGone(rootPid, 'fixture root process');
    assertProcessGone(grandchildPid, 'detached SIGTERM-ignoring grandchild process');

    store = new Store(dbPath);
    const persisted = store.task(launch.task_id);
    assert.equal(persisted.status, 'completed', 'task must not stay stuck in running');
    assert.equal(persisted.shutdown_confirmed, 1, 'shutdown_confirmed must be 1');
    assert.match(persisted.response ?? '', /detached grandchild spawned/);

    const closed = await runCli(['close', launch.task_id, '--json'], cleanEnv);
    assert.equal(closed.code, 0, 'cli close failed: ' + closed.stderr + ' ' + closed.stdout);
    const closeResult = JSON.parse(closed.stdout) as { status: string; guard: { shutdown_confirmed: boolean } };
    assert.equal(closeResult.status, 'completed');
    assert.equal(closeResult.guard.shutdown_confirmed, true);

    const writerCount = Number(store.db.prepare('SELECT COUNT(*) AS count FROM writers').get()?.count ?? -1);
    assert.equal(writerCount, 0, 'writers lock table must be empty after close');
  } finally {
    const { rootPid, grandchildPid } = readRecordedPids(stateFile);
    forceKill(grandchildPid);
    forceKill(rootPid);
    forceKill(runnerPid);
    store?.dispose();
    rmSync(dir, { recursive: true, force: true });
  }
});

test('P2-new: final workspace.close() reconcile emits cwd_write before stopping blocks observe', async t => {
  const { cwd, store } = sandbox(t);
  let capturedObserve: OpenOptions['observe'] | undefined;
  const member = memberForSession('late-write-member', 'T1_live_steer', async options => {
    capturedObserve = options.observe;
    return {
      id: 'late-write-session',
      tier: 'T1_live_steer',
      models: [],
      async prompt() {
        // Write right before prompt settles so neither fs.watch debounce (70ms) nor periodic sample (1500ms) fires first.
        writeFileSync(join(cwd, 'late-write.txt'), 'written-right-before-exit');
        options.observe({ kind: 'text_delta', ts: Date.now(), text: 'wrote late file' });
        options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
      },
      async deliver() { return { landed: 'rejected', reason: 'not used' }; },
      async abort() {},
      async dispose() {},
    };
  });

  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'write');
  const finished = await runTask(store, task, process.env, false, undefined, {
    registry: { get: () => member },
  });

  assert.equal(finished.status, 'completed');
  assert.equal(finished.shutdown_confirmed, 1);
  const events = store.events(task.id);
  assert.ok(
    events.some(row => row.event.kind === 'cwd_write' && row.event.target === 'late-write.txt'),
    'final workspace.close() reconcile must persist cwd_write for late-write.txt',
  );

  // Confirm stopping is set after workspace.close(), so stray post-finish observations are ignored.
  const countBefore = store.events(task.id).length;
  capturedObserve?.({ kind: 'cwd_write', ts: Date.now(), target: 'stray-after-close.txt' });
  assert.equal(store.events(task.id).length, countBefore);
});
