# 0003. 执行运行时三适配器接缝（ACPX / NativeOwner / OAR）与策略门控

- **Status**: `proposed / 待确认`（核心收敛受 `D1`, `D2`, `D4`, `D6` 门控）
- **Related**: [ARCHITECTURE.md](../ARCHITECTURE.md) · [core-requirements.md](../../skill/references/core-requirements.md#agy-原生模式与薄桥边界) · `backends.py` · `acpx_backend.py` · `agy.py` · `agy_native.py` · `oar_backend.py` · `release.py` · 切片 `S06`, `S10`

## Context & Decision

`backends.py` 背后实际存在三套差异真实的执行运行时适配器：
1. `AcpxBackend`（`acpx_backend.py` + `shared-prompt.cjs`）：面向 `OMP`/`Codex`/`Pi` 及 `single` AGY，通过 ACPX Shared Runtime 管理持久化会话记录，支持 cancel+resume 介入。
2. `AgyBackend` + `agy_native.py`（`NativeOwner`）+ `agy_dynamic.py`：面向 AGY 原生 `swarm`/`teamwork`/`dynamic`，直接托管 `agy acp` stdio JSON-RPC，支持 `session/load` 全量对账与排队 `dialogue`。
3. `OarBackend`（`oar_backend.py` + `oar-bridge.mjs`）：可选实验性局部 AGY 适配器，经 `@botiverse/oar` 支持原生 `session.steer`。

同时存在三项跨切片结构问题：**命名误导**（`release.py:924` 与 `dashboard/plugin_api.py:24` 将 ACPX 释放适配器命名为 `NativeBackend`）、**工具链重复探测**（`acpx_backend.py`、`updates.py`、`release.py`、`shared-prompt.cjs` 分散拼装 Node/npm/ACPX 环境）与**路由字段冗余**（`agy_swarm` 与 `agy_mode` 双字段，见 [ARCHITECTURE.md#维度-9命名边界与词汇表](../ARCHITECTURE.md#维度-9命名边界与词汇表)）。

在用户就 `D1`（ACPX `fs/*` cwd 子树限制：Option A 接受限制 vs Option B 推动上游/替换 in-process ACP）与 `D2`（OAR vs ACPX+NativeOwner 长期收敛路线）拍板之前，我们决定：**以 `backends.py` 为稳定 `Seam` 保持三适配器并存与互不回退（fail-closed）**；在 `S06` 先于 `transport.py` 与 `shared-prompt.cjs` 收口工具链与 ACPX registry 装配（暂不触碰 `release.py`），在 `S09` 再将 `release.py` 接入统一工具链 Seam 并引入 `AcpxReleaseBackend` 与 `NativeBackend` 兼容别名；将运行时淘汰、剥离 `oar-bridge.mjs` 内联 `buildScriptedTurnHandler` 测试桩、评估 `models.cjs`（17 行浅壳）以及 `agy_swarm`/`agy_mode` 合并（`D4`）延后至 `S10` 门控切片。

## Considered Options

1. **立即删除 ACPX/NativeOwner 并全面切换至 OAR**：OAR 当前仅支持本地 `agy` 单代理实验路径且缺乏远程 SSH、OMP/Codex/Pi 多端支持与生产实装基线。
2. **立即在 `S06` 强制重命名导出并移除 `agy_swarm`**：会破坏既有 V1/V2 SQLite 记录反序列化与外部测试/脚本对 `NativeBackend` 的依赖。

## Consequences

- **真实 `Seam` 验证**：三个底层运行时在控制语义（cancel+resume / queued dialogue / steer）、权限配置（`native-skip` 默认策略，同步修正 `SECURITY.md:7` 漂移即 `D6`）与卸载证明上确实不同，抽象接缝具有真实杠杆。
- **`D1`/`D2`/`D4` 显式门控**：未获确认前，`S10` 绝不删减任何受支持运行时适配器或破坏旧记录兼容。
