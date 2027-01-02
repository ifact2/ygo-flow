<!-- SPDX-License-Identifier: MIT -->
# subflows-and-control — 子 flow def/call 与控制流 call/try/any

> 本册是 `ygo-flow-dsl` 的子 flow/控制流分册（load_skill id `ygo-flow-dsl-subflows`）。权威规格：`docs/subflows-and-control.md`（正式规格 v1，2027-01-02）。样例由 `scripts/validate_examples.py` 离线 compile 验证。

## 1. 子 flow `def`（局内便利，phase 内可复用片段）
- 语法：文件**顶层** `def <name> { <语句> }`（name 匹配 `^[A-Za-z_][A-Za-z0-9_]{0,63}$`；顺序任意；同文件重名报 `def_duplicate`）。
- **限定单一 phase 内：禁 `phase`/`opp phase`/`end`**（报 `def_phase_forbidden`）；转阶段一定是主 flow 的能力。def 体沿用全部语句语法与作用域规则（结算提示仍写动作 effect{}/cost{} 内）；可含 call/try/any/if/while/branch/chain/动作。
- **会话级注册表**：任何含 def 的文件**编译成功**即注册进本局会话（跨文件整局可 `call local:`；同名最新覆盖）。模型视角：写过的 def 在上下文历史里，调用无需查表。局内复用不晋升进库；跨局复用才经复盘晋升成 `lib:` 资产。
- def-only 文件 = 合法库 def 容器模板；不能当主 flow 执行（安装拒 `def_container_not_executable`）。

## 2. `call`（引用，不是复制）
- `call local:<name>`：调本局会话注册表的 def。`call lib:<deck>/<flow_id>/<def_name>`：调库资产的某个 def（**永远最新 active，无 revision 限定**；deprecated/retired 资产报 `lib_def_unavailable`）。
- **复用=引用非复制**：源文件永远只含 `call ...` 一行，被调者文本留库里/注册表里；编译器解析 ref 就地内联验证/执行，库资产原封不动。要改编才用 `from_library` 复制副本（另一条路）。
- **主 flow 不可被 call**：`call lib:<deck>/<id>`（缺 def 段）报 `lib_ref_missing_def`；整回合线复用 = `flow_file:"library:<deck>/<id>"` 执行整个文件（既有机制）。
- **call 无参数**（flow 永远无参；参数化归策略脚本，§4）。嵌套 call 允许；环报 `call_cycle_detected`；深度上限 8 报 `call_depth_exceeded`。
- **被调子 flow 不满足 → 直接 interrupt**（call 是必须语义；除非 def 内部 if 守卫自行处理）。想可选 → 外围 `try`；多备选挑可行 → `any`。
- provenance：编译/安装记录 `subflow_calls`（ref/kind/def_sha256/源文件/行号），接资产复用统计。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
def negate_ash {
  chain 14558127 { effect { select_card [14558127] } }   # 灰流丽康（示意结算步骤）
}
phase Main1
call local:negate_ash
end
```

## 3. 控制流三原语 `call` / `try` / `any`（引擎仲裁可行性）
| 原语 | 语义 | 不可行时 |
| --- | --- | --- |
| `call X` | 必须执行 X | interrupt（模型须知道这步做不了） |
| `try X` | 可选执行 X | 静默跳过 + 记原因（带行号），不打断 |
| `any { X; Y; Z }` | 备选里取第一个可行（顺序=优先级） | 全不可行才 interrupt |

- 写法：`try call local:x`（可简写 `try local:x`）；`try { <语句> }`（内联块）；`any { call ...; call ... }`（分支=call 语句，local/lib 混用，1..8 个）；`try any { ... }` = 可选优先级选择（全不可行跳过而非 interrupt）。`all` 不需要：执行所有可行 = 一串 `try`（inclusive）；`any` 是 exclusive 挑一。
- **可行判据 = compile + dryrun 都过**（真实引擎权威；合法未知截断也算过）。探测无副作用（模拟不动真实场况），只有被采用分支真正执行。
- **双重探测**：编译期（有当前快照）验证并报告选中分支；运行期到达节点对活快照重探，场况漂移可切换。预算每节点 ≤8 次 dryrun / ≤4s；默认短路（第一个可行即停）。
- **快照相对**：verified 相对探测快照；无引擎时标 `control_unverified`/降级回退（静态照过，不宣称卡效已验证）。
- **可观测**：选中分支 + 各失败分支原因带行号（`flow_control_probe/skip/interrupt` 事件）；跳过不是黑箱，喂 review/调试。
- try/any 是计划层控制节点：**不写在 chain/effect/cost 结算作用域内**（报 `text_control_scope`）；可在主 flow/def 体/phase 平级/if/while/branch 内。分支内动作仍须逐行动结算完成。
- 适应性谱系：`if`（模型声明条件）→ `try`（引擎仲裁单个可选）→ `any`（引擎仲裁多个挑一）→ 经验生成 flow（Python 读环境，复盘离线）。

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0
def search_engage {
  activate 63166095                                        # 闪刀起动-交闪
  effect { select_card card_id=9726840 count=1 zone=deck } # 检索连刀
}
def negate_ash {
  chain 14558127 { effect { select_card [14558127] } }       # 灰流丽康（示意）
}
phase Main1
call local:search_engage        # 必须：检索不到就 interrupt
try call local:negate_ash       # 可选：能康就康，不能就算（记原因）
any {                           # 备选挑第一个可行（引擎仲裁）
  call local:search_engage
  call local:negate_ash
}
end
```

## 4. 经验生成 flow = 参数化层（模型不写参数）
- flow 永远具体无参；泛化由策略脚本承担：复盘蒸馏的确定性 Python 读全量环境 → 算置信度 → **文本拼接把具体值烤进 flow 文本** → 框架 parse → compile+dryrun 验证门 → 通过才 install（source=exp_script；宿主策略层可用自己的机制在 select_idle/select_battle/select_chain 空窗接管整段）。
- 验证门权威：置信度不能替代引擎推演；生成实例**不晋升进库**（存生成器不存实例）；漂移走既有 interrupt/replan。对模型：用一个经验 ≈ 调一个 flow（使用点 interchangeable，区别在来源/可塑性）。

## 5. 错误码速查
| 错误码 | 原因 → 修正 |
| --- | --- |
| `def_not_top_level` / `def_name_invalid` / `def_duplicate` / `def_empty` | def 不在顶层/名非法/重名/空体 → 顶层写合法名非空 def |
| `def_phase_forbidden` | def 体含 phase/end → 删掉；转阶段写主 flow |
| `call_ref_invalid` / `lib_ref_missing_def` | ref 格式错/缺 def 段 → local:<name> 或 lib:<deck>/<flow_id>/<def_name>；整文件执行用 library: 提交 |
| `local_def_not_found` | 注册表无此 def（附可用名）→ 先写 def 文件并 compile 成功 |
| `lib_flow_not_found` / `lib_def_not_found` / `lib_def_unavailable` | 库无此 flow/def/资产已弃用 → library_list 核对 ref |
| `call_cycle_detected` / `call_depth_exceeded` / `call_expansion_too_large` | 引用环/超深度 8/超体量 → 解开环/压平嵌套 |
| `text_control_scope` / `empty_any_block` / `any_too_many_branches` / `any_branch_invalid` | try/any 写进结算作用域/空块/>8 分支/分支非 call → 移到计划层/补分支/≤8/分支写 call |
| `any_no_feasible_branch` / `any_probe_budget_exhausted` | 全不可行/预算耗尽无可行（编译错误/运行 interrupt）→ 换备选或接受 replan；try 全不可行=合法跳过 |
