<!-- SPDX-License-Identifier: MIT -->
# actions-and-chains — 动作块、连锁、对手响应与阶段推进

> 本册是 `ygo-flow-dsl` 的动作/连锁分册（load_skill id `ygo-flow-dsl-actions`）。语法总表见 `syntax-core.md`；真实排错见 `troubleshooting.md`。样例均由 `scripts/validate_examples.py` 离线 compile 验证。

## 1. 动作组的写法
每个动作 = **头部一行** + 可选同级块（`cost { }` / `chain 卡名 { }` / `effect { }`）+ 平级 `place`。**块名不改变执行语义**：解析后按书写顺序压平成该动作的 follow，从上到下就是实际提示顺序。

- 头部：`activate 63166095`、`summon 26077387`、`spsummon 90673288`、`set_monster`/`set_spell 98338152`、`reposition`。卡指称优先 `card_id`（动作头可直接写整数，见 syntax 册）。
- 结算选择写 `effect { ... }`；**不能写 `activate X {`**（`text_bad_positional`）。
- 含决策步骤的块必须写出；只有全自动（没有提示需要你回答）的块可省略。没有显式步骤的结算提示由执行层处理：select_card count=min / option 0 / position face_up_attack / place 首个合法 / select_yesno 默认 yes；**活跃 flow 未声明的可选 select_effect_yn 由计划主动答 no**（没写=不发动，作者不用写 effect_no）；无 flow 覆盖的 yn 才机械默认 yes；答不了就中断/replan。仍受真实 dryrun 的逐行动结算检查约束（`auto {}` 已移除）。
- `place` 是平级语句，可写在 header 后、cost/chain/effect 之间或之后，按书写顺序加入 follow；`place` 省略时进入默认决策链（经验默认 > 机械首个合法）。

### 1.0 作用域规则（2027-01-01 用户裁定，先看）
- 结算提示步骤 `select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 只能写在动作/chain 的 `cost {}` / `effect {}` 内，或这些块内的 if/while/branch；**不能写在顶层语句序列或 phase 块直接层**（报 `text_scope_violation`，带 1-based 行号）。控制流不创造作用域：顶层 `if { select_card ... }` 同样被拒。
- `return unknown` 同规则：写在产生未知的 `effect {}`（或 `cost {}`）内最后一行；顶层/phase 直接层/chain 直接层/动作头外报 `text_scope_violation`。
- 顶层合法：动作 op、`chain`/`chain_pass`（打开连锁响应窗口的动作）、`if/while/branch`（其内只能写动作/控制流/assert 等，不能裸写提示步骤）、`assert`、`phase`、`end` 等。
- 效果结算中断后的续写只能用动态 entry（同一模板 flow_file + `resume:true` + `entry` 指向能回答当前 prompt 的步骤）；flow 文件不写 resume（`text_resume_dynamic_only`），文件头裸 `select_card` 报 `text_scope_violation`（见 resume 册）。

### 1.1 先看一条真实风格的最小完整动作（card_id 版）

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0

activate 63166095                        # 闪刀起动-交闪
effect {
  select_card card_id=9726840 count=1 zone=deck   # 检索 闪刀起动-连刀
}
end
```

执行层机械默认（`select_card count=min`）会兜住这条线上其余机械 `select_card`（例如 连刀 的送墓/特召选择），所以这份 flow 在真实快照里能结算完（无需写 `auto {}`，已移除）；若要指定检索目标，就显式写 `select_card card_id=...`。

### 1.2 特召到额外怪兽区域后引擎会问 `place`（连刀完整样例，真实 dryrun 验证）

**通用规则**：怪兽特召/放置后，引擎可能在结算中额外问 `select_place`（不是 Lua 的 Select 调用；契约里标 `implicit=true`）。**特召到额外怪兽区域（EMZ）/从额外卡组特召时，选完额外卡组怪兽后要写 `place`**（EMZ 两格；主怪兽区普通特召有多个空格时也会问；单一合法位不问）。写法 `place zone=monster column=5|6` 或 `place 0`；`zone=extra` 是额外卡组 64，不能落位。不写 `place` 时默认决策链（经验默认 > mechanic 首个合法位）会回答，dryrun 可能通过但带 `mechanic_auto_default` warning。

**连刀（9726840）正确形态**：正常路径只有 **2 次 `select_card` + 1 次 `place`**：（1）选自己场上 1 张其他卡送去墓地；（2）选额外卡组 1 只「闪刀姬」在额外怪兽区特召；（3）`place` 落位。Lua 是 if/elseif/elseif 三分支（可特召→送墓+特召 / 仅送墓 / 仅送墓），卡牌契约现在为每条分支标注 branch 条件并给出正常路径，不再把 4 个 Select 平铺成「会问 select_card×4」。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
# 起手（真实快照 explicit-sky20-idle）：交闪/强欲壶/抓锚/连刀/零衣
activate 闪刀起动-交闪
effect {
  select_card [闪刀机-大黄蜂浮游单元] count=1 zone=deck
}
activate 闪刀机-大黄蜂浮游单元
activate 闪刀起动-连刀
effect {
  select_card [闪刀姬衍生物] count=1            # ① 送墓场上的衍生物
  select_card [76072561] count=1 zone=extra index=0   # ② 选额外卡组 闪刀姬=零露
  place zone=monster column=5                  # ③ EMZ 落位（推荐显式写；或 place 0）
}
end
```

**验证证据**（离线真实引擎，无 LLM）：在 `a local BYO fixture flowfix/explicit-sky20-idle.json` 快照上 `core_dryrun.check_flow` → `flow_success=True`、`status=opponent_decision`、`errors=[]`、`simulation.level=core`；trace 的 `steps[2].follow[0..2]` 依次是 `select_card`（衍生物）→ `select_card`（76072561）→ `place`（`zone=monster,column=5`）执行成功。只余 大黄蜂 token 的 `select_place` 由默认链回答的 `mechanic_auto_default` warning（若也要显式固定可在 大黄蜂 动作后写 `place`，按实际 offer 的 zone/column）。零衣效果同理：`effect { select_card <额外卡组闪刀姬>; place zone=monster column=5|6 }`。

## 2. 连锁（`chain`）与结算顺序
`chain 卡名 { ... }` 是**我方连锁**（回答 `select_chain` 窗口的 chain offer）。写在某个动作之后时，它是该动作 follow 里的子步骤；块内写这张连锁卡自己的 `cost {}` / `effect {}` / 嵌套 `chain`。最内层先结算，外层后结算：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0

activate 63166095                        # 闪刀起动-交闪
chain 9726840 {                          # 连锁 闪刀起动-连刀
  effect {
    select_card card_id=34433770 count=1 zone=field   # 连刀：自己场上一张卡送墓（特召源自己的步骤，留在宏外）
    spsummon 90673288 {                       # 连刀：效果特殊召唤 闪刀姬-雫空（目标选择由宏吸收）
      place zone=monster column=5                    # 落位写在块内 place 步骤（不是 place= 参数）
    }
  }
}
effect {
  select_card card_id=9726840 count=1 zone=deck       # 交闪：检索连刀（连刀结算之后）
}
end
```

读法：CL2 连刀先结算（选送墓卡 → 选额外特召 → 落位），再 CL1 交闪结算（检索）。如果不写 `place`，落位由默认决策链回答（dryrun 可能通过但带 `mechanic_auto_default` warning）。如果你删掉 `chain` 行，这个窗口就会走机械 pass/forced-first，不会自动替你连锁（没有任何默认连锁注入）。

### 2.1 `chain` 块里能写什么（硬规则）
只允许：`cost { ... }`、嵌套的 `chain ... { ... }` / `opp chain ... { ... }`、`pass`、`effect { ... }`、平级 `place`；`return unknown` 写在产生未知的 `effect {}` 最后一行（不能裸写在 chain 直接层/文件顶层/phase 直接层：`text_scope_violation`）。不写 `resume`（手写渠道已停用）。

- `chain 卡名 { }`（空块）合法且最简：只声明发动、不写显式结算步骤（`effect { }` 可省略，由引擎/默认链处理）；空块不是“不发动”。要声明不发动用 `chain_pass`，或在 `spsummon` 宏里写空块/`pass`/`effect_no`。

- 提示步骤（`option` / `select_card` / `effect_yes` / `effect_no` / `position` 等）**不能裸写在 chain 块内**，必须包进 `effect {}`（cost 步骤进 `cost {}`）。
- 反例：`chain 灰流丽 { option 0 }` → `chain_unsupported_stmt`（提示“提示步骤请写 effect { … }”）。正例：`chain 灰流丽 { effect { option 0 } }`。
- 子块顺序：`cost` → `chain`/`opp chain` → `pass` → `effect`；乱序报 `chain_stmt_out_of_order`。
- 只有真的缺 `}` 才报 `text_unbalanced`；编译器**不会自动补 `}`**。

### 2.1.1 同卡多效果：`chain 卡名 effect=N`（2027-01-02 作者主路径）
`effect=N` 的 N 是**卡文效果序号①②③**（1-based），不是 offer 顺序、不是 `index`、不是 desc。编译器按卡牌契约 `effect_numbers`（Lua `SetDescription(aux.Stringid(code,K))`，K=序号-1 → `desc=code*16+K`）映射到引擎 desc；契约缺失/序号冲突/不存在→带 1-based 行号编译错误（不猜第一个 offer）。`effect=N` 不能与 `desc_contains`/`index`/`offer` 混用；`desc_contains="desc=<数字>"`/`index=N` 保留为专家层引擎选择器；`option` 只是 select_option 参数、不是效果选择器。先 `flow_tool card_info` 查「卡文效果序号」。

中龙 91810826（②=卡组特招、③=战阶二速同调）：
<!-- dsl-example: {"cards": [91810826, 23657016, 44508094]} -->
```flow
# ygo-flow-text/3.0
phase Battle
attack 91810826 prefer=max_atk
chain 91810826 effect=2 {                 # 发②；引擎先问②的 select_effect_yn 时计划答 yes
  effect {
    spsummon 23657016 { place zone=monster column=0 }   # 特招宏吸收目标选择/yn
  }
}
```
- 拒②只连锁③：`chain 91810826 effect=3 { effect { select_card 44508094 count=1 zone=extra } }`——引擎先问②的 `select_effect_yn` 时 plan 主动答 no 且不消耗③的 chain 步；随后 select_chain 按 desc=1468973218 选中③。
- ②后嵌套③：`chain 91810826 effect=2 { effect { chain 91810826 effect=3 { effect { ... } } ... } }`（内层③先结算）。
- 契约：② desc=1468973217（trigger_optional）、③ desc=1468973218（quick_optional）；运行期与侧车 dryrun 同规则（侧车请求副本带 effect_desc/effect_trigger/effect_descs，不改 canonical flow/hash）。
- 宏 `spsummon` 吸收登场诱发的 yn：写了特招=发动（chain），空块/pass=不发动；作者不写 effect_yes/effect_no。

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
opp chain 灰流丽 { }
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
}
effect { select_card card_id=9726840 count=1 zone=deck }
end
```

## 4. 对手回合响应 flow（`opponent_response`，2027-01-01 裁定）
对方回合真正问到 LLM 的窗口必须用 flow 表达：要交的卡写 `chain 卡名 { effect { ... } }`（多层连锁就写多个 `chain` 块），或者 `chain_pass` 明确不交。flow 写了的层依次执行；没写的后续层自动机械 pass；flow 打完即止。对方回合的 flow **不要写己方回合动作**。编译/提交时这个模式会传 `opponent_response=True`，所以顶层 `chain 卡名` / `chain_pass` 是合法的（己方回合的 `single_step_flow` 规则不变）。

<!-- dsl-example: {"opponent_response": true} -->
```flow
# 对方回合：交 灰流丽 无效当前效果（card_id 优先）
chain 14558127 { }                       # 灰流丽
```

多层连锁（同一连锁栈依次询问）：

<!-- dsl-example: {"opponent_response": true} -->
```flow
# 对方回合：先交 灰流丽，再交 增殖的G（按窗口顺序写）
chain 14558127 { }                       # 灰流丽
chain 23434538 { }                       # 增殖的G
```

## 5. 战斗与阶段推进
- `battle`（select_idle→战斗）、`attack <卡|any> prefer=max_atk|min_atk|first [direct_only]`（select_battle）、`end_battle`（select_battle→结束战斗阶段）、`mp2`（select_battle→Main2）、`end`（select_idle→结束回合）。
- `attack any` 可省略具体卡；建议写 `prefer` 让排序确定。`attack 26077387 prefer=max_atk` 是 card_id 形式。
- `phase <name>` 是瞬时转阶段声明（不是容器）：阶段内行动/连锁写平级步骤，`phase X { ... }` 花括号=转入 X 之前的连锁（pre_steps，只写 chain/chain_pass/opp chain）。详细语义与 `opp phase` 见 `control-flow.md`。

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
- 静态层：缺 follow/后续结算覆盖会报 `resolution_incomplete`；整份 flow 没有动作 op 会报 `single_step_flow`。
- 真实引擎（dryrun/compile 有快照时）：任一行动停在结算提示且**未引入未知** → 对该行动报 `resolution_incomplete`（带行号/`action_index`/`prompt`）。`resolution_fallback` 只是声明，不能替代真实推进。
- **合法未知截断**：行动中已实际引入未知（抽卡身份 / 对方隐藏选择）且该操作已完成，可以在该行动剩余结算前结束；`return unknown` 写在产生未知的 `effect {}` 内作最后一条语句，compile 会带 `pending_resolution`/`continuation_required`。运行期未知变已知后，在下一个结算提示会给一次 `flow_continue` 续写机会。没有单独的 cut/exit op。
- **可选触发 vs 想发动**：`summon 26077387` 后直接结束 → 召唤成功时点的可选诱发 `select_effect_yn` 会由活跃 flow 主动答 no（不发动），dryrun 可完成；**想发动**就写 `chain 26077387 effect=N { effect { ... } }` 并覆盖后续选择。若停在非可选/未覆盖的结算提示仍报 `resolution_incomplete`（补后续步骤；`auto {}` 已移除）。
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
| `unknown_op`，片段 `select_effect_yn yes=true` | 把 prompt 名当 op | 步骤写 `effect_yes`/`effect_no`；活跃 flow 未声明的可选诱发由计划主动答 no（无需声明）；无 flow 时机械默认 yes；特招宏吸收 yn |
| `step_no_legal_mapping`，step 是 `chain X` | 当前连锁窗口没有这张卡的 chain offer，或 `any_forced` 禁止 pass | 看真实 offers；换当前窗口能交的卡（用 `card_id`），或 `chain_pass`（仅非 any_forced） |
| `resolution_incomplete`「第 N 个行动未结算完成」 | 只写了动作头/前半段 | 在对应 `effect {}` 或后续补完该行动的结算提示；机械默认能答的提示可依赖执行层默认 |
| `prompt_mismatch`「next step is for select_card, current prompt is select_idle」 | 上一个动作已结算完，多写了一步 | 把多出的步骤移进上一动作的 `effect {}`，或删除 |

## 9. 效果特召宏 `spsummon`（2027-01-01）
`spsummon <整数卡号|完整卡名> { ... }` 写在“触发效果特殊召唤的 `activate`/`chain` 的 `effect{}`”里（也允许其 if/while/branch 子块，或 chain 的 effect 内嵌套）。它是**编译期声明宏**：展开为现有 `select_card`/`place`/`effect_yes`/`effect_no`/`chain`，引擎零改。

- 目标选择被吸收：引擎在当前快照确实问“效果特召目标 select_card”时，编译器合成 `select_card <卡>`；固定对象/单候选无 prompt 时不合成。
- 落位：块内写普通 `place` 步骤（`place zone=monster column=5` / `place 0`）；**没有 `place=` 头部参数**（写了 `text_spsummon_place_param_removed`）。引擎不问落位时忽略并 warning `spsummon_place_unused`；引擎问但声明不合法 → 错误。
- 登场诱发：空块 `{}` / `pass` = 不发动**可选**登场诱发（合成 `effect_no` / `chain_pass`；显式步骤/空块先于机械默认 yn yes，所以能压过默认同意）。要发动写 `chain <同一张被召唤卡> { effect { …它自己的结算步骤… } }`（引擎若问 yn 自动合成 `effect_yes`；若引擎问 select_chain 则合成 chain；若触发自动入链则只保留 effect_yes + 体内步骤）。强制诱发不能拒绝（空块不合成拒绝；其结算没覆盖会报 `spsummon_trigger_unanswered` / `spsummon_trigger_unresolved`）。
- 块内只回答被召唤卡自己的窗口：特召源自己的 cost / 送墓 / 检索等步骤写在宏之外（外层 effect 或 chain effect 里、宏之前）。块顶只允许 `place` / `pass` / `effect_yes` / `effect_no` / `chain <目标卡>`；`chain` 的卡必须等于宏声明的卡（否则 `spsummon_scope_violation`）。嵌套 `spsummon` 只能写在 chain 的 effect 内。
- 同时触发其他卡 / 多目标 / 一次召多张 / 对手选择 / 泛用任意选卡：宏 v1 不适用，继续写显式 `select_card [..] count=N` + `place` + `effect_*/chain`（这是通用路径，不是旧写法兼容）。
- 有界引擎引导：有当前快照时编译器用**同一个快照**逐个候选真实 dryrun（保守模式、最多 8 次/4s，`YGO_SPSUMMON_MAX_EXPANSION_ATTEMPTS`/`YGO_SPSUMMON_EXPANSION_BUDGET_MS`）；多个候选都被接受且实际作答不同 → `spsummon_ambiguous`（写显式 effect_yes/effect_no，或调整 chain/空块消除冲突）。无快照只给静态预览（`spsummon_static_preview`，verified=false），提交/安装报 `spsummon_unverified`。
- 旧平铺写法（特召源 effect 里直接写被召唤卡的目标 select_card/place + effect_*/chain A，且契约或引擎证明宏可表达）在 authoring 源硬拒 `spsummon_legacy_flat_rejected`（错误含行号/片段/`suggestion` 改写；`legacy_code=spsummon_required`）；canonical 库 JSON 与 `library:` 资产不拒；多目标/foreign/对手选择不拒。没有 `YGO_SPSUMMON_REQUIRE_MACRO` 降级开关。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
summon 26077387                        # 闪刀姬-零衣
activate 26077387                      # 零衣效果：从额外卡组效果特殊召唤一只闪刀姬
effect {
  spsummon 76072561 {           # 闪刀姬=零露（card_id 优先）
    place zone=monster column=5
    chain 76072561 { effect { select_card [闪刀起动-交闪] } }   # 发动零露登场检索并写结算
  }
}
end
```

- 不发动可选登场诱发（例如为了保墓地魔法数）：`spsummon 76072561 { }`。
- 常见错误：`text_spsummon_missing_card`、`text_spsummon_card_invalid`、`text_spsummon_scope_denied`、`text_spsummon_place_param_removed`、`text_spsummon_contradiction`（pass 与 chain/effect_* 同写）、`spsummon_target_not_offered`、`spsummon_unmodeled_prompt`、`spsummon_scope_violation`、`spsummon_trigger_unavailable`、`spsummon_unresolved`、`spsummon_ambiguous`、`spsummon_unverified`、`spsummon_legacy_flat_rejected`。

