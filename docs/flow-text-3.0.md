# ygo-flow-text/3.0 文本 DSL 规范摘要（2027-01-01）

> **文档状态：文档反映 2027-01-01 设计；仓库代码为 2026-12-27 骨架，同步进行中。**
> 本仓库的 `ygo_flow/flow_text.py` 已实现 `ygo-flow-text/3.0` 的解析、序列化与行号映射；本文件是规范的中文摘要，编写示例与错误码教学以 `skills/ygo-flow-dsl/` 为准。canonical 内部表示仍是 `ygo-flow/1` JSON。

## 0. 一句话

**flow 文件 = 直接可执行的语句序列**：`activate` / `summon` / `select_card` / `if` / `while` / `resume` 等；不写 `schema/id/deck/description/when/require`，不用 `steps { }` 包裹。运行/安装条件由经验脚本（exp_script）决定，flow 只写执行计划。

**哲学**：flow = 意图声明；经验脚本 = 可进化策略层（只在复盘 P6 修改，一局内版本恒定）；引擎 = 事实层。flow 显式写的 > 置信度最高且编译验证通过的经验脚本默认 > 程序机械默认。

## 1. 文件形态

- 可选版本注释行 `# ygo-flow-text/3.0`（序列化器输出；手写可省略，解析靠内容自动识别裸正文）。`# ygo-flow-text/2.0` 明确报错 `text_unsupported_version`。
- 可选机械应答声明块（不是安装条件）：
  - `auto { select_card count=min; names=[...]; select_option index=0; select_effect_yn yes=true; select_position position=face_up_attack; select_chain names=[...] }`
  - `response: {JSON}` / `phase_policy: {JSON}`（raw JSON 值，保留既有机械策略；不在入门教学里推荐手写）。
- 之后是**裸语句序列**，直到文件结束。
- 解析后自动生成最小 canonical JSON：`schema="ygo-flow/1"`；`id` 自动（`flow-<内容哈希前10位>`；从 `.flow` 文件加载时取文件 stem）；`deck` 由编译/安装时 session deck 填入；没有 `when`/`require`（= 无条件）。
- **不再接受**：`schema: / id: / deck: / description: / when / require / steps { }`、`repeat`、`note=...`、顶层 `resume { }`、2.0 旧格式；都带行号报错。旧 JSON 的 `repeat` 只能通过 `raw {...}` 逃生口保留（不教学）。
- 注释：行首/行尾 `# ...` 抽取为顶层 `annotations`（不参与执行）；`# @note: ...` 会附回该步骤的 legacy `note` 字段。

## 2. 词法

- 字符串：JSON 双引号字符串或裸词（不含空白与 `# " [ ] { } ( ) = , ; :`；`true/false/null` 与数字外观需加引号）。卡名含空格、ASCII 括号、`=`、`#` 等必须加引号；`闪刀起动-交闪` 可裸写。
- 整数/布尔/数组/对象：`count=1`、`zone=hand`、`names=[A, B]`、`expect=[{...}]`。
- 位置参数：卡名或整数卡号；`select_card [names]`；`option INT`；`position NAME`；`place INT`。其余用 `key=value`。
- 动作头后的同级块：`cost { }` / `chain 卡名 { }` / `effect { }`，顺序即结算顺序；`place` 可与它们同级按书写顺序出现。全部自动、无决策步骤的块可省略。

## 3. 语句

### 3.1 动作组

```text
# ygo-flow-text/3.0
activate 闪刀起动-交闪
chain 闪刀起动-连刀 {
  cost {
    select_card [闪刀机-大黄蜂浮游单元] count=1
  }
  effect {
    select_card [闪刀姬-飒天] count=1 zone=extra index=0
    place 0
  }
}
effect {
  select_card [闪刀起动-连刀, 闪刀机-黑寡妇抓锚] count=1
}
```

- 行动头：`activate / summon / spsummon / set_monster / set_spell / reposition`；`chain 卡名 { ... }` 是我方连锁；`opp chain 卡名 { ... }` 是预期对手动作（见 3.4）。
- 含决策步骤的 `cost`/`effect` 必须写出；省略只对全自动块或 `auto` 覆盖的提示成立，**不绕过逐行动最小结算**（真实 dryrun 仍要求每个 activate/summon/spsummon 推进到结算完成，或按合法未知截断）。
- **`chain` 块合法内容只有** `cost { ... }` / 嵌套 `chain`/`opp chain` / `pass` / `effect { ... }` / `return unknown` / 平级 `place`（+ 退出点 `resume`）。提示步骤（`option`/`select_card`/`effect_yes`/`effect_no`/`position` 等）不能裸写在 chain 块内，必须包进 `effect { ... }`（cost 步骤进 `cost { ... }`）。反例 `chain 灰流丽 { option 0 }` 报 `chain_unsupported_stmt`（带 1-based 行列/snippet；提示写 `effect { … }`）。只有真正缺 `}` 才报 `text_unbalanced`；`opp <action>` 块同理（`opp_unsupported_stmt`）；**不做自动补 `}`**。

### 3.2 提示步骤

| 语句 | 回答 prompt | 说明 |
| --- | --- | --- |
| `select_card [卡名,...] count=1` | select_card | `names` 是优先顺序，未命中的剩余候选按 offer 顺序补足；严格筛选写 `card 卡名` / `card_id N` / `name_contains [..]`。**count 省略**=引擎固定数量（params.count=1 或 min=max=1，默认 1）；多选（min<max）才写 `count=min\|max\|N`；写整数 N 超出 [min,max] 带行号报错（不再 clamp） |
| `effect_yes` / `effect_no` | select_effect_yn / select_yesno | 是/否 |
| `option 0` | select_option | 0 基 option 序号 |
| `position face_up_attack` | select_position | 表示形式 |
| `place zone=spell column=2` / `place 2` / `place` | select_place/select_disfield | zone/column/player 按引擎语义；序号 0 基；`place` 单写=首个合法位置；**省略**进入默认决策链（经验脚本默认经同一 dryrun 编译验证 > 机械默认）。注意 `place zone=extra` 是额外卡组（location 64，仅用于选卡），EMZ 落位用 `place 序号` 或 `zone=monster column=5\|6` |
| `pass` | select_chain | 仅在连锁槽位；`any_forced` 时非法 |
| `announce 卡名` | announce_card | 仅 dryrun 建模；运行期跳过（WindBot 自行处理真实宣言） |
| `attack any prefer=max_atk` | select_battle | 可 `direct_only` |
| `battle` / `mp2` / `end_battle` / `end` | select_idle/select_battle | 阶段推进 |
| `assert id=... expect=[...]` | 无 prompt | 检查点，见 3.5 |

### 3.3 控制流（执行分支，保留）

```text
# ygo-flow-text/3.0
if opponent_monster_count >= 1 and you_hand_names_any [灰流丽, 增殖的G] {
  select_card [增殖的G] count=1
} else {
  battle
}
while you_hand_count >= 2 and chain_empty max_iters=3 {
  end
}
branch {
  case you_lp > 100 and you_deck_count == 20 { end }
  else { end }
}
end
```

- 条件是只读环境变量（33 键 → 文本层 26 个变量写法，`and` 连接；不支持 `or`/用户变量/算术）：`turn_player == you|opponent`、`phase in [...]`、`you_lp >= N`、`you_hand_count_gte`、`opponent_monster_count_gte`、`chain_empty`、`not you_field_empty`、`you_hand_names_any [..]` 等。步骤可带 `when <条件>`（执行期条件）；条件不成立是**中断**交 replan，不是跳过。
- **运行/安装条件不在 flow 里**：顶层 `when`/`require` 已移除；何时安装/使用哪个 flow 由 exp_script（按轴经验脚本）决定。flow 内 `if`/`while`/`branch` 是执行中的分支，不是安装条件。
- `optional` 不再跳过任何步骤（字段仅为兼容保留）。

### 3.4 `opp` / scope 双语义

```text
# ygo-flow-text/3.0
activate 闪刀起动-交闪
opp chain 灰流丽 {
  cost { }
  chain 闪刀起动-连刀 {
    cost { select_card [闪刀机-大黄蜂浮游单元] count=1 }
    effect { select_card [闪刀姬-飒天] count=1 }
  }
  effect { }
}
effect { select_card [闪刀起动-连刀, 闪刀机-黑寡妇抓锚] count=1 }
```

- `opp` 标记只能加在动作头前（行首保留词）；`opp` 块内未标 `opp` 的 chain/effect 是我方真实可执行应对。
- 编译成 `scope` + `opponent match` + `opponent_plan`：dryrun 用合法 offers 驱动对手执行匹配动作；运行期只匹配真实对手动作、只执行我方步骤；不匹配/超时按 `on_mismatch=skip`（默认）跳过整个 scope，或 `on_mismatch=interrupt` 交 LLM replan。
- 对手 cost/effect 是假设/叙事，当前不强制、运行期不执行；不猜对手就写 `return unknown`。

### 3.5 `return unknown` 与 `assert`

- `return unknown`：唯一合法的提前结束（必须是最后一条可执行语句）；编译为 `resolution_cut`/`continuation_required` 语义。**只有行动中已实际引入未知信息**（抽卡身份 `drawn_card_identity` / 对方隐藏选择 `opponent_unknown_choice`）且该操作已执行时，真实引擎才接受截断；否则停在结算提示会报 `resolution_incomplete`。
- `assert`：在上一动作结算、回到自由决策点时用真实 dryrun/运行期状态证伪假设。谓词：数值 `{stat, cmp, value}`（`*_delta` 对比 flow 起点）；卡区 `{side, zone, card|card_id|name_contains, exists|count:{cmp,value}}`；组合 `all/any/not`。`expect` 为 AND，三值求值 pass/fail/unknown；未知在乐观 dryrun 记 `assumptions[]`（`type=assert_unknown`），运行期按不成立 → `assert_failed` → replan。

### 3.6 阶段锚定 `phase <name> { ... }` / `opp phase <name> { ... }`

```text
# ygo-flow-text/3.0
phase Draw {
  chain 绚岚之见神 {
    effect { option 0 }
  }
  return unknown
}
```

- `phase <name> { <steps> }` 只能写在**顶层语句序列**（不可嵌入 if/while/branch/scope/chain/activate）。`name` ∈ `Draw`/`Standby`/`Main1`/`Battle`/`Main2`/`End`（大小写不敏感）；canonical：`{"op":"phase","phase":"Draw","steps":[...]}`。
- 对方时点：`opp phase Battle [on_mismatch=skip|interrupt] { ... }`（只允许 opponent；默认 skip；匹配对方进入阶段的时点，obs-diff `phase_enter`）。
- 错误码（1-based line/column/snippet）：`phase_name_invalid`、`empty_phase_block`（空块/只有 `return unknown` 或注释）、`phase_not_allowed_here`（非顶层）。
- **执行锚点 ≠ 安装条件**：phase 头不消耗 prompt，块内首步回答当前 prompt。匹配 = 当前回合方是我方 + `obs.phase` 命中（`Battle` 覆盖 BattleStart/BattleStep/Damage/DamageCal/Battle）+ 当前 prompt 是该阶段决策面（Draw/Standby/End→`select_chain`；Main1/Main2→`select_idle`；Battle→`select_battle`/`select_chain`）。
- **严格顺序**：锚前中间 prompt 必须由前序块/`flow.auto`/policy 覆盖；否则返回 `phase_anchor_not_matched` 中断→replan，不做等待/跳过。
- **plan_shape / single_step_flow**：phase 块内带卡 `chain`（非 `chain_pass`）或动作 op 才算已承诺结构（`plan_shape.phase_anchored_chains`）；裸 `chain`、只含 `pass`/`chain_pass`/纯提示的 phase 块仍是 trivial → 拒绝。
- **逐行动结算**：锚定内带卡 chain 执行时登记 open action（`phase_anchored`），真实 dryrun 必须证明结算完成或合法未知截断；`return unknown` 作为最后一条可执行语句终止 flow。
- **与 policy 优先级**：锚定内显式 chain/chain_pass 优先于 response_policy；未命中锚的窗口仍走 policy。
- **续写**：`resume` 可写在 phase 块内（skeleton 含 phase/owner）。
- **事件**：运行期 `flow_phase_anchor`；dryrun trace `phase_anchor` + stats `phase_anchors`。

## 4. 卡指称与消歧

一张卡可同时出现在手牌/场上/墓地/额外卡组。解析顺序：

1. **`card_id`（密码/卡号）**：精确匹配 offer 的卡号；最高优先级。若同时写了 `card` 名字，编译期校验名字与卡号一致。
2. **`card`（精确卡名）**：offer 卡名必须完全相等（3.0 起不再子串匹配；子串用 `name_contains`）。
3. **`name_contains`**：字符串列表，任一子串命中卡名即可。
4. 都不写：任意卡（动作头/`select_card` 旧默认行为）。

注意：`select_card [names]` 的 `names` 是**优先顺序**（先按 names 逐个精确取，再从其余候选中按 offer 顺序补足到 `count`）；严格筛选同名/指定卡时优先写单卡选择器（`card`/`card_id`/`name_contains`）或 `zone`+`index`。

### 4.1 区域限定 `zone` / `location`

| 写法 | 引擎 location | 含义 |
| --- | --- | --- |
| `hand` | 2 | 手牌 |
| `deck` | 1 | 卡组 |
| `monster` / `mzone` / `monster_zones` | 4 | 怪兽区 |
| `spell` / `szone` / `spell_zones` / `spell_trap` | 8 | 魔陷区 |
| `field` / `on_field` | 12 (4\|8) | **场上**（怪兽区或魔陷区；与 assert 谓词一致） |
| `grave` / `graveyard` / `gy` | 16 | 墓地 |
| `banished` / `removed` | 32 | 除外 |
| `extra` / `extra_deck` | 64 | 额外卡组 |
| `field_zone` / `fzone` | 256 | 场地魔法区 |
| `pendulum` / `pzone` | 512 | 灵摆区 |

> 注意：`place` 的 `zone=field` 指**场地魔法区**（256）；卡引用的 `zone=field` 指**场上**（12）。需要场地魔法区时写 `zone=field_zone`。

区域来源：fork dryrun 的 offer 带 `card.location`（来自引擎消息的 location），权威；运行期 WindBot offer 无 location 时按当前 observation 的可见区域（手牌/怪兽区/魔陷区/墓地/除外/额外）按 controller+id+seq 解析（best-effort；卡组/未知区域在运行期无法确认时不匹配，请用 `index` 或 dryrun 验证）。

### 4.2 offer 序号兜底 `index` / `offer`

`index=N`（别名 `offer=N`，0 基，互斥）在**该步骤的选择器 + 区域 + 文本过滤之后**的候选 offer 列表（保持引擎 offer 顺序；`attack` 的 `prefer` 排序在序号之前）中取第 N 个。候选不足报 `step_no_legal_mapping`。

### 4.3 歧义规则

- **compile/dryrun**：无 `zone`/`index` 时，若该步骤选择器命中的候选 offer 数超过它要消耗的数量，真实 dryrun 产生 warning `card_ref_ambiguous`（带 step/path，经流程带 1-based 行号与片段），列出候选并提示加 `zone=...` 或 `index=N`。compile 不失败（`ok` 可为 true）。
- **运行期**：保持确定性旧行为（动作头取 offer 顺序第 1 个；`select_card` 取 names 顺序再按 offer 顺序补足前 n 个），同时发 `flow_card_ref_ambiguous` 事件并建议加限定。

## 5. 续写 `resume`

续写文件只在退出点位置插入一个**裸 `resume` 关键字**（不带花括号）：

- 全文件最多一个 `resume`；写在 `steps` 树内（最外层语句序列、行动头的 follow/chain 块或 `phase` 块内）；不能写在 `if/while/branch/scope/opp` 假设块里（`resume_not_in_action_scope`）。重复报 `text_duplicate_resume`。
- `resume` 之前 = 已执行上下文/骨架：**不编译、不重放**；其中动作头的 op+卡名组成 skeleton，与上一段 flow 的尾部嵌套 action 链逐级比较；不一致报 `resume_skeleton_mismatch`；上一段未处于合法未知截断（`resolution_cut`）→ `resume_skeleton_not_cut`；没有上一段上下文 → `resume_skeleton_no_previous`。只有最外层 steps 直接写 `resume` 且前面没有行动头时 skeleton 为空（跳过骨架校验，仅靠真实 dryrun 对齐）。
- `resume` 之后 = 可执行续写：按**嵌套块结算时序**展开成扁平执行序列：① 退出点所在块的剩余语句；② 逐层出块后外层块里的后续；③ 最外层新步骤。同一块内 `resume` 之前已执行的内容可省略。
- 顶层平铺的裸 `resume` 也支持：其前最近的尾部 action 链作为 skeleton，其后全部是新计划。
- canonical JSON：`steps` = 展开后的扁平序列；`resume` 元数据保留 `{mode, skeleton, after}` 以便无损渲染回嵌套原位形态；续写从当前 prompt 起接管，不重放已执行前缀。
- 编译/推演：有真实快照时从当前 prompt 起逐步推演**整个续写序列**（跨层提示序列）；某一段与实际提示不符 → 带 1-based 行号（映射回源码原行）的 `step_no_legal_mapping`/`prompt_mismatch` 等错误。

三层嵌套示例（退出点必须放在真正引入未知信息的层；零衣本身不抽卡，不能在不抽卡的效果里合法截断）：

```text
# ygo-flow-text/3.0
activate 闪刀姬-零衣
chain 闪刀起动-连刀 {
  chain 绚岚之见神 {
    resume
    select_card [禁忌的圣冠] count=1 zone=hand
  }
  effect {
    select_card [旋风] count=1
    select_card [闪刀姬-飒天] count=1 zone=extra index=0
    place
  }
}
effect {
  if not you_field_empty {
    assert expect=[{"stat":"you_monster_count","cmp":"gte","value":1}]
  } else {
    assert expect=[{"stat":"you_monster_count","cmp":"eq","value":0}]
  }
}
```

## 6. 参数省略族与默认决策链

- 总原则：**省略 = 按引擎唯一合法值 / 经验脚本默认 / 机械默认；写了 = 显式断言**（写错带 1-based 行号报错）。卡名保留。
- `count`：`select_card` 在引擎固定数量时省略（offer `params.count=1`，或 `min=max`，默认 1）；多选（`min<max`）才写 `count=min|max|N`；写整数 N 不在 `[min,max]` 内 → 该步失败 `step_no_legal_mapping`（compile/dryrun 带行号；运行期 replan），不再夹值；`auto.select_card.count` 同规则。
- 唯一 option / 强制 effect_yes：`select_option` 只有一个 option，或 `select_effect_yn`/`select_yesno` 只有 yes（无 no offer）→ 强制单 offer 自动结算（`auto=forced_unique`），该提示不需要写步骤；若 flow 显式写了 `flow.auto` 映射，它是断言，映射失败不回退。省略不绕过逐行动结算完整性。
- 默认决策链：flow 显式步骤/auto/response/phase_policy > 经验脚本默认（按置信度降序逐个试编译，第一个通过者接管；source=exp_default）> 机械默认（select_place 首个合法 place；己方 select_chain 非 forced pass / 首个 forced；source=flow_auto，`flow_default_source=mechanic`）。
- 候选经验脚本来自当前活跃 revision 中 prompt 相关、可执行、`matched_pattern`/`confidence`/`suggested_choice` 有效且通过 `pilot.validate_choice` 的脚本；默认最多 3 个候选、最低置信度 0.6。
- 编译器就是仲裁者：把候选人建议的 choice 代入当前剩余 flow，从当前真实快照跑同一个 OCGCORE dryrun（TS `options.default_overrides`，按 default 事件 occurrence 定位）；整条 flow 通过才算通过。最高置信度失败 → 顺延下一个；全部失败 → 机械默认。choice 与已编译机械默认相同者按等价直接通过。
- 推演一致性：compile/dryrun 与运行期共用同一默认决策链的候选排序与 TS 同一 override 契约；compile 从一次抓取的快照出发，按 default 事件顺序逐个解析、已解析 override 作前缀复用（默认 4 事件 / 6 次尝试 / 8 秒）；候选排序缓存 256、运行期同位置结果缓存 16。
- 范围：只覆盖 flow 内的机械默认点；非 flow 场景的 exp_script 既有路径不动。flow 显式步骤永远最优先（写错不静默回退）。

## 7. 校验、行号与推演

- 编译错误（语法/校验/真实引擎）均带 1-based `line`/`column`/`snippet`/`reason`/`code`/`path`；文本行号来自源码 line_map（续写文件按展开后的扁平步骤映射回源码原行）。
- 有真实快照时 `compile`/`dryrun` 从决策时刻快照恢复并逐步执行；`simulation.level=core/degraded/static`、`card_effects_verified`、快照来源可见；`static`/`degraded` 不当作卡效已验证。
- 每条 activate/summon/spsummon 需推进到该行动结算完成，或合法未知截断；`pending_resolution`/`continuation_required` 只对引入未知的行动成立。
- dryrun warning：`card_ref_ambiguous`、`mechanic_auto_default`、乐观未知相关 notes 等；warning 不改 `ok`。
- 拒绝没有已承诺动作 op 的 flow：`single_step_flow`（带 1-based 行号+中文原因）；1 步 `select_card`/`effect_yes`/`option`/`announce`/`assert` 或多步纯提示都拒绝。唯一例外：未知截断/中断续写且当前 prompt 是结算提示时，需真实引擎证明把中断动作推进到结算完成或再次合法未知截断。
- `resume` 只有上一段处于合法未知截断（`resolution_cut`）才允许非空骨架。

## 8. canonical JSON 与展示

- canonical：`ygo-flow/1`，字段 `schema/id/deck/steps/auto/response/phase_policy/returns/annotations/resume`；`when/require` 仅旧 JSON 输入里可能出现（引擎仍支持执行检查），新文本不再生成/教学。
- 序列化 `flow_to_text(doc)` 一律输出 3.0 裸正文（`# ygo-flow-text/3.0` + 可选 auto/response/phase_policy + 裸语句；续写文档按 `resume` 元数据渲染回嵌套原位形态）。旧 JSON 文档转换时 `when/require/id/deck/description` 会被丢弃（gating 迁移到 exp_script 后再变文本）。
- 展示：文本 DSL（默认）→ 结构化大纲 → 原始 JSON；`.flow` 文本源直接展示（保留注释与嵌套 resume 原文）。

## 9. 错误码速查（当前设计）

| 类别 | 代码 |
| --- | --- |
| 文本层 | `text_unsupported_version`、`text_unbalanced`、`chain_unsupported_stmt`、`opp_unsupported_stmt`、`phase_name_invalid`、`empty_phase_block`、`phase_not_allowed_here`、`resume_not_in_action_scope`、`text_duplicate_resume`、`resume_skeleton_mismatch`、`resume_skeleton_not_cut`、`resume_skeleton_no_previous` |
| 静态/语义 | `single_step_flow`、`resolution_incomplete`、`phase_anchor_not_matched`、`gift_guard_blocked` |
| 引擎/推演 | `step_no_legal_mapping`、`prompt_mismatch`、`step_precondition_false`、`unsupported_prompt`、`assert_failed`、`default_override_invalid`、`opponent_scope_not_matched`、`card_ref_ambiguous`（warning） |
| flow-required 终稿 | `choice_flow_mismatch`、`flow_entry_unmapped`、`flow_choice_invalid` |

## 10. 与本仓库代码的差距

以上为 2027-01-01 设计。本仓库当前 `ygo_flow/` 只实现旧的 `ygo-flow/1` JSON 语义（26 个单测），**不能解析/校验/执行本文语法**；字段级旧契约见 [dsl.md](dsl.md)，需要重新抽取的主仓文件见 README 的“代码同步缺口”。
