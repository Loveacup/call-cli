import test, { type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import {
  appendFileSync, chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync,
  rmSync, symlinkSync, writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { scriptedRuntime } from '@botiverse/oar/testing';
import type { Runtime } from '@botiverse/oar';
import {
  authorize, cooldownScope, HOST_SESSION_VARS, isOrcaContext, SecretStore, spawnArgs,
} from '../src/guard.js';
import { Store, ownsProcess, processStart } from '../src/store.js';
import { compactFrame, Pulse } from '../src/pulse.js';
import { parseSignals, watchTask } from '../src/watch.js';
import { closeReport, coordinationLedger } from '../src/ledger.js';
import { canonicalPath, collectGitDiff, gitRoot, snapshotDiff, takeSnapshot } from '../src/snapshot.js';
import { Redactor } from '../src/redaction.js';
import { WorkspaceMonitor } from '../src/workspace-monitor.js';
import { serveHub } from '../src/serve.js';
import { observeOmpTranscript } from '../src/runtimes/omp-transcript.js';
import { Registry } from '../src/registry.js';
import { parseScene } from '../src/scenes.js';
import { kiroArguments, kiroProfile } from '../src/runtimes/kiro.js';
import { hermesProfile } from '../src/runtimes/hermes.js';
import { ompProfile } from '../src/runtimes/omp.js';
import { openOmpRpc } from '../src/runtimes/omp-rpc.js';
import { AcpSession, parseVersion } from '../src/runtimes/acp.js';
import { oarRuntime } from '../src/runtimes/oar-adapter.js';
import { Wire } from '../src/runtimes/wire.js';
import type { OpenOptions } from '../src/runtimes/types.js';
import type { Access, RuntimeEvent, Task } from '../src/types.js';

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

function temp(t: CleanupContext): string {
  const path = mkdtempSync(join(tmpdir(), 'call-cli-test-'));
  onCleanup(t, () => rmSync(path, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  return path;
}

function sandbox(t: CleanupContext) {
  const path = temp(t);
  const cwd = join(path, 'project');
  mkdirSync(cwd);
  const store = new Store(join(path, 'state.sqlite3'));
  onCleanup(t, () => store.dispose());
  return { path, cwd, store };
}

function reserve(store: Store, cwd: string, access: Task['access'] = 'read') {
  return store.reserve({
    scene: 'check', member: 'omp', model: null, effort: null, mode: null, cwd, access,
    tier: 'T1_live_steer', prompt: 'Read the fixture', before: JSON.stringify(takeSnapshot(cwd)),
    parent: null, round: 1,
  });
}

function git(cwd: string, ...args: string[]): string {
  return execFileSync('git', args, { cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
}

test('guard increments depth, scrubs host variables, and refuses Orca write delegation', () => {
  const original = { CALL_CLI_DEPTH: '1', ORCA_DISPATCH_ID: 'dispatch', CODEX_THREAD_ID: 'x',
    ANTIGRAVITY_HELPER: 'y', CLAUDECODE: '1', PATH: '/bin' };
  assert.throws(() => authorize('read', false, original), { exitCode: 5 });
  assert.throws(() => authorize('write', true, original), { exitCode: 5 });
  assert.throws(() => authorize('read', true, { CALL_CLI_DEPTH: 'bad' }), { exitCode: 5 });
  const child = authorize('read', true, original);
  assert.deepEqual(child, { CALL_CLI_DEPTH: '2', PATH: '/bin' });
  assert.equal(original.ORCA_DISPATCH_ID, 'dispatch');
});

test('secret store preserves environment with no refs and fails closed on missing file', t => {
  const dir = temp(t);
  const store = new SecretStore(join(dir, 'unavailable.sops.json'));
  const clean = authorize('read', false, { PATH: process.env.PATH });
  assert.equal(store.inject(clean, {}), clean);
  assert.equal(store.readiness().encrypted_file_present, false);
  assert.throws(() => store.inject(clean, { EXAMPLE_VALUE: 'service.value' }), /SOPS decryption failed/);
});

test('cooldown is isolated by device, member, and model and survives a second connection', t => {
  const { store } = sandbox(t);
  const a = cooldownScope('omp', 'one', 'desk');
  store.recordFailure(a, 12000);
  const second = new Store(store.path);
  try {
    assert.ok(second.cooldown(a) > Date.now());
    for (const scope of [cooldownScope('omp', 'two', 'desk'), cooldownScope('kiro', 'one', 'desk'),
      cooldownScope('omp', 'one', 'remote')]) assert.equal(second.cooldown(scope), 0);
    assert.equal(second.db.prepare('PRAGMA journal_mode').get()?.journal_mode, 'wal');
    assert.equal(second.db.prepare('PRAGMA busy_timeout').get()?.timeout, 15000);
  } finally {
    second.dispose();
  }
});

test('writer reservation is atomic across connections, aliases, and nested directories', t => {
  const { store, cwd, path } = sandbox(t);
  const nested = join(cwd, 'nested');
  mkdirSync(nested);
  const alias = join(path, 'alias');
  symlinkSync(cwd, alias, process.platform === 'win32' ? 'junction' : 'dir');
  const first = reserve(store, cwd, 'write');
  const second = new Store(store.path);
  try {
    assert.throws(() => reserve(second, alias, 'write'), /Writer already reserved/);
    assert.throws(() => reserve(second, nested, 'write'), /Writer already reserved/);
    assert.equal(reserve(second, nested, 'read').cwd, canonicalPath(nested));
    assert.ok(store.finish(first, 'abandoned', null, null));
    assert.throws(() => reserve(second, cwd, 'write'), /Writer already reserved/);
    store.release(first.id, task => closeReport(store, task));
    assert.equal(reserve(second, cwd, 'write').access, 'write');
  } finally {
    second.dispose();
  }
});

test('PID identity and persisted turn and release fences reject stale event writers', t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  assert.ok(processStart(task.pid));
  assert.ok(ownsProcess(task));
  assert.equal(ownsProcess({ ...task, pid_start_time: 'other incarnation' }), false);
  const next = store.nextTurn(task, 'test advance');
  const event = { kind: 'text_delta', text: 'late', ts: Date.now() };
  assert.equal(store.event(task, event), null);
  assert.ok(store.event(next, { ...event, text: 'current' }));
  assert.equal(store.finish(task, 'completed', null, null), false);
  assert.ok(store.finish(next, 'completed', null, null));
  const first = store.release(task.id, row => closeReport(store, row));
  const repeat = store.release(task.id, () => assert.fail('release replay'));
  assert.deepEqual(repeat, first);
  assert.equal(store.event(next, event), null);
});

test('command idempotency distinguishes accepted, dispatched, and observed user message', t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  const command = store.accept('same-id', task.id, 'steer', 'Stay focused', null, null);
  assert.equal(command.status, 'accepted');
  assert.ok(store.dispatch(task, command.id));
  assert.equal(store.dispatch(task, command.id), false);
  const ack = store.event(task, { kind: 'accepted', ts: Date.now(), input_id: command.id });
  assert.equal(store.settle(task, command.id, 'observed_delivered', null, ack), false);
  const unrelated = store.event(task, { kind: 'user_message', ts: Date.now(), input_id: 'other' });
  assert.equal(store.settle(task, command.id, 'observed_delivered', null, unrelated), false);
  const observation = store.event(task, { kind: 'user_message', ts: Date.now(), input_id: command.id });
  assert.ok(store.settle(task, command.id, 'observed_delivered', null, observation));
  assert.equal(store.accept('same-id', task.id, 'steer', 'Stay focused', null, null).observed_seq, observation);
  assert.throws(() => store.accept('same-id', task.id, 'steer', 'Different', null, null), /different payload/);
  store.accept('lost', task.id, 'intervene', 'Next', null, null);
  assert.ok(store.finish(task, 'completed', 'Answer', null));
  assert.equal(store.command('lost')?.status, 'unsent');
});

test('shape folds reads, churn, successful work, inactivity and questions', t => {
  const { store, cwd } = sandbox(t);
  const task = reserve(store, cwd);
  const time = task.created_at;
  const pulse = new Pulse(time, { churnCount: 3, churnMs: 10, stalledMs: 100 });
  assert.equal(pulse.shape(time), 'exploring');
  for (let i = 0; i < 3; i++) {
    pulse.apply({ kind: 'tool_call_started', tool: i % 2 ? 'search' : 'read', ts: time + i }, 2 * i);
    pulse.apply({ kind: 'tool_call_finished', ts: time + i }, 2 * i + 1);
  }
  assert.equal(pulse.shape(time + 9), 'exploring');
  assert.equal(pulse.shape(time + 11), 'tool_churn');
  pulse.apply({ kind: 'cwd_write', target: 'src.ts', ts: time + 20 }, 20);
  assert.equal(pulse.shape(time + 20), 'progressing');
  assert.equal(pulse.shape(time + 150), 'stalled');
  pulse.apply({ kind: 'text_delta', text: 'CALLCLI_', ts: time + 155 }, 21);
  pulse.apply({ kind: 'text_delta', text: 'QUESTION q1: Continue?\n', ts: time + 156 }, 22);
  assert.equal(pulse.shape(time + 156), 'waiting_input');
  assert.deepEqual(pulse.questionIds(), ['q1']);
  pulse.apply({ kind: 'user_message', id: 'q1', input_id: 'reply', ts: time + 158 }, 23);
  pulse.apply({ kind: 'usage_update', context_pct: 31.259, ts: time + 159 }, 24);
  const frame = pulse.frame(task, 'pulse', time + 160);
  assert.equal(frame.context_pct, 31.3);
  assert.equal(frame.cwd_writes_recent, 1);
  assert.deepEqual(frame.pending_questions, []);
});

test('unkeyed terminal settles stack top while explicit ID settles its own tool', t => {
  const { store, cwd } = sandbox(t);
  const task = reserve(store, cwd);
  const ts = task.created_at;
  const pulse = new Pulse(ts);
  pulse.apply({ kind: 'tool_call_started', tool: 'edit', id: 'outer', ts }, 1);
  pulse.apply({ kind: 'tool_call_started', tool: 'read', ts }, 2);
  pulse.apply({ kind: 'tool_call_finished', ts, failed: true }, 3);
  assert.equal(pulse.shape(ts), 'exploring');
  assert.equal(pulse.frame(task, 'pulse', ts).tools.read, 1);
  pulse.apply({ kind: 'tool_call_finished', ts, id: 'outer' }, 4);
  assert.equal(pulse.shape(ts), 'progressing');
  assert.deepEqual(pulse.frame(task, 'pulse', ts).tools, { read: 1, search: 0, edit: 1, exec: 0, failed: 1 });
});

test('watch subscribes to WAL writes from another connection and returns a bounded question frame', async t => {
  const { store, cwd } = sandbox(t);
  const other = new Store(store.path);
  onCleanup(t, () => other.dispose());
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  const monitored = watchTask(store, task.id, parseSignals('question'), 1000);
  setTimeout(() => other.event(task, { kind: 'permission_requested', id: 'permission', ts: Date.now(),
    text: '等待'.repeat(1000) }), 35);
  const got = await monitored;
  assert.equal(got.signal, 'question');
  assert.deepEqual(got.pending_questions, ['permission']);
  assert.ok(Buffer.byteLength(compactFrame(got) + '\n') <= 500);
});

test('watch returns one timeout frame when progress is outside the subscription', async t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  const monitored = watchTask(store, task.id, parseSignals('done'), 60);
  store.event(task, { kind: 'cwd_write', target: 'changed', ts: Date.now() });
  const result = await monitored;
  assert.equal(result.signal, 'timeout');
  assert.equal(result.cwd_writes_recent, 1);
  assert.throws(() => parseSignals('unknown'), /Invalid watch signal/);
});

test('watch observes terminal status stamped after durable event writes', async t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  const result = watchTask(store, task.id, parseSignals('done|churn'), 1500);
  setTimeout(() => store.finish(task, 'completed', 'result', null), 50);
  assert.equal((await result).signal, 'done');
});

test('audit detects changes to already dirty tracked and untracked files', t => {
  const cwd = temp(t);
  git(cwd, 'init', '-q');
  writeFileSync(join(cwd, 'tracked'), 'original');
  git(cwd, 'add', 'tracked');
  git(cwd, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c',
    'commit.gpgsign=false', 'commit', '-qm', 'fixture');
  writeFileSync(join(cwd, 'tracked'), 'dirty');
  writeFileSync(join(cwd, 'untracked'), 'first');
  const before = takeSnapshot(cwd);
  writeFileSync(join(cwd, 'tracked'), 'other');
  writeFileSync(join(cwd, 'untracked'), 'second');
  const audit = snapshotDiff(before, takeSnapshot(cwd), true);
  assert.deepEqual(audit.readonly_violation_files, ['tracked', 'untracked']);
  assert.equal(audit.git.before_head, audit.git.after_head);
  const changes = collectGitDiff(cwd, 'HEAD');
  assert.match(changes, /\+other/);
  assert.match(changes, /Untracked file "untracked"\nsecond/);
  assert.throws(() => collectGitDiff(cwd, '--output=escape'), /not a commit/);
});

test('ledger derives progress and question effects from events following the observed receipt', t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd).id, process.pid);
  const ts = Date.now();
  store.event(task, { kind: 'text_delta', ts, text: 'CALLCLI_QUESTION details: Proceed?\n' });
  const command = store.accept('cmd_answer', task.id, 'answer', 'yes', 'details', null);
  store.dispatch(task, command.id);
  const seq = store.event(task, { kind: 'user_message', ts, input_id: command.id, id: 'details' });
  store.settle(task, command.id, 'observed_delivered', null, seq);
  const result = coordinationLedger(store, task);
  assert.deepEqual(result.effects, ['question_answered']);
  assert.equal(result.delivered, 1);
  assert.deepEqual(result.receipts[0].evidence, { kind: 'user_message', seq });
});

test('registry queries real local LM Studio compatible endpoint and validates members', async t => {
  const path = temp(t);
  const server = createServer((request, response) => {
    assert.equal(request.url, '/v1/models');
    response.setHeader('content-type', 'application/json');
    response.end(JSON.stringify({ data: [{ id: 'engine-from-server' }, { id: false }] }));
  });
  server.listen(0, '127.0.0.1');
  onCleanup(t, () => new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve())));
  await once(server, 'listening');
  const address = server.address();
  assert.ok(address && typeof address !== 'string');
  const file = join(path, 'agents.json');
  writeFileSync(file, JSON.stringify({ agents: { local: { runtime: 'omp', lm_studio_url: 'http://127.0.0.1:' + address.port } } }));
  const registry = new Registry(file);
  assert.deepEqual(await registry.models(registry.get('local'), path), [{ id: 'engine-from-server' }]);
  assert.equal(registry.get('kiro-cli').runtime.id, 'kiro');
  assert.throws(() => registry.get('missing'), /Unknown member/);
});

test('scene parser rejects a write scene that tries to use synchronous cast', () => {
  assert.throws(() => parseScene('unsafe', '---\naccess: write\nmode: cast\ndescription: Bad\n---\nPrompt'), /supervised/);
  assert.throws(() => parseScene('bad', '---\naccess: read\naccess: write\n---\nPrompt'), /metadata/);
});

const nativeFixture = join(import.meta.dirname, '../../tests/acp.fixture.mjs');
const openOptions = (cwd: string, observe: OpenOptions['observe'] = () => {}, access: Access = 'read'): OpenOptions =>
  ({ cwd, env: process.env, access, observe });

test('Kiro adapter refuses hot steer and uses a negotiated cancel/load to continue', async t => {
  const cwd = temp(t);
  const event: RuntimeEvent[] = [];
  const options = openOptions(cwd, e => event.push(e));
  const profile = { ...kiroProfile, binary: process.execPath };
  const session = new AcpSession(profile, options, [nativeFixture, 'kiro']);
  onCleanup(t, () => session.dispose());
  assert.deepEqual(kiroArguments('3.8.2', options), ['acp', '--agent-engine', 'v3']);
  assert.deepEqual(kiroArguments('2.9.0', options), ['acp']);
  await session.initialize();
  const prompt = session.prompt('original', 'orig');
  const refusal = await session.deliver('redirect', 'one', 'now');
  assert.equal(refusal.landed, 'rejected');
  assert.match(refusal.reason ?? '', /T2.*no hot steer/);
  const update = await session.deliver('next after cancel', 'two', 'interrupt');
  assert.equal(update.landed, 'prompted');
  assert.ok(update.completion);
  await update.completion;
  await prompt;
  assert.equal(event.find(e => e.input_id === 'two')?.kind, 'user_message');
});

test('OMP native steering handshake and user-message chunks flow through ACP', async t => {
  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...ompProfile, binary: process.execPath },
    openOptions(cwd, event => events.push(event)), [nativeFixture, 'omp']);
  onCleanup(t, () => session.dispose());
  await session.initialize();
  const first = session.prompt('begin here', 'initial');
  assert.equal((await session.deliver('change direction', 'live-id', 'now')).landed, 'steered');
  await first;
  assert.ok(events.some(event => event.kind === 'user_message' && event.input_id === 'live-id'));
});

test('Hermes concurrent slash command travels through native prompt protocol', async t => {
  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...hermesProfile, binary: process.execPath },
    openOptions(cwd, event => events.push(event)), [nativeFixture, 'hermes']);
  onCleanup(t, () => session.dispose());
  await session.initialize();
  const first = session.prompt('start', 'original');
  assert.equal((await session.deliver('add this', 'hermes-id', 'now')).landed, 'steered');
  await first;
  assert.ok(events.some(event => event.input_id === 'hermes-id'));
});

test('OAR scripted runtime drives real Session.deliver with a streamed tool event', async t => {
  const cwd = temp(t);
  const started = Promise.withResolvers<void>();
  const finish = Promise.withResolvers<void>();
  const events: RuntimeEvent[] = [];
  const runtime = oarRuntime(scriptedRuntime({ async turn(turn) {
    await turn.tool('read', '{"path":"README.md"}', () => 'contents');
    started.resolve();
    await finish.promise;
    turn.say('steered=' + turn.steered.join(','));
  } }));
  const session = await runtime.open(openOptions(cwd, event => events.push(event)));
  onCleanup(t, () => session.dispose());
  const turn = session.prompt('original query', 'prompt-id');
  await started.promise;
  const receipt = await session.deliver('correction', 'native-id', 'now');
  finish.resolve();
  await turn;
  assert.equal(receipt.landed, 'steered');
  assert.ok(events.some(event => event.kind === 'tool_call_finished'));
  assert.ok(events.some(event => event.text?.includes('steered=correction')));
});


test('protected credentials split over assistant chunks are redacted before persistence', () => {
  const redact = new Redactor(['fixture-super-long-text', 'fixture-super', '秘密値']);
  assert.equal(redact.push('safe fixture-su'), 'safe ');
  assert.equal(redact.push('per-long'), '');
  assert.equal(redact.push('-text and 秘'), '[REDACTED] and ');
  assert.equal(redact.push('密値'), '[REDACTED]');
  assert.equal(redact.end(), '');
  assert.equal(redact.clean('fixture-super alternative'), '[REDACTED] alternative');
});

test('workspace monitor reconciles actual creation, modification and deletion metadata', t => {
  const cwd = temp(t);
  mkdirSync(join(cwd, 'node_modules'));
  writeFileSync(join(cwd, 'existing'), 'first');
  const events: RuntimeEvent[] = [];
  const monitor = new WorkspaceMonitor(cwd, event => events.push(event));
  onCleanup(t, () => monitor.close());
  writeFileSync(join(cwd, 'existing'), 'a longer replacement');
  writeFileSync(join(cwd, 'created'), 'new file');
  writeFileSync(join(cwd, 'node_modules', 'excluded'), 'not in task scope');
  monitor.reconcile();
  assert.deepEqual(events.map(event => event.target).sort(), ['created', 'existing']);
  rmSync(join(cwd, 'existing'));
  monitor.reconcile();
  assert.equal(events.at(-1)?.target, 'existing');
  monitor.reconcile();
  assert.equal(events.length, 3);
});

test('OMP home-relative transcript tolerates title metadata and reads a real appended user row', async t => {
  const home = temp(t);
  const cwd = join(home, 'sandbox', 'project');
  const agent = join(home, 'agent');
  const sessionDir = join(agent, 'sessions', '-sandbox-project');
  mkdirSync(cwd, { recursive: true });
  mkdirSync(sessionDir, { recursive: true });
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...ompProfile, binary: process.execPath, transcript: undefined }, {
    ...openOptions(cwd, event => events.push(event)), env: { ...process.env, HOME: home, OMP_CODING_AGENT_DIR: agent },
  }, [nativeFixture, 'omp']);
  onCleanup(t, () => session.dispose());
  await session.initialize();
  const file = join(sessionDir, '2000-01-01_' + session.id + '.jsonl');
  const write = (value: unknown) => JSON.stringify(value) + '\n';
  writeFileSync(file, write({ type: 'title', title: 'Fixture' }) +
    write({ type: 'session', id: session.id, cwd }));
  const stop = observeOmpTranscript(session);
  session.remember('fix direction', 'native-receipt');
  const row = write({ type: 'message', id: 'unique-row', message: {
    role: 'user', content: [{ type: 'text', text: 'fix direction' }],
  } });
  appendFileSync(file, row.slice(0, 23));
  appendFileSync(file, row.slice(23));
  stop();
  assert.ok(events.some(event => event.kind === 'user_message' && event.input_id === 'native-receipt'));
});

test('SQL fences block raw stale writes and retain unconfirmed writer until authorized release', t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd, 'write').id, process.pid);
  assert.throws(() => store.db.prepare('DELETE FROM writers WHERE task_id=?').run(task.id), /durable release fence/);
  assert.ok(store.finish(task, 'failed', null, 'transport lost', false));
  assert.throws(() => store.db.prepare('INSERT INTO job_events(task_id,turn,payload) VALUES(?,?,?)')
    .run(task.id, task.turn, '{}'), /(already fenced|inactive turn)/);
  assert.throws(() => store.release(task.id, row => closeReport(store, row)), /no confirmed shutdown/);
  const report = store.release(task.id, row => closeReport(store, row), true);
  assert.equal(report.guard.shutdown_confirmed, false);
  assert.throws(() => store.db.prepare('UPDATE jobs SET status=? WHERE id=?').run('running', task.id), /already released/);
});

test('hub handles request errors and repeats the Orca write guard across the HTTP boundary', async t => {
  const dir = temp(t);
  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const address = probe.address();
  assert.ok(address && typeof address !== 'string');
  await new Promise<void>(resolve => probe.close(() => resolve()));
  const entrypoint = join(import.meta.dirname, '../src/cli.js');
  const processEnv = { ...process.env, CALL_CLI_CONFIG_DIR: dir, CALL_CLI_DB: join(dir, 'hub.sqlite3') };
  const controller = new AbortController();
  const ready = Promise.withResolvers<string>();
  const server = serveHub({
    bind: '127.0.0.1:' + address.port,
    entrypoint,
    env: processEnv,
    signal: controller.signal,
    onListen: ready.resolve,
  });
  onCleanup(t, async () => {
    controller.abort();
    await server;
  });
  const origin = 'http://' + await Promise.race([ready.promise, server.then(() => assert.fail('hub exited'))]);
  const health = await fetch(origin + '/v1/health');
  assert.equal(health.status, 200);
  assert.equal((await health.json()).node, process.version);
  const denied = await fetch(origin + '/v1/tasks', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-call-cli-orca': '1' },
    body: JSON.stringify({ scene: 'work', cwd: dir, task: 'write scope test', 'allow-nested': true }),
  });
  assert.equal(denied.headers.get('x-call-cli-exit'), '5');
  assert.match((await denied.json()).error, /Orca dispatch/);
  const invalid = await fetch(origin + '/v1/tasks', { method: 'POST', body: '{}' });
  assert.equal(invalid.status, 415);
  const child = spawn(process.execPath, [entrypoint, 'serve', '--bind', '0.0.0.0:18991', '--json'], {
    env: { ...processEnv, CALL_CLI_SOPS_FILE: join(dir, 'missing.sops.json') },
    stdio: ['ignore', 'pipe', 'ignore'],
  });
  let output = '';
  child.stdout.on('data', data => { output += String(data); });
  const [code] = await once(child, 'close');
  assert.equal(code, 2);
  assert.match(JSON.parse(output).error, /SOPS decryption failed/);
});

test('D1: question_preview and compactFrame respect 499-byte UTF-8 and surrogate pair boundaries', t => {
  const { store, cwd } = sandbox(t);
  const task = reserve(store, cwd);
  const ts = task.created_at;
  const pulse = new Pulse(ts);
  pulse.apply({ kind: 'text_delta', ts, text: 'CALLCLI_QUESTION q_zh: ' + '等待'.repeat(100) + '\n' }, 1);
  pulse.apply({ kind: 'text_delta', ts: ts + 1, text: 'CALLCLI_QUESTION q_2: second\n' }, 2);
  assert.deepEqual(pulse.pendingQuestions(), [
    { id: 'q_zh', text: '等待'.repeat(100) },
    { id: 'q_2', text: 'second' },
  ]);
  const zhFrame = pulse.frame(task, 'question', ts + 2);
  assert.match(zhFrame.question_preview ?? '', /^q_zh: 等待/);
  const compactZh = compactFrame(zhFrame);
  assert.ok(Buffer.byteLength(compactZh) <= 499);
  assert.equal(compactZh.includes('\uFFFD'), false);
  const parsedZh = JSON.parse(compactZh) as { question_preview: string; last_stage: string; next_hint: string };
  assert.ok(parsedZh.question_preview.endsWith('...'));
  assert.equal(parsedZh.last_stage, 'Runtime asked a question');

  const emojiPulse = new Pulse(ts);
  emojiPulse.apply({ kind: 'permission_requested', id: 'perm_emoji', ts, text: '🔥'.repeat(200) }, 1);
  const compactEmoji = compactFrame(emojiPulse.frame(task, 'question', ts + 1));
  assert.ok(Buffer.byteLength(compactEmoji) <= 499);
  assert.equal(compactEmoji.includes('\uFFFD'), false);
  const parsedEmoji = JSON.parse(compactEmoji) as { question_preview: string };
  assert.doesNotThrow(() => Buffer.from(parsedEmoji.question_preview, 'utf8'));
  // Verify no lone UTF-16 surrogates.
  assert.equal(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?:^|[^\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(parsedEmoji.question_preview), false);
});

test('D1 & D2: store listTasks, eventsPage, and write resume release invariant', t => {
  const { store, cwd } = sandbox(t);
  const first = store.adopt(reserve(store, cwd, 'write').id, process.pid);
  store.event(first, { kind: 'text_delta', ts: Date.now(), text: 'part1' });
  store.event(first, { kind: 'text_delta', ts: Date.now() + 1, text: 'part2' });
  store.event(first, { kind: 'text_delta', ts: Date.now() + 2, text: 'part3' });
  assert.ok(store.finish(first, 'completed', 'part1part2part3', null));
  store.setSession(first, 'native-1', 'T1_live_steer');

  const page1 = store.eventsPage(first.id, 0, 2);
  assert.equal(page1.events.length, 2);
  assert.equal(page1.has_more, true);
  assert.equal(page1.next_after, page1.events[1].seq);
  const page2 = store.eventsPage(first.id, page1.next_after, 2);
  assert.equal(page2.events.length, 1);
  assert.equal(page2.has_more, false);
  assert.equal(page2.next_after, page2.events[0].seq);
  assert.throws(() => store.eventsPage('cc_0000000000000000', 0, 10), /Unknown task/);

  // Terminal unclosed task still appears in default listTasks and holds writer lock.
  const openList = store.listTasks(false, 50);
  assert.equal(openList.rows.length, 1);
  assert.equal(openList.rows[0].task.id, first.id);
  assert.equal(openList.rows[0].holds_writer_lock, true);

  // Unclosed write parent cannot be resumed.
  assert.throws(() => store.reserve({
    scene: 'work', member: 'omp', model: null, effort: null, mode: null, cwd, access: 'write',
    tier: 'T1_live_steer', prompt: 'round 2', before: JSON.stringify(takeSnapshot(cwd)),
    parent: first.id, round: 2,
  }), /Close parent task first before resuming write task/);

  store.release(first.id, row => closeReport(store, row));
  assert.equal(store.listTasks(false, 50).rows.length, 0);
  assert.equal(store.listTasks(true, 50).rows.length, 1);

  const second = store.reserve({
    scene: 'work', member: 'omp', model: null, effort: null, mode: null, cwd, access: 'write',
    tier: 'T1_live_steer', prompt: 'round 2', before: JSON.stringify(takeSnapshot(cwd)),
    parent: first.id, round: 2,
  });
  assert.equal(second.parent, first.id);
  assert.equal(second.round, 2);
  assert.equal(store.holdsWriterLock(second.id), true);
  assert.throws(() => store.reserve({
    scene: 'work', member: 'omp', model: null, effort: null, mode: null, cwd, access: 'write',
    tier: 'T1_live_steer', prompt: 'round 2 dup', before: JSON.stringify(takeSnapshot(cwd)),
    parent: first.id, round: 2,
  }), /already resumed/);
});

test('D1: hub exposes GET /v1/tasks, GET /v1/tasks/:id, and GET /v1/tasks/:id/events with strict bounds', async t => {
  const dir = temp(t);
  const cwd = join(dir, 'proj');
  mkdirSync(cwd);
  const dbPath = join(dir, 'hub.sqlite3');
  const store = new Store(dbPath);
  const task = store.adopt(reserve(store, cwd, 'read').id, process.pid);
  store.event(task, { kind: 'text_delta', ts: Date.now(), text: 'hello hub' });
  store.finish(task, 'completed', 'hello hub', null);
  store.dispose();

  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const addr = probe.address();
  assert.ok(addr && typeof addr !== 'string');
  await new Promise<void>(resolve => probe.close(() => resolve()));

  const entrypoint = join(import.meta.dirname, '../src/cli.js');
  const controller = new AbortController();
  const ready = Promise.withResolvers<string>();
  const server = serveHub({
    bind: '127.0.0.1:' + addr.port,
    entrypoint,
    env: { ...process.env, CALL_CLI_CONFIG_DIR: dir, CALL_CLI_DB: dbPath },
    signal: controller.signal,
    onListen: ready.resolve,
  });
  onCleanup(t, async () => {
    controller.abort();
    await server;
  });
  const origin = 'http://' + await Promise.race([ready.promise, server.then(() => assert.fail('hub exited'))]);

  const listResp = await fetch(origin + '/v1/tasks?limit=1');
  assert.equal(listResp.status, 200);
  const listJson = await listResp.json() as { tasks: Array<{ task_id: string }> };
  assert.equal(listJson.tasks.length, 1);
  assert.equal(listJson.tasks[0].task_id, task.id);

  const showResp = await fetch(origin + '/v1/tasks/' + task.id);
  assert.equal(showResp.status, 200);
  const showJson = await showResp.json() as { task_id: string; response: string; readonly_enforcement: string };
  assert.equal(showJson.task_id, task.id);
  assert.equal(showJson.response, 'hello hub');
  assert.equal(showJson.readonly_enforcement, 'permission_gated');

  const eventsResp = await fetch(origin + '/v1/tasks/' + task.id + '/events?after=0&limit=10');
  assert.equal(eventsResp.status, 200);
  const eventsJson = await eventsResp.json() as { events: Array<{ seq: number }>; has_more: boolean };
  assert.equal(eventsJson.events.length, 1);
  assert.equal(eventsJson.has_more, false);

  assert.equal((await fetch(origin + '/v1/tasks?limit=201')).status, 400);
  assert.equal((await fetch(origin + '/v1/tasks?limit=0')).status, 400);
  assert.equal((await fetch(origin + '/v1/tasks/' + task.id + '/events?limit=501')).status, 400);
  assert.equal((await fetch(origin + '/v1/tasks/' + task.id + '/events?after=-1')).status, 400);
});

test('D3: git-aware snapshot ignores large target/ and detects clean deletions, commits, and >4MiB stamps', t => {
  const cwd = temp(t);
  git(cwd, 'init', '-q');
  writeFileSync(join(cwd, '.gitignore'), 'target/\n');
  writeFileSync(join(cwd, 'clean.txt'), 'clean');
  writeFileSync(join(cwd, 'untouched-dirty.txt'), 'keep');
  git(cwd, 'add', '.gitignore', 'clean.txt', 'untouched-dirty.txt');
  git(cwd, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c',
    'commit.gpgsign=false', 'commit', '-qm', 'base');
  writeFileSync(join(cwd, 'untouched-dirty.txt'), 'dirty-before');
  mkdirSync(join(cwd, 'target'));
  writeFileSync(join(cwd, 'target', 'large.bin'), Buffer.alloc(16 * 1024 * 1024, 1));
  writeFileSync(join(cwd, 'huge-dirty.bin'), Buffer.alloc(5 * 1024 * 1024, 2));

  const start = performance.now();
  const before = takeSnapshot(cwd);
  const elapsed = performance.now() - start;
  assert.ok(elapsed < 1000, 'takeSnapshot should be fast, took ' + elapsed + 'ms');
  assert.ok(Buffer.byteLength(JSON.stringify(before)) < 32 * 1024);
  assert.equal(before.files['huge-dirty.bin']?.digest_skipped, 'size_limit');
  assert.equal(before.files['target/large.bin'], undefined);

  // Clean deletion + oversized dirty edit + target write (ignored) while untouched-dirty stays untouched.
  rmSync(join(cwd, 'clean.txt'));
  writeFileSync(join(cwd, 'huge-dirty.bin'), Buffer.alloc(5 * 1024 * 1024 + 10, 3));
  writeFileSync(join(cwd, 'target', 'new.bin'), 'ignored');
  const diff1 = snapshotDiff(before, takeSnapshot(cwd), true, cwd);
  assert.deepEqual(diff1.readonly_violation_files, ['clean.txt', 'huge-dirty.bin']);

  // Committed change also detected via head diff.
  writeFileSync(join(cwd, 'clean.txt'), 'restored');
  git(cwd, 'add', 'clean.txt');
  git(cwd, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c',
    'commit.gpgsign=false', 'commit', '-qm', 'modify clean');
  const diff2 = snapshotDiff(before, takeSnapshot(cwd), true, cwd);
  assert.ok(diff2.readonly_violation_files.includes('clean.txt'));
  assert.ok(diff2.readonly_violation_files.includes('.git/HEAD'));
});

test('D3: non-git snapshot skips build dirs and caps entries at 2000', t => {
  const cwd = temp(t);
  mkdirSync(join(cwd, 'target'));
  mkdirSync(join(cwd, 'dist'));
  writeFileSync(join(cwd, 'target', 'ignored.txt'), 'skip');
  writeFileSync(join(cwd, 'dist', 'ignored.js'), 'skip');
  for (let i = 0; i < 2005; i++) {
    writeFileSync(join(cwd, 'f_' + String(i).padStart(4, '0') + '.txt'), 'x');
  }
  const snap = takeSnapshot(cwd);
  assert.equal(snap.truncated, true);
  assert.equal(Object.keys(snap.files).length, 2000);
  assert.equal(snap.files['target/ignored.txt'], undefined);
  assert.equal(snap.files['dist/ignored.js'], undefined);
});

test('D3: collectGitDiff handles exact 128KiB boundaries and degrades gracefully with oversized/weird files', t => {
  const cwd = temp(t);
  git(cwd, 'init', '-q');
  writeFileSync(join(cwd, 'base.txt'), 'base\n');
  git(cwd, 'add', 'base.txt');
  git(cwd, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c',
    'commit.gpgsign=false', 'commit', '-qm', 'base');

  const budget = 128 * 1024;
  const weirdName = process.platform === 'win32' ? "weird 'name' 中文.txt" : 'weird "name" 中文.txt';
  const prefix = '\nUntracked file ' + JSON.stringify(weirdName) + '\n';
  const prefixBytes = Buffer.byteLength(prefix);

  writeFileSync(join(cwd, weirdName), Buffer.alloc(budget - prefixBytes - 1, 97));
  assert.equal(Buffer.byteLength(collectGitDiff(cwd, 'HEAD')), budget - 1);

  writeFileSync(join(cwd, weirdName), Buffer.alloc(budget - prefixBytes, 97));
  assert.equal(Buffer.byteLength(collectGitDiff(cwd, 'HEAD')), budget);

  writeFileSync(join(cwd, weirdName), Buffer.alloc(budget - prefixBytes + 1, 97));
  const degradedPlus1 = collectGitDiff(cwd, 'HEAD');
  assert.ok(Buffer.byteLength(degradedPlus1) <= budget);
  assert.match(degradedPlus1, /Review diff degraded: exceeded 128 KiB budget/);
  assert.match(degradedPlus1, /TRUNCATED:/);
  assert.ok(degradedPlus1.includes(JSON.stringify(weirdName)));

  // Add a >150 KiB binary + symlink + tracked change; must still stay <= 128 KiB and never throw.
  writeFileSync(join(cwd, 'base.txt'), 'changed\n');
  writeFileSync(join(cwd, 'huge.txt'), 'B'.repeat(160 * 1024));
  writeFileSync(join(cwd, 'bin.dat'), Buffer.from([0, 1, 2, 3]));
  try {
    symlinkSync('base.txt', join(cwd, 'sym.lnk'));
  } catch (error) {
    if (process.platform !== 'win32' || !(error instanceof Error && 'code' in error && error.code === 'EPERM')) {
      throw error;
    }
  }
  const degradedMulti = collectGitDiff(cwd, 'HEAD');
  assert.ok(Buffer.byteLength(degradedMulti) <= budget);
  assert.match(degradedMulti, /Git diff --stat:/);
  assert.match(degradedMulti, /huge\.txt/);
  assert.match(degradedMulti, /TRUNCATED:/);
});

test('D3: WorkspaceMonitor in Git repo ignores target/ and detects dirty edits via git status', t => {
  const cwd = temp(t);
  git(cwd, 'init', '-q');
  writeFileSync(join(cwd, '.gitignore'), 'target/\n');
  writeFileSync(join(cwd, 'src.txt'), 'v1');
  git(cwd, 'add', '.gitignore', 'src.txt');
  git(cwd, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid', '-c',
    'commit.gpgsign=false', 'commit', '-qm', 'init');
  mkdirSync(join(cwd, 'target'));
  const events: RuntimeEvent[] = [];
  const monitor = new WorkspaceMonitor(cwd, event => events.push(event));
  onCleanup(t, () => monitor.close());

  writeFileSync(join(cwd, 'target', 'build.o'), 'ignored');
  monitor.reconcile();
  assert.equal(events.length, 0);

  writeFileSync(join(cwd, 'src.txt'), 'v2-changed');
  writeFileSync(join(cwd, 'added.txt'), 'new');
  monitor.reconcile();
  assert.deepEqual(events.map(e => e.target).sort(), ['added.txt', 'src.txt']);
});

test('D4: guard blocks ORCA_AGENT_SESSION_ID and ORCA_BOT_TOOLS_TOKEN on write while allowing read', () => {
  for (const marker of [{ ORCA_AGENT_SESSION_ID: 'sess-1' }, { ORCA_BOT_TOOLS_TOKEN: 'tok-1' }]) {
    const env = { ...marker, PATH: '/bin' };
    assert.equal(isOrcaContext(env), true);
    assert.throws(() => authorize('write', true, env), { exitCode: 5 });
    const clean = authorize('read', false, env);
    assert.equal(clean.CALL_CLI_DEPTH, '1');
    assert.equal(clean.ORCA_AGENT_SESSION_ID, undefined);
    assert.equal(clean.ORCA_BOT_TOOLS_TOKEN, undefined);
  }
});

test('D4: registry deduplicates agy/kiro-cli aliases, merges overrides, and exposes alias metadata', t => {
  const dir = temp(t);
  const file = join(dir, 'agents.json');
  writeFileSync(file, JSON.stringify({ agents: { agy: { model: 'custom-agy-model' } } }));
  const registry = new Registry(file);
  const list = registry.list();
  const ids = list.map(m => m.id);
  assert.equal(ids.includes('agy'), false);
  assert.equal(ids.includes('kiro-cli'), false);
  assert.equal(ids.includes('antigravity'), true);
  assert.equal(ids.includes('kiro'), true);
  assert.equal(registry.get('agy').id, 'antigravity');
  assert.deepEqual(registry.get('agy').aliases, ['agy']);
  assert.equal(registry.get('agy').model, 'custom-agy-model');
  assert.equal(registry.get('kiro-cli').id, 'kiro');
  assert.deepEqual(registry.get('kiro').aliases, ['kiro-cli']);
});

test('D4: read-only isolation in OAR codex, OMP args, and ACP request_permission', async t => {
  assert.deepEqual(ompProfile.args(undefined, openOptions(tmpdir(), () => {}, 'read')), ['acp', '--allow-home']);
  assert.deepEqual(ompProfile.args(undefined, openOptions(tmpdir(), () => {}, 'write')), ['acp', '--auto-approve', '--allow-home']);

  const capturedEnvs: Array<Record<string, string | null> | undefined> = [];
  const fakeCodexRuntime: Runtime = {
    ...scriptedRuntime({ async turn() {} }),
    id: 'codex',
    async session(_installed, opts) {
      capturedEnvs.push(opts.env);
      const base = await scriptedRuntime({ async turn() {} }).session(_installed, opts);
      return base;
    },
  };
  const managed = oarRuntime(fakeCodexRuntime);
  const readSession = await managed.open(openOptions(tmpdir(), () => {}, 'read'));
  await readSession.dispose();
  const writeSession = await managed.open(openOptions(tmpdir(), () => {}, 'write'));
  await writeSession.dispose();
  assert.equal(capturedEnvs[0]?.OAR_CODEX_SANDBOX, 'read-only');
  assert.equal(capturedEnvs[1]?.OAR_CODEX_SANDBOX, undefined);

  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession(
    { ...ompProfile, binary: process.execPath, transcript: undefined },
    { ...openOptions(cwd, e => events.push(e), 'read'), env: { ...process.env, CALL_CLI_ACCESS: 'read' } },
    [nativeFixture, 'omp'],
  );
  onCleanup(t, () => session.dispose());
  await session.initialize();
  await session.prompt('REQUEST_PERMISSIONS', 'perm-req');
  const repliesText = events.filter(e => e.kind === 'text_delta').map(e => e.text).join('');
  const replies = JSON.parse(repliesText) as Array<{ outcome: { outcome: string; optionId?: string } }>;
  assert.equal(replies.length, 10);
  // First 4 (read, search, fetch, think) -> allowed; next 4 (edit, delete, execute, move) -> reject_once;
  // other (no reject_once) -> cancelled; missing kind -> reject_once.
  for (let i = 0; i < 4; i++) assert.deepEqual(replies[i].outcome, { outcome: 'selected', optionId: 'allow' });
  for (let i = 4; i < 8; i++) assert.deepEqual(replies[i].outcome, { outcome: 'selected', optionId: 'reject' });
  assert.deepEqual(replies[8].outcome, { outcome: 'cancelled' });
  assert.deepEqual(replies[9].outcome, { outcome: 'selected', optionId: 'reject' });
});

test('D4: Hermes steer attribution handles notice-only, redirect-only, and /steer echo', async t => {
  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...hermesProfile, binary: process.execPath },
    openOptions(cwd, e => events.push(e)), [nativeFixture, 'hermes']);
  onCleanup(t, () => session.dispose());
  await session.initialize();

  const p1 = session.prompt('start1', 'orig-1');
  const d1 = await session.deliver('notice-only:steer', 'h-notice', 'now');
  assert.equal(d1.landed, 'steered');
  await p1;
  assert.ok(events.some(e => e.kind === 'user_message' && e.input_id === 'h-notice'));

  const p2 = session.prompt('start2', 'orig-2');
  const d2 = await session.deliver('redirect-only:steer', 'h-redirect', 'now');
  assert.equal(d2.landed, 'steered');
  await p2;
  assert.ok(events.some(e => e.kind === 'user_message' && e.input_id === 'h-redirect'));
  assert.equal(session.observeUser('/steer raw-match'), false);
});

test('D4: T1 intervene aborts active turn on ACP and omp-rpc instead of hot steering', async t => {
  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...ompProfile, binary: process.execPath, transcript: undefined },
    openOptions(cwd, e => events.push(e)), [nativeFixture, 'omp']);
  onCleanup(t, () => session.dispose());
  await session.initialize();

  const p1 = session.prompt('slow initial', 'acp-p1');
  const d = await session.deliver('finish:redirected', 'acp-p2', 'interrupt');
  assert.equal(d.landed, 'prompted');
  assert.ok(d.completion);
  await d.completion;
  await p1;
  assert.ok(events.some(e => e.kind === 'turn_done' && e.text === 'cancelled'));
  assert.ok(events.some(e => e.kind === 'user_message' && e.input_id === 'acp-p2'));

  // Test omp-rpc abort + continuation + prompt timeout=0.
  const binDir = join(temp(t), 'bin');
  mkdirSync(binDir, { recursive: true });
  const ompFake = join(binDir, 'omp');
  const rpcScript = `
import { createInterface } from 'node:readline';
const rl = createInterface({ input: process.stdin });
let active = false;
rl.on('line', line => {
  const req = JSON.parse(line);
  if (req.type === 'get_state') {
    console.log(JSON.stringify({ id: req.id, success: true, data: { sessionFile: '/tmp/rpc.jsonl', model: { provider: 'p', id: 'm' }, thinkingLevels: [] } }));
  } else if (req.type === 'prompt') {
    active = true;
    console.log(JSON.stringify({ id: req.id, success: true, data: {} }));
    console.log(JSON.stringify({ type: 'message_start', message: { role: 'user', content: req.message } }));
    if (req.message.startsWith('finish:')) {
      active = false;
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
`;
  const jsShim = join(binDir, 'omp-rpc-fixture.mjs');
  writeFileSync(jsShim, rpcScript);
  if (process.platform === 'win32') {
    writeFileSync(join(binDir, 'omp.cmd'), `@echo off\r\n"${process.execPath}" "${jsShim}" %*\r\n`);
  } else {
    writeFileSync(ompFake, `#!/bin/sh\nexec ${JSON.stringify(process.execPath)} ${JSON.stringify(jsShim)} "$@"\n`);
    chmodSync(ompFake, 0o755);
  }

  const rpcEvents: RuntimeEvent[] = [];
  const baseEnv = Object.fromEntries(Object.entries(process.env).filter(([k]) => k.toLowerCase() !== 'path'));
  const rpcSession = await openOmpRpc({
    cwd,
    env: { ...baseEnv, PATH: binDir + delimiter + (process.env.PATH ?? '') },
    access: 'read',
    observe: e => rpcEvents.push(e),
  });
  onCleanup(t, () => rpcSession.dispose());
  const rpcP1 = rpcSession.prompt('hang forever', 'rpc-p1');
  const rpcInt = await rpcSession.deliver('finish:after-abort', 'rpc-p2', 'interrupt');
  assert.equal(rpcInt.landed, 'prompted');
  assert.ok(rpcInt.completion);
  await rpcInt.completion;
  await rpcP1;
  assert.ok(rpcEvents.some(e => e.kind === 'turn_done' && e.text === 'aborted'));
  assert.ok(rpcEvents.some(e => e.kind === 'user_message' && e.input_id === 'rpc-p2'));
});

test('D4 & D2: parseVersion extracts semantic versions cleanly and Wire timeout=0 does not expire prematurely', async t => {
  assert.equal(parseVersion('Hermes Agent v1.0.3 (2026.9.24) · stable'), '1.0.3');
  assert.equal(parseVersion('omp/19.4.9'), '19.4.9');
  assert.equal(parseVersion('kiro-cli 3.8.2'), '3.8.2');
  assert.equal(parseVersion('v2.1.0-rc.1'), '2.1.0-rc.1');
  assert.equal(parseVersion('v2.1.0+build.4'), '2.1.0+build.4');

  const wire = new Wire(
    process.execPath,
    ['-e', "const rl = require('readline').createInterface({input:process.stdin}); rl.on('line', l => { const r = JSON.parse(l); setTimeout(() => console.log(JSON.stringify({jsonrpc:'2.0',id:r.id,result:{ok:true}})), 80); });"],
    tmpdir(),
    process.env,
    () => {},
    () => {},
  );
  onCleanup(t, () => wire.close());
  const res = await wire.rpc('slow/op', {}, 0);
  assert.deepEqual(res, { ok: true });
});

test('P2-1: closeReport normalizes subdir cwd_write targets to git_root without duplicates', t => {
  const dir = temp(t);
  const dbDir = temp(t);
  git(dir, 'init', '-q');
  const sub = join(dir, 'sub');
  mkdirSync(sub, { recursive: true });
  writeFileSync(join(sub, 'a.txt'), 'original');
  git(dir, 'add', 'sub/a.txt');
  git(dir, '-c', 'user.name=F', '-c', 'user.email=f@e.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'base');

  const store = new Store(join(dbDir, 'state.sqlite3'));
  onCleanup(t, () => store.dispose());
  const task = store.adopt(reserve(store, sub, 'read').id, process.pid);
  writeFileSync(join(sub, 'a.txt'), 'modified');
  store.event(task, { kind: 'cwd_write', ts: Date.now(), target: 'a.txt' });
  store.finish(task, 'completed', 'done', null);
  const report = store.release(task.id, row => closeReport(store, row));
  assert.deepEqual(report.guard.readonly_violation_files, ['sub/a.txt']);
  assert.deepEqual(report.guard.modified_files, ['sub/a.txt']);
});

test('P2-2 & P2-3: CLI/Hub reject sub-ms timeout and cap live show response at 512 KiB', async t => {
  const dir = temp(t);
  const cwd = join(dir, 'proj');
  mkdirSync(cwd);
  const dbPath = join(dir, 'state.sqlite3');
  const entrypoint = join(import.meta.dirname, '../src/cli.js');
  const env = { ...process.env, CALL_CLI_CONFIG_DIR: dir, CALL_CLI_DB: dbPath };

  const runCliLocal = async (args: string[]) => {
    const child = spawn(process.execPath, [entrypoint, ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    child.stdout.on('data', d => { stdout += String(d); });
    const [code] = await once(child, 'close') as [number | null];
    return { code, stdout };
  };

  const badTimeout = await runCliLocal(['start', 'ask', cwd, 'hi', '--timeout', '0.0004', '--json']);
  assert.equal(badTimeout.code, 2);
  assert.match(badTimeout.stdout, /Invalid timeout/);

  const badCastTimeout = await runCliLocal(['cast', 'ask', cwd, 'hi', '--timeout', '0.0004', '--json']);
  assert.equal(badCastTimeout.code, 2);
  assert.match(badCastTimeout.stdout, /Invalid timeout/);

  // Create one running task with >600 KiB of text_delta events and one normal task.
  const store = new Store(dbPath);
  const bigTask = store.adopt(reserve(store, cwd, 'read').id, process.pid);
  const chunk = 'A'.repeat(100 * 1024);
  for (let i = 0; i < 6; i++) {
    store.event(bigTask, { kind: 'text_delta', ts: Date.now() + i, text: chunk });
  }
  store.event(bigTask, { kind: 'text_delta', ts: Date.now() + 10, text: 'EXTRA_TAIL' });
  const smallTask = store.adopt(reserve(store, cwd, 'read').id, process.pid);
  store.event(smallTask, { kind: 'text_delta', ts: Date.now(), text: 'ok' });
  store.finish(smallTask, 'completed', 'ok', null);
  store.dispose();

  const localShowBig = await runCliLocal(['show', bigTask.id, '--json']);
  assert.equal(localShowBig.code, 0);
  const bigBody = JSON.parse(localShowBig.stdout) as { response: string; response_truncated: boolean };
  assert.equal(bigBody.response.length, 512 * 1024);
  assert.equal(bigBody.response_truncated, true);

  const localShowSmall = await runCliLocal(['show', smallTask.id, '--json']);
  assert.equal(localShowSmall.code, 0);
  const smallBody = JSON.parse(localShowSmall.stdout) as { response: string; response_truncated: boolean };
  assert.equal(smallBody.response, 'ok');
  assert.equal(smallBody.response_truncated, false);

  const probe = createServer();
  probe.listen(0, '127.0.0.1');
  await once(probe, 'listening');
  const addr = probe.address();
  assert.ok(addr && typeof addr !== 'string');
  await new Promise<void>(resolve => probe.close(() => resolve()));

  const controller = new AbortController();
  const ready = Promise.withResolvers<string>();
  const server = serveHub({
    bind: '127.0.0.1:' + addr.port,
    entrypoint,
    env,
    signal: controller.signal,
    onListen: ready.resolve,
  });
  onCleanup(t, async () => {
    controller.abort();
    await server;
  });
  const origin = 'http://' + await Promise.race([ready.promise, server.then(() => assert.fail('hub exited'))]);

  const hubBadTimeout = await fetch(origin + '/v1/tasks', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ scene: 'ask', cwd, task: 'hi', timeout: 0.0004 }),
  });
  assert.equal(hubBadTimeout.status, 400);

  const hubShowBig = await fetch(origin + '/v1/tasks/' + bigTask.id);
  assert.equal(hubShowBig.status, 200);
  const hubBigJson = await hubShowBig.json() as { response: string; response_truncated: boolean };
  assert.equal(hubBigJson.response.length, 512 * 1024);
  assert.equal(hubBigJson.response_truncated, true);
});

test('P1: OAR deliver interrupt returns non-blocking completion allowing concurrent follow-up interrupt', async t => {
  const cwd = temp(t);
  const contStarted = Promise.withResolvers<void>();
  let turnIndex = 0;
  const baseRuntime = scriptedRuntime({
    async turn(turn) {
      turnIndex++;
      if (turnIndex <= 2) {
        if (turnIndex === 2) contStarted.resolve();
        while (!turn.signal.aborted) await delay(10);
        return;
      }
      await delay(30);
      turn.say('oar-third=' + turn.input);
    },
  });
  const noSteerRuntime: Runtime = {
    ...baseRuntime,
    async session(inst, opts) {
      const s = await baseRuntime.session(inst, opts);
      delete (s as { steer?: unknown }).steer;
      return s;
    },
  };
  const runtime = oarRuntime(noSteerRuntime);
  const events: RuntimeEvent[] = [];
  const session = await runtime.open(openOptions(cwd, e => events.push(e)));
  onCleanup(t, () => session.dispose());
  const p1 = session.prompt('first', 'id-1');
  await delay(20);
  const cont = await session.deliver('second', 'id-2', 'interrupt');
  assert.ok(cont.landed === 'prompted' || cont.landed === 'queued');
  assert.ok(cont.completion);
  await contStarted.promise;
  // Continuation is still running (completion has not resolved), yet a second interrupt works cleanly.
  const third = await session.deliver('third-input', 'id-3', 'interrupt');
  assert.ok(third.landed === 'prompted' || third.landed === 'queued');
  assert.ok(third.completion);
  await third.completion;
  await cont.completion;
  await p1;
  assert.ok(events.some(e => e.kind === 'text_delta' && e.text?.includes('oar-third=third-input')));
});

test('Windows CI fix: canonicalPath resolves aliased directories consistently across gitRoot, WorkspaceMonitor, and closeReport', t => {
  const dir = temp(t);
  const dbDir = temp(t);
  const repo = join(dir, 'repo');
  const alias = join(dir, 'repo-alias');
  const sub = join(repo, 'sub');
  mkdirSync(sub, { recursive: true });
  git(repo, 'init', '-q');
  writeFileSync(join(sub, 'a.txt'), 'original');
  git(repo, 'add', 'sub/a.txt');
  git(repo, '-c', 'user.name=F', '-c', 'user.email=f@e.invalid', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'base');

  symlinkSync(repo, alias, process.platform === 'win32' ? 'junction' : 'dir');
  const unnormalizedSub = join(alias, '.', 'sub');

  assert.equal(canonicalPath(alias), canonicalPath(repo));
  assert.equal(gitRoot(unnormalizedSub), canonicalPath(repo));

  const events: RuntimeEvent[] = [];
  const monitor = new WorkspaceMonitor(unnormalizedSub, event => events.push(event));
  onCleanup(t, () => monitor.close());

  const store = new Store(join(dbDir, 'state.sqlite3'));
  onCleanup(t, () => store.dispose());
  const task = store.adopt(reserve(store, unnormalizedSub, 'read').id, process.pid);

  writeFileSync(join(sub, 'a.txt'), 'edited');
  writeFileSync(join(sub, 'b.txt'), 'added');
  monitor.reconcile();
  assert.deepEqual(events.map(e => e.target).sort(), ['a.txt', 'b.txt']);
  for (const event of events) store.event(task, event);
  store.finish(task, 'completed', 'done', null);

  const report = store.release(task.id, row => closeReport(store, row));
  assert.deepEqual(report.guard.readonly_violation_files, ['sub/a.txt', 'sub/b.txt']);
  assert.deepEqual(report.guard.modified_files, ['sub/a.txt', 'sub/b.txt']);
});

test('v2.1.2: Pulse.frame lifecycle distinguishes active, terminal-unclosed (finished), and closed with deterministic snapshots and <=499B compactFrame', async t => {
  const { store, cwd } = sandbox(t);
  const task = store.adopt(reserve(store, cwd, 'write').id, process.pid);
  const start = task.created_at;
  const pulse = new Pulse(start);

  const activeExploring = pulse.frame(task, 'pulse', start + 1_000);
  assert.equal(activeExploring.shape, 'exploring');
  assert.equal(activeExploring.suggested_action, 'watch');
  assert.equal(activeExploring.next_hint, 'call-cli watch ' + task.id);
  assert.deepEqual(activeExploring.pending_questions, []);
  assert.equal(activeExploring.question_preview, null);

  const writeEvent: RuntimeEvent = { kind: 'cwd_write', target: 'src/a.ts', ts: start };
  const questionEvent: RuntimeEvent = {
    kind: 'text_delta',
    ts: start,
    text: 'CALLCLI_QUESTION q_unanswered: Need input?\n',
  };
  const exitEvent: RuntimeEvent = { kind: 'transport_exit', ts: start };

  const s1 = store.event(task, writeEvent)!;
  pulse.apply(writeEvent, s1);
  const activeProgressing = pulse.frame(task, 'milestone', start + 2_000);
  assert.equal(activeProgressing.shape, 'progressing');
  assert.equal(activeProgressing.suggested_action, 'watch');
  assert.equal(activeProgressing.cwd_writes_recent, 1);

  const s2 = store.event(task, questionEvent)!;
  pulse.apply(questionEvent, s2);
  const activeWaiting = pulse.frame(task, 'question', start + 3_000);
  assert.equal(activeWaiting.shape, 'waiting_input');
  assert.equal(activeWaiting.suggested_action, 'answer');
  assert.equal(activeWaiting.next_hint, 'call-cli answer ' + task.id);
  assert.deepEqual(activeWaiting.pending_questions, ['q_unanswered']);
  assert.equal(activeWaiting.question_preview, 'q_unanswered: Need input?');

  const s3 = store.event(task, exitEvent)!;
  pulse.apply(exitEvent, s3);
  assert.ok(store.finish(task, 'completed', 'done', null));

  const done = store.task(task.id);
  const finishedAt = done.finished_at!;
  const earlyFrame = pulse.frame(done, 'pulse', finishedAt + 1_000);
  const laterFrame = pulse.frame(done, 'pulse', finishedAt + 600_000);
  assert.deepEqual(laterFrame, earlyFrame);
  assert.equal(earlyFrame.shape, 'finished');
  assert.equal(earlyFrame.suggested_action, 'close');
  assert.equal(earlyFrame.next_hint, 'call-cli close ' + done.id);
  assert.equal(earlyFrame.last_stage, 'completed');
  assert.equal(earlyFrame.cwd_writes_recent, 1);
  assert.equal(earlyFrame.elapsed_s, Math.max(0, Math.floor((finishedAt - done.created_at) / 1000)));
  assert.deepEqual(earlyFrame.pending_questions, []);
  assert.equal(earlyFrame.question_preview, null);

  for (const status of ['failed', 'abandoned'] as const) {
    const f = pulse.frame({ ...done, status }, 'done', finishedAt + 600_000);
    assert.equal(f.shape, 'finished');
    assert.equal(f.suggested_action, 'close');
    assert.equal(f.next_hint, 'call-cli close ' + done.id);
    assert.equal(f.last_stage, status);
  }

  const closedFrame = pulse.frame(done, 'pulse', finishedAt + 600_000, { released: true });
  assert.equal(closedFrame.shape, 'closed');
  assert.equal(closedFrame.suggested_action, 'no_action');
  assert.equal(closedFrame.next_hint, 'call-cli show ' + done.id);
  assert.equal(closedFrame.last_stage, 'completed');
  assert.equal(closedFrame.cwd_writes_recent, 1);
  assert.deepEqual(closedFrame.pending_questions, []);
  assert.equal(closedFrame.question_preview, null);

  assert.ok(Buffer.byteLength(compactFrame(earlyFrame)) <= 499);
  assert.ok(Buffer.byteLength(compactFrame(closedFrame)) <= 499);
  const longMemberTask = { ...done, member: 'very-long-member-name-'.repeat(12) };
  assert.ok(Buffer.byteLength(compactFrame(pulse.frame(longMemberTask, 'done', finishedAt + 600_000))) <= 499);
  assert.ok(Buffer.byteLength(compactFrame(pulse.frame(longMemberTask, 'done', finishedAt + 600_000, { released: true }))) <= 499);

  const watchedDone = await watchTask(store, done.id, parseSignals('done'), 1000);
  assert.equal(watchedDone.signal, 'done');
  assert.equal(watchedDone.shape, 'finished');
  assert.equal(watchedDone.suggested_action, 'close');
  assert.equal(watchedDone.next_hint, 'call-cli close ' + done.id);
  assert.deepEqual(watchedDone.pending_questions, []);
  assert.equal(watchedDone.question_preview, null);

  const watchedQuestionTimeout = await watchTask(store, done.id, parseSignals('question'), 0);
  assert.equal(watchedQuestionTimeout.signal, 'timeout');
  assert.equal(watchedQuestionTimeout.shape, 'finished');
  assert.equal(watchedQuestionTimeout.suggested_action, 'close');
  assert.deepEqual(watchedQuestionTimeout.pending_questions, []);

  store.release(done.id, row => closeReport(store, row));
  const watchedClosed = await watchTask(store, done.id, parseSignals('done'), 1000);
  assert.equal(watchedClosed.signal, 'done');
  assert.equal(watchedClosed.shape, 'closed');
  assert.equal(watchedClosed.suggested_action, 'no_action');
  assert.equal(watchedClosed.next_hint, 'call-cli show ' + done.id);
  assert.deepEqual(watchedClosed.pending_questions, []);
  assert.equal(watchedClosed.question_preview, null);
});

test('v2.1.2: CLI pulse, show, and watch --until done reflect unclosed (finished) vs closed task lifecycle', async t => {
  const dir = temp(t);
  const cwd = join(dir, 'project');
  mkdirSync(cwd);
  const dbPath = join(dir, 'state.sqlite3');
  const entrypoint = join(import.meta.dirname, '../src/cli.js');

  const store = new Store(dbPath);
  const task = store.adopt(reserve(store, cwd, 'write').id, process.pid);
  store.event(task, { kind: 'cwd_write', ts: task.created_at, target: 'a.txt' });
  store.event(task, { kind: 'text_delta', ts: task.created_at, text: 'CALLCLI_QUESTION q_hist: Historical question?\n' });
  assert.ok(store.finish(task, 'completed', 'all good', null));
  store.dispose();

  const env: NodeJS.ProcessEnv = {
    ...Object.fromEntries(
      Object.entries(process.env).filter(([name]) => !HOST_SESSION_VARS.test(name) && !name.startsWith('CALL_CLI_')),
    ),
    CALL_CLI_DB: dbPath,
    CALL_CLI_CONFIG_DIR: dir,
  };
  const runCli = async (args: string[]) => {
    const child = spawn(process.execPath, [entrypoint, ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    child.stdout.on('data', chunk => { stdout += String(chunk); });
    child.stderr.on('data', chunk => { stderr += String(chunk); });
    const [code] = await once(child, 'close') as [number | null];
    return { code, stdout, stderr };
  };

  interface PulsePayload {
    signal: string;
    shape: string;
    suggested_action: string;
    next_hint: string;
    pending_questions: string[];
    question_preview: string | null;
  }

  const pulseUnclosed = await runCli(['pulse', task.id, '--json']);
  assert.equal(pulseUnclosed.code, 0, pulseUnclosed.stderr + pulseUnclosed.stdout);
  const pulseUnclosedJson = JSON.parse(pulseUnclosed.stdout) as PulsePayload;
  assert.equal(pulseUnclosedJson.shape, 'finished');
  assert.equal(pulseUnclosedJson.suggested_action, 'close');
  assert.equal(pulseUnclosedJson.next_hint, 'call-cli close ' + task.id);
  assert.deepEqual(pulseUnclosedJson.pending_questions, []);
  assert.equal(pulseUnclosedJson.question_preview, null);

  const showUnclosed = await runCli(['show', task.id, '--json']);
  assert.equal(showUnclosed.code, 0, showUnclosed.stderr + showUnclosed.stdout);
  const showUnclosedJson = JSON.parse(showUnclosed.stdout) as {
    pending_questions: Array<{ id: string; text: string }>;
    pulse: PulsePayload;
  };
  assert.equal(showUnclosedJson.pulse.shape, 'finished');
  assert.equal(showUnclosedJson.pulse.suggested_action, 'close');
  assert.equal(showUnclosedJson.pulse.next_hint, 'call-cli close ' + task.id);
  assert.deepEqual(showUnclosedJson.pulse.pending_questions, []);
  assert.equal(showUnclosedJson.pulse.question_preview, null);
  assert.deepEqual(showUnclosedJson.pending_questions, [{ id: 'q_hist', text: 'Historical question?' }]);

  const watchUnclosed = await runCli(['watch', task.id, '--until', 'done', '--timeout', '5', '--json']);
  assert.equal(watchUnclosed.code, 0, watchUnclosed.stderr + watchUnclosed.stdout);
  assert.ok(Buffer.byteLength(watchUnclosed.stdout.trim()) <= 499);
  const watchUnclosedJson = JSON.parse(watchUnclosed.stdout) as PulsePayload;
  assert.equal(watchUnclosedJson.signal, 'done');
  assert.equal(watchUnclosedJson.shape, 'finished');
  assert.equal(watchUnclosedJson.suggested_action, 'close');
  assert.equal(watchUnclosedJson.next_hint, 'call-cli close ' + task.id);

  const closedRes = await runCli(['close', task.id, '--json']);
  assert.equal(closedRes.code, 0, closedRes.stderr + closedRes.stdout);

  const pulseClosed = await runCli(['pulse', task.id, '--json']);
  assert.equal(pulseClosed.code, 0, pulseClosed.stderr + pulseClosed.stdout);
  const pulseClosedJson = JSON.parse(pulseClosed.stdout) as PulsePayload;
  assert.equal(pulseClosedJson.shape, 'closed');
  assert.equal(pulseClosedJson.suggested_action, 'no_action');
  assert.equal(pulseClosedJson.next_hint, 'call-cli show ' + task.id);
  assert.deepEqual(pulseClosedJson.pending_questions, []);
  assert.equal(pulseClosedJson.question_preview, null);

  const showClosed = await runCli(['show', task.id, '--json']);
  assert.equal(showClosed.code, 0, showClosed.stderr + showClosed.stdout);
  const showClosedJson = JSON.parse(showClosed.stdout) as { pulse: PulsePayload };
  assert.equal(showClosedJson.pulse.shape, 'closed');
  assert.equal(showClosedJson.pulse.suggested_action, 'no_action');
  assert.equal(showClosedJson.pulse.next_hint, 'call-cli show ' + task.id);
  assert.deepEqual(showClosedJson.pulse.pending_questions, []);
  assert.equal(showClosedJson.pulse.question_preview, null);

  const watchClosed = await runCli(['watch', task.id, '--until', 'done', '--timeout', '5', '--json']);
  assert.equal(watchClosed.code, 0, watchClosed.stderr + watchClosed.stdout);
  assert.ok(Buffer.byteLength(watchClosed.stdout.trim()) <= 499);
  const watchClosedJson = JSON.parse(watchClosed.stdout) as PulsePayload;
  assert.equal(watchClosedJson.signal, 'done');
  assert.equal(watchClosedJson.shape, 'closed');
  assert.equal(watchClosedJson.suggested_action, 'no_action');
  assert.equal(watchClosedJson.next_hint, 'call-cli show ' + task.id);
});

test('v2.1.2: npm test fails fast with clear guidance in an installed runtime directory without tests/', t => {
  const pkgDir = temp(t);
  copyFileSync(join(import.meta.dirname, '../../package.json'), join(pkgDir, 'package.json'));
  const cleanEnv = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.toLowerCase().startsWith('npm_')));
  const cmd = spawnArgs('npm', ['test'], cleanEnv);
  const result = spawnSync(cmd.file, cmd.args, {
    cwd: pkgDir,
    env: cleanEnv,
    encoding: 'utf8',
    windowsHide: true,
    windowsVerbatimArguments: cmd.verbatim,
  });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /source checkout/i);
  assert.match(result.stderr, /call-cli doctor --json/);
  assert.equal(existsSync(join(pkgDir, 'dist-test')), false);
});
