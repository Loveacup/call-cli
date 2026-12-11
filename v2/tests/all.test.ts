import test from 'node:test';
import assert from 'node:assert/strict';
import { appendFileSync, mkdirSync, mkdtempSync, realpathSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { execFileSync, spawn } from 'node:child_process';
import { scriptedRuntime } from '@botiverse/oar/testing';
import { authorize, cooldownScope, SecretStore } from '../src/guard.js';
import { Store, ownsProcess, processStart } from '../src/store.js';
import { compactFrame, Pulse } from '../src/pulse.js';
import { parseSignals, watchTask } from '../src/watch.js';
import { closeReport, coordinationLedger } from '../src/ledger.js';
import { collectGitDiff, snapshotDiff, takeSnapshot } from '../src/snapshot.js';
import { Redactor } from '../src/redaction.js';
import { WorkspaceMonitor } from '../src/workspace-monitor.js';
import { serveHub } from '../src/serve.js';
import { observeOmpTranscript } from '../src/runtimes/omp-transcript.js';
import { Registry } from '../src/registry.js';
import { parseScene } from '../src/scenes.js';
import { kiroArguments, kiroProfile } from '../src/runtimes/kiro.js';
import { hermesProfile } from '../src/runtimes/hermes.js';
import { ompProfile } from '../src/runtimes/omp.js';
import { AcpSession } from '../src/runtimes/acp.js';
import { oarRuntime } from '../src/runtimes/oar-adapter.js';
import type { OpenOptions } from '../src/runtimes/types.js';
import type { RuntimeEvent, Task } from '../src/types.js';

function temp(t: { after: (fn: () => void) => void }): string {
  const path = mkdtempSync(join(tmpdir(), 'call-cli-test-'));
  t.after(() => rmSync(path, { recursive: true, force: true }));
  return path;
}

function sandbox(t: { after: (fn: () => void) => void }) {
  const path = temp(t);
  const cwd = join(path, 'project');
  mkdirSync(cwd);
  const store = new Store(join(path, 'state.sqlite3'));
  t.after(() => store.dispose());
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
  symlinkSync(cwd, alias, 'dir');
  const first = reserve(store, cwd, 'write');
  const second = new Store(store.path);
  try {
    assert.throws(() => reserve(second, alias, 'write'), /Writer already reserved/);
    assert.throws(() => reserve(second, nested, 'write'), /Writer already reserved/);
    assert.equal(reserve(second, nested, 'read').cwd, realpathSync(nested));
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
  t.after(() => other.dispose());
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
  t.after(() => new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve())));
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
const openOptions = (cwd: string, observe: OpenOptions['observe'] = () => {}): OpenOptions =>
  ({ cwd, env: process.env, observe });

test('Kiro adapter refuses hot steer and uses a negotiated cancel/load to continue', async t => {
  const cwd = temp(t);
  const event: RuntimeEvent[] = [];
  const options = openOptions(cwd, e => event.push(e));
  const profile = { ...kiroProfile, binary: process.execPath };
  const session = new AcpSession(profile, options, [nativeFixture, 'kiro']);
  t.after(() => session.dispose());
  assert.deepEqual(kiroArguments('3.8.2', options), ['acp', '--agent-engine', 'v3']);
  assert.deepEqual(kiroArguments('2.9.0', options), ['acp']);
  await session.initialize();
  const prompt = session.prompt('original', 'orig');
  const refusal = await session.deliver('redirect', 'one', 'now');
  assert.equal(refusal.landed, 'rejected');
  assert.match(refusal.reason ?? '', /T2.*no hot steer/);
  const update = await session.deliver('next after cancel', 'two', 'interrupt');
  await prompt;
  assert.equal(update.landed, 'prompted');
  assert.equal(event.find(e => e.input_id === 'two')?.kind, 'user_message');
});

test('OMP native steering handshake and user-message chunks flow through ACP', async t => {
  const cwd = temp(t);
  const events: RuntimeEvent[] = [];
  const session = new AcpSession({ ...ompProfile, binary: process.execPath },
    openOptions(cwd, event => events.push(event)), [nativeFixture, 'omp']);
  t.after(() => session.dispose());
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
  t.after(() => session.dispose());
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
  t.after(() => session.dispose());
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
  t.after(() => monitor.close());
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
  t.after(() => session.dispose());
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
  t.after(async () => {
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
