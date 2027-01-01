# Changelog

本仓库的变更记录。仓库处于**高频开发状态**：main 直推、无版本化发布、无稳定性保证；API/DSL 可能随时变化。

## 2027-01-01 — 卡牌契约提取器工具开源（数据不公开）

- 新增 `tools/card_contract_extractor/build_card_contracts.py`（MIT 工具代码）：从使用者自备的 YGOPro 数据目录（`cards.cdb` + `script/c<id>.lua`）静态抽取 `ygo-card-contract/1` 行为契约；仅标准库、不执行 Lua、不需要决斗引擎。BYO-scripts：仓库不带脚本、卡库、卡文或生成数据。
- 输出：`<out>/contracts/<id>.json` + `<out>/index.json`；默认 `<cwd>/card_contracts/` 已加入 `.gitignore`。支持 `--card` / `--deck`（`.ydk` 的 `#main`+`#extra`）/ `--all` / `--calibration` / `--no-index`，可用 `YGOPRO_DIR` 代替 `--ygopro-dir`；缺少输入或选择时报错退出。
- 公开化改写：移除私有默认路径、私有卡组/卡号示例与自动校准路径；`select_unselect_card`（SelectSameCount / SelectSubGroup）的 `flow_supported`/note 改为 ygo-flow 3.0 的 `select_card` 映射口径（仅静态提示）；修正 SelectSubGroup 的 `filter.raw` 为参数文本字符串；补齐文件句柄关闭。
- 未公开：卡牌契约 JSON 数据、卡文、Lua 脚本、`cards.cdb`、校准脚本与校准数据、真实卡实例。
- 新增公开文档 `docs/card-contract-extractor.md`（用法、输出 schema、限制、许可与数据边界）；重写 `docs/card-contracts.md`，更新为“工具公开、数据不公开、校准不随附”的现状并纠正 `select_unselect_card` 过时表述；`docs/design-20270101.md` §6 同步工具公开/数据边界；README 新增“契约提取器工具”章节。
- 新增公开单测 `tests/test_card_contract_extractor.py`（19 tests；临时目录合成 `cards.cdb` + 合成 Lua，无真实卡数据）；公开套件 `python -m unittest discover -s tests -q` → 48 tests OK。

## 2027-01-01 — 同步 3.0 文本 DSL 与编译器/校验器代码

### 代码同步（来自 YgoPlayer 主仓）

- 新增/更新：`ygo_flow/flow_text.py`（ygo-flow-text/3.0 解析/序列化/行号）、`flow.py`（canonical 校验/执行、derive_entry_choice、assert/place/chain/phase、`select_unselect_card` 的 `select_card` 一次性映射、`names` 支持整数 card_id）、`flow_compile.py`、`flow_locate.py`、`flow_check.py`、`flow_work.py`、`flow_library.py`、`flow_review.py`、`core_dryrun.py`、`policy.py`、`playbook.py`。
- 新增 `skills/ygo-flow-dsl/`（主册 + 六册 references，3.0 语法权威）；`skills/ygo-flow-authoring.md` 顶部加“语法以 ygo-flow-dsl 为准”的指针；`manifest.json` 注册新册。
- 新增合成卡库单测 `tests/test_dsl_20270101.py`（文本 3.0、整数 names、select_unselect 映射、parser 诊断）；旧 optional 跳过测试改为“optional 不跳过，无映射即中断”。
- 公开范围：L1 DSL/编译器；私有 L3 控制器、默认决策链、经验脚本、P6 复盘与卡牌契约数据不在本仓库。
- README 顶部加入高频开发/无稳定性保证警告（中英双语）；同步更新代码现状与已知限制。

## 2027-01-01 — 公开前文档更新（历史记录；代码后已同步）

### 文档

- README 重写为中文，顶部显著标注“文档反映 2027-01-01 设计；仓库代码为 2026-12-27 骨架，同步进行中”；补充 2027-01-01 设计速览、代码同步缺口、许可与归属。
- 新增 `docs/design-20270101.md`（总体设计、compile=证明、同源、默认决策链、生命周期）、`docs/flow-text-3.0.md`（3.0 文本 DSL 规范摘要）、`docs/card-contracts.md`（卡牌行为契约库）、`CHANGELOG.md`。
- `docs/dsl.md`、`docs/performance.md`、`docs/skill-authoring.md` 顶部加“2026-12-27 快照文档”说明。

### 公开仓安全清理

- 清理 README、`docs/performance.md`、`docs/performance-data.json` 中的非公开数字/字段；技术性能数据（LLM 调用数、耗时、token 统计）保留。
- 移除/泛化私有证据文件路径与内部报告引用（原始事件日志等），只保留“私有参考控制器、原始日志不随仓分发”的说明。
- 因 2026-12-27 的初始提交（原 `69b614e`）与同日的两份文档提交（原 `4dfd927`、`1ca2053`）的历史里也含上述非公开数字，公开前**重建为干净的单根提交**（保留最终树与 MIT 许可/上游归属，不保留旧提交历史）；旧提交哈希不再存在于本仓库。

### 代码

- 未变：仍是 2026-12-27 的 `ygo-flow/1` JSON 骨架（`ygo_flow/flow.py`、`flow_check.py`、`conditions.py`、`skills/`、`examples/`、26 个单测）。本版本不含 3.0 文本 DSL、真实引擎推演、默认决策链等实现；缺口清单见 README。

## 2026-12-27 — Phase 0 骨架与测量文档

- 初始骨架：`ygo-flow/1` JSON DSL、校验器/解释器、保守静态检查器、三态条件子集、五份中文 prompt skills、五套示例 flow 与卡组卡号表、26 个合成卡库单测、英文 `docs/dsl.md` 与 `README.md`。
- 同日文档补充：`README.md` 增加 DSL 动机与测量数据；新增 `docs/performance.md`、`docs/performance-data.json`、`docs/skill-authoring.md`。这些内容在 2027-01-01 公开前已清理内部非公开数字/私有路径（见上）。
