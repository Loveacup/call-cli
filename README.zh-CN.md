<div align="center">

<img src="./assets/banner.svg" alt="Call CLI：留在当前对话内发起跨 CLI 会诊与有监管长任务执行的零守护进程微内核" width="1200" />

# Call CLI

**留在当前对话里，就能向其他 AI 编程 CLI 发起同步只读会诊，或全程监管跨运行时的异步长任务。**

[![CI](https://github.com/Loveacup/call-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/Loveacup/call-cli/actions/workflows/ci.yml)
[![Node >=24](https://img.shields.io/badge/Node-%3E%3D24-339933.svg)](./package.json)
[![License: MIT](https://img.shields.io/badge/License-MIT-0EA5E9.svg)](./LICENSE)

[English](./README.md) · 简体中文

[为什么用 Call CLI](#why-call-cli) · [场景走查](#walkthrough) · [快速上手](#quick-start) · [工作机制](#how-it-works) · [配置与参考](#reference)

</div>

---

<a id="why-call-cli"></a>
## 为什么用 Call CLI

`call-cli`（`v2.1.2`）是一个采用 MIT 许可证开源的跨 CLI 协作微内核，基于 TypeScript、Node.js `>=24`（内置 `node:sqlite` WAL 模式）、原生 ACP/RPC 适配器（`omp`、`hermes`、`kiro`）与 `@botiverse/oar` 构建。当你在某一个终端编程助手里改代码，想请异构模型给一份独立判断、让另一个 CLI 复审当前 Git diff，或把有界编码任务交给同伴运行时执行时，`call-cli` 会拉起隔离会话、在本地 SQLite 中持续追踪结构化信号与工作区写入，并在收尾时输出带证据账本的审计报告。

### 能力边界与适用范围

- **默认零常驻守护进程**：本地调用直接读写 `~/.config/call-cli/state.sqlite3`（可通过 `CALL_CLI_DB` 覆写），任务结束即退出；唯有显式运行可选的 `call-cli serve` 时才会启动 HTTP 监听。
- **只开任务级全新会话**：每次 `cast` 或 `start` 都会创建隔离的任务会话，绝不接管或劫持你手动打开的交互式终端与 TUI 窗口。
- **如实分级声明只读隔离（`readonly_enforcement`）**：在 `guide`、`doctor`、`show` 与 `close` 中逐运行时声明真实能力：`codex` 为 `enforced`（强制 `OAR_CODEX_SANDBOX=read-only`）；`omp`、`hermes`、`kiro` 为 `permission_gated`（只读模式下不授予自动写权限）；`antigravity`、`pi` 及其他 OAR 运行时为 `advisory_post_audit`（结束时通过 Git 与文件快照事后审计并标出违规写入）。SQLite 单写锁（`writers`）用于协调同一目录上的并发 `call-cli` 写任务，而非操作系统级文件系统沙箱。
- **Orca 编排防套娃边界**：在 Orca 编排上下文（`ORCA_DISPATCH_ID`、`ORCA_AGENT_SESSION_ID` 或 `ORCA_BOT_TOOLS_TOKEN`）内，`call-cli` 默认闭锁拦截写任务转包（`start work` 返回 `exit 5`），确保写任务走 Orca 原生编排，同时保留只读跨 CLI 异构会诊。

---

<a id="walkthrough"></a>
## 场景走查：在终端监管一次跨 CLI 写任务

*示意走查，非真实录屏日志。下文命令参数、JSON 字段与状态流转均与 `v2.1.2` 实际实现一致。*

假设你正在终端里用 **OMP**（或 **Codex**）修改 `/path/to/repo`，需要把一处解析器边界修复交给同伴 CLI 执行，同时自己掌握每一步判断：

1. **派发有监管写任务（`start`）**：`call-cli` 先检查 Git 工作树是否干净（除非传入 `--allow-dirty`），拍下执行前快照，锁定 `/path/to/repo` 的单写锁并拉起后台执行器，随即返回唯一 `task_id`。
2. **等待高信号脉冲帧（`watch`）**：不必翻看冗长原始日志或盲猜是否卡死。`watch` 阻塞直到出现里程碑、提问、原地打转（`churn`）、完成或超时，输出单条紧凑 JSON 帧（`<=499` 字节）。执行端遇到需求分岔发出 `CALLCLI_QUESTION` 时，`watch` 立刻返回 `"signal":"question"` 并在 `question_preview` 里直接带出问题正文。
3. **只读查看上下文并幂等作答（`show` + `answer`）**：运行 `show` 可在不关闭任务的前提下查看实时输出与完整 `pending_questions`；随后带唯一 `--command-id` 调用 `answer` 回传决定（重试同一 `--command-id` 只返回同一回执、不重复注入），当原生 `user_message` 写入事件日志后，回执状态晋升为 `observed_delivered`。
4. **收尾与快照对账（`close`）**：`watch --until done` 报完成后执行 `close`，释放单写锁并返回终态报告：内含 `ledger`（送达回执与生效记录）以及对照执行前快照计算出的 `guard` 文件与 Git 变更清单。

```sh
# 1. 启动受控写任务，记录返回的 task_id
call-cli start work /path/to/repo "修复解析器空 token 边界并补齐单元测试" \
  --to codex --me omp --json
# -> {"task_id":"cc_a1b2c3d4e5f60718","status":"queued","member":"codex","tier":"T1_live_steer","next_hint":"call-cli watch cc_a1b2c3d4e5f60718"}

# 2. 等待下一条关键信号（紧凑 <=499 字节帧）
call-cli watch cc_a1b2c3d4e5f60718 --until milestone,question,churn,done --timeout 180 --json
# -> {"task_id":"cc_a1b2c3d4e5f60718","member":"codex","tier":"T1_live_steer","signal":"question","shape":"waiting_input","elapsed_s":28,"context_pct":14.2,"tools":{"read":4,"search":2,"edit":0,"exec":0,"failed":0},"cwd_writes_recent":0,"last_stage":"Runtime asked a question","pending_questions":["q_14"],"question_preview":"q_14: Should empty tokens raise ParseError or return null?","suggested_action":"answer","next_hint":"call-cli answer cc_a1b2c3d4e5f60718"}

# 3. 不关闭任务直接查完整上下文，再回传带幂等 ID 的决策
call-cli show cc_a1b2c3d4e5f60718 --json
call-cli answer cc_a1b2c3d4e5f60718 "抛出带字节偏移的 ParseError，并补一条回归测试。" \
  --question-id q_14 --command-id cmd_q14_1 --json

# 4. 等待完成并收口，拿到送达账本与 Git 快照审计报告
call-cli watch cc_a1b2c3d4e5f60718 --until done --timeout 300 --json
call-cli close cc_a1b2c3d4e5f60718 --json
```

---

<a id="quick-start"></a>
## 快速上手

**前置条件**：Node.js `>=24`（内置 `node:sqlite`），以及至少一个已安装或内置的同伴 CLI（`codex`、`omp`、`antigravity`/`agy`、`hermes`、`kiro-cli`，或内置的 `pi`/`bottega`）。Python `3.12+` 仅在运行或测试 Hermes 薄壳插件时需要；`sops` 仅在加密密钥注入或非回环 `serve`/`remote` 鉴权时需要。

### 第一步：本地构建与只读自检

克隆到干净目录、编译并执行只读探测命令，不调用任何外部模型、不修改目标项目工作区：

```sh
git clone https://github.com/Loveacup/call-cli.git
cd call-cli
npm ci
npm run build

# 查看已安装/内置成员、只读隔离等级、内置场景与子命令
node dist/src/cli.js guide --json

# 检查全部 18 个运行时的安装状态与 SOPS 就绪度（加 --live 可做登录与额度探测）
node dist/src/cli.js doctor --json

# 查询某成员可用模型（默认最多返回 50 条，支持 --query 过滤）
node dist/src/cli.js models omp --query claude --limit 5 --json

# 列出未关闭任务（默认读取 ~/.config/call-cli/state.sqlite3，可用 CALL_CLI_DB 隔离）
node dist/src/cli.js list --json

# 查看任意子命令的精确参数清单
node dist/src/cli.js start --help --json
```

可选：执行 `npm link`（或将包装脚本放入 `PATH`）后，即可在任意仓库直接使用 `call-cli`。

### 第二步：发起首次真实跨 CLI 会诊或受控任务

以下命令会实际拉起目标 CLI 会话并消耗对应模型额度：

```sh
# 同步只读会诊 cast（快速问答 ask，或自动附带 Git diff 的变更复审 review）
call-cli cast ask /path/to/repo "这个解析器是否应当拒绝尾随逗号？" --to codex --json
call-cli cast review /path/to/repo "复查当前未提交变更是否存在回归隐患。" --to codex --diff HEAD --json

# 异步有监管后台任务 start（各自保存返回的 task_id，勿在不同任务间复用 ID）
call-cli start work /path/to/repo "为 watchTask 补齐超时边界测试" --to codex --json
call-cli watch <task_id> --until milestone,question,churn,done --timeout 180 --json
call-cli show <task_id> --json
call-cli close <task_id> --json
```

使用 `--resume <parent_task_id>` 续跑多轮 `work` 写任务前，必须先对上一轮父任务执行 `call-cli close <parent_task_id>` 释放单写锁并落盘审计；如需提前中止活跃任务，运行 `call-cli close <task_id> --abandon --json`。

---

<a id="how-it-works"></a>
## 工作机制

<p align="center">
  <img src="./assets/architecture.svg" alt="Call CLI v2.1 控制流架构图：左侧平权发起端（Antigravity、Codex、OMP、Pi、Kiro 与 Hermes 异步薄壳）进入中央零守护进程 Node 24+ SQLite WAL 微内核（含回合/释放围栏与 exit 5 闭锁守卫），分流至同步只读会诊 cast 或异步有监管后台执行 start-watch-control-close 闭环，并调度至右侧经 @botiverse/oar、原生 ACP/RPC 适配器（OMP、Hermes、Kiro）或可选 SOPS 鉴权 HTTP serve Hub 运行的并行隔离执行端" width="1100" />
</p>

*概念架构图：各平权发起端经本地零守护进程 SQLite 微内核按需分流至同步只读会诊（`cast`）或异步有监管后台执行（`start`）；右侧各执行端以独立隔离会话并行运行，跨机 `serve` HTTP Hub（虚线分支）为完全可选能力。*

### 双模式调用模型（`cast` 与 `start`）

| 模式 | 入口命令 | 内置场景 | 生命周期与安全保障 |
| :--- | :--- | :--- | :--- |
| **同步只读会诊** | `call-cli cast` | `ask`（1 轮）、`check`（2 轮）、`review`（2 轮，自动附带 diff） | 同步只读执行（默认 `300s`，`--timeout` 最长 `3600s`）。`review` 的 diff 超过 `128 KiB` 时优雅降级为 `git diff --stat` 与省略文件清单提示，不直接报错中断；返回时自动完成快照与只读违规审计。 |
| **异步有监管后台执行** | `call-cli start` | `plan`（只读，2 轮）、`work`（可写，10 轮） | 后台执行器采用由活动事件持续刷新的空闲看门狗（`CALL_CLI_IDLE_TIMEOUT_MS`，默认连续 15 分钟零事件才判定超时，避免对活跃长任务刚性误杀），并支持可选硬上限 `--timeout`（最长 `86400s`）。支持 `--resume <task_id>` 多轮续跑（写任务要求先 `close` 父轮）；全程支持 `watch`/`pulse`/`list`/`show`/`events`、T1 热 `steer`、T2 取消续轮 `intervene`、`answer --question-id` 与 `close` 快照审计。 |

### 轻量 Antigravity（`agy`）原生 Swarm

面向 `antigravity`（别名 `agy`）时，`cast` 与 `start` 支持搭配完整模型 ID 使用 `--agy-mode single|swarm`，也可直接使用内置简称（单智能体：`oc`、`oa`、`on`、`4c`/`g4c`、`4a`/`g4a`、`4h`/`g4h`、`4n`/`g4n`；在简称后加 `s` 如 `ons`、`ocs`、`g4hs` 即自动启用 `swarm`）。Swarm 模式会在组合后的提示词前自动加 `/swarm\n`（若任务正文已含 `/swarm` 则去重不叠加），在 `start`/`cast`/`list`/`show`/`close` 中持久化并透出 `agy_mode`，且 `--resume` 强制要求与父轮 `agy_mode` 一致。

### Hermes 异步薄壳、可选 HTTP Hub 与 Windows 启动脚本

- **Hermes 原生异步薄壳（`integrations/hermes/`）**：在 Hermes 内注册 `call_cli` 工具（`integrations/hermes/__init__.py`）。`start` 默认（`async_watch: true`）自动派发 `terminal(background=True, notify=True)` 运行 `call-cli-v2 watch <task_id> --until question,churn,done --timeout 3600 --json`，只在遇到提问、原地打转或任务完成时唤醒主会话，彻底消除心跳阻塞。配套回滚方案见 [`integrations/hermes/ROLLBACK.md`](./integrations/hermes/ROLLBACK.md)（英文）。
- **跨机 `serve` HTTP Hub（`src/serve.ts`、`src/remote.ts`）**：`call-cli serve` 默认仅监听回环地址 `127.0.0.1:18992`；绑定任意非回环地址（Tailscale 或局域网）时默认 Fail-Closed，必须经 SOPS 解出至少 24 位非空白字符的 Bearer Token（读取 `CALL_CLI_SERVE_TOKEN_REF`，默认优先平铺键 `CALL_CLI_SERVE_TOKEN`，缺省再回退 `call_cli.serve_token`）。发起端通过 `call-cli start ... --remote <alias>`（配置在 `~/.config/call-cli/remotes.json`）派工，后续按 `task_id` 自动路由 `watch`/`pulse`/`show`/`events`/`steer`/`intervene`/`answer`/`close`。
- **Windows 原生启动脚本（`integrations/windows/`）**：提供 [`call-cli-v2.cmd`](./integrations/windows/call-cli-v2.cmd)、[`serve-start.ps1`](./integrations/windows/serve-start.ps1)，以及系统托盘方案（`serve-tray.ps1`、`serve-tray.vbs`、[`deploy-serve-tray.ps1`](./integrations/windows/deploy-serve-tray.ps1)），支持自动发现 SOPS age 密钥路径，并可无窗口常驻托盘运行 serve hub（见 [`integrations/windows/README.md`](./integrations/windows/README.md)）。*验证范围说明*：`.github/workflows/ci.yml` 定义了三端测试矩阵（`ubuntu-latest`、`macos-latest`、`windows-latest`），Windows 启动脚本已覆盖单元测试（`tests/agy.test.ts` 与 `tests/test_hermes_plugin.py`），且本地与跨机 `serve`/`remote` 工作流已在 macOS 与 Windows 上完成真机验证。

### v1 历史版本归档

旧版 Python / ACPX v1 实现已完整归档在 `v1-legacy` 分支与 `v1.3-final` Tag，供历史追溯或回滚参考。

---

<a id="reference"></a>
## 配置指南与参考速查

面向 AI Agent 的接入提示词、15 个子命令与模型简称速查、18 个运行时能力与只读隔离矩阵，以及本地配置/SOPS 细节均收纳在下方默认折叠区。

<details>
<summary>面向 AI Agent 的安装与接入提示词</summary>

在本地 `call-cli` 仓库目录（或计划接入 `call-cli` 的工作区）中，可将以下提示词直接交给你的 AI 编程助手：

```text
请先阅读 call-cli 仓库中的 README.zh-CN.md（或 README.md）、skill/SKILL.md、skill/references/protocol.md 与 skill/references/extend.md，再帮我完成当前环境的 call-cli v2.1 准备与验证。

1. 先执行严格只读发现：核对 Node.js >=24、检查 `dist/src/cli.js` 是否已构建、只读检查 `~/.config/call-cli/` 下既有配置（不修改），并运行 `node dist/src/cli.js guide --json` 与 `node dist/src/cli.js doctor --json`（如需构建，先说明并征得同意）。
2. 简洁汇总本机已安装/内置的同伴 CLI、各自的控制层级（T1/T2）与 `readonly_enforcement` 级别，以及 `sops` 就绪状态。
3. 完整保留既有 `agents.json`、`remotes.json` 与自定义 `scenes/`，严禁索要或打印任何明文 API Key / Bearer Token；密钥一律只配置 SOPS 引用路径（`CALL_CLI_SOPS_FILE`、`secret_refs`、`CALL_CLI_SERVE_TOKEN_REF` 或 `CALL_CLI_SERVE_TOKEN`）。
4. 在执行 `npm link`、安装 Hermes 薄壳插件（`integrations/hermes/`）、写入配置文件或启动 `call-cli serve` 之前，先列出具体路径与命令并等待我明确批准。
5. 使用 `npm test` 与隔离的临时 `CALL_CLI_DB` 做冒烟验证（`guide`、`doctor`、`list`），汇报结果时明确区分本地自检与真实跨 CLI 模型调用。
```

技能与协议正本：[`skill/SKILL.md`](./skill/SKILL.md)（英文） · [`skill/references/protocol.md`](./skill/references/protocol.md)（英文） · [`skill/references/extend.md`](./skill/references/extend.md)（英文）。

</details>

<details>
<summary>完整命令速查与 Antigravity（agy）模型简称表</summary>

**15 个子命令总览（`src/cli.ts`）**

| 命令 | 用法 | 作用 |
| :--- | :--- | :--- |
| `guide` | `call-cli guide [--me <member>] [--all] [--json]` | 列出已安装/内置成员（`--all` 显示全部 18 个）、`readonly_enforcement`、内置场景、层级与命令清单。 |
| `doctor` | `call-cli doctor [--live] [--json]` | 检查运行时安装与 SOPS 就绪状态（加 `--live` 额外探测已就绪成员的登录与额度）。 |
| `models` | `call-cli models <member> [--mode <mode>] [--query <substr>] [--limit <n>] [--all] [--json]` | 发现成员支持的模型（默认上限 `50`，返回 `total`、`truncated`、`models`、`next_hint`）。 |
| `cast` | `call-cli cast <scene> <cwd> <task\|@file> [--to <m>] [--me <m>] [--model <id>] [--effort <lvl>] [--diff <ref>] [--resume <id>] [--mode <rpc\|acp>] [--agy-mode <single\|swarm>] [--timeout <sec>] [--force] [--allow-nested] [--json]` | 发起同步只读会诊（默认 `300s`，最长 `3600s`）。 |
| `start` | `call-cli start <scene> <cwd> <task\|@file> [--to <m>] [--me <m>] [--model <id>] [--effort <lvl>] [--resume <id>] [--remote <alias>] [--mode <rpc\|acp>] [--agy-mode <single\|swarm>] [--timeout <sec>] [--allow-dirty] [--force] [--allow-nested] [--json]` | 预约并拉起异步有监管后台任务（空闲看门狗 + 可选硬超时最长 `86400s`）。 |
| `watch` | `call-cli watch <task_id> [--until <signals>] [--timeout <sec>] [--json]` | 等待下一帧 `milestone`、`question`、`churn`、`done` 或 `timeout` 信号（`<=499` 字节，含 `question_preview`）。 |
| `pulse` | `call-cli pulse [<task_id>] [--json]` | 查看单个任务或全部活跃任务的当前状态脉冲帧。 |
| `list` | `call-cli list [--all] [--limit <n>] [--remote <alias>] [--json]` | 按最新优先列出未关闭任务（`--all` 含全部历史，上限 `1..200`）。 |
| `show` | `call-cli show <task_id> [--json]` | 不关闭任务只读查看元数据、`pending_questions`、`pulse`、`ledger` 与实时/终态 `response`（上限 512 KiB）。 |
| `events` | `call-cli events <task_id> [--after <seq>] [--limit <n>] [--json]` | 分页拉取持久化事件流（`limit` `1..500`，返回 `next_after` 与 `has_more`）。 |
| `steer` | `call-cli steer <task_id> <text> [--command-id <id>] [--json]` | 向运行中的 `T1_live_steer` 回合发送热纠偏指令。 |
| `intervene` | `call-cli intervene <task_id> <text> [--command-id <id>] [--json]` | 中断并重导向当前回合，或在回合结束后继续推进（支持 `T1` 与 `T2`）。 |
| `answer` | `call-cli answer <task_id> <text> --question-id <qid> [--command-id <id>] [--json]` | 回复挂起的 `CALLCLI_QUESTION` 或运行时权限请求。 |
| `close` | `call-cli close <task_id> [--abandon] [--json]` | 对照执行前快照审计工作区变更、释放单写锁并返回终态报告。 |
| `serve` | `call-cli serve [--bind <host:port>] [--json]` | 启动可选的 HTTP 远程任务 Hub（默认 `127.0.0.1:18992`，非回环强制 SOPS Bearer Token）。 |

**退出码**：`0` 成功；`1` 任务失败或只读任务出现工作区违规修改；`2` 参数校验错误或控制指令返回 `rejected`/`unsent`；`5` 权限守卫拦截（达到 `CALL_CLI_DEPTH` 递归深度或 Orca 上下文内禁止写任务转包）。

**内置场景（`skill/scenes/`）**

| 场景 | 读写权限 | 执行模式 | 最大轮数 | 自动附带 diff | 用途 |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `ask` | `read` | `cast` | 1 | 否 | 快速获取独立第二意见 |
| `check` | `read` | `cast` | 2 | 否 | 对照现有代码与测试核验方案 |
| `review` | `read` | `cast` | 2 | 是 | 复审当前 Git 变更中的可执行回归问题 |
| `plan` | `read` | `supervised` | 2 | 否 | 独立产出最小可行实现方案 |
| `work` | `write` | `supervised` | 10 | 否 | 在监管下完成有界代码改动与验证 |

**Antigravity（`antigravity` / `agy`）模型简称映射（`src/agy.ts`）**

| 单智能体简称 | Swarm 简称（加 `s`） | 解析后的模型 ID |
| :--- | :--- | :--- |
| `oc` | `ocs` | `gemini-pro-orchestrator` |
| `oa`、`4a`、`g4a` | `oas`、`4as`、`g4as` | `gemini-pro-orchestrator-argon` |
| `on` | `ons` | `gemini-pro-orchestrator-neon` |
| `4c`、`g4c` | `4cs`、`g4cs` | `gemini-4-carbon` |
| `4h`、`g4h` | `4hs`、`g4hs` | `gemini-4-hydrogen` |
| `4n`、`g4n` | `4ns`、`g4ns` | `gemini-4-neon` |

直接传入完整模型 ID 时原样透传，可搭配 `--agy-mode single|swarm`；简称隐含模式与显式 `--agy-mode` 冲突时闭锁报错（`exit 2`）。

</details>

<details>
<summary>运行时能力与只读隔离级别矩阵（18 个内置运行时）</summary>

**控制层级（Tier）**
- `T1_live_steer`：支持回合进行中的热纠偏 `steer`，以及 `intervene` 与 `answer`。
- `T2_cancel_resume`：通过取消并续轮执行 `intervene` 与 `answer`（拒绝 `steer`）。
- `T3_oneshot`：可在 `agents.json` 中手动声明 `tier: "T3_oneshot"`，将某成员限定为仅接受全新只读 `cast` 会诊。

**只读隔离级别（`src/runtimes/types.ts`）**
- `enforced`：向底层运行时传入原生只读沙箱参数（Codex 设置 `OAR_CODEX_SANDBOX=read-only`）。
- `permission_gated`: 只读模式下不授予自动写权限，并在 `close` 时叠加快照审计。
- `advisory_post_audit`：通过提示词约束只读，并在 `close` 时借助 Git/文件快照与 `cwd_write` 监控做事后审计（违规返回 `exit 1`）。

| Member | 别名 | 接入传输层 | 控制层级 | `readonly_enforcement` | 说明 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `codex` | — | `@botiverse/oar` | `T1_live_steer` | `enforced` | 只读场景自动注入 `OAR_CODEX_SANDBOX=read-only` |
| `omp` | — | 原生 ACP（支持 RPC 回退） | `T1_live_steer` | `permission_gated` | 支持 `_session/steering` 热纠偏；仅写场景加 `--auto-approve` |
| `hermes` | — | 原生 ACP | `T1_live_steer` | `permission_gated` | 支持 `/steer` 热控制；附带 Hermes 异步薄壳插件 |
| `kiro` | `kiro-cli` | 原生 ACP | `T2_cancel_resume` | `permission_gated` | Kiro v3+ 自动按参数选择 `v2`/`v3` 引擎 |
| `antigravity` | `agy` | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 支持 `--agy-mode single\|swarm` 与模型简称 |
| `claude` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 标准 OAR 运行时 |
| `dsh` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 标准 OAR 运行时 |
| `kimi` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 标准 OAR 运行时 |
| `opencode` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 标准 OAR 运行时 |
| `pi` | — | `@botiverse/oar` | `T1_live_steer` | `advisory_post_audit` | 随 OAR 内置提供 |
| `bottega` | — | `@botiverse/oar` | `T2_cancel_resume` | `advisory_post_audit` | 随 OAR 内置提供 |
| `codebuddy`、`devin`、`factory`、`grok`、`muse`、`qoder`、`qwen` | — | `@botiverse/oar` | `T2_cancel_resume` | `advisory_post_audit` | 本机安装后自动可发现（`guide --all --json`） |

</details>

<details>
<summary>本地配置、SOPS 密钥注入、自定义场景与仓库目录</summary>

**本地状态与配置目录（`CALL_CLI_CONFIG_DIR`，默认 `~/.config/call-cli/`）**
- `state.sqlite3`（可用 `CALL_CLI_DB` 覆写）：SQLite WAL 数据库，保存 `jobs`、`writers`、`job_events`、`control_commands`、`turn_fences`、`release_fences`、`remote_routes` 与 `failed_scopes`。
- `agents.json`：新增或覆写成员配置（`runtime`、`model`、`effort`、`tier: "T3_oneshot"`、`lm_studio_url`、`secret_refs`）。
- `remotes.json`：命名远端 HTTP Hub 别名（`url` 与可选 `token_ref`）。
- `scenes/*.md`：自定义 Markdown 场景文件，front matter 支持 `access`、`mode`、`max_rounds`、`diff`、`description`。

**`agents.json` 与 `remotes.json` 最小示例（仅填 SOPS 键路径，严禁明文密钥）**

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

**常用环境变量**
- `CALL_CLI_DB` / `CALL_CLI_CONFIG_DIR`：隔离状态数据库与配置目录。
- `CALL_CLI_SOPS_FILE`：指定 SOPS 加密 JSON 文件路径（如 `/path/to/secrets.sops.json`）。
- `CALL_CLI_SERVE_TOKEN_REF` / `CALL_CLI_REMOTE_TOKEN_REF`：显式指定 Hub Bearer Token 的 SOPS 键路径（非回环默认平铺键 `CALL_CLI_SERVE_TOKEN`，缺省回退 `call_cli.serve_token`）。
- `CALL_CLI_IDLE_TIMEOUT_MS`（默认 `900000`）、`CALL_CLI_MAX_RUNTIME_MS`、`CALL_CLI_QUESTION_WAIT_MS`（默认 `180000`）、`CALL_CLI_COOLDOWN_SECONDS`（默认 `180`）。

**可选 HTTP Hub 路由（`call-cli serve`）**
- `GET /v1/health`、`GET /v1/doctor[?live=true]`
- `GET /v1/tasks[?all=true|false&limit=N]`、`POST /v1/tasks`
- `GET /v1/tasks/:id`、`GET /v1/tasks/:id/watch`、`GET /v1/tasks/:id/pulse`、`GET /v1/tasks/:id/events`
- `POST /v1/tasks/:id/control`、`POST /v1/tasks/:id/close`

**本地开发校验套件**

```sh
npm run build
npm run lint
npm test
python3 -m unittest discover -s tests -p 'test_*.py' -v
```

> 说明：`npm test` 会将测试编译到 `dist-test/`，仅在包含 `tests/` 的源码仓库中运行；已安装的运行时副本仅包含运行时文件，请使用 `call-cli doctor --json` 验证。

**仓库目录结构**

```text
call-cli/
├── .github/workflows/ci.yml        # 三端（Ubuntu/macOS/Windows）Node 24 + Python 3.12 CI 与 gitleaks 扫描
├── agents.json                     # 默认内置成员别名与运行时映射
├── assets/
│   ├── architecture.svg            # 控制流与隔离架构图
│   └── banner.svg                  # 首屏横幅（1200x340）
├── integrations/
│   ├── hermes/                     # Hermes 异步薄壳插件、启动垫片与回滚工具
│   └── windows/                    # Windows .cmd 垫片与 serve-start.ps1 启动脚本
├── skill/
│   ├── SKILL.md                    # 精简 Agent 技能契约
│   ├── references/                 # protocol.md 与 extend.md
│   └── scenes/                     # 内置 ask / check / plan / review / work 场景
├── src/
│   ├── cli.ts                      # 15 个子命令与远端路由入口
│   ├── agy.ts                      # Antigravity 单体/Swarm 模式与模型简称解析
│   ├── guard.ts                    # 深度与 Orca exit 5 守卫、Windows 参数转义、SOPS 密钥库
│   ├── runner.ts                   # 活动刷新空闲看门狗、回合控制循环与脱敏器
│   ├── pulse.ts                    # <=499B 紧凑帧、CALLCLI_QUESTION 与 churn 检测
│   ├── snapshot.ts                 # Git/非 Git 快照与 128 KiB diff 优雅降级
│   ├── serve.ts & remote.ts        # 可选 SOPS 鉴权 HTTP Hub 与客户端
│   ├── store.ts, fences.ts, ledger.ts, watch.ts, workspace-monitor.ts, registry.ts
│   └── runtimes/                   # @botiverse/oar 适配器 + 原生 OMP/Hermes/Kiro ACP/RPC
└── tests/                          # Node 测试套件与 Hermes Python 插件测试
```

</details>

---

<a id="license"></a>
## 参与贡献、安全与许可证

- 贡献规范：见 [`CONTRIBUTING.md`](./CONTRIBUTING.md)（英文）
- 漏洞披露与信任边界：见 [`SECURITY.md`](./SECURITY.md)（英文）
- 开源许可：基于 [MIT License](./LICENSE)（英文）发布
