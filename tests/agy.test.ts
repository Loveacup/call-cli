import test, { type TestContext } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { AGY_SHORTHANDS, applyAgySwarmPrompt, resolveAgyTarget, stripLeadingSwarmToken } from '../src/agy.js';
import { HOST_SESSION_VARS, isLocalHost, quoteCmdArg, resolveWindowsBinary, SecretStore, spawnArgs } from '../src/guard.js';
import { closeReport } from '../src/ledger.js';
import { Remote } from '../src/remote.js';
import { compose, parseScene } from '../src/scenes.js';
import { serveHub } from '../src/serve.js';
import { takeSnapshot } from '../src/snapshot.js';
import { Store } from '../src/store.js';

const cliEntrypoint = join(import.meta.dirname, '../src/cli.js');
const repoRoot = join(import.meta.dirname, '../..');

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

function temp(t: CleanupContext, prefix = 'call-cli-agy-test-'): string {
  const dir = mkdtempSync(join(tmpdir(), prefix));
  onCleanup(t, () => rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 50 }));
  return dir;
}

function cleanCliEnv(extra: NodeJS.ProcessEnv = {}): NodeJS.ProcessEnv {
  const base = Object.fromEntries(
    Object.entries(process.env).filter(([name]) =>
      !HOST_SESSION_VARS.test(name) && !name.startsWith('CALL_CLI_') && name.toLowerCase() !== 'path'),
  );
  return { ...base, PATH: process.env.PATH ?? process.env.Path ?? '', ...extra };
}

async function runCli(args: string[], env: NodeJS.ProcessEnv) {
  const child = spawn(process.execPath, [cliEntrypoint, ...args], { env, stdio: ['ignore', 'pipe', 'pipe'] });
  let stdout = '';
  let stderr = '';
  child.stdout.on('data', chunk => { stdout += String(chunk); });
  child.stderr.on('data', chunk => { stderr += String(chunk); });
  const [code] = await once(child, 'close') as [number | null];
  return { code, stdout, stderr };
}

function writeSopsMock(binDir: string): void {
  const jsPath = join(binDir, 'sops-mock.mjs');
  writeFileSync(jsPath, [
    "import { readFileSync } from 'node:fs';",
    'const args = process.argv.slice(2);',
    "if (args[0] === '--version') { console.log('sops 3.9.0'); process.exit(0); }",
    "if (args[0] === '--decrypt') {",
    "  if (process.env.CALL_CLI_FAIL_SOPS === '1') process.exit(1);",
    "  process.stdout.write(readFileSync(args.at(-1), 'utf8'));",
    '  process.exit(0);',
    '}',
    'process.exit(1);',
    '',
  ].join('\n'));
  if (process.platform === 'win32') {
    writeFileSync(join(binDir, 'sops.cmd'), `@echo off\r\n"${process.execPath}" "${jsPath}" %*\r\n`);
  } else {
    const shPath = join(binDir, 'sops');
    writeFileSync(shPath, `#!/bin/sh\nexec ${JSON.stringify(process.execPath)} ${JSON.stringify(jsPath)} "$@"\n`);
    chmodSync(shPath, 0o755);
  }
}

test('2A-1: resolveAgyTarget resolves all 11 shorthands (+s suffix), full models, and fail-closed errors', () => {
  const expected: ReadonlyArray<readonly [string, string]> = [
    ['oc', 'gemini-pro-orchestrator'],
    ['oa', 'gemini-pro-orchestrator-argon'],
    ['on', 'gemini-pro-orchestrator-neon'],
    ['4c', 'gemini-4-carbon'],
    ['g4c', 'gemini-4-carbon'],
    ['4a', 'gemini-pro-orchestrator-argon'],
    ['g4a', 'gemini-pro-orchestrator-argon'],
    ['4h', 'gemini-4-hydrogen'],
    ['g4h', 'gemini-4-hydrogen'],
    ['4n', 'gemini-4-neon'],
    ['g4n', 'gemini-4-neon'],
  ];
  assert.equal(Object.keys(AGY_SHORTHANDS).length, expected.length);

  for (const [short, full] of expected) {
    assert.deepEqual(resolveAgyTarget('antigravity', short, undefined), { model: full, agyMode: 'single' });
    assert.deepEqual(resolveAgyTarget('antigravity', short.toUpperCase(), 'single'), { model: full, agyMode: 'single' });
    assert.deepEqual(resolveAgyTarget('antigravity', short + 's', undefined), { model: full, agyMode: 'swarm' });
    assert.deepEqual(resolveAgyTarget('antigravity', ' ' + short.toUpperCase() + 'S ', 'swarm'), { model: full, agyMode: 'swarm' });
    assert.throws(() => resolveAgyTarget('antigravity', short + 's', 'single'), { exitCode: 2, message: /Conflicting AGY shorthand/ });
    assert.throws(() => resolveAgyTarget('antigravity', short, 'swarm'), { exitCode: 2, message: /Conflicting AGY shorthand/ });
  }

  for (const fullModel of [
    'gemini-pro-orchestrator-neon',
    'claude-opus-5-5',
    'gpt-5.4',
    'o3-mini',
    'o4-mini',
    'o3',
    '4o',
    '4o-mini',
    '4.1',
    'oai-model',
    'onyx',
    'custom-agy-model',
  ]) {
    assert.deepEqual(resolveAgyTarget('antigravity', fullModel, undefined), { model: fullModel, agyMode: null });
    assert.deepEqual(resolveAgyTarget('antigravity', fullModel, 'single'), { model: fullModel, agyMode: 'single' });
    assert.deepEqual(resolveAgyTarget('antigravity', fullModel, 'swarm'), { model: fullModel, agyMode: 'swarm' });
  }

  assert.deepEqual(resolveAgyTarget('antigravity', null, undefined), { model: null, agyMode: null });
  assert.deepEqual(resolveAgyTarget('antigravity', null, 'swarm'), { model: null, agyMode: 'swarm' });

  for (const nonAgy of ['omp', 'codex', 'hermes', 'kiro', 'custom-agy']) {
    assert.deepEqual(resolveAgyTarget(nonAgy, 'ons', undefined), { model: 'ons', agyMode: null });
    assert.throws(() => resolveAgyTarget(nonAgy, null, 'swarm'), { exitCode: 2, message: /only supported for member antigravity/ });
  }

  assert.throws(() => resolveAgyTarget('antigravity', null, 'multi'), { exitCode: 2, message: /Invalid --agy-mode/ });
  assert.throws(() => resolveAgyTarget('antigravity', null, ''), { exitCode: 2, message: /Invalid --agy-mode/ });

  for (const malformed of ['onss', 'ocst', 'g4ht', 'oct', '4hs-high', 'ons-low', '4x', 'g4x']) {
    assert.throws(
      () => resolveAgyTarget('antigravity', malformed, undefined),
      { exitCode: 2, message: /Malformed AGY model shorthand.*oc\/oa\/on\/4c\/4a\/4h\/4n\/g4c\/g4a\/g4h\/g4n/ },
    );
  }
});

test('2A-1: AGY swarm prefixes /swarm without doubling leading /swarm token', () => {
  const scene = parseScene('ask', '---\naccess: read\nmode: cast\ndescription: Ask\n---\nAnswer concisely.');
  const normal = applyAgySwarmPrompt(compose(scene, stripLeadingSwarmToken('Inspect auth'), null), 'swarm');
  assert.ok(normal.startsWith('/swarm\n'));
  assert.equal(normal.match(/\/swarm\b/gi)?.length ?? 0, 1);

  for (const raw of ['/swarm Check logs', '  /SWARM\nCheck logs', '/swarm']) {
    const cleaned = stripLeadingSwarmToken(raw);
    const composed = applyAgySwarmPrompt(compose(scene, cleaned, null), 'swarm');
    assert.ok(composed.startsWith('/swarm\n'));
    assert.equal(composed.match(/\/swarm\b/gi)?.length ?? 0, 1);
  }

  const keepSubword = applyAgySwarmPrompt(compose(scene, stripLeadingSwarmToken('/swarming check'), null), 'swarm');
  assert.ok(keepSubword.startsWith('/swarm\n'));
  assert.ok(keepSubword.includes('Task\n/swarming check'));

  const single = applyAgySwarmPrompt(compose(scene, 'Check logs', null), 'single');
  assert.equal(single.startsWith('/swarm'), false);
  const plain = applyAgySwarmPrompt(compose(scene, '/swarm Check logs', null), null);
  assert.equal(plain.startsWith('/swarm'), false);
});

test('2A-1: SQLite Store migrates legacy v2 DB without agy_mode idempotently', t => {
  const dir = temp(t);
  const cwd = join(dir, 'proj');
  mkdirSync(cwd);
  const dbPath = join(dir, 'legacy.sqlite3');

  const legacy = new DatabaseSync(dbPath);
  try {
    legacy.exec(`
    CREATE TABLE jobs (
      id TEXT PRIMARY KEY,
      scene TEXT NOT NULL,
      member TEXT NOT NULL,
      model TEXT,
      effort TEXT,
      mode TEXT,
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
  `);
    legacy.prepare(`
    INSERT INTO jobs (id, scene, member, model, effort, mode, cwd, access, tier, status, prompt, before, parent, round, pid, pid_start_time, created_at)
    VALUES ('cc_0011223344556677', 'ask', 'omp', NULL, NULL, NULL, ?, 'read', 'T1_live_steer', 'completed', 'hi', '{}', NULL, 1, 1, 'boot', 1)
  `).run(cwd);
  } finally {
    legacy.close();
  }

  const s1 = new Store(dbPath);
  let swarmTask: ReturnType<Store['reserve']>;
  try {
    const cols = s1.db.prepare('PRAGMA table_info(jobs)').all() as Array<{ name: string }>;
    assert.ok(cols.some(col => col.name === 'agy_mode'));
    assert.equal(s1.task('cc_0011223344556677').agy_mode, null);

    swarmTask = s1.reserve({
      scene: 'ask', member: 'antigravity', tier: 'T1_live_steer', model: 'gemini-pro-orchestrator-neon',
      effort: null, mode: null, agy_mode: 'swarm', cwd, access: 'read', prompt: '/swarm\nhi',
      before: JSON.stringify(takeSnapshot(cwd)), parent: null, round: 1,
    });
  } finally {
    s1.dispose();
  }

  const s2 = new Store(dbPath);
  onCleanup(t, () => s2.dispose());
  assert.equal(s2.task(swarmTask.id).agy_mode, 'swarm');
  assert.equal(s2.listTasks(true, 10).rows.find(r => r.task.id === swarmTask.id)?.task.agy_mode, 'swarm');
});

test('2A-1: CLI & Hub expose agy_mode on list/show/close and enforce agy_mode resume and fail-closed validation', async t => {
  const dir = temp(t);
  const cwd = join(dir, 'proj');
  mkdirSync(cwd);
  const dbPath = join(dir, 'state.sqlite3');
  const env = cleanCliEnv({ CALL_CLI_DB: dbPath, CALL_CLI_CONFIG_DIR: dir });

  const helpRes = await runCli(['start', '--help', '--json'], env);
  assert.equal(helpRes.code, 0);
  const helpJson = JSON.parse(helpRes.stdout) as { usage: string; options: string[] };
  assert.match(helpJson.usage, /--agy-mode/);
  assert.ok(helpJson.options.includes('--agy-mode'));

  const badNonAgy = await runCli(['cast', 'ask', cwd, 'hi', '--to', 'omp', '--agy-mode', 'swarm', '--json'], env);
  assert.equal(badNonAgy.code, 2);
  assert.match(badNonAgy.stdout, /only supported for member antigravity/);

  const badConflict = await runCli(['start', 'ask', cwd, 'hi', '--to', 'agy', '--model', 'ons', '--agy-mode', 'single', '--json'], env);
  assert.equal(badConflict.code, 2);
  assert.match(badConflict.stdout, /Conflicting AGY shorthand/);

  const badMalformed = await runCli(['cast', 'ask', cwd, 'hi', '--to', 'antigravity', '--model', 'onss', '--json'], env);
  assert.equal(badMalformed.code, 2);
  assert.match(badMalformed.stdout, /Malformed AGY model shorthand/);

  const store = new Store(dbPath);
  let reserved: ReturnType<Store['adopt']>;
  try {
    reserved = store.adopt(store.reserve({
      scene: 'work', member: 'antigravity', tier: 'T1_live_steer', model: 'gemini-pro-orchestrator-neon',
      effort: null, mode: null, agy_mode: 'swarm', cwd, access: 'write', prompt: '/swarm\nInspect',
      before: JSON.stringify(takeSnapshot(cwd)), parent: null, round: 1,
    }).id, process.pid);
    store.setSession(reserved, 'nat-agy-1', 'T1_live_steer');
    store.finish(reserved, 'completed', 'ok', null);
  } finally {
    store.dispose();
  }

  const listJson = JSON.parse((await runCli(['list', '--json'], env)).stdout) as { tasks: Array<{ task_id: string; agy_mode: string | null }> };
  assert.equal(listJson.tasks[0].task_id, reserved.id);
  assert.equal(listJson.tasks[0].agy_mode, 'swarm');

  const showJson = JSON.parse((await runCli(['show', reserved.id, '--json'], env)).stdout) as { agy_mode: string | null };
  assert.equal(showJson.agy_mode, 'swarm');

  const closeJson = JSON.parse((await runCli(['close', reserved.id, '--json'], env)).stdout) as { agy_mode: string | null };
  assert.equal(closeJson.agy_mode, 'swarm');

  const badResume = await runCli(['start', 'work', cwd, 'r2', '--to', 'agy', '--resume', reserved.id, '--model', 'on', '--allow-dirty', '--json'], env);
  assert.equal(badResume.code, 2);
  assert.match(badResume.stdout, /Resume requires the original AGY mode/);

  // Verify serveHub POST /v1/tasks validates and forwards agy-mode.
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
    entrypoint: cliEntrypoint,
    env,
    signal: controller.signal,
    onListen: ready.resolve,
  });
  onCleanup(t, async () => {
    controller.abort();
    await server;
  });
  const origin = 'http://' + await Promise.race([ready.promise, server.then(() => assert.fail('hub exited'))]);

  const badHubMode = await fetch(origin + '/v1/tasks', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ scene: 'ask', cwd, task: 'hi', to: 'agy', 'agy-mode': 'invalid' }),
  });
  assert.equal(badHubMode.status, 400);

  const hubResumeMismatch = await fetch(origin + '/v1/tasks', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ scene: 'work', cwd, task: 'r2', to: 'agy', resume: reserved.id, 'agy-mode': 'single', 'allow-dirty': true }),
  });
  assert.equal(hubResumeMismatch.status, 409);
  assert.equal(hubResumeMismatch.headers.get('x-call-cli-exit'), '2');
  assert.match((await hubResumeMismatch.json()).error, /Resume requires the original AGY mode/);
});

test('2A-2: serveHub & Remote default to flat CALL_CLI_SERVE_TOKEN with dotted fallback on non-loopback hosts', async t => {
  assert.equal(isLocalHost('127.0.0.1'), true);
  assert.equal(isLocalHost('localhost'), true);
  assert.equal(isLocalHost('::1'), true);
  assert.equal(isLocalHost('[::1]'), true);
  assert.equal(isLocalHost('0.0.0.0'), false);
  assert.equal(isLocalHost('198.51.100.10'), false);

  const dir = temp(t);
  const binDir = join(dir, 'bin');
  mkdirSync(binDir);
  writeSopsMock(binDir);

  const flatSops = join(dir, 'flat.sops.json');
  const nestedSops = join(dir, 'nested.sops.json');
  const emptyFlatSops = join(dir, 'empty-flat.sops.json');
  const customSops = join(dir, 'custom.sops.json');
  const flatToken = 'test-hub-bearer-token-flat-0123456789';
  const nestedToken = 'test-hub-bearer-token-nest-0123456789';
  const customToken = 'test-hub-bearer-token-cust-0123456789';
  writeFileSync(flatSops, JSON.stringify({ CALL_CLI_SERVE_TOKEN: flatToken, call_cli: { serve_token: nestedToken } }));
  writeFileSync(nestedSops, JSON.stringify({ call_cli: { serve_token: nestedToken } }));
  writeFileSync(emptyFlatSops, JSON.stringify({ CALL_CLI_SERVE_TOKEN: '', call_cli: { serve_token: nestedToken } }));
  writeFileSync(customSops, JSON.stringify({ CALL_CLI_SERVE_TOKEN: flatToken, custom: { hub_key: customToken } }));

  const envWithSops = (sopsFile: string, extra: NodeJS.ProcessEnv = {}) => cleanCliEnv({
    PATH: binDir + delimiter + (process.env.PATH ?? process.env.Path ?? ''),
    CALL_CLI_SOPS_FILE: sopsFile,
    CALL_CLI_CONFIG_DIR: dir,
    CALL_CLI_DB: join(dir, 'state.sqlite3'),
    ...extra,
  });

  // Direct SecretStore resolution precedence + fail-closed invalid flat value.
  assert.equal(
    new SecretStore(flatSops).resolveFirst(envWithSops(flatSops), ['CALL_CLI_SERVE_TOKEN', 'call_cli.serve_token']),
    flatToken,
  );
  assert.equal(
    new SecretStore(nestedSops).resolveFirst(envWithSops(nestedSops), ['CALL_CLI_SERVE_TOKEN', 'call_cli.serve_token']),
    nestedToken,
  );
  assert.throws(
    () => new SecretStore(emptyFlatSops).resolveFirst(envWithSops(emptyFlatSops), ['CALL_CLI_SERVE_TOKEN', 'call_cli.serve_token']),
    /did not resolve/,
  );

  // Non-loopback serveHub resolves flat CALL_CLI_SERVE_TOKEN and enforces Bearer auth.
  for (const scenario of [
    { sopsFile: flatSops, token: flatToken, extra: {} },
    { sopsFile: nestedSops, token: nestedToken, extra: {} },
    { sopsFile: customSops, token: customToken, extra: { CALL_CLI_SERVE_TOKEN_REF: 'custom.hub_key' } },
  ]) {
    const probe = createServer();
    probe.listen(0, '0.0.0.0');
    await once(probe, 'listening');
    const addr = probe.address();
    assert.ok(addr && typeof addr !== 'string');
    await new Promise<void>(resolve => probe.close(() => resolve()));

    const controller = new AbortController();
    const ready = Promise.withResolvers<string>();
    const server = serveHub({
      bind: '0.0.0.0:' + addr.port,
      entrypoint: cliEntrypoint,
      env: envWithSops(scenario.sopsFile, scenario.extra),
      signal: controller.signal,
      onListen: ready.resolve,
    });
    try {
      await Promise.race([ready.promise, server.then(() => assert.fail('hub exited'))]);
      const origin = 'http://127.0.0.1:' + addr.port;
      const unauth = await fetch(origin + '/v1/health');
      assert.equal(unauth.status, 401);
      const authed = await fetch(origin + '/v1/health', { headers: { authorization: 'Bearer ' + scenario.token } });
      assert.equal(authed.status, 200);
      assert.equal((await authed.json()).authenticated, true);
    } finally {
      controller.abort();
      await server;
    }
  }

  // Verify Remote attaches SOPS Bearer header automatically for non-loopback hosts only.
  const originalFetch = globalThis.fetch;
  const savedEnv = {
    sops: process.env.CALL_CLI_SOPS_FILE,
    cfg: process.env.CALL_CLI_CONFIG_DIR,
    ref: process.env.CALL_CLI_REMOTE_TOKEN_REF,
    path: process.env.PATH,
    Path: process.env.Path,
  };
  const seenHeaders: Array<{ url: string; auth: string | undefined }> = [];
  globalThis.fetch = (async (input: string | URL | Request, init?: RequestInit) => {
    const auth = (init?.headers as Record<string, string> | undefined)?.authorization;
    seenHeaders.push({ url: String(input), auth });
    return new Response(JSON.stringify({ status: 'ready' }), {
      status: 200,
      headers: { 'content-type': 'application/json', 'x-call-cli-exit': '0' },
    });
  }) as typeof fetch;

  try {
    delete process.env.CALL_CLI_REMOTE_TOKEN_REF;
    process.env.CALL_CLI_CONFIG_DIR = dir;
    delete process.env.Path;
    process.env.PATH = binDir + delimiter + (savedEnv.path ?? savedEnv.Path ?? '');

    process.env.CALL_CLI_SOPS_FILE = flatSops;
    await new Remote('http://198.51.100.10:18992').request('/v1/health');
    assert.equal(seenHeaders.at(-1)?.auth, 'Bearer ' + flatToken);

    process.env.CALL_CLI_SOPS_FILE = nestedSops;
    await new Remote('http://198.51.100.10:18992').request('/v1/health');
    assert.equal(seenHeaders.at(-1)?.auth, 'Bearer ' + nestedToken);

    process.env.CALL_CLI_FAIL_SOPS = '1';
    for (const localUrl of ['http://127.0.0.1:18992', 'http://localhost:18992', 'http://[::1]:18992']) {
      await new Remote(localUrl).request('/v1/health');
      assert.equal(seenHeaders.at(-1)?.auth, undefined);
    }
  } finally {
    delete process.env.CALL_CLI_FAIL_SOPS;
    globalThis.fetch = originalFetch;
    const restore = (key: keyof NodeJS.ProcessEnv, val: string | undefined) => {
      if (val === undefined) delete process.env[key];
      else process.env[key] = val;
    };
    restore('CALL_CLI_SOPS_FILE', savedEnv.sops);
    restore('CALL_CLI_CONFIG_DIR', savedEnv.cfg);
    restore('CALL_CLI_REMOTE_TOKEN_REF', savedEnv.ref);
    restore('PATH', savedEnv.path);
    restore('Path', savedEnv.Path);
  }
});

test('2A-2: Windows launchers and spawnArgs quoting are present and free of personal paths', t => {
  const windowsDir = join(repoRoot, 'integrations/windows');
  const cmd = readFileSync(join(windowsDir, 'call-cli-v2.cmd'), 'utf8');
  const ps1 = readFileSync(join(windowsDir, 'serve-start.ps1'), 'utf8');
  const common = readFileSync(join(windowsDir, 'serve-common.ps1'), 'utf8');
  const tray = readFileSync(join(windowsDir, 'serve-tray.ps1'), 'utf8');
  const vbs = readFileSync(join(windowsDir, 'serve-tray.vbs'), 'utf8');
  const deploy = readFileSync(join(windowsDir, 'deploy-serve-tray.ps1'), 'utf8');
  assert.match(cmd, /%USERPROFILE%\\\.local\\share\\call-cli-v2\\dist\\src\\cli\.js/);
  assert.match(cmd, /exit \/b %ERRORLEVEL%/);
  assert.match(common, /SOPS_AGE_KEY_FILE/);
  assert.match(common, /\.config\\sops\\age\\keys\.txt/);
  assert.match(common, /sops\\age\\keys\.txt/);
  assert.match(ps1, /Initialize-CallCliServeEnvironment/);
  assert.match(ps1, /serve --bind \$Bind/);
  assert.match(tray, /System\.Windows\.Forms\.NotifyIcon/);
  assert.match(tray, /System\.Threading\.Mutex/);
  assert.match(tray, /serve\.log/);
  assert.match(tray, /restart\.request/);
  assert.match(tray, /Restart-Serve/);
  assert.match(vbs, /shell\.Run\(cmd, 0, True\)/);
  assert.match(deploy, /Export-ScheduledTask/);
  assert.match(deploy, /Register-ScheduledTask/);
  assert.match(deploy, /serve-tray\.vbs/);
  for (const content of [cmd, ps1, common, tray, vbs, deploy]) {
    assert.equal(/\/Users\/|C:\\Users\\[^\\]*alex|\/Volumes\//i.test(content), false);
  }
  const argsResult = spawnArgs('tool', ['--flag', 'two words']);
  assert.ok(Array.isArray(argsResult.args));
  assert.equal(quoteCmdArg('%TEMP%').includes('"%TEMP%"'), false);
  assert.match(quoteCmdArg('%TEMP%'), /"\^%"TEMP"\^%"/);
  assert.match(quoteCmdArg('a%TEMP%b'), /"a"\^%"TEMP"\^%"b"/);
  assert.equal(quoteCmdArg('a%TEMP%b').includes('%TEMP%'), false);
  for (const badArg of ['bad\0arg', 'bad\rarg', 'bad\narg']) {
    assert.throws(() => quoteCmdArg(badArg), { exitCode: 2, message: /forbidden control characters/ });
  }
  const cwd = temp(t);
  const memStore = new Store(':memory:');
  onCleanup(t, () => memStore.dispose());
  const row: { agy_mode?: string | null } = closeReport(
    memStore,
    {
      id: 'cc_0123456789abcdef', scene: 'ask', member: 'antigravity', model: null, effort: null,
      mode: null, agy_mode: 'single', cwd, access: 'read', tier: 'T1_live_steer', status: 'completed',
      prompt: 'hi', before: JSON.stringify(takeSnapshot(cwd)), parent: null, round: 1, turn: 1,
      pid: process.pid, pid_start_time: 'boot', created_at: Date.now(), finished_at: Date.now(),
      native_id: null, response: 'ok', error: null, close_requested: 0, shutdown_confirmed: 1,
    },
  );
  assert.equal(row.agy_mode, 'single');
});

test('Windows CI fix: resolveWindowsBinary skips UNKNOWN/EACCES probes and continues scanning PATH', t => {
  const dir = temp(t);
  const brokenDir = join(dir, 'WindowsApps');
  const deniedDir = join(dir, 'Denied');
  const validDir = join(dir, 'Valid');
  const expectedMatch = join(validDir, 'tool.CMD');
  const env: NodeJS.ProcessEnv = {
    PATH: [brokenDir, deniedDir, validDir].join(delimiter),
    PATHEXT: '.COM;.EXE;.BAT;.CMD',
  };

  const seen: string[] = [];
  const resolved = resolveWindowsBinary('tool', env, candidate => {
    seen.push(candidate);
    if (candidate.startsWith(brokenDir)) {
      throw Object.assign(new Error('UNKNOWN: unknown error, stat'), { code: 'UNKNOWN', errno: -4094 });
    }
    if (candidate.startsWith(deniedDir)) {
      throw Object.assign(new Error('EACCES: permission denied, stat'), { code: 'EACCES' });
    }
    return candidate === expectedMatch;
  });

  assert.equal(resolved, expectedMatch);
  assert.ok(seen.some(p => p.startsWith(brokenDir)));
  assert.ok(seen.some(p => p.startsWith(deniedDir)));

  const fallback = resolveWindowsBinary('missing-tool', env, () => {
    throw Object.assign(new Error('UNKNOWN: unknown error, stat'), { code: 'UNKNOWN', errno: -4094 });
  });
  assert.equal(fallback, 'missing-tool');
});
