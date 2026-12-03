# 0002. 统一宿主入口接缝、闭集投影与事件投递策略

- **Status**: `accepted`（关联待确认决策 `D5`：未整合宿主补丁与 gateway 工具 schema 重载门禁）
- **Related**: [ARCHITECTURE.md](../ARCHITECTURE.md) · [core-requirements.md](../../skill/references/core-requirements.md#事件分流实质进展汇报与-600s-复核未部署源码候选) · `__init__.py` · `collab.py` · `omp_bridge.py` · `omp-extension.mjs` · `events.py` · `recovery.py` · 切片 `S01`, `S03`, `S04`, `S05`

## Context & Decision

当前 Call CLI 对外暴露 7 类入口表面（CLI/Python、Hermes 工具、Hermes Dashboard、OMP RPC 扩展、Node/PS1 SSH 客户端、Windows Codex 桌面桥与 worktree 薄辅助），但参数校验、公开字段过滤（`_public_task` / `Coordinator.public` / `HostBridge.public`）以及事件降噪过滤（`runner.py` vs `omp-extension.mjs`）目前在多个入口间分散拷贝，导致同一修复需改四处且极易出现 schema 与投影漂移。我们决定将**宿主身份捕获与投递通道**留在 `Ingress Adapter Seam`，而将**动作/参数 Schema 校验、闭集红线投影与事件投递分级策略**下沉至协调核心的共享深模块（`S03`/`S04`/`S05`），并针对跨语言面（Python 与 `omp-extension.mjs`）以黄金契约测试钉死一致性。

## Considered Options

1. **将所有入口合并为单一 HTTP/守护网关**：会打破 `collab.py` 零端口依赖、`omp-extension.mjs` 本地 `omp --mode rpc` stdin 桥接与 Hermes `ctx.dispatch_tool` 原生来源绑定。
2. **维持各入口独立维护校验与投影函数**：成本最低但重复逻辑持续扩散，新增字段（如 `question_ids`、`blocker_interaction_seq`）时易发生某端漏校验或泄漏 `native_snapshot`/`prompt`/`actor`。

## Consequences

- **保留外部契约 100% 稳定**：`collab.py` CLI 子命令与标志、`__init__.py` `SCHEMA`、`omp-extension.mjs` `call_cli_omp` 工具契约及 `dashboard/plugin_api.py` 路由均原样保留。
- **局部性提升**：公开任务投影集中到单一投影模块（消除 `collab.py:51`、`__init__.py:208`、`omp_bridge.py:55` 三套拷贝）；`events.classify_event_delivery` 成为跨语言事件降噪权威源。
- **运行态边界（`D5`）**：源码层契约统一不自动刷新已运行 Hermes gateway 的旧工具 schema 快照，也不自动应用 `compat/hermes-silence/` 或私有 SJ Jev `[SILENT]` 候选，需按 `D5` 独立部署门禁验证。
