import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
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
