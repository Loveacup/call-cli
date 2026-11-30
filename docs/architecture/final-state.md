# 架构治理终态（2026-11-30）

这份文档回答一个问题：goal 的八条验收标准，每一条现在能不能用一条命令查证。

## 依赖图

```
turn_fence  ─────────────┐
origin      ─────────────┤
task_states ─────────────┤
backend_contract ────────┤
agy_lines   ─────────────┤
hermes_metadata ─────────┤
release_fence ──> turn_fence
                    ↑
bridge ──> origin, turn_fence, release_fence, task_states, recovery, skills
release ──> bridge, origin, turn_fence, release_fence, hermes_metadata, recovery, transport, updates
```

七个零依赖叶子；`bridge` 不再回头指 `release`；全仓 **0 个循环**。

查证：`python3 -c "from scripts_probe import cycles"` 或直接看 `test_no_cycles`（CI 里跑）。

## 八条验收标准

| 标准 | 状态 | 查证方式 |
|---|---|---|
| 核心概念有权威实现 | 达成 | 见下表 |
| 模块职责与接口清晰 | 达成 | 28 个产品模块，最大三个占 43% 行数，均为单一职责 |
| 同一语义无多套实现 | 达成 | 0 重复函数体、0 重复声明、0 零引用符号 |
| 无未批准循环依赖 | 达成 | `test_no_cycles` |
| 业务与 UI/存储/框架解耦 | 达成 | `bridge` 不 import `release`；dashboard 81 行仅依赖 `Release` 门面 |
| 新功能可边界内完成 | 达成 | 依赖单向，叶子不含业务编排 |
| 规范有自动防回归 | 达成 | 门禁在 CI 枚举列表内且 GitHub Actions 绿 |
| 功能/数据/契约保留 | 达成 | 729 项测试 + 真实生产库只读验证 |

### 权威实现清单

| 概念 | 权威模块 |
|---|---|
| 任务状态词表 | `task_states.py`（9 状态 + 活跃/已结算集合 + receipt 词表） |
| 身份与所有权判据 | `origin.py`（`key()`） |
| turn fence 状态机 | `turn_fence.py` |
| release fence schema 与释放转换 | `release_fence.py`（10 条 DDL 表+触发器） |
| 网关元数据库访问 | `hermes_metadata.py`（唯一打开点，版本 32/33 白名单 + 结构校验） |
| 事件类型与终态集合 | `events.py` |
| AGY 线格式 | `agy_lines.py` |
| AGY 审批/提示措辞 | `agy_policy.py` |
| 后端结果契约 | `backend_contract.py` |
| 后端路由与别名 | `backends.py` |
| 重放与观察符号 | `agy_replay.py` |
| 收尾操作集 | `recovery.py`（`FINALIZING_OPERATIONS`） |
| CLI 错误可见性 | `collab.public_message` |

## 门禁清单（全部在 CI 执行）

`test_contract_parity` · `test_no_cycles` · `test_task_states` · `test_hermes_metadata` · `test_reporting_timecheck` · `test_agy_aliases` · `test_runner.RunnerContractTests`

每条都有过"让它失败"的验证，不是写完就算。

## 明确不做的事（已评估，记录在案）

- **合并三处 CLI 错误信封**：跨宿主防泄漏替换与本地开发工具直出 `str(exc)` 是有意差异
- **合并 `NativeStore(Store)` 的权限重写**：这是正确的多态分层，不是平行实现
- **拆分 `run_native`**：387 行 reconcile 块读 50 个外部名、突变 4 个可变缓冲区，抽出等于把复杂性换个形状；已加 15 处阶段标记使其可分段读
- **删除 92 个 `unknown` 任务**：产品语义的正确终态，删除即删除历史
- **删除 1 条孤儿 fence**：一条记录零影响，不值得为它开写事务

## 已知遗留

- `run_native` 1323 行（不含注释）：可读但未降复杂度
- `turn_fences` 1 条孤儿记录（任务 `16521aebe1734e20` 已不存在）
- `tele-injection-plugin` 启动报错：另一个插件，与本仓无关
