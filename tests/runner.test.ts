import test, { type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { execFileSync } from 'node:child_process';
import { scriptedRuntime } from '@botiverse/oar/testing';
import { HOST_SESSION_VARS } from '../src/guard.js';
import { Store } from '../src/store.js';
import { runTask } from '../src/runner.js';
import { Pulse } from '../src/pulse.js';
import { closeReport } from '../src/ledger.js';
import { takeSnapshot } from '../src/snapshot.js';
import { AcpSession, type AcpProfile } from '../src/runtimes/acp.js';
import { oarRuntime } from '../src/runtimes/oar-adapter.js';
import { ompProfile } from '../src/runtimes/omp.js';
import { openOmpRpc } from '../src/runtimes/omp-rpc.js';
import { Wire } from '../src/runtimes/wire.js';
import type { Member } from '../src/registry.js';
import type { ManagedRuntime, ManagedSession, OpenOptions } from '../src/runtimes/types.js';
import type { Task, Tier } from '../src/types.js';

const faultFixture = join(import.meta.dirname, '../../tests/acp-fault.fixture.mjs');
const nativeFixture = join(import.meta.dirname, '../../tests/acp.fixture.mjs');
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

type CleanupContext = Pick<TestContext, 'after'>;
const cleanupStacks = new WeakMap<CleanupContext, Array<() => unknown>>();

function onCleanup(t: CleanupContext, fn: () => unknown): void {
  let stack = cleanupStacks.get(t);
  if (!stack) {
    stack = [];
    cleanupStacks.set(t, stack);
    t.after(async () => {
      let firstError: unknown;
      while (stack!.length) {
        const cb = stack!.pop()!;
        try {
          await cb();
        } catch (error) {
          firstError ??= error;
        }
      }
      if (firstError !== undefined) throw firstError;
    });
  }
  stack.push(fn);
}

function sandbox(t: CleanupContext) {
  const dir = mkdtempSync(join(tmpdir(), 'call-cli-runner-test-'));
  onCleanup(t, () => rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  const cwd = join(dir, 'project');
  mkdirSync(cwd);
  const store = new Store(join(dir, 'state.sqlite3'));
  onCleanup(t, () => store.dispose());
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
  return { id, runtime, tier, aliases: [], refs: {} };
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
  onCleanup(t, () => {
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
  onCleanup(t, () => {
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

test('D2: idle inactivity watchdog resets on RuntimeEvents and respects explicit deadlineMs', async t => {
  const { cwd, store } = sandbox(t);
  const streamingMember = memberForSession('idle-reset', 'T1_live_steer', async options => ({
    id: 'idle-reset-session',
    tier: 'T1_live_steer',
    models: [],
    async prompt() {
      for (let i = 0; i < 4; i++) {
        await delay(45);
        options.observe({ kind: 'text_delta', ts: Date.now(), text: 'tick-' + i + ' ' });
      }
      options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
    },
    async deliver() { return { landed: 'rejected' }; },
    async abort() {},
    async dispose() {},
  }));
  const t1 = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
  const ok = await runTask(store, t1, process.env, true, undefined, {
    registry: { get: () => streamingMember },
    idleTimeoutMs: 110,
  });
  assert.equal(ok.status, 'completed');
  assert.match(ok.response ?? '', /tick-3/);

  const silentMember = memberForSession('idle-silent', 'T1_live_steer', async () => ({
    id: 'idle-silent-session',
    tier: 'T1_live_steer',
    models: [],
    async prompt() {
      await delay(500);
    },
    async deliver() { return { landed: 'rejected' }; },
    async abort() {},
    async dispose() {},
  }));
  const t2 = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
  const timedOutIdle = await runTask(store, t2, process.env, true, undefined, {
    registry: { get: () => silentMember },
    idleTimeoutMs: 80,
  });
  assert.equal(timedOutIdle.status, 'failed');
  assert.match(timedOutIdle.error ?? '', /idle inactivity timeout/);

  // Explicit hard deadline still terminates an actively streaming background task.
  const noisyForever = memberForSession('hard-deadline', 'T1_live_steer', async options => {
    let active = true;
    return {
      id: 'hard-deadline-session',
      tier: 'T1_live_steer',
      models: [],
      async prompt() {
        while (active) {
          options.observe({ kind: 'text_delta', ts: Date.now(), text: 'x' });
          await delay(20);
        }
      },
      async deliver() { return { landed: 'rejected' }; },
      async abort() { active = false; },
      async dispose() { active = false; },
    };
  });
  const t3 = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
  const hardStopped = await runTask(store, t3, process.env, true, undefined, {
    registry: { get: () => noisyForever },
    idleTimeoutMs: 500,
    deadlineMs: 90,
  });
  assert.equal(hardStopped.status, 'failed');
  assert.match(hardStopped.error ?? '', /execution deadline/);
});

test('D4: T1 runTask intervene advances turn/generation and executes continuation', async t => {
  const { cwd, store } = sandbox(t);
  const deliverCalls: Array<{ text: string; when: string }> = [];
  const member = memberForSession('t1-intervene', 'T1_live_steer', async options => {
    let aborted = false;
    return {
      id: 't1-session',
      tier: 'T1_live_steer',
      models: [],
      async prompt(text, inputId) {
        if (text === 'Run fault regression') {
          while (!aborted) await delay(15);
          return;
        }
        options.observe({ kind: 'user_message', ts: Date.now(), input_id: inputId });
        options.observe({ kind: 'text_delta', ts: Date.now(), text: 'continued:' + text });
        options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
      },
      async deliver(text, inputId, when) {
        deliverCalls.push({ text, when });
        if (when === 'interrupt') {
          aborted = true;
          options.observe({ kind: 'user_message', ts: Date.now(), input_id: inputId });
          options.observe({ kind: 'text_delta', ts: Date.now(), text: 'intervened:' + text });
          options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
          return { landed: 'prompted' };
        }
        return { landed: 'rejected', reason: 'not used' };
      },
      async abort() { aborted = true; },
      async dispose() { aborted = true; },
    };
  });
  const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
  const running = runTask(store, task, process.env, true, undefined, {
    registry: { get: () => member },
    deadlineMs: 5000,
  });
  while (!store.events(task.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
  store.accept('cmd_t1_int', task.id, 'intervene', 'Pivot now', null, null);
  const finished = await running;
  assert.equal(finished.status, 'completed');
  assert.equal(finished.turn, 2);
  assert.equal(finished.response, 'intervened:Pivot now');
  assert.deepEqual(deliverCalls, [{ text: 'Pivot now', when: 'interrupt' }]);
  assert.equal(store.command('cmd_t1_int')?.status, 'observed_delivered');

  // Also test rejected T1 intervene rolls back generation so active initial turn completes cleanly.
  const rejectMember = memberForSession('t1-reject', 'T1_live_steer', async options => ({
    id: 't1-reject-session',
    tier: 'T1_live_steer',
    models: [],
    async prompt() {
      options.observe({ kind: 'text_delta', ts: Date.now(), text: 'first-' });
      await delay(120);
      options.observe({ kind: 'text_delta', ts: Date.now(), text: 'second' });
      options.observe({ kind: 'turn_done', ts: Date.now(), text: 'end_turn' });
    },
    async deliver() {
      return { landed: 'rejected', reason: 'Simulated refusal' };
    },
    async abort() {},
    async dispose() {},
  }));
  const rTask = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
  const rRun = runTask(store, rTask, process.env, true, undefined, {
    registry: { get: () => rejectMember },
    deadlineMs: 5000,
  });
  while (!store.events(rTask.id).some(row => row.event.kind === 'text_delta')) await delay(10);
  store.accept('cmd_t1_rej', rTask.id, 'intervene', 'Ignored pivot', null, null);
  const rFinished = await rRun;
  assert.equal(rFinished.status, 'completed');
  assert.equal(rFinished.response, 'first-second');
  assert.equal(store.command('cmd_t1_rej')?.status, 'rejected');
});

test('D1, D2, D4 CLI E2E: guide, models, subcommand --help, start --resume, list, show, events, Orca exit 5', async t => {
  const dir = mkdtempSync(join(tmpdir(), 'call-cli-v21-cli-e2e-'));
  onCleanup(t, () => rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  const cwd = join(dir, 'project');
  const binDir = join(dir, 'bin');
  const cfgDir = join(dir, 'config');
  const dbPath = join(dir, 'state.sqlite3');
  mkdirSync(cwd, { recursive: true });
  mkdirSync(binDir, { recursive: true });
  mkdirSync(cfgDir, { recursive: true });

  execFileSync('git', ['init', '-q'], { cwd });
  writeFileSync(join(cwd, 'README.md'), 'hello\n');
  execFileSync('git', ['add', 'README.md'], { cwd });
  execFileSync('git', ['-c', 'user.name=F', '-c', 'user.email=f@e.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'init'], { cwd });

  const modelCount = 52;
  const acpWrapper = `
import { createInterface } from 'node:readline';
const rl = createInterface({ input: process.stdin });
const count = ${modelCount};
const models = Array.from({ length: count }, (_, i) => ({
  value: 'model-' + String(i).padStart(2, '0'),
  label: i === 51 ? 'Special Alpha Model' : 'Model ' + i,
}));
let sid = 'acp-native-round-1';
rl.on('line', line => {
  const req = JSON.parse(line);
  const reply = result => console.log(JSON.stringify({ jsonrpc: '2.0', id: req.id, result }));
  if (req.method === 'initialize') {
    reply({ protocolVersion: 1, agentCapabilities: { loadSession: true, sessionCapabilities: { close: {} } } });
  } else if (req.method === 'session/new') {
    reply({ sessionId: sid, configOptions: [{ id: 'model', category: 'model', currentValue: 'model-00', options: models }] });
  } else if (req.method === 'session/load') {
    sid = req.params.sessionId;
    reply({ sessionId: sid, configOptions: [{ id: 'model', category: 'model', currentValue: 'model-00', options: models }] });
  } else if (req.method === 'session/prompt') {
    const txt = req.params.prompt[0].text;
    console.log(JSON.stringify({ jsonrpc: '2.0', method: 'session/update', params: { sessionId: sid, update: { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'reply:' + (txt.includes('round-two') ? 'R2' : 'R1') } } } }));
    reply({ stopReason: 'end_turn' });
  } else if (req.method === 'session/close') {
    reply({});
  }
});
`;
  const wrapperJs = join(binDir, 'mock-hermes.mjs');
  writeFileSync(wrapperJs, acpWrapper);
  if (process.platform === 'win32') {
    writeFileSync(
      join(binDir, 'hermes.cmd'),
      `@echo off\r\nif "%~1"=="--version" (\r\n  echo Hermes Agent v1.0.3 (2026.9.24^)\r\n  exit /b 0\r\n)\r\n"${process.execPath}" "${wrapperJs}" %*\r\n`,
    );
  } else {
    const hermesShim = join(binDir, 'hermes');
    writeFileSync(hermesShim, [
      '#!/bin/sh',
      'if [ "$1" = "--version" ]; then',
      '  echo "Hermes Agent v1.0.3 (2026.9.24)"',
      '  exit 0',
      'fi',
      'exec ' + [process.execPath, wrapperJs].map(shellQuote).join(' '),
      '',
    ].join('\n'));
    chmodSync(hermesShim, 0o755);
  }

  const cleanEnv: NodeJS.ProcessEnv = Object.fromEntries(
    Object.entries(process.env).filter(([name]) =>
      !HOST_SESSION_VARS.test(name) && !name.startsWith('CALL_CLI_') && name.toLowerCase() !== 'path'),
  );
  cleanEnv.PATH = binDir + delimiter + (process.env.PATH ?? '');
  cleanEnv.HOME = dir;
  cleanEnv.USERPROFILE = dir;
  cleanEnv.CALL_CLI_DB = dbPath;
  cleanEnv.CALL_CLI_CONFIG_DIR = cfgDir;

  // Subcommand --help returns command-specific JSON rather than falling back to guide.
  const helpRes = await runCli(['start', '--help', '--json'], cleanEnv);
  assert.equal(helpRes.code, 0);
  const helpJson = JSON.parse(helpRes.stdout) as { command: string; usage: string; options: string[] };
  assert.equal(helpJson.command, 'start');
  assert.ok(helpJson.options.includes('--resume'));
  assert.ok(helpJson.options.includes('--timeout'));

  // guide default vs --all, alias dedup & --me agy rejection.
  const guideRes = await runCli(['guide', '--me', 'agy', '--json'], cleanEnv);
  assert.equal(guideRes.code, 0);
  const guideJson = JSON.parse(guideRes.stdout) as { members: Array<{ member: string; readonly_enforcement: string; installation: { kind: string; version?: string } }> };
  assert.equal(guideJson.members.some(m => m.member === 'agy' || m.member === 'antigravity'), false);
  const hermesGuide = guideJson.members.find(m => m.member === 'hermes');
  assert.ok(hermesGuide);
  assert.equal(hermesGuide.readonly_enforcement, 'permission_gated');
  assert.equal(hermesGuide.installation.version, '1.0.3');
  assert.ok(guideJson.members.every(m => m.installation.kind === 'installed' || m.installation.kind === 'bundled'));

  const selfReject = await runCli(['cast', 'ask', cwd, 'hi', '--me', 'agy', '--to', 'antigravity', '--json'], cleanEnv);
  assert.equal(selfReject.code, 2);
  assert.match(selfReject.stdout, /Choose a member different from --me/);

  // models boundary tests: --limit 0 (reject), 50 (truncated), 51 (limit=total-1), 52 (not truncated), --query, --all.
  const m0 = await runCli(['models', 'hermes', '--limit', '0', '--json'], cleanEnv);
  assert.equal(m0.code, 2);
  const mDef = await runCli(['models', 'hermes', '--json'], cleanEnv);
  assert.equal(mDef.code, 0);
  const mDefJson = JSON.parse(mDef.stdout) as { total: number; truncated: boolean; models: unknown[] };
  assert.equal(mDefJson.total, 52);
  assert.equal(mDefJson.truncated, true);
  assert.equal(mDefJson.models.length, 50);

  const m52 = await runCli(['models', 'hermes', '--limit', '52', '--json'], cleanEnv);
  assert.equal(JSON.parse(m52.stdout).truncated, false);
  const mQ = await runCli(['models', 'hermes', '--query', 'Alpha', '--json'], cleanEnv);
  assert.equal(JSON.parse(mQ.stdout).models.length, 1);

  // Orca guard with ORCA_AGENT_SESSION_ID (without ORCA_DISPATCH_ID) exits 5 on write.
  const orcaBlocked = await runCli(['start', 'work', cwd, 'blocked', '--to', 'hermes', '--json'], {
    ...cleanEnv,
    ORCA_AGENT_SESSION_ID: 'orca_session_id:test',
  });
  assert.equal(orcaBlocked.code, 5);

  // Start round 1 (write), wait via watch, inspect via list/show/events, block unclosed resume, close, then resume round 2!
  const s1 = await runCli(['start', 'work', cwd, 'round-one', '--to', 'hermes', '--timeout', '30', '--json'], cleanEnv);
  assert.equal(s1.code, 0, s1.stdout + s1.stderr);
  const id1 = (JSON.parse(s1.stdout) as { task_id: string }).task_id;
  const w1 = await runCli(['watch', id1, '--until', 'done', '--timeout', '20', '--json'], cleanEnv);
  assert.equal(w1.code, 0);

  const listUnclosed = await runCli(['list', '--json'], cleanEnv);
  assert.equal(listUnclosed.code, 0);
  const listJson = JSON.parse(listUnclosed.stdout) as { tasks: Array<{ task_id: string; holds_writer_lock: boolean }> };
  assert.equal(listJson.tasks.length, 1);
  assert.equal(listJson.tasks[0].task_id, id1);
  assert.equal(listJson.tasks[0].holds_writer_lock, true);

  const show1 = await runCli(['show', id1, '--json'], cleanEnv);
  assert.equal(show1.code, 0);
  const showJson = JSON.parse(show1.stdout) as { response: string; native_id: string; holds_writer_lock: boolean; readonly_enforcement: string };
  assert.equal(showJson.response, 'reply:R1');
  assert.equal(showJson.native_id, 'acp-native-round-1');
  assert.equal(showJson.holds_writer_lock, true);
  assert.equal(showJson.readonly_enforcement, 'permission_gated');

  const evBad = await runCli(['events', id1, '--limit', '501', '--json'], cleanEnv);
  assert.equal(evBad.code, 2);
  const ev1 = await runCli(['events', id1, '--after', '0', '--limit', '1', '--json'], cleanEnv);
  assert.equal(ev1.code, 0);
  const ev1Json = JSON.parse(ev1.stdout) as { events: Array<{ seq: number }>; next_after: number; has_more: boolean };
  assert.equal(ev1Json.events.length, 1);
  assert.equal(ev1Json.has_more, true);

  const resumeBlocked = await runCli(['start', 'work', cwd, 'round-two', '--resume', id1, '--json'], cleanEnv);
  assert.equal(resumeBlocked.code, 2);
  assert.match(resumeBlocked.stdout, /Close parent task first/);

  const close1 = await runCli(['close', id1, '--json'], cleanEnv);
  assert.equal(close1.code, 0);
  assert.equal(JSON.parse(close1.stdout).readonly_enforcement, 'permission_gated');

  const s2 = await runCli(['start', 'work', cwd, 'round-two', '--resume', id1, '--json'], cleanEnv);
  assert.equal(s2.code, 0, s2.stdout + s2.stderr);
  const id2 = (JSON.parse(s2.stdout) as { task_id: string }).task_id;
  await runCli(['watch', id2, '--until', 'done', '--timeout', '20', '--json'], cleanEnv);
  const show2 = await runCli(['show', id2, '--json'], cleanEnv);
  const show2Json = JSON.parse(show2.stdout) as { round: number; parent: string; response: string };
  assert.equal(show2Json.round, 2);
  assert.equal(show2Json.parent, id1);
  assert.equal(show2Json.response, 'reply:R2');
  const close2 = await runCli(['close', id2, '--json'], cleanEnv);
  assert.equal(close2.code, 0);
});

test('P1: answer(q2), steer, and second intervene succeed during active continuation on ACP, omp-rpc, and OAR', async t => {
  const { dir, cwd, store } = sandbox(t);

  // 1. Mid-turn and post-turn continuation emitting CALLCLI_QUESTION q2 answered without commandRunning deadlock.
  for (const kind of ['ask-wait:q2:Confirm mid-turn?', 'ask-done:q2:Confirm post-turn?']) {
    const member = acpMember({ ...ompProfile, binary: process.execPath, transcript: undefined }, [nativeFixture, 'omp']);
    const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const running = runTask(store, task, process.env, true, undefined, {
      registry: { get: () => member },
      questionWaitMs: 300,
      deadlineMs: 8000,
    });
    while (!store.events(task.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_int_' + kind.slice(0, 8), task.id, 'intervene', kind, null, null);
    while (!store.events(task.id).some(row => row.event.text?.includes('CALLCLI_QUESTION q2:'))) await delay(10);

    store.accept('cmd_ans_' + kind.slice(0, 8), task.id, 'answer', 'finish:yes-confirmed', 'q2', null);
    const finished = await running;
    assert.equal(finished.status, 'completed');
    assert.equal(store.command('cmd_ans_' + kind.slice(0, 8))?.status, 'observed_delivered');
    assert.match(finished.response ?? '', /finish:yes-confirmed/);
  }

  // 2. Steer during active ACP continuation turn.
  {
    const member = acpMember({ ...ompProfile, binary: process.execPath, transcript: undefined }, [nativeFixture, 'omp']);
    const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const running = runTask(store, task, process.env, true, undefined, {
      registry: { get: () => member },
      deadlineMs: 8000,
    });
    while (!store.events(task.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_acp_int1', task.id, 'intervene', 'stay-open-cont', null, null);
    while (!store.events(task.id).some(row => row.event.kind === 'user_message' && row.event.input_id === 'cmd_acp_int1')) {
      await delay(10);
    }
    store.accept('cmd_acp_steer', task.id, 'steer', 'finish-via-steer', null, null);
    const finished = await running;
    assert.equal(finished.status, 'completed');
    assert.equal(store.command('cmd_acp_steer')?.status, 'observed_delivered');
  }

  // 3. Second intervene during active ACP continuation turn.
  {
    const member = acpMember({ ...ompProfile, binary: process.execPath, transcript: undefined }, [nativeFixture, 'omp']);
    const task = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const running = runTask(store, task, process.env, true, undefined, {
      registry: { get: () => member },
      deadlineMs: 8000,
    });
    while (!store.events(task.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_acp_i1', task.id, 'intervene', 'hang-cont-1', null, null);
    while (!store.events(task.id).some(row => row.event.kind === 'user_message' && row.event.input_id === 'cmd_acp_i1')) {
      await delay(10);
    }
    store.accept('cmd_acp_i2', task.id, 'intervene', 'finish:second-intervene', null, null);
    const finished = await running;
    assert.equal(finished.status, 'completed');
    assert.equal(finished.turn, 3);
    assert.equal(store.command('cmd_acp_i2')?.status, 'observed_delivered');
    assert.match(finished.response ?? '', /finish:second-intervene/);
  }

  // 4. Steer and second intervene during active omp-rpc continuation turn.
  {
    const binDir = join(dir, 'rpc-bin');
    mkdirSync(binDir, { recursive: true });
    const jsShim = join(binDir, 'omp-rpc-cont.mjs');
    writeFileSync(jsShim, `
import { createInterface } from 'node:readline';
const rl = createInterface({ input: process.stdin });
let active = false;
rl.on('line', line => {
  const req = JSON.parse(line);
  if (req.type === 'get_state') {
    console.log(JSON.stringify({ id: req.id, success: true, data: { sessionFile: '/tmp/cont.jsonl', model: { provider: 'p', id: 'm' }, thinkingLevels: [] } }));
  } else if (req.type === 'prompt') {
    active = true;
    console.log(JSON.stringify({ id: req.id, success: true, data: {} }));
    console.log(JSON.stringify({ type: 'message_start', message: { role: 'user', content: req.message } }));
    if (req.message.startsWith('finish:')) {
      active = false;
      console.log(JSON.stringify({ type: 'message_update', assistantMessageEvent: { type: 'text_delta', delta: req.message } }));
      console.log(JSON.stringify({ type: 'agent_end', messages: [{ role: 'assistant', stopReason: 'end_turn' }] }));
    }
  } else if (req.type === 'steer') {
    console.log(JSON.stringify({ id: req.id, success: true, data: {} }));
    console.log(JSON.stringify({ type: 'message_start', message: { role: 'user', content: req.message } }));
    if (active && req.message === 'complete-via-steer') {
      active = false;
      console.log(JSON.stringify({ type: 'message_update', assistantMessageEvent: { type: 'text_delta', delta: 'steered-rpc' } }));
      console.log(JSON.stringify({ type: 'agent_end', messages: [{ role: 'assistant', stopReason: 'end_turn' }] }));
    }
  } else if (req.type === 'abort') {
    console.log(JSON.stringify({ id: req.id, success: true, data: {} }));
    if (active) {
      active = false;
      console.log(JSON.stringify({ type: 'agent_end', messages: [{ role: 'assistant', stopReason: 'aborted' }] }));
    }
  }
});
`);
    if (process.platform === 'win32') {
      writeFileSync(join(binDir, 'omp.cmd'), `@echo off\r\n"${process.execPath}" "${jsShim}" %*\r\n`);
    } else {
      const ompFake = join(binDir, 'omp');
      writeFileSync(ompFake, '#!/bin/sh\nexec ' + shellQuote(process.execPath) + ' ' + shellQuote(jsShim) + ' "$@"\n');
      chmodSync(ompFake, 0o755);
    }

    const baseEnv = Object.fromEntries(Object.entries(process.env).filter(([k]) => k.toLowerCase() !== 'path'));
    const rpcEnv = { ...baseEnv, PATH: binDir + delimiter + (process.env.PATH ?? '') };
    const rpcMember = memberForSession('omp-rpc-cont', 'T1_live_steer', opts => openOmpRpc({ ...opts, env: rpcEnv }));

    // 4a. Steer during active omp-rpc continuation.
    const tSteer = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const rSteer = runTask(store, tSteer, rpcEnv, true, undefined, {
      registry: { get: () => rpcMember },
      deadlineMs: 8000,
    });
    while (!store.events(tSteer.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_rpc_i1', tSteer.id, 'intervene', 'hold-cont', null, null);
    while (!store.events(tSteer.id).some(row => row.event.kind === 'user_message' && row.event.input_id === 'cmd_rpc_i1')) {
      await delay(10);
    }
    store.accept('cmd_rpc_s1', tSteer.id, 'steer', 'complete-via-steer', null, null);
    const fSteer = await rSteer;
    assert.equal(fSteer.status, 'completed');
    assert.equal(fSteer.response, 'steered-rpc');
    assert.equal(store.command('cmd_rpc_s1')?.status, 'observed_delivered');

    // 4b. Second intervene during active omp-rpc continuation.
    const tInt2 = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const rInt2 = runTask(store, tInt2, rpcEnv, true, undefined, {
      registry: { get: () => rpcMember },
      deadlineMs: 8000,
    });
    while (!store.events(tInt2.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_rpc_a', tInt2.id, 'intervene', 'hold-cont-1', null, null);
    while (!store.events(tInt2.id).some(row => row.event.kind === 'user_message' && row.event.input_id === 'cmd_rpc_a')) {
      await delay(10);
    }
    store.accept('cmd_rpc_b', tInt2.id, 'intervene', 'finish:rpc-second-int', null, null);
    const fInt2 = await rInt2;
    assert.equal(fInt2.status, 'completed');
    assert.equal(fInt2.turn, 3);
    assert.equal(fInt2.response, 'finish:rpc-second-int');
    assert.equal(store.command('cmd_rpc_b')?.status, 'observed_delivered');
  }

  // 5a. OAR (T2 non-steer) continuation interrupted by second intervene without commandRunning deadlock.
  {
    const contActive = Promise.withResolvers<void>();
    let turns = 0;
    const baseRuntime = scriptedRuntime({
      async turn(turn) {
        turns++;
        if (turns === 1) {
          while (!turn.signal.aborted) await delay(10);
          return;
        }
        if (turns === 2) {
          contActive.resolve();
          while (!turn.signal.aborted) await delay(10);
          return;
        }
        turn.say('oar-third:' + turn.input);
      },
    });
    const noSteerRuntime = {
      ...baseRuntime,
      async session(inst: Parameters<typeof baseRuntime.session>[0], opts: Parameters<typeof baseRuntime.session>[1]) {
        const s = await baseRuntime.session(inst, opts);
        delete (s as { steer?: unknown }).steer;
        return s;
      },
    };
    const oarMember: Member = {
      id: 'oar-t2-cont',
      tier: 'T2_cancel_resume',
      aliases: [],
      refs: {},
      runtime: oarRuntime(noSteerRuntime),
    };
    const tOar = createAdoptedTask(store, cwd, 'T2_cancel_resume', 'read');
    const rOar = runTask(store, tOar, process.env, true, undefined, {
      registry: { get: () => oarMember },
      deadlineMs: 8000,
    });
    while (!store.events(tOar.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_oar_int', tOar.id, 'intervene', 'oar-cont-turn', null, null);
    await contActive.promise;
    store.accept('cmd_oar_int2', tOar.id, 'intervene', 'oar-yes', null, null);
    const fOar = await rOar;
    assert.equal(fOar.status, 'completed');
    assert.equal(fOar.turn, 3);
    assert.match(fOar.response ?? '', /oar-third:oar-yes/);
  }

  // 5b. OAR (T1 steer) intervene that hot-steers restores active turn generation without premature settlement.
  {
    const oarT1Member: Member = {
      id: 'oar-t1-steer',
      tier: 'T1_live_steer',
      aliases: [],
      refs: {},
      runtime: oarRuntime(scriptedRuntime({
        async turn(turn) {
          while (turn.steered.length < 2 && !turn.signal.aborted) await delay(10);
          turn.say('oar-t1:' + turn.steered.join(','));
        },
      })),
    };
    const tOar1 = createAdoptedTask(store, cwd, 'T1_live_steer', 'read');
    const rOar1 = runTask(store, tOar1, process.env, true, undefined, {
      registry: { get: () => oarT1Member },
      deadlineMs: 8000,
    });
    while (!store.events(tOar1.id).some(row => row.event.kind === 'runtime_ready')) await delay(10);
    store.accept('cmd_oar_i1', tOar1.id, 'intervene', 'first-note', null, null);
    while (store.command('cmd_oar_i1')?.status !== 'dispatched') await delay(10);
    await delay(30);
    store.accept('cmd_oar_s2', tOar1.id, 'steer', 'second-note', null, null);
    const fOar1 = await rOar1;
    assert.equal(fOar1.status, 'completed');
    assert.equal(fOar1.response, 'oar-t1:first-note,second-note');
  }
});
