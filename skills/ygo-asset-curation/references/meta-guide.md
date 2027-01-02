<!-- SPDX-License-Identifier: MIT -->
# meta 补写指南（分册）

读本册的时机：要给 flow 写/补头注释、给策略脚本补 META，或校验报 `text_meta_*` / `E_FLOW_META_*` / META 不完整时。

## 1. flow 头注释（文档头）
位置：flow 文件第一条执行语句之前的连续注释块，每行 `# @key: value`；写明后必须完整合法（soft 规则：不写=untagged，仍可运行/晋升，但不能按卡/轴精准命中）。

字段（v1）：
- `@intent`（1..400 字，必填）：这个 flow 做什么、什么时候用；写功能，不写引擎窗口细节。
- `@cards`（必填规则见下）：逗号分隔卡号或 cards.cdb 精确卡名，最多 24；`card_template`/`response` 必须非空；`line` 可写 `-` 或省略=[]。
- `@kind`（必填）：`card_template`（单卡/单动作模板，依赖该卡可见）| `line`（主轴/连线，按 deck/@when 过滤，不按卡隐藏）| `response`（响应窗口模板，需响应窗口或显式 @when）。
- `@requires`（1..600 字，必填）：成立硬前提 + 【槽位】说明；也是评审与注入过滤的重要依据。
- `@axis`（可选）：所属轴 id（不按卡组）；`@when`（可选）：JSON 对象，复用 flow.when 条件语法。

示例（占位为说明，实际必须用真实卡号/卡名与当前卡库可解析的值）：
```flow
# @intent: 检索主轴：用检索效果找到核心动点并完成展开（按本局检索目标改写）
# @cards: <检索源卡号>, <核心动点卡号>
# @kind: line
# @requires: 检索源可用且核心动点在卡组/额外；墓地无冲突对象
# @axis: <axis_id>
# @when: {"phase_in": ["Main1"]}

auto {
  select_card count=min
}

activate <检索源卡号>
effect {
  select_card <核心动点卡号> count=1
}
end
```

注意：实际 `@when` 必须写合法 JSON；`@cards` 的卡名必须与 cards.cdb 精确匹配；`@intent`/`@requires` 不能空；`@kind` 只允许三值。不要写 `@note` 之外未识别 key。

## 2. JSON 源（历史/库文件）
JSON 顶层 `meta` 用 schema `ygo-flow-meta/1`；字段与头注释同源（intent/cards/kind/requires/axis/when；`x_` 前缀可放扩展）；未知字段报错。文本 flow 改头注释即改 flow sha，库 index 里的 meta 缓存只是展示用，加载仍以 doc 为准。

## 3. 补 meta 的操作顺序
1. 先确认功能/前提/触发窗口（从正文与 review 证据读），不要凭猜测写。
2. 在 work 文件头注释写好字段（或对现有 JSON 库文件补 `meta`）。
3. 校验 flow（compile/dryrun）与 meta：`python scripts/validate_asset_meta.py --state-dir <revision目录> --require-meta`（对旧存量先不加 `--require-meta` 看 untagged 数量）。
4. 需要批量补存量：离线 `python scripts/backfill_flow_metadata.py --state-dir <rev> --write`（只补无 meta、不覆盖已有、写后校验；先 `--report/--check` 看草案）。
5. 复盘里把补过 meta 的更新以 `replace` 提交（新内容带 meta）；新 flow 走 `promote_from_work`。

## 4. 策略脚本 META 最小集
`META` 是模块级字典，至少：`id`（=文件名去 .py）、`axis`（=轴目录名；general 可省略/None）、`kind`、`mode`（`decision` 或 `deferred`）、`auto宿主策略层`（bool）、`prompts`（可接受的 prompt 列表）、`when`（前提）、`trigger`（触发说明）、`claim`（经验原文）、`source`（来源 review/迁移）、`handling`（决策动作说明）。可执行脚本还必须有 `evaluate(ctx)`；deferred 脚本加 `executable=False, reason, destination`。

经验示例（示意；不要把占位当真实卡）：
```python
META = {
    'id': 'exp.review.example-avoid-line',
    'axis': 'general',
    'kind': 'pitfall',
    'mode': 'decision', 'auto宿主策略层': False,
    'prompts': ['select_chain'],
    'when': {'prompt_in': ['select_chain'], 'phase_in': ['End'], 'turn_player': 'you'},
    'trigger': '结束阶段自己连锁窗口',
    'claim': '结束阶段没有明确收益时不要额外消耗资源连锁',
    'source': 'review:s-<sid>',
    'handling': 'forbid_names: 指定不该用的卡名；不适用返回 no-match',
}
```

## 5. 常见校验失败
- `text_meta_required` / `text_meta_*`：缺 intent/kind/requires 或 card_template/response 没写 cards；kind 非法；@when 不是合法 JSON；卡名查不到/歧义。
- `E_FLOW_META_REQUIRED` / `E_FLOW_META_INVALID`：review/promote 时新 flow（promote_from_work/replace）没有合法 meta 或必填为空。
- 经验 META：id ≠ 文件名、axis ≠ 目录、缺 when/trigger/claim/source/handling、deferred 缺 reason/destination；不要手写统计字段。
- 不要为了过校验写假卡号/假前提；必要时回退为 untagged（新 promote 不能省）或补证据后再写。