import { CliError } from './guard.js';
import type { AgyMode } from './types.js';

export const AGY_SHORTHANDS: Readonly<Record<string, string>> = {
  oc: 'gemini-pro-orchestrator',
  oa: 'gemini-pro-orchestrator-argon',
  on: 'gemini-pro-orchestrator-neon',
  '4c': 'gemini-4-carbon',
  g4c: 'gemini-4-carbon',
  '4a': 'gemini-pro-orchestrator-argon',
  g4a: 'gemini-pro-orchestrator-argon',
  '4h': 'gemini-4-hydrogen',
  g4h: 'gemini-4-hydrogen',
  '4n': 'gemini-4-neon',
  g4n: 'gemini-4-neon',
};

const LEADING_SWARM = /^\/swarm(?:\s+|$)/i;
const MALFORMED_SHORTHAND = /^(?:(?:o[can]|g?4[cahn])[st]{1,3}(?:-(?:low|medium|high|xhigh))?|(?:o[can]|g?4[cahn])-(?:low|medium|high|xhigh)|g?4[bdefgijklmpqrstuvwxyz])$/i;

export function resolveAgyTarget(
  memberId: string,
  rawModel: string | null,
  rawAgyMode: string | undefined,
): { model: string | null; agyMode: AgyMode | null } {
  if (rawAgyMode !== undefined) {
    if (memberId !== 'antigravity') {
      throw new CliError('--agy-mode is only supported for member antigravity (alias: agy)');
    }
    if (rawAgyMode !== 'single' && rawAgyMode !== 'swarm') {
      throw new CliError('Invalid --agy-mode (expected single or swarm)');
    }
  }
  if (memberId !== 'antigravity') return { model: rawModel, agyMode: null };

  const explicitMode: AgyMode | null = rawAgyMode === 'single' || rawAgyMode === 'swarm' ? rawAgyMode : null;
  if (rawModel === null) return { model: null, agyMode: explicitMode };

  const key = rawModel.trim().toLowerCase();
  const base = Object.hasOwn(AGY_SHORTHANDS, key)
    ? { model: AGY_SHORTHANDS[key], inferred: 'single' as const }
    : key.endsWith('s') && Object.hasOwn(AGY_SHORTHANDS, key.slice(0, -1))
      ? { model: AGY_SHORTHANDS[key.slice(0, -1)], inferred: 'swarm' as const }
      : null;
  if (base) {
    if (explicitMode !== null && explicitMode !== base.inferred) {
      throw new CliError('Conflicting AGY shorthand "' + rawModel + '" (' + base.inferred + ') and --agy-mode ' + explicitMode);
    }
    return { model: base.model, agyMode: base.inferred };
  }
  if (MALFORMED_SHORTHAND.test(key)) {
    throw new CliError(
      'Malformed AGY model shorthand "' + rawModel +
      '". Supported shorthands: oc/oa/on/4c/4a/4h/4n/g4c/g4a/g4h/g4n (with optional trailing s for swarm), or pass a full model ID.',
    );
  }
  return { model: rawModel, agyMode: explicitMode };
}

export function stripLeadingSwarmToken(task: string): string {
  const trimmed = task.trimStart();
  return LEADING_SWARM.test(trimmed) ? trimmed.replace(LEADING_SWARM, '') : task;
}

export function applyAgySwarmPrompt(composed: string, agyMode: AgyMode | null): string {
  if (agyMode !== 'swarm' || LEADING_SWARM.test(composed.trimStart())) return composed;
  return '/swarm\n' + composed;
}
