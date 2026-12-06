---
name: call-cli
description: "Coordinate cross-CLI and cross-device agent tasks: dispatch, monitor progress, answer questions, revise work and accept results. Use for ongoing collaboration with OMP, Codex, Pi or AGY, not ordinary local commands."
version: 1.3.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [acpx, orchestration, omp, codex, pi, agy]
    related_skills: [hermes-agent]
---

# Call CLI · 调 CLI

新建跨 CLI／跨设备协作会话，发起端负责在线协调、实质汇报与验收；Hermes 可以参与，但不是必经中转。复用 ACPX、现有 SSH、公共任务桥与宿主原生能力，不另建调度平台或常驻服务。普通本机命令、纯宿主内部子代理及已有平台负责的编排不必走本技能；接管手动会话另需明确范围。

## 核心方向

目标是从真实 origin 到执行期进度／问题／失败回原会话，用户及发起 agent 都能动态调整正确任务，核验接收与生效，持续续办直至验收收尾。发起端为 OMP、Codex、Pi 或 Hermes；AGY 仅为执行端，不再验收其发起能力。OMP 同样逐层验证，不预设达标。

[当前核心需求](references/core-requirements.md)是唯一维护正本，个人副本仅保留语义镜像。**修改本技能或配套实现前先读；需求变化先更新正本，再同步正文、引用、模板和验收。** 源码支持、安装部署、当前 schema、真实执行和用户收到分别判定，不把目标写成已完成。

## 启动：先确认来源、能力与范围

1. **一次逻辑启动检查**：[维护源与安装检查](references/maintenance.md)覆盖 call-cli、本轮参与 CLI 的协作 skill；任务所选 skill 另查来源／版本、目标可读性与采用。记录 installed／available／unknown，查询失败不称最新；同任务 status／续轮复用结果，不重复全检。检查不是升级授权。
2. **在哪里、做什么**：按[设备发现约定](references/devices.md)复用私有清单或本任务现有别名，确定目标绝对 cwd、输入、写入范围、产物和验证。由协调者按任务自然判断普通目录（不强行 Git 化，按需仅对授权任务目录 `init-repo`）／单仓直接推进（保护用户既有改动）／**仓外同级** worktree 隔离（不用每次问用户开关）；需并行或隔离时由 Hermes 在派工前准备 worktree、明确收敛目标并经既有 `cwd` 派发（**本版本源码**，详见[宿主分支](references/hermes-host.md)与[核心需求](references/core-requirements.md#hermes-透明-gitworktree-管理未部署源码候选)）。跨设备文件不自动同步；复杂任务用[任务模板](templates/task.md)。
3. **真实返回路径与责任方**：先核验发起宿主如何消费事件、收原会话输入与继续行动，再选入口与执行端；跨轮任务及短命发起方按[生命周期责任](references/coordination.md#单一-owner-与有效上下文)明确持续协调与收尾。命名 runtime 或 client handle 不是认证来源；保存设备、DB、client/task/session/turn、原生 process 与 cursor，不能猜“最近任务”。

| 入口 | 来源与回流 | 使用条件 |
| --- | --- | --- |
| Hermes `call_cli` | 宿主捕获真实来源；原生 terminal 通知桥 | 只用当前实际加载的 agent／动作；先读[宿主分支](references/hermes-host.md) |
| OMP `call_cli_omp`（实验性） | 原生 ctx 注入身份；受管 1 秒 wait0 轮询后 followUp，不是推送或 steer | 仅在新建自有 RPC 实例以 `omp --mode rpc --no-ui --no-extensions -e /absolute/call-cli/omp-extension.mjs` 单次加载；先读[依赖与加载边界](references/deployment.md#omp-实验性宿主适配) |
| 通用 `collab.py`／已安装包装器 | 私有 client handle；发起端自己消费短 wait 并向原会话转述 | 按[在线流程](references/online-collab.md)核对当前 help；不宣称 chat/thread 绑定或自动回注 |
| 原生 ACPX | 命名会话、流与控制能力依适配器 | [独立短测或诊断](references/native-commands.md)，不绕过已登记任务再执行一遍 |

旧 schema 缺动作时，先核验已有受支持入口及宿主桥；明确通用路径损失和协调者中继责任。需要新工具快照时才考虑宿主支持的重载／新会话，`/new` 不是普遍唯一解，也不会让新来源取得旧任务所有权。AGY 发起端已取消，不为此补 runtime 标签或替代入口。

OMP 实验适配复用现有 core／writer 互斥：同 session 首次并发请求共用 bind、各 task 独立跟踪；身份不由模型填写。退出或切 session 只停宿主投递，不取消业务。已验零模型 RPC close，不代表普通 TUI、ACP defer、恢复或真实最终业务 E2E 通过；维护检查仍覆盖 call-cli 与本轮实际参与 CLI 的协作 skill，不因新增入口改变检查目标。

## 与主人的协作契约（长期有效）

- **分工**：小黄做需求对齐、派工、中途纠偏、验收、汇报，并调用主人拿不到的资料（搜索、知识库、hindsight、会话记录、Linear）；**代码由执行端写**，小黄不自己改实现——只在主人在场且明确点头时做极小修。伸手进代码会与执行端抢同一个文件，也会让"我复核"变成"我自查"。
- **协调是否有作用，看三条**：①主人少追问一次 ②卡住到被发现的等待变短 ③我因此改了做法（改方案、改代码、撤回结论）。报告篇幅、任务数量、`completed`、测试数量都不算效果。
- **执行端是 subagent，不是顾问**：背景写进任务包（它看不到我的会话）、探针先行、过程看形态、产出我按 `file:line` 复核、失败我止损并 `close` 释锁。
- **能力尽量收敛进 `call-cli`**：能算的（形态、预算、证据、门禁）写成代码与子命令，别留在提示词里靠记性；方向与结论留给人。
- **阶段收口一次性完成**：合并 → 全量测试 → 推送 → 部署 → reload → 真实冒烟。不在中途零散上线；分支绿了也先放着，等这一阶段整体收口。

## 当作 subagent 调度：执行端是下属，不是顾问

把 AGY／ONS／OCS／kiro 等当自己的 subagent 用时，责任不转移：

- **简报要给"我的认知"，不只给任务**：执行端看不到我的会话，也不该重新发现我已知的事。规格固定六段：①目标（要改变什么处境）②我的判断（为什么这么解、真正风险在哪）③已知事实与证据（`file:line`、跑过的命令、已有实现）④边界只写真正不能碰的（生产数据、凭据、对外发布、别人的写入面，以及改了必须让我知道的语义变更）；**不列文件白名单、不列禁用清单**——需要动别的文件才能做对就动，报告里说明原因。宁可为正确性多做一个必要步骤，也不为整齐缩小解法⑤验收（先红后绿的具体判据）⑥**我可能错在哪**（明确写出，别让它照着我的错走）。缺了 ② 和 ⑥，它会用默认判断填满空隙，最后我得逐条纠正。
- **派工前先查仓库里有没有现成的**：写规格之前 `rg` 一遍关键词和测试名。这一仓库里「要新建的东西」不止一次其实已经写好、只是没接线（隔离工具、收敛工具都是）；不查就会让执行端把已有实现重写一遍，还多出两套语义。规格里直接写明「已有 X，本轮只接线」。
- **先探针再真任务**：该 agent／model 近期没有成功记录时，先派一条只要求回复固定短语、专用 scratch cwd、三分钟封顶的探针；判据是 `completed` 且真拿到那句话。探针不过就不再往上堆真任务。
- **预算按模型分档，不按统一死线**：慢而强的执行端（如 OCS swarm）探针通过后给足时间，但要求它在第一个 wave 后先落盘一版阶段性结论，之后按文件变化判断进度；快到但浅的执行端则相反。用同一个截止时间卡所有模型，等于用最慢的那个惩罚所有人，或用最快的那个腰斩思考。
- **判停看事件是否还在流，不看文件多久没动**：慢模型在做长设计时可能几十分钟不写文件，但工具事件持续在走——那是思考，不是卡死。只有事件本身停了（或长时间只在同一处打转）才介入；中途发指令会打断它已经积累的上下文，代价大于等待。
- **看过程，不只是产出**：`agy -p` 只看最后一段文字，协调的价值在于中途看形态——它在读、在写、在绕圈。用本仓库的 `pulse.py`（`python3 ~/code/call-cli/pulse.py`，一行一条：运行时长、事件种类、工具分布、近 15 分钟 cwd 写入数）代替通读事件流，上下文只留判断所需。
- **卡住先校准，再决定去留**：`tool churn, nothing written` 说明它在原地读，不是在思考——发一条定向指令（缩小范围、指明先落盘什么、给出验证命令）。校准后仍无变化才取消，取消即 `close` 释锁。干等和直接杀掉都是把协调责任推给时间。
- **我是 owner**：它的报告是原料不是交付。采纳前复核关键断言（读 `file:line` 或跑它给的命令），对外只讲我的判断与差异。无产出就取消并 `close` 释锁，不留僵尸任务，也不让"派过"代替"做过"。
- **验收要能判别**：验"顺序"时不要事后读状态——执行端可能已经补写，测试永远绿。要在事件提交处内联检查（例如包一层 `Store.event`，提交返回后立刻读 observation），再拆掉修复确认它变红；否则你证的是最终一致，不是顺序正确。
- **`accepted` 不是送达**：`dialogue` 返回里 `status=accepted` 只证明进了队列。只有 `returned` 才算执行端收到；`not_sent` 表示从没发出去，传输层崩溃时最常见。汇报"我说了/它改了"之前先读 `commands[<cid>].status`，别让 `accepted` 冒充成功——我自己就栽过这一次。
- **执行端死了就换人，不重发**：AGY swarm 会在 ACP 传输层静默死掉（`transport I/O error`，实现一行没写）。先 `ps` 确认无残留进程，再 `release_only(abandon=true)` 释锁（业务态记 `unknown`，不宣称停止）；已落盘的 RED 测试是资产，换 OMP 在**同一 worktree** 接着做，比重派整条任务省得多。
- **同轮只留一条自由插话**：单槽门禁会拒绝同一绑定轮的第二条自由 `dialogue` 并报出在途 `command_id`。要发第二条就用 `target_command_id` 取代或先 `withdraw`；并行"提醒 + 纠偏"是被故意挡住的。
- **close 时读 `coordination_ledger`**：每条话说没送到、等了多久、之后形态变没变（`delivered`/`claim_latency_s`/`effect` 五类）在结轮与 `close` 时封存。判断自己这轮协调值不值，看这个，不看任务数。

## 在线协调：消费、判断、接续

- 用数值 `seq` 增量消费公开事件，有界 `wait` 给原宿主输入让出控制权；心跳仅是唤醒，不是完整记录。区分事件产生、持久化、回注、协调者消费与用户实际收到；SQLite 保留全量记录，常规 `diagnostic`、`skill`、中间 `answer` 与连续相同 `stage` 在实时推送层降噪不刷屏，实质阶段、待决策、`attention_required` 与终态及时转述，不逐 token 或重复心跳刷屏。
- 发起 agent 根据偏差／阻塞在授权内主动协调，不只转发用户；有授权下一步时应实际接续，不以派发或单轮进程退出当作整体完结。问题保留精确 `question_id`（或**安装后以实际宿主 schema 和新 runner 为准**的互斥数组 `question_ids`，禁止 trim/CSV/重复/空值，仅 `command_id` 幂等规范化集合顺序），能自行决定就回答并观察续轮；真正需用户决定才回原会话询问。多个待答问题逐条或按 `question_ids` 结算，不能提问后失去后续责任；未完 `incomplete_question` 片段不由绑题答问或任何普通未绑修订误清，仅可由显式 `dialogue(..., blocker_interaction_seq: int)` 复核并在 `returned`+回放证据+无未决正式题+最终回答后选择性核销。
- 公共 runner 每 600s 至多发一次复核请求，长期活跃、仅工具空转（`tool_churn_only`，无实质阶段或答案变化）与静默共享冷却；发起 agent 读精确 task/turn/seq 和真实现状后选择等待、明确介入或取消，不将提醒自动升级为终止，也不必逐条转给用户。Hermes/OMP 不接收硬 timeout，旧 CLI/Python 显式硬预算仅非常规兼容且未清除仍生效；受支持 reply/intervene 可 clear_timeout，queued 拒绝清除，unknown 不绕锁。具体多问与介入替换契约见调用手册；入队不证明已消费，通用 CLI 依赖活跃 owner 轮询。
- 用户修订按精确 task 与稳定 `command_id` 传递；重复提交沿用同 ID。**steer、queue、cancel+resume 是不同语义**：先查所用栈的真实能力，再明确采用方式。当前 Shared Runtime 拒绝 steer；`intervene` 是取消、结算、同 session 续轮，不是无损热修改。详见[控制语义及生效判据](references/online-collab.md)。
- 区分命令已保存、待续轮、执行端已接收与结果实际体现；`pending/queued` 不等于生效。绑定目标 turn 的事件、修订相关结果与产物验证，不凭自报或状态名判定有效。旧 runner 完成不等于新轮完成；续轮重新跟踪实际 process/turn。
- 只汇报有用变化；静默不等于失败，alive 不等于有进展。`unknown`、断线或工具失败先按原句柄对账，不换模型、换通道或新派任务盲目重放。公开 SDK 不可观测的权限决定如实写未知。

## 权限与任务材料

授权决定业务范围；**新启动**的 `OMP`/`Codex`/`Pi`/`AGY` 默认启用 `native-skip`（经各 CLI 原生参数与模式跳过交互审批、CLI 沙箱与目录限制，不仅父级 `approve-all`），同时严格保留业务范围、`origin`/`controller` 身份隔离与 `write` 单 writer 互斥（中继或并发只读任务仍保持 `write: false`）。现有运行中/历史任务不打断、不扩权；不改任何 CLI 全局用户配置、上游包或凭据。AGY 显式 `--agy-approval approve-all|approve-reads` 保留非 skip 兼容，Dynamic 在默认 `skip-permissions` 下直接原生执行 `/run-workflow` 而不再阻塞自造脚本审批，显式非 skip 才要求精确 `permission`。新 AGY 默认 `ocs`，裸简称 off、后缀 s 原生 Swarm、t 原生 Teamwork 源码候选；显式模式须匹配，缺广告不降级。内部角色、分工、审批策略及权限由 AGY 原生负责，桥不设置父写／子只读或子权限证明门槛，不改 AGY 配置和调度。公开问题／审批事件沿现有机制传递，无事件明确不可观测；native 问题用绑定原 `question_id` 或互斥 `question_ids`（**本版本源码；安装后需宿主重载 schema 与新 runner 后生效**）的 `dialogue`（单次 prompt 仅 `returned` 时清题写 `answers`，无事后零发送补结算；`withdraw`/替换释放绑定 ID，不误清 `incomplete_question`；取代非增长 `incomplete_question` 需显式传 `blocker_interaction_seq: int` 且与 `question_id`/`question_ids`/`withdraw` 互斥，零新账本），普通 `reply` 共享同题集校验并保留既有合并正文；Dynamic（**本版本源码**）`dialogue` 答题绑定原 `question_id`（或显式 `question_ids`，在 `CALLCLI_DIALOGUE` 转发 `question_ids` 与完整 `questions` 原题元数据，保持单题与普通未绑头逐字节一致；仅 `returned` 时清除所绑问题并写入 `answers`，其余或新到正式题仍阻塞）与 `interaction`，而 Dynamic 未完半行片段直接对账并保留 `unknown`/HOLD、不暴露 `incomplete_question` blocker，且遇 `blocker_interaction_seq` 时显式拒绝（发送前失败并保留 HOLD），绝不静默丢弃字段并结算。正常公开结果与精确卸载不要求逐成员 add/kill、不宣称后代全停；Teamwork 首次委派返回不是完成，观察边界见[模式合同](references/agy-models.md)。fatal/异常 unknown 主动回流，不自动重放；源码、安装与用户实收分别验（源码候选在部署与宿主重载前不对运行中会话生效）。

方法材料先本地选择，不足再按相关性、维护来源与实质更新找公开候选；[任务技能传递](references/skill-passing.md)提供 required／optional／reference 快照与逐轮读取／采用核验。暂存、读取、自报采用、独立验收是不同证据；传递 skill 不扩大业务权限，也不默认全局安装。

按[生命周期责任](references/coordination.md#单一-owner-与有效上下文)保留单一 owner 和同写面唯一 writer。复用公共核心、发起端适配、执行端适配及工具链／skill 传递的小接口，仅隔离真实差异。已有平台编排的工作交回其 owner；不建立竞争调度。Git 发布、部署、系统安装、凭据操作、其他 profile、服务重启及删除无关文件须有针对性授权；已授权同目标发布的普通返工按原权限继续，新增目标或重要权限变化再确认。普通派工或维护检查不包含这些权限，详见[发布边界](references/deployment.md)。

Hermes native task 在旋转式 compaction 后仅可沿同一已验证 profile 的 committed compression metadata，由 SID 新段续办原有 task；不能据此接管其他 session／subagent。细节与 fail-closed 边界见[Hermes P1 连续性](references/hermes-host.md#轮转压缩后的同源任务访问)。

只负责派工、短 wait 和转述的中继使用 `write:false`；在同一 cwd 发起内层 writer 时，中继不占用写锁。只有实际修改该写面的执行任务声明 `write:true`。scratch cwd 可用于职责隔离，但不是同 cwd 中继的必要条件；不要通过另一个 DB 或放宽锁绕过占用。

**Hermes 透明 Git/worktree 隔离（未部署源码候选）**：纯标准库薄辅助 `git_worktree.py` 不建策略状态机、不改 `bridge.py` 写锁与工具 schema；是否使用普通目录、单仓直写或**仓外同级** worktree（避免仓内 `.agents/worktrees/*` 与仓根触发父子锁冲突）由协调者自主判断。需隔离时保留相对子目录偏移并通过既有 `cwd` 派发，派工与用户通告写明 **“Git/worktree 由 Hermes 管理”**、分支／检出 `worktree_root`（有效 `cwd`）、`device`、基线 `base_commit` 与收敛目标（保持正常成功链路简洁，不设繁琐字段/全员停机硬门槛）。worktree 只隔离检出文件，不继承主仓脏文件；建树或路径/复用校验失败时 fail-closed 停工报错，严禁回退写入原目录；续作在确认前序停写后优先串行复用同检出。

已结束 owner 的旧任务可沿[分动作恢复](references/hermes-host.md#已结束-owner-的旧任务)处理：只读查看不续跑；显式接续绑定 expected_turn/command_id 与当前 controller，关闭/对账须 exact-record fence。保留回执 recovery card；coverage 为 uncovered 或 pre_exit_hook=false 时，不宣称已交接或退出前会自动拦截。

## 验收与收尾

发起端读真实回答与产物、检查范围并运行必要验证，再报告整体完成／部署状态。`completed`、exit 0、进程退出和执行者自报都不代替业务完成与验收；协议 unknown 与产物通过分别记录。共享 runner 与 OMP 适配只原样交付精确 task/turn 事实与注意事项（终态原样交回），不知道业务目标，不依据 `group` 或已跟踪任务自动做项目级停工判定或生成伪小结。协调者在明确真实目标与接续事实后判断与收尾：已独立验收即报完成；有授权下一步就实际接续，并明确区分**单分支停**（某支已停但同目标仍有已确认活跃执行或已确认唤醒）、**等待有效执行**（同目标存在已确认运行中的执行或已确认接续/唤醒）、**整体/全局停**与 **`unknown`**（`unknown`、`queued`、空心跳、exit 0、未确认唤醒及同源无关活跃任务均不作接手续作证据）；仅当真实目标未验且无授权下一步及同目标已确认接手的执行或唤醒时，由协调者复用现有通知向原会话报**一次**『工作已停，未完成』小结（含已验、未完、停因、谁/什么条件能恢复及是否需用户动作；不建常驻监工，不新增状态机/数据库/宿主 hook，不承诺进程或宿主异常终止后仍送达）。取消回执不等于停写，确认结算后才续作；未知结果保持资源占用并对账。结束后关闭自有会话，读回当前实现要求的 no-session，清理自有 watcher／临时材料；不能为清理成功改写失败历史。

**不保留插件目录备份，GitHub 就是正本。** 宿主会把 `~/.hermes/plugins/` 下任何 `call-cli.backup-*` 当插件加载，runner 实际执行备份里的 `runner.py`，对正式目录的部署看似生效实则无效。回退用 git（tag/commit），不复制目录；改完先确认 runner 进程命令行指向 `plugins/call-cli/runner.py`。

**隔离树收口：`converge` 必须带 `verify_cmd`，否则永远不会清理。** `close` 不收获、不合并、不强删，只清「干净且仍在 `base_commit`」或「已并入 `target_branch`」的树，其余给 `retained_with_reason`；`converge` 不带 `verify_cmd` 时一律返回 `integrated_unverified` 并保留树。修复前的旧任务 `isolation` 里没有 `base_commit`，`close` 会拒绝猜，只能先在主仓确认 `is-ancestor` 再手工清。`list`/`status`/`close` 默认 `detail=compact`；要完整结果正文或排障字段时显式传 `detail='full'`。

**两条墙钟断言在全量并发下会偶发抖动**：`test_interruption_continuity` 的 `assertFalse(thread.is_alive())` 和 AGY 的并发 fixture 都可能在整套连跑时超时，单独复跑通过。看到它们红，先单跑复验，不据此判回归；也不要靠调宽超时掩盖。改成"断言调用契约"时要能突变验红，别落成 `0 < limit` 式同义反复：静态假时钟会让 `poller.select()` 真睡而钟不动，测试变挂死而非失败。

**跑测试一律用固定解释器**（`~/.hermes/tools/python-3.14.9+*/bin/python3`，SQLite 3.53）。用系统 `/usr/bin/python3`（3.9 + SQLite 3.51）会让 `test_pulse` 的 WAL 用例报 `disk I/O error`，在 main 上同样复现，是解释器差异不是回归。

**`dialogue` 的 `accepted` 只是入队**：目标轮次已提交 prompt 时，命令停在 `accepted / delivered=false / effect=unsent`，靠 ledger 读回才知道有没有真送到。轮次结束时仍 `unsent` 就作废重开新一轮，不当作已生效；这也解释了历史 `not_sent` 全部发生在轮次被 cancel／intervene 换掉的时刻。

**并发派工别都开 60s 心跳**：每个后台进程心跳会带约 12KB 上下文回灌，三路并发就把协调者的上下文吃光。长任务只留完成通知。

**无 ID 的工具终态要按顺序结算，不要按批次**：OMP 会发没有 `tool_id`、没有工具名的裸 `failed`/`completed`。拿"整批同构"去猜必然出错——批次里只要混进别的工具，失败就会被摊到错误的编辑上（实测把失败编辑算成成功）。用一个栈，让裸终态结算最近开出的那个工具；孤立失败单列，不强行归属。判据要拿真实任务锁死（`48ab4953`→4、`18bff383`→8），合成反例只作补充。

**`dialogue` 投递可能慢到半小时**：目标轮次忙于执行时，命令会停在队列里等——实测 `accepted→claimed` 801 秒、`claimed→returned` 1527 秒。急的改向用 `intervene`，不要发完 `dialogue` 就等。

**gateway 重启不能从宿主进程内部发起**：`hermes gateway restart`、`launchctl kickstart`、`launchctl bootstrap` 都会被生命周期守卫拦下（SIGTERM 会先杀掉发起命令）。在 mac 上可用独立登录 shell 绕开进程树：`ssh -f -n localhost "sh <脚本>"`，脚本里先 `sleep` 给回复留时间，再 `launchctl kickstart -k gui/$(id -u)/ai.hermes.gateway`，重启后再跑冒烟把结果写文件，下一轮读回。

**部署后要重启 dashboard。** `dashboard/plugin_api.py` 把插件模块缓存在 `sys.modules`，gateway 的 `reload-plugins` 不会重载它，面板上看到的仍是旧代码。`omp-extension.mjs` 不在 `.py` 批量比对范围内，容易漏；每次部署后按文件逐一 `cmp`。

[验证范围](references/verification.md)区分指导场景、合成协议、真实模型、真实发起端消费及原会话投递；局部成功不外推所有 CLI／设备。把授权内剩余工作持续办完，不把一个切片通过说成整体完成；真正缺授权或入口能力时列精确缺口与候选，不扩大实现。

阶段复盘优先更新项目已有记录和 issue，先定位、读已有正文并去重；对外写入需授权且脱敏、写后读回，不自动关闭未验收工作。复用既有证据，反例推动具体规则修订或撤回，不不断追加通用禁令。详见[反馈与协作维护](references/coordination.md)。

## 按分支读取

- [维护源与安装检查](references/maintenance.md)：每次逻辑启动的检查、更新边界与兼容性。
- [在线流程](references/online-collab.md)：通用命令、问答、介入、跨平台传输与链路验收。
- [Hermes 宿主](references/hermes-host.md)：真实来源、旧 schema、通知轮身份与原生过程观察。
- [原生命令](references/native-commands.md)：权限、SSH／编码、watch、取消与故障定位。
- [AGY 模型与审批](references/agy-models.md)：候选／effort、结果不确定与安全诊断。
- [协议结算](references/protocol-decoding.md)：Shared Runtime、RPC 反例与权威结果。
- [Windows Codex SSH](references/windows-codex-ssh.md)：服务／桌面会话、独立入口及受限客户端。
- [副本与发布](references/deployment.md)：源／个人差异、依赖清单、加载验证及独立部署授权。

项目接口从当前安装与公开 [Loveacup/call-cli 文档](https://github.com/Loveacup/call-cli)核对；这是可移植指导，不携带维护者的设备库存、历史授权或安装认证。
