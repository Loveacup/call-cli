# S15：Hermes 常规任务响应压缩

基线：`3d0da2a`，隔离 worktree。仅源码候选；未提交、推送、安装、重载或部署。

## 契约

- `call_cli(list|status|close)` 默认 `detail='compact'`。保留任务定位、状态、交互轮次、问题、命令状态、权限/清理证据及 `coordination_ledger`；`runtime_links`、能力目录、runner 身份和命令明细等走 `detail='full'`。其余动作维持原响应；standalone、OMP 及共享 schema 不变。
- compact 的 `native_result.result` 最多 400 个 Unicode 字符，原字段保留轮次/交互等元数据，新增 `native_result.truncated` 和同级 `native_result_len`（原始字符数，不是字节数）。没有结果的任务不制造预览。精确原字符串用 `status(detail='full')`；`events(after=...)` 保持原事件流与既有单事件上限，不承诺每条最终事件都含整个原字符串。
- `list` 默认排除 `state='closed'`，不排除 `completed`/`cancelled` 等未 close 任务。`include_closed=true` 独立于 detail 和既有 group/权限过滤；`detail='full', include_closed=true` 恢复旧历史列表响应。
- `recovery_card`（含 `settle_lost_runner` 能力）先用原任务计算，再投影；不改 `recovery.py`、`FINALIZING_OPERATIONS`、写锁、Store 授权规则、daemon 或依赖。`native_snapshot` 原有投影排除规则未变。

## 82 项生产数据离线预算

用当前 Hermes session ID/key 精确筛原始 `origin`，`ORDER BY rowid LIMIT 82`。SQLite URI `?mode=ro`，`PRAGMA query_only=ON`；取完关闭连接再投影，未复制库。样本为 63 `closed`、17 `completed`、2 `cancelled`，是这次读取的 82 行，不是提报时数据库快照。按 Hermes 序列化 `json.dumps(..., ensure_ascii=False).encode('utf-8')` 计字节。分别测 `task` 对象和含 `recovery` 的响应。样本无活跃任务（离线不查进程），无需加 pending-intervention 的 status note。旧默认 = `full/all`。

| 口径 | 旧默认（82 项） | 新 compact（82 项） | 新默认 list（19 项） |
| --- | ---: | ---: | ---: |
| 单任务对象字节合计 | 598,395 | 142,076 | 38,143 |
| 最大单任务对象字节 | 26,326 | 2,710 | 2,697 |
| 最大完整 status 响应字节 | 27,409 | 3,968 | 3,968 |
| 完整 list 响应字节 | 684,926 | 228,607 | 58,809 |

**达标：** 默认 list 响应减少 **91.4138%**（只计任务对象，减少 **93.6258%**），82 项中最大 compact status **3,968 B < 4,000 B**。旧关闭任务对象合计 391,352 B。用户给出的 542 KB / 357 KB / 22 KB 是另一时点提供的预算值，未把它当本次分母。

## 修改的旧断言（按基线行号）

| 基线位置 | 理由和迁移 |
| --- | --- |
| `test_plugin.py:455` | 旧断言固化了全量投影：嵌套 `runtime_links.task_id` 改在显式 full 列表中核对。compact 仍验证 group/来源隔离。 |
| `test_agy_native_owner.py:1433–1434` | 旧断言固化了全量投影：不含预览元数据的完整 `native_result` 字典改用 `detail='full'`；前面的默认 `status`/`events`/`list` 隐藏 replay 断言不动。 |
| `test_bridge.py:1903–1920` | 旧断言固化了全量投影：旧 status 字典相等及保留嵌套链接、skills、origin 的既有断言显式选 full；脱敏断言保留。 |
| `test_bridge.py:1921` | 旧断言固化了全量投影：列表与同任务旧完整投影的相等断言显式选 full。 |

`test_plugin.py:125,441–444,809`、`test_controller.py:163`、`test_bridge.py:1567–1664` 的行为仍成立，未改断言。`omp_bridge.py`、`omp-extension.mjs`、`collab.py` 和 `test_contract_parity.py` 未改。

## 反证、兼容与剩余边界

- 仓库、相邻主仓及已安装 Hermes 插件的 `rg` 未见相关运行脚本从 Hermes 默认 status 读整段 `native_result`。匹配的非测试生产位置是结果写入、Store 和 release 对 raw 字段的读取，并不经过 compact。未覆盖任意仓外脚本；旧读者需选择 `detail='full'`，不能把 preview 当完整交付。
- 仅排除 closed 仍会留下 207,043 B 的旧任务投影；只补 400 字符预览也不会移除能力目录及重复明细。第一版紧缩字段会丢 Dynamic 审批脚本和命令状态。从现有调用方确认需求后保留了这些数据、已答问题和清理证据，并用原测试验证，不通过删断言换取体积。
- 4 KB 是该样本观测，不是全局硬上限。较多的 `coordination_ledger`、审批脚本、问题/答案或清理证据仍可能超限；`include_closed=true` 的历史列表也不是分页。列表过滤在 Hermes 授权读回之后，只缩短返回，不改变 SQLite 扫描成本。
- 已装文件与基线 `__init__.py`、`bridge.py` 在编辑前相同；实际 gateway 当前加载的 schema 未查，未进行在线投递或部署验收。

## 原始输出

### RED（基线，仅新增测试）

`python3 -m unittest -v test_compact_projection`，exit 1。

<details>
<summary>完整 RED 日志</summary>

```text
test_compact_recovery_uses_unprojected_runner_identity (test_compact_projection.CompactProjectionTests.test_compact_recovery_uses_unprojected_runner_identity) ... FAIL
test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) ... 
  test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='status') ... FAIL
  test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='list') ... FAIL
  test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='close') ... FAIL
test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) ... ERROR
test_full_status_and_historical_list_match_legacy_response_bytes (test_compact_projection.CompactProjectionTests.test_full_status_and_historical_list_match_legacy_response_bytes) ... ERROR
test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) ... 
  test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={}) ... FAIL
  test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={'include_closed': False}) ... ERROR
  test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={'include_closed': True}) ... ERROR
test_short_results_and_nonempty_ledger_remain_actionable (test_compact_projection.CompactProjectionTests.test_short_results_and_nonempty_ledger_remain_actionable) ... ERROR

======================================================================
ERROR: test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 61, in test_compact_result_preview_length_ledger_and_events
    self.assertEqual(self.status(tid, detail='full')['task']['native_result']['result'], text)
                     ~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 26, in status
    return self.coord.handle(dict(action='status', task_id=tid, **kwargs))
           ~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 64, in handle
    result = self._handle(args)
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 79, in _handle
    raise ValueError('Unknown call_cli field')
ValueError: Unknown call_cli field

======================================================================
ERROR: test_full_status_and_historical_list_match_legacy_response_bytes (test_compact_projection.CompactProjectionTests.test_full_status_and_historical_list_match_legacy_response_bytes)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 88, in test_full_status_and_historical_list_match_legacy_response_bytes
    (self.status(tid, detail='full'), dict(task=task, recovery=recovery)),
     ~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 26, in status
    return self.coord.handle(dict(action='status', task_id=tid, **kwargs))
           ~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 64, in handle
    result = self._handle(args)
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 79, in _handle
    raise ValueError('Unknown call_cli field')
ValueError: Unknown call_cli field

======================================================================
ERROR: test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={'include_closed': False})
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 37, in test_list_hides_only_closed_by_default_and_can_include_them
    result = self.coord.handle(dict(action='list', group='ops', **options))
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 64, in handle
    result = self._handle(args)
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 79, in _handle
    raise ValueError('Unknown call_cli field')
ValueError: Unknown call_cli field

======================================================================
ERROR: test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={'include_closed': True})
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 37, in test_list_hides_only_closed_by_default_and_can_include_them
    result = self.coord.handle(dict(action='list', group='ops', **options))
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 64, in handle
    result = self._handle(args)
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 79, in _handle
    raise ValueError('Unknown call_cli field')
ValueError: Unknown call_cli field

======================================================================
ERROR: test_short_results_and_nonempty_ledger_remain_actionable (test_compact_projection.CompactProjectionTests.test_short_results_and_nonempty_ledger_remain_actionable)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 73, in test_short_results_and_nonempty_ledger_remain_actionable
    task = self.status(tid, detail='compact')['task']
           ~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 26, in status
    return self.coord.handle(dict(action='status', task_id=tid, **kwargs))
           ~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 64, in handle
    result = self._handle(args)
  File "/Users/alexcai/code/call-cli-wt-674944f9/__init__.py", line 79, in _handle
    raise ValueError('Unknown call_cli field')
ValueError: Unknown call_cli field

======================================================================
FAIL: test_compact_recovery_uses_unprojected_runner_identity (test_compact_projection.CompactProjectionTests.test_compact_recovery_uses_unprojected_runner_identity)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 112, in test_compact_recovery_uses_unprojected_runner_identity
    self.assertNotIn('runner_identity', task)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: 'runner_identity' unexpectedly found in {'id': '61e15d9c9c724022', 'session': 'call-61e15d9c9c724022', 'origin': {'profile': 'default', 'session_id': 's1', 'session_key': 'key', 'platform': 'cli', 'chat_id': '', 'thread_id': ''}, 'device': 'local', 'device_key': 'local', 'agent': 'agy', 'cwd': '/private/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpp1va02rf', 'write': False, 'resource': '', 'state': 'running', 'turn': 1, 'process_id': 'proc-owned-1', 'question_id': '', 'questions': [], 'answers': {}, 'controller': {'profile': 'default', 'session_id': 's1', 'session_key': 'key', 'platform': 'cli', 'chat_id': '', 'thread_id': ''}, 'control_epoch': 1, 'initiating_surface': 'hermes-native', 'group': 'ops', 'origin_context': {'surface': 'hermes-native', 'platform': 'cli', 'source': 'unknown', 'chat_type': 'unknown', 'chat_name': 'unknown', 'topic_name': 'unknown', 'session_name': 'unknown', 'display_name': 'unknown'}, 'shell': 'posix', 'timeout': None, 'continuation_version': 2, 'needs_session': True, 'acpx_created': False, 'session_creation_attempted': False, 'agy_approval': 'skip-permissions', 'model': 'gemini-4-hydrogen', 'execution_policy': 'native-skip', 'agy_swarm': 'native', 'agy_mode': 'swarm', 'launch_turn': 1, 'launch_id': 'fbf25ecd8aa44652b3a7520883499c76', 'runner_pid': 70285, 'runner_identity': {'pid': 70285, 'started_at': 'previous-runner', 'command_sha256': '0000000000000000000000000000000000000000000000000000000000000000'}, 'runtime_links': {'task_id': '61e15d9c9c724022', 'session': 'call-61e15d9c9c724022', 'turn': 1, 'control_epoch': 1, 'launch_id': 'fbf25ecd8aa44652b3a7520883499c76', 'process_id': 'proc-owned-1', 'runner_pid': 70285, 'acpx_record_id': None, 'acpx_session_id': None, 'native_session_id': None, 'native_predecessor_session_id': None, 'native_owner_exit_pid': None, 'backend_request_id': None, 'device': 'local', 'cwd': '/private/var/folders/04/xm97570113562p571fvnx6hw0000gn/T/tmpp1va02rf'}}

======================================================================
FAIL: test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='status')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 53, in test_compact_result_preview_length_ledger_and_events
    self.assertEqual(task['native_result']['result'], '甲' * 400)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲🧪 private suffix' != '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲'
Diff is 1242 characters long. Set self.maxDiff to None to see it.

======================================================================
FAIL: test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='list')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 53, in test_compact_result_preview_length_ledger_and_events
    self.assertEqual(task['native_result']['result'], '甲' * 400)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲🧪 private suffix' != '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲'
Diff is 1242 characters long. Set self.maxDiff to None to see it.

======================================================================
FAIL: test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) (action='close')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 53, in test_compact_result_preview_length_ledger_and_events
    self.assertEqual(task['native_result']['result'], '甲' * 400)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲🧪 private suffix' != '甲甲甲甲[350 chars]甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲甲'
Diff is 1242 characters long. Set self.maxDiff to None to see it.

======================================================================
FAIL: test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) (options={})
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_compact_projection.py", line 38, in test_list_hides_only_closed_by_default_and_can_include_them
    self.assertEqual({task['id'] for task in result['tasks']}, expected)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: Items in the first set but not the second:
'6e7a904401644d3c'

----------------------------------------------------------------------
Ran 5 tests in 0.136s

FAILED (failures=5, errors=5)
```

</details>

### GREEN（最后一次源码编辑后）

指定八模块全部 263 个用例取得通过结果。串行合跑在 180 秒内未结束，不作通过证据。随后七模块分别执行，`test_agy_native_owner` 的 72 个用例按 unittest loader 顺序切成 18 个四用例分片。首次并行执行 AGY 分片 02 有一条 standalone fixture 在 4 秒内未看到 `waiting-before-load0`，同四用例无并发重跑通过，未改 fixture 或断言。本次没有单条串行八模块全绿的日志。

| 模块 | 通过用例数 |
| --- | ---: |
| `test_compact_projection` | 5 |
| `test_plugin` | 24 |
| `test_bridge` | 61 |
| `test_controller` | 14 |
| `test_agy_native_owner` | 72 |
| `test_collab` | 47 |
| `test_omp_bridge` | 19 |
| `test_contract_parity` | 21 |

<details>
<summary>test_compact_projection：完整输出</summary>

```text
$ python3 -m unittest -b -v test_compact_projection
test_compact_recovery_uses_unprojected_runner_identity (test_compact_projection.CompactProjectionTests.test_compact_recovery_uses_unprojected_runner_identity) ... ok
test_compact_result_preview_length_ledger_and_events (test_compact_projection.CompactProjectionTests.test_compact_result_preview_length_ledger_and_events) ... ok
test_full_status_and_historical_list_match_legacy_response_bytes (test_compact_projection.CompactProjectionTests.test_full_status_and_historical_list_match_legacy_response_bytes) ... ok
test_list_hides_only_closed_by_default_and_can_include_them (test_compact_projection.CompactProjectionTests.test_list_hides_only_closed_by_default_and_can_include_them) ... ok
test_short_results_and_nonempty_ledger_remain_actionable (test_compact_projection.CompactProjectionTests.test_short_results_and_nonempty_ledger_remain_actionable) ... ok

----------------------------------------------------------------------
Ran 5 tests in 0.494s

OK
```

</details>

<details>
<summary>test_plugin：完整输出</summary>

```text
$ python3 -m unittest -b -v test_plugin
test_host_rejects_numeric_limits_but_preserves_legacy_continuations (test_plugin.HostTimeoutTests.test_host_rejects_numeric_limits_but_preserves_legacy_continuations) ... ok
test_agy_schema_and_model_persist_through_hermes_reply (test_plugin.PluginTests.test_agy_schema_and_model_persist_through_hermes_reply) ... ok
test_blocker_interaction_seq_schema_validation_forwarding_and_idempotency (test_plugin.PluginTests.test_blocker_interaction_seq_schema_validation_forwarding_and_idempotency) ... ok
test_dialogue_question_ids_idempotency_raw_bytes_and_release (test_plugin.PluginTests.test_dialogue_question_ids_idempotency_raw_bytes_and_release) ... ok
test_dialogue_schema_and_live_owner_submission_do_not_launch_or_cancel (test_plugin.PluginTests.test_dialogue_schema_and_live_owner_submission_do_not_launch_or_cancel) ... ok
test_dispatch_uncertainty_is_preserved_without_relaunch (test_plugin.PluginTests.test_dispatch_uncertainty_is_preserved_without_relaunch) ... ok
test_hermes_cancel_withdraws_intervention_and_reply_cannot_bypass (test_plugin.PluginTests.test_hermes_cancel_withdraws_intervention_and_reply_cannot_bypass) ... ok
test_hermes_intervention_requires_id_and_session_ownership (test_plugin.PluginTests.test_hermes_intervention_requires_id_and_session_ownership) ... ok
test_hermes_intervention_waits_for_confirmation_then_resumes_once (test_plugin.PluginTests.test_hermes_intervention_waits_for_confirmation_then_resumes_once) ... ok
test_hermes_origin_context_runtime_links_and_intra_origin_group_isolation (test_plugin.PluginTests.test_hermes_origin_context_runtime_links_and_intra_origin_group_isolation) ... ok
test_hermes_shorthand_resolves_and_rejects_before_launch (test_plugin.PluginTests.test_hermes_shorthand_resolves_and_rejects_before_launch) ... ok
test_late_dispatch_receipt_cannot_overwrite_new_turn (test_plugin.PluginTests.test_late_dispatch_receipt_cannot_overwrite_new_turn) ... ok
test_launch_reuses_native_notification_route_without_model_supplied_origin (test_plugin.PluginTests.test_launch_reuses_native_notification_route_without_model_supplied_origin) ... ok
test_legacy_preprovider_cancel_uses_durable_event_to_create_once (test_plugin.PluginTests.test_legacy_preprovider_cancel_uses_durable_event_to_create_once) ... ok
test_legacy_verified_record_resumes_without_creation (test_plugin.PluginTests.test_legacy_verified_record_resumes_without_creation) ... ok
test_legacy_without_creation_evidence_refuses_before_intervention (test_plugin.PluginTests.test_legacy_without_creation_evidence_refuses_before_intervention) ... ok
test_preprovider_cancelled_first_turn_can_create_revision_session (test_plugin.PluginTests.test_preprovider_cancelled_first_turn_can_create_revision_session) ... ok
test_pure_read_actions_never_initialize_missing_database (test_plugin.PluginTests.test_pure_read_actions_never_initialize_missing_database) ... ok
test_question_ids_mutual_exclusion_and_strict_validation (test_plugin.PluginTests.test_question_ids_mutual_exclusion_and_strict_validation) ... ok
test_question_ids_schema_contract (test_plugin.PluginTests.test_question_ids_schema_contract) ... ok
test_register_exposes_real_bound_tool (test_plugin.PluginTests.test_register_exposes_real_bound_tool) ... ok
test_registered_hermes_start_handler_canonicalizes_ons_g4hs_before_launch (test_plugin.PluginTests.test_registered_hermes_start_handler_canonicalizes_ons_g4hs_before_launch) ... ok
test_repeated_plugin_load_retains_patchable_native_submodule (test_plugin.PluginTests.test_repeated_plugin_load_retains_patchable_native_submodule) ... ok
test_reply_question_ids_subset_merge_clear_timeout_idempotency_and_no_question (test_plugin.PluginTests.test_reply_question_ids_subset_merge_clear_timeout_idempotency_and_no_question) ... ok

----------------------------------------------------------------------
Ran 24 tests in 23.067s

OK
```

</details>

<details>
<summary>test_bridge：完整输出</summary>

```text
$ python3 -m unittest -b -v test_bridge
test_event_decoder_joins_fragments_and_excludes_thought_and_raw_tools (test_bridge.ProtocolTests.test_event_decoder_joins_fragments_and_excludes_thought_and_raw_tools) ... ok
test_host_context_captures_topic_and_session_not_model_input (test_bridge.ProtocolTests.test_host_context_captures_topic_and_session_not_model_input) ... ok
test_numeric_tool_ids_keep_failure_attribution_and_private_titles_are_dropped (test_bridge.ProtocolTests.test_numeric_tool_ids_keep_failure_attribution_and_private_titles_are_dropped) ... ok
test_prompt_error_is_fatal_even_when_callback_id_collides (test_bridge.ProtocolTests.test_prompt_error_is_fatal_even_when_callback_id_collides) ... ok
test_recovered_read_callback_error_does_not_fail_successful_prompt (test_bridge.ProtocolTests.test_recovered_read_callback_error_does_not_fail_successful_prompt) ... ok
test_shared_runtime_rejects_foreign_duplicate_failed_and_raw_results (test_bridge.ProtocolTests.test_shared_runtime_rejects_foreign_duplicate_failed_and_raw_results) ... ok
test_shared_runtime_result_is_authoritative_not_raw_callback_ids (test_bridge.ProtocolTests.test_shared_runtime_result_is_authoritative_not_raw_callback_ids) ... ok
test_shared_text_cannot_forge_receipt_or_leak_thought_and_tools (test_bridge.ProtocolTests.test_shared_text_cannot_forge_receipt_or_leak_thought_and_tools) ... ok
test_tool_boundary_publishes_unterminated_stage_before_tool_finishes (test_bridge.ProtocolTests.test_tool_boundary_publishes_unterminated_stage_before_tool_finishes) ... ok
test_unclassified_write_and_consumed_callback_errors_still_fail (test_bridge.ProtocolTests.test_unclassified_write_and_consumed_callback_errors_still_fail) ... ok
test_baseline_runtime_links_placement_parity_across_surfaces (test_bridge.PublicTaskProjectionContractTests.test_baseline_runtime_links_placement_parity_across_surfaces) ... ok
test_cross_surface_parity_redaction_and_non_mutation (test_bridge.PublicTaskProjectionContractTests.test_cross_surface_parity_redaction_and_non_mutation) ... ok
test_deleted_helper_unknown_surface_and_structural_runtime_links_guard (test_bridge.PublicTaskProjectionContractTests.test_deleted_helper_unknown_surface_and_structural_runtime_links_guard) ... ok
test_end_to_end_host_readbacks_enforce_surface_projection (test_bridge.PublicTaskProjectionContractTests.test_end_to_end_host_readbacks_enforce_surface_projection) ... ok
test_all_turn_changes_clear_latest_close_diagnostic_but_keep_history (test_bridge.StoreTests.test_all_turn_changes_clear_latest_close_diagnostic_but_keep_history) ... ok
test_atomic_cancel_receipt_allows_concurrent_close_without_protocol_replay (test_bridge.StoreTests.test_atomic_cancel_receipt_allows_concurrent_close_without_protocol_replay) ... ok
test_atomic_cancel_receipt_preserves_pending_intervention_until_controller_advances (test_bridge.StoreTests.test_atomic_cancel_receipt_preserves_pending_intervention_until_controller_advances) ... ok
test_b1_cancel_queued_resume_and_concurrent_advance_cancel_preserve_binding_and_writer_lock (test_bridge.StoreTests.test_b1_cancel_queued_resume_and_concurrent_advance_cancel_preserve_binding_and_writer_lock) ... ok
test_cancel_and_close_claim_current_state_atomically (test_bridge.StoreTests.test_cancel_and_close_claim_current_state_atomically) ... ok
test_cancellation_after_dialogue_claim_prevents_new_prompt_send (test_bridge.StoreTests.test_cancellation_after_dialogue_claim_prevents_new_prompt_send) ... ok
test_cancelled_pending_intervention_retains_writer_lock_and_resume_session_lifecycle (test_bridge.StoreTests.test_cancelled_pending_intervention_retains_writer_lock_and_resume_session_lifecycle) ... ok
test_clear_rejects_all_queued_and_unknown_without_mutation (test_bridge.StoreTests.test_clear_rejects_all_queued_and_unknown_without_mutation) ... ok
test_clear_timeout_waits_for_last_answer_and_preserves_default_budget (test_bridge.StoreTests.test_clear_timeout_waits_for_last_answer_and_preserves_default_budget) ... ok
test_close_withdraws_unadvanced_intervention_without_replay (test_bridge.StoreTests.test_close_withdraws_unadvanced_intervention_without_replay) ... ok
test_conflicting_question_label_does_not_silently_merge (test_bridge.StoreTests.test_conflicting_question_label_does_not_silently_merge) ... ok
test_consecutive_quiet_notices_only_publish_for_new_elapsed_bucket_or_text (test_bridge.StoreTests.test_consecutive_quiet_notices_only_publish_for_new_elapsed_bucket_or_text) ... ok
test_dialogue_and_reply_question_ids_command_idempotency_and_overlap_release (test_bridge.StoreTests.test_dialogue_and_reply_question_ids_command_idempotency_and_overlap_release) ... ok
test_dialogue_and_reply_question_ids_validation_mutual_exclusion_and_raw_bytes (test_bridge.StoreTests.test_dialogue_and_reply_question_ids_validation_mutual_exclusion_and_raw_bytes) ... ok
test_dialogue_blocker_interaction_seq_validation_idempotency_and_occupancy (test_bridge.StoreTests.test_dialogue_blocker_interaction_seq_validation_idempotency_and_occupancy) ... ok
test_dialogue_command_id_cannot_be_reused_as_cancel_resume (test_bridge.StoreTests.test_dialogue_command_id_cannot_be_reused_as_cancel_resume) ... ok
test_dialogue_is_bound_idempotent_and_never_cancels (test_bridge.StoreTests.test_dialogue_is_bound_idempotent_and_never_cancels) ... ok
test_dialogue_rejects_missing_stale_or_inactive_owner_capability (test_bridge.StoreTests.test_dialogue_rejects_missing_stale_or_inactive_owner_capability) ... ok
test_dialogue_withdraw_and_supersede_exact_accepted_target_idempotent_and_no_resurrection (test_bridge.StoreTests.test_dialogue_withdraw_and_supersede_exact_accepted_target_idempotent_and_no_resurrection) ... ok
test_dialogue_withdraw_and_supersede_question_reanswer_and_same_question_replace (test_bridge.StoreTests.test_dialogue_withdraw_and_supersede_question_reanswer_and_same_question_replace) ... ok
test_dialogue_withdraw_and_supersede_reject_claimed_sent_and_cross_turn_or_binding (test_bridge.StoreTests.test_dialogue_withdraw_and_supersede_reject_claimed_sent_and_cross_turn_or_binding) ... ok
test_duplicate_events_do_not_duplicate_questions (test_bridge.StoreTests.test_duplicate_events_do_not_duplicate_questions) ... ok
test_independent_identical_questions_each_require_an_answer (test_bridge.StoreTests.test_independent_identical_questions_each_require_an_answer) ... ok
test_intervention_clear_is_delayed_idempotent_and_withdrawable (test_bridge.StoreTests.test_intervention_clear_is_delayed_idempotent_and_withdrawable) ... ok
test_intervention_replaces_partial_reply_clear_choice (test_bridge.StoreTests.test_intervention_replaces_partial_reply_clear_choice) ... ok
test_intervention_requires_settlement_and_preserves_exact_owner (test_bridge.StoreTests.test_intervention_requires_settlement_and_preserves_exact_owner) ... ok
test_long_question_same_token_replay_is_idempotent_before_body_checks (test_bridge.StoreTests.test_long_question_same_token_replay_is_idempotent_before_body_checks) ... ok
test_missing_launch_receipt_is_unknown_and_never_replayed (test_bridge.StoreTests.test_missing_launch_receipt_is_unknown_and_never_replayed) ... ok
test_multiple_questions_are_answered_individually_before_resuming (test_bridge.StoreTests.test_multiple_questions_are_answered_individually_before_resuming) ... ok
test_native_cancel_seal_and_repeat_cancel_preserve_cancel_id_and_reject_stale_or_non_cancelling (test_bridge.StoreTests.test_native_cancel_seal_and_repeat_cancel_preserve_cancel_id_and_reject_stale_or_non_cancelling) ... ok
test_native_cleanup_close_receipt_matches_concurrent_late_read (test_bridge.StoreTests.test_native_cleanup_close_receipt_matches_concurrent_late_read) ... ok
test_native_cleanup_commit_requires_private_owner_token_and_exact_binding (test_bridge.StoreTests.test_native_cleanup_commit_requires_private_owner_token_and_exact_binding) ... ok
test_native_completion_seal_rejects_late_cancellation_and_keeps_result_path (test_bridge.StoreTests.test_native_completion_seal_rejects_late_cancellation_and_keeps_result_path) ... ok
test_native_dialogue_claim_send_return_and_question_binding (test_bridge.StoreTests.test_native_dialogue_claim_send_return_and_question_binding) ... ok
test_native_question_labels_are_scoped_to_interaction (test_bridge.StoreTests.test_native_question_labels_are_scoped_to_interaction) ... ok
test_native_send_uncertainty_is_never_reclaimed (test_bridge.StoreTests.test_native_send_uncertainty_is_never_reclaimed) ... ok
test_numbered_question_is_new_in_next_turn_and_stale_replay_is_ignored (test_bridge.StoreTests.test_numbered_question_is_new_in_next_turn_and_stale_replay_is_ignored) ... ok
test_numbered_question_restatement_needs_only_one_reply_after_reopening (test_bridge.StoreTests.test_numbered_question_restatement_needs_only_one_reply_after_reopening) ... ok
test_old_turn_cannot_change_successor_state_or_questions (test_bridge.StoreTests.test_old_turn_cannot_change_successor_state_or_questions) ... ok
test_origin_context_sanitization_runtime_links_and_intra_origin_grouping (test_bridge.StoreTests.test_origin_context_sanitization_runtime_links_and_intra_origin_grouping) ... ok
test_overlapping_writers_and_shared_resources_are_rejected (test_bridge.StoreTests.test_overlapping_writers_and_shared_resources_are_rejected) ... ok
test_replaced_queued_command_is_not_credited_for_another_prompt (test_bridge.StoreTests.test_replaced_queued_command_is_not_credited_for_another_prompt) ... ok
test_reply_question_ids_d4_subset_merge_clear_timeout_and_cli_surface (test_bridge.StoreTests.test_reply_question_ids_d4_subset_merge_clear_timeout_and_cli_surface) ... ok
test_target_settlement_is_exact_turn_and_never_business_success (test_bridge.StoreTests.test_target_settlement_is_exact_turn_and_never_business_success) ... ok
test_task_identity_and_origin_are_bound_not_inferred (test_bridge.StoreTests.test_task_identity_and_origin_are_bound_not_inferred) ... ok
test_unknown_intervention_never_replays_and_cancel_withdraws (test_bridge.StoreTests.test_unknown_intervention_never_replays_and_cancel_withdraws) ... ok
test_windows_paths_and_parallel_writer_claims_are_normalized_atomically (test_bridge.StoreTests.test_windows_paths_and_parallel_writer_claims_are_normalized_atomically) ... ok

----------------------------------------------------------------------
Ran 61 tests in 1.465s

OK
```

</details>

<details>
<summary>test_controller：完整输出</summary>

```text
$ python3 -m unittest -b -v test_controller
test_admitted_dispatch_survives_reopen_and_running_controller_can_cancel (test_controller.ControllerTests.test_admitted_dispatch_survives_reopen_and_running_controller_can_cancel) ... ok
test_cli_transferred_controller_compression_remains_discoverable (test_controller.ControllerTests.test_cli_transferred_controller_compression_remains_discoverable) ... ok
test_current_controller_can_cancel_after_original_owner_reopens (test_controller.ControllerTests.test_current_controller_can_cancel_after_original_owner_reopens) ... ok
test_former_origin_inspection_does_not_authorize_recovery (test_controller.ControllerTests.test_former_origin_inspection_does_not_authorize_recovery) ... ok
test_late_reply_and_retry_do_not_start_another_turn (test_controller.ControllerTests.test_late_reply_and_retry_do_not_start_another_turn) ... ok
test_legacy_unclaimed_first_turn_is_supported_but_successors_require_binding (test_controller.ControllerTests.test_legacy_unclaimed_first_turn_is_supported_but_successors_require_binding) ... ok
test_native_unknown_reconcile_closes_record_layer_without_close_replay (test_controller.ControllerTests.test_native_unknown_reconcile_closes_record_layer_without_close_replay) ... ok
test_new_native_no_question_reply_requires_observed_intent_and_legacy_task_still_works (test_controller.ControllerTests.test_new_native_no_question_reply_requires_observed_intent_and_legacy_task_still_works) ... ok
test_old_dispatch_cannot_claim_successor_or_use_missing_identity (test_controller.ControllerTests.test_old_dispatch_cannot_claim_successor_or_use_missing_identity) ... ok
test_prefence_backend_diagnostic_drops_private_and_control_fields (test_controller.ControllerTests.test_prefence_backend_diagnostic_drops_private_and_control_fields) ... ok
test_prefence_resolution_failure_preserves_completed_and_records_safe_diagnostic (test_controller.ControllerTests.test_prefence_resolution_failure_preserves_completed_and_records_safe_diagnostic) ... ok
test_reconcile_healthy_task_does_not_freeze_business (test_controller.ControllerTests.test_reconcile_healthy_task_does_not_freeze_business) ... ok
test_recovery_card_preserves_surface_without_private_db_or_command_prompt (test_controller.ControllerTests.test_recovery_card_preserves_surface_without_private_db_or_command_prompt) ... ok
test_start_and_status_recovery_card_do_not_claim_exit_hook (test_controller.ControllerTests.test_start_and_status_recovery_card_do_not_claim_exit_hook) ... ok

----------------------------------------------------------------------
Ran 14 tests in 0.883s

OK
```

</details>

<details>
<summary>test_agy_native_owner：18 个通过分片完整输出（02 为串行复跑）</summary>

```text
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_advertised_families_resolve_with_independent_worker_effort test_agy_native_owner.NativeOwnerTests.test_ambiguous_deferred_history_reports_unknown_with_actionable_blocker test_agy_native_owner.NativeOwnerTests.test_buffered_terminal_or_foreign_frames_precede_review_but_active_frames_tick test_agy_native_owner.NativeOwnerTests.test_cancel_attempt_is_single_across_drains_loads_and_new_owners
test_advertised_families_resolve_with_independent_worker_effort (test_agy_native_owner.NativeOwnerTests.test_advertised_families_resolve_with_independent_worker_effort) ... ok
test_ambiguous_deferred_history_reports_unknown_with_actionable_blocker (test_agy_native_owner.NativeOwnerTests.test_ambiguous_deferred_history_reports_unknown_with_actionable_blocker) ... ok
test_buffered_terminal_or_foreign_frames_precede_review_but_active_frames_tick (test_agy_native_owner.NativeOwnerTests.test_buffered_terminal_or_foreign_frames_precede_review_but_active_frames_tick) ... ok
test_cancel_attempt_is_single_across_drains_loads_and_new_owners (test_agy_native_owner.NativeOwnerTests.test_cancel_attempt_is_single_across_drains_loads_and_new_owners) ... ok

----------------------------------------------------------------------
Ran 4 tests in 10.262s

OK
test_cancel_before_native_creation_can_close_without_backend_control (test_agy_native_owner.NativeOwnerTests.test_cancel_before_native_creation_can_close_without_backend_control) ... ok
test_cancel_unknown_closes_stdio_without_process_signals (test_agy_native_owner.NativeOwnerTests.test_cancel_unknown_closes_stdio_without_process_signals) ... ok
test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load (test_agy_native_owner.NativeOwnerTests.test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load) ... ok
test_completed_native_successor_creates_fresh_session_after_unload (test_agy_native_owner.NativeOwnerTests.test_completed_native_successor_creates_fresh_session_after_unload) ... ok

----------------------------------------------------------------------
Ran 4 tests in 2.332s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_corrupted_dialogue_header_is_rejected_without_artifact_or_unload test_agy_native_owner.NativeOwnerTests.test_deferred_disconnect_preserves_actual_cause_not_history_ambiguity test_agy_native_owner.NativeOwnerTests.test_deferred_growth_without_newline_uses_existing_tool_boundary test_agy_native_owner.NativeOwnerTests.test_deferred_growth_without_newline_uses_existing_user_boundary
test_corrupted_dialogue_header_is_rejected_without_artifact_or_unload (test_agy_native_owner.NativeOwnerTests.test_corrupted_dialogue_header_is_rejected_without_artifact_or_unload) ... ok
test_deferred_disconnect_preserves_actual_cause_not_history_ambiguity (test_agy_native_owner.NativeOwnerTests.test_deferred_disconnect_preserves_actual_cause_not_history_ambiguity) ... ok
test_deferred_growth_without_newline_uses_existing_tool_boundary (test_agy_native_owner.NativeOwnerTests.test_deferred_growth_without_newline_uses_existing_tool_boundary) ... ok
test_deferred_growth_without_newline_uses_existing_user_boundary (test_agy_native_owner.NativeOwnerTests.test_deferred_growth_without_newline_uses_existing_user_boundary) ... ok

----------------------------------------------------------------------
Ran 4 tests in 50.332s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_deferred_history_blockers_are_safe_on_both_hosts test_agy_native_owner.NativeOwnerTests.test_deferred_history_question_recovers_original_interaction_and_settles test_agy_native_owner.NativeOwnerTests.test_deferred_question_settles_after_dialogue_supersede_seq_gap test_agy_native_owner.NativeOwnerTests.test_dialogue_does_not_attribute_old_pending_question_to_new_input
test_deferred_history_blockers_are_safe_on_both_hosts (test_agy_native_owner.NativeOwnerTests.test_deferred_history_blockers_are_safe_on_both_hosts) ... ok
test_deferred_history_question_recovers_original_interaction_and_settles (test_agy_native_owner.NativeOwnerTests.test_deferred_history_question_recovers_original_interaction_and_settles) ... ok
test_deferred_question_settles_after_dialogue_supersede_seq_gap (test_agy_native_owner.NativeOwnerTests.test_deferred_question_settles_after_dialogue_supersede_seq_gap) ... ok
test_dialogue_does_not_attribute_old_pending_question_to_new_input (test_agy_native_owner.NativeOwnerTests.test_dialogue_does_not_attribute_old_pending_question_to_new_input) ... ok

----------------------------------------------------------------------
Ran 4 tests in 39.631s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_dialogue_end_turn_publishes_complete_live_question_without_newline test_agy_native_owner.NativeOwnerTests.test_dialogue_question_ids_non_return_outcomes_never_clear_questions test_agy_native_owner.NativeOwnerTests.test_dialogue_question_ids_single_prompt_states_and_clean_replay test_agy_native_owner.NativeOwnerTests.test_dialogue_response_loss_marks_unknown_without_replay
test_dialogue_end_turn_publishes_complete_live_question_without_newline (test_agy_native_owner.NativeOwnerTests.test_dialogue_end_turn_publishes_complete_live_question_without_newline) ... ok
test_dialogue_question_ids_non_return_outcomes_never_clear_questions (test_agy_native_owner.NativeOwnerTests.test_dialogue_question_ids_non_return_outcomes_never_clear_questions) ... ok
test_dialogue_question_ids_single_prompt_states_and_clean_replay (test_agy_native_owner.NativeOwnerTests.test_dialogue_question_ids_single_prompt_states_and_clean_replay) ... ok
test_dialogue_response_loss_marks_unknown_without_replay (test_agy_native_owner.NativeOwnerTests.test_dialogue_response_loss_marks_unknown_without_replay) ... ok

----------------------------------------------------------------------
Ran 4 tests in 30.253s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_explicit_coordinator_selects_from_oc_catalog_on_same_connection test_agy_native_owner.NativeOwnerTests.test_failed_cancel_send_is_not_retried_on_same_owner test_agy_native_owner.NativeOwnerTests.test_failed_load_preserves_last_success_without_publishing_partial_question test_agy_native_owner.NativeOwnerTests.test_family_resolution_rejects_ambiguous_exact_config_mapping
test_explicit_coordinator_selects_from_oc_catalog_on_same_connection (test_agy_native_owner.NativeOwnerTests.test_explicit_coordinator_selects_from_oc_catalog_on_same_connection) ... ok
test_failed_cancel_send_is_not_retried_on_same_owner (test_agy_native_owner.NativeOwnerTests.test_failed_cancel_send_is_not_retried_on_same_owner) ... ok
test_failed_load_preserves_last_success_without_publishing_partial_question (test_agy_native_owner.NativeOwnerTests.test_failed_load_preserves_last_success_without_publishing_partial_question) ... ok
test_family_resolution_rejects_ambiguous_exact_config_mapping (test_agy_native_owner.NativeOwnerTests.test_family_resolution_rejects_ambiguous_exact_config_mapping) ... ok

----------------------------------------------------------------------
Ran 4 tests in 26.289s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_first_end_turn_retains_writer_until_complete_replay_and_cleanup test_agy_native_owner.NativeOwnerTests.test_first_replay_consumes_published_text_across_tool_blocks_in_order test_agy_native_owner.NativeOwnerTests.test_first_replay_publishes_same_id_terminal_upgrade_once test_agy_native_owner.NativeOwnerTests.test_first_replay_rejects_rewritten_live_message
test_first_end_turn_retains_writer_until_complete_replay_and_cleanup (test_agy_native_owner.NativeOwnerTests.test_first_end_turn_retains_writer_until_complete_replay_and_cleanup) ... ok
test_first_replay_consumes_published_text_across_tool_blocks_in_order (test_agy_native_owner.NativeOwnerTests.test_first_replay_consumes_published_text_across_tool_blocks_in_order) ... ok
test_first_replay_publishes_same_id_terminal_upgrade_once (test_agy_native_owner.NativeOwnerTests.test_first_replay_publishes_same_id_terminal_upgrade_once) ... ok
test_first_replay_rejects_rewritten_live_message (test_agy_native_owner.NativeOwnerTests.test_first_replay_rejects_rewritten_live_message) ... ok

----------------------------------------------------------------------
Ran 4 tests in 12.409s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_foreground_and_background_cancel_settle_via_session_unload_without_claiming_descendants_stopped test_agy_native_owner.NativeOwnerTests.test_foreground_question_retains_owner_for_observation test_agy_native_owner.NativeOwnerTests.test_forged_native_cleanup_task_fields_cannot_release test_agy_native_owner.NativeOwnerTests.test_fresh_owner_missing_turn_result_is_saved_and_released
test_foreground_and_background_cancel_settle_via_session_unload_without_claiming_descendants_stopped (test_agy_native_owner.NativeOwnerTests.test_foreground_and_background_cancel_settle_via_session_unload_without_claiming_descendants_stopped) ... ok
test_foreground_question_retains_owner_for_observation (test_agy_native_owner.NativeOwnerTests.test_foreground_question_retains_owner_for_observation) ... ok
test_forged_native_cleanup_task_fields_cannot_release (test_agy_native_owner.NativeOwnerTests.test_forged_native_cleanup_task_fields_cannot_release) ... ok
test_fresh_owner_missing_turn_result_is_saved_and_released (test_agy_native_owner.NativeOwnerTests.test_fresh_owner_missing_turn_result_is_saved_and_released) ... ok

----------------------------------------------------------------------
Ran 4 tests in 27.484s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_fresh_preprompt_model_failure_releases_but_reused_failure_holds test_agy_native_owner.NativeOwnerTests.test_fresh_setup_cancellation_seals_without_prompt_and_releases test_agy_native_owner.NativeOwnerTests.test_hermes_dialogue_answers_questions_and_completes_on_same_owner test_agy_native_owner.NativeOwnerTests.test_historical_tool_upgrade_does_not_end_streaming_question
test_fresh_preprompt_model_failure_releases_but_reused_failure_holds (test_agy_native_owner.NativeOwnerTests.test_fresh_preprompt_model_failure_releases_but_reused_failure_holds) ... ok
test_fresh_setup_cancellation_seals_without_prompt_and_releases (test_agy_native_owner.NativeOwnerTests.test_fresh_setup_cancellation_seals_without_prompt_and_releases) ... ok
test_hermes_dialogue_answers_questions_and_completes_on_same_owner (test_agy_native_owner.NativeOwnerTests.test_hermes_dialogue_answers_questions_and_completes_on_same_owner) ... ok
test_historical_tool_upgrade_does_not_end_streaming_question (test_agy_native_owner.NativeOwnerTests.test_historical_tool_upgrade_does_not_end_streaming_question) ... ok

----------------------------------------------------------------------
Ran 4 tests in 31.975s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_incomplete_question_notice_only_after_blocker_is_persisted test_agy_native_owner.NativeOwnerTests.test_incomplete_replay_question_is_not_flushed_on_disconnect test_agy_native_owner.NativeOwnerTests.test_invalid_replay_does_not_publish_deferred_question_before_validation test_agy_native_owner.NativeOwnerTests.test_later_replay_rechunking_retains_reconciliation_boundary
test_incomplete_question_notice_only_after_blocker_is_persisted (test_agy_native_owner.NativeOwnerTests.test_incomplete_question_notice_only_after_blocker_is_persisted) ... ok
test_incomplete_replay_question_is_not_flushed_on_disconnect (test_agy_native_owner.NativeOwnerTests.test_incomplete_replay_question_is_not_flushed_on_disconnect) ... ok
test_invalid_replay_does_not_publish_deferred_question_before_validation (test_agy_native_owner.NativeOwnerTests.test_invalid_replay_does_not_publish_deferred_question_before_validation) ... ok
test_later_replay_rechunking_retains_reconciliation_boundary (test_agy_native_owner.NativeOwnerTests.test_later_replay_rechunking_retains_reconciliation_boundary) ... ok

----------------------------------------------------------------------
Ran 4 tests in 25.449s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_legacy_completed_add_kill_cleanup_closes_for_same_principal_only test_agy_native_owner.NativeOwnerTests.test_live_replay_shape_differences_do_not_drop_new_results test_agy_native_owner.NativeOwnerTests.test_load_fresh_update_marks_review_checkpoint_before_quiet test_agy_native_owner.NativeOwnerTests.test_multiple_deferred_interactions_recover_without_replay_duplicates
test_legacy_completed_add_kill_cleanup_closes_for_same_principal_only (test_agy_native_owner.NativeOwnerTests.test_legacy_completed_add_kill_cleanup_closes_for_same_principal_only)
Legacy completed task-JSON cleanup closes for same principal only, never ended owners. ... ok
test_live_replay_shape_differences_do_not_drop_new_results (test_agy_native_owner.NativeOwnerTests.test_live_replay_shape_differences_do_not_drop_new_results) ... ok
test_load_fresh_update_marks_review_checkpoint_before_quiet (test_agy_native_owner.NativeOwnerTests.test_load_fresh_update_marks_review_checkpoint_before_quiet) ... ok
test_multiple_deferred_interactions_recover_without_replay_duplicates (test_agy_native_owner.NativeOwnerTests.test_multiple_deferred_interactions_recover_without_replay_duplicates) ... ok

----------------------------------------------------------------------
Ran 4 tests in 13.867s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_multiple_fragments_selective_clear_prefix_growth_precedence_and_non_return_gates test_agy_native_owner.NativeOwnerTests.test_multiple_no_newline_deferred_questions_keep_interaction_and_dedupe test_agy_native_owner.NativeOwnerTests.test_native_close_failure_is_not_replayed_by_cleanup test_agy_native_owner.NativeOwnerTests.test_native_fatal_exit_and_missing_kill_notify_initiator_and_hold
test_multiple_fragments_selective_clear_prefix_growth_precedence_and_non_return_gates (test_agy_native_owner.NativeOwnerTests.test_multiple_fragments_selective_clear_prefix_growth_precedence_and_non_return_gates) ... ok
test_multiple_no_newline_deferred_questions_keep_interaction_and_dedupe (test_agy_native_owner.NativeOwnerTests.test_multiple_no_newline_deferred_questions_keep_interaction_and_dedupe) ... ok
test_native_close_failure_is_not_replayed_by_cleanup (test_agy_native_owner.NativeOwnerTests.test_native_close_failure_is_not_replayed_by_cleanup) ... ok
test_native_fatal_exit_and_missing_kill_notify_initiator_and_hold (test_agy_native_owner.NativeOwnerTests.test_native_fatal_exit_and_missing_kill_notify_initiator_and_hold) ... ok

----------------------------------------------------------------------
Ran 4 tests in 35.892s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_native_model_selection_rejects_unadvertised_ambiguous_and_wrong_readback test_agy_native_owner.NativeOwnerTests.test_native_question_boundary_and_identity_across_snapshots test_agy_native_owner.NativeOwnerTests.test_native_unknown_cannot_release_using_an_acpx_record test_agy_native_owner.NativeOwnerTests.test_native_user_boundary_completes_unterminated_question
test_native_model_selection_rejects_unadvertised_ambiguous_and_wrong_readback (test_agy_native_owner.NativeOwnerTests.test_native_model_selection_rejects_unadvertised_ambiguous_and_wrong_readback) ... ok
test_native_question_boundary_and_identity_across_snapshots (test_agy_native_owner.NativeOwnerTests.test_native_question_boundary_and_identity_across_snapshots) ... ok
test_native_unknown_cannot_release_using_an_acpx_record (test_agy_native_owner.NativeOwnerTests.test_native_unknown_cannot_release_using_an_acpx_record) ... ok
test_native_user_boundary_completes_unterminated_question (test_agy_native_owner.NativeOwnerTests.test_native_user_boundary_completes_unterminated_question) ... ok

----------------------------------------------------------------------
Ran 4 tests in 31.340s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_no_force_exit_observes_natural_eof_and_default_stop_keeps_fallback test_agy_native_owner.NativeOwnerTests.test_normal_snapshot_does_not_enforce_cancel_status_argument_contract test_agy_native_owner.NativeOwnerTests.test_orchestrator_exact_config_catalog_selects_without_tier_or_prompt test_agy_native_owner.NativeOwnerTests.test_orchestrator_missing_catalog_or_explicit_effort_fails_before_requests
test_no_force_exit_observes_natural_eof_and_default_stop_keeps_fallback (test_agy_native_owner.NativeOwnerTests.test_no_force_exit_observes_natural_eof_and_default_stop_keeps_fallback) ... ok
test_normal_snapshot_does_not_enforce_cancel_status_argument_contract (test_agy_native_owner.NativeOwnerTests.test_normal_snapshot_does_not_enforce_cancel_status_argument_contract) ... ok
test_orchestrator_exact_config_catalog_selects_without_tier_or_prompt (test_agy_native_owner.NativeOwnerTests.test_orchestrator_exact_config_catalog_selects_without_tier_or_prompt) ... ok
test_orchestrator_missing_catalog_or_explicit_effort_fails_before_requests (test_agy_native_owner.NativeOwnerTests.test_orchestrator_missing_catalog_or_explicit_effort_fails_before_requests) ... ok

----------------------------------------------------------------------
Ran 4 tests in 0.045s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_orchestrator_restored_catalog_preserves_explicit_worker_model test_agy_native_owner.NativeOwnerTests.test_orchestrator_wrong_readback_and_legacy_missing_model_are_not_fallbacks test_agy_native_owner.NativeOwnerTests.test_pending_tool_kind_is_safe_on_both_host_surfaces test_agy_native_owner.NativeOwnerTests.test_permission_callback_reports_safe_scope_missing_option_and_send_outcome
test_orchestrator_restored_catalog_preserves_explicit_worker_model (test_agy_native_owner.NativeOwnerTests.test_orchestrator_restored_catalog_preserves_explicit_worker_model) ... ok
test_orchestrator_wrong_readback_and_legacy_missing_model_are_not_fallbacks (test_agy_native_owner.NativeOwnerTests.test_orchestrator_wrong_readback_and_legacy_missing_model_are_not_fallbacks) ... ok
test_pending_tool_kind_is_safe_on_both_host_surfaces (test_agy_native_owner.NativeOwnerTests.test_pending_tool_kind_is_safe_on_both_host_surfaces) ... ok
test_permission_callback_reports_safe_scope_missing_option_and_send_outcome (test_agy_native_owner.NativeOwnerTests.test_permission_callback_reports_safe_scope_missing_option_and_send_outcome) ... ok

----------------------------------------------------------------------
Ran 4 tests in 15.816s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_public_host_reads_hide_replay_snapshot_but_keep_result test_agy_native_owner.NativeOwnerTests.test_rechunked_first_replay_settles_and_unloads_native_session test_agy_native_owner.NativeOwnerTests.test_recovered_result_without_raw_kill_receipts_settles_and_releases test_agy_native_owner.NativeOwnerTests.test_repeated_history_review_uses_cooldown_without_semantic_progress
test_public_host_reads_hide_replay_snapshot_but_keep_result (test_agy_native_owner.NativeOwnerTests.test_public_host_reads_hide_replay_snapshot_but_keep_result) ... ok
test_rechunked_first_replay_settles_and_unloads_native_session (test_agy_native_owner.NativeOwnerTests.test_rechunked_first_replay_settles_and_unloads_native_session) ... ok
test_recovered_result_without_raw_kill_receipts_settles_and_releases (test_agy_native_owner.NativeOwnerTests.test_recovered_result_without_raw_kill_receipts_settles_and_releases) ... ok
test_repeated_history_review_uses_cooldown_without_semantic_progress (test_agy_native_owner.NativeOwnerTests.test_repeated_history_review_uses_cooldown_without_semantic_progress) ... ok

----------------------------------------------------------------------
Ran 4 tests in 15.572s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_resumed_session_restores_coordinator_selection_and_fails_closed_on_bad_readback test_agy_native_owner.NativeOwnerTests.test_resumed_turn_missing_boundary_degrades_preserving_live_outcomes_and_rejecting_stale_or_conflicting_replay test_agy_native_owner.NativeOwnerTests.test_reused_baseline_tail_growth_reaches_events_and_completion test_agy_native_owner.NativeOwnerTests.test_reverse_same_answers_bind_original_question_labels
test_resumed_session_restores_coordinator_selection_and_fails_closed_on_bad_readback (test_agy_native_owner.NativeOwnerTests.test_resumed_session_restores_coordinator_selection_and_fails_closed_on_bad_readback) ... ok
test_resumed_turn_missing_boundary_degrades_preserving_live_outcomes_and_rejecting_stale_or_conflicting_replay (test_agy_native_owner.NativeOwnerTests.test_resumed_turn_missing_boundary_degrades_preserving_live_outcomes_and_rejecting_stale_or_conflicting_replay) ... ok
test_reused_baseline_tail_growth_reaches_events_and_completion (test_agy_native_owner.NativeOwnerTests.test_reused_baseline_tail_growth_reaches_events_and_completion) ... ok
test_reverse_same_answers_bind_original_question_labels (test_agy_native_owner.NativeOwnerTests.test_reverse_same_answers_bind_original_question_labels) ... ok

----------------------------------------------------------------------
Ran 4 tests in 26.613s

OK
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_review_cooldown_spans_prompt_dialogue_and_background_until_cancelled test_agy_native_owner.NativeOwnerTests.test_successor_cannot_reuse_previous_result_cleanup_or_roster test_agy_native_owner.NativeOwnerTests.test_unterminated_background_question_blocks_result_unload test_agy_native_owner.NativeOwnerTests.test_write_delegated_intervene_resumes_exact_session_on_turn2_and_holds_when_unsupported_or_unsettled
test_review_cooldown_spans_prompt_dialogue_and_background_until_cancelled (test_agy_native_owner.NativeOwnerTests.test_review_cooldown_spans_prompt_dialogue_and_background_until_cancelled) ... ok
test_successor_cannot_reuse_previous_result_cleanup_or_roster (test_agy_native_owner.NativeOwnerTests.test_successor_cannot_reuse_previous_result_cleanup_or_roster) ... ok
test_unterminated_background_question_blocks_result_unload (test_agy_native_owner.NativeOwnerTests.test_unterminated_background_question_blocks_result_unload) ... ok
test_write_delegated_intervene_resumes_exact_session_on_turn2_and_holds_when_unsupported_or_unsettled (test_agy_native_owner.NativeOwnerTests.test_write_delegated_intervene_resumes_exact_session_on_turn2_and_holds_when_unsupported_or_unsettled) ... ok

----------------------------------------------------------------------
Ran 4 tests in 12.775s

OK
```

</details>

<details>
<summary>test_collab：完整输出</summary>

```text
$ python3 -m unittest -b -v test_collab
test_cancel_withdraws_pending_intervention_and_close_uses_shared_lock (test_collab.CollaborationTests.test_cancel_withdraws_pending_intervention_and_close_uses_shared_lock) ... ok
test_cli_and_python_blocker_interaction_seq_validation_and_idempotency (test_collab.CollaborationTests.test_cli_and_python_blocker_interaction_seq_validation_and_idempotency) ... ok
test_cli_clear_preserves_question_contract_and_next_turn_budget (test_collab.CollaborationTests.test_cli_clear_preserves_question_contract_and_next_turn_budget) ... ok
test_cli_dialogue_uses_same_turn_without_launch_or_cancel (test_collab.CollaborationTests.test_cli_dialogue_uses_same_turn_without_launch_or_cancel) ... ok
test_cli_shorthand_rejection_explains_conflict_or_unsupported_without_launch (test_collab.CollaborationTests.test_cli_shorthand_rejection_explains_conflict_or_unsupported_without_launch) ... ok
test_cli_shorthand_start_persists_resolved_selection (test_collab.CollaborationTests.test_cli_shorthand_start_persists_resolved_selection) ... ok
test_cli_subprocess_connect_and_list (test_collab.CollaborationTests.test_cli_subprocess_connect_and_list) ... ok
test_cli_teamwork_shorthand_is_supported (test_collab.CollaborationTests.test_cli_teamwork_shorthand_is_supported) ... ok
test_close_does_not_skip_uncertain_session_creation (test_collab.CollaborationTests.test_close_does_not_skip_uncertain_session_creation) ... ok
test_close_without_created_session_skips_control_and_failed_close_is_unknown (test_collab.CollaborationTests.test_close_without_created_session_skips_control_and_failed_close_is_unknown) ... ok
test_concurrent_wait_and_duplicate_intervention_launch_only_one_turn (test_collab.CollaborationTests.test_concurrent_wait_and_duplicate_intervention_launch_only_one_turn) ... ok
test_connect_persists_declared_identity_in_same_database (test_collab.CollaborationTests.test_connect_persists_declared_identity_in_same_database) ... ok
test_default_worker_launch_is_bounded_runner_without_logs (test_collab.CollaborationTests.test_default_worker_launch_is_bounded_runner_without_logs) ... ok
test_dialogue_question_ids_api_cli_idempotency_withdraw_and_supersede (test_collab.CollaborationTests.test_dialogue_question_ids_api_cli_idempotency_withdraw_and_supersede) ... ok
test_different_cli_principal_cannot_inspect_control_or_release (test_collab.CollaborationTests.test_different_cli_principal_cannot_inspect_control_or_release) ... ok
test_fake_transport_online_question_intervention_and_close (test_collab.CollaborationTests.test_fake_transport_online_question_intervention_and_close) ... ok
test_fresh_connection_can_inspect_and_explicitly_continue_settled_task (test_collab.CollaborationTests.test_fresh_connection_can_inspect_and_explicitly_continue_settled_task) ... ok
test_fresh_connection_cannot_touch_or_abandon_live_runner (test_collab.CollaborationTests.test_fresh_connection_cannot_touch_or_abandon_live_runner) ... ok
test_hermes_can_use_generic_endpoint_without_native_injection (test_collab.CollaborationTests.test_hermes_can_use_generic_endpoint_without_native_injection) ... ok
test_intervention_cancels_then_wait_resumes_same_session_once (test_collab.CollaborationTests.test_intervention_cancels_then_wait_resumes_same_session_once) ... ok
test_intervention_dispatch_failure_marks_target_unknown_without_retry (test_collab.CollaborationTests.test_intervention_dispatch_failure_marks_target_unknown_without_retry) ... ok
test_invalid_execution_paths_are_rejected_before_launch (test_collab.CollaborationTests.test_invalid_execution_paths_are_rejected_before_launch) ... ok
test_json_cli_dispatches_all_actions_without_external_processes (test_collab.CollaborationTests.test_json_cli_dispatches_all_actions_without_external_processes) ... ok
test_new_tasks_without_budget_remain_cancellable_and_legacy_budgets_survive (test_collab.CollaborationTests.test_new_tasks_without_budget_remain_cancellable_and_legacy_budgets_survive) ... ok
test_question_ids_validation_rejections_and_raw_whitespace_preservation (test_collab.CollaborationTests.test_question_ids_validation_rejections_and_raw_whitespace_preservation) ... ok
test_queued_intervention_preserves_first_turn_and_unknown_is_not_replayed (test_collab.CollaborationTests.test_queued_intervention_preserves_first_turn_and_unknown_is_not_replayed) ... ok
test_recovery_status_readonly_and_missing_db_never_initializes (test_collab.CollaborationTests.test_recovery_status_readonly_and_missing_db_never_initializes) ... ok
test_release_only_abandons_dead_waiting_writer_without_pending_question (test_collab.CollaborationTests.test_release_only_abandons_dead_waiting_writer_without_pending_question) ... ok
test_release_only_refuses_waiting_task_with_answerable_question (test_collab.CollaborationTests.test_release_only_refuses_waiting_task_with_answerable_question) ... ok
test_reply_question_ids_api_cli_partial_merge_and_clear_timeout (test_collab.CollaborationTests.test_reply_question_ids_api_cli_partial_merge_and_clear_timeout) ... ok
test_reply_requires_pending_question_and_resumes_only_after_all_answers (test_collab.CollaborationTests.test_reply_requires_pending_question_and_resumes_only_after_all_answers) ... ok
test_resuming_writer_checks_other_client_and_all_mutators_enforce_owner (test_collab.CollaborationTests.test_resuming_writer_checks_other_client_and_all_mutators_enforce_owner) ... ok
test_standalone_group_origin_context_runtime_links_and_isolation (test_collab.CollaborationTests.test_standalone_group_origin_context_runtime_links_and_isolation) ... ok
test_start_status_events_and_owner_isolation (test_collab.CollaborationTests.test_start_status_events_and_owner_isolation) ... ok
test_wait_cursor_and_five_second_cap (test_collab.CollaborationTests.test_wait_cursor_and_five_second_cap) ... ok
test_wait_does_not_block_behind_sqlite_writer (test_collab.CollaborationTests.test_wait_does_not_block_behind_sqlite_writer) ... ok
test_worker_launch_failure_is_explicit_not_stuck_queued (test_collab.CollaborationTests.test_worker_launch_failure_is_explicit_not_stuck_queued) ... ok
test_a_model_selection_error_keeps_its_reason (test_collab.PublicErrorMessageTests.test_a_model_selection_error_keeps_its_reason) ... ok
test_a_path_inside_a_rejection_is_scrubbed (test_collab.PublicErrorMessageTests.test_a_path_inside_a_rejection_is_scrubbed) ... ok
test_a_refused_transition_keeps_its_reason (test_collab.PublicErrorMessageTests.test_a_refused_transition_keeps_its_reason) ... ok
test_a_rejected_argument_keeps_its_reason (test_collab.PublicErrorMessageTests.test_a_rejected_argument_keeps_its_reason) ... ok
test_an_io_failure_is_replaced_entirely (test_collab.PublicErrorMessageTests.test_an_io_failure_is_replaced_entirely) ... ok
test_the_generic_message_still_points_at_the_task (test_collab.PublicErrorMessageTests.test_the_generic_message_still_points_at_the_task) ... ok
test_scope_binds_polling_and_deadline_then_restores (test_collab.RequestScopeTests.test_scope_binds_polling_and_deadline_then_restores) ... ok
test_scope_caps_the_deadline_at_five_seconds (test_collab.RequestScopeTests.test_scope_caps_the_deadline_at_five_seconds) ... ok
test_scope_restores_after_the_body_raises (test_collab.RequestScopeTests.test_scope_restores_after_the_body_raises) ... ok
test_scope_without_polling_sets_no_deadline (test_collab.RequestScopeTests.test_scope_without_polling_sets_no_deadline) ... ok

----------------------------------------------------------------------
Ran 47 tests in 11.206s

OK
```

</details>

<details>
<summary>test_omp_bridge：完整输出</summary>

```text
$ python3 -m unittest -b -v test_omp_bridge
test_cli_and_omp_receipts_hide_nested_identity_on_success_failure_and_retry (test_omp_bridge.CloseReceiptPrivacyTests.test_cli_and_omp_receipts_hide_nested_identity_on_success_failure_and_retry) ... ok
test_ansi_and_control_split_private_tokens_never_reassemble_in_public_context (test_omp_bridge.GroupAndOriginContextPrivacyTests.test_ansi_and_control_split_private_tokens_never_reassemble_in_public_context) ... ok
test_host_context_group_runtime_links_and_privacy_scrubbing (test_omp_bridge.GroupAndOriginContextPrivacyTests.test_host_context_group_runtime_links_and_privacy_scrubbing) ... ok
test_dialogue_queues_on_bound_owner_without_cancel_or_relaunch (test_omp_bridge.HostBridgeTests.test_dialogue_queues_on_bound_owner_without_cancel_or_relaunch) ... ok
test_distinct_valid_host_binding_cannot_control_other_task_or_bypass_writer (test_omp_bridge.HostBridgeTests.test_distinct_valid_host_binding_cannot_control_other_task_or_bypass_writer) ... ok
test_json_bridge_routes_teamwork_without_swarm_substitution (test_omp_bridge.HostBridgeTests.test_json_bridge_routes_teamwork_without_swarm_substitution) ... ok
test_model_limits_rejected_but_legacy_budget_can_be_cleared (test_omp_bridge.HostBridgeTests.test_model_limits_rejected_but_legacy_budget_can_be_cleared) ... ok
test_native_binding_rejects_other_session_and_model_origin (test_omp_bridge.HostBridgeTests.test_native_binding_rejects_other_session_and_model_origin) ... ok
test_omp_shorthand_resolves_and_rejects_before_launch (test_omp_bridge.HostBridgeTests.test_omp_shorthand_resolves_and_rejects_before_launch) ... ok
test_one_shot_wait_locked_initialization_is_busy_and_preserves_task (test_omp_bridge.HostBridgeTests.test_one_shot_wait_locked_initialization_is_busy_and_preserves_task) ... ok
test_progress_question_cancel_resume_keep_exact_task_and_cursor (test_omp_bridge.HostBridgeTests.test_progress_question_cancel_resume_keep_exact_task_and_cursor) ... ok
test_observe_subprocess_requires_valid_host_and_never_writes_existing_db (test_omp_bridge.OmpReadOnlyAndRecoveryStatusTests.test_observe_subprocess_requires_valid_host_and_never_writes_existing_db) ... ok
test_readonly_bridge_and_main_do_not_initialize_missing_db (test_omp_bridge.OmpReadOnlyAndRecoveryStatusTests.test_readonly_bridge_and_main_do_not_initialize_missing_db) ... ok
test_recovery_status_audited_diagnostic_readonly_and_owned_flag (test_omp_bridge.OmpReadOnlyAndRecoveryStatusTests.test_recovery_status_audited_diagnostic_readonly_and_owned_flag) ... ok
test_blocker_interaction_seq_forwarding_validation_and_idempotency (test_omp_bridge.QuestionIdsSeamTests.test_blocker_interaction_seq_forwarding_validation_and_idempotency) ... ok
test_dialogue_question_ids_raw_bytes_idempotency_supersede_and_withdraw (test_omp_bridge.QuestionIdsSeamTests.test_dialogue_question_ids_raw_bytes_idempotency_supersede_and_withdraw) ... ok
test_question_ids_validation_and_rejection_across_actions (test_omp_bridge.QuestionIdsSeamTests.test_question_ids_validation_and_rejection_across_actions) ... ok
test_reply_question_ids_subset_d4_merge_single_count_clear_timeout_and_idempotency (test_omp_bridge.QuestionIdsSeamTests.test_reply_question_ids_subset_d4_merge_single_count_clear_timeout_and_idempotency) ... ok
test_bridge_uses_the_public_scope_instead_of_collab_privates (test_omp_bridge.SeamBoundaryTests.test_bridge_uses_the_public_scope_instead_of_collab_privates) ... ok

----------------------------------------------------------------------
Ran 19 tests in 2.749s

OK
```

</details>

<details>
<summary>test_contract_parity：完整输出</summary>

```text
$ python3 -m unittest -b -v test_contract_parity
test_agy_modes_have_one_declaration (test_contract_parity.AgyModeSetTests.test_agy_modes_have_one_declaration) ... ok
test_dynamic_mode_does_not_import_the_native_module (test_contract_parity.AgyReplaySeamTests.test_dynamic_mode_does_not_import_the_native_module) ... ok
test_replay_helpers_are_declared_only_in_the_replay_leaf (test_contract_parity.AgyReplaySeamTests.test_replay_helpers_are_declared_only_in_the_replay_leaf) ... ok
test_predicate_is_defined_once (test_contract_parity.AnswerLinePredicateTests.test_predicate_is_defined_once) ... ok
test_agy_does_not_reach_into_the_routing_table (test_contract_parity.BackendRoutingOwnershipTests.test_agy_does_not_reach_into_the_routing_table) ... ok
test_agy_rejects_oar_work_it_did_not_launch (test_contract_parity.BackendRoutingOwnershipTests.test_agy_rejects_oar_work_it_did_not_launch) ... ok
test_runner_forwards_the_task_backend_to_the_routing_table (test_contract_parity.BackendRoutingOwnershipTests.test_runner_forwards_the_task_backend_to_the_routing_table) ... ok
test_bridge_only_sends_fields_the_extension_knows (test_contract_parity.ContractParityTests.test_bridge_only_sends_fields_the_extension_knows) ... ok
test_documented_relative_links_resolve (test_contract_parity.ContractParityTests.test_documented_relative_links_resolve) ... ok
test_extension_never_claims_actions_the_plugin_lacks (test_contract_parity.ContractParityTests.test_extension_never_claims_actions_the_plugin_lacks) ... ok
test_plugin_and_bridge_actions_differ_only_where_documented (test_contract_parity.ContractParityTests.test_plugin_and_bridge_actions_differ_only_where_documented) ... ok
test_security_guidance_does_not_restate_stale_approval_defaults (test_contract_parity.ContractParityTests.test_security_guidance_does_not_restate_stale_approval_defaults) ... ok
test_finalizing_operations_have_one_declaration (test_contract_parity.FinalizingOperationSetTests.test_finalizing_operations_have_one_declaration) ... ok
test_no_product_module_hardcodes_a_metadata_version (test_contract_parity.MetadataVersionSourceTests.test_no_product_module_hardcodes_a_metadata_version) ... ok
test_only_the_leaf_opens_state_db (test_contract_parity.MetadataVersionSourceTests.test_only_the_leaf_opens_state_db) ... ok
test_the_leaf_covers_every_version_in_use (test_contract_parity.MetadataVersionSourceTests.test_the_leaf_covers_every_version_in_use) ... ok
test_unreached_permission_states_have_one_declaration (test_contract_parity.PermissionStateSetTests.test_unreached_permission_states_have_one_declaration) ... ok
test_protocol_value_sets_have_one_declaration (test_contract_parity.ProtocolValueSetTests.test_protocol_value_sets_have_one_declaration) ... ok
test_the_set_is_declared_once_and_reused (test_contract_parity.ReadOnlyActionSourceTests.test_the_set_is_declared_once_and_reused) ... ok
test_settled_states_have_one_declaration (test_contract_parity.SettledStateSetTests.test_settled_states_have_one_declaration) ... ok
test_active_states_are_declared_once (test_contract_parity.SharedStateSetTests.test_active_states_are_declared_once) ... ok

----------------------------------------------------------------------
Ran 21 tests in 0.216s

OK
```

</details>

<details>
<summary>首次并行 AGY 分片 02：失败输出（不计为 GREEN）</summary>

```text
$ python3 -m unittest -b -v test_agy_native_owner.NativeOwnerTests.test_cancel_before_native_creation_can_close_without_backend_control test_agy_native_owner.NativeOwnerTests.test_cancel_unknown_closes_stdio_without_process_signals test_agy_native_owner.NativeOwnerTests.test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load test_agy_native_owner.NativeOwnerTests.test_completed_native_successor_creates_fresh_session_after_unload
test_cancel_before_native_creation_can_close_without_backend_control (test_agy_native_owner.NativeOwnerTests.test_cancel_before_native_creation_can_close_without_backend_control) ... ok
test_cancel_unknown_closes_stdio_without_process_signals (test_agy_native_owner.NativeOwnerTests.test_cancel_unknown_closes_stdio_without_process_signals) ... ok
test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load (test_agy_native_owner.NativeOwnerTests.test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load) ... 
  test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load (test_agy_native_owner.NativeOwnerTests.test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load) (phase='dialogue') ... FAIL
test_completed_native_successor_creates_fresh_session_after_unload (test_agy_native_owner.NativeOwnerTests.test_completed_native_successor_creates_fresh_session_after_unload) ... ok

======================================================================
FAIL: test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load (test_agy_native_owner.NativeOwnerTests.test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load) (phase='dialogue')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-674944f9/test_agy_native_owner.py", line 814, in test_complete_fatal_suppresses_review_in_foreground_dialogue_and_load
    self.assertTrue((root/('waiting-'+gate)).exists())
    ~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
AssertionError: False is not true

----------------------------------------------------------------------
Ran 4 tests in 14.003s

FAILED (failures=1)
```

</details>

额外通过 19 项：Dynamic 权限/对话、Hermes 轮转连续性和 `test_ledger`。

```text
...................
----------------------------------------------------------------------
Ran 19 tests in 32.282s

OK
```

### 与已装基线字节对比（临时测试数据库）

用编辑前文件一致的已装基线模块对照模拟 `status`、含 closed 的 `list`、以及 `close`。

```text
status: legacy and detail=full match (5219 bytes)
list: legacy and detail=full match (7942 bytes)
close: legacy and detail=full match (5441 bytes)
```

### 最终离线容量输出

```text
rows 82 states {'cancelled': 2, 'closed': 63, 'completed': 17}
legacy_closed_task_bytes 391352
full/all: sum_task_bytes=598395 max_task_bytes=26326 sum_status_bytes=686541 max_status_bytes=27409 list_response_bytes=684926
compact/all: sum_task_bytes=142076 max_task_bytes=2710 sum_status_bytes=230222 max_status_bytes=3968 list_response_bytes=228607
compact/default-list: sum_task_bytes=38143 max_task_bytes=2697 sum_status_bytes=59164 max_status_bytes=3968 list_response_bytes=58809
default_list_response_reduction=91.4138%
default_list_task_sum_reduction=93.6258%
```
