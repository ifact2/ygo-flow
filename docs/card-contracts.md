# 卡牌行为契约（`ygo-card-contract/1`）

> **状态（2027-01-02 更新）**：契约提取器工具 `tools/card_contract_extractor/` 已随本仓库公开（MIT 工具代码，BYO-scripts）；只读加载器 `ygo_flow/card_contracts.py` 也随基础设施公开（数据目錄可配，默认 `<cwd>/card_contracts`）。本仓库**不含**任何契约数据、Lua 脚本、`cards.cdb`、卡名表或卡文；契约由使用者本地生成并自行遵守上游许可。工具用法与完整字段见 [docs/card-contract-extractor.md](card-contract-extractor.md)。

## 0. 一句话

卡牌行为契约要为每张卡预先回答：“这张卡有哪些可选时点/可选执行内容、cost 要不要写/要选什么、effect 里会问哪些 select、候选大致是什么”。它来自 **OCGCore Lua 脚本的静态轻解析**，让写 flow 的人/LLM 与工具层更准确地安排 `chain` / `effect` 里的提示顺序；**契约是辅助，不是权威**——真实 OCGCORE（`ygo-flow-dryrun`）仍是事实层。

## 1. 数据从哪来

- 本仓库只含提取器代码（`tools/card_contract_extractor/build_card_contracts.py`，标准库，不执行 Lua、不联网）。
- 输入由使用者提供：本地 YGOPro 数据目录的 `cards.cdb` 与 `script/c<id>.lua`，按单卡 / `.ydk` 卡组 / `--all` 选择范围。
- 输出写到你指定的本地目录（默认 `./card_contracts/`，已 gitignore）：`contracts/<id>.json` + `index.json`。
- `--calibration FILE` 可选，把一个外部校准 JSON 的 `cards` 映射并入每卡的 `calibration` 字段；未提供时为 `{"status": "static_only"}`。

**数据边界**：OCGCore 脚本与 `cards.cdb` / 卡文 / 卡图归上游与 Konami 所有，各数据源附带自己的许可证（脚本常见为 GPL-2.0 等，以你取得的数据为准），并有 Konami 内容的版权约束。本仓库不打包、不代为分发这些素材；**由它们派生的契约 JSON 请仅本地使用，不要再分发**。本仓库测试只用自编的合成 Lua 与合成数据库。

## 2. 契约的结构

- `schema`：`ygo-card-contract/1`，`schema_version = 1`；`extractor.version` 记录提取器版本。
- `contracts/<id>.json`：`card`（id/name/type/type_names/race/attribute/setcode/atk/def/level/desc）、`source`（脚本文件与 sha256、cdb sha256）、`timings`（时点/模式/强制与否/区域/次数限制 + 可选 `spsummon` 元数据）、`cost`（cost 动作与其中会问的选择）、`prompts`（prompt/phase/function/line/players/zones/min/max/filter/options/note…；可带 `branch_path`/`branch_condition`/`branch` 与 `implicit`）、`branches`（分支摘要）、`spsummon`（目标/落位 prompt 计数）、`effect_numbers`（`ygo-card-effect-numbers/1`：卡文序号→引擎 desc 的 `numbers`/`conflicts`/`unmapped`）、`extraction`（complete / partial / unknown，解析不了不猜）、`chain`（速度提示）、`summary`、`calibration`。
- `index.json`：`ygo-card-contract-index/1`，按 id 列出 name/types/extraction/calibration/summary/ref；增量运行会合并已有索引。
- 字段级说明与示例占位见 [docs/card-contract-extractor.md](card-contract-extractor.md) §3。

### `flow_supported` 的语义

`prompts[].flow_supported` 是**提取器版本的静态提示**，不是引擎判定。引擎对 `aux.SelectSameCount` / `SelectSubGroup` 发出 `select_unselect_card`；当前 ygo-flow 3.0 用现有 **`select_card` 步骤**回答它（运行时按目标卡逐张 toggle，不新增 op），所以提取器把这类 prompt 标为 `flow_supported: true` 并附说明。旧提取器版本产出的 `false` / “不支持”字样只是历史静态信息；请以你使用的 ygo-flow 版本、flow 规范与真实引擎为准。

## 3. 真实验证与校准（不属于本仓库）

- `extraction.status=complete` 只表示“静态解析没有缺口”，**不代表**卡效已在真实引擎中验证；`partial` / `unknown` 需要用卡文与真实推演核实。
- 上层集成宿主可以对契约做真实引擎对照：捕获对局快照，驱动 [ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun) sidecar 跑固定场景，比对真实 prompt 序列与静态契约，并把结果作为外部校准 JSON 并入。该流程需要真实快照与 sidecar，**不在本仓库**；本仓库也不提供校准脚本、场景或数据。
- 你可以用自己的合法快照与引擎结果生成校准 JSON，经 `--calibration` 合并；状态字段（如 `verified` / `corrected` / `static_only` / `mismatch`）由你的校准流程定义。

## 4. 参考控制器中的集成方式（不在本仓库）

公开仓库只含提取器与只读加载器；下面描述的是上层集成宿主如何使用契约，供设计参考（可选集成）：

1. 按需查询：给 agent 一个 `card_info` 工具，返回指定卡的卡文摘要 + 提取/校准状态 + 时点/cost/prompts 摘要。
2. 编写提示注入：在写 flow 的提示里附当前卡组相关卡的紧凑契约摘要（带 token 预算），只读、不改判定。
3. 失败归因：编译/运行期报 `prompt_mismatch` / `step_no_legal_mapping` / `resolution_incomplete` 时，按照 trace/连锁中出现的卡追加契约说明文本；归因是附加信息，不改变 `ok`、错误码或安装判定。

这些集成属于上层业务/宿主设计，本仓库不包含；接入时应保持“契约只读、引擎为准”。

公开只读加载器 API（`ygo_flow.card_contracts`）：`load_index(reload=False)`、`all_cards()`、`load_contract(card_id)`、`find_refs(ref)`、`effect_numbers(card_id)`、`set_data_dir(path=None)`；默认目录 `<cwd>/card_contracts`（环境变量 `YGO_CARD_CONTRACTS_DIR`）。没有数据时加载器返回空/None，`effect=N` 在编译期报带行号的 `effect_number_contract_missing`。

## 5. 边界与风险

- 静态轻解析对复杂动态 filter、组选变量、深层 helper 只能标 `dynamic` / `unknown` 并保留 raw；**契约可能不完整，不能当规则权威**。
- 抽取只覆盖被选中的卡（单卡 / 卡组 / `--all`）；卡组外卡需自行指定。
- 不执行脚本、不做结算；prompt 顺序/分支是静态近似，真实分支以引擎为准。
- `select_unselect_card` 在 ygo-flow 3.0 由 `select_card` 步骤映射；早期文档“DSL 不支持”的说法已过时。
- 生成数据含派生卡文/卡名/脚本片段：不要再分发；不要把默认输出目录提交进版本库。

## 6. 验证与来源

- 公开单测：`tests/test_card_contract_extractor.py`（临时目录合成 `cards.cdb` + 合成 Lua；覆盖提取、索引、卡组选择、校准合并、错误退出、确定性）。命令：`python -m unittest discover -s tests`。
- 真实卡库端到端验证只在使用者自己的本地环境按真实数据运行，材料不随公开仓库分发。
- 上游参考：[ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun)（真实引擎推演，AGPL-3.0-or-later）。
