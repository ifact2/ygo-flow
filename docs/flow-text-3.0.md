# ygo-flow-text/3.0 文本 DSL 规范摘要（2027-01-02）

> **文档状态：文档反映 2027-01-01 设计，并已随本仓库代码同步（`ygo_flow/flow_text.py` 实现解析/序列化/行号，`flow_compile.py` 实现编译与作用域拒绝，`flow_macro.py` 实现 `spsummon` 编译期展开）。**
> 本文件是规范的中文摘要，编写示例与错误码教学以 `skills/ygo-flow-dsl/` 为准。canonical 内部表示仍是 `ygo-flow/1` JSON。

## 0. 一句话

**flow 文件 = 直接可执行的语句序列**：`activate` / `summon` / `chain` / `phase` / `if` / `while` / `assert` 等（手写 `resume` 已关闭，续写只在提交层用动态 entry）；`select_card` 等结算提示步骤必须写在触发动作的 `effect {}` / `cost {}` 内（见 §1.1），不写 `schema/id/deck/description/when/require`，不用 `steps { }` 包裹。运行/安装条件由经验脚本（exp_script）决定，flow 只写执行计划。

**哲学**：flow = 意图声明；集成方可选的策略/默认候选层（宿主自建，复盘时演进、一局内版本恒定）；引擎 = 事实层。flow 显式写的 > 置信度最高且编译验证通过的集成方默认候选 > 程序机械默认。

## 1. 文件形态

- 可选版本注释行 `# ygo-flow-text/3.0`（序列化器输出；手写可省略，解析靠内容自动识别裸正文）。`# ygo-flow-text/2.0` 明确报错 `text_unsupported_version`。
- **没有机械应答声明块**：`auto {}` 已移除（2027-01-01），任何位置写 `auto {}` 报 `text_auto_removed`。机械默认由执行层无条件处理：select_card count=min / select_option index=0 / select_position face_up_attack / select_place 首个合法 / select_effect_yn|select_yesno 默认 yes。
- `response: {JSON}` / `phase_policy: {JSON}`（raw JSON 值，保留既有机械策略；不在入门教学里推荐手写）。
- 之后是**裸语句序列**，直到文件结束。
- 解析后自动生成最小 canonical JSON：`schema="ygo-flow/1"`；`id` 自动（`flow-<内容哈希前10位>`；从 `.flow` 文件加载时取文件 stem）；`deck` 由编译/安装时 session deck 填入；没有 `when`/`require`（= 无条件）。
- **不再接受**：`schema: / id: / deck: / description: / when / require / steps { }`、`repeat`、`note=...`、`resume { }` 或裸 `resume`（`text_resume_dynamic_only`）、2.0 旧格式；都带行号报错。旧 JSON 的 `repeat` 只能通过 `raw {...}` 逃生口保留（不教学）。
- 注释：第一条执行语句之前的 `# @key: value` 文档头解析为 `doc.meta`（见 §3.7）；其余行首/行尾 `# ...` 抽取为顶层 `annotations`（不参与执行）；`# @note: ...` 会附回该步骤的 legacy `note` 字段。

### 1.1 结算作用域与 `auto` 移除（2027-01-01 收紧）

- **动作/chain 的 `cost {}` / `effect {}` 是结算作用域**：`select_card` / `effect_yes` / `effect_no` / `option` / `position` / `place` / `announce` 等结算提示步骤只能写在触发它的动作的 `effect {}` / `cost {}` 内（或其内 `if`/`while`/`branch`）；不能写在文件顶层或 `phase` 块直接层，文本解析报 `text_scope_violation`（带 1-based 行列/snippet）。canonical JSON 的 `follow` 是成本/效果块的规范形态，`flow_compile(..., allow_short=True)` 对没有动态 entry 的裸顶层提示步骤同样拒绝（文内 `resume` 已关闭）。
- **`return unknown`** 只能写在产生未知的行动的 `effect {}`（或 `cost {}`）内、作为该块最后一条可执行语句；写在顶层、`phase` 直接层、`chain` 直接层或动作头之外报 `text_scope_violation`；`opp` 的 `cost {}`/`effect {}` 假设块内写 `return unknown` 报 `text_syntax`。
- **`auto {}` 已移除**（2027-01-01）：无论写在文件前导、步骤之后还是嵌套块内，都报 `text_auto_removed`；删掉整个块。机械默认无条件由执行层处理，不能再声明。
- **`returns[0].container`**：解析器记录 `return unknown` 所在的规范容器路径（如 `steps[0].follow`）；`flow_to_text` 据此把 `return unknown` 写回该内层 `effect {}` 的最后一行（旧文档缺该字段时回退到最后一个 `follow` 容器），不再顶层输出。
- **手写 `resume` 已关闭（2027-01-01）**：flow 文件是纯计划模板，文本任何位置写 `resume` / `resume { }` 报 `text_resume_dynamic_only`（带 1-based 行号）；JSON 模板带 `resume` 元数据在 compile/install 报 `resume_dynamic_only`。续写唯一方式是提交层动态 entry（`resume:true` + `entry`，见 §5），同一模板不复制、不改正文；文件头裸写 `select_card` 等提示步骤仍报 `text_scope_violation`。

## 2. 词法

- 字符串：JSON 双引号字符串或裸词（不含空白与 `# " [ ] { } ( ) = , ; :`；`true/false/null` 与数字外观需加引号）。卡名含空格、ASCII 括号、`=`、`#` 等必须加引号；`闪刀起动-交闪` 可裸写。
- 整数/布尔/数组/对象：`count=1`、`zone=hand`、`names=[A, B]`、`expect=[{...}]`。
- 位置参数：卡名或整数卡号；`select_card [names]`（单卡糖：`select_card 卡名` / `select_card 76072561` 等价于 `[卡名]`/`[76072561]`，见 §6.1）；`option INT`；`position NAME`；`place INT`。其余用 `key=value`。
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
- 含决策步骤的 `cost`/`effect` 必须写出；省略只对全自动块或机械默认成立的提示成立（`auto {}` 已移除），**不绕过逐行动最小结算**（真实 dryrun 仍要求每个 activate/summon/spsummon 推进到结算完成，或按合法未知截断）。
- **`chain` 块合法内容只有** `cost { ... }` / 嵌套 `chain`/`opp chain` / `pass` / `effect { ... }` / 平级 `place`（手写 `resume` 已关闭）。提示步骤（`option`/`select_card`/`effect_yes`/`effect_no`/`position` 等）不能裸写在 chain 块内，必须包进 `effect { ... }`（cost 步骤进 `cost { ... }`）。`return unknown` 也不能写在 chain 直接层——它只能写在产生未知的 `effect {}`/`cost {}` 最后一行，否则报 `text_scope_violation`（不是 `chain_unsupported_stmt`）。反例 `chain 灰流丽 { option 0 }` 报 `chain_unsupported_stmt`（带 1-based 行列/snippet；提示写 `effect { … }`）。只有真正缺 `}` 才报 `text_unbalanced`；`opp <action>` 块同理（`opp_unsupported_stmt`）；**不做自动补 `}`**。
- **`chain` = 发动效果（规则语义）**：`chain <卡> { effect { ... } }` 表达发动这张卡的效果；引擎可能推 `select_chain` offer，也可能推 `select_effect_yn`/`select_yesno`（`params.card` 指向该卡）。对同一张卡的 yn 窗口，`chain` 隐含 `yes`（运行期与 dryrun 同源）；`auto {}` 已移除，机械默认由执行层无条件处理（活跃 flow 未声明的可选诱发由计划主动答 no）。`chain <卡> { }`（空块）只表示发动、不写显式结算步骤（`effect { }` 可省略，由引擎/默认链处理）；要表示不发动登场诱发，用 `chain_pass`，或在 `spsummon` 宏里写空块/`pass`/`effect_no`。登场诱发不要写 `effect_yes`/`effect_no`。
- **`end` 与 End 阶段**：`end` 结束回合；flow 在该步完成。flow 执行 `end` 后若未在 `end` 之后写 `chain`/`chain_pass`/`phase End`，本回合 End 阶段由我方发起的 `select_chain` 窗口由执行层机械 pass（强制窗口取首个 forced）；`chain_owners` 含 opponent/unknown 的响应窗口不受影响。想在 End 阶段行动，在同一 flow 的 `end` 之后写 `chain`/`chain_pass` 或 `phase End` 块。

### 3.2 提示步骤

| 语句 | 回答 prompt | 说明 |
| --- | --- | --- |
| `select_card [卡名,...] count=1` | select_card / select_unselect_card | `names` 是优先顺序，未命中的剩余候选按 offer 顺序补足；严格筛选写 `card 卡名` / `card_id N` / `name_contains [..]`。**单卡糖**：单张卡可省列表（`select_card 灰流丽` / `select_card 76072561` / `names=灰流丽`，见 §6.1）；多卡/优先级仍写 `[...]`。**count 省略**=引擎固定数量（params.count=1 或 min=max=1，默认 1）；多选（min<max）才写 `count=min\|max\|N`；写整数 N 超出 [min,max] 带行号报错（不再 clamp）。`select_unselect_card` 提示由本步骤合并回答（不新增 op）：运行时按目标卡自动逐个 toggle（先取消多余已选、再选缺项），满足 min/max 后 `finish`；`count=0` 为空选择（cancel 或 finish）；候选不足/条件不满足报 `step_no_legal_mapping` |
| `effect_yes` / `effect_no` | select_effect_yn / select_yesno | 是/否 |
| `option 0` | select_option | 0 基 option 序号 |
| `position face_up_attack` | select_position | 表示形式 |
| `place zone=spell column=2` / `place 2` / `place` | select_place/select_disfield | zone/column/player 按引擎语义；序号 0 基；`place` 单写=首个合法位置；**省略**进入默认决策链（集成方可选默认候选经同一 dryrun 编译验证 > 机械默认）。注意 `place zone=extra` 是额外卡组（location 64，仅用于选卡），EMZ 落位用 `place 序号` 或 `zone=monster column=5\|6` |
| `pass` | select_chain | 仅在连锁槽位；`any_forced` 时非法 |
| `announce 卡名` | announce_card | 仅 dryrun 建模；运行期跳过（WindBot 自行处理真实宣言） |
| `attack any prefer=max_atk` | select_battle | 可 `direct_only` |
| `battle` / `mp2` / `end_battle` / `end` | select_idle/select_battle | 阶段推进 |
| `assert id=... expect=[...]` | 无 prompt | 检查点，见 3.5 |

### 3.3 控制流（执行分支，保留）

```text
# ygo-flow-text/3.0
if opponent_monster_count >= 1 and you_hand_names_any [灰流丽, 增殖的G] {
  activate 增殖的G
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
- **运行/安装条件不在 flow 里**：顶层 `when`/`require` 已移除；何时安装/使用哪个 flow 由集成方决定（可选扩展点 `default_candidates` / 宿主策略层）。flow 内 `if`/`while`/`branch` 是执行中的分支，不是安装条件。
- `optional` 不再跳过任何步骤（字段仅为兼容保留）。

### 3.4 `opp` / scope 双语义

```text
# ygo-flow-text/3.0
activate 闪刀起动-交闪
opp chain 灰流丽 {
  chain 闪刀起动-连刀 {
    cost { select_card [闪刀机-大黄蜂浮游单元] count=1 }
    effect { select_card [闪刀姬-飒天] count=1 }
  }
}
effect { select_card [闪刀起动-连刀, 闪刀机-黑寡妇抓锚] count=1 }
```

- `opp` 标记只能加在动作头前（行首保留词）；`opp` 块内未标 `opp` 的 chain/effect 是我方真实可执行应对。
- 编译成 `scope` + `opponent match` + `opponent_plan`：dryrun 用合法 offers 驱动对手执行匹配动作；运行期只匹配真实对手动作、只执行我方步骤；不匹配/超时按 `on_mismatch=skip`（默认）跳过整个 scope，或 `on_mismatch=interrupt` 交 LLM replan。
- 对手 cost/effect 是假设/叙事，当前不强制、运行期不执行；不要为对手编造不确定的 cost/effect。需要合法未知截断时，只能在某个动作的 `effect {}`（或 `cost {}`）最后一行写 `return unknown`，且该行动必须真实引入未知（`opp` 的假设块内不允许 `return unknown`）。

### 3.5 `return unknown` 与 `assert`

- `return unknown`：唯一合法的提前结束，**只能写在产生未知的行动的 `effect {}`（或 `cost {}`）内并作为该块最后一条可执行语句**；顶层/`phase` 直接层/`chain` 直接层/动作头之外报 `text_scope_violation`。编译为 `resolution_cut`/`continuation_required` 语义，并把所在容器路径记录在 `returns[0].container`（`flow_to_text` 据此写回内层最后一行）。**只有行动中已实际引入未知信息**（抽卡身份 `drawn_card_identity` / 对方隐藏选择 `opponent_unknown_choice`）且该操作已执行时，真实引擎才接受截断；否则停在结算提示会报 `resolution_incomplete`。
- `assert`：在上一动作结算、回到自由决策点时用真实 dryrun/运行期状态证伪假设。谓词：数值 `{stat, cmp, value}`（`*_delta` 对比 flow 起点）；卡区 `{side, zone, card|card_id|name_contains, exists|count:{cmp,value}}`；组合 `all/any/not`。`expect` 为 AND，三值求值 pass/fail/unknown；未知在乐观 dryrun 记 `assumptions[]`（`type=assert_unknown`），运行期按不成立 → `assert_failed` → replan。

### 3.6 阶段声明 `phase <name>` / `opp phase <name>`（2027-01-01 瞬时语义）

```text
# ygo-flow-text/3.0
phase Draw
chain 绚岚之见神 {
  effect {
    option 0
    return unknown
  }
}
```

- `phase <name>` 是**瞬时转阶段声明**：后续平级步骤才是该阶段的行动；`phase <name> { ... }` 的花括号是**转入前连锁**（`pre_steps`），只能写 `chain` / `chain_pass` / `opp chain`；阶段行动写平级，否则 `phase_pre_stmt_invalid`。旧 canonical 的 `phase.steps` 字段已移除，报 `phase_legacy_steps`。
- `name` ∈ `Draw`/`Standby`/`Main1`/`Battle`/`Main2`/`End`（大小写不敏感）；canonical：`{"op":"phase","phase":"Draw"}`（转入前连锁写 `pre_steps`）。phase 可嵌套在控制流中；但嵌套的裸 `end` 不自动展开。
- `phase End` = 进入结束阶段；`end` = 回合真正结束。裸 `end`（前面没有显式 `phase End`）自动展开为 `[phase End, end]`；`end { ... }` 不再接受。
- 对方时点：`opp phase Battle on_mismatch=skip|interrupt { ... }`（只允许 opponent；默认 skip；匹配对方进入阶段的时点，obs-diff `phase_enter`；`on_mismatch` 直接写在 `{` 前，没有方括号）。
- 错误码（1-based line/column/snippet）：`phase_name_invalid`、`phase_pre_stmt_invalid`、`phase_legacy_steps`、`phase_pre_window_missed`（转入前连锁窗口已过）。
- **声明 ≠ 安装条件**：引擎未到目标阶段时 flow 等待（`wait`），中间 prompt 由既有决策层回答，不跳过也不重复转阶段；当前 prompt 有对应转阶段 offer（例如 select_idle 的 `battle`/`end`）时执行转阶段；阶段确认后消费其后的平级动作。
- **plan_shape / single_step_flow**：阶段后的平级带卡 `chain` 或动作 op、以及 `pre_steps` 内的带卡 chain 才算已承诺结构；只有 `chain_pass` / 纯提示的 flow 仍被拒绝（`single_step_flow`）。对方回合的 `opponent_response` 短 flow 例外。
- **逐行动结算**：带卡 chain / 动作执行后登记 open action，真实 dryrun 必须证明结算完成或合法未知截断；`return unknown` 写在产生未知的 `effect {}`（或 `cost {}`）内最后一行（顶层/phase 直接层不允许）。
- **与 policy 优先级**：己方/对方 select_chain 窗口的显式 chain/chain_pass 优先于 response_policy；未写显式步骤的窗口按机械 pass / 首个 forced 处理，再回退 policy/response/phase 计划。
- **续写**：手写 `resume` 已关闭；阶段声明（如 `entry:"phase Main1"`）或阶段内动作可用动态 entry 续写。
- **事件**：运行期 `flow_phase_anchor` / `flow_end_declared`；dryrun trace `phase_anchor` + stats `phase_anchors`。

### 3.7 头注释 meta（soft）

- 第一条执行语句之前的连续 `# @key: value` 注释块解析为 `doc.meta`（schema `ygo-flow-meta/1`）；识别 `@intent`（1..400 字）、`@cards`（逗号分隔卡号或 cards.cdb 精确卡名，最多 24；`-` 或省略=[]）、`@kind`（`line` / `card_template` / `response`）、`@requires`（1..600 字硬前提/【槽位】说明）、可选 `@axis`、`@when`（合法 JSON 对象）。
- soft 规则：不写=untagged 仍可运行/编译/对局；一旦写了就必须完整合法（缺必填 → `text_meta_required`；未知/重复 key、空值、坏 kind、坏 when、卡名查不到/歧义 → `text_meta_*`，带 1-based 行号列与片段）。`@kind` 为 `card_template` / `response` 时 `@cards` 非空。
- body 中不支持 `{{...}}`/`${...}` 槽位占位符（`flow_meta_slots_unimplemented`，fail-closed）；槽位只写在 `@requires` 文本与 `meta.slots` 结构里。JSON 顶层 `meta` 同源；`flow_to_text` 在 `auto` 之前输出头注释；改 meta = 改 flow sha。

### 3.8 `spsummon` 编译期宏（效果特召 + 登场诱发）

```text
# ygo-flow-text/3.0
activate <特召源卡>
effect {
  spsummon <被特召卡> {        # 具体卡号 | 完整卡名 | card_id=N | card="卡名"
    place zone=monster column=5       # 可选一条；引擎问 select_place 时按声明回答
    chain <被特召卡> { effect { ... } } # 发动登场诱发（独立效果发动，隐含 yes）
    # 宏块整体为空（不写 chain）/ pass / effect_no = 不发动可选登场诱发
  }
}
```

- 语义：把“效果特召 + 目标选择 + 落位 + 登场诱发”作为一个规则语义单元；编译器在 compile/dryrun/install 前展开为既有 canonical 原语（`select_card` / `place` / `effect_yes` / `effect_no` / `chain` / `chain_pass`），运行期与 dryrun 永远看不到 `spsummon`（未展开节点进入 validate → `spsummon_unexpanded`）。
- 作用域：只能写在产生特召的 `activate`/`chain` 的 `effect {}` 内（含其 `if`/`while`/`branch` 子块）；顶层、`phase` 直接层、`cost {}`、`opp` 假设块、另一个宏块直接层 → `text_spsummon_scope_denied`。块内只允许 `place`（≤1 条）/`pass`/`effect_yes`/`effect_no`/`chain <被特召卡>`；`pass` 与 `chain`/`effect_*` 同写 → `text_spsummon_contradiction`；多条 place → `text_spsummon_place_duplicate`；没有 `place=` 头部参数（`text_spsummon_place_param_removed`）。
- 卡指称必须具体：列表/通配/`name_contains`/`names=` 等 → `text_spsummon_card_invalid`；缺卡 → `text_spsummon_missing_card`；卡名查不到/多 id → `text_spsummon_card_unknown` / `text_spsummon_card_ambiguous`。
- 验证：无快照只有静态预览（warning `spsummon_static_preview`，`macro_expansion.strategy=static_preview`、`verified=false`、`needs_engine=true`），**不可提交/安装**（`spsummon_unverified`）。有真实快照时引擎引导展开：每个候选用 `optimistic_unknown=false` 真实推演，只有整条 flow 通过且宏派生步骤实际执行才算接受（`macro_verified=true` / `macro_expansion.verified=true`）；多个接受候选作答序列不同 → `spsummon_ambiguous`；上限/预算耗尽 → `spsummon_unresolved`。`compile_flow_file` 成功后会写 `<rel>.macro` 缓存（源 sha 不匹配即失效）；`flow_work.load_doc` 优先返回已验证的展开 doc。
- 意图与 `auto`：`chain`=发动、空块/`pass`=不发动；与声明意图矛盾的候选直接拒绝，宏/chain 的规则语义压过 `auto.select_effect_yn`；不需要也不推荐在该卡的 yn 窗口写 `effect_yes`/`effect_no` 或 `auto`。
- 旧平铺写法：在特召源 `effect {}` 里手写被特召卡的 `select_card`/`place`/`effect_*`/`chain` 拼装且宏可表达时硬拒 `spsummon_legacy_flat_rejected`（`legacy_code=spsummon_required`，带行号与可抄改写建议）；无法证明时 warning `spsummon_preferred`；`library:`/canonical 库跳过 gate。
- 展开证据进入 compile 结果：`macro_expansion`（`strategy`/`verified`/`attempts`/`chosen`/`warnings`/`contract_check`）、`macro_warnings`、`macro_verified`、`expanded_doc`（内存态）。

## 4. 卡指称与消歧

一张卡可同时出现在手牌/场上/墓地/额外卡组。解析顺序：

1. **`card_id`（密码/卡号）**：精确匹配 offer 的卡号；最高优先级。若同时写了 `card` 名字，编译期校验名字与卡号一致。
2. **`card`（精确卡名）**：offer 卡名必须完全相等（3.0 起不再子串匹配；子串用 `name_contains`）。
3. **`name_contains`**：字符串列表，任一子串命中卡名即可。
4. 都不写：任意卡（动作头/`select_card` 旧默认行为）。

注意：`select_card [names]` 的 `names` 是**优先顺序**（先按 names 逐个精确取，再从其余候选中按 offer 顺序补足到 `count`）；严格筛选同名/指定卡时优先写单卡选择器（`card`/`card_id`/`name_contains`）或 `zone`+`index`。单张卡可省列表（单卡糖，见 §6.1）：`select_card 卡名` / `select_card 76072561` / `select_card names=卡名` 等价于单元素列表；多卡或候选优先级仍必须写 `[...]`。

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

## 5. 续写：动态 entry（手写 `resume` 已关闭）

2027-01-01 用户裁定：flow 文件是**纯计划模板**，不在文件里写续写点。

- 文本任何位置写 `resume` / `resume { }` 报 `text_resume_dynamic_only`；JSON 模板带 `resume` 元数据在 compile/install 报 `resume_dynamic_only`（含 `flow_compile.compile_flow_file`、`flow_work.load_doc`、`flow_file` 提交与 `library:` 提交）。
- 续写方式：同一模板/库 ref，提交 JSON 顶层加 `"resume": true` + `"entry": "<定位器>"`（或 `flow_tool compile/dryrun/install` 的 `resume`/`entry` 参数）。例：`{"flow_file":"draft.flow","resume":true,"entry":"activate id:63166095"}`。
- `entry` 定位器：`op [卡名|id:<n>|[a,b]] [#N]`（同名第 N 个；`phase Main1`）为主，`path:steps[i].follow[j]` / `n:<N>` 兜底。语义：在该步前虚拟插入 resume marker（前缀只作语境、不执行/不重放；后缀按 flatten 展开；不改写模板文件）。
- 错误：`entry_required` / `entry_without_resume` / `*_invalid_type` / `entry_not_found` / `entry_ambiguous` / `entry_path_invalid` / `entry_not_in_action_scope` / `entry_at_flow_start` / `entry_scope_unsupported`；前缀安全网只核对当前在飞 action 骨架，矛盾 → `entry_skeleton_mismatch`，无正向证据 → `entry_skeleton_unverified`（硬拒，不静默降级）。
- 逐行动结算：skeleton 最内层是 action 时安装把它以 `prefix_action:true` 播种到 open_actions，结算完成前 flow 不得 completed。后缀 dryrun 从当前 pending 快照跑；sidecar 不可用时 `suffix_verified=false` 明示。
- 兼容：历史 canonical doc 带 `resume` 仍可 `flow_to_text` 渲染（观战/归档展示旧记录），但渲染出的文本不可再提交；save/promote 仍剥 `resume` 元数据（warning `resume_metadata_stripped`）。

## 6. 参数省略族与默认决策链

- 总原则：**省略 = 按引擎唯一合法值 / 集成方默认候选 / 机械默认；写了 = 显式断言**（写错带 1-based 行号报错）。卡名保留。
- `count`：`select_card` 在引擎固定数量时省略（offer `params.count=1`，或 `min=max`，默认 1）；多选（`min<max`）才写 `count=min|max|N`；写整数 N 不在 `[min,max]` 内 → 该步失败 `step_no_legal_mapping`（compile/dryrun 带行号；运行期 replan），不再夹值；`auto.select_card.count` 同规则。
- 唯一 option / 强制 effect_yes：`select_option` 只有一个 option，或 `select_effect_yn`/`select_yesno` 只有 yes（无 no offer）→ 强制单 offer 自动结算（`auto=forced_unique`），该提示不需要写步骤；`auto {}` 已移除；唯一/强制窗口的 select 步骤写了即断言（`select_assert`：自动层/引擎结算满足即继续，多 offer 绝不跳过）。省略不绕过逐行动结算完整性。
- **`chain` 意图优先于机械默认**：显式 `chain` 步骤对同名卡 yn 窗口隐含 yes；`spsummon` 的空块/pass 与 chain 意图同理，编译器在候选验收阶段直接拒绝与意图矛盾的候选。活跃 flow 未声明的可选 `select_effect_yn` 由计划主动答 no（`auto=plan_effect_no`）。
- 默认决策链：flow 显式步骤/response/phase_policy > 集成方默认候选（可选；按置信度降序逐个试编译，第一个通过者接管；source=exp_default）> 机械默认（select_place 首个合法 place；己方 select_chain 非 forced pass / 首个 forced；source=flow_auto，`flow_default_source=mechanic`）。
- 候选来源由集成方提供（例如 `default_candidates(event)` 回调）；候选须 prompt 相关、`choice` 非空且合法；公开包不内置候选库，默认最多 3 个候选、最低置信度 0.6 由宿主/设置控制。
- 编译器就是仲裁者：把候选人建议的 choice 代入当前剩余 flow，从当前真实快照跑同一个 OCGCORE dryrun（TS `options.default_overrides`，按 default 事件 occurrence 定位）；整条 flow 通过才算通过。最高置信度失败 → 顺延下一个；全部失败 → 机械默认。choice 与已编译机械默认相同者按等价直接通过。
- 推演一致性：compile/dryrun 与运行期共用同一默认决策链的候选排序与 TS 同一 override 契约；compile 从一次抓取的快照出发，按 default 事件顺序逐个解析、已解析 override 作前缀复用（默认 4 事件 / 6 次尝试 / 8 秒）；候选排序缓存 256、运行期同位置结果缓存 16。
- 范围：只覆盖 flow 内的机械默认点；非 flow 场景由宿主自行决定。flow 显式步骤永远最优先（写错不静默回退）。

### 6.1 单卡糖（2027-01-01）

- 凡卡片数组处，单张卡可省列表，由解析层展开为单元素数组（canonical/校验/运行期/序列化都只见规范数组）：
  - `select_card 灰流丽` / `select_card 76072561` ≡ `select_card [灰流丽]` / `[76072561]`
  - `select_card names=灰流丽` / `names=76072561`
  - 条件名数组：`you_hand_names_any 灰流丽` ≡ `[灰流丽]`（整数仍报 `text_bad_condition`）
- 多卡或候选优先级必须写列表：`select_card [卡A, 卡B]`；`select_card 灰流丽 增殖的G` 报 `text_bad_positional`（带 1-based 行号，提示写列表）。
- 带 `=`、空格、括号、`#` 的卡名仍需双引号；`name_contains` / raw JSON 标量不适用（JSON 仍要求数组）。
- 序列化输出一律列表形式（`select_card [灰流丽]`、`you_hand_names_any [灰流丽]`）。

## 7. 校验、行号与推演

- 编译错误（语法/校验/真实引擎）均带 1-based `line`/`column`/`snippet`/`reason`/`code`/`path`；文本行号来自源码 line_map。runtime 与 dryrun 的 compact/public issue 也保留 `line`/`column`/`snippet`/`reason`。`spsummon` 展开会重排 line_map（合成步骤→宏所在行，块内步骤保留各自行），引擎错误仍定位到原宏/块体源码行。
- 有真实快照时 `compile`/`dryrun` 从决策时刻快照恢复并逐步执行；`simulation.level=core/degraded/static`、`card_effects_verified`、快照来源可见；`static`/`degraded` 不当作卡效已验证。
- 每条 activate/summon/spsummon 需推进到该行动结算完成，或合法未知截断；`pending_resolution`/`continuation_required` 只对引入未知的行动成立。含 `spsummon` 的 flow 必须 `macro_verified=true` 才能真正提交/安装；只有静态预览时 `spsummon_unverified`。
- dryrun warning：`card_ref_ambiguous`、`mechanic_auto_default`、乐观未知相关 notes 等；warning 不改 `ok`。
- 拒绝没有已承诺动作 op 的 flow：`single_step_flow`（带 1-based 行号+中文原因）；1 步 `select_card`/`effect_yes`/`option`/`announce`/`assert` 或多步纯提示都拒绝。唯一例外：未知截断/中断续写且当前 prompt 是结算提示时，需真实引擎证明把中断动作推进到结算完成或再次合法未知截断。
- 动态 entry 的前缀骨架只核对当前在飞 action（含 chain/phase 显示副本与 action-only 比较副本）；suffix 需真实引擎从当前 pending 快照验证，sidecar 不可用时 `suffix_verified=false` 明示（不额外拒绝长 flow）。

## 8. canonical JSON 与展示

- canonical：`ygo-flow/1`，字段 `schema/id/deck/defs/steps/response/phase_policy/returns/annotations/meta`（`auto` 已移除，仅历史文档兼容；`resume` 仅历史记录/渲染兼容，模板提交会被拒）；`when/require` 仅旧 JSON 输入里可能出现（引擎仍支持执行检查），新文本不再生成/教学。
- 序列化 `flow_to_text(doc)` 一律输出 3.0 裸正文（`# ygo-flow-text/3.0` + 可选 response/phase_policy + 裸语句；历史文档含 `resume` 元数据时按原形态渲染）。旧 JSON 文档转换时 `when/require/id/deck/description` 会被丢弃。
- 展示：文本 DSL（默认）→ 结构化大纲 → 原始 JSON；`.flow` 文本源直接展示（保留注释与历史嵌套 resume 原文）。

## 9. 错误码速查（当前设计）

| 类别 | 代码 |
| --- | --- |
| 文本层 | `text_unsupported_version`、`text_unbalanced`、`chain_unsupported_stmt`、`opp_unsupported_stmt`、`phase_name_invalid`、`empty_phase_block`、`phase_not_allowed_here`、`text_scope_violation`、`text_auto_block_not_leading`、`text_resume_dynamic_only`、`text_bad_positional`、`text_missing_value`、`text_bad_condition`、`text_meta_required`、`text_meta_unknown_key`、`text_meta_duplicate_key`、`text_meta_empty_value`、`text_meta_kind_invalid`、`text_meta_when_invalid`、`text_meta_card_unknown`、`text_meta_card_ambiguous`、`text_spsummon_missing_card`、`text_spsummon_card_invalid`、`text_spsummon_card_unknown`、`text_spsummon_card_ambiguous`、`text_spsummon_missing_body`、`text_spsummon_scope_denied`、`text_spsummon_place_param_removed`、`text_spsummon_place_duplicate`、`text_spsummon_contradiction` |
| 静态/语义 | `single_step_flow`、`resolution_incomplete`、`phase_anchor_not_matched`、`resume_dynamic_only`、`spsummon_unexpanded`、`spsummon_unverified`、`spsummon_ambiguous`、`spsummon_unresolved`、`spsummon_scope_violation`、`spsummon_legacy_flat_rejected`、`flow_meta_slots_unimplemented` |
| 引擎/推演 | `step_no_legal_mapping`、`prompt_mismatch`、`step_precondition_false`、`unsupported_prompt`、`assert_failed`、`default_override_invalid`、`opponent_scope_not_matched`、`card_ref_ambiguous`（warning） |
| flow-required 终稿 | `choice_flow_mismatch`、`flow_entry_unmapped`、`flow_choice_invalid` |
| 动态 entry | `entry_required`、`entry_without_resume`、`entry_not_found`、`entry_ambiguous`、`entry_path_invalid`、`entry_not_in_action_scope`、`entry_at_flow_start`、`entry_scope_unsupported`、`entry_skeleton_mismatch`、`entry_skeleton_unverified` |

## 10. 与本仓库代码的对应

以上为 2027-01-01/02 设计，并已在当前 `ygo_flow/` 实现（2027-01-02 新增 `flow_subflow.py`、`flow_control.py`、`flow_effect.py`、`card_contracts.py` 与 `effect_numbers` 契约支撑；详见 [subflows-and-control.md](subflows-and-control.md)、[integration-contract.md](integration-contract.md)）：`flow_text.py`（3.0 解析/序列化/行号/结算作用域/单卡糖/`returns[0].container`/头注释 meta/`spsummon` 解析与动态 entry 拒绝）、`flow.py`（canonical 校验/执行、`select_card` 合并回答 `select_unselect_card`、`derive_entry_choice`、`prompt_mismatch` 新文案、`chain` 对同名卡 yn 隐含 yes、`validate_flow_meta`）、`flow_macro.py`（`spsummon` 展开/旧平铺 gate）、`flow_compile.py`（文本→canonical、动态 entry、`allow_short` 作用域拒绝、宏 resolver）、`flow_check.py`、`flow_locate.py`、`flow_work.py`（宏缓存/动态 entry 加载）、`flow_library.py`、`core_dryrun.py` 与 `policy.py`/`playbook.py`。公开测试见 `tests/`（合成卡库，无真实卡数据）；真实引擎推演在 `ygo-flow-dryrun` 仓库。旧 JSON 字段参考见 [dsl.md](dsl.md)（2026-12-27 历史）。

## 11. 2027-01-02 新增：子 flow、try/any、effect=N、select=assert

### 11.1 子 flow `def`/`call`

- 文件顶层 `def <name> { ... }`（限定单一 phase，禁 `phase`/`opp phase`/`end`）；`call local:<name>`（会话级注册表；同文件无需 resolver）、`call lib:<deck>/<flow_id>/<def_name>`（宿主 flow 库最新 active）。
- 引用不是复制；环/深度 8/体量 2048 错误码见 [subflows-and-control.md](subflows-and-control.md)。宿主通过 `compile_flow_text(..., subflow_resolver=resolver)` 注入会话注册表与库解析。

### 11.2 控制流 `try` / `any`

- `try` 可选（不可行跳过并记录原因）；`any { ... }` 备选按顺序探测，第一个可行者执行，全不可行才中断；`try any { ... }` 为可选优先级选择。
- 只能写在计划层（不能进 chain/effect/cost 结算作用域，`text_control_scope`）；可行性=静态编译+真实 dryrun；探针函数 `probe_fn` 由宿主注入，预算默认每节点 8 次/4000ms，默认短路；`ygo_flow.flow_control.probe_doc/probe_node/fallback_steps` 是纯逻辑实现。

### 11.3 `effect=N`（卡文效果序号）

- `chain <卡名|卡号> effect=N { ... }` 中的 N 是卡文序号①②③（1-based），不是 offer 顺序/索引；编译器通过契约 `effect_numbers` 映射到引擎 desc。
- 与 `index`/`desc_contains`/`offer` 互斥（`effect_selector_conflict`）；必须写卡名或卡号（`effect_selector_card_required`）；契约缺失/旧/冲突/未映射分别报 `effect_number_contract_missing`/`effect_number_contract_stale`/`effect_number_conflict`/`effect_number_missing`，均带 1-based 行号。
- 契约数据 BYO：用公开提取器生成，放到 `YGO_CARD_CONTRACTS_DIR`（默认 `<cwd>/card_contracts`）。缺数据时 `import ygo_flow` 仍成功，编译 `effect=N` 才报错。

### 11.4 唯一/强制 select = assert、动作无 chain、plan_effect_no

- 唯一/强制窗口（单合法候选、唯一 option、只有 yes/no、唯一 position）的 select 步骤可省略；写了=断言，引擎自动结算或被强制/机械层代答都视为满足并继续（`select_assert`），多 offer 绝不跳过。
- 动作步（activate/summon/spsummon/set_*/attack 等）没有写 `chain`：该动作结算期间的 `select_chain` 窗口机械 pass（forced 时取首个 forced；由宿主执行层负责）。
- 活跃 flow 未声明的可选诱发 `select_effect_yn`：计划主动答 no（`auto=plan_effect_no`）；无活跃 flow 覆盖的 yn 窗口仍机械默认 yes；`select_yesno` 默认 yes 不变。

### 11.5 动态 entry 骨架强化

- entry 的 `id:<n>` 定位器也匹配裸整数糖保存的 `names=[<n>]`；`entry` 骨架必须用当前在飞证据（活动 flow `open_actions`、`obs.chain`、`params.card`、历史回执）双向核对，纯历史回执不能冒充在飞；骨架显示区分 phase 锚点与动作骨架。
