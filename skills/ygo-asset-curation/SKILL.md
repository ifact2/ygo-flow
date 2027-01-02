<!-- SPDX-License-Identifier: MIT -->
---
name: ygo-asset-curation
description: 复盘（review）时整理 YgoPlayer 的 flow 库与按轴策略脚本资产：功能唯一（一个 flow 一个功能，重复合并/replace/deprecate）、决策分明、先验证正确再持久化、补 @intent/@cards/@kind/@requires 元数据让资产可检索。适用于复盘里做 promote/replace/delete、asset_actions(deprecate/restore)、experience_candidates 或补 flow 头注释；不用于对局决策。
version: 1.0.0
---

# YGO 资产整理（复盘专用）

> 单一权威：本 skill。复盘期按需加载（manual；review prompt 引用；用 review tool_calls `load_skill` 加载本册与 4 个分册 `ygo-asset-curation-flow/-experience/-meta/-verify`）；不要在决策 prompt 里注入或使用。语法权威仍是 `ygo-flow-dsl`，策略脚本接口仍是根 `AGENTS.md`「经验即脚本」与 `ygo-flow-authoring`。

## 路由
- 前提：已进入复盘（review），手上有当前 revision 的资产清单、work flow 文件或经验候选。
- 前置技能：无（知识分类见 `ygo-knowledge-taxonomy`；写 flow 语法细节按需 `ygo-flow-dsl`；策略脚本接口按需 `ygo-flow-authoring`）。
- 适用：复盘里决定 `flow_candidates`（promote_from_work / replace / delete）、`asset_actions`（deprecate / restore）、`experience_candidates`，或给 flow 补头注释 meta。
- 不适用：对局中的单步/flow authoring（用 `ygo-flow-dsl`）；规则结算推理（用 `ygo-rules-reasoning`）；知识分类本身（用 `ygo-knowledge-taxonomy`）。
- 关联：`ygo-flow-dsl`（语法与编译错误）；`ygo-flow-authoring`（方法论/生命周期）；`ygo-knowledge-taxonomy`（轴/卡组/对方知识分类）。

## 为什么（底层理由）
ygo-flow DSL 用**游戏规则语义**表述计划（发动什么效果、选什么卡、连锁什么），不关心引擎每一步如何推送窗口（`select_effect_yn`、`select_place`、`select_unselect_card`、End 阶段 chain 等由编译器/执行层适配）。因此一个 flow 资产的可检索身份是**功能/意图 + 成立前提 + 触发时机**，不是某个局面下的引擎步骤序列。

这个身份必须唯一：功能重叠的 flow 会在资产目录/注入里争抢“同局面用哪份”，同一意图两份资产 = 两个决策来源；策略脚本同理。整理资产=维护这个唯一身份与清晰的决策边界，不是给 work 文件换个名字入库。

## 五条整理原则
1. **功能唯一**：一个 flow 只承担一个明确功能（一条主轴、或一个单卡/单响应模板）。同 `@intent/@cards/@requires/@when` 且步骤主干相同的重复资产 → 保留最通用且已验证的一份，其余 `replace`（合并）或 `deprecate`（`replaced_by` 指向保留者）。
2. **决策分明**：同一局面下的不同决策（结束回合 vs 继续展开、保留资源 vs 抢血、响应手坑 vs 不响应）必须是**不同资产**，并在 `@intent/@requires/@when` 写清分界；不让一份 flow 靠上下文猜两种策略。策略脚本一个 id 一条可执行判断；冲突规则改 `when/trigger` 而不是复制脚本。
3. **先验证正确再持久化**：flow 必须 `compile` + 真实引擎 `dryrun` 通过（`simulation.level=core`，无未结算行动/无错误；含 `spsummon` 宏必须 `macro_verified=true`）；策略脚本必须过加载/执行/META 相关测试。未验证的只留在 work/候选，不 promote/replace 进库。
4. **元数据可检索**：新 promote/replace 的 flow 必须有合法头注释 `@intent/@cards/@kind/@requires`（可选 `@axis/@when`）；策略脚本必须有合法 `META`（id/axis/kind/mode/auto宿主策略层/prompts/when/trigger/claim/source/handling）。untagged 存量可以后补，但“补 meta”本身是整理动作。
5. **变更留痕**：deprecate 不删文件/不抹证据；写清 `reason`，能指向保留者就写 `replaced_by`。`restore` 只恢复确实需要的资产；所有动作走 review 的 `flow_candidates`/`asset_actions`/`experience_candidates`，自动写入资产生命周期记录。

## 复盘主线（6 步）
1. **看清单**：读 review 注入的【当前资产清单】（含 active/deprecated、meta=tagged/untagged、applications/wins 等统计）与本局 work flow/经验候选，列出待整理项。
2. **判重**：把候选与现有资产按功能/意图、`@kind`、`@cards`、`@requires`、`@when` 对比；需要看正文时用 `flow_library_read` / `flow_read`（只读）。判定表见 `references/flow-curation.md`。
   - 完全同功能且新内容更好 → `replace`（`flow_id` 指向旧资产，work 文件带完整 meta）。
   - 完全同功能且旧资产被证伪/过时 → `asset_actions.deprecate`（`reason` 写清被哪一步证伪，`replaced_by` 可选）。
   - 仅局部匹配/不同触发前提 → 不新建重复资产：改现有资产，或确属另一功能才作为独立资产（单卡模板用 `@kind: card_template` 拆小）。
3. **验证**：按 `references/verification-checklist.md` 对候选跑验证；未通过 → 不 promote，改为修文件或 `deprecate` 错误资产。
4. **补 meta**：按 `references/meta-guide.md` 写 flow 头注释；策略脚本按同一分册 META 清单。
5. **执行动作**：flow 用 `flow_candidates`（`promote_from_work`/`replace`/`delete`；`promote_from_archive` 仅 deprecated 历史兼容），经验用 `experience_candidates`（生成脚本文件），废弃/恢复用 `asset_actions`。
6. **写 why**：`why` 必须说明“与哪份现有资产重复/被哪一步证伪/合并了谁/为什么另立功能”；只写“测试通过”不算。

## 分册（按需读取）
- `references/flow-curation.md` —— 何时新建/合并/replace/deprecate flow；判定表、反例、work flow 取舍。
- `references/experience-curation.md` —— 策略脚本的唯一性、合并/停用、META、deferred 与测试。
- `references/meta-guide.md` —— flow 头注释字段/示例/校验；经验 META 字段与 `_shared` 规则。
- `references/verification-checklist.md` —— compile/dryrun/宏/经验测试/元数据校验的命令清单与通过标准。

## 红线
- 不在对局决策里加载本 skill；不把本 skill 的整理规则写进决策 system prompt。
- 不把同一功能的另一个局面版本硬塞成“新 flow”；不为了凑数 promote 未验证 work。
- 不手写应用统计数字（applications/wins/losses 由运行期自动记账）；review 只写 claim/why/action。
- 不新增 deck 级经验（按轴 `experiences/<axis>/<id>.py`，通用放 `general/`）；旧 `experience.json` 不再新增。
- 不删除 deprecated 资产文件；不绕过 `flow.validate_flow_meta`/review validator。
- 不晋升策略脚本生成的 flow 实例（`generator_asset`，存生成器不存实例）；要泛化改/增策略脚本（`experience_candidates`）。def 容器整文件晋升与 `call lib:` 引用见 `references/flow-curation.md` §9。

## 参考
- `references/flow-curation.md` —— 判重/合并/replace/deprecate 时读。
- `references/experience-curation.md` —— 处理 `experience_candidates` 或停用旧脚本时读。
- `references/meta-guide.md` —— 写/补 flow 头注释或经验 META 时读。
- `references/verification-checklist.md` —— 每次持久化前读并执行。