# S14b：协调账本与自由输入单槽

`test_ledger.py` 未改，14 项全绿。指定回归 178 项，仅一条旧测试与新单槽规则冲突。没有修改测试、`recovery.FINALIZING_OPERATIONS` 或生产配置，没有提交、推送或部署。

## 实现位置

| 位置 | 行为 |
|---|---|
| `bridge.py:571`, `:641`, `:667` | 四个入口共用 `Store.dialogue`。在同一 `(turn, launch_id, epoch)` 只允许一条 `accepted` 自由输入；问题和 blocker 不占槽。撤回或认领释放槽。先校验目标及绑定，再原子替换；指向绑定问答的 `target_command_id` 不会空出自由槽。重复 command ID 继续走原幂等路径。 |
| `bridge.py:331`, `:342`, `:391` | 命令状态、实际观察到的时间戳及账本投影同事务写入 task 行。无关写入不重算投影。 |
| `bridge.py:939`, `:959`; `agy_native.py:2364`, `:2405`, `:2442`, `:2445` | 认领、开始发送、返回及取消记录各自状态。AGY 的认领与返回 stage 已在各次写事务提交后调用；2b 从另一只读连接确认。历史回放迟到的证据在结算时纳入。 |
| `bridge.py:1136`, `:1201`, `:1228`, `:1262`; `runner.py:71–86` | `intervene` 接受、排队、撤回以及目标 turn 启动/结算带时间证据。现有 runner 提交 `target_started` 后才发 `2:1`；2c 通过。`delivered=true` 在这里表示 runner 已认领目标 turn，不表示外部传输或业务效果已验证。 |
| `bridge.py:1303`, `:1325`, `:1341` | 结算事务先更新任务和账本，再写结算事件；事件保存 `clean_end_turn`，后续 turn 不必用当前 task 状态推断旧 turn 是否干净结算。 |
| `ledger.py:12`, `:24`, `:46`, `:70`, `:80`, `:164` | 五类效应；账本只投影协调元数据，不复制 prompt、问题正文、事件正文或 task state。由 turn/interaction 划分证据；失败工具不算进展；历史缺时间戳的条目不从事件时间倒推。`unsent` 含无法确认送达的终态，不等于证明未曾发送。 |
| `events.py:79`; `pulse.py:90` | 账本和 pulse 共用真实进展 stage 判定；认领、返回、quiet 等通知不再掩盖读/查 churn，但不改事件文本或投递。 |
| `release.py:184`, `:281`, `:530`, `:577`, `:639`, `:655`, `:817`; `release_fence.py:103` | 有效 close 把同一账本冻结在 `tasks.data` 和 `release_fences.data`；无账本的未封存旧任务也可在 close 时重建。资源撤销时同步现有命令投影，不更改 close/释放证据门槛。 |

## 验证

### 初始 RED：`python3 -m unittest test_ledger`

原始进度、代表性错误行及汇总（省略重复 traceback）：

```text
FFFF.FFFFEEEEEEEEEEF
```

```text
ModuleNotFoundError: No module named 'ledger'
AssertionError: ValueError not raised
```

```text
- ['2:1 started: missing coordination_ledger']
+ []

----------------------------------------------------------------------
Ran 14 tests in 0.396s

FAILED (failures=9, errors=10)
```

实现账本后曾剩 1 个失败：`test_ledger.py:900` 在调用 ledger **之前**断言 `pulse.should_warn_churn(...)` 为真。`pulse` 原先把认领与返回两条通知都计作进展，导致结果为假。修复实现而非断言。

### 最终 GREEN：`python3 -m unittest test_ledger`

```text
..............
----------------------------------------------------------------------
Ran 14 tests in 5.194s

OK
```

补充回归：`python3 -m unittest test_pulse test_release_workflow test_lost_runner_recovery`。

```text
..........................
----------------------------------------------------------------------
Ran 26 tests in 3.589s

OK
```

### 指定回归：未全绿

执行了指定的 `python3 -m unittest test_bridge test_collab test_plugin test_omp_bridge test_worktree_collab test_sensor_truth 2>/dev/null || python3 -m unittest test_bridge test_collab test_plugin test_omp_bridge test_worktree_collab`。本 worktree 无 `test_sensor_truth.py`，回退到五个模块。以下为原始错误及汇总行（省略 traceback）：

```text
ERROR: test_dialogue_withdraw_and_supersede_exact_accepted_target_idempotent_and_no_resurrection (test_bridge.StoreTests.test_dialogue_withdraw_and_supersede_exact_accepted_target_idempotent_and_no_resurrection)
```

```text
ValueError: Free-form dialogue slot occupied by d1; withdraw or supersede it first

----------------------------------------------------------------------
Ran 178 tests in 35.596s

FAILED (errors=1)
```

## 生产库只读回放

以 `?mode=ro`、`PRAGMA query_only=ON` 在一个读事务内分批读取（task `LIMIT 100`、event `LIMIT 500`，按 `rowid` 翻页），查完即关；未复制数据库。以 `build_coordination_ledger` 计算，只输出聚合。当前库包含 904 条；另报告按 task `rowid`、task 内命令 JSON 顺序取的前 896 条。该前缀不是独立保存的历史快照。

原始输出：

```text
tasks=397
current_snapshot: dialogue=904 undelivered=143 baseline_three_statuses=132
statuses: cancelled=13, not_sent=85, returned=761, superseded=34, unknown=4, withdrawn=7
effects: late_tail_note=3, no_observable_shift=92, question_answered=26, shifted_to_progress=640, unsent=143
row_order_prefix: dialogue=896 undelivered=139 baseline_three_statuses=130
statuses: cancelled=13, not_sent=84, returned=757, superseded=33, unknown=2, withdrawn=7
effects: late_tail_note=3, no_observable_shift=92, question_answered=26, shifted_to_progress=636, unsent=139
```

896 条按任务指定的三状态口径为 **130 = 84 not_sent + 33 superseded + 13 cancelled**。按账本 `delivered=false` 还含 2 `unknown` 和 7 `withdrawn`，为 **139**。当前完整快照同口径分别为 **132** 和 **143**。

## 冲突与边界

- `test_bridge.py:743–749` 要求 `d1` 与 `d_other` 两条未认领的自由输入在同一绑定同时处于队列。`test_ledger.py:207–222` 要求同一前置条件下拒绝第二条。两者不能同时成立。保留两份测试原状，以 S14b 为实现规格。若确认退役旧契约，最小测试调整是把 `d_other` 的提交挪到 `d1` 撤回及撤回幂等断言之后，并删除撤回快照中已存在 `d_other` 的断言；原测试剩余替换、幂等、无复活和封口检查可以保留。
- 单槽确实禁止同时挂起两条自由输入（例如提醒和纠偏）；认领后能排下一条，问题/多问题/blocker 不受此槽限制。未从提示词猜测用途，也未增加绕过机制。
- 2b/2c 的时序成立；2b 的返回瞬间仅保证已提交的生命周期证据和非 `unsent`，不要求尚未回放的工具/阶段已出现。分类是可观测信号，不证明命令导致了业务结果。
