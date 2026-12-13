import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { setTimeout as delay } from 'node:timers/promises';
import { CliError, spawnArgs } from '../guard.js';
import type { RuntimeEvent, Tier } from '../types.js';
import { asList, asObject, asString, type Delivery, type Installation, type ManagedRuntime,
  type ManagedSession, type ModelChoice, type OpenOptions } from './types.js';
import { Wire, type WireOptions } from './wire.js';

const exec = promisify(execFile);
const READ_ONLY_TOOL_KINDS = new Set(['read', 'search', 'fetch', 'think']);

export function parseVersion(output: string): string | undefined {
  return /(?:^|[^\d.])v?(\d+\.\d+(?:\.\d+)?(?:[-+][\w.-]+)?)\b/i.exec(output)?.[1];
}

export async function executable(binary: string, env: NodeJS.ProcessEnv): Promise<Installation> {
  try {
    const cmd = spawnArgs(binary, ['--version'], env);
    const { stdout, stderr } = await exec(cmd.file, cmd.args, {
      env, timeout: 4000, maxBuffer: 64 * 1024, windowsHide: true, windowsVerbatimArguments: cmd.verbatim,
    });
    const version = parseVersion(stdout + '\n' + stderr);
    return { kind: 'installed', version };
  } catch (error) {
    if (error instanceof Error && 'code' in error && error.code === 'ENOENT') return { kind: 'not_found' };
    return { kind: 'error', reason: binary + ' version probe failed' };
  }
}

export interface AcpProfile {
  id: string;
  binary: string;
  tier: Tier;
  args: (version: string | undefined, options: OpenOptions) => string[];
  steer?: (session: AcpSession, text: string, inputId: string, when: 'now' | 'interrupt') => Promise<Delivery>;
  supportsSteer?: (initialize: Record<string, unknown>) => boolean;
  transcript?: (session: AcpSession) => () => void;
  configViaArgs?: boolean;
  fallback?: (options: OpenOptions) => Promise<ManagedSession>;
  abortTimeoutMs?: number;
  wireOptions?: WireOptions;
}

function choices(values: unknown): Record<string, unknown>[] {
  return asList(values).flatMap(value => {
    const entry = asObject(value);
    return entry.options ? choices(entry.options) : [entry];
  });
}

function catalog(result: Record<string, unknown>): ModelChoice[] {
  const config = asList(result.configOptions).map(asObject);
  const setting = config.find(item => item.category === 'model' || item.id === 'model');
  const thinking = config.find(item => item.category === 'thought_level' || /thinking|effort/.test(String(item.id)));
  const legacy = asObject(result.models);
  const models = setting ? choices(setting.options) : choices(legacy.availableModels);
  const efforts = choices(thinking?.options).flatMap(item => asString(item.value) ?? []);
  return models.flatMap(item => {
    const id = asString(item.value) ?? asString(item.modelId) ?? asString(item.id);
    return id ? [{
      id,
      displayName: asString(item.name) ?? asString(item.label),
      default: id === (setting?.currentValue ?? legacy.currentModelId),
      efforts: efforts.length ? efforts : undefined,
    }] : [];
  });
}

export class AcpSession implements ManagedSession {
  id = '';
  tier: Tier;
  models: ModelChoice[] = [];
  readonly wire: Wire;
  running = false;
  private closing = false;
  private loadSupported = false;
  private closeSupported = false;
  private canObserve = false;
  private current: Promise<void> | null = null;
  private abortedTurn: Promise<void> | null = null;
  private readonly activeInputs = new Map<string, string>();
  private readonly chunks = new Map<string, string>();
  private transcriptCleanup?: () => void;
  private readonly tools = new Map<string, { tool?: string; target?: string }>();
  private readonly finishedTools = new Set<string>();
  private readonly notices = new Set<(text: string) => boolean>();

  captureNotice(match: (text: string) => boolean): () => void {
    this.notices.add(match);
    return () => this.notices.delete(match);
  }

  constructor(readonly profile: AcpProfile, readonly options: OpenOptions, argv: string[]) {
    this.tier = profile.tier;
    this.wire = new Wire(profile.binary, argv, options.cwd, options.env, frame => this.receive(frame),
      () => { if (!this.closing) this.emit({ kind: 'transport_exit' }); }, profile.wireOptions);
  }

  private emit(event: Omit<RuntimeEvent, 'ts'>): void {
    this.options.observe({ ...event, ts: Date.now() });
  }

  async initialize(): Promise<void> {
    const init = await this.wire.rpc('initialize', {
      protocolVersion: 1, clientCapabilities: {},
      clientInfo: { name: 'call-cli', version: '2.1.1' },
    });
    if (init.protocolVersion !== 1) throw new CliError('Incompatible ACP protocol');
    const capabilities = asObject(init.agentCapabilities);
    this.loadSupported = capabilities.loadSession === true;
    this.closeSupported = Boolean(asObject(capabilities.sessionCapabilities).close);
    if (this.profile.supportsSteer && !this.profile.supportsSteer(init)) this.tier = 'T2_cancel_resume';
    await this.openNative(this.options.resume);
    this.transcriptCleanup = this.profile.transcript?.(this);
  }

  private async openNative(resume?: string): Promise<void> {
    if (resume && !this.loadSupported) throw new CliError('Runtime did not negotiate ACP loadSession');
    this.canObserve = false;
    const result = await this.wire.rpc(resume ? 'session/load' : 'session/new', {
      cwd: this.options.cwd, mcpServers: [], ...(resume ? { sessionId: resume } : {}),
    }, 85000);
    this.id = asString(result.sessionId) ?? resume ?? '';
    if (!this.id) throw new CliError('ACP session returned no native identifier');
    this.models = catalog(result);
    const options = asList(result.configOptions).map(asObject);
    if (!this.profile.configViaArgs && this.options.model) {
      const setting = options.find(item => item.id === 'model' || item.category === 'model');
      if (setting && typeof setting.id === 'string') await this.wire.rpc('session/set_config_option', {
        sessionId: this.id, configId: setting.id, value: this.options.model,
      });
      else await this.wire.rpc('session/set_model', { sessionId: this.id, modelId: this.options.model });
    }
    if (!this.profile.configViaArgs && this.options.effort) {
      const setting = options.find(item => item.category === 'thought_level' || /thinking|effort/.test(String(item.id)));
      if (typeof setting?.id !== 'string') throw new CliError('ACP session has no effort selector');
      await this.wire.rpc('session/set_config_option', {
        sessionId: this.id, configId: setting.id, value: this.options.effort,
      });
    }
    this.canObserve = true;
  }

  private receive(frame: Record<string, unknown>): void {
    const params = asObject(frame.params);
    if (typeof frame.id === 'string' || typeof frame.id === 'number') {
      if (frame.method === 'session/request_permission') {
        const id = 'permission_' + frame.id;
        const tool = asObject(params.toolCall);
        this.emit({ kind: 'permission_requested', id, text: asString(tool.title) });
        const options = asList(params.options).map(asObject);
        const allowOnce = options.find(option => option.kind === 'allow_once');
        const rejectOnce = options.find(option => option.kind === 'reject_once');
        const toolKind = asString(tool.kind);
        const isRead = this.options.access === 'read' || this.options.env.CALL_CLI_ACCESS === 'read';
        let outcome: Record<string, unknown>;
        if (!isRead && (this.options.access === 'write' || this.options.env.CALL_CLI_ACCESS === 'write')) {
          outcome = typeof allowOnce?.optionId === 'string'
            ? { outcome: 'selected', optionId: allowOnce.optionId } : { outcome: 'cancelled' };
        } else if (toolKind && READ_ONLY_TOOL_KINDS.has(toolKind) && typeof allowOnce?.optionId === 'string') {
          outcome = { outcome: 'selected', optionId: allowOnce.optionId };
        } else if (typeof rejectOnce?.optionId === 'string') {
          outcome = { outcome: 'selected', optionId: rejectOnce.optionId };
        } else {
          outcome = { outcome: 'cancelled' };
        }
        this.wire.reply(frame.id, { outcome });
        this.emit({ kind: 'permission_resolved', id });
      } else this.wire.refuse(frame.id);
      return;
    }
    if (frame.method !== 'session/update' || !this.canObserve || params.sessionId !== this.id) return;
    const update = asObject(params.update);
    const type = asString(update.sessionUpdate);
    const text = asString(asObject(update.content).text);
    if (type === 'agent_message_chunk') {
      if (text && ![...this.notices].some(match => match(text))) this.emit({ kind: 'text_delta', text });
    } else if (type === 'agent_thought_chunk') {
      this.emit({ kind: 'reasoning' });
    } else if (type === 'user_message_chunk' && text) {
      const messageId = asString(update.messageId) ?? 'user';
      const combined = (this.chunks.get(messageId) ?? '') + text;
      if (combined.length < 256 * 1024) this.chunks.set(messageId, combined);
      if (this.observeUser(combined)) this.chunks.delete(messageId);
    } else if (type === 'tool_call' || type === 'tool_call_update') {
      this.toolUpdate(type, update);
    } else if (type === 'usage_update') {
      const used = update.used;
      const size = update.size;
      this.emit({ kind: 'usage_update', context_pct: typeof used === 'number' && typeof size === 'number' && size > 0
        ? 100 * used / size : undefined });
    } else if (type === 'config_option_update') {
      const models = catalog(update);
      if (models.length) this.models = models;
    } else if (type === 'plan') {
      this.emit({ kind: 'plan_update' });
    }
  }

  private toolUpdate(type: string, update: Record<string, unknown>): void {
    const id = asString(update.toolCallId);
    if (id && this.finishedTools.has(id)) return;
    const old = id ? this.tools.get(id) : undefined;
    const input = asObject(update.rawInput);
    const target = asString(input.path) ?? asString(input.file_path) ?? asString(input.command) ??
      asString(asObject(asList(update.locations)[0]).path) ?? old?.target;
    const nativeKind = asString(update.kind);
    const tool = nativeKind && nativeKind !== 'other' ? nativeKind : asString(update.title) ?? old?.tool;
    if (type === 'tool_call' || (id && !old)) {
      if (id) this.tools.set(id, { tool, target });
      this.emit({ kind: 'tool_call_started', id, tool, target });
    }
    if (update.status === 'completed' || update.status === 'failed' || update.status === 'cancelled') {
      if (id) {
        this.tools.delete(id);
        this.finishedTools.add(id);
      }
      this.emit({ kind: 'tool_call_finished', id, tool, target, failed: update.status !== 'completed' });
    }
  }

  remember(text: string, id: string): void {
    if ([...this.activeInputs.values()].includes(text)) {
      throw new CliError('An identical native input is already awaiting attribution');
    }
    this.activeInputs.set(id, text);
  }

  forget(id: string): void {
    this.activeInputs.delete(id);
  }

  observeUser(text: string): boolean {
    const trimmed = text.trim();
    const steered = trimmed.startsWith('/steer ') ? trimmed.slice(7).trim() : null;
    for (const [id, original] of this.activeInputs) {
      const expected = original.trim();
      if (expected === trimmed || (steered !== null && expected === steered)) {
        this.activeInputs.delete(id);
        this.emit({ kind: 'user_message', input_id: id });
        return true;
      }
    }
    return false;
  }

  async prompt(text: string, inputId: string): Promise<void> {
    if (this.running) throw new CliError('Native ACP turn already active');
    this.remember(text, inputId);
    this.running = true;
    this.tools.clear();
    this.finishedTools.clear();
    const turn = this.wire.rpc('session/prompt', {
      sessionId: this.id, prompt: [{ type: 'text', text }],
    }, 0).then(result => {
      const reason = asString(result.stopReason);
      if (!reason) throw new CliError('ACP prompt ended without a stop reason');
      this.emit({ kind: 'turn_done', text: reason });
      if (!['end_turn', 'cancelled'].includes(reason)) throw new CliError('ACP turn stopped: ' + reason);
    }).finally(() => {
      this.running = false;
      this.current = null;
    });
    this.current = turn;
    return turn;
  }

  async deliver(text: string, inputId: string, when: 'now' | 'interrupt'): Promise<Delivery> {
    if (when === 'now' && this.tier === 'T1_live_steer' && this.profile.steer && this.running) {
      this.remember(text, inputId);
      try {
        const outcome = await this.profile.steer(this, text, inputId, when);
        if (outcome.landed === 'rejected') this.forget(inputId);
        return outcome;
      } catch (error) {
        this.forget(inputId);
        throw error;
      }
    }
    if (when === 'now') {
      return {
        landed: 'rejected',
        reason: this.tier === 'T1_live_steer' ? 'No native turn is active' : 'T2 runtime has no hot steer. Use intervene.',
      };
    }
    if (this.tier === 'T2_cancel_resume') {
      if (!this.loadSupported) return { landed: 'rejected', reason: 'ACP loadSession unavailable' };
      if (this.running) await this.abort();
      await this.openNative(this.id);
      const completion = this.prompt(text, inputId);
      void completion.catch(() => undefined);
      return { landed: 'prompted', completion };
    }
    if (this.running) await this.abort();
    const completion = this.prompt(text, inputId);
    void completion.catch(() => undefined);
    return { landed: 'prompted', completion };
  }

  private abortTimeoutMs(): number {
    const configured = this.profile.abortTimeoutMs ?? Number(this.options.env.CALL_CLI_ABORT_TIMEOUT_MS);
    return Number.isFinite(configured) && configured > 0 && configured <= 60_000 ? configured : 8000;
  }

  async abort(): Promise<void> {
    const active = this.current;
    if (!active) return;
    this.abortedTurn = active;
    this.wire.notify('session/cancel', { sessionId: this.id });
    const timer = new AbortController();
    let ends: boolean;
    try {
      ends = await Promise.race([
        active.then(() => true, () => true),
        delay(this.abortTimeoutMs(), false, { signal: timer.signal }).catch(() => false),
      ]);
    } finally {
      timer.abort();
    }
    if (!ends) throw new CliError('ACP cancellation was not observed');
  }

  async dispose(): Promise<void> {
    this.closing = true;
    this.transcriptCleanup?.();
    try {
      if (this.running && this.abortedTurn !== this.current) {
        await this.abort().catch(() => undefined);
      }
      if (this.id && this.closeSupported && !this.running) {
        await this.wire.rpc('session/close', { sessionId: this.id }, 2000).catch(() => undefined);
      }
    } finally {
      await this.wire.close();
    }
  }
}

export function acpRuntime(profile: AcpProfile): ManagedRuntime {
  const installation = (env: NodeJS.ProcessEnv) => executable(profile.binary, env);
  const open = async (options: OpenOptions) => {
    const check = await installation(options.env);
    if (check.kind !== 'installed') throw new CliError(profile.binary + ' is unavailable: ' + check.kind);
    if (options.mode === 'rpc') {
      if (!profile.fallback) throw new CliError(profile.id + ' does not support RPC mode');
      return profile.fallback(options);
    }
    const session = new AcpSession(profile, options, profile.args(check.version, options));
    try {
      await session.initialize();
      return session;
    } catch (error) {
      await session.dispose();
      throw error;
    }
  };
  return {
    id: profile.id, tier: profile.tier, installation, open,
    async listModels(options) {
      const session = await open(options);
      try {
        return session.models;
      } finally {
        await session.dispose();
      }
    },
  };
}
