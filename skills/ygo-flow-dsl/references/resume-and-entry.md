<!-- SPDX-License-Identifier: MIT -->
# resume-and-entry — 动态 entry（唯一续写方式）

> 本册是 `ygo-flow-dsl` 的续写分册（load_skill id `ygo-flow-dsl-resume`）。
> **2027-01-01 用户裁定：手写 resume 渠道已关闭。** flow 文件是纯计划模板；续写只在提交 JSON 用 `resume:true` + `entry` 动态指定起点，模板不复制、不改正文。样例由 `scripts/validate_examples.py` 离线 compile 验证。

## 1. 原则与分工
| 场景 | 用法 |
| --- | --- |
| 库模板完全匹配当前局面 | 直接 `flow_file:"library:<deck>/<id>"`（整份从头执行，不带 resume/entry） |
| 同一模板本局已执行到中途，只想从当前中断点继续 | `flow_file` 指同一模板/库 ref + 顶层 `"resume":true` + `"entry":"<定位器>"`；**不复制、不改正文** |
| 模板缺卡/需删换步骤 | `flow_tool write` 带 `from_library` 复制副本，最小改动后提交副本（不写 resume） |
| 上一段计划在结算提示中断，下一段要接管 | 同一模板/库 ref + `resume:true` + `entry` 指向**能回答当前 prompt 的步骤** |
| 没有执行过前缀/主干不匹配 | 不要 resume；重新规划一份新 flow |

**库 flow = 纯计划模板**：正文不写 `resume`；保存/宿主 promote 会剥 `resume` 元数据，但模板本来就不得带。
- 文本里写 `resume`（裸关键字或 `resume { ... }`，顶层、phase、chain、`effect{}` 内都一样）→ `text_resume_dynamic_only`（带 1-based 行号/片段）。
- JSON 的 `resume` 元数据（旧库存量/手写 JSON 绕过）→ compile/install 拒 `resume_dynamic_only`；`flow_tool`、`flow_file`、`library:` 提交同样被拒。
- `allow_short` 续写路径同样拒绝文本 resume：不再有「文内 resume 保骨架」通道。结算提示步骤仍只能写在触发它的 `effect {}` / `cost {}` 内（文件头裸写报 `text_scope_violation`）。
- 历史数据兼容：观战/历史记录仍正常显示旧的 resume 文本；但旧 resume flow 不能再提交/编译/安装。

## 2. 反例：手写 resume 已被拒
<!-- dsl-example: {"expect_error": "text_resume_dynamic_only"} -->
```flow-bad
# ygo-flow-text/3.0  # 反例：flow 文件里写 resume
activate 26077387
effect {
  resume
  select_card card_id=98829635 count=1 zone=hand
}
```

JSON 里保留 `resume` 元数据同样被拒（compile/install；例如旧库/手写 JSON）：

<!-- dsl-example: {"expect_error": "resume_dynamic_only"} -->
```flow-bad
{"schema":"ygo-flow/1","id":"bad","deck":"SkyStriker2026","resume":{"mode":"nested"},"steps":[{"op":"activate","card_id":63166095}]}
```

为什么：resume 写在 flow 文件里等于把中断点焊死在模板中，这份 flow 不修改就无法复用；续写需求一律走提交参数。

## 3. 动态 entry（提交层；不改文件语法）
最终 JSON（或 `flow_tool compile/dryrun/install` 同名参数）给：
`{"flow_file":"library:SkyStriker2026/t1", "resume": true, "entry": "summon id:26077387"}`（`choice` 可省略，由入口推导）。
语义 = 在该步前虚拟插入 resume：entry 之前是已执行上下文（不执行、不重算资源），从 entry 起按展平规则继续（本块剩余→逐层出块→外层后续）。`flow_file` 仍指同一模板/库 ref。

### 3.1 定位器
- **首选**：`<op> [卡名|id:<n>] [#N]`，如 `activate id:63166095`、`chain id:9726840`、`summon id:26077387`、`select_card id:98829635`、`phase Main1`。`#N` 是同名同 op 的第 N 个（1-based 文档序），如 `activate 闪刀起动-交闪#2`。
- **兜底**：`path:steps[3]`、`path:steps[0].follow[1]`（`phase` 块内是 `path:steps[i].steps[j].follow[k]`）；`n:<N>`（1-based 文档序，编辑后不稳，仅临时用）。
- op 可用：`activate/chain/summon/spsummon/set_monster/set_spell/reposition/attack/battle/mp2/end_battle/end/chain_pass/select_card/option/effect_yes/effect_no/position/place/assert/announce/phase`。`phase` 的标签是阶段名。`option/position/place/...` 无卡选择器，不能带卡名标签。
- **标签形式必须与模板里该步的卡指称一致**：模板用 `card_id=63166095` 或裸整数，就写 `id:63166095`；模板写卡名就写卡名；模板用 `names=[...]` 可写列表里的名字或 `[a,b]`。混用（模板是 id、entry 写卡名）会 `entry_not_found`。`id:<n>` 也兼容裸整数糖与 `names=[<整数>]`（2027-01-02 修复：模板 `select_card 9726840` 解析为 `names=[9726840]`，entry `select_card id:9726840` 可命中，不再误报 `entry_not_found`）。拿不准时用 `path:` 或先 `library_read` 看正文。

### 3.2 前缀安全网（只核对当前 chain/行动骨架）
- 顶层 entry（骨架为空）不检查前缀。
- entry 在 `activate/chain/summon` 的 `effect{}/follow` 内：骨架 = 外层动作头链（如 `activate 交闪 → chain 抹杀`）；必须能证明最内层动作现在**正在结算/在链上**。**正向在飞证据** = 活动 flow 的 open_actions、`obs.chain`、当前 prompt 的 `params.card`、resolution_cut 尾链；骨架最内层必须与其中之一一致（2027-01-02：照【决策上下文】在飞栈的 name+id 写）。
- **历史回执（receipts）不是在飞证据**（2027-01-02）：本局已执行动作的回执只证明「曾经发动过」，不证明「现在在飞」。存在正向在飞证据时，骨架只匹配某条已结算回执 → `entry_skeleton_mismatch`（消息区分「当前在飞」vs「历史已结算回执」，带卡名+id）。回执仅在**没有任何正向在飞证据**（open_actions/obs.chain/params.card 全空，如已完成 flow 的续写）时作兜底证据。
- 无正向证据 → `entry_skeleton_unverified`；证据矛盾 → `entry_skeleton_mismatch`（都带行号/期望 vs 实际/卡名+id）——硬拒，不静默降级。更早的前缀步骤不核对，也不做前缀引擎重放；HOPT/资源/时机以当前 obs/offers/当前快照为准。
- **当前 prompt 必须能被 entry 这一步回答**。例如当前 prompt 是 `select_unselect_card` 时，entry 要指向回应它的 `select_card` 步骤（`select_card [卡名或id] count=N`；运行时自动 toggle→finish）；entry 指到已经执行过的上一动作（如 `spsummon`）会 `flow_entry_unmapped`。不要写 `select_unselect_card` 作为步骤（unknown_op）。
- **动作骨架必须带卡指称**（op+卡名/card_id）。若看到旧状态缺陷 `resume_skeleton_identity_missing` / 期望骨架只有裸 `activate`：不要往文件里写裸 activate；改用顶层 entry 或普通单步回答（writer 现在保证 open_actions 都带卡指称）。
- **prompt 来自 flow 外的新动作时**（gate-skip 后的普通单步/WindBot 动作/对方动作）：旧 flow 不应再消费这个 prompt，宿主控制器 会退役旧 flow；此时直接按普通单步回答（给合法 `choice`），或提交新 flow/动态 entry 指向**新动作**（模板里该新动作的 action 头 + `effect{}` 内 `select_card ...` 步骤）。不要给旧动作补 `select_card`。

### 3.3 冲突/参数矩阵
| 文本/JSON 里有 resume？ | 提交参数 | 结果 |
| --- | --- | --- |
| 没有 | 不带 resume/entry | 按普通整份 flow 编译执行 |
| 没有 | `resume:true` + `entry:"..."` | 动态入口：entry 前虚拟 resume，成功 |
| 没有 | `resume:true` 无 entry | `entry_required` |
| 没有 | 只带 entry 无 resume:true | `entry_without_resume` |
| 有（文本裸 resume / `resume{}`） | 任意 | 拒绝 `text_resume_dynamic_only`（flow 文件保持纯计划） |
| 有（JSON `resume` 元数据） | 任意 | 拒绝 `resume_dynamic_only`（compile/install） |
| 任意 | resume/entry 类型不对 | `resume_invalid_type` / `entry_invalid_type` |

其它错误：`entry_not_found`（定位不到）、`entry_ambiguous`（选择器匹配多个）、`entry_path_invalid`（path 不合法）、`entry_not_in_action_scope`（entry 指向 if/while 等不允许位置）、`entry_at_flow_start`（entry 指向第一个顶层步骤=不是续写，应直接整份提交）、`entry_scope_unsupported`（首期不支持的位置，如 opp phase 内）、`entry_auto_unsupported`。

### 3.4 可抄示例
模板（纯计划；`library:SkyStriker2026/t1` 风格，正文用 card_id）：

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0  # 库模板正文：不写 resume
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
activate 63166095
effect { select_card card_id=9726840 count=1 zone=deck }
summon 26077387
activate 26077387
effect { select_card card_id=63288573 count=1 zone=extra }
set_spell 98338152
end
```

**结算中断示例**：上一段在见神（绚岚之见神 20508881）抽卡后合法未知截断，当前 prompt=select_card。模板保持纯计划：

<!-- dsl-example: {} -->
```flow
phase Draw
chain 20508881 {
  effect {
    option 0
    select_card card_id=98829635 count=1 zone=hand
  }
}
```

提交 `{"flow_file":"library:SkyStriker2026/t1","resume":true,"entry":"select_card id:98829635"}`（entry 指向能回答当前 select_card 的步骤；`choice` 可省），编译出的后缀只有 `select_card`（`allow_short` 续写路径由真实引擎证明把中断动作推进到结算完成；sidecar 不可用时 `suffix_verified=false` 明示）：

<!-- dsl-example: {"resume": true, "entry": "select_card id:98829635", "allow_short": true} -->
```flow
# ygo-flow-text/3.0
phase Draw
chain 20508881 {
  effect {
    option 0
    select_card card_id=98829635 count=1 zone=hand
  }
}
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

### 3.5 决策上下文（2027-01-02：事前明确决策时刻）
每个进 LLM 的决策点，提示顶部带【决策上下文】块（`the integrating host's decision-context module (optional)`），让模型第一次就写对，而不是写完才被拒：
- **决策 KIND**：phase_plan（阶段规划 authoring）/ llm_replan（结算提示中断重规划）/ llm_continue（结算续写或自由续写）/ opponent_response（对方回合响应）/ 结算回答 / 自由决策。
- **在飞栈（name+id）**：当前正在结算的行动，证据优先 open_actions → obs.chain → params.card，如 `activate 闪刀起动-连刀(9726840)`。**续写/重规划的 entry 与骨架最内层必须等于它**（sky-03 误把在飞连刀 9726840 当成已结算交闪 63166095，多耗两轮重试）。
- **触发卡/效果 + 选择语义**：卡牌契约归因（当前提示来自哪张卡的效果结算）+ 候选区域/数量/用途。
- **因果链**：你上一步声明 → 引擎推送的 prompt 序列 → 当前决策点。
骨架校验配套收紧：历史已结算回执（receipts）不得冒充在飞证据——存在正向在飞证据时，骨架只匹配某条历史回执 → `entry_skeleton_mismatch`（消息带卡名+id，区分「当前在飞」vs「历史已结算回执」）；回执仅在无任何正向在飞证据时兜底（已完成 flow 的续写）。`id:<n>` 定位器兼容裸整数糖 `names=[<整数>]`。

## 4. 先预演，再提交
`{"flow_tool":{"tool":"compile"|"dryrun"|"install","path":"xxx.flow","resume":true,"entry":"activate id:63166095"}}`（或对 `library:` ref 预演）返回 `resume_entry`：`entry_resolved`、`skeleton`、`skeleton_verified/evidence`、`suffix_verified`；错误带模板 1-based 行号。`suffix_verified` 只有在真实 core dryrun 成功时才 true（sidecar 不可用时 false 明示）。模板文件本身不含 resume。

## 5. 常见坑
| 现象 | 原因 | 修法 |
| --- | --- | --- |
| `text_resume_dynamic_only`（片段 `resume` 或 `resume {`） | flow 文件里写了手写 resume（顶层/phase/chain/effect 内） | 删掉 resume；flow 保持纯计划；续写用提交 JSON `resume:true`+`entry` |
| `resume_dynamic_only` | JSON flow 带 `resume` 元数据，或模板正文已有 resume 又做动态 entry | 删掉 flow 的 resume 元数据（库 flow=纯计划）；动态 entry 只写提交层参数 |
| `text_scope_violation`（文件头裸 `select_card` / 顶层 `return unknown`） | 结算提示步骤或 return unknown 不在 effect{}/cost{} 内；旧式无骨架续写 | 写进触发动作的 `effect {}`/`cost {}`；结算中断续写用动态 entry（不要写文件内 resume） |
| `resume_invalid_type` / `entry_invalid_type` | 提交层类型错 | resume 必须布尔；entry 必须字符串 |
| `entry_required` / `entry_without_resume` | 参数配对错 | `resume:true` 必须带 entry；entry 必须配 `resume:true` |
| `entry_at_flow_start` | entry 指向第一步 | 直接整份提交（不带 resume/entry） |
| `entry_not_found` | 标签形式与模板写法不一致 / op 不对 / occurrence 超了 | 用模板同样形式（`id:<n>` vs 卡名），或 `path:...` / `n:<N>` |
| `entry_ambiguous` | 同一选择器匹配多个步骤 | 加 `#N`（1-based 文档序）或 `path:` 消歧 |
| `entry_path_invalid` | path 不是模板步骤路径 | 用 `path:steps[i]` / `path:steps[i].follow[j]`（phase 内 `steps[i].steps[j].follow[k]`） |
| `entry_not_in_action_scope` | entry 指向 if/while/branch/scope/opp 假设块内 | 指向最外层 steps、行动 follow 或 phase 块内允许的步骤 |
| `entry_scope_unsupported` | entry 在 opp phase 等首期不支持的位置 | 改用 `path:` 或重新规划 |
| `entry_skeleton_unverified` / `entry_skeleton_mismatch` | entry 在 action 内，但当前行动不在飞/证据矛盾；或骨架只匹配历史已结算回执（receipts）而正向在飞证据（open_actions/obs.chain/params.card）指向别的卡 | 照【决策上下文】在飞栈 name+id 写骨架；确认该动作正在结算；或改用顶层 entry / 普通单步 / 新计划 |
| `flow_entry_unmapped` | entry 首步对不上当前 prompt/offers | 选一个真能回答当前 prompt 的 entry；`select_unselect_card` 用 `select_card [目标] count=N` 回答，entry 指到该 `select_card` 步骤 |
| 写裸 `activate` 才能匹配期望骨架 | 旧状态缺陷（open_actions 丢卡指称）；或 `resume_skeleton_identity_missing` | 不要写裸 activate；用顶层 entry / 普通单步；当前 writer 已保证 open_actions 带卡指称 |
| 结算提示被旧 flow 误消费（`resolution_incomplete`，但 prompt 其实来自 flow 外新动作） | gate-skip/普通单步/WindBot 在活跃 flow 外发动了动作 | 旧 flow 已退役；按普通单步回答当前 prompt，或新 flow/动态 entry 指向新动作（不要给旧动作补 select_card） |
