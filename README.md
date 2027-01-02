# ygo-flow

> **⚠️ Active development / 高频开发中 — main 直推，无稳定性保证。**
> This repository is under active development. Changes are pushed directly to `main`; breaking changes may land at any time. There are no stability guarantees and no versioned releases yet. The Python API and the `ygo-flow-text/3.0` DSL syntax may change without notice — do not depend on it in production. Versioning will be introduced once the design stabilises.
> **本仓库处于高频开发阶段**：所有修改直接推到 `main`，可能随时出现破坏性变更；**没有稳定性保证，也还没有版本化发布**，API / DSL 语法可能随时变化，不建议用于生产依赖；稳定后再引入版本管理。

> **代码状态（2027-01-02 同步）**：`ygo_flow/` 已同步上游开发工作区 2027-01-02 的 3.0 文本 DSL 与编译器（含子 flow `def`/`call`、控制流 `try`/`any`、`effect=N` 卡文效果序号、唯一/强制 select=assert、动作无 `chain` 的结算期机械 pass、`plan_effect_no`、逐行动结算、`phase` 锚定、`spsummon` 编译期宏、动态 entry 续写（手写 `resume` 已关闭）、`assert`、头注释 `@intent/@cards/@kind/@requires` 元数据、结算提示步骤作用域强制、单卡糖、`auto {}` 移除（机械默认无条件）、`phase End`/`end` 分离）、canonical 校验/执行器、`flow_compile`/`flow_macro`/`flow_control`/`flow_subflow`/`flow_effect`、行号定位、静态检查、flow work/library/review 工具、可选的 dryrun HTTP 客户端与卡牌契约只读加载器（BYO 数据目录，默认 `<cwd>/card_contracts`，可用环境变量 `YGO_CARD_CONTRACTS_DIR` 覆盖）；`tools/card_contract_extractor/` 提供卡牌契约静态提取器（BYO-scripts，只含工具代码）。
> 上层业务/宿主（控制器、authoring loop、默认决策链候选源、经验/策略层、复盘/评审、训练与实例数据）不属于 ygo-flow 基础设施，见文末「公开范围与宿主边界」；卡牌契约的实际数据与校准由使用者自备（上游许可数据，不在本仓库）。真实引擎推演在独立的 `ygo-flow-dryrun` 仓库。

> **非官方项目。** 与 Konami 无关联，未获其认可或赞助。“Yu-Gi-Oh!”是 Konami Digital Entertainment 的商标。本仓库不包含任何卡牌数据库、Lua 脚本、卡文、卡图、禁限表或其他游戏素材；示例 flow 中的卡名只是提名性引用，卡数据由使用者自备。

**English brief.** This repository is the MIT-licensed L1 plan layer: a bare-body `ygo-flow-text/3.0` DSL (header metadata, sub-flow `def`/`call`, control flow `try`/`any`, `effect=N` card-text ordinals, the compile-time `spsummon` macro, dynamic `entry` continuation — hand-written `resume` is closed — and rule-intent `chain`/`end` semantics), the canonical `ygo-flow/1` validator/executor, a static semantic checker, source-line error localization, flow sandbox/library helpers, an optional card-contract read-only loader (BYO data directory), and a standalone card-contract extractor tool (`tools/card_contract_extractor/`; bring your own YGOPro `cards.cdb`/Lua; no card data, scripts or generated contracts are shipped). The L2 real-OCGCore snapshot dry-runner lives in `ygo-flow-dryrun` (AGPL-3.0-or-later). The controller, authoring loop, default-candidate provider, experience/strategy layer, review workflow, training and instance data are upper-layer business in the integrating host (YgoPlayer in this workspace) and are not part of this infrastructure; card-contract data and calibration are BYO. The public repositories are self-contained and depend on nothing in the host; the dependency direction is host → ygo-flow. Expect active changes on `main`.

`ygo-flow` 是面向「验证器在环（verifier-in-the-loop）」决斗 agent 的**计划 DSL + 校验层**：LLM 不再逐步回答每个机械提示（“选哪张连锁”“选哪张卡”“是/否”“哪个选项”），而是写一份 **flow** —— 一段可检查、可推演、可中断回退的多步计划。引擎只按真实合法 offers 裁决；计划映射不上就中断，交回 LLM 重规划或续写。

整体分三层：

- **L1 ygo-flow（本仓库，MIT）**：flow 的书写/表示（3.0 文本 DSL 与 canonical `ygo-flow/1` JSON）、静态校验、行号定位、中断语义。
- **L2 ygo-flow-dryrun（另一仓库，AGPL-3.0-or-later）**：把真实对局中局快照恢复进新的 OCGCore WASM 实例，用**真实引擎**逐步推演 flow；有快照时 `compile` 的结果就是“证明”。
- **上层业务 / 集成宿主（YgoPlayer 等，不在本仓库）**：flow 文件工具、提交/安装/中断/replan/续写、authoring loop、默认决策候选源与策略层、复盘/评审、卡牌契约的渲染/提示注入/归因与校准、快照抓取与运行期决策编排。这些是可选集成，不是本基础设施的依赖；公开仓不 import 它们。

## 文档索引（2027-01-02）

| 文档 | 内容 |
| --- | --- |
| [docs/design-20270101.md](docs/design-20270101.md) | 2027-01-01 总体设计与数据流（compile=证明、同源、默认链、生命周期、RFC 愿景） |
| [docs/flow-text-3.0.md](docs/flow-text-3.0.md) | `ygo-flow-text/3.0` 文本 DSL 规范摘要（裸正文、头注释 meta、chain/opp/phase、`spsummon` 宏、动态 entry、省略族、错误码） |
| [docs/subflows-and-control.md](docs/subflows-and-control.md) | 子 flow `def`/`call` 与控制流 `try`/`any`、宿主 resolver/probe 契约（2027-01-02） |
| [docs/integration-contract.md](docs/integration-contract.md) | 集成契约：settings 属性、se 键、dryrun 快照协议、`default_candidates`、playbook/guards.json schema、错误降级 |
| [docs/card-contracts.md](docs/card-contracts.md) | 卡牌行为契约（`ygo-card-contract/1` 结构、工具公开/数据不公开、校准不随附、数据边界） |
| [docs/card-contract-extractor.md](docs/card-contract-extractor.md) | 卡牌契约静态提取器工具（BYO-scripts：自备 `cards.cdb`/Lua 本地生成；用法、输出 schema、限制与数据边界） |
| [CHANGELOG.md](CHANGELOG.md) | 本仓库文档/骨架变更记录 |
| [docs/dsl.md](docs/dsl.md) | **2026-12-27 历史** `ygo-flow/1` JSON 字段参考；现行 3.0 文本语义见 `docs/flow-text-3.0.md` 与 `skills/ygo-flow-dsl/` |
| [docs/performance.md](docs/performance.md) + [docs/performance-data.json](docs/performance-data.json) | 2026-12-27 的 LLM 决策耗时实测与推导数据 |
| [docs/skill-authoring.md](docs/skill-authoring.md) | 2026-12-27 的技能编写方法（测量 → 契约 → 校验循环） |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | 上游归属与许可说明 |

## 2027-01-02 设计速览

> **2027-01-02 语法更新（优先于下文旧示例）**：新增顶层 `def <name> { ... }` 子 flow（单一 phase 内，禁 `phase`/`end`）与 `call local:<name>` / `call lib:<deck>/<flow_id>/<def_name>`（引用不复制；会话级 def 注册表与库解析由宿主集成，公开 `compile_flow_text` 接受 `subflow_resolver`）；控制流 `try`（可选，不可行跳过）、`any`（备选挑第一个可行，全不可行才中断）、`try any` 组合由宿主注入的 `probe_fn` 用真实 dryrun 仲裁（`ygo_flow.flow_control` 提供纯逻辑与预算/降级，不内置引擎）；同卡多效果写 `chain 卡名 effect=N`（N=卡文序号①②③，编译器按契约 `effect_numbers` 映射引擎 desc；缺失/冲突/未映射→带 1-based 行号编译错误，需自备契约数据）；唯一/强制选择窗口的 select 步骤可省略，写了=断言（多 offer 绝不跳过）；动作步未写 `chain` 时结算期 `select_chain` 机械 pass，活跃 flow 未声明的可选诱发 `select_effect_yn` 由计划主动答 no（`auto=plan_effect_no`，`select_yesno` 默认 yes 不变）。
>
> **2027-01-01 语法更新（优先于下文旧示例）**：`phase X` 是瞬时转阶段声明，平级后续步骤才是该阶段行动；`phase X { ... }` 花括号只写转入前连锁（chain/chain_pass/opp chain）。`phase End` = 进入结束阶段，`end` = 回合真正结束；裸 `end` 自动展开为 `[phase End, end]`，`end { ... }` 不再接受。`auto {}` 已移除（`text_auto_removed`）：机械默认无条件硬编码（select_card count=min / select_option index=0 / select_position face_up_attack / select_place 首个合法 / yn 默认 yes）。`chain 卡名`、`opp chain 卡名` 可省略花括号（无块=只声明发动）；`spsummon_effect` 改名 `spsummon`（effect{} 内=效果特召宏；顶层=原语）。

### 0. 设计哲学：用游戏规则语义写计划，不写引擎窗口

**ygo-flow DSL 以最直观的游戏规则语义表述计划，不关心运行时引擎每一步如何推送给玩家。** 书写者表达的是“发动什么效果、选什么卡、连锁什么”——引擎内部机制（`select_effect_yn` 窗口、`select_place` 询问、`select_unselect_card` 交互态、prompt 推送顺序）由编译器/执行层自动适配，对 DSL 书写者透明。

| DSL 语义（书写者写） | 引擎机制（执行层适配，不要写进 DSL） |
| --- | --- |
| `chain 卡名 { effect { ... } }` = 发动这张卡的效果（独立效果发动） | 引擎可能推 `select_effect_yn`（yes/no）或 `select_chain` offer；`chain` 对同一张卡的 yn 窗口隐含 `yes`，作者不写 `effect_yes`/`effect_no` |
| `select_card [目标卡] count=N` = 选卡 | 引擎 `select_unselect_card` 交互态由 `select_card` 步骤逐次 toggle 自动完成（不新增 op） |
| `spsummon <被特召卡> { place … chain <同一张卡> { effect { … } } }` = 效果特召并处理登场诱发 | 引擎 `select_card`/`select_place`/`select_effect_yn` 序列由编译器按真实快照展开；`chain`=发动、空块/`pass`=不发动；不写 `effect_yes`/`effect_no`（`auto {}` 已移除） |
| `end` = 结束回合 | `phase End` 进入结束阶段；裸 `end` 自动展开为 `[phase End, end]`。想在 End 阶段连锁，把 `chain`/`chain_pass` 写在显式 `phase End` 之后、`end` 之前；引擎 End 阶段的己方 `select_chain` 询问由执行层机械 pass（强制窗口取首个 forced） |
| `phase Main1` / `opp phase Battle` = 瞬时阶段声明；平级后续步骤是该阶段行动，花括号只写转入前连锁 | 引擎 prompt 推送顺序与阶段事件由 observation/phase 匹配适配 |
| **没有 `auto {}`**：机械默认无条件 | select_card count=min / select_option 0 / select_position face_up_attack / select_place 首个合法 / yn 默认 yes；显式步骤优先；宏/chain 的规则语义高于机械默认（空块=不发动、chain=发动） |

**English brief.** The ygo-flow DSL expresses plans in game-rule intent (activate an effect, pick a card, chain a card), not in engine prompt steps. Engine mechanics — `select_effect_yn` windows, `select_place` prompts, `select_unselect_card` toggling, prompt ordering — are adapted by the compiler/runtime and are not written into the flow.

**含义**：flow 的身份是**游戏规则层面的功能/意图**（+ 成立前提 + 触发时机），不是某个局面下的引擎窗口序列；因此 flow 资产按功能唯一、按决策分明地整理（见 `skills/ygo-asset-curation/`）。

### 1. flow 是意图声明（3.0 文本 DSL）

flow 文件是一段**裸语句序列**，直接写 `activate` / `summon` / `chain` / `if` / `while` 等（手写 `resume` 已关闭，续写只在提交层用动态 entry），不再有 `schema/id/deck/when/require/steps { }` 外壳（运行/安装条件由集成方可选的策略层决定）。主要语法：

- **动作组**：`activate` / `summon` / `spsummon` / `set_monster` / `set_spell` / `reposition`；`chain 卡名 { cost { ... } effect { ... } }` 表示我方连锁；`opp chain 卡名 { ... }` 表示预期对手动作。同卡多个效果用 `effect=N`（卡文序号 1-based）选定，专家选择器 `desc_contains`/`index` 仍保留；`option` 不是效果选择器。
- **`opp` 双语义 / 对方作用域**：`opp chain`、`opp phase`、`opp <action>` 把对手动作写进计划。dryrun 由真实引擎驱动对手从合法 offers 执行匹配动作；运行期只匹配真实对手动作、只执行我方步骤；不匹配/超时按 `on_mismatch=skip`（默认，跳过整个 scope）或 `on_mismatch=interrupt`（交 LLM replan）。
- **阶段声明**：`phase <name>` / `opp phase <name> [on_mismatch=...] { <转入前连锁> }`（Draw/Standby/Main1/Battle/Main2/End；`on_mismatch` 直接写在 `{` 前，没有方括号）。`phase X` 是瞬时转阶段声明，平级后续步骤才是该阶段行动；花括号只允许 `chain`/`chain_pass`/`opp chain`（转入前连锁）。阶段头不是安装条件；阶段未到时的中间 prompt 由既有层回答，flow 等待而不是跳过。
- **结算作用域（2027-01-01 收紧）**：`select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 等结算提示步骤**只能写在触发它的动作的 `effect {}` / `cost {}` 内**（或这些块内的 `if`/`while`/`branch`），不能裸写在文件顶层或 `phase` 块直接层，否则报 `text_scope_violation`。`chain` 块内不支持语句仍报 `chain_unsupported_stmt`（提示步骤请包进 `effect { ... }`）；`auto {}` 已移除（任何位置写 `auto {}` 报 `text_auto_removed`）。
- **续写：动态 entry（手写 `resume` 已关闭）**：flow 文件是纯计划模板，不在文件里写续写点；文本任何位置写 `resume` 报 `text_resume_dynamic_only`，JSON 模板带 `resume` 元数据在 compile/install 报 `resume_dynamic_only`。续写用同一模板/库 ref + 提交 JSON `"resume": true` + `"entry": "<定位器>"`（如 `activate id:<卡号>`、`phase Main1`、`path:steps[i].follow[j]`、`n:<N>`）：前缀只作语境不重放，后缀按嵌套块时序展开，入口步必须匹配当前 prompt + offers；骨架矛盾/无证据分别报 `entry_skeleton_mismatch` / `entry_skeleton_unverified`。
- **`return unknown`**：唯一合法的提前结束，**只能写在产生未知的行动的 `effect {}`（或 `cost {}`）内并作为该块最后一条可执行语句**；写在文件顶层、`phase` 块或 `chain` 直接层报 `text_scope_violation`。编译为 `resolution_cut`/`continuation_required`，并把所在容器记录在 `returns[0].container`（`flow_to_text` 据此写回内层最后一行）；只有在行动中已实际引入未知信息（抽卡身份 `drawn_card_identity` / 对方隐藏选择 `opponent_unknown_choice`）时才被真实引擎接受。
- **头注释 meta（soft）**：第一条执行语句之前的连续 `# @intent / @cards / @kind / @requires`（可选 `@axis` / `@when`）解析为 `doc.meta`；写了必须合法（`text_meta_*` 带行号），不写=untagged 仍可运行/编译。其余行首/行尾 `# ...` 抽取为顶层 `annotations`（不参与执行）；`# @note: ...` 仍附回该步骤的 legacy `note`。
- **控制流与环境**：`if` / `else` / `while` / `branch` / 步骤级 `when`；`try` / `any` 为引擎仲裁的可选/备选控制节点（详见 [docs/subflows-and-control.md](docs/subflows-and-control.md)，宿主注入 `probe_fn`）；只读环境共 33 个键（文本层合并成 26 个变量写法，数值用比较符），只支持 `and`，不支持 `or`、算术或用户变量。运行期未知按 false（安全侧）；步骤 `when` 不成立是**中断**，不是跳过。
- **子 flow `def`/`call`**：`def <name> { ... }` 只能顶层且限定单一 phase（禁 phase/opp phase/end）；`call local:<name>` 走宿主会话级 def 注册表（同文件 def 无需 resolver），`call lib:<deck>/<flow_id>/<def_name>` 走宿主 flow 库（最新 active；deprecated/retired 不可用）。主 flow 不可被 call；无参数；环 `call_cycle_detected`、深度上限 8、体量上限 2048；def-only 文件是合法模板但不能当主 flow。`flow_library` 的索引记录 `def_names`。
- **`assert` 检查点**：在上一动作结算、回到自由决策点后，用真实 dryrun/运行期状态证伪模型预期（数值、卡区、`all/any/not` 组合）；失败 `assert_failed` → 带行号打回或运行期 replan。
- **参数省略族**：**省略 = 按引擎唯一合法值 / 集成方默认候选 / 机械默认；写了 = 显式断言（写错带 1-based 行号报错）**。唯一/强制窗口的 select 步骤写了即断言：引擎自动结算或被 forced/机械等自动层代答都视为满足（`select_assert`），多 offer 绝不跳过。`select_card` 的 `count` 在引擎固定数量时可省略，多选写 `count=min|max|N`；`select_option` 唯一选项或 `select_effect_yn/select_yesno` 只有 yes 时自动结算（`forced_unique`）；卡名不能省略。省略不绕过逐行动结算完整性。
- **单卡糖（2027-01-01）**：凡卡片数组处，单张卡可省列表：`select_card 灰流丽` / `select_card 76072561` 等价于 `select_card [灰流丽]` / `[76072561]`；`names=卡名`、条件里的卡名数组（如 `you_hand_names_any 灰流丽`）同理。多卡或候选优先级仍必须写 `[...]`；带 `=`/空格/括号/`#` 的卡名仍需双引号。解析层展开为单元素数组，canonical 与序列化一律规范列表。
- **`select_unselect_card`**：不新增 op，由现有 `select_card [目标卡...] count=N` 合并回答——运行时按目标卡自动逐个 toggle（先取消多余已选、再选缺项），满足 min/max 后 `finish`；`count=0` 表示空选择（cancel 或 finish）；候选不足/条件不满足报 `step_no_legal_mapping`。`prompt_mismatch` 会先列规范步骤 op 再注明它回答的引擎 prompt（如 `select_card` 同时回答 `select_card`/`select_unselect_card`），不再把内部 prompt 别名当成可写的下一步。
- **编译期宏 `spsummon`（2027-01-01）**：`spsummon <被特召卡> { place … chain <同一张卡> { effect { … } } }` 只写在产生特召的 `effect {}` 内，由 `flow_macro.py` 在 compile/dryrun/install 前按真实快照展开为现有原语；空块/`pass`=不发动登场诱发、`chain`=发动（意图优先于机械默认 yes）。只有静态预览（`needs_engine=true`）不可提交/安装（`spsummon_unverified`）；旧式平铺写法会被 legacy gate 硬拒（`spsummon_legacy_flat_rejected`）。
- **choice 可省（flow-required 终稿）**：省略 `choice` 时从 flow 的可执行入口推导当前回答（普通首步 / phase 锚定内首步 / 动态 entry 展平后首条可执行步骤）；写了 `choice` 就必须与推导入口一致，否则 `choice_flow_mismatch` / `flow_entry_unmapped`（带行号）打回。非 flow 应急单步路径 `choice` 仍必填。
- **行号错误**：语法/校验/引擎错误均带 1-based `line`/`column`/`snippet`/`reason`/`code`/`path`。例如 chain 块内写了不支持语句报 `chain_unsupported_stmt`（提示步骤须包进 `effect { ... }`），只有真正缺 `}` 才报 `text_unbalanced`；不自动补 `}`。结算提示步骤或 `return unknown` 不在结算作用域内报 `text_scope_violation`；任何位置写 `auto {}` 报 `text_auto_removed`；多卡裸写报 `text_bad_positional`（提示 `[..]`），坏条件名数组报 `text_bad_condition`。错误码速查见 [docs/flow-text-3.0.md](docs/flow-text-3.0.md)。
- **canonical 仍是 `ygo-flow/1` JSON**：文本只是书写/展示层；引擎消费编译产物，旧 JSON 输入仍可读取。字段语义与错误码见 [docs/flow-text-3.0.md](docs/flow-text-3.0.md)。

### 2. 默认决策链：flow 显式 > 集成方默认候选（可选） > 机械默认

flow 内的机械默认点（`select_place`、己方 `select_chain` 窗口、强制单 offer 自动）按以下优先级回答：

1. **flow 显式步骤 / `response` / `phase_policy`**（显式写错不静默回退，仍带行号报错/replan）；
2. **集成方默认候选（可选）**：调用方可向 `compile_flow_text` / `core_dryrun.check_flow` / dryrun 传 `default_candidates`（prompt 相关、可执行、confidence / matched_pattern / suggested_choice 合法）；把候选 choice 代入当前剩余 flow，从当前真实快照跑**同一个 OCGCORE dryrun**，第一个使整条 flow 通过（完成/交棒对手、无错误、无未结算行动）的候选接管（`source=exp_default`）。候选来源（例如配置、规则或上层策略脚本）由集成方提供，**不在本仓库**；
3. **机械默认**（`source=flow_auto`，`flow_default_source=mechanic`）：`select_card` count=min / `select_option` 0 / `select_position` face_up_attack / `select_place` 首个合法 / `select_yesno` 默认 yes；没有活跃 flow 覆盖的 `select_effect_yn` 才机械 yes（活跃 flow 未声明的可选诱发由计划主动答 no，`plan_effect_no`）；己方 `select_chain` 非 forced 则 pass、有 forced 取首个 forced。

**编译器就是仲裁者，且推演与运行期同源**：compile/dryrun 与运行期共用同一候选源接口和同一 dryrun override 契约（TS `options.default_overrides` / `track_defaults` / `default_events`）；compile 一次抓快照、按 default 事件顺序解析、已解析 override 作前缀复用；预算参数（`flow_exp_default_*`）是宿主设置的一部分。公开包在没有候选源时也能正常使用机械默认。

### 3. 真实 OCGCore 推演：`compile` = 证明

L2 sidecar 接收真实对局中局快照（完整 WASM 线性内存；srvpro2 的带 token 只读快照通道），在新的 OCGCore 实例中恢复后逐步执行 flow。**有真实快照时，`compile` 不是静态建议，而是证明门槛**：

- 结果带 `simulation.level`（`core` = 真实引擎 / `degraded` = 引擎不可用 / `static` = 未跑）、`card_effects`、`card_effects_verified`、`engine_ok`、快照来源；`static`/`degraded` 一律视为“卡效未验证”，不得当作通过。
- **逐行动最小结算**：每个 `activate` 必须推进到效果结算完成；每个 `summon`/`spsummon` 必须推进到召唤成功时点的全部触发效果 + 对方响应链 + 连锁清空。行动停在结算提示且未引入未知 → `resolution_incomplete`（带行动 1-based 行号与中文原因）；引入未知后才允许 `return unknown` 截断（`pending_resolution`/`continuation_required`）。
- **乐观未知**：dryrun 默认开启 `optimistic_unknown`（未知三态条件按 true、`announce` 卡按对方卡组包含注入），但 `assumptions[]` 只放真正被后续 flow 依赖的乐观假设；确定性/信息性内容进 `notes[]`。运行期仍用安全三态，真实结算为准。
- **同源**：compile/dryrun 纳入了运行期有效的 session/flow 级 `response_plan` / `phase_plan`、obs 的 `chain_owners` 守卫等；flow 的默认点由同一默认决策链回答（不再有 deck auto 注入——flow 只由 Agent 显式提交或经验脚本 `flow_install` 安装）。
- **flow-only decisions**：凡进 LLM 的决策都用 flow 表达（含对方回合 `opponent_response`）；显式 `chain`/`chain_pass` 在运行期与 dryrun 的所有我方 `select_chain` 窗口生效（含对方回合）；pass 下沉到确定性层。

### 4. 卡牌行为契约与提取器工具（工具公开；数据 BYO）

`tools/card_contract_extractor/build_card_contracts.py` 是本仓库的独立工具：读取**使用者自备**的 YGOPro 数据目录（`cards.cdb` + `script/c<id>.lua`），静态抽取每张卡的 `ygo-card-contract/1` 行为契约（有哪些时点、cost 要不要写/要选什么、effect 里会问哪些 select、候选过滤、连锁速度等）。仅用标准库；不执行 Lua、不联网、不需要决斗引擎。**契约是辅助，不是权威**：真实 OCGCORE（`ygo-flow-dryrun`）仍是事实层。

- **BYO-scripts**：本仓库只含工具代码，不含任何 Lua 脚本、`cards.cdb`、卡文、卡图、禁限表或生成的契约数据；契约在你本地生成，生成结果（`contracts/<id>.json`、`index.json`）含派生卡文/卡名/脚本片段，请只留本地、不要再分发。默认输出目录 `./card_contracts/` 已 gitignore。
- **用法**：`python tools/card_contract_extractor/build_card_contracts.py --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts`（`12345678` 为占位卡号）；另支持 `--deck NAME --decks-dir DIR`（`.ydk` 的 `#main`/`#extra`）、`--all`、`--calibration FILE`、`--no-index`；没有 `--ygopro-dir` 时读环境变量 `YGOPRO_DIR`。
- **输出**：`contracts/<id>.json`（schema `ygo-card-contract/1`：`card`/`source`/`extractor`/`extraction`/`chain`/`timings`/`cost`/`prompts`/`branches`/`spsummon`/`effect_numbers`/`summary`/`calibration`）与 `index.json`（`ygo-card-contract-index/1`，增量合并）。`extraction.status` 为 `complete` / `partial` / `unknown`：`complete` 只表示静态解析没有缺口，不代表已验证；解析不了不猜。完整字段与限制见 [docs/card-contract-extractor.md](docs/card-contract-extractor.md)。
- **`effect_numbers`（`ygo-card-effect-numbers/1`）**：提取器从 Lua `SetDescription(aux.Stringid(id,K))` 的偏移静态生成卡文序号→引擎 desc 映射（`numbers` / `conflicts` / `unmapped`），不猜顺序；`effect=N` 的编译/运行期解析依赖它。缺失/冲突/未映射会给出带行号的错误，不会回退到首个 offer。
- **只读加载器（BYO 数据目录）**：`ygo_flow/card_contracts.py` 只读 `index.json` + `contracts/<id>.json`，默认目录 `<cwd>/card_contracts`（gitignore 覆盖），用 `YGO_CARD_CONTRACTS_DIR` 或 `set_data_dir(path)` 指向你的生成目录。加载器是纯 stdlib；渲染/提示注入/归因由集成方自行实现。没有数据时 `import ygo_flow` 与静态编译仍然成功，`effect=N` 会报 `effect_number_contract_missing`（带行号）。
- **校准不在本仓库**：真实引擎对照需要捕获对局快照并驱动 [ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun) sidecar，本仓库不提供校准脚本、场景或数据；工具只支持用 `--calibration FILE` 合并使用者自己的校准 JSON。
- **`select_unselect_card`**：引擎对 `aux.SelectSameCount` / `SelectSubGroup` 发出的 `select_unselect_card` 提示，ygo-flow 3.0 用现有 **`select_card` 步骤**回答（运行时按目标卡逐张 toggle→finish）；提取器把它们标为 `flow_supported: true` 并附说明。该字段只是提取器版本的静态提示，以你使用的 ygo-flow 版本与真实引擎为准。
- **参考控制器集成（不在本仓库）**：按需 `card_info` 查询、在写 flow 的提示里附卡组核心卡摘要、编译/运行期失败时追加契约归因（只读、不改判定）；这些是集成宿主（例如 YgoPlayer 的上层业务）的可选能力，本仓库不包含。详见 [docs/card-contracts.md](docs/card-contracts.md)。

### 5. flow 自进化愿景（RFC，未实现）

2027-01-01 的 RFC 把“中断”视为 flow 长出新分支的契机：把对手实际打出的连锁写回原计划的对应位置（`opp`），把资源变化写成分支（`if`），把进化稿在 P6 复盘时沉淀进 flow 库，下次显式选用。**这只是愿景 / 待观察验证，不是实现承诺、不是语法规范，也不是部署计划**；当前落地节奏是“先观察，不急着实现”。该愿景尚未形成本仓库发布的公开规范；本仓库只提供 DSL、编译器、推演接口与可选扩展点，复盘/评审与策略演进由集成宿主自行实现。

### 6. 完整示例：Live☆Twin（3.0 文本，全部卡名）

```flow
# 示例：通召小红（直播☆双子 姬丝基勒）→ 小红①从卡组特召小蓝（直播☆双子 璃拉）
# 对手连锁 灰流丽；我方从手牌连锁 直播☆双子 璃拉·甜蜜 无效它。
# 连锁逆序：甜蜜无效灰流丽 → 小红①通过 → 小蓝从卡组特召成功（小蓝①本示例不发动）。
summon "直播☆双子 姬丝基勒"
chain "直播☆双子 姬丝基勒" {               # CL1 小红①：从手卡·卡组把 1 只「璃拉」怪兽特殊召唤
  opp chain 灰流丽 {                       # CL2 对手灰流丽（期望的对手动作）
    chain "直播☆双子 璃拉·甜蜜"             # CL3 我方手牌连锁：无效对手这个效果
  }
  effect {
    spsummon "直播☆双子 璃拉" {      # 小红①效果特召小蓝（目标/落位/登场诱发由宏处理）
      place zone=monster column=5
      # 空块 = 不发动小蓝①；要发动就写 chain "直播☆双子 璃拉" { effect { ... } }
    }
  }
}
end
```

**读法**：`chain` 块就是发动我方效果（CL1），`opp chain` 是预期对手动作（CL2），对手块内不加 `opp` 的 `chain` 是我方响应（CL3）；`effect { ... }` 是显式结算步骤（内层先结算；没有显式步骤时可以省略，由引擎/默认链处理）；`spsummon` 把“效果特召 + 被特召怪登场诱发”当成一个规则语义单元，编译器自动适配目标选择/落位/yn 窗口。注释中的效果是教学性转述，不是官方卡文。

**卡名来源**：示例卡名来自 OCG 完整卡库（`cards.cdb`）；本仓库不附带卡数据。示例只用于教学（无对局快照时宏只有静态预览，不声称卡效已验证）。同一示例见 [examples/text/live-twin-chain.flow](examples/text/live-twin-chain.flow)。

## 本仓库代码现状（2027-01-02 同步）

当前 `ygo_flow/` 已同步上游开发工作区（YgoPlayer，上层业务仓）2027-01-02 的 DSL/编译器实现；基础设施仓自包含，开发源与公开仓按映射同步，本仓库随 main 高频更新。

| 路径 | 内容 |
| --- | --- |
| `ygo_flow/flow.py` | canonical `ygo-flow/1` 校验器、三态解释器（`peek`/`advance`/`try_execute`）、`execute_step`/`mechanic_auto`、`derive_entry_choice`、`assert`、`place`/`chain`/`phase`、`select_unselect_card` 的 `select_card` 一次性映射。 |
| `ygo_flow/flow_text.py` | `ygo-flow-text/3.0` 裸正文解析/序列化/行号映射/头注释 meta/`spsummon` 解析/动态 entry 拒绝（手写 `resume` 关闭）。 |
| `ygo_flow/flow_compile.py`、`flow_macro.py`、`flow_locate.py` | 编译流水线（文本→canonical、动态 entry 骨架校验、子 flow `expand_calls`、旧平铺 gate、宏 resolver、引擎校验合并）、`spsummon` 编译期宏（静态预览/引擎引导展开）与 1-based 源码定位。 |
| `ygo_flow/flow_subflow.py`、`flow_control.py` | 子 flow `def`/`call` 引用展开（同文件 def + 宿主 `subflow_resolver` 的 local/lib 解析、环/深度/体量限制、provenance）与 `try`/`any` 探针编排（宿主注入 `probe_fn`；短路/全探/预算/降级/回退；纯 stdlib）。 |
| `ygo_flow/flow_effect.py`、`card_contracts.py` | `effect=N` 卡文序号↔引擎 desc 解析/传输装饰（`effect_desc`/`effect_trigger`/`effect_descs`/`effect_unresolved`）与只读契约加载器（BYO 数据目录，`load_contract`/`find_refs`/`effect_numbers`）。 |
| `ygo_flow/flow_check.py` | `analyze_flow`：保守的静态语义“编译器”，报告阶段/区域/资源/结算完整性错误与警告。 |
| `ygo_flow/flow_work.py`、`flow_library.py`、`flow_review.py` | flow 沙箱工作文件（含 `.macro` 缓存/动态 entry 加载）、持久库（含 meta 缓存）与复盘辅助。 |
| `ygo_flow/core_dryrun.py` | 可选的 `ygo-flow-dryrun` sidecar HTTP 客户端（标准库 urllib；不可用时降级到静态检查）。 |
| `ygo_flow/policy.py`、`playbook.py` | flow 条件求值/响应计划辅助（`_ctx`/`_cond`/`offer_name`）与通用配置加载。 |
| `skills/ygo-flow-dsl/`、`skills/ygo-asset-curation/` | 现行 3.0 文本 DSL 书写主册 + 七册 references（含 `subflows-and-control.md`，语法权威）；资产整理方法论（复盘/评审集成方专用，主册 + 4 分册：功能唯一/决策分明/先验证再持久化/补 meta）。`skills/ygo-flow-authoring.md` 保留方法论/历史，顶部有指针，末尾有 2027-01-01 与 2027-01-02 增补节。 |
| `examples/` | `examples/flows/01–06` 为 3.0 文本教学示例（含 `spsummon` 宏、`opp chain` 作用域、`phase`、`end`、子 flow `def`/`call` + `try`）；`examples/text/live-twin-chain.flow` 为 README §6 同款 3.0 文本示例；`examples/decks/*.ydk` 仅为提取器 `--deck` 演示卡号表。卡数据自备。 |
| `tools/card_contract_extractor/` | 卡牌契约静态提取器（BYO-scripts：自备 `cards.cdb`/Lua 本地生成）与说明；本仓库不含卡牌数据或生成契约。 |
| `tests/` | 合成卡库与合成契约的纯单测（不需要真实 `cards.cdb`；当前 **149 tests OK**，含子 flow/控制流/select=assert/`effect=N`/动态 entry 骨架/if-else verdict/导入冒烟，以及提取器的合成 Lua/cdb fixture 测试）。真实快照/引擎测试在 dryrun 仓库或使用者本地。 |
| `docs/` | 设计文档、提取器文档、3.0 规范摘要、历史 JSON 参考与性能数据（均不含真实卡数据）。 |

### 快速开始

需要 Python 3.9+，无第三方依赖：

```bash
python -m unittest discover -s tests -v
```

```python
from ygo_flow import flow, flow_check, flow_compile, flow_text

text = open("examples/flows/01-normal-summon-search.flow", encoding="utf-8").read()
doc = flow_text.parse_flow_text(text)        # 3.0 文本 → canonical；卡名可留待 card_db 解析
res = flow_compile.compile_flow_text(text, deck="ExampleDeck")  # 静态编译；无卡数据也能跑
# res["ok"] is True；有真实快照时 compile 才走 ygo-flow-dryrun 证明卡效

# 卡数据由使用者提供（本仓库不附带 cards.cdb）：
db = flow.CardDB("/path/to/your/cards.cdb")
doc = flow_text.parse_flow_text(text, card_db=db)   # 连同 @cards/meta 的卡名/卡号一起校验
result = flow_check.analyze_flow(doc, observation, card_db=db)
# result == {"ok": bool, "errors": [...], "warnings": [...]}
```

`observation` 是 JSON 对象：玩家 LP / 手牌 / 怪兽区 / 魔陷区 / 墓地，对手计数与连锁等，形状见 `tests/fixture_db.py::make_obs`。`examples/flows/` 的六份 3.0 文本教学示例与读法见 [examples/README.md](examples/README.md)；`python scripts/validate_examples.py` 可验证全部示例（`03-*` 自动用 `opponent_response=True`），示例卡名来自 OCG 卡名，请自行适配你的 `cards.cdb`。**本仓库不提供任何卡数据、脚本或禁限表。**

卡牌契约提取器（自备 YGOPro 数据目录；生成物只留本地）：

```bash
python tools/card_contract_extractor/build_card_contracts.py \
  --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts
python -m unittest tests.test_card_contract_extractor -v
```

### 静态检查能证明什么、不能证明什么

`flow.validate_flow` 检查 schema、卡组名、卡号、步骤嵌套（深度 8）、原始步骤总数（120）与循环上限（20）；有卡库时还检查引用的卡在卡组内、卡类型符合操作（如 `summon` 需要可通常召唤的怪兽，而非融合/连接）。未知字段与拼写错误是错误。

`flow_check.analyze_flow` 从当前 observation 出发走声明的结构：主怪兽区/魔陷区容量、解放需求、阶段/prompt 顺序、“`end` 之后还有步骤”等资源推理。错误带 **1-based 先序原语步骤号**与 JSON 路径（如 `step: 4`、`path: "steps[3]"`）。警告永远不会拒绝 flow。

它故意保守，**不读卡效文本**：`activate` 之后的资源算术成为假设（警告 `effect_not_modeled`）；任何依赖抽卡、检索、对手响应或未建模文本的东西都是警告而非错误。目标合法性、当前 cost/限制、卡效结算与手牌可用性只由真实引擎在运行时裁决；映射不上就中断。

### 历史运行时模型（2026-12-27；保留作背景）

`flow.new_state(doc)` 创建解释器栈；`flow.peek(state, obs)` 解析 `if` / `while` / `repeat` 并返回下一个原语；真实决策点调用 `flow.try_execute(state, prompt, params, offers, obs)`，返回 `{"kind": "done"}`、`{"kind": "step", "choice": [...]}`、`{"kind": "auto", ...}` 或 `{"kind": "interrupt", "reason": ...}`。**这份旧代码**中 `optional` 步骤无合法映射会被跳过，没有 `select_chain` / `opp` / `phase` / `resume` / `assert` 原语；2027-01-01 设计已删除 `optional` 跳过通道、支持显式 `chain`/`chain_pass`，并拒绝没有已承诺动作的单步/纯提示 flow。控制器不在本仓库。

## 为什么做这个 DSL：实测瓶颈

LLM 并不把大部分时间花在“下一步做什么”的战略上，而是花在计划本可回答的封闭问题上。在上层业务集成的一版参考控制器 2026-12-27 高推理样本（coach-loop round-04，四个进行中的 session 的前 85 次 LLM 决策）里：**81/85 次 LLM 调用（95.3%）和 97.4% 的 LLM 墙钟时间（1,841.0 s 中 1,792.5 s）** 花在 `select_chain`、`select_card`、`select_option`、`select_effect_yn`、`select_position` 五类封闭 prompt 上；真正开放的 `select_idle`（“下一步做什么”）只有 4 次（4.7% 的调用、2.6% 的耗时）。

| prompt | 问什么 | LLM 调用 | 占比 | LLM 耗时 | 占比 |
| --- | --- | ---: | ---: | ---: | ---: |
| `select_chain` | 加哪条连锁（或 pass）？ | 55 | 64.7% | 1,273.3 s | 69.2% |
| `select_card` | 选哪张/哪些卡？ | 19 | 22.4% | 294.7 s | 16.0% |
| `select_option` | 选第几个选项？ | 2 | 2.4% | 104.3 s | 5.7% |
| `select_effect_yn` | 是否发动？ | 3 | 3.5% | 90.7 s | 4.9% |
| `select_position` | 选什么表示形式？ | 2 | 2.4% | 29.5 s | 1.6% |
| **机械小计** | 以上合计 | **81** | **95.3%** | **1,792.5 s** | **97.4%** |
| `select_idle` | 下一步做什么？（开放） | 4 | 4.7% | 48.5 s | 2.6% |
| **合计** | | **85** | 100% | **1,841.0 s** | 100% |

若这 81 次机械决策全部由经过校验的 flow 回答（零编译/匹配延迟、零回退），同一样本将从 85 次 / 1,841.0 s 投影到 4 次 / 48.5 s（−95.3% / −97.4%，约 38×）。**这是从实测拆分推出的算术上界，不是实测结果。**

**初步前后对比**：在上述参考控制器加入 `select_chain` 的 flow 回答后（0.7.9-coach-rc → 0.7.10-rc，同计划、四路并行、前 90 个决策事件）：LLM 调用 62 → 45（−27.4%），LLM 耗时 1,304.0 → 557.6 s（−57.2%），completion tokens 146,314 → 65,297（−55.4%）。这只是一波进行中的 session、没有完赛、没有胜率结论；其中只有 2 次 `select_chain` 由 flow 直接回答，大部分降幅来自 `auto` 覆盖的动作链 prompt。方法、局限与完整数据见 [docs/performance.md](docs/performance.md) 与 [docs/performance-data.json](docs/performance-data.json)。

## 诚实状态

这是基础设施 + 一个**负结果**，不是强力的游戏王玩家。抽取时的真机评估中，运行这套 DSL 的上层集成 agent（YgoPlayer）**0 胜 4 负**（每局 LP 0:8000）；之后的教练循环轮次（同时改了控制器与知识，不在本仓库）5 胜 31 负、0 胜 28 负。我们不对棋力作任何宣称。

我们认为可复用的是流程本身：验证器在环——便宜的静态检查拦截 LLM 写的计划，计划以数据而不是逐决策序列表达，每种失败都降级为警告/交回 LLM，而不是卡死对局。那次评估里 flow 启动 12 次、完成 9 次、中断 3 次；5/5 次续写机会被采用；一次被拒的 replan 在校验反馈后修正成功。

本仓库当前包含已同步的 **L1 DSL 层**（3.0 文本解析、canonical 校验/执行、静态检查、编译器/行号、flow 沙箱/库/复盘辅助、条件/响应计划辅助、skills、合成卡库单测）与卡牌契约静态提取器工具 `tools/card_contract_extractor/`（BYO-scripts，只含工具代码、不含数据或校准）。它不包含决斗引擎、LLM 客户端/控制器或快照 dryrun sidecar，也不含卡牌契约数据；真实引擎推演在独立仓库 `ygo-flow-dryrun`（AGPL-3.0-or-later）。

## 已知限制

- 项目处于高频开发期：main 直推、无版本化发布、无 tag；没有稳定性保证，API / DSL 可能随时变化。
- 性能证据来自上层业务集成的参考控制器（YgoPlayer）及其事件日志，不能仅凭本仓库复现；早期测量来自旧版 JSON 骨架（69b614e），不代表当前 3.0 DSL 的性能。
- 前后对比是初步的：一波进行中的四个 session、前 90 个决策事件，没有完赛与胜率；95.3%/97.4% 是 85 次 LLM 决策的样本，不是整轮或受控估计；也没有把测量到的变化与棋力变化挂钩。
- 本仓库测试是纯 DSL/检查器/合成卡库与合成契约单测；控制器级集成测试留在集成的上层业务中，真实快照/引擎测试在 dryrun 仓库或使用者本地。
- 卡牌契约提取器只做 Lua 静态轻解析（不执行 Lua、不做真实结算）；复杂动态 filter/分支可能标 `dynamic`/`unknown`，`complete` 不等于已验证；契约只是辅助，真实引擎为准。真实卡库的端到端验证不在本仓库，仓库不含任何卡牌数据或生成契约。
- prompt skills 是中文且未翻译；它们是 prompt 资产，不是库代码。
- 示例 flow 与卡组是具体策略资产；是否适合你的用途请自行判断/替换。
- 运行时从不执行任意代码，但也不能证明效果一定会结算；真实引擎 offer 才是事实。
- 本仓库不做卡效模拟/对手模型；真实引擎推演由 ygo-flow-dryrun 提供。

## 公开范围与宿主边界（依赖单向性，而非保密）

公开边界判据是**依赖单向、公开仓自包含**：本基础设施不依赖任何上层业务/实例数据，上层业务可以依赖 ygo-flow。

- **本仓库公开的基础设施**：DSL 文本/校验/编译器/执行器、推演客户端与 `ygo-flow-dryrun` 的字段级协议、flow 沙箱/库/复盘辅助、卡牌契约**只读加载器**与静态提取器工具代码、技能与公开文档/合成 fixture 测试。
- **由集成宿主自建（不随本仓库）**：控制器、authoring loop、默认决策候选源（`default_candidates`）、策略/经验脚本运行与复盘、决策上下文/决策追踪、卡牌契约的渲染/提示注入/归因、契约校准脚本/数据/场景、快照抓取与运行期默认编排、训练与实例数据。它们不是 ygo-flow 的依赖；公开包在没有任何宿主组件时也能导入、编译和运行静态检查。
- **BYO / 上游许可数据**：真实 `cards.cdb`、Lua 脚本、生成的契约 JSON、卡文与禁限表不进本仓库；提取器工具可以公开，数据由使用者本地生成并自行遵守上游许可（不要再次分发）。
- **待持续同步**：公开单测、示例、文档与代码细节对齐；仓库处于高频开发期，以 main 最新代码为准。

> 许可提醒：卡牌契约提取器读取的 OCGCore Lua 脚本、`cards.cdb` 及派生的契约数据（卡文、效果文本、卡名/卡号/脚本片段）归上游与权利人所有（脚本常见 GPL-2.0 等，以数据源为准；卡名/卡文/卡图受 Konami 版权与商标约束）；本仓库只含 MIT 的工具代码，不包含这些数据，也不提供校准脚本/数据。请使用自备 `cards.cdb`/Lua 在本地生成，**生成的契约数据只留本地使用，不要再分发**。

## 许可与归属

MIT —— 见 [LICENSE](LICENSE)。Python、Markdown 等适合注释的格式带 `SPDX-License-Identifier: MIT` 头；JSON 与 YDK 数据文件由根 LICENSE 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 的出处说明覆盖。本仓库不捆绑第三方代码（示例中出现的 WindBot/koishipro-core/ProjectIgnis 仅为参考/互操作对象，不随包分发）。

完整设计规范见 [docs/flow-text-3.0.md](docs/flow-text-3.0.md) 与 [docs/design-20270101.md](docs/design-20270101.md)；当前代码的字段级契约见 [docs/dsl.md](docs/dsl.md)。
