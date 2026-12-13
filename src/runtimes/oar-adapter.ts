import { randomUUID } from 'node:crypto';
import { awaitTurnEnd, promptAndWait, type AvailableInstallation, type Event, type Runtime, type Session } from '@botiverse/oar';
import { CliError, HOST_SESSION_VARS } from '../guard.js';
import type { RuntimeEvent, Tier } from '../types.js';
import { asObject, asString, type Delivery, type ManagedRuntime, type OpenOptions } from './types.js';

function overlay(env: NodeJS.ProcessEnv): Record<string, string | null> {
  const result: Record<string, string | null> = {};
  for (const [key, value] of Object.entries(env)) {
    if (value !== undefined) result[key] = value;
  }
  for (const key of Object.keys(process.env)) {
    if (HOST_SESSION_VARS.test(key)) result[key] = null;
  }
  return result;
}

function target(input?: string): string | undefined {
  if (!input) return undefined;
  try {
    const info = asObject(JSON.parse(input));
    return asString(info.path) ?? asString(info.file_path) ?? asString(info.command) ?? input.slice(0, 250);
  } catch {
    return input.slice(0, 250);
  }
}

function project(event: Event, receive: (event: RuntimeEvent) => void, session: Session, inputs: ReadonlyMap<string, string>): void {
  if (event.agentPath.length > 0) return;
  const ts = Date.now();
  switch (event.kind) {
    case 'text_delta':
      receive({ kind: event.kind, ts, text: event.text });
      break;
    case 'reasoning':
      receive({ kind: event.kind, ts });
      break;
    case 'tool_call_started':
      receive({ kind: event.kind, ts, id: event.callId, tool: event.toolName ?? event.tool,
        target: target(event.input) });
      break;
    case 'tool_call_ended':
      receive({ kind: 'tool_call_finished', ts, id: event.callId,
        failed: event.result === 'failed' || Number(event.exitCode ?? 0) !== 0 });
      break;
    case 'user_message':
      if (event.evidence !== 'acknowledged') receive({ kind: event.kind, ts, input_id: event.inputId ? inputs.get(event.inputId) : undefined });
      break;
    case 'turn_ended':
      receive({ kind: 'turn_done', ts, text: event.outcome.kind });
      break;
    case 'app_request':
      if (/approval|permission|question|elicitation/i.test(event.type)) {
        receive({ kind: 'permission_requested', ts, id: event.requestId });
      }
      break;
    case 'app_answered':
      receive({ kind: 'permission_resolved', ts, id: event.requestId });
      break;
    case 'exited':
      receive({ kind: 'transport_exit', ts });
      break;
    default: {
      if (!/usage|context/.test(event.kind)) break;
      const usage = session.contextUsage().value;
      const values = asObject(usage);
      const tokens = values.tokens;
      const window = values.contextWindow;
      receive({ kind: 'usage_update', ts, context_pct: typeof tokens === 'number' &&
        typeof window === 'number' && window > 0 ? 100 * tokens / window : undefined });
    }
  }
}

const hot = new Set(['antigravity', 'codex', 'pi', 'claude', 'opencode', 'dsh', 'kimi']);

export function oarRuntime(runtime: Runtime): ManagedRuntime {
  const probe = async (env: NodeJS.ProcessEnv) => runtime.installation?.({ env: overlay(env), timeoutMs: 5000 });
  const available = async (env: NodeJS.ProcessEnv): Promise<AvailableInstallation> => {
    const result = await probe(env);
    if (result?.kind !== 'available') throw new CliError(runtime.id + ' installation: ' + (result?.kind ?? 'unsupported'));
    return result;
  };
  const tier: Tier = hot.has(runtime.id) ? 'T1_live_steer' : 'T2_cancel_resume';
  return {
    id: runtime.id, tier,
    async installation(env) {
      const result = await probe(env);
      if (!result) return { kind: 'unsupported' };
      if (result.kind !== 'available') return result.kind === 'unsupported'
        ? { kind: result.kind, reason: result.reason } : result;
      return result.via === 'bundled' ? { kind: 'bundled' } : { kind: 'installed', version: result.version };
    },
    async listModels(options) {
      const installed = await available(options.env);
      if (!runtime.listModels) throw new CliError(runtime.id + ' does not expose live model discovery');
      const result = await runtime.listModels(installed, { cwd: options.cwd, env: overlay(options.env), timeoutMs: 30000 });
      if (result.kind !== 'ok') throw new CliError(runtime.id + ' model listing: ' + result.kind);
      return result.models.map(entry => ({ id: entry.id, displayName: entry.displayName,
        efforts: entry.effortLevels, default: entry.default }));
    },
    async live(env) {
      const installed = await available(env);
      const options = { env: overlay(env), timeoutMs: 25000 };
      const [auth, usage] = await Promise.allSettled([
        runtime.authStatus?.(installed, options),
        runtime.accountUsage?.(installed, options),
      ]);
      return { login: auth.status === 'fulfilled' ? auth.value ?? null : { status: 'probe_failed' },
        account_usage: usage.status === 'fulfilled' ? usage.value ?? null : { status: 'probe_failed' } };
    },
    async open(options: OpenOptions) {
      const installed = await available(options.env);
      const childEnv = overlay(options.env);
      if (runtime.id === 'codex' && options.access === 'read') {
        childEnv.OAR_CODEX_SANDBOX = 'read-only';
      }
      const session = await runtime.session(installed, {
        cwd: options.cwd, env: childEnv, model: options.model, effort: options.effort,
        resume: options.resume,
      });
      const inputs = new Map<string, string>();
      const correlate = (inputId: string) => {
        const uuid = randomUUID();
        inputs.set(uuid, inputId);
        return uuid;
      };
      const unsubscribe = session.events(event => project(event, options.observe, session, inputs));
      return {
        id: session.id, tier: session.steer ? 'T1_live_steer' : 'T2_cancel_resume', models: [],
        async prompt(text, inputId) {
          const result = await promptAndWait(session, text, { inputId: correlate(inputId) });
          if (result.kind === 'rejected') throw new CliError('OAR prompt rejected: ' + result.reason);
          if (result.kind === 'ended' && result.outcome.kind === 'failed') {
            throw new CliError('OAR runtime turn failed: ' + result.outcome.failure);
          }
        },
        async deliver(text, inputId, when): Promise<Delivery> {
          if (when === 'now' && (!session.steer || session.status().value.kind !== 'running')) {
            return { landed: 'rejected', reason: 'No hot-steerable OAR turn is active' };
          }
          const uuid = correlate(inputId);
          const prior = session.records().at(-1)?.seq ?? -1;
          const result = await session.deliver(text, when === 'interrupt'
            ? { when, inputId: uuid, maxWaitMs: 5000 } : { when, inputId: uuid });
          if (when === 'interrupt' && (result.landed === 'prompted' || result.landed === 'queued')) {
            let afterSeq = prior;
            let waitId: string = uuid;
            if (result.landed === 'prompted') {
              afterSeq = result.result.seq;
              const body = result.result.request.body;
              if ('inputId' in body && typeof body.inputId === 'string') {
                waitId = body.inputId;
                inputs.set(waitId, inputId);
              }
            }
            const completion = awaitTurnEnd(session, afterSeq, waitId).then(end => {
              if (end.kind === 'failed') throw new CliError('OAR continuation failed: ' + end.failure);
            });
            void completion.catch(() => undefined);
            return { landed: result.landed, completion };
          }
          return { landed: result.landed, reason: result.landed === 'rejected' ? result.reason : undefined };
        },
        async abort() { await session.abort(); },
        async dispose() {
          unsubscribe();
          await session.dispose();
        },
      };
    },
  };
}
