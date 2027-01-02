<!-- SPDX-License-Identifier: MIT -->
# flow 资产整理规则（分册）

读本册的时机：复盘里要决定某个 work flow 该 `promote_from_work`、`replace`、`deprecate`、`delete`，或发现两个 flow 功能重叠时。主册原则见 `../SKILL.md`；语法细节见 `ygo-flow-dsl`；字段白名单以 `knowledge/p6/prompts/review-v1.system.txt` 与 `the integrating host's p6/review_validate.py` 为准。

## 1. flow 的唯一身份
一个 flow 资产的唯一身份 = **功能/意图**（`@intent`）+ **触发时机/窗口**（`@when`/命令 prompt）+ **前提**（`@requires`）+ **关联卡**（`@cards`）+ **kind**（`line`/`card_template`/`response`）。
- 身份相同、步骤主干只是写法不同（等价展开、重复冗余步骤、同局面的不同写法）→ 同一功能，只保留一份。
- 身份不同（例如“结束回合”、“继续展开”、“只做单卡模板”）→ 不同资产；即使用同一套卡，也不是重复。
- DSL 用游戏规则语义写意图，引擎窗口（`select_effect_yn`、`select_place`、`select_unselect_card`、End 阶段 chain）由编译器/执行层适配；因此不要按“引擎步骤写法”拆资产，而要按功能/决策拆。

## 2. 判重流程（先读现有资产）
1. 读 review 注入的【当前资产清单】（active + deprecated + meta tagged/untagged + 统计）。
2. 对候选读现有 flow 正文：`flow_library_read {deck,id}` 或 `flow_read`；看 `diff/diff_text`（缺卡/需删换的步骤）。
3. 逐项对照：`@intent` 是否同功能？`@kind` 是否同型？`@cards` 是否同卡集（或子集）？`@requires` 是否同前提？`@when`/触发窗口是否互斥？步骤主干是否同一时序？
4. 需要局部改时：`flow_tool write` 带 `from_library:"library:<deck>/<id>"` 复制副本，只改缺失/错误 1-2 步，验证后再 `replace`；不要从零重写已验证主干，也不要直接把旧 flow 原名改内容后当新 flow。
5. 无法判定时保留现状并写 `deprecate` 证据/why 说明，不瞎猜合并。

## 3. 动作判定表
| 情况 | 动作 | 说明 |
| --- | --- | --- |
| 功能唯一、work 沙箱新 flow、验证通过、id 不在库 | `flow_candidates` `promote_from_work` | flow_id=work 文件名（文本 flow）；work_session/work_path/claim_id/why 必填 |
| 同功能已有库 flow，本次有更好的修正/合并版本 | `flow_candidates` `replace` | flow_id 必须是已有 id；同时给 work 文件；新内容必须带合法 meta；why 写清合了谁/修复了哪步 |
| 旧 flow 被本局证伪/误导/过时/冗余，且没有替代稿 | `asset_actions` `{kind:"flow", id, action:"deprecate", reason, replaced_by?}` | 文件保留；reason 写清被证伪的步骤/证据；replaced_by 需为 active 同类 id |
| 旧 flow 被证伪但有修正稿 | `flow_candidates` `replace`（优先）| 若还另有一个被替代的旧 id，可再 deprecate 它并 replaced_by 新 id |
| 此前被废弃的 flow 实际仍需要 | `asset_actions` `restore` | 仅 deprecated id；reason 必填 |
| 新 flow 与库内已有 id 同名但想“新增” | 不允许 → 用 `replace` | validator 会以 flow already in library 拒绝整单 |
| 两个 flow 功能重复且都可用 | 保留更通用/已验证/统计更好的；另一个 `deprecate` + `replaced_by` | 不删除文件；不要同时给两份 promote |
| 只是想在现有 flow 上加一个校验/断言 | `replace` 更新原 flow（meta 更新）| 不新建近重复 |

## 4. 合并（去重）怎么做
- 先找“保留者”：一般选 `@kind: line` 中更通用、meta 完整、真实引擎验证通过、统计（applications/wins）更好的那份；单卡功能则抽成 `@kind: card_template` 并 `@cards` 写全外层卡+目标卡。
- 合并方式优先级：`replace` 保留者并合入另一个的主干/条件；若被合并者无法并入（不同前提/不同决策），它们就不是重复，不要硬合并。
- 被合并者：`asset_actions` `deprecate` + `replaced_by`=保留者 id，`reason` 写“与 <id> 功能重复；本局/对比证据……”。
- 不要用 `delete` 代替 `deprecate`（delete 仅历史保留，优先可追溯的 deprecate）。

## 5. 拆分 / 新建
- 一个 flow 同时做“展开+斩杀+保命”等多种策略 → 按决策拆成多条（各自 `@intent/@requires/@when` 写清适用面），或主干保留、条件分支用 `if/phase`；不要靠上下文猜两种策略。
- 一份多卡 line 里发现一个可独立复用的单卡模板 → 可另立 `@kind: card_template`（`@cards` 同时写外层卡与目标卡），但 line 不应同时承担同一单卡功能的重复职责；重复时保留更通用的那份。
- 只有一个局面的特化线、没有通用意图 → 不应当作新资产，或写清 `@requires`/`@when` 并在 `why` 里说明它何时适用。

## 6. 持久化前必须满足
- work 文件是 `.flow` 文本（禁止新增 ygo-flow/1 JSON 资产；promote_from_archive 只是 deprecated 历史入口）。
- `compile` + 真实引擎 `dryrun` 通过，`simulation.level=core`、无 `errors`、无未结算行动；含 `spsummon` 宏时 `macro_verified=true` 且有 `.macro` 缓存证据；不通过不 promote。
- 新 promote/replace 的 flow 头注释合法（`@intent/@cards/@kind/@requires`，card_template/response 的 `@cards` 非空）；缺失/非法会被 `E_FLOW_META_REQUIRED`/`E_FLOW_META_INVALID` 拒绝。
- 文件 id 必须一致：文本 flow 的 id = 文件名去扩展名；`flow_id` 字段与之一致。
- goal FAIL 的 practice case：默认不得 promote/replace；若确属目标特化，写 `goal_override`（reason + goal_conditions）并把约束写进 `@requires`；deprecate/delete 不受此限。
- 不手填统计/confidence/status；这些由运行期自动记账。

## 7. 反例（review 常见错误）
- 把同一功能在另一局的写法当新 flow promote → 重复资产；应比较后 replace/deprecate。
- 只记一条 claim 说“某步不弹 prompt”，但坏 flow 仍留在库 → 必须 `replace` 或 `asset_actions.deprecate` 该 flow。
- 给已有 id 用 `promote_from_work` → 整单被拒；用 `replace`。
- 交一个没写 meta 的新 flow → 被 `E_FLOW_META_REQUIRED` 拒；先补头注释。
- `@intent` 写“通用展开”但实际只适用于特定局面 → 前提应写进 `@requires/@when`，否则注入会误导。

## 8. 复盘动作最小模板
- 新 flow：`flow_candidates` 项 `{action:promote_from_work, flow_id, work_session, work_path, claim_id, axis?, why}`。
- 更新：`{action:replace, flow_id, work_session, work_path, claim_id, axis?, why}`（work 文件含新 meta）。
- 废弃：`asset_actions` 项 `{kind:"flow", id, action:"deprecate", reason, replaced_by?}`。
- 恢复：`{kind:"flow", id, action:"restore", reason}`。
字段白名单与上限（routine ≤2 flow_candidates、asset_actions ≤6）以 review prompt/validator 为准；不要写 `notes` 数组、`evidence_note` 等未列字段。

## 9. 子 flow def 资产（2027-01-02，RFC 20270102 §4）
- **def 容器晋升**：work 文件顶层可写 `def <name> { ... }`（phase 内片段，禁 phase/end）。`promote_from_work` 整文件晋升（defs 随 doc 落库，index 缓存 `def_names`；`meta.kind=card_template` 既有 kind，不新增候选类型）。只有 def、主 flow 为薄示例或空 steps 的 def 容器文件也可晋升；作主 flow 提交仍受 `single_step_flow` 门（def 容器不能当主 flow 执行）。
- **lib 引用非复制**：晋升后库资产可被 `call lib:<deck>/<flow_id>/<def_name>` 引用（源文件不含被调者文本，库资产原封不动）；整文件执行仍用 `flow_file:"library:<deck>/<id>"`。主 flow 不可被 call（call 必须指名 def；两段 `lib:<deck>/<id>` 报 `lib_ref_missing_def`）。deprecated/retired 资产的 def 不可 call（`lib_def_unavailable`）；deprecate/restore 作用于整资产（含 defs）。
- **def 判重**：def 是片段，身份同样按功能/意图 + `@cards` + 前提判定。同 deck 内功能重复的 def → 保留更通用/已验证的一份，其余随整资产 `replace`/`deprecate`（def 不单独走候选类型，随所属文件整理）。不要把同一 def 复制到多个文件再各自 promote。
- **def 示例（新瞬时 phase 语义，禁 auto {}/旧 phase 容器）**：顶层 `def negate { chain 灰流丽 { effect { select_card [灰流丽] } } }`；主 flow 写 `phase Main1` 换行平级 `call local:negate` 再 `end`。跨文件/库复用写 `call lib:<deck>/<id>/<def>`。语法细节见 `ygo-flow-dsl`。
- **经验生成实例不晋升（generator_asset）**：`source=exp_script` 或带 `generated_by` 标记的 flow 实例是生成器资产（存生成器不存实例），**不得** `promote_from_archive`/`promote_from_work`/`replace` 进库；宿主 validator 应以 `exp_generated_not_promotable` 拒绝整单（公开 `flow_library` 不实现该策略规则）。【本局 flow 归档清单】把这类实例标 `generator_asset`（non-promotable）。要泛化某次生成的具体 flow → 修改/新增策略脚本（`experience_candidates` 既有路），不要晋升实例。
- **复用统计**：lib def call 执行计入 `ygo-asset-reuse/1` 的 `executed.library_def_call`（按资产聚合，informational 不入 gate）；资产 stats uses/completed/interrupted 既有口径扩展到 def 调用。不手填这些数字。