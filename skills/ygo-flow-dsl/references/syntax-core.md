<!-- SPDX-License-Identifier: MIT -->
# syntax-core — ygo-flow-text/3.0 完整语法与错误码

> 本册是 `ygo-flow-dsl` 的语法分册（load_skill id `ygo-flow-dsl-syntax`）。主册见 `skills/ygo-flow-dsl/SKILL.md`。实现权威：`ygo_flow/flow_text.py`（解析/错误码）、`ygo_flow/flow.py`（校验/执行）、`ygo_flow/flow_compile.py`；设计契约：`docs/flow-text-3.0.md`、`docs/flow-text-3.0.md`。所有 `flow` 代码块均由 `scripts/validate_examples.py` 用真实 cards.cdb 离线 compile 验证。

## 1. 文件形态
- `.flow` 文件是 **ygo-flow-text/3.0 裸正文**：开头直接是执行语句；可用首行 `# ygo-flow-text/3.0`（手写可省，解析器自动识别）。
- `auto {}` 已移除（写了报 `text_auto_removed`；机械默认由执行层无条件处理）；可选 `response: {JSON}` / `phase_policy: {JSON}`（旧机械策略，初学不写）。其余为裸语句序列直到 EOF。
- 解析后自动补齐 canonical `ygo-flow/1`：`schema`、`id`（编译 `.flow` 时取文件 stem，否则内容哈希）、`deck`（取当前 session deck）；**没有** `when`/`require`（= 无条件），运行/安装条件由策略脚本负责。
- 注释：行首/行尾 `# ...` 是注释，不执行；`# @note: ...` 附回步骤 note（展示用）。
- 3.0 **已移除**（写了带行号报错）：顶层 `schema/id/deck/description/when/require`、`steps { }` 包裹、`repeat`、`note=`、2.0 文本。循环用 `while <cond> max_iters=N`；旧 JSON 步骤确实需要时用 `raw {...}` 逃生口。**手写 `resume`（裸关键字或 `resume { }`，顶层/phase/chain/effect 内）也已停用：报 `text_resume_dynamic_only`；flow 文件=纯计划模板，续写只在提交 JSON 用 `resume:true`+`entry` 动态指定起点（JSON 的 `resume` 元数据报 `resume_dynamic_only`）。**

## 2. 词法（最常见错误来源）
- **裸词**不能含空白或 `# " [ ] { } ( ) = , ; :`。含其中任一字符的字符串/卡名必须用 JSON 双引号字符串：`activate "闪刀姬=零露"`、`select_card "闪刀姬=零露"`、`select_card ["闪刀姬=零露"]`。`true/false/null` 与数字外观的值也要加引号才是字符串。
- 字符串 = JSON 双引号或裸词；整数/布尔/数组/对象照 JSON 式写：`count=1`、`zone=extra`、`names=[A, B]`、`expect=[{"stat":"opponent_lp","cmp":"lt","value":1}]`。
- 位置参数（每步最多一个）：动作头/`attack`/`announce` 接受卡名（字符串）或整数卡号（裸整数=card_id）；`select_card` 接受数组 `[names]`（元素可以是字符串卡名或整数 card_id，可混写），**2027-01-01 起单卡糖：只选一张卡时可省略列表**，直接 `select_card 灰流丽` / `select_card 76072561`（等价 `select_card [灰流丽]` / `select_card [76072561]`；**多卡仍必须写列表**）；`option INT`；`position NAME`；`place INT`。**其余一律 `key=value`**。`select_unselect_card` 不是 op（写它会 `unknown_op`），该 prompt 用 `select_card` 回答。
- `key=value` 是唯一普通字段写法。`=` 两侧不能夹在裸词里（`闪刀姬=零露` 就是被误当成 key=value 才报 `text_missing_value`）。
- 卡指称有特殊字符/同名歧义时，**优先用数字 `card_id`，不要冒险拼卡名**（见 §3）。

## 3. 卡指称（card_id 优先，2027-01-01 用户裁定）
优先级：`card_id`（数字密码）> `card`（精确卡名）> `name_contains`（子串列表）。两者都写时校验名字与卡号一致。

| 写法 | 用在哪 | 示例 |
| --- | --- | --- |
| 动作头整数位置参数 | `activate/summon/spsummon/set_monster/set_spell/reposition/chain/attack` | `activate 63166095`（闪刀起动-交闪）、`chain 9726840 { ... }`、`summon 26077387`（**无需 `card_id=` 前缀**） |
| `card_id=数字` | 所有卡引用（含 `select_card`、`chain`、`assert` 谓词） | `select_card card_id=63288573 count=1 zone=extra index=0` |
| `select_card [names]` | **首选/最简**：整数元素=card_id 匹配，字符串=卡名匹配，可混写 | `select_card [76072561] count=1 zone=extra`、`select_card [76072561, "闪刀姬=零露"] count=1 zone=extra`（names 是**优先顺序 + 用剩余 offer 补足**）。`select_card` 也可继续用 `card_id=数字` 键 |
| **单卡糖**（2027-01-01） | 凡卡片数组处单卡可省列表：`select_card` 位置参数 / `select_card names=` / `chain names=` / `when` 的 `*_names_any|all` | `select_card 灰流丽 count=1`、`select_card 76072561 count=1 zone=extra`、`select_card names=灰流丽`、`if you_hand_names_any 灰流丽 { ... }`；多卡仍必须 `[..]`（见 §3.2） |
| 动作头卡名 | 可读性备选 | `activate 闪刀起动-交闪`；特殊字符必须加引号 |
| `select_card [names]`（纯卡名） | 可读性备选 | `select_card ["闪刀姬=零露"] count=1 zone=extra` |
| `card 卡名` / `name_contains [子串]` | 严格单卡选择器 / 模糊选择 | `select_card card_id=76072561 count=1` / `select_card name_contains [零露] count=1` |

**`auto {}` 已移除**（写了报 `text_auto_removed`）：机械默认由执行层无条件处理；`select_card` / `chain` 的 `names=` 都接受整数 card_id（整数按 card_id 匹配，可混写），单卡糖同样适用（`select_card names=灰流丽` / `chain names=76072561`）；多卡仍必须 `[..]`（见 §3.2）。`select_unselect_card` 提示同样由 `select_card` 的 names（含整数）选择目标卡。

**数字卡号从哪来**：① 决策 prompt 的 `决斗状态(JSON)` 中，己方可见卡（`you.hand` / `you.monster_zones` / `you.spell_zones` / `you.graveyard` / `you.extra_deck` / `you.banished` 等）都有 `id` 字段（即密码）；② authoring 提示里的卡牌契约摘要行形如 `【闪刀起动-交闪】63166095 …`（名字 + id）；③ `flow_tool card_info {"card":"卡名"}` 返回 `【卡名】id=...`。看不到的卡（例如卡组里的检索目标）不要凭记忆写卡号；用上面两个来源或先 `card_info` 查，再不行就用卡名（特殊字符加引号）。`select_card names=` 同样可用整数 card_id。决策 prompt 的 observation（手牌/场上/墓地/额外/除外）与 offers 行、可见卡效文本现在都带 `id`。

### 3.1 区域限定 `zone=` / `location=`（互斥别名）
| 写法 | 引擎 location | 含义 |
| --- | --- | --- |
| `deck` | 1 | 卡组 |
| `hand` | 2 | 手牌 |
| `monster` / `mzone` / `monster_zones` | 4 | 怪兽区 |
| `spell` / `szone` / `spell_zones` / `spell_trap` | 8 | 魔陷区 |
| `field` / `on_field` | 12（4\|8） | 场上（怪兽区或魔陷区） |
| `grave` / `graveyard` / `gy` | 16 | 墓地 |
| `banished` / `removed` | 32 | 除外 |
| `extra` / `extra_deck` | 64 | 额外卡组（选卡；**不是落位**） |
| `field_zone` / `fzone` | 256 | 场地魔法区 |
| `pendulum` / `pzone` | 512 | 灵摆区 |

- **坑**：卡引用的 `zone=field` = 场上 12；`place` 的 `zone=field` = 场地魔法区 256；`place zone=extra` = 64，不是额外怪兽区（EMZ 是 `place zone=monster column=5|6` 或 `place 序号`）。
- **特召落位（select_place，隐式引擎提示）**：怪兽特殊召唤/放置后，引擎可能在结算中额外问 `select_place`（不是 Lua 的 Select 调用；卡牌契约里标 `implicit=true`）。**特召到额外怪兽区域（EMZ）时几乎必然需要落位**：EMZ 有 2 格，从额外卡组特召的连刀/零衣等在选完额外卡组怪兽后要写 `place`；主怪兽区普通特召有多个空格时也会问。**只有存在多个合法落位时才问**（单一合法位不问）。写法：`place zone=monster column=5|6` 或 `place 0`（0 基 offer）；`zone=extra` 是额外卡组，不能用于落位。不写 `place` 时默认决策链（经验默认 > mechanic 首个合法位）会回答，dryrun 可能通过但带 `mechanic_auto_default` warning，真实对局选位也可能与 dryrun 不同——能写就写。
- `index=N`（别名 `offer=N`，0 基，互斥）：在**该步选择器 + 区域 + 文本过滤之后**的候选 offer 顺序里取第 N 个（`attack` 先按 prefer 排序）。`select_card` 用 `index` 时只选 1 张（`count=1` 或 `min=1`）；在 select_unselect_card prompt 上，`index` 是当前 toggle offers（u:/us: 卡）里过滤后的 0 基序号。
- 未写 zone/index 且命中候选数超过消耗数量：compile/dryrun 出 warning `card_ref_ambiguous`（带行号，不失败），运行期按 offer 顺序取；**同名多张请写 `card_id`/`zone`/`index`**。

### 3.2 单卡糖：凡卡片数组处，单卡可免列表（2027-01-01 用户裁定）

**规则**：在卡片数组位置/字段，单个卡名（str）或整数 card_id（非 bool 的 int）自动展开为单元素数组（等价于 `[该卡]`）；**多卡或候选优先级仍必须写成列表**。糖只在解析层生效：canonical JSON 仍是 `names` 数组，`count/min/max` 校验、`zone/index`、`select_unselect_card` 映射等下游语义不变；`flow_to_text` 序列化一律输出规范列表形式（`parse(flow_to_text(d)) == d`）。

| 位置 | 形态示例 | canonical 结果 |
| --- | --- | --- |
| `select_card` 位置参数 | `select_card 灰流丽` / `select_card 76072561` | `{"op":"select_card","names":["灰流丽"]}` / `{"op":"select_card","names":[76072561]}` |
| `select_card` `names=` 字段 | `select_card names=灰流丽 count=2 zone=extra` | `names: ["灰流丽"]`（count/zone 原样保留） |
| `when` 条件名数组（8 个 `*_names_any/all`） | `if you_hand_names_any 灰流丽 { ... }` | `when: {"you_hand_names_any":["灰流丽"]}`；条件只接受卡名，单个整数仍报 `text_bad_condition` |
| `names=[...]` 多卡列表 | `select_card [灰流丽, 增殖的G] count=1` | 原样；**多卡裸词** `select_card 灰流丽 增殖的G` 仍报 `text_bad_positional`（提示写列表） |

**正例**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
activate 闪刀起动-交闪
effect {
  select_card 闪刀起动-连刀 count=1
  select_card 76072561 count=1 zone=extra
  if you_hand_names_any 灰流丽 {
    select_card names=闪刀机-黑寡妇抓锚
  }
}
end
```

**反例（多卡不带列表仍被拒）**：

<!-- dsl-example: {"expect_error": "text_bad_positional"} -->
```flow-bad
# ygo-flow-text/3.0
activate 9726840
effect {
  select_card 灰流丽 增殖的G
}
```

**不适用糖的位置（有意排除，不要一刀切）**：`name_contains` / `text_contains`（子串过滤数组，不是卡片选择集，且不接受数字卡号；单卡精确筛选用 `card`/`card_id`）；`announce`（本来就是单卡位置参数，语义是多选项声明而不是选择集）；`phase in` / `prompt_only`（阶段名/prompt 名数组）；`response`/`phase_policy` 的 `cards`、`raw {...}`、`assert expect`（raw JSON 一律按 canonical 数组解析，不做语法糖改写）；JSON 文档里 `names` 写成标量仍被 `validate_flow` 拒绝（糖只在 3.0 文本解析层）。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
summon 26077387                          # 闪刀姬-零衣
activate 26077387                        # 闪刀姬-零衣
effect {
  select_card card_id=63288573 count=1 zone=extra index=0   # 闪刀姬-燎里
}
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
end
```

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0  # 连刀：先选自己场上一张卡送墓，再从额外卡组特召闪刀姬
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card card_id=34433770 count=1 zone=field   # 闪刀亚式-双纽闪门
  select_card card_id=76072561 count=1 zone=extra   # 闪刀姬=零露（真名含 =，所以 id 最省事）
  place zone=monster column=5                       # EMZ 落位（或 place 0）；不写由默认链选首个合法位
}
end
```

**卡名备选（含 `=` 必须引号）**，与上面等价的一步写法：

<!-- dsl-example: {} -->
```flow
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card ["闪刀亚式-双纽闪门"] count=1 zone=field
  select_card ["闪刀姬=零露"] count=1 zone=extra
  place zone=monster column=5
}
end
```

**整数 card_id 数组（2027-01-01 新支持；可与卡名混写）**：

<!-- dsl-example: {} -->
```flow
activate 9726840
effect {
  select_card [34433770] count=1 zone=field      # 闪刀亚式-双纽闪门
  select_card [76072561, "闪刀姬=零露"] count=1 zone=extra   # 混写；整数元素=card_id
  place zone=monster column=5
}
end
```

**`select_unselect_card`（Link 素材/SelectSubGroup）：仍用 `select_card` 回答（一次性目标选择；运行时自动 toggle→finish，不新增 op）**：

<!-- dsl-example: {} -->
```flow
# r11 sky-12 场景：spsummon 雫空 后的 Link 素材选择（prompt=select_unselect_card，offers u:0=燎里、cancel）
spsummon 90673288                        # 闪刀姬-雫空（额外卡组）
effect {
  select_card [闪刀姬-燎里] count=1      # 目标选中 1 张；运行时自动发 u:0 toggle，引擎自动继续
  place 0                                # 选完后的落位（按真实 place offers 序号）
}
end
```

**多选示意（`min<max` 写 count；引擎每次 toggle 后重问，但 flow 只写一步）**：

<!-- dsl-example: {} -->
```flow
activate 9726840
effect {
  select_card [闪刀姬-燎里, 闪刀姬-雫空] count=2   # 目标最终选中的 2 张；运行时自动逐个 toggle，需要时自动 finish
}
end
```

## 4. 动作 op（回答 select_idle / select_battle / select_chain）
| op | 文本写法 | 回答 prompt / 简要语义 | 重要字段 |
| --- | --- | --- | --- |
| `summon` | `summon 26077387` | select_idle：通常召唤 | `card`/`card_id`/`name_contains`/`zone`/`index` |
| `spsummon` | `spsummon 90673288` | select_idle：特殊召唤 offer | 同上 |
| `activate` | `activate 63166095` 换行 `effect { ... }` | select_idle / select_battle / select_chain：发动效果 | `card`/`card_id`/`name_contains`/`text_contains`/`desc_contains`/`zone`/`index` |
| `set_monster` / `set_spell` | `set_spell 98338152` | select_idle：盖放 | 卡选择器 + zone/index |
| `reposition` | `reposition 26077387` | select_idle：变更表示形式 | 卡选择器 |
| `battle` | `battle` | select_idle：进战斗阶段 | — |
| `attack` | `attack 26077387 prefer=max_atk` | select_battle：攻击 | 卡选择器（`card=any` 可）、`prefer=max_atk\|min_atk\|first`、`direct_only` |
| `mp2` / `end_battle` / `end` | 裸写 | select_battle/select_idle：进 Main2 / 结束战斗阶段 / 结束回合 | — |
| `chain` | `chain 9726840 { effect { ... } }` / `chain 91810826 effect=2 { effect { ... } }` | select_chain：显式连锁指定卡（块内写该卡结算） | 卡选择器 + `effect=N`（1-based 卡文效果序号①②③，作者主路径）或专家层 `desc_contains`/`index`；块合法内容见 actions 册 |
| `chain_pass` / `pass` | `chain_pass` | select_chain：明确不连锁（回答 no）；`any_forced` 时非法 | — |
| `announce` | `announce 灰流丽` | announce_card（仅 dryrun 建模；运行期跳过） | 卡名/卡号，可不在我方卡组 |

动作头后的块 `cost { }` / `chain 卡名 { }` / `effect { }` 与平级 `place` 属于该动作的 follow。**`activate X {` 是错的**（`{` 会被当成第二个位置参数 → `text_bad_positional`）。

**作用域（2027-01-01 用户裁定）**：动作/chain 的 `cost {}` / `effect {}` 是**结算作用域**；`select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 这类结算提示步骤（§5）只能写在里面，或这些块内的 if/while/branch；`return unknown` 也只能写在产生未知的 `effect {}`（或 `cost {}`）内最后一行。写在顶层语句序列、phase 块直接层、chain 块直接层（return）、或顶层 if/while/branch 内 → `text_scope_violation`（带 1-based 行号）。`chain`/`chain_pass` 是打开 select_chain 响应窗口的动作、`assert` 是检查点，顶层仍合法。

## 5. 提示步骤与无 prompt 步骤
| 步骤 | 回答 prompt | 说明 |
| --- | --- | --- |
| `select_card card_id=63288573 count=1 zone=extra index=0` | select_card | 用 `card_id`/`card`/`name_contains`/`names` + `zone`/`index` 选择。`count` 省略=引擎固定数量（通常 1）；多选 `min<max` 才写 `count=min\|max\|N`；写 N 超出 [min,max] → `step_no_legal_mapping` 带行号（不 clamp）。`names` 是优先顺序+补足。 |
| `select_card 灰流丽 count=1` / `select_card 76072561 count=1 zone=extra` | select_card | **单卡糖（2027-01-01）**：只有一张卡时可省列表，等价 `select_card [灰流丽]` / `select_card [76072561]`；`select_card names=灰流丽` 同理。多卡/候选优先级仍必须列表；带 `count`/`zone`/`index` 的语义与列表写法完全一致。 |
| `select_card ["闪刀姬=零露"] count=1 zone=extra` | select_card | 卡名备选；特殊字符必须引号；`[76072561]` 整数=card_id。 |
| `select_card [闪刀姬-燎里] count=1` on prompt `select_unselect_card` | select_unselect_card | **由现有 select_card 一步回答**：运行时按目标卡发 toggle（u:/us:，先取消已选多出的，再选缺的目标）→ 满足 min/max 后自动 finish；选 N 张写 `count=N`（省略=min）。候选不足/目标卡不在 offers/finishable=false 无法完成 → `step_no_legal_mapping`（不伪造 finish）。 |
| `select_card count=0` on prompt `select_unselect_card` | select_unselect_card | 空选择：当前 offers 有 cancel 就发 cancel，否则有 finish 就发 finish；两者都无则映射失败。 |
| `effect_yes` / `effect_no` | select_effect_yn / select_yesno | 选是/否。**步骤**用 `effect_yes`，不能用 prompt 名 `select_effect_yn`（会 `unknown_op`）；`select_effect_yn`/`select_yesno` 是引擎 prompt 名，不是可写 op（`auto {}` 已移除）。活跃 flow 未声明的可选诱发（有 yes+no 的 select_effect_yn）由计划主动答 no（`auto=plan_effect_no, source=flow`），不需写 `effect_no`；无 flow 覆盖时才机械默认 yes；`select_yesno` 默认 yes 不变。 |
| `option 0` | select_option | 0 基 option 序号。 |
| `position face_up_attack` | select_position | 取值：`face_up_attack` / `face_up_defense` / `face_down_attack` / `face_down_defense`。 |
| `place` / `place 0` / `place zone=spell column=2` | select_place / select_disfield | 0 基 offer 序号或 zone/location+column/sequence+player 过滤；`places=[...]` 多选。省略=默认决策链（经验默认 > 机械首个合法）。`zone=extra` 不能落位，EMZ 用 `zone=monster column=5\|6`。 |
| `assert label="..." expect=[...]` | 无 prompt | 断言检查点；详见 control-flow 册。 |
| `return unknown` | 无 prompt | 只能写在产生未知的行动 `effect {}`（或 `cost {}`）内、作最后一条可执行语句；顶层/phase 直接层/chain 直接层/动作头外报 `text_scope_violation`。只有行动中实际引入未知信息才允许截断。 |

### 5.1 效果特召声明宏 `spsummon`（2027-01-01；编译期展开，引擎零改）
- 语法：`spsummon <整数卡号|完整卡名> { ... }`（也接受 `card_id=<整数>` / `card="<卡名>"`）。**不写 `place=` 头部参数**（写了 `text_spsummon_place_param_removed`）；落位写块内普通 `place` 步骤。只能写在触发效果特召的 `activate`/`chain` 的 `effect {}` 内（含其 if/while/branch 子块，或 chain effect 内的嵌套），不能写顶层/phase 直接层/cost/opp 假设块/另一个宏的块直接层（`text_spsummon_scope_denied`）。
- 块体顶层只允许 `place`（≤1）、`pass`、`effect_yes`/`effect_no`、`chain <同一张被召唤卡> { effect { ... } }`；`pass` 与 chain/effect_* 同写报 `text_spsummon_contradiction`；多条 place 报 `text_spsummon_place_duplicate`；块顶直接写 `select_card`/`if`/`return unknown` 报 `text_spsummon_scope_denied`（结算步骤写进 chain 的 effect{}）。
- 语义：`spsummon A { }` = 不发动 A 的可选登场诱发（编译合成 `effect_no`，显式压过机械默认 yn yes）；`{ place … chain A { effect { ... } } }` = 发动 A 的登场诱发并写其结算（宏吸收 yn，作者不写 `effect_yes`/`effect_no`）。编译期按当前快照真实引擎 prompt 序列有界展开（≤8 次/4s、同一快照、保守模式）成 `select_card`/`place`/`effect_yes`/`effect_no`/`chain`。无快照只有 `spsummon_static_preview` 静态预览（verified=false，不可提交/安装，提交报 `spsummon_unverified`）。
- canonical/库只保存展开后的普通 ops；`validate_flow` 看到未展开的 `spsummon` 节点报 `spsummon_unexpanded`（内部保护）。
- 旧平铺（特召源 effect 里的目标 `select_card` + 被召唤卡 `effect_yes`/`chain A` 等，且有契约/引擎证明宏可表达）在 authoring 源被硬拒 `spsummon_legacy_flat_rejected`（含 `suggestion`；无降级开关）；canonical 库/多目标/其他卡同时触发/对手选择不拒。
## 6. `auto { }` 已移除；机械默认由执行层无条件处理（2027-01-01）
`auto` 块已从 DSL 移除：**任何位置写 `auto` 都报 `text_auto_removed`**（旧的 `text_auto_block_not_leading`/`text_syntax` 不再出现）；删掉整个块，不要改写/挪位置。机械默认无条件硬编码，**不是安装条件**，也不替代逐行动结算检查：`select_card count=min` / `select_option index=0` / `select_position position=face_up_attack` / `select_place` 首个合法落位 / `select_yesno` 默认 yes；`select_effect_yn` 仅在无活跃 flow 覆盖该窗口时机械默认 yes。

- 没写的 prompt 机械默认能答就答，不能答就中断/replan；**非机械决策必须写显式步骤**。
- 显式步骤优先于机械默认；唯一 option / 只有 yes 的提示会自动结算（`forced_unique`），可以不写步骤。
- **唯一 select = assert（2027-01-02）**：select_card 单合法候选（min=max=1）、唯一 option、只有 yes 或只有 no、唯一 position 都可省步骤；写了=断言该唯一选择发生——引擎自动结算不发提示、或提示被 forced/机械/练习层自动代答（没让 flow 消耗该步）都视为已满足（`flow_assert outcome=pass kind=select_assert`）并继续，不 `prompt_mismatch` 中断。**多 offer 的 select 绝不跳过**。动作步（activate/summon/spsummon/set_*/attack 等）没写 `chain` → 该动作结算期间的 `select_chain` 窗口机械 pass（forced 取首 forced），不问 LLM；写了 `chain` 才在该动作进行时连锁。
- **未声明可选诱发 = 计划主动答 no（2027-01-02 用户裁定，绑定）**：活跃 flow 且处于动作结算期（或 flow 还有后续步骤）时，引擎问 `select_effect_yn`（有 yes+no 两个 offer）而 flow 没有写该效果（动作步没写 chain，或写了 chain 但没选该效果）→ 计划层主动答 no（`auto=plan_effect_no, source=flow`），不是机械默认 yes，也不需要作者写 `effect_no`；flow 保持安装继续。唯一 offer（只有 yes）仍是 forced_unique；`select_yesno` 默认 yes 不变；**无活跃 flow 覆盖的窗口**机械默认 yes 不变。写了 chain+effect=N 时：plan 选中的效果=yes（先问 yn 且是触发效果则 yes，desc 匹配则 yes），同卡其它效果=no 且不消耗该 chain 步。
- **同卡多效果（作者主路径 `effect=N`）**：`chain 卡名 effect=N` 里的 N 是**卡文效果序号①②③**（1-based），不是 offer 顺序、不是 `index`、不是 desc。编译器按卡牌契约 `effect_numbers`（Lua `SetDescription(aux.Stringid(code,K))` 的 K=序号-1 → `desc=code*16+K`）映射到引擎 desc；缺失/序号冲突/不存在→带 1-based 行号编译错误（`effect_number_contract_missing` / `effect_number_contract_stale` / `effect_number_conflict` / `effect_number_missing` / `effect_selector_invalid` / `effect_selector_conflict` / `effect_selector_card_required`），绝不取第一个 offer。`effect=N` 不能与 `desc_contains`/`index`/`offer` 混用。`desc_contains="desc=<数字>"` / `index=N` 保留为专家层引擎选择器（同卡多 offer 且契约不可用时）；`option N` 只是 select_option 参数、不是效果选择器。先 `flow_tool card_info` 查该卡的「卡文效果序号」行。

### 6.1 中龙 91810826 三写法（effect=2 卡组特招② / effect=3 战阶二速同调③）
<!-- dsl-example: {"cards": [91810826, 23657016, 44508094]} -->
```flow
# ygo-flow-text/3.0
phase Battle
attack 91810826 prefer=max_atk
chain 91810826 effect=2 {                 # 发②；引擎若先用 select_effect_yn 问②则计划答 yes
  effect {
    spsummon 23657016 { place zone=monster column=0 }   # 特招宏吸收目标选择/yn
  }
}
```
- 拒②只连锁③：`chain 91810826 effect=3 { effect { select_card 44508094 count=1 zone=extra } }`——引擎先问②的 `select_effect_yn` 时同一张卡另有计划效果③（非触发）→ plan 主动答 no 且不消耗③的 chain 步；随后 `select_chain` 按 desc=1468973218 选中③。
- ②后嵌套③：`chain 91810826 effect=2 { effect { chain 91810826 effect=3 { effect { ... } } select_card 23657016 count=1 zone=deck ... } }`（内层③先结算）。
- 契约里 effect=2 → desc=1468973217（trigger_optional）、effect=3 → desc=1468973218（quick_optional）；运行期与侧车 dryrun 同规则（侧车请求副本带 `effect_desc`/`effect_trigger`/`effect_descs`，不改 canonical flow/hash）。
- 不要写 `select_effect_yn`/`select_yesno` 作为步骤 op（它们只是引擎 prompt 名，会 `unknown_op`）；显式拒绝写 `effect_no`。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0

summon 26077387                          # 闪刀姬-零衣
activate 26077387
effect {
  select_card card_id=63288573 count=1 zone=extra
}
end
```

## 7. `assert` 谓词速查
- 数值：`{"stat":"opponent_lp_delta","cmp":"lt","value":0}`；`stat` ∈ `{you,opponent}_{lp,hand_count,monster_count,spell_count,field_count,graveyard_count,banished_count,deck_count}` 及其 `_delta`；`cmp` ∈ `eq/ne/lt/lte/gt/gte`；`value` 可整数或 `{"stat":"...","at":"flow_start"}`。
- 卡区：`{"side":"you|opponent","zone":"hand|monster_zones|spell_zones|graveyard|banished|extra_deck|field|deck","card_id"|"card"|"name_contains","position"?,"exists":true|false | "count":{"cmp":...,"value":N}}`；`position` 仅 `monster_zones/field`；`exists` 与 `count` 互斥。
- 组合：`{"all":[...]}` / `{"any":[...]}` / `{"not":{...}}`（与 `note` 之外的字段互斥）。
- `expect` 是非空数组（≤20），全部 AND；`id`/`label` 可选字符串。真实 dryrun/运行期在上一行动结算完成后评估；确定不成立 → `assert_failed`。

## 8. 逃生口
- `raw {"op":"...",...}`：把旧 JSON 步骤原样塞进 Step 树（解析器保留，仍走同一 validate/执行）。非必要不用。
- `response: {JSON}`、`phase_policy: {JSON}`：保留的旧机械策略；优先写 flow 步骤，不推荐手写。

## 9. 错误码表（按报错定位）
**文本解析（带 1-based line/column/snippet；错误文本形如 `第 N 行第 K 列 [code]: ...`）**
| 错误码 | 含义 / 常见修法 |
| --- | --- |
| `text_missing_value` | `key=` 后缺值，或裸词里出现 `=`（`闪刀姬=零露`）。新诊断消息直接提示：字符串/卡名含 = 等特殊字符请加双引号，或改用 `card_id <数字>`（如 `select_card [76072561]`）；或给卡名加双引号。 |
| `text_bad_positional` | 位置参数个数/类型不对、裸值里带 `=`，或动作头后写了 `{`。新诊断会提示：`activate 卡名 {` 应换行写 `effect { ... }`；`activate 闪刀姬=零露` 要加引号或写整数 card_id。`select_card` 位置参数接受单卡糖（`select_card 灰流丽` / `select_card 76072561`）或列表 `[names]`；多卡裸词（`select_card 灰流丽 增殖的G`）仍报本错误并提示写 `[卡A, 卡B]`，布尔/对象也不是合法类型；`option 0`/`position X`/`place 0` 才吃位置参数。 |
| `text_syntax` | 语句结构/符号错（如缺 `{`、`return` 不是 `unknown`、裸值等）。按行号看片段。 |
| `text_trailing` | 语句结束后还有多余内容（常见是同一行写了两条语句或卡名拆分）。换行/加引号。 |
| `text_unbalanced` | 缺 `}`。只有括号真的不配对才是它；chain 内裸提示步骤是 `chain_unsupported_stmt`。 |
| `text_duplicate_field` | 同一步字段重复（位置参数与 `key=` 撞车、`when` 写两次）。 |
| `text_bad_condition` / `text_missing_condition` | 条件语法错/为空。只支持只读环境变量、`and`、`not <布尔>`；无 `or`/括号/算术。 |
| `text_legacy_directive_in_bare` | 3.0 裸正文里写了 `schema/id/deck/when/require` 等声明；删掉。 |
| `text_removed_op` / `text_removed_field` | `repeat` / `note=` 已移除；用 `while ... max_iters=N` / `#` 注释。 |
| `text_unsupported_version` | 文本版本注释是 2.0 等旧版；改成 3.0 或删除注释行。 |
| `chain_unsupported_stmt` | chain 块级写了提示步骤（`option`/`select_card`/`effect_yes`/`position` 等）；包进 `effect {}`；cost 步骤进 `cost {}`。注意 `return unknown` 在 chain 直接层也不合法（应写进 `effect {}`），报 `text_scope_violation` 而不是本码。 |
| `text_scope_violation` | 结算提示步骤（select_card/effect_yes/effect_no/option/position/place/announce）或 `return unknown` 没有外层结算作用域：文件头裸 `select_card`、顶层/phase/chain 直接层 `return unknown`、顶层 if 里的 `select_card`。修法：包进触发它的动作 `effect {}`/`cost {}`（或块内控制流）；结算中断续写用动态 entry（同一模板 flow_file + `resume:true` + `entry` 指向能回答当前 prompt 的步骤；flow 文件不写 resume，手写报 `text_resume_dynamic_only`）；`return unknown` 写进产生未知的 effect{} 最后一行。 |
| `chain_stmt_out_of_order` | chain 块内子块顺序不对（`cost` → `chain`/`opp chain` → `pass` → `effect`；平级 `place` 可在其间/之后）。 |
| `opp_unsupported_stmt` / `opp_stmt_out_of_order` | `opp 动作 { }` 块内只允许 `cost {}`、`chain`/`opp chain`、`effect {}`，顺序同上；且 `opp` 只能加在动作头前。 |
| `text_resume_dynamic_only` / `resume_dynamic_only` | 手写 resume 渠道已关闭：文本 flow 里写 `resume` / JSON flow 带 `resume` 元数据（compile/install 拒）。flow 文件保持纯计划；续写用提交 JSON `resume:true`+`entry`。见 resume 册 §2/§3.3。 |
| `resume_invalid_type` / `entry_invalid_type` | 提交层 resume/entry 参数类型错（resume 必须布尔、entry 必须字符串）。见 resume 册冲突矩阵。 |
| `text_spsummon_missing_card` / `text_spsummon_card_invalid` / `text_spsummon_bad_field` | `spsummon` 缺卡指称 / 写成列表、通配、`name_contains=`、`any=`、`when=` 等 / 其他非法头部字段。宏必须写具体卡（整数卡号或完整卡名；可 `card_id=`/`card=`）；泛用任意选卡退回普通 `select_card`。 |
| `text_spsummon_place_param_removed` / `text_spsummon_missing_body` | 写了已删除的 `place=` 头部参数 / 卡指称后没有 `{ ... }` 块。落位写块内 `place` 步骤；`{}` 空块是合法的“不发动可选登场诱发”。 |
| `text_spsummon_scope_denied` / `text_spsummon_contradiction` / `text_spsummon_place_duplicate` | 宏写在允许位置之外（顶层/phase/cost/opp/宏块直接层）或块顶写了非法语句 / `pass` 与 `chain`/`effect_*` 同写 / 两条 place。 |
| `spsummon_legacy_flat_rejected` | authoring 源里旧平铺写法可被宏表达（契约/引擎证明）；按 `suggestion` 改成 `spsummon <卡> { place … chain <卡> { effect { ... } } }`（不发动空块）。canonical 库/多目标/foreign/对手选择不拒；无快照时静态可证明也拒。 |
| `spsummon_unverified` / `spsummon_unexpanded` | 宏只有静态预览（无当前快照/引擎不可用）不能提交/安装 / 未展开的宏节点进入 validate/install/runtime（内部保护）。用有当前快照的 compile/dryrun 展开，或改用显式 `select_card/place/effect_*/chain`。 |

**结构/语义校验（`validate_flow` + `flow_check`；同样带行号/路径/片段）**
**运行期/推演期同样带行号（2027-01-01 用户裁定）**：`flow_tool compile/dryrun` 的 `errors[]` 与运行期 `flow_interrupt`（`prompt_mismatch` / `step_no_legal_mapping` / `resolution_incomplete` / `phase_anchor_not_matched` / `opponent_scope_not_matched` / `step_precondition_false` / `prompt_only_mismatch` / `assert_failed` / `flow_blocked_bailout` 等）同样带 1-based `line`/`column`/`snippet`/`path`，消息形如 `第 N 行第 M 列（path）｜ 片段: …`。源文本位置在 flow 安装时由 `line_map` + 源文本（超长时 `source_path` + sha256 按需读取）保存在 flow state；动态 `resume:true + entry` 先用 `path_map_rev` 映射回模板路径再定位（报模板行号）。JSON 内联提交（无源文本）只能给 canonical `path`/`step` 兜底；要精确行号请用 `.flow` 文本文件。
| 错误码 | 含义 / 常见修法 |
| --- | --- |
| `unknown_op` | op 不在原语表。典型：步骤写成 `select_effect_yn`/`select_yesno`/`select_option`/`select_unselect_card`；改 `effect_yes`/`effect_no`/`option`；select_unselect_card 提示用 `select_card` 回答。 |
| `card_not_in_cdb` / `card_not_in_deck` | 卡号/卡名不在卡库，或不在当前卡组+当前可见卡池。用 observation 里的 id，或核对 deck。 |
| `not_normal_summonable` / `type_error` | 用错 op 类型：仪式/融合/同调/超量/Link 不能 `summon`（改 `spsummon` 或效果）；`set_spell` 需魔陷；`activate` 需有效果的卡。 |
| `field_not_allowed` / `invalid_value` / `required` / `type_error` | 字段不在该 op 白名单、值不在枚举、缺必填、类型不对。按 message 的字段路径改。 |
| `deck_mismatch` | JSON/旧文档 `deck` 与当前 session deck 不同；文本文件由编译器填 deck，不写声明即可。 |
| `single_step_flow` | 整份 flow 没有任何已承诺动作 op（activate/summon/spsummon/set_monster/set_spell/reposition/battle/attack/mp2/end_battle/end）。加一个完整动作；未知截断续写例外需真实引擎证明。 |
| `resolution_incomplete` | 静态缺 follow/后续结算覆盖，或真实 dryrun 逐行动停在结算提示且未引入未知。把该行动的结算步骤补进 `effect { ... }`/后续；不要只写 `resolution_fallback`。`select_unselect_card` 停在结算提示且下一步不是 `select_card` 时也报此码（不再说 not modeled）：在「当前动作」的 effect{} 内补 `select_card [目标卡...] count=N`（合并回答，不新增 op）。运行期（步骤用尽但动作未结算）也带该动作的 1-based 行号与片段。 |
| `text_auto_removed` | `auto { ... }` 已移除（2027-01-01）；任何位置写 auto 都报此码（旧 `text_auto_block_not_leading` 不再出现）。删掉整个 auto 块；机械默认由执行层无条件处理，非机械决策写显式步骤。 |
| `step_no_legal_mapping` | 该步在当前 prompt/offers 下没有合法映射：卡片不在该区域、名字/卡号不对、`zone`/`index` 过滤掉全部、连锁卡不在链窗口、`place` 位置不合法。按真实 offers/observation 改；先 dryrun 看停在哪个 prompt。运行期中断同样带 `line`/`column`/`snippet`（按报错行改，不凭 step 序号猜）。 |
| `prompt_mismatch` | 下一步 op 能回答的 prompt 与当前 prompt 不符。消息形如 `next step is select_card (answers select_card/select_unselect_card prompts), current prompt is select_idle`——括号里是该 op 能回答的 **prompt 名**（select_unselect_card 仍由 select_card 步骤回答，不是可写 op 名），不是可写的 op 列表。经典原因：动作已结算完，下一步却还是 `select_card`（把该步移进上一动作的 `effect {}` 或删除；现在顶层裸写会先报 `text_scope_violation`）。运行期中断同样带 `line`/`column`/`snippet`，先 read 该行再改。 |
| `flow_after_end` | `end`/`end_battle` 后还有不可能执行到的步骤；删掉或用正确的阶段/行动顺序。 |
| `phase_prompt_mismatch` / `phase_anchor_not_matched` / `phase_anchor_conditional`(warning) | 攻击前缺 `battle` 等阶段顺序错 / phase 锚未命中当前 prompt 或阶段决策面 / phase 块按条件保守处理。补阶段动作、把 phase 块放对顶层顺序、遵守 phase 语义（见 control 册）。 |
| `monster_zone_full` / `tribute_unpayable` | 静态资源推演判断格子/祭品不够；调整行动顺序或先解场。 |
| `opponent_not_at_scope_start` | `opponent` 必须是 scope 首步；`opp X` 块文本已保证，手写 JSON/raw 时注意。 |
| `assert_failed` | 断言确定不成立（或运行期未知按不成立）；按期望/实际改计划或改前提，别删断言掩盖。 |
| `unsupported_prompt` | 引擎停在 DSL 不建模的 prompt（如 `select_tribute`/`sort_card`/`select_sum` 等；`select_unselect_card` 已建模）；flow 无法回答，提前避免触发它的效果/连锁。 |

**动态 entry / 续写（详细见 resume 册）**：`text_resume_dynamic_only`、`resume_dynamic_only`（手写 resume 已停用）；`entry_required`、`entry_without_resume`、`entry_not_found`、`entry_ambiguous`、`entry_path_invalid`、`entry_not_in_action_scope`、`entry_at_flow_start`、`entry_scope_unsupported`、`entry_skeleton_unverified`、`entry_skeleton_mismatch`、`resume_skeleton_identity_missing`（旧状态缺陷：期望骨架缺卡指称）；`resume_entry`（信息字段）。旧的 `resume_skeleton_mismatch`/`resume_skeleton_not_cut`/`resume_skeleton_no_previous`/`resume_not_in_action_scope` 仅历史状态/防御代码可能产生，手写 resume 已无法进入该路径。

**提交层（最终 JSON / flow_tool 结果）**：`flow_entry_unmapped`（entry 首步对不上当前 prompt/offers）、`choice_flow_mismatch`（写了 choice 但与 flow 入口推导不一致）、`single_step_flow`/`resolution_incomplete` 同校验层。

**warning（不改 ok）**：`card_ref_ambiguous`（消歧）、`no_observation`（静态编译无 obs，资源推演跳过）、`effect_not_modeled`（静态不跑卡效）、`phase_anchor_conditional`、`mechanic_auto_default`、`pending_resolution`、`optimistic_unknown` 相关 assumptions/notes；`spsummon_static_preview`（宏仅静态预览）、`spsummon_candidates_truncated`（尝试上限后停止搜索）、`spsummon_place_unused`（声明 place 但引擎没问落位）、`spsummon_contract_mismatch` / `spsummon_contract_unverified`（契约辅助不一致/缺失，引擎权威）、`spsummon_preferred`（疑似旧平铺但无法证明）。

## 10. 最少语法清单（写完自查）
- 顶部没有声明、没有 `steps { }`；每条语句一行，块配对。
- 动作头后有 `effect {` / `cost {` / `chain 卡名 {`，不是 `activate X {`。
- 卡名相关字符串：优先 `card_id`；用卡名时特殊字符加双引号。
- 每个 `activate/summon/spsummon` 都写到结算完成（或实际引入未知后在产生未知的行动 `effect {}` 内最后一行写 `return unknown`）。
- 结算提示步骤（select_card/effect_yes/effect_no/option/position/place/announce）都在动作/chain 的 `cost {}`/`effect {}` 内（含块内 if/while/branch），没有裸写顶层/phase 直接层；`return unknown` 同样在 effect{}/cost{} 内最后一行。
- 提示步骤是 op 名（`effect_yes`/`effect_no`/`option`/`position`/`place`），不是 prompt 名（`auto {}` 已移除）。
- 单卡糖：`select_card 灰流丽` / `select_card 76072561` / `names=灰流丽` / `chain names=单卡` / `when` 名字条件单卡都可省列表；**多卡仍必须 `[..]`**（canonical/输出一律列表）。
- 同名多张有 `card_id` 或 `zone`/`index`。
