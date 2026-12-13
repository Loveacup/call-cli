import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { join, resolve } from 'node:path';
import { defaultRuntimes } from '@botiverse/oar';
import type { Tier } from './types.js';
import { authorize, CliError, SecretStore } from './guard.js';
import { oarRuntime } from './runtimes/oar-adapter.js';
import { ompRuntime } from './runtimes/omp.js';
import { hermesRuntime } from './runtimes/hermes.js';
import { kiroRuntime } from './runtimes/kiro.js';
import { asList, asObject, asString, type ManagedRuntime, type ModelChoice, type OpenOptions } from './runtimes/types.js';

export function configDir(): string {
  return resolve(process.env.CALL_CLI_CONFIG_DIR ?? join(homedir(), '.config', 'call-cli'));
}

export interface Member {
  id: string;
  runtime: ManagedRuntime;
  tier: Tier;
  aliases: string[];
  model?: string;
  effort?: string;
  endpoint?: string;
  refs: Record<string, string>;
}

const native = [ompRuntime, hermesRuntime, kiroRuntime];
const builtins = fileURLToPath(new URL('../../agents.json', import.meta.url));
export const ALIASES = new Map<string, string>([['agy', 'antigravity'], ['kiro-cli', 'kiro']]);

function aliasesFor(id: string): string[] {
  return [...ALIASES.entries()].filter(([, target]) => target === id).map(([alias]) => alias);
}

function extraMembers(file: string): Record<string, unknown> {
  try {
    const result = JSON.parse(readFileSync(file, 'utf8')) as unknown;
    const parsed = asObject(result);
    if (Array.isArray(result) || !result || typeof result !== 'object') throw new Error();
    return asObject(parsed.agents ?? parsed);
  } catch (error) {
    if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return {};
    throw new CliError('Cannot read agents.json');
  }
}

export class Registry {
  private readonly entries = new Map<string, Member>();

  constructor(file = join(configDir(), 'agents.json')) {
    const runtimes = new Map([...defaultRuntimes.list().map(oarRuntime), ...native].map(rt => [rt.id, rt]));
    for (const [id, runtime] of runtimes) {
      this.entries.set(id, { id, runtime, tier: runtime.tier, aliases: aliasesFor(id), refs: {} });
    }
    const defaults = extraMembers(builtins);
    const configured = extraMembers(file);
    const rawIds = new Set([...Object.keys(defaults), ...Object.keys(configured)]);
    const byCanonical = new Map<string, string[]>();
    for (const rawId of rawIds) {
      if (!/^[a-z][a-z0-9_-]{0,31}$/.test(rawId)) throw new CliError('Invalid member name in agents.json');
      const canonicalId = ALIASES.get(rawId) ?? rawId;
      const list = byCanonical.get(canonicalId) ?? [];
      list.push(rawId);
      byCanonical.set(canonicalId, list);
    }
    for (const [id, sourceIds] of byCanonical) {
      const aliasSources = sourceIds.filter(source => source !== id);
      const body: Record<string, unknown> = {};
      for (const source of aliasSources) Object.assign(body, asObject(defaults[source]));
      Object.assign(body, asObject(defaults[id]));
      for (const source of aliasSources) Object.assign(body, asObject(configured[source]));
      Object.assign(body, asObject(configured[id]));
      const entry = asObject(body);
      const name = asString(entry.runtime) ?? id;
      const runtime = runtimes.get(ALIASES.get(name) ?? name);
      if (!runtime) throw new CliError('Unsupported runtime for ' + id);
      const refs: Record<string, string> = Object.create(null) as Record<string, string>;
      for (const [refName, ref] of Object.entries(asObject(entry.secret_refs))) {
        if (typeof ref !== 'string' || !ref) throw new CliError('Invalid secret_refs entry for ' + id);
        refs[refName] = ref;
      }
      const declaredTier = asString(entry.tier);
      if (declaredTier && declaredTier !== 'T3_oneshot' && declaredTier !== runtime.tier) {
        throw new CliError('Invalid capability tier for ' + id);
      }
      const tier = declaredTier === 'T3_oneshot' ? declaredTier : runtime.tier;
      this.entries.set(id, { id, runtime, tier, aliases: aliasesFor(id), model: asString(entry.model),
        effort: asString(entry.effort), endpoint: asString(entry.lm_studio_url), refs });
    }
  }

  get(name: string): Member {
    const entry = this.entries.get(ALIASES.get(name) ?? name);
    if (!entry) throw new CliError('Unknown member ' + name);
    return entry;
  }

  list(): Member[] {
    return [...this.entries.values()].sort((a, b) => a.id.localeCompare(b.id));
  }

  async models(member: Member, cwd: string, mode?: string): Promise<ModelChoice[]> {
    const env = authorize('read', false);
    const options: OpenOptions = { cwd, mode, env, access: 'read', observe() {} };
    if (!member.endpoint) return member.runtime.listModels({ ...options,
      env: new SecretStore().inject(env, member.refs) });
    let url: URL;
    try {
      url = new URL('/v1/models', member.endpoint);
    } catch {
      throw new CliError('Invalid lm_studio_url');
    }
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
      throw new CliError('Invalid LM Studio endpoint');
    }
    const response = await fetch(url, { signal: AbortSignal.timeout(10000), redirect: 'error' });
    if (!response.ok) throw new CliError('LM Studio model probe returned HTTP ' + response.status);
    return asList(asObject(await response.json()).data).flatMap(row => {
      const id = asString(asObject(row).id);
      return id ? [{ id }] : [];
    });
  }
}
