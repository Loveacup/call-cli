# Call CLI 架构规范（OCS 分支唯一架构入口）

> **基线标识**：分支 `architecture/ocs` · Git 基线 `b4bcca2`（`141` 个追踪文件：`16` 协调核心与入口适配 + `15` 执行后端与跨语言桥 + `8` 兼容补丁与根配置 + `36` 技能规范与文档资产 + `66` 测试与测试夹具；`50,624` 行） · 架构词汇遵循 `codebase-design`（`Module`/模块、`Interface`/接口、`Seam`/接缝、`Adapter`/适配器、`Depth`/深度、`Leverage`/杠杆、`Locality`/局部性）。
>
> **正本原则**：行为规则唯一维护正本仍为 [skill/references/core-requirements.md](../skill/references/core-requirements.md)；本文档与配套文档**绝不复制粘贴正本规则**，而是给出系统结构、`Seam` 划分、源码坐标与演进切片，需要行为细节时以章节/锚点精确回指正本。

## 1. 架构文档导航中心

| 文档 | 职责 | 定位 |
| --- | --- | --- |
| 本文件（`docs/ARCHITECTURE.md`） | 唯一架构入口、Day-1 洁净目标架构、基线与运行态边界、12 维度全覆盖规范、`D1`–`D6` 与 `S01`–`S10` 总览 | [ARCHITECTURE.md](ARCHITECTURE.md) |
| 全量文件清单 | `b4bcca2` 全部 141 个追踪文件的分层、行数、对外接口、真实调用方与 Day-1 处置映射 | [architecture/file-inventory.md](architecture/file-inventory.md) |
| 依赖矩阵与端到端数据流 | 运行时导入耦合、环形导入、跨语言边界及 7 条端到端状态/事件流 | [architecture/dependencies-and-flows.md](architecture/dependencies-and-flows.md) |
| 删留矩阵与演进切片池 | Deletion Test 去留表、风险排序波次切片 `S01`–`S10`（含 7 项必填字段）与待确认决策 `D1`–`D6` | [architecture/backlog.md](architecture/backlog.md) |
| 进度与验证门禁 | `v0.1`/`v1.0` 里程碑、基线核验实测记录与 ONS 独立审查就绪清单 | [architecture/progress.md](architecture/progress.md) |
| 独立复审台账 | Round 1 候选隔离提交（`9d3050d`、`b26d3b3`）与 `ONS` Batch 1 候选（`b4bcca2..6843cd9`，含 `9f773f3`）的独立复审 **PASS** 结论、三层干净 `HOME` 基线对账及残余边界 | [independent-reviews.md](architecture/independent-reviews.md) |
| 架构决策记录（ADR） | 5 项高成本/反直觉决策的上下文、备选权衡与下游后果 | [adr/README.md](adr/README.md) |
| 上下游正本与指南 | 行为规范正本、当前目标、离线/实测记录与使用手册 | [core-requirements.md](../skill/references/core-requirements.md) · [VERIFICATION.md](../VERIFICATION.md) · [ROADMAP.md](../ROADMAP.md) · [integrations.md](integrations.md) · [usage.md](usage.md) · [configuration.md](configuration.md) |

---

## 2. Day-1 Clean-Slate 目标架构（Deep-Module Architecture）

基于 `b4bcca2` 的真实能力与契约，洁净重设计将现有混杂在入口层、`bridge.py`、`agy_native.py` 与 `release.py` 中的逻辑收口为三层**深模块（Deep Modules）**与两道显式**接缝（Seams）**，完整保留 100% 现役功能、SQLite V1/V2 历史数据兼容性及全部 7 类宿主外部契约：

```mermaid
flowchart LR
  subgraph H["7 类宿主外部契约（Ingress Adapter Seam）"]
    H1["collab.py (CLI / Python)"]
    H2["__init__.py (Hermes call_cli + NativeStore)"]
    H3["dashboard/plugin_api.py (FastAPI 释放路由)"]
    H4["omp-extension.mjs + omp_bridge.py (OMP RPC)"]
    H5["remote-client.cjs / remote-client.ps1 (SSH 薄客户端)"]
    H6["codex-ssh.cjs (Windows 桌面代理)"]
    H7["git_worktree.py (可选仓外 worktree 薄辅助)"]
  end

  subgraph C["Coordination & Reservation Core（单 POSIX 主机无守护核心）"]
    C1["contracts.py / 统一动作与参数校验"]
    C2["projection.py / 统一闭集投影与脱敏"]
    C3["Store & TurnStateMachine (SQLite + 单 writer 互斥)"]
    C4["events.py (EventDecoder + classify_event_delivery + ReviewTracker)"]
    C5["runner.py (Claimed-Turn 短命调度桥)"]
    C6["recovery.py & release.py (Liveness + 持久 SQLite Fence)"]
  end

  subgraph E["Execution & Recovery Adapter Seam（backends.py 注册接缝）"]
    E1["AcpxBackend -> shared-prompt.cjs / release-backend.cjs / models.cjs"]
    E2["AgyBackend -> agy_native.py (NativeOwner) + agy_dynamic.py"]
    E3["OarBackend -> oar-bridge.mjs (@botiverse/oar)"]
    E4["transport.py / updates.py / skills.py + skill-stage.cjs"]
  end

  H1 --> C1
  H2 --> C1
  H3 --> C6
  H4 --> C1
  H5 --> H1
  H6 --> E1
  H7 -. "经 cwd 传入" .-> C3

  C1 --> C3
  C3 --> C2
  C3 --> C5
  C4 --> C5
  C5 --> E
  C6 --> E1
  C3 <--> C6
```

### 三层模块与接缝职责

1. **Ingress Adapter Seam（入口适配器接缝，保留 7 类外部契约）**：
   - 各自负责宿主身份捕获与投递机制，不重复实现参数校验、字段脱敏或投递降噪策略：
     1. **Standalone CLI / Python 库**（`collab.py:59-403`）：`Collaboration` + `main()`，`clients` 表局部能力句柄（`Origin('standalone', ...)`）。
     2. **Hermes 原生插件**（`__init__.py:54-272` + `native_continuity.py:28-222`）：`Coordinator` + `register(ctx)` + `NativeStore`，绑定 `HERMES_SESSION_*` 环境变量与只读 `state.db` schema 32 压缩/关闭谱系。
     3. **Hermes Operator Dashboard**（`dashboard/plugin_api.py:1-81` + `dashboard/manifest.json:1-8`）：FastAPI `APIRouter`（`/api/plugins/call-cli/release/*`），经 `late('_require_token')` 鉴权并动态加载 `release.py`（`Release` / `NativeBackend`）。
     4. **OMP 实验性 RPC 扩展**（`omp-extension.mjs:1-275` + `omp_bridge.py:13-215`）：`call_cli_omp` 工具注册、1 秒非重叠 `wait` 轮询、`sendMessage` followUp 投递与 `omp_hosts` SHA-256 能力哈希绑定。
     5. **跨设备 SSH 薄客户端**（`remote-client.cjs:1-47`、`remote-client.ps1:1-62`）：无守护进程单次 SSH 透传至协调主机 `collab.py`，支持 macOS `/usr/bin/base64 -D` 对齐 Windows PowerShell 参数保真。
     6. **Windows Codex 桌面代理**（`codex-ssh.cjs:1-225`）：仅在本地 `127.0.0.1` 临时 socket + 一次性 Task Scheduler 上下文中为 Codex `app-server`/`exec -` 提供已登录桌面上下文，解决 Session 0 `0xC0000142`（`CODEX_SSH.md:5`）。
     7. **可选透明 Worktree 薄辅助**（`git_worktree.py:18-1262`）：纯标准库 Git 仓外同级目录原语，独立于 `Store` 写锁与工具 Schema，由协调者按需准备 `cwd`。
2. **Coordination & Reservation Core（协调与占位核心）**：
   - 无常驻守护进程（daemonless），依托带 `fcntl` 的单 POSIX 主机与单一 SQLite 数据库（默认 `~/.hermes/plugin-data/call-cli/tasks.sqlite3`）。
   - 核心深模块隐藏任务归属/移交（`Origin` / `controller` / `control_epoch`）、单 writer 目录/资源锁（`Store._check_writers`）、不可变技能快照引用（`skills.py`）、回合推进（`turn` / `launch_id`）、原子事件日志（`Store.events`）、去噪投递策略（`events.classify_event_delivery` + `ReviewTracker`）、以及 fail-closed 恢复与持久 SQLite 围栏（`TurnFence` / `Release` / `recovery.py`）。
3. **Execution & Recovery Adapter Seam（执行与恢复适配器接缝）**：
   - 以 `backends.py:18-172` 为唯一注册中心与接缝，暴露统一抽象 `Interface`（`prepare_start`、`run`、`control`）与 `TurnResult` 结算契约：
     - **ACPX Shared Runtime 适配器**：`acpx_backend.py`（`AcpxBackend`）+ `shared-prompt.cjs` + `release-backend.cjs` + `models.cjs` + `skill-stage.cjs`。
     - **AGY Direct ACP 单 Owner 适配器**：`agy.py`（`AgyBackend` 策略与哨兵）+ `agy_native.py`（`NativeOwner` + `run_native`）+ `agy_dynamic.py`（`run_dynamic`）。
     - **OAR 实验性适配器**：`oar_backend.py`（`OarBackend`）+ `oar-bridge.mjs`（驱动 `@botiverse/oar`）。
     - **共享基础设施**：`transport.py`（SSH/PowerShell/tool-chain 命令构建与 `protocol_prompt`）、`updates.py`（`device_lock` + `ensure_current`）、`skills.py`（快照与目标暂存）。

### Shallow-to-Deep Seam 杠杆汇总

遵循 `codebase-design`“仅在真实存在多适配方或重复散落逻辑处建立接缝，拒绝单适配器假接缝”，重设计把散落实现收拢至以下深模块与 `Seam`：

| 现状（Shallow / 散落重复） | 目标深模块 / `Seam` | 对外 `Interface` | 杠杆与局部性收益（调用方 / 测试面） | 切片 / ADR |
| --- | --- | --- | --- | --- |
| 30+ 处 `try/except ImportError` 与 `backends <-> acpx/agy/oar` 环（`C1`–`C4`） | `contracts.py`（纯 stdlib 底层契约） | `TurnResult`, `Backend` Protocol, `ModelSelectionError` | 消除 4 组导入环，同时兼容包/脚本/`importlib` 三种加载模式 | `S02` · [ADR-0001](adr/0001-daemonless-sqlite-coordination-core.md) |
| 3 份不一致 `public` 函数（`collab._public_task` 漏滤 `prompt`/`reply_commands`） | `projection.py`（纯函数闭集脱敏） | `project_task(task, *, surface)` + 闭集投影原语 | 单点拦截 `native_snapshot`/`prompt`/`actor` 等秘钥路径，覆盖 4 处调用方 | `S03` · [ADR-0002](adr/0002-unified-host-ingress-and-projection-seam.md) |
| Python `events.py` 与 `omp-extension.mjs` 双端手写过滤表 | `events.py` + `fixtures/delivery_policy_golden.json` | `classify_event_delivery` + `ReviewTracker` | 保持 `Store.events` 100% 落库，Python/JS 实时降噪不再漂移 | `S04` · [ADR-0002](adr/0002-unified-host-ingress-and-projection-seam.md) |
| `__init__`/`collab`/`omp_bridge`/`omp-extension.mjs` 四份入参校验 | `ingress_schema.py` + `fixtures/ingress_schema_golden.json` | `validate_ingress_args` + `build_hermes_schema` | 新增动作/互斥参数只改一处，保留 `timeout` 宿主差异契约 | `S05` · [ADR-0002](adr/0002-unified-host-ingress-and-projection-seam.md) |
| 工具链 PATH 探测与 ACPX `agentRegistry` 散落（+ `models.cjs` 17 行浅壳） | `transport.py` 工具链 Seam + `shared-prompt.cjs` registry 工厂 | `resolve_local_toolchain` / `createSharedRegistry` | 统一本地/SSH/ACPX 解析；保持 `release-backend.cjs` 零认证边界 | `S06` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |
| `agy_native.py`（3,669 LOC）混杂 6 子域且 `agy_dynamic.py` 导其 24 符号（18 私有） | `agy_native_{rpc,reconcile,swarm,lifecycle}.py` 内部深模块 | 维持 `run_native` / `NativeOwner` / `ProtocolError` 稳定入口 | 消除 `snapshot`/`snapshot_tolerant` 与双轨挽救重复，零 `_` 跨文件导入 | `S08` · [ADR-0005](adr/0005-agy-native-history-reconciliation-decomposition.md) |
| `bridge.py <-> release.py`（`C5`）、`_ExistingStore` 与 `NativeStore` 覆写私有钩子 | `fences.py` + `PrincipalPolicy` Port + `AcpxReleaseBackend` | `Store` / `Release` / `close_task` / `recover_native`（保留 `NativeBackend` 别名） | 隔离持久 SQLite 围栏 DDL/triggers 与业务状态机，零生产表迁移风险 | `S09` · [ADR-0004](adr/0004-fail-closed-recovery-and-durable-fences.md) |
| 运行时三轨并行与测试子类继承重复计数 | `backends.py` Seam + `fixtures/` 共享测试夹具 | `prepare_start` / `run` / `control` | 先将 58 测试重锚至公开接口（`S07`），再由 `D1`–`D6` 门控 `S10` 收敛 | `S07`, `S10` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |

> **静态导入与 SCC 治理边界**（对账 `../baseline.Gz1vkd/python-imports.json`）：`19` 个顶层 Python 运行时模块共 `63` 条唯一语法 `(module -> dep)` 边（`129` 个 AST 导入位点）、`4` 个零依赖叶模块（`events`、`git_worktree`、`recovery`、`transport`）与精确 `2` 个强连通分量——**`SCC-1: ['bridge', 'release']`**（对应 `C5`）和 **`SCC-2: ['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']`**（汇总 `C1`–`C4`）。由于闭环回边均为函数内惰性导入或定义后模块级后置导入（详见 [dependencies-and-flows.md](architecture/dependencies-and-flows.md#14-循环依赖清单explicit-cycle-registry)），**不存在启动导入死循环（非启动死循环）**；`SCC-1` 与 `SCC-2` 仅作**人工核查优先级**，**不自动作为本批改动范围**，仅在按需触发并经波次门控的切片 `S02`/`S08`/`S09` 中实施解环。

---

## 3. 远端 `b4bcca2` 基线 vs 未整合本地定制与运行态边界

> **强制警示**：**切勿声称远端 Git 基线 `b4bcca2` 已覆盖现役生产定制、已部署插件载荷或运行中 gateway 状态。** 源码存在于 `b4bcca2` 不等于目标宿主已完成安装、重载 schema、通过真模型验收或替换现役任务状态。

| 类别 | Git 基线 `b4bcca2`（本仓已追踪，141 文件） | 未整合本地定制 / 生产运行态边界（本仓未含或未自动激活） | 源码/文档依据 |
| --- | --- | --- | --- |
| 核心运行时发布 | 包含 `2026-11-16` 与 `2026-11-18` 已审部署源码汇总、`f065cef`（AGY 别名与 Hermes 原生启动）、`fbbde32`（未启动排队任务原子退役）、`b4bcca2`（`settle_lost_runner` 与 `TurnFence`） | 运行中 `~/.hermes/plugin-data/call-cli/tasks.sqlite3` 存量数据与旧 `release_*` 候选库结构不自动迁移 | [publication-2026-11-16.md](publication-2026-11-16.md) · [publication-2026-11-18.md](publication-2026-11-18.md) · [integrations.md:146](integrations.md#L146) |
| 宿主工具 Schema 与加载态 | `__init__.py` `SCHEMA`（含 `question_ids`/`blocker_interaction_seq`/`settle_lost_runner`/`recovery_status`）与 `omp-extension.mjs` 最新工具定义 | 已打开的 Hermes gateway 会话可能保留旧工具 schema 快照；源码变更不自动重载或重启运行中宿主 | [publication-2026-11-18.md:19](publication-2026-11-18.md#L19) · [SKILL.md:36](../skill/SKILL.md#L36) |
| 静默兼容补丁 | `compat/hermes-silence/`（仅针对 Hermes `2bd378ed1b8d6bf2192cb26e0a55ff3091e6bd19` 的未应用补丁包与只读 `check.py`） | 极度依赖目标 Hermes checkout 精确哈希，未应用到任何运行服务；另 SJ Jev `[SILENT]` 两行守卫仅为私有候选，未合入本仓 | [compat/hermes-silence/README.md:3-25](../compat/hermes-silence/README.md#L3-L25) · [VERIFICATION.md:40](../VERIFICATION.md#L40) |
| 运维固定释放策略与工具链 | `dashboard/plugin_api.py` 路由与 `plugin.yaml` `local_toolchain_bin` 配置项声明 | 运维持有的 `mode-0600` `<default-hermes-root>/plugin-data/call-cli/release-policy.json`、宿主机 `plugins.entries.call-cli.settings.local_toolchain_bin` 及 `CALL_CLI_OAR_DIST` 仅在宿主私有配置中存在 | [release.py:124-139](../release.py#L124-L139) · [plugin.yaml:14-17](../plugin.yaml#L14-L17) · [integrations.md:67-76](integrations.md#L67-L76) |
| 个人设备清单与隐私证据 | 分发模板 `skill/`、合成测试与脱敏夹具（`fixtures/*` 含 8 文件） | 维护者私有设备清单、SSH Host 别名、`evidence/` 实跑日志与未公开的 `PLAN.md` 均在 `.gitignore` 外或仓外保留 | [integrations.md:30](integrations.md#L30) · [publication-2026-11-16.md:15](publication-2026-11-16.md#L15) · [CONTRIBUTING.md:13](../CONTRIBUTING.md#L13) |
| 本地原始提交 `0a63e0d` 差异盘点（纯计账） | `public_commit` `b4bcca2` 共 `141` 追踪文件；其中与 `0a63e0d` 一致 `same=68`，差异 `different=52`，仅公开仓新增 `only_public=21` | `local_commit` `0a63e0d` 共 `121` 文件，含 `only_local=1`（`PLAN.md`）及 `52` 处与公开基线不同的文件；未通过集成前对账门禁前严禁直接覆盖本地或运行态 | `../baseline.Gz1vkd/checkout-inventory.json`（仅静态计账，严禁读取本地原始仓或 `~/.hermes`/`~/.acpx`） |

### 3.1 `b4bcca2` vs `0a63e0d` 检出盘点对账明细（仅计账，零本地/运行态访问）

依据独立静态盘点清单 `../baseline.Gz1vkd/checkout-inventory.json`（**仅作文件清单计账，本分析绝不读取或修改本地原始仓 `0a63e0d`、`integration`/`ons`/`repository.git` 检出或运行态 `~/.hermes`/`~/.acpx`**），`public_commit` `b4bcca2`（`141` 追踪文件）与 `local_commit` `0a63e0d`（`121` 文件）的四分类精确对账如下：

- **`same=68`**：双方内容完全一致的 68 个文件（含 `skills.py`、`transport.py`、`updates.py`、`dashboard/*`、`codex-ssh.cjs`、`models.cjs`、`release-backend.cjs`、`remote-client.*`、`shared-prompt.cjs`、`skill-stage.cjs`、`compat/hermes-silence/*`、6 个夹具、31 个测试与 7 份根文档/参考）。
- **`different=52`**：双方均有追踪但内容存在差异的 52 个文件，具体包括：
  - **`15` 个运行时模块**：`__init__.py`、`acpx_backend.py`、`agy.py`、`agy_dynamic.py`、`agy_native.py`、`backends.py`、`bridge.py`、`collab.py`、`events.py`、`native_continuity.py`、`omp-extension.mjs`、`omp_bridge.py`、`recovery.py`、`release.py`、`runner.py`；
  - **`18` 个文档/技能/静态资产文件**：`README.md`、`README.zh-CN.md`、`ROADMAP.md`、`VERIFICATION.md`、`docs/configuration.md`、`docs/integrations.md`、`docs/usage.md`、`docs/assets/call-cli-architecture.png`、`docs/assets/call-cli-banner.png`、`docs/assets/render_banner.py`、`skill/SKILL.md`、`skill/references/{coordination,core-requirements,hermes-host,native-commands,online-collab,skill-passing}.md`、`skill/templates/task.md`；
  - **`1` 个夹具**：`fixtures/agy_native_agent.py`；
  - **`18` 个测试文件**：`test_agy_dynamic.py`、`test_agy_native_owner.py`、`test_bridge.py`、`test_collab.py`、`test_native_continuity.py`、`test_native_history_candidate.py`、`test_navigation_protocol.py`、`test_omp_bridge.py`、`test_omp_extension.mjs`、`test_plugin.py`、`test_recovery_status.py`、`test_release_backend.cjs`、`test_release_only.py`、`test_remote_client.py`、`test_runner.py`、`test_shared_prompt.cjs`、`test_swarm_thin.py`、`test_teamwork_thin.py`。
- **`only_public=21`**：仅存在于公开基线 `b4bcca2` 的 21 个文件，包括 `git_worktree.py`、`oar_backend.py`、`oar-bridge.mjs`、`fixtures/oar_agy_agent.py`、`9` 个测试文件（`test_agy_aliases.py`、`test_c1_successor_close.py`、`test_interruption_continuity.py`、`test_lost_runner_recovery.py`、`test_native_continuity_fp.py`、`test_oar_coexist.py`、`test_old_session_lock.py`、`test_reporting_timecheck.py`、`test_worktree_collab.py`）与 `8` 个文档/配图资产（`docs/publication-2026-11-16.md`、`docs/publication-2026-11-18.md` 及 6 张 PNG 配图）。
- **`only_local=1`**：仅存在于本地原始提交 `0a63e0d` 的 1 个文件：`PLAN.md`。

> **集成前对账门禁（Pre-Integration Reconciliation Gate）**：任何演进切片或集成合流动作在触达本地原始检出（`0a63e0d`）或现役宿主环境之前，必须先执行独立对账门禁，逐文件裁决上述 `different=52`、`only_public=21` 与 `only_local=1`（`PLAN.md`）的保留、三方合并或退场策略（并保持零未授权读取本地私有仓或 `~/.hermes`/`~/.acpx`）。

---

## 4. 全维度架构规范（12 维度逐一覆盖）

### 维度 1：UI / 呈现

- **无 Web SPA / TUI / GUI 前端**：`git ls-files` 显示全仓无 `.html`/`.css`/`.tsx`/`.vue`/`.jsx`/前端构建配置文件；`dashboard/manifest.json:6` 明确 `"tab": {"hidden": true}`，`dashboard/plugin_api.py:1-81` 仅注册 4 个 FastAPI JSON API 路由（无模板渲染或静态资源服务）。
- **实际呈现面（Presentation Surfaces）**：
  1. **结构化 JSON 标准输出（CLI / Bridge）**：`collab.py:387,395`、`omp_bridge.py:197,205`、`git_worktree.py:1254,1257`（单行 JSON；错误经安全裁剪后输出 `error` / `message`）。
  2. **流式 Runner stdout 与宿主推送包**：`runner.py:47-58` 经 `events.classify_event_delivery` 输出降噪后的单行 JSON 事件；`omp-extension.mjs:91-114` 组装 `org.callcli.events` / `org.callcli.error` 并通过 `pi.sendMessage(..., {deliverAs: 'followUp', triggerTurn: true})` 投递给 OMP；Hermes 通过 `ctx.dispatch_tool('terminal', {'background': True, 'notify': True, 'heartbeat': 60})`（`__init__.py:234-245`）投影终端通知与 `recovery_card` / `runtime_links`。
  3. **Windows 桌面透传代理**：`codex-ssh.cjs:74-126` 仅代理 Codex CLI 的 `stdin`/`stdout`/`stderr` base64 帧，不驱动 Codex Desktop GUI（`CODEX_SSH.md:7`）。
  4. **文档静态插图**：`docs/assets/render_banner.py` 使用可选 Pillow 生成 8 张静态 PNG 文档配图，无运行时依赖（`docs/assets/render_banner.py:1-8`）。

### 维度 2：领域模型与状态机

- **核心实体**（`bridge.py`、`recovery.py`、`agy_native.py`）：
  - `Origin`（`bridge.py:16-26`）：不可变发起身份（`profile`, `session_id`, `session_key`, `platform`, `chat_id`, `thread_id`）；区别于可变 `controller` 与单调递增 `control_epoch`（`native_continuity.py:91-102`）。
  - `Task`（持久化于 `tasks.data` JSON 列）：含 `id`, `session`, `origin`, `controller`, `control_epoch`, `device`, `device_key`, `agent`, `backend`, `cwd`, `write`, `resource`, `state`, `resource_state`, `turn`, `launch_turn`, `launch_id`, `process_id`, `runner_pid`, `runner_identity`, `continuation_version`, `execution_policy`, `questions`, `question_id`, `answers`, `commands`, `intervention`, `native_observation`, `turn_fenced`, `release_epoch` 等。
  - `Command`（`commands[command_id]`）：区分 `intervene`（`pending`/`queued`/`target_started`/`target_completed`/`target_cancelled`/`target_unknown`/`superseded`/`withdrawn`/`release-revoked`）、`dialogue`（`accepted`/`claimed`/`send_started`/`returned`/`cancelled`/`not_sent`/`withdrawn`/`superseded`/`unknown`）、`dialogue_withdraw` 与 `permission`（`decided`/`send_started`/`returned`/`not_sent`/`unknown`）。
  - `Question` & `Blocker`：正式问题经 `CALLCLI_QUESTION Q<n> ...` 产生，在 `Store.event` 中以完整 UTF-8 文本计算 SHA-256 与字符长度（8000 字符截断之前，`bridge.py:510-527`）；未完半行碎片保留在 `native_observation.question_blockers` 中，仅暴露闭集 `interaction_seq`、`reason`（`incomplete_question` / `history_ambiguous` / `unresolved_question`）、`blocks_completion`、`available_actions`（`recovery.py:60-65,235-256`、`agy_native.py:3250-3254`）。
- **核心状态机与不变量**：
  - **业务状态（`business_state`）闭集**：`queued` → `running` → `waiting_reply` / `completed` / `cancelling` → `cancelled` / `unknown` / `closing` → `closed`（`recovery.py:9-12`）。
  - **资源占位状态（`resource_state`）闭集**：独立于 `business_state`，额外包含 `released` 与 `superseded`（`recovery.py:13-15`、`bridge.py:368,1279-1280`）。
  - **关键不变量**：详细规则见 [core-requirements.md#控制动作与协调责任](../skill/references/core-requirements.md#控制动作与协调责任) 与 [core-requirements.md#写占用恢复合同](../skill/references/core-requirements.md#写占用恢复合同)，核心工程约束包括：同 `cwd` / `resource` 至多一个活跃或未释放的 `write=True` 任务（`bridge.py:350-376`）；`completed` + 非空 `question_id` 在 `_finish_turn` 内原子转为 `waiting_reply`（`bridge.py:1308`）；`turn` 推进时原子清理旧轮次瞬态字段（`bridge.py:428-448`）；`unknown`/HOLD 绝不自动重放。
  - **Worktree 四态模型**（`git_worktree.py:487-526`）：严格分离 `branch_commits`、`uncommitted_files`、`integrated` 与 `verified`（`verified` 绝不从已提交/已合并推定）。

### 维度 3：API 与内外契约

- **7 类外部入口契约**：参见第 2 节与 [integrations.md](integrations.md)、[usage.md](usage.md)。当前所有宿主入口共享动作主集 `start` / `list` / `status` / `events` / `recovery_status` / `reply` / `dialogue` / `permission` / `intervene` / `cancel` / `close` / `settle_lost_runner` / `release_only`，差异仅在：Hermes `call_cli` 独有 `reconcile`（`__init__.py:20`），CLI 与 OMP 独有 `wait`（`collab.py:200`、`omp_bridge.py:106`），`dashboard/plugin_api.py:42-81` 独有固定策略 `/release/prepare`、`/release`、`/release/reconcile`、`/release/receipt`。
- **Backend Seam 内部契约**（`backends.py:1-172`）：
  - `prepare_start(model, effort, approval, *, agy_swarm, agy_worker_model, agy_mode, backend)` -> 持久化选择字典或抛出 `ModelSelectionError`；
  - `run(store, task, emit)` -> 发射归一化公开事件并返还 `TurnResult(state, exit_code, stop_reason, note)`；
  - `control(task, action, timeout)` -> 仅支持 `AcpxBackend`（`new`/`cancel`/`status`/`close`/`model`/`effort`/`mode`/`show`）；`AgyBackend(native)` 与 `OarBackend` 显式拒绝外部 ACPX 控制（`agy.py:185-186`、`oar_backend.py:97-98`）。
- **Worktree CLI 契约**（`git_worktree.py:1128-1258`）：提供 `init-repo`、`prepare`、`inspect`、`harvest`、`converge`、`check-cleanup`、`cleanup` 7 个单行 JSON 子命令，失败抛出 `WorktreeError` 并以退出码 `1` 输出 stderr JSON。

### 维度 4：存储与缓存

- **主协调存储**：SQLite 单库（默认 `~/.hermes/plugin-data/call-cli/tasks.sqlite3`），权限 `0o600`（`bridge.py:293-297`）。表结构分布如下：
  - 核心表（`bridge.py:295-296`）：`tasks(id TEXT PRIMARY KEY, owner TEXT, data TEXT)` 与 `events(task TEXT, token TEXT, data TEXT, PRIMARY KEY(task,token))`（`rowid` 即游标 `seq`）。
  - 入口绑定表：`clients(id TEXT PRIMARY KEY, declared_runtime TEXT NOT NULL)`（`collab.py:74`）、`omp_hosts(capability TEXT PRIMARY KEY, binding TEXT NOT NULL)`（`omp_bridge.py:25`）。
  - 单 owner 清理回执表：`native_cleanup_receipts`、`native_cancel_notices`、`oar_cleanup_receipts`（`bridge.py:797,882,904`）。
  - 持久围栏表（按需安装）：`turn_fences` + 6 个防篡改触发器（`bridge.py:148-282`）；`release_fences`、`release_confirmations`、`task_revisions` + 9 个触发器（`release.py:65-111`，全库共计 11 张表、15 个 triggers）。
- **只读连接保证**：`Store.ro_connect`（`bridge.py:300-305`）与 `NativeStore._metadata`（`native_continuity.py:141-143`）强制 `?mode=ro` URI + `PRAGMA query_only=ON`，确保 `list`/`status`/`events`/`recovery_status` 及未绑定 OMP `observe` 绝不建表、`chmod`、写锁或推进状态（规则见 [core-requirements.md#控制动作与协调责任](../skill/references/core-requirements.md#控制动作与协调责任)）。
- **跨设备/执行端局部存储与内存态**：
  - ACPX 文件会话记录库 `~/.acpx`（`shared-prompt.cjs:324-325`）；技能不可变快照 `<db_dir>/skill-snapshots/<task_id>/` 与执行端 `/tmp/call-cli-skills/<task_id>/`（`skills.py:47`、`skill-stage.cjs:14-16`）；Hermes 宿主只读 `state.db` schema 32（`native_continuity.py:144`）。
  - **内存缓存与明确无外部缓存**：仅 OMP 扩展在进程内存维护 `bindings`、`pendingBindings` 及每任务的 `track`（`cursor`, `answers`, `lastStage`, `attentionTurns` Set，`omp-extension.mjs:34-36,95-100,227-230`），随 `close`/`detach` 清理；**全仓无 Redis、Memcached 或独立分布式缓存服务**。

### 维度 5：配置

- **零全局配置修改原则**：Call CLI 不生成统一 `call-cli.yaml`，且绝不修改 `~/.acpx`、`~/.codex`、`~/.omp`、`~/.pi`、`~/.gemini` 等外部 CLI 配置（[configuration.md:3](configuration.md#L3)、[core-requirements.md:70](../skill/references/core-requirements.md#L70)）。
- **声明式配置与环境变量**：
  - Hermes 插件清单（`plugin.yaml:9-17`）：`enabled`（bool，默认 `false`）与 `local_toolchain_bin`（string，默认 `""`，供本地 start/续轮与 `NativeBackend` 共享精确 `node`/`npm`/`acpx` 绝对 bin 目录，`transport.py:7-17`、`__init__.py:190-194,223-227`、`release.py:941-951`）。
  - 环境变量：`CALL_CLI_DB` / `CALL_CLI_PYTHON`（`omp-extension.mjs:13,33`）、`CALL_CLI_OAR_DIST` / `CALL_CLI_OAR_TEST_DIST` / `CALL_CLI_OAR_TEST_DRIVER` / `CALL_CLI_OAR_OPEN_TIMEOUT` / `CALL_CLI_OAR_POST_TURN_GRACE_MS`（`oar_backend.py:114,266-272,355`）、`HERMES_SESSION_ID`/`KEY`/`PLATFORM`/`CHAT_ID`/`THREAD_ID` 及上下文展示变量 `HERMES_SESSION_SOURCE`/`CHAT_TYPE`/`CHAT_NAME`/`TOPIC_NAME`/`TITLE`（`bridge.py:28-34,85-95`）。
  - 执行端只读配置文件：`shared-prompt.cjs:21-49,73-92` 仅按先 `~/.acpx/config.json` 后 `<cwd>/.acpxrc.json` 读取 `auth`/`authPolicy`/`agents`。
  - 运维固定目标释放策略：`release.py:124-139` 读取 `<default-hermes-root>/plugin-data/call-cli/release-policy.json`（强制常规文件、同 UID、`mode & 0o077 == 0` 且 `profile == 'default'`）。

### 维度 6：错误、超时与禁止自动重放

- **超时体系分层**（规则见 [core-requirements.md](../skill/references/core-requirements.md#L12)）：
  - **无默认业务硬截止**：新任务在 Hermes/OMP 模型工具中禁止传 `timeout`（`__init__.py:74-75`、`omp_bridge.py:83-84,116-117`）；仅 CLI/Python `start` 保留 `(0, 86400]` 显式兼容硬预算（`collab.py:119-121`），触发时设 `deadline = started_at + timeout + 90`（`acpx_backend.py:373`）与 Hermes terminal `timeout + 180`（`__init__.py:237`）。
  - **600s 复核冷却**：`events.QUIET_REVIEW_SECONDS = 600`（`events.py:4,270-394`），三端（ACPX、`agy_native.py`、`agy_dynamic.py`）共用冷却，仅发出 `quiet_notice=True` 复核提示，绝不触发自动取消/关闭/续跑。
  - **有界传输与控制窗口**：ACPX `STARTUP_TIMEOUT = 120s`、`TRANSPORT_CLEANUP_TIMEOUT = 2s`（`acpx_backend.py:22-24`）；单次 RPC/控制默认 15s–60s；SSH `ConnectTimeout=8`、`remote-client.*` 默认 45s（上限 120s，`remote-client.cjs:17-18`）；`collab.py wait` 单次上限 5s、`omp-extension.mjs` bridgeRequest 上限 55s、`pollMs = 1000`。
- **禁止自动重放与安全错误脱敏**：
  - 任何 `unknown`、断连、超时、取消未证、异常退出或 `permission`/`dialogue` 发送状态不明均保留 `HOLD` 与写锁，严格禁止自动重放业务或外部 `close`。
  - 错误边界截断原始异常文本与堆栈：`collab.py:394`、`omp_bridge.py:204` 与 `omp-extension.mjs:24-25` 仅允许 `ModelSelectionError` 原样公开固定选型指引；`shared-prompt.cjs:250-253`、`release-backend.cjs:187-216` 与 `release.py:35-53` 仅投影白名单 `stage`/`reason_code`/布尔诊断字段。

### 维度 7：日志、事件与可观测性

- **双面投递架构（100% 落库 vs 实时降噪）**：
  - SQLite `Store.events` 原子保留全部事件供 `events(after=seq)` 游标补读；
  - `events.classify_event_delivery`（`events.py:217-267`）在 `runner.py:47-58` 与 `omp-extension.mjs:69-81` 对常规设置事件（`SUPPRESSED_SETUP_KINDS`）、常规诊断（`ROUTINE_DIAGNOSTIC_REASONS`）、中间流式 `answer` 行、连续相同非 `quiet_notice` `stage` 及超过 12 条的普通 `tool` 事件降噪为 `store_only`，同时放行终态、`question`、`permission`、失败工具、`attention_required` 与 `quiet_notice`（规则见 [core-requirements.md#事件分流实质进展汇报与-600s-复核未部署源码候选](../skill/references/core-requirements.md#事件分流实质进展汇报与-600s-复核未部署源码候选)）。
- **协议行与观测投影**：
  - `EventDecoder`（`events.py:45-207`）识别 `CALLCLI_STAGE `、`CALLCLI_QUESTION Q<n> `、`CALLCLI_SKILL ` 并在 64,000 字符缓冲与 8,000 字符公开上限下截断或标记 `IncompleteQuestion`。
  - `native_observation` 记录安全 `pending_tools`、`question_ids`、`question_blockers`、`history_degraded` 与闭集 `history_diagnostic`（`recovery.py:194-280`）；Dynamic 模式显式标注 `child_events='unavailable'`、`phase_logs='unavailable'`（`agy_dynamic.py:588`）。
- **零思维链与凭据隔离**：`EventDecoder` 仅读取 `agent_message_chunk` 文本与安全工具元信息，丢弃原始思维链、参数正文与子进程 `stderr`（`acpx_backend.py:340-348`、`agy_native.py:71`）；所有公开回执均不回传 `prompt`、`reply_commands`、`native_snapshot` 或私钥/环境变量。

### 维度 8：权限、身份与安全

- **身份与授权隔离**：
  - `Origin` 绑定由宿主环境注入或能力表映射，禁止模型填写；`client_id` 与 `omp_hosts` 能力句柄均为本地能力令牌而非加密多租户认证；跨控制者恢复（`NativeStore._admit_controller`）需核验已结束原会话元数据、观察轮次 `expected_turn` 与稳定 `command_id`（`native_continuity.py:49-102`）。
  - 跨路线只读 `recovery_status` 仅返回严格闭集 6 键 `resource_recovery` 与闭集 `diagnostic`（`recovery.py:122-280`、[skill/references/core-requirements.md:134](../skill/references/core-requirements.md#L134)）。
- **默认 `native-skip` 与写锁边界**：
  - 新启动的 OMP/Codex/Pi/AGY 默认持久化 `execution_policy='native-skip'`（AGY 默认 `agy_approval='skip-permissions'`，`agy.py:132-137`、`acpx_backend.py:40,49-68`），显式 `--agy-approval approve-all|approve-reads` 保留非 skip 门禁；历史任务不自动扩权。
  - **文档漂移警示（对应 `D6`）**：[SECURITY.md:7](../SECURITY.md#L7) 仍写“new AGY tasks default to persisted `agy_approval: approve-all`”，已落后于 `b4bcca2` 源码实态（`agy.py:132` 与 [core-requirements.md:64-68](../skill/references/core-requirements.md#L64-L68) 均为 `skip-permissions` / `native-skip`），将在 `S01`/`D6` 同步修正。
  - **非 OS 沙箱边界**：`Store._check_writers`（`bridge.py:350-376`）、`TurnFence`/`Release` SQL triggers 与 `git_worktree.py` 均为**协调互斥与持久防篡改边界，不是操作系统进程/文件系统沙箱**；`dashboard/plugin_api.py:29-39` 依赖 Hermes 敏感 HTTP token 鉴权与 `mode-0600` 本地 `release-policy.json`。

### 维度 9：命名边界与词汇表

#### 9.1 `codebase-design` 核心词汇在本仓的落点

| 术语 | 本仓精确语义 |
| --- | --- |
| **Module / 模块** | 具有单一清晰接口与隐蔽实现体的小到大型代码块（如 `events.EventDecoder`、`Store`、`Release`、规划中的 `contracts.py`/`projection.py`） |
| **Interface / 接口** | 调用方与测试必须知道的全部契约：参数/类型、状态不变量、排序/幂等约束、错误模式（如 `ModelSelectionError`）与性能/阻塞特征（`?mode=ro` vs `BEGIN IMMEDIATE`） |
| **Seam / 接缝** | 可在不修改调用方的前提下替换适配器的接口位置（核心为 `Ingress Adapter Seam` 与 `backends.py` `Execution & Recovery Adapter Seam`） |
| **Adapter / 适配器** | 坐在接缝处的具体实现体，描述角色而非内部体量（如 `AcpxBackend`、`AgyBackend`、`OarBackend`、`Coordinator`、`HostBridge`） |
| **Depth / 深度** | 单一接口表面积所能驱动的复杂行为杠杆（如 `Store` 将事务、写互斥、去重、围栏隐藏在动作方法之后） |
| **Leverage / 杠杆** | 深模块把校验、脱敏、投递策略集中一次实现，同时回馈 7 类入口与全体测试 |
| **Locality / 局部性** | 变更、Bug 与知识收敛在一处（如避免目前 `schemas`/`public` 在 `__init__.py`/`collab.py`/`omp_bridge.py`/`omp-extension.mjs` 四处分散修改） |

#### 9.2 危险命名陷阱（重设计与维护必读）

| 危险命名 | 源码实际含义 | 源码坐标 | 避免误解的约束 |
| --- | --- | --- | --- |
| `release.NativeBackend` | **不是** AGY Direct ACP `NativeOwner`，而是通过 `release-backend.cjs` 调用 **ACPX 0.22.0 Shared Runtime** 执行精确关闭/探测的释放适配器 | `release.py:924-1000`、`dashboard/plugin_api.py:24,37` | `S06` 先在 `transport.py` / `shared-prompt.cjs` 建立共享工具链与 registry Seam；`S09` 在 `release.py` 接入该 Seam 并引入 `AcpxReleaseBackend`，同时保留 `NativeBackend` 兼容别名给 `plugin_api.py` |
| `agy_swarm='native'` | **不只是 Swarm**，同时被过载用于 `swarm`、`teamwork` 与 `dynamic` 三种原生模式路由（`agy_mode='single'` 时为 `'off'`） | `backends.py:120,167-169`、`agy.py:170`、`bridge.py:437` | 对外统一优先以 `agy_mode` 表达意图，字段合并收敛由 `D4` 裁决 |
| `client_id` / `Origin` / `controller` / `actor` | 四者职责不同：`client_id` 为 CLI 私有能力句柄；`Origin` 为创建来源；`controller` 为当前获准续办主（随 `control_epoch` 演进）；`actor` 为 `release_only`/`settle_lost_runner` 的审计调用者 | `collab.py:273-282`、`bridge.py:16,331`、`native_continuity.py:101-102`、`release.py:351,492` | 任何投影与鉴权严禁混用或由模型填写 |
| `release_only` vs `reconcile` vs `close` | `close` 结算当前控制者正常终态；`reconcile` 仅对 `unknown`/HOLD 执行只读核验（不二次发外部 close）；`release_only` 跨路线释放资源占位（默认严格证明，仅显式 `abandon=true` 时无证明放弃） | `release.py:594-921`、`__init__.py:189-204` | 资源 `released` 绝不改写 `business_state` 或声称业务成功 |
| `intervene` vs `dialogue` vs `steer` | ACPX `intervene` 是 cancel+resume；AGY `dialogue` 是同 turn 排队串行 `session/prompt`；仅 OAR 原生支持 `session.steer` | `bridge.py:601,1143`、`agy_native.py:3327`、`oar_backend.py:500` | 禁止把排队输入宣称为无损热 steer |

### 维度 10：公共设施

- **跨语言与传输底座**：`transport.py`（59 行，本地/SSH/PowerShell 命令构建、`local_toolchain_env`、`device_identity`、`protocol_prompt`）、`shared-prompt.cjs`（496 行，ACPX 0.22.0 `SharedAcpRuntime` 与 `FileSystemHandlers`/控制恢复封装）、`models.cjs`（17 行，目标设备 `inspectAgentModels` 发现）。
- **版本锁与技能底座**：`updates.py`（89 行，`fcntl.flock` `device_lock` 与单次版本检查 `ensure_current`）、`skills.py`（173 行）+ `skill-stage.cjs`（69 行，SHA-256 不可变快照与目标端安全暂存）。
- **事件与投影底座**：`events.py`（394 行，`EventDecoder`、`classify_event_delivery`、`ReviewTracker`）、`recovery.py`（512 行，`recovery_card`、闭集投影、PID 存活与复用指纹检查）。
- **可选协作底座**：`git_worktree.py`（1,262 行，纯标准库仓外同级 worktree 生命周期工具）。

### 维度 11：构建与测试

- **零构建步骤、纯标准库核心**：Python 核心（`3.9+` POSIX 含 `fcntl`，仓库曾于 Python `3.11`/`3.13` 运行）零第三方 pip 依赖（`docs/assets/render_banner.py` 的 Pillow 仅用于重新生成 README 配图）；Node 桥接层（`.cjs`/`.mjs`）依赖 Node.js `>=22.13.0` 与全局 `acpx`（`0.22.0` 为严格释放基线）；OAR 实验桥需要 `@botiverse/oar` 与 Node `24+`。
- **测试盘点（`b4bcca2` 追踪资产，第 5 分组共 `66` 文件）**：
  - 根目录共 **58 个测试文件**：50 个 `test_*.py`（含无 `TestCase` 的调度辅助模块 `test_dispatch.py`，其余为 `unittest`）、6 个 `test_*.cjs`（`node --test` 及 `test_release_backend.cjs` 独立证明脚本）、1 个 `test_omp_extension.mjs`（`node --test`）、1 个 `test_remote_client_ps.ps1`（Windows PowerShell）。
  - `fixtures/` 目录共 **8 个测试夹具文件**（`.py` / `.cjs` / `.json`）。
  - `compat/hermes-silence/run_tests.py`（归于第 3 分组 8 文件）为针对外部 Hermes 源码的独立隔离 `pytest` 验证脚本。
- **已知测试陷阱、干净 `HOME` 前置条件与 CI 现状**：
  1. **`unittest` 子类继承重复计数**：`test_review_findings.py:8,26` 分别继承 `SwarmThinTests` 与 `RecoveryStatusTests`，导致 `unittest` runner 统计方法数被重复计数（`VERIFICATION.md:20` 已明确警示）。
  2. **干净 `HOME` 下 `$HOME/.hermes/cache/scratch` 隐式目录前置条件（原版 `b4bcca2` vs 未合入 `b26d3b3`）**：[VERIFICATION.md:473-474](../VERIFICATION.md#L473-L474) 明确要求先执行 `mkdir -p "$HOME/.hermes/cache/scratch"` 并传 `TMPDIR="$HOME/.hermes/cache/scratch"`，而 [CONTRIBUTING.md:16](../CONTRIBUTING.md#L16) 遗漏该前置步骤。原版 `b4bcca2` 中 `test_runner.py:34`、`test_updates.py:62`、`test_native_shared.py`（L14,60,129,160,245,308）、`test_native_skills.py`（L20,23）与 `test_shared_prompt.cjs:185,485` 均直接假定 `$HOME/.hermes/cache/scratch` 已存在：在未预建该目录的裸干净 `HOME`/`TMPDIR` 下，**未改动原版 `b4bcca2`** 的 Python `unittest discover -v` 报 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次）、Node `test_shared_prompt.cjs:185,485` 报 **2** 项失败（绝不记作原版 `b4bcca2` 原样全绿），而在**预建 `.hermes/cache/scratch` 的干净 `HOME` 下 Node 全套实测为 `121 pass / 0 fail / 2 skip`（共 `123` 项，exit `0`）**。另据 [independent-reviews.md](architecture/independent-reviews.md)，独立分支 `architecture/test-isolation` 上依次包含候选隔离提交 `9d3050d`（修复 `test_shared_prompt.cjs:185,485`）与 **`b26d3b3`**（父提交 `9d3050d`，修复 `test_runner.py:34` 与 `test_updates.py:62`，**均未合入 `b4bcca2`/`architecture/ocs`** 且已独立复审 **PASS**）：在全新干净 `HOME`/`TMPDIR` 下，`b26d3b3`（含 `9d3050d`）实测全量 Python **`Ran 680 tests in 852.386s, OK (skipped=18)`（exit `0`）** 与 Node 全套 **`123 tests, 121 pass, 2 skipped`（exit `0`）**。待在 `S01` 对齐文档前提；在 `b26d3b3` 合入后，`S07` 的残余 `.hermes/cache/scratch` 解耦范围收窄为 opt-in `RUN_NATIVE_ACPX_TESTS=1` 的 `test_native_shared.py` 与 `test_native_skills.py`（含 `L23` `evidence_root` `parents=True` 与 macOS `/var` -> `/private/var` `realpath` 归一化）。
  3. **无自动 CI 工作流**：仓内不存在 `.github/workflows`（`docs/publication-2026-11-18.md:25` 已确认，见待确认决策 `D6`）。
  4. **四层验证边界与本轮实测对账（含三层干净 `HOME` 基线）**：源码/AST 门禁、离线合成传输单测、合成/原生子进程探针（如 `RUN_NATIVE_ACPX_TESTS=1` / `CALL_CLI_OAR_TEST_DIST`）、与真实宿主实装消费/投递分别报告，禁止混同（[VERIFICATION.md#current-acceptance-index](../VERIFICATION.md#current-acceptance-index)）。在全量干净 `HOME`/`TMPDIR` 对账中：未改动原版 `b4bcca2` 裸干净 `HOME` 存在上述 `71` 个 Python setup `FileNotFoundError` 与 `2` 项 Node 失败（非业务回归）；未合入 `b26d3b3`（含 `9d3050d`）在全新干净 `HOME`/`TMPDIR` 下实测通过 **`680` 个 Python 测试（`852.386s`, `OK (skipped=18)`, exit `0`，含 `test_review_findings.py:8,26` `+40` 重复运行，对应 `640` 个唯一 AST 方法；`18` 项环境门控跳过不计为已执行）** 与 **`123` 项 Node 测试（`121 pass, 2 skipped`, exit `0`）**；并行 `ONS` Batch 1 候选 `b4bcca2..6843cd9`（含 `9f773f3` 与 `6843cd9`，位于 `architecture/ons`、未合入 `architecture/ocs`）经独立复审判定 **`PASS`**，Coordinator Node 全套实测 **`121 pass / 2 skipped`**、OCS `/tmp` 叠加 `b26d3b3` 夹具空 `HOME` 沙盒实测 **`Ran 60 tests in 5.408s, OK`**（另有 `203` 项跨模块定向回归通过），而 **`6843cd9` 候选 Python 全套仍在跑（不宣称完成或全绿）**；opt-in `RUN_NATIVE_ACPX_TESTS=1` 下的 `test_native_shared.py` 与 `test_native_skills.py` 留归 `S07`，阶段性实测边界与未运行项见 [architecture/progress.md](architecture/progress.md)。

### 维度 12：明确不适用（N/A）与未覆盖面证据表

| 领域 / 能力 | 状态 | 仓内直接证据（`b4bcca2`） |
| --- | --- | --- |
| **Web SPA / 前端样式 / 国际化资源包** | 明确 N/A | `git ls-files` 无 `.html`/`.css`/`.tsx`/`.jsx`/打包器配置；`dashboard/manifest.json:6` `"tab": {"hidden": true}`；`dashboard/plugin_api.py:1-81` 仅含 FastAPI API 路由 |
| **多租户 RBAC / 用户账号体系 / 外部认证服务** | 明确 N/A | `SECURITY.md:3,9` 声明单用户实验性工具；`collab.py:3,273-282` 为本地 capability 句柄；`dashboard/plugin_api.py:29` 仅委托宿主 `_require_token` |
| **分布式调度平台 / 常驻后台守护进程 / 消息总线** | 明确 N/A | `ROADMAP.md:84-87` 明确排除；`runner.py:1`（`no daemon`）；`omp-extension.mjs:53-122` 为宿主管控的 1s `setTimeout` 轮询而非独立服务 |
| **ORM / 外部迁移框架 / Redis 或外部缓存** | 明确 N/A | `CONTRIBUTING.md:13` 声明纯标准库 Python；`bridge.py:9,295-296` 原生 `sqlite3` + JSON 列存储；全仓无 Redis/ORM 依赖 |
| **跨宿主异常终止/重启后的通用自动唤醒与全后代强杀保证** | 未覆盖 / 路线图 | `ROADMAP.md:77-81` 将通用异步唤醒列为路线图；`recovery.py:504-507` 固定输出 `coverage='uncovered', pre_exit_hook=False`；所有 close/release 回执固定 `arbitraryDetachedDescendantsProven=False` |
| **CI 自动化流水线与真实 Windows/真模型端到端回归** | 仓内缺失 / 待分别取证 | 无 `.github/workflows` 目录；`docs/publication-2026-11-18.md:25-27` 明确离线测试不覆盖真模型、Windows/PowerShell 实跑与 Telegram/宿主真实投递 |

---

## 5. 待确认重大决策（`D1`–`D6`）

详细备选方案、代价与状态见 [architecture/backlog.md](architecture/backlog.md#c-重大决策待确认d1d6) 与 [adr/README.md](adr/README.md)：

| 编号 | 决策主题 | 当前状态 | 关联切片 / ADR |
| --- | --- | --- | --- |
| **`D1`** | **ACPX Shared Runtime `fs/*` cwd 子树限制**：接受上游限制依赖 CLI 原生工具（Option A） vs 推动上游或自研 in-process 直接 ACP 适配（Option B） | `待确认` | `S10` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |
| **`D2`** | **执行运行时收敛方向**：`@botiverse/oar`（`oar_backend.py`）与 ACPX + `NativeOwner`（`agy_native.py`）的长期收口路径与并行期边界 | `待确认` | `S10` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |
| **`D3`** | **V1 SQLite 历史任务兼容窗口**：缺 `continuation_version` / `execution_policy` / `needs_session` 与无 turn 旧记录的兼容期及退场策略 | `待确认` | `S09`, `S10` · [ADR-0001](adr/0001-daemonless-sqlite-coordination-core.md) |
| **`D4`** | **`agy_swarm` 与 `agy_mode` 双字段持久化归一化**：是否收敛为单一模式字段并保留 V1 读回别名投影 | `待确认` | `S05`, `S10` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |
| **`D5`** | **未整合宿主补丁与运行态重载门禁**：`compat/hermes-silence`、SJ Jev `[SILENT]` 私有候选与 Hermes gateway 工具 schema 重载编排 | `待确认` | `S01`, `S10` · [ADR-0002](adr/0002-unified-host-ingress-and-projection-seam.md) |
| **`D6`** | **`SECURITY.md` 文档漂移修正与 CI 工作流补齐**：更新 `SECURITY.md:7` 过时的 `approve-all` 默认描述，并确定最小离线 CI 门禁 | `待确认` | `S01` · [ADR-0003](adr/0003-execution-runtime-seams-acpx-native-oar.md) |

---

## 6. 演进切片总览（`S01`–`S10`，按风险从低到高）

各切片的 7 项必填字段（风险等级、真实调用方与契约、基线兼容、精确验证命令、回退方案、独立并行写面、4 级验收条件）及波次 DAG 见 [architecture/backlog.md](architecture/backlog.md)。其中 `SCC-1: ['bridge', 'release']` 与 `SCC-2: ['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']` 仅作**人工核查优先级**（闭环回边均为惰性或定义后后置导入，**非启动死循环**），**不自动作为本批强制改动范围**，仅在受各自前提门控的 `S02`/`S08`/`S09` 中按需解环：

1. **`S01`（Low）**：Contract & Doc Parity Baseline + Drift Gate（契约与文档一致性基线与漂移门禁，含 `SECURITY.md` 边界对齐）
2. **`S02`（Low）**：Internal Package Bootstrap & Import Seam Cleanup (`contracts.py`)（包结构与双路径 `try/except ImportError` 导入接缝清理）
3. **`S03`（Low-Medium）**：Unified Public Projection & Closed-Set Redaction（统一公开投影与闭集脱敏收口）
4. **`S04`（Low-Medium）**：Shared Event Delivery Policy & Golden Cross-Language Spec（Python/OMP 共享事件投递策略与黄金夹具）
5. **`S05`（Medium）**：Unified Ingress Action/Parameter Schema & Validator（7 入口动作/参数 Schema 与校验器单一来源化）
6. **`S06`（Medium）**：Transport & ACPX Toolchain/Argv Consolidation（`transport.py` 工具链 Seam 与 `shared-prompt.cjs` registry 装配收口，不触碰 `release.py` 写面）
7. **`S07`（Medium）**：Test Suite Re-Anchoring to Public Module Interfaces（"Replace, Don't Layer"：将测试重锚至公开接口并消除子类继承重复计数与跨测试互导）
8. **`S08`（Medium-High）**：`agy_native.py` (3,669 LOC) Internal Deep-Module Decomposition（按 [ADR-0005](adr/0005-agy-native-history-reconciliation-decomposition.md) 拆解为 `agy_native_{rpc,reconcile,swarm,lifecycle}.py`，`agy_dynamic.py` 退出 24 个跨文件导入符号中的 18 个 `_` 私有函数）
9. **`S09`（High）**：Store & Recovery State-Machine Separation (`bridge.py` + `release.py` + `recovery.py`)（分离存储、状态机与持久 SQLite 围栏 `fences.py`，将 `release.py` 接入 `S06` 工具链 Seam 并引入 `AcpxReleaseBackend` 与 `NativeBackend` 兼容别名）
10. **`S10`（High / Gate-Controlled）**：Execution Runtime Convergence & Legacy Retirement Gate（受 `D1`–`D6` 显式门控的运行时收敛与遗留路径退役）
