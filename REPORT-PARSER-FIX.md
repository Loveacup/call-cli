# REPORT-PARSER-FIX: OAR Tool Kind Preservation & OMP Unkeyed Tool Failure Attribution

隔离工作树 `/Users/alexcai/code/call-cli-wt-aae40d65` 上的回归验证与只读生产库复核报告（未修改任何插件安装目录、未提交、未推送、未部署；生产库 `/Users/alexcai/.hermes/plugin-data/call-cli/tasks.sqlite3` 全程使用 `?mode=ro` 与 `PRAGMA query_only=ON` 只读访问）。

## 1. Minimal Change Summary

| 文件 | 行数 | Diff | 变更摘要 |
| --- | ---: | ---: | --- |
| [`oar-bridge.mjs`](oar-bridge.mjs) | 486 | `+8/-1` | `attachSessionObservers`（lines 294–301）在转发 `tool_call_started` / `tool_call_ended` 时从 `record.body?.native?.update ?? record.body?.native` 读取原生 ACP `kind`（兼容 OAR 0.143+ 与 0.121），当 `typeof nativeUpdate?.kind === "string"` 且 `outEvent.toolKind === undefined` 时透传 `toolKind`。 |
| [`oar_backend.py`](oar_backend.py) | 590 | `+41/-5` | 两个 `try/except ImportError` 块（lines 20, 25）从 `events` 导入 `TOOL_KINDS`, `safe_tool_kind`, `safe_tool_name`（不重复声明 `TOOL_KINDS`）；新增 `_OAR_TOOL_KIND_BY_NAME` 与 `_infer_oar_tool_kind(ev: dict, title: str = '') -> str`（lines 52–78）；保持 3 参数 `_feed_decoder(decoder, ev, tool_names)` 签名（lines 81–118），`tool_call_started` 传入 `_infer_oar_tool_kind(ev, title)`，`tool_call_ended` 仅传入 `_infer_oar_tool_kind(ev)`（不复用缓存 `title` 推断，以免丢失 `server` 字段的 MCP 工具误判，同时由 `EventDecoder.tool_details` 保留 `started` 阶段确定的 `kind`）。 |
| [`pulse.py`](pulse.py) | 311 | `+93/-3` | 仅在 `summarize_events`（lines 73–246）内新增未带 `tool_id` 的并发批次跟踪（`open_unkeyed`, `batch_completed`, `batch_fail_events`, `batch_start_ts`, `window_unattributed_failures`, `unattributed_ts_points`）及 `flush_unkeyed_batch()`；处理无 `label` 的裸状态更新（`in_progress`, `completed`, `failed`）；将 `("failed", "unsettled")` 排除出 `window_edit_tools`；在保留原 5 个返回键不变的基础上新增 `window_unsettled_tools`、`window_unattributed_failures`、`window_unattributed_failure_span_s`。 |
| [`test_pulse.py`](test_pulse.py) | 690 | `+213/-0` | 导入 `oar_backend`（line 14）并新增 `ParserFixRegressionTests`（lines 477–686），覆盖 OAR `write_file`/`edit_file`/failed/自然语言标题/`toolKind`/MCP `server`、OMP 失败编辑、正常完成编辑、非编辑工具保留以及并发未带 ID 工具批次与 `unsettled` 显式追踪。 |

---

## 2. RED / GREEN 原始验证输出

### 2.1 RED（仅加入 `ParserFixRegressionTests`，修复代码未合入前）

命令：`python3 -m unittest -v test_pulse`（退出码 `1`；原有 11 个测试与 Case 4 均通过，Case 1 / 2 / 3 / 5 共 12 个断言/子用例按预期 RED 失败）：

```text
test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) ... 
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='write_file_ok') ... FAIL
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='edit_file_ok') ... FAIL
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='write_file_failed') ... FAIL
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='natural_language_title_without_toolKind') ... FAIL
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='natural_language_title_with_toolKind_preserved') ... FAIL
  test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='mcp_server_tool_without_toolKind') ... FAIL
test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) ... 
  test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) (case='edit_edit_pending_failed') ... FAIL
  test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) (case='edit_pending_in_progress_failed') ... FAIL
test_case3_normal_completed_edits (test_pulse.ParserFixRegressionTests.test_case3_normal_completed_edits) ... 
  test_case3_normal_completed_edits (test_pulse.ParserFixRegressionTests.test_case3_normal_completed_edits) (case='one_completed_and_one_failed_edit') ... FAIL
test_case4_non_edit_tools_unaffected (test_pulse.ParserFixRegressionTests.test_case4_non_edit_tools_unaffected) ... ok
test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) ... 
  test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='mixed_open_with_failure') ... FAIL
  test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='mixed_open_all_completed') ... FAIL
  test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='homogeneous_edits_one_failed_one_completed') ... FAIL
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

======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='write_file_ok')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 498, in test_case1_oar_write_edit_and_unknown
    self.assertEqual(p["kind"], "edit")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 'other' != 'edit'
- other
+ edit


======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='edit_file_ok')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 508, in test_case1_oar_write_edit_and_unknown
    self.assertEqual(p["kind"], "edit")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 'other' != 'edit'
- other
+ edit


======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='write_file_failed')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 518, in test_case1_oar_write_edit_and_unknown
    self.assertEqual(p["kind"], "edit")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 'other' != 'edit'
- other
+ edit


======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='natural_language_title_without_toolKind')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 529, in test_case1_oar_write_edit_and_unknown
    self.assertNotEqual(p["kind"], "other")
    ~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^
AssertionError: 'other' == 'other'

======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='natural_language_title_with_toolKind_preserved')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 540, in test_case1_oar_write_edit_and_unknown
    self.assertEqual(p["kind"], "edit")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 'other' != 'edit'
- other
+ edit


======================================================================
FAIL: test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) (case='mcp_server_tool_without_toolKind')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 550, in test_case1_oar_write_edit_and_unknown
    self.assertEqual(p["kind"], "")
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^
AssertionError: 'other' != ''
- other


======================================================================
FAIL: test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) (case='edit_edit_pending_failed')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 573, in test_case2_omp_failed_edit
    self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 1 != 0

======================================================================
FAIL: test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) (case='edit_pending_in_progress_failed')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 573, in test_case2_omp_failed_edit
    self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], 0)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 1 != 0

======================================================================
FAIL: test_case3_normal_completed_edits (test_pulse.ParserFixRegressionTests.test_case3_normal_completed_edits) (case='one_completed_and_one_failed_edit')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 607, in test_case3_normal_completed_edits
    self.assertEqual(pulse.summarize_events(evs)["window_edit_tools"], expected)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 2 != 1

======================================================================
FAIL: test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='mixed_open_with_failure')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 655, in test_case5_concurrent_unkeyed_tools_and_unsettled_tracking
    self.assertEqual(summary["window_edit_tools"], 0)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 2 != 0

======================================================================
FAIL: test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='mixed_open_all_completed')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 675, in test_case5_concurrent_unkeyed_tools_and_unsettled_tracking
    self.assertEqual(summary.get("window_unsettled_tools"), 0)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: None != 0

======================================================================
FAIL: test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) (case='homogeneous_edits_one_failed_one_completed')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-aae40d65/test_pulse.py", line 685, in test_case5_concurrent_unkeyed_tools_and_unsettled_tracking
    self.assertEqual(summary["window_edit_tools"], 1)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 2 != 1

----------------------------------------------------------------------
Ran 16 tests in 1.172s

FAILED (failures=12)
```

### 2.2 GREEN（修复全部合入后）

1. `python3 -m unittest -v test_pulse`（退出码 `0`）：

```text
test_case1_oar_write_edit_and_unknown (test_pulse.ParserFixRegressionTests.test_case1_oar_write_edit_and_unknown) ... ok
test_case2_omp_failed_edit (test_pulse.ParserFixRegressionTests.test_case2_omp_failed_edit) ... ok
test_case3_normal_completed_edits (test_pulse.ParserFixRegressionTests.test_case3_normal_completed_edits) ... ok
test_case4_non_edit_tools_unaffected (test_pulse.ParserFixRegressionTests.test_case4_non_edit_tools_unaffected) ... ok
test_case5_concurrent_unkeyed_tools_and_unsettled_tracking (test_pulse.ParserFixRegressionTests.test_case5_concurrent_unkeyed_tools_and_unsettled_tracking) ... ok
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

----------------------------------------------------------------------
Ran 16 tests in 1.135s

OK
```

2. `python3 -m unittest test_pulse test_omp_bridge test_bridge test_contract_parity`（退出码 `0`）：

```text
.....................................................................................................................
----------------------------------------------------------------------
Ran 117 tests in 3.063s

OK
```

按模块测试数统计（与 `REPORT-PARSER-FIX.md` 写入后的复跑结果一致）：

| 测试模块 | 测试数 | 结果 |
| --- | ---: | --- |
| `test_pulse` | 16 | OK |
| `test_omp_bridge` | 19 | OK |
| `test_bridge` | 61 | OK |
| `test_contract_parity` | 21 | OK |
| 合计（4 模块） | 117 | OK |

3. `python3 -m unittest test_no_cycles test_oar_coexist test_ledger` 与 `node --check oar-bridge.mjs`（均退出码 `0`）：

- `test_no_cycles`：3 tests OK；`test_oar_coexist`：10 tests（4 pass，6 个真实 `@botiverse/oar` 集成用例因可选 `CALL_CLI_OAR_TEST_DIST` 未暂存而 `skipped`）；`test_ledger`：14 tests OK。合计 27 tests，`OK (skipped=6)`（注：下方原始输出包含 `test_oar_missing_dist_fails_closed_without_fallback` 产生的两条 `event-generated` JSON 诊断行，属正常预期输出）。

```text
.....{"task_id": "7148216ec34e4d09", "event": "unknown", "text": "AGY task 7148216ec34e4d09 turn 1 needs initiator attention: OAR runtime directory unavailable (CALL_CLI_OAR_DIST missing or incomplete); outcome unknown, no fallback to ACPX or agy_native.", "event_id": "1:settled", "seq": 2, "recovery": {"task_id": "7148216ec34e4d09", "device": "local", "session": "call-7148216ec34e4d09", "acpx_record_id": null, "turn": 1, "control_epoch": 1, "controller": {"profile": "standalone", "session_id": "a4003666a20abdc3c01960c5da2dc6edd842784904f980bf20d101f564ff4ebc", "session_key": "AlexdeMac-mini-7994.local:alexcai", "platform": "omp", "chat_id": "", "thread_id": ""}, "seq": 2, "questions": [], "commands": {}, "reservation": {"write": true, "cwd": "/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpip51okqa", "state": "unknown"}, "responsibility": {"coverage": "uncovered", "host": "standalone", "pre_exit_hook": false, "notification_return": "unverified", "exit_interception": "uncovered", "successor_takeover": "uncovered", "handoff_verified": false, "note": "No verified exit interception or successor handoff; current controller must retain this card"}, "capabilities": {"exact_record_reconcile": false, "release_only": true, "settle_lost_runner": false}, "next_action": "retain OAR HOLD; close (receipt-only) validates an existing OAR single-owner cleanup receipt only (never ACPX); no second owner or cross-backend replay; missing receipt requires explicit release_only(task_id, expected_turn, abandon=true); current authorized callers can use release_only(task_id, expected_turn) for strict close and readback where supported; if unavailable or still HOLD, explicitly accept risk with release_only(task_id, expected_turn, abandon=true); native/detached work may still be active; no stop or success claim"}, "turn": 1, "question_ids": [], "answer_tail": "", "ts": 1796511447.452489, "clean_end_turn": false, "attention_required": true, "notification_scope": "originating-session", "next_action": "AGY outcome unknown. Do not replay automatically. retain OAR HOLD; close (receipt-only) validates an existing OAR single-owner cleanup receipt only (never ACPX); no second owner or cross-backend replay; missing receipt requires explicit release_only(task_id, expected_turn, abandon=true); current authorized callers can use release_only(task_id, expected_turn) for strict close and readback where supported; if unavailable or still HOLD, explicitly accept risk with release_only(task_id, expected_turn, abandon=true); native/detached work may still be active; no stop or success claim", "delivery": "event-generated; host receipt and consumption unverified"}
{"task_id": "7148216ec34e4d09", "event": "unknown", "text": "AGY task 7148216ec34e4d09 turn 2 needs initiator attention: OAR runtime directory unavailable (CALL_CLI_OAR_DIST missing or incomplete); outcome unknown, no fallback to ACPX or agy_native.", "event_id": "2:settled", "seq": 4, "recovery": {"task_id": "7148216ec34e4d09", "device": "local", "session": "call-7148216ec34e4d09", "acpx_record_id": null, "turn": 2, "control_epoch": 1, "controller": {"profile": "standalone", "session_id": "a4003666a20abdc3c01960c5da2dc6edd842784904f980bf20d101f564ff4ebc", "session_key": "AlexdeMac-mini-7994.local:alexcai", "platform": "omp", "chat_id": "", "thread_id": ""}, "seq": 4, "questions": [], "commands": {}, "reservation": {"write": true, "cwd": "/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpip51okqa", "state": "unknown"}, "responsibility": {"coverage": "uncovered", "host": "standalone", "pre_exit_hook": false, "notification_return": "unverified", "exit_interception": "uncovered", "successor_takeover": "uncovered", "handoff_verified": false, "note": "No verified exit interception or successor handoff; current controller must retain this card"}, "capabilities": {"exact_record_reconcile": false, "release_only": true, "settle_lost_runner": false}, "next_action": "retain OAR HOLD; close (receipt-only) validates an existing OAR single-owner cleanup receipt only (never ACPX); no second owner or cross-backend replay; missing receipt requires explicit release_only(task_id, expected_turn, abandon=true); current authorized callers can use release_only(task_id, expected_turn) for strict close and readback where supported; if unavailable or still HOLD, explicitly accept risk with release_only(task_id, expected_turn, abandon=true); native/detached work may still be active; no stop or success claim"}, "turn": 2, "question_ids": [], "answer_tail": "", "ts": 1796511447.461706, "clean_end_turn": false, "attention_required": true, "notification_scope": "originating-session", "next_action": "AGY outcome unknown. Do not replay automatically. retain OAR HOLD; close (receipt-only) validates an existing OAR single-owner cleanup receipt only (never ACPX); no second owner or cross-backend replay; missing receipt requires explicit release_only(task_id, expected_turn, abandon=true); current authorized callers can use release_only(task_id, expected_turn) for strict close and readback where supported; if unavailable or still HOLD, explicitly accept risk with release_only(task_id, expected_turn, abandon=true); native/detached work may still be active; no stop or success claim", "delivery": "event-generated; host receipt and consumption unverified"}
..ssssss..............
----------------------------------------------------------------------
Ran 27 tests in 2.830s

OK (skipped=6)
```

`node --check oar-bridge.mjs`：退出码 `0`，无语法错误输出。

---

## 3. 只读生产库回放对照（`tasks.sqlite3`, `?mode=ro` + `PRAGMA query_only=ON`）

目标库：`/Users/alexcai/.hermes/plugin-data/call-cli/tasks.sqlite3`。对两个目标 OMP 任务分别调用 `pulse.summarize_events(evs, window=900, now=max_ts)`（`max_ts` 为 `evs` 中最大数值型 `ts`，缺失时为 `None`）与默认 `pulse.summarize_events(evs)`（`now=time.time()`）：

| Task ID | 事件数 / `max_ts` | 调用方式 | `window_edit_tools`（修复前 -> 修复后） | `window_unsettled_tools` | `window_unattributed_failures` | `window_unattributed_failure_span_s` |
| --- | --- | --- | --- | ---: | ---: | ---: |
| `48ab4953e25e4609` | `629` / `None`（无 `ts` 字段） | `now=max_ts` (`None`) | `7 -> 4` | `4` | `1` | `None` |
| `48ab4953e25e4609` | `629` / `None`（无 `ts` 字段） | 默认 `now=time.time()` | `7 -> 4` | `4` | `1` | `None` |
| `18bff383e18e4cdf` | `249` / `1796496565.499458` | `now=max_ts` | `10 -> 8` | `0` | `2` | `307.542` |
| `18bff383e18e4cdf` | `249` / `1796496565.499458` | 默认 `now=time.time()` | `0 -> 0` | `0` | `0` | `None` |

窗口与 `ts` 语义说明：
- `48ab4953e25e4609` 为早于时间戳落盘改造的历史任务，事件字典均无 `ts` 字段（`max_ts=None`）。按 `pulse.summarize_events` 兼容规则，非数值/缺失 `ts` 的事件 `in_window` 恒为 `True`，因此 `now=None` 与默认 `now=time.time()` 结果完全一致。
- `18bff383e18e4cdf` 全量事件均带数值型 `ts`（最大 `1796496565.499458`）。在 `now=max_ts, window=900` 下全部 80 次工具均落入窗口内，`window_edit_tools` 从 `10` 修正为 `8`；而在任务结束后 >900s 使用默认 `now=time.time()` 时，所有窗口计数均归 `0`，仅保留全周期 `kinds` / `tools`。

### 3.1 逐字回放对比原始输出

BEFORE（修复前）：

```text
task=48ab4953e25e4609 total_events=629 max_ts=None
  summarize_events(evs, window=900, now=max_ts): {'kinds': Counter({'tool': 78, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 37, 'execute': 27, 'edit': 7, 'todo': 5, 'search': 1, 'task': 1}), 'window_tool_events': 78, 'window_edit_tools': 7, 'window_stages': 6}
  summarize_events(evs): {'kinds': Counter({'tool': 78, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 37, 'execute': 27, 'edit': 7, 'todo': 5, 'search': 1, 'task': 1}), 'window_tool_events': 78, 'window_edit_tools': 7, 'window_stages': 6}
task=18bff383e18e4cdf total_events=249 max_ts=1796496565.499458
  summarize_events(evs, window=900, now=max_ts): {'kinds': Counter({'tool': 80, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 43, 'edit': 10, 'search': 9, 'execute': 9, 'todo': 6, 'wait': 3}), 'window_tool_events': 80, 'window_edit_tools': 10, 'window_stages': 6}
  summarize_events(evs): {'kinds': Counter({'tool': 80, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 43, 'edit': 10, 'search': 9, 'execute': 9, 'todo': 6, 'wait': 3}), 'window_tool_events': 0, 'window_edit_tools': 0, 'window_stages': 0}
```

AFTER（修复后）：

```text
task=48ab4953e25e4609 total_events=629 max_ts=None
  summarize_events(evs, window=900, now=max_ts): {'kinds': Counter({'tool': 78, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 37, 'execute': 27, 'edit': 7, 'todo': 5, 'search': 1, 'task': 1}), 'window_tool_events': 78, 'window_edit_tools': 4, 'window_stages': 6, 'window_unsettled_tools': 4, 'window_unattributed_failures': 1, 'window_unattributed_failure_span_s': None}
  summarize_events(evs): {'kinds': Counter({'tool': 78, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 37, 'execute': 27, 'edit': 7, 'todo': 5, 'search': 1, 'task': 1}), 'window_tool_events': 78, 'window_edit_tools': 4, 'window_stages': 6, 'window_unsettled_tools': 4, 'window_unattributed_failures': 1, 'window_unattributed_failure_span_s': None}
task=18bff383e18e4cdf total_events=249 max_ts=1796496565.499458
  summarize_events(evs, window=900, now=max_ts): {'kinds': Counter({'tool': 80, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 43, 'edit': 10, 'search': 9, 'execute': 9, 'todo': 6, 'wait': 3}), 'window_tool_events': 80, 'window_edit_tools': 8, 'window_stages': 6, 'window_unsettled_tools': 0, 'window_unattributed_failures': 2, 'window_unattributed_failure_span_s': 307.542}
  summarize_events(evs): {'kinds': Counter({'tool': 80, 'stage': 6, 'answer': 5, 'diagnostic': 4, 'started': 1, 'version': 1, 'completed': 1}), 'tools': Counter({'read': 43, 'edit': 10, 'search': 9, 'execute': 9, 'todo': 6, 'wait': 3}), 'window_tool_events': 0, 'window_edit_tools': 0, 'window_stages': 0, 'window_unsettled_tools': 0, 'window_unattributed_failures': 0, 'window_unattributed_failure_span_s': None}
```

### 3.2 全量生产库 OMP 扫描（`?mode=ro`，`window=900`, `now=max_ts`）

- 生产库共 `1647` 个任务，其中 `372` 个为 OMP 任务（另 `1256` 个为 `agent == 'agy'` 任务，`0` 个 `backend == 'oar'` 任务）。
- `window_edit_tools` 发生变化的 OMP 任务共 **`10` 个**：
  `7da3ebc0320f437f` (`21 -> 20`), `b0d873f0e45d4570` (`26 -> 24`), `96c0f8dd727a4ffa` (`3 -> 0`), `3e097e378feb4223` (`13 -> 11`), `b6522d854ccf466b` (`4 -> 1`), `48ab4953e25e4609` (`7 -> 4`), `32d71a91d86b4f8f` (`3 -> 2`), `7dd007308e844364` (`4 -> 3`), `75d5e633e3e74e53` (`7 -> 6`), `18bff383e18e4cdf` (`10 -> 8`)。
- `window_unsettled_tools > 0` 的 OMP 任务共 **`29` 个**；`window_unattributed_failures > 0` 的 OMP 任务共 **`37` 个**；存在“裸结束数 > 开始数”（`ends > starts`）的 OMP 任务共 **`23` 个**。

---

## 4. 不成立的地方 / 实证修正

1. **为什么字面意义上的“按最近一条未结算的同名工具合并”不能直接成立：**
   - OMP 发射的裸终态文本（`'failed'`、`'completed'`、`'in_progress'`）**既不带 `tool_id`，也不带工具名或 `kind`**（`events.parse_tool_event` 返回 `tool_id=''`, `name=''`, `kind=''`, `label=''`），终端事件本身并不存在可供匹配的“同名”键。
   - 真实 OMP 事件流存在**并发的未带 ID 混合批次**。实证 `48ab4953e25e4609` 索引 `[97..106]`：`execute pending` -> `read pending` -> `read pending` -> `execute pending` 连续开出 4 个工具，随后出现 `in_progress`, `in_progress`, `failed`, `completed`, `completed`, `completed`。若按“最近一条未结算工具”强行合并 `'failed'`，会把失败错误地归因到最后一条 `execute`/`read` 上。
   - 真实 OMP 任务还存在**裸终态多于工具开始数（`ends > starts`）**的孤立终态事件（全库 `372` 个 OMP 任务中有 `23` 个；例如 `48ab4953e25e4609` 为 `78` start 对 `89` bare end，`18bff383e18e4cdf` 为 `80` start 对 `84` bare end，其中 `[109]` `'failed'` 与 `[197]` `'failed'` 出现时 `open_unkeyed` 为空）。
   - **实证修正**：`pulse.summarize_events` 仅在无歧义时结算（单条在途、全 batch `completed`、全 batch `failed`、或 batch 内所有在途记录具有完全一致的 `(_effective_kind(kind, name), in_window)` 签名）；一旦出现异构并发批次含部分失败，**拒绝盲目合并**，将整批标为 `status='unsettled'`，并显式输出 `window_unsettled_tools`、`window_unattributed_failures` 与 `window_unattributed_failure_span_s`。

2. **`48ab4953e25e4609` 与 `18bff383e18e4cdf` 精确事件索引核实：**
   - **`48ab4953e25e4609`（`window_edit_tools`: `7 -> 4`）：**
     - `[148->149]`：`{'token': '1:149', 'kind': 'tool', 'text': 'edit edit pending', 'turn': 1}` -> `{'token': '1:150', 'kind': 'tool', 'text': 'failed', 'turn': 1}`（第 1 条独立失败编辑）。
     - `[241->242]`：`{'token': '1:242', 'kind': 'tool', 'text': 'edit edit pending', 'turn': 1}` -> `{'token': '1:243', 'kind': 'tool', 'text': 'failed', 'turn': 1}`（第 2 条独立失败编辑；与 `[148->149]` 是两条分别发起又分别失败的编辑，并非同一条编辑的两个状态）。
     - `[455->456->457]`：`{'token': '1:456', 'kind': 'tool', 'text': 'edit pending', 'turn': 1}` -> `{'token': '1:457', 'kind': 'tool', 'text': 'in_progress', 'turn': 1}` -> `{'token': '1:458', 'kind': 'tool', 'text': 'failed', 'turn': 1}`（第 3 条独立失败编辑）。
     - 3 条失败编辑从原先误计的 `7` 中扣除，剩余 `4` 条成功编辑。
   - **`18bff383e18e4cdf`（`window_edit_tools`: `10 -> 8`）：**
     - `[95->96]`：`{'token': '1:96', 'kind': 'tool', 'text': 'edit edit pending', 'turn': 1, 'ts': 1796496049.6683588}` -> `{'token': '1:97', 'kind': 'tool', 'text': 'failed', 'turn': 1, 'ts': 1796496049.674709}`。
     - `[141->142]`：`{'token': '1:142', 'kind': 'tool', 'text': 'edit edit pending', 'turn': 1, 'ts': 1796496290.178765}` -> `{'token': '1:143', 'kind': 'tool', 'text': 'failed', 'turn': 1, 'ts': 1796496290.1990678}`。
     - 另索引 `[109]`（`ts=1796496073.0033028`）与 `[197]`（`ts=1796496380.5450711`）为 `open_unkeyed` 为空时的孤立裸 `'failed'`，产生 `window_unattributed_failures=2` 与 `window_unattributed_failure_span_s=307.542`。

3. **OAR `title` 与原生 ACP `kind` 的边界：**
   - `@botiverse/oar` 在原始记录 `record.body.native`（OAR 0.143+ 为 `record.body.native.update`，0.121 为 `record.body.native`）中保留原生 ACP `kind`，但其扁平化后的 `eventsOf` 流（`tool_call_started` / `tool_call_ended`）丢弃了 `kind`。
   - 生产库 `1256` 个 AGY 任务的 `tool` 名称样本均为规范标识符（如 `read_file`、`run_command`），但其他 ACP 运行时或工具适配器可能发送自然语言标题（如 `'Write /tmp/foo.txt'`），且 MCP `server` 工具（如 `tool='write_file', server='mcp_srv'`）不应自动当作本地文件编辑。
   - **实证修正**：先在 `oar-bridge.mjs` 透传原生 `toolKind`；`oar_backend._infer_oar_tool_kind` 按优先级“显式 `toolKind` -> 存在 `server` 直接返回 `''` -> 严格通过 `safe_tool_name` 校验后再查 `TOOL_KINDS` 与 `_OAR_TOOL_KIND_BY_NAME` -> 未命中返回 `''`”，既不再强制写 `'other'` 覆盖已有/待继承信息，也不对自然语言标题或 MCP 工具猜测 `'edit'`。

4. **为什么批次内 0 失败的未结算 `'pending'` 编辑继续计入 `window_edit_tools`：**
   - 当正在运行的任务发出了 `'edit edit pending'` 或 `'edit pending'` 且流尾尚未收到 `'completed'` / `'failed'`（即批次内失败数 `n_fail == 0`）时，记录保持 `status='pending'`（不被改写为 `'unsettled'` 或 `'failed'`），从而继续计入 `window_edit_tools`。
   - 原有测试 `PulseCrossCliAndChurnTests.test_conditional_churn_warning_cases` 中的 `omp_edit_task`（[`test_pulse.py`](test_pulse.py#L281-L303)）依赖一条未终结的 `'edit edit pending'` 来抑制运行中的 read-churn 误告警；保留该语义确保不会破坏既有巡检行为。
