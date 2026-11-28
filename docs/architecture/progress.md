# Call CLI 架构分析与重设计进度追踪（OCS 分支）

本文件追踪 `architecture/ocs` 分支架构地图、ADR 与收敛待办池从 **Stage 1 (`v0.1` 可用初版)** 到 **Stage 2 (`v1.0` 完整全图)** 的交付状态、基线校验事实、运行态边界警示与独立 `ONS` 审查就绪清单。

> **相关文档**：[ARCHITECTURE.md](../ARCHITECTURE.md) · [file-inventory.md](file-inventory.md) · [dependencies-and-flows.md](dependencies-and-flows.md) · [backlog.md](backlog.md) · [ROADMAP.md](../../ROADMAP.md) · [VERIFICATION.md](../../VERIFICATION.md)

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

## 2. 里程碑追踪：`v0.1` 可用初版 vs `v1.0` 完整全图

### Milestone `v0.1`（Stage 1 — 可用初版，目标 Commit 1）

- **目标**：建立全仓单入口架构文档、5 份核心 ADR、141/141 文件清册、静态/动态依赖与跨语言数据流、Deletion Test 与 `S01`–`S10` 可执行切片池，并通过 `verifier` 只读静态与基础测试门禁提交 Commit 1。
- **交付清单**：
  - [x] `docs/architecture/backlog.md`（Deletion Test 去留矩阵、`S01`–`S10` 全 7 项字段、Wave 并行 DAG、`D1`–`D6`）— 由 `@backlog` 完成
  - [x] `docs/architecture/progress.md`（本进度追踪文件）— 由 `@backlog` 完成
  - [ ] `docs/architecture/file-inventory.md`（141/141 tracked 文件精确清册）— `@inventory` 并行交付中
  - [ ] `docs/architecture/dependencies-and-flows.md`（实际依赖矩阵、循环清单、状态所有权、7 入口/4 后端数据流、重复 vs 语义差异）— `@flows` 并行交付中
  - [ ] `ROADMAP.md` 最小入口扩写、`docs/ARCHITECTURE.md`（12 维度 + N/A 证据）及 `docs/adr/README.md`、`0001`–`0005` — `@spec` 并行交付中
  - [ ] `verifier` Stage 1 门禁校验与 Commit 1 本地提交（SHA 与本轮实测基线测试输出将在 `[stage1-committed]` 后回填至 Stage 2）

### Milestone `v1.0`（Stage 2 — 完整全图，目标 Commit 2）

- **目标**：全文档交叉对齐精确行号、符号级接口注释、测试覆盖与重复计数揭示、`file-inventory.md` ↔ `dependencies-and-flows.md` ↔ `backlog.md` 并行写面校验、记录 Commit 1 SHA 与 `verifier` 实测基线测试输出，并提交 Commit 2。
- **Stage 2 待办项**：
  - [ ] 记录 Commit 1 (`v0.1`) 完整 SHA 与 `git show --stat` 摘要
  - [ ] 逐字记录 `verifier` 在 `b4bcca2` 实测的 Python 与 Node 基线测试输出（通过/跳过/失败数与退出码，绝不挪用 `VERIFICATION.md` 历史计数冒充本轮实测）
  - [ ] 核对 `backlog.md` 中所有并行 Wave（`S01` ∥ `S02`、`S03` ∥ `S04`、`S05` ∥ `S06`、`S08` ∥ `S09`）的写面与 `file-inventory.md` 及 `dependencies-and-flows.md` 完全一致、严格无交集
  - [ ] `verifier` Stage 2 终检并通过双提交清洁度检查（`git status --short --branch`、`git log --oneline b4bcca2..HEAD`、`git diff --check b4bcca2..HEAD`）

### 基线测试实测记录（待 Stage 2 回填）

> **Stage 1 状态说明**：`@verifier` 正在并行执行只读基线检查（Node 6 文件测试 + `test_release_backend.cjs` + Python 6 组基础回归）。在收到 `@coordinator [stage1-committed]` 公布精确观察结果前，本节保留占位记录，绝不预先编造或外推任何通过数字：
> - **Commit 1 (`v0.1`) SHA**：*待 Stage 1 提交后回填*
> - **Node 基线检查**：*待 `@verifier` 实测后回填*
> - **Python 基础回归**：*待 `@verifier` 实测后回填*
> - **未运行项（显式范围限制）**：`test_remote_client_ps.ps1`（本机无 `pwsh`/Windows）、需外部环境变量的原生探针（`RUN_NATIVE_ACPX_TESTS=1`、`RUN_NATIVE_AGY_TESTS=1`、`CALL_CLI_OAR_TEST_DIST`）及真实付费模型端到端调用。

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
- [ ] **待完成（Stage 2 + ONS 对接）**：回填 Commit 1 SHA 与 `@verifier` 实测基线数据，完成全文件交叉链接核验（Commit 2）后，待固定 `ONS` 提交到来时即可启动独立比对审查。
