# Changelog

本仓库的变更记录。仓库处于**高频开发状态**：main 直推、无版本化发布、无稳定性保证；API/DSL 可能随时变化。

## 2027-01-02 — 后端适配器契约（HAL/1）定稿：公开 spec + 参考归一化骨架 + 合成 golden

- 新增 `docs/contract/ygo-hal-1.md`：公开、自包含、引擎/传输无关的 `ygo-hal/1` 定稿规格（七要素：结构化 offer `ygo-hal-offer/1`、per-backend 效果标识 dialect `ygo-card-effect-numbers/2`、状态句柄 `ygo-hal-state/1` 与 `live_heap`/`clone`/`replay_seed`/`none` 四档、能力描述符 `ygo-hal-capabilities/1` 与一致性等级 C0/C1/C2、golden 套件 `ygo-hal-golden/1` Tier A/B、传输无关 batch-dryrun/interactive、prompt 归一化 21 个冻结 canonical 名与 1:N 序列状态机）。v1 裁定：offer 顶层 flat additive；dialect id 由维护者分配（`ocgcore-fluoro`/`ocgcore-ignis`/`rust-port`）；`select_sum` 保持独立；`/2` envelope additive 双接受；v1 只要求 `batch-dryrun`；合成-only golden 先行、真实卡 BYO 后补、Tier A 仅 lineage 后端 C2 强制。
- 新增 `ygo_flow/hal/`（**新原创 MIT 骨架，纯标准库，不接入运行期**；`ygo_flow` 其他模块不 import 它）：`vocabulary`（冻结词表/schema）、`offers`（结构化 offer 归一化；label 永不解析；`offer_name`/`offer_atk`/`desc_contains_matches`/`direct_only_matches`）、`prompts`（PromptView + `PromptDialectTable`/`SequenceRule`/`PromptNormalizer` 1:N 状态机 + reference ocgcore/fluoro 表）、`dialects`（维护者分配的 dialect 注册表、`resolve_effect` /1+/2、`decorate_flow` 只改传输副本、`canonical_sha256`）、`capabilities`（描述符校验、协商含显式降级、C0/C1/C2 判定）、`state`（句柄构造/校验：pin、sha256、context、pending、`replay_seed` unverified、`/1` 字段映射）、`golden`（套件校验、Tier A/B 比对、`run_golden_suite`、`golden_report`）。
- 新增合成 golden fixture `tests/hal_fixtures/synthetic_golden.json`（虚构卡/卡号/字节/构建；Tier A 字节流 + Tier B 决策 + 一个显式 `known_failure`）与 63 个离线合成测试（`tests/test_hal_offers_prompts_20270102.py` 22、`tests/test_hal_dialects_caps_state_20270102.py` 29、`tests/test_hal_golden_20270102.py` 12）；公开全套 **212 tests OK**（原 149），无网络/无引擎/无卡数据。Clean-room 守卫测试确认新公开产物不含私有路径/项目名/内部财务 token/真实卡号，且 `ygo_flow` 运行期模块不 import `ygo_flow.hal`。
- 说明：HAL/1 运行期接线（结构化 offer 双发与消费者切换、effect dialect /2、状态句柄 envelope、capabilities 握手、golden 运行化）不在本仓库本批次内；本仓库只交付定稿规格、参考骨架与合成套件。

## 2027-01-02 — 首页 README 精简重构：简述/示例/数据（更新历史迁入本文件）

- 重写首页 README：**顶部强制声明横幅逐字保留**（高频开发警告、代码状态、宿主边界、非官方声明、English brief；与重构前 `HEAD:README.md` 字节级一致），横幅下方收束为 **简述 / 示例 / 数据** 三节，让读者 1 分钟内判断是否需要本仓库。
- 移除与 `skills/ygo-flow-dsl/`、`docs/` 重复的长语法表/文法与设计速览：语法权威只留在 `skills/ygo-flow-dsl/`（主册 + 七册 references）；设计/规范/集成契约见 `docs/design-20270101.md`、`docs/flow-text-3.0.md`、`docs/subflows-and-control.md`、`docs/integration-contract.md`、`docs/card-contracts.md`、`docs/card-contract-extractor.md`；Live☆Twin 完整示例见 `examples/text/live-twin-chain.flow` 与 `examples/README.md`。README 只保留指向 skill 与 docs 的一行指针。
- 移除「为什么做这个 DSL：实测瓶颈」性能节：其全部数据、方法与局限已在 `docs/performance.md` 与 `docs/performance-data.json`（2026-12-27 快照，as-of 注记不变），不重复归档。
- **原 README 的更新历史/发行说明与带日期状态内容逐字迁入下方归档**（正文逐字，仅标题层级下调以适配本文件层次）；更新历史此后只在 CHANGELOG 记录。既有 CHANGELOG 条目及其 as-of 注记原样保留。
- `docs/design-20270101.md` 的「设计哲学（见 README §0）」指针改为指向 `skills/ygo-flow-dsl/` 主册核心心智模型第 0 条（README 不再承载设计速览）。
- 验证：顶部横幅与重构前 `HEAD:README.md` 字节级一致（Python 比较）；新增相对链接全部在仓库内存在；`python -X utf8 -m unittest discover -s tests -q` **149 OK**；`public_repo_check.py` ygo-flow 工作树 + 全历史 **0 命中**、README 声明块 OK。

### 归档：自原 README 逐字迁入的带日期内容（2027-01-02）

> 以下为本次重构从首页 README 移除的章节原文，逐字迁入（仅标题层级下调）供历史查阅；现行语法以 `skills/ygo-flow-dsl/` 为准，设计与契约以 `docs/` 为准。原 README「2027-01-02 设计速览」正文（设计哲学/意图声明/默认决策链/compile=证明/契约与提取器/RFC 愿景/Live☆Twin 示例）与「为什么做这个 DSL：实测瓶颈」未在此重复：前者见 `docs/design-20270101.md`、`docs/flow-text-3.0.md`、`docs/subflows-and-control.md`、`docs/card-contracts.md`、`docs/card-contract-extractor.md`、`skills/ygo-flow-dsl/` 与 `examples/text/live-twin-chain.flow`，后者见 `docs/performance.md` 与 `docs/performance-data.json`。

#### 文档索引（2027-01-02）

| 文档 | 内容 |
| --- | --- |
| [docs/design-20270101.md](docs/design-20270101.md) | 2027-01-01 总体设计与数据流（compile=证明、同源、默认链、生命周期、RFC 愿景） |
| [docs/flow-text-3.0.md](docs/flow-text-3.0.md) | `ygo-flow-text/3.0` 文本 DSL 规范摘要（裸正文、头注释 meta、chain/opp/phase、`spsummon` 宏、动态 entry、省略族、错误码） |
| [docs/subflows-and-control.md](docs/subflows-and-control.md) | 子 flow `def`/`call` 与控制流 `try`/`any`、宿主 resolver/probe 契约（2027-01-02） |
| [docs/integration-contract.md](docs/integration-contract.md) | 集成契约：settings 属性、se 键、dryrun 快照协议、`default_candidates`、playbook/guards.json schema、错误降级 |
| [docs/card-contracts.md](docs/card-contracts.md) | 卡牌行为契约（`ygo-card-contract/1` 结构、工具公开/数据不公开、校准不随附、数据边界） |
| [docs/card-contract-extractor.md](docs/card-contract-extractor.md) | 卡牌契约静态提取器工具（BYO-scripts：自备 `cards.cdb`/Lua 本地生成；用法、输出 schema、限制与数据边界） |
| [CHANGELOG.md](CHANGELOG.md) | 本仓库文档/骨架变更记录 |
| [docs/dsl.md](docs/dsl.md) | **2026-12-27 历史** `ygo-flow/1` JSON 字段参考；现行 3.0 文本语义见 `docs/flow-text-3.0.md` 与 `skills/ygo-flow-dsl/` |
| [docs/performance.md](docs/performance.md) + [docs/performance-data.json](docs/performance-data.json) | 2026-12-27 的 LLM 决策耗时实测与推导数据 |
| [docs/skill-authoring.md](docs/skill-authoring.md) | 2026-12-27 的技能编写方法（测量 → 契约 → 校验循环） |
| [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) | 上游归属与许可说明 |

#### 带日期的语法更新注记（原「2027-01-02 设计速览」前导）

> **2027-01-02 语法更新（优先于下文旧示例）**：新增顶层 `def <name> { ... }` 子 flow（单一 phase 内，禁 `phase`/`end`）与 `call local:<name>` / `call lib:<deck>/<flow_id>/<def_name>`（引用不复制；会话级 def 注册表与库解析由宿主集成，公开 `compile_flow_text` 接受 `subflow_resolver`）；控制流 `try`（可选，不可行跳过）、`any`（备选挑第一个可行，全不可行才中断）、`try any` 组合由宿主注入的 `probe_fn` 用真实 dryrun 仲裁（`ygo_flow.flow_control` 提供纯逻辑与预算/降级，不内置引擎）；同卡多效果写 `chain 卡名 effect=N`（N=卡文序号①②③，编译器按契约 `effect_numbers` 映射引擎 desc；缺失/冲突/未映射→带 1-based 行号编译错误，需自备契约数据）；唯一/强制选择窗口的 select 步骤可省略，写了=断言（多 offer 绝不跳过）；动作步未写 `chain` 时结算期 `select_chain` 机械 pass，活跃 flow 未声明的可选诱发 `select_effect_yn` 由计划主动答 no（`auto=plan_effect_no`，`select_yesno` 默认 yes 不变）。
>
> **2027-01-01 语法更新（优先于下文旧示例）**：`phase X` 是瞬时转阶段声明，平级后续步骤才是该阶段行动；`phase X { ... }` 花括号只写转入前连锁（chain/chain_pass/opp chain）。`phase End` = 进入结束阶段，`end` = 回合真正结束；裸 `end` 自动展开为 `[phase End, end]`，`end { ... }` 不再接受。`auto {}` 已移除（`text_auto_removed`）：机械默认无条件硬编码（select_card count=min / select_option index=0 / select_position face_up_attack / select_place 首个合法 / yn 默认 yes）。`chain 卡名`、`opp chain 卡名` 可省略花括号（无块=只声明发动）；`spsummon_effect` 改名 `spsummon`（effect{} 内=效果特召宏；顶层=原语）。

#### 本仓库代码现状（2027-01-02 同步）

当前 `ygo_flow/` 已同步上游开发工作区（YgoPlayer，上层业务仓）2027-01-02 的 DSL/编译器实现；基础设施仓自包含，开发源与公开仓按映射同步，本仓库随 main 高频更新。

| 路径 | 内容 |
| --- | --- |
| `ygo_flow/flow.py` | canonical `ygo-flow/1` 校验器、三态解释器（`peek`/`advance`/`try_execute`）、`execute_step`/`mechanic_auto`、`derive_entry_choice`、`assert`、`place`/`chain`/`phase`、`select_unselect_card` 的 `select_card` 一次性映射。 |
| `ygo_flow/flow_text.py` | `ygo-flow-text/3.0` 裸正文解析/序列化/行号映射/头注释 meta/`spsummon` 解析/动态 entry 拒绝（手写 `resume` 关闭）。 |
| `ygo_flow/flow_compile.py`、`flow_macro.py`、`flow_locate.py` | 编译流水线（文本→canonical、动态 entry 骨架校验、子 flow `expand_calls`、旧平铺 gate、宏 resolver、引擎校验合并）、`spsummon` 编译期宏（静态预览/引擎引导展开）与 1-based 源码定位。 |
| `ygo_flow/flow_subflow.py`、`flow_control.py` | 子 flow `def`/`call` 引用展开（同文件 def + 宿主 `subflow_resolver` 的 local/lib 解析、环/深度/体量限制、provenance）与 `try`/`any` 探针编排（宿主注入 `probe_fn`；短路/全探/预算/降级/回退；纯 stdlib）。 |
| `ygo_flow/flow_effect.py`、`card_contracts.py` | `effect=N` 卡文序号↔引擎 desc 解析/传输装饰（`effect_desc`/`effect_trigger`/`effect_descs`/`effect_unresolved`）与只读契约加载器（BYO 数据目录，`load_contract`/`find_refs`/`effect_numbers`）。 |
| `ygo_flow/flow_check.py` | `analyze_flow`：保守的静态语义“编译器”，报告阶段/区域/资源/结算完整性错误与警告。 |
| `ygo_flow/flow_work.py`、`flow_library.py`、`flow_review.py` | flow 沙箱工作文件（含 `.macro` 缓存/动态 entry 加载）、持久库（含 meta 缓存）与复盘辅助。 |
| `ygo_flow/core_dryrun.py` | 可选的 `ygo-flow-dryrun` sidecar HTTP 客户端（标准库 urllib；不可用时降级到静态检查）。 |
| `ygo_flow/policy.py`、`playbook.py` | flow 条件求值/响应计划辅助（`_ctx`/`_cond`/`offer_name`）与通用配置加载。 |
| `skills/ygo-flow-dsl/`、`skills/ygo-asset-curation/` | 现行 3.0 文本 DSL 书写主册 + 七册 references（含 `subflows-and-control.md`，语法权威）；资产整理方法论（复盘/评审集成方专用，主册 + 4 分册：功能唯一/决策分明/先验证再持久化/补 meta）。`skills/ygo-flow-authoring.md` 保留方法论/历史，顶部有指针，末尾有 2027-01-01 与 2027-01-02 增补节。 |
| `examples/` | `examples/flows/01–06` 为 3.0 文本教学示例（含 `spsummon` 宏、`opp chain` 作用域、`phase`、`end`、子 flow `def`/`call` + `try`）；`examples/text/live-twin-chain.flow` 为 README §6 同款 3.0 文本示例；`examples/decks/*.ydk` 仅为提取器 `--deck` 演示卡号表。卡数据自备。 |
| `tools/card_contract_extractor/` | 卡牌契约静态提取器（BYO-scripts：自备 `cards.cdb`/Lua 本地生成）与说明；本仓库不含卡牌数据或生成契约。 |
| `tests/` | 合成卡库与合成契约的纯单测（不需要真实 `cards.cdb`；当前 **149 tests OK**，含子 flow/控制流/select=assert/`effect=N`/动态 entry 骨架/if-else verdict/导入冒烟，以及提取器的合成 Lua/cdb fixture 测试）。真实快照/引擎测试在 dryrun 仓库或使用者本地。 |
| `docs/` | 设计文档、提取器文档、3.0 规范摘要、历史 JSON 参考与性能数据（均不含真实卡数据）。 |

#### 快速开始（原版，已由新 README「示例」节取代）

需要 Python 3.9+，无第三方依赖：

```bash
python -m unittest discover -s tests -v
```

```python
from ygo_flow import flow, flow_check, flow_compile, flow_text

text = open("examples/flows/01-normal-summon-search.flow", encoding="utf-8").read()
doc = flow_text.parse_flow_text(text)        # 3.0 文本 → canonical；卡名可留待 card_db 解析
res = flow_compile.compile_flow_text(text, deck="ExampleDeck")  # 静态编译；无卡数据也能跑
# res["ok"] is True；有真实快照时 compile 才走 ygo-flow-dryrun 证明卡效

# 卡数据由使用者提供（本仓库不附带 cards.cdb）：
db = flow.CardDB("/path/to/your/cards.cdb")
doc = flow_text.parse_flow_text(text, card_db=db)   # 连同 @cards/meta 的卡名/卡号一起校验
result = flow_check.analyze_flow(doc, observation, card_db=db)
# result == {"ok": bool, "errors": [...], "warnings": [...]}
```

`observation` 是 JSON 对象：玩家 LP / 手牌 / 怪兽区 / 魔陷区 / 墓地，对手计数与连锁等，形状见 `tests/fixture_db.py::make_obs`。`examples/flows/` 的六份 3.0 文本教学示例与读法见 [examples/README.md](examples/README.md)；`python scripts/validate_examples.py` 可验证全部示例（`03-*` 自动用 `opponent_response=True`），示例卡名来自 OCG 卡名，请自行适配你的 `cards.cdb`。**本仓库不提供任何卡数据、脚本或禁限表。**

卡牌契约提取器（自备 YGOPro 数据目录；生成物只留本地）：

```bash
python tools/card_contract_extractor/build_card_contracts.py \
  --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts
python -m unittest tests.test_card_contract_extractor -v
```

#### 静态检查能证明什么、不能证明什么

`flow.validate_flow` 检查 schema、卡组名、卡号、步骤嵌套（深度 8）、原始步骤总数（120）与循环上限（20）；有卡库时还检查引用的卡在卡组内、卡类型符合操作（如 `summon` 需要可通常召唤的怪兽，而非融合/连接）。未知字段与拼写错误是错误。

`flow_check.analyze_flow` 从当前 observation 出发走声明的结构：主怪兽区/魔陷区容量、解放需求、阶段/prompt 顺序、“`end` 之后还有步骤”等资源推理。错误带 **1-based 先序原语步骤号**与 JSON 路径（如 `step: 4`、`path: "steps[3]"`）。警告永远不会拒绝 flow。

它故意保守，**不读卡效文本**：`activate` 之后的资源算术成为假设（警告 `effect_not_modeled`）；任何依赖抽卡、检索、对手响应或未建模文本的东西都是警告而非错误。目标合法性、当前 cost/限制、卡效结算与手牌可用性只由真实引擎在运行时裁决；映射不上就中断。

#### 历史运行时模型（2026-12-27；保留作背景）

`flow.new_state(doc)` 创建解释器栈；`flow.peek(state, obs)` 解析 `if` / `while` / `repeat` 并返回下一个原语；真实决策点调用 `flow.try_execute(state, prompt, params, offers, obs)`，返回 `{"kind": "done"}`、`{"kind": "step", "choice": [...]}`、`{"kind": "auto", ...}` 或 `{"kind": "interrupt", "reason": ...}`。**这份旧代码**中 `optional` 步骤无合法映射会被跳过，没有 `select_chain` / `opp` / `phase` / `resume` / `assert` 原语；2027-01-01 设计已删除 `optional` 跳过通道、支持显式 `chain`/`chain_pass`，并拒绝没有已承诺动作的单步/纯提示 flow。控制器不在本仓库。

#### 诚实状态

这是基础设施 + 一个**负结果**，不是强力的游戏王玩家。抽取时的真机评估中，运行这套 DSL 的上层集成 agent（YgoPlayer）**0 胜 4 负**（每局 LP 0:8000）；之后的教练循环轮次（同时改了控制器与知识，不在本仓库）5 胜 31 负、0 胜 28 负。我们不对棋力作任何宣称。

我们认为可复用的是流程本身：验证器在环——便宜的静态检查拦截 LLM 写的计划，计划以数据而不是逐决策序列表达，每种失败都降级为警告/交回 LLM，而不是卡死对局。那次评估里 flow 启动 12 次、完成 9 次、中断 3 次；5/5 次续写机会被采用；一次被拒的 replan 在校验反馈后修正成功。

本仓库当前包含已同步的 **L1 DSL 层**（3.0 文本解析、canonical 校验/执行、静态检查、编译器/行号、flow 沙箱/库/复盘辅助、条件/响应计划辅助、skills、合成卡库单测）与卡牌契约静态提取器工具 `tools/card_contract_extractor/`（BYO-scripts，只含工具代码、不含数据或校准）。它不包含决斗引擎、LLM 客户端/控制器或快照 dryrun sidecar，也不含卡牌契约数据；真实引擎推演在独立仓库 `ygo-flow-dryrun`（AGPL-3.0-or-later）。

#### 已知限制

- 项目处于高频开发期：main 直推、无版本化发布、无 tag；没有稳定性保证，API / DSL 可能随时变化。
- 性能证据来自上层业务集成的参考控制器（YgoPlayer）及其事件日志，不能仅凭本仓库复现；早期测量来自旧版 JSON 骨架（69b614e），不代表当前 3.0 DSL 的性能。
- 前后对比是初步的：一波进行中的四个 session、前 90 个决策事件，没有完赛与胜率；95.3%/97.4% 是 85 次 LLM 决策的样本，不是整轮或受控估计；也没有把测量到的变化与棋力变化挂钩。
- 本仓库测试是纯 DSL/检查器/合成卡库与合成契约单测；控制器级集成测试留在集成的上层业务中，真实快照/引擎测试在 dryrun 仓库或使用者本地。
- 卡牌契约提取器只做 Lua 静态轻解析（不执行 Lua、不做真实结算）；复杂动态 filter/分支可能标 `dynamic`/`unknown`，`complete` 不等于已验证；契约只是辅助，真实引擎为准。真实卡库的端到端验证不在本仓库，仓库不含任何卡牌数据或生成契约。
- prompt skills 是中文且未翻译；它们是 prompt 资产，不是库代码。
- 示例 flow 与卡组是具体策略资产；是否适合你的用途请自行判断/替换。
- 运行时从不执行任意代码，但也不能证明效果一定会结算；真实引擎 offer 才是事实。
- 本仓库不做卡效模拟/对手模型；真实引擎推演由 ygo-flow-dryrun 提供。

#### 公开范围与宿主边界（依赖单向性，而非保密）

公开边界判据是**依赖单向、公开仓自包含**：本基础设施不依赖任何上层业务/实例数据，上层业务可以依赖 ygo-flow。

- **本仓库公开的基础设施**：DSL 文本/校验/编译器/执行器、推演客户端与 `ygo-flow-dryrun` 的字段级协议、flow 沙箱/库/复盘辅助、卡牌契约**只读加载器**与静态提取器工具代码、技能与公开文档/合成 fixture 测试。
- **由集成宿主自建（不随本仓库）**：控制器、authoring loop、默认决策候选源（`default_candidates`）、策略/经验脚本运行与复盘、决策上下文/决策追踪、卡牌契约的渲染/提示注入/归因、契约校准脚本/数据/场景、快照抓取与运行期默认编排、训练与实例数据。它们不是 ygo-flow 的依赖；公开包在没有任何宿主组件时也能导入、编译和运行静态检查。
- **BYO / 上游许可数据**：真实 `cards.cdb`、Lua 脚本、生成的契约 JSON、卡文与禁限表不进本仓库；提取器工具可以公开，数据由使用者本地生成并自行遵守上游许可（不要再次分发）。
- **待持续同步**：公开单测、示例、文档与代码细节对齐；仓库处于高频开发期，以 main 最新代码为准。

> 许可提醒：卡牌契约提取器读取的 OCGCore Lua 脚本、`cards.cdb` 及派生的契约数据（卡文、效果文本、卡名/卡号/脚本片段）归上游与权利人所有（脚本常见 GPL-2.0 等，以数据源为准；卡名/卡文/卡图受 Konami 版权与商标约束）；本仓库只含 MIT 的工具代码，不包含这些数据，也不提供校准脚本/数据。请使用自备 `cards.cdb`/Lua 在本地生成，**生成的契约数据只留本地使用，不要再分发**。

#### 许可与归属

MIT —— 见 [LICENSE](LICENSE)。Python、Markdown 等适合注释的格式带 `SPDX-License-Identifier: MIT` 头；JSON 与 YDK 数据文件由根 LICENSE 与 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 的出处说明覆盖。本仓库不捆绑第三方代码（示例中出现的 WindBot/koishipro-core/ProjectIgnis 仅为参考/互操作对象，不随包分发）。

完整设计规范见 [docs/flow-text-3.0.md](docs/flow-text-3.0.md) 与 [docs/design-20270101.md](docs/design-20270101.md)；当前代码的字段级契约见 [docs/dsl.md](docs/dsl.md)。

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
