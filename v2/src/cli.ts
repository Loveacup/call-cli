#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFileSync, realpathSync, statSync } from 'node:fs';
import { resolve } from 'node:path';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { authorize, CliError, cooldownScope, SecretStore } from './guard.js';
import { closeReport, receipt } from './ledger.js';
import { compactFrame, foldPulse, terminal } from './pulse.js';
import { Remote } from './remote.js';
import { serveHub } from './serve.js';
import { asObject } from './runtimes/types.js';
import { configDir, Registry } from './registry.js';
import { runTask } from './runner.js';
import { compose, scenes } from './scenes.js';
import { collectGitDiff, takeSnapshot } from './snapshot.js';
import { ownsProcess, Store } from './store.js';
import type { CommandKind, Task } from './types.js';
import { parseSignals, waitForDatabase, watchTask } from './watch.js';

const valueOptions = new Set(['bind', 'me', 'to', 'model', 'effort', 'diff', 'resume', 'remote', 'mode',
  'until', 'timeout', 'command-id', 'question-id']);
const flags = new Set(['json', 'live', 'allow-dirty', 'allow-nested', 'force', 'abandon', 'help']);
const allowed: Record<string, string> = {
  guide: 'me', doctor: 'live', models: 'mode',
  cast: 'to me model effort diff resume allow-nested force mode',
  start: 'to me model effort remote allow-dirty allow-nested force mode',
  watch: 'until timeout', pulse: '', steer: 'command-id', intervene: 'command-id',
  answer: 'question-id command-id', close: 'abandon', serve: 'bind',
};

function parse(args: string[]) {
  const [command, ...rest] = args;
  const values = new Map<string, string>();
  const positionals: string[] = [];
  let positionalOnly = false;
  for (let index = 0; index < rest.length; index++) {
    const arg = rest[index];
    if (!positionalOnly && arg === '--') positionalOnly = true;
    else if (!positionalOnly && arg.startsWith('--')) {
      const eq = arg.indexOf('=');
      const name = arg.slice(2, eq < 0 ? undefined : eq);
      if (values.has(name)) throw new CliError('Repeated option --' + name);
      if (valueOptions.has(name)) {
        const value = eq < 0 ? rest[++index] : arg.slice(eq + 1);
        if (!value || value.startsWith('--')) throw new CliError('Missing value for --' + name);
        values.set(name, value);
      } else if (flags.has(name) && eq < 0) values.set(name, '');
      else throw new CliError('Unknown option --' + name);
    } else positionals.push(arg);
  }
  const name = !command || command === '--help' || command === '--json' ? 'guide' : command;
  if (!Object.hasOwn(allowed, name)) throw new CliError('Unknown command ' + name);
  for (const key of values.keys()) {
    if (!['json', 'help', ...allowed[name].split(' ')].includes(key)) throw new CliError('Unsupported --' + key + ' for ' + name);
  }
  return { name, values, positionals, json: command === '--json' || values.has('json') };
}

function display(value: unknown, json: boolean): void {
  process.stdout.write(JSON.stringify(value, null, json ? undefined : 2) + '\n');
}

function requireCount(args: string[], min: number, max = min): void {
  if (args.length < min || args.length > max) throw new CliError('Wrong number of arguments. Run call-cli guide.');
}

function bounded(value: string, name: string, limit: number): string {
  if (!value.trim() || Buffer.byteLength(value) > limit) throw new CliError('Invalid ' + name + ' length');
  return value;
}

function taskInput(value: string): string {
  return bounded(value.startsWith('@') ? readFileSync(value.slice(1), 'utf8') : value, 'task input', 256 * 1024);
}

function processInfo() {
  return { node: process.version, platform: process.platform };
}

async function guide(registry: Registry, caller: string | undefined) {
  const members = await Promise.all(registry.list().map(async member => ({
    member: member.id, runtime: member.runtime.id, tier: member.tier,
    installation: await member.runtime.installation(process.env).catch(() => ({ kind: 'error' })),
  })));
  return {
    ...processInfo(),
    me: caller ?? null,
    members: members.filter(member => member.member !== caller),
    scenes: [...scenes().values()].map(({ prompt: _prompt, ...scene }) => scene),
    tiers: {
      T1_live_steer: 'Steer during an active native turn',
      T2_cancel_resume: 'Intervene by cancelling and continuing with native session context',
      T3_oneshot: 'Run a synchronous read-only consultation',
    },
    commands: Object.keys(allowed),
    next_hint: 'Use call-cli cast for read-only consultation or call-cli start then watch for supervised work.',
  };
}

async function doctor(registry: Registry, live: boolean) {
  const clean = authorize('read', true);
  const members = await Promise.all(registry.list().map(async member => {
    const installation = await member.runtime.installation(clean).catch(() => ({ kind: 'error' }));
    const ready = installation.kind === 'installed' || installation.kind === 'bundled';
    const diagnostic = live && ready && member.runtime.live
      ? await member.runtime.live(clean).catch(() => ({ login: { status: 'probe_failed' }, account_usage: null }))
      : { login: null, account_usage: null };
    return { member: member.id, tier: member.tier, installation, ...diagnostic as object };
  }));
  return { ...processInfo(), live, sops: new SecretStore().readiness(), members };
}

async function launch(store: Store, registry: Registry, name: 'start' | 'cast', args: string[],
  options: Map<string, string>) {
  requireCount(args, 3);
  const scene = scenes().get(args[0]);
  if (!scene) throw new CliError('Unknown scene ' + args[0]);
  const env = authorize(scene.access, options.has('allow-nested'));
  if (name === 'cast' && scene.access !== 'read') throw new CliError('Use start for a write scene');
  const task = taskInput(args[2]);
  const remoteAlias = options.get('remote');
  if (remoteAlias) {
    const remote = new Remote(remoteAlias);
    const body: Record<string, string | boolean> = { scene: scene.id, cwd: args[1], task };
    for (const key of ['to', 'me', 'model', 'effort', 'mode']) {
      const value = options.get(key);
      if (value) body[key] = value;
    }
    for (const key of ['allow-dirty', 'allow-nested', 'force']) body[key] = options.has(key);
    const reply = await remote.request('/v1/tasks', { body, timeout: 40000 });
    process.exitCode = reply.exit;
    const result = asObject(reply.result);
    if (reply.exit === 0 && typeof result.task_id === 'string' && /^cc_[a-f0-9]{16}$/.test(result.task_id)) {
      store.rememberRoute(result.task_id, remoteAlias);
    }
    return result;
  }
  const cwd = realpathSync(args[1]);
  if (!statSync(cwd).isDirectory()) throw new CliError('cwd must be a directory');
  const parent = options.has('resume') ? store.task(options.get('resume')!) : null;
  const member = registry.get(options.get('to') ?? parent?.member ?? 'omp');
  if (options.get('me') && registry.get(options.get('me')!).id === member.id) {
    throw new CliError('Choose a member different from --me');
  }
  if (member.tier === 'T3_oneshot' && (name !== 'cast' || parent)) {
    throw new CliError('T3 members accept only new read-only cast tasks');
  }
  if (parent && (!terminal(parent) || !parent.native_id || parent.scene !== scene.id ||
      parent.member !== member.id || parent.cwd !== cwd || parent.round >= scene.maxRounds)) {
    throw new CliError('Resume requires a compatible terminal task within the scene round limit');
  }
  const model = options.get('model') ?? parent?.model ?? member.model ?? null;
  const effort = options.get('effort') ?? parent?.effort ?? member.effort ?? null;
  const mode = options.get('mode') ?? parent?.mode ?? null;
  if (mode && mode !== 'rpc' && mode !== 'acp') throw new CliError('Unknown runtime mode');
  if (parent && mode !== parent.mode) throw new CliError('Resume requires the original runtime mode');
  const cutoff = store.cooldown(cooldownScope(member.id, model));
  if (!options.has('force') && cutoff > Date.now()) {
    throw new CliError('Member/model cooldown active for ' + Math.ceil((cutoff - Date.now()) / 1000) + 's. Use --force to override.');
  }
  const before = takeSnapshot(cwd);
  if (scene.access === 'write' && (before.dirty.length || before.head === null)
      && !options.has('allow-dirty')) throw new CliError('Write tasks require a clean Git working tree or --allow-dirty');
  const diff = scene.diff || options.has('diff') ? collectGitDiff(cwd, options.get('diff') ?? 'HEAD') : null;
  const reserved = store.reserve({
    scene: scene.id, member: member.id, tier: member.tier, model, effort, mode, cwd,
    access: scene.access, prompt: compose(scene, task, diff), before: JSON.stringify(before),
    parent: parent?.id ?? null, round: (parent?.round ?? 0) + 1,
  });

  if (name === 'cast') {
    const result = await runTask(store, store.adopt(reserved.id, process.pid), env, false, parent?.native_id ?? undefined);
    const report = store.release(result.id, row => closeReport(store, row));
    if (result.status !== 'completed' || report.guard.readonly_violation_files.length) process.exitCode = 1;
    return { ...report, member: result.member, tier: result.tier };
  }

  try {
    const child = spawn(process.execPath, [fileURLToPath(import.meta.url), '__runner', reserved.id, String(process.pid)], {
      cwd, env: {
        ...env, CALL_CLI_DB: store.path, CALL_CLI_CONFIG_DIR: configDir(),
        CALL_CLI_SOPS_FILE: env.CALL_CLI_SOPS_FILE ? resolve(env.CALL_CLI_SOPS_FILE) : undefined,
      }, detached: true, stdio: 'ignore', windowsHide: true,
    });
    await once(child, 'spawn');
    child.unref();
    return { task_id: reserved.id, status: store.task(reserved.id).status, member: member.id,
      tier: member.tier, runner_pid: child.pid, next_hint: 'call-cli watch ' + reserved.id };
  } catch (error) {
    store.finish(reserved, 'failed', null, 'Background runner could not start');
    store.release(reserved.id, row => closeReport(store, row));
    throw error;
  }
}

async function waitForCommand(store: Store, id: string, milliseconds: number) {
  return new Promise<NonNullable<ReturnType<Store['command']>>>((resolve, reject) => {
    const close = () => {
      watcher?.close();
      clearTimeout(timeout);
    };
    const check = (expired = false) => {
      try {
        const command = store.command(id);
        if (!command) throw new CliError('Command disappeared');
        if (expired || !['accepted', 'dispatched'].includes(command.status)) {
          close();
          resolve(command);
        }
      } catch (error) {
        close();
        reject(error);
      }
    };
    const watcher = waitForDatabase(store, () => check());
    watcher?.onError(() => watcher?.close());
    const timeout = setTimeout(() => check(true), milliseconds);
    check();
  });
}

async function control(store: Store, kind: CommandKind, args: string[], opts: Map<string, string>) {
  requireCount(args, 2);
  const task = store.task(args[0]);
  const text = bounded(args[1], 'control input', 64 * 1024);
  const id = bounded(opts.get('command-id') ?? 'cmd_' + randomUUID(), 'command identifier', 128);
  const question = opts.get('question-id') ?? null;
  if (kind === 'answer' && !question) throw new CliError('answer requires --question-id');
  const previous = store.command(id);
  const pulse = question && !previous ? foldPulse(task, store.events(task.id)) : null;
  const rejection = kind === 'steer' && task.tier !== 'T1_live_steer'
    ? task.tier === 'T2_cancel_resume' ? 'T2 runtime has no hot steer. Use intervene.' : 'T3 runtime has no hot steer'
    : pulse && !pulse.questionIds().includes(question!) ? 'No matching pending question' : null;
  const command = store.accept(id, task.id, kind, text, question, rejection);
  const result = ['accepted', 'dispatched'].includes(command.status)
    ? await waitForCommand(store, id, 12000) : command;
  if (['rejected', 'unsent'].includes(result.status)) process.exitCode = 2;
  return receipt(result);
}

async function closeTask(store: Store, id: string, abandon: boolean) {
  let task = store.task(id);
  if (!terminal(task) && !abandon) throw new CliError('Task is active. Use watch or close --abandon.');
  if (!terminal(task)) {
    store.requestClose(id);
    const until = Date.now() + 18000;
    while (Date.now() < until) {
      task = store.task(id);
      if (terminal(task)) break;
      if (!ownsProcess(task)) {
        const neverRan = task.status === 'queued';
        store.finish(task, 'abandoned', null, 'Runner no longer has a verified process identity', neverRan);
        if (task.access === 'write' && !neverRan) {
          throw new CliError('The lost writer turn is now fenced. Verify native work has stopped, then repeat close --abandon to release.');
        }
        task = store.task(id);
        break;
      }
      await delay(125);
    }
    if (!terminal(task)) throw new CliError('Runner has not confirmed shutdown');
  }
  const report = store.release(id, row => closeReport(store, row), abandon);
  if (report.guard.readonly_violation_files.length || task.status === 'failed') process.exitCode = 1;
  return report;
}

async function remoteAction(alias: string, name: string, args: string[], opts: Map<string, string>, json: boolean) {
  const remote = new Remote(alias);
  const root = '/v1/tasks/' + encodeURIComponent(args[0]);
  let reply: Awaited<ReturnType<Remote['request']>>;
  switch (name) {
    case 'watch': {
      requireCount(args, 1);
      const until = opts.get('until') ?? 'milestone,question,churn,done';
      parseSignals(until);
      const seconds = Number(opts.get('timeout') ?? 180);
      if (!Number.isFinite(seconds) || seconds < 0 || seconds > 3600) throw new CliError('Invalid watch timeout');
      const query = new URLSearchParams({ until, timeout: String(seconds) });
      reply = await remote.request(root + '/watch?' + query, { timeout: seconds * 1000 + 6500 });
      break;
    }
    case 'pulse':
      requireCount(args, 1);
      reply = await remote.request(root + '/pulse');
      break;
    case 'close':
      requireCount(args, 1);
      reply = await remote.request(root + '/close', { body: { abandon: opts.has('abandon') } });
      break;
    case 'steer':
    case 'intervene':
    case 'answer': {
      requireCount(args, 2);
      const body = { kind: name, text: args[1], 'command-id': opts.get('command-id'),
        'question-id': opts.get('question-id') };
      reply = await remote.request(root + '/control', { body });
      break;
    }
    default:
      throw new CliError('Unsupported remote operation');
  }
  process.exitCode = reply.exit;
  display(reply.result, name === 'watch' || json);
}

async function serve(bind: string, json: boolean): Promise<void> {
  const signal = new AbortController();
  const stop = () => signal.abort();
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
  try {
    await serveHub({
      bind, entrypoint: fileURLToPath(import.meta.url), env: process.env, signal: signal.signal,
      onListen: address => display({ status: 'listening', bind: address }, json),
    });
  } finally {
    process.off('SIGTERM', stop);
    process.off('SIGINT', stop);
  }
}

async function main(): Promise<void> {
  const args = process.argv.slice(2);
  if (args[0] === '__runner') {
    requireCount(args, 3);
    const store = new Store();
    try {
      const task = store.adopt(args[1], Number(args[2]));
      await runTask(store, task, process.env, true);
    } finally {
      store.dispose();
    }
    return;
  }
  const { name, values, positionals, json } = parse(args);
  if (name === 'guide' || name === 'doctor' || values.has('help')) {
    requireCount(positionals, 0);
    const registry = new Registry();
    display(name === 'doctor' && !values.has('help') ? await doctor(registry, values.has('live')) :
      await guide(registry, values.get('me')), json);
    return;
  }
  if (name === 'serve') {
    requireCount(positionals, 0);
    await serve(values.get('bind') ?? '127.0.0.1:18992', json);
    return;
  }
  if (name === 'models') {
    requireCount(positionals, 1);
    const registry = new Registry();
    const member = registry.get(positionals[0]);
    display({ member: member.id, tier: member.tier, models: await registry.models(member, process.cwd(),
      values.get('mode')) }, json);
    return;
  }
  const store = new Store();
  try {
    const localOnly = name === 'start' || name === 'cast';
    const alias = !localOnly && positionals.length ? store.route(positionals[0]) : undefined;
    if (alias) {
      await remoteAction(alias, name, positionals, values, json);
      return;
    }
    if (name === 'watch') {
      requireCount(positionals, 1);
      const result = await watchTask(store, positionals[0], parseSignals(values.get('until')),
        Number(values.get('timeout') ?? 180) * 1000);
      process.stdout.write(compactFrame(result) + '\n');
      return;
    }
    let result: unknown;
    if (name === 'start' || name === 'cast') {
      result = await launch(store, new Registry(), name, positionals, values);
    } else if (name === 'pulse') {
      requireCount(positionals, 0, 1);
      const frame = (task: Task) => foldPulse(task, store.events(task.id)).frame(task, 'pulse', Date.now());
      result = positionals.length ? frame(store.task(positionals[0])) : store.active().map(frame);
    } else if (name === 'close') {
      requireCount(positionals, 1);
      result = await closeTask(store, positionals[0], values.has('abandon'));
    } else if (name === 'steer' || name === 'intervene' || name === 'answer') {
      result = await control(store, name, positionals, values);
    }
    display(result, json);
  } finally {
    store.dispose();
  }
}

main().catch(error => {
  const message = error instanceof Error ? error.message : String(error);
  process.exitCode = error instanceof CliError ? error.exitCode : 1;
  if (!process.argv.includes('__runner')) {
    if (process.argv.some(arg => arg === '--json')) process.stdout.write(JSON.stringify({ error: message }) + '\n');
    else process.stderr.write(message + '\n');
  }
});
