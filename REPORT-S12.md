# S12 验收报告

## 改动

- `Collaboration.start` 和 Hermes 原生工具共用 `collab.prepare_isolation`：先预分配任务 ID，从 `HEAD` 创建外部兄弟 worktree，保留仓库内相对子目录，再创建任务。任务启动前写入 `isolation` 元数据。
- Hermes 和 OMP 工具接受布尔 `isolate`，OMP 的 Python 桥接转发给 `Collaboration.start`。`Store.create` 未收到预分配 ID 时仍沿用原生成逻辑。
- 非本地、非写任务、非 Git 目录均拒绝隔离，不写入任务行。两个隔离写者可以与原仓库写者共存；同一 worktree 的写者仍受原锁保护。
- worktree 准备成功而 `Store.create` 失败时，尝试非强制 `git worktree remove`；若 Git 拒绝移除，报错包含残留路径以及原始创建失败信息。未改动 `_check_writers` 或 `git_worktree.py`。

## RED：实现前运行四条新测试（退出码 1）

```text
EEEE
======================================================================
ERROR: test_isolated_start_uses_sibling_worktree_and_preserves_subdir (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_uses_sibling_worktree_and_preserves_subdir)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-isolation/test_worktree_collab.py", line 243, in test_isolated_start_uses_sibling_worktree_and_preserves_subdir
    task = app.start(client, prompt='edit app', cwd=str(self.repo_root / 'packages/app'),
                     write=True, isolate=True)
TypeError: Collaboration.start() got an unexpected keyword argument 'isolate'

======================================================================
ERROR: test_isolated_writers_coexist_without_disabling_same_worktree_lock (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_writers_coexist_without_disabling_same_worktree_lock)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-isolation/test_worktree_collab.py", line 262, in test_isolated_writers_coexist_without_disabling_same_worktree_lock
    first = app.start(client, prompt='first edit', cwd=repo, write=True, isolate=True)
TypeError: Collaboration.start() got an unexpected keyword argument 'isolate'

======================================================================
ERROR: test_isolated_start_rejects_non_git_directory_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_non_git_directory_without_task_row)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-isolation/test_worktree_collab.py", line 278, in test_isolated_start_rejects_non_git_directory_without_task_row
    app.start(client, prompt='edit outside git', cwd=str(non_repo), write=True, isolate=True)
    ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
TypeError: Collaboration.start() got an unexpected keyword argument 'isolate'

======================================================================
ERROR: test_isolated_start_rejects_remote_device_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_remote_device_without_task_row)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-isolation/test_worktree_collab.py", line 285, in test_isolated_start_rejects_remote_device_without_task_row
    app.start(client, prompt='edit remotely', cwd=str(self.repo_root),
    ~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
              device='ssh', write=True, isolate=True)
              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
TypeError: Collaboration.start() got an unexpected keyword argument 'isolate'

----------------------------------------------------------------------
Ran 4 tests in 1.805s

FAILED (errors=4)

```

## GREEN：实现后使用 `python3 -m unittest -v` 重跑同四条测试（退出码 0）

```text
test_isolated_start_uses_sibling_worktree_and_preserves_subdir (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_uses_sibling_worktree_and_preserves_subdir) ... ok
test_isolated_writers_coexist_without_disabling_same_worktree_lock (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_writers_coexist_without_disabling_same_worktree_lock) ... ok
test_isolated_start_rejects_non_git_directory_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_non_git_directory_without_task_row) ... ok
test_isolated_start_rejects_remote_device_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_remote_device_without_task_row) ... ok

----------------------------------------------------------------------
Ran 4 tests in 1.158s

OK

```

### `python3 -m unittest test_worktree_collab test_collab test_plugin`（退出码 0）

原始结尾；略去现有测试过程中的事件输出。

```text
----------------------------------------------------------------------
Ran 98 tests in 26.140s

OK

```

### `node --test test_omp_extension.mjs`（退出码 0）

```text
✔ real bridge wrapper preserves safe model rejection without exposing provider errors (1612.304792ms)
✔ dialogue keeps native owner polling and requires explicit stable intent (0.520875ms)
✔ registered OMP tool advertises dialogue without host identity fields (0.20575ms)
✔ model timeout is refused before binding and continuation clear remains available (0.128709ms)
✔ stage and question wake correct session once and never expose capability (0.284292ms)
✔ Dynamic permission wakes origin with exact script and decision retains polling (0.104709ms)
✔ quiet and active review requests survive stage coalescing without automatic control (0.135959ms)
✔ session switch discards in-flight notification without canceling business (0.084708ms)
✔ injected host fields are rejected before bridge access (0.059542ms)
✔ switch during bridge read drops late old-session result (0.14575ms)
✔ reply resumes polling after consumed question without replaying its seq (0.121334ms)
✔ late waiting_reply poll cannot stop a successful reply round (0.119583ms)
✔ concurrent first starts share binding and both deliver completion (0.125625ms)
✔ busy read does not stop another tracked task (0.114375ms)
✔ error read does not stop another tracked task (0.058834ms)
✔ stage bursts coalesce while repeated stage text stays quiet (0.072417ms)
✔ pending intervention polls past cancelled source into target completion without status (0.133875ms)
✔ completed without an authorized continuation stops polling (0.056791ms)
✔ cancelled without an authorized continuation stops polling (0.023333ms)
✔ closed without an authorized continuation stops polling (0.02825ms)
✔ unknown without an authorized continuation stops polling (0.02425ms)
✔ close clears a pending intervention timer (0.04675ms)
✔ detach clears a pending intervention timer (0.044917ms)
✔ AGY unknown wakes original initiator without a status request and preserves review intent (0.077292ms)
✔ AGY unknown snapshot without terminal event still raises one origin attention notice (0.056542ms)
✔ OMP unknown snapshot wakes once per turn and preserves actionable HOLD (0.096791ms)
✔ OMP terminal attention is deduplicated without hiding legacy unknown events (0.588458ms)
✔ late prior-turn unknown cannot block current-turn snapshot attention (0.168667ms)
✔ unknown event with running snapshot is not repeated by next snapshot (0.067875ms)
✔ legacy unknown without turn uses current task turn without duplicate fallback (0.095541ms)
✔ historical turn attention does not repeat (0.165375ms)
✔ historical turn attention is delivered when first late (0.065125ms)
✔ unattributed legacy unknown events stay visible without repeated snapshot attention (0.090958ms)
✔ current host can explicitly release an old unknown task without a start or old identity (0.049042ms)
✔ diagnostic events forward in follow-ups without stalling cursor (0.057709ms)
✔ start forwards host_context.session_name safely and validates optional group (0.239291ms)
✔ real omp_bridge roundtrip preserves group, origin_context, runtime_links, and secrets without launching runner (1009.413042ms)
✔ running stream interruption diagnostic immediately triggers followUp without flushing buffered answers (0.215375ms)
✔ registered OMP tool Zod schema advertises question_ids while keeping question_id scalar string (0.193417ms)
✔ createAdapter.execute forwards question_ids on dialogue and reply while keeping polling scheduled (0.109084ms)
✔ createAdapter.execute rejects invalid question_ids and question_id combinations before mutating state (0.322375ms)
✔ end-to-end real omp_bridge.py subprocess exercises question_ids on dialogue and reply (subset + D4 merge + raw bytes) (1650.825666ms)
✔ registered OMP tool Zod schema advertises blocker_interaction_seq as optional non-negative int (0.369791ms)
✔ createAdapter.execute forwards and validates blocker_interaction_seq without mutating state on rejection (0.315583ms)
✔ end-to-end real omp_bridge.py subprocess exercises blocker_interaction_seq=0 accept, withdraw, re-bind and settled idempotency (1208.814458ms)
✔ recovery_status works pre-bind via read-only observe without scheduling timer and enforces strict task_id validation (0.332ms)
✔ status never starts, activates, or stops polling for owned or nonowned tasks while start/control wait remains active (0.116291ms)
✔ end-to-end real omp_bridge.py subprocess supports pre-bind list and recovery_status with zero DB/dir/mode writes (359.879125ms)
✔ routine diagnostics and routine skills are suppressed without stalling cursor while attention events deliver (0.270084ms)
✔ omp extension does not export duplicate project-stop classifier (0.03075ms)
✔ normal completed and waiting_reply turns deliver durable terminal verbatim without false global stop (0.180958ms)
✔ real unknown event and task_snapshot fallback still flow back with unrelated running and queued tasks (0.162542ms)
✔ cancelled with pending intervention delivers terminal verbatim and keeps polling without work_stop (0.089459ms)
✔ registered OMP tool Zod schema advertises all 11 AGY alias bases and agy_swarm s/t parity (0.249167ms)
✔ settle_lost_runner pre-bind validation, schema, and two-step real omp_bridge roundtrip (478.465542ms)
✔ cross-language event delivery contract fixture drives real createAdapter poll loop (2.126958ms)
✔ needs_coordinator_action stages survive stage coalescing and text deduplication (0.288542ms)
ℹ tests 57
ℹ suites 0
ℹ pass 57
ℹ fail 0
ℹ cancelled 0
ℹ skipped 0
ℹ todo 0
ℹ duration_ms 6410.07975

```

### 专项 smoke（退出码 0）

在临时仓库用真实资源锁触发创建失败；第二次在移除前写入未跟踪文件，使 Git 拒绝非强制移除。

```text
PASS read-only and non-boolean isolation fail closed
PASS real writer conflict rolls back worktree and inserts no row
PASS rollback refusal reports residual path and preserves dirty worktree
PASS Python OMP bridge accepts start isolate and returns worktree metadata
PASS Hermes package imports without plugin directory on sys.path
```

## 限制

- 只支持本地写任务；以 `HEAD` 为基线，不带入原工作树未提交的变更。
- 启动成功后不自动 converge、不自动清理。创建失败时的回滚只移除 worktree，不删除 `call/<id>` 分支。
- Git 准备、任务插入、元数据更新不是跨系统原子操作；本次回滚只覆盖 worktree 已准备成功后 `Store.create` 抛错的情况，不覆盖进程中止或后续启动失败。
