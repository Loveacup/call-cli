import { acpRuntime, type AcpProfile } from './acp.js';
import type { OpenOptions } from './types.js';

export function kiroArguments(version: string | undefined, options: OpenOptions): string[] {
  const major = Number(version?.split('.')[0]);
  const configured = options.model || options.effort;
  const base = major >= 3 ? ['acp', '--agent-engine', configured ? 'v2' : 'v3'] : ['acp'];
  if (options.model) base.push('--model', options.model);
  if (options.effort) base.push('--effort', options.effort);
  return base;
}

export const kiroProfile: AcpProfile = {
  id: 'kiro', binary: 'kiro-cli', tier: 'T2_cancel_resume',
  args: kiroArguments,
  configViaArgs: true,
};

export const kiroRuntime = acpRuntime(kiroProfile);
