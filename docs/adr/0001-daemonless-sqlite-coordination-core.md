# 0001. 无守护进程的单 POSIX 主机 SQLite 协调核心

- **Status**: `accepted`（关联待确认决策 `D3`：V1 SQLite 历史兼容窗口）
- **Related**: [ARCHITECTURE.md](../ARCHITECTURE.md) · [core-requirements.md](../../skill/references/core-requirements.md) · `bridge.py` · `runner.py` · `updates.py` · 切片 `S02`, `S09`, `S10`

## Context & Decision

Call CLI 需要在 Hermes、OMP、Codex、Pi 与跨设备 SSH 之间协调长运行任务，同时严禁常驻后台调度守护进程、外部数据库或接管用户手动终端（[ROADMAP.md:84-87](../../ROADMAP.md#L84-L87)、`runner.py:1`）。因此我们决定继续以**单 POSIX 主机 SQLite 单库 + `fcntl.flock` 设备锁 + 按轮短命 `runner.py`** 作为协调核心的唯一事实源：所有写操作通过 `BEGIN IMMEDIATE` 序列化，所有只读观察路径（`list`/`status`/`events`/`recovery_status`）强制 `?mode=ro` + `PRAGMA query_only=ON`（`bridge.py:300-305`），单目录/资源写互斥通过 `Store._check_writers`（`bridge.py:350-376`）在事务内原子检查。

## Considered Options

1. **引入常驻本地/分布式守护进程（Daemon / Broker）**：虽可简化进程保活与跨轮推送，但违背项目“零常驻服务”定位，并引入额外的安装、崩溃恢复、多 profile 竞争与权限管理面。
2. **拆分为多库或外部 KV/Redis 缓存**：会破坏 `Store._check_writers` 跨表面互斥不变量，已在规则正本中明确禁止以新建 DB 绕过单 writer 锁（[core-requirements.md:59](../../skill/references/core-requirements.md#L59)）。

## Consequences

- **杠杆与局部性**：协调状态、事件游标 `seq`、命令幂等记录与恢复围栏集中在单一 `tasks.sqlite3`（11 张表、15 个 triggers，见 [dependencies-and-flows.md#21-sqlite-taskssqlite3-表触发器与读写隔离边界](../architecture/dependencies-and-flows.md#21-sqlite-taskssqlite3-表触发器与读写隔离边界)）事务边界内，7 类宿主入口无需独立状态同步服务。
- **约束与代价**：协调主机必须为支持 `fcntl` 的 POSIX 环境（Windows 仅通过 `remote-client.ps1`/`codex-ssh.cjs` 作发起或执行端，[docs/configuration.md:43](../configuration.md#L43)）；`runner.py` 异常消失后需要两步恢复（`settle_lost_runner` + `release_only`）。
- **历史兼容未决项（`D3`）**：V1 历史任务记录缺少 `continuation_version`、`execution_policy`、`needs_session`、`acpx_created`、`session_creation_attempted` 等字段，当前代码靠零碎防御分支保留读回；何时设只读迁移与退场窗口留待 `D3` 确认后在 `S09`/`S10` 落地。
