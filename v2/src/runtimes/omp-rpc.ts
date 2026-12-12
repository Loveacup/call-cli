import { setTimeout as delay } from 'node:timers/promises';
import { CliError } from '../guard.js';
import type { RuntimeEvent } from '../types.js';
import { asList, asObject, asString, type ManagedSession, type ModelChoice, type OpenOptions } from './types.js';
import { Wire } from './wire.js';

export async function openOmpRpc(options: OpenOptions): Promise<ManagedSession> {
  const inputs = new Map<string, string>();
  let active: ReturnType<typeof Promise.withResolvers<void>> | null = null;
  let abortedTurn: Promise<void> | null = null;
  let closing = false;
  const emit = (event: Omit<RuntimeEvent, 'ts'>) => options.observe({ ...event, ts: Date.now() });
  const wire = new Wire('omp', ['--mode', 'rpc'], options.cwd, options.env, event => {
    const type = asString(event.type);
    const message = asObject(event.message);
    if (type === 'agent_end') {
      const terminal = asList(event.messages).map(asObject).findLast(item => item.role === 'assistant');
      const reason = asString(terminal?.stopReason) ?? 'end_turn';
      emit({ kind: 'turn_done', text: reason });
      if (reason === 'error') active?.reject(new CliError(asString(terminal?.errorMessage) ?? 'OMP RPC turn failed'));
      else active?.resolve();
    } else if (type === 'message_update') {
      const delta = asObject(event.assistantMessageEvent);
      if (delta.type === 'text_delta') emit({ kind: 'text_delta', text: asString(delta.delta) });
      if (delta.type === 'thinking_delta') emit({ kind: 'reasoning' });
    } else if ((type === 'message_end' || type === 'message_start') && message.role === 'user') {
      const text = asString(message.content) ?? asList(message.content).map(asObject)
        .map(part => asString(part.text) ?? '').join('');
      for (const [id, input] of inputs) {
        if (input.trim() === text.trim()) {
          inputs.delete(id);
          emit({ kind: 'user_message', input_id: id });
          break;
        }
      }
    } else if (type === 'tool_execution_start' || type === 'tool_execution_end') {
      const args = asObject(event.args);
      emit({ kind: type === 'tool_execution_start' ? 'tool_call_started' : 'tool_call_finished',
        id: asString(event.toolCallId), tool: asString(event.toolName),
        target: asString(args.path) ?? asString(args.command), failed: event.isError === true });
    }
  }, () => {
    if (!closing) emit({ kind: 'transport_exit' });
    active?.reject(new CliError('OMP RPC transport disconnected'));
  });
  try {
    if (options.resume) await wire.omp('switch_session', { sessionPath: options.resume });
    if (options.model) {
      const separation = options.model.indexOf('/');
      if (separation < 1) throw new CliError('OMP RPC model must use provider/model');
      await wire.omp('set_model', { provider: options.model.slice(0, separation), modelId: options.model.slice(separation + 1) });
    }
    if (options.effort) await wire.omp('set_thinking_level', { level: options.effort });
    const state = await wire.omp('get_state');
    const id = asString(state.sessionFile);
    if (!id) throw new CliError('OMP RPC did not report its native session file');
    const model = asObject(state.model);
    const efforts = asList(state.thinkingLevels).flatMap(value =>
      asString(value) ?? asString(asObject(value).id) ?? []);
    const models: ModelChoice[] = typeof model.provider === 'string' && typeof model.id === 'string'
      ? [{ id: model.provider + '/' + model.id, displayName: asString(model.name), default: true, efforts }]
      : [];
    const abort = async () => {
      if (!active) return;
      const current = active.promise;
      abortedTurn = current;
      await wire.omp('abort');
      const timer = new AbortController();
      let ends: boolean;
      try {
        ends = await Promise.race([
          current.then(() => true, () => true),
          delay(8000, false, { signal: timer.signal }).catch(() => false),
        ]);
      } finally {
        timer.abort();
      }
      if (!ends) {
        throw new CliError('OMP RPC cancellation was not observed');
      }
    };
    return {
      id, tier: 'T1_live_steer', models,
      async prompt(text, inputId) {
        if (active) throw new CliError('OMP RPC turn already active');
        inputs.set(inputId, text);
        const turn = Promise.withResolvers<void>();
        active = turn;
        try {
          await Promise.all([wire.omp('prompt', { message: text }, 900_000), turn.promise]);
        } finally {
          active = null;
        }
      },
      async deliver(text, inputId) {
        if (!active) return { landed: 'rejected', reason: 'No OMP RPC turn is active' };
        inputs.set(inputId, text);
        await wire.omp('steer', { message: text });
        return { landed: 'steered' };
      },
      abort,
      async dispose() {
        closing = true;
        try {
          if (active && abortedTurn !== active.promise) await abort().catch(() => undefined);
        } finally {
          await wire.close();
        }
      },
    };
  } catch (error) {
    await wire.close();
    throw error;
  }
}
