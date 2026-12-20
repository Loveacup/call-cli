<div align="center">

<img src="./assets/banner.svg" alt="Call CLI: peer-to-peer cross-CLI consultation and supervised execution microkernel without leaving your conversation" width="1200" />

# Call CLI

**Consult peer AI coding CLIs synchronously or supervise long-running work across runtimes, without leaving your active conversation.**

[![CI](https://github.com/Loveacup/call-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/Loveacup/call-cli/actions/workflows/ci.yml)
[![Node >=24](https://img.shields.io/badge/Node-%3E%3D24-339933.svg)](./package.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-0EA5E9.svg)](./LICENSE)

English · [简体中文](./README.zh-CN.md)

[Why Call CLI](#why-call-cli) · [Walkthrough](#walkthrough) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Setup & reference](#reference)

</div>

---

<a id="why-call-cli"></a>
## Why Call CLI

`call-cli` (`v2.1.2`) is an MIT-licensed cross-CLI coordination microkernel built on TypeScript, Node.js `>=24` (`node:sqlite` in WAL mode), native ACP/RPC adapters (`omp`, `hermes`, `kiro`), and `@botiverse/oar`. When you work inside one terminal coding agent and want an independent second opinion, a Git diff review from a different model family, or bounded implementation work handed to a peer CLI, `call-cli` spawns an isolated session, tracks live signals and workspace writes in local SQLite, and returns an audited close report.

### Scope and boundaries

- **Zero background daemon by default**: Local commands store state in `~/.config/call-cli/state.sqlite3` (overridable via `CALL_CLI_DB`) and exit cleanly. A network listener runs only when you explicitly start the optional `call-cli serve` HTTP hub.
- **Fresh task sessions only**: Every `cast` or `start` opens a new task-scoped session; it never attaches to or hijacks interactive terminals or TUI sessions you opened manually.
- **Honest read-only enforcement tiers**: Every runtime reports its exact `readonly_enforcement` contract in `guide`, `doctor`, `show`, and `close`: `enforced` for Codex (`OAR_CODEX_SANDBOX=read-only`), `permission_gated` for OMP, Hermes, and Kiro, and `advisory_post_audit` for Antigravity, Pi, and other OAR runtimes (verified post-run via Git and file snapshots on `close`). The SQLite single-writer lock (`writers`) coordinates concurrent `call-cli` tasks on the same directory rather than acting as an OS filesystem sandbox.
- **Orca orchestration boundary**: Inside an Orca dispatch or bot session (`ORCA_DISPATCH_ID`, `ORCA_AGENT_SESSION_ID`, or `ORCA_BOT_TOOLS_TOKEN`), `call-cli` fails closed (`exit 5`) on write delegation (`start work`) so write tasks stay on Orca native orchestration, while keeping read-only cross-CLI consultations available.

---

<a id="walkthrough"></a>
## Concrete walkthrough: supervising a cross-CLI task

*Illustrative walkthrough (not a recorded live log). Command flags, JSON fields, and state transitions match the `v2.1.2` implementation.*

Suppose you are editing `/path/to/repo` inside **OMP** (or **Codex**) and delegate a bounded parser fix to a peer CLI while keeping full oversight:

1. **Launch supervised work (`start`)**: `call-cli` verifies the Git working tree is clean (unless `--allow-dirty`), records a before-snapshot, acquires the single-writer lock for `/path/to/repo`, launches a detached background runner, and returns a unique `task_id`.
2. **Wait for structured signals (`watch`)**: Rather than polling raw logs, `watch` blocks until a milestone, question, tool-churn alert, completion, or timeout occurs, printing one compact JSON frame (`<=499` bytes). When the worker emits a `CALLCLI_QUESTION`, `watch` wakes immediately with `question_preview` right in the frame.
3. **Inspect context and answer (`show` + `answer`)**: `show` lets you read the live response and full `pending_questions` without closing the task. Passing a unique `--command-id` to `answer` makes retries idempotent, and the receipt settles to `observed_delivered` once the matching native `user_message` enters the event ledger.
4. **Close and audit (`close`)**: Once `watch --until done` reports completion, `close` releases the writer lock and returns a terminal report combining the `ledger` (delivery receipts and effects) with a `guard` diff against the before-snapshot.

```sh
# 1. Start a supervised write task and capture the returned task_id
call-cli start work /path/to/repo "Fix empty-token parsing and add unit tests" \
  --to codex --me omp --json
# -> {"task_id":"cc_a1b2c3d4e5f60718","status":"queued","member":"codex","tier":"T1_live_steer","next_hint":"call-cli watch cc_a1b2c3d4e5f60718"}

# 2. Block until the next meaningful signal (compact <=499-byte frame)
call-cli watch cc_a1b2c3d4e5f60718 --until milestone,question,churn,done --timeout 180 --json
# -> {"task_id":"cc_a1b2c3d4e5f60718","member":"codex","tier":"T1_live_steer","signal":"question","shape":"waiting_input","elapsed_s":28,"context_pct":14.2,"tools":{"read":4,"search":2,"edit":0,"exec":0,"failed":0},"cwd_writes_recent":0,"last_stage":"Runtime asked a question","pending_questions":["q_14"],"question_preview":"q_14: Should empty tokens raise ParseError or return null?","suggested_action":"answer","next_hint":"call-cli answer cc_a1b2c3d4e5f60718"}

# 3. Inspect full live output without closing, then deliver an idempotent answer
call-cli show cc_a1b2c3d4e5f60718 --json
call-cli answer cc_a1b2c3d4e5f60718 "Raise ParseError with byte offset and add a regression test." \
  --question-id q_14 --command-id cmd_q14_1 --json

# 4. Wait for completion and close with ledger + Git snapshot audit
call-cli watch cc_a1b2c3d4e5f60718 --until done --timeout 300 --json
call-cli close cc_a1b2c3d4e5f60718 --json
```

---

<a id="quick-start"></a>
## Quick start

**Prerequisites:** Node.js `>=24` (uses built-in `node:sqlite`) and at least one supported peer CLI (`codex`, `omp`, `antigravity`/`agy`, `hermes`, `kiro-cli`, or bundled `pi`/`bottega`). Python `3.12+` is needed only for the Hermes plugin integration, and `sops` only for encrypted secret injection or non-loopback `serve`/`remote` authentication.

### Stage 1: Build and verify locally (read-only)

Clone into a fresh directory, build, and run read-only discovery commands without invoking any model or modifying target workspaces:

```sh
git clone https://github.com/Loveacup/call-cli.git
cd call-cli
npm ci
npm run build

# List ready installed/bundled members, readonly_enforcement tiers, scenes, and commands
node dist/src/cli.js guide --json

# Check all 18 runtime installations and SOPS readiness (add --live for auth/usage probes)
node dist/src/cli.js doctor --json

# Discover models for a ready member (default limit 50; narrow with --query)
node dist/src/cli.js models omp --query claude --limit 5 --json

# List unclosed local tasks (reads ~/.config/call-cli/state.sqlite3 unless CALL_CLI_DB is set)
node dist/src/cli.js list --json

# Inspect exact flags for any subcommand
node dist/src/cli.js start --help --json
```

Optional: run `npm link` (or place a wrapper on `PATH`) to invoke `call-cli` from any workspace.

### Stage 2: Run your first consultation or supervised task

The commands below spawn real peer CLI sessions and consume model usage on the chosen member:

```sh
# Synchronous read-only consultation via cast (ask or review with automatic Git diff)
call-cli cast ask /path/to/repo "Should this parser reject trailing commas?" --to codex --json
call-cli cast review /path/to/repo "Review uncommitted changes for regressions." --to codex --diff HEAD --json

# Supervised background execution via start (store the returned task_id; do not reuse IDs across tasks)
call-cli start work /path/to/repo "Add boundary tests for watch timeout handling" --to codex --json
call-cli watch <task_id> --until milestone,question,churn,done --timeout 180 --json
call-cli show <task_id> --json
call-cli close <task_id> --json
```

When continuing a finished `work` task with `--resume <parent_task_id>`, always run `call-cli close <parent_task_id>` first so the parent's writer lock and workspace audit settle before launching the next round. To stop an active task early, run `call-cli close <task_id> --abandon --json`.

---

<a id="how-it-works"></a>
## How it works

<p align="center">
  <img src="./assets/architecture.svg" alt="Call CLI v2.1 control-flow architecture: peer initiators (Antigravity, Codex, OMP, Pi, Kiro, and Hermes async thin shell) enter the zero-daemon Node 24+ SQLite WAL microkernel with turn/release fences and fail-closed exit 5 guard, branching into sync read-only cast consultations or supervised background start-watch-control-close loops dispatching to parallel isolated executors via @botiverse/oar, native ACP/RPC adapters (OMP, Hermes, Kiro), or an optional SOPS-authenticated HTTP serve hub" width="1100" />
</p>

*Conceptual architecture diagram: peer initiators branch into synchronous read-only `cast` consultations or supervised background `start` execution inside the zero-daemon SQLite microkernel; executors run in parallel isolated sessions, and the non-loopback HTTP `serve` hub (dashed) is strictly opt-in.*

### Two-mode calling model (`cast` vs `start`)

| Mode | Entry point | Scenes | Lifecycle & safeguards |
| :--- | :--- | :--- | :--- |
| **Sync read-only consultation** | `call-cli cast` | `ask` (`1` round), `check` (`2` rounds), `review` (`2` rounds, auto-diff) | Synchronous read-only run (default `300s`, `--timeout` up to `3600s`). Diffs exceeding `128 KiB` gracefully degrade to `git diff --stat` plus an omitted-file notice instead of crashing. Automatically snapshots and audits workspace cleanliness on return. |
| **Supervised background execution** | `call-cli start` | `plan` (read, `2` rounds), `work` (write, `10` rounds) | Background runner with an activity-refreshed idle watchdog (`CALL_CLI_IDLE_TIMEOUT_MS`, default 15 minutes of zero observed events, avoiding premature timeouts on active long runs) plus optional hard `--timeout` (up to `86400s`). Multi-round `--resume <task_id>` requires `close` on write parents first. Supervised via `watch`, `pulse`, `list`, `show`, `events`, T1 hot `steer`, T2 cancel-and-continue `intervene`, `answer --question-id`, and audited `close`. |

### Lightweight Antigravity (`agy`) native swarm

For `antigravity` (alias `agy`), `cast` and `start` accept `--agy-mode single|swarm` alongside any full model ID, or compact shorthands (`oc`, `oa`, `on`, `4c`/`g4c`, `4a`/`g4a`, `4h`/`g4h`, `4n`/`g4n` for `single`; append a trailing `s` such as `ons`, `ocs`, or `g4hs` for `swarm`). Swarm mode prefixes the composed prompt with `/swarm\n` without duplicating a leading `/swarm` token, persists `agy_mode` across `start`, `cast`, `list`, `show`, and `close`, and requires matching `agy_mode` on `--resume`.

### Hermes async thin shell, optional HTTP hub & Windows launchers

- **Hermes native async wrapper (`integrations/hermes/`)**: Registers the `call_cli` tool directly inside Hermes (`integrations/hermes/__init__.py`). By default (`async_watch: true`), `start` automatically dispatches `terminal(background=True, notify=True)` running `call-cli-v2 watch <task_id> --until question,churn,done --timeout 3600 --json`, eliminating blocking heartbeat loops. Tested rollback tooling lives in [`integrations/hermes/ROLLBACK.md`](./integrations/hermes/ROLLBACK.md).
- **Cross-machine `serve` HTTP hub (`src/serve.ts`, `src/remote.ts`)**: `call-cli serve` binds `127.0.0.1:18992` by default. Binding any non-loopback address (Tailscale or LAN) fails closed unless a SOPS-encrypted bearer token (`>=24` non-whitespace characters) resolves from `CALL_CLI_SERVE_TOKEN_REF` or default flat key `CALL_CLI_SERVE_TOKEN` (falling back to `call_cli.serve_token`). Clients dispatch via `call-cli start ... --remote <alias>` (configured in `~/.config/call-cli/remotes.json`), and subsequent `watch`/`pulse`/`show`/`events`/`steer`/`intervene`/`answer`/`close` commands route automatically by `task_id`.
- **Windows launchers (`integrations/windows/`)**: [`call-cli-v2.cmd`](./integrations/windows/call-cli-v2.cmd), [`serve-start.ps1`](./integrations/windows/serve-start.ps1), and the system tray launcher (`serve-tray.ps1`, `serve-tray.vbs`, [`deploy-serve-tray.ps1`](./integrations/windows/deploy-serve-tray.ps1)) provide native Windows entry points with automatic age key discovery for SOPS and a windowless tray icon for the scheduled serve hub (see [`integrations/windows/README.md`](./integrations/windows/README.md)). *Verification scope:* `.github/workflows/ci.yml` defines a 3-OS test matrix (`ubuntu-latest`, `macos-latest`, `windows-latest`), the Windows launchers are covered by unit tests (`tests/agy.test.ts` and `tests/test_hermes_plugin.py`), and local + cross-machine `serve`/`remote` workflows have been live-verified on both macOS and Windows.

### Legacy v1 archive

The previous Python / ACPX v1 implementation is archived cleanly on branch `v1-legacy` and tag `v1.3-final`.

---

<a id="reference"></a>
## Setup guides & reference

AI agent onboarding instructions, full CLI flags, the 18-runtime capability matrix, and local configuration details live inside the collapsed sections below.

<details>
<summary>AI agent setup &amp; integration prompt</summary>

Paste this prompt into an AI coding agent inside your local `call-cli` checkout (or a workspace where you want to enable `call-cli`):

```text
Read README.md, skill/SKILL.md, skill/references/protocol.md, and skill/references/extend.md in call-cli, then help me prepare call-cli v2.1 in this environment.

1. Run strictly read-only discovery first: verify Node.js >=24, inspect whether `dist/src/cli.js` is built, check existing files under `~/.config/call-cli/` (without modifying them), and run `node dist/src/cli.js guide --json` and `node dist/src/cli.js doctor --json` (after building only if approved).
2. Summarize which peer CLIs are installed/bundled, their control tiers (T1/T2) and `readonly_enforcement` levels, and whether `sops` is available.
3. Preserve all existing settings in `agents.json`, `remotes.json`, and `scenes/`. Never ask me for or print plaintext API keys or bearer tokens; configure only SOPS key references (`CALL_CLI_SOPS_FILE`, `secret_refs`, `CALL_CLI_SERVE_TOKEN_REF` or `CALL_CLI_SERVE_TOKEN`).
4. Before running `npm link`, installing the Hermes plugin (`integrations/hermes/`), writing config files, or starting `call-cli serve`, present the exact paths and commands and wait for my explicit approval.
5. Verify with `npm test` and an isolated temporary `CALL_CLI_DB` smoke run (`guide`, `doctor`, `list`), clearly distinguishing local checks from live cross-CLI model invocations.
```

Skill & protocol docs: [`skill/SKILL.md`](./skill/SKILL.md) · [`skill/references/protocol.md`](./skill/references/protocol.md) · [`skill/references/extend.md`](./skill/references/extend.md).

</details>

<details>
<summary>Command reference &amp; Antigravity (agy) model shorthands</summary>

**15 CLI Subcommands (`src/cli.ts`)**

| Command | Usage | Purpose |
| :--- | :--- | :--- |
| `guide` | `call-cli guide [--me <member>] [--all] [--json]` | List ready installed/bundled members (`--all` for all 18), `readonly_enforcement`, scenes, tiers, and commands. |
| `doctor` | `call-cli doctor [--live] [--json]` | Probe runtime installations and SOPS readiness (`--live` adds login/usage probes for ready runtimes). |
| `models` | `call-cli models <member> [--mode <mode>] [--query <substr>] [--limit <n>] [--all] [--json]` | Discover models for a member (default limit `50`, returns `total`, `truncated`, `models`, `next_hint`). |
| `cast` | `call-cli cast <scene> <cwd> <task\|@file> [--to <m>] [--me <m>] [--model <id>] [--effort <lvl>] [--diff <ref>] [--resume <id>] [--mode <rpc\|acp>] [--agy-mode <single\|swarm>] [--timeout <sec>] [--force] [--allow-nested] [--json]` | Run a synchronous read-only consultation (default `300s`, max `3600s`). |
| `start` | `call-cli start <scene> <cwd> <task\|@file> [--to <m>] [--me <m>] [--model <id>] [--effort <lvl>] [--resume <id>] [--remote <alias>] [--mode <rpc\|acp>] [--agy-mode <single\|swarm>] [--timeout <sec>] [--allow-dirty] [--force] [--allow-nested] [--json]` | Reserve and launch a supervised background task (idle watchdog + optional hard `--timeout` up to `86400s`). |
| `watch` | `call-cli watch <task_id> [--until <signals>] [--timeout <sec>] [--json]` | Wait for the next `milestone`, `question`, `churn`, `done`, or `timeout` frame (`<=499` bytes, `question_preview`). |
| `pulse` | `call-cli pulse [<task_id>] [--json]` | Return the current pulse frame for one task or all active tasks. |
| `list` | `call-cli list [--all] [--limit <n>] [--remote <alias>] [--json]` | List unclosed tasks (or all tasks with `--all`, limit `1..200`, newest first). |
| `show` | `call-cli show <task_id> [--json]` | Read-only full inspection of metadata, `pending_questions`, `pulse`, `ledger`, and live/final `response` (capped at 512 KiB) without closing. |
| `events` | `call-cli events <task_id> [--after <seq>] [--limit <n>] [--json]` | Page persisted runtime events (`limit` `1..500`, returns `next_after`, `has_more`). |
| `steer` | `call-cli steer <task_id> <text> [--command-id <id>] [--json]` | Send live hot steering into an active `T1_live_steer` turn. |
| `intervene` | `call-cli intervene <task_id> <text> [--command-id <id>] [--json]` | Interrupt and redirect a running turn, or continue after turn end (`T1` and `T2`). |
| `answer` | `call-cli answer <task_id> <text> --question-id <qid> [--command-id <id>] [--json]` | Answer a pending `CALLCLI_QUESTION` or runtime permission prompt. |
| `close` | `call-cli close <task_id> [--abandon] [--json]` | Audit workspace changes against the before-snapshot, release the writer lock, and return the close report. |
| `serve` | `call-cli serve [--bind <host:port>] [--json]` | Start the optional HTTP remote task hub (default `127.0.0.1:18992`; non-loopback requires SOPS bearer token). |

**Exit codes:** `0` success; `1` runtime/task failure or read-only workspace violation; `2` usage/validation error or `rejected`/`unsent` control receipt; `5` authorization guard (`CALL_CLI_DEPTH` recursion limit or write delegation inside an Orca context).

**Built-in Scenes (`skill/scenes/`)**

| Scene | Access | Mode | Max Rounds | Auto Diff | Purpose |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `ask` | `read` | `cast` | 1 | No | Quick independent second opinion |
| `check` | `read` | `cast` | 2 | No | Check a proposal against code and tests |
| `review` | `read` | `cast` | 2 | Yes | Review working Git changes for actionable regressions |
| `plan` | `read` | `supervised` | 2 | No | Develop an independent implementation plan |
| `work` | `write` | `supervised` | 10 | No | Implement a bounded change under supervision |

**Antigravity (`antigravity` / `agy`) Model Shorthands (`src/agy.ts`)**

| Single shorthand | Swarm shorthand (`+s`) | Resolved model ID |
| :--- | :--- | :--- |
| `oc` | `ocs` | `gemini-pro-orchestrator` |
| `oa`, `4a`, `g4a` | `oas`, `4as`, `g4as` | `gemini-pro-orchestrator-argon` |
| `on` | `ons` | `gemini-pro-orchestrator-neon` |
| `4c`, `g4c` | `4cs`, `g4cs` | `gemini-4-carbon` |
| `4h`, `g4h` | `4hs`, `g4hs` | `gemini-4-hydrogen` |
| `4n`, `g4n` | `4ns`, `g4ns` | `gemini-4-neon` |

Passing a full model ID leaves it untouched and pairs with `--agy-mode single|swarm`. Conflicting shorthand mode and `--agy-mode` fail closed (`exit 2`).

</details>

<details>
<summary>Runtime capabilities &amp; read-only enforcement matrix (18 built-in runtimes)</summary>

**Control Tiers**
- `T1_live_steer`: Supports live mid-turn `steer` as well as `intervene` and `answer`.
- `T2_cancel_resume`: Interrupts and continues via `intervene` and `answer` (rejects `steer`).
- `T3_oneshot`: Optional config-level restriction (`tier: "T3_oneshot"` in `agents.json`) limiting a member to fresh read-only `cast` consultations.

**Read-Only Enforcement Levels (`src/runtimes/types.ts`)**
- `enforced`: Native read-only sandbox passed to the runtime (`OAR_CODEX_SANDBOX=read-only` for Codex).
- `permission_gated`: Runtime launched without auto-approve write permissions in read mode (plus post-run snapshot audit on `close`).
- `advisory_post_audit`: Prompt-level read-only constraint verified after execution via Git/file snapshot diff and `cwd_write` telemetry on `close` (`exit 1` on violations).

| Member | Alias | Transport | Control Tier | `readonly_enforcement` | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `codex` | — | `@botiverse/oar` | `T1_live_steer` | `enforced` | Sets `OAR_CODEX_SANDBOX=read-only` on read scenes |
| `omp` | — | Native ACP (RPC fallback) | `T1_live_steer` | `permission_gated` | Hot `_session/steering`; `--auto-approve` only on write scenes |
| `hermes` | — | Native ACP | `T1_live_steer` | `permission_gated` | Hot `/steer` control; async Hermes thin-shell plugin included |
| `kiro` | `kiro-cli` | Native ACP | `T2_cancel_resume` | `permission_gated` | Engine `v2`/`v3` auto-selection for Kiro v3+ |
| `antigravity` | `agy` | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Supports `--agy-mode single\|swarm` and model shorthands |
| `claude` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Standard OAR runtime |
| `dsh` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Standard OAR runtime |
| `kimi` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Standard OAR runtime |
| `opencode` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Standard OAR runtime |
| `pi` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | Bundled via OAR |
| `bottega` | — | `@botiverse/oar` | `T2_cancel_resume` | `advisory_post_audit` | Bundled via OAR |
| `codebuddy`, `devin`, `factory`, `grok`, `muse`, `qoder`, `qwen` | — | `@botiverse/oar` | `T2_cancel_resume` | `advisory_post_audit` | Available automatically when installed locally (`guide --all --json`) |

</details>

<details>
<summary>Local configuration, SOPS secrets, custom scenes &amp; repository layout</summary>

**Local State & Config Directory (`CALL_CLI_CONFIG_DIR`, default `~/.config/call-cli/`)**
- `state.sqlite3` (overridable via `CALL_CLI_DB`): SQLite WAL database holding `jobs`, `writers`, `job_events`, `control_commands`, `turn_fences`, `release_fences`, `remote_routes`, and `failed_scopes`.
- `agents.json`: Add or override members (`runtime`, `model`, `effort`, `tier: "T3_oneshot"`, `lm_studio_url`, `secret_refs`).
- `remotes.json`: Named remote HTTP hubs (`url`, optional `token_ref`).
- `scenes/*.md`: Custom Markdown scenes with front matter keys `access`, `mode`, `max_rounds`, `diff`, `description`.

**Example `agents.json` & `remotes.json` (SOPS references only, zero plaintext secrets)**

```json
{
  "agents": {
    "codex": {
      "runtime": "codex",
      "secret_refs": {
        "OPENAI_API_KEY": "openai.api_key"
      }
    }
  }
}
```

```json
{
  "workstation": {
    "url": "http://100.64.0.10:18992",
    "token_ref": "CALL_CLI_SERVE_TOKEN"
  }
}
```

**Key Environment Variables**
- `CALL_CLI_DB` / `CALL_CLI_CONFIG_DIR`: Isolate state DB and configuration directory.
- `CALL_CLI_SOPS_FILE`: Path to your SOPS-encrypted JSON secret file (e.g., `/path/to/secrets.sops.json`).
- `CALL_CLI_SERVE_TOKEN_REF` / `CALL_CLI_REMOTE_TOKEN_REF`: Explicit SOPS key path for hub bearer auth (non-loopback default: flat `CALL_CLI_SERVE_TOKEN`, fallback `call_cli.serve_token`).
- `CALL_CLI_IDLE_TIMEOUT_MS` (default `900000`), `CALL_CLI_MAX_RUNTIME_MS`, `CALL_CLI_QUESTION_WAIT_MS` (default `180000`), `CALL_CLI_COOLDOWN_SECONDS` (default `180`).

**Optional HTTP Hub Routes (`call-cli serve`)**
- `GET /v1/health`, `GET /v1/doctor[?live=true]`
- `GET /v1/tasks[?all=true|false&limit=N]`, `POST /v1/tasks`
- `GET /v1/tasks/:id`, `GET /v1/tasks/:id/watch`, `GET /v1/tasks/:id/pulse`, `GET /v1/tasks/:id/events`
- `POST /v1/tasks/:id/control`, `POST /v1/tasks/:id/close`

**Development Verification Suite**

```sh
npm run build
npm run lint
npm test
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

> Note: `npm test` compiles tests to `dist-test/` and runs only in a source checkout containing `tests/`; installed runtime copies ship runtime-only files and should be verified with `call-cli doctor --json`.

**Repository Layout**

```text
call-cli/
├── .github/workflows/ci.yml        # 3-OS (Ubuntu/macOS/Windows) Node 24 + Python 3.12 CI + gitleaks
├── agents.json                     # Default bundled member aliases and runtimes
├── assets/
│   ├── architecture.svg            # Control-flow & isolation architecture diagram
│   └── banner.svg                  # Hero banner (1200x340)
├── integrations/
│   ├── hermes/                     # Async Hermes thin-shell plugin, shim, and rollback helpers
│   └── windows/                    # Windows .cmd shim and serve-start.ps1 launcher
├── skill/
│   ├── SKILL.md                    # Compact agent skill contract
│   ├── references/                 # protocol.md & extend.md
│   └── scenes/                     # Built-in ask, check, plan, review, work scenes
├── src/
│   ├── cli.ts                      # 15 subcommands & remote routing
│   ├── agy.ts                      # Antigravity single/swarm mode & model shorthands
│   ├── guard.ts                    # Depth/Orca exit 5 guard, Windows spawn quoting, SOPS store
│   ├── runner.ts                   # Activity idle watchdog, turn/command loop, redaction
│   ├── pulse.ts                    # <=499B frames, CALLCLI_QUESTION & churn detection
│   ├── snapshot.ts                 # Git/non-Git snapshots & 128 KiB graceful diff degradation
│   ├── serve.ts & remote.ts        # Optional SOPS-authenticated HTTP hub & client
│   ├── store.ts, fences.ts, ledger.ts, watch.ts, workspace-monitor.ts, registry.ts
│   └── runtimes/                   # @botiverse/oar adapter + native OMP, Hermes, Kiro ACP/RPC
└── tests/                          # Node test suites + Hermes Python plugin tests
```

</details>

---

<a id="license"></a>
## Contributing, Security & License

- Contributions: see [`CONTRIBUTING.md`](./CONTRIBUTING.md)
- Vulnerability reporting & trust boundaries: see [`SECURITY.md`](./SECURITY.md)
- License: released under the [MIT License](./LICENSE)
