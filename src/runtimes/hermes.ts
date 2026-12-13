import { acpRuntime, type AcpProfile } from './acp.js';
import type { Delivery } from './types.js';

export const hermesProfile: AcpProfile = {
  id: 'hermes',
  binary: 'hermes',
  tier: 'T1_live_steer',
  args: () => ['acp'],
  async steer(session, text, _inputId, when) {
    let notice: Delivery | undefined;
    const stopCapture = session.captureNotice(message => {
      if (message.startsWith('⚠️ Steer failed:')) {
        notice = { landed: 'rejected', reason: message };
      } else if (message.startsWith('⏩ Steer queued for the active turn:') ||
                 message.trim() === 'Redirected the active turn with your correction.') {
        notice = { landed: 'steered' };
      } else if (/^(?:No active turn .+ )?[Qq]ueued for the next turn\./.test(message)) {
        notice = { landed: 'queued' };
      } else return false;
      return true;
    });

    try {
      const result = await session.wire.rpc('session/prompt', {
        sessionId: session.id,
        prompt: [{ type: 'text', text: when === 'now' ? '/steer ' + text : text }],
      });
      if (result.stopReason !== 'end_turn') return { landed: 'rejected', reason: 'Hermes refused control' };
      if (notice?.landed === 'steered') session.observeUser(text);
      return notice ?? { landed: 'queued', reason: 'Hermes supplied no explicit hot-control acknowledgement' };
    } finally {
      stopCapture();
    }
  },
};

export const hermesRuntime = acpRuntime(hermesProfile);
