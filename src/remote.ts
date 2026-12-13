import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { CliError, isLocalHost, isOrcaContext, SecretStore } from './guard.js';
import { configDir } from './registry.js';
import { asObject, asString } from './runtimes/types.js';

export class Remote {
  private readonly base: URL;
  private readonly refs: readonly string[];

  constructor(readonly alias: string) {
    let config: unknown = {};
    if (!alias.includes('://')) {
      if (!/^[a-z][a-z0-9_-]{0,31}$/.test(alias)) throw new CliError('Invalid remote alias');
      try {
        config = JSON.parse(readFileSync(join(configDir(), 'remotes.json'), 'utf8'));
      } catch {
        throw new CliError('Cannot locate remote alias in remotes.json');
      }
    }
    const entry = asObject(asObject(config)[alias]);
    const endpoint = alias.includes('://') ? alias : asString(entry.url);
    if (!endpoint) throw new CliError('Unknown remote alias ' + alias);
    try {
      this.base = new URL(endpoint);
    } catch {
      throw new CliError('Invalid remote address');
    }
    if (!['http:', 'https:'].includes(this.base.protocol) ||
        this.base.username || this.base.password || this.base.search || this.base.hash) {
      throw new CliError('Invalid remote address');
    }
    const explicitRef = asString(entry.token_ref) ?? process.env.CALL_CLI_REMOTE_TOKEN_REF;
    this.refs = explicitRef
      ? [explicitRef]
      : isLocalHost(this.base.hostname)
        ? []
        : ['CALL_CLI_SERVE_TOKEN', 'call_cli.serve_token'];
  }

  async request(path: string, parameters: { body?: object; timeout?: number } = {}) {
    const token = this.refs.length
      ? new SecretStore(process.env.CALL_CLI_SOPS_FILE).resolveFirst(process.env, this.refs)
      : undefined;
    const url = new URL(path, this.base);
    const headers: Record<string, string> = { accept: 'application/json' };
    if (token) headers.authorization = 'Bearer ' + token;
    if (process.env.CALL_CLI_DEPTH) headers['x-call-cli-depth'] = process.env.CALL_CLI_DEPTH;
    if (isOrcaContext(process.env)) headers['x-call-cli-orca'] = '1';
    if (parameters.body) headers['content-type'] = 'application/json';
    let response: Response;
    try {
      response = await fetch(url, {
        method: parameters.body ? 'POST' : 'GET',
        headers, redirect: 'error',
        body: parameters.body ? JSON.stringify(parameters.body) : undefined,
        signal: AbortSignal.timeout(parameters.timeout ?? 30000),
      });
    } catch {
      throw new CliError('Remote hub did not answer within its connection window');
    }
    const code = response.headers.get('x-call-cli-exit');
    const size = Number(response.headers.get('content-length') ?? 0);
    if (!response.body || size > 2 * 1024 * 1024) throw new CliError('Invalid remote response size');
    const reader = response.body.getReader();
    const chunks: Buffer[] = [];
    let length = 0;
    try {
      for (;;) {
        const next = await reader.read();
        if (next.done) break;
        length += next.value.length;
        if (length > 2 * 1024 * 1024) throw new CliError('Remote response exceeds 2 MiB');
        chunks.push(Buffer.from(next.value));
      }
    } finally {
      await reader.cancel().catch(() => undefined);
    }
    let result: unknown;
    try {
      result = JSON.parse(Buffer.concat(chunks).toString('utf8'));
    } catch {
      throw new CliError('Remote hub did not return JSON');
    }
    const exit = code !== null && /^\d{1,2}$/.test(code) ? Number(code) : response.ok ? 0 : 2;
    return { exit, result };
  }
}
