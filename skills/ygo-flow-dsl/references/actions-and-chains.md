<!-- SPDX-License-Identifier: MIT -->
# actions-and-chains — 动作块、连锁、对手响应与阶段推进

> 本册是 `ygo-flow-dsl` 的动作/连锁分册（load_skill id `ygo-flow-dsl-actions`）。语法总表见 `syntax-core.md`；真实排错见 `troubleshooting.md`。样例均由 `the maintainers example verifier` 离线 compile 验证。

## 1. 动作组的写法
每个动作 = **头部一行** + 可选同级块（`cost { }` / `chain 卡名 { }` / `effect { }`）+ 平级 `place`。**块名不改变执行语义**：解析后按书写顺序压平成该动作的 follow，从上到下就是实际提示顺序。

- 头部：`activate 63166095`、`summon 26077387`、`spsummon 90673288`、`set_monster`/`set_spell 98338152`、`reposition`。卡指称优先 `card_id`（动作头可直接写整数，见 syntax 册）。
- 结算选择写 `effect { ... }`；**不能写 `activate X {`**（`text_bad_positional`）。
- 含决策步骤的块必须写出；只有全自动（没有提示需要你回答）的块可省略。`auto { }` 能覆盖的提示可以省略步骤，但仍受真实 dryrun 的逐行动结算检查约束。
- `place` 是平级语句，可写在 header 后、cost/chain/effect 之间或之后，按书写顺序加入 follow；`place` 省略时进入默认决策链（经验默认 > 机械首个合法）。

### 1.0 作用域规则（2027-01-01 用户裁定，先看）
- 结算提示步骤 `select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 只能写在动作/chain 的 `cost {}` / `effect {}` 内，或这些块内的 if/while/branch；**不能写在顶层语句序列或 phase 块直接层**（报 `text_scope_violation`，带 1-based 行号）。控制流不创造作用域：顶层 `if { select_card ... }` 同样被拒。
- `return unknown` 同规则：写在产生未知的 `effect {}`（或 `cost {}`）内最后一行；顶层/phase 直接层/chain 直接层/动作头外报 `text_scope_violation`。
- 顶层合法：动作 op、`chain`/`chain_pass`（打开连锁响应窗口的动作）、`if/while/branch`（其内只能写动作/控制流/assert 等，不能裸写提示步骤）、`assert`、`phase`、`end` 等。
- 效果结算中断后的续写必须保骨架：`activate X` 换行 `effect { resume 换行 select_card ... }`，或动态 entry；文件头裸 `select_card` 报 `text_scope_violation`（见 resume 册 §2.3）。

### 1.1 先看一条真实风格的最小完整动作（card_id 版）

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
}

activate 63166095                        # 闪刀起动-交闪
effect {
  select_card card_id=9726840 count=1 zone=deck   # 检索 闪刀起动-连刀
}
end
```

`auto.select_card count=min` 会兜住这条线上其余机械 `select_card`（例如 连刀 的送墓/特召选择），所以这份 flow 在真实快照里能结算完；若要指定检索目标，就显式写 `select_card card_id=...`。

## 2. 连锁（`chain`）与结算顺序
`chain 卡名 { ... }` 是**我方连锁**（回答 `select_chain` 窗口的 chain offer）。写在某个动作之后时，它是该动作 follow 里的子步骤；块内写这张连锁卡自己的 `cost {}` / `effect {}` / 嵌套 `chain`。最内层先结算，外层后结算：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
}

activate 63166095                        # 闪刀起动-交闪
chain 9726840 {                          # 连锁 闪刀起动-连刀
  effect {
    select_card card_id=34433770 count=1 zone=field   # 连刀：自己场上一张卡送墓
    select_card card_id=90673288 count=1 zone=extra   # 连刀：从额外卡组特召 闪刀姬-雫空
  }
}
effect {
  select_card card_id=9726840 count=1 zone=deck       # 交闪：检索连刀（连刀结算之后）
}
end
```

读法：CL2 连刀先结算（选送墓卡 → 选额外特召），再 CL1 交闪结算（检索）。如果你删掉 `chain` 行，这个窗口就会走机械 pass/forced-first，不会自动替你连锁（没有任何默认连锁注入）。

### 2.1 `chain` 块里能写什么（硬规则）
只允许：`cost { ... }`、嵌套的 `chain ... { ... }` / `opp chain ... { ... }`、`pass`、`effect { ... }`、平级 `place`、`resume`；`return unknown` 写在产生未知的 `effect {}` 最后一行（不能裸写在 chain 直接层/文件顶层/phase 直接层：`text_scope_violation`）。

- 提示步骤（`option` / `select_card` / `effect_yes` / `effect_no` / `position` 等）**不能裸写在 chain 块内**，必须包进 `effect {}`（cost 步骤进 `cost {}`）。
- 反例：`chain 灰流丽 { option 0 }` → `chain_unsupported_stmt`（提示“提示步骤请写 effect { … }”）。正例：`chain 灰流丽 { effect { option 0 } }`。
- 子块顺序：`cost` → `chain`/`opp chain` → `pass` → `effect`；乱序报 `chain_stmt_out_of_order`。
- 只有真的缺 `}` 才报 `text_unbalanced`；编译器**不会自动补 `}`**。

### 2.2 显式 `chain_pass` / `pass`
- `chain_pass`（顶层或 follow 内）回答 select_chain 的 `no`：**明确不连锁**。`any_forced` 时非法。
- 在 `chain` 块内写 `pass` 等价于这一层的 chain_pass。
- 对方回合的 `select_chain` 窗口，如果你不打算交任何卡，就写只含 `chain_pass` 的短 flow；不要用空 flow/裸 choice 糊过去。

<!-- dsl-example: {"opponent_response": true} -->
```flow
# 对方回合·明确不连锁（仅 opponent_response 调用合法）
chain_pass
```

## 3. 对方动作假设 `opp` / scope / 红标记双语义
- 写法：`opp chain 灰流丽 { ... }`、`opp activate 63166095 { ... }`、`opp phase Battle { ... }`。`opp` 只能加在动作头前。
- 语义：编译成 `scope` + `opponent match` + `opponent plan`。**dryrun** 用合法 offers 驱动对手执行匹配动作；**运行期**只匹配真实对手动作、只执行 scope 内我方步骤，不执行对手动作。
- 对手块里的 `cost {}` / `effect {}` 是**假设/叙事**（`opponent_plan`），不强制、运行期不执行；`on_mismatch` 默认 `skip`（跳到 scope 后），写 `interrupt` 则交 LLM 重规划。
- 对手块内**未加 `opp` 的 `chain`** 才是我方可执行应对。例如在对手 `opp chain 灰流丽` 里再写一个我方 `chain 9726840 { ... }`。
- 不猜对手就在产生未知的动作 `effect {}` 内最后一行写 `return unknown`，或把 scope 写清：`opp chain 灰流丽 on_mismatch=interrupt { ... }`（**不要写方括号**，`on_mismatch=...` 是真实字段语法）。
- 文本里 `opp chain/activate/...` 后必须有 `{ ... }` 块；`opp phase` 的 `on_mismatch` 写在阶段名后：`opp phase Battle on_mismatch=interrupt { ... }`。`on_mismatch` 只用于 opp（我方 `phase` 写它会报错）。

<!-- dsl-example: {} -->
```flow
# 预期对手用 灰流丽 连锁我的 交闪；命中后我继续检索
activate 63166095                        # 闪刀起动-交闪
opp chain 灰流丽 {
  effect { }
}
effect {
  select_card card_id=9726840 count=1 zone=deck
}
end
```

我方也可以在被假设的对手动作之后写自己的响应（`chain` 不加 `opp`）：

<!-- dsl-example: {} -->
```flow
activate 63166095                        # 闪刀起动-交闪
opp chain 灰流丽 {
  chain 9726840 {                        # 我方对 灰流丽 的连锁响应
    effect {
      select_card card_id=34433770 count=1 zone=field
      select_card card_id=90673288 count=1 zone=extra
    }
  }
  effect { }
}
effect { select_card card_id=9726840 count=1 zone=deck }
end
```

## 4. 对手回合响应 flow（`opponent_response`，2027-01-01 裁定）
对方回合真正问到 LLM 的窗口必须用 flow 表达：要交的卡写 `chain 卡名 { effect { ... } }`（多层连锁就写多个 `chain` 块），或者 `chain_pass` 明确不交。flow 写了的层依次执行；没写的后续层自动机械 pass；flow 打完即止。对方回合的 flow **不要写己方回合动作**。编译/提交时这个模式会传 `opponent_response=True`，所以顶层 `chain 卡名` / `chain_pass` 是合法的（己方回合的 `single_step_flow` 规则不变）。

<!-- dsl-example: {"opponent_response": true} -->
```flow
# 对方回合：交 灰流丽 无效当前效果（card_id 优先）
chain 14558127 {                         # 灰流丽
  effect { }
}
```

多层连锁（同一连锁栈依次询问）：

<!-- dsl-example: {"opponent_response": true} -->
```flow
# 对方回合：先交 灰流丽，再交 增殖的G（按窗口顺序写）
chain 14558127 {                         # 灰流丽
  effect { }
}
chain 23434538 {                         # 增殖的G
  effect { }
}
```

## 5. 战斗与阶段推进
- `battle`（select_idle→战斗）、`attack <卡|any> prefer=max_atk|min_atk|first [direct_only]`（select_battle）、`end_battle`（select_battle→结束战斗阶段）、`mp2`（select_battle→Main2）、`end`（select_idle→结束回合）。
- `attack any` 可省略具体卡；建议写 `prefer` 让排序确定。`attack 26077387 prefer=max_atk` 是 card_id 形式。
- `phase <name> { ... }` 是执行锚点（不消耗 prompt）；详细语义与 `opp phase` 见 `control-flow.md`。

<!-- dsl-example: {} -->
```flow
# 召唤、攻击、Main2、结束
summon 26077387                          # 闪刀姬-零衣
battle
attack 26077387 prefer=max_atk
mp2
end
```

## 6. 逐行动最小结算（最容易被 dryrun 打回的一点）
- `activate` / `summon` / `spsummon` 三个动作都必须各自推进到**该行动结算完成**：触发效果决策（`select_effect_yn`/`select_yesno`/`select_option`/`select_card` 等）+ 对方响应链 + 连锁清空（引擎回到 `select_idle`/`select_battle`/`duel_end`）。
- 静态层：缺 follow/auto 覆盖会报 `resolution_incomplete`；整份 flow 没有动作 op 会报 `single_step_flow`。
- 真实引擎（dryrun/compile 有快照时）：任一行动停在结算提示且**未引入未知** → 对该行动报 `resolution_incomplete`（带行号/`action_index`/`prompt`）。`resolution_fallback` 只是声明，不能替代真实推进。
- **合法未知截断**：行动中已实际引入未知（抽卡身份 / 对方隐藏选择）且该操作已完成，可以在该行动剩余结算前结束；`return unknown` 写在产生未知的 `effect {}` 内作最后一条语句，compile 会带 `pending_resolution`/`continuation_required`。运行期未知变已知后，在下一个结算提示会给一次 `flow_continue` 续写机会。没有单独的 cut/exit op。
- **反例**：`summon 26077387` 后直接结束 → 召唤成功时点如果有触发效果（如 `select_effect_yn`），dryrun 会停在结算提示并报 `resolution_incomplete`。补 `effect_yes`/`effect_no` 及后续选择，或让 `auto` 实际覆盖。
- 每个动作的结算提示序列可用 `flow_tool card_info` 的契约摘要查看（契约是辅助，真实 dryrun 才是权威）。

## 7. `cost {}` 与提示顺序（容易误解）
`cost {}` 在语法上永远排在 `chain`/`effect` 之前，解析后按书写顺序压平。**块名只是书写槽，不改变顺序**。若某张卡的实际提示顺序是 target（效果对象）先、cost（墓地除外魔法）后，那么把两步都按真实顺序写进触发它的动作的 `effect {}`（结算提示步骤不能裸写在顶层），不要硬塞进 `cost {}` 导致顺序颠倒。例（闪刀姬-阿泽莉娅 98462037 的契约：target select_card → cost select_card grave）：

<!-- dsl-example: {} -->
```flow
# 阿泽莉娅：先选双方场上一张卡（效果对象），再从墓地除外一张魔法（cost）
activate 98462037                        # 闪刀姬-阿泽莉娅
effect {
  select_card card_id=9726840 count=1 zone=field    # target（示例值；按当前场面选）
  select_card card_id=63166095 count=1 zone=grave   # cost：墓地魔法除外
}
end
```

如果卡的实际提示确实是 cost 在先，则写 `cost { ... }` 再 `effect { ... }`。不确定时用 `flow_tool dryrun` 看它停在哪一步，再按实际顺序写。

## 8. 常见动作/连锁错误速记
| 现象 | 原因 | 修法 |
| --- | --- | --- |
| `text_bad_positional`，片段 `activate X {` | 动作头直接跟 `{` | `activate X` 换行 `effect { ... }` |
| `chain_unsupported_stmt` | chain 块级写了提示步骤 | 包进 `effect {}`；cost 进 `cost {}` |
| `unknown_op`，片段 `select_effect_yn yes=true` | 把 prompt 名当 op | 步骤写 `effect_yes`；默认应答写 `auto { select_effect_yn yes=true }` |
| `step_no_legal_mapping`，step 是 `chain X` | 当前连锁窗口没有这张卡的 chain offer，或 `any_forced` 禁止 pass | 看真实 offers；换当前窗口能交的卡（用 `card_id`），或 `chain_pass`（仅非 any_forced） |
| `resolution_incomplete`「第 N 个行动未结算完成」 | 只写了动作头/前半段 | 在对应 `effect {}` 或后续补完该行动的结算提示；或 `auto` 覆盖 |
| `prompt_mismatch`「next step is for select_card, current prompt is select_idle」 | 上一个动作已结算完，多写了一步 | 把多出的步骤移进上一动作的 `effect {}`，或删除 |
