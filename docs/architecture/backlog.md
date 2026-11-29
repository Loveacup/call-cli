# Call CLI 架构收敛待办与迭代切片池（OCS 基线 `b4bcca2`）

本文件基于基线提交 `b4bcca2`（`architecture/ocs` 分支）对 Call CLI 全量运行时模块进行 Ousterhout / `codebase-design` **Deletion Test（删除测试）** 评估，给出按风险由低到高排序的 **10 个可执行迭代切片（`S01`–`S10`）**、严格不重叠并行写面的 **Wave 并行调度 DAG**，以及 **6 项待确认重大架构决策（`D1`–`D6`）**。

> **导航与规范引用**：
> - 唯一架构总入口：[ARCHITECTURE.md](../ARCHITECTURE.md)
> - 全量 141 文件清单：[file-inventory.md](file-inventory.md)
> - 实际依赖、状态所有权与跨语言数据流：[dependencies-and-flows.md](dependencies-and-flows.md)
> - 实施进度与验收基线追踪：[progress.md](progress.md) · 独立复审台账：[independent-reviews.md](independent-reviews.md)
> - 路线图与 ADR 索引：[ROADMAP.md](../../ROADMAP.md) · [ADR 索引](../adr/README.md) · [VERIFICATION.md](../../VERIFICATION.md)
> - 唯一行为需求正本（不在此重复正文规则，仅作锚点引用）：[core-requirements.md](../../skill/references/core-requirements.md)（参见 `#控制动作与协调责任`、`#ended-owner-native-access`、`#写占用恢复合同`、`#hermes-原生来源与通知` 等章节）

---

## A. Deletion Test 与模块去留矩阵

按照 `codebase-design` 原则评估每个运行期 Python / JS / MJS / PS1 / Dashboard / Compat **Module（模块）**：区分暴露给调用方与测试的 **Interface Complexity（接口复杂度）** 与内部收敛的 **Hidden Complexity（隐藏复杂度）**，判断若删除或合并该模块，复杂度是“直接消失（说明其为浅层 pass-through）”还是“向 N 个调用者四散泄漏（说明其提供了真实 **Depth（深度）**、**Leverage（杠杆）** 与 **Locality（局部性）**）”。

> **历史数据与外部契约红线**：任何重构或合并切片均不得破坏以下既有对外契约——`runner.py` CLI flags（`--db --task --turn --launch-id --epoch`）、`dashboard/plugin_api.py` 通过 `importlib` 直接加载 `release.Release` 与 `release.NativeBackend`、`collab.py` 全部 14 个公开子命令与 JSON 输出、Hermes `__init__.py` `SCHEMA`（`call_cli`）、OMP `omp-extension.mjs` `call_cli_omp` 工具名与 Zod 参数，以及 `tasks.sqlite3` 既有 V1/V2 记录与 `release-policy.json` 规范。

| 运行时模块（LOC） | Interface Complexity vs Hidden Complexity | Deletion Test 结论 | 第一天处置 | 具体替代方案与契约保全 | 关联切片 |
| --- | --- | --- | --- | --- | --- |
| `bridge.py` (1,402) | **Interface**：`Origin`、`TurnFence`、`Store`（CRUD/游标/锁/命令/原生状态钩子）；**Hidden**：SQLite `BEGIN IMMEDIATE` 单写者路径重叠互斥（`_check_writers` + `superseded`）、`TurnFence` 触发器防迟到写、幂等命令账本与轮次结算事务。 | 删除会使并发写锁、回合围栏与命令幂等逻辑向 `collab.py`、`__init__.py`、`omp_bridge.py`、`runner.py`、`release.py`、`agy_native.py`（N=6）四散泄漏。 | **保留（经内部拆分深化）** | 在 `S09` 将混杂的 `TurnFence`/原生/OAR 状态子机拆出为清晰内部 **Seam（接缝）**，消除与 `release.py` 循环调用；保留 `Store`/`Origin`/`TurnFence` 公开导出与 V1/V2 SQLite 兼容。 | `S03`, `S09` |
| `native_continuity.py` (222) | **Interface**：`NativeStore(Store)` 窄子类；**Hidden**：Hermes `state.db` Schema 32 只读连接、32 边压缩祖先有界成环检测、仅起点 `_reset_from` 豁免、已结束 owner 只读准入与 `control_epoch` 原子递增。 | 删除会把 Hermes 私有 metadata 逻辑强塞进 `bridge.py`（污染 standalone/OMP 边界）或散落到 `__init__.py` 多个动作分支。 | **保留 (Deepen/Keep)** | 保持为 Hermes 专属 **Adapter（适配器）**（`__init__.py` `NativeStore as Store`）；在 `S02`/`S09` 把覆写 `_allows`/`_same_principal` 等私有钩子升级为显式 `PrincipalPolicy` Port。 | `S02`, `S09` |
| `collab.py` (403) | **Interface**：`Collaboration` Facade + 14 个 CLI 子命令；**Hidden**：`clients` 本地 capability 表、`ContextVar` `_polling`/`busy_timeout=0` 非阻塞读、detached `runner.py` 拉起与异常脱敏。 | 删除会直接破坏 POSIX 通用 CLI、`remote-client.cjs`/`remote-client.ps1` 远端入口及 `omp_bridge.HostBridge(Collaboration)` 继承契约。 | **保留（收薄为入口适配器）** | 保留全部公开 CLI 子命令与 `Collaboration` 方法；`S03` 抽离 `_public_task`，`S05` 抽离重复入参校验，`S02` 去掉 `omp_bridge` 对 `_polling`/`_wait_deadline` 私有变量导入。 | `S02`, `S03`, `S05` |
| `__init__.py` (272) | **Interface**：`SCHEMA`、`Coordinator`、`register(ctx)`（Hermes `call_cli` 工具）；**Hidden**：`HERMES_SESSION_*` 来源及展示上下文采集、Hermes `terminal` 工具派发（`heartbeat=60`）、`local_toolchain_bin` 注入与插件开关门禁。 | 删除会破坏 `plugin.yaml` 声明的 Hermes 原生工具契约与 `HERMES_SESSION_*` 强来源隔离。 | **保留（收薄为宿主适配器）** | 严格保留 `SCHEMA`、`Coordinator.handle` 与 `register(ctx)`；`S03` 将 `Coordinator.public` 迁入共享投影模块，`S05` 将 `_handle` 重复字段校验委托共享 Schema 校验器。 | `S03`, `S05` |
| `omp_bridge.py` (215) | **Interface**：`HostBridge(Collaboration)` + stdin JSON one-shot CLI（`bind`/`observe`/`args`）；**Hidden**：`omp_hosts` SHA-256 capability 校验、未绑定只读 `observe`、宿主机秘钥字符串擦除、`owned_by_bound_host` 计算。 | 删除会把 OMP capability 哈希校验泄漏到 JS 层或迫使 OMP 退化为无身份绑定的 `collab.py --client`。 | **保留（收薄为宿主适配器）** | 保持与 `omp-extension.mjs` 的 stdin JSON 协议；`S03` 统一 `HostBridge.public`，`S05` 统一 `allowed` 动作白名单校验，`S02` 消除对 `collab` 私有上下文变量依赖。 | `S02`, `S03`, `S05` |
| `omp-extension.mjs` (275) | **Interface**：`createAdapter(pi)` + `register(pi)`（`call_cli_omp` 工具与 `session_before_*`/`session_shutdown` 清理）；**Hidden**：并发 `pendingBindings` 合并、1s 非重叠 `wait0` 轮询、`revision` 竞态防抖、`attentionTurns` 去重与 `followUp` 入队。 | 删除会使 OMP 原生插件失去宿主身份注入与非阻塞 follow-up 通知能力。 | **保留 (Keep)** | 保留 `call_cli_omp` 与 `detach()` 契约；`S04` 将内联过滤表与 `events.classify_event_delivery` 通过 Golden Spec 对齐，`S05` 将前端参数守卫对齐统一 Schema。 | `S04`, `S05` |
| `runner.py` (118) | **Interface**：CLI（`--db --task --turn --launch-id --epoch`）、`run_task()`、`control()`；**Hidden**：原子认领队列轮次、`capture_runner_identity` PID 指纹采集、`publish()` 实时降噪与单次终态事务广播。 | 删除会使进程认领校验、事件发布降噪与崩溃兜底 `unknown` 结算向 4 个入口各自复制。 | **保留 (Deepen/Keep)** | 保持 CLI flags 不变；`S02` 消除函数内交叉延迟导入，`S04` 固化 `publish()` 投递分类与 `delivery_class` 契约。 | `S02`, `S04` |
| `backends.py` (172) | **Interface**：`TurnResult`、`BACKENDS`、`EXPLICIT_BACKENDS`、`ModelSelectionError`、`backend_for()`、`prepare_start()`；**Hidden**：AGY 简称有限语法解析、模式/路由冲突拒收与 `oar`/`acpx` 分发。 | 删除会把 AGY 简称解析与多后端路由冲突检查复制到 `__init__.py`、`collab.py`、`omp_bridge.py`、`runner.py`（N=4）。 | **保留（经 `S02` 解环）** | 在 `S02` 将 `TurnResult`/`ModelSelectionError`/后端协议抽象迁入纯底层 `contracts.py`，彻底打破与 `acpx_backend.py`、`agy.py`、`oar_backend.py` 的双向导入环。 | `S02`, `S10` |
| `acpx_backend.py` (553) | **Interface**：`AcpxBackend`（`prepare_start`/`control`/`apply_selection`/`transport`/`run`）；**Hidden**：非阻塞 `selectors` 三线程 I/O、`120s` 启动受理超时、600s `ReviewTracker`、`shared-prompt.cjs` 跨平台控制与 `AUTH_REQUIRED`/`TIMEOUT`/`AGENT_DISCONNECTED` 诊断。 | 删除会把 ACPX 会话创建、非阻塞流读与 Windows 结构化 `agentArgv` 分支散落到 `runner.py` 与 `agy.py`。 | **保留 (Deepen/Keep)** | `S02` 消除对 `backends.TurnResult` 与 `updates` 延迟环；`S06` 统一本地/远端 toolchain 与 Windows/POSIX control 参数拼装 Seam。 | `S02`, `S06` |
| `agy.py` (187) | **Interface**：`AgyBackend(AcpxBackend)` + AGY 政策/诊断纯函数（`permission_mode`、`prompt_guidance`、`fatal_error`、`is_board_navigation_only`、`is_standalone_incomplete_diagnostic`、`outcome_note`）；**Hidden**：AGY 专属失败语义与审批文本。 | 若整文件删除，AGY 独有终态识别会散入 `agy_native.py`、`agy_dynamic.py`、`oar_backend.py`、`acpx_backend.py`（N=4）；但 `AgyBackend.run/control` 回调 `backends.backend_for` 属于冗余绕路。 | **保留（解环并保留策略单源）** | `S02` 消除 `AgyBackend -> backends.backend_for -> OarBackend` 回调绕路（由 `backends.backend_for` 直接路由）；保留 `agy.py` 作为 AGY 唯一语义/诊断策略模块，不再向 `agy_native.py` 做交叉回跳。 | `S02`, `S06` |
| `agy_native.py` (3,669) | **Interface**：外部主入口仅 `run_native(store, task, emit, policy)`（另含 `NativeOwner`、`ProtocolError`、回放辅助导出）；**Hidden**：3,669 行混杂 JSON-RPC 客户端、目录回读、历史增量与降级恢复、`swarm`/`teamwork` 交接分类、未完问句阻塞与原子卸载清理。 | 删除会直接丧失 AGY 原生 single/swarm/teamwork/dynamic 控制面，复杂度是协议本质而非浅封装。 | **保留并内部拆解 (`S08`)** | 保持 `run_native` 与 `NativeOwner`/`ProtocolError` 对外接口；在 `S08` 内部拆为 `agy_native_rpc`、`agy_native_reconcile`、`agy_native_swarm`、`agy_native_lifecycle` 四个内部深模块，并合并 `snapshot`/`snapshot_tolerant` 及 live/degraded 重复记账。 | `S08`, `S10` |
| `agy_dynamic.py` (658) | **Interface**：`run_dynamic(...)`；**Hidden**：`/run-workflow` `Script` 128KB UTF-8 SHA-256 校验（禁 `ScriptPath`）、`native-skip` vs 单次 `permission` 审批流、显式拒绝 `blocker_interaction_seq`、父输出与卸载回执。 | 删除会丢失 Dynamic 模式或导致 `agy_native.py` 膨胀至 4,300+ 行；但当前行 8–42 导入 `agy_native` 20+ 个 `_` 私有函数且行 461–581 重复了降级补救循环。 | **保留（经 `S08` 消除私有耦合与重复循环）** | 在 `S08` 通过共享内部历史对账核心（替代 20+ `_` 私有符号跨文件导入），只保留 Dynamic 独有的 `run_workflow` Script 身份守卫与权限状态机。 | `S08`, `S10` |
| `oar_backend.py` (554) + `oar-bridge.mjs` (479) | **Interface**：`OarBackend`（`control`/`run`）+ `oar-bridge.mjs` NDJSON stdin/stdout ESM 桥；**Hidden**：`CALL_CLI_OAR_DIST` 校验、`outsideTurn` 事件隔离、`steer` 请求-回声审计与单 owner `oar_cleanup` 证明；`oar-bridge.mjs:111-158` 额外内嵌了 `buildScriptedTurnHandler` 测试桩。 | 删除会移除 `backend='oar'` 与当前唯一真实 `steer` / `outsideTurn` 适配器；但运行期脚本桥内嵌 scripted 测试桩违反生产/夹具分离。 | **保留（实验隔离；受 `D2` 门控进 `S10`）** | `S10`（受 `D2` 门控）将 `buildScriptedTurnHandler` 从 `oar-bridge.mjs` 剥离至 `fixtures/`；长期是否收敛替代或退场由待确认决策 `D2` 决定。 | `S02`, `S10` |
| `recovery.py` (512) | **Interface**：`resource_recovery_projection`、`lost_runner_settlement_projection`、`diagnostic_projection`、`recovery_card`、`capture_runner_identity`、`inspect_runner_liveness`、`public_close_receipt`；**Hidden**：闭集枚举白名单脱敏、`ps -ww`+`os.kill` 僵尸/PID 复用识别、共享失终态结算判定。 | 删除会把 PID 复用校验与闭集脱敏分散到 `collab.py`、`__init__.py`、`omp_bridge.py`、`bridge.py`、`release.py`（N=5）。 | **保留 (Deepen/Keep)** | 保留并深化；`S03` 将投影逻辑接入统一公开投影体系，`S09` 将 `release.py` 导入的 `_is_settled_missing_final`/`_runner_inactive` 提升为正式公开接口。 | `S03`, `S09` |
| `release.py` (1,000) | **Interface**：`Release`、`NativeBackend`（`S09` 引入 `AcpxReleaseBackend` 并保留 `NativeBackend = AcpxReleaseBackend` 兼容别名）、`BackendFailure`、`safe_diagnostic`、`release_resources`、`settle_lost_runner`、`release_only_task`、`close_task`、`recover_native`；**Hidden**：`release_*`/`task_revisions` DDL 与触发器、`release-policy.json` 校验、`state.db` 核验、二阶段 fence -> close/probe 提交。 | 删除会直接破坏 `dashboard/plugin_api.py`（`Release`/`NativeBackend`）及三端全部 `close`/`reconcile`/`release_only`/`settle_lost_runner`。 | **保留（经 `S09` 拆清 `bridge` 纠缠与接入 Seam）** | 严格保留 `Release`、`NativeBackend`（含独立 `importlib` 文件加载兼容性！）、`close_task`、`recover_native`、`settle_lost_runner`；**`S06` 不编辑 `release.py`**，由 `S09` 将其接入 `transport.py`（`S06`）统一工具链 Seam、引入 `AcpxReleaseBackend`（保留 `NativeBackend` 兼容别名），并切断 `bridge.py <-> release.py` 循环调用、消除 `_ExistingStore` 与 `Store._save`/`_owned` 私有访问。 | `S02`, `S09`（`S06` 仅读契约，不写） |
| `dashboard/plugin_api.py` (81) & `dashboard/manifest.json` (8) | **Interface**：FastAPI `APIRouter`（`/release/prepare`、`/release/receipt`、`/release/reconcile`、`/release`）；**Hidden**：Hermes 敏感 HTTP 鉴权门禁、仅 default profile 限制与请求体严格校验。 | 删除会切断操作员受限 HTTP 释放通道（`test_release_routes.py`）。 | **保留 (Keep)** | 保持无包环境下通过 `importlib.util.spec_from_file_location` 加载 `release.py` 的契约（由 `S02` 保障 `release.py` 导入解耦与 `S09` 保持兼容别名）。 | `S02`, `S09` |
| `plugin.yaml` (17) | **Interface**：Hermes 插件声明清单（`name: call-cli`、`provides_tools: [call_cli]`、`config_schema: {enabled, local_toolchain_bin}`）；**Hidden**：宿主配置校验入口（无主动运行代码）。 | 删除会使 Hermes 宿主无法发现 `call_cli` 插件或绑定 `enabled`/`local_toolchain_bin` 配置项。 | **保留 (Keep)** | 保持 `config_schema` 键名与语义不变；新增内部 `.py` 模块无需修改本文件（仅随物理闭包部署清单分发）。 | `S01`, `S06` |
| `events.py` (394) | **Interface**：`QUIET_REVIEW_SECONDS`、`ROUTINE_DIAGNOSTIC_REASONS`、`IncompleteQuestion`、`EventDecoder`、`is_routine_diagnostic`、`classify_event_delivery`、`ReviewTracker`、`safe_tool_*`；**Hidden**：64KB 行缓冲溢出标记、4 类诊断白名单、600s 静默/空转区分算法。 | 删除会使事件解码、半行问题保护与 600s 复核逻辑在 `acpx_backend.py`、`oar_backend.py`、`agy_native.py`、`agy_dynamic.py`、`runner.py`（N=5）间重复五份。 | **保留（经 `S04` 升级为跨语言单源策略）** | `S04` 补充 `delivery_class` / Golden JSON 规范导出，使 `runner.py` 与 `omp-extension.mjs` 共享同一语义真源，杜绝规则漂移。 | `S04` |
| `skills.py` (173) & `skill-stage.cjs` (69) | **Interface**：`SKILLS_SCHEMA`、`normalize`、`snapshot`、`stage`、`guidance`、`cleanup`；JS `run(request)`；**Hidden**：符号链接/秘钥文件排除、SHA-256 清单钉住、并发 `mkdir` `EEXIST` + `lstat` 竞态防御。 | 删除会破坏跨设备按任务快照与 `CALLCLI_SKILL` 核验能力。 | **保留 (Keep)** | 已构成清晰 Python 快照编排 + 目标端无状态 JS 执行垂直 Seam，维持现状（可随后续稳定清理 `try/except ImportError` 样板）。 | `S02` |
| `transport.py` (59) | **Interface**：`local_toolchain_env`、`command`、`protocol_prompt`、`device_identity`；**Hidden**：POSIX `shlex.quote` + PATH 注入、PowerShell UTF-16LE Base64 编码、`ssh -G` 身份解析与协作协议前缀。 | 删除会使 SSH 命令转义与安全参数正则向 7 个 Python 调用方扩散。 | **保留（经 `S06` 收拢工具链 Seam）** | `S06` 在 `transport.py` 建立统一工具链解析 Seam（保持 `local_toolchain_env(bin_dir)` 向后兼容签名）并由 `updates.py` 率先消费；`release.py`（`NativeBackend` -> `AcpxReleaseBackend`）留在 `S09` 接入该 Seam。 | `S06` |
| `updates.py` (89) | **Interface**：`device_lock`、`registry_version`、`update_decision`、`ensure_current`；**Hidden**：`fcntl.flock` 设备锁、npm 官方仓库来源验证、跨平台 `ps`/`Win32_Process` 忙碌探测。 | `device_lock` 被 N=4 调用方共用，`ensure_current` 被 N=2 执行端共用；删除会导致设备锁与版本探测重复实现。 | **保留（经 `S06` 对齐工具链环境）** | 保持 `device_lock` 与 `ensure_current` 公开接口；`S06` 使 `ensure_current` 复用 `transport.py` 统一本地工具链环境变量 Seam（不遗漏 bundled-first 场景）。 | `S02`, `S06` |
| `git_worktree.py` (1,262) | **Interface**：7 个纯标准库函数及单行 JSON CLI（`init-repo`..`cleanup`）；**Hidden**：系统根目录/Home 防护、仓外同级校验、脏目标重叠拦截与冲突现场保留。 | 零内部运行时耦合；删除会去除 Hermes 并行/写隔离 worktree 原语（`test_worktree_collab.py` 1,109 行）。 | **保留 (Keep)** | 保持纯标准库、无 daemon、不写 SQLite 边界，不修改 `bridge._check_writers` 与 `call_cli` 工具 Schema。 | `S01` |
| `shared-prompt.cjs` (496) | **Interface**：`run`、`control`、`loadRuntime`、`loadAuth`、`resolveConfiguredAgentArgv`、`splitCommandLine`、`renderArgvIdentity`；**Hidden**：ACPX 0.22.0 `SharedAcpRuntime` 与 `0.22.0` idle embedded 恢复、`watchSession` 1s 被动鉴权探针。 | 删除会使 ACPX 执行传输与 Windows `agentArgv` 控制全部失效，`release-backend.cjs` 与 `models.cjs` 亦无法加载运行时。 | **保留（经 `S06` 抽取共享注册表 Seam）** | `S06` 将其与 `release-backend.cjs` 间重复的 `agentRegistry` / `omp` / `agy` override 装配抽为共享 helper 导出，消除版本/作用域策略分叉且不泄露 `loadAuth`。 | `S06` |
| `release-backend.cjs` (218) | **Interface**：`closeTarget`、`probeTarget`、`failureReason` + CLI stdin 入口；**Hidden**：5 字段强绑定校验、`findSession === undefined` 负向读回、严格闭集诊断枚举。 | 独立承担“绝不加载 auth、绝不提交 prompt”的无认证释放证明隔离层；但内部与 `shared-prompt.cjs` 重复了部分 `agentRegistry` 构造。 | **保留（维持无认证边界，在 `S06` 复用底层装配）** | 保持独立无认证可执行入口与 `Strict Native Release Proof` 协议，在 `S06` 消费 `shared-prompt.cjs` 导出的共享 registry helper。 | `S06` |
| `models.cjs` (17) | **Interface**：`discover(cwd)` + `node models.cjs [cwd]`；**Hidden**：仅 12 行调用 `shared-prompt.cjs:loadRuntime` + `sdk.inspectAgentModels` 并打印脱敏 stderr。 | **未通过纯深度测试**：17 行浅层 pass-through；若内联为 `shared-prompt.cjs` 子命令复杂度即消失。但该命令已在 `skill/references/agy-models.md` 与 `test_native_agy.py` 作为独立 CLI 文档化。 | **归一 / 可选内联（仅经 `S06`/`S10` 门控迁移）** | `S06` 阶段保持 `models.cjs` CLI 契约兼容（可转委托 `shared-prompt.cjs` 共享 discover 原语）；待 `S10` 确认无外部脚本直接依赖 `node models.cjs` 后再决定是否退休薄壳。 | `S06`, `S10` |
| `remote-client.cjs` (47) & `remote-client.ps1` (62) | **Interface**：各自独立的跨设备 CLI 包装器（`--host --entry --db ... -- ACTION`）；**Hidden**：POSIX `shlex` / PowerShell UTF-16LE Base64 + `base64 -D` 编解码、4 MiB 输出上限与 `do_not_replay: true` 包络。 | 不能合并为单文件：Windows Codex `workspace-write` 沙箱下 Node `spawn(ssh)` 实测 `EPERM`，必须依赖 `.ps1`；POSIX 端则需 `.cjs`。但二者与 `transport.py` 重复了硬编码 SSH `PATH` 与校验正则。 | **保留双载体（经 `S06` 对齐跨语言契约）** | 保持双文件跨平台共存；`S06` 通过跨语言参数/错误包络 Golden Spec 与统一 `PATH` 约定测试，保证 `.py`/`.cjs`/`.ps1` 语义同步不漂移。 | `S06` |
| `codex-ssh.cjs` (225) | **Interface**：`--cwd --timeout-seconds --codex-bin -- app-server \| exec`；**Hidden**：Windows Task Scheduler COM、唯一桌面会话探测、`127.0.0.1` 临时 socket + 256-bit capability 与树清理。 | 零 Python 核心依赖；删除会导致 Windows OpenSSH Session 0 下 Codex `0xC0000142` 无法启动。 | **保留 (Keep)** | 保持零核心耦合的独立边界，纳入 `S01` 契约清单与 `S06` Windows 传输校验回归。 | `S01`, `S06` |
| `compat/hermes-silence/*` (6 文件) | **Interface**：`check.py` 只读校验 + `run_tests.py` 沙箱回归 + `hermes-2bd378ed-silence.patch`；**Hidden**：锁定 Hermes 上游精确提交 `2bd378ed` 的 10 文件静默兼容补丁。 | **零运行时引用**：删除对 Call CLI 全部协调/执行功能毫无影响，仅属临时上游兼容包。 | **删除或内联（仅经 `D5` 门控退场）** | 受 `D5` 门控管理：当目标上游 Hermes 版本已内置等价修复且不再支持 `2bd378ed` 基线时，按其 `README.md` 流程完整移除目录，绝不合入 Call CLI 核心。 | `S10` (`D5`) |

### 待新建/收敛深模块摘要（与 Deletion Test 互证）

为避免陷入 `DEEPENING.md` 警告的“单一适配器假接缝（one-adapter hypothetical seam）”，本重构仅在 **确有 >= 2 个真实适配方/调用方** 的位置建立新 Seam：
1. `contracts.py`（`S02`）：服务于 `backends.py`、`acpx_backend.py`、`agy.py`、`oar_backend.py`、`runner.py` 5 个模块，消灭 4 组循环导入并收口 `TurnResult`/`Backend` 协议。
2. `projection.py`（`S03`）：服务于 `__init__.py`、`collab.py`、`omp_bridge.py`、`recovery.py` 4 个消费者，将 3 份重复的 `public` 脱敏投影与闭集裁剪收为一处（`Locality`）。
3. `ingress_schema.py`（`S05`）：服务于 `__init__.py`、`collab.py`、`omp_bridge.py` 及 `omp-extension.mjs` 4 个入口适配器，将 4 份重复动作/字段校验表收为单源声明。
4. `agy_native` 内部私有子模块（`S08`）：纯内部 Seam（`agy_native_rpc`、`agy_native_reconcile`、`agy_native_swarm`、`agy_native_lifecycle`），外部入口与测试仅跨 `agy_native` / `runner` 接口交互，不对外暴露内部实现细节。

---

## B. 按风险排序的迭代切片任务池（`S01`–`S10`）与并行 Wave DAG

### 静态导入基线与 SCC 核查边界（`python-imports.json` 对账）

基于只读 AST 静态导入清点（`baseline.Gz1vkd/python-imports.json`，覆盖范围：`Tracked top-level Python runtime modules. Syntactic imports include lazy/conditional; no dynamic resolution or JS.`）：
- **全局体量**：`19` 个顶层 Python 运行时模块，共 `63` 条唯一语法依赖边 `(module -> dep)`，分布于 `129` 个 AST `import` 行点位；另有 `4` 个零内部依赖叶模块（`events`、`git_worktree`、`recovery`、`transport`）。
- **强连通分量（SCC）现状（2026-11-29 更新）**：
  - `SCC-1`：`bridge <-> release`（`['bridge', 'release']`，未动，留 `S09`）；
  - `SCC-2`（原 `acpx_backend` / `agy` / `agy_dynamic` / `agy_native` / `backends` / `oar_backend` 六模块）**已收敛为 `['agy_dynamic', 'agy_native']`**：`acpx_backend`、`agy`、`backends`、`oar_backend` 均已出环；
  - 新增三个低层模块：`agy_lines`（零内部依赖）、`agy_policy`（仅依赖 `agy_lines`）、`backend_contract`（零内部依赖）。
- **明确边界声明（严禁误判）**：
  1. **人工核查优先级（Human Audit Priorities）**：上述 2 个 SCC 仅标示跨模块边界核查与评审关注重点；
  2. **不是启动死循环（Not Startup Import Deadlocks）**：全部闭环回边均为函数作用域延迟导入（`bridge:1348,1350`、`acpx_backend:203,205`、`agy:166,168,173,175,181,183`、`backends:47,49`、`oar_backend:102,104`、`agy_native:2346,2348,2624,2626`）或模块常量定义完成后的尾部晚绑定（`agy_native:1724,1730` -> `agy`），顶层模块加载期不存在循环阻塞；
  3. **不自动把这些组作为本批必改范围（Not Automatically Forced Into Immediate Batch Edits）**：`S02`、`S08`、`S09` 仅在明确排期后按需执行（demand-driven / gated slices），而非 SCC 切片（`S01`、`S03`、`S04`、`S05`、`S06`）无需触碰任何 SCC 内部结构即可独立推进。

### Wave 并行调度 DAG（严格无重叠写面）

```mermaid
flowchart TD
    W1A["Wave 1: S01 文档与契约基线 (Low)"]
    W1B["Wave 1: S02 contracts.py 解环与导入 Seam (Low)"]
    W2A["Wave 2: S03 统一公开投影与闭集脱敏 (Low-Med)"]
    W2B["Wave 2: S04 共享事件投递策略与跨语言规范 (Low-Med)"]
    W3A["Wave 3: S05 统一入口动作/参数 Schema 与校验器 (Med)"]
    W3B["Wave 3: S06 传输与 ACPX 工具链/Argv Seam 收口 (Med)"]
    W4["Wave 4: S07 测试重锚至公开接口 (Med)"]
    W5A["Wave 5: S08 agy_native.py 内部深模块拆解 (Med-High)"]
    W5B["Wave 5: S09 Store 与恢复状态机分离 (High)"]
    W6["Wave 6: S10 执行层收敛与遗留兼容门控退场 (High / Gated by D1..D6)"]

    W1B --> W2A
    W1B --> W2B
    W1A --> W3A
    W2A --> W3A
    W2B --> W3A
    W1A --> W3B
    W1B --> W3B
    W2B --> W3B
    W3A --> W4
    W3B --> W4
    W4 --> W5A
    W4 --> W5B
    W5A --> W6
    W5B --> W6
```

> **并发安全说明**：同一 Wave 内任意两个切片的 `独立并行写面` 经核对**文件级零交集**，可直接由协调者在仓外同级 worktree（参见 `git_worktree.py` 及 `bridge.py:_check_writers` 互斥原则）中并行派工并串行 `converge`，互不触发目录锁冲突或合并冲突；Wave 5 中 `S08` ∥ `S09` 额外约定在 `S10` 前冻结保留 `Store.native_*` 与 `NativeOwner` 既有方法签名，确保接口与写面双重隔离。

### Wave-by-Wave 并行写面零交集证明矩阵（Wave 1–6）

> **跨文档口径说明（写面 vs 只读契约引用）**：[file-inventory.md](file-inventory.md) 第 `对应切片` 列与 [dependencies-and-flows.md](dependencies-and-flows.md) 表 A 记录某个文件在演进过程中**被审计、被引用或作为回归护栏验证**的所有关联切片；而下表严格限定每个切片**实际允许编辑/新建的文件集合（Write Surface）**，确保同一 Wave 内两两切片文件写集交集恒为空集（`∅`）。

| Wave | 并行切片 | 实际可编辑 / 新建写面（Write Surface） | 只读契约 / 回归护栏引用（不写入，交叉对齐 `file-inventory.md` / `dependencies-and-flows.md`） | 跨 Wave / 冻结接口不变量 | 两两写面交集判定 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Wave 1** | `S01` ∥ `S02` | **`S01`**：`SECURITY.md`, `CONTRIBUTING.md`, `docs/configuration.md`, `docs/integrations.md`, `docs/usage.md`, `test_contract_parity.py`（新）, `.github/workflows/offline-checks.yml`（新，受 `D6` 门控）<br>**`S02`**：`contracts.py`（新）, `backends.py`, `agy.py`, `acpx_backend.py`, `oar_backend.py`, `updates.py`, `native_continuity.py`, `test_import_seams.py`（新） | **`S01`**：`VERIFICATION.md`（参考 `:473` 对齐 `CONTRIBUTING.md:16`）, `plugin.yaml`, `git_worktree.py`, `codex-ssh.cjs`, `test_worktree_collab.py`, `test_codex_ssh.cjs`<br>**`S02`**：`__init__.py`, `collab.py`, `omp_bridge.py`, `release.py`, `bridge.py`, `skills.py`, `dashboard/plugin_api.py`, `test_backends.py`, `test_skills.py`, `test_skill_stage.cjs`, `test_native_skills.py`（剩余双模式导入样板与 `omp_bridge.py:9` 私有 `ContextVar` 迁移随下游所属切片清理） | `backends` 保留 `TurnResult` / `ModelSelectionError` / `EXPLICIT_BACKENDS` 兼容 re-export；三种 Python 加载模式保持兼容 | **`Write(S01) ∩ Write(S02) = ∅`** |
| **Wave 2** | `S03` ∥ `S04` | **`S03`**：`projection.py`（新）, `__init__.py`, `collab.py`, `omp_bridge.py`, `recovery.py`, `test_projection.py`（新）<br>**`S04`**：`events.py`, `runner.py`, `omp-extension.mjs`, `fixtures/delivery_policy_golden.json`（新）, `test_reporting_timecheck.py`, `test_omp_extension.mjs` | **`S03`**：`bridge.py`（`Store`、`build_runtime_links`、`sanitize_label` 保持只读直至 `S09`）、`test_omp_bridge.py`、`test_recovery_card.py`、`test_recovery_status.py`、`test_safe_diagnostics.py`<br>**`S04`**：`acpx_backend.py`, `agy_dynamic.py`, `agy_native.py`（复用 `ReviewTracker` 延至 `S08`）、`test_runner.py`, `test_navigation_protocol.py`, `test_safe_diagnostics.py` | `Coordinator.public` / `Collaboration.public` / `HostBridge.public` 原签名不破坏；`Store.events` 全量入库零改动 | **`Write(S03) ∩ Write(S04) = ∅`** |
| **Wave 3** | `S05` ∥ `S06` | **`S05`**：`ingress_schema.py`（新）, `fixtures/ingress_schema_golden.json`（新）, `__init__.py`, `collab.py`, `omp_bridge.py`, `omp-extension.mjs`, `test_ingress_schema.py`（新）, `test_omp_extension.mjs`<br>**`S06`**：`transport.py`, `updates.py`, `acpx_backend.py`, `agy.py`, `shared-prompt.cjs`, `release-backend.cjs`, `models.cjs`, `remote-client.cjs`, `remote-client.ps1`, `test_release_toolchain.py`, `test_shared_prompt.cjs`, `test_release_backend.cjs`, `test_remote_client.py` | **`S05`**：`test_omp_bridge.py`, `test_plugin.py`, `test_collab.py`, `test_writer_recovery.py`<br>**`S06`**：**`release.py`（延后至 `S09` 接入统一工具链 Seam）、`__init__.py`（延用 `transport.local_toolchain_env` 兼容签名）**、`oar-bridge.mjs`（延后至 `S10`）、`plugin.yaml`, `codex-ssh.cjs`, `test_native_release.py`, `test_native_shared.py`, `test_native_skills.py`, `test_native_agy.py`, `test_control_identity.cjs`, `test_models.cjs`, `test_codex_ssh.cjs`, `test_remote_client_ps.ps1`, `test_review_regressions.py` | **`S06` vs `S09` 写面边界**：`S06` 在 `transport.py` 建统一工具链 Seam 并保留 `local_toolchain_env(bin_dir)` 签名，在 `shared-prompt.cjs` 导出共享 registry helper；因此 `S06` 不触碰 `__init__.py` 或 `release.py` | **`Write(S05) ∩ Write(S06) = ∅`** |
| **Wave 4** | `S07`（独占） | **`S07`**：`fixtures/*`（新建共享测试夹具如 `fixtures/harness.py`）、现有跨耦合与隐式 `HOME` 依赖的 `test_*.py` 及 `test_shared_prompt.cjs`（如 `test_runner.py`、`test_updates.py`、`test_native_shared.py`、`test_native_skills.py`、`test_shared_prompt.cjs`、`test_review_findings.py`、`test_close_safety.py`、`test_c1_successor_close.py`、`test_old_session_lock.py`、`test_lost_runner_recovery.py`、`test_plugin.py`、`test_agy_native_owner.py`、`test_dispatch.py` 等） | 全 19 个根 `.py` 运行时模块、9 个运行期 `.cjs/.mjs/.ps1` 文件、`dashboard/*`、`skill/*`、`docs/*` 全部零改动 | 禁止新建对运行时 `_` 私有符号导入；消除裸干净 `HOME` 下 `$HOME/.hermes/cache/scratch` 隐式依赖；删除浅层重复测试前须由公开接口测试接管场景 | 单切片独占 Wave 4，无并写冲突 |
| **Wave 5** | `S08` ∥ `S09` | **`S08`**：`agy_native.py`, `agy_dynamic.py`, `agy_native_rpc.py`（新）, `agy_native_reconcile.py`（新）, `agy_native_swarm.py`（新）, `agy_native_lifecycle.py`（新）, `test_agy_native_decomposition.py`（新）<br>**`S09`**：`bridge.py`, `release.py`, `recovery.py`, `native_continuity.py`, `fences.py`（可选新）, `test_store_fences.py`（新） | **`S08`**：`bridge.py` (`Store.native_*`)、`events.py` (`ReviewTracker`)、`test_swarm_thin.py`, `test_teamwork_thin.py`, `test_interruption_continuity.py`, `test_history_status_diagnostic.py`, `test_native_history_candidate.py`, `test_native_agy.py`<br>**`S09`**：`transport.py`（直接接入 `S06` 已建 Seam）、`dashboard/plugin_api.py`（只读加载契约）、`__init__.py`、`collab.py`、`omp_bridge.py`、`runner.py`、`test_bridge.py`, `test_release.py`, `test_release_workflow.py`, `test_reconcile.py`, `test_release_routes.py`, `test_runner.py`, `test_recovery_card.py` | 冻结 `Store.native_*` / `Store.oar_*`、`run_native` / `NativeOwner` 与 `dashboard/plugin_api.py` 签名；**`S09` 在 `release.py` 接入 `transport.py`（`S06`）工具链 Seam 并引入 `AcpxReleaseBackend`（保留 `NativeBackend = AcpxReleaseBackend` 兼容别名）** | **`Write(S08) ∩ Write(S09) = ∅`** |
| **Wave 6** | `S10`（独占 / 门控） | **`S10`（按 `D1`–`D6` 子决策逐批解锁）**：`oar-bridge.mjs` + `fixtures/`（`D2` 剥离测试桩）、`compat/hermes-silence/*`（`D5` 解锁删除）、`backends.py` + `bridge.py` + `runner.py`（`D3`/`D4` 解锁简化 V1）、`models.cjs` + `skill/references/agy-models.md`（若薄壳退场） | 全仓 `test_*.py`、`test_*.cjs/.mjs`、`docs/integrations.md#运行时依赖闭包` 与真实宿主环境回归门禁 | 任一删除均须已有对应决策书面确认且前置宿主/原生探针完成 | 单切片（或按互斥子 PR 分批）独占 Wave 6 |

---

### `S01`（Low）：Contract & Doc Parity Baseline + Drift Gate

1. **风险等级与排序依据**：`Low`。纯文档对齐与只读静态门禁检查脚本，零运行时逻辑修改、零数据库结构变化、零执行后端副作用。作为全盘重构前的契约快照基线，必须最先确立以锁定漂移。
2. **真实调用者与对外契约**：人类维护者、各发起端 AI（读取 `SKILL.md` / `docs/*.md`）、GitHub/本地门禁；必须保持 `skill/references/core-requirements.md` 唯一需求正本权威，并修复 `SECURITY.md:7` 与实际 `b4bcca2` 默认策略（`skip-permissions` / `native-skip`）间的事实漂移，显式标注当前无 `.github/workflows` CI（受 `D6` 决定是否在本片启用离线 workflow），同时对齐 [VERIFICATION.md:473](../../VERIFICATION.md#reproducing-local-tests) 与 [CONTRIBUTING.md:16](../../CONTRIBUTING.md#local-checks) 之间的干净 `HOME` `$HOME/.hermes/cache/scratch` 前置条件说明。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - 当前 `SECURITY.md:7` 仍写 *"new AGY tasks default to persisted `agy_approval: approve-all`"*，与 `agy.py:132-137` 和 `acpx_backend.py:40` 的 `skip-permissions`/`native-skip` 默认值矛盾；仓库无自动化脚本核对 `collab.py`、`__init__.py:SCHEMA`、`omp-extension.mjs:actions/fields` 及文档链接一致性；历史 `tasks.sqlite3` 中缺少 `execution_policy` 的旧记录仍保持兼容，不得在文档中宣称自动扩权。
   - **干净 `HOME` 临时目录前置不一致与测试隔离对账**：`VERIFICATION.md:473-474` 显式要求 `mkdir -p "$HOME/.hermes/cache/scratch"` 并设置 `TMPDIR="$HOME/.hermes/cache/scratch"`，而 `CONTRIBUTING.md:16` 直接运行 `python3 -B -m unittest discover -v` 却遗漏该目录前置。独立干净 `HOME`/`TMPDIR` 实测对照表明：在**未预建** `$HOME/.hermes/cache/scratch` 的裸干净 `HOME` 下，**未改动原版 `b4bcca2`** 触发 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次，另 opt-in `test_native_shared.py`、`test_native_skills.py` 同样依赖该路径）与 `test_shared_prompt.cjs:185,485` **2** 项 Node 失败（**绝不记作原版 `b4bcca2` 原样全绿**）；而在**预建** `.hermes/cache/scratch` 下，Node 全套通过（**`121 pass / 0 fail / 2 skip`**，共 `123` 项，exit `0`）。另据 [independent-reviews.md](independent-reviews.md)，独立分支 `architecture/test-isolation` 候选提交 `9d3050d`（解决 `test_shared_prompt.cjs:185,485`）与 **`b26d3b3`**（父提交 `9d3050d`，解决 `test_runner.py:34` 与 `test_updates.py:62`，**均未合入 `architecture/ocs`**）已双双通过独立复审 **`PASS`**；`b26d3b3`（含 `9d3050d`）在全新干净 `HOME`/`TMPDIR` 下实测全量 Python **`Ran 680 tests in 852.386s, OK (skipped=18)`（exit `0`）** 与 Node 全套 **`123 tests, 121 pass, 2 skipped`（exit `0`）**。待 `b26d3b3` 整合后，`S07` 的 `.hermes/cache/scratch` 解耦范围收窄为 opt-in `RUN_NATIVE_ACPX_TESTS=1` 的 `test_native_shared.py` 与 `test_native_skills.py`（含 `realpath` 归一化校验）；在 `S07` 彻底收口且 `b26d3b3` 未合入 `architecture/ocs` 前，必须在 `S01` 对齐 `CONTRIBUTING.md:16` 与 `VERIFICATION.md:473-474` 文档说明。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_contract_parity`（新增契约一致性单测：断言 `__init__.py:SCHEMA['parameters']['properties']['action']['enum']`、`omp_bridge.py` `allowed` 动作集、`omp-extension.mjs` `actions`/`fields`、`collab.py` argparse 子命令、`SECURITY.md` 默认策略陈述、`CONTRIBUTING.md` 与 `VERIFICATION.md` 干净 `HOME` 前置一致，以及所有 Markdown 相对链接均一致，预期全 PASS、exit 0）。
   - `python3 -B collab.py --help && python3 -B collab.py start --help && python3 -B git_worktree.py --help`（预期 exit 0，输出与文档一致）。
   - `git diff --check`（预期 exit 0，无空白/冲突标记错误）。
5. **回退方案**：单切片仅含文档修正与独立测试文件 `test_contract_parity.py`（及可选 workflow）；直接 `git revert` 该切片提交即无损回退，不影响任何运行时行为。
6. **独立并行写面**：
   - **可编辑文件**：`SECURITY.md`、`CONTRIBUTING.md`、`docs/configuration.md`、`docs/integrations.md`、`docs/usage.md`、`test_contract_parity.py`（新建），以及受 `D6` 授权后新建 `.github/workflows/offline-checks.yml`。
   - **禁止触碰**：全部 19 个根 `.py` 运行时模块、9 个 `.cjs/.mjs/.ps1` 文件、`dashboard/*`、现有 58 个测试与 8 个夹具、`skill/*`。
   - **Wave 并发兼容性**：Wave 1 中与 `S02` 完全文件不交叠，可并行。
7. **验收条件**：
   - **源码**：`SECURITY.md:7` 准确区分新任务默认 `native-skip`/`skip-permissions` 与显式非 skip 兼容及旧任务不扩权；`CONTRIBUTING.md:16` 与 `VERIFICATION.md:473` 对 `$HOME/.hermes/cache/scratch` / `TMPDIR` 干净 `HOME` 隔离前提对齐一致；零规则正文从 `core-requirements.md` 复制粘贴，全部以相对路径/锚点引用；静态 parity 门禁覆盖动作集、字段集、默认策略与 Markdown 断链检查。
   - **离线单测**：`test_contract_parity.py` 独立通过（exit 0），且 `git diff --check` 通过。
   - **合成或原生探针**：无需运行外部探针；`collab.py --help` / `git_worktree.py --help` 真实 CLI 帮助输出与检查一致。
   - **宿主实装加载**：不适用（本切片不部署插件、不重启 Hermes/OMP 宿主；显式记录 `b4bcca2` 已部署宿主仍需单独交付重载才刷新旧工具快照）。

---

### `S02`（Low）：Internal Package Bootstrap & Import Seam Cleanup (`contracts.py`)

1. **风险等级与排序依据**：`Low`。纯结构性模块边界解环重构，不改变任何外部业务逻辑、SQLite DDL、CLI 参数或跨语言消息格式。它是 `S03`/`S04`/`S06` 解耦的前提，因为当前 Python 模块存在多处静态/延迟双向导入环及 `dashboard/plugin_api.py` 脱离包名按文件加载时的脆弱性。根据 `python-imports.json`（`19` 模块 / `63` 语法边 / `129` 导入行点位 / `4` 零依赖叶模块），涉及的两组 SCC（`bridge <-> release` 与 `acpx_backend/agy/agy_dynamic/agy_native/backends/oar_backend`）属于**人工核查优先级**而非启动死循环，且**不自动纳入本批必改范围**——`S02` 仅在显式按需调度时执行，并只解开 `backends <-> acpx_backend / agy / oar_backend`。
2. **真实调用者与对外契约**：`__init__.py`（以包 `callcli_plugin` 相对导入）、`collab.py`/`omp_bridge.py`/`runner.py`（以顶层脚本直接导入）、`dashboard/plugin_api.py`（以 `importlib.util.spec_from_file_location(..., submodule_search_locations=[_root])` 独立加载 `release.py`）、`test_plugin.py:load_plugin()`。必须 100% 保持三种加载模式（包导入、脚本直接导入、`importlib` 单文件加载）同时成立，不要求修改宿主加载方式或 `PYTHONPATH`。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - `python-imports.json` 静态语法图覆盖 `19` 个顶层 Python 运行时模块、`63` 条边与 `129` 个导入点位，显示 `4` 个零内部依赖叶模块（`events`、`git_worktree`、`recovery`、`transport`）及 `2` 个 SCC：`SCC-1: ['bridge', 'release']`（留给 `S09` 按需处理）与 `SCC-2: ['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']`。
   - `SCC-2` 中所有闭环回边均为函数内延迟导入或定义后晚绑定，**并非启动死循环**：`acpx_backend:203,205` -> `backends`、`agy:166,168,181,183` -> `backends`（`AgyBackend.run/control` 绕路回跳 `backend_for`）、`backends:47,49` -> `oar_backend`、`oar_backend:102,104` -> `backends`、`agy:173,175` -> `agy_native`、`agy_native:2346,2348,2624,2626` -> `backends`/`agy`/`agy_dynamic`，以及 `agy_native:1724,1730` -> `agy`（模块常量定义后导入）；其中 `agy <-> agy_native <-> agy_dynamic` 子环留给 `S08` 按需处理，非 SCC 切片（`S01`、`S03`、`S04`、`S05`、`S06`）无需触碰 SCC 内部。
   - 各模块反复手写 `try: from .x / except ImportError: from x` 样板，且 `omp_bridge.py:9` 直接从 `collab` 导入私有 `ContextVar`（`_polling`, `_wait_deadline`）。
   - `backends.TurnResult`、`ModelSelectionError`、`EXPLICIT_BACKENDS` 必须继续能从 `backends` 稳定导入（向后兼容 re-export），以免破坏已有调用方及未迁移测试。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_import_seams test_backends test_plugin test_omp_bridge test_collab test_runner test_agy test_oar_coexist test_release_routes`（预期全部 PASS、exit 0；其中新增 `test_import_seams.py` 验证在隔离 `sys.modules` 下分别通过 `import collab`、`load_plugin()`、`importlib.util.spec_from_file_location` 加载 `dashboard/plugin_api.py` 与 `release.py` 均无 `ImportError`/循环初始化错误，且 `backends` 与 `acpx_backend`/`agy`/`oar_backend` 无反向静态依赖）。
5. **回退方案**：`contracts.py` 仅为底层纯数据结构与协议常量模块，且各现有模块保留同名 re-export；若出现未预期的宿主导入模式问题，直接回退该提交即可恢复原有局部导入结构。
6. **独立并行写面**：
   - **可编辑文件**：`contracts.py`（新建）、`backends.py`、`agy.py`、`acpx_backend.py`、`oar_backend.py`、`updates.py`、`native_continuity.py`、`test_import_seams.py`（新建）。
   - **禁止触碰**：文档与 `SECURITY.md`（留给 `S01`）、`__init__.py`/`collab.py`/`omp_bridge.py`/`recovery.py`（留给 `S03`/`S05`）、`events.py`/`runner.py`/`omp-extension.mjs`（留给 `S04`）、`agy_native.py`/`agy_dynamic.py`（留给 `S08`）、`bridge.py`/`release.py` 核心状态机（留给 `S09`）。
   - **Wave 并发兼容性**：Wave 1 中与 `S01` 零文件交叠，可并行执行。
7. **验收条件**：
   - **源码**：`contracts.py` 仅依赖标准库并导出 `TurnResult`、`Backend` 协议、`ModelSelectionError` 及跨模块共享常量；`backends.py <-> acpx_backend.py / agy.py / oar_backend.py` 与 `AgyBackend -> backends.backend_for` 绕路彻底消除；三种加载方式（包、脚本、`plugin_api.py` 单文件 `importlib`）均正常且兼容 re-export 完整保留。
   - **离线单测**：`test_import_seams` 与受影响 8 个后端/入口单测套全量通过（exit 0）。
   - **合成或原生探针**：不涉及真实模型或 ACPX 探针（纯导入与离线 Seam 验证）。
   - **宿主实装加载**：未改动宿主运行时安装路径；如部署新包需按 `docs/integrations.md#运行时依赖闭包` 将 `contracts.py` 列入公共闭包 manifest 并用宿主 `load_plugin` / `omp_bridge.py` 实载验证。

---

### `S03`（Low-Medium）：Unified Public Projection & Closed-Set Redaction Module

1. **风险等级与排序依据**：`Low-Medium`。将散落在 4 处各自维护的公开投影与字段脱敏逻辑收敛进单一纯函数深模块 `projection.py`，降低未来遗漏裁剪 `prompt`、`native_snapshot`、`origin` 或秘钥字段的安全泄漏风险。排序在 `S02` 之后、`S05` 之前，因仅作只读数据投影转换，不修改数据库状态转移。
2. **真实调用者与对外契约**：
   - `__init__.Coordinator.public`（过滤 `prompt`/`reply_commands`/`native_snapshot`，附 `runtime_links`）与 `handle()` 附 `recovery`；
   - `collab._public_task` / `Collaboration.public` / `status` / `list` / `release_only` / `close`（过滤 `native_snapshot`，附 `runtime_links` / `recovery` / `public_close_receipt`）；
   - `omp_bridge.HostBridge.public`（额外过滤 `origin`/`controller`，脱敏 `runner_loss.actor`，注入 `host_binding='omp-extension'` 与 `controller={'host_binding':'omp-extension'}`，并用 `public_close_receipt` 裁剪 `close_receipt`）；
   - `recovery.py` 闭集投影（`resource_recovery_projection`、`lost_runner_settlement_projection`、`diagnostic_projection`、`public_close_receipt`）；
   - 对外输出 JSON 键名、脱敏字段与语义必须逐字段兼容原有 3 个宿主调用面。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - 当前存在三套手写递归投影函数：`collab._public_task`（51–56 行，未过滤 `prompt` 和 `reply_commands`！）、`__init__.Coordinator.public`（207–218 行，过滤 `prompt`/`reply_commands`/`native_snapshot`）、`omp_bridge.HostBridge.public`（55–72 行，过滤 `origin`/`prompt`/`reply_commands`/`controller`/`native_snapshot` 并特判 `runner_loss` 与 `close_receipt`），一旦新增敏感内部字段极易出现跨入口漏脱敏。
   - 历史 V1 任务记录可能缺少 `origin_context`、`native_observation`、`runner_loss`、`resource_state` 等字段，统一投影模块必须宽容缺省键并保持现有回退投影（如 `build_runtime_links` 与 `sanitize_label`）。
   - **未合入 `ONS` 候选 `b4bcca2..6843cd9` 对账**：独立分支 `architecture/ons` 候选 `6843cd9`（含 `9f773f3`，**尚未合入 `architecture/ocs`**，已独立复审 **`PASS`**，见 [independent-reviews.md](independent-reviews.md)）已通过 `bridge.project_public_task`（配 `_PUBLIC_SURFACE_PROFILES`）统一三表面公开投影并移除 `collab._public_task`，经 11 组差分核验实现 100% 行为等价（`DIFF_CASES_COUNT=0`）且与 `b26d3b3` 写面零交集；该候选整合后，`S03` 的后续工作可收窄为将 `bridge.project_public_task` 抽入独立纯函数模块 `projection.py`（留兼容 re-export）、与 `recovery.py` 闭集白名单对齐，以及深化 `omp-extension` `runner_loss` 脱敏。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_projection test_plugin test_omp_bridge test_collab test_recovery_status test_recovery_card test_safe_diagnostics test_review_findings`（预期全 PASS、exit 0；新增 `test_projection.py` 对三宿主策略表驱动比对包含 `native_snapshot`/`prompt`/`reply_commands`/`origin`/`controller`/`runner_loss.actor`/`close_receipt`/未知自由文本的脱敏闭集输出与 V1 缺字段兼容）。
5. **回退方案**：保持 `Coordinator.public`、`Collaboration.public`、`HostBridge.public`、`recovery.py` 原签名作为薄委托；发现任意宿主格式不兼容时可直接切回原局部投影或整体 `git revert` 该切片提交。
6. **独立并行写面**：
   - **可编辑文件**：`projection.py`（新建）、`__init__.py`、`collab.py`、`omp_bridge.py`、`recovery.py`、`test_projection.py`（新建）。
   - **禁止触碰**：`events.py`、`runner.py`、`omp-extension.mjs`、`fixtures/delivery_policy_golden.json`（均属 `S04`），以及 `bridge.py`/`release.py`/`agy_native.py`。
   - **Wave 并发兼容性**：Wave 2 中与 `S04` **100% 文件不交叠**，可并行开发；两者均依赖 `S02` 完成先导解环。
7. **验收条件**：
   - **源码**：`projection.py` 为纯函数无 I/O 模块（`In-process` 依赖类别），通过 `surface` 参数（`'hermes-native'` / `'standalone'` / `'omp-extension'`）显式参数化三类投影差异，三处入口不再各自手写递归字典裁剪；`recovery.py` 闭集白名单与安全 receipt 投影并入统一策略或与之共享枚举。
   - **离线单测**：`test_projection` 与全部受影响宿主/恢复单测套件全绿（exit 0）。
   - **合成或原生探针**：无需真实模型；通过 `collab.py ... recovery_status` / `status` / `list` CLI 合成库验证无 `native_snapshot`/秘钥/路径泄漏。
   - **宿主实装加载**：不宣称已刷新线上 Hermes/OMP 内存快照；需部署后于真实宿主验证 `status`/`list`/`recovery_status` 读回键集合一致。

---

### `S04`（Low-Medium）：Shared Event Delivery Policy & Golden Cross-Language Spec

1. **风险等级与排序依据**：`Low-Medium`。聚焦 Python (`events.py` + `runner.py`) 与 Node (`omp-extension.mjs`) 两端对实时事件降噪、`unknown` 快照补提醒与 600s `ReviewTracker` 投递规则的跨语言同步。只改变公开通知筛选与 Golden 规范校验，不触及任务状态机持久化（`Store.events` 保持 100% 全量入库）。
2. **真实调用者与对外契约**：`runner.py:publish()`（Hermes `terminal` 心跳流与 CLI stdout 事件）、`omp-extension.mjs:schedule()`（OMP `followUp` 事件队列与 `attentionTurns` 去重）、`acpx_backend.py` / `agy_native.py` / `agy_dynamic.py`（`ReviewTracker` 600s 复核信号）。必须严格保持 `SQLite Store.events` 全量持久化不变、`events(after=seq)` 游标补读完整、以及 `TERMINAL_EVENT_KINDS` / `question` / `permission` / `quiet_notice` / `attention_required` 零漏投。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - 目前过滤表两处独立硬编码：`events.py:5-26,217-267`（`ROUTINE_DIAGNOSTIC_REASONS`、`SUPPRESSED_SETUP_KINDS`、`TERMINAL_EVENT_KINDS`、`classify_event_delivery`）与 `omp-extension.mjs:7-9,69-99`（`terminal`、`visible`、`routineDiagnosticReasons`、`meaningful` 过滤与 `attentionTurns` + snapshot fallback）。
   - `ReviewTracker` 在 `events.py:270-394` 已存在并由 `acpx_backend.py` 与 `agy_dynamic.py` 复用，而 `agy_native.py:2689-2698` 仍保留局部手写 `last_notice`/`last_visible` 逻辑（该内部迁移留给 `S08`，本片先确保 `events.py` 导出跨模式统一规范）。
   - 必须兼容历史无 `turn` 字段的旧 `unknown` 事件（`omp-extension.mjs:74-75` 仅在明确记录整数 turn 时去重）。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_reporting_timecheck test_runner test_navigation_protocol test_omp_bridge`（预期全部 PASS、exit 0）。
   - `node --test test_omp_extension.mjs`（预期全部测试通过、0 skip、exit 0）。
   - Golden 跨语言契约校验（在 `test_reporting_timecheck.py` 与 `test_omp_extension.mjs` 同时消费新增 `fixtures/delivery_policy_golden.json`，校验 Python `classify_event_delivery` 与 JS 过滤规则对全部常规诊断、终态、重复 stage、工具上限 `>12`、`tool_failed`、`quiet_notice`、`attention_required`、无 turn 旧事件作出完全一致的投递判定）。
5. **回退方案**：`fixtures/delivery_policy_golden.json` 与 `events.py` 常量均为增量或纯逻辑；若某宿主对新增 `delivery_class` 或过滤边角不兼容，可单独回退该切片并在 `omp-extension.mjs` 恢复原有内联判断。
6. **独立并行写面**：
   - **可编辑文件**：`events.py`、`runner.py`、`omp-extension.mjs`、`fixtures/delivery_policy_golden.json`（新建）、`test_reporting_timecheck.py`、`test_omp_extension.mjs`。
   - **禁止触碰**：`projection.py`/`__init__.py`/`collab.py`/`omp_bridge.py`/`recovery.py`（属 `S03`）、`agy_native.py`/`agy_dynamic.py`（属 `S08`）、`bridge.py`/`release.py`（属 `S09`）。
   - **Wave 并发兼容性**：Wave 2 中与 `S03` 严格文件零交集，可并行。
7. **验收条件**：
   - **源码**：`fixtures/delivery_policy_golden.json` 成为事件降噪规则的单一规范真源；`runner.py:publish()` 与 `omp-extension.mjs` 同步消费该规则语义；`Store.events` SQLite 100% 原始落库逻辑零改动。
   - **离线单测**：Python（`test_reporting_timecheck`/`test_runner`/`test_navigation_protocol`）与 Node（`test_omp_extension.mjs`）双端全部消费同一 Golden fixture 通过。
   - **合成或原生探针**：在 `RUN_NATIVE_ACPX_TESTS=1` 下通过 `test_native_shared` 验证 `runner.py` 实时 stdout 不刷常规 `diagnostic` / 中间 `answer`、且 `events(after=seq)` 仍可完整读回全量事件。
   - **宿主实装加载**：明确记录 `omp-extension.mjs` 与 `events.py`/`runner.py` 需一同在获批新建 OMP RPC 会话加载才生效，离线 Golden 通过不等于真实 Telegram/OMP 模型已理解消费。

---

### `S05`（Medium）：Unified Ingress Action/Parameter Schema & Validator

1. **风险等级与排序依据**：`Medium`。修改 4 个入口适配器（`__init__.py`、`collab.py`、`omp_bridge.py`、`omp-extension.mjs`）的请求解析与白名单校验边界，直接关系到模型工具拒绝语义与错误消息兼容性，必须在 `S01` 契约清单、`S03` 投影与 `S04` 事件政策落地之后推进。
2. **真实调用者与对外契约**：Hermes 模型工具（`__init__.SCHEMA`）、通用 CLI / `remote-client.cjs` / `remote-client.ps1`（`collab.py main()`）、OMP 插件工具（`omp-extension.mjs` `call_cli_omp` + `omp_bridge.py`）。必须 100% 保留：Hermes/OMP 显式拒绝 `timeout` 而 `collab.py` CLI 保留 `--timeout`；OMP 保留 `observe` 准入且不开放 `reconcile`；`question_id` XOR `question_ids` 互斥禁 trim；`blocker_interaction_seq` 仅限 `dialogue` 非 `withdraw`；`ModelSelectionError` 原样公开而其余异常脱敏。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - 动作 enum、字段允许集及互斥校验在 4 处重复手写：`__init__.py:16-51,71-116`、`collab.py:285-389`、`omp_bridge.py:74-171`、`omp-extension.mjs:4-6,126-174,252-270`。每次新增参数（如 `question_ids`、`blocker_interaction_seq`、`settle_lost_runner`、`recovery_status`）都需 4 处同步修改且易出现布尔/整数边界不一致（如 `type(v) is int` vs `Number.isInteger`）。
   - V1 历史任务的无 `question_id` `reply` 与旧 `collab.py` 调用格式必须保持完全兼容。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_ingress_schema test_plugin test_collab test_omp_bridge test_agy_aliases test_recovery_status`（预期全部 PASS、exit 0；新增 `test_ingress_schema.py` 对 4 个入口的动作集、字段互斥、`timeout` 拒绝/保留、`bool` 当 `int` 拒绝、`ModelSelectionError` 透传、未知字段拒收做矩阵表驱动断言）。
   - `node --test test_omp_extension.mjs`（预期全 PASS、exit 0，校验 `call_cli_omp` Zod Schema 与共享 JSON Schema 一致）。
   - `python3 -B collab.py --help && python3 -B collab.py start --help && python3 -B collab.py dialogue --help`（预期 exit 0）。
5. **回退方案**：`ingress_schema.py` 为纯入参声明与校验层，不改变数据库 Schema 或后端执行；若发现任意 CLI/工具参数回归，直接 `git revert` 该切片即可恢复原 4 处本地校验。
6. **独立并行写面**：
   - **可编辑文件**：`ingress_schema.py`（新建）、`fixtures/ingress_schema_golden.json`（新建）、`__init__.py`、`collab.py`、`omp_bridge.py`、`omp-extension.mjs`、`test_ingress_schema.py`（新建）、`test_omp_extension.mjs`。
   - **禁止触碰**：`transport.py`、`updates.py`、`acpx_backend.py`、`agy.py`、`*.cjs`、`remote-client.*`（均属 `S06`），以及 `bridge.py`/`release.py`/`agy_native.py`。
   - **Wave 并发兼容性**：Wave 3 中与 `S06` 严格零文件重叠，可并行执行。
7. **验收条件**：
   - **源码**：`ingress_schema.py` 单源定义全部动作、每入口能力矩阵（`hermes-native`/`standalone`/`omp-extension`）与跨动作字段校验（`validate_ingress_args` + `build_hermes_schema`），`__init__.py`/`collab.py`/`omp_bridge.py` 不再各自重复实现字段类型与互斥逻辑；`omp-extension.mjs` 的 `actions`/`fields` 由 `fixtures/ingress_schema_golden.json` 测试约束同步。
   - **离线单测**：`test_ingress_schema` 与三入口 Python/Node 单元测试全绿（exit 0）。
   - **合成或原生探针**：`test_remote_client.py` 与 `collab.py` CLI 子进程调用（含 `--question-ids`、`--blocker-interaction-seq 0`）无回归。
   - **宿主实装加载**：明确标注 Hermes/OMP 运行中旧会话仍持旧工具快照；部署后需验证新会话加载到的工具 schema 与 `ingress_schema` 一致，不能靠静态 JSON 测试宣称运行态已生效。

---

### `S06`（Medium）：Transport & ACPX Toolchain/Argv Seam Consolidation

1. **风险等级与排序依据**：`Medium`。收敛跨平台 SSH 命令构造、本地多工具链发现（`local_toolchain_bin`）、ACPX `agentRegistry` 覆写装配及远端 client 一致性。虽涉及 `subprocess` 与 Node `acpx/runtime` 加载，但不碰 SQLite 事务状态机、Writer Lock 或 AGY 原生历史回放。
2. **真实调用者与对外契约**：`__init__.py`、`collab.py`、`acpx_backend.py`、`agy.py`、`agy_native.py`、`updates.py`、`skills.py`、`release.py`（仅在既有签名下只读消费 `transport.local_toolchain_env`；**本切片不编辑 `release.py` 或 `__init__.py`**）、`shared-prompt.cjs`、`release-backend.cjs`、`models.cjs`、`remote-client.cjs`、`remote-client.ps1`、`codex-ssh.cjs`。必须保持 `local_toolchain_bin` 对空设置与远端 SSH 行为零改动、缺可执行文件 fail-closed（绝不静默回退 bundled）、`release-backend.cjs` 零认证加载隔离，以及 `remote-client.ps1` Windows Codex 沙箱兼容性（UTF-16LE Base64 + macOS `/usr/bin/base64 -D`）。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - Node/npm/ACPX 环境查找在 `transport.py:7-17`（`local_toolchain_env`）与 `release.py:941-958`（`NativeBackend._run` 无 `toolchain_bin` 时手动拼 `node` 父目录 + 查 `npm`）及 `updates.py:53-56`（未透传 `local_toolchain_bin`）存在分支漂移（`S06` 先在 `transport.py` 建好统一 Seam 并迁入 `updates.py`，留待 `S09` 再让 `release.py` 接入，避免提前触碰释放状态机）；
   - `shared-prompt.cjs:334-346` 与 `release-backend.cjs:37-89` 各自构造 `agentRegistry` 覆写表与 `loadRuntime` 逻辑，存在策略微差异（`AGENT_SCOPES` vs `callcli-legacy-omp`）；
   - `transport.py:40`、`remote-client.cjs:20`、`remote-client.ps1:23` 三处硬编码相同 POSIX 远端 `PATH=/opt/homebrew/bin:$HOME/.local/bin:$HOME/.bun/bin:$PATH` 与 `BatchMode=yes ConnectTimeout=8`；
   - `models.cjs`（17 行）为 `shared-prompt.cjs:loadRuntime` 上的薄包装。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_release_toolchain test_updates test_skills test_remote_client test_backends`（预期全 PASS、exit 0）。
   - `node --test test_shared_prompt.cjs test_models.cjs test_codex_ssh.cjs test_skill_stage.cjs test_control_identity.cjs`（预期全 PASS、exit 0）。
   - `node test_release_backend.cjs`（预期打印 `STRICT_NATIVE_RELEASE_PROOF_OK` 且 exit 0）。
   - `node --check remote-client.cjs && node remote-client.cjs --help && node codex-ssh.cjs --help`（预期 exit 0）。
   - 若本机存在受控临时目录与 ACPX 0.22.0：`RUN_NATIVE_ACPX_TESTS=1 python3 -B -m unittest -v test_native_shared test_native_release`（预期全 PASS）。
5. **回退方案**：`transport.py`（含 `local_toolchain_env(bin_dir)` 原签名）、`shared-prompt.cjs`、`release-backend.cjs` 对外导出签名不变；任何异常可通过单提交 `git revert` 恢复原有各自独立的 registry/env 拼装路径。
6. **独立并行写面**：
   - **可编辑文件**：`transport.py`、`updates.py`、`acpx_backend.py`、`agy.py`、`shared-prompt.cjs`、`release-backend.cjs`、`models.cjs`、`remote-client.cjs`、`remote-client.ps1`、`test_release_toolchain.py`、`test_shared_prompt.cjs`、`test_release_backend.cjs`、`test_remote_client.py`。
   - **禁止触碰**：`__init__.py`、`collab.py`、`omp_bridge.py`、`omp-extension.mjs`（属 `S05`）、`release.py`（留给 `S09` 接入统一工具链 Seam 并引入 `AcpxReleaseBackend`）、`bridge.py`、`recovery.py`、`agy_native.py`、`agy_dynamic.py`、`oar-bridge.mjs`（留给 `S10`）。
   - **Wave 并发兼容性**：Wave 3 中与 `S05` 零文件交叠，可并行。
7. **验收条件**：
   - **源码**：`transport.py` 统一导出本地工具链解析 Seam（保留 `local_toolchain_env(bin_dir)` 向后兼容签名供 `__init__.py` 与尚未迁移的 `release.py` 暂沿用，并由 `updates.py` 率先消费；不在 `S06` 编辑 `release.py`）；`shared-prompt.cjs` 导出共享 ACPX registry helper 供 `release-backend.cjs` 复用且不向 `release-backend.cjs` 引入 `loadAuth`；`models.cjs` 复用共享发现逻辑且保持 `node models.cjs` CLI 兼容；SSH `PATH` 与校验规则通过跨语言契约测试锁死对齐。
   - **离线单测**：全部 Python 工具链/更新/远端测试及 6 组 Node 测试（含 `test_release_backend.cjs`）全通过（exit 0）。
   - **合成或原生探针**：`RUN_NATIVE_ACPX_TESTS=1` 下 `test_native_shared` 与 `test_native_release` 在真 ACPX 0.22.0 上通过（`pwsh` Windows 测试仅在真实 Windows 主机可执行，macOS 上标注未执行）。
   - **宿主实装加载**：bundled-first Hermes 部署需按 `docs/integrations.md` 先写回 `local_toolchain_bin` 再加载新版代码并做 SDK-only 探针读回。

---

### `S07`（Medium）：Test Suite Re-Anchoring to Public Module Interfaces ("Replace, Don't Layer")

1. **风险等级与排序依据**：`Medium`。只改测试文件与测试夹具，不改生产代码，看似低风险；但因既有 58 个测试存在严重的 **`unittest` 子类继承重复计数**、**测试文件互导测试类/夹具**、**直接导入/Patch 生产私有 `_` 符号**，以及**在裸干净 `HOME` 下硬编码依赖 `$HOME/.hermes/cache/scratch`**（未预建即触发 71 个 Python `FileNotFoundError` 与 2 个 Node 失败），若粗暴删改会丢失关键回归保障。必须紧跟 `S02`–`S06` 公开 Seam 落地之后、在 `S08`/`S09` 大规模拆解内部实现之前完成重锚，真正实现 `DEEPENING.md` 的 *"The interface is the test surface — Replace, Don't Layer"*。
2. **真实调用者与对外契约**：开发者本地回归门禁、独立审查与未来 CI；必须保留 100% 真实行为回归覆盖率（每一条既有行为场景在删除浅层/重复测试前均须由对应深化 **Module** 公开 **Interface** 测试接管），消除 `unittest discover` 下同一测试方法被子类重复执行导致的虚高计数，并确保所有离线 Python/Node 测试能在未预建 `.hermes/cache/scratch` 的裸干净 `HOME`（含只读 `HOME` / 仅设 `TMPDIR`）下直接自建临时目录并稳定通过。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - `test_review_findings.py:8,26` 继承 `SwarmThinTests` 与 `RecoveryStatusTests`，导致父类全套方法被 `unittest` 重复计数运行；
   - 跨测试文件类/夹具耦合严重（如 `test_close_safety.py`、`test_c1_successor_close.py`、`test_old_session_lock.py`、`test_review_release_only.py`、`test_controller.py`、`test_recovery_status.py`、`test_lost_runner_recovery.py`、`test_reconcile.py`、`test_release_initialization.py`、`test_native_release.py`、`test_native_ended_owner.py`、`test_native_continuity.py` 互相 import `test_native_ended_owner` / `test_plugin` / `test_release_workflow` / `test_swarm_thin` / `test_runner`）；
   - 直接耦合内部实现细节：`test_agy_aliases.py:14` 导入 `backends._AGY_ALIASES`，`test_lost_runner_recovery.py:292` patch `recovery._runner_inactive`，`test_release_only.py:85` patch `facade._dispatch`，`test_plugin.py:385` 调 `store._save`，`test_agy_native_owner.py` 直接构造 `object.__new__(NativeOwner)` 并调用 `_callback` 及私有历史函数；
   - **干净 `HOME` `$HOME/.hermes/cache/scratch` 隐式目录耦合与候选提交对账**：`b4bcca2` 中 `test_runner.py:34`、`test_updates.py:62`、`test_native_shared.py:14,60,129,160,245,308`、`test_native_skills.py:20,23` 及 `test_shared_prompt.cjs:185,485` 均硬编码 `$HOME/.hermes/cache/scratch` 作为临时目录父路径，且未自建目录或回退 `TMPDIR`。独立干净 `HOME`/`TMPDIR` 基线对比显示：未预先执行 `mkdir -p "$HOME/.hermes/cache/scratch"` 时，**未改动原版 `b4bcca2`** 报 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次）及 `test_shared_prompt.cjs:185,485` **2** 项 Node 失败（**绝不记作原版 `b4bcca2` 原样全绿**）；预建该目录后，Node 6 文件+严格释放集通过 **`121 pass / 0 fail / 2 skip`**（总计 `123` 项，exit `0`）。另据 [independent-reviews.md](independent-reviews.md)，独立分支 `architecture/test-isolation` 的候选提交 `9d3050d`（修复 `test_shared_prompt.cjs:185,485`）与 **`b26d3b3`**（父提交 `9d3050d`，修复 `test_runner.py:34` 与 `test_updates.py:62`，**均未合入 `architecture/ocs`**）均已通过独立复审 **`PASS`**，且 `b26d3b3` 在全新干净 `HOME`/`TMPDIR` 下实测全量 Python **`Ran 680 tests in 852.386s, OK (skipped=18)`（exit `0`）** 与 Node 全套 **`123 tests, 121 pass, 2 skipped`（exit `0`）**。一旦 `b26d3b3`（含 `9d3050d`）获准整合，`S07` 的 `.hermes/cache/scratch` 残余范围即收窄为仅 **2 份 opt-in `RUN_NATIVE_ACPX_TESTS=1` Python 测试文件**——`test_native_shared.py` 与 `test_native_skills.py`（迁往 `os.tmpdir()` / `tempfile.TemporaryDirectory()` 时须显式以 `parents=True` 自建 `evidence_root` 父目录，并同步核查 macOS `/var` -> `/private/var` 的 `realpath` 归一化一致性；另可在 `S07` 为 `test_runner.py` `setUp` 补加 `self.addCleanup(self.tmp.cleanup)` 防护 `setUp` 中途异常）。
   - **时间敏感用例的抖动（协调者实测，`S07` 应一并治理）**：`test_remote_client.py:10,22` 以 `subprocess.run(..., timeout=4)` 驱动 `node remote-client.cjs` 与伪造 `ssh`，其正确性依赖 node 冷启动在 4 秒内完成并写出调用记录。在 `848649f`（已含首批与本批夹具）上以干净 `HOME`/`TMPDIR`、cwd 位于外置卷执行全量 `unittest discover`，实测 `Ran 689 tests`、`skipped=18`，结果为 `failures=1 errors=1`，两项均在 `RemoteClientTests`（`returncode 1 != 0`；`FileNotFoundError: .../calls`）。同一提交上单独运行该文件 `4/4 OK`，连续 10 轮循环 `10/10 OK`。据此记为**慢卷与高负载下的超时/IO 抖动**，不归因于产品逻辑，也不作为其他切片状态的依据。
     **后续定位与修复（`1c08084`）**：交替对照 `e62d429`（改动前）`9/10` 与 `9626579`（改动后）`10/10`，两侧同样抖动，确认与批次无关。进一步以 `timeout=4` 复跑 12 次复现 2 次，失败时 node 在约 `1.26s` 输出 `{"error":"response_unknown","do_not_replay":true}`，即假 `ssh`（Python 解释器）冷启动偶尔超出 `--timeout-ms 1200` 预算，产品的不重放判定本身正确。修复为给传输探针 `5000ms` 预算、Python 侧 `20s` 等待，假 `ssh` 仍 `sleep 10`，语义不变；断言（返回码、`argv` 内容、`do_not_replay`、`calls` 内容）全部保留。修复后 30 轮 `30/30` 通过；把假 `ssh` 改为不输出时该测试仍失败，证明未被放宽成恒真。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - **裸干净 `HOME` 隔离验证**（不预先创建 `$HOME/.hermes/cache/scratch`）：
     `clean_home=$(mktemp -d) && env -u RUN_NATIVE_AGY_TESTS -u RUN_NATIVE_ACPX_TESTS -u RUN_HERMES_RELEASE_TESTS HOME="$clean_home" PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -v && env HOME="$clean_home" node --test test_skill_stage.cjs test_shared_prompt.cjs test_models.cjs test_codex_ssh.cjs test_omp_extension.mjs test_control_identity.cjs && env HOME="$clean_home" node test_release_backend.cjs`（记录去重后的唯一真实测试用例数 `N_unique`，确认 0 `FileNotFoundError`、0 失败、0 意外 skip 增长、exit 0）。
   - 静态扫描校验：`rg -n "^class .*\((?!unittest\.TestCase)" test_*.py` 确认不再有跨测试文件继承 `TestCase` 子类导致双倍计数；`rg -n "from (acpx_backend|agy|backends|bridge|collab|events|recovery|release|runner|skills|transport|updates) import .*_" test_*.py` 返回空（0 私有导入）；`rg -n "\.hermes/cache/scratch" test_*` 确认全部改为 `TMPDIR` 优先或自建目录 helper。
5. **回退方案**：纯测试与夹具变更，可按单文件逐组推进并在任意问题时直接 `git revert` 恢复原测试套件。
6. **独立并行写面**：
   - **可编辑文件**：`fixtures/*`（可新增独立 Python 测试夹具支持模块如 `fixtures/harness.py`）、`test_*.py`（含 `test_runner.py`、`test_updates.py`、`test_native_shared.py`、`test_native_skills.py` 以及重锚 `test_review_findings.py`、`test_close_safety.py`、`test_c1_successor_close.py`、`test_old_session_lock.py`、`test_review_release_only.py`、`test_agy_aliases.py`、`test_lost_runner_recovery.py`、`test_release_only.py`、`test_plugin.py`、`test_agy.py`、`test_agy_native_owner.py` 等的公共夹具与公开 Seam 断言，淘汰 `S02`–`S06` 已合并的重复浅测试）与 `test_shared_prompt.cjs`（修复 `:185,485` 裸干净 `HOME` 目录自建 / `TMPDIR` 隔离）。
   - **禁止触碰**：全部 19 个根 `.py` 运行时模块、9 个运行期 `.cjs/.mjs/.ps1` 文件、`dashboard/*`、`skill/*`、`docs/*`。
   - **Wave 并发兼容性**：独占 Wave 4，确保为 Wave 5（`S08` ∥ `S09`）提供无内部耦合、干净 `HOME` 自足、可跨重构存活的测试基线。
7. **验收条件**：
   - **源码**：零运行时代码变更；公共夹具抽入 `fixtures/`，消除测试文件之间的 `TestCase` 继承与类借用；`test_runner.py:34`、`test_updates.py:62`、`test_native_shared.py`、`test_native_skills.py`、`test_shared_prompt.cjs:185,485` 均实现临时目录自建或严格遵循 `TMPDIR`，在无 `$HOME/.hermes/cache/scratch` 的裸干净 `HOME` 下零报错；明确区分真实独立场景数与历史运行计数。
   - **离线单测**：裸干净 `HOME` 下全量离线 `unittest discover` 与全量 `node --test` + `node test_release_backend.cjs` 100% 通过（exit 0），且重构后不遗漏原有 RED/GREEN 边界用例（通过变更前/后等价场景映射表核对）。
   - **合成或原生探针**：裸干净 `HOME` + `RUN_NATIVE_ACPX_TESTS=1 python3 -B -m unittest -v test_native_shared test_native_release test_native_skills` 通过（含 `test_native_skills.py:23` 失败证据目录自建父母目录）。
   - **宿主实装加载**：不适用（纯离线测试层治理）。

---

### `S08`（Medium-High）：`agy_native.py` (3,669 LOC) Internal Deep-Module Decomposition

1. **风险等级与排序依据**：`Medium-High`。`agy_native.py` 单文件 3,669 行且包含 25+ 项极其精细的历史回放边界与并发抢跑守卫（inverted tool retry、`deferred_questions`、`blocker_interaction_seq`、`swarm` vs `teamwork`、`live` vs `degraded` 答案恢复、无强杀退出与原子卸载收尾），外加 `agy_dynamic.py` 对其 24 个公私符号（含 18 个 `_` 前缀内部函数）的紧耦合。在 `python-imports.json` 中，`agy` / `agy_native` / `agy_dynamic` 处于 `SCC-2`（`['acpx_backend', 'agy', 'agy_dynamic', 'agy_native', 'backends', 'oar_backend']`）内，其闭环回边（`agy:173,175`、`agy_native:2346,2348,2624,2626` 函数内延迟导入，以及 `agy_native:1724,1730` 定义后晚绑定导入）**不是启动死循环**，仅作为**人工核查优先级**且**不自动把该组作为本批必改范围**；`S08` 仅在显式按需调度到 Wave 5 时执行，排在 `S07` 测试重锚完成之后。
2. **真实调用者与对外契约**：唯一运行时生产调用者为 `agy.AgyBackend.run` -> `agy_native.run_native(store, task, emit, policy)`；`agy_dynamic.py` 通过 `run_native` 注入共享 `NativeOwner` 与历史对账原语；测试保留 `agy_native.run_native`、`NativeOwner`、`ProtocolError` 及显式公开的回放契约。必须 100% 保持全部现有历史、Swarm、Teamwork、Dynamic、权限与取消行为，不改变任何 SQLite 字段或对外事件文本契约。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - `agy_native.py` 内混杂 5 个正交子域，在 `python-imports.json` 中与 `agy`、`agy_dynamic` 共同构成 `SCC-2` 内部子环（回边均非顶层死循环），且内部与 `agy_dynamic.py` 存在多处明显重复：`snapshot`（822–855）与 `snapshot_tolerant`（858–920）约 80% 逻辑重叠；`agy_native.py` 行 3012–3221 与 `agy_dynamic.py` 行 461–581 重复实现降级片段挽救与答案恢复循环；`agy_native.py:2689-2698` 手写 600s review 而未复用 `events.ReviewTracker`；`agy_dynamic.py:8-42` 导入 24 个公私符号（含 18 个 `_` 前缀内部函数）。
   - 必须继续支持遗留无 `turn` 的首个空基线 envelope 归因兼容以及 V1/V2 既有关闭与 HOLD 诊断字段。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_agy test_agy_aliases test_agy_dynamic test_agy_invalid_output test_agy_native_owner test_native_agy test_native_history_candidate test_interruption_continuity test_swarm_thin test_teamwork_thin test_history_status_diagnostic test_navigation_protocol test_reporting_timecheck`（预期全部 PASS、exit 0）。
   - 若本机具备隔离合成/原生条件：`RUN_NATIVE_AGY_TESTS=1 python3 -B -m unittest -v test_native_agy`（仅检查控制与目录探针）。
5. **回退方案**：`agy_native.py` 保留对外 `run_native`、`NativeOwner`、`ProtocolError` 原入口签名；拆解为私用子模块（如 `agy_native_rpc.py`、`agy_native_reconcile.py`、`agy_native_swarm.py`、`agy_native_lifecycle.py`），若某次子模块合并出现回归可按切片整体 `git revert` 而不影响 `bridge`/`release`/`acpx_backend`。
6. **独立并行写面**：
   - **可编辑文件**：`agy_native.py`、`agy_dynamic.py`、新建内部子模块 `agy_native_rpc.py`、`agy_native_reconcile.py`、`agy_native_swarm.py`、`agy_native_lifecycle.py`、新建聚焦单测 `test_agy_native_decomposition.py`。
   - **禁止触碰**：`bridge.py`、`release.py`、`recovery.py`、`native_continuity.py`（均属 `S09`）、`__init__.py`/`collab.py`/`omp_bridge.py`/`acpx_backend.py`/`oar_backend.py`/已有 `test_*.py`。
   - **Wave 并发兼容性**：Wave 5 中与 `S09` **文件写面 100% 不重叠**；双方以冻结的 `Store.native_*` 接口签名与 `run_native` 签名为契约边界并行推进。
7. **验收条件**：
   - **源码**：`agy_native.py` 外部接口保持精简深模块形态，内部拆为 4 个单一职责私用子模块，原 `agy_native.py` 降至薄协调编排器（预计 < 700 LOC）；`snapshot` vs `snapshot_tolerant` 合并为参数化 `build_snapshot(..., tolerant=...)`；`agy_dynamic.py` 不再导入任何 `_` 私有函数，消除 `agy_native <-> agy_dynamic` 循环及重复的降级挽救与 600s review 循环（直接复用 `events.ReviewTracker`）。
   - **离线单测**：上述 13 个 AGY/Native/Swarm/Teamwork/Dynamic/Reporting 离线测试集与新增内部 Seam 单测全量通过（exit 0）。
   - **合成或原生探针**：`fixtures/agy_native_agent.py` 全合成 stdio ACP 回归全绿；如有授权原生短探针，确认不触发真实模型重跑亦无协议退化。
   - **宿主实装加载**：若后续部署更新后的插件/运行目录，必须将新建 `agy_native_*.py` 纳入 `docs/integrations.md#运行时依赖闭包` 清单，否则宿主热加载会因缺少内部子模块失败。

---

### `S09`（High）：Store & Recovery State-Machine Separation (`bridge.py` + `release.py` + `recovery.py`)

1. **风险等级与排序依据**：`High`。直接触及 SQLite 事务边界（`BEGIN IMMEDIATE`）、`Store._check_writers` 写互斥、`TurnFence` 与 `Release` 触发器（`release_fences` / `turn_fences` / `task_revisions` / `native_cleanup_receipts` / `oar_cleanup_receipts`）、`NativeStore` Schema 32 血缘隔离，以及单目标 dashboard `/release` 安全围栏。在 `python-imports.json` 中，`bridge <-> release` 构成 `SCC-1`（`['bridge', 'release']`），其中 `bridge -> release` 回边（`bridge:1348,1350`）位于 `Store._finish_turn` 函数体内延迟导入，**不是启动死循环**；该 SCC 仅属**人工核查优先级**且**不自动作为本批必改范围**，仅在 Wave 5 显式按需调度 `S09` 时方予解环，作为代码结构重构的最高风险片执行。
2. **真实调用者与对外契约**：`__init__.py`、`collab.py`、`omp_bridge.py`、`runner.py`、`dashboard/plugin_api.py`（`Release`, `NativeBackend`）、`acpx_backend.py`、`agy_native.py`、`oar_backend.py`。必须 100% 保持：
   - `tasks.sqlite3` 11 张表与全部 15 个 SQL 触发器向后兼容（特别是 `first-deployment` 禁止私自 drop 旧 `release_fences` 触发器体约定！）；
   - `dashboard/plugin_api.py` 构造函数不打开/不创建/不 `chmod` 数据库、只读 `GET /release/receipt` 在未初始化时返回 `{'state':'not_prepared'}`；
   - `release.AcpxReleaseBackend` 深化本地 ACPX 释放后端并保留 `NativeBackend = AcpxReleaseBackend` 向后兼容别名（确保 `dashboard/plugin_api.py` 与 `test_close_safety.py` 等调用面零破坏）；
   - `Store.native_*` / `Store.oar_*` 签名兼容（确保与 `S08` 并行不冲突）；
   - 严禁自动修改或迁移现役生产 DB 历史任务。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - `bridge.py` (1,402 LOC) 与 `release.py` (1,000 LOC) 存在强双向耦合：`bridge._finish_turn:1348` 延迟导入 `release.release_resources`，而 `release.py` 构造 `_ExistingStore(Store)` 跳过 `__init__` 并直接调用 `Store._owned`、`Store._has_conflicting_writer`、`Store._save`；
   - `release.py:15` 直接导入 `recovery._is_settled_missing_final` 与 `recovery._runner_inactive` 私有函数；
   - `release.py:941-958`（`NativeBackend._run`）仍手动拼装 `node` 父目录与查找 `npm`，留待本切片接入 `S06` 已在 `transport.py` 建好的统一工具链 Seam；
   - `native_continuity.py` 通过覆写 `Store` 下划线私有方法 `_same_principal`/`_allows`/`_owned`/`_admit_controller` 介入核心状态机；
   - `bridge.Store` 同时承担通用任务存储、SQL 围栏 DDL、Native ACP 状态账本、OAR 清理账本与权限诊断，内聚度偏低。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - `PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_bridge test_release test_release_initialization test_release_workflow test_release_only test_release_routes test_reconcile test_close_safety test_lost_runner_recovery test_writer_recovery test_c1_successor_close test_old_session_lock test_review_release_only test_native_continuity test_native_continuity_fp test_native_ended_owner test_controller test_recovery_status test_recovery_card`（预期全部 PASS、exit 0）。
   - `node test_release_backend.cjs`（预期 `STRICT_NATIVE_RELEASE_PROOF_OK`，exit 0）。
   - 如条件允许且隔离：`RUN_NATIVE_ACPX_TESTS=1 python3 -B -m unittest -v test_native_release test_native_shared`（确认真 ACPX 0.22.0 + 隔离 `PluginHost` 鉴权路由与围栏全绿）。
5. **回退方案**：`bridge.Store` 与 `release.Release` / `AcpxReleaseBackend`（兼 `NativeBackend` 别名）/ `close_task` / `recover_native` / `settle_lost_runner` 保持全部公开入口签名；若在围栏交互、并发 ABA 或 `NativeStore` 权限回归测试发现异常，可直接 `git revert` 该单一提交恢复原事务实现（前提：严禁在生产库验证未完时修改生产 SQLite）。
6. **独立并行写面**：
   - **可编辑文件**：`bridge.py`、`release.py`、`recovery.py`、`native_continuity.py`、可选新建内部存储/围栏模块 `fences.py`（从 `bridge.py`/`release.py` 抽离 `TurnFence` 与 `Release` fence DDL/同步逻辑）、`test_store_fences.py`（新建）。
   - **禁止触碰**：`agy_native.py`、`agy_dynamic.py`、`agy_native_*.py`（属 `S08`）、`transport.py`（`S06` 已建成统一工具链 Seam，本切片仅只读消费）、`dashboard/plugin_api.py`、`__init__.py`/`collab.py`/`omp_bridge.py`/`runner.py`（保持既定 `Store` 接口不改）。
   - **Wave 并发兼容性**：Wave 5 中与 `S08` 严格文件不重叠，可并行执行。
7. **验收条件**：
   - **源码**：`bridge.py <-> release.py` 双向循环消除（`TurnFence` 与只读/Fence 原语下沉至底层 `fences.py` 或统一单向依赖）；`release.py` 接入 `transport.py`（`S06`）统一工具链 Seam 并以 `AcpxReleaseBackend` 深化本地 ACPX 释放后端（保留 `NativeBackend = AcpxReleaseBackend` 兼容别名）；`native_continuity.py` 改经显式 `PrincipalPolicy` Port 接入 `Store` 而非覆写 `_` 私有方法；`release.py` 不再构造 `_ExistingStore` 旁路或导入 `recovery._*` 私有符号；`dashboard/plugin_api.py` 单文件 `importlib` 加载与零初始化只读行为保持 100% 不变。
   - **离线单测**：上述 19 个持久化/围栏/恢复/连续性/控制权单测套与 `test_release_backend.cjs` 100% 通过（exit 0）。
   - **合成或原生探针**：`test_release_routes`（真实 Hermes `PluginHost` 鉴权 IPC）与 `RUN_NATIVE_ACPX_TESTS=1` 下 `test_native_release` 全通过。
   - **宿主实装加载**：任何生产 DB 激活前仍受 `docs/integrations.md#operator-only-fixed-target-release-candidate` 约束——必须先检查库中是否存有早期候选 `release_*`/`task_revisions` 对象，未独立审计前禁止在生产库试运行 `prepare`。

---

### `S10`（High / Gate-Controlled）：Execution Runtime Convergence & Legacy Retirement Gate

1. **风险等级与排序依据**：`High / Gate-Controlled`。涉及删除或停用受重大待确认决策（`D1`–`D6`）制约的历史兼容路径与实验边界（如 V1 SQLite 无版本字段任务兼容、`agy_swarm` 旧字段、OAR 实验入口或 `buildScriptedTurnHandler` 测试桩内嵌、`compat/hermes-silence` 退场、`models.cjs` 独立薄壳迁移）。在 PM/Alex 对 `D1`–`D6` 作出明确书面拍板并完成前置真实宿主验收前，**严禁执行任何删除操作**。
2. **真实调用者与对外契约**：全仓库最终执行与兼容收敛门禁（涵盖所有仍保留 V1 记录的生产 `tasks.sqlite3`、仍使用 `models.cjs` 的运维脚本、Pinned Hermes `2bd378ed` 用户与本地 OAR 验证环境）。
3. **基线（`b4bcca2` 现状与历史数据/契约兼容要求）**：
   - 当前保留多项显式历史兼容与实验过渡：V1 `continuation_version` 缺失记录、`needs_session` 缺失旧 Hermes 任务、`legacy` 无参 `runner.py` 仅首轮兼容、`agy_swarm` vs `agy_mode` 双字段、`oar-bridge.mjs` 内嵌测试 handler、`compat/hermes-silence/`（依赖 `D5`）、`models.cjs`（17 行）。
   - `D1`–`D6` 在 `b4bcca2` 均处于 `待确认` 状态。
4. **验证（精确 CLI/unittest/node 命令与预期结果）**：
   - 全仓离线门禁：`env -u RUN_NATIVE_AGY_TESTS -u RUN_NATIVE_ACPX_TESTS -u RUN_HERMES_RELEASE_TESTS -u CALL_CLI_OAR_TEST_DIST PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -v && node --test test_skill_stage.cjs test_shared_prompt.cjs test_models.cjs test_codex_ssh.cjs test_omp_extension.mjs test_control_identity.cjs && node test_release_backend.cjs && git diff --check`（预期 0 失败、exit 0）。
   - 门控专项验证：若 `D2` 保留 OAR 并剥离 `buildScriptedTurnHandler`，须运行 `CALL_CLI_OAR_TEST_DIST=<dist> python3 -B -m unittest -v test_oar_coexist` 通过；若 `D5` 触发移除 `compat/hermes-silence/`，须先留存上游对应修复等价验证回执后再执行删除与全量依赖闭包检查。
5. **回退方案**：`S10` 拆为受独立决策门控的子 PR（`S10-D1`/`S10-D2`/`S10-D3`/`S10-D4`/`S10-D5`），任一项出现生产/兼容性回退均可独立 `git revert` 且必须先确认生产 DB 备份与未改写历史状态。
6. **独立并行写面**：
   - **可编辑文件（门控解锁后按子决策分批开启）**：`oar-bridge.mjs` + `fixtures/`（剥离 `buildScriptedTurnHandler`）、`compat/hermes-silence/*`（`D5` 解锁后移除）、`backends.py` + `bridge.py` + `runner.py`（`D3`/`D4` 解锁后简化 V1 兼容）、`models.cjs` + `skill/references/agy-models.md`（若决定收拢薄壳）。
   - **Wave 并发兼容性**：独占 Wave 6（前置门禁为 `S08` + `S09` 完成且对应 `D1`–`D6` 已由用户确认）。
7. **验收条件**：
   - **源码**：所有退役项均有对应已批准决策编号（`D1`–`D6`）背书，不得未决先删；`docs/integrations.md#运行时依赖闭包` 与 `file-inventory.md` 同步更新。
   - **离线单测**：全量 Python `unittest discover` + 全量 Node 测试 100% 通过，且无因删代码导致的隐性兼容回归。
   - **合成或原生探针**：对应受影响的原生探针（`RUN_NATIVE_ACPX_TESTS=1`、`CALL_CLI_OAR_TEST_DIST`、`RUN_NATIVE_AGY_TESTS=1`）全部实跑通过。
   - **宿主实装加载**：必须在真实 Hermes/OMP/通用入口与实际生产设备环境下完成安装读回、旧会话兼容核对与真模型最小闭环验收后，方可视为 `S10` 完结。

---

## 循环依赖：两组 SCC 全部由函数内延迟导入构成（跟踪项，未改）

静态依赖扫描得到两组强连通分量，**全部 22 条边都是函数内 `import`，没有一条位于模块顶层**，所以当前启动顺序安全，不会因导入顺序崩溃：

- **后端组** `{acpx_backend, agy, agy_dynamic, agy_native, backends, oar_backend}`：`backends` 既被各后端实现导入以取辅助函数，又要在路由时导入各实现；`agy` 与 `agy_native`、`agy_dynamic` 之间互相取用运行期函数。
- **`bridge ↔ release`**：`release` 取 `bridge` 的 `Store`／`Origin`／`TurnFence` 与共享常量；`bridge` 在解除卡住的路径上反过来取 `release`。

**为什么不直接改**：解除方式是把后端实现收敛到“协议 + 注册表”，让 `backends` 只依赖协议、实现模块只依赖协议；`bridge`／`release` 需要把互相调用的入口改成参数注入。这跨越 6 个模块重划边界、会改变后端扩展方式，属于重大架构变更，需要先定方向。

**当前处置**：不改，列为跟踪项。风险是新增能力时容易继续加深耦合。

## C. 重大决策待确认（`D1`–`D6`）

以下 6 项结构性与平台边界决策均来源于 `b4bcca2` 源码及文档实证缺口（详见 [ARCHITECTURE.md](../ARCHITECTURE.md) 与 [ADR 索引](../adr/README.md)），当前状态统一为 **`待确认`**，作为解锁 `S01`（CI）与 `S10` 退役/收敛动作的前置门禁。

| 编号 | 决策主题 | 可选方案与利弊权衡 | 推荐路径 | 影响切片 | 状态 |
| --- | --- | --- | --- | --- | --- |
| `D1` | **ACPX Shared Runtime `fs/*` cwd 子树硬限制策略** | **Option A**：维持 `acpx_backend.py` + `shared-prompt.cjs` 现有 Shared Runtime 架构，将 `fs/read_text_file` / `fs/write_text_file` 越界 `-32603` 与 `ACP_INVALID_RUNTIME_OPTION` 明确列为上游限制，跨目录读写依赖各 CLI 原生工具（回调型工具报 `unavailable`）。<br>**Option B**：推动上游 `acpx` 新增 `allowedRoots`/`fsRoot` 选项，或自建 in-process 直接 ACP 适配替换 Shared Runtime（代价：重做排队、多进程会管与 Windows 结构化控制）。 | **推荐 Option A**（若业务强需跨目录 ACP 回调再单开评估 Option B）。 | `S06`, `S10` | **待确认** |
| `D2` | **OAR (`@botiverse/oar`) vs ACPX + `NativeOwner` 执行层收敛策略** | **Option A**：保持 `backend='oar'` 为局部实验适配器（先剥离 `oar-bridge.mjs` 内联 `buildScriptedTurnHandler` 测试桩），待 OAR 在真实 AGY（含 Swarm/Teamwork/Dynamic、断连恢复与多轮续办）通过独立验收后再评估收敛。<br>**Option B**：立即全面转向 OAR 并删除 3,669 行 `agy_native.py`（高风险：OAR 当前仅支持 local single 且无 Swarm/Teamwork/Dynamic）。<br>**Option C**：彻底移除 OAR 适配器（代价：丧失真实热 `steer` 与 `outsideTurn` 事件通道）。 | **推荐 Option A**（保持隔离演进，先清测试桩）。 | `S08`, `S10` | **待确认** |
| `D3` | **V1 SQLite 历史任务与遗留契约兼容窗口** | **Option A**：无限期保留对无 `continuation_version`、无 `execution_policy`、无 `needs_session` 旧记录及首轮无参 `runner.py` 的只读/保守收敛兼容，严禁在源码里自动迁移或释放历史锁；仅在操作员独立清零历史库后才通过 `S10` 退场。<br>**Option B**：设定截止版本并编写一次性离线迁移脚本改写现役 `tasks.sqlite3`（高风险：违反不触碰既有生产任务锁原则）。 | **推荐 Option A**（保守兼容优先）。 | `S09`, `S10` | **待确认** |
| `D4` | **`agy_swarm` 与 `agy_mode` 双字段持久化归一化** | **Option A**：外部 Schema 与参数继续同时兼容 `agy_swarm` 与 `agy_mode`（沿用既有冲突拒收）；内部在 `S09`/`S10` 收口为单一路由解析谓词（`single`/`swarm`/`teamwork`/`dynamic` + `backend`），新记录继续双写兼容直到 `D3` 窗口关闭。<br>**Option B**：直接废弃 `agy_swarm` 字段（会破坏仍持旧工具快照的运行中宿主与历史任务回溯）。 | **推荐 Option A**。 | `S05`, `S09`, `S10` | **待确认** |
| `D5` | **未合入宿主补丁（`compat/hermes-silence` & SJ Jev `[SILENT]`）与 Gateway 重载边界** | **Option A**：保持 `compat/hermes-silence/`（锁定 `2bd378ed`）为纯可选外部补丁包，不合入 Call CLI 核心、不自动化修改或重启 gateway；待上游 Hermes 发行等价修复且本地完成真实重载验证后按 `README.md` 门控退场。<br>**Option B**：在 Call CLI 内置宿主源码状态探测器或长期背负跨版本补丁维护（扩大耦合且越权）。 | **推荐 Option A**。 | `S10` | **待确认** |
| `D6` | **`SECURITY.md` 策略漂移同步与自动化离线 CI 启用** | **Option A**：在 `S01` 立即修正 `SECURITY.md:7`（对齐 `native-skip`/`skip-permissions` 默认与旧记录不扩权事实），并新增纯离线 `.github/workflows`（仅运行 stdlib `unittest`、`node --test`、`git diff --check` 与文档 parity 检查，零联网/模型开销）。<br>**Option B**：只修 `SECURITY.md`，暂不添加 `.github/workflows`（继续仅依赖人工本地执行）。 | **推荐 Option A**（需确认是否允许在公共仓启用 GitHub Actions）。 | `S01` | **待确认** |

### Pre-Integration `0a63e0d` <-> `b4bcca2` Checkout Reconciliation Gate（整合前只读对账门禁）

在任何重设计切片面向本地原仓（`0a63e0d`）、整合工作树或现役部署环境落地之前，必须先通过只读清单对账（来源：`baseline.Gz1vkd/checkout-inventory.json`，**纯账面核对 / accounting-only，严禁读取或修改本地原仓 `0a63e0d`、`integration`/`ons` 检出或现役 `~/.hermes`/`~/.acpx`**）：

- **清点对比口径**：`public_commit` `b4bcca2` (`b4bcca239e05ad0fa3e3ca6f18b2fa91f074da3e`, `141` tracked 文件) vs `local_commit` `0a63e0d` (`0a63e0d0e94a284cf6e2177aa2db8e921d680ceb`, `121` tracked 文件)：
  - **`68 same`**：两检出内容完全一致的文件；
  - **`52 different`**：存在内容差异的文件，其中包含 **`15` 个运行时模块**（`14` 个根 `.py` 模块：`__init__.py`、`acpx_backend.py`、`agy.py`、`agy_dynamic.py`、`agy_native.py`、`backends.py`、`bridge.py`、`collab.py`、`events.py`、`native_continuity.py`、`omp_bridge.py`、`recovery.py`、`release.py`、`runner.py`，以及 `omp-extension.mjs`），外加 `fixtures/agy_native_agent.py`、`18` 份文档/技能/资源文件与 `18` 份测试文件；
  - **`21 only_public`**：仅公开基线 `b4bcca2` 独有的文件，包含 **`3` 个运行时模块**（`git_worktree.py`、`oar_backend.py`、`oar-bridge.mjs`）、`fixtures/oar_agy_agent.py`、`9` 份测试文件与 `8` 份文档/资源文件；
  - **`1 only_local`**：仅本地基线 `0a63e0d` 独有的文件（`PLAN.md`）。
- **门禁阻断条件（Gate Rule）**：
  1. 在 `architecture/ocs` 纯文档与独立公共基线分析阶段，所有工作严格停留在 `b4bcca2`（`141` 文件）与只读清单统计范围内，**不访问、不 diff、不修改**本地原仓 `0a63e0d` 或现役 `~/.hermes`/`~/.acpx`；
  2. 任何未来切片（尤其是 `S08`、`S09`、`S10` 或面向现役宿主部署的分支合并）在触及本地/现役检出前，必须先依据上述 `52 different` + `21 only_public` + `1 only_local`（`PLAN.md`）清单完成逐项合入/保留/退场核对并获得明确书面放行，防止覆盖未整合本地工作或误删 `PLAN.md` / 私有候选定制。

## 当前遗留：`agy_dynamic <-> agy_native`（2026-11-29 量化）

这是原 `SCC-2` 的最后一段，也是唯一仍在环内的后端边界。两向依赖各一句话：

- `agy_dynamic -> agy_native`：23 个私有符号（`ProtocolError`、`snapshot`、`snapshot_tolerant`、`additions`、`first_replay`、`pending_question`、`_DEGRADABLE_HISTORY_REASONS`、`_TOOL_STATUS_RANK`、`_agent_chunks`、`_check_degraded_drained_tools`、`_collect_reconcile_tools`、`_extract_post_dialogue_entries`、`_has_attributed_load_fatal`、`_has_completed_fatal_line`、`_iter_retry_streams`、`_iter_salvage_slices`、`_prior_turn_tool_ids`、`_reconcile_drained`、`_retry_pipe_tool_ids`、`_safe_tool_status`、`_salvage_wire_signals`、`_slice_after_prompt_boundary`、`_updates_have_fatal`）。
- `agy_native -> agy_dynamic`：`run_dynamic`（native 失败回退动态模式）。

**传递闭包实测**：从上述 23 个符号出发，闭包为 **36 个符号、1077 行**（占 `agy_native` 3657 行的 29%）。额外 13 个为 `_attribute_attempt_updates`、`_coalesce_message_slots`、`_coalesce_user_chunks`、`_entry_text`、`_history_diagnostic`、`_reconcile_drained_tools`、`_reconcile_non_tail_slots`、`_reconcile_retry_messages`、`_safe_slot_type`、`_text_len`、`_tool_history_conflict`、`dialogue_body`、`history_sections`。

**为什么必须同批做**：只搬 36 个符号到 `agy_replay.py` 不够 —— `agy_native -> agy_dynamic (run_dynamic)` 仍在，环只是换了顶点。必须同时把「native 失败回退 dynamic」的决策上移到路由层（与 `8be3c40` 把 OAR 分派上移 `backend_for` 同构），否则中间态更乱。

**验收要求**：迁移后 36 个符号在 `agy_replay` 有唯一定义，`agy_native`/`agy_dynamic` 均从它导入；`run_dynamic` 的调用点上移且保留回退语义；`test_agy_native_owner` / `test_agy_dynamic` / `test_agy` / `test_reporting_timecheck` / `test_interruption_continuity` 全绿；SCC 扫描只剩 `bridge <-> release`。

## `bridge <-> release` 环（2026-11-29 分析 → 2026-11-30 已解除 `97491b3`）

**结论**：环已消失。做法不是上移调用点（那条路当初排除是对的），而是把"释放"从 CLI 层剥离成 `release_fence.py`：`bridge` 在自己的 `BEGIN IMMEDIATE` 里直接调 `ReleaseFence.resources()`，共用连接，原子性不变，且不再 import `release`。配套抽出 `turn_fence.py` 与 `origin.py`。fence DDL 10 条与 HEAD 逐条比对完全相同。门禁 `test_no_cycles`。以下为当初的技术条件分析。

**精确形状**（各一条边，极细）：

- `release -> bridge`：`release.py:14/17` 需要 `Store, Origin, TurnFence, UNDELIVERED_PERMISSION_STATES`。
- `bridge -> release`：仅 `bridge.py:1433/1435` 一处，在 `_finish_turn` 内、`auto_release` 为真时调用 `release_resources(db, task, source='preprompt-failure', ...)`。

**为什么「上移调用点」不可行**：`_finish_turn` 在 `BEGIN IMMEDIATE` 事务内，`release_resources` 复用同一个 `db` 连接写 `release_fences` 与 `task.resource_state`。若把调用移到 runner 层另开事务，会把「结算事件写入」与「资源释放」拆成两个事务，存在中间态（事件已写入、释放未完成）。这不是风格问题，是原子性约束。

**已排除的方案**：

1. 上移调用点 —— 破坏事务原子性（见上）。
2. 在 `bridge` 内联一份释放逻辑 —— 与 `release.py` 形成第二套实现，违反 SSOT，且 `Release.install` 建表与 fence 状态机需要一并复制。
3. 全局注册回调（`bridge.set_release_hook`）—— 引入模块级可变状态，与「消除共享可变状态」直接冲突。

**推荐方案**：把 `release_fences` 的写入与 `task.resource_state` 迁移下沉为独立叶子（如 `release_fence.py`，仅依赖 sqlite 与标准库），`release.py` 的 `release_resources` 与 `bridge._finish_turn` 都改调它；`release` 保留编排与 `Release.install`，`bridge` 不再导入 `release`。这样环解开，且 fence 状态机只有一个实现。

**验收要求**：`bridge` 不再出现 `release import`；`release_fences` 写入路径唯一；`test_bridge`、`test_release_routes`、`test_lost_runner_recovery`、`test_runner`、`test_contract_parity` 全绿；SCC 扫描中 `['bridge','release']` 消失；新增门禁断言 `bridge.py` 不含 `release import` 且 `release_fence` 是 `release_fences` 的唯一写入者。

**风险**：中等。涉及事务边界与释放幂等（`previous.get('state') == 'released'` 的短路），必须先在现网数据上确认没有第三方直接写 `release_fences`。

**补充实测（同日，写入者与 schema 所有权）**：`release_fences` 的 DML 共 8 处（`release.py:203,238,357,647,708,725,883` 与 `:70` 建表），全部集中在 `release.py`，这一点支持下沉。但 `bridge.py` 对该表还有**结构性**依赖，不是纯读取：

- `bridge.py:210-225`（`TurnFence`）在触发器定义里用 `_release_fences_has_data` 探测表与 `data` 列，并写 `NOT EXISTS (SELECT 1 FROM release_fences WHERE task=OLD.id ...)` 的条件；
- `bridge.py:1469-1470` 在 `finish_close` 里读 `receipt`。

所以下沉范围不是「只把写入搬走」，而是**把 `release_fences` 的 schema 所有权（建表 + 触发器 + 写入 + 读取投影）整体下沉为一个模块**，`release.py` 与 `bridge.py` 都从它引用。若只搬写入，触发器仍留在 `bridge`，schema 定义会继续分裂，等于没解决。

据此，该批的最小范围是：叶子模块负责 `CREATE TABLE`、`PRAGMA` 探测、触发器、以及 insert/update 封装；`release.py` 保留编排（`Release` 状态机、reconcile、recover_native）；`bridge.py` 的 `TurnFence` 改为引用叶子提供的探测函数。风险相应升为**中高**，需在同一批内完成 schema 迁移且不改变任何列名与触发器语义，否则现网库会因 `CREATE TABLE IF NOT EXISTS` 与既有触发器不一致而静默走旧路径。

## 候选：Hermes `state.db` 只读访问有两套实现（2026-11-29 审计，未改）

**同一语义，两处实现**：

- `release.py:143 _ended_owner()`：`home/'state.db'` → 拒绝 symlink → `sqlite3.connect(mode=ro)` → `PRAGMA query_only=ON` → `BEGIN` → 断言 `schema_version == [(32,)]` → 读 `sessions` 单行的 `end_reason/ended_at/source/profile_name`。
- `native_continuity.py:130 _metadata(profile)`：`hermes_home/'state.db'` → 拒绝 symlink 且要求 parent 就是 home → 同样的只读连接与 `query_only` → 同样断言 `schema_version == [(32,)]` → **额外**校验 `sessions` 是 table、7 个列的类型、以及主键只有 `id` → yield 连接供上层查询。

**差异**：`native_continuity` 版本严格得多；`release` 版本宽松。

**收敛方案**：抽 `hermes_metadata.py` 叶子（`open_readonly(home)` 上下文管理器，统一 symlink 检查 + `schema_version` 断言 + `sessions` 表与列校验），两个模块都用严格版。

**为什么今天不做**（三条硬约束）：

1. **收紧即行为变更**：`release` 会从“宽松校验”变成“严格校验”。若某个 Hermes 版本的 `schema_version` 仍是 32 但列类型不同，`release` 的恢复路径会从接受变成拒绝——那是恢复能力的变化，不是等价重构。
2. **落在高敏感路径**：`_ended_owner` 决定“原 owner 是否已终止”，被 `release` 的恢复/接管判定直接消费。改错会让恢复误判。
3. **验证前提未满足**：必须先在**真实** `state.db` 上确认严格校验能通过，再谈迁移；本次只读审计没有跑这一步，不能凭“看起来一样”就合并。

**落地前的验证清单**：真实 state.db 上跑严格校验（版本 32 / 列类型 / 主键）→ 通过才迁移；迁移后 `test_release_routes`、`test_lost_runner_recovery`、`test_native_history_candidate`、`test_collab` 全绿；两处 `sqlite3.connect` 直连消失，只剩叶子内一处。

## `state.db` 版本断言过时（2026-11-29 实测，已修复 `e3e1ed0`）

**修复结果**：抽出 `hermes_metadata.py`（`KNOWN_METADATA_VERSIONS = {32, 33}` + `open_readonly()`），`native_continuity._metadata` 与 `release._ended_owner` 都改为调用它；`release` 首次获得结构校验（原来是只查版本号）。产品代码里不再有 `[(32,)]` 字面断言。门禁 `MetadataVersionSourceTests`（禁止字面版本、要求两模块走叶子、要求已知集合覆盖 32 与 33、要求 `state.db` 只有叶子打开）双向反证通过。`test_release_workflow` 固件同时补齐了 `sessions` 的 7 列并改为显式列名插入——它原本只有 5 列，是测试与生产结构漂移的另一处。以下为发现时的原始记录。

**实测事实**：本机 `~/.hermes/state.db` 的 `SELECT version FROM schema_version` 返回 **`[(33,)]`**（4.6 GB，4769 条 sessions，其中 3679 条有 `end_reason`）。

**代码断言**：`native_continuity.py:144` 与 `release.py:148` 都硬断言 `== [(32,)]`，否则抛 `ValueError('Unsupported ... schema')`。

**后果（按调用链推导，未在生产触发验证）**：

1. `release._ended_owner()` 被 `Release.build_receipt`（`release.py:170`）调用 → `prepare()` → `release_only_task` → CLI `release_only`。在当前 Hermes 版本下会抛 `Unsupported owner metadata schema`，**release_only 路径不可用**。
2. `native_continuity._metadata()` 被 `_allows`（`:66`）与 `_compression_ancestor`（`:160`）调用。`_allows` 外层的 `except (sqlite3.Error, OSError, ValueError): return False` 会把版本不匹配**静默转成拒绝**，所以 `NativeStore` 的跨 session 授权在当前环境恒为 False —— 安全方向是 fail-closed，但原生会话续接能力实际失效。

**为什么测试没发现**：`test_native_ended_owner.py:18` 与 `test_native_continuity.py:23` 的固件都写 `INSERT INTO schema_version VALUES (32)`，测试环境与生产环境漂移。

**修复方向（需决策，不是机械重构）**：

- 首选：**用结构校验替代版本号校验**。`native_continuity` 已经完整校验了 `sessions` 是 table、7 个列的类型、主键只有 `id`，版本号是冗余约束；若结构能兼容 33，放开版本号即可。`release._ended_owner` 需要补上同样的结构校验再放开。
- 次选：接受一个显式支持的版本集合（如 `{32, 33}`），由 Hermes 升级节奏驱动，但仍会在每次上游升级时再次断裂。
- 不可接受：直接把 32 改成 33（下次升级再断一次，且不解决结构未知的风险）。

**落地前必须先做**：在真实 `state.db` 上验证 33 版的 `sessions` 结构与代码期望一致（本次实测：列类型 0 处不匹配、主键为 `['id']`，结构与 32 描述相符，**支持放开版本号**）。然后跑 `test_native_ended_owner`、`test_native_continuity`、`test_release_routes`、`test_lost_runner_recovery`，并把固件的 `32` 改成与生产一致的版本或改成参数化。

## `agy_native.run_native` 是 1323 行的单函数（2026-11-30 测量，未动）

**现状**：`agy_native.py` 2651 行里，`NativeOwner` 占 633 行，十几个 swarm/诊断辅助函数合计约 600 行，而 **`run_native` 一个函数 1323 行**（`:1329-2651`）。这是全仓最大的单点复杂度。

**为什么值得做**：它承载 native AGY 会话的整个生命周期——启动、流式消费、工具配对、重放归因、结算、取消。任何一处改动都要在 1323 行里找位置，Locality of Change 在这里是最差的。

**为什么这一轮不动**：

1. **状态耦合紧**：`run_native` 内部持有 `owner`/`binding`/`baseline`/`policy`/`token` 等中途建立的对象，`run_dynamic` 的调用点（`:2609-2613`）依赖这些运行时状态——这正是上一轮「回退决策不能上移」的同一原因。
2. **没有阶段标记**：函数内没有清晰的 launch/stream/settle 分界注释，硬切需要先读懂 1323 行的真实控制流。
3. **测试覆盖是端到端为主**：`test_agy_native_owner` 等用 fixture 子进程模拟完整的 native 会话，适合验证"行为没变"，但不适合在拆分过程中快速定位破坏点。

**落地前置条件**：

- 先给它加阶段标记（在真实控制流的自然边界插入注释/空行分组），让人能说出"这 200 行是启动，这 500 行是流式，这 300 行是结算"；
- 每切出一块，都用 fixture 跑一次 `test_agy_native_owner` + `test_agy_dynamic` + `test_interruption_continuity`，确认行为不变；
- 优先切**不依赖中途状态**的块（纯函数式的分类/解析已经在上一轮抽到 `agy_replay`，剩下的要逐个判断）；
- 切不动的块就留着，**不为了达标把 1323 行硬拆成三个互传 15 个参数的函数**——那只是把复杂性从"一个长函数"搬到"一组紧耦合函数"，Deletion Test 会否掉它。

**验收标准**：`run_native` 降到 400 行以内且仍能一眼看出阶段；或者证明它必须这么大（那就把阶段标记做成长期结构，不强行拆）。
