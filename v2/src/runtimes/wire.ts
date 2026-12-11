import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { setTimeout as delay } from 'node:timers/promises';
import { asObject, asString } from './types.js';

interface Pending {
  resolve: (value: unknown) => void;
  reject: (error: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

export class NativeError extends Error {
  constructor(readonly method: string, readonly code: number | undefined, message: string) {
    super(method + ': ' + message);
  }
}

export class Wire {
  private readonly child: ChildProcessWithoutNullStreams;
  private readonly pending = new Map<number | string, Pending>();
  private sequence = 0;
  private stopped = false;
  private readonly exited: Promise<unknown>;
  private readonly reader: ReturnType<typeof createInterface>;

  constructor(binary: string, argv: string[], cwd: string, env: NodeJS.ProcessEnv,
    readonly onFrame: (frame: Record<string, unknown>) => void,
    readonly onExit: () => void) {
    this.child = spawn(binary, argv, { cwd, env, windowsHide: true });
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
    this.child.stdin.on('error', () => this.disconnect('Native input stream closed'));
    this.child.on('error', error => this.disconnect('code' in error && error.code === 'ENOENT'
      ? binary + ' is unavailable' : 'Native launch failed'));
    this.exited = once(this.child, 'close').catch(() => undefined);
    this.child.once('close', (code, signal) => this.disconnect('Native process exited: ' + (signal ?? code)));
  }

  private disconnect(reason: string): void {
    if (this.stopped) return;
    this.stopped = true;
    for (const item of this.pending.values()) {
      clearTimeout(item.timer);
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
      clearTimeout(handler.timer);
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
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new NativeError(method, undefined, 'timed out'));
      }, timeout);
      this.pending.set(id, { resolve, reject, timer });
      this.send({ ...fields, id });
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
    this.child.stdin.end();
    await Promise.race([this.exited, delay(300, undefined, { ref: false })]);
    if (this.child.exitCode === null && this.child.signalCode === null) this.child.kill('SIGTERM');
    await Promise.race([this.exited, delay(1500, undefined, { ref: false })]);
    if (this.child.exitCode === null && this.child.signalCode === null) this.child.kill('SIGKILL');
    await Promise.race([this.exited, delay(1500, undefined, { ref: false })]);
    this.reader.close();
    this.disconnect('Native transport closed');
  }
}
