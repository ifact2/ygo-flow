<!-- SPDX-License-Identifier: MIT -->
# resume-and-entry — 裸 `resume` 原位续写与动态 entry

> 本册是 `ygo-flow-dsl` 的续写分册（load_skill id `ygo-flow-dsl-resume`）。两种写法用途不同：**文件内裸 `resume`** 只用于续写同一份计划（旧/原位续写）；**动态 entry** 用于同一份库模板/沙盒模板从当前中断点继续，不用复制、不用改正文。样例由 `the maintainers example verifier` 离线 compile 验证（真实运行期的骨架/未知门槛见正文说明）。

## 1. 什么时候用哪种
| 场景 | 用法 |
| --- | --- |
| 库模板完全匹配当前局面 | 直接 `flow_file:"library:<deck>/<id>"`（整份从头执行，不带 resume/entry） |
| 同一模板本局已执行到中途，只想从当前中断点继续 | `flow_file` 指同一模板/库 ref + 顶层 `"resume":true` + `"entry":"<定位器>"`；**不复制、不改正文** |
| 模板缺卡/需删换步骤 | `flow_tool write` 带 `from_library` 复制副本，最小改动后提交副本（不要 resume） |
| 上一段计划被合法未知截断，下一段要从退出点续写 | 在续写文件里写裸 `resume`（位置=退出点） |
| 没有执行过前缀/主干不匹配 | 不要 resume；重新规划一份新 flow |

**库 flow 是纯计划模板，正文不写 `resume`**（保存/P6 promote 前会剥离 resume 元数据）。不要往库模板正文里塞 resume。

## 2. 文件内裸 `resume`（原位续写）
语法：`resume` 是**裸关键字**，不带 `{}`（`resume { ... }` 报 `text_syntax`）。全文件最多一个；可写在最外层语句序列、动作头的 follow/chain/effect 块、phase 块内；不能写在 `if/while/branch/scope/opp` 块内（`resume_not_in_action_scope`）。**效果结算中断时 resume 必须放在 effect{} 的退出点**（`activate X` 换行 `effect { resume 换行 select_card ... }`；chain 同理），最外层 resume 之后只能接动作/assert 等顶层语句，不能直接接 `select_card` 等结算提示步骤（否则 `text_scope_violation`）。

- `resume` **之前** = 已执行上下文/骨架：不编译、不重放。动作头（`activate/chain/summon/...`）的 op+卡名/card_id 组成 skeleton，必须与上一段 flow 的**尾部嵌套 action 链**一致（`resume_skeleton_mismatch`，卡指称形式也要一致：上一段用 card_id 就用 `id:<n>`/裸整数）；上一段必须处于合法未知截断（`resolution_cut`），或当前仍有在飞行动的中断重规划（`active_interrupt`，同一动作仍在结算时重规划）；都没有则 `resume_skeleton_not_cut`；没有上一段上下文（`resume_skeleton_no_previous`）。
- `resume` **之后** = 可执行续写，按结算时序展平：① 退出点所在块的剩余；② 逐层出块后外层块的后续（例如外层 `effect`）；③ 最外层新步骤。续写步骤仍受作用域约束：结算提示步骤（select_card/effect_yes/option/position/place/announce）必须留在 effect{}/cost{} 内，所以 effect 内中断的 resume 也必须在 effect{} 内。
- 首步必须回答当前 prompt（与提交的 choice 一致；flow-required 终稿 choice 可由入口推导）；整段续写由真实 dryrun 从当前快照逐步校验（错位带源码 1-based 行号）。

### 2.1 三层原位续写（语法示例）
下面的骨架演示“内层退出点续写 → 外层 effect 原位重写 → 最外层新步骤”。**能否在这个退出点截断由未知信息规则决定**（见 2.2 的真实落盘版）。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
activate 63166095                        # 闪刀起动-交闪
chain 9726840 {                          # 闪刀起动-连刀
  chain 26077387 {                       # 闪刀姬-零衣（续写示意层）
    effect {
      resume
      # ① 退出点所在块的剩余步骤（按新信息重写）
      select_card card_id=8491308 count=1 zone=extra index=0   # 闪刀姬-飒天
      place 0
    }
  }
  effect {
    # ② 外层块（连刀）原位重写；可按新信息 if 分叉
    if you_hand_names_any ["灰流丽"] {
      select_card card_id=37351133 count=1   # 闪刀姬-露世
    } else {
      select_card card_id=8491308 count=1     # 闪刀姬-飒天
    }
  }
}
effect { select_card card_id=98338152 count=1 }   # ③ 交闪效果（原位重写）
summon 37351133                          # 闪刀姬-露世
```

### 2.2 真实可落盘的退出点（见神抽 2 后截断）
`闪刀姬-零衣` 的效果本身不抽卡，不能在其中 `return unknown`；真实可截断的退出点放在**绚岚之见神抽 2** 之后（抽卡身份=未知）。这是 staging 快照 + 真实 OCGCORE 验证过的续写形态（测试 `test_card_ref_resume_20261231.py` 同源）：

<!-- dsl-example: {"allow_short": true} -->
```flow
# ygo-flow-text/3.0  # 续写文件：resume 在退出点，前面是已执行骨架
activate 26077387                        # 闪刀姬-零衣
chain 9726840 {                          # 闪刀起动-连刀
  chain 20508881 {                       # 绚岚之见神
    effect {
      resume
      # ① 见神剩余：抽到的卡已可见，选 1 张速攻魔法丢弃
      select_card card_id=98829635 count=1 zone=hand   # 禁忌的圣冠
    }
  }
  effect {
    # ② 连刀：送墓场上 1 张卡，再从额外卡组特召
    select_card card_id=5318639 count=1     # 旋风
    select_card card_id=8491308 count=1 zone=extra index=0   # 闪刀姬-飒天
    place
  }
}
effect {
  # ③ 零衣效果剩余：用 if+assert 核对结果
  if not you_field_empty {
    assert expect=[{"stat":"you_monster_count","cmp":"gte","value":1}]
  } else {
    assert expect=[{"stat":"you_monster_count","cmp":"eq","value":0}]
  }
}
```

### 2.3 效果结算中断后的续写（用户 2027-01-01 裁定：必须保骨架）

上一段在 `effect{}` 里合法未知截断（`return unknown` 写在产生未知的 effect 内）后，`flow_continue` 在下一个结算提示（如 `select_card`）给续写机会。**续写文件必须保留外层动作骨架，把裸 `resume` 放在 effect{} 的退出点**：

<!-- dsl-example: {"allow_short": true} -->
```flow
# ygo-flow-text/3.0  # 续写文件：外层骨架原样保留，resume 在 effect{} 退出点
phase Draw {
  chain 20508881 {                       # 绚岚之见神
    effect {
      option 0
      resume
      select_card card_id=98829635 count=1 zone=hand   # 选丢弃的速攻魔法（新信息已可见）
    }
  }
}
```

- 上一段是顶层动作时去掉 `phase` 行；chain/嵌套 chain 同理：resume 所在层的动作头（activate/chain/summon）原样写回，前面已执行的步骤可省略。骨架必须与上一段尾部 action 链一致（op+卡指称；上一段用 card_id 就写整数/id:n）。
- 续写步骤还可继续写后层 effect 的结算；若续写里再次截断，`return unknown` 写进那一层的 effect{} 最后一行。
- 或者不改正文：对同一模板/库 ref 提交 `resume:true` + `entry`（见 §3）；效果结算中需要重写步骤时先 `from_library` 复制副本再改。

**反例（旧写法，现在报 `text_scope_violation`）**：

<!-- dsl-example: {} -->
```flow-bad
# ygo-flow-text/3.0
select_card card_id=98829635 count=1
```

文件头直接 `select_card` = 没头没尾：结算提示步骤不在任何动作的 effect{}/cost{} 内，解析器不知道它在哪个动作结算里。不要把旧续写改写成「新计划」——把外层动作写回来并在 effect{} 退出点放 resume（如上），或用动态 entry。

## 3. 动态 entry（提交层；不改文件语法）
最终 JSON（或 `flow_tool compile/dryrun/install` 同名参数）给：
`{"flow_file":"library:SkyStriker2026/t1", "resume": true, "entry": "summon id:26077387"}`（`choice` 可省略，由入口推导）。
语义 = 在该步前虚拟插入裸 `resume`：entry 之前是已执行上下文（不执行、不重算资源），从 entry 起按现有 flatten 规则继续。`flow_file` 仍指同一模板/库 ref。

### 3.1 定位器
- **首选**：`<op> [卡名|id:<n>] [#N]`，如 `activate id:63166095`、`chain id:9726840`、`summon id:26077387`、`select_card 闪刀起动-连刀`、`phase Main1`。`#N` 是同名同 op 的第 N 个（1-based 文档序），如 `activate 闪刀起动-交闪#2`。
- **兜底**：`path:steps[3]`、`path:steps[0].follow[1]`（模板步骤树路径）；`n:<N>`（1-based 文档序，编辑后不稳，仅临时用）。
- op 可用：`activate/chain/summon/spsummon/set_monster/set_spell/reposition/attack/battle/mp2/end_battle/end/chain_pass/select_card/option/effect_yes/effect_no/position/place/assert/announce/phase`。`phase` 的标签是阶段名。`option/position/place/...` 无卡选择器，不能带卡名标签。
- **标签必须与模板里该步的卡指称形式一致**：模板用 `card_id` 就写 `id:<n>`；模板用 `card 卡名` 就写卡名；模板用 `names=[...]` 可写列表里的名字或 `[a,b]`。混用（模板是 id、entry 写卡名）会 `entry_not_found`。拿不准时用 `path:steps[i]` 或先 `library_read` 看正文。

### 3.2 前缀安全网（只核对当前 chain/行动骨架）
- 顶层 entry（骨架为空）不检查前缀。
- entry 在 `activate/chain/summon` 的 `effect{}/follow` 内：骨架 = 外层动作头链（如 `activate 交闪 → chain 抹杀`）；必须能证明最内层动作现在**正在结算/在链上**（活动 flow 的 open_actions、`obs.chain`、当前 prompt 的 `params.card`、上次续写期待、本局执行回执）。
- 无正向证据 → `entry_skeleton_unverified`；证据矛盾 → `entry_skeleton_mismatch`（都带行号/期望 vs 实际）——硬拒，不静默降级。更早的前缀步骤不核对，也不做前缀引擎重放；HOPT/资源/时机以当前 obs/offers/当前快照为准。
- **当前 prompt 必须能被 entry 这一步回答**。例如当前 prompt 是 `select_unselect_card` 时，entry 要指向回应它的 `select_card` 步骤（`select_card [卡名或id] count=N`；运行时自动 toggle→finish）；entry 指到已经执行过的上一动作（如 `spsummon`）会 `flow_entry_unmapped`。不要写 `select_unselect_card` 作为步骤（unknown_op）。

### 3.3 冲突矩阵
| 文本里有裸 `resume`？ | 提交参数 | 结果 |
| --- | --- | --- |
| 没有 | 不带 resume/entry | 按普通整份 flow 编译执行 |
| 没有 | `resume:true` + `entry:"..."` | 动态入口：entry 前虚拟 resume，成功 |
| 没有 | `resume:true` 无 entry | `entry_required` |
| 没有 | 只带 entry 无 resume:true | `entry_without_resume` |
| 有 | 不带参数 | 旧语义：文件内裸 resume |
| 有 | `resume:true` 无 entry | 确认旧 marker，可用 |
| 有 | `resume:false` 或带 entry | `resume_marker_conflict` |
| 任意 | resume/entry 类型不对 | `resume_invalid_type` / `entry_invalid_type` |

其它错误：`entry_not_found`（定位不到）、`entry_ambiguous`（选择器匹配多个）、`entry_path_invalid`（path 不合法）、`entry_not_in_action_scope`（entry 指向 if/while 等不允许位置）、`entry_at_flow_start`（entry 指向第一个顶层步骤=不是续写，应直接整份提交）、`entry_scope_unsupported`（首期不支持的位置，如 opp phase 内）、`entry_auto_unsupported`。

### 3.4 可抄示例
模板（同时是 `library:SkyStriker2026/t1` 风格的纯计划；样例正文用 card_id）：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0  # 库模板正文：不写 resume
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
}
activate 63166095                        # 闪刀起动-交闪
effect { select_card card_id=9726840 count=1 zone=deck }
summon 26077387                          # 闪刀姬-零衣
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra }
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
end
```

本局已执行到零衣之前、当前停在 select_idle：提交同一模板 + `resume:true` + `entry:"summon id:26077387"`（或 `path:steps[2]`）。下面用元数据演示“编译这个 entry 后缀”（`dsl-example` 是验证脚本的标注，不是 flow 语法）：

<!-- dsl-example: {"resume": true, "entry": "summon id:26077387"} -->
```flow
# ygo-flow-text/3.0
auto {
  select_card count=min
  select_option index=0
  select_effect_yn yes=true
  select_yesno yes=true
}
activate 63166095
effect { select_card card_id=9726840 count=1 zone=deck }
summon 26077387
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra }
set_spell 98338152
end
```

**反例（entry 指向整份开头）**：entry 指向第一个顶层步骤不是续写，会 `entry_at_flow_start`；完全匹配请直接 `flow_file:"library:<deck>/<id>"`，不要带 resume/entry。

<!-- dsl-example: {"resume": true, "entry": "activate id:63166095", "expect_error": "entry_at_flow_start"} -->
```flow
activate 63166095
effect { select_card card_id=9726840 count=1 zone=deck }
summon 26077387
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra }
set_spell 98338152
end
```

## 4. 先预演，再提交
`{"flow_tool":{"tool":"compile"|"dryrun"|"install","path":"xxx.flow","resume":true,"entry":"activate id:63166095"}}`（或对 `library:` ref 预演）返回 `resume_entry`：`entry_resolved`、`skeleton`、`skeleton_verified/evidence`、`suffix_verified`；错误带模板 1-based 行号。`suffix_verified` 只有在真实 core dryrun 成功时才 true（sidecar 不可用时 false 明示）。

## 5. 常见坑
| 现象 | 原因 | 修法 |
| --- | --- | --- |
| `text_syntax`，片段 `resume {` | 3.0 的 resume 是裸关键字 | 删除花括号；全文件最多一个 |
| `resume_not_in_action_scope` | resume 写在 if/while/branch/scope/opp 内 | 挪到最外层/动作/phase 块 |
| `resume_skeleton_mismatch` | 前缀动作头链与上一段尾部不一致 | 对齐上一段尾部 action 链（op+card_id/名称一致），或改用动态 entry/重新规划 |
| `resume_skeleton_not_cut` | 上一段不是合法未知截断，当前也没有仍在中途结算的中断 flow | 只有 `resolution_cut` 或正在结算的中断（`active_interrupt`）才能保骨架续写；否则写新计划 |
| `text_scope_violation`（文件头裸 `select_card` / 顶层 `return unknown`） | 结算提示步骤或 return unknown 不在 effect{}/cost{} 内；旧式无骨架续写 | 续写文件保留外层动作骨架，在 effect{} 退出点写 `resume` 再写续写步骤；或改用动态 `resume:true`+`entry`；`return unknown` 写进产生未知的 effect{} 最后一行 |
| `entry_at_flow_start` | entry 指向第一步 | 直接整份提交（不带 resume/entry） |
| `entry_not_found` | 标签与模板写法不一致/op 不对/occurrence 超了 | 用模板同样形式（`id:<n>` vs 卡名），或 `path:steps[i]` |
| `entry_required` / `entry_without_resume` | 参数配对错 | `resume:true` 必须带 entry；entry 必须配 `resume:true` |
| `resume_marker_conflict` | 文内已有裸 resume 又带 entry/resume:false | 二选一：文内 resume 则不带 entry；模板续写则删文内 resume |
| `flow_entry_unmapped` | entry 首步对不上当前 prompt/offers | 选一个真能回答当前 prompt 的 entry；`select_unselect_card` 用 `select_card [目标] count=N` 回答，entry 指到该 `select_card` 步骤 |
| `entry_skeleton_unverified` / `entry_skeleton_mismatch` | entry 在 action 内，但当前行动不在飞/证据矛盾 | 确认该动作正在结算；或改用顶层 entry / 新计划 |
