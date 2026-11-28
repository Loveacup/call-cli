# Call CLI 独立复审台账（Round 1：测试隔离候选提交 `9d3050d` + `b26d3b3` + 预留 `ONS` 合并审阅位）

本台账记录与 `architecture/ocs` 架构重设计并行的外部/独立分支提交复审结果（第 1 节 `9d3050d`、第 2 节 `b26d3b3` 与第 3 节固定 `ONS` 预留槽位），供后续与固定 `ONS` 提交**合并进入首批（Round 1）审阅**。所有复审结论均基于独立只读检出核验与干净沙盒实跑证据，**不改写**被审提交，亦**不提前合入** `architecture/ocs`。

> **相关文档**：[ARCHITECTURE.md](../ARCHITECTURE.md) · [progress.md](progress.md) · [backlog.md](backlog.md) · [file-inventory.md](file-inventory.md) · [dependencies-and-flows.md](dependencies-and-flows.md) · [VERIFICATION.md](../../VERIFICATION.md) · [CONTRIBUTING.md](../../CONTRIBUTING.md)

---

## Round 1 总览索引

| 批次序号 | 审查对象 | 所在分支 / 基线 | 当前状态（`architecture/ocs` 合入与否） | 独立复审结论 | 关键实测摘要 |
| --- | --- | --- | --- | --- | --- |
| **1.1** | `9d3050d718b56da03b700510a75a27beab1e5842`（`9d3050d`） | `architecture/test-isolation`（父提交 `b4bcca2`） | **未合入 `architecture/ocs`**（`git merge-base --is-ancestor 9d3050d718b56da03b700510a75a27beab1e5842 HEAD` 返回非零） | **通过（PASS，零阻断项，可纳入首批与 `ONS` 合并审阅）** | `test_shared_prompt.cjs:185,485` 改用 `os.tmpdir()`；空 `HOME` + 空 `TMPDIR` 孤立沙盒实测 `25/25 pass, 0 fail, 0 skip`（exit `0`），`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0` |
| **1.2** | `b26d3b3775abfb5381499d6fac96e008634303f9`（`b26d3b3`） | `architecture/test-isolation`（父提交 `9d3050d`） | **未合入 `architecture/ocs`**（`git merge-base --is-ancestor b26d3b3775abfb5381499d6fac96e008634303f9 HEAD` 返回非零） | **通过（PASS，零阻断项，可纳入首批与 `ONS` 合并审阅）** | `test_runner.py:34`、`test_updates.py:62` 改用 `tempfile.TemporaryDirectory()`；OCS `/tmp` 沙盒实测 `Ran 6 tests in 3.164s, OK`（`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0`）；全新干净 `HOME`/`TMPDIR` 全量 Python 实测 `Ran 680 tests in 852.386s, OK (skipped=18)`（exit `0`）+ Node `123 tests, 121 pass, 2 skipped`（exit `0`） |
| **1.3** | 固定 `ONS` 提交（预留槽位） | 待定（`ONS` 独立分支/固定提交） | **尚未提交 / 待审** | **待审（Reserved Slot）** | 预留用于即将到来的固定 `ONS` 提交独立架构复审，届时与 `1.1`（`9d3050d`）、`1.2`（`b26d3b3`）合并完成 Round 1 审阅 |

> **干净 `HOME` 全量基线口径声明（原版 `b4bcca2` vs 未合入 `b26d3b3`）**：在未预建 `$HOME/.hermes/cache/scratch` 的裸干净 `HOME`/`TMPDIR` 下，**未改动原版 `b4bcca2`** 的 Python `unittest discover -v` 报 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次）、Node `test_shared_prompt.cjs:185,485` 报 **2** 项失败（仅在预建该目录后 Node 为 `121 pass / 0 fail / 2 skip`），**绝不记作原版 `b4bcca2` 原样全绿**；而**含 `9d3050d` 的固定隔离提交 `b26d3b3`**（位于 `architecture/test-isolation`，尚未合入 `architecture/ocs`）在全新干净 `HOME`/`TMPDIR` 下全量 Python 实测 **`Ran 680 tests in 852.386s, OK (skipped=18)`（exit `0`）**（含 `test_review_findings.py:8,26` 继承导致的 `+40` 重复计数，对应 `640` 个唯一 AST 测试方法；`18` 项环境门控跳过不计为已执行），Node 全套实测 **`123 tests, 121 pass, 2 skipped`（exit `0`）**；详情见 [progress.md](progress.md)。

---

## 1. `9d3050d` 独立复审：`test: isolate shared prompt fixtures from the host profile`

### 1.1 提交元数据与合入边界

| 字段 | 核验值 |
| --- | --- |
| **完整 SHA / 短 SHA** | `9d3050d718b56da03b700510a75a27beab1e5842` / `9d3050d` |
| **所在分支** | `architecture/test-isolation` |
| **父提交（Parent）** | `b4bcca239e05ad0fa3e3ca6f18b2fa91f074da3e`（`b4bcca2`） |
| **提交标题** | `test: isolate shared prompt fixtures from the host profile` |
| **作者与时间** | `Alex Cai <119270534+Loveacup@users.noreply.github.com>` · `2026-11-28 15:41:31 +0800` |
| **变更统计（`git show --stat`）** | `test_shared_prompt.cjs \| 4 ++--`（`1 file changed, 2 insertions(+), 2 deletions(-)`） |
| **与 `architecture/ocs` 关系** | **显式未合入**：`architecture/ocs` 工作区未 checkout 或 merge `architecture/test-isolation`，`test_shared_prompt.cjs` 保持 `b4bcca2` 原貌 |
| **复审结论** | **通过（PASS，零阻断项，可纳入首批与 `ONS` 合并审阅）** |

### 1.2 精确 Diff（`git show 9d3050d718b56da03b700510a75a27beab1e5842`）

仅修改 `test_shared_prompt.cjs` 第 `185` 行与第 `485` 行，将两处硬编码在 `$HOME/.hermes/cache/scratch/` 下的临时根目录切换为 `os.tmpdir()`：

```diff
diff --git a/test_shared_prompt.cjs b/test_shared_prompt.cjs
index 72ec5ee..d88fac4 100644
--- a/test_shared_prompt.cjs
+++ b/test_shared_prompt.cjs
@@ -182,7 +182,7 @@ test('execution-device auth and policy reach native shared owner without leaking
 test('auth loader matches native global/project precedence and preserves literal credentials', async () => {
   const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
   const {loadAuth} = require('./shared-prompt.cjs');
-  const root = fs.mkdtempSync(path.join(os.homedir(), '.hermes/cache/scratch/shared-auth-'));
+  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'shared-auth-'));
   try {
     const home = path.join(root, 'home'), cwd = path.join(root, 'work');
     fs.mkdirSync(path.join(home, '.acpx'), {recursive: true}); fs.mkdirSync(cwd);
@@ -482,7 +482,7 @@ test('agentEnv sets allowed INITIAL_AGENT_MODE during runtime creation and resto

 test('resolveConfiguredAgentArgv merges configured executable/argv with native-skip flags without mutating config files', async () => {
   const fs = require('node:fs'), path = require('node:path'), os = require('node:os');
-  const root = fs.mkdtempSync(path.join(os.homedir(), '.hermes/cache/scratch/shared-argv-'));
+  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'shared-argv-'));
   try {
     const home = path.join(root, 'home'), cwd = path.join(root, 'work');
     fs.mkdirSync(path.join(home, '.acpx'), {recursive: true}); fs.mkdirSync(cwd);
```

全文件检索 `git show 9d3050d718b56da03b700510a75a27beab1e5842:test_shared_prompt.cjs` 确认：`os.homedir` 与 `.hermes/cache/scratch` 在 `test_shared_prompt.cjs` 内已彻底清零（仅留第 `185` 与 `485` 行两处 `os.tmpdir()` 调用）。

### 1.3 五维度独立核验分析

1. **宿主机配置文件与凭据隔离（Host Profile & Credential Isolation）**：
   - 两项测试——`auth loader matches native global/project precedence...`（调用 `loadAuth(cwd, home)` 于 `test_shared_prompt.cjs:192,197,199,201`）与 `resolveConfiguredAgentArgv merges configured executable/argv...`（调用 `resolveConfiguredAgentArgv('omp', ..., cwd, home)` 于 `test_shared_prompt.cjs:493,498`）——均显式构造 `home = path.join(root, 'home')` 与 `cwd = path.join(root, 'work')`，并传入 `shared-prompt.cjs:readAcpxConfigs(cwd, home)`（`shared-prompt.cjs:21-32`）。
   - 被测函数仅从传入的 `home/.acpx/config.json` 与 `cwd/.acpxrc.json` 读取合成测试配置，全程不接触真实 `os.homedir()` 或现役 `~/.acpx`；将 `root` 迁入 `os.tmpdir()` 后，彻底消除对宿主机 `~/.hermes/cache/scratch` 的目录预存在假设及任何 `$HOME` 写副作用。
2. **权限、`TMPDIR` 可移植性与无 `realpath` 陷阱（Permissions, `TMPDIR` Portability & No `realpath` Pitfall）**：
   - `fs.mkdtempSync(path.join(os.tmpdir(), ...))` 底层调用 `mkdtemp(3)` 创建权限 `0700` 的独占目录（在 sticky `/tmp` 上安全），在 POSIX 上原生遵循 `TMPDIR`、在 Windows 上遵循 `TEMP`/`TMP`；同时规避了 `process.env.TMPDIR ?? os.tmpdir()` 在 `TMPDIR=""` 时退化为当前目录的空串陷阱，并与仓库内 [test_skill_stage.cjs:24](../../test_skill_stage.cjs#L24) 保持同一隔离风格。
   - 两项测试仅走 `fs.promises.readFile(file, 'utf8')` 配置加载器（[shared-prompt.cjs:25](../../shared-prompt.cjs#L25)），不经过 `SharedAcpRuntime` 的 `fs/*` `resolvePathWithinRoot` 或 `realpath` 等价校验，因此在 macOS `/var/folders` -> `/private/var/folders` 符号链接环境下不会触发路径漂移或断言失败。
3. **确定性清理（Deterministic Cleanup）**：
   - 两项测试（`test_shared_prompt.cjs:185-202` 与 `test_shared_prompt.cjs:485-502`）均在 `fs.mkdtempSync(...)` 之后紧接 `try { ... } finally { fs.rmSync(root, {recursive: true, force: true}); }`，`mkdtempSync` 与 `try` 块之间零额外语句，任意断言异常或提前拒绝均能确定性清理临时目录。
4. **独立隔离沙盒实跑（Independent Sandbox Run）**：
   - 在独立 `/tmp` 沙盒目录中放置 `shared-prompt.cjs`（来自当前 `architecture/ocs` 基线，与 `b4bcca2` 一致）与 `git show 9d3050d718b56da03b700510a75a27beab1e5842:test_shared_prompt.cjs`，构造完全为空的隔离 `HOME`（不含 `.hermes`）与空 `TMPDIR`，执行 `env -i PATH="$PATH" HOME="$SB/home" TMPDIR="$SB/tmp" node --test test_shared_prompt.cjs`：
     - **实测结果**：`tests 25` / `suites 0` / `pass 25` / `fail 0` / `cancelled 0` / `skipped 0` / `todo 0` / `duration_ms 3396.933542`，进程退出码 **`EXIT=0`**；
     - **零污染计数**：测试结束后隔离目录残留 **`EMPTY_HOME_ENTRIES=0`**、**`ISOLATED_TMP_ENTRIES=0`**。
5. **非阻断残余范围边界（Residual Non-Blocking Scope Boundary）**：
   - `9d3050d` 刻意只收窄修复 `test_shared_prompt.cjs` 的 2 处 Node 位点，不构成阻塞；
   - 在 `9d3050d` 自身范围之外，当时仓内仍有 4 份 Python 测试文件硬编码依赖 `Path.home() / '.hermes/cache/scratch'`：
     - [test_runner.py:34](../../test_runner.py#L34) — **已由后续隔离提交 `b26d3b3` 解决**（见第 2 节独立复审）
     - [test_updates.py:62](../../test_updates.py#L62) — **已由后续隔离提交 `b26d3b3` 解决**（见第 2 节独立复审）
     - [test_native_shared.py](../../test_native_shared.py#L14)（`L14, 60, 129, 160, 245, 308` 共 6 处，`RUN_NATIVE_ACPX_TESTS=1` opt-in）
     - [test_native_skills.py:20,23](../../test_native_skills.py#L20-L23)（`L20` 临时目录及 `L23` `evidence_root`，`RUN_NATIVE_ACPX_TESTS=1` opt-in）
   - 经 `b26d3b3` 接续修复离线 Python 夹具后，上述 Python 残余已收窄至 `RUN_NATIVE_ACPX_TESTS=1` 门控下的 `test_native_shared.py` 与 `test_native_skills.py`（归口 [backlog.md](backlog.md) 的 `S07` 治理；`CONTRIBUTING.md:16` 与 `VERIFICATION.md:473-474` 文档对齐归口 `S01`）。并继续保留迁移提示：当 `S07` 将 `test_native_shared.py`、`test_native_skills.py` 迁移至 `os.tmpdir()` / `tempfile.TemporaryDirectory()` 时，须确保 `evidence_root` 自建父目录并同步归一化 macOS `/var` -> `/private/var` 的 `realpath` 一致性，避免触发原生运行时路径绑定校验差异。

---

## 2. `b26d3b3` 独立复审：`test: remove host scratch dependency from offline Python fixtures`

### 2.1 提交元数据与合入边界

| 字段 | 核验值 |
| --- | --- |
| **完整 SHA / 短 SHA** | `b26d3b3775abfb5381499d6fac96e008634303f9` / `b26d3b3` |
| **所在分支** | `architecture/test-isolation` |
| **父提交（Parent）** | `9d3050d718b56da03b700510a75a27beab1e5842`（`9d3050d`） |
| **提交标题** | `test: remove host scratch dependency from offline Python fixtures` |
| **作者 / 提交者与时间** | Author: `Alex Cai <119270534+Loveacup@users.noreply.github.com>` · Committer: `Alex Cai <119270534+Loveacup@users.noreply.github.com>` · `2026-11-28 15:52:11 +0800` |
| **单提交变更统计（`git show --stat`）** | `test_runner.py \| 2 +-`、`test_updates.py \| 2 +-`（`2 files changed, 2 insertions(+), 2 deletions(-)`） |
| **相对 `b4bcca2` 累计统计（`git diff --stat b4bcca2..b26d3b3`）** | `test_runner.py \| 2 +-`、`test_shared_prompt.cjs \| 4 ++--`、`test_updates.py \| 2 +-`（`3 files changed, 4 insertions(+), 4 deletions(-)`） |
| **与 `architecture/ocs` 关系** | **显式未合入**：`git merge-base --is-ancestor b26d3b3775abfb5381499d6fac96e008634303f9 HEAD` 返回非零（`1`）；`architecture/ocs` 工作区未 checkout 或 merge `architecture/test-isolation`，`test_runner.py` 与 `test_updates.py` 保持 `b4bcca2` 原貌 |
| **复审结论** | **通过（PASS，零阻断项，可纳入首批与 `ONS` 合并审阅）** |

### 2.2 精确 Diff（`git show b26d3b3775abfb5381499d6fac96e008634303f9`）

仅修改 `test_runner.py` 第 `34` 行与 `test_updates.py` 第 `62` 行，将两处硬编码在 `pathlib.Path.home()/'.hermes/cache/scratch'` 下的 `TemporaryDirectory` 改为默认 `tempfile.TemporaryDirectory()`：

```diff
diff --git a/test_runner.py b/test_runner.py
index f9ec787..7a0706b 100644
--- a/test_runner.py
+++ b/test_runner.py
@@ -31,7 +31,7 @@ class RunnerBehaviorTests(unittest.TestCase):
     def setUp(self):
         import os, tempfile, pathlib, sys
         from unittest.mock import patch
-        self.tmp=tempfile.TemporaryDirectory(dir=pathlib.Path.home()/'.hermes/cache/scratch')
+        self.tmp=tempfile.TemporaryDirectory()
         self.root=pathlib.Path(self.tmp.name)
         fake=self.root/'acpx'
         fake.write_text('#!'+sys.executable+'\n'+r'''
diff --git a/test_updates.py b/test_updates.py
index 893e786..4c9f8f9 100644
--- a/test_updates.py
+++ b/test_updates.py
@@ -59,7 +59,7 @@ class UpdateTests(unittest.TestCase):
     def test_shared_execution_lock_blocks_upgrade_across_stores(self):
         from updates import device_lock
         import tempfile,pathlib
-        with tempfile.TemporaryDirectory(dir=pathlib.Path.home()/'.hermes/cache/scratch') as d:
+        with tempfile.TemporaryDirectory() as d:
             root=pathlib.Path(d)
             a={'device':'alias-a','device_key':'same-install'}
             b={'device':'alias-b','device_key':'same-install'}
```

### 2.3 五维度独立核验分析

1. **宿主机配置文件、凭据与锁路径隔离（Host Profile, Credential & Lock Isolation）**：
   - `test_runner.py:34` 改用 `self.tmp = tempfile.TemporaryDirectory()` 后，仅在临时目录 `self.root` 内写入伪 `acpx` 与隔离测试库 `Store(self.root/'tasks.sqlite3')`，并通过 `unittest.mock.patch` 隔离 `updates.DEFAULT_LOCK_ROOT`（`locks`）以及 `update` / `env` 补丁对象，不读取或写入真实 `$HOME/.hermes` 锁目录、现役数据库或凭据；
   - `test_updates.py:62` 在 `with tempfile.TemporaryDirectory() as d:` 下构造 `root = pathlib.Path(d)` 并显式传参 `device_lock(..., root=root)`，全部锁文件操作收敛在临时目录内，零接触宿主机锁目录与配置文件。
2. **权限与 `TMPDIR` 可移植性（Permissions & `TMPDIR` Portability）**：
   - 无参 `tempfile.TemporaryDirectory()` 底层调用标准库 `tempfile.mkdtemp()`，按平台语义遵循 `TMPDIR` / `TEMP` / `TMP`（在 POSIX sticky `/tmp` 或隔离 `TMPDIR` 上均创建 `0700` 独占目录），彻底解除对宿主机 `$HOME/.hermes/cache/scratch` 目录预先存在的隐式耦合。
3. **确定性清理（Deterministic Cleanup）**：
   - `test_updates.py:62` 使用 `with tempfile.TemporaryDirectory() as d:` 上下文管理器，无论测试通过或断言失败均在退出 `with` 块时自动确定性清理临时目录；
   - `test_runner.py` 在 `tearDown()`（`test_runner.py:142-143`）执行 `self.locks.stop();self.update.stop();self.env.stop();self.tmp.cleanup()` 停止全部 mock/patch 并清理 `self.tmp`（另记录一项**非阻断 `S07` 改进建议**：后续在 `S07` 中于 `setUp` 创建 `self.tmp` 处紧接登记 `self.addCleanup(self.tmp.cleanup)`，可进一步防护 `setUp` 中途异常未进入 `tearDown()` 时的临时目录残留）。
4. **独立隔离沙盒与全量干净 `HOME`/`TMPDIR` 实测（Independent Sandbox & Clean-`HOME` Baseline Evidence）**：
   - **OCS `/tmp` 独立沙盒复验**：使用 `git archive b26d3b3` 导出隔离文件至 `/tmp` 沙盒，在空 `HOME`（不含 `.hermes`）与空 `TMPDIR` 下只读实测 **`Ran 6 tests in 3.164s, OK`**（exit `0`），测试结束后 **`EMPTY_HOME_ENTRIES=0`**、**`ISOLATED_TMP_ENTRIES=0`**；
   - **全量干净 `HOME`/`TMPDIR` 实测（`b26d3b3`，含 `9d3050d`）**：`python3 -B -m unittest discover -v` 实测 **`Ran 680 tests in 852.386s, OK (skipped=18)`，exit `0`**（含 `test_review_findings.py:8,26` 子类继承导致的 `+40` 重复运行，对应 `640` 个唯一 AST 测试方法；`18` 项环境门控跳过不计为已执行）；Node 全套实测 **`123 tests, 121 pass, 2 skipped`，exit `0`**；
   - **与未改动原版 `b4bcca2` 的严格对照**：在未预建 `$HOME/.hermes/cache/scratch` 的裸干净 `HOME`/`TMPDIR` 下，未改动原版 `b4bcca2` 实测报 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次）及 `test_shared_prompt.cjs:185,485` **2** 项 Node 失败。
5. **非阻断残余范围边界（Residual Non-Blocking Scope Boundary）**：
   - 文档前提对齐：[VERIFICATION.md:473-474](../../VERIFICATION.md#L473-L474) 与 [CONTRIBUTING.md:16](../../CONTRIBUTING.md#L16) 间的干净 `HOME` / `TMPDIR` 说明对齐保留在 [backlog.md](backlog.md) `S01` 治理；
   - Opt-in 原生测试残余：受 `RUN_NATIVE_ACPX_TESTS=1` 门控的 [test_native_shared.py](../../test_native_shared.py#L14)（`L14, 60, 129, 160, 245, 308` 共 6 处）与 [test_native_skills.py:20,23](../../test_native_skills.py#L20-L23)（`L20` 临时目录与 `L23` `evidence_root`）仍硬编码 `.hermes/cache/scratch`，继续归属 `S07`；其中 `test_native_skills.py:23` 迁移后须显式以 `parents=True` 自建 `evidence_root` 父目录，并在 macOS `/var` -> `/private/var` 符号链接环境下同步归一化 `realpath` 一致性。

---

## 3. 预留槽位：固定 `ONS` 提交独立复审（待填充，供 Round 1 合并审阅）

本节为即将到达的**固定 `ONS` 提交（如 `architecture/ons` 审查交付物）**预留标准独立复审位置，以便审阅者在同一台账内连同第 1 节的 `9d3050d` 与第 2 节的 `b26d3b3` 一并完成 Round 1 合并审阅。

| 字段 | 预留值（待后续独立复审回填） |
| --- | --- |
| **审查对象 / 提交 SHA** | `待填入（固定 ONS 提交 SHA）` |
| **来源分支 / 父基线** | `待填入（预期基于对应冻结基线）` |
| **复审状态** | **`待审（Reserved Slot — 尚未收到固定 ONS 提交）`** |
| **覆盖范围** | 待填入（`ONS` 差异范围、跨语言契约、测试隔离与文档一致性核验） |
| **复审结论** | `待判定` |
| **合并审阅前置** | 须同步引用 `architecture/ocs` 已完成锚点（见 [progress.md#4-独立-ons-审查就绪检查清单](progress.md#4-独立-ons-审查就绪检查清单)），并保持与未合入候选 `9d3050d`、`b26d3b3`（均位于 `architecture/test-isolation`，未合入 `architecture/ocs`；全量干净 `HOME`/`TMPDIR` 实测 `680 OK (skipped=18)` + Node `123 tests, 121 pass, 2 skipped`）及未改动原版 `b4bcca2`（裸干净 `HOME`/`TMPDIR` 下 `71` 个 setup `FileNotFoundError` + `2` 项 Node 失败）严格区隔 |
