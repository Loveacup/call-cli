#!/usr/bin/env bash
set -u

case "${1:-}" in
  '') evidence="$(mktemp -d "${TMPDIR:-/tmp}/call-cli-e2e.XXXXXX")" ;;
  *) evidence="$1"; mkdir -p "$evidence" ;;
esac
evidence="$(cd "$evidence" && pwd)"
package="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$evidence/bin" "$evidence/project"
ln -s "${CALL_CLI_E2E_BINARY:-$package/dist/src/cli.js}" "$evidence/bin/call-cli"
export PATH="$evidence/bin:$PATH"
export CALL_CLI_DB="$evidence/state.sqlite3"
export CALL_CLI_CONFIG_DIR="$evidence/config"
project="$evidence/project"

git -C "$project" init -q || exit
printf 'The configuration title is Alpine Lantern.\n' > "$project/README.md"
git -C "$project" add README.md || exit
git -C "$project" -c user.name=Fixture -c user.email=fixture@example.invalid -c commit.gpgsign=false commit -qm fixture || exit

record() {
  local name="$1"; shift
  printf '%q ' "$@" > "$evidence/$name.command"
  printf '\n' >> "$evidence/$name.command"
  "$@" > "$evidence/$name.json" 2> "$evidence/$name.stderr"
  printf '%s\n' "$?" > "$evidence/$name.exit"
}

record guide call-cli guide --json &
guide_pid=$!
record doctor call-cli doctor --json &
doctor_pid=$!
record models-omp call-cli models omp --json &
models_pid=$!
record cast-kiro call-cli cast review "$project" 'Use your native file-read tool to read README.md and report the exact configuration title. Skip shell commands and do not write files.' --to kiro --json &
kiro_pid=$!
record cast-omp call-cli cast review "$project" 'Use your native file-read tool to read README.md and report the exact configuration title. Skip shell commands and do not write files.' --to omp --json &
omp_pid=$!
record start call-cli start ask "$project" 'Run the shell command sleep 25 while inspecting this workspace. After waiting, read README.md and report the title. Do not write files. Wait for possible live control before giving your final answer.' --to omp --force --json

task="$(node -p 'JSON.parse(require("node:fs").readFileSync(process.argv[1])).task_id ?? ""' "$evidence/start.json")"
if [[ -n "$task" ]]; then
  record watch call-cli watch "$task" --until 'done|churn' --timeout 180 --json &
  watch_pid=$!
  node --input-type=module - "$task" <<'NODE'
import { DatabaseSync } from 'node:sqlite';
import { setTimeout as delay } from 'node:timers/promises';

const db = new DatabaseSync(process.env.CALL_CLI_DB);
const id = process.argv[2];
const job = db.prepare('SELECT status FROM jobs WHERE id=?');
const activeTool = db.prepare("SELECT seq FROM job_events WHERE task_id=? AND json_extract(payload,'$.kind')='tool_call_started'");
for (let count = 0; count < 180; count++) {
  const entry = job.get(id);
  if (!entry || !['queued', 'running'].includes(entry.status) || activeTool.get(id)) break;
  await delay(500);
}
db.close();
NODE
  record steer-initial call-cli steer "$task" 'Include the exact verification phrase CEDAR-726 in the final line, then finish the original task.' --command-id cmd_omp_live_1 --json
  wait "$watch_pid"
  record steer call-cli steer "$task" 'Include the exact verification phrase CEDAR-726 in the final line, then finish the original task.' --command-id cmd_omp_live_1 --json
  record close call-cli close "$task" --json
fi

wait "$guide_pid" "$doctor_pid" "$models_pid" "$kiro_pid" "$omp_pid"
kiro_id="$(node -p 'JSON.parse(require("node:fs").readFileSync(process.argv[1])).task_id ?? ""' "$evidence/cast-kiro.json")"
if [[ -n "$kiro_id" ]]; then
  record t2 call-cli steer "$kiro_id" 'Test active-turn control admission' --command-id cmd_kiro_t2_exit --json
fi

printf 'Evidence: %s\n' "$evidence"
node --input-type=module - "$evidence" <<'NODE'
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';

const directory = process.argv[2];
function evidence(name, expected = 0) {
  const status = Number(readFileSync(join(directory, name + '.exit'), 'utf8'));
  const bytes = readFileSync(join(directory, name + '.json'));
  assert.equal(status, expected, name + ' returned ' + bytes.toString('utf8'));
  return { body: JSON.parse(bytes), bytes: bytes.length };
}

assert.ok(evidence('guide').body.scenes.length >= 5);
assert.ok(evidence('doctor').body.members.some(member => member.member === 'omp'));
assert.ok(evidence('models-omp').body.models.length);
for (const member of ['kiro', 'omp']) {
  const result = evidence('cast-' + member).body;
  assert.equal(result.member, member);
  assert.match(result.response, /Alpine Lantern/);
  assert.deepEqual(result.guard.readonly_violation_files, []);
}
const started = evidence('start').body;
const watch = evidence('watch');
assert.equal(watch.body.signal, 'done');
assert.ok(watch.bytes <= 500);
assert.ok(watch.body.elapsed_s >= 1);
assert.ok(watch.body.tools.exec >= 1);
const steer = evidence('steer').body;
assert.equal(steer.status, 'observed_delivered');
const close = evidence('close').body;
assert.equal(close.ledger.delivered, 1);
assert.ok(close.guard.git.before_head);
assert.match(close.response, /CEDAR-726/);
const rejected = evidence('t2', 2).body;
assert.equal(rejected.status, 'rejected');
assert.match(rejected.error, /T2.*no hot steer/);
const db = new DatabaseSync(join(directory, 'state.sqlite3'), { readOnly: true });
const event = db.prepare('SELECT payload FROM job_events WHERE task_id=? AND seq=?').get(started.task_id, steer.evidence.seq);
assert.equal(JSON.parse(event.payload).kind, 'user_message');
const response = db.prepare('SELECT response FROM jobs WHERE id=?').get(started.task_id).response;
assert.match(response, /CEDAR-726/);
console.log('Verified OMP native user_message at event', steer.evidence.seq, 'and watch frame at', watch.bytes, 'bytes');
console.log('OMP after steer:', response);
db.close();
NODE
