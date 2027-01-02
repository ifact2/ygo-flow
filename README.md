# ygo-flow

> **⚠️ Active development / 高频开发中 — main 直推，无稳定性保证。**
> This repository is under active development. Changes are pushed directly to `main`; breaking changes may land at any time. There are no stability guarantees and no versioned releases yet. The Python API and the `ygo-flow-text/3.0` DSL syntax may change without notice — do not depend on it in production. Versioning will be introduced once the design stabilises.
> **本仓库处于高频开发阶段**：所有修改直接推到 `main`，可能随时出现破坏性变更；**没有稳定性保证，也还没有版本化发布**，API / DSL 语法可能随时变化，不建议用于生产依赖；稳定后再引入版本管理。

> **代码状态（2027-01-02 同步）**：`ygo_flow/` 已同步上游开发工作区 2027-01-02 的 3.0 文本 DSL 与编译器（含子 flow `def`/`call`、控制流 `try`/`any`、`effect=N` 卡文效果序号、唯一/强制 select=assert、动作无 `chain` 的结算期机械 pass、`plan_effect_no`、逐行动结算、`phase` 锚定、`spsummon` 编译期宏、动态 entry 续写（手写 `resume` 已关闭）、`assert`、头注释 `@intent/@cards/@kind/@requires` 元数据、结算提示步骤作用域强制、单卡糖、`auto {}` 移除（机械默认无条件）、`phase End`/`end` 分离）、canonical 校验/执行器、`flow_compile`/`flow_macro`/`flow_control`/`flow_subflow`/`flow_effect`、行号定位、静态检查、flow work/library/review 工具、可选的 dryrun HTTP 客户端与卡牌契约只读加载器（BYO 数据目录，默认 `<cwd>/card_contracts`，可用环境变量 `YGO_CARD_CONTRACTS_DIR` 覆盖）；`tools/card_contract_extractor/` 提供卡牌契约静态提取器（BYO-scripts，只含工具代码）。
> 上层业务/宿主（控制器、authoring loop、默认决策链候选源、经验/策略层、复盘/评审、训练与实例数据）不属于 ygo-flow 基础设施，见文末「公开范围与宿主边界」；卡牌契约的实际数据与校准由使用者自备（上游许可数据，不在本仓库）。真实引擎推演在独立的 `ygo-flow-dryrun` 仓库。

> **非官方项目。** 与 Konami 无关联，未获其认可或赞助。“Yu-Gi-Oh!”是 Konami Digital Entertainment 的商标。本仓库不包含任何卡牌数据库、Lua 脚本、卡文、卡图、禁限表或其他游戏素材；示例 flow 中的卡名只是提名性引用，卡数据由使用者自备。

**English brief.** This repository is the MIT-licensed L1 plan layer: a bare-body `ygo-flow-text/3.0` DSL (header metadata, sub-flow `def`/`call`, control flow `try`/`any`, `effect=N` card-text ordinals, the compile-time `spsummon` macro, dynamic `entry` continuation — hand-written `resume` is closed — and rule-intent `chain`/`end` semantics), the canonical `ygo-flow/1` validator/executor, a static semantic checker, source-line error localization, flow sandbox/library helpers, an optional card-contract read-only loader (BYO data directory), and a standalone card-contract extractor tool (`tools/card_contract_extractor/`; bring your own YGOPro `cards.cdb`/Lua; no card data, scripts or generated contracts are shipped). The L2 real-OCGCore snapshot dry-runner lives in `ygo-flow-dryrun` (AGPL-3.0-or-later). The controller, authoring loop, default-candidate provider, experience/strategy layer, review workflow, training and instance data are upper-layer business in the integrating host (YgoPlayer in this workspace) and are not part of this infrastructure; card-contract data and calibration are BYO. The public repositories are self-contained and depend on nothing in the host; the dependency direction is host → ygo-flow. Expect active changes on `main`.

## 简述

`ygo-flow` 是 MIT 许可的 L1 基础设施层：面向「验证器在环（verifier-in-the-loop）」决斗 agent 的**计划 DSL + 校验层**。LLM 不再逐步回答引擎的机械提示（“选哪条连锁”“选哪张卡”“是/否”），而是写一份 **flow**——可检查、可推演、可中断回退的多步计划；引擎只按真实合法 offers 裁决，计划映射不上就中断，交回 LLM 重规划或续写。

本仓库自包含，提供：`ygo-flow-text/3.0` 文本 DSL 解析/序列化、canonical `ygo-flow/1` 校验/执行、编译器（子 flow `def`/`call`、控制流 `try`/`any`、`effect=N`、`spsummon` 宏）、静态语义检查与 1-based 行号定位、flow 沙箱/库/复盘辅助、可选 dryrun HTTP 客户端与卡牌契约只读加载器、卡牌契约静态提取器工具（`tools/card_contract_extractor/`）与书写 skills（`skills/`）。真实引擎推演在独立仓库 [ygo-flow-dryrun](https://github.com/ifact2/ygo-flow-dryrun)（AGPL-3.0-or-later）；控制器/训练等上层业务属于**可选集成宿主（optional integrating host）**，依赖方向是宿主 → ygo-flow，本仓库不依赖任何宿主组件。更新历史见 [CHANGELOG.md](CHANGELOG.md)。

## 示例

Python 3.9+，纯标准库、无第三方依赖；克隆后在仓库根目录直接使用，或 `pip install .`。

```bash
python -m unittest discover -s tests -q   # 149 个合成 fixture 测试，无需卡数据
```

```python
from ygo_flow import flow_text, flow_compile

text = open("examples/flows/01-normal-summon-search.flow", encoding="utf-8").read()
res = flow_compile.compile_flow_text(text, deck="ExampleDeck")   # 静态编译，无卡数据也能跑
assert res["ok"]
```

flow 是裸语句序列，写游戏规则意图（发动效果、选卡、连锁、结束回合），不写引擎窗口步骤：

```flow
summon "直播☆双子 姬丝基勒"
chain "直播☆双子 姬丝基勒" {
  effect {
    spsummon "直播☆双子 璃拉" { place zone=monster column=5 }
  }
}
end
```

- 更多教学示例与读法：[examples/README.md](examples/README.md)；完整 Live☆Twin 连锁示例见 [examples/text/live-twin-chain.flow](examples/text/live-twin-chain.flow)。
- 完整语法（单一权威）：[skills/ygo-flow-dsl/](skills/ygo-flow-dsl/SKILL.md) 主册 + references 分册。
- 集成契约（宿主如何驱动 dryrun 与默认候选）：[docs/integration-contract.md](docs/integration-contract.md)；其余设计/规范文档见 [docs/](docs/)。
- 后端适配器契约（HAL/1 定稿规格 + 参考归一化骨架）：[docs/contract/ygo-hal-1.md](docs/contract/ygo-hal-1.md)；骨架 `ygo_flow/hal/` 独立于运行期（不被 compiler/runtime import），可离线跑合成 golden fixture。

## 数据

卡牌数据一律**使用者自备（upstream-licensed BYO）**：本仓库**不打包**任何 Konami 卡牌数据——没有 `cards.cdb`、Lua 脚本、卡文、卡图或禁限表；示例 flow 中的卡名只是提名性引用。

- **卡库**：自备 `cards.cdb` 用于卡名/卡号解析与校验，如 `flow.CardDB("/path/to/your/cards.cdb")`。
- **卡牌契约（可选）**：用内置提取器从自备 YGOPro 数据目录（`cards.cdb` + `script/c<id>.lua`）在本地静态生成 `ygo-card-contract/1` 契约（纯标准库、不执行 Lua、不联网）：

  ```bash
  python tools/card_contract_extractor/build_card_contracts.py --ygopro-dir /path/to/ygopro --card 12345678 --out local-contracts
  ```

  只读加载器默认读 `<cwd>/card_contracts`（可用 `YGO_CARD_CONTRACTS_DIR` 覆盖）；没有契约数据时 import 与静态编译仍可用。生成的契约含派生卡文/卡名/脚本片段，**只留本地、不要再分发**（上游许可与归属见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。

**许可：MIT** —— 见 [LICENSE](LICENSE)；源码带 `SPDX-License-Identifier: MIT` 头，第三方归属见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
