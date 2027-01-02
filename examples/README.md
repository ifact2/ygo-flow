<!-- SPDX-License-Identifier: MIT -->
# examples/ — 3.0 文本 DSL 示例

`examples/flows/*.flow` 是当前 `ygo-flow-text/3.0` 语法的教学示例（旧 canonical JSON 示例已删除；开发期不考虑兼容）。它们展示的是**游戏规则意图**（发动效果、选卡、连锁、结束回合），不写引擎窗口步骤：`select_effect_yn`、`select_place`、`select_unselect_card` 等由编译器/执行层适配。

| 文件 | 场景 | 关键语法 | 编译模式 |
| --- | --- | --- | --- |
| `01-normal-summon-search.flow` | 通召 + 效果检索 + 战阶 | `summon … effect { select_card … }`、`activate … effect { … }`、`battle`/`attack`/`end_battle`、头注释 meta（`auto {}` 已移除，机械默认由执行层无条件处理） | 普通 compile |
| `02-spsummon-effect-chain.flow` | 效果特召 + 登场诱发连锁（Live☆Twin） | `chain`、`opp chain`、`spsummon` 宏（`place`/`chain`）、`end` | 普通 compile；宏无快照时只有静态预览 |
| `03-opponent-response.flow` | 对方回合响应（对方 G → 我方灰流丽） | `opp chain` + 我方 `chain` | `opponent_response=True`（对方回合 authoring） |
| `04-multistep-line.flow` | 多步展开线 | `phase Main1`/`phase Battle` 瞬时声明 + 平级行动、多步检索/通召 | 普通 compile |
| `05-end-turn.flow` | 结束回合与 End 阶段 | `end`（裸写=phase End+end 语法糖；己方 End 阶段 `select_chain` 机械 pass） | 普通 compile |
| `06-subflow-try.flow` | 子 flow `def`/`call` 与 `try` | 顶层 `def`、`call local:`、`try call`（无引擎时控制节点只做静态校验） | 普通 compile（有快照时由宿主 probe_fn 仲裁） |

## 说明

- 示例中的卡名来自 OCG 卡名（`cards.cdb` 完整卡库）；**本仓库不附带任何卡数据、Lua、卡文或禁限表**。示例注释里的效果是教学性转述，不是官方卡文。
- 无对局快照时 `compile` 只有静态结果：`02` 的 `spsummon` 只得到静态预览（`macro_expansion.strategy=static_preview`、`verified=false`、`needs_engine=true`），**不能据此声称卡效已验证**；真正由引擎证明需要 L2 `ygo-flow-dryrun` sidecar + 本局快照。
- `03` 只用于对方回合的 `select_chain` 响应窗口，用 `opponent_response=True` 编译；普通己方回合 compile 报 `single_step_flow` 是预期的（没有已承诺动作，也没有对方回合窗口）。
- 示例只用于教学，不保证在你的卡组/卡库上能实际展开；把卡名换成你自己卡组里可解析的卡名并跑真实 dryrun 后再使用。`06` 的 `try` 在无快照时只是静态通过；真实可行性由宿主注入的 `probe_fn` 用 dryrun 仲裁。

## 验证

```bash
# 仅语法/静态编译（不需要卡数据）
python scripts/validate_examples.py

# 用你自备的 cards.cdb（或 YGOPRO_DIR）额外验证卡名/卡号可解析
python scripts/validate_examples.py /path/to/cards.cdb
```

`scripts/validate_examples.py` 对每个 `.flow` 调 `flow_text.parse_flow_text` + `flow_compile.compile_flow_text`；`03-*` 自动用 `opponent_response=True`。输出 JSON（`valid_all` 为真才算通过）。

`examples/decks/*.ydk` 是 2026-12-27 的旧卡组卡号表，保留给卡牌契约提取器的 `--deck` 演示；它们不是 flow 示例，也不保证与上面的示例卡组匹配。
