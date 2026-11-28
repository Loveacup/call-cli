# Call CLI 独立复审台账（Round 1：测试隔离候选提交 `9d3050d` + 预留 `ONS` 合并审阅位）

本台账记录与 `architecture/ocs` 架构重设计并行的外部/独立分支提交复审结果，供后续与固定 `ONS` 提交**合并进入首批（Round 1）审阅**。所有复审结论均基于独立只读检出核验与干净沙盒实跑证据，**不改写**被审提交，亦**不提前合入** `architecture/ocs`。

> **相关文档**：[ARCHITECTURE.md](../ARCHITECTURE.md) · [progress.md](progress.md) · [backlog.md](backlog.md) · [file-inventory.md](file-inventory.md) · [dependencies-and-flows.md](dependencies-and-flows.md) · [VERIFICATION.md](../../VERIFICATION.md) · [CONTRIBUTING.md](../../CONTRIBUTING.md)

---

## Round 1 总览索引

| 批次序号 | 审查对象 | 所在分支 / 基线 | 当前状态（`architecture/ocs` 合入与否） | 独立复审结论 | 关键实测摘要 |
| --- | --- | --- | --- | --- | --- |
| **1.1** | `9d3050d718b56da03b700510a75a27beab1e5842`（`9d3050d`） | `architecture/test-isolation`（父提交 `b4bcca2`） | **未合入 `architecture/ocs`**（`git merge-base --is-ancestor 9d3050d718b56da03b700510a75a27beab1e5842 HEAD` 返回非零） | **通过（PASS，零阻断项，可纳入首批与 `ONS` 合并审阅）** | `test_shared_prompt.cjs:185,485` 改用 `os.tmpdir()`；空 `HOME` + 空 `TMPDIR` 孤立沙盒实测 `25/25 pass, 0 fail, 0 skip`（exit `0`），`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0` |
| **1.2** | 固定 `ONS` 提交（预留槽位） | 待定（`ONS` 独立分支/固定提交） | **尚未提交 / 待审** | **待审（Reserved Slot）** | 预留用于即将到来的固定 `ONS` 提交独立架构复审，届时与 `1.1`（`9d3050d`）合并完成 Round 1 审阅 |

> **外部全量 Python 基线声明**：独立干净 `HOME` 下的全量 Python `unittest discover` 基线当前仍处于**运行中（`在跑`，尚未完成）**，本台账严禁将其计为已完成或已通过；详情见 [progress.md](progress.md)。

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
   - 仓内其余 **4 份 Python 测试文件**仍硬编码依赖 `Path.home() / '.hermes/cache/scratch'`：
     - [test_runner.py:34](../../test_runner.py#L34)
     - [test_updates.py:62](../../test_updates.py#L62)
     - [test_native_shared.py](../../test_native_shared.py#L14)（`L14, 60, 129, 160, 245, 308` 共 6 处）
     - [test_native_skills.py:20,23](../../test_native_skills.py#L20-L23)（`L20` 临时目录及 `L23` `evidence_root`）
   - 上述 4 份 Python 文件继续归口 [backlog.md](backlog.md) 的 `S01`（对齐 `CONTRIBUTING.md:16` 与 `VERIFICATION.md:473` 文档前提）与 `S07`（测试自身解耦 `.hermes/cache/scratch`）治理；并记录一项迁移注意事项：当 `S07` 将 `RUN_NATIVE_ACPX_TESTS=1` 原生测试（`test_native_shared.py`、`test_native_skills.py`）迁移至 `os.tmpdir()` / `tempfile.TemporaryDirectory()` 时，须同步检查并归一化 macOS `/var` -> `/private/var` 的 `realpath` 一致性，避免触发原生运行时路径绑定校验差异。

---

## 2. 预留槽位：固定 `ONS` 提交独立复审（待填充，供 Round 1 合并审阅）

本节为即将到达的**固定 `ONS` 提交（如 `architecture/ons` 审查交付物）**预留标准独立复审位置，以便审阅者在同一台账内连同第 1 节的 `9d3050d` 一并完成 Round 1 合并审阅。

| 字段 | 预留值（待后续独立复审回填） |
| --- | --- |
| **审查对象 / 提交 SHA** | `待填入（固定 ONS 提交 SHA）` |
| **来源分支 / 父基线** | `待填入（预期基于对应冻结基线）` |
| **复审状态** | **`待审（Reserved Slot — 尚未收到固定 ONS 提交）`** |
| **覆盖范围** | 待填入（`ONS` 差异范围、跨语言契约、测试隔离与文档一致性核验） |
| **复审结论** | `待判定` |
| **合并审阅前置** | 须同步引用 `architecture/ocs` 已完成锚点（见 [progress.md#4-独立-ons-审查就绪检查清单](progress.md#4-独立-ons-审查就绪检查清单)），并保持与未合入候选 `9d3050d` 及外部全量 Python 基线当前状态（`在跑`）严格区隔 |
