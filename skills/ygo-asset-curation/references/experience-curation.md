<!-- SPDX-License-Identifier: MIT -->
# 策略脚本整理规则（分册）

读本册的时机：复盘要输出 `experience_candidates`、停用/恢复经验资产，或发现多个策略脚本规则重叠/冲突时。接口与 META 权威是根 `AGENTS.md`「经验即脚本」与 `the integrating host's strategy layer (optional)`；本册只讲整理。

## 1. 唯一性
- 一个策略脚本 id = 一个可执行判断（一个 `when/trigger` + 一个 action 模板 + 自己的 confidence 计算）。
- 不允许两个脚本只在措辞上不同、覆盖同一场景同一动作；先找现有 id/claim 与 action 重叠，再决定新建或合并。
- 一个脚本内不要塞多个互相独立的判断分支来“顺便覆盖”；evaluate 可以按场况计算 base，但 `suggested_choice`/`matched_pattern` 应只对应一条明确规则。
- `id` 必须等于文件名去 `.py`，`axis` 必须等于轴目录（`general` 除外）；`META['id']`、`META['axis']`、`META['kind']`、`META['mode']`、`META['auto宿主策略层']`、`META['prompts']`、`META['when']`、`META['trigger']`、`META['claim']`、`META['source']`、`META['handling']` 至少齐全（见 `references/meta-guide.md`）。
- 按轴不按卡组：目录 `knowledge/p6/revisions/<rev>/experiences/<axis>/<id>.py`；通用放 `general/`；旧 deck 级 `experience.json` 不再新增。

## 2. 新建 vs 合并
| 情况 | 动作 |
| --- | --- |
| 新场景/新动作模板，现有脚本没有覆盖 | `experience_candidates` 新 id（`exp.review.<name>`，必须新） |
| 现有脚本的判断只是前提更窄/动作相同 | 优先改现有脚本的 `when/trigger` 或补 `axes/<axis>/knowledge.json`，不复制脚本；如必须新 id，旧脚本 `deprecate` + `replaced_by` |
| 现有脚本被本局证伪 | `asset_actions` `{kind:"experience", id, action:"deprecate", reason, replaced_by?}`；不要手填统计 |
| 现有脚本需要但曾被误废 | `asset_actions` `restore` |
| 现有脚本有多个 `kind`/动作混杂 | 拆成多条脚本（一条一个决策），并废弃旧的混合脚本 |
| 规则是统计性、无法可靠代码化 | 保留脚本文件并标 `mode=deferred, executable=False, reason/destination/handling`；不静默丢弃、不作为可执行经验注入 |

## 3. 可执行脚本的验收
- `mode=decision` 且 `auto宿主策略层=True` 才可走 Mode B 直通；否则 advisory（只积累/注入，不接管）。review 新经验默认 `auto宿主策略层=false`，除非确有把握明确写 `true`。
- `evaluate(ctx)` 自行判断适用性，返回 `matched_pattern` + `suggested_choice`（offer id 列表）+ 自己的 `confidence`；不适用返回 `{"matched_pattern": None, "confidence": 0.0}`。
- 不能用脚本硬编码统计数字；置信度基数和历史统计用 `exp_common.blend_confidence(base, ctx['experience_stats'][META['id']])`，由运行期记账。
- 冲突/非法/低置信会回退 LLM/WindBot（Mode B 安全网）；禁止绕过 `宿主策略层.validate_choice`。
- 共享函数放 `<axis>/_shared/`（或 `general/_shared/`），不要复制到每个脚本；共享库走同一 AST 沙箱，不要求 `evaluate`。

## 4. 复盘候选字段（review 输出）
- `experience_candidates` 只允许：`id, axis, kind, claim, prompt, when, action, why_new`（必填）；可选 `role, cards, auto宿主策略层, base_confidence`。
- `action` 只能选：`prefer_names` / `forbid_names`（`names`, `fallback_end`；`prefer_names` 另可写 `kinds`：offer 类型数组如 `["activate"]`=发动/使用、`["sset"]`/`["mset"]`=盖放，必须与 claim 的动作一致）、`choose_battle`、`choose_attack`、`end`。不要写未列字段（如 confidence/applications/status/evidence）。
- `when` 只允许 prompt_in/phase_in/turn_player/you_lp_lte/you_lp_gte/you_deck_count_lte/you_deck_count_gte/opponent_field_empty/opponent_monster_count_gte/you_hand_names_any/you_hand_names_none/opponent_archetype_in/opponent_archetype_source_in/opponent_archetype_confidence_gte/opponent_axis_in/opponent_axis_confidence_gte；`prompt_in` 写了必须包含 `prompt`。
- `why_new` 必填，写清与既有脚本的差异/合并对象；`claim` 是原文经验，最终由 `experience_codegen.render_experience_script` 生成脚本文件。

## 5. 何时 deprecate
- 被本局真实对局证伪（前提失效、动作错误、造成负收益）、或已被新脚本/新前提替代、或只是重复冗余时：用 `asset_actions.deprecate`，`reason` 写证据与替代关系（可加 `replaced_by`）。
- 不要因为暂时没命中就 deprecate（冷启动统计少是正常）；看前提是否被证伪或规则是否过时。
- 不删除脚本文件；deprecated 后运行时不评估/不注入/不安装，catalog 默认排除。

## 6. 验证与测试（持久化前）
1. 用现有脚本加载器解析（META 齐全、id/axis 一致、evaluate 可导入、AST 沙箱通过）。
2. 跑策略脚本相关离线测试：这些测试属于集成宿主自己的测试套件（公开仓库不包含）；review 生成脚本的路径还要过宿主 review 用例。
3. 新脚本先 `auto宿主策略层=false`（advisory）积累，或在确有把握时显式 `auto宿主策略层=true`；绝不手填 wins/losses/applications。
4. 失败 → 不持久化，修脚本或改回 deferred。

## 7. 反例
- 一个脚本里写“若 A 则选 X，否则选 Y”两套规则 → 拆开或只保留一条；并确认不适用时返回 no-match。
- 为同一 select_chain 场景同时新增两个只差措辞的 forbid_names 脚本 → 合并到旧脚本或废弃旧的。
- 把 deck 名写进脚本路径/字段 → 必须按轴；通用逻辑放 `general/`。
- 直接手写 applications/wins 数字 → 禁止，运行期自动记账。