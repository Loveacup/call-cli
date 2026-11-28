# Call CLI 依赖矩阵、状态所有权与端到端数据流（OCS 基线 `b4bcca2`）

> 本文档是 [Call CLI 架构总览](../ARCHITECTURE.md) 的配套依赖与数据流地图，覆盖基线 `b4bcca2`（分支 `architecture/ocs`）的全部 19 个根级 Python 模块、`dashboard/plugin_api.py`、9 个 JS/MJS/PS1 运行时脚本与 `compat/hermes-silence/*`。
>
> 相关文档索引：[ARCHITECTURE.md](../ARCHITECTURE.md) · [file-inventory.md](file-inventory.md) · [backlog.md](backlog.md) · [progress.md](progress.md) · 需求正本 [core-requirements.md](../../skill/references/core-requirements.md)（本文仅作 `file:line` 与章节锚点引用，不复制行为规则原文）。

---

## 1. 实际依赖矩阵与模块循环

### 1.1 运行时导入模式与双模式样板

Call CLI 同时存在三种 Python 导入形态，导致各模块之间形成隐式加载契约：

1. **包相对导入（Hermes Plugin 形态）**：`__init__.py:9-14` 严格使用 `from .bridge import ...` 等相对导入，要求由 Hermes 插件加载器将其作为包挂载；`dashboard/plugin_api.py:10-24` 则通过 `importlib.util.spec_from_file_location(..., submodule_search_locations=[str(_root)])` 以独立合成模块名加载相邻 `release.py`，从而让 `release.py` 内的相对导入成立。
2. **双模式回退导入（`try: from .x / except ImportError: from x`）**：在 `backends.py:10-15`、`acpx_backend.py:11-20`、`agy.py:7-10`、`agy_native.py:11-20`、`agy_dynamic.py:7-42`、`native_continuity.py:14-17`、`oar_backend.py:18-27`、`release.py:13-18`、`runner.py:6-17`、`skills.py:104-107`、`updates.py:10-13` 与 `bridge.py:341-344,1331-1334,1347-1350` 中重复出现，用于在“作为包导入”和“被 `collab.py`/`runner.py` 顶层脚本直接导入”之间切换。
3. **纯顶层绝对导入（CLI / OMP Bridge 脚本形态）**：`collab.py:14-17` 与 `omp_bridge.py:8-10` 仅使用无点号的绝对导入（`from bridge import ...`、`from collab import ...`），依赖工作目录或 `sys.path[0]` 位于仓库根目录。

### 1.2 全量模块依赖矩阵（Python / Node / PowerShell / Compat）

> **与静态 AST 基线 `python-imports.json` 对账摘要**（数据源：`../baseline.Gz1vkd/python-imports.json`，统计范围仅限 `b4bcca2` 全部 **`19`** 个顶层 Python 运行时模块；包含懒加载与条件导入，不含动态解析、`dashboard/plugin_api.py` 与 JS/MJS/PS1/compat 节点）：
> - **边与位点规模**：共 **`63`** 条唯一语法 `(module -> dep)` 依赖边，分布在 **`129`** 个 AST 导入行位点（含 `try / except ImportError` 双模式导入分支）。
> - **零内部依赖叶模块（4 个）**：`events`、`git_worktree`、`recovery`、`transport`（仅依赖 Python 标准库，无任何内部运行时导入）。
> - **精确强连通分量（2 个 SCC）**：
>   - **`SCC-1`**：`['bridge', 'release']`（对应第 1.4 节 `C5`）。
>   - **`SCC-2`**：`['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']`（汇总第 1.4 节 `C1`–`C4` 及 `agy_dynamic -> acpx_backend`/`backends`、`oar_backend -> agy` 交叉边）。
> - **与下表口径对齐**：下表在 `python-imports.json` 63 条边的基础上，进一步按“静态顶层导入 vs 函数内延迟导入 vs 跨进程/文件加载边界”拆解，并补齐 `dashboard/plugin_api.py`、9 个 JS/MJS/PS1 脚本与 `compat/hermes-silence/*`。

下表严格区分 **静态顶层 `import` / `require`**、**动态函数内 `import`** 与 **子进程 / 文件加载边界**。

| 源文件 | 静态顶层依赖 | 动态函数内 `import` | 子进程 / 文件加载 / 跨语言边界 |
| :--- | :--- | :--- | :--- |
| `__init__.py` | `bridge` (`Origin`, `capture_origin`, `capture_origin_context`, `build_runtime_links`, L9); `native_continuity` (`NativeStore`, L10); `transport` (`device_identity`, L11); `backends` (`BACKENDS`, `prepare_start`, L12); `skills` (`SKILLS_SCHEMA`, L13); `recovery` (`diagnostic_projection`, `lost_runner_settlement_projection`, `recovery_card`, `resource_recovery_projection`, L14) | `transport.command` (`Coordinator._handle`, L120); `release.settle_lost_runner` (L184); `release.NativeBackend` (L193); `release.close_task`, `recover_native` (L195); `skills.cleanup` (L199); `transport.local_toolchain_env` (`Coordinator.launch`, L226); 宿主 `gateway.session_context` (L253)、`hermes_constants` (L254)、`hermes_cli.profiles` (`register`, L260) | `Coordinator.launch` (`__init__.py:230-245`) 通过 `self.ctx.dispatch_tool('terminal', ...)` 以 `background=True, notify=True, heartbeat=60` 拉起独立 `runner.py` 进程（本地可附 `env PATH=...`） |
| `collab.py` | `bridge` (`Store`, `Origin`, `build_origin_context`, `build_runtime_links`, L14); `runner` (`control`, L15); `updates` (`device_lock`, L16); `backends` (`BACKENDS`, `ModelSelectionError`, `prepare_start`, L17) | `transport.device_identity` (`start`, L113); `recovery.recovery_card` (`status`, L149; `release_only`, L255); `recovery.diagnostic_projection`, `resource_recovery_projection` (`recovery_status`, L164); `release.settle_lost_runner` (`settle_lost_runner`, L246); `recovery.lost_runner_settlement_projection` (L247); `release.release_only_task` (`release_only`, L254); `recovery.public_close_receipt` (`release_only`, L255; `close`, L270); `release.close_task` (`close`, L264); `skills.cleanup` (`close`, L268) | `Collaboration._launch` (`collab.py:76-85`) 通过 `subprocess.Popen(..., start_new_session=True)` 脱离标准流拉起独立 `runner.py` 进程 |
| `omp_bridge.py` | `bridge` (`Origin`, `build_origin_context`, `build_runtime_links`, `sanitize_label`, L8); `collab` (`Collaboration`, `DEFAULT_DB`, `_polling`, `_wait_deadline`, L9); `backends` (`ModelSelectionError`, L10) | `recovery.public_close_receipt` (`HostBridge.public`, L60); `recovery.diagnostic_projection`, `resource_recovery_projection` (`HostBridge.observe`, L93) | 被 `omp-extension.mjs:13` 作为一次性子进程拉起，经 `sys.stdin` 接收单个 JSON 请求并向 `sys.stdout` 输出单个 JSON 响应（`omp_bridge.py:173-206`） |
| `dashboard/plugin_api.py` | 宿主 `fastapi` (L7)、`hermes_cli.web_deps` (`late`, L8) | 宿主 `hermes_constants` (`service`, L30); `starlette.concurrency.run_in_threadpool` (`reconcile`, L63; `execute`, L78) | 顶层执行 `importlib.util.spec_from_file_location` 动态加载 `../release.py`（`dashboard/plugin_api.py:11-24`），读取 `Release` 与 `NativeBackend` |
| `bridge.py` | 仅 Python 标准库（L2-12） | `skills.snapshot` (`Store.create`, L342/344); `recovery.recovery_card` (`Store._finish_turn`, L1332/1334); `release.release_resources` (`Store._finish_turn`, L1348/1350) | 读写主库 `tasks.sqlite3`（`tasks`、`events` 及按需创建的隔离表） |
| `native_continuity.py` | `bridge` (`Origin`, `Store`, `normalize_group`, L15/17) | 无 | 仅以 `?mode=ro` + `PRAGMA query_only=ON` 只读打开宿主 `<hermes_home>/state.db`（Schema 32 `sessions` 表，`native_continuity.py:129-154`） |
| `runner.py` | `bridge` (`Store`, L7/9); `backends` (`backend_for`, L11/13); `events` (`classify_event_delivery`, L15/17) | `recovery.capture_runner_identity`, `recovery_card` (`run_task`, L40/42) | 作为独立无守护进程（daemonless）子进程运行：接管单次认领轮次，向 `stdout` 刷出过滤后的 JSON 行供宿主收集 |
| `backends.py` | `acpx_backend` (`AcpxBackend`, L11/14); `agy` (`AgyBackend`, L12/15) | `oar_backend.OarBackend` (`_oar_backend`, L47/49) | 无直接子进程；作为后端路由与启动字段归一注册表 |
| `acpx_backend.py` | `events` (`EventDecoder`, `ReviewTracker`, L12/15); `transport` (`command`, `protocol_prompt`, L13/16); `skills` (`stage`, `guidance`, L18/20) | `backends.TurnResult` (`run`, L203/205); `updates.ensure_current`, `device_lock` (`run`, L221/223) | 1) `control()` 本地或经 `transport.command`（SSH）执行 `acpx` CLI，或在 Windows + `agent_argv` 时经 `node -e` stdin 加载 `shared-prompt.cjs`（L83-155）；<br>2) `transport()` 读取 `shared-prompt.cjs` 源码（L191）并经 `node -e` stdin 驱动 `run(options, prompt)`（L176-199） |
| `agy.py` | `acpx_backend` (`AcpxBackend`, L8/10) | `backends.backend_for` (`run`, L166/168; `control`, L181/183); `agy_native.run_native` (`run`, L173/175) | 继承 `AcpxBackend` 处理单代理（`off`）；`oar` 转交 `backend_for(task)`；`agy_swarm=='native'` 转交 `agy_native.run_native` |
| `agy_native.py` | `events` (`EventDecoder`, `safe_tool_id`, `safe_tool_name`, `safe_tool_kind`, L12/17); `transport` (`command`, `protocol_prompt`, L13/18); `skills` (`stage`, `guidance`, L14/19); `updates` (`device_lock`, L15/20); `agy` (`AGY_FATAL_LINE`, `BOARD_HINT_RE`, `is_standalone_incomplete_diagnostic`, L1724/1730，定义后模块级后置导入) | `agy.AGY_FATAL_LINE`, `fatal_error` (`NativeOwner.request`, L102/104; `drain_pending`, L271/273); `backends.TurnResult` (`run_native`, L2346/2348); `updates.ensure_current` (L2350/2352); `agy.*` (L2354/2357); `agy_dynamic.run_dynamic` (`run_native`, L2624/2626) | `NativeOwner.__init__`（`agy_native.py:69-72`）经 `transport.command` 拉起 `agy acp --disable-telemetry [--dangerously-skip-permissions]` 子进程，通过 stdio 进行 ACP JSON-RPC 2.0 通信 |
| `agy_dynamic.py` | `agy_native` (`ProtocolError`, `snapshot`, `snapshot_tolerant`, `additions`, `first_replay`, `pending_question` 及 18 个私有 `_` 前缀符号, L8-15/26-33); `events` (`EventDecoder`, `ReviewTracker`, `safe_tool_id`, L16/34); `transport` (`protocol_prompt`, L17/35); `skills` (`guidance`, L18/36); `backends` (`TurnResult`, L19/37); `acpx_backend` (`QUIET_NOTICE_SECONDS`, L20/38); `agy` (L21-24/39-42) | 无 | 复用 `agy_native.NativeOwner` 既有连接发送 `/run-workflow` 并校验 `run_workflow` `Script` SHA-256（无独立子进程） |
| `oar_backend.py` | `agy` (`outcome_note`, `prompt_guidance`, L19/24); `events` (`EventDecoder`, L20/25); `skills` (`guidance`, `stage`, L21/26); `transport` (`protocol_prompt`, L22/27) | `backends.TurnResult` (`run`, L102/104) | `OarBackend.run`（`oar_backend.py:137-148`）携带 `CALL_CLI_OAR_DIST` 拉起 `node oar-bridge.mjs`，通过 NDJSON 行协议交互 |
| `events.py` | 仅 Python 标准库（`re`, L2） | 无 | 无子进程；被 `runner.py`、`acpx_backend.py`、`agy_native.py`、`agy_dynamic.py`、`oar_backend.py` 复用 |
| `recovery.py` | 仅 Python 标准库（`hashlib`, `os`, `re`, `shutil`, `subprocess`, L2-6） | 无 | `_read_ps_row`（`recovery.py:290-293`）执行 `ps -ww -p <pid> -o pid=,stat=,lstart=,args=`，`_kill_probe`（L336-346）调用 `os.kill(pid, 0)` |
| `release.py` | `bridge` (`Store`, `Origin`, `TurnFence`, L14/17); `recovery` (`_is_settled_missing_final`, `_runner_inactive`, `inspect_runner_liveness`, `recovery_card`, L15/18) | `dataclasses` (L388, L407, L750); `transport.local_toolchain_env` (`NativeBackend._run`, L943/945); `updates.device_lock` (`NativeBackend._run`, L960/962) | 1) `Release._ended_owner` 只读查询 `<home>/state.db`（L141-156）；<br>2) `Release.load_policy` 读取 `release-policy.json`（L124-139）；<br>3) `NativeBackend._run` 拉起 `[node, 'release-backend.cjs', operation]`（L967-968） |
| `skills.py` | 仅 Python 标准库（L2-8） | `transport.command` (`target_request`, L105/107) | `target_request`（`skills.py:108-113`）读取 `skill-stage.cjs` 并经 `node -e` stdin（本地或 SSH）在目标设备暂存/清理技能快照 |
| `transport.py` | 仅 Python 标准库（L2-5） | `os`, `shutil`, `pathlib.Path` (`local_toolchain_env`, L9-11) | `device_identity` 执行 `ssh -G <device>` 解析规范目标标识（L56）；构造 `ssh`（POSIX `shlex.join` / PowerShell `-EncodedCommand` UTF-16LE Base64）命令 |
| `updates.py` | `transport` (`command`, L11/13) | 无 | `device_lock` 使用 `fcntl.flock`（L27, L32）；`ensure_current` 经 `transport.command` 执行 `acpx --version`、`npm view`、`ps`/`Win32_Process`、`npm install -g --ignore-scripts`（L52-82） |
| `git_worktree.py` | 仅 Python 标准库（L9-15） | 无 | 完全独立 CLI/库；通过 `subprocess.run(['git', ...])` 及可选 `verify_cmd`（L48, L70, L713, L732, L809-811）管理仓外同级 worktree；不接触 SQLite |
| `omp-extension.mjs` | Node `node:child_process`, `node:url` (L1-2) | 无 | `bridgeRequest`（`omp-extension.mjs:13`）拉起 `python3 -B omp_bridge.py`；向 OMP 宿主注册 `call_cli_omp` 与生命周期 `detach` 钩子 |
| `shared-prompt.cjs` | Node 内置模块（L3-6） | 动态 `npm root -g` 解析 `acpx/package.json` 与 `import('acpx/runtime')`（L10-16） | 读取 `~/.acpx/config.json` 与 `<cwd>/.acpxrc.json`（L23）；`control()` 读写 `~/.acpx` `FileSessionStore`（L324-325）及 `controlStatus` 调用 `acpx` CLI（L296）；调用 `createSharedAcpRuntime` / `createAcpRuntime` |
| `release-backend.cjs` | `./shared-prompt.cjs` (`loadRuntime`, `resolveConfiguredAgentArgv`, `renderArgvIdentity`, `splitCommandLine`, L3) | 无（经 `loadRuntime('0.22.0')` 加载 `acpx/runtime`） | 由 `release.py:NativeBackend._run` 拉起，只读/关闭 `SharedAcpRuntime` 精确记录，不加载 auth、不启动 turn（L54-185） |
| `oar-bridge.mjs` | Node 内置模块（L5-9） | 动态 ESM `import()` 加载 `CALL_CLI_OAR_DIST` 下 `dist/observe/index.js`（L83）、`dist/runtimes/antigravity/index.js`（L84）、`dist/testing/index.js`（L310） | 由 `oar_backend.py` 拉起，通过 stdin/stdout NDJSON 驱动 `@botiverse/oar` 会话 |
| `models.cjs` | `./shared-prompt.cjs` (`loadRuntime`, L4); `node:path` (L5) | 无（经 `loadRuntime()` 加载 `acpx/runtime`） | 独立 CLI 脚本，调用 `sdk.inspectAgentModels({agentCommand: ['agy', 'acp'], ...})`（L10） |
| `skill-stage.cjs` | Node 内置模块（L3） | 无 | 被 `skills.py:111` 读入并通过 `node -e` 在目标机执行快照解压与清理 |
| `remote-client.cjs` | `node:child_process` (L4) | 无 | 生成 POSIX SSH 命令拉起远端 `python3 <entry> --db <db> <action...>`（`collab.py`, L20-23） |
| `remote-client.ps1` | PowerShell / .NET `Diagnostics.Process` | 无 | 将远端 `collab.py` 调用命令 UTF-8 Base64 编码后经 `System32\OpenSSH\ssh.exe` 投递至远端 `/usr/bin/base64 -D \| /bin/sh`（L23-33） |
| `codex-ssh.cjs` | Node 内置模块（`net`, `fs/promises`, `path`, `os`, `crypto`, `events`, `child_process`, L3-9） | 无 | `parent()` 通过 `powershell.exe` COM `Schedule.Service` 注册并触发 `CodexSsh-<uuid>` 桌面任务运行 `node codex-ssh.cjs --desktop-worker <config.json>`，通过本机 `127.0.0.1` loopback socket + 256-bit token 桥接 `powershell.exe` 拉起的 `codex`（L74-225） |
| `compat/hermes-silence/*` | `compat/hermes-silence/check.py` 与 `compat/hermes-silence/run_tests.py` 仅标准库 + `pytest`（`compat/hermes-silence/run_tests.py:59`） | 无 Call-CLI 依赖 | **完全离线隔离补丁包**：`check.py` 调用 `git` 校验目标 Hermes 源码 `HEAD` 与 `manifest.json` SHA-256；`run_tests.py` 用 `sys.addaudithook` 阻断外部写/子进程/网络后运行 `pytest` |

### 1.3 架构依赖拓扑图（区分静态导入、动态导入与子进程边界）

```mermaid
flowchart TD
    %% Ingress Surfaces
    HermesHost["Hermes Host (gateway + state.db)"]
    DashHost["Hermes Dashboard (FastAPI)"]
    OmpHost["OMP Host (omp-extension.mjs)"]
    SshPosix["remote-client.cjs (Node SSH)"]
    SshPs["remote-client.ps1 (PowerShell SSH)"]
    CodexSsh["codex-ssh.cjs (Win Session 0 -> Desktop COM)"]

    %% Python Entry Adapters
    PluginInit["__init__.py (Coordinator)"]
    PluginApi["dashboard/plugin_api.py"]
    OmpBridge["omp_bridge.py (HostBridge)"]
    CollabCli["collab.py (Collaboration CLI)"]
    NativeCont["native_continuity.py (NativeStore)"]

    %% Core & Shared Seams
    BridgeCore["bridge.py (Store + Origin + TurnFence)"]
    ReleaseMod["release.py (Release + close/reconcile/settle_lost_runner)"]
    RecoveryMod["recovery.py (projections + liveness)"]
    BackendsReg["backends.py (BACKENDS + prepare_start + TurnResult)"]
    EventsMod["events.py (EventDecoder + classify_event_delivery + ReviewTracker)"]
    SkillsMod["skills.py (snapshot/stage/guidance)"]
    TransportMod["transport.py (command + protocol_prompt + local_toolchain_env)"]
    UpdatesMod["updates.py (device_lock + ensure_current)"]
    RunnerProc["runner.py (Daemonless Claimed-Turn Process)"]

    %% Backends
    AcpxPy["acpx_backend.py (AcpxBackend)"]
    AgyPy["agy.py (AgyBackend + Policy)"]
    AgyNative["agy_native.py (NativeOwner + Replay)"]
    AgyDyn["agy_dynamic.py (run_dynamic)"]
    OarPy["oar_backend.py (OarBackend)"]

    %% JS / Runtime Leaf Nodes
    SharedPrompt["shared-prompt.cjs (acpx/runtime)"]
    ReleaseCjs["release-backend.cjs (acpx/runtime 0.22.0)"]
    ModelsCjs["models.cjs (inspectAgentModels)"]
    SkillStage["skill-stage.cjs"]
    OarBridge["oar-bridge.mjs (@botiverse/oar)"]
    AgyAcp["agy acp (JSON-RPC 2.0)"]
    WorktreeMod["git_worktree.py (Standalone Git Helper)"]
    CompatPatch["compat/hermes-silence/* (Unapplied Patch)"]

    %% Edges: Ingress -> Python
    HermesHost -- "in-process register(ctx)" --> PluginInit
    DashHost -- "FastAPI router" --> PluginApi
    PluginApi -. "spec_from_file_location" .-> ReleaseMod
    OmpHost -- "spawn python3 stdin JSON" --> OmpBridge
    SshPosix -- "ssh -> python3 argv" --> CollabCli
    SshPs -- "ssh base64 -> python3 argv" --> CollabCli

    PluginInit --> NativeCont
    PluginInit --> BridgeCore
    PluginInit --> BackendsReg
    PluginInit --> RecoveryMod
    PluginInit --> SkillsMod
    PluginInit --> TransportMod
    PluginInit -. "dynamic: close/reconcile/settle" .-> ReleaseMod
    NativeCont --> BridgeCore
    NativeCont -. "ro ?mode=ro" .-> HermesHost

    OmpBridge --> CollabCli
    OmpBridge --> BridgeCore
    OmpBridge --> BackendsReg
    OmpBridge -. "dynamic" .-> RecoveryMod

    CollabCli --> BridgeCore
    CollabCli --> BackendsReg
    CollabCli --> UpdatesMod
    CollabCli --> RunnerProc
    CollabCli -. "dynamic" .-> RecoveryMod
    CollabCli -. "dynamic" .-> ReleaseMod
    CollabCli -. "dynamic" .-> SkillsMod
    CollabCli -. "dynamic" .-> TransportMod

    %% Process Launch to Runner
    PluginInit == "terminal tool spawn" ==> RunnerProc
    CollabCli == "Popen detached spawn" ==> RunnerProc

    %% Runner & Core Cycles
    RunnerProc --> BridgeCore
    RunnerProc --> BackendsReg
    RunnerProc --> EventsMod
    RunnerProc -. "dynamic" .-> RecoveryMod

    BridgeCore -. "dynamic: snapshot" .-> SkillsMod
    BridgeCore -. "dynamic: recovery_card" .-> RecoveryMod
    BridgeCore -. "dynamic: auto_release" .-> ReleaseMod
    ReleaseMod --> BridgeCore
    ReleaseMod --> RecoveryMod
    ReleaseMod -. "dynamic" .-> UpdatesMod
    ReleaseMod -. "dynamic" .-> TransportMod

    %% Backend Cycles & Cross-Language
    BackendsReg --> AcpxPy
    BackendsReg --> AgyPy
    BackendsReg -. "dynamic" .-> OarPy

    AcpxPy --> EventsMod
    AcpxPy --> TransportMod
    AcpxPy --> SkillsMod
    AcpxPy -. "dynamic: TurnResult" .-> BackendsReg
    AcpxPy -. "dynamic" .-> UpdatesMod
    AcpxPy == "node -e stdin JSON" ==> SharedPrompt

    AgyPy --> AcpxPy
    AgyPy -. "dynamic: backend_for" .-> BackendsReg
    AgyPy -. "dynamic: run_native" .-> AgyNative

    AgyNative --> EventsMod
    AgyNative --> TransportMod
    AgyNative --> SkillsMod
    AgyNative --> UpdatesMod
    AgyNative --> AgyPy
    AgyNative -. "dynamic: TurnResult" .-> BackendsReg
    AgyNative -. "dynamic: run_dynamic" .-> AgyDyn
    AgyNative == "Popen stdio JSON-RPC" ==> AgyAcp

    AgyDyn --> AgyNative
    AgyDyn --> AgyPy
    AgyDyn --> AcpxPy
    AgyDyn --> BackendsReg
    AgyDyn --> EventsMod
    AgyDyn --> SkillsMod
    AgyDyn --> TransportMod

    OarPy --> AgyPy
    OarPy --> EventsMod
    OarPy --> SkillsMod
    OarPy --> TransportMod
    OarPy -. "dynamic: TurnResult" .-> BackendsReg
    OarPy == "Popen NDJSON" ==> OarBridge

    SkillsMod -. "dynamic" .-> TransportMod
    SkillsMod == "node -e stdin JSON" ==> SkillStage
    UpdatesMod --> TransportMod
    ReleaseMod == "subprocess stdin JSON" ==> ReleaseCjs
    ReleaseCjs --> SharedPrompt
    ModelsCjs --> SharedPrompt
```

> 图例说明：实线 `-->` 表示静态顶层导入/直接调用；虚线 `-.->` 表示函数内延迟导入或只读/文件动态加载；粗双线 `==>` 表示跨进程或跨语言 IPC 边界。

### 1.4 循环依赖清单（Explicit Cycle Registry）

#### 0. 静态 AST 强连通分量（`SCC-1` / `SCC-2`）vs 启动期执行语义对账

依据独立静态导入基线 `../baseline.Gz1vkd/python-imports.json`（`19` 个顶层 Python 运行时模块、`63` 条唯一语法 `(module -> dep)` 边、`129` 个 AST 导入行位点、`4` 个零依赖叶模块 `events` / `git_worktree` / `recovery` / `transport`），全仓语法导入图**仅存在精确 `2` 个强连通分量（Strongly Connected Components）**：

| 静态 SCC 标识 | 强连通模块成员 | 对应下表细化环编号 | 闭环回边性质与精确 `file:line` 证据 | 启动期执行判定 |
| :--- | :--- | :--- | :--- | :--- |
| **`SCC-1`** | `['bridge', 'release']` | **`C5`** | `release.py:14,17` 顶层导入 `bridge`；反向闭环边 **`bridge:1348,1350`**（`Store._finish_turn` 内 `auto_release` 分支导入 `release.release_resources`）为**函数级惰性导入** | **零启动导入死循环（非启动死循环）** |
| **`SCC-2`** | `['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']` | **`C1`–`C4`** | 全部闭环回边均为**函数级惰性导入**或**定义后模块级后置导入**：<br>1) **`acpx_backend:203,205`**（`AcpxBackend.run` -> `backends.TurnResult`）；<br>2) **`agy:166,168`**（`AgyBackend.run` -> `backends.backend_for`）、**`agy:173,175`**（`AgyBackend.run` -> `agy_native.run_native`）、**`agy:181,183`**（`AgyBackend.control` -> `backends.backend_for`）；<br>3) **`backends:47,49`**（`_oar_backend` -> `oar_backend.OarBackend`）；<br>4) **`oar_backend:102,104`**（`OarBackend.run` -> `backends.TurnResult`）；<br>5) **`agy_native:2346,2348`**（`run_native` -> `backends.TurnResult`）、**`agy_native:2624,2626`**（`run_native` -> `agy_dynamic.run_dynamic`；且无任何模块在顶层导入 `agy_dynamic`），以及函数内 `102,104,271,273,2354,2357` -> `agy`；<br>6) **定义后模块级后置导入**：**`agy_native:1724`**（及 `except ImportError` 回退 `1730`）-> `agy`，位于 `NativeOwner`（L33）、`normalize`（L774）、`snapshot`（L822）等核心定义之后，且 `agy` 在模块顶层仅导入 `acpx_backend`（L8/10）、绝不导入 `agy_native` | **零启动导入死循环（非启动死循环）** |

> **治理定位（人工核查优先级，非自动必改范围）**：
> - **证明零启动死循环（非启动死循环）**：由于上述全部闭环回边均为函数作用域惰性导入或定义完成后的模块级后置导入，Python 模块启动导入顺序构成严格有向无环图（DAG），不存在启动期循环导入阻塞或 `ImportError` 死锁。
> - **人工核查优先级（`人工核查优先级`），不自动作为本批改动范围（`不自动作为本批改动范围`）**：`SCC-1` 与 `SCC-2` 仅用于指导人工架构审阅与边界回归核查优先级；**不得因为 AST 存在 SCC 就自动强制纳入本批重构改动范围**。其解环动作仅在按需触发且经过波次门控的切片 [`S02`](backlog.md#s02lowinternal-package-bootstrap--import-seam-cleanup-contractspy)、[`S08`](backlog.md#s08medium-highagy_nativepy-3669-loc-internal-deep-module-decomposition) 与 [`S09`](backlog.md#s09highstore--recovery-state-machine-separation-bridgepy--releasepy--recoverypy) 中分批实施。

#### A. 代码级 Python 模块导入环明细（按需在 `S02` / `S08` / `S09` 解环）

| 循环编号 | 涉及模块与方向 | 精确 `file:line` 证据 | 成因与架构处置（`S02`/`S08`/`S09`） |
| :--- | :--- | :--- | :--- |
| **C1** | `backends.py` <-> `acpx_backend.py` | 顶层 `backends.py:11,14` 导入 `AcpxBackend`；函数内 `acpx_backend.py:203,205`（`AcpxBackend.run`）回导 `TurnResult`。 | 仅因共享值对象 `TurnResult` 放在注册表模块 `backends.py:18-23` 中造成循环。**可通过 `S02`（抽离 `contracts.py`）直接打破**。 |
| **C2** | `backends.py` <-> `agy.py` | 顶层 `backends.py:12,15` 导入 `AgyBackend`；函数内 `agy.py:166,168`（`AgyBackend.run`）与 `agy.py:181,183`（`AgyBackend.control`）回导 `backend_for`。 | `AgyBackend` 通过 `backend_for(task)` 转发 `backend=='oar'` 路由，导致具体后端反向依赖路由器。**可通过 `S02` + 在 `backends.py`（或 `runner.py`）先判定 `(agent, backend)` 路由打破**。 |
| **C3** | `backends.py` <-> `oar_backend.py` | 函数内 `backends.py:47,49`（`_oar_backend`）导入 `OarBackend`；函数内 `oar_backend.py:102,104`（`OarBackend.run`）回导 `TurnResult`。 | 与 C1 同因，`OarBackend` 为读取 `TurnResult` 回导 `backends.py`。**可通过 `S02`（`contracts.py`）直接打破**。 |
| **C4** | `agy.py` <-> `agy_native.py` <-> `agy_dynamic.py` | 1) `agy.py:173,175`（`AgyBackend.run`）动态导入 `agy_native.run_native`；<br>2) `agy_native.py:1724,1730`（顶层）与 `102,271,2354`（函数内）回导 `agy` 的常量及 `fatal_error`/`outcome_note` 等；<br>3) `agy_native.py:2624,2626`（`run_native`）动态导入 `agy_dynamic.run_dynamic`；<br>4) `agy_dynamic.py:8-15,26-33`（顶层）反向导入 `agy_native` 的 24 个公私符号（含 18 个 `_` 前缀内部函数），并同时静态导入 `agy`（L21-24/39-42）、`backends`（L19/37）、`acpx_backend`（L20/38）。 | **最重度耦合团**：`agy.py` 既承载策略纯函数（`fatal_error`、`outcome_note`、`BOARD_HINT_RE`）又充当后端适配器 `AgyBackend`；`agy_dynamic.py` 则深度穿透 `agy_native.py` 私有符号。**需 `S02`（纯策略/契约上移）+ `S08`（拆解 `agy_native.py` 为浅接口深模块：`acp_owner` / `history_reconcile` / `swarm_classifier`）彻底解环**。 |
| **C5** | `bridge.py` <-> `release.py` | 顶层 `release.py:14,17` 导入 `Store`, `Origin`, `TurnFence`；函数内 `bridge.py:1348,1350`（`Store._finish_turn` 的 `auto_release` 分支）回导 `release.release_resources`。 | 当 AGY native `fresh-no-prompt` 预提交失败需要自动释放时，`Store` 直接调用 `release_resources` 写入 `release_fences`。**可通过 `S09`（存储与恢复状态机分离，将事务围栏操作下沉或由协调服务编排）消除反向循环**。 |

#### B. 有意保留的进程级/跨语言重入接缝（Process-Level Reentry Seams — 非代码死循环，禁止合并为单进程）

| 接缝编号 | 跨越边界 | 精确 `file:line` 证据 | 保留理由 |
| :--- | :--- | :--- | :--- |
| **P1** | `__init__.py` / `collab.py` -> `runner.py` -> `backends.py` | `collab.py:15` 静态导入 `runner.control`，同时 `collab.py:76-85` 与 `__init__.py:230-245` 通过子进程异步启动 `runner.py --db ... --task ... --turn ... --launch-id ... --epoch ...`；新进程 `runner.py:6-17` 独立加载 `bridge.Store` 与 `backends.backend_for` 并回写同一 SQLite 库。 | **Daemonless 隔离边界**：任务执行必须在独立子进程中拥有自己的进程生命周期、PID 身份（`recovery.capture_runner_identity`）和超时隔离；将执行内联进宿主或 `collab` 进程会破坏非阻塞返回与异步事件持久化。 |
| **P2** | `omp-extension.mjs` -> `omp_bridge.py` -> `collab.py` | `omp-extension.mjs:13` 按需拉起一次性 `python3 -B omp_bridge.py`，并通过 `pollMs=1000` 定时调用 `wait`（`omp-extension.mjs:55-122`）；`omp_bridge.py:9` 继承 `collab.Collaboration`，返回 JSON 后退出；`omp-extension.mjs` 转换事件后经 `pi.sendMessage` 触发下一轮宿主对话。 | **跨语言宿主适配接缝**：OMP 宿主运行在 Node ESM 运行时，核心状态机与 SQLite 事务在 Python；短期内应通过 `S04`/`S05` 统一投递规则与 Schema 契约，而非用常驻守护进程替代。 |
| **P3** | `dashboard/plugin_api.py` -> `release.py`（文件加载） | `dashboard/plugin_api.py:10-24` 使用 `importlib.util.spec_from_file_location(..., submodule_search_locations=[str(_root)])` 加载 `release.py`。 | Dashboard API 被 Hermes Web 框架按文件路径独立挂载（不位于插件包命名空间内），需要以此保持与 `__init__.py` 共享同一套 `Release`/`NativeBackend` 逻辑（`S02` 包化后仍需兼容该加载入口）。 |

---

## 2. 状态与写入所有权矩阵 (State & Write Ownership)

### 2.1 SQLite (`tasks.sqlite3`) 表、触发器与读写隔离边界

#### 表结构与读写所有权

| 表名 | 创建位置（DDL 触发点） | 唯一/主要写入方 | 读取方与用途 |
| :--- | :--- | :--- | :--- |
| `tasks` | `Store.__init__`（`bridge.py:295`，仅 `read_only=False`） | `Store.create`（`INSERT`, `bridge.py:346`）、`Store._save`（`UPDATE data`, `bridge.py:449`）、`Release._publish`（`UPDATE data`, `release.py:205`）。注意 `owner` 列仅在创建时写入，即使 `controller` 转移（`native_continuity.py:101-102`）也保持原始创建者。 | `Store.get` / `list` / `recovery_snapshot`、`NativeStore.list`、`Release._snapshot`、`ensure_current`（跨任务忙碌检查 `updates.py:67`）、`Store._check_writers`（写锁互斥扫描 `bridge.py:355`）。 |
| `events` | `Store.__init__`（`bridge.py:296`，仅 `read_only=False`） | `Store.event`（`INSERT OR IGNORE`, `bridge.py:528`）、`Store._finish_turn`（`INSERT`, `bridge.py:1342`）、`settle_lost_runner`（`INSERT OR IGNORE`, `release.py:579`）。 | `Store.events`（`bridge.py:1357-1358`）、`_load_question_events`（L579）、`_prepare_legacy_hermes_session`（L1133）、`_retire_unlaunched_queue`（L386）、`native_cancel_notice`（L877）、`agy_native._prior_turn_tool_ids`（`agy_native.py:1176`）。 |
| `clients` | `Collaboration.__init__`（`collab.py:65-74`，仅 `read_only=False`）与 `connect`（L105） | `Collaboration.connect`（`INSERT`, `collab.py:106`）。 | `Collaboration.origin`（`collab.py:276-279`）校验 CLI `--client` capability。 |
| `omp_hosts` | `HostBridge.__init__`（`omp_bridge.py:16-25`，仅 `read_only=False`）与 `bind`（L38） | `HostBridge.bind`（`INSERT`, `omp_bridge.py:39`，存 32B capability SHA-256 哈希）。 | `HostBridge.origin`（`omp_bridge.py:45-48`），同时比对宿主 `{session_id, agent_id}` JSON 绑定。 |
| `native_cleanup_receipts` | `Store.native_cleanup_owner`（`bridge.py:797`，AGY native 启动时惰性建表） | `native_cleanup_owner`（插入 `token_hash` 与 `'{}'`, `bridge.py:798-799`）、`native_cleanup_commit`（校验一次性 token 与会话卸载证据后更新 `receipt`, L832-833）。 | `native_cancel_notice`（L874）、`native_cleanup_verified`（L891，供 `_finish_turn` 与 `release.close_task` 验证）。 |
| `native_cancel_notices` | `Store.native_cancel_notice`（`bridge.py:882`，惰性建表） | `native_cancel_notice`（`INSERT OR IGNORE`, L883），保证 native 取消结算通知在竞争窗口下仅被 runner 发布一次。 | `native_cancel_notice` 内部一次性消费。 |
| `oar_cleanup_receipts` | `Store.oar_cleanup_owner`（`bridge.py:904`，OAR 启动时惰性建表） | `oar_cleanup_owner`（L905-906）、`oar_cleanup_commit`（L925-926）。 | `oar_cleanup_verified`（`bridge.py:933-934`，供 `release.close_task` 校验）。 |
| `turn_fences` | `TurnFence.install`（`bridge.py:195-204`，由 `settle_lost_runner` `release.py:552` 惰性安装） | `settle_lost_runner`（`release.py:587-589`）。 | `TurnFence.has_fence_row`（`bridge.py:130-139`）、`_existing_turn_fence_receipt`（`release.py:399-402`）、SQLite `turn_fence_*` 触发器。 |
| `release_fences` | `Release.install`（`release.py:70-72`，由 `Release.prepare` / `release_resources` / `close_task` / `recover_native` 惰性安装） | `Release.release`（L238）、`Release._publish`（L203-204）、`release_resources`（L357）、`close_task`（L647, L708, L725）、`recover_native`（L883）。 | `Store.recovery_snapshot`（`bridge.py:1384-1387`）、`Release.receipt`（`release.py:193-196`）、`Release.reconcile`（L280, L319）、SQLite `release_*` 触发器。 |
| `release_confirmations` | `Release.install`（`release.py:73-75`） | `Release.prepare`（插入 SHA-256 nonce + 120s 过期快照绑定 `release.py:184-185`）、`Release.release`（置 `consumed=1` L241）。 | `Release.release`（`release.py:212`）。 |
| `task_revisions` | `Release.install`（`release.py:76`） | `Release.prepare`（`INSERT OR IGNORE ... VALUES (?,0)` `release.py:180`）及 `release_revision*` 触发器自增。 | `Release._snapshot`（`release.py:168`）验证 prepare->release 期间目标未被修改或删除重建（防 ABA）。 |

#### SQLite 持久化触发器矩阵

| 触发器组 | 精确触发器名称与定义位置 | 保护语义与放行例外 |
| :--- | :--- | :--- |
| **`TurnFence` 组** | `turn_fence_task_update`（`TurnFence.sync_triggers` `bridge.py:160-191`）、`turn_fence_task_delete`（L206-219）、`turn_fence_task_insert`（L220-222）、`turn_fence_event_insert`（L223-241）、`turn_fence_event_update`（L242-269）、`turn_fence_event_delete`（L270-278） | Step 1 `settle_lost_runner` 安装，按 `(task, turn)` 阻断失活 runner 或旧连接对已围栏轮次及历史事件的任何篡改/补写；`turn_fence_task_update` 仅放行幂等无变更更新、`release_fences` 发布的精确 `NEW.data`，以及未释放 `unknown` 任务的预围栏 `close_diagnostic` 附加（L174-190）。 |
| **`Release` 修订组** | `release_revision`、`release_revision_insert`、`release_revision_delete`（`Release.install` `release.py:80-86`） | 仅针对已显式登记进 `task_revisions` 的目标任务在 `tasks` 发生 `UPDATE/INSERT/DELETE` 时递增 `revision`；普通任务零额外行、零触发器写入（`skill/references/core-requirements.md:142`）。 |
| **`Release` 围栏组** | `release_task_update`（`release.py:88-92`）、`release_task_delete`（L93-95）、`release_task_insert`（L96-98）、`release_event_insert`（L99-101）、`release_event_update`（L102-104）、`release_event_delete`（L105-107） | 一旦进入 `release_fences`，阻止旧版本代码或并发连接修改 `owner`、状态或插入迟到事件；`tasks` 行仅允许更新为 `release_fences.data` 中一致的规范投影（`Release._publish`, `release.py:199-205`）。 |

#### 严格只读边界 (`?mode=ro` + `PRAGMA query_only=ON`)

- **只读入口**：`__init__.py:98`（`NativeStore` `native_continuity.py:33`）、`collab.py:366`、`omp_bridge.py:183-185,189` 对 `action in {'list', 'status', 'events', 'recovery_status'}`（以及未绑定 OMP 的 `observe` `omp_bridge.py:74-98`）以 `read_only=True` 构造 Store，跳过建库、建表、`chmod` 与 `omp_hosts`/`clients` 初始化。
- **只读查询实现**：`Store.ro_connect()`（`bridge.py:300-305`）强制使用 SQLite URI `?mode=ro` 与 `PRAGMA query_only=ON`，并在库文件不存在时直接返回空列表或抛出 `KeyError`（`bridge.py:1362, 1371, 1394`）。
- **宿主机与 Dashboard 只读边界**：`NativeStore._metadata()`（`native_continuity.py:141-143`）与 `Release._ended_owner()`（`release.py:145-147`）均以 `?mode=ro` + `PRAGMA query_only=ON` 只读事务访问 Hermes `state.db`；Dashboard `GET /release/receipt`（`dashboard/plugin_api.py:53-55` -> `Release.receipt()` `release.py:189-196`）同样使用 `?mode=ro` + `PRAGMA query_only=ON`，在未执行 `prepare` 建表前直接返回 `{'state': 'not_prepared'}`。
- **非阻塞轮询保护**：`collab.py:26-39, 205` 与 `omp_bridge.py:182, 186` 在 `wait` 期间通过 `ContextVar` `_polling` 将 `busy_timeout` 设为 `0`，遇写锁竞争立即返回 `busy=True` 而不阻塞 15 秒或虚构状态。

### 2.2 文件系统、OS 锁、外部运行时存储与易失内存状态

| 状态载体 | 路径 / 作用域 | 所有者与并发控制 | 生命周期与副作用说明 |
| :--- | :--- | :--- | :--- |
| **`device_lock` (`fcntl.flock`)** | `~/.hermes/cache/call-cli-locks/<sha256(device_key)>.lock`（`updates.py:16-32`） | `updates.ensure_current`（非阻塞 `LOCK_EX \| LOCK_NB`, L57）；`AcpxBackend.run`（`acpx_backend.py:230-231`）、`run_native`（`agy_native.py:2371`）、`NativeBackend._run`（`release.py:965`）持有共享锁 `LOCK_SH`。 | 防止在存在活跃任务或 strict release 时并发执行 `npm install -g acpx@...` 覆盖执行端共享包。 |
| **Single-Writer 互斥与 `superseded`** | SQLite `tasks` 表内存扫表 + `BEGIN IMMEDIATE`（`Store._check_writers`, `bridge.py:349-387`） | `Store.create`、`Store.reply`、`Store._resume_intervention` 强制校验；`begin_close` / `Release.release` / `close_task` / `recover_native` 探测 `_has_conflicting_writer`（L378-387）。 | 同一 `device_key` 下若 `resource` 相同或规范化 `cwd` 相等/存在父子包含关系，活跃或 `unknown`/可恢复 `cancelled` 写任务互斥；若已结算旧任务存在冲突后继写者，先置 `resource_state='superseded'` 再关闭（成功后清除，`bridge.py:1292`）。 |
| **`release-policy.json`** | `<default-hermes-root>/plugin-data/call-cli/release-policy.json`（`release.py:124-139`） | 仅本地运维手工放置，权限须为 `0o600`、非符号链接、同 UID 所有。 | `Release.load_policy` 只读加载并校验精确 9 字段（`owner.profile == 'default'`）；源码永不生成或提交该文件。 |
| **Skill 快照暂存目录** | 协调端：`<db_dir>/skill-snapshots/<task_id>/skill-<n>/<sha256>/`（`skills.py:47, 84-90`）；<br>执行端：`<os.tmpdir()>/call-cli-skills/<task_id>/skill-<n>/<sha256>/`（`skill-stage.cjs:12-17, 47-61`） | `Store.create` 写入协调端快照（`0o700`/`0o600`）；`skills.stage` 每轮发送 SHA-256 校验后解压到执行端（`0o700`/`0o600`）。 | `skills.cleanup`（`skills.py:166-173`）在 `close` 成功释放时调用 `skill-stage.cjs` 删除目标临时目录并 `rmtree` 协调端快照目录。 |
| **ACPX 外部配置与记录库** | `~/.acpx/config.json`、`<cwd>/.acpxrc.json`、执行设备 `~/.acpx/`（`shared-prompt.cjs:23, 324-325`） | `shared-prompt.cjs` 只读配置文件；ACPX `SharedAcpRuntime` / `FileSessionStore` 与 `acpx` CLI 读写 `~/.acpx` 记录。 | Call-CLI 不修改用户全局 ACPX 配置；认证凭据仅在执行设备上由 `loadAuth` 解析，绝不经协调端透传（`shared-prompt.cjs:34-49`）。 |
| **Windows 临时配置与 COM 计划任务** | `<os.tmpdir()>/codex-ssh-<uuid>/config.json`（`0o600`）+ Task Scheduler `CodexSsh-<uuid>`（`codex-ssh.cjs:79-80, 115, 163-185`） | `codex-ssh.cjs` `parent()` 创建、`worker()` 断连兜底 `orphanCleanup` 销毁。 | 无触发器、`InteractiveToken` 最低权限临时任务，携带 256-bit loopback 认证 token；退出/超时/信号时 `DeleteTask` 并删除临时目录。 |
| **Git / Worktree 状态** | 目标 Git 仓与仓外同级 worktree 目录（`git_worktree.py`） | 串行 `converge_worktree_to_target`（L818-1125），严禁并发写同一工作区。 | 纯 Git 操作，不写 SQLite；`harvest`/`converge`/`cleanup_worktree` 全程不使用 `stash`/`reset`/`clean`/`--force` 或 `merge --abort`。 |
| **OMP 扩展易失内存状态** | `omp-extension.mjs` `bindings` Map、`pendingBindings` Map、`generation`、`track`（`cursor`, `active`, `answers`, `lastStage`, `revision`, `attentionTurns` Set, L34-122, 227-231） | OMP 进程内存中按 `(session_id, agent_id)` 隔离。 | `session_before_switch` / `branch` / `tree` / `shutdown` 触发 `detach()` 清空全部 timer 与追踪集；不提供重启后内存态持久去重。 |
| **AGY Native / Dynamic 易失内存状态** | `NativeOwner`（`workflow_identity`, `permission_decisions`, `available_commands`, `pending_drained`, `pending_retry_state`, `history_degraded`, `resumed_prompt_boundary` 等 `agy_native.py:35-63`）+ `run_native` `deferred_questions`, `response_floor`, `wake_post_tool_ids` + `agy_dynamic.py` `approved_tools`, `dialogue_boundaries` + `events.ReviewTracker` | 仅存在于活跃 `runner.py` 进程内；部分快照定期投影写入 SQLite（`native_snapshot`, `native_observation`, `native_permission_decisions`）。 | 一旦 `runner.py` 崩溃，内存态丢失，仅能通过 `settle_lost_runner` -> `release_only` 或已持久化的 `native_cleanup_receipts` 恢复。 |

---

## 3. 端到端数据流与跨语言边界 (Data Flows & Cross-Language Seams)

### 3.1 七大接入入口数据流

```mermaid
flowchart TD
    U1["1. collab.py (CLI / Python)"] --> Core["Store / Collaboration / Release"]
    U2["2. __init__.py (Hermes Plugin call_cli)"] --> NativeStore["NativeStore (Hermes state.db Lineage)"]
    NativeStore --> Core
    U3["3. omp-extension.mjs -> omp_bridge.py (call_cli_omp)"] --> Core
    U4["4. remote-client.cjs (POSIX Node SSH)"] -. "ssh -> python3 collab.py" .-> U1
    U5["5. remote-client.ps1 (Win PS SSH)"] -. "ssh base64 -> python3 collab.py" .-> U1
    U6["6. codex-ssh.cjs (Win Session 0 -> Desktop)"] == "loopback TCP + COM Task" ==> CodexCli["Windows Codex CLI (app-server / exec)"]
    U7["7. dashboard/plugin_api.py (FastAPI HTTP)"] -- "spec_from_file_location" --> ReleaseApi["Release + NativeBackend"]
    ReleaseApi --> Core
```

1. **`collab.py`（通用 POSIX / Python 入口）**：通过 `connect --runtime` 在 `clients` 表签发本地 capability UUID（`collab.py:100-107`），不具备 Hermes 宿主血缘校验；允许显式 `--timeout`（`(0, 86400]`）与 `--backend acpx|oar`（`L117-125`）；通过 `subprocess.Popen(..., start_new_session=True)` 启动 `runner.py`（`L79-85`），通过 `wait` 轮询推动待结算介入（`_advance`, `L191-198`）。
2. **`__init__.py`（Hermes 原生插件 `call_cli`）**：经 `register(ctx)` 绑定宿主环境（`L251-272`），从 `HERMES_SESSION_*` 捕获 `Origin` 与 `origin_context`（`L96, 124`），使用 `NativeStore` 启用同 profile 压缩祖先链与已结束原主路由发现；禁用模型侧 `timeout` 字段（`L74-75`）；经 `self.ctx.dispatch_tool('terminal', {'background': True, 'notify': True, 'heartbeat': 60, ...})` 调起 `runner.py`（`L220-248`），并在 `handle()` 返回时统一附加 `recovery_card`（`L61-68`）。独有 `reconcile` 动作（`L108, 189-197`）。
3. **`omp-extension.mjs` + `omp_bridge.py`（OMP 原生扩展 `call_cli_omp`）**：JS 侧用 `pi.zod` `.strict()` 注册工具，禁用 `timeout`（仅 `wait` 内部传入 `timeout=0`）；未绑定会话首次 `list`/`recovery_status` 走只读 `action: 'observe'`（不落库写 `omp_hosts`）；控制/启动类动作先走 `bind` 在 `omp_hosts` 存入 SHA-256 capability（`omp-extension.mjs:175-204`，`omp_bridge.py:34-52`）；随后按 `pollMs=1000` 串行拉起 `python3 -B omp_bridge.py` 调用 `wait(timeout=0)`，过滤后通过 `pi.sendMessage({customType: 'org.callcli.events'}, {deliverAs: 'followUp', triggerTurn: true})` 回注 OMP 会话（`omp-extension.mjs:53-122`）。
4. **`remote-client.cjs`（POSIX Node SSH 客户端）**：校验 `--host` 别名正则与绝对 `--entry`/`--db` 路径后，拉起 `ssh -n -T -o BatchMode=yes -o ConnectTimeout=8` 执行远端 `collab.py`（`remote-client.cjs:14-23`）；读取完整 JSON（上限 `4 MiB`，默认超时 `45s`、上限 `120s`）后立即杀掉本地 `ssh` 子进程并返回结果（不影响远端已派发的 `runner.py`）；异常/截断时输出 `{"error":"response_unknown","do_not_replay":true}`（`L25-46`）。
5. **`remote-client.ps1`（Windows PowerShell 原生 SSH 客户端）**：规避 Windows Codex `workspace-write` 沙箱下 Node `spawn('ssh')` 返回 `EPERM` 的限制；在客户端构造 POSIX 命令后转成 UTF-8 Base64，通过 `.NET Diagnostics.Process` 启动 `System32\OpenSSH\ssh.exe` 将 `printf %s <b64> | /usr/bin/base64 -D | /bin/sh` 送达远端 macOS 协调主机（`remote-client.ps1:23-34`）；异步读取 stdout 直至解析出非空白 JSON（`L44-46`），失败返回 `do_not_replay: true` JSON（`L58-59`）。
6. **`codex-ssh.cjs`（Windows Session 0 -> 桌面上下文执行桥）**：独立于 `collab.py` 的 Windows 执行侧入口，用于解决 OpenSSH Session 0 与 Codex 沙箱的 `0xC0000142` 冲突。`parent()` 校验唯一已登录 `explorer.exe` 桌面会话（`codex-ssh.cjs:146-161`），监听 `127.0.0.1:0`，创建 `0o600` `config.json` 与一次性 COM 计划任务 `CodexSsh-<uuid>`，拉起 `--desktop-worker` 认证后在用户桌面窗口站执行 `codex exec -` 或 `codex app-server --stdio`（`L74-223`）。
7. **`dashboard/plugin_api.py`（运维专属 HTTP 释放接口）**：暴露 `/release/prepare`、`GET /release/receipt`、`/release/reconcile`、`/release` 四条 FastAPI 路由，统一受 `late('_require_token')` 鉴权及 `default` profile 约束（`L28-39`），通过 Starlette `run_in_threadpool` 执行 `Release.reconcile`/`Release.release`，绝不接收模型工具或调用方指定的 `task_id`（`L42-81`）。

### 3.2 四大执行后端数据流

1. **`acpx_backend.py` -> `shared-prompt.cjs`（OMP / Codex / Pi / AGY `single`）**：
   - `runner.py` 认领 turn 后调用 `AcpxBackend.run`（`acpx_backend.py:201-553`）-> 持 `device_lock(SH)` -> 按需 `ensure_current`（`turn == 1` 或 `needs_session`）-> `control('new'|'show')` 获取/核验 `acpxRecordId` -> 测量实时 `acpx --version` 写入 `execution_version` -> `apply_selection` 应用并读回 model/effort -> `skills.stage` -> `transport()` 将 `{source: <shared-prompt.cjs>, options, prompt}` 经 stdin 喂给 `node -e`（本地或 SSH）-> `shared-prompt.cjs:run` 创建 `SharedAcpRuntime` 并调用 `startTurn` -> 逐行写出 `callcli.shared.event` / `callcli.shared.result` NDJSON -> `EventDecoder._shared_message` 解码与 `ReviewTracker` 600s 复核 -> `Store.finish_turn` 原子落库并由 `runner.py:publish` 输出过滤后事件。
2. **`agy.py` -> `agy_native.py` (+ `agy_dynamic.py`)（AGY `swarm` / `teamwork` / `dynamic`）**：
   - `AgyBackend.run`（`agy.py:163-176`）在 `agy_swarm=='native'` 时委托 `run_native`（`agy_native.py:2344-3669`）-> 持 `device_lock(SH)` -> `NativeOwner` 拉起 `['agy', 'acp', '--disable-telemetry', ...]` -> `initialize`（要求 `loadSession` 与 `sessionCapabilities.close`）-> `session/new` 或 `session/resume` / `session/load` -> `select()`（在单条连接上设置并读回 `model` 与 `thought_level`）-> `ensure_command_advertised`（观察 `/swarm`、`/teamwork` 或 `/run-workflow` 广告）-> `skills.stage` -> `native_input_open` + `native_prompt_begin` ->
     - 若 `agy_mode == 'dynamic'`：进入 `agy_dynamic.run_dynamic`（`agy_dynamic.py:70-658`），发送 `/run-workflow` 前台 prompt -> 校验 `run_workflow` `Script` 哈希与权限（`native-skip` 直接匹配选项；非 skip 通过 `native_permission_open` 阻塞等待宿主 `permission` 动作）-> `session/load` 对账 -> 消费串行 `dialogue`（拒绝 `blocker_interaction_seq`）-> 确认父工具终态 + 父可用答复后 `native_input_seal` -> `unload` -> `native_cleanup_commit`。
     - 若 `agy_mode in {'swarm', 'teamwork'}`：发送 `/swarm` 或 `/teamwork` brief -> 在 `while True` 观测循环中持续 `session/load(reconcile_stream=True)` 对账历史与 `pending_drained`/`pending_retry_state`（必要时降级进入 `snapshot_tolerant` + `_salvage_wire_signals`）-> 排除 `swarm` 启动/看板等待与 `teamwork` 交接响应地板（`response_floor`）-> 跟踪 `deferred_questions` 与 `question_blockers`（允许显式 `blocker_interaction_seq` 替换）-> 串行消费 `native_dialogue_claim` 队列 -> 满足终态与可用答复后 `native_input_seal` -> `unload` -> `native_cleanup_commit`。
3. **`oar_backend.py` -> `oar-bridge.mjs`（本地 AGY `backend='oar'`）**：
   - `OarBackend.run`（`oar_backend.py:100-554`）校验 `device=='local'` 与 `CALL_CLI_OAR_DIST` 完整目录 -> 登记 `oar_cleanup_owner` -> `skills.stage` -> 启动 `[node, 'oar-bridge.mjs']` -> 发送 `open`（`driver` 为 `antigravity` 或测试 `scripted`）-> 收到 `opened` 后 `native_input_open` 并发送 `prompt` -> 主循环边消费 `event` / `control` / `input_observed` / `turn_ended` / `exited`，边检测 `state=='cancelling'` 发 `abort` 或读取 `native_dialogue_claim` 发 `steer` -> turn 结束后发送 `dispose` 并等待 `sessionClosed && processExited && rc==0` 才提交 `oar_cleanup_commit`。
4. **`release.py` -> `release-backend.cjs`（严格关闭与只读对账）**：
   - Dashboard `Release` 与统一恢复入口 `close_task` / `recover_native` 在确认本地非 native exact ACPX 记录后，调用 `NativeBackend._run`（`release.py:937-1000`）-> 持 `device_lock(SH)` -> 启动 `[node, 'release-backend.cjs', 'resolve'|'probe'|'close']` 传入 `canonical(policy)` -> `release-backend.cjs` 钉死 `acpx 0.22.0` `SharedAcpRuntime`（15s 超时、无 auth），核对 `acpxRecordId`/`acpSessionId`/`cwd`/`lastRequestId` 及 `findSession` 作用域一致后执行只读探针或单次 `runtime.close` + `no-session` 二次读回验证。

### 3.3 跨语言 IPC 帧格式与传输契约汇总

| 通信边界 | 传输载体与编码 | 输入契约（Request） | 输出契约（Response / Stream） |
| :--- | :--- | :--- | :--- |
| **`omp-extension.mjs` <-> `omp_bridge.py`** | 本地 `stdin`/`stdout` 单次 JSON（`omp-extension.mjs:13-30`, `omp_bridge.py:177-206`） | `{db, action?: 'bind'\|'observe', host: {session_id, agent_id}, capability?, host_context?, args}` | `bind`: `{capability}`；`observe`/`handle`: `{task\|tasks\|events\|resource_recovery...}`；失败: `{error, message}` |
| **`remote-client.cjs` / `.ps1` -> `collab.py`** | SSH `BatchMode=yes` (`remote-client.cjs:20-23`)；PS1 另用 UTF-8 Base64 -> `/usr/bin/base64 -D \| /bin/sh` (`remote-client.ps1:25-26`) | 远端 `exec python3 <entry> --db <db> <args...>`（无 stdin 业务报文） | 单条完整 JSON（最大 `4 MiB`），超时/未闭合输出返回 `{"error":"response_unknown","do_not_replay":true}` |
| **`codex-ssh.cjs` `parent` <-> `worker`** | 本机 `127.0.0.1` loopback TCP + `config.json` (`0o600`) + 换行分隔 JSON 帧（`codex-ssh.cjs:11-31`） | 帧限制 `<=32768B`，`data` 字段为 Base64（原块 `<=16384B`）：`hello(token)` -> `go` -> `stdin(data)` -> `eof` | `stdout(data)` / `stderr(data)` / `exit(code)` |
| **`acpx_backend.py` -> `shared-prompt.cjs`** | 本地或 SSH（POSIX `shlex.join` / PS1 `-EncodedCommand` UTF-16LE Base64）+ `node -e` `stdin` JSON（`acpx_backend.py:83-130, 176-199`） | `run`: `{source, options, prompt}`；`control`: `{source, options}` | `run` 输出 NDJSON：`callcli.shared.event`（`prompt_started`, `text_delta`, `tool_call`）+ 终态 `callcli.shared.result`；`control` 输出单条 JSON + 退出码 `0/1` |
| **`agy_native.py` <-> `agy acp`** | 本地或 SSH stdio 换行分隔 **JSON-RPC 2.0**（`agy_native.py:76-267`） | `initialize`, `session/new`, `session/load`, `session/resume`, `session/set_config_option`, `session/prompt`, `session/close`, `session/cancel`（通知） | `result` / `error`（含 `-32602 Session not found`）、`session/update` 通知、`session/request_permission` 双向回调 |
| **`oar_backend.py` <-> `oar-bridge.mjs`** | 本地 `stdin`/`stdout` NDJSON 行协议（`oar_backend.py:139-195`, `oar-bridge.mjs:21-42, 461-478`） | `{op: 'open'\|'prompt'\|'steer'\|'abort'\|'dispose', ...}` | `{type: 'opened'\|'event'\|'control'\|'input_observed'\|'turn_ended'\|'exited'\|'disposed'\|'error', ...}` |
| **`skills.py` -> `skill-stage.cjs`** | 本地或 SSH `node -e` `stdin` JSON（`skills.py:108-116`） | `{source: <skill-stage.cjs>, request: {task, bundle\|op:'cleanup'}}`（origin 含文件 `base64` 内容） | `{target_path, sha256, name, files, skipped}` 或 `{}` |
| **`release.py` -> `release-backend.cjs`** | 本地子进程 `argv[2]` + `stdin` 规范 JSON（`release.py:967-968`, `release-backend.cjs:201-217`） | `operation in {'resolve', 'probe', 'close'}` + `canonical(policy)` | 单条严格 JSON（成功返回 `acp` / `proof`；失败 exit 1 返回闭集 `stage`, `reason_code` 与布尔匹配字段） |

### 3.4 跨语言退出码、超时与信号传播矩阵 (Cross-Language Exit-Code / Timeout / Signal Propagation)

| 跨语言边界 | 超时常数与时钟源 | 信号 / 进程终止传播 | 退出码契约与失败语义（`fail-closed` 映射） |
| :--- | :--- | :--- | :--- |
| **`omp-extension.mjs` <-> `omp_bridge.py`** | 子进程上限 `55000ms`（`omp-extension.mjs:15`）；轮询 `pollMs=1000`（`L33, 121`）；内部 `wait` 传 `timeout=0`（`L63`，Python 侧上限 `min(5, max(0, timeout))` `omp_bridge.py:188`）；`wait` 设 `PRAGMA busy_timeout=0`（`collab.py:31,38`），其余写操作 `15s`（`bridge.py:302,313`）。 | 超时向 `omp_bridge.py` 发 `SIGTERM`（`omp-extension.mjs:15`）；OMP 宿主 `session_before_switch` / `branch` / `tree` / `shutdown` 触发 `detach()`（`L237-245, 274`）仅清理本地 timer/内存，**不取消/不关闭远端任务**。 | `omp_bridge.py` 成功或 `wait` 遇 SQLite 锁竞争（输出 `busy: true`）返回 `0`（`omp_bridge.py:198, 202`）；其余异常输出脱敏 `{error, message}` 并返回 `1`（`L206`）；JS 仅透传 `ModelSelectionError` 明文，其余均拒绝并提示对账（`omp-extension.mjs:24-27`）。 |
| **`remote-client.cjs` / `remote-client.ps1` -> `ssh` -> `collab.py`** | SSH `ConnectTimeout=8`（`remote-client.cjs:22`, `remote-client.ps1:30`）；总传输默认 `45000ms`、合法范围 `(0, 120000]`（`remote-client.cjs:17-18`, `remote-client.ps1:12,20`）；`collab.py wait` 轮询上限 `5s` / 步长 `0.05s`（`collab.py:204,228`）。 | 收到完整 JSON（`<=4 MiB`）或超时后：`.cjs` 调 `child.kill()` 杀本地 `ssh`（`remote-client.cjs:32`）；`.ps1` 调 `$proc.Kill()` 并 `$proc.WaitForExit(1500)`（`remote-client.ps1:55`）。**断连不传导取消远端已派发 `runner.py`**（`remote-client.cjs:30-31`）。 | `collab.py` 成功或 `wait` locked 返回 `0`，其余返回 `1`（`collab.py:388,392,396`）。客户端解析到 `reply.error` 返回 `1`，正常返回 `0`；超时/截断输出 `{"error":"response_unknown","do_not_replay":true}` 退出 `1`；`.ps1` 清理失败输出 `transport_cleanup_unknown` 退出 `1`（`remote-client.ps1:58-59`）。 |
| **`codex-ssh.cjs` (`parent` <-> COM Task <-> `worker` <-> `codex`)** | 会话总预算默认 `900s`（`1..3600s`，`codex-ssh.cjs:60,70,103`）；COM Task `ExecutionTimeLimit = PT(timeout+30)S`（`L176`）；worker 认证就绪 `readyMs=15000ms`（`L102`）、单连接 `authTimer=1000ms`（`L85`）；stdin 写入卡顿 `stallMs=15000ms`（`L45`）；`runPS` 超时 `10000ms`（`L197`）。 | `parent` 捕获 `SIGINT`/`SIGTERM`（`L99-100`），调用 COM `$t.Stop(0)` + `$f.DeleteTask` 并删 `codex-ssh-*` 临时目录（`L123-143`）；`worker` 失败时先删 Task 再执行 `taskkill.exe /PID <pid> /T /F` 清理整棵进程树（`L206-218`）。 | 正常透传子进程 `exit` 码（`0..4294967295` `L17, 92`）；任意传输/认证/清理失败抛 `DO_NOT_REPLAY: ...` 并退出 `1`（`L55, 119, 123, 224`），防止调用端盲目重放。 |
| **`__init__.py` / `collab.py` -> `runner.py`** | Hermes `terminal` 工具：`heartbeat=60s`，有显式 `timeout` 时置 `timeout = task['timeout'] + 180`（`__init__.py:235-237`）；CLI `collab.py` 完全脱离后台拉起，无父超时（`collab.py:79-85`）。 | 独立会话进程（`start_new_session=True` `collab.py:85`），不被宿主或 SSH 断连杀掉；若 runner 意外死亡（`PID` 丢失/僵尸/复用），须经 `settle_lost_runner`（`release.py:405-591`）+ `recovery._read_ps_row`（`timeout=5s`, `recovery.py:292`）证明后围栏转 `unknown`。 | `runner.py:99,107`：`result.state in {'completed', 'waiting_reply', 'cancelled'}` 退出 `0`；`unknown` 或未捕获后端异常落库 `unknown` 退出 `1`。 |
| **`acpx_backend.py` -> `shared-prompt.cjs` (`acpx/runtime`)** | 无显式预算时 `STARTUP_TIMEOUT=120s`（`acpx_backend.py:22,374`）；有预算时总截止 `task['timeout']+90s`（`L373`，同时向 `shared-prompt.cjs` 传 `timeoutMs=timeout*1000` `L183`）；600s 复核（`L23,376`）；`control()`：`20s`（默认/`cancel`）、`60s`（`new`/`model`/`effort`）、`30s`（`mode`）；`acpx --version` `20s`（`L270`）；取消结算等待 `25s`（`L442`）；`TRANSPORT_CLEANUP_TIMEOUT=2s`（`L24`）；JS `npm root -g` `15s`（`shared-prompt.cjs:11`）、`watchedAuth` `1s`（`L115`）。 | 检测到 `cancelling`/超期时先发 `control(task, 'cancel', timeout=20)`（`acpx_backend.py:423`）；若清理超时或写入阻塞，调 `stop_transport()` 仅向直接子进程发 `proc.terminate()`（`2s`）-> `proc.kill()`（`2s`），绝不杀进程组（`L212-218`）；`shared-prompt.cjs:261` 的 `runtime.shutdown()` 仅分离客户端不取消已受理远端工作。 | `shared-prompt.cjs:249,263,493`：仅当 `completed/end_turn` 或 `cancelled/cancelled` 且 `shutdown()` 无误时退出 `0`，否则输出诊断帧并退出 `1`；`acpx_backend.py:483-538` 任一非 `0` 退出、缺 `callcli.shared.result`、缺有效 `final_answer` 或未结算均强制转 `TurnResult('unknown', ...)`。 |
| **`agy_native.py` (+ `agy_dynamic.py`) <-> `agy acp`** | 无任务总截止（`session/prompt` `timeout=None`, `agy_native.py:2706,3328`）；普通 RPC `60s`（`L88`）；`COMMAND_ADVERTISE_COLD_TIMEOUT=2.0s` / `SETTLE=0.5s`（`L23-24`）；`request()` 内取消结算 `25s`（`L150`）；600s `review`（`L2693`, `agy_dynamic.py:75`）；Dynamic/Native 权限人工审批等待从 RPC 通信超时中实时扣除（`agy_native.py:177-178`）。 | 单次通知 `session/cancel`（`request_cancel_sent` 防重放 `L80-86`）；`unload` 调用 `session/close` + 负向读回 `-32602`（`L617-628`）；`NativeOwner.stop`：正常 `force=True`（等 `2s` -> `terminate()` -> `kill()`）；`unknown`/未证取消/异常退出强制 `force=False`（仅关 stdio，不强杀以防破坏未知后代，`L630-665, 3658-3664`）。 | `agy acp` 若非正常关闭 stdio 或 RPC 返回 error（除合法 `session_not_found` 关闭读回），抛 `ProtocolError`/`OSError` 并以 `TurnResult('unknown', None, None)` 保留 HOLD（`L3595-3650`）；`force=False` 记录 `native_owner_exit.kind`（`natural` vs `stdio-closed-exit-unverified`）。 |
| **`oar_backend.py` <-> `oar-bridge.mjs`** | `OPEN_TIMEOUT_SECONDS=30.0s`（`oar_backend.py:29,272`）；`POLL_INTERVAL_SECONDS=0.05s`（`L31`）；`DISPOSE_TIMEOUT_SECONDS=5.0s`（`L30,215,237`）；`CALL_CLI_OAR_POST_TURN_GRACE_MS` 默认 `0ms`（`L355`）；JS stdout 退出刷新保护 `500ms`（`oar-bridge.mjs:32`）。 | 取消发 `{op: 'abort'}`（`oar_backend.py:483`）；结束发 `{op: 'dispose'}`（`L214`）并等 `5s`，超时则 `proc.wait(5s)` -> `terminate(2s)` -> `kill(2s)`（`L237-244`）；桥进程 stdin EOF 也自动触发 `session.dispose()`（`oar-bridge.mjs:474-478`）。 | 必须同时观测 `disposed.sessionClosed === true && disposed.processExited === true && rc == 0` 才写入 `oar_cleanup_commit` 并允许返回 `completed`/`cancelled`（`oar_backend.py:515-552`）；否则（含 `steer` 拒收/非正常退出）一概回落 `TurnResult('unknown', rc, ...)`。 |
| **`release.py` -> `release-backend.cjs`** | 子进程超时 `45s`（`release.py:968`）；JS `SharedAcpRuntime` `timeoutMs=15000ms`（`release-backend.cjs:92`）；`npm root -g` `15000ms`（`shared-prompt.cjs:11`）；Dashboard `prepare` nonce 有效期 `120s`（`release.py:183`）。 | 持 `device_lock(SH)` 执行（`release.py:965`）；子进程超时抛 `BackendFailure('timeout', 'backend_timeout')`，保留 SQL `release_fences` 为 `unknown`/HOLD（`L261-268, 969-971`）。 | `0` = 返回严格 `acp` / `close` / `probe` 证明；`1` = 返回闭集诊断 `{stage, reason_code, match字段}` 映射到 `BackendFailure`（`L982-999`），绝不重试不确定外部 `close`。 |
| **`skills.py` / `updates.py` / `transport.py` 辅助工具** | `skills.target_request`：`60s`（`skills.py:113`）；`updates.ensure_current`：查询 `30s` / `npm install -g --ignore-scripts` `120s`（`updates.py:54,79`）；`transport.device_identity`：`ssh -G` `10s`（`transport.py:56`）。 | 无后台残留进程；`ensure_current` 以非阻塞 `LOCK_EX \| LOCK_NB` 抢锁失败立即退让为 shared 观察或 `deferred_busy`（`updates.py:27-30, 57, 68`）。 | `skills` 非 0 退出：`required` 阻塞启动并报 `RuntimeError`，`optional`/`reference` 标记 `available=False` 继续（`skills.py:139-145`）；`updates` 升级失败抛 `RuntimeError` 阻断启动（`updates.py:85-86`），查询失败降级为 `check_failed_using_existing`（`L87`）。 |

---

## 4. 重复实现 vs 有意保留的不同语义（明确分列）

### 表 A：重复实现 / 候选归一（Duplicated Implementations — 应在演进切片中收敛）

| 重复类别 | 现有重复落点（精确 `file:line`） | 漂移风险与负面影响 | 候选归一切片 |
| :--- | :--- | :--- | :--- |
| **1. 双模式包内/脚本导入样板** | `backends.py:10-15,46-49`；`acpx_backend.py:11-20,202-205,220-223`；`agy.py:7-10,165-183`；`agy_native.py:11-20,101-104,270-273,1723-1734,2345-2358,2623-2626`；`agy_dynamic.py:7-42`；`native_continuity.py:14-17`；`oar_backend.py:18-27,101-104`；`release.py:13-18,942-945,959-962`；`runner.py:6-17,39-42`；`skills.py:104-107`；`updates.py:10-13`；`bridge.py:341-344,1331-1334,1347-1350`（对比 `collab.py:14-17` 与 `omp_bridge.py:8-10` 仅绝对导入） | 30+ 处重复 `try/except ImportError` 模板，且导致 `collab.py`、`omp_bridge.py` 无法以包模块路径导入，并掩盖真实循环导入错误。 | [`S02`](backlog.md#s02lowinternal-package-bootstrap--import-seam-cleanup-contractspy) |
| **2. 三份公开任务投影 (`Public Projection`)** | `collab._public_task`（`collab.py:51-56` 及 `status`/`list`/`release_only` 拼装 L146-160, 260-261）；`__init__.Coordinator.public`（`__init__.py:207-218`）；`omp_bridge.HostBridge.public`（`omp_bridge.py:54-72`） | 敏感字段剥离集合不一致（`_public_task` 仅剔除 `'native_snapshot'`；`Coordinator.public` 剔除 3 个键；`HostBridge.public` 剔除 5 个键并掩码 `runner_loss.actor` 与 `close_receipt`），未来新增内部字段极易在某一入口漏脱敏。 | [`S03`](backlog.md#s03low-mediumunified-public-projection--closed-set-redaction-module) |
| **3. 跨语言重复的事件投递过滤策略** | Python：`events.py:5-26, 209-267`（`ROUTINE_DIAGNOSTIC_REASONS`、`SUPPRESSED_SETUP_KINDS`、`TERMINAL_EVENT_KINDS`、`classify_event_delivery`），由 `runner.py:47-58` 消费；<br>JS：`omp-extension.mjs:7-9, 66-81`（`terminal`、`visible`、`routineDiagnosticReasons` 与内联 `events.filter`）。 | 常量集合与抑制条件（如 `quiet_notice`、连续重复 `stage`、`attention_required`、常规 `diagnostic`）在 Python 与 MJS 双端手动同步，修改一端极易与另一端漂移。 | [`S04`](backlog.md#s04low-mediumshared-event-delivery-policy--golden-cross-language-spec) |
| **4. 四端入口动作与参数 Schema 校验** | `__init__.py:16-51, 71-128`（`SCHEMA` + `_handle` 手工互斥校验）；`collab.py:285-386`（`argparse` + `Collaboration` 方法校验）；`omp_bridge.py:74-131`（`allowed` 字段字典 + 手工类型判断）；`omp-extension.mjs:4-6, 125-174, 253-270`（`actions`/`fields` Set + `execute` 校验 + `pi.zod`）。 | 新增字段或动作（如 `question_ids`、`blocker_interaction_seq`、`recovery_status`）需同步改写 4 处白名单和几十行重复的互斥分支判断，报错文案和布尔/整型检查细节易出现细微偏差。 | [`S05`](backlog.md#s05mediumunified-ingress-actionparameter-schema--validator) |
| **5. 重复的 SSH `PATH` / 参数引用与 ACPX 工具链解析** | SSH 拼接与宿主正则：`transport.py:31-41`、`remote-client.cjs:14-22`、`remote-client.ps1:6-10, 19-30`；<br>ACPX 工具链及 argv 覆盖：`transport.py:7-17`（`local_toolchain_env`）、`release.py:941-958`、`shared-prompt.cjs:8-18`（`npm root -g`）、`release-backend.cjs:37-89`（`AGENT_SCOPES`/`AGENT_DEFAULT_ARGVS`）、`acpx_backend.py:54-63`。 | 远端默认 `PATH`（`/opt/homebrew/bin:$HOME/.local/bin:$HOME/.bun/bin:$PATH`）和 POSIX 单引号转义在三端重复编写；`omp`/`agy` 的默认 `agentArgv` 在 Python 与 JS `release-backend.cjs` 硬编码两份。 | [`S06`](backlog.md#s06mediumtransport--acpx-toolchainargv-seam-consolidation) |
| **6. `agy_native.py` 内部 `snapshot` / `snapshot_tolerant` 与双轨对账逻辑** | `snapshot`（`agy_native.py:822-855`）vs `snapshot_tolerant`（L858-920）；`_reconcile_drained_tools`（L1362-1431）vs `_check_degraded_drained_tools`（L2157-2239）；`_is_usable_answer_line` 与 `live_wire_answers_by_seq` 跟踪在 `agy_native.py:2563-2569, 2635-2689` 与 `agy_dynamic.py:80-86, 150-207` 重复实现。 | ~400 行高度相似的协议树合并、工具状态单调检查与答案段落恢复逻辑分散在两个超大循环中，维护与回归验证成本极高。 | [`S08`](backlog.md#s08medium-highagy_nativepy-3669-loc-internal-deep-module-decomposition) |

### 表 B：有意保留的不同语义（Intentional Distinct Semantics — 禁止强行合并）

| 语义边界 | 各自精确落点（`file:line`） | 本质差异与禁止合并的理由（含 `core-requirements.md` 引用） |
| :--- | :--- | :--- |
| **1. `dialogue` vs `intervene`** | `dialogue`：`bridge.py:601-715`、`agy_native.py:3277-3388`、`agy_dynamic.py:611-619`、`oar_backend.py:485-501`；<br>`intervene`：`bridge.py:1143-1215`、`__init__.py:148-158`、`collab.py:172-177` | `dialogue` 仅限活跃绑定同 owner 同 turn 内输入（`interaction_seq` 递增，不换 turn/controller）；`intervene` 为 `cancel + resume`（推进 `turn + 1` 并派新 runner，允许 ended-controller 接管）。无输入通道时须显式拒绝，禁止将 `intervene` 静默改义为 `dialogue`（见 [控制动作与协调责任](../../skill/references/core-requirements.md#控制动作与协调责任), L19-21）。 |
| **2. `steer` (OAR) vs `queue` (AGY Native) vs `cancel+resume` (`intervene`) vs 不支持 (ACPX)** | OAR `steer`：`oar_backend.py:484-501`、`oar-bridge.mjs:381-416`；<br>AGY native `dialogue` 排队：`agy_native.py:3277-3388`、`agy_dynamic.py:590, 611-619`；<br>ACPX `intervene`：`acpx_backend.py:420-425` + `bridge.py:1198-1200` | OAR 是运行中真热引导（不支持时返回 `rejected/unsupported`）；AGY native 是前台 `session/prompt` 返回后的同 turn 串行排队；ACPX 必须经取消结算后重启新 turn。三者送达时机与副作用完全不同，禁止虚假宣称无损热 `steer`（见 [core-requirements.md](../../skill/references/core-requirements.md), L9）。 |
| **3. 五种收尾/恢复动作语义边界** | `close`：`release.py:598-743`；<br>`reconcile`：`release.py:748-921`、`dashboard/plugin_api.py:57-66`；<br>`settle_lost_runner`：`release.py:405-591`；<br>`release_only` (`abandon=False`)：`release.py:748-921`；<br>`release_only(abandon=True)`：`release.py:773-780, 337-391` | `close` 针对已结算任务并转 unknown 为只读探针；`reconcile` 纯只读 `probe` 绝不外部 `close`；`settle_lost_runner`（Step 1）证明 runner 失活并围栏 turn 为 `unknown`/HOLD 且**保留写锁**；严格 `release_only` 仅限本地非 native exact ACPX record 证明关闭；`abandon=True` 则走未启动 standalone 队列定点取消或有风险说明的资源强制放弃（`arbitraryDetachedDescendantsProven=False`）。禁止自动降级或合并（见 [写占用恢复合同](../../skill/references/core-requirements.md#写占用恢复合同), L120-130）。 |
| **4. 三种调用者身份与授权域** | Hermes native：`__init__.py:96, 251-267` + `native_continuity.py:35-205`；<br>OMP host：`omp-extension.mjs:37-44, 187-203` + `omp_bridge.py:28-52`；<br>CLI standalone：`collab.py:3, 100-107, 273-282` | Hermes 依赖宿主真实 `HERMES_SESSION_*` 与 `state.db` 32 跳压缩血缘（`_compression_ancestor`）；OMP 依赖宿主不可伪造 `{session_id, agent_id}` 绑定 SHA-256 capability 及 `observe` 只读通道；CLI `connect --runtime` 仅是本地未认证 capability handle，受 `_release_authorized` 与 `_retire_unlaunched_queue` 严格限制（见 [core-requirements.md](../../skill/references/core-requirements.md), L7）。 |
| **5. AGY 四种执行模式与协调协议** | `single`：`backends.py:115-169` + `acpx_backend.py`；<br>`swarm`：`agy_native.py:1843-1935, 2741-2763`；<br>`teamwork`：`agy_native.py:668, 2738-2740, 3408-3409`；<br>`dynamic`：`agy_dynamic.py:57-60, 70-658` | `single` 走 ACPX Shared Runtime；`swarm` 识别 `/swarm` 与 `post_message`/`swarm_wait` 过滤暂态看板回执；`teamwork` 将 `invoke_subagent`/`send_message`/`ask_question` 排除出最终结果地板；`dynamic` 走 `/run-workflow` 并强制校验 `Script` SHA-256、`native-skip`/单次审批，且在 `_dynamic_dialogue_body` (`agy_dynamic.py:57-60`) **显式拒绝 `blocker_interaction_seq`**（见 [AGY 原生模式与薄桥边界](../../skill/references/core-requirements.md#agy-原生模式与薄桥边界) 与 [Dynamic 源码接入候选](../../skill/references/core-requirements.md#dynamic-源码接入候选), L54-95）。 |
| **6. 三种工具链定位策略 (`local_toolchain_bin` vs 远端 vs 默认 `PATH`)** | `local_toolchain_env`：`transport.py:7-17`、`__init__.py:223-227`、`release.py:941-951`；<br>远端 SSH PATH：`transport.py:40`、`remote-client.cjs:20`、`remote-client.ps1:23`；<br>继承 PATH：`release.py:952-958`、`collab.py:76-85` | `local_toolchain_bin` 仅用于本机 Hermes 插件严格锁定 `node/npm/acpx` 同目录且禁止回退搜索；远端设备保持固定 POSIX 工具路径前缀且不受控制端配置覆盖；Standalone 与 Dashboard `NativeBackend()` 沿用各自继承 `PATH`（见 `docs/integrations.md:67-76` 与 [integrations.md#运行时依赖闭包](../integrations.md#运行时依赖闭包) `docs/integrations.md:182-194`）。 |

### 4.3 演化前后接缝迁移映射表 (Before -> Slice -> After Seam Transition)

下表将表 A 全部 6 类重复实现与第 1.4 节 `C1`–`C5` 循环依赖（即静态 AST 盘点中的 `SCC-1: ['bridge', 'release']` 与 `SCC-2: ['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']`）直接映射至 [backlog.md](backlog.md#b-按风险排序的迭代切片任务池s01s10与并行-wave-dag) 中的具体切片 `S01`–`S10`，并明确 `S06` 与 `S09` 对 `release.py` 的无冲突写面边界：

> **SCC 切片准入口径**：`SCC-1` 与 `SCC-2` 在本映射表中仅作**人工核查优先级（`人工核查优先级`）与边界验证索引**——所有闭环回边均为函数内惰性导入或定义后模块级导入，**非启动死循环**，亦**不自动作为本批改动范围**；仅当对应切片 `S02` / `S08` / `S09` 按需批准启动时才执行解环。

| 迁移对象（表 A 重复项 / 循环 `C1`–`C5`） | 基线现状（Before，`b4bcca2`） | 执行切片 | 目标深模块 / 接缝形态（After） | 保留边界 / 门控说明 |
| :--- | :--- | :--- | :--- | :--- |
| **契约漂移与离线门禁缺失** | `SECURITY.md:7` 仍写旧 `approve-all` 默认；动作/字段集无跨入口自动化 parity 门禁。 | [`S01`](backlog.md#s01lowcontract--doc-parity-baseline--drift-gate) | 对齐 `SECURITY.md` 与 `b4bcca2` `native-skip`/`skip-permissions` 默认；新增 `test_contract_parity.py` 校验 4 入口与文档链接。 | 纯文档 + 静态门禁，零运行时写；`.github/workflows` 受 [`D6`](backlog.md#c-重大决策待确认d1d6) 门控。 |
| **循环 `C1` (`backends` <-> `acpx_backend`)、`C2` (`backends` <-> `agy`)、`C3` (`backends` <-> `oar_backend`) & 表 A #1 双模式导入样板** | `TurnResult`/`ModelSelectionError` 驻留在 `backends.py:18-23,72-73`；`AgyBackend.run/control` (`agy.py:166,181`) 回导 `backend_for`；30+ 处 `try/except ImportError`。 | [`S02`](backlog.md#s02lowinternal-package-bootstrap--import-seam-cleanup-contractspy) | 抽离零内部依赖的纯契约模块 `contracts.py`（承载 `TurnResult`/`ModelSelectionError`/`Backend` 协议）；`backends.backend_for` 直接路由 `(agent, backend)`；保留 `backends.*` 兼容 re-export 与 `dashboard/plugin_api.py` 单文件 `importlib` 加载。 | 与 `S01` 文件写面零重叠（Wave 1 并行）。 |
| **表 A #2 三份公开任务投影** | `collab._public_task` (`collab.py:51-56`)、`__init__.Coordinator.public` (`__init__.py:207-218`)、`omp_bridge.HostBridge.public` (`omp_bridge.py:54-72`) 脱敏字段集合不一致。 | [`S03`](backlog.md#s03low-mediumunified-public-projection--closed-set-redaction-module) | 沉淀纯函数 `projection.py`，按 `surface` 参数（`'hermes-native'`/`'standalone'`/`'omp-extension'`）统一执行字段剥离、`build_runtime_links` 与闭集脱敏；各入口退化为薄委托。 | 保留 3 宿主对外 JSON 键名及 V1 缺字段兼容；与 `S04` 并行（Wave 2）。 |
| **表 A #3 跨语言重复事件投递过滤** | Python `events.py:217-267` + `runner.py:47-58` 与 JS `omp-extension.mjs:7-9,66-81` 各自硬编码事件降噪规则。 | [`S04`](backlog.md#s04low-mediumshared-event-delivery-policy--golden-cross-language-spec) | 新增 `fixtures/delivery_policy_golden.json` 作为跨语言唯一规范真源，`events.py` 导出共享分类语义，`runner.py` 与 `omp-extension.mjs` 双端测试共同消费验证。 | `Store.events` SQLite 100% 全量原始落库保持不变；与 `S03` 并行（Wave 2）。 |
| **表 A #4 四端入口动作/参数 Schema 校验** | `__init__.py:16-128`、`collab.py:285-386`、`omp_bridge.py:74-131`、`omp-extension.mjs:4-6,125-174,253-270` 各自手写白名单与互斥检查。 | [`S05`](backlog.md#s05mediumunified-ingress-actionparameter-schema--validator) | 新增 `ingress_schema.py` + `fixtures/ingress_schema_golden.json` 单源定义动作矩阵、入口差异（`timeout`/`reconcile`/`observe`）与参数互斥校验（`validate_ingress_args` + `build_hermes_schema`）。 | 100% 保持 CLI `--timeout`、Hermes/OMP 拒收 `timeout` 与 `ModelSelectionError` 透传；与 `S06` 并行（Wave 3）。 |
| **表 A #5 SSH `PATH` / 转义与 ACPX 工具链解析** | `transport.py:7-17,31-41`、`updates.py:53-56`、`release.py:941-958`、`shared-prompt.cjs:8-18,334-346`、`release-backend.cjs:37-89`、`remote-client.cjs:14-22`、`remote-client.ps1:6-30` 分散拼接环境与 `agentRegistry`。 | [`S06`](backlog.md#s06mediumtransport--acpx-toolchainargv-seam-consolidation) | **明确切分写面**：`S06` 在 `transport.py` 抽统一工具链解析 Seam（供 `updates.py` 立即复用）并在 `shared-prompt.cjs` 抽共享 `agentRegistry` 工厂供 `release-backend.cjs` 复用，同时以 Golden Spec 对齐 `.py`/`.cjs`/`.ps1` SSH `PATH` 与错误包络（**`S06` 不触碰 `release.py`**）。 | `release.py` 接线到统一工具链 Seam 留给 `S09`，确保 Wave 3 (`S05` ∥ `S06`) 与 Wave 5 (`S08` ∥ `S09`) 写面严格不重叠。 |
| **测试双倍计数与私有 `_` 符号耦合** | `test_review_findings.py:8,26` 继承父类重复计数；多测试文件互导且直连 `_AGY_ALIASES` / `_runner_inactive` / `_save` / `NativeOwner._callback`。 | [`S07`](backlog.md#s07mediumtest-suite-re-anchoring-to-public-module-interfaces-replace-dont-layer) | 公共夹具下沉至 `fixtures/`，淘汰跨文件继承与私有 `_` 符号绑定，将测试重锚至公开接口，在 `S08`/`S09` 前建立防脆弱回归基线。 | 独占 Wave 4；不改任何生产代码，不丢失既有回归行为覆盖。 |
| **循环 `C4` (`agy` <-> `agy_native` <-> `agy_dynamic`) & 表 A #6 内部重复记账** | 3,669 行 `agy_native.py` 混杂 5 个子域；`agy_dynamic.py:8-42` 静态导入 18 个 `_` 私有函数；`snapshot` vs `snapshot_tolerant` 及 live/degraded 答案跟踪重复；局部手写 600s review（`agy_native.py:2689-2698`）。 | [`S08`](backlog.md#s08medium-highagy_nativepy-3669-loc-internal-deep-module-decomposition) | `agy_native.py` 内部拆为 `agy_native_rpc` / `agy_native_reconcile` / `agy_native_swarm` / `agy_native_lifecycle` 四个深子模块；合并 `build_snapshot(..., tolerant=...)` 并复用 `events.ReviewTracker`；`agy_dynamic.py` 消除全部 `_` 私有导入与重复降级循环。 | 对外保持 `run_native` / `NativeOwner` / `ProtocolError` 签名与 `Store.native_*` 契约冻结；与 `S09` 在 Wave 5 并行。 |
| **循环 `C5` (`bridge` <-> `release`)、`release.py` 工具链接线与跨层私有耦合** | `bridge._finish_turn:1348` 回导 `release.release_resources`；`release.py` 构造 `_ExistingStore(Store)` 调用 `Store._owned`/`_save` 并导入 `recovery._*`；`release.py:941-958` 独立拼 PATH；`native_continuity.py` 覆写 `Store` `_` 私有钩子。 | [`S09`](backlog.md#s09highstore--recovery-state-machine-separation-bridgepy--releasepy--recoverypy) | 抽离围栏/存储原语至内部 `fences.py` 打破 `bridge <-> release` 循环；`native_continuity.py` 改用显式 `PrincipalPolicy` Port；`recovery` 私有判定升级为公开接口；**`release.NativeBackend` 接线复用 `S06` 在 `transport.py` 提供的工具链 Seam**（与 `AcpxReleaseBackend` + `NativeBackend` 兼容别名保持一致）。 | 100% 保留 `tasks.sqlite3` V1/V2 记录与触发器兼容、`dashboard/plugin_api.py` 零初始化只读契约与 `Store.native_*` 签名；禁止自动迁移生产 DB。 |
| **进程 Seam `P1`–`P3` 与受决策门控 (`D1`–`D6`) 遗留路径** | `runner.py` 独立进程 (`P1`)、`omp-extension.mjs` 跨语言桥 (`P2`)、`plugin_api.py` 文件加载 (`P3`) 属架构设计边界；`oar-bridge.mjs` 内嵌 `buildScriptedTurnHandler`、`models.cjs` 17 行薄壳、`compat/hermes-silence/`、V1 SQLite 兼容与 `agy_swarm` 双字段受未决决策制约。 | [`S10`](backlog.md#s10high--gate-controlledexecution-runtime-convergence--legacy-retirement-gate) | 保留 `P1`–`P3` 进程边界；仅在对应决策 [`D1`–`D6`](backlog.md#c-重大决策待确认d1d6) 书面批准后，分批从 `oar-bridge.mjs` 剥离测试桩至 `fixtures/`、按需收拢 `models.cjs` 或依据 `README.md` 门控退场 `compat/hermes-silence/`。 | 独占 Wave 6（`S08`+`S09` 后置且受 `D1`–`D6` 门控）；未获书面批准前严禁删除任何遗留兼容路径。 |
