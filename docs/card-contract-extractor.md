# 卡牌行为契约提取器（`tools/card_contract_extractor/`）

`tools/card_contract_extractor/build_card_contracts.py` 是随 ygo-flow 分发的独立命令行工具：读取**使用者自备**的 YGOPro 数据目录中的 OCGCore Lua 脚本与 `cards.cdb`，静态抽取每张卡的 `ygo-card-contract/1` 行为契约并输出 JSON。

它只做静态轻解析：**不执行 Lua、不联网、不需要决斗引擎**。输出是给 LLM / 工具层做提示与归因的**辅助信息**，不是规则权威；真实 OCGCore（`ygo-flow-dryrun`）的结算结果才是事实层。

> **本仓库只有工具代码，没有任何卡牌脚本、`cards.cdb`、卡文、卡图、禁限表或生成的契约数据。** 生成结果由上游脚本与卡库派生，受其许可证与版权约束（见 §6）；请只留在本地，不要提交或再分发。

## 1. 前提（BYO-scripts）

- Python 3.9+，仅标准库，无第三方依赖。
- 一份你合法持有的 YGOPro 数据目录，包含 `cards.cdb` 与 `script/c<id>.lua`。
- 可选：自己的 `.ydk` 卡表（按卡组选择抽取范围）。
- 可选：自己的校准 JSON（`--calibration`，见 §5；本仓库不提供校准脚本与校准数据）。

## 2. 用法

```bash
# 单卡（--card 可重复）
python tools/card_contract_extractor/build_card_contracts.py \
  --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts

# 按卡组：--decks-dir 下文件名包含 --deck 值的 *.ydk；只取 #main 与 #extra
python tools/card_contract_extractor/build_card_contracts.py \
  --ygopro-dir /path/to/ygopro --decks-dir ./my-decks --deck MyDeck --out local-contracts

# 全部脚本（体积大，耗时取决于脚本数量）
python tools/card_contract_extractor/build_card_contracts.py --ygopro-dir /path/to/ygopro --all
```

`12345678` 只是占位示例，请替换为你自己的卡号。`--ygopro-dir` 也可以改用环境变量 `YGOPRO_DIR` 提供。

| 参数 | 说明 |
| --- | --- |
| `--ygopro-dir DIR` | 含 `cards.cdb` 与 `script/` 的 YGOPro 数据目录；未给时读 `YGOPRO_DIR`，两者都没有则报错 |
| `--out DIR` | 输出目录，默认 `./card_contracts/`（已加入 `.gitignore`） |
| `--card ID` | 指定卡号，可重复 |
| `--deck NAME` | 卡组名；在 `--decks-dir` 下匹配文件名包含 `NAME` 的 `*.ydk`，可重复 |
| `--decks-dir DIR` | `.ydk` 所在目录，默认 `./decks` |
| `--all` | `script/c<id>.lua` 覆盖的全部卡 |
| `--calibration FILE` | 可选：把校准 JSON 的 `cards` 映射并入每张卡的 `calibration` 字段 |
| `--no-index` | 不写 / 不更新 `index.json` |

行为：

- 至少要选一种范围（`--card` / `--deck` / `--all`），否则非零退出。
- 缺少 `cards.cdb`、`script/`、找不到匹配的 `.ydk`、选中的卡都不在 `cards.cdb`、`--calibration` 文件不存在或无法解析时，都会报错退出（不会静默产出空结果）。
- 同一输入与同一 `extractor.version` 下，输出逐字节确定。
- 每张卡记录输入哈希：`source.script_sha256`、`source.cdb_sha256`。

## 3. 输出结构与 schema（`ygo-card-contract/1`）

```text
<out>/
  contracts/<id>.json     每卡完整契约
  index.json              索引（schema ygo-card-contract-index/1）
```

`contracts/<id>.json` 顶层字段：

| 字段 | 含义 |
| --- | --- |
| `schema` / `schema_version` | `ygo-card-contract/1` / `1` |
| `card` | `id`、`name`、`type`、`type_names`（monster/spell/trap + 子类型）、`race`、`attribute`、`setcode`、`level`、`atk`、`def`、`desc`（来自 `cards.cdb`，`desc` 截断到 2000 字符） |
| `source` | `script_file`（`script/c<id>.lua`，无脚本为 null）、`script_sha256`、`cdb_sha256` |
| `extractor` | `name` / `version` |
| `extraction` | `status`（`complete` / `partial` / `unknown`）、`notes`、`effects_found`、`register_calls`、`unresolved` |
| `chain` | 按卡种/效果类型给出的 `speed`（1/2/3）、`can_chain`、`note` |
| `timings[]` | 每个效果的时点：`effect`（`e1`…）、`mode`（`activation` / `ignition` / `quick_forced` / `quick_optional` / `trigger_forced` / `trigger_optional` / `continuous` / `static` / `actions`）、`events`/`phases`/`hint_timings`（`EVENT_*` / `PHASE_*` / `TIMING_*` token）、`property_flags`、`range`、`forced`、`text`、`set_code_raw`、`line`、`cloned_from`、`cost`、`prompts`、`summary`、`description`（`SetDescription` 表达式/desc/offset/kind/quality）与可选 `spsummon` 元数据 |
| `branches[]` | 条件分支摘要（`normal` 是否、分支标签、条件摘要）；对应 prompt 会带 `branch`/`branch_path`/`branch_condition` |
| `spsummon` | 效果特殊召唤 prompt 摘要：`target_prompts`、`place_prompts`、`effects` |
| `effect_numbers` | `ygo-card-effect-numbers/1`：`numbers{序号: {desc, desc_offset, desc_expr, mode, forced, lua_effect, ...}}`、`conflicts[]`、`unmapped[]`；仅根据 `SetDescription(aux.Stringid(...))` 偏移生成，不猜顺序 |
| `cost{eN}` | `has_cost`、`actions`（解放/丢弃手牌/送去墓地/支付LP/取除超量素材…）、`prompts`（cost 阶段会问的选择）、`raw`、`selection`、`note` |
| `prompts[]` | 每个由脚本发出的选择提示，见下表 |
| `summary[]` | 人类可读的中文摘要行（每效果一行） |
| `calibration` | 未提供校准时为 `{"status": "static_only"}`；提供时并入 `--calibration` 对应条目 |

`prompts[]` 条目主要字段：

| 字段 | 说明 |
| --- | --- |
| `prompt` | 引擎侧提示名：`select_card`、`select_yesno`、`select_effect_yn`、`select_option`、`select_position`、`select_release`、`select_tribute`、`select_disable_field`、`select_unselect_card` |
| `phase` | `cost` / `target` / `operation` |
| `effect` / `function` / `line` | 所属效果变量、所在 Lua 函数名、1-based 源码行 |
| `players` / `zones` | 描述性玩家与区域（中文标签，如 `自己` / `手牌` / `卡组`） |
| `min` / `max` | 静态可判定的数量；表达式无法求值时可能为 null |
| `filter` | `text`（中文谓词描述）、`quality`（`static` / `dynamic` / `unknown`）、`raw`（原始 Lua 表达式文本） |
| `hint` / `ask` | 提示信息 token（如 `HINTMSG_*`）或询问表达式 |
| `option_count` / `options` | `select_option` 的选项数（0 基序号）与选项表达式 |
| `kind` | 细分类，如 `matching`、`target`、`same_count`、`select_sub_group` |
| `flow_supported` | 本提取器版本的**静态提示**；以你使用的 ygo-flow 版本与真实引擎为准 |
| `note` | 说明文本 |
| `implicit` | 隐式 `select_place`（可选落位；如特召后引擎可能询问） |
| `special_summon_target` / `special_summon_place` | `spsummon` 宏辅助：效果特召目标/落位 prompt 标记 |

关于 `select_unselect_card`：引擎对 `aux.SelectSameCount` / `SelectSubGroup` 发出的是 `select_unselect_card`。当前 ygo-flow 3.0 用现有 **`select_card` 步骤**回答该 prompt（运行时按目标卡逐张 toggle→finish，不新增 op），因此提取器把这类 prompt 标为 `flow_supported: true` 并给出说明；实际支持情况以你使用的 ygo-flow 版本与引擎为准。

`extraction.status` 语义：

- `complete`：找到了效果，所有效果均从脚本函数解析，未碰到未知 filter。**不等于已验证**：它只表示静态解析没有缺口。
- `partial`：存在未解析的 helper 调用、`RegisterEffect` 数多于识别出的效果，或出现 `quality=unknown` 的候选范围；需要按卡文/真实推演核实。
- `unknown`：没有脚本、脚本读取失败、找不到 `initial_effect` 等；不猜测。

`index.json`：`schema`（`ygo-card-contract-index/1`）、`schema_version`、`extractor`、`count`、`cards[]`（`id`、`name`、`types`、`extraction`、`calibration`、`summary`、`ref`）。增量运行会与已有 `index.json` 合并（同 id 覆盖），方便分批抽取。

## 4. 静态提取做了什么、没做什么

- 去注释后按顶层 `function name(...) ... end` 切分函数；在 `initial_effect` 中找 `Effect.CreateEffect(c)` → `SetType` / `SetCode` / `SetRange` / `SetHintTiming` / `SetProperty` / `SetCountLimit` / `SetCost` / `SetTarget` / `SetOperation` → `RegisterEffect`，并处理 `eN:Clone()` 的继承与覆盖。
- cost：`SetCost` 函数体内的 `REASON_COST` 动作（解放/丢弃/送墓/支付 LP/取除超量素材等）与其中的选择提示；`aux.bfgcost` 等内置 cost 直接标注。
- target / operation：扫描 `Duel.SelectMatchingCard` / `SelectTarget` / `SelectYesNo` / `SelectEffectYesNo` / `SelectOption` / `SelectPosition` / `SelectReleaseGroup` / `SelectTribute` / `SelectDisableField`、`aux.SelectFromOptions` / `SelectSameCount`、`group:Select` / `SelectSubGroup`，并递归分析被调用脚本函数（深度上限 4）。
- filter 翻译：解析脚本内 filter 函数与内置 `Card.IsX` 谓词，输出中文描述；`Duel.IsExisting*` 嵌套、`or` 组合、动态/过于复杂的表达式不猜，标 `dynamic` / `unknown` 并保留 `raw`。
- 触发时点：`SetType` 判定模式与强制/可选；`SetCode` 的 `EVENT_*` / `PHASE_*` 与 `SetHintTiming` 的 `TIMING_*` 保留 token 并给中文标签；`SetRange` 标注适用区域。
- 连锁可用性：按 `cards.cdb` 的 `type` 位给出速度提示。
- 不读卡文做语义推断、不执行脚本、不做真实结算；复杂分支只能给出“会问哪些提示”的静态近似。拿不准就用真实 dryrun 验证。

## 5. 校准（可选，外部完成）

`--calibration FILE` 只负责**合并**一个 JSON：`{"cards": {"<id>": {...}}}`（项目内参考 schema 为 `ygo-card-contract-calibration/1`）；对应条目会原样进入该卡的 `calibration` 字段，否则为 `{"status": "static_only"}`。

项目里对契约做真实引擎对照的校准流程需要捕获对局快照并驱动真实 dryrun sidecar（[ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun)），它不属于本仓库；本仓库也不提供校准数据、校准场景或真实卡实例。你可以用自己的合法快照与引擎运行结果生成校准 JSON 再传给 `--calibration`；`verified` / `corrected` / `static_only` / `mismatch` 等状态由你自己的校准流程定义与负责。

## 6. 许可与数据边界

- **工具代码**：MIT（本仓库 `LICENSE`）。
- **使用者提供的输入**：OCGCore Lua 脚本、`cards.cdb`、卡文与卡图等归其原作者/权利人所有。上游卡牌脚本与卡库（如 YGOPro/ProjectIgnis 生态）各自带有其许可证（脚本常见为 GPL-2.0 等，以你取得的数据源为准），卡名/卡文/卡图等同时受 Konami 的版权与商标约束。本仓库不打包、也不代为分发这些素材。
- **生成结果**：`contracts/*.json` 与 `index.json` 含从你的 `cards.cdb` / Lua 派生的卡名、卡文、效果文本与脚本片段，属于上游/权利人内容派生物；**请仅本地使用，不要再分发**。默认输出目录已加入 `.gitignore`。
- 本仓库自带测试只用自编的合成 Lua 与合成 `cards.cdb`（虚构卡号/卡名/卡文），不含任何真实卡数据。
- 本项目与 Konami、ProjectIgnis 无关联，未获其认可或赞助。“Yu-Gi-Oh!” 是 Konami Digital Entertainment 的商标。

## 7. 测试

```bash
python -m unittest tests.test_card_contract_extractor -v
```

公开测试在临时目录生成虚构的 `cards.cdb` 与 Lua 脚本（含 activation / ignition / trigger / Clone / select_yesno / select_option / SelectSameCount / SelectSubGroup / `SetDescription(aux.Stringid)` 序号与冲突/未映射等路径），覆盖提取、索引、卡组选择、校准合并、错误退出、输出确定性与 `effect_numbers`/`spsummon` 元数据。真实卡库的端到端验证只在使用者自己的本地环境按真实数据运行，证据不随仓库分发。

## 8. 与 ygo-flow / ygo-flow-dryrun 的关系

- ygo-flow（本仓库，MIT）：DSL 与校验/编译层。提取器产出的契约是给写 flow 的人/LLM 与工具层的参考资料，**不参与** ygo-flow 的合法性判定。
- ygo-flow-dryrun（AGPL-3.0-or-later）：真实 OCGCore 推演 sidecar，是契约真实性与结算的最终裁判。
- 把契约接入特定控制器/提示流程（如按需查询、提示注入、失败归因）是上层集成，本仓库不包含该控制器。
