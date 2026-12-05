# S16：显式收敛与安全关闭

基线 `ff6babc`。仅修改隔离 worktree 内的源码、测试和相关文档；未提交、推送、部署或操作现役插件。测试里的 Git commit、merge、冲突都发生在临时测试仓库。

## 行为与证据

| 判据 | 证据 |
| --- | --- |
| 建树时固定基线与目标 | [`collab.py`](collab.py) 的 `prepare_isolation` 固定命名的目标 ref；[`bridge.py`](bridge.py) 的 `Store.create` 在第一次 INSERT 保存 `isolation.base_commit` 和 `isolation.target_branch`。现有隔离启动测试同时核对子目录、实际分支和两项元数据。 |
| 主仓前进后仍完整收敛 | `test_converge_uses_dispatch_base_when_target_already_contains_first_worker_commit`：主仓先纳入 worker 第一条提交，再加入独立的 `upstream.txt`；CLI `converge` 仍返回 `changed_files=['app.txt', 'delivered.txt']`，收获未提交成果并合入，不把目标新增文件列为 worker 交付。报告差异按固定基线计算，目标脏文件重叠检查仍按实际合并范围计算。 |
| 同仓串行、冲突保留 | `test_second_converge_keeps_conflict_and_both_checkout_results` 验证第二个请求返回 `merge_conflict`、`cleaned=False`、`escalation_required=True`，目标保留 `MERGE_HEAD` 与 `UU app.txt`，第二棵树保留其内容。`test_converge_serializes_same_repo_across_databases` 用两个 CLI 进程、两个 DB 和阻塞的 Git hook 令请求重叠：第二个等第一个完成才进入合并，随后报告真实冲突。锁放在共享 Git 目录，linked checkout 和不同宿主请求使用同一把锁。 |
| 显式动作与权限 | CLI、Hermes `call_cli` 和 OMP `call_cli_omp` 公开 `converge(task_id, expected_turn?)`；不属于 `FINALIZING_OPERATIONS`，不关闭会话，不改变任务状态。集成用例走 Hermes coordinator / OMP bridge 实际分派，并覆盖活跃任务、过期 turn 和同 DB 目标 writer 拒绝。 |
| `close` 只回收，不收获或合并 | `test_close_cleans_unused_and_merged_trees_without_changing_target` 验证空树与已合入树均移除目录、Git 登记和任务分支；重复 `close` 仍报告已清理，目标 HEAD 不变。释放未获证据时不开始 Git 清理。 |
| 有未合入成果或状态不明则保留 | `test_close_retains_dirty_unmerged_ignored_and_squashed_work` 验证未提交、未合入、ignored 文件、squash 和 patch-equivalent 改写均返回 `cleaned=False` 与明确原因，工作树和两边 HEAD 均不变。`test_close_refuses_cleanup_when_task_branch_is_checked_out_in_target` 验证分支改在目标 checkout 检出后不碰原树或目标分支。 |
| 派发失败无残留 | `test_store_create_failure_leaves_no_worktree_or_branch` 注入 `Store.create` 异常，验证没有任务记录、同级目录、worktree 登记或 `call/*` 分支残留。回滚只用非强制删除。 |
| 测试不污染开发仓 | `git worktree list --porcelain` 前后均为同样 3 条路径、HEAD 和分支：原主树、当前隔离树、另一个既有隔离树。未清理他人的树。见[测试后原始清单](local://s16-worktrees-after.log)。 |

## RED / GREEN 原始输出

### RED（只新增测试和更新隔离记录期望，未改实现）

```sh
python3 -B -m unittest -q test_worktree_collab.IsolatedTaskLifecycleTests test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_uses_sibling_worktree_and_preserves_subdir
```

[完整原始输出（174 行）](local://s16-red.log)。以下为原文摘录，省略重复 traceback：

```text
python3.15 -m unittest: error: argument action: invalid choice: 'converge' (choose from 'connect', 'start', 'list', 'status', 'events', 'wait', 'reply', 'dialogue', 'permission', 'intervene', 'cancel', 'close', 'settle_lost_runner', 'release_only', 'recovery_status')
```

```text
KeyError: 'worktree_cleanup'
```

```text
AttributeError: 'Collaboration' object has no attribute 'converge'
```

```text
AssertionError: '  call/062e3fec\n' != ''
-   call/062e3fec
```

```text
----------------------------------------------------------------------
Ran 8 tests in 2.915s

FAILED (failures=3, errors=9)
```

首轮全模块回归另发现收敛成功清理回包重复传入 `harvest`，以及旧测试期待一个在当前 checkout 会被 `git branch -d` 拒绝的删除命令；修正后重跑。活跃 writer、跨宿主和 patch-equivalent 诊断的补充断言在最终回归中加入，未单独声称 RED。

### GREEN（最终代码）

```sh
CALL_CLI_PRINCIPAL=s16-test-fixture python3 -B -m unittest -q test_worktree_collab test_bridge test_plugin test_collab test_controller test_omp_bridge test_contract_parity
node --check omp-extension.mjs
git worktree list --porcelain
```

[完整 unittest 原始输出（23 行）](local://s16-green-final.log)，退出码 `0`；`node --check` 退出码 `0`。原始 unittest 结尾：

```text
----------------------------------------------------------------------
Ran 222 tests in 35.045s

OK
```

| 模块 | 测试数 |
| --- | ---: |
| `test_worktree_collab` | 36 |
| `test_bridge` | 61 |
| `test_plugin` | 24 |
| `test_collab` | 47 |
| `test_controller` | 14 |
| `test_omp_bridge` | 19 |
| `test_contract_parity` | 21 |

## 受影响旧测试

1. `StoreWorktreeIntegrationTests.test_isolated_start_uses_sibling_worktree_and_preserves_subdir`：隔离记录的精确期望增加 `base_commit` 和 `target_branch`，原有 cwd、子目录及分支断言保留。
2. `GitWorktreeHelperTests.test_verify_cleanup_safe_gates_and_non_force_execution`：目标分支已合入但未检出、且其他 checkout 的 HEAD 均不包含源 tip 时，不再期待一个无法安全执行的分支删除命令。现在验证 `cleanup_worktree` 保留原树；检出已合入的目标后，验证原树和分支均能非强制删除。未放宽原有脏树、占用、未合入或未验证门禁。

## 边界与剩余项

- **同内容不等于同历史。** 删除以派发基线相等或 `git merge-base --is-ancestor` 为准。祖先证明失败时，先对比完整 tracked tree，再用 `git cherry` 做补丁等价诊断；两者只解释为何看起来已合入，不授权删除原提交历史。缺派发元数据的历史任务保留，不猜测基线。
- `integrated=True` 不表示 `verified=True`。主流程的 `converge` 不接受模型提交的目标路径或验证命令；独立验收后可 `close`。如 Git 在移除树后仍拒绝 `branch -d`，回执区分 `cleaned`、`branch_deleted` 和 `branch_retain_reason`，不强删。
- 锁串行化 S16 的协作入口；手工 Git 命令、旧薄命令及其他不参加该锁的进程不在其控制下。DB writer 检查只覆盖同一任务库；关闭证据也不证明任意脱离后端的后代进程已停止。无需 daemon 或新依赖。
- Hermes/OMP 验证止于离线宿主适配与契约，未加载、操作或验证现役会话。
