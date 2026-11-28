# spd 产品设计与边界（Step 0）

日期：2026-11-28；依据：仓库 v0.3.0（MIT）与 GPT 可行性评估 `assessment.md` §a–§e。
状态：待维护者逐项审阅；下一步：分别批准或拒绝 D01–D13。本文件只定义边界，不实现功能，也不代表设计已经获批。

文中 SKILL.md 指 `skills/staged-project-delivery/SKILL.md`；模板指其 `references/document-templates.md`。固定决策按任务约束记录，不重新选型。阶段编号 S1 与问题级别 S1 属于不同字段。

## D01 · 定位与用户

**决策：**面向使用 AI 编程代理的小团队，提供自动收集验收证据、校验阶段状态、生成交付记录的本地工具（评估 §a）。工具辅助用户已有的 Claude Code / Codex 等客户端；设计、编码、修复仍由用户与其客户端完成，不自建通用 Agent，不调用模型。

**理由：**现有技能的状态与 PASS 依赖 Agent 填写；产品价值限定为独立取证与确定性校验，避免另造代理执行框架（评估 §b–§c）。

## D02 · MVP 与模式范围

**决策：**MVP 严格对应评估 §d 的七项，分步交付，不将 Step 1 等同于 MVP：

| 项 | MVP 内容 | 实施边界 |
|---|---|---|
| 1 | 初始化、状态、检查、申请阶段通过、导出报告的 CLI | Step 1 仅前三个命令 |
| 2 | 一个经过实测的 Agent 客户端适配，先覆盖 Standard 编码任务 | 后续实现并实测一个客户端，不承诺多客户端兼容 |
| 3 | 结构化需求→验收→阶段映射，基线变更保留历史 | Step 1 |
| 4 | 用户配置检查命令，保存日志、退出码、版本指纹 | Step 1 |
| 5 | 必需检查门禁、前序 smoke 重跑、证据失效提示 | Step 1 记录指纹并提示失效；门禁与自动 smoke 后续实现 |
| 6 | 问题、返工轮次、人工接受例外、精简交付记录 | 后续实现；本文件定义数据与规则 |
| 7 | 真实小型项目试点，比较人工整理时间、漏检、额外成本 | 后续试点，使用 D10 的统一口径 |

CLI 名为 `spd`；Python >= 3.10，仅用标准库，Step 1 无第三方依赖。此约束针对工具自身，不限制目标项目已有的测试工具。CLI 先支持 Standard 编码任务；Lite、Full 暂保留技能原有文档流程，不宣称有 CLI 模式支持。非代码项目虽受技能支持，仍在 CLI v1 范围外。

**理由：**固定一个可验证的编码流程，先验证取证能力；模式扩张和客户端兼容会放大评估 §e 所列成本。

## D03 · 命令与退出码

**决策：**命令以当前目录作为目标项目根目录，不自动切换到其他项目。仅定义以下命令；后续命令在 Step 1 不提供可用实现，不返回伪成功。

| 命令 | 输入 | 输出与成功条件 | 实施 |
|---|---|---|---|
| `spd init` | 当前目录、用户提供的 D04 结构化映射 JSON（标准输入）；已存在项目可再次提交映射及基线变更决策 | 建立 `.spd/`，校验并事务性保存映射，输出路径、基线版本与导入摘要；重复相同输入不重置历史。无映射可建立空项目，但明确显示未冻结 | Step 1 |
| `spd status` / `spd status --json` | 当前 `.spd/`、配置与当前文件指纹 | 人读状态块、当前证据与失效原因；`--json` 输出 D09 契约。查询完整完成即返回 0，即使项目存在 FAIL；查询成功不表示阶段通过 | Step 1 |
| `spd check` | 当前基线、`config.json` 中全部检查命令 | 顺序执行，输出每项状态、原始退出码、运行编号、证据路径及总计；全部实际成功返回 0；无配置或无可执行检查不算成功 | Step 1 |
| `spd approve-stage <stage>` | 已存在的阶段 ID、当前基线/证据/问题、已有授权；需要 S1 例外时收集用户的明确接受记录 | 重跑 D07 的前序 smoke 并校验门禁；成功后记录阶段通过、例外、审核人与依据，输出结论及检查点引用。缺授权或门禁不满足拒绝写入通过状态 | 后续 |
| `spd export` | 当前状态、运行历史、问题/决策/度量、已有检查点 | 在当前目录生成 `stage-report.md` 与同名 `.json`，内容为 D08 的交付记录双份视图；不得覆盖既有非本工具管理的文档。导出完成返回 0，文内如实保留失败/阻塞，不表示交付通过 | 后续 |

统一退出码：0＝请求成功；1＝检查实际失败或质量门禁拒绝；2＝参数、配置、映射或引用非法；3＝环境/权限/依赖阻塞、证据缺失或过期、必需项未运行；4＝未初始化或输入目标不存在；5＝状态库/日志/导出 I/O 失败或内部错误；6＝状态 schema 不兼容或迁移失败；7＝缺少所需明确授权。子进程退出码单独保存，不直接作为 CLI 退出码。多种失败同时出现时按 6、5、2、4、7、3、1 的顺序取首项，仍完整列出其余原因；不以最后一条命令的结果掩盖此前失败。

**理由：**区分查询、执行和批准，供人和适配器判断“工具运行成功”与“交付通过”；固定错误分类避免误读退出码。

## D04 · 实体、编号与验收基线

**决策：**沿用 SKILL.md §2–§5 与模板的字段语义；以下为结构化表达。JSON 输入顶层为 `requirements`、`acceptance`、`stages`、`decisions` 数组及 `baseline`（版本、冻结时间、确认来源），字段使用下表英文名。检查定义来自 D05；运行结果不得由映射输入填写。

| 实体与 ID 规则 | 必需字段（不适用值附原因） | 状态与转换 |
|---|---|---|
| 需求：`R-001` 起，至少三位十进制序号 | `id, revision, text, deliverables, acceptance_ids, stage_ids, source` | 内容随基线从未冻结→冻结；修改新增修订，不覆盖旧版。完成情况由当前 AC 结果派生，不设人工“已完成”开关 |
| 验收：`AC-001` 起，同上 | `id, revision, requirement_ids, stage_ids, operation, inputs, expected, threshold, evidence_source, logic_locations, check_ids`；无阈值写不适用与理由 | 当前结果只用 PASS / FAIL / BLOCKED / NOT RUN / N/A；初始 NOT RUN，执行后按 D06 更新，N/A 必须有理由。`stale` 为单独布尔字段，不是第六种状态 |
| 阶段：`S1` 起，正整数递增 | `id, revision, name, goal, inputs, tasks, deliverables, dependencies, acceptance_ids, exit_criteria, high_risk, state` | 状态仅进行中、待沟通、修复中、通过、阻塞（SKILL.md §4）；进行中可转待沟通/修复中/阻塞，条件解除回进行中或修复中；仅 D07 可转通过，证据失效或回归后转阻塞并保留历史批准 |
| 检查：用户给定非空唯一字符串 `id`，更换命令不复用旧定义修订 | `id, revision, command, acceptance_ids, required, smoke`；输入/预期/逻辑位置由所关联 AC 提供 | 初始 NOT RUN；实际执行才可转 PASS/FAIL，启动或环境受阻为 BLOCKED；未执行保持 NOT RUN；N/A 需理由且不能满足必需检查。每次执行追加记录，失败可经新运行变 PASS，旧失败不删除 |
| 问题：`ISSUE-001` 起，至少三位序号 | `id, stage_ids, acceptance_ids, severity, type, summary, discovered_version, evidence, reproduction, impact, root_cause, root_cause_basis, related_paths, exclusions, fix_plan, alternatives, risks, verification, recovery, state, decision_source` | 待沟通→待修复→待复验→已验证关闭；受阻可转阻塞，解除回原未关闭状态；复验失败回待修复，复发重新打开并留历史。接受例外不等于关闭；修复轮次见 D10 |
| 决策：数据库递增整数 `id`；本文件 D01–D13 仅是审阅编号 | `id, date, change, source, reason, affected_requirement_ids, affected_stage_ids, before, after, supersedes_id`；S1 接受还含问题/验收、接受人、时间、理由和适用版本/范围 | 待确认→已确认或被后续决策取代；每次转换追加事件，不改写原来源，不把建议当确认 |

R/AC/ISSUE/S 编号在项目内各自唯一、永久稳定、不回收、不因归档重排；修订沿用实体 ID，另增 `revision`。检查 ID 也不得转用于另一检查。所有引用必须存在，阶段依赖不得成环；每条核心需求至少映射一个 AC、交付物和阶段，每个 AC 有可运行检查或明确阻塞/不适用理由。非平凡逻辑的最小可运行检查遵循 SKILL.md §3。

首次实施前冻结验收基线；未冻结不能声称按基线验收。冻结后的任何需求、AC、阶段映射或验证定义变化都必须追加日期、变更、来源、原因、影响需求/阶段及前后内容的决策，再生成新基线版本。`spd init` 的重复导入是 Step 1 的映射更新入口；校验、决策与修订同事务提交，缺变更记录则拒绝，保留完整旧版及其证据。禁止静默编辑、删检查、降阈值或移除需求以掩盖失败（SKILL.md §2、§5）。

**理由：**编号、当前状态与历史分开，消除三份文档的状态冲突；这里明确了模板未规定的检查/决策内部 ID 与状态迁移。

## D05 · 本地存储

**决策：**状态位于目标项目 `.spd/`，SQLite `state.db` 是状态与历史的唯一事实源。Markdown/JSON 报告和 `status --json` 都是视图，不可反向充当状态。目录固定为：

- `.spd/state.db`：结构化状态、修订、审计及日志索引。
- `.spd/config.json`：用户配置的检查定义，不含 PASS、阶段状态或人工运行结果。
- `.spd/evidence/<run_id>/stdout.log`、`stderr.log`：完整执行日志；该运行的文件指纹清单也放在同目录并由数据库引用。

`config.json` 格式为一个对象，字段 `checks` 是数组；每项只有 `id`（字符串）、`command`（非空字符串数组，首项为可执行文件，其余为参数）、`acceptance_ids`（AC ID 数组）、`required`（布尔）、`smoke`（布尔）。例如 required 为 true 表示必需，smoke 为 true 表示阶段退出时需重跑。固定在目标项目根目录执行，不隐式经 shell；若用户明确配置 shell 可执行文件及参数，仍作为用户命令审计。初始化可生成空数组，不猜测测试命令。用户修改配置只改变待执行定义；CLI 校验、保存定义快照与差异，不能据此改写运行历史。冻结后变更同样要求 D04 决策。

SQLite schema 草图如下（不是建表代码）；`PK` 为主键、`FK` 为外键。所有写入以事务保持引用和历史一致；以下审计字段统一含 D11 的 actor/object/environment/scope/source 与时间。

| 表 | 主要列、键 | 权威内容 |
|---|---|---|
| `metadata` | `key PK, value`；含 `schema_version, current_baseline, frozen_at, freeze_source` | schema 与当前验收基线指针 |
| `requirements` | `(id, revision) PK, baseline_version, text, deliverables_json, source, audit_json` | 各基线需求原文与交付物 |
| `acceptance` | `(id, revision) PK, baseline_version, operation, inputs_json, expected, threshold, evidence_source, logic_locations_json, na_reason, audit_json` | 可检查的验收标准；当前结果由运行派生 |
| `stages` | `(id, revision) PK, baseline_version, name, goal, inputs_json, tasks_json, deliverables_json, exit_criteria, high_risk, state, checkpoint_json, audit_json` | 阶段定义、唯一当前阶段状态及检查点引用；状态变动留审计历史 |
| `checks` | `(id, revision) PK, baseline_version, command_json, required, smoke, config_hash, na_reason, audit_json` | 已验证的配置快照；可执行定义来源为 config，不存人工 PASS |
| `check_runs` | `run_id PK, (check_id, check_revision) FK, baseline_version, started_at, ended_at, exit_code nullable, status, reason, stdout_tail, stderr_tail, truncated, stdout_path, stderr_path, log_hashes_json, fingerprint_before_json, fingerprint_after_json, audit_json` | 追加式执行事实；中断保留已产生日志，不推断成功 |
| `issues` | `id PK, severity, type, summary, stage_refs_json, ac_refs_json, discovered_version, evidence_json, reproduction_json, impact, root_cause, root_cause_basis, related_paths_json, exclusions_json, fix_plan_json, alternatives_json, risks_json, verification_json, recovery_json, state, decision_source, audit_json` | 问题唯一当前状态与修复资料，历史变动写 decisions |
| `decisions` | `id PK, date, change, source, reason, affected_requirements_json, affected_stages_json, before_json, after_json, supersedes_id FK nullable, status, exception_json, audit_json` | 基线完整变更、状态事件、授权及接受例外的追加历史 |
| `metrics` | `id PK, stage_id, kind, category, baseline_fingerprint_json, endpoint_fingerprint_json, value_json, availability, reason, evidence_json, issue_id FK nullable, entered_at, resolved_at, audit_json` | diff、返工轮次、独立阻塞事件及缺失原因 |

映射使用关联表：`requirement_acceptance`、`acceptance_stages`、`acceptance_checks`、`stage_dependencies`；各行以两端 ID/修订为复合 PK、FK，保存基线版本。issues 的阶段/AC 引用及 decisions 的影响列表也必须校验目标存在。JSON 列只装对应实体的结构化明细，不另立一套状态。当前结果查询只取当前定义下最新运行，绝不挑选较早的 PASS。

**理由：**标准库 SQLite 足以支撑单项目本地状态；配置是用户输入，数据库快照与证据才说明具体运行过什么。保留日志在文件系统，避免状态库被完整输出撑大。

## D06 · 执行、指纹与证据失效

**决策：**执行 D05 配置的命令，分别流式保存 stdout/stderr 全量字节，捕获开始/结束时间、原始退出码、对象、命令快照、环境与版本指纹。DB 中每个流只存最后 16 KiB（按字节截取，展示时容错解码），附截断标志；完整日志不截断，路径与 SHA-256 入库。磁盘满、写日志失败或取证失败为 BLOCKED/CLI 5，不保留有效 PASS；不静默丢日志。

版本指纹固定为：

- 有 Git 且有 HEAD：`git HEAD SHA + dirty_worktree_hash`。后者为相对 HEAD 的已暂存/未暂存/新增/删除文件清单（含路径、类型和当前内容 SHA-256）的稳定排序序列的 SHA-256；纳入未跟踪的新文件，不只哈希 `git diff` 文本。忽略文件中属于被检查输入的文件也须纳入。
- 无 Git 或尚无 HEAD：项目文件的 SHA-256 清单再整体 SHA-256；包含相对路径、类型、内容，删除与重命名必须改变清单。无法读取任何应纳入输入的文件则阻塞。
- 明确排除 `.git/`、`.spd/` 运行产物、交付导出视图、检查点副本及已声明的生成日志/构建产物，输出排除清单。不得把源码、测试、配置或其他检查输入当作产物排除；`config.json` 的检查定义哈希另外绑定运行，避免 `.spd/` 自身写入造成循环失效。

执行前后均取指纹：命令确实执行、退出 0、日志完整、指纹稳定才产生有效 PASS；退出非零为 FAIL；工具缺失、权限/依赖问题、中断为 BLOCKED，未开始为 NOT RUN。运行期间输入变化则该次证据过期，需要重跑；不得把测试运行中修改后的代码视为已验证。N/A 是有原因的不适用声明，不是执行成功。

PASS 绑定运行指纹、基线及检查定义修订。之后任何代码/测试/相关输入、配置或基线变化使相关 AC 的证据 `stale=true`，保留历史 PASS，但显示“需复验”，不能作当前有效 PASS 计数。Step 1 不做依赖分析，保守地使所有已验证 AC 失效；`status`/`check` 时重新比对，无后台监视器。证据失效不是新检查状态；D07 门禁必须阻断它。

静态阅读、跳过、缺工具从不产生 PASS；构建成功不能替代相关测试（SKILL.md §3）。

**理由：**指纹只证明证据对应哪个输入版本；保守失效避免错误推断影响范围，流式全日志与有限 DB 尾部兼顾复跑和状态读取。

## D07 · 确定性阶段门禁与 S1 例外

**决策：**后续 `approve-stage` 仅在下列条件同时满足时记录“通过”：验收基线冻结，核心需求可追溯；依赖阶段当前有效通过；本阶段所有 required 检查实际 PASS 且证据未过期；无未关闭 S0；无未被明确接受的未关闭 S1；本次退出中前序阶段 smoke 重跑符合要求。缺必需检查、NOT RUN、BLOCKED、N/A、FAIL、过期或证据缺失均不能满足 required。

这明确收紧并统一 SKILL.md §3 问题分级、§4 状态与 §6 交付规则中的 S1 表述：用户可明确接受某个 S1 作为交付例外，记录谁、何时、为何、来源、问题/AC、版本与范围；它只解除该 S1 问题本身的阻断，不把问题关闭或把检查改成 PASS。**所有 required 检查仍必须 PASS；必需检查失败按 S0 阻断，不能借 S1 例外绕过。**可接受的 S1 例外限于不违反上述硬条件的剩余缺陷（例如非必需检查 FAIL）。阶段状态仍用“通过”，另显式展示“含用户接受的 S1 例外”，交付记录保留 FAIL 和未关闭问题，不呈现为全部验收通过。例外超出原版本/范围后需重新确认。

阶段退出时重跑所有前序阶段的 `smoke` 检查，而非复用旧 PASS；这是对 SKILL.md §3“前序已 PASS smoke”的保守收紧。回归追加新 ISSUE 并关联旧证据，不覆盖历史；必需 smoke 不通过直接阻断，非必需 smoke 的缺陷按 S0–S3 与例外规则判定。S0 未关闭时依赖阶段不得开始。已通过阶段的证据失效或出现回归，当前状态转阻塞，历史批准不删除。

Step 1 只展示证据状态与失效提示，不实现批准、阶段阻断执行或自动 smoke；不能因其显示 PASS 就宣称阶段门禁已实施。

**理由：**将“用户接受缺陷”与“检查真实通过”分开，解决 S1 例外与必需检查不可豁免的歧义；门禁以可重复判定的数据为依据。

## D08 · 交付记录双份视图

**决策：**后续导出 Markdown 及字段一一对应的 JSON twin，以模板 `stage-report.md` 为主，吸收 `delivery-notes.md` 的需求重述与限制字段；不因此启用 CLI Lite。必需章节/JSON 顶层字段如下，空项写“无”或 N/A＋原因，不省略：

| 章节 / JSON 字段 | 必需内容 |
|---|---|
| 元数据 `metadata` | 项目、工具版本、schema 版本、导出时间、模式/沟通方式、当前基线、当前文件指纹 |
| 状态块 `state` | 当前阶段/状态、未关闭阻断项、延期告警/风险、待决策、下一步 |
| 需求与范围 `requirements` | 需求重述、包含/不做、约束/假设、R→AC→阶段→检查/交付物映射、冻结与变更历史 |
| 结论 `conclusion` | 结论及理由、检查范围、独立复核状态/身份/方法或“未独立复核”、限制；不保证绝无错误 |
| 待决策 `pending_decisions` | 问题、推荐方案、必要替代及取舍、来源 |
| 成果 `completed` | R 编号、已完成内容及产物路径 |
| 优化与代价 `optimizations` | 手段/理由、测量前后值或未测量的预期、代价；无也保留 |
| 未做 `unfinished` | 未完成/未做内容、原因、影响、后续归属 |
| 问题 `issues` | ISSUE ID、级别/类型、当前状态、影响、根因/假设、证据、修复轮次、同类路径与排除理由 |
| 验收与证据 `acceptance` | AC/逻辑位置/检查、命令/输入/预期/实际、原始退出码、时间、版本指纹、完整日志位置/哈希、五状态、过期标志；本阶段与前序 smoke 分列 |
| 验收计数 `counts` | 当前 AC 总数、PASS/FAIL/BLOCKED/NOT RUN/N/A 各数、过期数及未通过编号；一项 AC 只计一次，历史复现 FAIL 不混入当前计数，过期 PASS 计入需复验而非有效 PASS |
| 接受例外 `exceptions` | 问题/AC、原 FAIL、接受人/时间/理由/来源、适用版本/范围；不混同检查成功 |
| 阶段度量 `metrics` | D10 全部数据、基线/终点、计数口径、证据、排除项、N/A 原因和 NOT RECORDED |
| 有意简化与上限 `simplifications` | 位置、理由、适用上限、升级触发与路径，未知写待测（SKILL.md §2） |
| 检查点 `checkpoints` | 产物版本＋哈希/工作区差异或文件清单、证据位置、恢复步骤、适用范围、已有授权来源；未创建写明原因 |
| 沟通与历史 `history` | 决策、授权与来源、后续动作、此前阶段/失败/变更记录引用；当前与历史明确分开 |

AC 聚合规则：无检查为 NOT RUN（有环境障碍为 BLOCKED）；有 FAIL 优先 FAIL，其后为 BLOCKED、NOT RUN，全部适用检查有效 PASS 才为 PASS；全部不适用且有理由才为 N/A。过期独立标记，计数额外区分 `pass_current` 与 `pass_stale`，五状态原始分布与总数保持可核对。

检查点只提供恢复材料，不声称恢复已验证，不代替验收或自动回滚。必要副本不得进入测试/构建/打包自动发现范围，创建后复验发现范围与测试计数（SKILL.md §3）。

**理由：**保留模板已有汇报内容，同时让机器与人看到同样的当前结果、例外和历史，不以报告格式制造额外事实源。

## D09 · Agent 客户端适配契约

**决策：**适配器由技能侧指令文件与 `spd status --json` 组成。后续文件位置固定为 `skills/staged-project-delivery/adapters/standard.md`，本步不创建；先覆盖一个实测客户端的 Standard 编码任务。Agent 在续接、编码前及汇报/申请阶段通过前必须查询 CLI；不得手改 `state.db`，不得在 `config.json` 写状态或伪造运行结果。用户明确配置的命令通过校验后才可运行；Agent 的建议不是用户确认。状态更新只经 CLI，映射提交走 D03 的 init。

`status --json` 成功时 stdout 只含一个 JSON 对象，诊断走 stderr；失败的查询输出 `error`（`code, message, reasons`），退出码按 D03，适配器不得继续使用上次缓存作为当前状态。以下是适配器可依赖的精确字段（数组可空，未知标量为 null 并附 reason；新增字段可忽略）：

- 顶层：`schema_version`（整数）、`tool_version`（字符串）、`project_root`、`mode`（Standard）、`baseline`、`fingerprint`、`current_stage_id`、`stages`、`requirements`、`acceptance`、`checks`、`issues`、`decisions`、`pending_decisions`、`next_step`、`gate_enforcement`（布尔）。
- `baseline`：`version, frozen, frozen_at, source`；`fingerprint`：`kind, head_sha, dirty_hash, files_hash, exclusions, reason`。Git 与无 Git 分支不适用的哈希字段为 null。
- `requirements[]`：`id, revision, text, deliverables, acceptance_ids, stage_ids`。
- `stages[]`：`id, state, dependencies, acceptance_ids, gate`；`gate` 含 `implemented, eligible, reasons, exception_ids`。Step 1 的 `implemented=false, eligible=null`，且顶层 `gate_enforcement=false`，不宣称已经判定可通过。
- `acceptance[]`：`id, revision, requirement_ids, stage_ids, check_ids, status, stale, stale_reason, reason, evidence_run_ids`。
- `checks[]`：`id, revision, command, acceptance_ids, required, smoke, status, stale, reason, latest_run`；`latest_run` 为 null 或含 `run_id, started_at, ended_at, exit_code, status, baseline_version, fingerprint, stdout_path, stderr_path` 的对象。
- `issues[]`：`id, severity, type, state, stage_ids, acceptance_ids, evidence, exception_decision_id`；`decisions[]`：`id, date, change, source, reason, affected_requirement_ids, affected_stage_ids, status, exception`；`exception` 为 null 或含 `issue_id, acceptance_ids, actor, accepted_at, reason, source, fingerprint, scope` 的对象。
- `pending_decisions[]`：`id, change, source, reason`；`next_step` 为文本或 null。Step 1 未实现的问题/例外流程返回空数组，不把“功能未实施”解释成“已核查无问题”。

CLI 不存在、查询失败或 schema 不兼容时 fail closed：明确转为文档流程，不造 CLI 状态，不声明 PASS 或阶段通过；列出未验证项和恢复 CLI 后需执行的检查。客户端自身有执行日志也不能冒充 CLI 证据。

**理由：**适配器仅引导既有 Agent 读取权威状态；固定字段和失效行为，避免退回 Agent 手填 PASS 的旧问题。

## D10 · 度量与比较

**决策：**遵循 SKILL.md §3“每阶段度量”及模板，后续逐阶段记录：

- diff 规模：真实 `git diff --numstat` 的文件数、增行、删行，按实现/测试/文档分别列出；保存基线与终点版本/哈希、取数命令与原始输出、分类依据和排除项。纳入新文件（可用相对空文件的真实 numstat），不得为取数自动暂存/提交。无 Git 可用阶段前后快照文本差异，但必须注明方法，不能冒充 Git 数据。排除检查点副本、生成日志、二进制并单列；缺任一端快照不得估算。
- 返工轮次：首次实现不计；因失败检查或审查反馈进行一次“修改→复验”为一轮，关联 ISSUE、触发失败/反馈、修改与复验证据。同一轮可覆盖多项失败，不按测试条数倍增；无改动重跑不计。
- 阻塞事件：独立进入阻塞状态才计一次，记录事件 ID、原因（授权/环境/依赖/质量）、进入/解除时间与证据；同一未解除事件反复提醒不重复计，解除后再次阻塞计新事件。正常汇报与已覆盖授权不是阻塞。

当前取不到的值为 N/A＋原因；历史未记录为 NOT RECORDED，绝不补零或估算成实测。比较版本必须是同一任务、验收及计数口径，分别报告质量、人工整理时间、漏检和额外成本；未采集项按上述缺失规则处理。试点小样本只描述观察，不宣称普遍提升。

**理由：**满足评估 §d 第 7 项试点所需的可比性，防止用删检查、隐瞒失败或缺失值美化成本。

## D11 · 授权与审计

**决策：**每个记录动作（初始化/变更/执行/状态查询/批准/导出）均留 actor、object、environment、scope、source 及时间；环境至少含项目根目录、平台/Python 版本与目标环境标识，来源注明用户答复、此前授权或工具事实。记录身份是审计陈述，不声称已认证真人或独立审查者。

CLI 永不自动 commit、tag、push 或部署；不会因批准阶段顺带创建这些记录。检查点材料创建只能依据已有明确授权，在记录中引用动作、对象、环境、范围和来源；已有范围内授权不反复索取，超范围先给出具体可审查方案。准备/dry-run 授权不等于执行授权，CLI 参数或沉默也不等于用户同意（SKILL.md §3）。配置检查命令不授予部署/迁移等额外操作权限；产品不提供这些执行能力，也不声称能沙箱约束任意用户命令。

查询为审计可追加记录，但不改写检查结果；审计失败须报告，不能宣称已留痕。授权/例外/基线变更以 decisions 追加，不删除旧来源。

**理由：**审计保留动作依据，不以工具审批替代用户授权，也不把授权记录包装成强制安全系统。

## D12 · 明确不做与证据上限

**决策：**排除自主编码、部署/迁移执行、自动回滚、强制安全授权、独立审查保证、多客户端兼容、IDE 扩展、SaaS/多租户、CLI v1 非代码项目、v1 MCP server，以及任何模型调用。版本指纹是本地文件/Git 取证，不构成模型调用例外。设计、编码与修复留在用户客户端，产品只执行明确配置的检查、记录与验证，不自动修复失败。

**零退出码不证明需求正确**，哈希不证明测试充分，阶段通过也不保证无错误、独立审查或生产可用。检查点仅为恢复材料，不证明已经验证可恢复（评估 §c–§e、SKILL.md §3、§6）。

**理由：**这些能力需要另一套执行、权限或服务边界，超出本地取证 MVP；必须保留测试与证据的实际证明上限。

## D13 · 版本与兼容

**决策：**数据库 `metadata.schema_version` 存整数，独立于产品版本。CLI 仅打开自身支持的 schema；旧库只能在迁移前保留可恢复副本后按顺序向前迁移，事务失败不留下半迁移状态；禁止降级迁移。遇到比 CLI 更新的 schema，读取/写入都拒绝，返回 6，不尝试猜测字段或自动重建库。迁移副本遵守 D08 的发现范围规则。

仓库 `VERSION` 是发布版本的唯一来源，CLI 报告同一值：兼容修复升 patch、新增兼容能力升 minor、不兼容 CLI/JSON 契约或存储变更升 major；0.x 阶段的不兼容变更升 minor 并明确说明。不因 Step 0 文档落盘改版本；后续行为变更发布时更新 VERSION 与相应证据。

任何技能行为变更后重跑 `evals/` 的三例，分别检查功能和流程，保留版本/技能哈希及评测证据（README“评测与版本维护”）。适配器改变 Agent 行为，必须重跑；纯 CLI 改动若不改变技能行为，不要求重跑技能 evals，但仍需对应 CLI 验证。不可把 CI 的功能复跑冒充 fresh-agent 执行或流程审查。

**理由：**拒绝较新 schema 防止旧程序损坏状态；把产品发布、状态迁移和技能行为评测分别绑定其真正影响。

## Step 1 slice

只构建：Python >= 3.10、标准库的 `spd init` / `spd status`（含 `--json`）/ `spd check`；需求→验收→阶段→检查结构化映射、实施前基线冻结与完整变更历史；目标项目 `.spd/state.db`、`config.json`、`evidence/`；运行用户明确配置的检查，保存日志/退出码/版本指纹与审计，建立证据存储并显示过期需复验。阶段通过状态不得由 Step 1 伪造。

明确推迟：`approve-stage`、`export`、Standard Agent 适配文件与客户端实测、门禁强制执行及自动前序 smoke、问题/修复轮次/人工例外工作流、自动度量与精简交付记录、真实项目试点。Lite/Full 的 CLI 模式支持继续推迟，非代码项目仍不进入 CLI v1。上述后续项在本文件只定义约束，不在 Step 1 提前实现。
