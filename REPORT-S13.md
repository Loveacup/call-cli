# S13 验收报告：过程传感器跨 CLI 识别、事件时间戳与 SQLite WAL 并发修复

基线：`feat/sensor-truth`（起点 `a861dc8`）。所有生产库只读核查均通过 `?mode=ro` + `PRAGMA query_only=ON` 短查询执行并立即关闭连接，未对 `~/.hermes/plugin-data/call-cli/tasks.sqlite3` 进行任何写入。

## 1. 生产库真实工具事件与 `stage` 样本（`?mode=ro` 短查询 `LIMIT 20` 实测）

### 1.1 各 CLI 原始 `tool` 事件文本形态

- **OMP**（`df8effbd14fd457b`、`7dd007308e844364`、`32d71a91d86b4f8f`，无 `tool_id`；早期 `85da085c03c74bbb`/`934ab2d08215479a` 含 `call_<id>|fc_<id>`）：
  - `'read pending'`、`'search pending'`、`'execute pending'`、`'edit pending'`
  - `'todo think pending'`、`'wait other pending'`、`'edit edit pending'`
  - `'in_progress'`、`'completed'`（裸状态跟进 token）
  - 早期 OMP 样本：`'call_4c004990f96c41b88bc4bc82d3168cdf|fc_0ee6db87f0d05148016ad8ee4edca081919ee4dc9de999116c pending'`、`'call_4c004990f96c41b88bc4bc82d3168cdf|fc_0ee6db87f0d05148016ad8ee4edca081919ee4dc9de999116c completed'`
- **Pi**（`60c6147fa18945cd`、`cd8765ee1ffe44a5`，2 个 token，含 `|fc_` 与 `|ctc_.../N`）：
  - `'call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df pending'`
  - `'call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df in_progress'`
  - `'call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df completed'`
  - `'call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/1 in_progress'`
  - `'call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/1 completed'`
- **Kiro**（`e94f9a39f39b4541`、`2b727edca2654cf8`、`aa6c4858b70c41cb`、`f8e3443e21e14c17`）：
  - `'tooluse_HZ00VkMdY5s4rizKXl6gmJ'`、`'tooluse_HZ00VkMdY5s4rizKXl6gmJ other completed'`
  - `'tooluse_mRVGe5xppy7Xe9fkJX7zue read'`、`'tooluse_mRVGe5xppy7Xe9fkJX7zue read completed'`
  - `'tooluse_Zu6GbObcSmrd2HIb1FQXhP write edit failed'`、`'tooluse_LNz1EgCe524TjSyAQp1jeB read read failed'`
  - `'toolu_bdrk_01VMK2b75Co82B9trB3932tt edit'`、`'toolu_bdrk_01VMK2b75Co82B9trB3932tt edit completed'`
  - `'toolu_bdrk_011ZYMo9aqSJV4Q5PoZG51TY execute'`、`'toolu_bdrk_011ZYMo9aqSJV4Q5PoZG51TY execute completed'`
- **Codex**（`2ab5788798ef4d49`、`b36b90843a434819`、`2095dee8ac6e4537`，1–3 个 token）：
  - `'call_YJBYBH0WmCG8MyFOht4caf4k execute in_progress'`、`'call_YJBYBH0WmCG8MyFOht4caf4k execute'`、`'call_YJBYBH0WmCG8MyFOht4caf4k execute completed'`
  - `'call_DGWAgrpceNGOThkFnqoJjxeT in_progress'`、`'call_DGWAgrpceNGOThkFnqoJjxeT completed'`
- **AGY**（`127c3b51de8b43ae`、`d315f5eb43f54bce`、`cb4b9c5fedc447c8`，4 个 token）：
  - `'call_9755687680932106439 read_file read in_progress'`、`'call_9755687680932106439 read_file read completed'`
  - `'call_13933290722940178197 write_file edit in_progress'`、`'call_13933290722940178197 write_file edit completed'`

### 1.2 `cb4b9c5fedc447c8` 的 `stage` 与 `quiet_notice` 分布

生产库任务 `cb4b9c5fedc447c8` 共记录 5 条 `stage` 事件（其余为 `started:1, version:1, model:1, tool:128, answer:29, completed:1`），其中 3 条为 `quiet_notice=True` 审阅提醒，2 条为真实阶段推进：
- `1:92` `quiet_notice=True`: `'Coordinator review requested: native work pending; no cancellation or prompt sent.'`
- `1:113` `quiet_notice=None`: `'Swarm launched: author drafting PLAN-NEXT.md, verifier standing by for independent file:line and data audit'`
- `1:115` `quiet_notice=True`: `'Coordinator review requested: native work pending; no cancellation or prompt sent.'`
- `1:116` `quiet_notice=True`: `'Coordinator review requested: native work pending; no cancellation or prompt sent.'`
- `1:138` `quiet_notice=None`: `'Completed and verified PLAN-NEXT.md'`

## 2. 改动说明与原因

- **`events.py`**：
  - 在不改动任何既有常量（`QUIET_REVIEW_SECONDS`、`TOOL_STATUSES`、`TOOL_KINDS`、`SUBSTANTIVE_EVENT_KINDS` 等）语义、且不引入 `'state'` 字典键（满足 `test_task_states.py` AST 扫描）的前提下，新增 `EDIT_TOOL_KINDS = frozenset({'edit', 'delete', 'move'})`、`_TOOL_ID_PREFIXES = ('call_', 'tooluse_', 'toolu_', 'fc_', 'ctc_')` 以及 `parse_tool_event(text)`。
  - `parse_tool_event(text)` 复用 `TOOL_STATUSES`、`TOOL_KINDS`、`safe_tool_name`、`safe_tool_id`：先从右剥离可选尾缀 `status`（`TOOL_STATUSES`），再剥离可选尾缀 `kind`（`TOOL_KINDS`），随后按剩余 `0`/`1`/`2+` 前缀 token 分类出 `tool_id` 与 `name`，并按 `label = name or kind or ('call' if tool_id else '')` 生成稳定工具标签。OMP 裸状态跟进（如 `'completed'`/`'in_progress'`）返回 `tool_id=''` 且 `label=''`，便于上层识别并跳过。
- **`pulse.py`**：
  - 使用 `Path(a.db).resolve().as_uri() + "?mode=ro"` 打开只读连接，设置 `PRAGMA busy_timeout=15000` 与 `PRAGMA query_only=ON`；查询每个任务的全部事件（`SELECT data FROM events WHERE task=? ORDER BY rowid`，移除原先漏掉 OMP/Pi/Kiro 的 `AND data LIKE '%completed%'` 过滤）；通过 `with closing(...)` 在启动 `ThreadPoolExecutor` 执行 `files_written` 目录扫描前立即关闭 SQLite 连接。
  - 新增 `summarize_events(events, *, window=900, now=None)` 与 `should_warn_churn(task, summary, files_written_count, *, tool_threshold=20)`：
    - 无数值型 `ts`（排除 `bool`）的旧事件视作在时间窗口内，确保历史任务可见性不回归；
    - 忽略 `quiet_notice=True` 的 `stage` 审阅通知，避免把周期性静默提醒误算作进展或 `stage` 数量；
    - 按 `tool_id` 合并同一工具调用的多条生命周期事件（合并 `name`/`kind`/`status` 并传播窗口内活性），同时跳过无 `tool_id` 且无 `label` 的 OMP 裸状态跟进，消除 `in_progress + completed` 与裸 token 双重计数；
    - 统计窗口内有效编辑工具调用 `window_edit_tools`（合并后的 `effective_kind in EDIT_TOOL_KINDS` 且 `status != 'failed'`），并保留 `files_written` mtime 扫描作为磁盘写入补充；
    - 仅当 `state == 'running'`、`write is not False`、`files_written_count == 0`、`window_edit_tools == 0`、`window_stages == 0` 且 `window_tool_events > 20` 时输出 `steer or cancel` 告警；
    - 若 `stage > 0` 且未进入 `events[...]` 的前 3 项，追加显示 `stage:N`。
- **`bridge.py`**：
  - 新增 `import time` 与 `BUSY_TIMEOUT_MS = 15000`。
  - `Store.__init__` 在建目录前检查 `is_new = (not self.path.exists()) or self.path.stat().st_size == 0`；仅在全新或 0 字节库首次连接时执行一次 `PRAGMA journal_mode=WAL`，已存在的库保持原有 `journal_mode` 不变，后续 `connect()` 与重开 `Store` 均不再执行 `PRAGMA journal_mode`。
  - `Store.ro_connect()` 与 `Store.connect()` 均传入 `timeout=BUSY_TIMEOUT_MS / 1000` 并在设置 `row_factory` 后执行 `PRAGMA busy_timeout=15000`（`ro_connect()` 同时设置 `PRAGMA query_only=ON`，并保留 `collab._Store` 对 `_polling` 请求覆盖 `PRAGMA busy_timeout=0` 的语义）。
  - `Store.event()` 通过 `event.setdefault('ts', time.time())` 持久化事件墙钟时间；`Store._finish_turn()` 在终态事件字典中加入 `ts=time.time()`。
- **`test_omp_bridge.py` 与 `test_review_regressions.py`（为何 WAL 下需要 `PRAGMA locking_mode=EXCLUSIVE`）**：
  - 在 `DELETE` 模式下，`BEGIN EXCLUSIVE` 会在提交/持锁阶段阻塞所有新读事务；而在 `WAL` 模式下，只读连接（`?mode=ro`）从 WAL 快照读取，不会因为另一连接持有普通 `BEGIN EXCLUSIVE` 写事务而被阻塞。
  - 原先的两条并发等待回归测试（`test_omp_bridge.py` 的 `test_one_shot_wait_locked_initialization_is_busy_and_preserves_task` 与 `test_review_regressions.py` 的 `test_main_wait_exclusive_lock_is_nonblocking_from_initialization`）正是通过制造独占锁验证 `timeout=0` 轮询快速返回 `busy=True`。因此在启用 WAL 后，这两条测试必须在 `BEGIN EXCLUSIVE` 前显式执行 `PRAGMA locking_mode=EXCLUSIVE`（并在 `test_review_regressions.py` 的 `finally` 中通过 `rollback()` + `PRAGMA locking_mode=NORMAL` + `SELECT 1` 释放排他锁），才能在 WAL 下真实构造出阻塞读者的排他库锁。
- **`test_pulse.py`**：
  - 完整保留原有两条 `PulseTest` 测试，新增 `ToolParsingTests`、`PulseCrossCliAndChurnTests` 与 `StoreTsAndWalTests`，覆盖跨 CLI 识别与合并、`quiet_notice=True` 排除、条件化 churn 告警（`write=False` / 窗口内 `stage` / OMP & AGY 编辑 / 失败编辑 / 过时 `stage` 与编辑 / mtime 文件写入）、`ts` 落库、`journal_mode=WAL` 一次性幂等初始化、`busy_timeout=15000` 及读事务并发下的 DELETE 锁死 vs WAL 成功判别性回归。

## 3. RED：实现前运行 `python3 -m unittest -v test_pulse`（退出码 1）

在修改 `events.py`、`pulse.py` 和 `bridge.py` 之前执行 `python3 -m unittest -v test_pulse` 的完整原始输出：

```text
test_conditional_churn_warning_cases (test_pulse.PulseCrossCliAndChurnTests.test_conditional_churn_warning_cases) ... FAIL
test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts (test_pulse.PulseCrossCliAndChurnTests.test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts) ... FAIL
test_summarize_events_legacy_ts_and_should_warn_churn_unit (test_pulse.PulseCrossCliAndChurnTests.test_summarize_events_legacy_ts_and_should_warn_churn_unit) ... ERROR
test_flags_tool_churn_when_nothing_is_written (test_pulse.PulseTest.test_flags_tool_churn_when_nothing_is_written) ... ok
test_reads_legacy_reservation_cwd_fallback (test_pulse.PulseTest.test_reads_legacy_reservation_cwd_fallback) ... ok
test_connect_and_ro_connect_set_busy_timeout_15000 (test_pulse.StoreTsAndWalTests.test_connect_and_ro_connect_set_busy_timeout_15000) ... FAIL
test_discriminative_reader_transaction_delete_locks_wal_succeeds (test_pulse.StoreTsAndWalTests.test_discriminative_reader_transaction_delete_locks_wal_succeeds) ... ERROR
test_event_and_finish_turn_persist_wall_clock_ts (test_pulse.StoreTsAndWalTests.test_event_and_finish_turn_persist_wall_clock_ts) ... FAIL
test_new_store_sets_wal_once_and_preserves_existing_delete_db (test_pulse.StoreTsAndWalTests.test_new_store_sets_wal_once_and_preserves_existing_delete_db) ... FAIL
test_existing_event_constants_preserved_and_edit_kinds_added (test_pulse.ToolParsingTests.test_existing_event_constants_preserved_and_edit_kinds_added) ... ERROR
test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) ... 
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='read pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='search pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='execute pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='todo think pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='wait other pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='edit edit pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='edit pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='in_progress') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='failed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_de5ddc9e73554c8ea52518954d305c65|fc_01b5712f88e80081016ad9426a72fc81918ebb1d832b3b45df pending') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/1 in_progress') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_0165279c33e9498e888bf7600f6cb5e8|ctc_057f188cab6bba71016ad9208386188191bc8141649cdac553/2 completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='tooluse_HZ00VkMdY5s4rizKXl6gmJ') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='tooluse_mRVGe5xppy7Xe9fkJX7zue read') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='tooluse_mRVGe5xppy7Xe9fkJX7zue read completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='tooluse_HZ00VkMdY5s4rizKXl6gmJ other completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='tooluse_Zu6GbObcSmrd2HIb1FQXhP write edit failed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='toolu_bdrk_011ZYMo9aqSJV4Q5PoZG51TY execute completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_YJBYBH0WmCG8MyFOht4caf4k execute in_progress') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_YJBYBH0WmCG8MyFOht4caf4k execute') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_YJBYBH0WmCG8MyFOht4caf4k execute completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_DGWAgrpceNGOThkFnqoJjxeT completed') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_DGWAgrpceNGOThkFnqoJjxeT') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_13933290722940178197 write_file edit in_progress') ... ERROR
  test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='call_9755687680932106439 read_file read completed') ... ERROR
test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) ... ERROR

======================================================================
ERROR: test_summarize_events_legacy_ts_and_should_warn_churn_unit (test_pulse.PulseCrossCliAndChurnTests.test_summarize_events_legacy_ts_and_should_warn_churn_unit)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 319, in test_summarize_events_legacy_ts_and_should_warn_churn_unit
    summary = pulse.summarize_events(legacy_reads, window=900, now=now)
              ^^^^^^^^^^^^^^^^^^^^^^
AttributeError: module 'pulse' has no attribute 'summarize_events'

======================================================================
ERROR: test_discriminative_reader_transaction_delete_locks_wal_succeeds (test_pulse.StoreTsAndWalTests.test_discriminative_reader_transaction_delete_locks_wal_succeeds)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 463, in test_discriminative_reader_transaction_delete_locks_wal_succeeds
    seq = wal_store.event(t_wal["id"], "1:1", "tool", "read pending", turn=1)
  File "/Volumes/22335/projects/callcli-sensor/bridge.py", line 419, in event
    with self.connect() as db:
         ~~~~~~~~~~~~^^
  File "/opt/homebrew/Cellar/python@3.15/3.15.2/Frameworks/Python.framework/Versions/3.15/lib/python3.15/contextlib.py", line 210, in __exit__
    next(self.gen)
    ~~~~^^^^^^^^^^
  File "/Volumes/22335/projects/callcli-sensor/bridge.py", line 245, in connect
    with db:
         ^^
sqlite3.OperationalError: database is locked

======================================================================
ERROR: test_existing_event_constants_preserved_and_edit_kinds_added (test_pulse.ToolParsingTests.test_existing_event_constants_preserved_and_edit_kinds_added)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 95, in test_existing_event_constants_preserved_and_edit_kinds_added
    self.assertEqual(events.EDIT_TOOL_KINDS, frozenset({"edit", "delete", "move"}))
                     ^^^^^^^^^^^^^^^^^^^^^^
AttributeError: module 'events' has no attribute 'EDIT_TOOL_KINDS'

======================================================================
ERROR: test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) (raw='read pending')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 161, in test_parse_tool_event_across_all_clis
    self.assertEqual(events.parse_tool_event(raw), expected)
                     ^^^^^^^^^^^^^^^^^^^^^^^
AttributeError: module 'events' has no attribute 'parse_tool_event'

[... 同样的 AttributeError: module 'events' has no attribute 'parse_tool_event' 其余 26 个子测试省略重复堆栈，共 31 errors ...]

======================================================================
FAIL: test_conditional_churn_warning_cases (test_pulse.PulseCrossCliAndChurnTests.test_conditional_churn_warning_cases)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 312, in test_conditional_churn_warning_cases
    self.assertEqual(len(warn_lines), 1, f"Expected exactly 1 warning, got:\n{out}")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 5 != 1 : Expected exactly 1 warning, got:
written_task running          2m events[tool:25] tools[read_file:25] files_written_15m=1
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/written
agy_edit_task running          2m events[tool:26] tools[read_file:25,edit_file:1] files_written_15m=0
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/empty  <-- tool churn, nothing written: steer or cancel
omp_edit_task running          2m events[tool:26] tools[-] files_written_15m=0
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/empty  <-- tool churn, nothing written: steer or cancel
stage_task running          2m events[tool:25,stage:1] tools[read_file:25] files_written_15m=0
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/empty  <-- tool churn, nothing written: steer or cancel
churn_task running          2m events[tool:27,stage:2] tools[read_file:25,write_file:1] files_written_15m=0
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/empty  <-- tool churn, nothing written: steer or cancel
ro_task running          2m events[tool:25] tools[read_file:25] files_written_15m=0
    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpfzypfy6p/empty  <-- tool churn, nothing written: steer or cancel


======================================================================
FAIL: test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts (test_pulse.PulseCrossCliAndChurnTests.test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 242, in test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts
    self.assertNotIn("tools[-]", out)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^
AssertionError: 'tools[-]' unexpectedly found in 't_agy running          2m events[tool:10,stage:5,answer:4] tools[read_file:5] files_written_15m=0\n    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmppzlgmjc1/work\nt_codex running          2m events[tool:5] tools[execute:1] files_written_15m=0\n    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmppzlgmjc1/work\nt_kiro running          2m events[tool:6] tools[-] files_written_15m=0\n    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmppzlgmjc1/work\nt_pi running          2m events[tool:5] tools[-] files_written_15m=0\n    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmppzlgmjc1/work\nt_omp running          2m events[tool:6] tools[-] files_written_15m=0\n    cwd=/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmppzlgmjc1/work\n'

======================================================================
FAIL: test_connect_and_ro_connect_set_busy_timeout_15000 (test_pulse.StoreTsAndWalTests.test_connect_and_ro_connect_set_busy_timeout_15000)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 419, in test_connect_and_ro_connect_set_busy_timeout_15000
    self.assertEqual(getattr(bridge, "BUSY_TIMEOUT_MS", None), 15000)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: None != 15000

======================================================================
FAIL: test_event_and_finish_turn_persist_wall_clock_ts (test_pulse.StoreTsAndWalTests.test_event_and_finish_turn_persist_wall_clock_ts)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 366, in test_event_and_finish_turn_persist_wall_clock_ts
    self.assertIs(type(ev_ts), float)
    ~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^
AssertionError: <class 'NoneType'> is not <class 'float'>

======================================================================
FAIL: test_new_store_sets_wal_once_and_preserves_existing_delete_db (test_pulse.StoreTsAndWalTests.test_new_store_sets_wal_once_and_preserves_existing_delete_db)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Volumes/22335/projects/callcli-sensor/test_pulse.py", line 396, in test_new_store_sets_wal_once_and_preserves_existing_delete_db
    self.assertEqual(len(init_jm), 1, f"Expected 1 PRAGMA journal_mode on new Store, got {init_jm}")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 0 != 1 : Expected 1 PRAGMA journal_mode on new Store, got []

----------------------------------------------------------------------
Ran 11 tests in 67.562s

FAILED (failures=5, errors=31)
```

## 4. GREEN：`python3 -m unittest -v test_pulse test_worktree_collab`（退出码 0）

```text
test_conditional_churn_warning_cases (test_pulse.PulseCrossCliAndChurnTests.test_conditional_churn_warning_cases) ... ok
test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts (test_pulse.PulseCrossCliAndChurnTests.test_pulse_cli_cross_cli_tools_coalescing_and_stage_counts) ... ok
test_summarize_events_legacy_ts_and_should_warn_churn_unit (test_pulse.PulseCrossCliAndChurnTests.test_summarize_events_legacy_ts_and_should_warn_churn_unit) ... ok
test_flags_tool_churn_when_nothing_is_written (test_pulse.PulseTest.test_flags_tool_churn_when_nothing_is_written) ... ok
test_reads_legacy_reservation_cwd_fallback (test_pulse.PulseTest.test_reads_legacy_reservation_cwd_fallback) ... ok
test_connect_and_ro_connect_set_busy_timeout_15000 (test_pulse.StoreTsAndWalTests.test_connect_and_ro_connect_set_busy_timeout_15000) ... ok
test_discriminative_reader_transaction_delete_locks_wal_succeeds (test_pulse.StoreTsAndWalTests.test_discriminative_reader_transaction_delete_locks_wal_succeeds) ... ok
test_event_and_finish_turn_persist_wall_clock_ts (test_pulse.StoreTsAndWalTests.test_event_and_finish_turn_persist_wall_clock_ts) ... ok
test_new_store_sets_wal_once_and_preserves_existing_delete_db (test_pulse.StoreTsAndWalTests.test_new_store_sets_wal_once_and_preserves_existing_delete_db) ... ok
test_existing_event_constants_preserved_and_edit_kinds_added (test_pulse.ToolParsingTests.test_existing_event_constants_preserved_and_edit_kinds_added) ... ok
test_parse_tool_event_across_all_clis (test_pulse.ToolParsingTests.test_parse_tool_event_across_all_clis) ... ok
test_cli_e2e_git_worktree_and_collab_lifecycle (test_worktree_collab.GitWorktreeHelperTests.test_cli_e2e_git_worktree_and_collab_lifecycle) ... ok
test_cli_smoke_prepare_inspect_check_cleanup_and_errors (test_worktree_collab.GitWorktreeHelperTests.test_cli_smoke_prepare_inspect_check_cleanup_and_errors) ... ok
test_converge_into_non_main_integration_worktree_deletes_branch_without_force (test_worktree_collab.GitWorktreeHelperTests.test_converge_into_non_main_integration_worktree_deletes_branch_without_force) ... ok
test_converge_protects_overlapping_and_staged_target_user_changes (test_worktree_collab.GitWorktreeHelperTests.test_converge_protects_overlapping_and_staged_target_user_changes) ... ok
test_converge_retains_with_reason_on_verify_failure_unverified_or_active_writer (test_worktree_collab.GitWorktreeHelperTests.test_converge_retains_with_reason_on_verify_failure_unverified_or_active_writer) ... ok
test_converge_true_merge_conflict_preserves_scene_without_abort (test_worktree_collab.GitWorktreeHelperTests.test_converge_true_merge_conflict_preserves_scene_without_abort) ... ok
test_harvest_worktree_deliverables_commits_dirty_and_untracked_filters_noise_and_checks_scope (test_worktree_collab.GitWorktreeHelperTests.test_harvest_worktree_deliverables_commits_dirty_and_untracked_filters_noise_and_checks_scope) ... ok
test_inspect_worktree_state_distinguishes_all_four_states_and_target_ref (test_worktree_collab.GitWorktreeHelperTests.test_inspect_worktree_state_distinguishes_all_four_states_and_target_ref) ... ok
test_parallel_worktrees_serial_converge_verify_cleanup_preserving_unrelated_user_dirty (test_worktree_collab.GitWorktreeHelperTests.test_parallel_worktrees_serial_converge_verify_cleanup_preserving_unrelated_user_dirty) ... ok
test_plain_dir_workflow_and_scoped_init_task_repo (test_worktree_collab.GitWorktreeHelperTests.test_plain_dir_workflow_and_scoped_init_task_repo) ... ok
test_prepare_rejects_in_repo_equal_and_parent_paths_fail_closed (test_worktree_collab.GitWorktreeHelperTests.test_prepare_rejects_in_repo_equal_and_parent_paths_fail_closed) ... ok
test_prepare_rejects_invalid_target_subdir_without_fallback (test_worktree_collab.GitWorktreeHelperTests.test_prepare_rejects_invalid_target_subdir_without_fallback) ... ok
test_prepare_reuse_semantics_and_invalid_inputs (test_worktree_collab.GitWorktreeHelperTests.test_prepare_reuse_semantics_and_invalid_inputs) ... ok
test_prepare_sibling_worktree_subdir_and_fixed_base_commit (test_worktree_collab.GitWorktreeHelperTests.test_prepare_sibling_worktree_subdir_and_fixed_base_commit) ... ok
test_single_repo_preserves_user_changes_and_forbids_harvest_on_main (test_worktree_collab.GitWorktreeHelperTests.test_single_repo_preserves_user_changes_and_forbids_harvest_on_main) ... ok
test_verify_cleanup_safe_gates_and_non_force_execution (test_worktree_collab.GitWorktreeHelperTests.test_verify_cleanup_safe_gates_and_non_force_execution) ... ok
test_collaboration_start_preserves_subdir_path_and_writer_locks (test_worktree_collab.StoreWorktreeIntegrationTests.test_collaboration_start_preserves_subdir_path_and_writer_locks) ... ok
test_dirty_files_in_main_repo_not_inherited_by_sibling_worktrees (test_worktree_collab.StoreWorktreeIntegrationTests.test_dirty_files_in_main_repo_not_inherited_by_sibling_worktrees) ... ok
test_in_repo_worktree_collides_with_repo_root_in_both_directions (test_worktree_collab.StoreWorktreeIntegrationTests.test_in_repo_worktree_collides_with_repo_root_in_both_directions) ... ok
test_isolated_start_rejects_non_git_directory_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_non_git_directory_without_task_row) ... ok
test_isolated_start_rejects_remote_device_without_task_row (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_rejects_remote_device_without_task_row) ... ok
test_isolated_start_uses_sibling_worktree_and_preserves_subdir (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_start_uses_sibling_worktree_and_preserves_subdir) ... ok
test_isolated_writers_coexist_without_disabling_same_worktree_lock (test_worktree_collab.StoreWorktreeIntegrationTests.test_isolated_writers_coexist_without_disabling_same_worktree_lock) ... ok
test_same_worktree_and_parent_child_subdirs_block_concurrent_writers (test_worktree_collab.StoreWorktreeIntegrationTests.test_same_worktree_and_parent_child_subdirs_block_concurrent_writers) ... ok
test_serial_continuation_and_reuse_on_same_sibling_worktree (test_worktree_collab.StoreWorktreeIntegrationTests.test_serial_continuation_and_reuse_on_same_sibling_worktree) ... ok
test_sibling_outside_repo_worktrees_allow_concurrent_writers (test_worktree_collab.StoreWorktreeIntegrationTests.test_sibling_outside_repo_worktrees_allow_concurrent_writers) ... ok
test_write_false_relay_coexists_with_writer_in_either_order (test_worktree_collab.StoreWorktreeIntegrationTests.test_write_false_relay_coexists_with_writer_in_either_order) ... ok

----------------------------------------------------------------------
Ran 38 tests in 21.532s

OK
```

补充核心回归集验证（均退出码 0）：
- `python3 -m unittest test_bridge test_omp_bridge test_review_regressions test_collab test_no_cycles test_task_states test_runner test_plugin`：`Ran 230 tests in 245.369s` -> `OK`
- `python3 -m unittest test_safe_diagnostics test_reporting_timecheck`：`Ran 29 tests in 34.742s` -> `OK`

## 5. 生产库只读实测：`python3 pulse.py --recent 10`（退出码 0）

```text
127c3b51de8b43ae running         15m events[tool:44,stage:3,started:1] tools[run_command:17,read_file:12,swarm:7] files_written_15m=378
    cwd=/Users/alexcai/.hermes/cache/scratch/mbp-audio-ons-dec05
76411e9062794e39 running         15m events[tool:41,started:1,version:1,stage:1] tools[read_file:17,run_command:15,swarm:7] files_written_15m=34
    cwd=/Users/alexcai/.hermes/cache/scratch/mbp-audio-ocs-dec05
9a6e5cc81dc64a83 running         21m events[tool:34,answer:4,stage:2] tools[swarm:9,read_file:7,run_command:7] files_written_15m=1
    cwd=/Volumes/22335/projects/callcli-ocs-plan
d315f5eb43f54bce running         22m events[tool:62,started:1,version:1,stage:1] tools[run_command:28,read_file:26,swarm:5] files_written_15m=6
    cwd=/Volumes/22335/projects/callcli-sensor
df8effbd14fd457b closed          68m events[tool:22,diagnostic:3,started:1,stage:1] tools[read:13,search:4,execute:3] files_written_15m=6
    cwd=/Volumes/22335/projects/callcli-sensor
6ff91b802a8e474f completed       86m events[tool:86,answer:45,stage:8] tools[read_file:40,run_command:19,swarm:11] files_written_15m=0
    cwd=/Volumes/22335/wrr-restart-coordination/m2-hermes-local-oASRoQ
cb4b9c5fedc447c8 closed         103m events[tool:64,answer:29,stage:2] tools[read_file:32,run_command:17,swarm:7] files_written_15m=1
    cwd=/Volumes/22335/projects/callcli-ocs-plan
512ee23cc58c489d closed         112m events[answer:81,tool:81,stage:7] tools[read_file:36,run_command:24,swarm:7] files_written_15m=0
    cwd=/Volumes/22335/wrr-restart-coordination/m2-keyword-node-oi65bH
dfc299551f3d4610 closed         125m events[diagnostic:4,started:1,version:1] tools[-] files_written_15m=-1
    cwd=/Users/alexcai/.hermes/cache/scratch/isolate-smoke-wt-dfc29955
f7794c6dce324971 closed         134m events[tool:66,answer:56,stage:10] tools[read_file:40,swarm:10,read_board:4] files_written_15m=0
    cwd=/Volumes/22335/wrr-restart-coordination/m2-alignment-node-xyYSFU
```

实测结果核对：
- OMP 任务 `df8effbd14fd457b` 正确显示 `events[tool:22,diagnostic:3,started:1,stage:1] tools[read:13,search:4,execute:3]`（原先为 `tools[-]`，且将 56 条原始事件去重合并为 22 次工具调用）。
- `cb4b9c5fedc447c8` 显示 `events[tool:64,answer:29,stage:2]`（排除了 3 条 `quiet_notice=True` 审阅提醒，并将 128 条工具事件合并为 64 次调用）。
- 4 个 `running` 任务均显示非空 `stage` 且无误报 churn；`dfc299551f3d4610` 无任何工具事件且其临时目录已被清理，故 `tools[-]` 与 `files_written_15m=-1` 均符合事实。

## 6. WAL 幂等性、伴随文件与备份注意事项

- **切换幂等性**：`journal_mode=WAL` 写入 SQLite 数据库文件头持久化，不需要每次打开连接重复切换。`Store.__init__` 仅在数据库文件不存在或字节长度为 0（`is_new = (not self.path.exists()) or self.path.stat().st_size == 0`）时于首次写连接中执行一次 `PRAGMA journal_mode=WAL`；已存在的数据库保持既有 `journal_mode`（`wal` 或 `delete`）不变，后续 `connect()`、`ro_connect()` 及再次实例化 `Store(same_path)` 均执行 0 次 `PRAGMA journal_mode` 语句（已由 `set_trace_callback` 单测验证）。
- **`-wal` 与 `-shm` 文件**：在 WAL 模式下，SQLite 会在主库文件旁生成 `<db>-wal`（预写日志帧）与 `<db>-shm`（共享内存 WAL 索引）伴随文件，直到所有连接关闭并完成 checkpoint 后才会自动清理。
- **备份注意事项**：在 WAL 模式下，新提交的事务在 checkpoint 前仅存在于 `<db>-wal` 中；单纯复制主 `.sqlite3` 文件会丢失未 checkpoint 的最新数据或在并发 checkpoint 时损坏快照。**做数据库备份时必须使用 `sqlite3 tasks.sqlite3 ".backup 'tasks.sqlite3.bak'"` 在线备份，或在无活跃连接时连同 `tasks.sqlite3`、`tasks.sqlite3-wal` 与 `tasks.sqlite3-shm` 一并复制。**

## 7. 仍存在的限制

1. **旧事件无 `ts` 字段**：S13 之前落库的事件缺少 `ts`，`summarize_events` 将缺失数值型 `ts` 的历史事件视作在时间窗口内，从而保护既有任务行为不退化；待全量任务切换为带 `ts` 的新事件后，时间窗口边界才具有完全精确性。
2. **OMP 缺少 `tool_id` 的裸状态跟进**：OMP 当前在 `pending` 事件带出 `kind`/`name`，而后续 `in_progress`/`completed`/`failed` 不带 `toolCallId`（仅发裸状态 token）。因并行工具调用间无法将裸 `'failed'` 关联回具体 `'edit edit pending'`，跳过裸状态 token 后，若 OMP 的某次编辑调用随后以裸 `'failed'` 失败，仍会计作窗口内的编辑调用。
3. **Pi / Codex 无工具名与 `kind` 的文本**：Pi（`call_<id>|fc_<id> ...`、`call_<id>|ctc_<id>/N ...`）及部分 Codex（`call_<id> completed`）事件文本不含工具名与 `kind`，`parse_tool_event` 将其识别为 `label='call'`（不再出现 `tools[-]` 且计数准确），但在上游未补齐 `kind` 前无法进一步区分读/写类型。
4. **Shell 改文件与工作目录 mtime 扫描边界**：通过 `execute`（如 `run_command` / bash）修改文件不会产生 `EDIT_TOOL_KINDS` 计数，仍依赖 `files_written` mtime 扫描或显式 `stage` 事件消除误报；同时 `files_written` 会跳过 `.git`/`__pycache__`/`node_modules`，且对远端（如 `ssh`）或已删除目录返回 `files_written=-1`（不触发告警）。
5. **只读目录与 `-shm` 文件限制**：若 WAL 库处于无写权限目录且尚无 `-shm` 伴随文件，普通 `?mode=ro`（无 `immutable=1`）可能无法创建 `-shm`；当前生产库目录 `~/.hermes/plugin-data/call-cli/` 归属本机用户可写，不受此限制。
