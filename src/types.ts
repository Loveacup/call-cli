export type Tier = 'T1_live_steer' | 'T2_cancel_resume' | 'T3_oneshot';
export type AgyMode = 'single' | 'swarm';
export type Status = 'queued' | 'running' | 'completed' | 'failed' | 'abandoned';
export type Access = 'read' | 'write';
export type ReadonlyEnforcement = 'enforced' | 'permission_gated' | 'advisory_post_audit';
export type CommandKind = 'steer' | 'intervene' | 'answer';
export type CommandStatus = 'accepted' | 'dispatched' | 'observed_delivered' | 'rejected' | 'unsent';
export type Shape = 'exploring' | 'progressing' | 'tool_churn' | 'stalled' | 'waiting_input' | 'finished' | 'closed';

export interface Task {
  id: string;
  scene: string;
  member: string;
  model: string | null;
  effort: string | null;
  mode: string | null;
  agy_mode: AgyMode | null;
  cwd: string;
  access: Access;
  tier: Tier;
  status: Status;
  prompt: string;
  before: string;
  parent: string | null;
  round: number;
  turn: number;
  pid: number;
  pid_start_time: string;
  created_at: number;
  finished_at: number | null;
  native_id: string | null;
  response: string | null;
  error: string | null;
  close_requested: number;
  shutdown_confirmed: number;
}

export interface Command {
  id: string;
  task_id: string;
  kind: CommandKind;
  body: string;
  question_id: string | null;
  status: CommandStatus;
  error: string | null;
  observed_seq: number | null;
  accepted_at: number;
  dispatched_at: number | null;
  settled_at: number | null;
}

export interface RuntimeEvent {
  kind: string;
  ts: number;
  id?: string;
  text?: string;
  tool?: string;
  target?: string;
  failed?: boolean;
  context_pct?: number;
  input_id?: string;
}

export interface EventRow {
  seq: number;
  event: RuntimeEvent;
}
