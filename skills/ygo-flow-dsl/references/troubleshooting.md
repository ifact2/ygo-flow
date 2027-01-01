<!-- SPDX-License-Identifier: MIT -->
# troubleshooting — r9–r12 真实错误 → 根因 → 修正后可编译正文

> 本册是 `ygo-flow-dsl` 的排错分册（load_skill id `ygo-flow-dsl-troubleshooting`）。案例取自 r9–r12 的 events/沙箱（the private reference records；取证副本 the private reference records、`r{9,10,11,12}-flowwork/`）。每个 `flow` 样例由 `the maintainers example verifier` 离线 compile 验证；`flow-bad` 样例断言必须报出指定错误码。

## 按行号定位修改（2027-01-01 起：运行期/推演期错误也带文本行号）

**规则**：parse/compile/validate 错误、`flow_tool compile/dryrun` 结果，以及**运行期中断**（`prompt_mismatch` / `step_no_legal_mapping` / `resolution_incomplete` / `phase_anchor_not_matched` / `opponent_scope_not_matched` / `step_precondition_false` / `prompt_only_mismatch` / `assert_failed` / `flow_blocked_bailout` 等）统一给出 `第 N 行第 M 列（path）｜ 片段: <该行文本>`（结构化字段 `line`/`column`/`snippet`/`path`；`flow_interrupt` 事件也带这些字段）。多步错误每条各自带行号；`resolution_incomplete` 若是“步骤已用尽但动作未结算”，指向仍在飞行的动作那一步；动态 `resume:true + entry` 的续写错误用 path_map_rev 映射回**模板文件**的行号。JSON 内联提交、没有源文本的 flow 只能给 canonical `path`/`step` 兜底（此时应改用 `.flow` 文本文件）。

**收到行号后怎么做**：
1. 先 `flow_tool read` 该文件（或使用已展示在上下文里的文件内容），定位第 N 行附近 2–3 行，确认该语句属于哪个动作的 `effect{}`、当前真实 prompt/offers 是什么。
2. **只改出错的那一行/该步骤（及其紧邻的 follow/effect 块）**：该移进 `effect{}` 的移进去，该删的删，该换卡/换 `zone` 的改参数；不要凭 `step` 序号或 JSON path 猜位置，也不要整文件重写/重建。
3. 若错误指向 `effect{}` 里的某个 `select_card`/`option`，但当前 prompt 已经变成 `select_idle`，说明该结算步骤多余或时机不对：按行删掉，或移回上一个动作的 `effect{}`，不要继续加步骤。
4. 改完立即 `flow_tool compile`（有真实快照时会自动 dryrun）；错误行号变了就按新行号重新 read 再改。多步错误（例如 dryrun 报多个 action 未结算）逐条按各自行号处理，全部修完再提交。
5. r13 教训：sky-20 在 18:28:16 `prompt_mismatch` 只拿到 `step` JSON，没有行号，模型花了 18:29:30–18:30:35 约 138s 读取/推断到底是多步 effect 里的哪一行，随后整份重写；现在事件/提示会直接标 `第 20 行（steps[2].follow[1].op）｜ 片段: select_card 63166095 count=1 zone=grave` 之类的精确位置。

## 案例 0.2（2027-01-01）效果特召旧平铺 / 宏未验证
**报错**：`spsummon_legacy_flat_rejected`（带 `line`/`column`/`snippet`/`suggestion`；`legacy_code=spsummon_effect_required`）或 `spsummon_effect_unverified`。
- 旧平铺：在 `activate X` / `chain X` 的 `effect{}` 里直接写了被效果特召卡的目标 `select_card`、`place`，随后又写 `effect_yes`/`effect_no`/`chain A`（被召唤卡的登场触发窗口）——且契约/引擎证明该特召可被宏表达。authoring 源码/工作 flow 一律硬拒；canonical 库 JSON 与 `library:` 资产不拒；多目标/同时触发其他卡/对手选择等宏不可表达的通用写法也不拒。
- **修法**：按 `suggestion` 把被召唤卡的登场触发步骤收进宏，特召源自己的步骤（送墓/检索/选卡）留在宏外：
```flow
activate 闪刀姬-零衣
effect {
  spsummon_effect 76072561 {
    place zone=monster column=5
    chain 76072561 { effect { select_card [闪刀起动-交闪] } }
  }
}
```
（不发动可选登场诱发写 `spsummon_effect 76072561 { }` / `{ pass }`。）
- **未验证**：`spsummon_effect_unverified` 表示当前 compile/dryrun 没有当前快照/真实引擎（只有静态预览，warning `spsummon_effect_static_preview`）。先用有当前对局快照的 `flow_tool compile`/`dryrun`（或 `flow_file` 提交时控制器会重新编译展开）；拿不到快照就改用显式 `select_card`/`place`/`effect_*`/`chain` 写法。`spsummon_effect_ambiguous` 表示多个展开候选都被引擎接受但作答不同 → 显式写 `effect_yes`/`effect_no` 或删掉冲突的 `auto` 映射。
- **块内归属错误**：`spsummon_effect_scope_violation` 表示块内写了别的卡/外层特召源的步骤（块顶只允许 place/pass/effect_*/chain <被召唤卡>；结算步骤进 chain 的 effect{}）；`spsummon_effect_target_not_offered` 表示当前 select_card prompt 上没有这张卡的合法 offer（确认卡在额外/手牌/卡组/墓地且可被该效果特殊召唤；若它是特召源自己的其他选卡，写在宏之前）。
## 案例 0.1（r13，2027-01-01）连刀契约曾平铺 4 个 select_card 且缺 select_place → 反复 prompt_mismatch / 猜 place

**观战现场（r13 `s1-1382fc9-20270101-r13`，sky-12 `s-20270101-182624-9163`）**：
- 18:28:52 首次写 `t1x.flow`，把连刀写成 `select_card 衍生物 → select_card 零露 → select_card 检索`（3 次）+ 没写 place；18:28:54 compile `prompt_mismatch`（第 3 个 select 实际是零露的诱发检索，不该塞进连刀 effect）。
- 18:29:17 改成 `effect_yes + select_card` 仍在连刀 effect 内 → 18:29:18 `text_scope_violation`（effect_yes 写在顶层），18:29:23 `prompt_mismatch`（当前 select_idle）。
- 18:29:53 又写 3 个 select_card → 18:29:54 `prompt_mismatch`。
- 18:30:30 去掉第 3 个 select_card，保留 2 个 select_card、仍未写 place → dryrun 18:30:31 `ok:true` 但警告 `mechanic_auto_default select_place`（引擎确实问了落位，只由默认链自动回答）。
- 18:30:37/18:30:50/18:30:54 加了 `place zone=monster column=5`，但把零露检索塞回连刀 effect → 18:30:57 `prompt_mismatch`；18:31:04/18:31:08 删掉多余 select 后 18:31:12 才提交成功。
- 这段 authoring（18:28:35–18:31:12，140s）共 19 次 llm_call / LLM 时长约 166.5s；该决策 usage 累计 prompt 770,428 tokens、completion 22,781 tokens；10 次 flow_write、6 次 compile/dryrun（5 次失败：1 compile + 4 dryrun；1 次带隐式 place warning 通过）。
- sky-20 同轮也有同型错误：先写 3 个 select_card 塞进连刀 effect，18:28:16 `prompt_mismatch` 中断；18:29:30–18:30:35 重新规划（6 次 llm_call / 138s）才删掉多余 select。

**根因（契约三缺陷）**：① Lua if/elseif/elseif 三个互斥分支被平铺进 prompts[]，summary 写「select_card×4」，模型照抄成 4/3 个 select_card；② `Duel.SpecialSummon(...,0x60)` 的隐式 `select_place` 完全没写进契约，模型只能从 dryrun warning 猜；③ 分支条件（tg2/tg3/tg4）不可读。

**修复**：提取器现在给每个 prompt 标 branch/branch_path/branch_condition（连刀：if#1 `tg2 非空`、elseif#2 `tg3 存在且非空`、elseif#3 `tg4 存在且非空`），summary 写「正常路径会问 select_card、select_card、select_place(隐式，可能)；分支变体…」，并在 `Duel.SpecialSummon` 位置插入 `select_place implicit=true` 提示；card_contracts 注入行显示 `问 select_card→select_card→select_place(隐式)`。

**正确形态（本地真实 dryrun 验证）**：正常路径固定 2 次 select_card + place：

<!-- dsl-example: {} -->
```flow
activate 9726840
effect {
  select_card card_id=34433770 count=1 zone=field
  select_card card_id=76072561 count=1 zone=extra
  place zone=monster column=5
}
end
```

（`place 0` 也可；`zone=extra` 不能落位。若在 交闪→大黄蜂→连刀 的组合里，见 actions-and-chains §1.2 的完整快照验证样例。）


## 案例 0（r12，2027-01-01 已支持单卡糖）`select_card 卡名` / `select_card 76072561` → 旧版 `text_bad_positional`
**原始输出**（r12 观战，模型写成不带列表的单卡位置参数）：
```text
[text_bad_positional]: select_card 的位置参数类型不对：'灰流丽' ｜ 片段: select_card 灰流丽
```
**根因**：旧解析器只接受 `select_card [names]` 列表；模型写了 `select_card 灰流丽` 或 `select_card 76072561`。**2027-01-01 起支持单卡糖**：凡卡片数组处单张卡可省略列表，`select_card 灰流丽` / `select_card 76072561` 等价于 `select_card [灰流丽]` / `select_card [76072561]`；`select_card names=灰流丽`、`auto { select_card names=灰流丽; select_chain names=76072561 }`、条件 `if you_hand_names_any 灰流丽 { ... }` 同样支持。**多卡/候选优先级仍必须写列表**（`select_card 灰流丽 增殖的G` 仍报 `text_bad_positional`，消息提示写 `select_card [卡A, 卡B]`）；canonical/下游校验/序列化不变（输出规范化为列表），`count`/`zone`/`index`、`select_unselect_card` 映射照旧。

**正例（编译通过）**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card names=灰流丽
  select_chain names=闪刀起动-连刀
}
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


## 案例 1（r11，最高频）`闪刀姬=零露` 裸写 → `text_missing_value` / `text_bad_positional`
**原始输出**（r11 sky-03 事件，`t1final2.flow` / `t1-rozura.flow`，节选）：
```text
第 8 行第 17 列 [text_missing_value]: 第 8 行第 17 列：缺少值（遇到 '='） ｜ 原因: 缺少值（遇到 '='） ｜ 片段: select_card [闪刀姬=零露] count=1 index=0
第 8 行第 26 列 [text_missing_value]: ... 缺少值（遇到 '='） ｜ 片段:   select_chain names=[闪刀姬=零露]
第 12 行第 17 列 [text_bad_positional]: ... 一个步骤最多一个位置参数 ｜ 片段: activate 闪刀姬=零露
```
**根因（重要纠偏）**：`闪刀姬=零露` 就是该卡真名（cards.cdb id 76072561），**不是拼写错误**，不要改成 `闪刀姬-零露`（卡库查无此卡）。文本 DSL 的裸词遇到 `=` 会被当成 `key=value` 分隔符：在 `[...]` / `names=[]` 里报 `text_missing_value`，在动作头后报 `text_bad_positional`。

**修法（2027-01-01 裁定：优先 card_id；`select_card` 已支持整数 names）**：
- **首选**：`select_card [76072561]`、`select_card [76072561, "闪刀姬=零露"]`（整数元素=card_id 匹配，字符串=卡名，可混写、按优先顺序+补足）；`auto` 的 names= 同规则。动作头/普通卡操作直接写裸整数：`activate 76072561`、`summon 76072561`、`chain 76072561 { ... }`、`set_spell 12345`。
- 等价写法：`select_card card_id=76072561 count=1 zone=extra`（不写数组）或引号卡名 `select_card ["闪刀姬=零露"] count=1 zone=extra`。
- 备用卡名：特殊字符必须 JSON 双引号：`activate "闪刀姬=零露"`、`auto { select_chain names=["闪刀姬=零露"] }`。
- 模糊：`name_contains [零露]`（仍会按子串命中；同名多张再 `zone`/`index`）。
- **解析器诊断（2027-01-01）**：`text_missing_value` 现在会直接提示“字符串/卡名含 = 等特殊字符请加双引号，或改用 card_id <数字>”；`text_bad_positional` 对 `activate X {` 提示换行 `effect {`，对裸 `=` 提示加引号/整数 card_id。

**反例（会被拒）**：

<!-- dsl-example: {"expect_error": "text_missing_value"} -->
```flow-bad
activate 9726840
effect {
  select_card card_id=34433770 count=1 zone=field
  select_card [闪刀姬=零露] count=1 zone=extra
}
end
```

**修正后（card_id 优先，编译通过）**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card card_id=34433770 count=1 zone=field   # 闪刀亚式-双纽闪门
  select_card card_id=76072561 count=1 zone=extra   # 闪刀姬=零露
  place zone=monster column=5
}
end
```

**整数 names 写法（2027-01-01 新支持，编译通过；与卡名混写也可）**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card [34433770] count=1 zone=field   # 闪刀亚式-双纽闪门
  select_card [76072561] count=1 zone=extra   # 闪刀姬=零露（整数=card_id）
  place zone=monster column=5
}
end
```

**等价卡名写法（含 `=` 必须引号，编译通过）**：

<!-- dsl-example: {} -->
```flow
activate 9726840
effect {
  select_card ["闪刀亚式-双纽闪门"] count=1 zone=field
  select_card ["闪刀姬=零露"] count=1 zone=extra
  place zone=monster column=5
}
end
```

> 2027-01-01 已落地：parser 的 `text_missing_value`/`text_bad_positional` 对裸 `=`、`activate X {` 给出可直接照做的修法提示；`select_card` 整数 names 也已支持。

## 案例 2（r10）`activate 闪刀姬-零衣 {` → `text_bad_positional`
**原始输出**（r10 sky-12，`v2.flow` 第 12 行）：
```text
第 12 行第 17 列 [text_bad_positional]: 第 12 行第 17 列：一个步骤最多一个位置参数 ｜ 原因: 一个步骤最多一个位置参数 ｜ 片段: activate 闪刀姬-零衣 {
```
**根因**：动作头后直接写 `{`，解析器把它当成第二个位置参数；动作块必须先有关键字 `effect`（或 `cost`/`chain`）。

<!-- dsl-example: {"expect_error": "text_bad_positional"} -->
```flow-bad
summon 26077387
activate 26077387 {
  effect { select_card card_id=63288573 count=1 zone=extra }
}
end
```

**修正后**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
summon 26077387                          # 闪刀姬-零衣
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra index=0 }   # 闪刀姬-燎里
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
end
```

## 案例 3（r10，重复 6 次）`auto { select_position face_up_attack }` → `text_syntax`
**原始输出**（r10 sky-20，`final1.flow` 第 7 行）：
```text
第 7 行第 33 列 [text_syntax]: 第 7 行第 33 列：auto 条目应为 key=value 或 key: value ｜ 片段:   select_position face_up_attack
```
**根因**：`auto` 块里每个条目都必须 `key=value`（或 `key: JSON`），不能把步骤的位置参数写法搬进去。同理 `select_effect_yn no` / `select_yesno yes` 也会报这个错，要写 `no=true` / `yes=true`。

<!-- dsl-example: {"expect_error": "text_syntax"} -->
```flow-bad
auto {
  select_position face_up_attack
}
summon 26077387
end
```

**修正后**：

<!-- dsl-example: {} -->
```flow
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
  select_position position=face_up_attack
}

summon 26077387
end
```

## 案例 4（r11）步骤里写 `select_effect_yn yes=true` → `unknown_op`
**原始输出**（r11 sky-12，`t1-engage.flow` 第 15 行）：
```text
第 15 行第 1 列 (steps[2].op) [unknown_op]: steps[2]: unknown op 'select_effect_yn' ｜ 原因: 未知的 op；只能用 skill 原语表中的 op ｜ 片段: select_effect_yn yes=true
```
**根因**：步骤 op 是 `effect_yes` / `effect_no`；`select_effect_yn` / `select_yesno` 只是 `auto {}` 的键（prompt 名）。同理 `select_option index=0` 当步骤应写 `option 0`。

<!-- dsl-example: {"expect_error": "unknown_op"} -->
```flow-bad
summon 26077387
activate 26077387
effect {
  select_card card_id=63288573 count=1 zone=extra index=0
  select_effect_yn yes=true
}
set_spell 98338152
end
```

**修正后（用 effect_yes 作为步骤，或把 yes 放进 auto）**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
summon 26077387                          # 闪刀姬-零衣
activate 26077387
effect {
  spsummon_effect 63288573 {              # 零衣效果特殊召唤 闪刀姬-燎里
    place zone=monster column=5
    chain 63288573 { effect { select_card card_id=34433770 count=1 zone=grave } }   # 燎里登场检索
  }
}
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card card_id=63288573 count=1 zone=monster index=0 # 连刀：自己场上1张卡送墓（宏外）
  spsummon_effect 8491308 {               # 连刀效果特殊召唤 闪刀姬-飒天
    place zone=monster column=5
  }
}
set_spell 34433770
end
```

## 案例 5（r11，唯一 fallback）`select_unselect_card` 提示 → 直接用 `select_card` 回答（2027-01-01 合并语义）
**历史输出/事件（r11 当时）**：
- r11 sky-12 14:48:59：`prompt=select_unselect_card`，提交 `t1-e.flow` + `resume:true, entry:"spsummon 闪刀姬-雫空"` 后 `flow_entry_unmapped` → `invalid_llm_choice` → fallback；`invalid_retry.reasons=["flow_entry_unmapped","invalid_choice"]`。
- r10 dryrun（`v9.flow`）当时报 `unsupported_prompt`；2027-01-01 起该 prompt 由 `select_card` 步骤覆盖（flow.py/fork dryrun 的映射层，compile/dryrun/运行期三侧同步；不新增 op）。
- 动态 entry 那次 `flow_tool.compile` 是 `ok:true`（entry 后缀 `spsummon` 静态合法），但**当前 prompt 是 `select_unselect_card`，后缀首步 `spsummon` 回答不了它**。
**根因（r11）**：当时 `select_card` 只认 prompt=select_card，`select_unselect_card` 没有映射；r11 的 `t1-e.flow` 把 `select_card [闪刀姬-燎里]` 写在首步（唯一能回答的步骤形状），但 entry 指到了已经执行过的 `spsummon`，后缀首步对不上当前 prompt。
**现在的正确写法（r11 sky-12 场景；协议仍逐 toggle，但 flow 只写一步）**：
- 当前 offers 是 `u:0 闪刀姬-燎里` + `cancel`，params `{min:1,max:1,finishable:false,cancelable:true,selected:0}`。flow 写 `select_card [闪刀姬-燎里] count=1`（或 `card_id=63288573` / `[63288573]` / `index=0`）。
- 运行时（flow.py 与 fork dryrun 同一状态机）按目标卡自动逐个发 toggle：先取消已选多出的 `us:` 卡，再选缺的目标 `u:` 卡；达到 min/max 后若引擎仍询问且 offers 有 `finish` 就自动发 `finish`；若最后一次 toggle 后引擎直接继续（r11 场景 → select_place），该 `select_card` 步骤在同一决策内自动结清。
- 若目标卡不在当前 offers/候选不足、`count` 超出 `[min,max]`、或所选目标已满足但 `finishable=false`（无 finish offer）→ `step_no_legal_mapping` 中断→replan；**不会伪造 finish**。select_unselect_card 的 `finish`/`cancel` 在协议里都是 -1（`prepareResponse(null)`），由 Lua 按选择状态解释。
- **空选择表达**：`select_card count=0`（即使 min>0 也特殊允许）表示不选任何卡发 -1：当前 offers 有 `cancel` 就发 cancel，否则有 `finish` 就发 finish；两者都无则映射失败。
- `select_unselect_card` 是结算提示：`select_card` 步骤必须写进触发它的 `activate`/`spsummon` 的 `effect {}`/后续步骤，不能停在它上面。
- **动态 entry 的首步必须能回答当前 prompt**：当前 prompt 已经是 `select_unselect_card` 时，entry 要指到能回答它的 `select_card` 步骤（如 `entry:"select_card [闪刀姬-燎里]"` 或对应 `path:`），不是指到已经在上一次决策里启动/仍在飞的 `spsummon`；骨架检查只看最内层在飞行动，动作证据来自活动 flow 的 open_actions/当前 chain。

**可编译修正（`select_card` 写进动作 follow；具体目标以真实 offers 为准）**：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
spsummon 90673288                        # 闪刀姬-雫空（额外卡组）
effect {
  select_card [闪刀姬-燎里] count=1      # prompt=select_unselect_card；运行时自动 u:0 toggle→(finish)
  place 0                                # 选完后的落位（按真实 place offers 序号）
}
end
```

**多选示意（`min<max` 写 count；flow 只写一步，运行时自动逐 toggle + 需要时 finish）**：

<!-- dsl-example: {} -->
```flow
activate 9726840
effect {
  select_card [闪刀姬-燎里, 闪刀姬-雫空] count=2
  place zone=monster column=5
}
end
```

**不要写 `select_unselect_card` 作为步骤**（它会 `unknown_op`；该 prompt 由 `select_card` 覆盖）：
```text
activate 9726840
effect { select_unselect_card 闪刀姬-燎里 }
end
```

**反例（r11 的 t1-e.flow——entry 指向 `spsummon`，后缀首步回答不了当前 prompt=select_unselect_card）**：
```text
# t1-e.flow（r11 实际文件；compile ok 但当前 prompt=select_unselect_card 时 flow_entry_unmapped）
select_card [闪刀姬-燎里] count=1
spsummon 闪刀姬-雫空
end
```

## 案例 6（r10）`prompt_mismatch`：上一动作已结算完，却多写了一条 select_card
**原始输出**（r10 sky-12，`v4.flow` dryrun）：
```text
prompt_mismatch: next step is for select_card, current prompt is select_idle  (steps[2], op=select_card)
```
**原计划（节选，静态能过、真实 dryrun 打回）**：
```text
summon 闪刀姬-零衣
activate 闪刀姬-零衣
effect { select_card [闪刀姬-燎里] count=1 zone=extra index=0 }
select_card [闪刀起动-交闪] count=1 zone=grave   # ← 零衣效果已经结束；这一步对不上当前 select_idle
activate 闪刀机-大黄蜂浮游单元
end
```
**根因**：`闪刀姬-零衣` 的效果只问额外卡组的 1 次 `select_card`（见卡牌契约）；多写的 `select_card` 是后面/别的效果的步骤，提前写到了顶层。前一个 action 一旦回到 `select_idle`，下一步只能是 select_idle 能回答的动作或 `end`。

<!-- dsl-example: {} -->
```flow
# 修正：删掉多出的 select_card（燎里的触发选择由 auto.select_card 兜住或按契约另写）
auto {
  select_card count=min
  select_effect_yn yes=true
  select_yesno yes=true
}
summon 26077387
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra index=0 }
set_spell 98338152
set_spell 34433770
end
```

## 案例 7（r10/r11）`step_no_legal_mapping`：`zone=` 过滤掉全部 offers
**原始输出**（r10 sky-20，`p1.flow` 运行期；r11 `t1final.flow` 同型 `zone=field`）：
```text
flow_interrupt reason=step_no_legal_mapping: no legal offer maps to this step  step={op:select_card, names:[闪刀姬-燎里], count:1, zone:monster} prompt=select_card
```
**根因**：`zone=monster`（或 `zone=field`）限定了当前位置，但该时刻的 offers 里 燎里 不在这个区域（例如还在额外卡组/已进墓地），或该 prompt 是连刀的“送墓场上一张卡”而场上那张不是 燎里。`zone` 是当前 offer 的位置，不是“计划里这张卡之后会去哪”。
**修法**：按真实 prompt/offers 写；先用 `flow_tool dryrun` 看停在哪一步、`obs`/卡牌契约看候选区域。`zone=extra` 只用于从额外卡组选卡；落位用 `place`（EMZ：`place zone=monster column=5|6` 或 `place 序号`），别把 `zone=extra` 用在 `place`。

<!-- dsl-example: {} -->
```flow
# 修正方向：选当前真正在区域里的卡（连刀：自己场上一张卡送墓 → 额外卡组特召）
auto {
  select_card count=min
  select_effect_yn yes=true
  select_yesno yes=true
}
activate 9726840                         # 闪刀起动-连刀
effect {
  select_card card_id=34433770 count=1 zone=field   # 自己场上的 双纽闪门（按实际场面）
  select_card card_id=90673288 count=1 zone=extra   # 闪刀姬-雫空
  place zone=monster column=5
}
end
```

如果当前实际是零衣效果，则选额外卡组的 燎里 要写 `zone=extra`（库 t1 的形态），不是 `zone=monster`。

## 案例 8（r10/r11，每轮 7–9 次 warning）`card_ref_ambiguous`
**原始输出**（r10 sky-20 dryrun warning）：
```text
卡指称命中 2 个 offer（需要 1 个）：闪刀起动-连刀(c6)[1]、闪刀起动-连刀(c7)[1]；未写 zone/location 或 index/offer，按 offer 顺序取前 1 个... 同名多张请加 zone=hand/field/grave... 或 index=N（0 基 offer 序号）消歧
```
**根因**：同一张卡（同 card_id）在多个区域/多张 offer 同时命中，没消歧。`card_id` 精确到卡种但**不能**区分两张同名副本；仍需 `zone`/`index`。

<!-- dsl-example: {} -->
```flow
# 修正：先 zone 限定区域，再 index 指定该区域第几张（0 基）
activate 63166095                        # 闪刀起动-交闪
effect {
  select_card card_id=9726840 count=1 zone=deck index=0   # 卡组第 1 张 连刀
}
end
```

`index` 只在需要挑具体副本时用；若只需要任意一张同名卡，`zone` + 名字/卡号即可，但 warning 还在时按提示消歧。运行期同 warning 会发 `flow_card_ref_ambiguous` 事件并取 offer 顺序第一个。

## 案例 9（r11）`phase End { chain 雫空 ... }`：阶段锚点不会创造时点
**原始输出/事件**（r11 sky-20，`final.flow` 第 25 行；静态 warning + 运行期错误）：
```text
flow_compile warnings: flow_after_end: [phase 内条件性步骤] 同一回合 end 之后不会再有你的 select_idle 决策，此步骤无法执行  (line 25, steps[5].steps[0], chain 闪刀姬-雫空)
flow_compile error: step_no_legal_mapping: no legal offer maps to this step: explicit chain step does not map this chain window (line 25, snippet: chain 闪刀姬-雫空 {)
```
**原计划（节选，旧写法；现行语法把 return unknown 放进 effect{}）**：`... set_spell 闪刀起动-连刀` 换行 `end` 换行 `phase End { chain 闪刀姬-雫空 { effect { select_card [...] 换行 return unknown } } }`。
**根因**：`phase End` 只是执行锚点，不是“等到结束阶段就一定能连锁”；`end` 之后当前回合不会再给你 `select_idle`，而且 雫空 的检索/触发不在 End 阶段这个 chain 窗口（卡牌契约会给出真正的时点）。写了一个不会出现的连锁窗口 → `step_no_legal_mapping`。

**修正**：删掉错误的 `phase End` 块；按卡牌契约把触发效果写在它实际结算的 chain/effect 里（或让 auto 覆盖），流程在真实时点结束。

<!-- dsl-example: {} -->
```flow
# 修正方向：不虚构 End 阶段的 雫空 chain；触发效果按实际结算时点写（此处让 auto 覆盖常见结算）
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
}
activate 9726840
effect {
  select_card card_id=34433770 count=1 zone=field
  select_card card_id=90673288 count=1 zone=extra   # 闪刀姬-雫空
  place zone=monster column=5
}
set_spell 98338152
end
```

## 案例 10（r11）动态 entry 两次失败：prompt 对不上 / 卡名拼写（实为裸 `=`）
- 尝试 1（sky-12 14:48:53）：`t1-e.flow` + `resume:true, entry="spsummon 闪刀姬-雫空"`；compile ok、suffix 静态 ok；提交时当前 prompt=select_unselect_card → `flow_entry_unmapped` → fallback（案例 5）。教训：**entry 要指向能回答当前 prompt 的步骤**，compile ok 不等于可安装。
- 尝试 2（sky-03 15:04:28）：`t8.flow` 第 15 行 `select_card [闪刀姬=零露] ...` → `text_missing_value`（案例 1）。教训：**卡名含 `=` 先改 card_id 或加引号**，不要重写整份；`activate`/`select_chain names=` 同理会触发。

## 案例 11（r12，2027-01-01）效果结算中断后续写以 `select_card` 开头 → `text_scope_violation`（「没头没尾」）
**现场（r12 sky-12，session s-20270101-164644-0d35）**：16:47:16 的 flow `phase Draw { chain 绚岚之见神 { effect { option 0 / return unknown } } }` 在见神抽卡后合法未知截断；16:47:51 的 `flow_continue`（结算中断）之后，模型把续写文件写成文件头裸 `select_card`：

<!-- dsl-example: {"expect_error": "text_scope_violation"} -->
```flow-bad
# ygo-flow-text/3.0
select_card [34433770] count=1
activate 63166095
effect { select_card [9726840] count=1 zone=deck }
end
```

当时旧语法以 allow_short 续写放行、dryrun 也能过（16:51:41 `flow_started` source=llm_continue），但观战看到的就是「没头没尾」：文件里没有外层动作/结算作用域。r12 同型还有 sky-03 的 `t1_cont3.flow`（llm_replan@select_card）。

**根因**：`select_card` 是结算提示步骤，只能在触发它的动作的 `effect {}`/`cost {}` 内；旧 allow_short 短续写允许了「只有提示步骤」的顶层文件，把中断动作的结算上下文丢掉了。用户 2027-01-01 裁定：结算提示步骤不允许顶层裸写。随后同日的「禁用手写 resume」裁定进一步关闭了文件内 resume 渠道：**续写只能在提交 JSON 用 `resume:true`+`entry` 动态指定起点**（flow 文件=纯计划模板）；`return unknown` 仍只能写在产生未知的 `effect {}` 内。

**修法（任选其一）**：
1. 动态 entry（唯一续写方式）：对同一模板/库 ref 提交 `resume:true` + `entry`（entry 指向能回答当前 prompt 的步骤；见 resume 册 §3）；模板本身保持纯计划、不写 resume。下例用元数据演示同一个模板动态编译后缀（`dsl-example` 是验证标注，不是 flow 语法）：

<!-- dsl-example: {"resume": true, "entry": "select_card id:34433770", "allow_short": true} -->
```flow
# ygo-flow-text/3.0
phase Draw {
  chain 20508881 {                       # 绚岚之见神（模板正文：纯计划，不写 resume）
    effect {
      option 0
      select_card card_id=34433770 count=1   # 续写：回答当前 select_card prompt
    }
  }
}
```

   对应提交 JSON：`{"flow_file":"library:SkyStriker2026/t1","resume":true,"entry":"select_card id:34433770"}`。
2. 若当前焦点不在中断的动作内（已回到 select_idle 等自由决策点），或当前 prompt 来自 flow 外的新动作（gate-skip/普通单步/WindBot 动作）：写一份新的完整动作计划，或直接按普通单步回答；不要写「只有提示步骤」的文件，也不要给旧动作补 `select_card`。

## 规范级高频错误（不一定来自 r9–r11，但同一类）
### `chain 灰流丽 { option 0 }` → `chain_unsupported_stmt`
chain 块只允许 `cost {}`/`effect {}`/嵌套 `chain`/`pass`/`place`；提示步骤与 `return unknown` 都写进 `effect {}`（return unknown 作最后一行）。不写 `resume`。

<!-- dsl-example: {"expect_error": "chain_unsupported_stmt"} -->
```flow-bad
activate 63166095
chain 9726840 {
  option 0
}
end
```

### 手写 `resume`（裸关键字或 `resume { ... }`）→ `text_resume_dynamic_only`
2027-01-01 用户裁定：手写 resume 渠道已关闭（会把中断点焊死在模板里、无法复用）。flow 文件里任何位置写 resume（顶层/phase/chain/effect 内）都报 `text_resume_dynamic_only`；JSON 的 `resume` 元数据在 compile/install 报 `resume_dynamic_only`；allow_short 续写路径同样拒。续写只在提交 JSON 用 `resume:true` + `entry` 动态指定起点；flow 文件保持纯计划。

<!-- dsl-example: {"expect_error": "text_resume_dynamic_only"} -->
```flow-bad
resume {
  select_card card_id=9726840 count=1
}
```

旧式「effect 内裸 resume 保骨架」同样不再合法（示例见 resume 册 §2）：

<!-- dsl-example: {"expect_error": "text_resume_dynamic_only"} -->
```flow-bad
activate 26077387
effect {
  resume
  select_card card_id=98829635 count=1 zone=hand
}
```

### `auto { ... }` 写在步骤之后 → `text_auto_block_not_leading`（r12 sky-03）
`auto` 是文件前导的机械默认声明，不是步骤；写在任何执行语句之后（或嵌套块内）会报带行号的 `text_auto_block_not_leading`（旧解析器曾误报 `text_bad_json_value`）。把 `auto { ... }` 移到文件最前面即可。

<!-- dsl-example: {"expect_error": "text_auto_block_not_leading"} -->
```flow-bad
activate 63166095
auto { select_card count=min }
```

<!-- dsl-example: {} -->
```flow
auto { select_card count=min }
activate 63166095
effect { select_card [9726840] count=1 zone=deck }
end
```

## 修错的固定顺序
1. 看错误 `code` + `line`/`column`/`snippet`（运行期中断同样有）：`text_*` 是语法/词法（先修这一行）；`unknown_op` 是 op 名/位置；`step_no_legal_mapping`/`prompt_mismatch`/`resolution_incomplete` 是计划与真实 prompt 不符（先 read 报错行上下文，再看 dryrun 停在哪个 prompt、offers 是什么）。
2. 卡指称先换 `card_id`（数字从 observation 的 `id` 取）；还不行再考虑 `zone`/`index`。
3. 改完立即 `flow_tool compile`/`dryrun`；有真实快照时以 `simulation.level=core`/`card_effects_verified` 为准。
4. 不要整份重写来“绕过”错误：先 read 第 N 行上下文，只改报错指出的行/块，保留已验证主干；多步错误逐条按各自行号修。
