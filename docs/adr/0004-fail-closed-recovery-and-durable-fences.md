# 0004. Fail-Closed 恢复状态机与 SQLite 持久围栏

- **Status**: `accepted`
- **Related**: [ARCHITECTURE.md](../ARCHITECTURE.md) · [core-requirements.md](../../skill/references/core-requirements.md#写占用恢复合同) · `bridge.py` · `recovery.py` · `release.py` · 切片 `S09`

## Context & Decision

跨 CLI 异步协作中，进程退出（包括 `exit 0`）、SSH 断线、控制超时或父进程被杀均无法证明远端执行体或派生子进程已经停止工作。为此我们确立 **Fail-Closed 恢复与持久围栏架构**：
1. 任何不确定结果、断连、失联 runner 或缺证关闭均保留 `business_state='unknown'` 与 `write` 资源占用（HOLD），**严禁自动重放业务或重复执行不确定外部 `close`**。
2. 对失联 runner 实行显式两步恢复：Step 1 `settle_lost_runner`（`release.py:405-591`）验证 PID 死亡/僵尸/复用后将当前轮次封入 `turn_fences` SQLite 表与 triggers（`bridge.py:120-282`），保留写锁；Step 2 `release_only` 仅在严格读回证明成立（本地非 native ACPX `closed` + `no-session`）或调用者显式传入 `abandon=true` 时释放协调所有权，并写入 `release_fences`（`release.py:65-111`）。
3. 跨路线只读排查 `recovery_status` 严格采用闭集投影（`recovery.py:122-280`），所有释放回执均显式声明 `all_descendants_proven_stopped=False` 与 `arbitraryDetachedDescendantsProven=False`。

## Considered Options

1. **仅在应用层记录 `state='closed'` 而不安装 SQLite triggers**：旧 `runner.py` 进程或加载了旧代码的长期宿主进程仍可能向已释放任务写回晚到终态或复活旧记录。
2. **Runner 死亡时自动释放工作区写锁**：可能造成后继写入方与仍存活的孤儿/远端执行进程并发破坏同一工作区。

## Consequences

- **防篡改局部性**：SQLite triggers（`TurnFence` 6 个 + `Release` fence 6 个 + `Release` revision 3 个，共 15 个触发器）将“已封闭轮次不可再写”下沉为数据库级不变量，阻止陈旧代码路径越界写入；`task_revisions` 仅按目标任务按需注册（`release.py:76-86`），不对无关任务产生写放大。
- **状态机拆分必要性（`S09`）**：目前 `bridge.py`（1,402 行）、`release.py`（1,000 行）与 `recovery.py`（512 行）存在 `bridge.py <-> release.py` 循环（`C5`）、`_ExistingStore` 旁路、`NativeStore` 覆写私有钩子与 `release.py:15` 私有符号导入；`S09` 将抽离 `fences.py` 与 `PrincipalPolicy` Port，提升 `recovery` 辅助为公开接口，并引入 `AcpxReleaseBackend`（保留 `NativeBackend` 兼容别名）同时不削弱任何 trigger 保护。
