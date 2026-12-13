import { acpRuntime, type AcpProfile } from './acp.js';
import { openOmpRpc } from './omp-rpc.js';
import { observeOmpTranscript } from './omp-transcript.js';
import { asObject, asString } from './types.js';

export const ompProfile: AcpProfile = {
  id: 'omp', binary: 'omp', tier: 'T1_live_steer',
  args: (_version, options) => options.access === 'write'
    ? ['acp', '--auto-approve', '--allow-home']
    : ['acp', '--allow-home'],
  supportsSteer: init => {
    const steering = asObject(init._meta).steering;
    return steering === true || asObject(steering).supported === true;
  },
  async steer(session, text) {
    const result = await session.wire.rpc('_session/steering', {
      sessionId: session.id,
      prompt: [{ type: 'text', text }],
      _meta: { steering: { queue: 'steering' } },
    });
    return result.outcome === 'injected' ? { landed: 'steered' } :
      { landed: 'rejected', reason: asString(result.reason) ?? 'OMP did not inject into the active turn' };
  },
  transcript: observeOmpTranscript,
  fallback: openOmpRpc,
};

export const ompRuntime = acpRuntime(ompProfile);
