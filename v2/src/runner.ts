import { setTimeout as delay } from 'node:timers/promises';
import { randomUUID } from 'node:crypto';
import { cooldownScope, SecretStore } from './guard.js';
import { Redactor } from './redaction.js';
import { Registry } from './registry.js';
import { WorkspaceMonitor } from './workspace-monitor.js';
import { Store } from './store.js';
import { waitForDatabase } from './watch.js';
import { Pulse } from './pulse.js';
import type { ManagedSession } from './runtimes/types.js';
import type { Command, RuntimeEvent, Task } from './types.js';

type Status = 'completed' | 'failed' | 'abandoned';

export interface RunTaskOptions {
  registry?: Pick<Registry, 'get'>;
  questionWaitMs?: number;
  deadlineMs?: number;
}

function cooldownPeriod(): number {
  const value = Number(process.env.CALL_CLI_COOLDOWN_SECONDS ?? 180);
  return Number.isFinite(value) && value >= 0 && value <= 3600 ? value * 1000 : 180000;
}

function questionWaitPeriod(env: NodeJS.ProcessEnv, override?: number): number {
  const value = override ?? (env.CALL_CLI_QUESTION_WAIT_MS !== undefined ? Number(env.CALL_CLI_QUESTION_WAIT_MS) : 180_000);
  return Number.isFinite(value) && value >= 0 && value <= 3_600_000 ? value : 180_000;
}

export async function runTask(
  store: Store,
  reserved: Task,
  env: NodeJS.ProcessEnv,
  background: boolean,
  resume?: string,
  options: RunTaskOptions = {},
) {
  let task = reserved;
  const pulse = new Pulse(task.created_at);
  const registry = options.registry ?? new Registry();
  const questionWaitMs = questionWaitPeriod(env, options.questionWaitMs);
  let session: ManagedSession | undefined;
  let status: Status = 'completed';
  let failure: string | null = null;
  let output = '';
  let closing = false;
  let stopping = false;
  let shutdownConfirmed = true;
  let questionWaitExpired = false;
  let generation = 0;
  let initialSettled = false;
  let initialPromptDone = false;
  let hasInitialPromptError = false;
  let initialPromptError: unknown;
  let commandRunning = false;
  let questionWaitUntil = 0;
  let workspace: WorkspaceMonitor | undefined;
  let poll: ReturnType<typeof setInterval> | undefined;
  let deadline: ReturnType<typeof setTimeout> | undefined;
  let questionPoll: ReturnType<typeof setTimeout> | undefined;
  let changes: ReturnType<typeof waitForDatabase>;
  let commandWork: Promise<void> | undefined;
  let redactor = new Redactor([]);
  const redact = (value: string) => redactor.clean(value);
  const done = Promise.withResolvers<void>();
  const attempt = randomUUID();
  const key = cooldownScope(task.member, task.model);
  const pending = new Map<string, Command>();

  const observe = (raw: RuntimeEvent) => {
    if (stopping) return;
    const event = { ...raw, text: raw.text === undefined ? undefined :
      raw.kind === 'text_delta' ? redactor.push(raw.text) : redact(raw.text),
      tool: raw.tool === undefined ? undefined : redact(raw.tool),
      target: raw.target === undefined ? undefined : redact(raw.target) };
    const command = event.input_id ? pending.get(event.input_id) : undefined;
    if (command?.question_id && event.kind === 'user_message') event.id = command.question_id;
    const seq = store.event(task, event);
    if (seq === null) return;
    pulse.apply(event, seq);
    if (event.kind === 'text_delta' && event.text && output.length < 512 * 1024) output += event.text;
    if (event.kind === 'user_message' && command &&
        store.settle(task, command.id, 'observed_delivered', null, seq)) pending.delete(command.id);
  };

  const formatError = (error: unknown) =>
    redact(error instanceof Error ? error.message : String(error)).slice(0, 900);

  const appendError = (error: unknown) => {
    const message = formatError(error);
    if (!message) return;
    failure = failure ? (failure + '; ' + message).slice(0, 900) : message;
  };

  const fail = (error: unknown) => {
    if (status === 'abandoned') {
      appendError(error);
      done.resolve();
      return;
    }
    status = 'failed';
    appendError(error);
    done.resolve();
  };

  const maybeDone = () => {
    clearTimeout(questionPoll);
    if (!initialSettled || commandRunning || closing) return;
    const pendingQuestions = pulse.questionIds();
    if (background && pendingQuestions.length) {
      const remaining = questionWaitUntil - Date.now();
      if (remaining > 0) {
        questionPoll = setTimeout(maybeDone, remaining);
        return;
      }
      questionWaitExpired = true;
      fail(new Error('question_wait_expired: unanswered pending question(s): ' + pendingQuestions.join(', ')));
      return;
    }
    done.resolve();
  };

  const handle = async (command: Command) => {
    const active = session;
    if (!active || !store.dispatch(task, command.id)) return;
    pending.set(command.id, command);
    try {
      if (command.kind === 'answer' && (!command.question_id || !pulse.questionIds().includes(command.question_id))) {
        store.settle(task, command.id, 'rejected', 'Question is no longer pending');
        return;
      }
      if (command.kind === 'steer' && active.tier !== 'T1_live_steer') {
        store.settle(task, command.id, 'rejected', 'T2 runtime has no hot steer. Use intervene.');
        return;
      }
      if (initialSettled && command.kind !== 'steer') {
        task = store.nextTurn(task, 'continuation');
        await active.prompt(command.body, command.id);
        questionWaitUntil = Date.now() + questionWaitMs;
        return;
      }
      const t2 = active.tier === 'T2_cancel_resume' && command.kind !== 'steer';
      const previousGeneration = generation;
      if (t2) {
        generation++;
        task = store.nextTurn(task, 'cancel_and_resume');
      }
      const result = await active.deliver(command.body, command.id, command.kind === 'steer' ? 'now' : 'interrupt');
      if (result.landed === 'rejected') {
        store.settle(task, command.id, 'rejected', redact(result.reason ?? 'Native refusal'));
        pending.delete(command.id);
        if (t2) {
          generation = previousGeneration;
          if (initialPromptDone) {
            if (hasInitialPromptError && !closing) fail(initialPromptError);
            else if (!hasInitialPromptError) {
              initialSettled = true;
              questionWaitUntil = Date.now() + questionWaitMs;
            }
          }
        }
      } else if (t2) {
        initialSettled = true;
        questionWaitUntil = Date.now() + questionWaitMs;
      }
    } catch (error) {
      store.settle(task, command.id, 'unsent', redact(error instanceof Error ? error.message : String(error)));
      pending.delete(command.id);
      if (generation) fail(error);
    }
  };

  const check = () => {
    if (closing) return;
    try {
      const now = store.task(task.id);
      if (now.close_requested) {
        status = 'abandoned';
        done.resolve();
        return;
      }
      if (!session || commandRunning) return;
      const next = store.commands(task.id, 'accepted')[0];
      if (!next) return;
      commandRunning = true;
      commandWork = handle(next).catch(fail).finally(() => {
        commandRunning = false;
        check();
        maybeDone();
      });
    } catch (error) {
      fail(error);
    }
  };

  const onSignal = () => {
    status = 'abandoned';
    done.resolve();
  };
  process.on('SIGTERM', onSignal);
  process.on('SIGINT', onSignal);

  try {
    deadline = setTimeout(() => fail(new Error('Task exceeded its execution deadline')),
      options.deadlineMs ?? (background ? 900_000 : 290_000));
    const member = registry.get(task.member);
    const secrets = new SecretStore().inject({ ...env, CALL_CLI_ACCESS: task.access }, member.refs);
    const values = Object.keys(member.refs).flatMap(name => secrets[name] ? [secrets[name]] : []).sort((a, b) => b.length - a.length);
    redactor = new Redactor(values);
    let lastWorkspaceError = 0;
    workspace = new WorkspaceMonitor(task.cwd, observe, { onError() {
      const ts = Date.now();
      if (ts - lastWorkspaceError >= 30000) {
        lastWorkspaceError = ts;
        observe({ kind: 'workspace_observation_error', ts });
      }
    } });
    workspace.start();
    changes = waitForDatabase(store, check);
    changes?.onError(() => changes?.close());
    poll = setInterval(check, 700);
    check();
    shutdownConfirmed = false;
    const opening = member.runtime.open({
      cwd: task.cwd, env: secrets, model: task.model ?? undefined, effort: task.effort ?? undefined,
      mode: task.mode ?? undefined, resume, observe,
    });
    void opening.catch(() => { shutdownConfirmed = true; });
    void opening.then(active => { if (closing) return active.dispose(); }, () => undefined).catch(() => undefined);
    session = await Promise.race([opening, done.promise.then(() => undefined)]);
    if (session && status === 'completed') {
      store.setSession(task, session.id, task.tier === 'T3_oneshot' ? task.tier : session.tier);
      observe({ kind: 'runtime_ready', ts: Date.now() });
      const turnGeneration = generation;
      void session.prompt(task.prompt, attempt).then(() => {
        initialPromptDone = true;
        if (turnGeneration === generation) {
          initialSettled = true;
          questionWaitUntil = Date.now() + questionWaitMs;
          check();
          maybeDone();
        }
      }, error => {
        initialPromptDone = true;
        hasInitialPromptError = true;
        initialPromptError = error;
        if (turnGeneration === generation && !closing) fail(error);
      });
      check();
      await done.promise;
    }
  } catch (error) {
    fail(error);
  } finally {
    closing = true;
    clearInterval(poll);
    clearTimeout(deadline);
    clearTimeout(questionPoll);
    changes?.close();
    process.off('SIGTERM', onSignal);
    process.off('SIGINT', onSignal);
    const recordCleanupError = (error: unknown) => {
      if ((status as Status) === 'abandoned') appendError(error);
      else fail(error);
    };
    try {
      try {
        if (session && (status as Status) !== 'completed') await session.abort();
      } catch (error) {
        recordCleanupError(error);
      }
      if (commandWork) {
        const commandWait = new AbortController();
        try {
          await Promise.race([
            commandWork,
            delay(2500, undefined, { signal: commandWait.signal }).catch(() => undefined),
          ]);
        } catch (error) {
          recordCleanupError(error);
        } finally {
          commandWait.abort();
        }
      }
    } finally {
      if (session) {
        try {
          await session.dispose();
          shutdownConfirmed = true;
        } catch (error) {
          recordCleanupError(error);
        }
      }
    }
    if (!session) await delay(0);
    try {
      workspace?.close();
    } finally {
      stopping = true;
    }
    const tail = redactor.end();
    if (tail) {
      const ts = Date.now();
      store.event(task, { kind: 'text_delta', ts, text: tail });
      output += tail;
    }
    if ((status as Status) === 'failed' && !(questionWaitExpired && shutdownConfirmed)) {
      store.recordFailure(key, cooldownPeriod());
    }
    if (status === 'completed') store.clearFailure(key, task.created_at);
    store.finish(task, status, output, failure, shutdownConfirmed);
  }
  return store.task(task.id);
}
