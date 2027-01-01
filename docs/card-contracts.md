# 卡牌行为契约库（2027-01-01）

> **文档状态：文档反映 2027-01-01 设计；仓库代码为 2026-12-27 骨架，同步进行中。**
> 契约库实现在私有 YgoPlayer 主仓（**不在本仓库**）。本文件只描述设计与边界，不包含实现代码或测试。

## 0. 一句话

为每张卡预先给出“有哪些可选时点/可选执行内容、cost 要不要写/要选什么、effect 里会问哪些 select、候选是什么”。数据来自 **OCGCore Lua 脚本的静态轻解析**，再用**真实引擎 dryrun 推演**校准；它让 LLM 更准确地写 `chain`/`effect` 的提示顺序，并在编译/运行期失败时指出是哪张卡造成的。**契约是辅助不是权威**：真实 OCGCORE 仍是事实层。

## 1. 数据与 schema

- 位置：私有主仓的卡牌契约模块（不在本仓库）
  - `schema`：`ygo-card-contract/1`，`schema_version = 1`；抽取器版本在 `extractor.version`；每卡记录源 Lua sha256 与 cdb sha256。
  - `contracts/<id>.json`：每卡完整契约（`card` 卡文/类型、`extraction`、`chain`、`timings`、`cost`、`prompts`、`summary`、`calibration`）。
  - `index.json`：索引（id/name/types/extraction/calibration/ref）。
  - `calibration/<Deck>.json`：真实推演校准源（schema `ygo-card-contract-calibration/1`），构建时并入每卡 `calibration`。
- 覆盖：六套卡组 main+extra 并集 **172 张**。抽取状态 complete 156 / partial 16 / unknown 0；SkyStriker 2026 的 33 张：complete 32 / partial 1。`--all` 可扩展到全部约 13,831 个 Lua 脚本（体积显著增大，未纳入提交）。
- 关键字段：
  - `timings[]`：effect、mode（activation/ignition/quick_*/trigger_*/continuous/static）、events/phases（`EVENT_*`/`PHASE_*`）、hint_timings、range、property_flags、`forced`（能判定 true/false，否则 null）、`SetCountLimit`、`text`。
  - `cost{eN}`：`has_cost`、`actions`（解放/丢弃手牌/送去墓地/支付LP/取除超量素材等）、`prompts`（cost 阶段的选择）、`selection`、`raw`。
  - `prompts[]`：`prompt`（select_card / select_yesno / select_option / select_unselect_card / …）、`phase`（cost/target/operation）、`function`/`line`、`players`/`zones`、`min`/`max`、`filter{text,quality,raw}`、`hint`、`option_count`/`options`、`flow_supported`（false = 当前 DSL 不支持，如 `select_unselect_card`）。
  - `extraction`：status complete/partial/unknown、notes、unresolved（未解析函数）等——**解析不了不猜**。

## 2. 静态提取（私有主仓抽取脚本）

- stdlib Lua 轻解析：去注释、按行识别 `function <name>(...) ... end` 顶层函数；在 `initial_effect` 中找到 `Effect.CreateEffect`，收集 `SetType/SetCode/SetProperty/SetRange/SetHintTiming/SetCountLimit/SetCost/SetTarget/SetOperation/SetCondition` 到 `RegisterEffect` 为止，并处理 `eN:Clone()`（继承+覆盖）。
- cost：`SetCost` 函数体内 `REASON_COST` 动作 + 其中所有选择 prompt；`aux.bfgcost` 等内置 cost 直接标注。
- target/operation：在同一函数体（及调用的脚本 helper，递归深度 ≤ 4）扫描 `Duel.SelectMatchingCard/SelectTarget/SelectYesNo/SelectEffectYesNo/SelectOption/SelectPosition/SelectReleaseGroup/SelectTribute`、`aux.SelectFromOptions/SelectSameCount/…`、`group:Select` / `group:SelectSubGroup`；解析 filter（含 `aux.NecroValleyFilter` 等包装、`Card.IsX` 内置谓词、嵌套 `Duel.IsExistingMatchingCard`），翻译成中文谓词；复杂/动态/未解析 filter 标 `dynamic`/`unknown` 并保留 raw。
- 触发时点：`SetType` 判效果大类/强制/可选；`SetCode` 的 `EVENT_*`/`PHASE_*` 与 `SetHintTiming` 的 `TIMING_*` 保留原 token 并给中文文本；`SetRange` 标适用区域。
- 连锁可用性：按 cdb `type` 位给出速度/是否可在连锁窗口使用。
- 运行：抽取脚本支持按卡组 / 单卡 / 全库等范围（`--all`）与输出目录参数（私有主仓，不在本仓库）；可重跑（同一输入输出哈希一致）。

## 3. 真实推演校准（私有主仓脚本）

- 启动本地 dryrun sidecar（由 [ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun) 构建），用真实对局快照跑固定场景，记录 trace prompt 序列/错误，并与静态契约对照。缺本地资产时安全跳过（CI 无副作用）。
- SkyStriker 2026 的 33 张结果：**verified 12 / corrected 1 / static_only 20 / mismatch 0**。
  - verified：真实推演观测到的 prompt 全部在静态契约内（成金哥布林、强欲而贪欲之壶、交闪、连刀、零衣、见神、旋风、禁忌的圣冠、抓锚、大黄蜂浮游单元、燎里、零露等）。
  - corrected：`闪刀亚式-双纽闪门` —— 静态 v1 把 `aux.SelectSameCount` 记为 `select_card`；真实引擎观测为 **`select_unselect_card`**，而当前 `ygo-flow/1` 不支持该 prompt（dryrun 报 `unsupported_prompt`）。抽取器已改为 `select_unselect_card` + `flow_supported=false`，契约标记 corrected。
  - static_only（当前本地快照无法隔离/触达其结算 prompt）：灰流丽、增殖的G、幽鬼兔、屋敷童、小丑与锁鸟、增援、闪刀姬-飒天/魁奈/露世、烙印龙 白界龙 等；保留静态契约并明确标 static_only。
- 校准只覆盖能观测到的卡级 prompt；可选触发在 dryrun 中由 `auto.select_effect_yn` 自动接受，`select_unselect_card` 等特殊 prompt 作为额外观测记录，不冒充卡级 select 契约。

### 落位契约实证（零衣 → 雫空）

- 在 sky-20 起始快照上执行零衣 → 雫空：EMZ 落位的真实 offers 是“位置 4（怪兽区）格 5/6”；`place 0` 序号与 `place zone=monster column=5|6` 均成功，`place` 省略走机械默认首个合法位置也成功。
- `place zone=extra column=0` 是**错误的**：`extra` 映射 location 64（额外卡组），而 EMZ 属于场上位置（location 4）。规范/skill 已把示例改为 `place 0` 并加辨析（不改 `place` 语义）。

## 4. 运行期集成：三层注入 + 归因

1. **`flow_tool card_info`**：`{"flow_tool":{"tool":"card_info","card":"闪刀起动-连刀"}}`（`name`/`id`/`query` 均可）。返回卡文摘要、提取/校准状态、契约摘要（时点/cost/prompts）、真实推演观测与备注；库未收录时回退 `card_lookup` 卡文并明确“契约未覆盖”。
2. **authoring 提示注入**：phase_plan、流程中断后的重规划、流程续写三类 authoring prompt 自动附当前卡组核心卡紧凑摘要；预算 `YGO_CARD_CONTRACT_INJECT_TOKENS` 默认 2600（按项目保守估算器：CJK 1.5 字/token、其他 4 字符/token）。SkyStriker 实测 33/33 张、约 4011 字符、估算 1358 tokens。提示首行声明“不写 chain/auto.select_chain 就不会连锁；combo 要自己写”。注入只读、不改变执行。
3. **编译/运行期归因**：`prompt_mismatch`/`step_no_legal_mapping`/`resolution_incomplete`/`unsupported_prompt` 且当前 prompt 是结算 prompt 时，基于 dryrun trace 中最后出现的相关卡或运行期 `obs.chain` 顶层，给错误追加 `card_attribution` 并把文本并入 `message`；运行期写入 `last_interrupt.card_attribution`、`flow_interrupt` 事件与 timeline，重规划提示也带上。**归因只读、advisory**：不改变 `ok`/错误码/flow 安装判定；对 `select_unselect_card` 明确提示“不是 DSL 原语，不能靠写 effect/auto 覆盖”。

## 5. 风险与边界

- 契约来自 Lua 轻解析：复杂动态 filter/分支标 dynamic/unknown；卡组外卡未抽取（`--all` 可扩展）；**契约可能不完整，不能作为规则权威**。
- 校准只覆盖本地快照可达的 prompt；static_only 卡片没有真实对照；攻击/对方回合/手坑场景未纳入本轮。
- `select_unselect_card`（SelectSubGroup/SelectSameCount）当前 DSL 不支持，相关卡只能换线或不发动，契约已标 `flow_supported=false`。
- 2027-01-01 用户裁定：flow 必须由 Agent 主动提交才生效；留存 flow 库不自动安装/注入（`flow_install` / `library_list/library_read` / `library:<deck>` 显式提交三条合法路径）。
- **数据许可**：契约 JSON 含从 cdb/Lua 提取的卡文、效果文本与卡名/卡号，属于 Konami/ProjectIgnis 素材，受版权与上游许可约束。**不要原样公开这些数据**；公开版本应改为“生成器 + 用户自备 cards.cdb/Lua 本地生成”，或只保留不含卡文的结构化统计。本仓库不包含任何契约数据。

## 6. 验证与来源

- 主仓测试：契约生成/注入/归因、flow 库访问，以及编译与运行期一致性均有离线单测（私有主仓，不在本仓库）。
- 主仓文档：契约库设计、验证记录、完整卡牌解析与真实快照复现材料保存在私有主仓（不随本仓库分发）。
