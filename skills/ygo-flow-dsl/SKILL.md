<!-- SPDX-License-Identifier: MIT -->
---
name: ygo-flow-dsl
description: YGO flow 3.0 文本 DSL 书写主册：核心心智模型、最高频书写模式、Top 错误与 references 分册索引。当要写/改/续写 flow 文件、使用 flow_tool write/compile/dryrun、或按编译错误行号修语法时加载。
version: 1.0.0
---

# YGO Flow DSL 3.0（书写主册）

> 单一权威：flow 文本写法以本 skill（本文件 + `references/`）为准。`ygo-flow-authoring` 保留方法论/复盘生命周期/历史说明，与本 skill 冲突处以本 skill 为准；`docs/flow-text-3.0.md` 与 `docs/flow-text-3.0.md` 是实现与契约来源。

## 路由
- 前提：无
- 前置技能：无
- 适用：写/改/续写 `ygo-flow-text/3.0` 文本（`.flow`）；用 `flow_tool write/compile/dryrun/install`；从 `card_ref_ambiguous`、`text_*`、`prompt_mismatch` 等编译错误修文件；复盘沉淀 flow。
- 不适用：只做单步 `choice` 的普通决策（不需要本 skill）；经验脚本（exp_script）编写见 `ygo-flow-authoring`；规则结算推理见 `ygo-rules-reasoning`。
- 关联：`ygo-flow-authoring`（本 skill 是其语法细节权威；它保留方法论/复盘生命周期）；`ygo-rules-reasoning`（结算顺序/时点）。

## 何时加载本 skill
每次 `flow_authoring` 调用（阶段规划/中断重规划/续写/对方回合响应）都会自动注入本主册。主册只放最高频的心智模型、写法和错误；**不熟的语法/连锁/控制流/续写/资产复用/真实排错**按下方索引用最终 JSON 的 `"load_skill": "<册 id>"` 请求下一轮注入分册正文（flow-required 调用的本次仍须给出合法 `flow_file`，或按既有重试规则处理）。

## 核心心智模型（先记这 10 条）
1. **文件 = 裸语句序列，但结算提示步骤有作用域**：直接写 `activate` / `summon` / `if` / `phase` / `resume` 等；`select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 这类**结算提示步骤只能写在触发它的动作的 `effect {}` / `cost {}` 里**（或这些块内的 if/while/branch），不能写在顶层或 phase 块直接层（报 `text_scope_violation`）。顶层合法的是动作 op、`chain`/`chain_pass`、`if/while/branch`、`assert`、`phase`、`end` 等。不要写 `schema/id/deck/when/require/steps{}`、`repeat`、`note=`（写了带行号报错）。运行/安装条件归经验脚本；flow 内 `if/while/branch/when` 是执行期分支。
2. **一个动作 = 头部 + 可选 `cost { }` / `chain 卡名 { }` / `effect { }`**：`activate X` 一行；要写结算步骤就另起 `effect { ... }`（**不能**写 `activate X {`）。`summon`/`spsummon`/`set_monster`/`set_spell`/`reposition` 同理。
3. **结算顺序 = 嵌套顺序**：最内层 `chain` 的 `effect` 先结算，外层 `effect` 后；从上到下读就是实际时序。
4. **每个 `activate`/`summon`/`spsummon` 必须写到该行动结算完成**（真实 dryrun 回到 `select_idle/select_battle/duel_end`，或合法未知截断）：把 `select_card`/`option`/`effect_yes`/`position`/`place` 等结算步骤写进对应 `effect`；停在结算提示且未引入未知 → `resolution_incomplete`（带行号）。
5. **只有真正引入未知信息才能提前结束**：`return unknown` 必须写在**产生未知的行动的 `effect {}`（或 `cost {}`）块内最后一行**（顶格写完再 `}`；写在文件顶层/phase 直接层/chain 直接层报 `text_scope_violation`）；在抽卡/对方隐藏选择之后截断，否则会被拒。没有单独的 cut/exit op。
6. **`opp` 标记 = 对手动作假设**：`opp chain 灰流丽 { ... }` / `opp activate ...` 编译成 scope；dryrun 驱动对手、运行期只匹配不执行对手，`on_mismatch` 默认 `skip`。`opp phase Battle { ... }` 匹配对方进入阶段。
7. **资产三句分工**：完全匹配 → 直接 `flow_file:"library:<deck>/<id>"`；同一模板换中断点续用 → 同一 ref + `"resume":true` + `"entry":"<定位器>"`（不复制不改正文）；缺卡/需改 1-2 步 → `flow_tool write` 带 `from_library` 复制副本，最小改动后提交副本。库 flow 是纯模板，正文不写 resume。
8. **卡指称优先用 `card_id`**（数字密码，用户 2027-01-01 裁定；规避 `=`/空格/引号/同名歧义）：动作头直接写裸整数 `activate 63166095` / `summon 26077387`（= 闪刀起动-交闪 / 闪刀姬-零衣）；`select_card` 可写 `card_id=` 键（`select_card card_id=63288573 count=1 zone=extra index=0`）或数组（`select_card [76072561]`、`select_card [76072561, "闪刀姬=零露"]`；整数=card_id，字符串=卡名，数组是优先顺序+补足）；动态 entry 写 `activate id:63166095`。数字卡号从决策 prompt 的 observation JSON、offers 行和可见卡效文本（现在都带 `id`）、authoring 提示里的卡牌契约 `【卡名】id`、或 `flow_tool card_info` 返回的 `id=` 取。卡名写法是可读性备选，只有含 `=`、空格、ASCII 括号、`#` 等特殊字符时必须加 JSON 双引号（如 `select_card ["闪刀姬=零露"]`）；`auto` 的 `names=` 同样接受整数 card_id。当前 prompt 是 `select_unselect_card` 时**仍写 `select_card`**（如 `select_card [闪刀姬-燎里] count=1` / `select_card card_id=63288573 count=1`）：运行时按目标卡自动逐个 toggle（u:/us:）并在满足 min/max 后 finish；不要写 `select_unselect_card` 步骤（unknown_op）。
9. **单卡糖：凡卡片数组处，单卡可省列表**（2027-01-01 用户裁定）：`select_card 灰流丽` / `select_card 76072561` 等价 `select_card [灰流丽]` / `select_card [76072561]`；`select_card names=灰流丽`、`auto { select_card names=灰流丽; select_chain names=76072561 }`、条件 `you_hand_names_any 灰流丽` 同理（解析层展开为单元素数组，canonical/下游校验/序列化不变，输出一律规范列表）。**多卡/候选优先级仍必须写列表** `select_card [卡A, 卡B]`；`select_card 灰流丽 增殖的G` 仍报 `text_bad_positional`。

## 最短可编译示例（每行都值得抄）
<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card count=min
  select_position position=face_up_attack
  select_effect_yn yes=true
}

summon 26077387                          # 闪刀姬-零衣（card_id 优先）
activate 26077387                        # 闪刀姬-零衣
effect {
  select_card card_id=63288573 count=1 zone=extra index=0   # 闪刀姬-燎里
}
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
end
```

**单卡糖示例**（单个卡名/整数卡号可省列表；多卡仍必须 `[..]`）：
<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card names=灰流丽
  select_chain names=闪刀起动-连刀
}
activate 闪刀起动-交闪
effect {
  select_card 闪刀起动-连刀 count=1          # = select_card [闪刀起动-连刀]
  select_card 76072561 count=1 zone=extra   # = select_card [76072561]
  if you_hand_names_any 灰流丽 {            # = you_hand_names_any [灰流丽]
    select_card names=闪刀机-黑寡妇抓锚
  }
}
end
```

## 最高频书写模式速查
| # | 模式 | 写法 |
| --- | --- | --- |
| 1 | 发动 + 结算选择 | `activate 63166095`（闪刀起动-交闪）换行 `effect { select_card card_id=9726840 count=1 zone=deck }`（闪刀起动-连刀） |
| 2 | 我方连锁（写进 follow） | `activate 63166095` 换行 `chain 9726840 { effect { select_card card_id=34433770 count=1 zone=field` 换行 `select_card card_id=90673288 count=1 zone=extra } }` 换行 `effect { select_card card_id=98338152 count=1 }`（交闪→连刀送墓/特召→抓锚） |
| 3 | 卡指称/消歧 | 首选 `select_card [76072561]` 或 `select_card card_id=76072561 count=1 zone=extra index=1`（闪刀姬=零露；动作头可写裸整数 `activate 76072561`）；**单卡可省列表**：`select_card 76072561` / `select_card 灰流丽` / `select_card names=灰流丽` 等价 `[..]`；**多卡必须列表** `select_card [卡A, 卡B]`；用卡名则特殊字符必须引号：`select_card ["闪刀姬=零露"] ...`；同名多张加 `zone=` 再 `index=`（0 基） |
| 4 | 是/否、选项 | 步骤写 `effect_yes` / `effect_no` / `option 0`；`auto { }` 里才写 prompt 名 `select_effect_yn yes=true`、`select_yesno yes=true`、`select_option index=0` |
| 5 | 默认机械应答 | 文件顶部 `auto { select_card count=min` 换行 `select_option index=0` 换行 `select_effect_yn yes=true` 换行 `select_yesno yes=true` 换行 `select_chain names=[闪刀起动-连刀]` 换行 `select_position position=face_up_attack }`（每行 `key=value`，不能裸写值） |
| 6 | 落位 | `place`（首个合法）/ `place 0`（0 基 offer 序号）/ `place zone=spell column=2`；额外怪兽区写 `place zone=monster column=5` 或 `place 2`，**不是** `zone=extra` |
| 7 | 阶段推进 | `battle` → `attack any prefer=max_atk` → `mp2` / `end_battle`；`end` 结束回合。`phase Main1 { ... }` 是执行锚点不是安装条件 |
| 8 | 执行分支 | `if you_lp >= 5000 { ... } else { ... }`；`while you_hand_count >= 2 max_iters=3 { ... }`；步骤可带 `when <条件>`。只支持只读环境变量 + `and`（无 or/括号/算术） |
| 9 | 断言检查点 | `assert label="攻击后对方LP应减少" expect=[{"stat":"opponent_lp_delta","cmp":"lt","value":0}]`；写在行动结算之后 |
| 10 | 显式不连锁/不行动 | `chain_pass`（仅 select_chain 窗口；`any_forced` 时非法）；在 `chain` 块内写 `pass` |
| 11 | `select_unselect_card`（Link 素材/SelectSubGroup） | 用现有 `select_card` 回答：`select_card [闪刀姬-燎里] count=1`（或 `card_id=63288573`）；运行时自动对目标卡逐个 toggle（u:/us:，已选多出的先取消）→ 满足 min/max 后自动 finish。`count` 是目标选中数（省略=min）；`count=0` 表示空选择（cancel if cancelable else finish）；候选不足/条件不满足 → `step_no_legal_mapping`。必须写进触发行动的 follow/后续步骤 |

## 常见错误 Top 10（错误码 → 原因 → 正确写法）
| # | 错误码 | 原因 | 正确写法 |
| --- | --- | --- | --- |
| 1 | `text_missing_value` / `text_bad_positional` | 卡名/字符串含特殊字符却裸写。卡名真名可能自带 `=`（如 `闪刀姬=零露`，不是拼写错）；裸词遇到 `=`、空格、ASCII 括号、`#` 会被切开 | **首选 card_id**：`select_card [76072561]`、`select_card 76072561`（单卡糖可省列表）、`select_card card_id=76072561 count=1 zone=extra`、`activate 76072561`；新诊断会直接提示“含 = 请加引号或改用 card_id”；用卡名时用 JSON 双引号包起来（`select_card ["闪刀姬=零露"]`、`select_card "闪刀姬=零露"`、`activate "闪刀姬=零露"`）；还可用 `name_contains [零露]`；多卡仍必须 `select_card [卡A, 卡B]` |
| 2 | `text_bad_positional`（`activate X {`） | 动作头后直接跟 `{` 被当成第二个位置参数；动作块必须有关键字 | `activate 闪刀姬-零衣` 换行 `effect { select_card [闪刀姬-燎里] count=1 zone=extra }` |
| 3 | `unknown_op`（`select_effect_yn yes=true` 当步骤） | 把 prompt 名当成 op；步骤 op 是 `effect_yes`/`effect_no`，`select_effect_yn`/`select_yesno` 只是 `auto {}` 的键 | 步骤写 `effect_yes`；默认应答写进 `auto { select_effect_yn yes=true }` |
| 4 | `text_syntax`（auto 内 `select_position face_up_attack`） | `auto` 条目必须 `key=value`，不能位置参数 | `auto { select_position position=face_up_attack }` |
| 5 | `chain_unsupported_stmt`（`chain X { option 0 }`） | `chain` 块只允许 `cost {}`/`effect {}`/嵌套 `chain`/`pass`/`place`/`resume`；提示步骤必须包进 `effect {}`，`return unknown` 也写在 `effect {}` 最后一行 | `chain 灰流丽 { effect { option 0 } }`；cost 步骤写 `cost { ... }` |
| 6 | `text_syntax`（`resume { ... }`） / `entry_*` | 3.0 的 resume 是**裸关键字**不带花括号，全文件最多一个；动态续写用提交层 `resume:true` + `entry`，不是文件内语法 | 文件内原位续写只写一行 `resume`；库模板提交 `{"flow_file":"library:<deck>/<id>","resume":true,"entry":"activate 卡名"}`；`resume:true` 必须带 `entry` |
| 7 | `prompt_mismatch` / `step_no_legal_mapping` / `flow_entry_unmapped`（`select_unselect_card`） | 当前 prompt=select_unselect_card 但 flow 下一步不是 `select_card`（例如 entry 指向已经执行过的 `spsummon`，或误写 `select_unselect_card` 步骤会 unknown_op）；或 `select_card` 的目标卡不在当前 offers / 写的 count 超出 [min,max] / finishable=false 却无法满足 min | 用 `select_card [目标卡名或id] count=N` 回答：运行时自动 toggle→finish（不要写 toggle 步骤）；把它写进触发行动的 `effect{}`；entry 指向能回答当前 prompt 的 `select_card` 步骤；候选不足就换目标卡/换线或接受 replan（见排错册案例 5） |
| 8 | `card_ref_ambiguous`（warning） | 同名多张/多区域都命中，未消歧 | 首选 `card_id` 精确指定；同一 card_id 仍有同名多张时加 `zone=hand|deck|monster|spell|grave|extra|banished` 或 `index=N`（0 基，先按选择器+区域过滤后计数）；严格单卡可用 `card 卡名`/`name_contains [..]`（`select_card` 里 `names` 是优先顺序+补足） |
| 9 | `resolution_incomplete` / `single_step_flow` | 行动停在结算提示未覆盖；或整份 flow 没有已承诺动作（只有 prompt 步骤） | 每个 `activate`/`summon`/`spsummon` 写到结算完成：补 `effect_yes`/`select_card`/`option`/`place` 等；至少包含一个 `activate/summon/spsummon/...` 动作；未知截断只能 `return unknown` 且必须实际引入未知 |
| 10 | `text_legacy_directive_in_bare` / `text_removed_op` / `text_removed_field` | 3.0 不再接受顶层声明和旧语法 | 删掉 `schema/id/deck/description/when/require/steps{}`；循环用 `while <cond> max_iters=N`；备注用 `#` 注释；旧 JSON 步骤只在极少数情况用 `raw {...}` 逃生口 |
| 11 | `text_scope_violation`（文件头裸 `select_card` / 顶层 `return unknown`） | 结算提示步骤或 `return unknown` 不在结算作用域内（没有外层动作的 effect{}/cost{}）。效果结算中断后直接从 `select_card` 续写就是这种「没头没尾」文件 | 在触发它的动作 `effect {}` 内写：`activate <卡> 换行 effect { 续写步骤 }`；中断续写保留骨架并写裸 `resume`（`activate <卡> 换行 effect { resume 换行 select_card ... }`）或走动态 entry；`return unknown` 写进产生未知的 `effect {}` 最后一行 |

## 提交与修改循环（照做即可）
1. `flow_tool list/read` 看沙箱里已有草稿，优先复用。
2. `flow_tool write` 写 `.flow` 3.0 裸正文（`path` 用沙箱相对路径）。
3. `flow_tool compile` 或 `dryrun`：按错误里的 **1-based 行号**改那几行，不要整份重写；`dryrun` 有真实引擎时才是卡效证据（看 `simulation.level=core` / `card_effects_verified`）。
4. 复测通过后在最终 JSON 给 `{"flow_file":"draft.flow"}`（flow-required 终稿的 `choice` 可省略；写了必须与 flow 入口一致）。
5. 若当前中断点在库模板中间：先 `library_read` 看 `diff`；只换起点 → `resume:true`+`entry`；缺卡/改步骤 → `from_library` 复制副本改 1-2 步后提交副本。
6. **效果结算中断后的续写必须保骨架**：不要提交以 `select_card` 开头的新文件。把外层动作写回来，在 `effect {}` 的当前退出点写 `resume`，再写续写步骤：`activate 63166095` 换行 `effect { resume` 换行 `select_card ...` 换行 `}`（chain/嵌套 chain、phase 同理保留外层）。等价替代：同一模板 `resume:true`+`entry`。

## references 分册索引
| 分册 | 讲什么 | 何时读 | `load_skill` id |
| --- | --- | --- | --- |
| `references/syntax-core.md` | 完整词法、全部 op/字段表、select_card/place/auto、断言谓词、错误码表 | 不熟某个 op/字段，或报 `text_*`/`unknown_op`/`type_error` 时 | `ygo-flow-dsl-syntax` |
| `references/actions-and-chains.md` | 动作块、follow/结算完成、chain/cost/effect、连锁顺序、opp/scope/红标记、attack/battle | 写连锁 combo、发动/召唤后结算、对手响应、阶段推进时 | `ygo-flow-dsl-actions` |
| `references/control-flow.md` | if/while/branch/when、环境变量表、return unknown、assert、phase/opp phase | 要按场面分支、循环、锚定阶段、写断言时 | `ygo-flow-dsl-control` |
| `references/resume-and-entry.md` | 裸 resume 原位续写、动态 entry 定位器/骨架/冲突矩阵、可抄示例 | 续写上一段计划、复用库模板从中间开始、entry 报错时 | `ygo-flow-dsl-resume` |
| `references/asset-reuse.md` | library_list/read/diff、直接 ref、from_library 副本、三句分工决策树 | 想复用留存 flow、部分匹配缺卡、动态 entry 与副本怎么选时 | `ygo-flow-dsl-assets` |
| `references/troubleshooting.md` | r9-r11 真实错误案例：原始输出 → 根因 → 修正后可编译正文（含 `闪刀姬=零露`：首选 `card_id 76072561`，次选引号卡名） | compile/dryrun 报错但不知从哪改时 | `ygo-flow-dsl-troubleshooting` |

## 一句话原则
**写完整动作与结算、提示步骤写进 effect{}/cost{}、按行号改、先编译再提交；卡名有特殊字符就加引号；`select_unselect_card` 提示用 `select_card` 一次性目标选择回答（运行时自动 toggle→finish）；中断续写保骨架（effect{ resume ... }），文件头裸结算步骤不再合法。**
