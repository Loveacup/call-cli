import { setTimeout as delay } from 'node:timers/promises';
import { CliError } from '../guard.js';
import type { RuntimeEvent } from '../types.js';
import { asList, asObject, asString, type Delivery, type ManagedSession, type ModelChoice, type OpenOptions } from './types.js';
import { Wire } from './wire.js';

export async function openOmpRpc(options: OpenOptions): Promise<ManagedSession> {
  const inputs = new Map<string, string>();
  let activeTurn: ReturnType<typeof Promise.withResolvers<void>> | null = null;
  let activePromise: Promise<void> | null = null;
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
      if (reason === 'error') activeTurn?.reject(new CliError(asString(terminal?.errorMessage) ?? 'OMP RPC turn failed'));
      else activeTurn?.resolve();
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
    activeTurn?.reject(new CliError('OMP RPC transport disconnected'));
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
    const abortTimeoutMs = () => {
      const configured = Number(options.env.CALL_CLI_ABORT_TIMEOUT_MS);
      return Number.isFinite(configured) && configured > 0 && configured <= 60_000 ? configured : 8000;
    };
    const abort = async () => {
      const current = activePromise;
      if (!current) return;
      abortedTurn = current;
      await wire.omp('abort');
      const timer = new AbortController();
      let ends: boolean;
      try {
        ends = await Promise.race([
          current.then(() => true, () => true),
          delay(abortTimeoutMs(), false, { signal: timer.signal }).catch(() => false),
        ]);
      } finally {
        timer.abort();
      }
      if (!ends) {
        throw new CliError('OMP RPC cancellation was not observed');
      }
    };
    const session: ManagedSession = {
      id, tier: 'T1_live_steer', models,
      async prompt(text, inputId) {
        if (activePromise) throw new CliError('OMP RPC turn already active');
        inputs.set(inputId, text);
        const turn = Promise.withResolvers<void>();
        activeTurn = turn;
        const running = Promise.all([wire.omp('prompt', { message: text }, 0), turn.promise])
          .then(() => undefined)
          .finally(() => {
            if (activeTurn === turn) activeTurn = null;
            if (activePromise === running) activePromise = null;
          });
        activePromise = running;
        return running;
      },
      async deliver(text, inputId, when): Promise<Delivery> {
        if (when === 'interrupt') {
          if (activePromise) await abort();
          const completion = session.prompt(text, inputId);
          void completion.catch(() => undefined);
          return { landed: 'prompted', completion };
        }
        if (!activePromise) return { landed: 'rejected', reason: 'No OMP RPC turn is active' };
        inputs.set(inputId, text);
        try {
          await wire.omp('steer', { message: text });
          return { landed: 'steered' };
        } catch (error) {
          inputs.delete(inputId);
          throw error;
        }
      },
      abort,
      async dispose() {
        closing = true;
        try {
          if (activePromise && abortedTurn !== activePromise) await abort().catch(() => undefined);
        } finally {
          await wire.close();
        }
      },
    };
    return session;
  } catch (error) {
    await wire.close();
    throw error;
  }
}
