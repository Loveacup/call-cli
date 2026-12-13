import { spawn, spawnSync, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { createInterface } from 'node:readline';
import { setTimeout as delay } from 'node:timers/promises';
import { spawnArgs } from '../guard.js';
import { asObject, asString } from './types.js';

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
  timer: ReturnType<typeof setTimeout> | undefined;
}

export interface ProcessEntry {
  pid: number;
  ppid: number;
  pgid: number;
  zombie: boolean;
  started: string;
}

export interface WireOptions {
  stdinGraceMs?: number;
  termGraceMs?: number;
  killGraceMs?: number;
  pollMs?: number;
  signalTarget?: (target: number, signal: NodeJS.Signals | 0) => void;
  listProcesses?: () => ProcessEntry[];
}

function readProcessTable(): ProcessEntry[] {
  if (process.platform === 'win32') return [];
  const result = spawnSync('ps', ['-eo', 'pid=,ppid=,pgid=,stat=,lstart='], {
    encoding: 'utf8',
    timeout: 2000,
    env: { ...process.env, LC_ALL: 'C' },
  });
  if (result.status !== 0 || !result.stdout) return [];
  const entries: ProcessEntry[] = [];
  for (const raw of result.stdout.split(/\r?\n/)) {
    const match = /^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(.*)$/.exec(raw);
    if (!match) continue;
    const pid = Number(match[1]);
    const ppid = Number(match[2]);
    const pgid = Number(match[3]);
    if (!Number.isSafeInteger(pid) || pid < 1) continue;
    entries.push({
      pid,
      ppid,
      pgid,
      zombie: match[4].startsWith('Z'),
      started: match[5].trim(),
    });
  }
  return entries;
}

export class NativeError extends Error {
  constructor(readonly method: string, readonly code: number | undefined, message: string) {
    super(method + ': ' + message);
  }
}

export class Wire {
  private readonly child: ChildProcessWithoutNullStreams;
  private readonly detached: boolean;
  private readonly options: WireOptions;
  private readonly pending = new Map<number | string, Pending>();
  private sequence = 0;
  private stopped = false;
  private spawnFailed = false;
  private readonly exited: Promise<void>;
  private readonly reader: ReturnType<typeof createInterface>;

  constructor(binary: string, argv: string[], cwd: string, env: NodeJS.ProcessEnv,
    readonly onFrame: (frame: Record<string, unknown>) => void,
    readonly onExit: () => void,
    options: WireOptions = {}) {
    this.options = options;
    this.detached = process.platform !== 'win32';
    const cmd = spawnArgs(binary, argv, env);
    this.child = spawn(cmd.file, cmd.args, {
      cwd, env, detached: this.detached, windowsHide: true, windowsVerbatimArguments: cmd.verbatim,
    });
    this.child.stderr.resume();
    this.reader = createInterface({ input: this.child.stdout });
    this.reader.on('line', line => {
      let parsed: unknown;
      try {
        parsed = JSON.parse(line);
      } catch {
        return;
      }
      this.receive(asObject(parsed));
    });
    const exited = Promise.withResolvers<void>();
    this.exited = exited.promise;
    this.child.stdin.on('error', () => this.disconnect('Native input stream closed'));
    this.child.on('error', error => {
      this.spawnFailed = true;
      exited.resolve();
      this.disconnect('code' in error && error.code === 'ENOENT'
        ? binary + ' is unavailable' : 'Native launch failed');
    });
    this.child.once('exit', () => exited.resolve());
    this.child.once('close', (code, signal) => {
      exited.resolve();
      this.disconnect('Native process exited: ' + (signal ?? code));
    });
  }

  private sendSignal(target: number, signal: NodeJS.Signals | 0): boolean {
    const signalTarget = this.options.signalTarget ?? ((pid, sig) => { process.kill(pid, sig); });
    try {
      signalTarget(target, signal);
      return true;
    } catch (error) {
      if (error instanceof Error && 'code' in error && error.code === 'EPERM') return true;
      return false;
    }
  }

  private snapshotTree(rootPid: number, tracked: Map<number, string>): ProcessEntry[] {
    if (process.platform === 'win32') return [];
    const listProcesses = this.options.listProcesses ?? readProcessTable;
    const entries = listProcesses();
    const byParent = new Map<number, ProcessEntry[]>();
    for (const entry of entries) {
      const list = byParent.get(entry.ppid);
      if (list) list.push(entry);
      else byParent.set(entry.ppid, [entry]);
    }
    const seen = new Set<number>([rootPid]);
    const queue: number[] = [rootPid];
    if (this.detached) {
      for (const entry of entries) {
        if (entry.pgid === rootPid && !seen.has(entry.pid)) {
          seen.add(entry.pid);
          queue.push(entry.pid);
        }
      }
    }
    while (queue.length) {
      const current = queue.shift()!;
      for (const child of byParent.get(current) ?? []) {
        if (seen.has(child.pid)) continue;
        seen.add(child.pid);
        queue.push(child.pid);
      }
    }
    const byPid = new Map(entries.map(entry => [entry.pid, entry]));
    for (const pid of seen) {
      if (pid === rootPid || pid === process.pid || pid <= 1) continue;
      const entry = byPid.get(pid);
      if (entry && !entry.zombie) tracked.set(pid, entry.started);
    }
    return entries;
  }

  private signalTree(rootPid: number, signal: NodeJS.Signals, tracked: Map<number, string>): void {
    if (process.platform === 'win32') {
      if (signal === 'SIGTERM' || signal === 'SIGKILL') {
        spawnSync('taskkill', ['/PID', String(rootPid), '/T', '/F'], { windowsHide: true, timeout: 2500 });
      }
      this.child.kill(signal);
      return;
    }
    const entries = this.snapshotTree(rootPid, tracked);
    const byPid = new Map(entries.map(entry => [entry.pid, entry]));
    const selfPgid = byPid.get(process.pid)?.pgid;
    if (this.detached) this.sendSignal(-rootPid, signal);
    if ((this.child.exitCode === null && this.child.signalCode === null) || this.sendSignal(rootPid, 0)) {
      this.sendSignal(rootPid, signal);
    }
    for (const [descPid, started] of tracked) {
      const entry = byPid.get(descPid);
      if (entry && entry.started === started && !entry.zombie) {
        if (entry.pgid === descPid && entry.pgid > 1 && entry.pgid !== selfPgid) {
          this.sendSignal(-descPid, signal);
        }
        this.sendSignal(descPid, signal);
      } else if (!entry && this.sendSignal(descPid, 0)) {
        this.sendSignal(descPid, signal);
      }
    }
  }

  private isTreeExited(rootPid: number, tracked: Map<number, string>): boolean {
    if (this.spawnFailed) return true;
    if (this.child.exitCode === null && this.child.signalCode === null) return false;
    if (process.platform === 'win32') return !this.sendSignal(rootPid, 0);
    if (this.detached && this.sendSignal(-rootPid, 0)) return false;
    if (this.sendSignal(rootPid, 0)) {
      const listProcesses = this.options.listProcesses ?? readProcessTable;
      const entries = listProcesses();
      if (!entries.length) return false;
      const rootEntry = entries.find(entry => entry.pid === rootPid);
      if (rootEntry && !rootEntry.zombie) return false;
    }
    if (tracked.size > 0) {
      const liveCandidates: number[] = [];
      for (const descPid of tracked.keys()) {
        if (this.sendSignal(descPid, 0)) liveCandidates.push(descPid);
        else tracked.delete(descPid);
      }
      if (liveCandidates.length > 0) {
        const listProcesses = this.options.listProcesses ?? readProcessTable;
        const entries = listProcesses();
        if (!entries.length) return false;
        const byPid = new Map(entries.map(entry => [entry.pid, entry]));
        for (const descPid of liveCandidates) {
          const entry = byPid.get(descPid);
          if (!entry || entry.started !== tracked.get(descPid)) {
            tracked.delete(descPid);
            continue;
          }
          if (!entry.zombie) return false;
        }
      }
    }
    return true;
  }

  private async waitForExit(rootPid: number, tracked: Map<number, string>, timeoutMs: number): Promise<boolean> {
    if (this.isTreeExited(rootPid, tracked)) return true;
    const pollMs = Math.max(10, this.options.pollMs ?? 25);
    const deadline = Date.now() + Math.max(0, timeoutMs);
    while (Date.now() < deadline) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) break;
      const step = Math.min(pollMs, remaining);
      if (this.child.exitCode === null && this.child.signalCode === null) {
        const timer = new AbortController();
        try {
          await Promise.race([
            this.exited,
            delay(step, undefined, { signal: timer.signal }).catch(() => undefined),
          ]);
        } finally {
          timer.abort();
        }
      } else {
        await delay(step);
      }
      if (this.isTreeExited(rootPid, tracked)) return true;
    }
    return this.isTreeExited(rootPid, tracked);
  }

  private disconnect(reason: string): void {
    if (this.stopped) return;
    this.stopped = true;
    for (const item of this.pending.values()) {
      if (item.timer) clearTimeout(item.timer);
      item.reject(new Error(reason));
    }
    this.pending.clear();
    this.onExit();
  }

  private receive(frame: Record<string, unknown>): void {
    const id = typeof frame.id === 'string' || typeof frame.id === 'number' ? frame.id : undefined;
    const handler = id !== undefined && !frame.method ? this.pending.get(id) : undefined;
    if (handler && id !== undefined) {
      this.pending.delete(id);
      if (handler.timer) clearTimeout(handler.timer);
      handler.resolve(frame);
    } else {
      this.onFrame(frame);
    }
  }

  private send(message: Record<string, unknown>): void {
    if (this.stopped) throw new Error('Native process is no longer connected');
    this.child.stdin.write(JSON.stringify(message) + '\n');
  }

  private request(method: string, fields: Record<string, unknown>, timeout: number): Promise<Record<string, unknown>> {
    const id = ++this.sequence;
    if (this.stopped) return Promise.reject(new NativeError(method, undefined, 'transport disconnected'));
    return new Promise<unknown>((resolve, reject) => {
      const timer = timeout > 0 ? setTimeout(() => {
        this.pending.delete(id);
        reject(new NativeError(method, undefined, 'timed out'));
      }, timeout) : undefined;
      this.pending.set(id, { resolve, reject, timer });
      try {
        this.send({ ...fields, id });
      } catch (error) {
        if (timer) clearTimeout(timer);
        this.pending.delete(id);
        reject(error);
      }
    }).then(asObject);
  }

  async rpc(method: string, params: Record<string, unknown>, timeout = 15000): Promise<Record<string, unknown>> {
    const answer = await this.request(method, { jsonrpc: '2.0', method, params }, timeout);
    if (answer.error) {
      const error = asObject(answer.error);
      throw new NativeError(method, typeof error.code === 'number' ? error.code : undefined,
        asString(error.message)?.slice(0, 500) ?? 'native rejection');
    }
    return asObject(answer.result);
  }

  async omp(command: string, params: Record<string, unknown> = {}, timeout = 15000): Promise<Record<string, unknown>> {
    const answer = await this.request(command, { type: command, ...params }, timeout);
    if (answer.success !== true) throw new NativeError(command, undefined,
      asString(answer.error)?.slice(0, 500) ?? 'native rejection');
    return asObject(answer.data);
  }

  notify(method: string, params: Record<string, unknown>): void {
    this.send({ jsonrpc: '2.0', method, params });
  }

  reply(id: number | string, result: unknown): void {
    this.send({ jsonrpc: '2.0', id, result });
  }

  refuse(id: number | string): void {
    this.send({ jsonrpc: '2.0', id, error: { code: -32601, message: 'Unsupported client request' } });
  }

  async close(): Promise<void> {
    const pid = this.child.pid;
    const tracked = new Map<number, string>();
    const stdinGraceMs = this.options.stdinGraceMs ?? 300;
    const termGraceMs = this.options.termGraceMs ?? 1500;
    const killGraceMs = this.options.killGraceMs ?? 1500;
    let confirmed = this.spawnFailed || pid === undefined;
    try {
      if (!confirmed && pid !== undefined) {
        this.snapshotTree(pid, tracked);
        if (!this.child.stdin.destroyed) this.child.stdin.end();
        confirmed = await this.waitForExit(pid, tracked, stdinGraceMs);
        if (!confirmed) {
          this.signalTree(pid, 'SIGTERM', tracked);
          confirmed = await this.waitForExit(pid, tracked, termGraceMs);
        }
        if (!confirmed) {
          this.signalTree(pid, 'SIGKILL', tracked);
          confirmed = await this.waitForExit(pid, tracked, killGraceMs);
        }
      }
    } finally {
      this.reader.close();
      if (!this.child.stdin.destroyed) this.child.stdin.destroy();
      if (!this.child.stdout.destroyed) this.child.stdout.destroy();
      if (!this.child.stderr.destroyed) this.child.stderr.destroy();
      if (this.detached && this.child.exitCode === null && this.child.signalCode === null) {
        this.child.unref();
      }
      this.disconnect('Native transport closed');
    }
    if (!confirmed) {
      throw new Error('Native process shutdown could not be confirmed for pid ' + String(pid));
    }
  }
}
