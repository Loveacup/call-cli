# 给 AI：在线协作手册

本文用于已配置的发起端。先按[配置手册](configuration.md)确定入口、任务库、目标和授权范围。通用入口另支持显式 `release_only`；Hermes 还提供 `reconcile`。资源释放与业务控制不同，完整权限、证明及风险边界见[权威恢复合同](../skill/references/core-requirements.md#写占用恢复合同)；不得自动重放业务。实际调用以当前加载 schema 为准。

## 调用约定

以下 `ENTRY` 表示调用 `collab.py` 的命令，示例使用源码路径。把参数解析到实际环境，不执行占位值；后续调用复用同一私有 DB，活跃任务必须继续使用原 `CLIENT_ID`。不同工具调用之间不要假设 shell 变量自动保留，应使用保存的精确参数。

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  connect --runtime codex

python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID start --device worker-laptop --agent omp \
  --cwd /absolute/target/workspace \
  --prompt '目标、只读或可写范围、产物和验收方法'
```

跨设备使用协调主机已有 SSH 别名。Windows 目标增加 `--remote-shell powershell`，cwd 使用该设备上的绝对盘符路径。发起端的路径不会自动映射到目标；不要把损坏的盘符或引号“修好”后悄悄继续。

- `--runtime` 取 `omp/codex/pi/hermes`：是发起方声明，不是认证。AGY 仅作执行端，不作为发起端或待验入口。
- 同一协调主机、有效 OS 用户和 `--runtime` 的新连接可查看 runner 已不活跃的已结算或 HOLD 任务。跨连接续轮必须带 `--expected-turn` 和稳定的 `--command-id`。`CALL_CLI_PRINCIPAL` 仅用于测试覆盖默认主体；旧 UUID-only 任务不会自动绑定新主体。
- `--agent` 仍取 omp/codex/pi/agy。新 AGY 默认 `ocs`，不按任务自动换模型；小写 `oc/oa/4c/4a/4h` 裸简称全部 off，加 s 为 native Swarm，加 t 为 native Teamwork 源码路径（须有命令广告，无 fallback）。简称与显式模式／路由冲突拒绝，完整 advertised ID/family 保持兼容。详见[简称与模式合同](../skill/references/agy-models.md)。旧任务不回填、其他 CLI 不变；源码、部署和真实业务验收分开报告。
- `--write` 声明已授权编辑／测试与单 writer 目录占用互斥。**新启动**的 OMP/Codex/Pi/AGY 默认启用 `execution_policy: native-skip`（AGY 默认 `agy_approval: skip-permissions`；OMP/AGY 在 POSIX 与 Windows 均原生传参跳过审批与 CLI 目录限制，仅 ACPX Shared Runtime `fs/*` 回调仍受 `cwd` 子树限制，作为待 PM/用户决策的公开上游缺口），同时保留业务范围与任务/controller 身份隔离；仅 AGY 支持显式 `--agy-approval approve-all|approve-reads` 退回传统审批。缺 `execution_policy` 的既有运行中与历史任务不扩权，续轮保留各自原策略；源码改动在受支持部署与重载前不对运行中宿主生效。
- `--backend oar` 是可选实验入口，仅用于新建本机 AGY 单代理任务。将 `CALL_CLI_OAR_DIST` 指向包含 `dist/` 的 `@botiverse/oar` 包根目录（已验证的集成夹具版本：0.121.0，Node.js 24+）。不指定时维持原路由，依赖缺失时不换后端或重跑。同一任务不能中途换后端。默认测试不要求 OAR；设置 `CALL_CLI_OAR_TEST_DIST` 指向上述包根后运行 `python3 -B -m unittest -q test_oar_coexist`，可验证真实 OAR 库和模拟执行端的集成，不等于真实 AGY 验收。
- `--resource` 可显式标识跨设备同步工作区；不同别名、路径或 DB 不得用于绕过单写者约束。
- 常规协作省略执行 timeout，先由发起 agent 复核再决定介入或取消。Hermes/OMP 模型工具拒绝 timeout（包括旧缓存参数）；这不是 shell 权限边界。CLI `start --timeout SECONDS|none` 与 Python `start(timeout=...)` 保留非常规显式硬预算能力：旧值不自动清除，仍作用于 SDK timeoutMs、runner T+90 取消及 Hermes 存量轮 terminal T+180，不是提醒或精确总墙钟/费用上限。无预算轮等待 prompt 接受最多 120s，超出请求取消并保留 unknown/占用；连接与控制限时不变。
- native 不设硬执行 timeout。Swarm／Teamwork 正常请求依公开 end_turn、完整 load、无活动工具／待答问题和当前结果，再精确 unload 与负向读回，不要求逐成员 add/kill。Teamwork 委派 RPC completed 不是业务完成；异步问题及修改沿同 owner 的 dialogue，带 expected_turn／稳定 command_id／问题原 question_id。取消只转达一次 native cancel，停止未证如实 unknown、不重放／强杀；不把旧 cleanup 样本当新薄桥证明。详见[模式合同](../skill/references/agy-models.md)和[验收索引](../VERIFICATION.md#current-acceptance-index)。
- 面向用户的汇报严格由事件与实质进展驱动（产物、已验证结论、阻塞、待答问题、风险、带明确建议的重大取舍），**绝不按固定时间间隔刷消息**；授权内常规可逆工程选择由协调者自主处理，明显挤占主线或重大取舍带明确建议升级用户。公共 runner 在原单循环每 600s 至多发一条 `quiet_notice` 复核请求，即使持续活跃也会触发；静默与活跃检查点共享冷却，取消/结算后不再提醒。事件沿用 `stage + quiet_notice`，附 `notice_kind`（`quiet`/`checkpoint`）、`elapsed`、`turn`、`seq`（**本版本源码** Slice A 经共享 `events.ReviewTracker` 另附脱敏 `review_facts`，含 `progress_state`: `substantive_progress`/`tool_churn_only`/`quiet` 及 `substantive_count_since_review`/`tool_count_since_review`/`failed_tool_count_since_review`/`substantive_idle_seconds`/`last_stage`）；原生输出另含 `task_id`。触发复核时协调者**必须**核查精确 `task/turn/seq`、`review_facts.progress_state`（显式识破只忙工具无实质推进的 `tool_churn_only`）与真实产物，再明确作出“继续等待 / 自主可逆纠偏或介入 / 带建议升级”判断，绝不自动 cancel/close/resume，也不必逐条转给用户；Hermes 机器轮仅在确认消费且无新增义务后才精确回复 `[SILENT]`。OMP followUp 入队、Hermes heartbeat 唤醒均不等于已消费，通用 CLI 必须持续 wait/events，owner 消失时不保证介入或终止。
- 匹配的权威终态界定本轮输入：先按接收顺序消费其前全部有限帧（含答案／问题），再有界等待本地传输退出（默认 2s），不以清理计时丢弃业务尾帧，也不无限等待 EOF。超界保守记 unknown、保留诊断与占用；只终止本轮直接创建的本地传输子进程，不杀进程组／后代／共享 queue owner，也不把本地清理当远端取消成功。
- `--skill MODE=PATH`、`--target-skill MODE=PATH` 或 `--skills-json ARRAY` 在 start 选择 required/optional/reference 技能；Hermes 用同一 `skills` 数组。选择、本地优先发现、固定版本、目标文件读取和逐轮 `CALLCLI_SKILL` 回执见[技能传递](../skill/references/skill-passing.md)。缺 required 回执仅标未验证，不降低已有效完成的业务状态。

## Dynamic Workflows 源码候选

CLI start 显式传 `--agy-mode dynamic --model <完整广告ID或family>`；Hermes/OMP 用 `agy_mode: "dynamic"`。无Dynamic简称；旧 `agy_swarm` 是兼容路由，若显式给出须为native。`agy_worker_model`不适用，子模型tier属于审核Script。`single/swarm/teamwork`可用同一模式字段表达，省略不改旧默认。

在默认 `native-skip`（`skip-permissions`）下，Dynamic 通过 `agy acp --dangerously-skip-permissions` 原生执行 `/run-workflow`，不再额外要求 `permission` 动作手动逐次批准脚本；若意外收到同源 `run_workflow` 回调且存在无歧义允许项，核验 Script 后自动放行。**无论是否 `native-skip`，均必须先真实观察到合法、非空、非 `ScriptPath` 且不超 `128000` UTF-8 字节的绑定 `Script` 身份**；在同 `toolCallId` 建立 `Script` 身份前拒绝 `tool_call_update`，缺失真实 `Script` 的终态保持 `unknown`/HOLD 且绝不结算完成或卸载，建立身份后允许稀疏更新。仅显式传入 `--agy-approval approve-all|approve-reads`（或历史非 skip 任务）时保留以下阻塞式精确审批：收到 `permission` 事件后读取完整 `script` 和 `script_sha256`，由原发起方审核后提交 `permission`（`task_id/expected_turn/command_id/permission_id/script_sha256/decision`，`allow_once|reject_once`）。异源/子 session 回调与畸形冲突更新仍始终拒绝并 HOLD。脚本可能包含任务敏感信息，仅回原来源，不向无关会话转发。

正常读取父工具状态和父公开答案；`native_observation.child_events/phase_logs=unavailable`，不推造子事件。首end_turn仍需完整load与工具完成、审批hash和精确卸载。dialogue只排队到前台返回后发送，非热改脚本/子agent；**本版本源码**下 Dynamic `dialogue` 答题绑定原 `question_id`（或显式 `question_ids`，在 `CALLCLI_DIALOGUE` 转发 `question_ids` 与完整 `questions` 原题元数据，保持单题与普通未绑头逐字节一致；仅 `returned` 时清除所绑问题并写入 `answers`，其余或新到正式问题仍阻塞）与 `interaction`，而未完半行问题片段在 Dynamic 直接对账并保留 `unknown`/HOLD、不暴露 `incomplete_question` blocker，且遇 `blocker_interaction_seq` 时显式拒绝（发送前失败并保留 HOLD），绝不静默丢弃字段并结算。取消、断连或证据缺失保unknown/HOLD，不能自动cancel+resume；close不补造Swarm kill证明。详见[唯一合同](../skill/references/core-requirements.md)。这是源码候选，不是实装/真实用户闭环验收。

## 观察、提问与回复

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID wait --task TASK_ID --after 0 --timeout 5
```

保存返回的 `after`，下一次接续它。观察状态、轮次与公开事件：

runner 通知携带 `task_id/turn/event_id/seq`，`seq` 与持久事件表游标相同；截尾或重新接入后用 `events(after=seq)` 补读，按任务、轮次与 event ID 去重，不把重复宿主回执当成新派工。重要 `stage`、`answer`、`question` 与终态仍保持事件记录；`started/version/model/permissions` 只入库。在**本版本源码**（Slice A `events.classify_event_delivery` + `ROUTINE_DIAGNOSTIC_REASONS`）中，SQLite `Store.events` 仍保持 100% 原始持久化，而 `runner.py:publish()` 实时 stdout（附 `delivery_class`: `action_required`/`milestone`/`review_checkpoint`/`terminal`/`activity`）与 `omp-extension.mjs` 会静默常规诊断面包屑、流式中间 `answer` 帧（终态 `settled` 仍保留 `answer_tail`）与连续重复非 `quiet_notice` `stage`，同时照常投递异常诊断、`question`/`permission`、`quiet_notice` 与终态。工具仅保留安全 ID/name/category/status，同一工具重复状态不再产出事件；每轮最多通知 12 条普通工具状态，失败不受此上限，全部变化仍可 `events` 查询。不是逐 token 通知或 exactly-once 宿主投递承诺。

终态通知携带 `question_ids` 和最近 1000 字公开回答 `answer_tail`；有 pending 介入时附带下一步动作。宿主截尾仍可能丢内容，应补读 events，不用占位回答代替读取。宿主/Telegram 的静默消费与真实路由须独立验收，不能据此关闭 issue #1。

`unknown` 轮的 `answer_tail` 与累计 `answer` 可能仍含工具前文字，仅用于历史／部分结果对账，不是完成证据；须先按终态判断，再验收具体成果。迟到的重复工具更新即使不再产生工具通知，也会重置最终回答窗口；其后没有新回答或待答问题时会保守结算为 `unknown`，不能用旧 `answer_tail` 覆盖该结算。

OMP 与 AGY 的 unknown 现复用原 runner 的主动 attention 通知：携精确 task/turn/seq、originating-session 范围及保留 HOLD/禁止自动重放的下一动作。仅 stage 输出仍是 unknown，不当作完成。OMP 发起扩展通过既有 wait/followUp 对同轮 snapshot/迟到终态去重，新 turn 可再提醒；已入队不代表模型消费或用户收到。收到取消后的 pending intervene 时，由原 controller 消费 Hermes status/events（通用入口 wait）推进一次 successor，继续验实际 target_turn 和修订结果；unknown 不续派。

问题协议使用 `CALLCLI_QUESTION Q1 问题正文`（依次 Q2、Q3）：`Q[1-9][0-9]*` 后接一个 ASCII 空格和非空正文。编号是同一 task/turn 内的逻辑问题身份，不是源 messageId，也不用于授权。相同编号与完整正文指纹（SHA-256 与字符长度）相同的复述只登记一次，保留首个 event token 供 reply；不同编号或无编号的同文问题仍各需一答。同编号正文不同保留独立可答 token，并附安全 `question_note`，不打断收流或覆盖正文。身份计算发生在公开文本截到 8000 字符之前；不持久化或通知超长原始正文。旧事件缺少完整身份依据时保守保留，不凭截断前缀合并。下一轮可重新使用 Q1；历史事件不回写，旧任务已登记的重复 token 不自动合并。

编号问题事件公开 `question_label`、`question_sha256`、`question_length`；同编号不同正文另带 `question_note`。指纹覆盖解码后完整问题文本（含编号、UTF-8 编码），长度为字符数，均在 8000 字符公开上限之前计算；因此两条可见截断文本相同的事件仍可能有不同指纹并分别待答。

解码行缓冲最多 64000 字符；超限仅保留公开前缀，附身份不完整的 `question_note`，不生成指纹、不按编号合并，保守逐条待答，后续行继续处理。

`Q1:`、`Q1.`、编号前多余空格或编号后多个空格不属于该身份语法，按无编号问题逐条登记，不进行宽松推断。原失败公开文本以 `Q1 ` 开头，已符合此规则；该形状的回放已通过，但真实任务仍需部署后的父方验收。

编号身份由持久事件保存，重新打开 Store 或同轮重复提交不重新登记已回答的问题；这不提供 runner 崩溃后自动恢复或 exactly-once 投递。普通同 token 重放、旧轮事件拒收及全部独立问题答完才续轮的规则不变。

native AGY 成功完整 replay 先按 baseline 前缀校验并生成 turn delta，公开事件与 completion 共用它；首次 replay 以有序文本游标允许跨工具块拆分／合并，新增重复同文保留，顺序／正文改写拒绝。后续 load 仍按位置校验，历史重分块可进入 unknown/HOLD；没有真实后续持久 history 重分块证据，不扩展重写算法。工具按 ID 合并有效状态。`native_observation` 保存本轮最后成功／语义变化墙钟时间、安全 pending_tools、question_ids 与 input_available；后者仅表示已注册原 owner 输入能力，unknown/退出后为 false，新 turn 清除旧观察，不证明 worker 活性。

完整问题依换行、新追加的原生工具／用户块或该文本所属前台 end_turn 发布；历史工具原位更新、完整 load、重复快照、异常退出和本地主动提交 dialogue 都不证明背景尾行结束。主动输入前的半行／协议前缀保留原 interaction，单独跟踪同 owner 的原 history 槽位与前缀，阻止 seal/unload。后续原槽位本次确有前缀增长时，换行或紧邻的原生 tool/user 后继块可证明边界；后继可已在前次成功 replay 中存在。整次 replay 校验成功后才按原 interaction 恰好一次发布。无增长时即使追加 tool/user 也不 flush 暂存片段；无边界仍阻塞。新输入同文问题独立保留，可逐 token dialogue 回答后正常结算。不支持任意历史重分块或猜测移位归属；歧义／改写保 unknown/HOLD，不重放、不伪称恢复。

`native_observation.question_blockers` 仅公开 interaction_seq、固定 reason、blocks_completion 和 available_actions，不含片段正文、长度或指纹。正常 incomplete_question 的动作是观察原 owner、显式 dialogue 或经复核取消；阻塞集合变化产生一次安全 stage/notice_kind=incomplete_question，不逐 load 刷屏。明确槽位归属歧义时公开 history_ambiguous；断线等其他失败使用中性 unresolved_question，真实原因保留在 settlement_note。两者动作均为 inspect_origin/reconcile_hold，旧输入能力失效。半行不是正式 question_id，不能当已答；取消不证明 worker 停止或 HOLD 释放。

**本版本源码；安装后需宿主重载 schema 与新 runner 后生效**：正式问题与未完片段并存时，绑题 `dialogue`（`question_id` 或 `question_ids`）仅结算其显式绑定的正式问题 token，普通未绑 `dialogue`（未传 `question_id`/`question_ids`/`blocker_interaction_seq`）无论同交互或跨交互、即使正式 `questions==[]` 且存在最终公开回答，**一律不写入 `replacement_command` 或清除 `incomplete_question`**。取代非增长 `incomplete_question` 片段必须通过显式 `dialogue` 传入 `blocker_interaction_seq: int`（`>= 0`，拒绝 `bool`，`0` 按 `is not None` 处理；与 `question_id`/`question_ids`/`withdraw` 严格互斥，且仅当 `native_observation.question_blockers` 中存在匹配 `interaction_seq` 且 `reason=='incomplete_question'` 时首次受理，同轮单占互斥并可由 `accepted` `withdraw`/`target_command_id` 替换释放，已结算同 `command_id` 重试先于活跃 blocker 校验保持幂等）。多个片段共存时仅清除显式指定且满足条件的目标 `interaction_seq` 槽位；原槽位前缀增长仍优先按原 `interaction_seq` 恢复发布正式问题并继续阻塞直至作答；仅当同时满足命令 `status == 'returned'`、原槽位文本未变（`history[deferred['index']]['content']['text'] == deferred['text']`）、精确 `dialogue_body` 位于 `history[deferred['index']+1:]`（允许前序 `question_ids` `dialogue` 或 `tool_call`）、当前无活动工具、无未决正式 `questions` 且获可用最终公开回答时，才核销该目标片段并在全部 `deferred_questions` 清空后进入 `completed` 与幂等 `close()`（`accepted`/`claimed`/`send_started`/`withdrawn`/`superseded`/`not_sent`/`cancelled`/`unknown` 均不消片段，不写入伪 `answers`）。

- `running`：结合真实阶段、工具状态和产物判断进展；静默不等于卡死。
- `waiting_reply`：读取具体问题，再自行判断或询问用户。必须使用返回的准确 question ID。
- `completed/cancelled`：对应轮已结算，仍需检查真实结果或残留。
- `unknown`：保留任务与资源定位，先对账原会话和进程；不要重放。
- 以下 ACPX 完成／错误规则适用于 OMP/Codex/Pi 及 off／旧 AGY，不适用于 native swarm 的首轮 end_turn：正常 exit 0、本轮有效 end_turn 及最后工具后非空回答，或待答问题 waiting_reply。仅 stage／skill／空输出／工具状态保 unknown，不重放；普通回答不是独立业务验收。
- AGY 一轮公开输出的最后一个非空行若恰为 `⚠ Agent execution terminated due to error.`，即使协议返回 `end_turn` / exit 0，也记为 `unknown`，并在 `settlement_note` 与最终事件中写明“AGY 报告致命执行错误、未完成、结果不明、不自动重放”。该判定只拒绝完成，不代表已知根因；引用、前后缀或其后仍有内容的同类文字按普通内容处理。
- AGY 工具 failed 且最后一个工具事件后无最终回答、也无待答问题时，仅在传输 exit 0、未失败且 end_turn 的情况下，记 `unknown` 并附 `settlement_note`；stage 不算回答。传输失败保留直接的退出说明，不改称工具失败或权限拒绝。正常提问保留 `waiting_reply`，可用准确 question ID 回复；既有 fatal 最终行仍覆盖提问。工具失败后恢复并给出最终回答可 `completed`。协议结束、工具失败和业务结果分别核对。
- `busy: true, task: null`：数据库锁竞争，没有可信状态；保留游标，稍后再看。

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID reply --task TASK_ID --question-id QUESTION_ID \
  --prompt '针对该问题的真实回答'

# 本版本源码；安装后需宿主重载 schema 与新 runner 后生效（多题显式绑定；dialogue 与 reply 均支持）：
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID dialogue --task TASK_ID --expected-turn TURN \
  --command-id STABLE_ID --question-ids ID1 ID2 --prompt '针对所选多题的真实回答'

# 显式复核并取代非增长 incomplete_question 片段（仅 dialogue，与 question_id / question_ids / withdraw 互斥）：
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID dialogue --task TASK_ID --expected-turn TURN \
  --command-id STABLE_REVIEW_ID --blocker-interaction-seq 0 --prompt '复核说明与结论'
```

既有 ACPX 路径逐项或按组 `reply` 后续轮；native AGY 用 `dialogue --task TASK_ID --expected-turn TURN --command-id STABLE_ID --question-id QUESTION_ID --prompt ANSWER`（或多题 `--question-ids ID1 ID2 ...`，或显式片段取代 `--blocker-interaction-seq SEQ`），同运行轮串行送入原 owner。**本版本源码；安装后需宿主重载 schema 与新 runner 后生效**：`dialogue` 与已结算 `reply` 新增 `question_ids: list[str]`（`collab.py` 支持 `--question-ids ID1 ID2 ...` 或重复传参，Hermes `call_cli` 与 OMP `call_cli_omp` 传 `question_ids` 字符串数组），与标量 `question_id: str` 严格互斥（不得同时传入，即使 `question_id=""`；`question_id=None` 与单值 `question_id` 保持兼容）；拒绝空数组、空字符串元素、非字符串元素、同单重复 ID、CSV 逗号字符串与标量联合类型强转，也拒绝用于 `withdraw` 或其他动作；禁止 trim 或改写任何字节，按原始字节精确匹配当前轮未答 `questions`，仅在 `command_id` 幂等意图比对时使用 `sorted(question_ids)` 规范化顺序。`dialogue` 另新增可选整数 `blocker_interaction_seq: int`（`>= 0`、`bool` 拒绝、`0` 按 `is not None` 处理；CLI `--blocker-interaction-seq`；仅限 `dialogue`，`reply` 与 `withdraw` 拒绝），与 `question_id`/`question_ids` 三路互斥，未传入时单题/多题/未绑头不变，零新账本；同 `(command_id, intent)` 重试校验先于活跃 blocker 校验以保持已结算命令幂等。无事后零发送补结算子协议：多题 `dialogue` 仅发送单次 `session/prompt`，且仅在 `returned`（返回 `end_turn`）时原子写入 `answers[qid]=prompt` 并移除全部绑定问题；`accepted`、`claimed`、`send_started`、`withdrawn`、`superseded`、`not_sent`、`cancelled` 与 `unknown` 均不清除问题，处于 `accepted` 时通过 `withdraw` 或 `target_command_id` 替换释放全部绑定 ID。`reply` 共享同一 `question_id` XOR `question_ids` 校验、原字节匹配与 `sorted(question_ids)` `command_id` 幂等逻辑，子集回复保留 `waiting_reply`（并将 `clear_timeout` 延至最后一答），全部问题答完后仍保留既有合并正文行为（总回答数为 1 时取 `answers[0][1]`，多题按 `'\n'.join(k + ': ' + v ...)` 拼接）。RPC 返回只证明输入返回，不证明业务采用。相同 task/turn/interaction 编号和完整正文的问题重述幂等，下一 interaction 可重用编号，旧待答问题不会自动丢弃。协调者持续消费并独立读回结果，不以测试代答冒充真实宿主消费。

## 执行中主动改向或传达用户要求

用户在当前发起 CLI 输入新要求后，由你读取当前精确任务状态，将修订传给目标，不让用户到另一终端搬运：

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID intervene --task TASK_ID \
  --command-id UNIQUE_STABLE_COMMAND_ID \
  --prompt '保留已有成果，只修改这里明确列出的方向与验收要求'
```

同一次提交的重试复用同一个 command ID。`pending/queued` 仅证明提交，不证明改向生效。实现语义是：请求介入 → 原轮取消 → 确认原轮结算 → 同目标会话续轮 → 读取修订结果。继续短 `wait` 驱动和观察状态转换，不宣称无损热修改。

AGY native 自动观察只 load，禁止定时 nudge；显式串行输入用新 `dialogue`，不走本段 cancel+resume。必填 observed expected_turn 和稳定 command_id，可选三路互斥的 `question_id`、`question_ids` 或 `blocker_interaction_seq`（**本版本源码；安装后需宿主重载 schema 与新 runner 后生效**；`withdraw` 时均禁止）；只支持当前 controller、running、launch/epoch 匹配且 accepting 的原 owner。load/prompt outstanding 时仅排队，请求返回后串行发送，task.turn 和 session roster 不变。commands 的 accepted→claimed→send_started→returned 不是业务采用证明；发送不明 unknown 不重放，未发送 not_sent 不自动补发。每输入 interaction_seq 递增，当前 final 必须携带匹配 interaction_seq，旧结果不能结算；待答/待发送命令阻止 seal/unload。新候选 schema 不等运行 gateway 已加载，旧无通道 owner 无能力明确 unsupported，不第二 owner 接管。

回答准入从持久原 question event 提取 token、label、原 interaction、公开正文及完整身份指纹（原字节匹配、不 trim，多题合并入单次 `session/prompt`），随 `CALLCLI_DIALOGUE` 结构头送入原 owner，避免同答案／倒序答问混淆；仅 `returned` 后原子写入 `answers[qid]=prompt` 并移除精确绑定 token，`accepted`/`claimed`/`send_started`/`withdrawn`/`superseded`/`not_sent`/`cancelled`/`unknown` 均不清题，`accepted` 阶段 `withdraw` 或 `target_command_id` 替换释放全部绑定 ID，其余待答与 `incomplete_question` 均保留（不因绑题答问或任何普通未绑修订而清除未完片段；仅显式 `blocker_interaction_seq: int` 且在 `returned`+精确回放+原槽位未变+无未决正式题+最终回答后选择性核销指定槽位且不写 `answers`）。正文沿用公开有界投影，不冒称截断长问题的全文。后续 prompt live 文本在自身 end_turn 发布完整无换行问题，与下一成功 load 按序对齐避免重复。原生 post_message completed 只证明 dispatch 已观察；公共 ACK 是 coordinator-reported，实际采用须独立产物读回。fixture 校验头并据实际身份生成结果，合成 ACK 不是真实 worker 收件证明。claimed/send_started 后不明不重领不重放。



清除误设/继承预算：reply/intervene 支持布尔 `clear_timeout`，CLI 对应 `--clear-timeout`；省略保留预算。reply 需等原轮结算，多个问题的清除选择暂存到最后一答推进新轮；中途 intervene 替换答题序列会丢弃该暂存选择，由介入自身的 clear 决定。running/cancelling 介入只记录下一轮清除，确认原轮结算后原子应用；撤回不改旧预算。所有 queued 清除保守拒绝（后台进程可能已捕获旧预算），可等待结算或显式取消后再介入；普通 queued 介入不变。unknown 仍拒绝续轮并保留锁。CLI/OMP reply 必须有真实未答 question_id，completed 无问题用 intervene；Hermes 保留无问题的 completed reply 能力。

例如 `collab.py --client CLIENT_ID intervene --task TASK_ID --prompt '修订要求' --command-id STABLE_ID --clear-timeout`；这是有意取消结算后同 session 续轮，不是当前轮热修改。cancel 不等于 close，也不删除已有文件；半写入/外部副作用需要对账，不保证回滚。

`commands[command_id].status` 跟踪该命令的精确 `target_turn`，`intervention.status` 同步最近一条命令：

| 状态 | 框架能证明的事实 |
| --- | --- |
| `pending` | 修订已保存，等待旧轮确认结算，尚无目标轮 |
| `queued` | 修订已成为目标轮输入，runner 尚未领取 |
| `target_started` | runner 已原子领取目标轮；不证明 provider 已接收或模型已理解 |
| `target_completed` | 目标轮以 exit 0 / `end_turn` 正常结算；包括仍需回答问题的 `waiting_reply` |
| `target_cancelled` | 目标轮确认取消；不表示修订完成 |
| `target_unknown` | 目标轮失败、结果不确定或派工回执缺失；不自动重放 |
| `superseded` | 领取前被同一 queued turn 的另一条修订替换，不归功于后来执行 |
| `withdrawn` | 待执行介入被显式 cancel 或 close 撤回 |

`target_completed` 不是业务目标达成或调整生效证明；协调者仍需评估回答、问题与产物。问题回复可继续同 session 的后续 turn，但不改变该命令的原 target_turn，也不重新提交它。同 task 的相同 command ID、prompt 与 clear_timeout 重试均不重派；同 ID 不同参数拒绝（旧记录缺 clear 按 false）。旧轮或重复结算不能覆盖后继状态；已关闭历史不补写、不重放。这里仍是 cancel+resume，不是 steer，也不新增 queue 模式。

显式 close 会撤回尚无目标轮的 pending 介入；若仍有目标轮的 queued/target_started 记录而任务已允许关闭，则记 target_unknown，不猜测其执行结果。关闭失败也不恢复续派授权。已结算命令保持原状态。

Hermes 原生工具使用 `{"action":"intervene","task_id":"TASK_ID","command_id":"UNIQUE_STABLE_COMMAND_ID","prompt":"修订要求"}`。后续调用 `status` 或 `events` 会在旧轮确认结算后启动同 session 新轮；取消回执本身不会启动新轮，`unknown` 不自动重放。来源仍由当前宿主捕获，不能从其他 session/topic 接管。后台进度回注依赖真实 Hermes terminal/process registry，通用事件可读不代表宿主已消费，更不代表 Telegram 已投递。

## 取消、验收、关闭

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID cancel --task TASK_ID
```

取消受理不等于远端停止。确认实际轮次、退出与终止证据后再转移写权限；EOF、SSH 断线或超时不能代替停写证明。保留已有成果，未知状态不自动另派同一实现。

**隔离任务（未部署源码）**：本机 `start --write --isolate`（Hermes/OMP: `write: true, isolate: true`）在同级 worktree 上派发并保存目标分支及基线。成果验收且有合入授权后，显式 `converge --task TASK_ID`（Hermes/OMP: `{"action":"converge","task_id":"TASK_ID"}`）；可另传 `--expected-turn` / `expected_turn` 防止使用旧轮。查看 `changed_files`、`integrated` 和 `verified`，冲突时查看 `conflicted_files` 并保留现场。集成后仍要在目标 checkout 复验。

AGY native 薄桥把取消清理与业务成功分开：先由 `native_cancel_seal` 封口普通输入（`accepting=false`、生成 `native_cancel_id` 并将 `accepted` `dialogue` 标为 `not_sent`；`dialogue` 取消只确认未发或返回，不当已答），再转发单次原生 `session/cancel`，不发送逐员清理 prompt 或逐 worker `kill`；正常 seal 后晚到的 cancel/intervene 拒绝，`cancelled` 不能借 `native_result` 绕过关闭证明。

在已提交 prompt 且前台以 `cancelled`/`end_turn` 结束时：若存在 `pending` `intervene`、支持 resume 且原 owner 优雅停止自然退出 `0`，保留 `native_resume_session_id` 供 `cancel+resume`；否则经精确 `session unload` 提交持久 `verified-cancellation` receipt（记 `all_descendants_proven_stopped=False`，不声称业务成功或后代全停）；未证保留 `unknown`/HOLD，不自动重放。

native `close` 只消费已有持久回执，不再发原生 close 或加载/启动新会话；在**本版本源码（不自动释放既有任务锁）**中，已结束 owner 消费已绑定持久 receipt、旧 `completed` `native-add-kill-completed-and-session-unload` 与 `never-created` 的同 principal 边界及 `superseded` 互斥标记均见[权威恢复合同](../skill/references/core-requirements.md#写占用恢复合同)。Hermes `reconcile(expected_turn)` 与 CLI/OMP `close` 共用同一证据门禁；模型自填 task JSON、coordinator 文本或 ACPX `no-session` 均不能代替 owner receipt，缺证保 HOLD。fresh 独占创建、空 preprompt baseline、未提交 prompt 且 exact unload 的模型设置失败可安全 close 并保留原 unknown/诊断；reused/创建不明不适用。

完成或可信取消已卸载后，同逻辑 task 后续 turn 使用 fresh native session 并记 native_predecessor_session_id，不冒充同 native session resume。native_owner_exit 按实际记录 natural/terminate-fallback/kill-fallback 及 returncode；成功路径默认 stop 的 fallback 能力仍存在，v3 实际为 natural 0。取消清理未证路径仅关 stdio、有界观察，不发送 terminate/kill；退出未证记 PID、stdio-closed-exit-unverified，worker fate 仍 unknown，原 owner 退出后持续协调/恢复 unsupported，不称活现场可恢复。receipt 不防有权直接修改私有 DB 的操作者伪造，也不证明任意后代全停。

关闭诊断区分 operation/stage/substep；pre-fence 诊断 operation 保留 backend 的 resolve，用户 close/reconcile 意图另记 requested_action。resolve 失败持久 close_diagnostic 且 external_close_attempted=false，保原 completed、不造 fence；修复依赖后显式 close 可重新 resolve。post-fence close 一次，后续只 probe（普通 close/reconcile；显式 `release_only` 的已结算失终态例外见下节）；first_failure 与 latest_probe 分开，secondary shutdown 单列。仅公开安全 name/code、returncode/signal/timeout、stderr 有无/长度，不回流 message/stack/raw stderr。候选通过不代表当前服务已加载。


完成后读回产物、检查范围并执行必要测试；只读任务则核对返回值与真实输入。执行方自报“完成”不是验收。随后关闭并核对结果：

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID close --task TASK_ID
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID status --task TASK_ID
```

`close` 会关闭自有 ACPX 会话并检查 `no-session`。关闭不明保留原定位，不删除任务库或手改状态制造成功。仅回收本任务拥有的会话、观察器和临时资源，不停止同名但归属不明的程序。

隔离任务的 `close` 从不收获或合并。会话安全关闭后，查看 `worktree_cleanup`：干净且未离开派发基线或已被目标分支纳入版本历史时自动回收；否则保留并返回 `retain_reasons`。若仅分支删除被 Git 拒绝，另看 `branch_deleted` 和 `branch_retain_reason`。squash/rebase 不会自动当作已并入。

### 旧任务资源恢复

先核对精确任务和已观察的 turn，确认没有活跃 runner；native、缺记录或远端等不支持严格证明的任务默认返回 HOLD 和明确指引，不自动释放。**本版本源码（不自动释放既有任务锁）**下，已结算失终态且 runner 非活跃的本地非 native ACPX 记录在 `release_only` 上的单次严格 `close` 例外与 `superseded` 互斥规则见[权威恢复合同](../skill/references/core-requirements.md#写占用恢复合同)；严格路径失败同样保留 HOLD，重试只 probe，绝不自动转为放弃证明。以下使用实际当前调用者的能力，不冒充原 owner：

```sh
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID release_only --task TASK_ID --expected-turn OBSERVED_TURN
# 仅在理解可能仍有工作活动并明确接受风险时：
python3 /absolute/call-cli/collab.py --db /absolute/private/tasks.sqlite3 \
  --client CLIENT_ID release_only --task TASK_ID --expected-turn OBSERVED_TURN --abandon
```

`waiting_reply` 仅在没有待答问题、runner 已不活跃并显式传入 `--abandon` 时可释放。成功只解除资源占用，不改写业务状态，也不证明后端或脱离 runner 的进程已停止。

Hermes `call_cli` 或 OMP `call_cli_omp` 对应参数为 `{"action":"release_only","task_id":"TASK_ID","expected_turn":1}`；明确接受风险时另加 `"abandon":true`。将 `1` 替换为实际观察到的 turn。检查 receipt 的资源状态、业务状态、operation 与风险；释放不是业务成功或全后代停写证明。普通 close/reconcile 仍按原证明门槛处理。

## 常见阻塞：按阶段处理

| 观察 | 应采取的动作 |
| --- | --- |
| connect 无完整回复／`do_not_replay` | 保存已知 client/task，先查同一调用的效果，不重发业务 |
| SSH 中找不到 acpx/node | 发现该设备非交互 PATH 和实际入口，不复制另一机器的内部安装路径 |
| agent 已安装但认证失败 | `auth_required` 仅表示 runtime 报告需要认证、认证来源未知，不证明 executor HTTP 401。保留成果、先核对精确任务；由操作者检查设备认证后再明确授权续办，不传 token、不自动重登或重放。 |
| 工具 failed／疑似权限拒绝 | 先核对持久策略：新启动默认 `execution_policy: native-skip`（AGY `skip-permissions`，需已部署/重载后对新任务生效；运行前旧任务仍按原策略）；显式 AGY `--agy-approval approve-reads` 会拒绝 shell/写请求，缺新字段的旧任务仍按原 `write` 映射。公开 SDK 不暴露权限决策，不能从 failed 推断 deny；必要时仅查精确自有原生记录。不要把权限拒绝当模型能力失败，也不要自动重放。 |
| Windows Codex `0xC0000142` | 核对 SSH 服务窗口站问题与独立桌面入口，不关闭沙箱或扩大 ACL |
| Codex 沙箱内 Node spawn SSH `EPERM` | 使用已配置的 PowerShell 原生客户端，不自动重复已启动业务 |
| 资源耗尽／多次控制命令超时 | 暂停新派工，按设备和精确进程身份排查，不盲重试或广泛 kill |

### 安全失败诊断（源码 A 片）

既有 `start/status/events` 可观察固定 `diagnostic` 事件：`session_create/record_observed`、`prompt_submit/submission_attempted`、`prompt_execution/acceptance_observed`、`prompt_result/result_observed` 分别表示记录读回、尝试传输、公开 `promptStarted` 已观测、匹配 request 的 facade terminal 已观测；都不是业务成功证明。facade 在 runtime/auth 加载失败时也会产生 terminal，因此 `result_observed` 不证明存在 native turn.result。未观测受理不证明从未执行。

失败仅投影固定 `stage/reason_code`：创建失败 `session_create/creation_failed`；SDK、认证配置和 runtime 构造分别为 `runtime_load`、`auth_load`、`runtime_create` 加 `_failed`；提交、事件观察、结果读取分别为 `prompt_submit`、`prompt_events`、`prompt_result` 加 `_failed`。权威 failed 仅报告 `prompt_result/turn_failed`，非合法终态为 `invalid_result`，未收到终态为 `result_not_observed`。既有结构化 `auth_required/timeout/connection_lost` 白名单保留；不从异常文字推断根因或认证来源。

Python 传输错误报告 `transport_failed/payload_delivery_failed/transport_observation_failed`，取消不明为 `prompt_control/cancel_unsettled`；未分类 runner 异常只在已提交的 unknown 终态报告 `stage=runner reason=backend_failed`。不公开异常类型、消息、stderr、stack、prompt、配置路径或凭据。阶段诊断不清洗模型主动输出的公开正文，也不认证其内容。

Shared Runtime 客户端 shutdown 只是 detach，不是取消执行。恢复既有顺序：先发 terminal，再 detach；不以清理诊断替换已收到的业务结果或增加成功门禁。Python 既有本地退出清理保留 2s 界；超界或非零退出仍可能 unknown/HOLD，但保留原 stopReason 和公开答案，这不是本片新增的结算策略。终态后非零退出仅报告 `prompt_result/post_result_exit_nonzero`，不猜测一定是 shutdown 失败。新增诊断字段非字符串或不在白名单时忽略，仍消费合法 `errorCategory/errorSource`。没有自动重试、重放或释放；创建已尝试却无 record 仍不能当作 never-created。隔离合成验证不等于部署、现场根因或所有 provider 场景通过。

## Hermes 透明 Git/worktree 薄辅助 git_worktree.py（未部署源码候选）

> **状态说明**：本节文档化的 `git_worktree.py` 与配合规则均为**本版本源码**（仅存在于当前候选源码，不表示主仓已合入或现役 `current`/宿主插件已部署生效）。

- **定位与边界**：`git_worktree.py` 为纯 Python 标准库薄原语（无后台 daemon、不写 SQLite，不修改 `bridge.py` 写锁语义及 `call_cli` / `call_cli_omp` 工具 Schema）。不在代码中造“策略选择状态机”；是否采用普通目录（不强行 Git 化，仅授权任务目录确需隔离时按需 `init-repo`）、单仓直写（保护用户既有改动）或**仓外同级** worktree 隔离由协调者/Hermes 依据任务自然判断，通过既有 `cwd` 派发，并保持正常成功链路简洁。
- **仓外同级隔离与相对目录**：`bridge.py:_check_writers` 检测相等与父子路径重叠，仓内 `.agents/worktrees/*` 会与仓根互锁；因此强制使用**仓外同级目录**，保留 `--subdir`（`target_subdir`）相对偏移到有效 `cwd`。worktree 仅隔离已检出文件，不是权限沙箱，也不继承主仓未提交脏文件或未跟踪文件。
- **Fail-Closed 与透明告知**：`init-repo` 拒绝 `/`、`$HOME` 及宿主系统根目录或已有 Git 仓；`prepare` 若遇到仓内/仓根/仓父目录、非法 `--subdir`（绝对路径或 `..` 越界或基线缺失）、复用分支不匹配或 Git 失败，直接抛 `WorktreeError`（CLI 返回退出码 `1` 与 stderr JSON `{"error":"WorktreeError","message":...}`），**严禁静默回退写入原工作区**。派工与用户通告写明 **“Git/worktree 由 Hermes 管理”**、`worktree_root`/有效 `cwd`、`branch`、`device`、检出 `HEAD` 基线 `base_commit` 与收敛目标。返工或续作在确认前序停写后通过 `--reuse` 串行复用同一检出。

```sh
# 0. 可选：在授权的普通任务目录初始化 Git 基线（拒绝 /、$HOME 及系统根目录或已有仓）
python3 /absolute/call-cli/git_worktree.py init-repo \
  --dir /absolute/task-dir --branch main

# 1. 创建或串行复用仓外同级 worktree（输出单行 JSON；失败 exit 1 且不回退原工作区）
python3 /absolute/call-cli/git_worktree.py prepare \
  --repo /absolute/repo --worktree /absolute/wt-sibling \
  --branch feat/topic --start-point HEAD --subdir packages/app --device local
# 返工/续作复用已停写的同一检出：追加 --reuse

# 2. 四态独立交付检查（branch_commits / uncommitted_files / integrated / verified）
python3 /absolute/call-cli/git_worktree.py inspect \
  --worktree /absolute/wt-sibling --base-commit BASE_SHA \
  --target-ref feat/integrated
# 如已完成实测验证可显式附 --verified；未传 --target-ref 时 integrated 为 null

# 3. 单独收获切片分支中的已修改/未跟踪成果（自动跳过 __pycache__/.pytest_cache/.DS_Store/*.pyc/*.pyo，禁止主工作区）
python3 /absolute/call-cli/git_worktree.py harvest \
  --worktree /absolute/wt-sibling --base-commit BASE_SHA --allowed-path packages/app

# 4. 串行收束闭环：harvest -> 保护目标用户改动 -> --no-ff 合入 -> 目标复验 -> 默认非强删清理（或明因保留）
python3 /absolute/call-cli/git_worktree.py converge \
  --worktree /absolute/wt-sibling --target-dir /absolute/repo \
  --base-commit BASE_SHA --verify-cmd "python3 -m unittest ..."

# 5. 非强制安全清理门禁与执行（整合+复验后默认清理，否则返回 retained_with_reason；严禁 --force/-f/-D）
python3 /absolute/call-cli/git_worktree.py check-cleanup \
  --worktree /absolute/wt-sibling --target-ref main
python3 /absolute/call-cli/git_worktree.py cleanup \
  --worktree /absolute/wt-sibling --target-ref main
```

- **Python 原语**：`WorktreeError`、`init_task_repo(task_dir, *, branch='main', commit_existing=True, message='chore: init task baseline')`、`prepare_sibling_worktree(repo_root, worktree_dir, *, branch=None, start_point='HEAD', target_subdir='', reuse=False, device='local')`、`inspect_worktree_state(worktree_root, *, base_commit, target_ref=None, verified=False)`、`harvest_worktree_deliverables(worktree_root, *, message=..., allowed_paths=None, base_commit=None)`、`converge_worktree_to_target(worktree_root, *, target_dir, base_commit=None, target_branch=None, harvest_message=None, allowed_paths=None, verify_cmd=None, verified=False, cleanup_on_success=True, delete_branch=True, has_active_writer=False)`、`verify_cleanup_safe(worktree_root, *, target_ref, has_active_writer=False, verified=True)`、`cleanup_worktree(worktree_root, *, target_ref, has_active_writer=False, verified=True, delete_branch=True)`。
- **收束保护、四态与安全清理**：
  - `inspect` 返回 `{worktree_root, repo_root, branch, head_commit, base_commit, target_ref, uncommitted_files, clean, branch_commits, integrated, verified}`：严格分开 `uncommitted_files`、`branch_commits`、`integrated` 与 `verified`（绝不从 commit 推定）。
  - `converge` 在合入前先 `harvest`（过滤未跟踪缓存噪声，校验 `allowed_paths`）；合入前核查 `target_dir` 是否存在 `MERGE_HEAD`、暂存区（staged）改动或与传入文件路径重叠的未提交/未跟踪改动，存在即停手并返回 `disposition: "retained_with_reason"` 与 `escalation_required: true`（**绝不执行 `git stash`/`reset`/`clean`**，无重叠的非冲突用户改动原样保留）。若 `git merge --no-ff` 触发真冲突，**保留冲突现场与 worktree 而不机械执行 `git merge --abort`**（返回 `status: "merge_conflict"`, `merge_in_progress: true`, `conflicted_files`, `recommendation`）。仅在合入并经 `verify_cmd`（或显式 `verified=True`）复验通过且 `cleanup_on_success=True` 时，执行非强删 `git worktree remove` + `git branch -d` 并返回 `status: "converged"`, `disposition: "cleaned"`；其余情况明确返回 `disposition: "retained_with_reason"` 与非空 `retain_reasons`。
  - `check-cleanup` / `cleanup` 返回 `disposition`（`"ready_to_clean"`/`"cleaned"` vs `"retained_with_reason"`）与 `retain_reasons`，校验无活跃 writer、非主工作区、未锁定、工作区干净、`HEAD` 已合入 `target_ref` 且 `verified=True`，且绝不使用 `--force`/`-f`/`-D`。

## 回报完成

说明整体目标是否完成、真实结果、所在设备／版本／入口、测试范围、是否已收尾及剩余阻塞。使用 worktree 隔离时（**本版本源码**），交付区分四态：**分支提交（`branch_commits`）／未提交改动（`uncommitted_files`）／已集成（`integrated`，相对实际整合目标 ref 且工作区干净）／已验证（`verified`，绝不从 commit 推定）**；授权范围内由 Hermes 完成 harvest→用户改动保护→串行整合→目标复验→整合复验后默认清理（或明确说明保留原因）而非甩给用户合并。已部署与仅改源码（及本地隔离集成 vs 主仓合入/`current` 部署）分开，局部 GREEN 与完整交付分开。保留必要的私有验收证据，公开仓库只保存脱敏摘要，不上传原始思维流、会话、认证或用户任务数据。
