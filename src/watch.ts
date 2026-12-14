import { watch, type FSWatcher } from 'node:fs';
import { basename, dirname } from 'node:path';
import { CliError } from './guard.js';
import { Pulse, terminal, type PulseFrame, type Signal } from './pulse.js';
import type { Store } from './store.js';

const supported = new Set(['milestone', 'question', 'churn', 'done']);

export function parseSignals(text = 'milestone,question,churn,done'): ReadonlySet<string> {
  const signals = new Set(text.split(/[,|]/));
  if ([...signals].some(value => !supported.has(value))) throw new CliError('Invalid watch signal');
  return signals;
}

export interface DatabaseSubscription {
  close(): void;
  onError(listener: (error: Error) => void): void;
}

export function waitForDatabase(store: Store, onChange: () => void): DatabaseSubscription | undefined {
  if (store.path === ':memory:') return undefined;
  const file = basename(store.path);
  const watchers = new Set<FSWatcher>();
  const listeners: Array<(error: Error) => void> = [];
  let attachedWal = false;
  const keep = (watcher: FSWatcher, wal = false) => {
    watchers.add(watcher);
    watcher.on('error', error => {
      watchers.delete(watcher);
      watcher.close();
      if (wal) attachedWal = false;
      if (!watchers.size) for (const listener of listeners) listener(error);
    });
  };
  const attachWal = () => {
    if (attachedWal) return;
    try {
      const watcher = watch(store.path + '-wal', event => {
        if (event === 'rename') {
          attachedWal = false;
          watcher.close();
          watchers.delete(watcher);
        }
        onChange();
      });
      attachedWal = true;
      keep(watcher, true);
    } catch (error) {
      if (!(error instanceof Error && 'code' in error && error.code === 'ENOENT')) throw error;
    }
  };
  keep(watch(dirname(store.path), (_event, name) => {
    if (!name || name === file + '-wal') attachWal();
    if (!name || name === file || name === file + '-wal' || name === file + '-shm') onChange();
  }));
  try {
    attachWal();
  } catch (error) {
    for (const watcher of watchers) watcher.close();
    throw error;
  }
  return {
    close() {
      for (const watcher of watchers) watcher.close();
      watchers.clear();
    },
    onError(listener) { listeners.push(listener); },
  };
}

export function watchTask(store: Store, id: string, signals: ReadonlySet<string>,
  timeoutMs: number): Promise<PulseFrame> {
  if (!Number.isFinite(timeoutMs) || timeoutMs < 0 || timeoutMs > 3_600_000) throw new CliError('Invalid watch timeout');
  const initial = store.task(id);
  const pulse = new Pulse(initial.created_at);
  const deadline = Date.now() + timeoutMs;
  let cursor = 0;
  let baseline = 0;
  let first = true;

  return new Promise((resolve, reject) => {
    let watcher: DatabaseSubscription | undefined;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let closed = false;

    const cleanup = () => {
      closed = true;
      watcher?.close();
      clearTimeout(timer);
    };
    const check = () => {
      if (closed) return;
      clearTimeout(timer);
      try {
        for (const row of store.events(id, cursor)) {
          pulse.apply(row.event, row.seq);
          cursor = row.seq;
        }
        const task = store.task(id);
        const now = Date.now();
        const isTerminal = terminal(task);
        const shape = isTerminal ? undefined : pulse.shape(now);
        let signal: Signal | undefined;
        if (isTerminal && signals.has('done')) signal = 'done';
        else if (!isTerminal && signals.has('question') && shape === 'waiting_input') signal = 'question';
        else if (!isTerminal && signals.has('churn') && shape === 'tool_churn') signal = 'churn';
        else if (!isTerminal && signals.has('milestone') && pulse.milestone > baseline &&
          (!first || shape === 'progressing')) signal = 'milestone';
        else if (now >= deadline) signal = 'timeout';
        if (signal) {
          cleanup();
          resolve(pulse.frame(task, signal, now, { released: store.isReleased(task.id) }));
          return;
        }
        first = false;
        baseline = pulse.milestone;
        const nextWake = isTerminal ? deadline : Math.min(deadline, pulse.nextTransition(now));
        timer = setTimeout(check, Math.max(1, nextWake - now));
      } catch (error) {
        cleanup();
        reject(error);
      }
    };
    try {
      watcher = waitForDatabase(store, check);
      watcher?.onError(error => {
        cleanup();
        reject(error);
      });
      check();
    } catch (error) {
      cleanup();
      reject(error);
    }
  });
}
