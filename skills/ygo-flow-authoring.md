<!-- SPDX-License-Identifier: MIT -->
# 技能：ygo-flow-authoring（对局中写 ygo-flow/1 计划）

> **语法权威指针**：flow 3.0 文本 DSL 的现行语法、字段、错误码与可编译样例以 `ygo-flow-dsl`（`skills/ygo-flow-dsl/SKILL.md` + `references/`）为唯一权威；本册是 2026-12-27 的方法论/历史快照，语法与用卡约定不再更新，冲突处以 `ygo-flow-dsl` 为准。

你可以在对局中**实时编写**、**在旧计划走完/被中断后续写**一份 ygo-flow/1 计划。flow 是纯 JSON 数据，由控制器做写时校验并由解释器逐步映射到当前合法 offers；它只回答 `select_idle / select_battle / select_card / select_effect_yn / select_option / select_position`，**select_chain 永远不写入 flow**（连锁响应由响应策略/你本次的 choice 处理）。

## 0. 何时写、怎么交

- 触发提示：user message 出现【流程计划中断】（flow 某一步无法映射/前置条件不成立/连锁窗口未覆盖）或【流程续写机会】（上一段 flow 刚走完，仍在你的回合）时，正文会随提示自动给出。
- 在**同一个 JSON 回答**里：`{"choice": [...当前这一步的合法 offer id...], "flow": {...完整新文档...}, "expectation": "一句话预期", "load_skill": "ygo-flow-authoring"}`。`choice` 必须给且合法（当前这个决策仍要回答）；`flow`、`expectation`、`load_skill` 可选。
- `flow` 必须是**完整文档**（不能只给 steps 片段）：含 `schema`、`id`、`deck`（必须等于当前 deck）与 `steps`。新 flow 会**替换**旧 flow。
- 不给 `flow`：旧 flow 保留（重规划失败/放弃前仍会继续尝试）；续写机会只问一次，不给就继续单步决策。
- `expectation` 只写入日志/统计用于评估，不强制执行；不要把它当指令字段。
- 写前后可自己用 `load_skill` 请求另一份正文（下一轮调用生效）；完整正文不会常驻你的稳定前缀。
- 失败回退：`flow` 先过结构校验（`flow.validate_flow`）再过静态语义编译器（`flow_check`）。失败时控制器会把错误清单（步骤号+原因）回给你重试（最多 1 次）；仍失败则**放弃该 flow**，本次 `choice` 若合法仍按普通单步 LLM 决策处理，否则交回 WindBot 脚本；后续决策走单步 LLM。不会死循环。
- 预写的默认主线（deck_default）仍会在每个自己 Main1 的第一个 select_idle 自动启动，不会因为你会写 flow 而取消；你的新 flow（source=llm_replan / llm_continue）会覆盖它。

## 1. 文档 schema（ygo-flow/1）

```json
{
  "schema": "ygo-flow/1",
  "id": "my-turn-plan-1",           // ^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$
  "deck": "Artmage2026",             // 必须等于当前 deck（不匹配直接校验失败）
  "description": "可选的一句话",
  "when": {"turn_player": "you", "phase_in": ["Main1"]},   // 可选；开始时点条件
  "require": {"you_lp_gte": 500},                           // 可选；每步执行前都复核
  "auto": {"select_card": {"count": "min", "names": ["…"]},
           "select_option": {"index": 0},
           "select_effect_yn": {"yes": true},
           "select_position": {"position": "face_up_attack"}},
  "steps": [ {"op": "summon", "card_id": 34541940, "optional": true} ]
}
```

- 必填：`schema`=`ygo-flow/1`、`id`、`deck`、`steps`；`steps` 里至少有一个原语步骤。
- 上限：原语总步数 ≤120、嵌套深度 ≤8、`repeat.times` 与 `while.max_iters` ∈ 1..20。
- 未知字段会被**拒绝**（严格白名单）：原语允许的公共字段是 `op / optional / when / note`，可带卡选择器的 op（summon、spsummon、set_monster、set_spell、reposition、attack、activate）才允许 `card / card_id / name_contains / text_contains`。不同 op 的专属字段见下表。

### 条件（when / require / if.when / while.when）

对象中**所有键同时为真**才算真；可用键与类型：
`turn_player`（"you"/"opponent"）、`phase_in`（非空字符串数组）、`you_field_empty`/`opponent_field_empty`/`chain_empty`（bool）、`you_lp_gte`/`you_lp_lte`/`opponent_lp_gte`/`opponent_lp_lte`、`you_hand_count_gte`/`you_hand_count_lte`、`opponent_monster_count_gte`/`opponent_monster_count_lte`（int）。观测缺字段 → unknown → 不命中（安全侧）。
`step.when`：该步前置条件；条件不成立且该步有 `optional: true` 就跳过，否则中断（step_precondition_false）。

## 2. 原语（op）——完整语义与字段

| op | 只回答哪个 prompt | 语义 / 匹配 | 可用字段 |
| --- | --- | --- | --- |
| `summon` | select_idle | 通常召唤（offer kind=`summon`） | card / card_id / name_contains / text_contains |
| `spsummon` | select_idle | 特殊召唤 offer（kind=`spsummon`） | 同上 |
| `activate` | select_idle 或 select_battle | 发动效果（kind=`activate`）；可再按 label 过滤 | card/card_id/name_contains/text_contains/**desc_contains** |
| `set_monster` | select_idle | 盖放怪兽（kind=`mset`） | card / card_id / … |
| `set_spell` | select_idle | 盖放魔陷（kind=`sset`） | card / card_id / … |
| `reposition` | select_idle | 变更表示形式（kind=`repos`） | card / card_id / … |
| `battle` | select_idle | 进战斗阶段（kind=`battle`） | 无 |
| `attack` | select_battle | 攻击（kind=`attack`） | card/card_id，`prefer`: max_atk(默认)/min_atk/first，`direct_only`: bool |
| `mp2` | select_battle | 进**主要阶段 2**（kind=`mp2` → ToMainPhaseTwo） | 无 |
| `end_battle` | select_battle | 结束战斗阶段并**直接进结束阶段**（kind=`end` → ToEndPhase；之后本回合不会再有你的 select_idle） | 无 |
| `end` | select_idle | 结束主要阶段→进结束阶段（kind=`end` → ToEndPhase） | 无 |
| `select_card` | select_card | 按 params.min/max 选卡 | `names`（优先按卡名取）、`count`（min/max/整数）、`hint_name` |
| `effect_yes` / `effect_no` | select_effect_yn | 选 yes / no | 无 |
| `option` | select_option | 选第 index 个 option（0-based） | `index`（必填） |
| `position` | select_position | 按 label 匹配表示形式文本 | `position`: face_up_attack/face_up_defense/face_down_attack/face_down_defense |

选择器：`card_id`（int）、`card`（**当前 deck 内 cdb 的准确卡名**，或 `"any"`）、`name_contains`（数组，子串）、`text_contains`（label 子串）。`card_id` 与 `card` 同时给时必须一致。

**每个原语都可加 `optional: true`**：当前 prompt 不匹配/无合法 offer 时跳过这一步继续后面（也不消耗中断次数）。**拿不准的步骤就加 optional**。必需步骤无合法映射 → 中断，控制器把 flow_context 交回给你重规划。

## 3. 控制流

```json
{"op":"if","when":{"you_lp_gte":4000},"then":[{"op":"battle"}],"else":[{"op":"summon","card":"any"}]}
{"op":"while","when":{"you_field_empty":false},"max_iters":3,"steps":[{"op":"attack","card":"any","optional":true}]}
{"op":"repeat","times":4,"steps":[{"op":"attack","card":"any","optional":true}]}
```

- `if`: 必须有 `then`（数组），`else` 可选；按当前观测判 `when`。
- `while`: 必须给 `when` 与非空 `steps`，`max_iters` 1..20；**每轮开头重新判 `when`**，不成立或达到上限就退出。
- `repeat`: `times` 1..20，无 when。
- 控制节点不消耗原语步数；步骤序号（编译器报错）按**原语**深度优先执行顺序从 1 开始，并同时给出 JSON `path`（如 `steps[4]`、`steps[2].then[0]`）。

## 4. auto：自动子决策

`auto` 用来零 LLM 回答与下一步无关的选择框（不消耗 steps，但只在该 prompt 出现、且 `peek` 到的下一步不是该 prompt 时使用）：

```json
"auto": {
  "select_card": {"count": "min", "names": ["优先卡名1", "优先卡名2"]},
  "select_option": {"index": 0},
  "select_effect_yn": {"yes": true},
  "select_position": {"position": "face_up_attack"}
}
```

`select_card.count` 可为 `"min"`/`"max"`/整数（会被夹到 params 的 min..max）；`names` 里的卡名优先，其余按 offers 顺序补足；`hint_name` 匹配 params.hint_name 才生效；min=0 且 cancelable 才可空选。`select_option.index` 必须是非负整数。

## 5. 写时校验 + 静态语义编译器（你被判错时的错误格式）

写入前依次检查：
1. **结构校验**（`flow.validate_flow`）：schema/id/deck、未知 op 或未知字段、步数/嵌套/循环上限；`card_id` 必须在 cards.cdb 且属于**当前 deck 的 .ydk**；`card` 名字必须在 cdb 且属于当前 deck，并与 card_id 一致；类型合法（summon 必须通常可召唤的怪兽，spsummon/set_monster/attack 必须怪兽，set_spell 必须魔陷，activate 必须有魔陷怪类型）；`attack.prefer` 合法；`option.index` 非负；`position.position` 合法。
2. **语义编译器**（`flow_check`，从当前 observation 出发做结构/资源推演）：它只看**结构性/资源性**规则（阶段与 prompt 的对应、区容量、通常召唤权、战祭品、S/T 容量、卡是否可及等），**不模拟任何卡效果文本**。

返回（给 LLM 重试时与你看到的一样）：
```json
{"ok": false,
 "errors": [{"step": 4, "path": "steps[3]", "code": "monster_zone_full",
              "message": "主怪兽区已满 5/5：summon 没有空位"}],
 "warnings": [{"step": 2, "path": "steps[1]", "code": "dependency_not_in_hand",
                 "message": "…依赖抽卡/检索/效果，未拒绝"}]}
```
- **errors = 确定错误**：`ok=false`，flow 被拒绝；`step` 是 1-based 原语序号，`path` 是 JSON 位置（两者都给）。修正时**改具体那一步**；不要把整套 flow 重写得很长。
- **warnings = 条件性风险**：不拒绝，只是提示（依赖抽卡/对方响应/未建模的卡效果）。可以在 `expectation` 里说你要怎么应对。
- 典型 error code：`phase_prompt_mismatch`（当前阶段不会出现该 prompt：要先进 battle / 先 end_battle 等）、`flow_after_end`（`end` 之后还有步骤）、`monster_zone_full`、`spell_zone_full`、`tribute_unpayable`（通常召唤高星怪祭品数不够）、`doc_when_unsatisfied` 等。
- 典型 warning：`dependency_not_in_hand`（这张卡不在当前手牌/场面；依赖抽卡/检索）、`condition_depends_on_future`（条件当前不成立/未知，依赖抽卡或对方动作）、`effect_not_modeled`（你的 flow 含 activate，编译器不模拟其效果；后面结构检查假设它不改变区/权/卡）、`normal_summon_right_uncertain`（同一 flow 里第二次通常召唤，只有追加通召效果才合法）、`when_not_satisfied_now`。
- 你被拒绝后：把**报错步骤**改正（或把该步 `optional:true`），再输出完整 flow；若觉得没把握，本次就只给合法 `choice` 走单步 LLM，不交 flow。

## 6. 怎么写好（写前自查）

- 只用**当前 observation 里能看到**（自己手牌/场上/墓地/除外）或当前 deck 确实在卡组里的卡名；不知道是否抽到就写 `optional:true` + 条件，或干脆不写。
- 确认阶段：Main1/Main2 才能 summon/spsummon/set_*/reposition/battle/end（select_idle）；要 attack/mp2/end_battle 必须**先写 `battle`**。进 Main2 用 `mp2`（Main2 不能再 `battle`）；`end_battle` 是 ToEndPhase（直接进结束阶段），`end` 也是 ToEndPhase——**`end_battle`/`end` 之后本回合不会再有你的 select_idle，后面不要再写任何步骤**（否则编译报 flow_after_end）。
- 自己的回合才写扩展计划（`when.turn_player:"you"`）；在对手回合的 chain 窗口只回 `choice`，计划可以等自己的决策点再续写。
- 进攻后要留 Main2 运营：`battle` → attack → **`mp2`** →（激活/盖放/召唤）→ `end`；要直接收回合：attack 完写 **`end_battle`**（之后不要再写步骤）。一次攻击都不打就结束战阶会白进战阶。`repeat` 里放 `optional` 的 `attack` 可自动适配剩余可攻击次数。
- 同一只怪兽通常一回合只能攻击 1 次；不要用 `repeat times` 硬写超过你能攻击的怪兽数量（编译器只警告，运行时无合法 offer 会中断）。
- 不确定的步骤一律 `optional:true`；需要某个效果取到某张牌时，前一步用 `activate`、不要假设它一定入手；写 `select_card` 时用 auto 的 `names` 优先级。
- flow 中**不能**写 select_chain / 手坑响应；那些由本次 choice 回答。

## 7. 完整样例（卡名只是示例，必须属于你的 deck）

### 7.1 通常展开→战阶→收尾
```json
{
  "schema": "ygo-flow/1", "id": "artmage-otk-1", "deck": "Artmage2026",
  "description": "Main1 展开、战阶攻击、mp2 后结束回合",
  "when": {"turn_player": "you", "phase_in": ["Main1"]},
  "auto": {"select_card": {"count": "min", "names": ["神艺学都 神艺学园"]},
           "select_option": {"index": 0}, "select_effect_yn": {"yes": true},
           "select_position": {"position": "face_up_attack"}},
  "steps": [
    {"op": "activate", "card_id": 74733322, "optional": true},
    {"op": "summon", "card": "any", "optional": true},
    {"op": "battle", "optional": true},
    {"op": "repeat", "times": 4, "steps": [{"op": "attack", "card": "any", "optional": true}]},
    {"op": "mp2", "optional": true},
    {"op": "end", "optional": false}
  ]
}
```
注意：`end_battle`（ToEndPhase）或 `end` 之后不能再有步骤；要留 Main2 就用 `mp2`。最后一步执行后 flow 标记 completed，之后的下一个你自己的决策点会收到一次【流程续写机会】。

### 7.2 if / while 条件写法
```json
{
  "schema": "ygo-flow/1", "id": "cond-plan-1", "deck": "Artmage2026",
  "when": {"turn_player": "you", "phase_in": ["Main1"]},
  "auto": {"select_option": {"index": 0}, "select_effect_yn": {"yes": true}},
  "steps": [
    {"op": "if", "when": {"you_lp_gte": 4000},
     "then": [{"op": "battle", "optional": true}],
     "else": [{"op": "summon", "card": "any", "optional": true}]},
    {"op": "while", "when": {"opponent_monster_count_gte": 1}, "max_iters": 2,
     "steps": [{"op": "attack", "card": "any", "optional": true}]},
    {"op": "mp2", "optional": true},
    {"op": "end"}
  ]
}
```

## 8. 规则推演要点（也可单独加载 ygo-rules-reasoning）

- **连锁**：后发先至，LIFO；连锁处理完才回主线。对手在你的每一步后都可能用速攻/陷阱/手坑响应。
- **咒文速度**：1 通常魔法/怪兽效果/永续魔法；2 速攻魔法/通常陷阱/怪兽诱发即时效果；3 反击陷阱。速度低的不能连锁速度高的；同速可连锁。
- **时点**："时"/"场合" 与可选诱发的差别 → 可能错过时点（错过发动时机就不能再发）。不要假设某效果一定能在被破坏/送墓后的时点发动。
- **手坑**：灰流丽（无效从卡组加入手牌/特召/送墓的效果）、增殖的G（抽牌型，对手特召成功时）、无限泡影/效果遮蒙者（无效场上表侧怪兽）、屋敷童（无效涉及墓地移动的卡）、幽鬼兔（场上魔法陷阱/效果怪兽发动时破坏）——对手手牌是隐藏信息，你的计划要做好被断的预期，所以稳健步骤加 optional、不要假设一定通过。
- **战阶**：进战阶后先攻宣言；攻击对象/直攻必须合法；攻击完仍可再攻击或转主要阶段 2；无法从主要阶段 2 再进战阶。
- **主要阶段**：通常召唤/盖怪每回合通常 1 次（有些卡效果追加）；通常召唤 5-6 星需解放 1 只，7+ 需 2 只；额外卡组怪兽要按素材要求特殊召唤。

## 9. 失败回退行为（供你判断要不要写 flow）

- 结构或语义校验失败：控制器把你上一次输出 + 错误清单追加到同一次请求的后续消息里重试（最多 1 次），会带上步骤号/原因；仍失败则 `flow_revision_rejected` 事件、**放弃这个 flow**（flow_abandoned），本次改用合法 `choice` 作为单步 LLM 决策继续；若 choice 也不合法，则 `invalid_llm_choice` 交回 WindBot 脚本。
- 运行时无合法 offer / step when 不成立（非 optional）/ require 不成立：中断 → 这次调用会带【流程计划中断】+ 正文，换你重规划（无新 flow 则旧 flow 保留，超过 `YGO_FLOW_REPLAN_LIMIT`=6 次后 abandoned）。
- `select_chain` 策略未覆盖：如果 flow 剩余步骤都 optional，会先跳过收尾并标记 completed；仍为必需步骤时记为 chain_uncovered 中断并唤起你（计入 replan）。
- flow completed 后下一步会给你一次【流程续写机会】（每个自己回合最多 `YGO_FLOW_CONTINUE_LIMIT`=4 次）；不给 flow 就只是普通单步 LLM。
- 预写默认主线仍会按原样在每回合自己 Main1 首个 select_idle 启动（source=deck_default）；它不经过 LLM，也不花 LLM 钱。

## 10. 2027-01-01 增补：头注释 meta、chain 语义、spsummon 宏、动态 entry

> 本节记录 2026-12-27 快照之后新增的写作规则。与 §0–§9（旧快照）冲突的地方，以 `skills/ygo-flow-dsl/` 与 `docs/flow-text-3.0.md` 为准：例如 `select_chain` 现在可用 `chain`/`chain_pass` 写；卡组默认 flow 不再自动安装/注入；手写 `resume` 已关闭。

### 10.1 头注释 meta（soft）

- flow 文件第一条执行语句之前的连续注释块可写 `# @intent / @cards / @kind / @requires`（可选 `@axis` / `@when`，`@when` 是合法 JSON）。
- 写了就必须完整合法（`@kind` 只允许 `line` / `card_template` / `response`；`card_template` / `response` 的 `@cards` 非空）；不写 = untagged，仍可对局、compile、晋升，但不能按卡/轴精准命中。新入库/晋升的资产应补全。
- 解析后进入 canonical `doc.meta`（schema `ygo-flow-meta/1`），并参与 flow sha；文本与 JSON 的 `meta` 同源。

### 10.2 `chain` = 发动效果（引擎窗口由执行层适配）

- `chain <卡> { effect { ... } }` 表达“发动这张卡的效果”。引擎可能推 `select_chain`，也可能推 `select_effect_yn` / `select_yesno`（`params.card` 指向这张卡）：对同一张卡的 yn 窗口，`chain` 隐含 `yes`。（as of 2027-01-02：`auto {}` 已移除，下文提到的 `auto.select_effect_yn` 只是历史写法；见 §11。）
- `chain <卡> { }`（空块）只表示发动、不写显式结算步骤（`effect { }` 可省略，由引擎/默认链处理）；要表示不发动登场诱发，用 `chain_pass`，或在 `spsummon` 宏里写空块/`pass`/`effect_no`。不要为登场诱发写 `effect_yes` / `effect_no` 教学步骤（其它 y/n 窗口仍可用基础步骤）。
- 未写连锁的己方连锁窗口由执行层按“不连锁”处理；想明确不连锁可写 `chain_pass`。

### 10.3 `spsummon` 编译期宏（效果特召 + 登场诱发）

```flow
activate <特召源卡>
effect {
  spsummon <被特召卡> {
    place zone=monster column=5
    chain <被特召卡> { effect { ... } }   # 发动登场诱发；空块/pass = 不发动
  }
}
```

- 语义：把“效果特召 + 目标选择 + 落位 + 登场诱发”作为一个规则语义单元；编译器按当前真实快照展开成 `select_card` / `place` / `effect_yes` / `effect_no` / `chain` / `chain_pass`，运行期与 dryrun 永远看不到 `spsummon` 原语。
- 作用域：`spsummon` 只能写在产生特召的 `effect { }` 内（顶层、`phase`、`cost {}`、对方假设块内都不允许，`text_spsummon_scope_denied`）；宏块内只允许 `place` / `pass` / `effect_yes` / `effect_no` / `chain <被特召卡>`；`chain` 必须与宏同名；`place` 至多一条；`pass` 与 `chain`/`effect_*` 矛盾。不能直接嵌套另一个宏，被召唤卡效果里的嵌套步骤写进它的 `effect {}`。
- 验证：有真实快照时由引擎引导展开，只有 `macro_expansion.verified=true`（compile 结果 `macro_verified=true`）才算验证通过；无快照只有静态预览（`spsummon_static_preview` / `needs_engine=true`），不能提交/安装（`spsummon_unverified`）。引擎找不到可证明的展开 → `spsummon_ambiguous` / `spsummon_unresolved`，按错误提示改写或退回显式写法。
- 旧式平铺写法（在特召源 `effect {}` 里手写被特召卡的 `select_card`/`place`/`effect_*`/`chain` 拼装）可由宏表达时会被硬拒（`spsummon_legacy_flat_rejected`，`legacy_code=spsummon_required`，附改写建议）；无法证明时给出 `spsummon_preferred` 警告。多目标、同时触发多张卡、对手选择等宏不可表达的情况仍用显式通用写法。

### 10.4 手写 `resume` 关闭；续写用提交层动态 entry

- flow 文件是纯计划模板：文本里写 `resume` 报 `text_resume_dynamic_only`；JSON 模板带 `resume` 元数据在 compile/install 报 `resume_dynamic_only`。
- 续写时不复制、不改模板正文：提交 JSON 用 `{"flow_file":"draft.flow","resume":true,"entry":"activate id:<卡号>"}`（`entry` 定位器：`op [卡名|id:<n>|[a,b]] [#N]`、`phase Main1`，兜底 `path:steps[i].follow[j]` / `n:<N>`）。入口步之前的步骤只作语境不执行；入口步必须匹配当前 prompt + offers。

### 10.5 `end` 与 End 阶段

- `end` = 结束回合；flow 在该步完成。回到我方 End 阶段后，若出现己方 `select_chain` 窗口而 flow 未写步骤，执行层按“未写连锁=不连锁”机械 pass；对方触发的响应链仍按 policy / `opponent_response` flow 处理。
- 逐行动结算：activate / summon / spsummon 的后续 `select_*` 步骤写在对应动作的 `effect {}` / `cost {}`（或块内控制流）；顶层/phase 直接层裸写结算步骤报 `text_scope_violation`。每个动作都必须推进到结算完成，或合法未知截断。
- 错误信息带 1-based 行号、列、片段与原因（`line` / `column` / `snippet` / `reason` / `code` / `step` / `path`）；runtime 与 dryrun 摘要也保留这些字段。


## 11. 2027-01-02 增补：effect=N、子 flow/控制流、唯一 select=assert

> 与 §0–§10 冲突处，以 `skills/ygo-flow-dsl/`、`docs/flow-text-3.0.md`、`docs/subflows-and-control.md` 为准。`auto {}` 已移除（任何位置写 `auto` 报 `text_auto_removed`），机械默认由执行层无条件处理；手写 `resume` 仍关闭，续写用动态 entry。

### 11.1 同卡多效果：`chain 卡名 effect=N`

- `effect=N` 是**卡文序号①②③**（1-based），不是 offer 顺序/index/desc；如 `chain "卡名" effect=2 { effect { ... } }` 表示该卡卡文第②个效果。
- 它与 `index`/`desc_contains`/`offer` 互斥（`effect_selector_conflict`）；必须写卡名或卡号（`effect_selector_card_required`）。专家选择器 `desc_contains="desc=<数字>"` / `index=N` 仍可用；`option` 不是效果选择器。
- 契约缺失/旧/冲突/未映射分别报 `effect_number_contract_missing` / `effect_number_contract_stale` / `effect_number_conflict` / `effect_number_missing`，都带 1-based 行号。契约数据由提取器本地生成（BYO），放到 `YGO_CARD_CONTRACTS_DIR`（默认 `./card_contracts`）。
- 运行期/dryrun 按 `effect_desc` 过滤 offer，绝不回退到第一个 offer；未选中的其他效果 yn 窗口由计划主动答 no（`plan_effect_no`）。

### 11.2 子 flow `def`/`call` 与控制流 `try`/`any`

- `def <name> { ... }` 只能文件顶层、限定单一 phase（禁 phase/opp phase/end）；`call local:<name>` 走本局会话 def 注册表（同文件 def 直接可用）；`call lib:<deck>/<flow_id>/<def_name>` 走库中最新 active 资产。主 flow 不可被 call；无参数；环/深度 8/体量 2048 有独立错误码。def-only 文件不能当主 flow 执行。
- `try call local:x`（可选，不可行跳过）；`any { call local:a; call local:b }`（按顺序取第一个可行，全不可行才中断）；`try any { ... }` 可选优先级选择。try/any 只能写在计划层，不能写进 chain/effect/cost 结算作用域（`text_control_scope`）。
- 可行性由 compile + 真实引擎 dryrun 仲裁；会话 def 注册表、库解析器与 `probe_fn` 是宿主集成点，公开包 `flow_subflow`/`flow_control` 提供纯逻辑。详见 `docs/subflows-and-control.md`。

### 11.3 唯一/强制 select = assert、动作无 chain、未声明 yn=no

- 唯一/强制窗口（单合法候选、唯一 option、只有 yes/no、唯一 position）的 select 步骤可省略；写了=断言：引擎自动结算或被 forced/机械层代答都视为满足并继续（`select_assert`），多 offer 绝不跳过。
- 动作步（activate/summon/spsummon/set_*/attack 等）没写 `chain`：该动作结算期间的 `select_chain` 窗口机械 pass（forced 取首个 forced），不问 LLM。
- 活跃 flow 未声明的可选 `select_effect_yn`：计划主动答 no（`auto=plan_effect_no`）；无活跃 flow 覆盖的 yn 窗口才机械默认 yes；`select_yesno` 默认 yes 不变。`select_unselect_card` 仍由 `select_card` 步骤回答，不新增 op。

### 11.4 动态 entry 骨架强化

- entry 的 `id:<n>` 定位器也匹配裸整数糖 `names=[<n>]`；`entry` 必须用正向在飞证据（活动 flow `open_actions`、`obs.chain`、`params.card`、本局执行回执）核对，历史已结算回执不能冒充在飞；【决策上下文】/骨架显示区分 phase 锚点与动作骨架。
