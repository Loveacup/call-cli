# 0005. `agy_native.py` 内部深模块拆解与历史对账接缝化

- **Status**: `accepted`
- **Related**: [ARCHITECTURE.md](../ARCHITECTURE.md) · [core-requirements.md](../../skill/references/core-requirements.md#agy-原生模式与薄桥边界) · `agy_native.py` · `agy_dynamic.py` · 切片 `S07`, `S08`

## Context & Decision

`agy_native.py` 当前膨胀至 3,669 行（占全仓运行时 Python 代码近半），将六类本质不同的职责耦合在同一文件中：
1. ACP stdio JSON-RPC 传输与单请求状态循环（`NativeOwner`：`agy_native.py:33-666`）；
2. 历史快照归一化与前缀校验/降级流打捞（`normalize`, `snapshot`, `snapshot_tolerant`, `additions`, `first_replay`, `_reconcile_drained`, `_reconcile_retry_messages`：`774-1615, 1938-2343`）；
3. Swarm / Teamwork 话术与工具状态切片分类器（`_classify_swarm_slice` 及正则集合：`668-773, 1737-1937`）；
4. 对话边界与非增长 `incomplete_question` blocker 核销管理（`dialogue_body`, `history_sections`, `deferred_questions`：`1655-1691, 2823-3557`）；
5. 取消清理、会话卸载与原生回执提交（`cancel_cleanup`, `unload`, `native_cleanup_commit`：`2380-2504`）；
6. 外部入口协调循环 `run_native`（`2344-3669`）。

更严重的是，`agy_dynamic.py:8-15` 直接导入了 `agy_native.py` 的 **24 个公私符号（含 18 个 `_` 前缀私有符号）**，并重复实现了 `ReviewTracker` 缺失循环与降级挽救逻辑（`agy_dynamic.py:461-581`），使内部历史对账算法的任何重构都会立刻击穿 Dynamic 模式。

因此我们决定在 `S08` 按 `codebase-design` 原则对 `agy_native.py` 实施**内部深模块拆解（保持 `run_native` 与 `run_dynamic` 对外 `Interface` 不变）**：
- 内部拆解为 4 个单一职责私有子模块（`agy_native_rpc.py`、`agy_native_reconcile.py`、`agy_native_swarm.py`、`agy_native_lifecycle.py`），原 `agy_native.py` 降至薄编排协调器；
- 将 `snapshot`/`snapshot_tolerant` 合并为参数化原语，统一 live 与降级答案挽救并复用 `events.ReviewTracker`，对外仅暴露结构化对账接口以彻底消除跨模块 `_` 私有符号导入。

## Considered Options

1. **保持 `agy_native.py` 单文件现状仅靠测试约束**：3,669 行与过深的嵌套循环（`run_native` 单函数逾 1,300 行）已严重损害局部性，任何对 `deferred_questions` 或 Swarm 分类的微调都伴随高回归风险。
2. **抛弃现有逐帧历史前缀校验，改写为宽松最终覆盖**：会导致已建立的回放防重复、反序工具重放检测、fatal 优先级与未完片段归属等硬不变量失效。

## Consequences

- **外部零破坏、内部高内聚**：`AgyBackend.run` -> `run_native` / `run_dynamic` 接缝保持稳定，`Store` 与测试不必理解内部打捞分支细节。
- **跨模块清理**：`agy_dynamic.py` 从直接依赖 24 个公私符号（含 18 个 `_` 私有函数）转为消费显式历史对账内部接口；配合 `S07` 将 `test_agy_native_owner.py`（2,823 行）与 `test_native_history_candidate.py`（1,662 行）重锚至清晰模块接口（Replace, Don't Layer）。
