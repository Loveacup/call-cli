# REPORT-TESTDET：`test_native_continuity_fp.py` 确定性测试替换报告

- **基线提交**：`main@2ae89e3`（`2ae89e3414cd8e0e7802ea151efa3eff943e4366`，隔离工作树 `/Users/alexcai/code/call-cli-wt-014724e8`，分支 `call/014724e8`）
- **改动范围**：仅修改 [`test_native_continuity_fp.py`](test_native_continuity_fp.py) 与新增本报告 [`REPORT-TESTDET.md`](REPORT-TESTDET.md)；[`agy_native.py`](agy_native.py) **零修改**（`git diff agy_native.py` 为空）；未提交、未推送、未部署、未改动无关文件。

---

## 1. 5 处墙钟断言与辅助实现映射表

本次保留 1–602 行行号不变，将 `_spy_owner_request`（[`test_native_continuity_fp.py:854-881`](test_native_continuity_fp.py#L854-L881)）与 `_spy_native_owner_request`（[`test_native_continuity_fp.py:883-906`](test_native_continuity_fp.py#L883-L906)）置于 `NativeContinuityFPTests` 类末尾，将 `_StepFeedSelector`（[`test_native_continuity_fp.py:909-929`](test_native_continuity_fp.py#L909-L929)）置于模块级 `if __name__ == '__main__':`（`:932`）之前，并将 `test_pipe_ensure_command_advertised_reuses_request_loop` 的子用例 `(a)-(f)` 包入 `with self.subTest(case=...):`，同时确保 `(d)` 未改动的 `threading.Timer` 留在 `:648`（严格在 `:650` 之前）。

| 基线位置（改动前） | 对应 `ensure_command_advertised`（[`agy_native.py:405-423`](agy_native.py#L405-L423)）契约 | 确定性替换实现（[`test_native_continuity_fp.py`](test_native_continuity_fp.py) 现行号） | 击杀突变体与确定性失败证据 |
|---|---|---|---|
| `:609`（单元测试 `(a)` `assertLess(time.monotonic() - t0, 0.1)`） | `native_command in self.available_commands` 时立即返回 `True`（`:406-407`），**零 `owner.request` 调用** | `:603-612`（`case='immediate_hit'`）：用 `_spy_owner_request(owner)` 记录调用并断言 `self.assertEqual(calls, [])`（`:610`） | **Mutant 1**（删除 `agy_native.py:406-407`）→ `calls` 出现 1 次 `stop_on_advertise=True` 调用，`immediate_hit` 在 `:610` 确定性 `FAIL` |
| `:633`（单元测试 `(c)` `assertLess(elapsed, 0.6)`） | `commands_advertised_count > 0` 时跳过 `cold_timeout`（`:410`），仅发 1 次 `settle_timeout=0.15` 无 `stop_on_advertise` 观察请求（`:419-422`） | `:626-642`（`case='already_advertised_missing'`）：用 `_spy_owner_request(owner)` 断言 `len(calls) == 1`（`:635`）、`method is None`、`params == {'command': 'swarm'}`、`timeout == 0.15`、`adv_before == 1`、`commands_advertised_count == 1` | **Mutant 2**（`agy_native.py:410` 改为 `if True:`）→ 进入冷等待后产生 2 次请求，`already_advertised_missing` 在 `:635` 确定性 `FAIL`（`2 != 1`） |
| `:662` 与 `:653-661`（单元测试 `(e)` 双 `threading.Timer` + `assertLess(elapsed, 0.8)`） | 第 1 批广告以 `stop_on_advertise=True, initial_advertised_count=0` 提前退出冷等待（`adv: 0->1`）；第 2 批在 `settle` 调用中被捕获（`adv: 1->2`） | `:657-695`（`case='two_batch_split'`）：移除双 `threading.Timer` 与墙钟断言，改用 `_StepFeedSelector` 按次序 `select()` 写入并 `flush()` `['other']` 与 `['other', 'swarm']`，配合 `_spy_owner_request(owner, step_poller=step_poller)` 断言 `len(calls) == 2`（`:668`）及 `calls[0]`/`calls[1]` 的 `params`/`timeout`/`adv_before`/`adv_after`/`select_calls` 精确契约 | **Mutant 3**（`agy_native.py:414` 改为 `stop_on_advertise=False`）→ 第 1 次调用吞掉两批广播、`calls` 只有 1 次，`two_batch_split` 在 `:668` 确定性 `FAIL`（`1 != 2`） |
| `:765`（E2E `missing_other` / `missing_empty` `assertLess(elapsed, 2.0)`） | `session/new` 已带 `available_commands_update`（`commands_advertised_count == 1`）时跳过 `cold_timeout=6.0`，仅发起 1 次 `settle_timeout=0.2` 观察请求 | `:785-811`：`COMMAND_ADVERTISE_COLD_TIMEOUT` 补丁改为 `6.0`（`:787`），在 `fixture_workspace(...)` 外层套 `_spy_native_owner_request()`（`:789-793`），断言 `'session/new'` 在 `methods` 中，且过滤后的 `cap_calls` 满足 `len(cap_calls) == 1`（`:798`）、`params == {'command': 'swarm'}`、`timeout == 0.2`、`adv_before == 1` | **Mutant 2**（`agy_native.py:410` 改为 `if True:`）→ `missing_other` 与 `missing_empty` 均产生 2 次 `cap_calls`，在 `:798` 确定性 `FAIL`（`2 != 1`） |
| `:790`（E2E `reused_cache_hit` `assertLess(elapsed, 2.0)`） | 复用 `native_capabilities` 缓存的 `'swarm'` 时在 `:406-407` 短路返回 `True`，**零次** `NativeOwner.request(None, {'command': ...})` 等待 | `:815-833`：`COMMAND_ADVERTISE_COLD_TIMEOUT` 补丁改为 `6.0`（`:816`），在 `fixture_workspace(...)` 外层套 `_spy_native_owner_request()`（`:817-823`），断言 `'session/load'` 与 `'session/prompt'` 均已执行（`:827-828`）且 `cap_calls == []`（`:830`） | **Mutant 1**（删除 `agy_native.py:406-407`）→ 实际发起 1 次 `stop_on_advertise=True, timeout=6.0` 请求，`reused_cache_hit` 在 `:830` 确定性 `FAIL` |

---

## 2. 对参考方案（PLAN-V2.md §1.3 / §Slice 2）与假设的推翻与修正

对照源码（[`agy_native.py:240-265, 405-423`](agy_native.py#L240-L265)、[`fixtures/agy_native_agent.py:186-193, 929-930`](fixtures/agy_native_agent.py#L186-L193)）与实跑突变日志，对参考方案 `/Volumes/22335/projects/callcli-plan-v2/PLAN-V2.md`（§1.3 第 56–67 行、§Slice 2 第 162–193 行）及前置假设做出以下 4 项推翻与修正：

1. **修正 1（推翻 `PLAN-V2.md` §Slice 2 第 171、184 行“删除 `agy_native.py:406-407` 会使 `:790` 撞上 60s 冷超时并导致 `thread.join(5)` 超时失败”的断言）**：
   - `NativeOwner.request` 在主循环第 0 轮（进入 `self.poller.select` [`agy_native.py:261`](agy_native.py#L261) **之前**）即检查 [`agy_native.py:245-247`](agy_native.py#L245-L247)：`if params.get('command') in self.available_commands: return {}, updates`。
   - 当 `'swarm'` 已存在于 `owner.available_commands`（单元测试 `:609` 与 E2E `:790` `reused_cache_hit`）时，即使删除 `agy_native.py:406-407` 并落入 `self.request(None, dict(command=native_command, stop_on_advertise=True, initial_advertised_count=0), timeout=cold)`（`:412-416`），`request()` 仍会在微秒级于 `:246-247` 立即返回——**完全不会进入冷超时等待**。
   - 因此，不仅旧墙钟 `assertLess` 对该突变假绿，即便按 `PLAN-V2.md` 仅依赖 `60.0s` + `thread.join(5)` 也无法击杀它；真正击杀 Mutant 1 的是我们新增的调用契约 spy（`calls == []` / `cap_calls == []`，见下文 `mutant1_line406.log`）。

2. **修正 2（推翻 Prompt ⑤.2“仅删除 `agy_native.py:406-407` 即可让全部 5 处失败”的预期）**：
   - `agy_native.py:406-407` 只在 `native_command in self.available_commands` 时生效。而在 `:633`（`already_advertised_missing`）、`:662`（`two_batch_split`）与 `:765`（`missing_other`/`missing_empty`）三条路径中，调用 `ensure_command_advertised` 时 `'swarm'` 均**不在** `available_commands` 中，删除 `:406-407` 对这 3 处属于无影响改动（`mutant1_line406.log` 仅令 `reused_cache_hit` 与 `immediate_hit` 2 处失败）。
   - 为验证全部 5 处改造均可红可绿，本次拆分为 3 个精确突变体分别验证：
     - **Mutant 1**（删除 `agy_native.py:406-407`）→ 击杀 `:609`（`immediate_hit`）与 `:790`（`reused_cache_hit`）；
     - **Mutant 2**（将 `agy_native.py:410` `if getattr(self, 'commands_advertised_count', 0) == 0:` 改为 `if True:`）→ 击杀 `:633`（`already_advertised_missing`）与 `:765`（`missing_other` + `missing_empty`）。值得一提的是，旧墙钟 `assertLess` 对 Mutant 2 **同样假绿**——因为 `NativeOwner.request` 在 `:248-249` 检查 `stop_on_advertise and getattr(self, 'commands_advertised_count', 0) > initial_adv_count`（`1 > 0`）后也会在第 0 轮立刻退出，只有调用次数断言（`len(calls) == 1` / `len(cap_calls) == 1`）能揭露多余的冷等待请求；
     - **Mutant 3**（将 `agy_native.py:414` `stop_on_advertise=True` 改为 `stop_on_advertise=False`）→ 击杀 `:662`（`two_batch_split`）。

3. **修正 3（推翻 `PLAN-V2.md` §1.3 第 66 行及 §Slice 2 第 169–171、184 行设置 `COMMAND_ADVERTISE_COLD_TIMEOUT = 60.0` 的建议）**：
   - `ensure_command_advertised`（[`agy_native.py:412-416, 421`](agy_native.py#L412-L416)）调用 `self.request(...)` 时未传 `check_cancel`（默认 `None`）。而 [`test_native_continuity_fp.py:354-358`](test_native_continuity_fp.py#L354-L358) `fixture_workspace` 的 `finally` 块会在后台线程未结束时调用 `c.cancel(client, task['id'])`、`thread.join(5)` 并执行 `self.assertFalse(thread.is_alive())`。
   - 若把冷超时设为 `60.0s`，一旦出现真正阻塞在冷等待中的回归，后台线程无法响应 `c.cancel` 提前退出，导致 `finally` 的 `thread.join(5)` 再次超时并抛出掩盖原断言的第二条 `AssertionError`，且让线程/临时清理滞留约 50 秒。
   - 本次将两处 `COMMAND_ADVERTISE_COLD_TIMEOUT` 补丁设为 **`6.0`**（满足 `5.0 < 6.0 < 10.0`）：既能在阻塞回归时让测试体的 `thread.join(5)` 确定性看到 `thread.is_alive() == True`，又能使 `finally` 内的 5s `join` 预算在 6.0s 总窗口内干净收尾。

4. **修正 4（实证回应 Prompt ⑥.3 关于 `:765` 确定性的疑虑）**：
   - 在 [`fixtures/agy_native_agent.py:186-202`](fixtures/agy_native_agent.py#L186-L202) 处理 `session/new` 时，`_apply_test_cmd_hook('new')`（`:127-147`）针对 `missing_other` / `missing_empty` 调用 `_emit_cmd_update(...)`（`:105-116`，经 `:64` `print(..., flush=True)` 发送 `available_commands_update`），发生在 [`fixtures/agy_native_agent.py:929-930`](fixtures/agy_native_agent.py#L929-L930) 发送并刷新 `session/new` JSON-RPC `result` **之前**。
   - [`agy_native.py:530`](agy_native.py#L530) 的 `NativeOwner.new()` 在同一条 `proc.stdout` FIFO 管道上按行顺序解析帧（`:271, 291-294, 342-371`），因此 `available_commands_update` 必定先于 `session/new` 的 `result` 返回前被处理完毕，`commands_advertised_count == 1` 在调用 `ensure_command_advertised`（`:1563`）前即已确定成立。`:765` 不存在异步竞态，已做确定性契约替换（未保留墙钟断言）。

---

## 3. 静态门禁结果

由 `@author` 与独立 `@verifier` 分别核验一致：

```text
$ git rev-parse --short HEAD
2ae89e3

$ git status -sb
## call/014724e8
 M test_native_continuity_fp.py

$ rg -n 'assertLess\(.*(elapsed|monotonic)' test_native_continuity_fp.py
(exit code 1 — 0 matches)

$ rg -n 'threading\.Timer' test_native_continuity_fp.py
648:                timer = threading.Timer(0.12, lambda: emit(writer, ['swarm']))
(exit code 0 — 仅 case (d) :648，lines 650-666 与 case (e) 均为 0 匹配)

$ git diff agy_native.py
(exit code 0 — empty)
```

---

## 4. 突变测试与还原绿灯原始输出（Verbatim）

独立 `@verifier` 按“单次注入一个突变体 → 实跑 → 立即 `git checkout -- agy_native.py` 还原并确认 `git diff agy_native.py` 为空”执行并保存原始日志：

### 4.1 Mutant 1（删除 `agy_native.py:406-407`）

来源：`/Users/alexcai/.gemini/antigravity-cli/brain/6f1d12dc-1c59-4274-9840-868e7cc737a7/scratch/mutant1_line406.log`

```text
$ git diff -U1 agy_native.py
diff --git a/agy_native.py b/agy_native.py
index 6044e2b..4b98068 100644
--- a/agy_native.py
+++ b/agy_native.py
@@ -405,4 +405,2 @@ class NativeOwner:
     def ensure_command_advertised(self, native_command, *, cold_timeout=None, settle_timeout=None):
-        if native_command in self.available_commands:
-            return True
         cold = COMMAND_ADVERTISE_COLD_TIMEOUT if cold_timeout is None else cold_timeout
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_native_continuity_fp
test_e2e_delayed_command_advertisement_over_1s_succeeds (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_delayed_command_advertisement_over_1s_succeeds) ... ok
test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles) ... ok
test_e2e_model_selection_refresh_adds_or_removes_command (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_model_selection_refresh_adds_or_removes_command) ... ok
test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles) ... ok
test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) ... 
  test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='reused_cache_hit') ... FAIL
test_long_launch_ack_over_1200_vs_long_final_deliverable_unit (test_native_continuity_fp.NativeContinuityFPTests.test_long_launch_ack_over_1200_vs_long_final_deliverable_unit) ... ok
test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) ... 
  test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='immediate_hit') ... FAIL
test_swarm_wait_unit_distinguishes_waiting_from_final_delivery (test_native_continuity_fp.NativeContinuityFPTests.test_swarm_wait_unit_distinguishes_waiting_from_final_delivery) ... ok

======================================================================
FAIL: test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='reused_cache_hit')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 830, in test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache
    self.assertEqual(cap_calls, [])
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^
AssertionError: Lists differ: [{'method': None, 'params': {'command': 's[110 chars]: 0}] != []

First list contains 1 additional elements.
First extra element 0:
{'method': None, 'params': {'command': 'swarm', 'stop_on_advertise': True, 'initial_advertised_count': 0}, 'timeout': 6.0, 'adv_before': 0, 'adv_after': 0}

+ []
- [{'adv_after': 0,
-   'adv_before': 0,
-   'method': None,
-   'params': {'command': 'swarm',
-              'initial_advertised_count': 0,
-              'stop_on_advertise': True},
-   'timeout': 6.0}]

======================================================================
FAIL: test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='immediate_hit')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 610, in test_pipe_ensure_command_advertised_reuses_request_loop
    self.assertEqual(calls, [])
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^
AssertionError: Lists differ: [{'method': None, 'params': {'command': 's[110 chars]: 0}] != []

First list contains 1 additional elements.
First extra element 0:
{'method': None, 'params': {'command': 'swarm', 'stop_on_advertise': True, 'initial_advertised_count': 0}, 'timeout': 1.0, 'adv_before': 0, 'adv_after': 0}

+ []
- [{'adv_after': 0,
-   'adv_before': 0,
-   'method': None,
-   'params': {'command': 'swarm',
-              'initial_advertised_count': 0,
-              'stop_on_advertise': True},
-   'timeout': 1.0}]

----------------------------------------------------------------------
Ran 8 tests in 17.795s

FAILED (failures=2)
EXIT_CODE=1
```

### 4.2 Mutant 2（`agy_native.py:410` 跳过冷等待分支改为 `if True:`）

来源：`/Users/alexcai/.gemini/antigravity-cli/brain/6f1d12dc-1c59-4274-9840-868e7cc737a7/scratch/mutant2_line410.log`

```text
$ git diff -U1 agy_native.py
diff --git a/agy_native.py b/agy_native.py
index 6044e2b..e06ad85 100644
--- a/agy_native.py
+++ b/agy_native.py
@@ -409,3 +409,3 @@ class NativeOwner:
         settle = COMMAND_ADVERTISE_SETTLE_TIMEOUT if settle_timeout is None else settle_timeout
-        if getattr(self, 'commands_advertised_count', 0) == 0:
+        if True:
             if cold > 0:
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_native_continuity_fp
test_e2e_delayed_command_advertisement_over_1s_succeeds (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_delayed_command_advertisement_over_1s_succeeds) ... ok
test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles) ... ok
test_e2e_model_selection_refresh_adds_or_removes_command (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_model_selection_refresh_adds_or_removes_command) ... ok
test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles) ... ok
test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) ... 
  test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='missing_other') ... FAIL
  test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='missing_empty') ... FAIL
test_long_launch_ack_over_1200_vs_long_final_deliverable_unit (test_native_continuity_fp.NativeContinuityFPTests.test_long_launch_ack_over_1200_vs_long_final_deliverable_unit) ... ok
test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) ... 
  test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='already_advertised_missing') ... FAIL
test_swarm_wait_unit_distinguishes_waiting_from_final_delivery (test_native_continuity_fp.NativeContinuityFPTests.test_swarm_wait_unit_distinguishes_waiting_from_final_delivery) ... ok

======================================================================
FAIL: test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='missing_other')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 798, in test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache
    self.assertEqual(len(cap_calls), 1)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 2 != 1

======================================================================
FAIL: test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) (case='missing_empty')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 798, in test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache
    self.assertEqual(len(cap_calls), 1)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^^^^
AssertionError: 2 != 1

======================================================================
FAIL: test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='already_advertised_missing')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 635, in test_pipe_ensure_command_advertised_reuses_request_loop
    self.assertEqual(len(calls), 1)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^
AssertionError: 2 != 1

----------------------------------------------------------------------
Ran 8 tests in 17.585s

FAILED (failures=3)
EXIT_CODE=1
```

### 4.3 Mutant 3（`agy_native.py:414` `stop_on_advertise=False`）

来源：`/Users/alexcai/.gemini/antigravity-cli/brain/6f1d12dc-1c59-4274-9840-868e7cc737a7/scratch/mutant3_line414.log`

```text
$ git diff -U1 agy_native.py
diff --git a/agy_native.py b/agy_native.py
index 6044e2b..95e3877 100644
--- a/agy_native.py
+++ b/agy_native.py
@@ -413,3 +413,3 @@ class NativeOwner:
                     None,
-                    dict(command=native_command, stop_on_advertise=True, initial_advertised_count=0),
+                    dict(command=native_command, stop_on_advertise=False, initial_advertised_count=0),
                     timeout=cold,
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_native_continuity_fp
test_e2e_delayed_command_advertisement_over_1s_succeeds (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_delayed_command_advertisement_over_1s_succeeds) ... ok
test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles) ... ok
test_e2e_model_selection_refresh_adds_or_removes_command (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_model_selection_refresh_adds_or_removes_command) ... ok
test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles) ... ok
test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) ... ok
test_long_launch_ack_over_1200_vs_long_final_deliverable_unit (test_native_continuity_fp.NativeContinuityFPTests.test_long_launch_ack_over_1200_vs_long_final_deliverable_unit) ... ok
test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) ... 
  test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='two_batch_split') ... FAIL
test_swarm_wait_unit_distinguishes_waiting_from_final_delivery (test_native_continuity_fp.NativeContinuityFPTests.test_swarm_wait_unit_distinguishes_waiting_from_final_delivery) ... ok

======================================================================
FAIL: test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) (case='two_batch_split')
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/Users/alexcai/code/call-cli-wt-014724e8/test_native_continuity_fp.py", line 668, in test_pipe_ensure_command_advertised_reuses_request_loop
    self.assertEqual(len(calls), 2)
    ~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^
AssertionError: 1 != 2

----------------------------------------------------------------------
Ran 8 tests in 19.781s

FAILED (failures=1)
EXIT_CODE=1
```

### 4.4 还原 `agy_native.py` 后的绿灯运行

来源：`/Users/alexcai/.gemini/antigravity-cli/brain/6f1d12dc-1c59-4274-9840-868e7cc737a7/scratch/restored_green.log`

```text
$ git diff agy_native.py
DIFF_EXIT=0
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest -v test_native_continuity_fp
test_e2e_delayed_command_advertisement_over_1s_succeeds (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_delayed_command_advertisement_over_1s_succeeds) ... ok
test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_long_over_1200_launch_ack_holds_while_long_final_settles) ... ok
test_e2e_model_selection_refresh_adds_or_removes_command (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_model_selection_refresh_adds_or_removes_command) ... ok
test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_swarm_wait_waiting_holds_then_completes_while_same_turn_final_settles) ... ok
test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache (test_native_continuity_fp.NativeContinuityFPTests.test_e2e_timeout_unreceived_vs_advertised_missing_and_reused_cache) ... ok
test_long_launch_ack_over_1200_vs_long_final_deliverable_unit (test_native_continuity_fp.NativeContinuityFPTests.test_long_launch_ack_over_1200_vs_long_final_deliverable_unit) ... ok
test_pipe_ensure_command_advertised_reuses_request_loop (test_native_continuity_fp.NativeContinuityFPTests.test_pipe_ensure_command_advertised_reuses_request_loop) ... ok
test_swarm_wait_unit_distinguishes_waiting_from_final_delivery (test_native_continuity_fp.NativeContinuityFPTests.test_swarm_wait_unit_distinguishes_waiting_from_final_delivery) ... ok

----------------------------------------------------------------------
Ran 8 tests in 17.767s

OK
EXIT_CODE=0
```

---

## 5. 连续 3 次全模块复跑结果（Counts & Timings + 原始输出）

| 轮次 | 用例数 | 结果 | `unittest` 耗时 | 进程墙钟耗时 | 退出码 |
|---|---:|---|---:|---:|---:|
| Run 1/3 | 8 | `OK` | `17.825s` | `17.960s` | `0` |
| Run 2/3 | 8 | `OK` | `17.345s` | `17.521s` | `0` |
| Run 3/3 | 8 | `OK` | `18.216s` | `18.446s` | `0` |

来源：`/Users/alexcai/.gemini/antigravity-cli/brain/6f1d12dc-1c59-4274-9840-868e7cc737a7/scratch/triple_run.log`

```text
=== RUN 1/3 ===
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest test_native_continuity_fp
........
----------------------------------------------------------------------
Ran 8 tests in 17.825s

OK
RUN=1 EXIT_CODE=0 WALL_TIME=17.960s
=== RUN 2/3 ===
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest test_native_continuity_fp
........
----------------------------------------------------------------------
Ran 8 tests in 17.345s

OK
RUN=2 EXIT_CODE=0 WALL_TIME=17.521s
=== RUN 3/3 ===
$ PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest test_native_continuity_fp
........
----------------------------------------------------------------------
Ran 8 tests in 18.216s

OK
RUN=3 EXIT_CODE=0 WALL_TIME=18.446s
```
