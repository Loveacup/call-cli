import { isAbsolute, join, relative } from 'node:path';
import type { Command, EventRow, Task } from './types.js';
import type { Store } from './store.js';
import { Pulse } from './pulse.js';
import { ALIASES } from './registry.js';
import { readonlyEnforcement } from './runtimes/types.js';
import { canonicalPath, snapshotDiff, takeSnapshot, type Snapshot } from './snapshot.js';

function commandEffect(command: Command, rows: EventRow[], task: Task): string {
  const seq = command.observed_seq;
  if (seq === null) return command.status;
  const pulse = new Pulse(task.created_at);
  for (const { event, seq: rowSeq } of rows) {
    if (rowSeq >= seq) break;
    pulse.apply(event, rowSeq);
  }
  const start = pulse.shape(command.dispatched_at ?? command.accepted_at);
  const hadQuestion = command.question_id !== null && pulse.questionIds().includes(command.question_id);
  const initialMilestone = pulse.milestone;
  for (const { event, seq: rowSeq } of rows) {
    if (rowSeq < seq) continue;
    if (event.kind === 'user_message' && rowSeq > seq && event.input_id?.startsWith('cmd_')) break;
    pulse.apply(event, rowSeq);
    if (hadQuestion && !pulse.questionIds().includes(command.question_id!)) return 'question_answered';
    if (pulse.milestone > initialMilestone && start !== 'progressing') return 'shifted_to_progress';
  }
  return 'delivery_observed';
}

export function receipt(command: Command) {
  return {
    command_id: command.id, task_id: command.task_id, kind: command.kind, status: command.status,
    evidence: command.observed_seq === null ? null : { kind: 'user_message', seq: command.observed_seq },
    error: command.error,
  };
}

export function coordinationLedger(store: Store, task: Task) {
  const commands = store.commands(task.id);
  const rows = store.events(task.id);
  return {
    commands_total: commands.length,
    delivered: commands.filter(item => item.status === 'observed_delivered').length,
    unsent: commands.filter(item => item.status === 'unsent').length,
    rejected: commands.filter(item => item.status === 'rejected').length,
    effects: commands.map(command => commandEffect(command, rows, task)),
    receipts: commands.map(receipt),
  };
}

function normalizeObservedTarget(target: string, taskCwd: string, gitRootDir: string | null | undefined): string {
  if (!gitRootDir) return target;
  const canonicalRoot = canonicalPath(gitRootDir);
  const canonicalCwd = canonicalPath(taskCwd);
  const normalized = relative(canonicalRoot, join(canonicalCwd, target)).replaceAll('\\', '/');
  if (!normalized || isAbsolute(normalized) || normalized === '..' || normalized.startsWith('../')) {
    return target;
  }
  return normalized;
}

export function closeReport(store: Store, task: Task, runtimeId?: string) {
  const before = JSON.parse(task.before) as Snapshot;
  const after = takeSnapshot(task.cwd);
  const guard = snapshotDiff(before, after, task.access === 'read', task.cwd);
  const gitRootDir = before.git_root ?? after.git_root;
  const observed = store.events(task.id).flatMap(row => row.event.kind === 'cwd_write' && row.event.target
    ? [normalizeObservedTarget(row.event.target, task.cwd, gitRootDir)] : []);
  if (task.access === 'read') {
    guard.readonly_violation_files = [...new Set([...guard.readonly_violation_files, ...observed])].sort();
  }
  guard.modified_files = [...new Set([...guard.modified_files, ...observed])].sort();
  const enforcement = readonlyEnforcement(runtimeId ?? ALIASES.get(task.member) ?? task.member);
  return {
    task_id: task.id,
    agy_mode: task.agy_mode,
    status: task.status,
    readonly_enforcement: enforcement,
    guard: { ...guard, shutdown_confirmed: Boolean(task.shutdown_confirmed), readonly_enforcement: enforcement },
    ledger: coordinationLedger(store, task),
    error: task.error,
    response: task.response,
    after_hint: guard.readonly_violation_files.length
      ? 'Inspect the workspace changes recorded for this read-only task.'
      : 'Verify returned findings against the repository and rerun the relevant checks before integration.',
  };
}
