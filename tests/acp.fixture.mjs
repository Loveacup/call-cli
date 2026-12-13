import { createInterface } from 'node:readline';

const mode = process.argv[2];
const lines = createInterface({ input: process.stdin });
const id = 'native-test-session';
let pending;
let loaded = false;
let permissionResults = [];

// Hard safety timer so no fixture process can ever linger if a test crashes.
setTimeout(() => process.exit(0), 60_000).unref();

function send(message) {
  process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
}
function update(update) {
  send({ method: 'session/update', params: { sessionId: id, update } });
}
function user(text) {
  const offset = Math.floor(text.length / 2);
  for (const part of [text.slice(0, offset), text.slice(offset)]) {
    update({ sessionUpdate: 'user_message_chunk', messageId: text, content: { type: 'text', text: part } });
  }
}
function complete(stopReason = 'end_turn') {
  if (pending != null) send({ id: pending, result: { stopReason } });
  pending = undefined;
}

lines.on('line', line => {
  const request = JSON.parse(line);
  if (request.id != null && !request.method) {
    permissionResults.push(request.result);
    if (permissionResults.length === 10 && pending != null) {
      update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: JSON.stringify(permissionResults) } });
      complete();
    }
    return;
  }
  const reply = result => send({ id: request.id, result });
  switch (request.method) {
    case 'initialize':
      reply({ protocolVersion: 1, agentCapabilities: { loadSession: true, sessionCapabilities: { close: {} } },
        _meta: mode === 'omp' ? { steering: { supported: true } } : undefined });
      break;
    case 'session/new':
      reply({ sessionId: id });
      break;
    case 'session/cancel':
      complete('cancelled');
      break;
    case 'session/load':
      loaded = request.params.sessionId === id;
      reply({ sessionId: id });
      break;
    case 'session/prompt': {
      const text = request.params.prompt[0].text;
      if (mode === 'hermes' && text.startsWith('/steer ') && pending != null) {
        const body = text.slice(7);
        if (body.startsWith('redirect-only:')) {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Redirected the active turn with your correction.' } });
        } else {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: '⏩ Steer queued for the active turn: ' + body } });
          if (!body.startsWith('notice-only:')) user(body);
        }
        reply({ stopReason: 'end_turn' });
        complete();
      } else if (text === 'REQUEST_PERMISSIONS') {
        pending = request.id;
        permissionResults = [];
        const kinds = ['read', 'search', 'fetch', 'think', 'edit', 'delete', 'execute', 'move', 'other', undefined];
        kinds.forEach((kind, index) => {
          const options = kind === 'other'
            ? [{ optionId: 'allow', kind: 'allow_once' }]
            : [{ optionId: 'allow', kind: 'allow_once' }, { optionId: 'reject', kind: 'reject_once' }];
          send({
            id: 'perm_' + index,
            method: 'session/request_permission',
            params: { toolCall: { title: 'tool-' + (kind ?? 'missing'), ...(kind ? { kind } : {}) }, options },
          });
        });
      } else {
        pending = request.id;
        user(text);
        if (text.startsWith('ask-wait:')) {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'CALLCLI_QUESTION ' + text.slice(9) + '\n' } });
        } else if (text.startsWith('ask-done:')) {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'CALLCLI_QUESTION ' + text.slice(9) + '\n' } });
          complete();
        } else if (text.startsWith('finish:')) {
          update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text } });
          complete();
        } else if (loaded) {
          complete();
        }
      }
      break;
    }
    case '_session/steering':
      if (mode !== 'omp' || pending == null) reply({ outcome: 'promptRequired' });
      else {
        user(request.params.prompt[0].text);
        reply({ outcome: 'injected' });
        complete();
      }
      break;
    case 'session/close':
      reply({});
      break;
  }
});
