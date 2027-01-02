# Changelog

本仓库的变更记录。仓库处于**高频开发状态**：main 直推、无版本化发布、无稳定性保证；API/DSL 可能随时变化。

## 2027-01-02 — 同步子 flow/控制流/`effect=N`/select=assert、只读契约加载器、提取器全量增量与集成契约（L1）

> 历史条目中的「私有主仓/私有 L3/不能公开」措辞为当时口径；按 2027-01-02 口径，这些是上层业务/宿主（YgoPlayer 等）或上游许可 BYO 数据，不构成本基础设施的依赖。历史条目中的测试数为当时实测。

- 新增公开模块 `ygo_flow/flow_subflow.py`（`def`/`call` 引用展开、宿主 resolver、provenance）、`ygo_flow/flow_control.py`（`try`/`any` 探针编排、预算/降级/回退，纯 stdlib）、`ygo_flow/flow_effect.py`（`effect=N` 卡文序号→desc 解析与传输装饰）、`ygo_flow/card_contracts.py`（只读契约加载器：`load_contract`/`find_refs`/`effect_numbers`/`set_data_dir`，数据目录 `YGO_CARD_CONTRACTS_DIR`，默认 `<cwd>/card_contracts`；数据 BYO）。
- `ygo_flow/{flow,flow_text,flow_compile,flow_check,flow_locate,flow_library,flow_work,core_dryrun,flow_macro,policy,playbook,flow_review}.py` 同步上游 2027-01-02 增量：`try`/`any` 校验与执行形状、唯一/强制 select=assert、动作无 chain 的 plan yn no（`plan_effect_no`）、动态 entry 骨架强化（严格在飞证据、`id:` 定位、名称感知显示）、if/else verdict（未走分支 skipped）、`flow_library` 的 `def_names`、`spsummon` 契约摘要、`(optional) default_candidates` 默认候选链。
- 集成契约与措辞：`core_dryrun`/`flow_macro` 只读契约加载改为公开模块（不再静默缺失）；`policy`/`playbook` 文档中性化（宿主可选、BYO guards.json）；`core_dryrun` 归因等上层能力文档化为可选扩展。
- 提取器 `tools/card_contract_extractor/build_card_contracts.py` 以公开版为基线合入上游增量：branch-aware prompts、隐式 `select_place`、`spsummon` 元数据、`effect_numbers`（`ygo-card-effect-numbers/1`）；保留公开清洗（BYO 参数化、无自动校准搜索、错误退出、`with` 卫生、`flow_supported`/`raw` 修正）。
- 文档/技能：新增 `docs/subflows-and-control.md`、`docs/integration-contract.md`；`ygo-flow-dsl` 主册 + 七册同步（新增 `subflows-and-control.md`）；`ygo-flow-authoring.md` 末尾新增 §11（不整份覆盖）；`ygo-flow-authoring` 历史条目加 as-of 注；manifest 公开过滤版 15 id；清理旧 `auto`/旧 phase 容器教学；README/CHANGELOG/docs 按依赖单向性口径重写（上层业务/BYO/可选集成）；`docs/flow-text-3.0.md` 补 2027-01-02 语义；历史文档（`docs/dsl.md`/`docs/performance.md`）加 as-of 注。
- 新公开测试（合成 fixture/契约，不使用真实卡数据）：`test_flow_subflow_20270102.py`（19）、`test_flow_control_20270102.py`（19）、`test_effect_number_20270102.py`（21）、`test_flow_select_assert_20270102.py`（7）、`test_ifelse_verdict_20270102.py`（5）、`test_entry_skeleton_20270102.py`（7）、`test_import_smoke_20270102.py`（2）；提取器测试 19→24（新增 `SetDescription(aux.Stringid)` 序号/冲突/未映射、branch、implicit、spsummon 元数据）；旧测试 `test_flow_sync_20270101.py` 的 yn 期望按 `plan_effect_no` 新语义更新。
- 验证：公开 unittest **149 OK**（原 64）；`scripts/validate_examples.py` 通过；`public_repo_check.py` 两仓工作树+全历史 0 命中、README 声明块 OK；L2 同步见 ygo-flow-dryrun CHANGELOG（23 suites / 140 tests）。

## 2027-01-02 — phase 瞬时语义 / `flow.auto` 移除 / 动态 entry 的 phase 上下文（L1）

- `ygo_flow/{flow,flow_text,flow_compile,flow_macro,flow_locate,flow_check}.py` 从 YgoPlayer 主仓同步：`phase X` 改为瞬时转阶段声明（花括号=`pre_steps` 转入前连锁，仅 chain/chain_pass/opp chain；平级步骤=该阶段行动）；`phase End`/`end` 分离，裸 `end` 自动展开为 `[phase End, end]`；`flow.auto` 移除（文本 `text_auto_removed` / canonical `auto_removed`，机械默认无条件）；`spsummon` 同时作为顶层原语与 effect 内宏；effect 内未展开宏在 validate 阶段拒绝；动态 entry/flow_continue 骨架保留 phase 上下文并支持 pre_steps 的上一阶段表面；链无块（`chain 卡名` / `opp chain 卡名`）与 `}` 前同行 chain 解析。
- `ygo_flow/flow_work.py` 同步：JSON/文本加载后的 `end` sugar 展开（执行层看到与编译器一致的 canonical steps）。
- `flow_macro.py`：`_trace_answer_events` 只收 step；候选语义签名仍按**执行答案**比较（将引擎 mechanic auto 纳入，避免 synthesized step 与无条件机械默认造成假 `spsummon_ambiguous`）；宏意图冲突计入 mechanic yes（空块不得被默认 yes 激活）。
- 测试与公开文档：`tests/test_flow_sync_20270101.py`、`tests/test_flow_text_sync_20270101.py` 迁移到新语义；README/docs/flow-text/design/skills 同步说明 `auto` 移除与 phase 瞬时语义。
- 验证：公开 unittest **64 OK**；`scripts/validate_examples.py` 使用本地 cards.cdb 验证 5 个 examples 全部 `valid_all=true`；未同步任何私有控制器/证据路径。

## 2027-01-01 — 示例与文档精简：去掉可省的空 `effect { }`（L1）

- examples/flows（02/03）、examples/text/live-twin-chain.flow、README §6 的 Live☆Twin 示例删去空 `effect { }`：`chain <卡> { }` 只声明发动、不写显式结算步骤（`effect { }` 可省）；`opp chain` 假设块不再写空 `effect { }`；`chain X` 后仍必须有 `{ ... }` 块（parser 规则，已实测）。
- docs/flow-text-3.0.md（§3.4 对手作用域示例、§3.1/§3.8 语义）、docs/design-20270101.md、skills/ygo-flow-dsl/references/{actions-and-chains,control-flow}.md、skills/ygo-flow-authoring.md（示例与 §10 增补）同步精简与语义澄清：`effect { }` 可省；要表示不发动登场诱发用 `chain_pass`，或在 `spsummon` 宏里写空块/`pass`/`effect_no`，而不是空 effect。
- 示例修正：Live☆Twin 昵称对应按 cdb 核定——**小红=直播☆双子 姬丝基勒（36326160，①从卡组特召「璃拉」）**、**小蓝=直播☆双子 璃拉（73810864，①从卡组特召「姬丝基勒」）**；示例场景改为通召小红（姬丝基勒）→ 特召小蓝（璃拉）→ 对手灰流丽 → 我方手牌「直播☆双子 璃拉·甜蜜」无效；02 的 @cards/宏目标/注释、README §6、examples/text/live-twin-chain.flow 同步修正。
- 验证：5 个 examples/flows/*.flow + examples/text/live-twin-chain.flow 全部重新 parse/静态 compile 通过（03 用 opponent_response=True）；公开测试 64 OK；public_repo_check 通过。

## 2027-01-01 — 同步头注释 meta、spsummon 宏、动态 entry、chain/end 语义、设计哲学与示例重写（L1）

### 代码同步（来自 YgoPlayer 主仓，累积自上次同步 722da18 之后）

- `ygo_flow/flow.py`、`flow_text.py`、`flow_compile.py`：头注释 `@intent/@cards/@kind/@requires` 解析为 `doc.meta`（soft；`validate_flow_meta`）；`spsummon` 编译期宏；手写 `resume` 关闭（`text_resume_dynamic_only` / `resume_dynamic_only`），只保留提交层动态 entry；`chain` 对同名卡 `select_effect_yn`/`select_yesno` 隐含 yes（优先于 `auto.select_effect_yn`），`chain <卡>` 声明发动、宏内空块/`pass`/`effect_no`=不发动登场诱发；runtime/dryrun 错误保留 `line/column/snippet/reason`。
- 新增 `ygo_flow/flow_macro.py`：`spsummon` 静态预览 / 引擎引导展开（保守模式候选、意图冲突拒绝、ambiguous/unresolved）/ 旧平铺 gate / line_map 重排 / 展开证据。
- `ygo_flow/flow_locate.py`、`flow_work.py`、`flow_library.py`、`core_dryrun.py`：宏缓存 `<rel>.macro`、`flow_work.load_doc` 优先返回已验证展开 doc、`flow_library.save_flow` 校验 meta 并缓存 `meta_kind/meta_cards/meta_schema`、`core_dryrun` 支持 `optimistic_unknown` 参数/复用快照/`public_issue` 保留行号字段。
- `skills/ygo-flow-dsl/**` 主册+六册重新同步并泛化私有路径；`skills/ygo-flow-authoring.md` 末尾新增 §10 2027-01-01 增补（meta/chain/宏/动态 entry/end/行号）；新增 `skills/ygo-asset-curation/**`（复盘专用资产整理方法论：主册 + 4 分册，`scope=review`）并登记 `skills/manifest.json`（14 skills）。
- 未公开：`asset_inject.py`/`opponent_axis.py`（依赖私有活跃 revision/卡牌契约数据，不是通用公开面）、`manager.py`/`pilot.py`/`default_chain.py`/P6/经验脚本实现、卡牌契约数据与校准、私有 flow DSL 设计文档（公开改为 docs/flow-text-3.0.md 与 docs/design-20270101.md 更新）。

### 文档与示例

- README：新增 §0 设计哲学（规则语义 vs 引擎机制对照表 + English brief）、§6 Live☆Twin 完整示例（全部卡名、读法、卡名来源/教学声明）、快速开始改为 3.0 文本示例；同步代码状态、文档索引与代码现状表。
- `docs/flow-text-3.0.md`：新增 §3.7 头注释 meta、§3.8 `spsummon` 宏；§5 重写为动态 entry（手写 resume 关闭）；补充 chain/end 语义、chain 优先 auto、行号保留、错误码表与代码对应（含 `flow_macro.py`）。
- `docs/design-20270101.md`：新增 §3.6 头注释 meta、§3.7 宏、§3.8 chain/end 规则语义；更新续写、生命周期与代码对应。
- **examples/ 重写**：删除 5 个过时 canonical JSON（Artmage2026/Elfnote2026/HarpieAmazoness2026/LightDarkRitual2026/RaiseMoon2026）；新增 5 个当前 3.0 文本示例（`01-normal-summon-search.flow`、`02-spsummon-effect-chain.flow`（Live☆Twin，宏+opp chain）、`03-opponent-response.flow`（对方回合 `opponent_response=True`）、`04-multistep-line.flow`（phase Main1/Battle）、`05-end-turn.flow`）与 `examples/README.md`；`scripts/validate_examples.py` 改为验证 `.flow`。
- 新增 `examples/text/live-twin-chain.flow`（README §6 同文件）；`examples/decks/*.ydk` 保留为旧卡组卡号表（提取器 `--deck` 演示，不是 flow 示例）。

### 测试

- 公开套件 `python -m unittest discover -s tests` → **64 tests OK**（新增 `tests/test_flow_sync_20270101.py` 8 个用例：头注释 meta 解析/行号/meta 校验与 sha、宏解析/静态预览、宏作用域与形状错误、手写 resume 拒绝+动态 entry、chain→yn、行号定位与 compact issue、宏缓存/库 meta 缓存；旧 resume 测试适配为动态 entry 规则）。
- `python scripts/validate_examples.py <自备 cards.cdb>` → `valid_all: true`, 5/5（02 宏静态预览 `verified=false, needs_engine=true`；03 用 `opponent_response=True`）；无卡数据模式 5/5 静态 ok。

### 许可/红线

- 未引入真实卡文/Lua/cards.cdb/卡图/禁限表；示例卡名是提名性引用，效果注释为教学性转述；无内网地址、凭据或私有路径。

## 2027-01-01 — 同步结算作用域、单卡糖、auto 前导、`return unknown` 位置与 `prompt_mismatch` 新文案（L1）

### 代码同步（来自 YgoPlayer 主仓，累积本批四单）

- `ygo_flow/flow_text.py`：新增 `text_scope_violation`（结算提示步骤与 `return unknown` 的作用域校验）；`return unknown` 只能写在产生未知的 `effect {}` / `cost {}` 内最后一行，解析记录 `returns[0].container`，`flow_to_text` 按容器写回内层；单卡糖展开（`select_card 卡名`/`select_card 76072561`/`names=`、`auto` 的 `names=`、条件名字数组；多卡或候选优先级仍需 `[...]`）；`auto {}` 只能写在文件前导，否则报 `text_auto_block_not_leading`；位置参数/条件/名字数组错误文案改进。
- `ygo_flow/flow.py`：`LLM_FLOW_HINT` / `FLOW_TOOL_HINT` 更新（单卡糖、结算作用域、续写骨架、`select_unselect_card` 合并回答、写工具示例）；`prompt_mismatch` 新文案先列规范步骤 op 再注明它回答的引擎 prompt，并在当前 prompt 为 `select_unselect_card` 时给出可行动提示（在 `effect{}` 内补 `select_card [目标卡...] count=N`）。
- `ygo_flow/flow_compile.py`：`resume_skeleton_errors` 支持 `active_interrupt`（仍在结算中的中断重规划）；`compile_flow_text(..., allow_short=True)` 对没有文内 `resume`/动态 entry 的 JSON 裸顶层提示步骤报 `text_scope_violation`。
- `skills/ygo-flow-dsl/` 主册 + 六册 references 同步并泛化私有路径（`skills/`、`ygo_flow/`、公开 docs）；`skills/manifest.json` 不变。
- 未公开：L3 控制器、经验脚本、P6 复盘与卡牌契约数据/校准；`skills/ygo-flow-authoring.md` 的公开版仍是带“语法权威指针”的历史快照，本次未改（私有主仓该文件由本批之外的 order 重写）。

### 测试

- 公开套件 `python -m unittest discover -s tests` → **55 tests OK**（原 48：适配 1 个旧诊断用例到 `effect{}` 作用域，并新增 `tests/test_flow_text_sync_20270101.py` 的 7 个用例：单卡糖、作用域、`auto` 位置、`returns[0].container` 序列化、JSON `allow_short` 拒绝、`prompt_mismatch` 文案/可行动提示、`active_interrupt` 骨架）。

### 文档

- README 定义类章节升级：结算提示步骤只能在 `effect{}`/`cost{}` 内、`return unknown` 位置、续写 `effect { resume ... }` 保骨架、单卡糖、`select_unselect_card` 由 `select_card` 合并回答（chain 前完成的 plan 自动消费）、新错误码。
- `docs/flow-text-3.0.md`：新增 §1.1 结算作用域与 `auto` 位置、§6.1 单卡糖；更新 `return unknown`/`returns[0].container`、续写骨架、`select_card` 合并回答、错误码表（删除 `gift_guard_blocked`，增加 `text_scope_violation`、`text_auto_block_not_leading`、`text_bad_positional` 等）与代码对应节。
- `docs/design-20270101.md`：`gift_block` 已移除且策略 guard 不属编译器的说明；新增 §3.5 结算作用域语法；更新代码现状节。
- README 顶部声明块（六要点、中英双语）逐字保留。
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
