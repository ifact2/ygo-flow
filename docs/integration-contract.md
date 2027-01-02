<!-- SPDX-License-Identifier: MIT -->
# 集成契约：宿主如何驱动 ygo-flow 的真实推演与默认候选

> 范围：公开基础设施 L1（本仓库）通过 duck-typed 对象/HTTP 与集成方协作的字段级契约。
> 公开包**不 import** 任何宿主模块；下面所有字段缺失时都必须安全降级。
> 基础设施与宿主的依赖方向是：宿主 → ygo-flow。

## 1. 最小接入示例

`settings` 是**属性访问对象**（`SimpleNamespace` 或宿主配置类；普通 dict 不行），`se` 是**会话状态 dict**。

```python
from types import SimpleNamespace
from ygo_flow import core_dryrun, flow_compile, flow_text

settings = SimpleNamespace(
    core_dryrun_enabled=True,
    core_dryrun_url='http://127.0.0.1:8788',
    core_snapshot_url='http://127.0.0.1:7711',
    core_dryrun_timeout_seconds=5.0,
    core_snapshot_timeout_seconds=3.0,
    core_dryrun_token='', core_dryrun_token_file='',
    core_dryrun_optimistic_unknown=True,
    core_dryrun_static_confidence=False,
    core_dryrun_record_room_fallback=False,
    core_dryrun_record_room_url='',
    core_dryrun_record_room_token='', core_dryrun_record_room_token_file='',
    counterfactual_timeout_seconds=30.0,
    windbot_db='/path/to/your/cards.cdb',
    spsummon_max_expansion_attempts=8,
    spsummon_expansion_budget_ms=4000,
    spsummon_contract_strict=False,
    flow_exp_default_enabled=True,
    flow_exp_default_max_events=4,
    flow_exp_default_max_attempts=6,
    flow_exp_default_budget_seconds=8.0,
    flow_exp_default_max_candidates=3,
)
se = {'room': 'room-id', 'name': 'session-name',
      'disruptions': None, 'recent_decisions': []}
out = core_dryrun.check_flow(settings, se, flow_doc)
```

`Settings`/`SessionState` 的其它键由宿主自行保存；公开代码只读取下表列出的键。

## 2. `settings` 属性清单（公开代码实际读取的 23 个）

| 属性 | 默认/缺失行为 | 用途 |
| --- | --- | --- |
| `core_dryrun_enabled` | `True` | 关闭时 `configured()` 为假，返回 `degraded='disabled'` |
| `core_dryrun_url` | `''` | L2 sidecar 基址；`POST <url>/dryrun` |
| `core_snapshot_url` | `''` | 快照源基址；`GET <url>/core-dryrun/snapshot` |
| `core_snapshot_timeout_seconds` | `3.0` | 快照 HTTP 超时（秒） |
| `core_dryrun_timeout_seconds` | `5.0` | dryrun HTTP 超时（秒）；宏扩展也使用 |
| `core_dryrun_token` / `core_dryrun_token_file` | `''` | 请求头 `X-Core-Dryrun-Token`；文件优先读取，读取失败回退到值 |
| `core_dryrun_optimistic_unknown` | `True` | 请求 options 默认带 `optimistic_unknown: true`；结果会如实标注 |
| `core_dryrun_static_confidence` | `False` | 请求 options 带 `static_confidence: true` |
| `core_dryrun_record_room_fallback` | `False` | 快照 404 `room_not_found` 或 401/403 时改走 record-room pending 快照 |
| `core_dryrun_record_room_url` | `''` | record-room 基址；缺省回退 `core_snapshot_url` |
| `core_dryrun_record_room_token` / `core_dryrun_record_room_token_file` | `''` | record-room 请求 token；缺省回退普通 dryrun token |
| `counterfactual_timeout_seconds` | `30.0` | 反事实请求超时（秒） |
| `windbot_db` | `''` | 自备 `cards.cdb` 路径（用于卡名/卡号展示；不影响编译判定） |
| `spsummon_max_expansion_attempts` | `8` | `spsummon` 宏引擎引导展开的候选尝试上限 |
| `spsummon_expansion_budget_ms` | `4000` | 宏引擎展开的墙钟预算（毫秒） |
| `spsummon_contract_strict` | `False` | 契约摘要与 `spsummon` 不符时：`True` 仅在契约 calibrated 时升级为错误；否则只是 warning |
| `flow_exp_default_enabled` | `True` | 是否启用 `default_candidates` 默认候选链 |
| `flow_exp_default_max_events` | `4` | 解析的 default 事件上限 |
| `flow_exp_default_max_attempts` | `6` | 试推演次数上限 |
| `flow_exp_default_budget_seconds` | `8.0` | 默认候选链墙钟预算（秒） |
| `flow_exp_default_max_candidates` | `3` | 每个 default 事件尝试的候选上限（1..8） |

缺失任何属性都按上表默认值处理；真实 dryrun 至少需要 `core_dryrun_enabled`、`core_dryrun_url`、`core_snapshot_url`。

## 3. `se` 键与 dryrun 结果字段

`check_flow`/`flow_macro` 直接读取的 `se` 键：

| 键 | 类型 | 用途 |
| --- | --- | --- |
| `room` | str | 快照查询的 room；为空 → `degraded='no_room_or_name'` |
| `name` | str | 快照查询的 session 名；为空同上 |
| `disruptions` | dict/None | 透传给 sidecar 的 `duel_context.disruptions`；结构由宿主定义，dryrun 只透传/回显 |
| `recent_decisions` | list[dict] | 最近决策，sidecar 只取最后 8 条用于默认候选上下文 |

L1 的结果字段（宿主可存回会话状态/事件）：`status`、`steps`、`asserts`、`assumptions`、`notes`、`optimistic_mode`、`optimistic_unknown`、`resolution`——它们是 dryrun 结果的读取/回显字段，不是 `check_flow` 的输入必填项。审计清单中的 11 个 `se`/结果相关键即 `asserts, assumptions, disruptions, name, notes, optimistic_mode, optimistic_unknown, recent_decisions, resolution, room, steps`（外加现在的新 `status`）；真实输入只有上表 4 个。

## 4. 快照 HTTP 协议

### 4.1 正常 pending 快照

```http
GET <core_snapshot_url>/core-dryrun/snapshot?room=<room>&name=<name>
X-Core-Dryrun-Token: <token>   # 可选，仅当配置了 token
```

响应（JSON）必须包含：`snapshot_b64`（字符串）、`pending_message_b64`（字符串）、`seat`（0 或 1）。可选：`phase`、`turn_player`、`turn`、`prompt`。缺失/格式错误 → `DryrunUnavailable('snapshot_bad_payload'/'snapshot_bad_seat')`。

### 4.2 record-room pending 回退（仅 `core_dryrun_record_room_fallback=True`）

```http
GET <core_dryrun_record_room_url|core_snapshot_url>/core-dryrun/record-room?room=<room>&pending=1
X-Core-Dryrun-Token: <record-room token>
```

响应 `pending.snapshot_b64` + `pending.pending_message_b64`，座位取 `agent_seat` 或 `pending.actor_seat`；可选 `phase`/`turn_player`/`turn`/`prompt`。

## 5. dryrun 请求/响应

```http
POST <core_dryrun_url>/dryrun
Content-Type: application/json
X-Core-Dryrun-Token: <token>
```

请求体：

```json
{
  "schema": "ygo-dryrun-request/1",
  "snapshot_b64": "...",
  "pending_message_b64": "...",
  "flow": { "schema": "ygo-flow/1", "id": "...", "deck": "...", "steps": [] },
  "duel_context": { "view_player": 0, "phase": "Main1", "turn_player": 0, "turn": 1, "disruptions": null },
  "options": { "optimistic_unknown": true, "default_overrides": [], "track_defaults": true,
               "recent_decisions": [] }
}
```

- `options` 键：`static_confidence`、`optimistic_unknown`、`default_overrides`（`{occurrence, prompt, source, choice, script, confidence}`）、`track_defaults`、`recent_decisions`（最多 8 条）以及宿主 `runtime_options` 透传键（非 None 才发送）。
- 响应是 JSON 对象；L1 读取 `ok`、`errors`、`warnings`、`baseline.{status,steps,resolution,trace}`、`assumptions`、`notes`、`optimistic_mode`、`optimistic_unknown`、`asserts` 等。
- `effect=N` 传输装饰：L1 在请求副本上为带 `effect` 的 chain 步加 `effect_desc`（int）、`effect_trigger`（bool）、`effect_descs`（int 列表）；无法解析时加 `effect_unresolved`（字符串原因）。TS sidecar 必须按 `effect_desc` 过滤 offer，`effect_unresolved`/缺 `effect_desc` 一律 fail-closed，绝不回退到首个 offer。canonical flow 与 sha256 不变。
- 典型降级：`configured()` 假 → `degraded='disabled'`；缺 room/name → `no_room_or_name`；HTTP 错误/URLError → `degraded='dryrun_http_<code>'`/`dryrun_URLError`；响应缺 `ok` → `dryrun_bad_payload`。`degraded` 非空时 `ok=false` 且 `simulation.level='degraded'`。

## 6. `default_candidates`（可选默认决策链）

`check_flow(settings, se, flow, default_candidates=fn, ...)` 的 `fn(event)` 接收一个 default 事件（至少含 `prompt`、`mechanical_choice`），返回候选列表（按置信度降序）：

```python
def candidates(event):
    return [{"choice": ["chain:0"], "script": "host-rule:1",
             "confidence": 0.9, "matched_pattern": "handtrap"}]
```

L1 只依赖 `choice` 非空与可选 `script`/`confidence`/`matched_pattern`；候选被代入该 occurrence 的真实 dryrun 验证，首个使整条 flow 通过者接管，否则回退机械默认。不传 `default_candidates` 时只走机械默认。

## 7. `playbook` / `guards.json`（可选）

`ygo_flow.policy` 的默认响应策略可读取一份 BYO 的 `guards.json`：环境变量 `YGO_FLOW_PLAYBOOK_FILE` 直接指文件，或 `YGO_FLOW_KNOWLEDGE_DIR` / 当前目录 `knowledge/` 下的 `playbook/guards.json`。缺数据返回 `{}`，不报错。

公开代码使用的 schema（都是可选键）：

```json
{
  "guards": {
    "walls": {"name_contains": ["..."], "atk_gte": 3000},
    "card_facts": {"gift_lp": [{"name_contains": ["..."], "lp_gain": 1000}]},
  }
}
```

`playbook.load(force=False)` / `guard(name)` / `card_facts(name)` / `name_matches(name, patterns)` / `is_wall_monster(card)` 是通用读取器；`policy` 只使用 `is_wall_monster`。真实卡名/阈值策略数据由宿主提供，不在本仓库。

## 8. 最小错误处理约定

- 公开函数**不抛**网络/配置异常：`check_flow` 返回 `{attempted, available, ok, errors, warnings, degraded, ...}`；`dryrun_flow`/`fetch_snapshot` 抛 `DryrunUnavailable` 供上层捕获。
- 导入 `ygo_flow` 不要求 `cards.cdb`、契约目录或任何宿主机模块；缺契约时 `effect=N` 以带行号编译错误（`effect_number_contract_missing` 等）返回。
- `degraded`/`static`/`available=false` 绝不当作卡效已验证；`ok=false` 时不得当通过。