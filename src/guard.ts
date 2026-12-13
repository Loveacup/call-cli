import { hostname, homedir } from 'node:os';
import { delimiter, extname, join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { existsSync, statSync } from 'node:fs';

export class CliError extends Error {
  constructor(message: string, readonly exitCode = 2) {
    super(message);
  }
}

export const HOST_SESSION_VARS = /^(ANTIGRAVITY_|CODEX_|CLAUDECODE$|CLAUDE_CODE_|ORCA_|HERMES_SESSION|PI_SESSION|OMP_SESSION)/;

export function isOrcaContext(env: NodeJS.ProcessEnv = process.env): boolean {
  return Boolean(env.ORCA_DISPATCH_ID || env.ORCA_AGENT_SESSION_ID || env.ORCA_BOT_TOOLS_TOKEN);
}

export function isLocalHost(address: string): boolean {
  const normalized = address.replace(/^\[|\]$/g, '').toLowerCase();
  return normalized === '127.0.0.1' || normalized === '::1' || normalized === 'localhost';
}

function envLookup(env: NodeJS.ProcessEnv, target: string): string | undefined {
  const key = Object.keys(env).findLast(name => name.toLowerCase() === target.toLowerCase());
  return key ? env[key] : undefined;
}

export function resolveWindowsBinary(
  binary: string,
  env: NodeJS.ProcessEnv,
  isFile: (candidate: string) => boolean = candidate => Boolean(statSync(candidate, { throwIfNoEntry: false })?.isFile()),
): string {
  const pathext = (envLookup(env, 'PATHEXT') || '.COM;.EXE;.BAT;.CMD').split(';').filter(Boolean);
  const dirs = binary.includes('/') || binary.includes('\\')
    ? ['']
    : (envLookup(env, 'PATH') ?? '').split(delimiter).filter(Boolean);
  const hasExt = Boolean(extname(binary));
  for (const dir of dirs) {
    const base = dir ? join(dir, binary) : binary;
    const candidates = hasExt ? [base] : [...pathext.map(ext => base + ext), base];
    for (const candidate of candidates) {
      try {
        if (isFile(candidate)) return candidate;
      } catch {
        // Skip unreadable PATH entries or broken Windows App Execution Alias reparse points.
      }
    }
  }
  return binary;
}

export function quoteCmdArg(value: string): string {
  if (/[\0\r\n]/.test(value)) throw new CliError('Command argument contains forbidden control characters');
  if (value.length > 0 && !/[\s"&|<>^()%]/.test(value)) return value;
  const escaped = value.replace(/(\\*)"/g, '$1$1\\"').replace(/(\\+)$/, '$1$1').replaceAll('%', '"^%"');
  return '"' + escaped + '"';
}

export function spawnArgs(
  binary: string,
  args: string[],
  env: NodeJS.ProcessEnv = process.env,
): { file: string; args: string[]; verbatim: boolean } {
  if (process.platform !== 'win32') return { file: binary, args, verbatim: false };
  const resolved = resolveWindowsBinary(binary, env);
  if (!/\.(?:cmd|bat)$/i.test(resolved)) return { file: resolved, args, verbatim: false };
  const cmdLine = [quoteCmdArg(resolved), ...args.map(quoteCmdArg)].join(' ');
  return {
    file: envLookup(env, 'COMSPEC') || 'cmd.exe',
    args: ['/d', '/s', '/c', '"' + cmdLine + '"'],
    verbatim: true,
  };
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
    const cmd = spawnArgs('sops', ['--version']);
    const probe = spawnSync(cmd.file, cmd.args, {
      stdio: 'ignore', timeout: 1000, windowsHide: true, windowsVerbatimArguments: cmd.verbatim,
    });
    return { executable: probe.status === 0, encrypted_file_present: existsSync(this.file) };
  }

  private decrypt(env: NodeJS.ProcessEnv): unknown {
    const cmd = spawnArgs('sops', ['--decrypt', '--input-type', 'json', '--output-type', 'json', this.file], env);
    const result = spawnSync(cmd.file, cmd.args, {
      env,
      timeout: 10000,
      maxBuffer: 1024 * 1024,
      stdio: ['ignore', 'pipe', 'ignore'],
      windowsHide: true,
      windowsVerbatimArguments: cmd.verbatim,
    });
    try {
      if (result.status !== 0) throw new Error();
      return JSON.parse(result.stdout.toString('utf8'));
    } catch {
      throw new CliError('SOPS decryption failed');
    } finally {
      result.stdout?.fill(0);
    }
  }

  private lookupRef(tree: unknown, ref: string): { found: boolean; value: unknown } {
    let value = tree;
    for (const segment of ref.split('.')) {
      if (!value || typeof value !== 'object' || !Object.hasOwn(value, segment)) {
        return { found: false, value: undefined };
      }
      value = (value as Record<string, unknown>)[segment];
    }
    return { found: true, value };
  }

  resolveFirst(env: NodeJS.ProcessEnv, refs: readonly string[]): string {
    if (!refs.length) throw new CliError('A configured SOPS reference did not resolve to an environment value');
    const tree = this.decrypt(env);
    for (const ref of refs) {
      const hit = this.lookupRef(tree, ref);
      if (!hit.found) continue;
      if (typeof hit.value !== 'string' || !hit.value || hit.value.includes('\0')) {
        throw new CliError('A configured SOPS reference did not resolve to an environment value');
      }
      return hit.value;
    }
    throw new CliError('A configured SOPS reference did not resolve to an environment value');
  }

  inject(env: NodeJS.ProcessEnv, refs: Readonly<Record<string, string>>): NodeJS.ProcessEnv {
    if (!Object.keys(refs).length) return env;
    const tree = this.decrypt(env);
    const child = { ...env };
    for (const [name, ref] of Object.entries(refs)) {
      if (!/^[A-Z_][A-Z0-9_]*$/.test(name) || HOST_SESSION_VARS.test(name) ||
          /^(CALL_CLI_|PATH$|HOME$|USERPROFILE$|COMSPEC$|PATHEXT$|SYSTEMROOT$|NODE_OPTIONS$|DYLD_|LD_)/.test(name)) {
        throw new CliError('Invalid SOPS destination environment variable');
      }
      const hit = this.lookupRef(tree, ref);
      if (!hit.found || typeof hit.value !== 'string' || !hit.value || hit.value.includes('\0')) {
        throw new CliError('A configured SOPS reference did not resolve to an environment value');
      }
      child[name] = hit.value;
    }
    return child;
  }
}
