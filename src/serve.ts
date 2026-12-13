import { createServer, type IncomingMessage, type ServerResponse } from 'node:http';
import { spawn } from 'node:child_process';
import { timingSafeEqual } from 'node:crypto';
import { once } from 'node:events';
import { isIP } from 'node:net';
import { CliError, isLocalHost, SecretStore } from './guard.js';

const maxPayload = 320 * 1024;
export const poolLimit = 16;
const taskIdPattern = /^cc_[a-f0-9]{16}$/;

export interface HubOptions {
  bind: string;
  entrypoint: string;
  env: NodeJS.ProcessEnv;
  onListen?: (address: string) => void;
  signal?: AbortSignal;
}

export function bindAddress(bind: string): { host: string; port: number } {
  const match = /^(?:\[([\da-f:]+)\]|([\w.]+)):(\d{1,5})$/i.exec(bind);
  if (!match) throw new CliError('Invalid hub bind. Use <host>:<port>.');
  const host = match[1] ?? match[2];
  const port = Number(match[3]);
  if (port < 1 || port > 65535 || (!isLocalHost(host) && !isIP(host))) throw new CliError('Invalid hub bind address');
  return { host, port };
}

function serverToken(host: string, env: NodeJS.ProcessEnv): string | undefined {
  const refs = env.CALL_CLI_SERVE_TOKEN_REF
    ? [env.CALL_CLI_SERVE_TOKEN_REF]
    : isLocalHost(host) ? [] : ['CALL_CLI_SERVE_TOKEN', 'call_cli.serve_token'];
  if (!refs.length) return undefined;
  const token = new SecretStore(env.CALL_CLI_SOPS_FILE).resolveFirst(env, refs);
  if (typeof token !== 'string' || token.length < 24 || /\s/.test(token)) {
    throw new CliError('Hub authentication token must be at least 24 non-whitespace characters');
  }
  return token;
}

function isAuthorized(request: IncomingMessage, token: string | undefined): boolean {
  if (!token) return true;
  const header = request.headers.authorization;
  if (!header?.startsWith('Bearer ')) return false;
  const received = Buffer.from(header.slice(7));
  const wanted = Buffer.from(token);
  return received.length === wanted.length && timingSafeEqual(received, wanted);
}

function respond(response: ServerResponse, status: number, body: string): void {
  response.writeHead(status, {
    'content-type': 'application/json; charset=utf-8',
    'cache-control': 'no-store',
    'x-content-type-options': 'nosniff',
    'content-length': Buffer.byteLength(body),
  });
  response.end(body);
}

function errorBody(message: string): string {
  return JSON.stringify({ error: message });
}

class RequestError extends Error {
  constructor(message: string, readonly status = 400) { super(message); }
}

async function payload(request: IncomingMessage): Promise<Record<string, unknown>> {
  if (!/^application\/json(?:;|$)/i.test(request.headers['content-type'] ?? '')) {
    throw new RequestError('Expected application/json', 415);
  }
  const limit = Number(request.headers['content-length'] ?? 0);
  if (limit > maxPayload) throw new RequestError('Request body too large', 413);
  const chunks: Buffer[] = [];
  let length = 0;
  for await (const chunk of request) {
    if (!Buffer.isBuffer(chunk)) throw new RequestError('Invalid request encoding');
    length += chunk.length;
    if (length > maxPayload) throw new RequestError('Request body too large', 413);
    chunks.push(chunk);
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  } catch {
    throw new RequestError('Invalid JSON body');
  }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new RequestError('Expected a JSON object');
  return parsed as Record<string, unknown>;
}

function stringField(body: Record<string, unknown>, name: string, required = true): string | undefined {
  const value = body[name];
  if (value === undefined && !required) return undefined;
  if (typeof value !== 'string' || !value || value.includes('\0')) throw new RequestError('Invalid ' + name);
  return value;
}

function onlyFields(body: Record<string, unknown>, fields: readonly string[]): void {
  for (const key of Object.keys(body)) if (!fields.includes(key)) throw new RequestError('Unknown field ' + key);
}

function isFlag(body: Record<string, unknown>, name: string): boolean {
  const value = body[name];
  if (value !== undefined && typeof value !== 'boolean') throw new RequestError('Invalid ' + name);
  return value === true;
}

interface Action {
  args: string[];
  timeout: number;
  accepted?: boolean;
}

function parseQueryInt(url: URL, name: string, min: number, max: number, label: string): string | undefined {
  const raw = url.searchParams.get(name);
  if (raw === null) return undefined;
  const value = Number(raw);
  if (!/^\d+$/.test(raw) || !Number.isSafeInteger(value) || value < min || value > max) {
    throw new RequestError('Invalid ' + label);
  }
  return raw;
}

const startFlags = ['allow-dirty', 'allow-nested', 'force'];
const startValues = ['to', 'me', 'model', 'effort', 'mode', 'agy-mode', 'resume'];

async function route(request: IncomingMessage): Promise<Action | null> {
  const url = new URL(request.url ?? '/', 'http://localhost');
  const method = request.method;
  if (url.pathname === '/v1/health' && method === 'GET') return null;
  if (url.pathname === '/v1/doctor' && method === 'GET') {
    return { args: ['doctor', ...(url.searchParams.get('live') === 'true' ? ['--live'] : [])], timeout: 45000 };
  }
  if (url.pathname === '/v1/tasks' && method === 'GET') {
    const allParam = url.searchParams.get('all');
    if (allParam !== null && allParam !== 'true' && allParam !== 'false') {
      throw new RequestError('Invalid all parameter');
    }
    const limitParam = parseQueryInt(url, 'limit', 1, 200, 'list limit');
    return {
      args: ['list', ...(allParam === 'true' ? ['--all'] : []), ...(limitParam !== undefined ? ['--limit=' + limitParam] : [])],
      timeout: 10000,
    };
  }
  if (url.pathname === '/v1/tasks' && method === 'POST') {
    const body = await payload(request);
    onlyFields(body, ['scene', 'cwd', 'task', ...startValues, 'timeout', ...startFlags]);
    const scene = stringField(body, 'scene')!;
    const cwd = stringField(body, 'cwd')!;
    const text = stringField(body, 'task')!;
    if (text.startsWith('@')) throw new RequestError('Pass remote task text inline');
    const options = startValues.flatMap(name => {
      const value = stringField(body, name, false);
      if (name === 'agy-mode' && value && value !== 'single' && value !== 'swarm') {
        throw new RequestError('Invalid agy-mode');
      }
      return value ? ['--' + name + '=' + value] : [];
    });
    if (body.timeout !== undefined) {
      const timeoutVal = typeof body.timeout === 'number'
        ? (Number.isFinite(body.timeout) && body.timeout >= 0.001 ? String(body.timeout) : undefined)
        : stringField(body, 'timeout', false);
      if (!timeoutVal) throw new RequestError('Invalid timeout');
      options.push('--timeout=' + timeoutVal);
    }
    options.push(...startFlags.filter(name => isFlag(body, name)).map(name => '--' + name));
    return { args: ['start', ...options, '--', scene, cwd, text], timeout: 35000, accepted: true };
  }

  const singleTask = /^\/v1\/tasks\/([^/]+)$/.exec(url.pathname);
  if (singleTask) {
    if (!taskIdPattern.test(singleTask[1])) throw new RequestError('Unknown hub route', 404);
    if (method !== 'GET') throw new RequestError('Unsupported method', 405);
    return { args: ['show', singleTask[1]], timeout: 10000 };
  }

  const task = /^\/v1\/tasks\/([^/]+)\/(watch|pulse|control|close|events)$/.exec(url.pathname);
  if (!task || !taskIdPattern.test(task[1])) throw new RequestError('Unknown hub route', 404);
  const [, id, action] = task;
  if (action === 'watch' && method === 'GET') {
    const timeout = Number(url.searchParams.get('timeout') ?? 180);
    if (!Number.isFinite(timeout) || timeout < 0 || timeout > 3600) throw new RequestError('Invalid watch timeout');
    const until = url.searchParams.get('until') ?? 'milestone,question,churn,done';
    return { args: ['watch', id, '--until=' + until, '--timeout=' + timeout], timeout: timeout * 1000 + 5000 };
  }
  if (action === 'pulse' && method === 'GET') return { args: ['pulse', id], timeout: 5000 };
  if (action === 'events' && method === 'GET') {
    const afterParam = parseQueryInt(url, 'after', 0, Number.MAX_SAFE_INTEGER, 'events after');
    const limitParam = parseQueryInt(url, 'limit', 1, 500, 'events limit');
    return {
      args: ['events', id, ...(afterParam !== undefined ? ['--after=' + afterParam] : []), ...(limitParam !== undefined ? ['--limit=' + limitParam] : [])],
      timeout: 10000,
    };
  }
  if (action === 'close' && method === 'POST') {
    const body = await payload(request);
    onlyFields(body, ['abandon']);
    return { args: ['close', id, ...(isFlag(body, 'abandon') ? ['--abandon'] : [])], timeout: 24000 };
  }
  if (action === 'control' && method === 'POST') {
    const body = await payload(request);
    onlyFields(body, ['kind', 'text', 'command-id', 'question-id']);
    const kind = stringField(body, 'kind')!;
    if (!['steer', 'intervene', 'answer'].includes(kind)) throw new RequestError('Unsupported control');
    const text = stringField(body, 'text')!;
    const options = ['command-id', 'question-id'].flatMap(name => {
      const value = stringField(body, name, false);
      return value ? ['--' + name + '=' + value] : [];
    });
    return { args: [kind, ...options, '--', id, text], timeout: 18000 };
  }
  throw new RequestError('Unsupported method', 405);
}

function serializeEnvironment(request: IncomingMessage, env: NodeJS.ProcessEnv): NodeJS.ProcessEnv {
  const depth = request.headers['x-call-cli-depth'];
  if (depth !== undefined && (typeof depth !== 'string' || !/^\d{1,12}$/.test(depth))) {
    throw new RequestError('Invalid caller depth');
  }
  const orca = request.headers['x-call-cli-orca'];
  if (orca !== undefined && orca !== '1') throw new RequestError('Invalid caller dispatch marker');
  const baseDepth = env.CALL_CLI_DEPTH ?? '0';
  return { ...env, CALL_CLI_DEPTH: String(Math.max(Number(baseDepth), Number(depth ?? 0))),
    ORCA_DISPATCH_ID: env.ORCA_DISPATCH_ID || (orca === '1' ? 'remote-dispatch' : undefined) };
}

function invoke(action: Action, path: string, env: NodeJS.ProcessEnv, signal: AbortSignal):
  Promise<{ output: string; code: number }> {
  const [name, ...args] = action.args;
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [path, name, '--json', ...args], {
      env, stdio: ['ignore', 'pipe', 'ignore'], signal, timeout: action.timeout, windowsHide: true,
    });
    const chunks: Buffer[] = [];
    let length = 0;
    child.stdout.on('data', (chunk: Buffer) => {
      length += chunk.length;
      if (length > 2 * 1024 * 1024) {
        child.kill();
        reject(new RequestError('Hub command response too large', 502));
      } else chunks.push(chunk);
    });
    child.on('error', () => reject(new RequestError('Hub command launch or cancellation failed', 502)));
    child.on('close', code => {
      if (code === null || !length) {
        reject(new RequestError('Hub command ended without a response', 504));
        return;
      }
      const output = Buffer.concat(chunks).toString('utf8').trim();
      try {
        JSON.parse(output);
      } catch {
        reject(new RequestError('Hub command returned invalid JSON', 502));
        return;
      }
      resolve({ code, output });
    });
  });
}

export async function serveHub(options: HubOptions): Promise<void> {
  const { host, port } = bindAddress(options.bind);
  const token = serverToken(host, options.env);
  if (!isLocalHost(host) && !token) throw new CliError('A non-loopback hub requires an authenticated SOPS token');
  let running = 0;
  const server = createServer({ requestTimeout: 15000, headersTimeout: 10000, maxHeaderSize: 8192 },
    (request, response) => {
      if (!isAuthorized(request, token)) {
        response.setHeader('www-authenticate', 'Bearer');
        respond(response, 401, errorBody('Unauthorized'));
        return;
      }
      if (running >= poolLimit) {
        respond(response, 429, errorBody('Hub concurrency limit reached'));
        return;
      }
      running++;
      const controller = new AbortController();
      response.on('close', () => { if (!response.writableEnded) controller.abort(); });
      void (async () => {
        const action = await route(request);
        if (!action) {
          respond(response, 200, JSON.stringify({
            status: 'ready', authenticated: Boolean(token), active_requests: running - 1, node: process.version,
          }));
          return;
        }
        const env = serializeEnvironment(request, options.env);
        const result = await invoke(action, options.entrypoint, env, controller.signal);
        response.setHeader('x-call-cli-exit', String(result.code));
        respond(response, result.code ? 409 : action.accepted ? 202 : 200, result.output);
      })().catch(error => {
        if (response.destroyed) return;
        const status = error instanceof RequestError ? error.status : 500;
        respond(response, status, errorBody(error instanceof RequestError ? error.message : 'Hub request failed'));
      }).finally(() => { running--; });
    });
  if (options.signal?.aborted) return;
  const stop = () => {
    server.close();
    server.closeAllConnections();
  };
  options.signal?.addEventListener('abort', stop, { once: true });
  try {
    server.listen(port, host);
    await once(server, 'listening');
    const address = server.address();
    if (address && typeof address !== 'string') options.onListen?.(address.address + ':' + address.port);
    await once(server, 'close');
  } finally {
    options.signal?.removeEventListener('abort', stop);
  }
}
