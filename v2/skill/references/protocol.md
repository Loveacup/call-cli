# Coordination protocol

`guide` returns installed/bundled members by default (`--all` lists all configured members), lookup aliases (`agy -> antigravity`, `kiro-cli -> kiro`), and `readonly_enforcement` (`enforced`, `permission_gated`, or `advisory_post_audit`). `models <member>` supports `--query <substr>`, `--limit <n>` (default `50`), and `--all`, returning `{ total, truncated, models, next_hint }`. Subcommand `--help` prints command-specific usage and options.

`start` reserves a task and launches its runner. Background tasks use an idle inactivity watchdog (`CALL_CLI_IDLE_TIMEOUT_MS`, default 15m of zero observed runtime events) refreshed on runtime activity, plus an optional hard `--timeout <seconds>`. `start --resume <task_id>` continues a compatible terminal task within the scene `max_rounds` limit (`work` allows `10`); write scenes require the parent task to be `close`d first before resuming.

`list [--all] [--limit <n>]` lists unclosed tasks (or all tasks with `--all`, limit `1..200`, newest first) including `holds_writer_lock` and `pending_questions_count`. `show <task_id>` inspects metadata, `holds_writer_lock`, `readonly_enforcement`, `pending_questions`, `pulse`, `ledger`, live or final `response`, `error`, and `native_id` without closing the task. `events <task_id> [--after <seq>] [--limit <n>]` reads incremental events (`limit` `1..500`, returning `next_after` and `has_more`). Remote hubs expose `GET /v1/tasks`, `GET /v1/tasks/:id`, and `GET /v1/tasks/:id/events`.

`watch` prints one compact JSON frame (`<=499` bytes) including the signal, work shape, runtime context when reported, completed tool counts, recent distinct workspace paths, `pending_questions`, and `question_preview`. An elapsed window returns `timeout`. Use `watch --until done` to wait for the runner's terminal status.

Send a unique `--command-id` for each new steer, intervention, or answer. Retry with the same ID and payload to read the same receipt. An accepted or dispatched command may be pending. The receipt moves to `observed_delivered` when a matching native `user_message` enters the ledger. Callers still verify the execution effect separately.

`close` records a Git and workspace audit and releases the writer reservation. Review the reported read-only violations before using a consultation. `close --abandon` requests runner shutdown. If a writer's process identity is lost, the first abandon fences the turn. Verify that native work stopped before repeating abandon to release.
