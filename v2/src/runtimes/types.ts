import type { Access, ReadonlyEnforcement, RuntimeEvent, Tier } from '../types.js';

export interface OpenOptions {
  cwd: string;
  env: NodeJS.ProcessEnv;
  access: Access;
  model?: string;
  effort?: string;
  resume?: string;
  mode?: string;
  observe: (event: RuntimeEvent) => void;
}

export function readonlyEnforcement(runtimeId: string): ReadonlyEnforcement {
  if (runtimeId === 'codex') return 'enforced';
  if (runtimeId === 'omp' || runtimeId === 'kiro' || runtimeId === 'hermes') return 'permission_gated';
  return 'advisory_post_audit';
}

export interface ModelChoice {
  id: string;
  displayName?: string;
  efforts?: readonly string[];
  default?: boolean;
}

export interface Installation {
  kind: 'installed' | 'bundled' | 'unsupported' | 'not_found' | 'error';
  version?: string;
  reason?: string;
}

export interface Delivery {
  landed: 'prompted' | 'steered' | 'queued' | 'rejected';
  reason?: string;
  completion?: Promise<void>;
}

export interface ManagedSession {
  id: string;
  tier: Tier;
  models: ModelChoice[];
  prompt(text: string, inputId: string): Promise<void>;
  deliver(text: string, inputId: string, when: 'now' | 'interrupt'): Promise<Delivery>;
  abort(): Promise<void>;
  dispose(): Promise<void>;
}

export interface ManagedRuntime {
  id: string;
  tier: Tier;
  installation(env: NodeJS.ProcessEnv): Promise<Installation>;
  open(options: OpenOptions): Promise<ManagedSession>;
  listModels(options: OpenOptions): Promise<ModelChoice[]>;
  live?(env: NodeJS.ProcessEnv): Promise<unknown>;
}

export function asObject(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

export function asList(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

export function asString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined;
}
