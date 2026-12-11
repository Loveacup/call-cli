import { createInterface } from 'node:readline';

const mode = process.argv[2];
const lines = createInterface({ input: process.stdin });
const id = 'native-test-session';
let pending;
let loaded = false;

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
        update({ sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: '⏩ Steer queued for the active turn: ' + text.slice(7) } });
        user(text.slice(7));
        reply({ stopReason: 'end_turn' });
        complete();
      } else {
        pending = request.id;
        user(text);
        if (loaded) complete();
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
