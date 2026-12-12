import { spawn } from 'node:child_process';
import { writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';

const mode = process.argv[2];
const stateFile = process.argv[3];
const lines = createInterface({ input: process.stdin });
const id = 'fault-test-session';

// Hard safety timer so no fixture process can ever linger if a test crashes.
setTimeout(() => process.exit(0), 30_000).unref();

function send(message) {
  process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
}

function update(payload) {
  send({ method: 'session/update', params: { sessionId: id, update: payload } });
}

function recordState(data) {
  if (stateFile) writeFileSync(stateFile, JSON.stringify(data));
}

let grandchildPid = null;
let promptId = null;

function spawnGrandchild(ignoreSigterm, detached = false) {
  const script = [
    ignoreSigterm ? "process.on('SIGTERM', () => {});" : '',
    'setInterval(() => {}, 1000);',
    'setTimeout(() => process.exit(0), 30000);',
  ].join(' ');
  const child = spawn(process.execPath, ['-e', script], {
    detached,
    stdio: 'ignore',
  });
  if (detached) child.unref();
  grandchildPid = child.pid ?? null;
  recordState({ rootPid: process.pid, grandchildPid });
}

if (mode === 'ignore-cancel') {
  recordState({ rootPid: process.pid });
}

lines.on('close', () => {
  if (mode === 'detached-grandchild') process.exit(0);
});

lines.on('line', line => {
  let request;
  try {
    request = JSON.parse(line);
  } catch {
    return;
  }
  const reply = result => send({ id: request.id, result });

  switch (request.method) {
    case 'initialize':
      reply({
        protocolVersion: 1,
        agentCapabilities: {
          loadSession: mode !== 't2-no-load',
          sessionCapabilities: { close: {} },
        },
      });
      break;
    case 'session/new':
      if (mode === 'detached-grandchild') {
        spawnGrandchild(true, true);
      }
      reply({ sessionId: id });
      break;
    case 'session/prompt':
      promptId = request.id;
      if (mode === 'grandchild') {
        spawnGrandchild(true);
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'grandchild spawned' } });
        reply({ stopReason: 'end_turn' });
      } else if (mode === 'detached-grandchild') {
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'detached grandchild spawned' } });
        reply({ stopReason: 'end_turn' });
      } else if (mode === 'ignore-cancel') {
        spawnGrandchild(false);
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'hung turn started' } });
        // Intentionally never reply to session/prompt and ignore session/cancel.
      } else if (mode === 't2-no-load') {
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'initial-part-1 ' } });
        setTimeout(() => {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'initial-part-2' } });
          if (promptId != null) send({ id: promptId, result: { stopReason: 'end_turn' } });
          promptId = null;
        }, 250);
      } else if (mode === 'question-no-newline') {
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Working...\nCALLCLI_QUESTION:' } });
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: ' continue?' } });
        reply({ stopReason: 'end_turn' });
      } else {
        reply({ stopReason: 'end_turn' });
      }
      break;
    case 'session/cancel':
      if (mode === 'ignore-cancel') {
        // Deliberately ignore cancellation to simulate a hung CLI.
        return;
      }
      if (promptId != null) {
        send({ id: promptId, result: { stopReason: 'cancelled' } });
        promptId = null;
      }
      break;
    case 'session/close':
      reply({});
      break;
  }
});
