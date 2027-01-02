<!-- SPDX-License-Identifier: MIT -->
---
name: ygo-flow-dsl
description: YGO flow 3.0 文本 DSL 书写主册：核心心智模型、最高频书写模式、Top 错误与 references 分册索引。当要写/改/续写 flow 文件、使用 flow_tool write/compile/dryrun、或按编译错误行号修语法时加载。
version: 1.0.0
---

# YGO Flow DSL 3.0（书写主册）

> 单一权威：flow 文本写法以本 skill（本文件 + `references/`）为准。`ygo-flow-authoring` 保留方法论/复盘生命周期/历史说明，与本 skill 冲突处以本 skill 为准；`docs/flow-text-3.0.md` 与 `docs/flow-text-3.0.md` 是实现与契约来源。

> **2027-01-01 破坏性语法更新（最高优先，冲突时以本条为准）**：
> - `phase X` = 瞬时转阶段声明（时间点）；转入后要做的事写成 **phase 之后的平级步骤**。`phase X { ... }` 花括号 = **转入 X 之前的连锁**（只能 chain / chain_pass / opp chain；阶段内行动写平级，否则 `phase_pre_stmt_invalid`）。`phase End` = 进入结束阶段；`end` = 回合真正结束。裸 `end`（前无显式 phase End）= 语法糖 `[phase End, end]`（编译器自动展开）；`end` 不接受花括号。End 阶段行动写平级，最后写 `end`。
> - `auto { }` **已移除**（报 `text_auto_removed`）：机械默认由执行层无条件处理——select_card count=min、select_option index=0、select_position face_up_attack、select_place 首个合法、select_yesno 默认 yes；select_effect_yn 只在无活跃 flow 覆盖时机械默认 yes（活跃 flow 未声明的可选诱发由计划主动答 no）；**没写的 prompt 机械默认能答就答，不能答就中断**。非机械决策必须写显式步骤。
> - `chain 卡名` / `opp chain 卡名` 可**省略花括号**（无块 = 只声明发动，不写显式结算步骤）；`spsummon_effect` 已改名 `spsummon`（effect{} 内 = 效果特召宏；顶层 = select_idle 特召原语；旧名报 `text_legacy_op_name`）。
> - 文档/提示若发现残留旧写法（`auto {}`、`phase X { 行动 }`、`spsummon_effect`），一律以本条为准。**2027-01-02 新增（RFC 20270102-flow-subflow-experience）**：顶层 `def <name> { ... }` 子 flow（单一 phase 内，禁 phase/end）；`call local:<name>`（会话注册表，编译成功即注册）/`call lib:<deck>/<flow_id>/<def_name>`（最新 active 库 def）——复用=引用非复制、主 flow 不可被 call、call 无参数；控制流 `call`=必须（不可行 interrupt）/`try`=可选（跳过+记原因带行号）/`any { call ...; ... }`=挑第一个可行（全不可行 interrupt）/`try any`=可选优先级选择，可行=compile+dryrun 都过（引擎仲裁，编译期+运行期双重探测 ≤8 次/4s）；详见分册 `subflows-and-control.md`。

## 路由
- 前提：无
- 前置技能：无
- 适用：写/改/续写 `ygo-flow-text/3.0` 文本（`.flow`）；用 `flow_tool write/compile/dryrun/install`；从 `card_ref_ambiguous`、`text_*`、`prompt_mismatch` 等编译错误修文件；复盘沉淀 flow。
- 不适用：只做单步 `choice` 的普通决策（不需要本 skill）；宿主策略脚本（exp_script，可选集成）编写见 `ygo-flow-authoring`；规则结算推理见 `ygo-rules-reasoning`。
- 关联：`ygo-flow-authoring`（本 skill 是其语法细节权威；它保留方法论/复盘生命周期）；`ygo-rules-reasoning`（结算顺序/时点）。

## 何时加载本 skill
每次 `flow_authoring` 调用（阶段规划/中断重规划/续写/对方回合响应）都会自动注入本主册。主册只放最高频的心智模型、写法和错误；**不熟的语法/连锁/控制流/续写/资产复用/真实排错**按下方索引用最终 JSON 的 `"load_skill": "<册 id>"` 请求下一轮注入分册正文（flow-required 调用的本次仍须给出合法 `flow_file`，或按既有重试规则处理）。

## 核心心智模型（先记这 10 条）
0. **设计哲学（2027-01-01 用户裁定）**：DSL 用最直观的**游戏规则语义**表述计划（发动什么效果、选什么卡、连锁什么），不关心引擎每一步如何推送（`select_effect_yn` 窗口、`select_place` 询问、`select_unselect_card` 交互态、End 阶段 chain 等由编译器/执行层自动适配）。写游戏规则意图，不写引擎推送步骤。同一张卡多效果写卡文序号：`chain 卡名 effect=N`（N=①②③，编译器按卡契约映射引擎 desc）；没写=不发动（活跃 flow 对未声明的可选 select_effect_yn 主动答 no）；特招宏吸收 yn。
1. **文件 = 裸语句序列，但结算提示步骤有作用域**：直接写 `activate` / `summon` / `if` / `phase` 等；`select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 这类**结算提示步骤只能写在触发它的动作的 `effect {}` / `cost {}` 里**（或这些块内的 if/while/branch），不能写在顶层或 phase 块直接层（报 `text_scope_violation`）。顶层合法的是动作 op、`chain`/`chain_pass`、`if/while/branch`、`assert`、`phase`、`end` 等。不要写 `schema/id/deck/when/require/steps{}`、`repeat`、`note=`（写了带行号报错）。**flow 文件是纯计划模板，不能写 `resume`（手写渠道已停用：文本报 `text_resume_dynamic_only`、JSON 元数据报 `resume_dynamic_only`）；续写只在提交 JSON 用 `resume:true` + `entry` 动态指定起点。** 运行/安装条件归策略脚本；flow 内 `if/while/branch/when` 是执行期分支。
2. **一个动作 = 头部 + 可选 `cost { }` / `chain 卡名 { }` / `effect { }`**：`activate X` 一行；要写结算步骤就另起 `effect { ... }`（**不能**写 `activate X {`）。`summon`/`spsummon`/`set_monster`/`set_spell`/`reposition` 同理。
3. **结算顺序 = 嵌套顺序**：最内层 `chain` 的 `effect` 先结算，外层 `effect` 后；从上到下读就是实际时序。
4. **每个 `activate`/`summon`/`spsummon` 必须写到该行动结算完成**（真实 dryrun 回到 `select_idle/select_battle/duel_end`，或合法未知截断）：把 `select_card`/`option`/`effect_yes`/`position`/`place` 等结算步骤写进对应 `effect`；停在结算提示且未引入未知 → `resolution_incomplete`（带行号）。
5. **只有真正引入未知信息才能提前结束**：`return unknown` 必须写在**产生未知的行动的 `effect {}`（或 `cost {}`）块内最后一行**（顶格写完再 `}`；写在文件顶层/phase 直接层/chain 直接层报 `text_scope_violation`）；在抽卡/对方隐藏选择之后截断，否则会被拒。没有单独的 cut/exit op。
6. **`opp` 标记 = 对手动作假设**：`opp chain 灰流丽 { ... }` / `opp activate ...` 编译成 scope；dryrun 驱动对手、运行期只匹配不执行对手，`on_mismatch` 默认 `skip`。`opp phase Battle { ... }` 匹配对方进入阶段。
7. **资产三句分工**：完全匹配 → 直接 `flow_file:"library:<deck>/<id>"`；同一模板换中断点续用 → 同一 ref + `"resume":true` + `"entry":"<定位器>"`（不复制不改正文；动态 entry 是唯一续写方式）；缺卡/需改 1-2 步 → `flow_tool write` 带 `from_library` 复制副本，最小改动后提交副本。库 flow 是纯模板，正文不写 resume（模板含 resume 元数据会被拒 `resume_dynamic_only`）。
8. **卡指称优先用 `card_id`**（数字密码，用户 2027-01-01 裁定；规避 `=`/空格/引号/同名歧义）：动作头直接写裸整数 `activate 63166095` / `summon 26077387`（= 闪刀起动-交闪 / 闪刀姬-零衣）；`select_card` 可写 `card_id=` 键（`select_card card_id=63288573 count=1 zone=extra index=0`）或数组（`select_card [76072561]`、`select_card [76072561, "闪刀姬=零露"]`；整数=card_id，字符串=卡名，数组是优先顺序+补足）；动态 entry 写 `activate id:63166095`。数字卡号从决策 prompt 的 observation JSON、offers 行和可见卡效文本（现在都带 `id`）、authoring 提示里的卡牌契约 `【卡名】id`、或 `flow_tool card_info` 返回的 `id=` 取。卡名写法是可读性备选，只有含 `=`、空格、ASCII 括号、`#` 等特殊字符时必须加 JSON 双引号（如 `select_card ["闪刀姬=零露"]`）；`select_card` 的 `names=`/单卡糖同样接受整数 card_id。当前 prompt 是 `select_unselect_card` 时**仍写 `select_card`**（如 `select_card [闪刀姬-燎里] count=1` / `select_card card_id=63288573 count=1`）：运行时按目标卡自动逐个 toggle（u:/us:）并在满足 min/max 后 finish；不要写 `select_unselect_card` 步骤（unknown_op）。
9. **单卡糖：凡卡片数组处，单卡可省列表**（2027-01-01 用户裁定）：`select_card 灰流丽` / `select_card 76072561` 等价 `select_card [灰流丽]` / `select_card [76072561]`；`select_card names=灰流丽`、条件 `you_hand_names_any 灰流丽` 同理（解析层展开为单元素数组，canonical/下游校验/序列化不变，输出一律规范列表）。**多卡/候选优先级仍必须写列表** `select_card [卡A, 卡B]`；`select_card 灰流丽 增殖的G` 仍报 `text_bad_positional`。

## 决策上下文（2027-01-02）
每个进 LLM 的决策点提示顶部带【决策上下文】：决策 KIND（phase_plan/llm_replan/llm_continue/opponent_response/结算回答/自由决策）、在飞栈（name+id）、触发卡效果、因果链。**续写/重规划骨架最内层必须等于在飞栈的真实在飞行动**（照 name+id 写，别凭记忆猜卡号）；历史已结算回执不得冒充在飞证据。`phase X { … }` 花括号=转入前连锁，阶段行动写平级。详见 `references/resume-and-entry.md` §3.2/§3.5。

## 最短可编译示例（每行都值得抄）
<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0

summon 26077387                          # 闪刀姬-零衣（card_id 优先）
activate 26077387                        # 闪刀姬-零衣
effect {
  select_card card_id=63288573 count=1 zone=extra index=0   # 闪刀姬-燎里
}
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
end
```

**同卡多效果示例（中龙 91810826；按卡文序号①②③，不按 offer 顺序）**：
<!-- dsl-example: {"cards": [91810826, 23657016, 44508094]} -->
```flow
# ygo-flow-text/3.0
phase Battle
attack 91810826 prefer=max_atk
chain 91810826 effect=2 {                 # 发②：卡组特招（②=effect=2；③=effect=3）
  effect {
    spsummon 23657016 { place zone=monster column=0 }   # 特招宏吸收选卡/yn；块内按登场诱发写 chain 或空块
  }
}
```
- 拒②只连锁③：`chain 91810826 effect=3 { effect { select_card 44508094 count=1 zone=extra } }`（先问②的 yn 时活跃 flow 主动答 no，不消耗③）；②后嵌套③：`chain 91810826 effect=2 { effect { chain 91810826 effect=3 { effect { ... } } ... } }`（内层先结算）。
- 专家层引擎选择器：`desc_contains="desc=1468973218"` 或 `index=N`（0 基 offer 序号）；`option` 只是 select_option 结算参数、不是效果选择器；`effect=N` 契约缺失/冲突→带行号编译错误。

## 最高频书写模式速查
| # | 模式 | 写法 |
| --- | --- | --- |
| 1 | 发动 + 结算选择 | `activate 63166095`（闪刀起动-交闪）换行 `effect { select_card card_id=9726840 count=1 zone=deck }`（闪刀起动-连刀） |
| 2 | 我方连锁（写进 follow） | `activate 63166095` 换行 `chain 9726840 { effect { select_card card_id=34433770 count=1 zone=field` 换行 `select_card card_id=90673288 count=1 zone=extra } }` 换行 `effect { select_card card_id=98338152 count=1 }`（交闪→连刀送墓/特召→抓锚） |
| 3 | 卡指称/消歧 | 首选 `select_card [76072561]` 或 `select_card card_id=76072561 count=1 zone=extra index=1`（闪刀姬=零露；动作头可写裸整数 `activate 76072561`）；**单卡可省列表**：`select_card 76072561` / `select_card 灰流丽` / `select_card names=灰流丽` 等价 `[..]`；**多卡必须列表** `select_card [卡A, 卡B]`；用卡名则特殊字符必须引号：`select_card ["闪刀姬=零露"] ...`；同名多张加 `zone=` 再 `index=`（0 基） |
| 4 | 登场诱发 / 是/否 / 同卡多效果 | 登场诱发写 `chain <被召唤卡> { effect { ... } }`（发动，隐含 yes；特招宏吸收 yn，不写 effect_yes/no）；空块/`pass` = 不发动。同卡多效果写 `chain 卡名 effect=N`（N=卡文序号①②③；中龙 e2=②卡组特招、e3=③战阶二速同调）；活跃 flow 未声明的可选诱发由计划主动答 no（不用写 effect_no）。其它 y/n 窗口才用 `effect_yes`/`effect_no`；没有 `auto {}`；`select_effect_yn`/`select_yesno` 只是引擎 prompt 名，不是可写 op |
| 5 | 默认机械应答 | **无需声明**（`auto {}` 已移除）：执行层机械默认——`select_card` count=min / `select_option` index 0 / `select_position` face_up_attack / `select_place` 首个合法 / `select_yesno` 默认 yes；`select_effect_yn` 只在无活跃 flow 覆盖时默认 yes（活跃 flow 未声明的可选诱发由计划主动答 no）；没写的 prompt 能机械答就答，不能答就中断/replan |
| 6 | 落位 | `place`（首个合法）/ `place 0`（0 基 offer 序号）/ `place zone=spell column=2`；额外怪兽区写 `place zone=monster column=5` 或 `place 2`，**不是** `zone=extra` |
| 7 | 阶段推进 | `battle` → `attack any prefer=max_atk` → `mp2` / `end_battle`；`phase Main1` 是瞬时声明（锚点非安装条件），阶段内行动写平级；`phase X { chain ... }` 仅转入前连锁；`phase End` 进结束阶段，最后写 `end` 真正结束回合 |
| 8 | 执行分支 | `if you_lp >= 5000 { ... } else { ... }`；`while you_hand_count >= 2 max_iters=3 { ... }`；步骤可带 `when <条件>`。只支持只读环境变量 + `and`（无 or/括号/算术）。**2027-01-02**：`def` 子 flow + `call local:/lib:` 复用；`try`/`any`/`try any` 引擎仲裁可选/备选（见 subflows-and-control 分册） |
| 9 | 断言检查点 | `assert label="攻击后对方LP应减少" expect=[{"stat":"opponent_lp_delta","cmp":"lt","value":0}]`；写在行动结算之后 |
| 10 | 显式不连锁/不行动 | `chain_pass`（仅 select_chain 窗口；`any_forced` 时非法）；在 `chain` 块内写 `pass` |
| 11 | `select_unselect_card`（Link 素材/SelectSubGroup） | 用现有 `select_card` 回答：`select_card [闪刀姬-燎里] count=1`（或 `card_id=63288573`）；运行时自动对目标卡逐个 toggle（u:/us:，已选多出的先取消）→ 满足 min/max 后自动 finish。`count` 是目标选中数（省略=min）；`count=0` 表示空选择（cancel if cancelable else finish）；候选不足/条件不满足 → `step_no_legal_mapping`。必须写进触发行动的 follow/后续步骤 |
| 12 | 效果特召 + 被召唤卡登场诱发 | 写 `spsummon <card_id> { place zone=monster column=5 换行 chain <card_id> { effect { ... } } }`（空块=不发动可选诱发）；落位写块内 place，不写 place= 参数；特召源自己的步骤留在宏外；有快照 compile/dryrun 通过才可安装 |

## 效果特召宏 `spsummon`（2027-01-01 用户裁定）
- **何时用**：效果特殊召唤“我知道召哪张卡”（外层 activate/chain 的 effect 里出现 `HINTMSG_SPSUMMON` 目标选择/落位），并且被召唤卡有登场诱发窗口时。语法只能用具体卡：`spsummon <card_id|完整卡名>`（或 `card_id=<整数>` / `card="<卡名>"`）；不写 `place=` 头部参数，落位写块内普通 `place` 步骤。
- **语义**：编译期宏（引擎零改）。编译器把它展开成现有 `select_card` / `place` / `effect_yes` / `effect_no` / `chain` canonical 步骤，由真实引擎在当前快照上引导选择展开（有界：默认 ≤8 次/4s，同快照；dryrun 保守模式，不靠乐观假设）。登场诱发的 DSL 语义是**独立效果发动**：`chain <被召唤卡> { effect { <它自己的结算步骤> } }` = 发动（隐含 yes），空块 `{}`/`pass` = 不发动（隐含 no）。**不要**为它写 `effect_yes`/`effect_no`；`auto {}` 已移除。编译器/执行层按宏意图适配引擎 yn 窗口（chain 对同名卡 yn 答 yes；空块合成 `effect_no`/在 select_chain 窗口 pass；机械默认的无条件 yes 不会让空块被激活）。
- **块体顶层只允许**：`place`（最多一条）、`pass`、`effect_yes`/`effect_no`（旧显式引擎适配写法，仅兼容；新 flow 不要求）、`chain <同一张被召唤卡> { effect { ... } }`；`pass` 不能和 chain/effect_* 同写。块内 chain 的 effect 可以嵌套另一个 `spsummon`。`return unknown` 只能写在 chain 的 effect 里（块的直接层不行）。
- **作用域归属**：宏块只回答“被这张卡的效果特殊召唤的卡的登场触发窗口”；特召源自己的 cost/选卡/其他选择写在外层 effect 的宏之外（宏之前/之后）。块内出现其他卡/外层效果的步骤是编译错误 `spsummon_scope_violation`；同时触发其他卡/多目标/对手选择/泛用任意选卡 → 宏不适用，退回现有显式 `select_card` + `place` + `effect_*`/`chain` 通用写法（**不是**兼容旧写法，是通用路径）。
- **有快照才可安装**：`flow_tool compile` 在当前快照上引擎展开成功才会 `macro_verified=true` 且写入沙箱 `<file>.macro` 证据；无快照只能静态预览（warning `spsummon_static_preview`，`verified=false`）。提交 `flow_file` / `flow_tool install` / 复盘晋升遇到未验证宏会拒：`spsummon_unverified`。
- **旧平铺写法直接拒**：在特召源的 effect 里平铺“被效果特召的卡的 `select_card`/`place`/`effect_yes`/`effect_no`/`chain A`”并且宏可表达（契约/引擎证明确有特召目标 + A 的登场诱发）时，authoring 编译硬拒 `spsummon_legacy_flat_rejected`（错误带行号、片段和改写建议；`legacy_code=spsummon_required`）。canonical 库 JSON/`library:` 资产不拒；多目标/其他卡同时触发/对手选择等宏不可表达情形不拒；无快照时静态契约能证明的也拒。**没有**降级开关（不再有 `YGO_SPSUMMON_REQUIRE_MACRO`）。
- **契约联动**：每张卡的卡牌契约里现在有 `special_summon_target` / `special_summon_place` 与每个效果的 `spsummon` 摘要；`card_info` / 卡组摘要会提示用宏。契约只作 warning（`spsummon_contract_mismatch` / `spsummon_contract_unverified`）；`YGO_SPSUMMON_CONTRACT_STRICT=1` 且 extraction=complete+已校准时“外层效果不特召”才升级为 error。引擎永远权威。
- **可抄示例（连刀→零露）**：
```flow
activate 闪刀起动-交闪
chain 闪刀起动-连刀 {
  effect {
    select_card count=min                       # 连刀自己的选卡：送去墓地的卡（宏外）
    spsummon 76072561 {                  # 连刀效果特殊召唤零露（目标选择被宏吸收）
      place zone=monster column=5              # 落位写块内 place 步骤
      chain 76072561 { effect { select_card [闪刀起动-交闪] } }  # 发动零露登场检索并写结算
    }
  }
}
effect { select_card [闪刀起动-连刀] count=1 }   # 交闪的检索（连刀结算之后）
```
- **不发动可选登场诱发**：`spsummon <被召唤卡> { }`（或 `{ pass }`）——DSL 语义=不发动，编译器内部合成 `select_card` + `effect_no`（引擎适配细节，不用你写）；要发动写 `chain <同一张卡> { effect { ... } }`。若该诱发是强制的则空块不合成拒绝步骤（报 `spsummon_trigger_unanswered`，请在块内写 chain 覆盖其结算）。
- **常见错误码**：`text_spsummon_missing_card`（缺卡指称）、`text_spsummon_card_invalid`（列表/通配/`name_contains=`）、`text_spsummon_place_param_removed`（写了 place= 头部参数）、`text_spsummon_missing_body`、`text_spsummon_scope_denied`（写在顶层/phase 直接层/cost/opp 假设块/宏块直接层）、`text_spsummon_place_duplicate`、`text_spsummon_contradiction`（pass 与 chain/effect_* 同写）、`spsummon_target_not_offered`、`spsummon_unmodeled_prompt`、`spsummon_trigger_unavailable`、`spsummon_trigger_unanswered`、`spsummon_unresolved`、`spsummon_ambiguous`（多个接受候选实际操作序列不同；编译器已自动解决 auto yn 冲突，只有真正语义不同的候选才会报；重写宏或显式写通用步骤）、`spsummon_scope_violation`、`spsummon_unverified`、`spsummon_unexpanded`（内部保护）、`spsummon_legacy_flat_rejected`。

## `end` 与 End 阶段（2027-01-01 用户裁定）
- flow 写了 `end` 且其后无 `chain`/`chain_pass` → 本回合 End 阶段己方发起的 `select_chain`（chain 栈空或全我方卡）机械 pass（强制取首个 forced，不进 LLM）；想在 End 阶段行动就把 `chain`/`chain_pass` 写在 `end` 之后（或 `phase End` 块）；对方触发（`chain_owners` 含 opponent/unknown）不自动 pass。**2027-01-02**：唯一/forced 窗口的 select 步骤可省、写了=断言（select_card 单合法候选 min=max=1/唯一 option/只有 yes 或 no/唯一 position；引擎自动结算、forced、机械、练习层代答都视为已满足，不误中断；多 offer 绝不跳过）；动作步没写 `chain` → 该动作结算期 `select_chain` 机械 pass；同一动作结算期 select_effect_yn 未声明的可选诱发由活跃 flow 主动答 no（plan_effect_no，无 flow 时机械 yes）；同卡多效果用 `chain 卡名 effect=N`（卡文序号①②③，如中龙 `effect=2`/`effect=3`），编译器按契约映射；`desc_contains="desc=<数字>"`/`index=N` 为专家选择器；`option` 不是效果选择器。

## 常见错误 Top 10（错误码 → 原因 → 正确写法）
| # | 错误码 | 原因 | 正确写法 |
| --- | --- | --- | --- |
| 1 | `text_missing_value` / `text_bad_positional` | 卡名/字符串含特殊字符却裸写。卡名真名可能自带 `=`（如 `闪刀姬=零露`，不是拼写错）；裸词遇到 `=`、空格、ASCII 括号、`#` 会被切开 | **首选 card_id**：`select_card [76072561]`、`select_card 76072561`（单卡糖可省列表）、`select_card card_id=76072561 count=1 zone=extra`、`activate 76072561`；新诊断会直接提示“含 = 请加引号或改用 card_id”；用卡名时用 JSON 双引号包起来（`select_card ["闪刀姬=零露"]`、`select_card "闪刀姬=零露"`、`activate "闪刀姬=零露"`）；还可用 `name_contains [零露]`；多卡仍必须 `select_card [卡A, 卡B]` |
| 2 | `text_bad_positional`（`activate X {`） | 动作头后直接跟 `{` 被当成第二个位置参数；动作块必须有关键字 | `activate 闪刀姬-零衣` 换行 `effect { select_card [闪刀姬-燎里] count=1 zone=extra }` |
| 3 | `unknown_op`（`select_effect_yn yes=true` 当步骤） | 把 prompt 名当成 op；步骤 op 是 `effect_yes`/`effect_no`，`select_effect_yn`/`select_yesno` 是引擎 prompt 名（`auto {}` 已移除） | 步骤写 `effect_yes`/`effect_no`；活跃 flow 未声明的可选诱发由计划主动答 no（无需写 effect_no；无 flow 时机械 yes）；特招宏吸收 yn；要显式拒绝写 `effect_no` |
| 4 | `text_auto_removed`（任意 `auto {}`） | `auto` 块已移除（2027-01-01）；机械默认由执行层无条件处理 | 删掉整个 `auto {}` 块；不要再改写/挪位置 |
| 5 | `chain_unsupported_stmt`（`chain X { option 0 }`） | `chain` 块只允许 `cost {}`/`effect {}`/嵌套 `chain`/`pass`/`place`；提示步骤必须包进 `effect {}`，`return unknown` 也写在 `effect {}` 最后一行 | `chain 灰流丽 { effect { option 0 } }`；cost 步骤写 `cost { ... }` |
| 6 | `text_resume_dynamic_only`（flow 文件里写 `resume`）/ `resume_dynamic_only`（JSON `resume` 元数据）/ `entry_*` | 手写 resume 渠道已停用（把中断点焊死在模板里、无法复用）；flow 文件=纯计划模板。续写只能用提交层 `resume:true` + `entry` | flow 文件删掉 resume；提交同一模板/库 ref 时加 `"resume":true,"entry":"<定位器>"`（如 `{"flow_file":"library:<deck>/<id>","resume":true,"entry":"activate 卡名"}`）；`resume:true` 必须带 `entry`，entry 必须指向能回答当前 prompt 的步骤 |
| 7 | `prompt_mismatch` / `step_no_legal_mapping` / `flow_entry_unmapped`（`select_unselect_card`） | 当前 prompt=select_unselect_card 但 flow 下一步不是 `select_card`（例如 entry 指向已经执行过的 `spsummon`，或误写 `select_unselect_card` 步骤会 unknown_op）；或 `select_card` 的目标卡不在当前 offers / 写的 count 超出 [min,max] / finishable=false 却无法满足 min | 用 `select_card [目标卡名或id] count=N` 回答：运行时自动 toggle→finish（不要写 toggle 步骤）；把它写进触发行动的 `effect{}`；entry 指向能回答当前 prompt 的 `select_card` 步骤；候选不足就换目标卡/换线或接受 replan（见排错册案例 5） |
| 8 | `card_ref_ambiguous`（warning） | 同名多张/多区域都命中，未消歧 | 首选 `card_id` 精确指定；同一 card_id 仍有同名多张时加 `zone=hand|deck|monster|spell|grave|extra|banished` 或 `index=N`（0 基，先按选择器+区域过滤后计数）；严格单卡可用 `card 卡名`/`name_contains [..]`（`select_card` 里 `names` 是优先顺序+补足） |
| 9 | `resolution_incomplete` / `single_step_flow` | 行动停在结算提示未覆盖；或整份 flow 没有已承诺动作（只有 prompt 步骤） | 每个 `activate`/`summon`/`spsummon` 写到结算完成：补 `effect_yes`/`select_card`/`option`/`place` 等；至少包含一个 `activate/summon/spsummon/...` 动作；未知截断只能 `return unknown` 且必须实际引入未知 |
| 10 | `text_legacy_directive_in_bare` / `text_removed_op` / `text_removed_field` | 3.0 不再接受顶层声明和旧语法 | 删掉 `schema/id/deck/description/when/require/steps{}`；循环用 `while <cond> max_iters=N`；备注用 `#` 注释；旧 JSON 步骤只在极少数情况用 `raw {...}` 逃生口 |
| 11 | `text_scope_violation`（文件头裸 `select_card` / 顶层 `return unknown`） | 结算提示步骤或 `return unknown` 不在结算作用域内（没有外层动作的 effect{}/cost{}）。效果结算中断后直接从 `select_card` 续写就是这种「没头没尾」文件 | 在触发它的动作 `effect {}` 内写：`activate <卡> 换行 effect { 续写步骤 }`；结算中断续写用动态 entry（同一模板 flow_file + `resume:true` + `entry` 指向能回答当前 prompt 的步骤），**不要**写文件内 resume；`return unknown` 写进产生未知的 `effect {}` 最后一行 |
| 12 | `spsummon_legacy_flat_rejected` / `spsummon_unverified` | 旧平铺写法可被 spsummon 表达（硬拒，无降级开关）；或宏只有静态预览（无当前快照）不能提交/安装 | 按错误 `suggestion` 改写：特召源 effect 里把被召唤卡的登场触发步骤换成 `spsummon <卡号> { place … chain <卡号> { effect { ... } } }`（不发动空块）；当前快照上 compile/dryrun 成功后提交/安装；宏不可表达（多目标/其他卡同时触发/对手选择/泛用选卡）仍写显式 select_card/place/effect_*/chain |

## 提交与修改循环（照做即可）
1. `flow_tool list/read` 看沙箱里已有草稿，优先复用。
2. `flow_tool write` 写 `.flow` 3.0 裸正文（`path` 用沙箱相对路径）。
3. `flow_tool compile` 或 `dryrun`：按错误里的 **1-based 行号**改那几行，不要整份重写；`dryrun` 有真实引擎时才是卡效证据（看 `simulation.level=core` / `card_effects_verified`）。
4. 复测通过后在最终 JSON 给 `{"flow_file":"draft.flow"}`（flow-required 终稿的 `choice` 可省略；写了必须与 flow 入口一致）。
5. 若当前中断点在库模板中间：先 `library_read` 看 `diff`；只换起点 → `resume:true`+`entry`；缺卡/改步骤 → `from_library` 复制副本改 1-2 步后提交副本。
6. **效果结算中断后的续写只能用动态 entry**：不要提交以 `select_card` 开头的新文件，也不要在 flow 文件里写 `resume`（文本/JSON 都会被拒：`text_resume_dynamic_only` / `resume_dynamic_only`）。flow 文件保持纯计划；提交 JSON 用 `{"flow_file":"<同一模板/库 ref>","resume":true,"entry":"<能回答当前 prompt 的步骤选择器>"}`（例：`entry:"select_card id:34433770"` 或动作头 `activate id:63166095`；同名第 N 个加 `#N`，兜底 `path:steps[i].follow[j]`）；`flow_tool compile/dryrun` 可传同样 resume/entry 预演。若当前 prompt 来自 flow 外的新动作（旧计划被 gate-skip/普通单步/WindBot 动作打断）：普通单步回答当前 prompt，或用新 flow/动态 entry 指向新动作。

## references 分册索引
| 分册 | 讲什么 | 何时读 | `load_skill` id |
| --- | --- | --- | --- |
| `references/syntax-core.md` | 完整词法、全部 op/字段表、select_card/place、机械默认、断言谓词、错误码表 | 不熟某个 op/字段，或报 `text_*`/`unknown_op`/`type_error` 时 | `ygo-flow-dsl-syntax` |
| `references/actions-and-chains.md` | 动作块、follow/结算完成、chain/cost/effect、连锁顺序、opp/scope/红标记、attack/battle | 写连锁 combo、发动/召唤后结算、对手响应、阶段推进时 | `ygo-flow-dsl-actions` |
| `references/control-flow.md` | if/while/branch/when、环境变量表、return unknown、assert、phase/opp phase；**2027-01-02 子 flow/控制流另见 `references/subflows-and-control.md`**（def/call local-lib、try/any/try any、经验生成 flow） | 要按场面分支、循环、锚定阶段、写断言、复用子 flow、可选/备选时 | `ygo-flow-dsl-control` / `ygo-flow-dsl-subflows` |
| `references/resume-and-entry.md` | 动态 entry（唯一续写方式）：定位器/骨架/冲突矩阵/可抄示例；手写 resume 已停用及反例 | 续写上一段计划、复用库模板从中间开始、entry 报错时 | `ygo-flow-dsl-resume` |
| `references/asset-reuse.md` | library_list/read/diff、直接 ref、from_library 副本、三句分工决策树 | 想复用留存 flow、部分匹配缺卡、动态 entry 与副本怎么选时 | `ygo-flow-dsl-assets` |
| `references/troubleshooting.md` | r9-r11 真实错误案例：原始输出 → 根因 → 修正后可编译正文（含 `闪刀姬=零露`：首选 `card_id 76072561`，次选引号卡名） | compile/dryrun 报错但不知从哪改时 | `ygo-flow-dsl-troubleshooting` |

## 一句话原则
**写完整动作与结算、提示步骤写进 effect{}/cost{}、按行号改、先编译再提交；卡名有特殊字符就加引号；`select_unselect_card` 提示用 `select_card` 一次性目标选择回答（运行时自动 toggle→finish）；中断续写用动态 entry（`resume:true`+`entry`），flow 文件不写 resume；文件头裸结算步骤不再合法。**
