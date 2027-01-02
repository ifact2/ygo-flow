<!-- SPDX-License-Identifier: MIT -->
# 子 flow `def`/`call` 与控制流 `try`/`any`（公开规格摘要）

> 代码权威：`ygo_flow/flow_subflow.py`（引用展开）、`ygo_flow/flow_control.py`（探针编排）、`ygo_flow/flow_text.py`（语法）、`ygo_flow/flow.py`（校验）。
> 会话级 def 注册表、host flow 库、真实引擎探针与预算由**集成宿主**提供；公开包只提供纯逻辑与扩展点。

## 1. `def`（子 flow 模板）

```flow
# ygo-flow-text/3.0
def search {
  activate 63166095
  effect { select_card card_id=9726840 count=1 zone=deck }
}
phase Main1
call local:search
end
```

- `def <name> { ... }` **只能出现在文件顶层**；名字 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`；同文件重名 `def_duplicate`。
- def 体限定单一 phase：**禁止 `phase` / `opp phase` / `end`**（`def_phase_forbidden`）；空体 `def_empty`。
- 可含 call/try/any/if/while/branch/chain/动作；结算提示步骤仍在动作 `effect{}`/`cost{}` 内。
- 只有 def 的文件是合法模板，但作为主 flow 执行会被拒（`def_container_not_executable`）。

## 2. `call`（引用，不是复制）

- `call local:<name>`：同文件 def 无需解析器；跨文件 / 跨 flow 走**会话级 def 注册表**。
- `call lib:<deck>/<flow_id>/<def_name>`：走 host flow 库的**最新 active** 资产；deprecated/retired 报 `lib_def_unavailable`。
- 主 flow 不可被 call：`call lib:<deck>/<flow_id>` 报 `lib_ref_missing_def`；整份资产执行仍用 `flow_file: "library:<deck>/<id>"`。
- 无参数；嵌套允许；环 `call_cycle_detected`；默认深度上限 8（`call_depth_exceeded`）、展开体量上限 2048（`call_expansion_too_large`）。
- 展开是**引用语义**：源文件/库资产不改写，调用点内联；编译/安装记录 `subflow_calls` provenance（ref/kind/deck/flow_id/def_name/def_sha256/source_path/source_ref/line）。
- def 不满足 → 必须语义，直接 interrupt；想可选请用 `try`，多备选请用 `any`。

## 3. 宿主 resolver 契约

`compile_flow_text(..., subflow_resolver=resolver, subflow_max_depth=8, subflow_max_steps=2048)`；`flow_subflow.expand_calls(doc, resolver=..., line_map=..., max_depth=..., max_steps=...)`。

```python
class MyResolver:
    def local(self, name):
        # 返回 {"steps": [...], "source_path": "defs.flow", "line": 2, "sha256": "..."} 或 None
        return registry.get(name)
    def names(self):            # 可选：错误消息里列可用名
        return list(registry)
    def lib(self, deck, flow_id, def_name):
        # 成功：{"steps": [...], "line": 2, "sha256": "..."}
        # 失败：{"error": "lib_flow_not_found"|"lib_def_not_found"|"lib_def_unavailable"|"lib_def_invalid"}
        return library_lookup(deck, flow_id, def_name)
```

- 注册表语义由宿主决定（例如：任何含 def 的文件编译成功即登记、同名最新覆盖、会话内跨文件可用）；公开包不持久化会话注册表。
- `flow_library.save_flow` 会把 def 名字缓存到 entry `def_names`（排序前 64），便于宿主列出可 call 的 def；doc 仍以 flow 文件为准。

## 4. `try` / `any` 控制节点

| 原语 | 语义 | 不可行时 |
| --- | --- | --- |
| `call X` | 必须执行 | interrupt |
| `try X` | 可选执行 X | 跳过并记录原因（带行号），不中断 |
| `any { X; Y; Z }` | 备选取第一个可行（书写顺序=优先级） | 全部不可行才中断 |
| `try any { ... }` | 可选优先级选择 | 全部不可行时合法跳过 |

- 写法：`try call local:x` / `try local:x`（简写）/ `try { <语句> }` / `try lib:D/f/n`；`any { call local:a; call lib:D/f/n }`（1..8 个分支）；`try any { ... }`。
- 只能写在计划层（主 flow/def 体/phase 平级/if/while/branch）；**不能写进 chain/effect/cost 结算作用域**（`text_control_scope`）。空 `any` 报 `empty_any_block`，非 call 分支 `any_branch_invalid`，超过 8 个 `any_too_many_branches`。
- 可行性 = 静态编译 + 真实 dryrun 通过（合法 `return unknown` 截断也算通过）；探测无副作用，只有被采用的分支真正执行。
- 双重探测：编译期（有快照时）与运行期到达节点时各探一次；快照相对（`snapshot_sha256` 记录），场况漂移可换分支。每节点默认最多 8 次 probe / 4000ms；默认短路（第一个可行即停），`full=True` 时全探。
- `probe_fn(candidate_doc) -> {"ok": bool, "errors": [...], "snapshot_sha256": "...", "degraded": "..."}` 由宿主注入；例如宿主用公开 `core_dryrun.check_flow(settings, se, candidate_doc, snap=shared_snapshot)` 包一层。引擎不可用时 `verified=false`，宿主可按 `fallback_steps` 回退（编译期选择 → any 首分支 / try 跳过）并标记降级。
- 错误：`any_no_feasible_branch`、`any_probe_budget_exhausted`；try 全不可行是合法 `skipped`（不是错误）；`degraded` 时停止编排并 `verified=false`。

```python
from ygo_flow import flow_compile, flow_control

def probe(candidate_doc):
    return {"ok": check_with_real_engine(candidate_doc), "errors": [],
            "snapshot_sha256": snapshot_sha}

r = flow_compile.compile_flow_text(text, deck='D', subflow_resolver=resolver)
if r.get('ok') and r.get('doc'):
    rep = flow_control.probe_doc(r['doc'], probe, line_map=r.get('line_map'))
```

## 5. 错误码速查

| 错误码 | 原因 → 修正 |
| --- | --- |
| `def_not_top_level` / `def_name_invalid` / `def_duplicate` / `def_empty` | def 不在顶层 / 名字非法 / 重名 / 空体 → 顶层写合法非空 def |
| `def_phase_forbidden` | def 体含 phase/opp phase/end → 删除；转阶段写主 flow |
| `call_ref_invalid` / `lib_ref_missing_def` | ref 格式错 / 缺 def 段 → `local:<name>` 或 `lib:<deck>/<flow_id>/<def_name>` |
| `local_def_not_found` / `call_resolver_required` | 注册表无此 def / 需宿主 resolver → 先登记 def；跨文件/lib 传 resolver |
| `lib_flow_not_found` / `lib_def_not_found` / `lib_def_unavailable` / `lib_def_invalid` | 库无 flow / 无 def / 已弃用 / def 体非法 |
| `call_cycle_detected` / `call_depth_exceeded` / `call_expansion_too_large` | 引用环 / 超深度 8 / 超体量 2048 |
| `text_control_scope` / `empty_any_block` / `any_too_many_branches` / `any_branch_invalid` | try/any 在结算作用域内 / 空块 / >8 分支 / 分支非 call |
| `any_no_feasible_branch` / `any_probe_budget_exhausted` | 全不可行 / 预算耗尽 → 换备选或接受 replan |

## 6. 与 `effect=N`、`select=assert` 的组合

- 分支内动作仍须逐行动结算完成；`try`/`any` 不替代结算完整性检查。
- `effect=N` 是卡文序号（1-based）→ 契约 `effect_numbers` → 引擎 desc；与 `index`/`desc_contains`/`offer` 互斥。缺契约/旧契约/冲突/未映射都 fail-closed（带 1-based 行号），不猜 offer 顺序。
- 唯一/强制选择窗口的 select 步骤可省略；写了=断言（`select_assert`），自动层/引擎结算满足即继续；多 offer 绝不跳过。