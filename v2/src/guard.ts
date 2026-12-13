import { hostname, homedir } from 'node:os';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { existsSync } from 'node:fs';

export class CliError extends Error {
  constructor(message: string, readonly exitCode = 2) {
    super(message);
  }
}

export const HOST_SESSION_VARS = /^(ANTIGRAVITY_|CODEX_|CLAUDECODE$|CLAUDE_CODE_|ORCA_|HERMES_SESSION|PI_SESSION|OMP_SESSION)/;

export function isOrcaContext(env: NodeJS.ProcessEnv = process.env): boolean {
  return Boolean(env.ORCA_DISPATCH_ID || env.ORCA_AGENT_SESSION_ID || env.ORCA_BOT_TOOLS_TOKEN);
}

export function authorize(access: 'read' | 'write', allowNested: boolean, env = process.env): NodeJS.ProcessEnv {
  const raw = env.CALL_CLI_DEPTH ?? '0';
  const depth = Number(raw);
  if (!/^\d+$/.test(raw) || !Number.isSafeInteger(depth) || depth >= Number.MAX_SAFE_INTEGER) {
    throw new CliError('Invalid CALL_CLI_DEPTH', 5);
  }
  if (isOrcaContext(env) && access === 'write') {
    throw new CliError('Orca dispatch/session cannot delegate write work through call-cli. Use Orca orchestration worker-start.', 5);
  }
  if (depth >= 1 && !allowNested) {
    throw new CliError('Maximum CALL_CLI_DEPTH reached. Use --allow-nested for explicit recursion.', 5);
  }
  const clean = Object.fromEntries(Object.entries(env).filter(([name]) => !HOST_SESSION_VARS.test(name)));
  clean.CALL_CLI_DEPTH = String(depth + 1);
  return clean;
}

export function cooldownScope(member: string, model: string | null, device = hostname()): string {
  return JSON.stringify([device, member, model]);
}

export class SecretStore {
  constructor(readonly file = process.env.CALL_CLI_SOPS_FILE ??
    join(homedir(), '.agents', 'secrets', 'alex-tools.sops.json')) {}

  readiness() {
    const probe = spawnSync('sops', ['--version'], { stdio: 'ignore', timeout: 1000 });
    return { executable: probe.status === 0, encrypted_file_present: existsSync(this.file) };
  }

  inject(env: NodeJS.ProcessEnv, refs: Readonly<Record<string, string>>): NodeJS.ProcessEnv {
    if (!Object.keys(refs).length) return env;
    const result = spawnSync('sops', ['--decrypt', '--input-type', 'json', '--output-type', 'json', this.file], {
      env,
      timeout: 10000,
      maxBuffer: 1024 * 1024,
      stdio: ['ignore', 'pipe', 'ignore'],
    });
    let tree: unknown;
    try {
      if (result.status !== 0) throw new Error();
      tree = JSON.parse(result.stdout.toString('utf8'));
    } catch {
      throw new CliError('SOPS decryption failed');
    } finally {
      result.stdout?.fill(0);
    }

    const child = { ...env };
    for (const [name, ref] of Object.entries(refs)) {
      if (!/^[A-Z_][A-Z0-9_]*$/.test(name) || HOST_SESSION_VARS.test(name) ||
          /^(CALL_CLI_|PATH$|HOME$|NODE_OPTIONS$|DYLD_|LD_)/.test(name)) {
        throw new CliError('Invalid SOPS destination environment variable');
      }
      let value = tree;
      for (const segment of ref.split('.')) {
        value = value && typeof value === 'object' && Object.hasOwn(value, segment)
          ? (value as Record<string, unknown>)[segment] : undefined;
      }
      if (typeof value !== 'string' || !value || value.includes('\0')) {
        throw new CliError('A configured SOPS reference did not resolve to an environment value');
      }
      child[name] = value;
    }
    return child;
  }
}
