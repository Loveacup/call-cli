# Call CLI 架构分析与重设计进度追踪（OCS 分支）

本文件追踪 `architecture/ocs` 分支架构地图、ADR 与收敛待办池从 **Stage 1 (`v0.1` 可用初版)**、**Stage 2 (`v1.0` 完整全图)**、**`v1.1` 独立基线证据对账** 到 **Round 1 独立复审与三层干净 `HOME` 基线对账（`v1.2`–`v1.4`）** 的交付状态、基线校验事实、运行态边界警示与独立 `ONS` 审查就绪清单。

> **相关文档**：[ARCHITECTURE.md](../ARCHITECTURE.md) · [file-inventory.md](file-inventory.md) · [dependencies-and-flows.md](dependencies-and-flows.md) · [backlog.md](backlog.md) · [independent-reviews.md](independent-reviews.md) · [ROADMAP.md](../../ROADMAP.md) · [VERIFICATION.md](../../VERIFICATION.md)

---

## 1. 工作区与基线状态（实测事实）

| 检查项 | 当前观察值 | 说明与来源 |
| --- | --- | --- |
| 工作区路径 | `/Volumes/22335/projects/callcli-architecture.7FDecu/ocs` | 独立只写架构文档 worktree，禁止改写产品源码/测试/夹具/`skill/*` |
| Git 分支与基线 | `architecture/ocs` @ `b4bcca2` (`b4bcca239e05ad0fa3e3ca6f18b2fa91f074da3e`) | 基线提交标题：`fix: settle lost Call CLI runners without releasing write holds` |
| 纳管文件总量 | `141` 个 tracked 文件，总计 `50,624` 行 | `git ls-files \| wc -l` 与 `git ls-files \| xargs wc -l` 实测（含 19 个根 `.py`、2 个 `dashboard/*`、9 个 `.cjs/.mjs/.ps1`、6 个 `compat/hermes-silence/*`、50 个 `test_*.py`、8 个 `test_*.cjs/.mjs/.ps1`、8 个 `fixtures/*` 及根/文档/技能资产） |
| 本机 Python | `/opt/homebrew/bin/python3` (`Python 3.15.2`)；`/opt/homebrew/bin/python3.13` (`Python 3.13.18`) | 只读 `python3 --version` 与 `python3.13 --version` 实测 |
| 本机 Node / Git | `/opt/homebrew/bin/node` (`v26.13.0`)；`/usr/bin/git` (`git version 2.50.1 (Apple Git-155)`) | 只读 `node --version` 与 `git --version` 实测 |
| 本机 PowerShell | `pwsh not found` | macOS 本机无 PowerShell；Windows 客户端回归 `test_remote_client_ps.ps1` 无法在本机执行，保留为平台限定未测项 |
| 本轮测试运行约束 | 全程使用 `PYTHONDONTWRITEBYTECODE=1` / `python3 -B` | 严禁在 worktree 中残留 `__pycache__` 或 `.pyc` 未跟踪文件 |

---

## 2. 里程碑追踪：`v0.1`、`v1.0`、`v1.1` 与 Round 1 独立复审 / 三层干净 `HOME` 基线对账（`v1.2`–`v1.4`）

### Milestone `v0.1`（Stage 1 — 可用初版，已提交 Commit 1: `176e044`）

- **目标**：建立全仓单入口架构文档、5 份核心 ADR、141/141 文件清册、静态/动态依赖与跨语言数据流、Deletion Test 与 `S01`–`S10` 可执行切片池，并通过 `verifier` 只读静态与基础测试门禁提交 Commit 1。
- **交付清单**：
  - [x] `docs/architecture/backlog.md`（Deletion Test 去留矩阵、`S01`–`S10` 全 7 项字段、Wave 并行 DAG、`D1`–`D6`）— 由 `@backlog` 完成
  - [x] `docs/architecture/progress.md`（本进度追踪文件）— 由 `@backlog` 完成
  - [x] `docs/architecture/file-inventory.md`（141/141 tracked 文件精确清册）— 由 `@inventory` 完成
  - [x] `docs/architecture/dependencies-and-flows.md`（实际依赖矩阵、循环清单、状态所有权、7 入口/4 后端数据流、重复 vs 语义差异）— 由 `@flows` 完成
  - [x] `ROADMAP.md` 最小入口扩写、`docs/ARCHITECTURE.md`（12 维度 + N/A 证据）及 `docs/adr/README.md`、`0001`–`0005` — 由 `@spec` 完成
  - [x] `verifier` Stage 1 门禁校验与 Commit 1 本地提交（已于 `176e044141f535946da66c84aa3b200efc805ccc` 提交，精确结果见下）

### Milestone `v1.0`（Stage 2 — 完整全图，已提交 Commit 2: `78ebdff`）

- **目标**：全文档交叉对齐精确行号、符号级接口注释、测试覆盖与重复计数揭示、`file-inventory.md` ↔ `dependencies-and-flows.md` ↔ `backlog.md` 并行写面校验、记录 Commit 1 SHA 与 `verifier` 实测基线测试输出，并提交 Commit 2。
- **Stage 2 待办项**：
  - [x] 记录 Commit 1 (`v0.1`) 完整 SHA 与 `git show --stat` 摘要
  - [x] 逐字记录 `verifier` 在 `b4bcca2` 实测的 Python 与 Node 基线测试输出（通过/跳过/失败数与退出码，绝不挪用 `VERIFICATION.md` 历史计数冒充本轮实测）
  - [x] 核对 `backlog.md` 中所有并行 Wave（`S01` ∥ `S02`、`S03` ∥ `S04`、`S05` ∥ `S06`、`S08` ∥ `S09`）的写面与 [file-inventory.md](file-inventory.md) 及 [dependencies-and-flows.md](dependencies-and-flows.md) 完全一致、严格无交集
  - [x] `verifier` Stage 2 终检并通过双提交清洁度检查（已于 `Commit 2: 78ebdff` / `78ebdff335c14ae754146f73e18cf304714bb089` 本地提交：`11 files changed, 291 insertions(+), 167 deletions(-)`；`git status --short --branch`、`git log --oneline b4bcca2..HEAD`、`git diff --check b4bcca2..HEAD` 全通过）

### Milestone `v1.1`（独立基线证据对账 `arch-baseline-static-import-evidence-v1`）

- **目标**：在不改动任何产品代码、测试、夹具、`skill/*` 且零读取/零修改本地原仓（`0a63e0d`）与现役 `~/.hermes`/`~/.acpx` 的前提下，将独立采集的静态导入图（`baseline.Gz1vkd/python-imports.json`）、跨检出清点（`baseline.Gz1vkd/checkout-inventory.json`）与独立干净 `HOME` 基线实测状态完整回填至架构文档与切片门禁。
- **对账实测记录**：
  1. **静态导入图与 SCC 核查（`baseline.Gz1vkd/python-imports.json`）**：
     - 统计范围：`19` 个顶层 Python 运行时模块，共 `63` 条唯一语法依赖边，分布于 `129` 个 `import` 行点位（`scope`: `Tracked top-level Python runtime modules. Syntactic imports include lazy/conditional; no dynamic resolution or JS.`）；
     - `4` 个零内部依赖叶模块：`events`、`git_worktree`、`recovery`、`transport`；
     - `2` 个强连通分量（SCC）：`bridge <-> release`（`SCC-1`）与 `acpx_backend/agy/agy_dynamic/agy_native/backends/oar_backend`（`SCC-2`）；
     - **策略定位**：明确标记为 **人工核查优先级（human audit priority）**、**不是启动死循环（NOT startup deadlock）**（闭环回边均为函数作用域延迟导入 `bridge:1348,1350` / `acpx_backend:203,205` / `agy:166,168,173,175,181,183` / `backends:47,49` / `oar_backend:102,104` / `agy_native:2346,2348,2624,2626` 或定义后晚绑定 `agy_native:1724,1730`），且 **不自动纳入本批必改范围（NOT auto-scoped into immediate refactor batch）**（仅由 `S02`/`S08`/`S09` 按需显式执行，非 SCC 切片 `S01`/`S03`/`S04`/`S05`/`S06` 不必触碰 SCC 内部）。
  2. **跨检出账面清点（`baseline.Gz1vkd/checkout-inventory.json`）**：
     - `b4bcca2` (`public_commit` `b4bcca239e05ad0fa3e3ca6f18b2fa91f074da3e`, `141` 文件) vs `0a63e0d` (`local_commit` `0a63e0d0e94a284cf6e2177aa2db8e921d680ceb`, `121` 文件)：`68 same`、`52 different`（含 `15` 个运行时模块：`14` 个根 `.py` + `omp-extension.mjs`）、`21 only_public`（含 `git_worktree.py`、`oar_backend.py`、`oar-bridge.mjs`）、`1 only_local`（`PLAN.md`）；
     - 严格仅作 **账面对账与 Pre-Integration Gate（accounting/reconciliation only）**，零访问、零修改本地原仓 `0a63e0d` 或现役状态。
  3. **独立干净 `HOME` 基线实测对账（原版 `b4bcca2` vs 未合入 `b26d3b3`）**：
     - **原版 `b4bcca2` + 裸干净 `HOME`/`TMPDIR`（未预建 `$HOME/.hermes/cache/scratch`、未改夹具）**：Python `unittest discover -v` 报 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次；另 opt-in `test_native_shared.py` 与 `test_native_skills.py` 在 `RUN_NATIVE_ACPX_TESTS=1` 下同样硬编码依赖该目录），Node `test_shared_prompt.cjs:185,485` 报 **2** 项失败——属测试夹具对宿主预置目录耦合（`VERIFICATION.md:473-474` 已显式写明 `mkdir -p "$HOME/.hermes/cache/scratch"` 而 `CONTRIBUTING.md:16` 遗漏该前置，已分别纳入 `S01` 与 `S07` 治理），非业务行为回归，**绝不记作原版 `b4bcca2` 原样全绿**；
     - **原版 `b4bcca2` + 预建 `$HOME/.hermes/cache/scratch` 的干净 `HOME`**：Node 全套 `121 pass / 0 fail / 2 skip`（共 `123` 项，exit `0`）；
     - **固定测试隔离提交 `b26d3b3`（`b26d3b3775abfb5381499d6fac96e008634303f9`，含 `9d3050d`，位于 `architecture/test-isolation`，未合入 `architecture/ocs`）+ 全新干净 `HOME`/`TMPDIR`**：`python3 -B -m unittest discover -v` 实测 **`Ran 680 tests in 852.386s, OK (skipped=18)`，exit `0`**（含 `test_review_findings.py:8,26` 继承导致的 `+40` 重复运行，对应 `640` 个唯一 AST 测试方法；`18` 项环境门控跳过不计为已执行）；Node 全套实测 **`123 tests, 121 pass, 2 skipped`，exit `0`**。
- **`v1.1` 待办项**：
  - [x] 在 `backlog.md`（Section B 导言 / `S01` / `S02` / `S07` / `S08` / `S09` / Section C Pre-Integration Gate）与本文件（`Milestone v1.1`）完成 `python-imports.json`、`checkout-inventory.json` 与干净 `HOME` 基线状态对齐 — 由 `@delta-backlog` 完成
  - [x] `@delta-verifier` 审计 5 份 `v1.1` 更新文档并本地提交 Commit 3（`architecture/ocs`，已于 `Commit 3: 1d3b4dd` / `1d3b4dd8e614516923cfca805257bcc76062ae53` 本地提交：`5 files changed, 129 insertions(+), 37 deletions(-)`）

### Round 1 独立复审（`v1.2`–`v1.4`，首批测试隔离候选与 `ONS` 合并审阅）

- **复审台账**：[independent-reviews.md](independent-reviews.md)（包含第 1 节 `9d3050d` 完整复审、第 2 节 `b26d3b3` 完整复审与第 3 节 `ONS` Batch 1 候选 `b4bcca2..6843cd9` 完整复审，三者均未合入 `architecture/ocs`）。
- **交付与入账状态**：
  - [x] `v1.2` / Commit 4（`b5ee271` / `b5ee271caf6fd1b9a0e65cb57a0017ef445572b4`）：完成 `9d3050d` 独立复审（**PASS**）入账并在 `architecture/ocs` 本地提交（`4 files changed, 119 insertions(+), 7 deletions(-)`）
  - [x] `v1.3` / Commit 5（`8ec7023` / `8ec7023f78a2f164e00ee67c1b78a68a851ea58`）：完成 `b26d3b3` 独立复审（**PASS**）与干净 `HOME`/`TMPDIR` 680 测试基线对账并在 `architecture/ocs` 本地提交（`4 files changed, 108 insertions(+), 30 deletions(-)`）
  - [x] `v1.4`（本轮文档对账完成，待 `@ons1-verifier` 只读复核）：完成 Round 1 Batch `1.3` `ONS` 候选 `b4bcca2..6843cd9`（含 `9f773f3` 与 `6843cd9`，未合入 `architecture/ocs`）独立复审（**PASS**）入账，严格保留三层干净 `HOME` 口径区隔且如实标注 `6843cd9` 候选 Python 全套`仍在跑`
- **候选提交 `9d3050d718b56da03b700510a75a27beab1e5842`（`architecture/test-isolation`，父基线 `b4bcca2`，标题 `test: isolate shared prompt fixtures from the host profile`）** -> **通过（PASS，零阻断）**（已于 Commit 4 `b5ee271` 入账）：
  - 仅改动 `test_shared_prompt.cjs` 第 `185`、`485` 行（`os.homedir()/.hermes/cache/scratch/...` -> `os.tmpdir()`），两处测试均显式传入隔离 `home`/`cwd` 至 `shared-prompt.cjs:readAcpxConfigs` 且紧接 `try ... finally { fs.rmSync(root, {recursive: true, force: true}); }`；
  - 独立空 `HOME`（无 `.hermes`）+ 空 `TMPDIR` 沙盒实测 `node --test`：**`25/25 pass, 0 fail, 0 skip`**（exit `0`），`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0`；
  - **合入状态明确标注**：`9d3050d` 当前**尚未合入** `architecture/ocs`（仅作独立复审 PASS 记录）；4 份 Python 测试文件中，`test_runner.py:34` 与 `test_updates.py:62` 已由后续隔离提交 `b26d3b3`（见下）解决，其余 2 份 opt-in 原生测试（`test_native_shared.py:14,60,129,160,245,308`、`test_native_skills.py:20,23`）继续归属 `S07`（`VERIFICATION.md:473-474` 与 `CONTRIBUTING.md:16` 对齐归属 `S01`）。
- **候选提交 `b26d3b3775abfb5381499d6fac96e008634303f9`（`b26d3b3`，`architecture/test-isolation`，父基线 `9d3050d`，标题 `test: remove host scratch dependency from offline Python fixtures`）** -> **通过（PASS，零阻断）**（已于 Commit 5 `8ec7023` 入账）：
  - **Diff 摘要**：修改 `test_runner.py:34` 与 `test_updates.py:62` 两处，均将 `tempfile.TemporaryDirectory(dir=pathlib.Path.home()/'.hermes/cache/scratch')` 替换为 `tempfile.TemporaryDirectory()`（`2 files changed, 2 insertions(+), 2 deletions(-)`；相对 `b4bcca2` 累计 `3 files changed, 4 insertions(+), 4 deletions(-)`）；
  - **OCS `/tmp` 沙盒复验**：对 `git archive b26d3b3` 目标隔离模块在空 `HOME`（无 `.hermes`）与空 `TMPDIR` 下实测 **`Ran 6 tests in 3.164s, OK`**（exit `0`），`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0`；
  - **全量干净 `HOME`/`TMPDIR` 实测 vs 未改动原版 `b4bcca2`**：`b26d3b3`（含 `9d3050d`）在全新干净 `HOME`/`TMPDIR` 下全量 Python 实测 **`Ran 680 tests in 852.386s, OK (skipped=18)`，exit `0`**（含 `test_review_findings.py:8,26` `+40` 重复运行，对应 `640` 个唯一 AST 测试方法；`18` 项环境门控跳过不计为已执行）+ Node 全套实测 **`123 tests, 121 pass, 2 skipped`，exit `0`**；严格区分于未改动原版 `b4bcca2` 在裸干净 `HOME`/`TMPDIR` 下的 **`71` 个 setup `FileNotFoundError`**（`test_runner.py:34` 70 次 + `test_updates.py:62` 1 次）与 **`2` 项 Node 失败**；
  - **合入状态明确标注**：`b26d3b3` 当前**尚未合入** `architecture/ocs`（`git merge-base --is-ancestor b26d3b3775abfb5381499d6fac96e008634303f9 HEAD` 非零，仅作独立复审 PASS 记录）；
  - **残余边界**：opt-in `RUN_NATIVE_ACPX_TESTS=1` 测试 `test_native_shared.py`（6 处）与 `test_native_skills.py`（2 处，含 `L23` `evidence_root` `parents=True` 与 macOS `/var` -> `/private/var` `realpath` 一致性）继续归属 `S07` 治理。
- **Round 1 Batch `1.3` 候选提交 `b4bcca2..6843cd9`（`architecture/ons`，含 `9f773f31d4b4d63afa3a119bec9758b25adef068` [`9f773f3`] 与 `6843cd93257e269ee7836024fdff3efecb3a9109` [`6843cd9`]，相对基线 `b4bcca2`）** -> **通过（PASS，零阻断项；旧 `9f773f3` 中间态 `HOLD` 已被 `6843cd9` 修复取代，不作最终判定）**：
  - **Diff 与写面正交性**：`5 files changed, 611 insertions(+), 42 deletions(-)`（`__init__.py`、`bridge.py`、`collab.py`、`omp_bridge.py`、`test_bridge.py`）；经 `_PUBLIC_SURFACE_PROFILES` 与 `bridge.project_public_task(..., surface=...)`（`6843cd9:bridge.py:120-185`）统一 `standalone` / `hermes-native` / `omp-extension` 三表面公开投影，删除 `collab._public_task` 并在 `Collaboration.{status,list,release_only}` 保留顶层 `build_runtime_links`（保护 `HostBridge(Collaboration)` 在 `HostBridge.handle` 读取 `origin`/`controller` 时的继承不变量）；写面与 `b26d3b3`（含 `9d3050d`）的 `{test_runner.py, test_shared_prompt.cjs, test_updates.py}` 严格不相交（`∅`）；
  - **实测状态与未完成范围声明（严禁误报为 Python 全量通过）**：Coordinator Node 全套（`6843cd9`）实测 **`121 pass / 2 skipped`**；**`6843cd9` 候选 Python 全套仍在跑（explicitly NOT claimed finished or green）**；OCS `/tmp` 孤立沙盒（`6843cd9` 叠加 `b26d3b3` 3 个不相交夹具文件，运行于空 `HOME` + 空 `TMPDIR`）下 `test_bridge.PublicTaskProjectionContractTests` + `test_plugin` + `test_collab` 实测 **`Ran 60 tests in 5.408s, OK`**（`EMPTY_HOME_ENTRIES=0`、`ISOLATED_TMP_ENTRIES=0`），另有跨 `test_bridge`、`test_omp_bridge`、`test_recovery_status`、`test_recovery_card`、`test_safe_diagnostics`、`test_release_routes`、`test_review_findings` 定向回归 **`203`** 项通过（`207 ran`，未叠加 `b26d3b3` 夹具前仅 4 项因 `test_runner.py:34` 失败）；11 组差分对比（`b4bcca2` vs `6843cd9`）实现 **`DIFF_CASES_COUNT=0`**；保持 19 模块静态图不变量（`63` 唯一边、`130` 导入点位、`4` 叶、`2` 既有 SCC）与 3 种加载模式兼容；
  - **合入状态明确标注**：`6843cd9`（含 `9f773f3`）当前**尚未合入** `architecture/ocs`（`git merge-base --is-ancestor 6843cd93257e269ee7836024fdff3efecb3a9109 HEAD` 返回非零 `1`，仅作独立复审 PASS 记录）；
  - **后续 `S03`/`S09` 非阻断建议**：可选将 `project_public_task` 从 `bridge.py` 抽至 `projection.py`（留 re-export）及为 `omp-extension` `runner_loss` 补加递归/闭集白名单加固。

### Commit 1 (`v0.1`) 与基线测试实测记录（Stage 2 已回填 `#13` 实测结果）

> **说明**：以下所有数字均为 Commit 1（`#13`，`@verifier [stage1-committed]`）在本机 `architecture/ocs` 工作树上的实际观察输出，并与未运行项严格区隔。
> - **Commit 1 (`v0.1`)**：短 SHA `176e044` | 完整 SHA `176e044141f535946da66c84aa3b200efc805ccc` | 父基线 `b4bcca239e05ad0fa3e3ca6f18b2fa91f074da3e`
> - **`git show --stat HEAD` 摘要**：`12 files changed, 1421 insertions(+)`（`ROADMAP.md` `+10`、`docs/ARCHITECTURE.md` `+275`、`docs/adr/README.md` `+11`、`0001`–`0005` 分别为 `+19`/`+19`/`+25`/`+21`/`+30`、`docs/architecture/backlog.md` `+359`、`dependencies-and-flows.md` `+351`、`file-inventory.md` `+222`、`progress.md` `+79`）
> - **本机工具链基线（`#13`）**：`Python 3.15.2`、`Node v26.13.0`
> - **Node 6 文件单元测试（`node --test test_skill_stage.cjs test_shared_prompt.cjs test_models.cjs test_codex_ssh.cjs test_omp_extension.mjs test_control_identity.cjs`）**：exit `0`（`tests 122`、`pass 120`、`fail 0`、`cancelled 0`、`skipped 2`、`todo 0`、`duration_ms 6763.218791`；其中 2 项条件跳过来自 `test_control_identity.cjs` 未启用 `RUN_NATIVE_ACPX_TESTS=1`）
> - **Node 严格释放证明（`node test_release_backend.cjs`）**：exit `0`（输出 `STRICT_NATIVE_RELEASE_PROOF_OK`）
> - **Python 6 组基础回归（`PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest test_backends test_agy_aliases test_updates test_skills test_safe_diagnostics test_recovery_status`）**：exit `0`（`Ran 50 tests in 28.569s`，`OK`）
> - **未运行项（显式范围限制，绝不视为已通过）**：
>   - `test_remote_client_ps.ps1`（本机 macOS 无 `pwsh` / Windows PowerShell 运行时）
>   - 需外部环境变量与隔离原生条件的探针套：`RUN_NATIVE_ACPX_TESTS=1`（`test_native_shared`、`test_native_release`、`test_native_skills` 及 `test_control_identity.cjs` 中 2 项跳过用例）、`RUN_NATIVE_AGY_TESTS=1`（`test_native_agy` 原生部分）、`CALL_CLI_OAR_TEST_DIST`（`test_oar_coexist`）、`RUN_HERMES_RELEASE_TESTS=1`（`test_release_routes`）
>   - 全仓其余离线 `unittest discover` 用例（Stage 1 仅执行上述 6 组基础回归，未执行全仓 50 份 `.py` 测试发现）及真实付费模型 / 已部署线上 Hermes・OMP 宿主实装加载读回。

---

## 3. `b4bcca2` 源码基线 vs 未整合本地定制与运行态边界

> [!WARNING]
> **严禁混淆源码基线与运行态/线上已部署状态**：`b4bcca2` 是仓库公开提交快照，不代表线上运行中的 Hermes gateway、OMP RPC 实例或用户生产环境已经加载新代码或采用其中新增能力。

1. **不在 `b4bcca2` 覆盖范围内的独立或未合入定制**：
   - **Hermes 静默兼容补丁**：`compat/hermes-silence/` 为**未应用**的可选外部补丁，且精确钉死在 Hermes 上游 `2bd378ed1b8d6bf2192cb26e0a55ff3091e6bd19`，Call CLI 运行时不自动检查、安装或打补丁（参见 `D5`）。
   - **SJ / Jev `[SILENT]` 候选**：[VERIFICATION.md](../../VERIFICATION.md#current-acceptance-index) 与 [hermes-host.md](../../skill/references/hermes-host.md) 提及的 SJ Jev 两行 `[SILENT]` 保护属于独立私有候选，**未包含**在本仓库 `b4bcca2` 安装包内。
   - **已安装网关旧工具快照**：已经打开的 Hermes 会话或未重启/未重载的 gateway 进程仍可能持有旧工具 Schema 快照，不会因源码提交自动刷新出 `question_ids`、`blocker_interaction_seq`、`settle_lost_runner` 或 `recovery_status`。
   - **生产环境本地配置与状态库**：现役 `~/.hermes/plugin-data/call-cli/tasks.sqlite3`、私有模式 `0600` `release-policy.json`、宿主机 `plugins.entries.call-cli.settings.local_toolchain_bin` 实际路径、各设备 `~/.acpx` 会话记录与私人 SSH 设备清单均在 Git 跟踪范围之外。
   - **已入库但尚未完成真实宿主全链验收的源码能力**：`git_worktree.py`、事件投递降噪与 `ReviewTracker`、`question_ids` / `blocker_interaction_seq`、Teamwork 最小纵向路径与 Dynamic `/run-workflow` 等在 `b4bcca2` 均有源码及合成 fixture 证据，但仍需分别通过真实宿主加载与实际用户/模型验收（见 [VERIFICATION.md](../../VERIFICATION.md) 各限定声明）。

---

## 4. 独立 `ONS` 审查就绪检查清单

本检查清单面向后续将在独立分支/固定 `ONS` 提交（如 `architecture/ons`）开展的第三方独立架构审查。它明确当前 `OCS` 文档包已就绪的审计锚点，且**不阻塞** `v0.1`/`v1.0` 在 `architecture/ocs` 上的按期交付：

- [x] **基线锚定**：全套文档明确锁定 `b4bcca2`（`141` tracked 文件，`50,624` LOC），绝不引用未提交脏工作区或历史私有目录作为基线。
- [x] **零生产副作用边界**：本轮仅创建/修改限定架构文档路径（`ROADMAP.md`、`docs/ARCHITECTURE.md`、`docs/architecture/*`、`docs/adr/*`），未修改任何运行期代码、测试、夹具、`skill/*` 或历史 `tasks.sqlite3`。
- [x] **Module / Seam 词汇一致性**：全套分析严格使用 `codebase-design` 术语（`Module`、`Interface`、`Seam`、`Adapter`、`Depth`、`Leverage`、`Locality`）与 Ousterhout Deletion Test 判据。
- [x] **重复实现 vs 语义保真隔离**：将可归一的重复实现（3 处 `public` 投影、跨语言过滤表、4 处入口校验、SSH/Toolchain 拼装、`agy_native` 重复挽救）与必须保留的语义差异（`dialogue` vs `intervene`、`steer` vs `queue` vs `cancel+resume`、各类恢复/释放模式、Swarm vs Teamwork vs Dynamic）严格分列。
- [x] **可执行切片与并行安全**：`S01`–`S10` 按 Low -> High 风险排序，均附齐 7 项必填属性与“源码 / 离线单测 / 合成或原生探针 / 宿主实装加载”四层分立验收标准，同 Wave 写面无重叠，兼容 `git_worktree.py` 与 `Store._check_writers`。
- [x] **待决项显式挂起**：`D1`–`D6` 全部标记为 **`待确认`**，未越权替 PM/用户拍板（例如 `D1` `fs/*` cwd、`D2` OAR 收敛、`D3` V1 兼容期、`D5` 补丁退场、`D6` `SECURITY.md` 与 CI）。
- [x] **Stage 2 (`v1.0`) 进展追踪与写面矩阵回填完成（Commit 2: `78ebdff`）、`v1.1` 独立基线证据对账完成（Commit 3: `1d3b4dd`）、Round 1 测试隔离复审与 680 基线对账完成（Commit 4: `b5ee271`、Commit 5: `8ec7023`）及 Batch `1.3` `ONS` `b4bcca2..6843cd9` 独立复审入账（`v1.4`）**：已记录 Commit 1 (`176e044`)、Commit 2 (`78ebdff335c14ae754146f73e18cf304714bb089`)、Commit 3 (`1d3b4dd8e614516923cfca805257bcc76062ae53`)、Commit 4 (`b5ee271` / `b5ee271caf6fd1b9a0e65cb57a0017ef445572b4`) 与 Commit 5 (`8ec7023` / `8ec7023f78a2f164e00ee67c1b78a68a851ea58`) 实测状态，完成三层干净 `HOME`/`TMPDIR` 基线对账（严格区隔未改动原版 `b4bcca2` `71` 个 setup `FileNotFoundError` + `2` 项 Node 失败 vs 未合入隔离提交 `b26d3b3` `Ran 680 tests in 852.386s, OK (skipped=18)` + Node `123 tests, 121 pass, 2 skipped` vs 未合入 `ONS` `b4bcca2..6843cd9` Node `121 pass / 2 skipped` + OCS 沙盒 `60 tests in 5.408s, OK` + 203 项定向测试通过，且候选 Python 全套仍显式标注为`仍在跑`），并在 [independent-reviews.md](independent-reviews.md) 登记 Round 1 全部三批候选（`1.1` `9d3050d`、`1.2` `b26d3b3`、`1.3` `b4bcca2..6843cd9` [含 `9f773f3`]，均未合入 `architecture/ocs`）独立复审 **PASS** 结论。

---

## 5. 整合推进现状（`architecture/integration`，未推送）

协调者在 `architecture/integration` 上按批合入并独立复跑，基线仍是 `b4bcca2`；每批均为独立 commit：

- `b26d3b3` 离线测试隔离（`test_runner.py` / `test_updates.py` 移除宿主 scratch 依赖）
- `e1b00bd` 安全口径改为指向 `docs/configuration.md`，未改权限或运行行为
- `6843cd9` 公开投影规范化，附 `PublicTaskProjectionContractTests`（4 项）
- `3c1ad9f` 跨语言事件投递契约夹具与两侧真实入口测试（零产品改动）
- `43bdaf7` 三处 `runtime_links` 拼装收敛为一个内部 helper
- `208dcc2` `request_scope` 成为等待上下文的唯一公共 seam，`omp_bridge` 不再导入 `collab` 私有 contextvar
- `3d2a195` `READ_ONLY_ACTIONS` 单一来源，消除 `collab` / `omp_bridge` / `native_continuity` 三处字面量重复
- `4e0ade8` 离线 CI 文件随集成分支携带（远端 `main` 已启用并实测通过）
- `3d2a195` `READ_ONLY_ACTIONS` 单一来源，消除 `collab` / `omp_bridge` / `native_continuity` 三处字面量重复
- `965978e` `ACTIVE_STATES` 单一来源，统一 wait 轮询与缺回执派发的活跃状态判据
- `e62d429` `TOOL_STATUSES` / `SESSION_UPDATE_KINDS` 收口到 `events.py`，并把 `agy_dynamic` 对 `agy_native._KNOWN_TOOL_STATUSES` 的私有导入迁走
- `b3549a4` `TOOL_KINDS` 单一来源（`events.safe_tool_kind` 与 `recovery` 脱敏白名单）
- `9626579` `SUBSTANTIVE_EVENT_KINDS` 单一来源（`agy_native` 提取与 `agy_dynamic` 信号跟踪）
- `32012e2` `UNDELIVERED_PERMISSION_STATES` 单一来源（`bridge` 两处准入判据与 `release` 释放改写）
- `fb5a2ae` `SETTLED_STATES` 单一来源（`bridge` 干预结算、`native_continuity` 交接前置、`runner` 退出码、`__init__` 干预提示）
- `d654779` `AGY_MODES` 单一来源（`backends` 路由校验与 `recovery` 脱敏白名单）
- `f62c04f` `FINALIZING_OPERATIONS` 单一来源（`__init__` 路由分支与 `release` 操作白名单）
- `c9f65c7` 删除 `agy_native._split_attempt_for_turn`（零引用薄包装，`_attribute_attempt_updates` 仍被 3 处使用）
- `a90ca5a` `is_usable_answer_line` 单一来源（`agy_dynamic` 与 `agy_native` 各有一份逐字相同的嵌套闭包，收敛到 `agy.py`，6 处调用改为共享谓词）
- `1c08084` 传输探针预算修复，消除 `test_remote_client` 的高频假失败（详见 `S07` 条目）

当前实测：全量 Python `Ran 698 tests in 859.354s, OK (skipped=18)`；Node `124 tests, 122 pass, 2 skip, 0 fail`。

本轮扫描出的四组重复协议字面量（只读状态、活跃状态、未送出权限状态、已结算状态、AGY 模式、终结操作）已全部收敛为单一来源，各自配有反证门禁。另有两处四元组 `{'completed','waiting_reply','cancelled','unknown'}`（`bridge` 控制器接管、`release` 释放前置）与 `SETTLED_STATES` 不同——含 `unknown` 时表示结果未定，仍需阻断，故不合并。这些需逐处核对语义后再决定，不按成员相同直接合并。

`bridge.py` 中另有两处的成员与 `UNDELIVERED_PERMISSION_STATES` 相近，但语义更宽，**有意不合并**：`native_input_seal` 用的 `{'pending','decided','send_started','unknown'}` 表达的是“尚未终结”（`unknown` 已送出但结果未知，仍需阻断封印）；`{'send_started':'decided','returned':'send_started'}` 是状态转移表，不是集合。

已确认**不可**与 `SUBSTANTIVE_EVENT_KINDS` 合并的一处：`agy_native.py` 历史去重分支用的是三元集合 `{'stage','skill','answer'}`（排除 `question`，因其有独立去重逻辑），成员与用途都不同。

已评估但**不**合并的两处：

- `agy_native.py:2693` 手写的 600s 复核计时与 `events.ReviewTracker` 语义并不相同（本处 `notice_kind` 只有 `quiet` / `checkpoint`，另有 `owner.review_blocked` 与 `state == 'running'` 前置条件）。合并会改变对外事件字段，按「不为形式统一而合并语义不同的概念」保留现状。
- `agy_dynamic.py` 对 `agy_native` 的 24 个私有符号依赖属于 `S08` 范围，须与内部拆解一并处理，本轮未单独改动。

后端解环一轮（2026-11-29，`integration`）：

- `a18c235` AGY 线缆文本规则抽到零依赖 `agy_lines.py`（三个哨兵常量、两个正则、四个纯谓词），`agy.py` 改为 re-export，门禁 `AnswerLinePredicateTests` 的权威位置随之迁到新模块
- `5a9feba` `TurnResult` / `ModelSelectionError` 抽到 `backend_contract.py`，四个后端实现不再从路由表导入；`acpx_backend` 出环
- `b3aee3d` AGY 审批与结论策略抽到 `agy_policy.py`（`AGY_APPROVALS`、`is_skip_permissions`、`permission_mode`、`prompt_guidance`、`outcome_note`），`agy.py` 只剩 `AgyBackend`
- `8be3c40` 后端分派归路由表：`runner` 把 `task.get('backend')` 传给 `backend_for`，删除 `AgyBackend` 对 OAR 的转发，改为越界显式拒绝（`run` / `control` 各一处）
- `e9cd743` 门禁 `BackendRoutingOwnershipTests`：`agy.py` 不得出现 `backends import`；`runner` 的 `run`/`control` 两处必须传 `task.get('backend')`；`AgyBackend` 对 OAR 任务必须抛 `ValueError`。双向反证实测：恢复裸调用与恢复反向导入各触发一次失败

SCC 变化：`['acpx_backend','agy','agy_dynamic','agy_native','backends','oar_backend']`（6 模块）→ `['agy_dynamic','agy_native']`（2 模块）。新增低层模块 `agy_lines`、`agy_policy`、`backend_contract`，均为零依赖或单依赖叶子。

过程记录：删除 OAR 转发后 `test_backend_immutability_and_no_cross_backend_control` 立刻失败，暴露「后端默认接住别的后端的任务」这一真实语义缺口。修法不是恢复转发（会重建环），而是越界显式拒绝——测试在这里是对的。

后端解环收尾（`d8cea3b`）：

`agy_dynamic <-> agy_native` 是原 `SCC-2` 的最后一段。**先验证了反向边能否上移，结论是不能**：`run_dynamic` 的调用点在 `run_native` 内部，需要 native 会话中途建立的 `owner` / `binding` / `baseline` / `policy`，不是入口处的选择器问题，因此不像 `8be3c40` 的 OAR 分派那样可以移到 `backend_for`。

于是解法反过来：不碰回退，让 `agy_dynamic` 不再依赖 `agy_native`。

- 抽取 36 个重放/观察符号（23 个 `agy_dynamic` 直接导入 + 13 个传递依赖）到 `agy_replay.py`，共 1077 行；`agy_native` 3654 → 2651 行
- `agy_dynamic` 的 23 符号导入改为 `agy_replay`，对 `agy_native` 引用清零
- 门禁 `AgyReplaySeamTests`：`agy_dynamic.py` 不得出现 `agy_native`；23 个 seed 符号在 `agy_replay` 各声明一次、在 `agy_native` 与 `agy_dynamic` 声明 0 处。双向反证各触发一次失败（动态侧恢复反向导入、native 侧重新声明 helper）

**踩坑记录**：第一版用 AST 闭包判定“外部依赖只有 `json`”，漏掉了包在 `try/except` 块里的 `from .events import EventDecoder, TOOL_STATUSES, SUBSTANTIVE_EVENT_KINDS, safe_tool_id`（不在 `tree.body` 的直接节点上）。`py_compile` 不会报，运行期才 `NameError`。第二遍按“函数体内 Load 名 - 局部绑定 - 模块绑定 - builtins”重算，找出 6 个未定义名字，补齐导入后清零。**教训**：闭包分析必须遍历 `ast.Try` 内部，否则双导入样板里的名字全部漏掉。

SCC 现状：只剩 `['bridge', 'release']`（`release_fences` schema 所有权横跨两模块，方案与风险已记录在 `backlog.md`，属中高风险决策项）。

错误处理与重试审计（只读，2026-11-29，未改代码）：

- **裸 `except:`**：0 处。
- **宽泛 `except Exception`**：13 处（`release` 4、`skills` 2、`collab` 2、`runner`/`recovery`/`__init__` 各 1）。逐处核对，全部属于"捕获 → 分类 → 降级或重抛"：
  - 4 处把一个失败转成 `receipt.phase='hold'` / `reason_code` / `BackendFailure`，属显式降级；
  - `skills:97` 清理后 `raise`，`__init__:237` 释放占位后 `raise`，属保留原错误；
  - `runner:100` 故意把异常替换为 `stage=runner reason=backend_*` 的固定诊断，避免泄漏宿主机信息；
  - `collab:112` 启动失败后把任务标记 `unknown` 并写 `target_commands`，属状态收敛。
- **异常类**：无重名，无平行定义。
- **重试**：仅 `run_native` 一处重试循环，无第二套重试实现。

**已知摩擦点（有意保留，不改）**：`collab.py:408` 的 CLI 顶层错误边界会把 `ModelSelectionError` 以外的消息统一替换成 `Action failed; inspect owned task status before retrying`，只保留 `error` 类型名。这是防泄漏设计，代价是参数校验失败（如 `start --group/--timeout` 组合被拒）时看不到具体原因。要诊断只能在 Python 侧直接调用复现，不能靠 CLI 输出。

权限与可观测性审计（只读，2026-11-29）：

**权限与身份认证**：不是平行实现，是分层覆盖。`native_continuity.NativeStore(Store)` 是 `bridge.Store` 的子类；`_allows` 在子类重写（基础版 `owner == origin.key()`，native 版追加 session 结束链校验），`_owned` 调 `super()._owned()` 后追加控制器转移判定，`_same_principal` 也被子类重写，因此 `_allows → _same_principal → _allows` 不会递归。30 处 `PermissionError` 全部落在所有权链上，无第二套授权系统。

**日志与可观测性**：单机制。产品代码 **0 处 `logging.getLogger`**；输出面是 CLI 的 `print(json.dumps(...))` 加 41 处 `store.event` / `_save` 事件写入。`collab.py` docstring 明确只保留公开 runner 事件、不抓原始子进程日志。三处 CLI 错误信封（`collab:408`、`omp_bridge:185`、`git_worktree:1257`）行为不同但有意：前两者是跨宿主接口，非选择类错误统一替换为固定文案防泄漏；`git_worktree` 是本地开发工具，直接露出 `str(exc)`。**不合并**。

修复：网关元数据版本断言过时（`e3e1ed0`）：

**这是本轮唯一一个真实缺陷，不是重构。** 起因是想合并两处重复的 `state.db` 只读读取，按"先验证再动手"去真实库上跑严格校验——直接失败：生产库 `schema_version` 是 **33**，两处代码都硬断言 `== [(32,)]`。

后果（按调用链）：`release_only` 抛 `Unsupported owner metadata schema` 整条不可用；`native_continuity._allows` 把版本不匹配静默转成 `return False`，跨 session 授权恒为拒绝，原生续接能力失效。6 个测试固件都造 32，所以套件一直是绿的。

修复：新增 `hermes_metadata.py` 叶子，`KNOWN_METADATA_VERSIONS = {32, 33}` + `open_readonly()`（symlink 检查、版本集合、`sessions` 表与 7 列类型、主键只有 `id`）。两个模块改调叶子；`release` 由"只查版本号"升级为结构校验，比原来更严。

放行依据（真实库实测）：`end_reason` 有 `agent_close` 2131 / `cli_close` 399，`source` 有 `subagent` 1989，`ended_at` 3679 行全 >0，`model_config` 4271 条全部合法 object、0 条 invalid——结构与语义都与代码期望一致。

附带修正：`test_release_workflow` 固件的 `sessions` 只有 5 列（缺 `parent_session_id`、`model_config`），且 `INSERT` 未写列名；已补齐 7 列并显式列名。这是与版本号同源的第二个"测试环境漂移"。

门禁 `MetadataVersionSourceTests` 双向反证：往 `release.py` 加回字面版本 → 失败；从已知集合移除 33 → 失败。

解环：`bridge ↔ release`（`97491b3`）——全仓循环依赖归零。

**为什么前四次都没做成**：每次都想"把调用点往上挪"。但 `release` 需要 Store 的连接管理、`release_target`、`_has_conflicting_writer`，于是 `_ExistingStore(Store)` 继承 Store 再覆盖 `__init__` 跳过建库副作用；而 `bridge._finish_turn` 要在自己的 `BEGIN IMMEDIATE` 里应用释放转换。两边各自都对，合起来是死结——上移调用点会破坏"事件已写、释放未完成"的原子性，这正是当初排除它的理由。

**这次换的是切法**：不问"谁调谁"，问"释放到底是什么"。

- `turn_fence.py`（182 行，零项目依赖）——持久化的 turn fence 状态机
- `origin.py`——身份类型，`key()` 是唯一的所有权判据
- `release_fence.py`——fence 的 schema（10 条 DDL：3 表 + 7 触发器）、资源释放转换、canonical 发布路径

`bridge` 现在调 `ReleaseFence.resources()`，**同一个连接、同一个事务**，原子性原样保留，且不再 import `release`。`release.Release.install` / `._publish` 变成叶子的 `staticmethod` 别名（`is` 同一对象），`release_resources` 保留为薄委托——所有既有调用方一个字都没改。

**证据**：294 项定向测试 OK；fence DDL 用 AST 提取与 HEAD 逐条比对，10 条完全相同；`resources()` 主体除缩进外与原文一致；26/26 产品模块可独立 import；`_ExistingStore` 仍然继承 Store（它确实需要），但依赖方向变成单向。

**门禁** `test_no_cycles.py`：全仓无环、`bridge` 不得 import `release`、`TurnFence`/`Origin`/`ReleaseFence` 各只在一处声明。双向反证：重新引入 `from .release import` → 2 项失败；在 `bridge` 里重复定义 `Origin` → 1 项失败。

**依赖终态**：`release → bridge`（单向，Store 的连接管理确实是它的依赖）；`bridge → origin, turn_fence, release_fence, recovery, skills`；三个叶子零回边。没有为了追"零依赖"把 Store 拆成碎片——那只是把复杂性推给调用方，过不了 Deletion Test。

僵尸任务排查（2026-11-30，只读）：

- **活跃僵尸 0 个**。`queued`/`running`/`cancelling` 口径下没有任何任务；此前记录的 `79476c0be46f4274` 现为 `completed`（gateway 重启时的恢复逻辑已处理）。
- 任务库分布：`closed` 815、`completed` 388、`unknown` 92、`cancelled` 25。
- **92 个 `unknown` 不是僵尸**：它们是产品语义里的正确终态（native 会话中断后不做猜测），属真实历史记录而非结构性垃圾。删除等于删历史，需产品决策，未动。
- `release_fences` 551 条，**孤儿 0 条**（每条都能对应到现存任务）。
- 唯一真垃圾：`turn_fences` 1 条，任务 `16521aebe1734e20`（`pid_not_found`）已在 tasks 表中不存在。一条记录、零业务影响，未动。

状态词表归位（`task_states.py`）：

任务状态此前散落为 60+ 处字符串字面量，且 `ACTIVE_STATES`/`SETTLED_STATES` 声明在 `bridge`。现在 `task_states.py` 是权威词表（9 个状态 + 两个集合 + receipt 状态常量），`bridge` re-export、`native_continuity` 直指。门禁 `test_task_states`：任何赋给 task 的 state 字面量必须在词表内（按变量名排除 `receipt`/`safe_receipt`/`previous`，因为 receipt 的 `state` 是另一套只含 `released` 的语义）。反证：把 `'cancelling'` 改成 `'canceled'` → 2 项失败。

**字面量仍留在调用点**：`task['state'] == 'cancelling'` 比常量更易读，改常量只会牺牲可读性换形式统一。门禁是把关的地方。

`run_native` 阶段标记（`agy_native.py`，1353 行含注释）：

给 1323 行的单函数插入了 15 处阶段标记，**只加注释，AST 逐字节相同**（`ast.dump` 比对 HEAD 与工作区：`identical: True`，2651 → 2681 行）。

阶段划分来自控制流分析，不是猜的：

- **Guard and identity**（1361-1368）先拒绝已取消的 turn，再取得归属；`owner`/`binding` 从这里才开始存在
- **Teardown machinery**（1369-1493）四个嵌套函数（`unload`/`check_cancel`/`flush_before_cancel`/`cancel_cleanup`）在任何可能失败的代码之前定义，保证每条退出路径都有出口
- **Session bootstrap**（1494-1542）拉起会话、选定 mode、绑定 turn
- **Event emission**（1552-1592）操作者能看到的一切都经这一个 wrapper
- **Prompt dispatch**（1593-1615）断言本轮仍可开始，再发 brief 读首次响应
- **Decoder state**（1616-1683）本轮到达了什么、已报告什么、什么仍被认为在运行
- **Turn loop**（1787-2576）每轮重载历史、与增量视图对账、判定是否已到结局

循环内部再分五段：per-pass guard / reconcile（1817-2203）/ observation（2204-2259）/ dialogue claim（2260-2370）/ outcome classification（2371-2442）/ settlement（2443-2566）/ review and drain。

**为什么不进一步拆**：1817-2203 这 387 行读 **50 个外部名字**，并且突变 `owner.pending_drained`、`owner.pending_retry_state`、`owner.drained_public_text`、`owner.drained_line_pending` 四个可变缓冲区，还调 `emit` 与三个 `_note_*` 闭包。抽成函数要么传 50 个参数，要么传整个上下文对象——两条都是把复杂性从"一个长函数"搬到"一组紧耦合函数"，Deletion Test 否掉。四个 teardown 嵌套函数同理（闭包捕获 `owner`/`binding`/`cleanup_token`）。

**这一批做了什么、没做什么**：做到了"1323 行可以分段读、每段能说出职责"；**没有**降低复杂度，行数还多了 30。这是可读性和后续拆分的前置条件，不冒充架构改进。

独立复审（AGY g4a，只读任务 `59eab2b04d904a7d`，165 事件）：**三条结论全部不成立，七个缺陷全是真的**。

这是这几轮里最有价值的一次复审——它找到的每一处，我的自检都放过了：

**① 状态门禁比声称的弱**

- `_assigned_task_states()` 只匹配 `obj['state'] = 'x'` 与 `.update(state='x')`，**漏掉 `dict(..., state='completed')`**，所以门禁实际只看到 8/9 个状态，`completed` 从头到尾没被检查过。
- `RECEIPT_NAMES` 放了 `'previous'`，而 `previous` 是通用名（`agy_native`/`agy_replay`/`native_continuity` 都在用），`previous['state'] = 'canceled'` 会被静默跳过。
- `test_the_vocabulary_covers_every_state_the_code_writes` 断言写成 `written - ALL_TASK_STATES`（和上一个测试重复），真正该查的是 `ALL_TASK_STATES - written`。

**② CI 还漏三个门禁**：`test_reporting_timecheck`（events.py 模块边界不变式 + skill 契约 + 跨语言 fixture 一致性）、`test_agy_aliases`（三方别名一致性）、`test_runner.RunnerContractTests`。

**③ 我加的 7 处阶段注释边界或描述是错的**。最直白的一处：`Guard and identity` 写"nothing above this point may touch the store"，而上面 1348 就在 `ensure_current(store, task)` 写库。

**修复**：

- 门禁改为**按值判断**而非按变量名排除：`receipt` 写入必须在 `RECEIPT_STATES`（新增，含 `released`/`not_prepared`/`unknown`），除 `receipt` 与 `dict(...)` 外的一切写入必须在 `ALL_TASK_STATES`，`dict(...)` 落到合集兜底。扫描补齐四种形态（下标赋值、`.update()`、`dict()`、`{**base, 'state': …}`）与 `IfExp` 双分支。扫描命中数 27 → 44，九个状态全部可见。
- 三条反证：拼错状态 → 2 项失败；**task 写成 receipt 状态 → 1 项失败**（原来漏掉的洞）；从词表删一个状态 → 2 项失败。
- CI 补上三个文件（本地 22 项 OK / 7 秒）。
- 注释回到 `d890b4e~1` 重做，每条只描述它真实覆盖的范围，逐条核对"注释后第一条语句"。

**教训**：`ast.dump` 相同只证明没有改逻辑，不证明注释描述准确；测试全绿只证明门禁没报错，不证明门禁看到了它该看的。两件事都要靠独立复审去撞。

CLI 错误边界（`collab.py`，`06c37b6`）——收尾前修的最后一个真缺陷。

原行为：除 `ModelSelectionError` 外，一切异常都被替换成 `Action failed; inspect owned task status before retrying`。意图是对的（CLI 跨宿主驱动，原始异常文本带绝对路径、进程标识和上游传输噪声），但把**拒绝**也一起替换了——参数传错的人被指向"去查任务状态"，而他该看的是自己那次调用。这个坑在本轮绊了我两次（`start` 和 `wait`），两次都只能靠读库才弄清原因。

现在的分界：

- `ValueError`（参数被拒、转换被拒）→ **保留原文**，因为那是一句规则陈述：`--client is required for this action`、`active writers must settle first`
- 其中仍然脱敏绝对路径，防止将来某条规则插值了路径
- `ModelSelectionError` → 保留原文（原本就是这样）
- `PermissionError` → **仍然隐藏** —— 告诉调用方"这个任务存在但不是你的"本身就是泄漏，而且他无法据此修正调用
- 其余（IO、sqlite、未预期）→ 仍然替换

验证：`status --task` 用错误 client 仍返回 generic（PermissionError）；`start` 缺 `--client` 现在返回 `--client is required for this action`（ValueError）。6 项新测试覆盖四种分支，82 项 `test_collab`/`test_contract_parity`/`test_omp_bridge` 全绿。
