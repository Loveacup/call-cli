import type { EventRow, RuntimeEvent, Shape, Task } from './types.js';

type ToolKind = 'read' | 'search' | 'edit' | 'exec' | 'other';
export type Signal = 'milestone' | 'question' | 'churn' | 'done' | 'timeout' | 'pulse';

interface Tool {
  id?: string;
  category: ToolKind;
  target?: string;
}

export interface PulsePolicy {
  churnCount: number;
  churnMs: number;
  stalledMs: number;
  recentMs: number;
}

export interface PulseFrameOptions {
  released?: boolean;
}

const defaults: PulsePolicy = { churnCount: 8, churnMs: 90_000, stalledMs: 120_000, recentMs: 180_000 };
const QUESTION_PATTERN = /^\s*CALLCLI_QUESTION(?:\s+([\w-]{1,32}))?\s*:\s*(.{1,280})/;
const actions: Record<Shape, string> = {
  exploring: 'watch',
  progressing: 'watch',
  tool_churn: 'steer_narrow_scope',
  stalled: 'inspect_transport',
  waiting_input: 'answer',
  finished: 'close',
  closed: 'no_action',
};

function category(tool = ''): ToolKind {
  const name = tool.toLowerCase().replace(/[^a-z0-9]+/g, '_');
  if (/write|edit|patch|delete|replace|create/.test(name)) return 'edit';
  if (/search|grep|find|glob|scan/.test(name)) return 'search';
  if (/read|view|list|open/.test(name)) return 'read';
  if (/exec|bash|shell|terminal|command|test/.test(name)) return 'exec';
  return 'other';
}

function terminalProgress(tool: Tool): boolean {
  return tool.category === 'edit' ||
    (tool.category === 'exec' && /(?:^|\W)(test|pytest|vitest|jest|build|lint|tsc)(?:$|\W)/i.test(tool.target ?? ''));
}

export function terminal(task: Task): boolean {
  return task.status === 'completed' || task.status === 'failed' || task.status === 'abandoned';
}

export class Pulse {
  private readonly policy: PulsePolicy;
  private readonly stack: Tool[] = [];
  private readonly questions = new Map<string, string>();
  private readonly writes = new Map<string, number>();
  private readonly tools = { read: 0, search: 0, edit: 0, exec: 0, failed: 0 };
  private progressAt = -Infinity;
  private firstReadAt = 0;
  private consecutiveReads = 0;
  private repeatedTarget = '';
  private repeatCount = 0;
  private lastEventAt: number;
  private context: number | null = null;
  private disconnected = false;
  private tail = '';
  private stage = 'Starting';
  milestone = 0;

  constructor(readonly startedAt: number, options: Partial<PulsePolicy> = {}) {
    this.policy = { ...defaults, ...options };
    this.lastEventAt = startedAt;
  }

  apply(event: RuntimeEvent, seq: number): void {
    this.lastEventAt = Math.max(this.lastEventAt, event.ts);
    switch (event.kind) {
      case 'tool_call_started':
        this.stack.push({ id: event.id, category: category(event.tool), target: event.target });
        this.stage = event.tool || 'Tool started';
        break;
      case 'tool_call_finished': {
        const index = event.id ? this.stack.findLastIndex(tool => tool.id === event.id) : this.stack.length - 1;
        const matched = index >= 0 ? this.stack.splice(index, 1)[0] : undefined;
        this.finishTool(matched ?? { category: category(event.tool), target: event.target }, event);
        break;
      }
      case 'cwd_write':
        if (event.target) this.writes.set(event.target, event.ts);
        this.progress(event.ts, 'Workspace files changed');
        break;
      case 'workspace_observation_error':
        this.stage = 'Workspace observation unavailable';
        break;
      case 'reasoning':
        this.stage = 'Runtime is reasoning';
        break;
      case 'text_delta':
        this.foldText(event.text ?? '', seq);
        break;
      case 'turn_done':
        this.stage = event.text || 'Turn ended';
        this.flushTail(seq);
        this.stack.length = 0;
        break;
      case 'usage_update':
        if (typeof event.context_pct === 'number' && Number.isFinite(event.context_pct)) {
          this.context = Math.round(Math.max(0, Math.min(100, event.context_pct)) * 10) / 10;
        }
        break;
      case 'permission_requested':
        this.questions.set(event.id ?? 'permission_' + seq, event.text ?? 'Permission required');
        this.stage = 'Permission requested';
        break;
      case 'permission_resolved':
        if (event.id) this.questions.delete(event.id);
        break;
      case 'user_message':
        if (event.id) this.questions.delete(event.id);
        this.stage = 'User message observed';
        break;
      case 'transport_exit':
        this.disconnected = true;
        this.stage = 'Transport disconnected';
        break;
      case 'runtime_ready':
        this.disconnected = false;
        this.stage = 'Runtime connected';
        break;
    }
  }

  private finishTool(tool: Tool, event: RuntimeEvent): void {
    if (tool.category !== 'other') this.tools[tool.category]++;
    if (event.failed) this.tools.failed++;
    if (tool.category === 'read' || tool.category === 'search') {
      if (!this.consecutiveReads) this.firstReadAt = event.ts;
      this.consecutiveReads++;
      if (tool.target && tool.target === this.repeatedTarget) this.repeatCount++;
      else {
        this.repeatedTarget = tool.target ?? '';
        this.repeatCount = tool.target ? 1 : 0;
      }
    } else if (!event.failed && terminalProgress(tool)) {
      this.progress(event.ts, tool.category === 'edit' ? 'Edit tool completed' : 'Verification command completed');
    } else {
      this.resetReads();
    }
  }

  private resetReads(): void {
    this.consecutiveReads = 0;
    this.repeatCount = 0;
    this.repeatedTarget = '';
  }

  private progress(at: number, stage: string): void {
    this.stage = stage;
    this.progressAt = at;
    this.milestone++;
    this.resetReads();
  }

  private foldText(text: string, seq: number): void {
    const combined = this.tail + text;
    const lines = combined.split(/\r?\n/);
    this.tail = (lines.pop() ?? '').slice(-2400);
    if (this.tail) lines.push(this.tail);
    for (const line of lines) {
      const pending = QUESTION_PATTERN.exec(line);
      if (pending && (line !== this.tail || pending[1])) {
        this.questions.set(pending[1] || 'q_' + seq, pending[2]);
        this.stage = 'Runtime asked a question';
      }
    }
    if (text.trim() && !this.questions.size) this.stage = 'Runtime is responding';
  }

  private flushTail(seq: number): void {
    if (!this.tail) return;
    const pending = QUESTION_PATTERN.exec(this.tail);
    if (pending && !pending[1]) {
      this.questions.set('q_' + seq, pending[2]);
      this.stage = 'Runtime asked a question';
    }
    this.tail = '';
  }

  shape(now: number): Shape {
    if (this.questions.size) return 'waiting_input';
    if (this.disconnected || now - this.lastEventAt >= this.policy.stalledMs) return 'stalled';
    if (this.repeatCount >= this.policy.churnCount ||
        (this.consecutiveReads >= this.policy.churnCount && now - this.firstReadAt >= this.policy.churnMs)) {
      return 'tool_churn';
    }
    if (now - this.progressAt < this.policy.recentMs) return 'progressing';
    return 'exploring';
  }

  questionIds(): string[] {
    return [...this.questions.keys()];
  }

  pendingQuestions(): Array<{ id: string; text: string }> {
    return [...this.questions.entries()].map(([id, text]) => ({ id, text }));
  }

  nextTransition(now: number): number {
    const times = [
      this.lastEventAt + this.policy.stalledMs,
      this.progressAt + this.policy.recentMs,
      this.consecutiveReads >= this.policy.churnCount ? this.firstReadAt + this.policy.churnMs : Infinity,
    ];
    return Math.min(...times.filter(time => time > now), Infinity);
  }

  frame(task: Task, signal: Signal, now: number, options: PulseFrameOptions = {}) {
    const isTerminal = terminal(task);
    const isClosed = isTerminal && Boolean(options.released);
    const shape: Shape = isClosed ? 'closed' : isTerminal ? 'finished' : this.shape(now);
    const next = actions[shape];
    const refNow = isTerminal ? (task.finished_at ?? now) : now;
    const first = isTerminal ? undefined : this.pendingQuestions()[0];
    return {
      task_id: task.id,
      member: task.member,
      tier: task.tier,
      signal,
      shape,
      elapsed_s: Math.max(0, Math.floor((refNow - task.created_at) / 1000)),
      context_pct: this.context,
      tools: { ...this.tools },
      cwd_writes_recent: [...this.writes.values()].filter(at => refNow - at < this.policy.recentMs).length,
      last_stage: isTerminal ? task.status : this.stage,
      pending_questions: isTerminal ? [] : this.questionIds(),
      question_preview: first ? first.id + ': ' + first.text : null,
      suggested_action: next,
      next_hint: 'call-cli ' + ({
        close: 'close',
        no_action: 'show',
        answer: 'answer',
        steer_narrow_scope: 'steer',
        inspect_transport: 'doctor',
        watch: 'watch',
      }[next] ?? 'pulse') + (next === 'inspect_transport' ? ' --live' : ' ' + task.id),
    };
  }
}

export function foldPulse(task: Task, rows: EventRow[]): Pulse {
  const pulse = new Pulse(task.created_at);
  for (const row of rows) pulse.apply(row.event, row.seq);
  return pulse;
}

export type PulseFrame = ReturnType<Pulse['frame']>;

export function compactFrame(frame: PulseFrame): string {
  const output: PulseFrame = { ...frame, pending_questions: frame.pending_questions.slice(0, 2) };
  if (output.question_preview !== null && Buffer.byteLength(JSON.stringify(output)) > 499) {
    const chars = [...output.question_preview];
    let lo = 0;
    let hi = Math.max(0, chars.length - 1);
    let best = 0;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const candidate = mid > 0 ? chars.slice(0, mid).join('') + '...' : null;
      if (Buffer.byteLength(JSON.stringify({ ...output, question_preview: candidate })) <= 499) {
        best = mid;
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    output.question_preview = best > 0 ? chars.slice(0, best).join('') + '...' : null;
  }
  for (const field of ['last_stage', 'next_hint', 'member'] as const) {
    while (Buffer.byteLength(JSON.stringify(output)) > 499 && output[field].length) {
      output[field] = [...output[field]].slice(0, -1).join('');
    }
  }
  while (Buffer.byteLength(JSON.stringify(output)) > 499 && output.pending_questions.length) {
    output.pending_questions.pop();
  }
  const result = JSON.stringify(output);
  if (Buffer.byteLength(result) > 499) throw new Error('Pulse frame exceeds the protocol limit');
  return result;
}
