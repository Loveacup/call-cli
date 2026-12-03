# 架构决策记录（ADR）索引

本目录记录 Call CLI（`architecture/ocs` 分支，基线 `b4bcca2`，`141` 文件：`16+15+8+36+66`）重设计中**高逆转成本、缺少上下文时易误改、且存在真实权衡**的架构决策。所有行为规则正本仍位于 [core-requirements.md](../../skill/references/core-requirements.md)，总架构视图位于 [ARCHITECTURE.md](../ARCHITECTURE.md)，配套清册/依赖/切片与进度见 [file-inventory.md](../architecture/file-inventory.md)、[dependencies-and-flows.md](../architecture/dependencies-and-flows.md)、[backlog.md](../architecture/backlog.md) 与 [progress.md](../architecture/progress.md)。

| ADR | 标题 | 状态 | 关联切片 / 待确认决策 |
| --- | --- | --- | --- |
| [ADR-0001](0001-daemonless-sqlite-coordination-core.md) | 无守护进程的单 POSIX 主机 SQLite 协调核心 | `accepted`（含 `D3` 待确认） | `S02`, `S09`, `S10` · `D3` |
| [ADR-0002](0002-unified-host-ingress-and-projection-seam.md) | 统一宿主入口接缝、闭集投影与事件投递策略 | `accepted`（含 `D5` 待确认） | `S01`, `S03`, `S04`, `S05` · `D5` |
| [ADR-0003](0003-execution-runtime-seams-acpx-native-oar.md) | 执行运行时三适配器接缝（ACPX / NativeOwner / OAR）与策略门控 | `proposed / 待确认` | `S06`, `S10` · `D1`, `D2`, `D4`, `D6` |
| [ADR-0004](0004-fail-closed-recovery-and-durable-fences.md) | Fail-Closed 恢复状态机与 SQLite 持久围栏 | `accepted` | `S09` |
| [ADR-0005](0005-agy-native-history-reconciliation-decomposition.md) | `agy_native.py` 内部深模块拆解与历史对账接缝化 | `accepted` | `S07`, `S08` |
