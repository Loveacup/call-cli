---
name: call-cli
description: Run independent cross-CLI consultations and supervised tasks.
---

Use Orca orchestration for Orca write assignments and worktree coordination. Use call-cli for cross-CLI consultation and tasks initiated outside Orca.

Run `call-cli guide --me <member> [--all] --json` to list ready members (installed/bundled by default; `--all` for all), `readonly_enforcement` modes (`enforced` | `permission_gated` | `advisory_post_audit`), tiers, and scenes. Use `doctor --live --json` for runtime health and `models <member> [--query <substr>] [--limit <n>] [--all] --json` (default limit 50) to discover models.

- `cast <scene> <cwd> <task|@file> --to <member> [--timeout <sec>] --json`: synchronous read-only consultation (default 300s).
- `start <scene> <cwd> <task|@file> --to <member> [--resume <task_id>] [--timeout <sec>] --json`: supervised background task (idle watchdog resets on activity; optional wall-clock `--timeout`). Close write parents before `--resume`.
- `watch <task_id> --until milestone,question,churn,done --timeout 180 --json`: next signal frame (`<=499` bytes, includes `question_preview`). Use `pulse` for status.
- `list [--all] [--limit <n>] --json` lists unclosed tasks (`--all` includes closed); `show <task_id> --json` inspects full state, `pending_questions`, and response without closing; `events <task_id> [--after <seq>] [--limit <n>] --json` pages events.
- `steer` (T1 active turn), `intervene` (cancel+continue or post-turn), `answer --question-id <id>`: reuse `--command-id` on retries; look for `observed_delivered`.
- `close <task_id> [--abandon] --json`: audits changes, releases writer lock, returns report.

Verify findings against the repository and run relevant checks before integrating results.
