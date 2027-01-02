<!-- SPDX-License-Identifier: MIT -->
# control-flow — 分支、循环、环境变量、断言与阶段锚定

> 本册是 `ygo-flow-dsl` 的控制流分册（load_skill id `ygo-flow-dsl-control`）。样例由 `scripts/validate_examples.py` 离线 compile 验证。条件只读当前 observation，不是安装条件（安装/运行条件归策略脚本）。
>
> **2027-01-02 新增控制流三原语 `call`/`try`/`any`（+ `try any`）与子 flow `def`**：引擎 dryrun 仲裁可行性（call 必须/try 可选跳过/any 挑第一可行），见分册 `subflows-and-control.md`（load_skill id `ygo-flow-dsl-subflows`）。if 是模型声明条件；try/any 把「能不能做」交给引擎。

## 1. `if` / `else`
文本：`if <条件> { <步骤> } else { <步骤> }`（`else` 可省）。条件在**执行到该步时**求值；`if` 是执行分支，不是安装条件。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
summon 26077387                          # 闪刀姬-零衣
if opponent_monster_count >= 1 {
  battle
  attack 26077387 prefer=max_atk
} else {
  activate 63166095                      # 闪刀起动-交闪
  effect { select_card card_id=9726840 count=1 zone=deck }
}
end
```

## 2. `while`（必须带 `max_iters=N`）
`while <条件> max_iters=N { <步骤> }`；`max_iters` 1..20，防死循环。循环条件在每轮开头求值；不要写 `repeat`（3.0 已移除）。

<!-- dsl-example: {} -->
```flow
# 战斗阶段多次攻击（示意；实际能否攻击由真实 prompt/offers 决定）
summon 26077387
battle
while opponent_monster_count >= 1 max_iters=3 {
  attack 26077387 prefer=max_atk
}
end_battle
end
```

## 3. `branch`（多分支）
`branch { case <条件> { ... } case <条件> { ... } else { ... } }`，按顺序取第一个成立的分支；`else` 可省。`case` 的 `else` 是默认分支。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
branch {
  case you_lp > 5000 {
    battle
  }
  case opponent_monster_count >= 1 {
    battle
  }
  else {
    end
  }
}
end
```

## 4. 步骤级 `when`
任何步骤可带 `when <条件>`（写在行尾）：条件成立才执行；**不成立是 `step_precondition_false` 中断交 replan，不是跳过**（`optional` 也不跳过）。

<!-- dsl-example: {} -->
```flow
activate 63166095                        # 闪刀起动-交闪
effect { select_card card_id=9726840 count=1 zone=deck }
set_spell 98338152 when you_hand_count >= 1
end
```

## 5. 条件语法（只读环境变量；无 or/括号/算术/用户变量）
多个表达式只能用 `and` 连接。`not` 只用于布尔环境变量（`not you_field_empty`）。数值比较支持 `>=`、`<=`、`>`、`<`、`==`（`==` 等价 gte+lte）。

| 写法 | 可用变量 |
| --- | --- |
| 数值比较 | `you_lp`、`opponent_lp`、`you_hand_count`、`opponent_monster_count`、`you_deck_count`、`you_gy_spell_count`、`you_gy_count`、`opponent_gy_count`、`turn` |
| 布尔 | `chain_empty`、`you_field_empty`、`opponent_field_empty`、`you_main_monster_empty`、`opponent_main_monster_empty`、`opponent_wall_monster`、`opponent_nonwall_monster` |
| 回合方 | `turn_player == you` / `turn_player == opponent` |
| 阶段 | `phase in [Main1, Battle]`（阶段名列表） |
| 卡名 | `you_hand_names_any [...]`、`you_hand_names_all [...]`、`you_gy_names_any [...]`、`you_gy_spell_names_any [...]`、`you_extra_names_any [...]`、`you_field_names_any [...]`、`opponent_field_names_any [...]`、`opponent_gy_names_any [...]`；**单卡糖**：只有一张卡时可省列表，如 `you_hand_names_any 灰流丽` 等价 `you_hand_names_any [灰流丽]`（多卡仍必须 `[..]`；条件只按卡名匹配，整数仍报 `text_bad_condition`） |

注意：
- 只有 `>=`/`<=` 的变量写 `==`/`>`/`<` 会按定义推导；`you_gy_count`、`opponent_gy_count` 只支持 `>=`（没有上界）。
- 条件值若是字符串/卡名列表，含特殊字符要按 JSON 引号；卡名列表只按名字匹配（不认 card_id）。
- 未知运行时按安全三值（unknown=false）；dryrun 乐观未知模式会按 true 推演并记 assumptions（不是保证）。

## 6. `return unknown`（唯一提前退出）
- 必须写在**产生未知的行动的 `effect {}`（或 `cost {}`）块内最后一条可执行语句**（含这些块内 if/while/branch 的分支）；写在文件顶层/phase 直接层/chain 直接层/动作头之外会报 `text_scope_violation`。
- 只有该行动/效果结算中**已经实际引入未知信息**（抽卡身份 `drawn_card_identity`、对方隐藏选择 `opponent_unknown_choice`）且该操作已执行，才允许截断；否则停在结算提示会被 dryrun 判 `resolution_incomplete`。
- 没有单独的 cut/exit op；不要为了“先结束看看”乱写 `return unknown`。
- 运行期未知变已知后，会在下一个结算提示提供一次 `flow_continue` 续写机会。

<!-- dsl-example: {} -->
```flow
# 见神抽牌引入未知后，在剩余结算前截断（真实写法需按当前快照/dryrun 验证）
activate 20508881                        # 绚岚之见神
effect {
  option 0
  return unknown
}
```

## 7. `assert` 断言检查点
在关键假设点用真实 dryrun/运行期状态验证：`assert id=... label="..." expect=[谓词, ...]`。`expect` 全部 AND（≤20 条）；失败 `assert_failed` 或中断 replan。

<!-- dsl-example: {} -->
```flow
summon 26077387                          # 闪刀姬-零衣
battle
attack 26077387 prefer=max_atk
assert label="攻击后对方LP应减少" expect=[{"stat":"opponent_lp_delta","cmp":"lt","value":0}]
end_battle
end
```

- 数值：`{"stat":"opponent_lp_delta","cmp":"lt","value":0}`；stat 清单与 `_delta` 见 syntax 册 §7。
- 卡区：`{"side":"opponent","zone":"monster_zones","card_id":9726840,"exists":true}` / `"count":{"cmp":"gte","value":1}`；`card` 卡名 / `name_contains` 可用。
- 组合：`{"all":[...]}` / `{"any":[...]}` / `{"not":{...}}`。
- 攻击后若有 `select_card` 等结算提示，先写 follow/后续步骤（或依赖执行层机械默认）清空它，assert 在提示被回答后才评估；否则可能误报。
- 确定不成立：compile/dryrun `assert_failed`（带行号、期望/实际），按行改计划或前提；**不要删断言掩盖错误**。未知在乐观 dryrun 记为 assumptions（`type=assert_unknown`），运行期按不成立中断。

## 8. 阶段语义 `phase` / `opp phase`（瞬时声明）
- `phase <name>`（name ∈ `Draw` / `Standby` / `Main1` / `Battle` / `Main2` / `End`，大小写不敏感）是**瞬时转阶段声明/时间点，不是容器**：转入后要做的事写成 `phase` 之后的**平级步骤**；`phase X` 无块=只声明转阶段、不做任何事。只能写**顶层语句序列**（不能嵌进 if/while/branch/scope/chain/activate）。
- `phase X { ... }` 花括号 = **转入 X 之前的连锁（pre_steps）**，只能写 `chain` / `chain_pass` / `opp chain`（阶段内行动写平级，否则 `phase_pre_stmt_invalid`；写提示步骤报 `text_scope_violation`）。**若当前已在 X 或已过 X，`phase X { chain … }` 的 pre_steps 窗口已错过（`phase_pre_window_missed`）；阶段内连锁必须写 `phase X` 后平级 `chain 卡名 { … }`**。
- phase 头是**执行锚点，不是安装条件**；执行=等待引擎 `obs.phase` 确认（Draw/Standby/Main1 引擎自动；Battle/Main2/End 在允许的 select_idle/select_battle 用 battle/mp2/end offer 转入）。当前已在 X 直接确认不报错；目标阶段已过报 `phase_already_passed`，不能从此处转入报 `phase_transition_unavailable`；等待期间的中间 select_chain 由机械 pass 处理、flow 保持 active（不会因等待而中断）。
- 已承诺结构：`phase` 之后的平级带卡 `chain 卡名 { ... }`（非 chain_pass）或动作 op（或 pre_steps 里的 chain）才算；只有 `pass`/`chain_pass`/纯提示仍算 trivial → `single_step_flow` 拒绝。非法名 `phase_name_invalid`、非顶层 `phase_not_allowed_here`。
- 锚定内带卡 chain 也按逐行动结算：真实 dryrun 必须证明结算完成或合法未知截断（`return unknown` 写在产生未知的 effect{} 内最后一行）。
- `opp phase <name> on_mismatch=skip|interrupt { ... }`（`on_mismatch` 可省，默认 skip）：同样是瞬时转阶段声明——头确认=对方回合 obs.phase 命中该阶段（不再依赖 `phase_enter` 事件）；花括号=对手进入该阶段前我方的连锁（在之前阶段的 select_chain 窗口执行）；平级步骤=对手进入后我们的行动。dryrun 驱动对方转阶段，运行期只匹配、只执行我方步骤。**不要写方括号**；实际语法就是 `opp phase Battle on_mismatch=interrupt { ... }`。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
phase Draw
chain 20508881 {                       # 绚岚之见神
  effect {
    option 0
    return unknown
  }
}
```

<!-- dsl-example: {"pre_steps": true} -->
```flow
# 对方从主要阶段进入战斗阶段前，我方交 灰流丽（花括号=转入前我方的连锁）
opp phase Battle on_mismatch=interrupt {
  chain 14558127 { }                     # 灰流丽
}
```

- flow 文件不写 `resume`（手写渠道已停用；phase 花括号内也不写）。续写用提交层动态 entry（见 resume 册）。`phase` 头把 `phase <name>` 计入 skeleton。
- `phase` 之后的平级步骤不要写下一回合的动作；`end` 之后同回合不会再回到 select_idle，`flow_after_end` 会报/告警。

## 9. 控制流常见错误
| 错误 | 原因 | 修法 |
| --- | --- | --- |
| `text_bad_condition` | 用了 `or`/括号/未知变量/`not` 用在数值变量 | 拆成多个 `if` 或仅用 `and`；`not` 只用于布尔变量 |
| `text_missing_condition` | `if { ... }` / `while max_iters=...` 缺条件 | 写条件表达式 |
| `while` 缺 `max_iters` | 语法要求安全帽 | 加 `max_iters=N`（1..20） |
| `phase_not_allowed_here` | phase 写在 if/chain 等块内 | 移到顶层语句序列 |
| `phase_pre_stmt_invalid` | `phase X { ... }` 花括号里写了阶段内行动/提示步骤 | 花括号只放转入 X 之前的连锁（chain/chain_pass/opp chain）；阶段内行动写成 `phase X` 之后的平级步骤 |
| `phase_pre_window_missed` | 当前已在 X 或已过 X，`phase X { chain … }` 的 pre_steps 窗口已错过 | 阶段内连锁改写成 `phase X` 后平级 `chain 卡名 { … }`；pre_steps 只用于转入前 |
| `phase_already_passed` / `phase_transition_unavailable` | 目标阶段已过 / 当前不能从此处转入目标阶段 | 按真实 obs.phase 调整阶段顺序；不要跳回已过阶段 |
| `text_scope_violation`（phase 花括号内） | 在 `phase X { ... }` 直接层写提示步骤/return unknown | 提示步骤写进 chain 的 effect{}；阶段内行动写平级 |
| `single_step_flow`（phase 后） | phase 之后只有 pass/chain_pass/纯提示，没有带卡 chain/动作 op | 写平级带卡 `chain` 或动作 op |
| `assert_failed` | 断言与真实状态不符 | 按期望/实际修计划/前提，不要删断言 |
