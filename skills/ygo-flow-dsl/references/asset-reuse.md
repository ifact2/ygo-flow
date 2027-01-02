<!-- SPDX-License-Identifier: MIT -->
# asset-reuse — 库 flow 读取、直接 ref、副本小改与动态 entry

> 本册是 `ygo-flow-dsl` 的资产复用分册（load_skill id `ygo-flow-dsl-assets`）。样例由 `scripts/validate_examples.py` 离线 compile 验证；真实复用证据见 r11 报告（`the maintainers' internal notesygo-s1-round-11-20270101.md`）。

## 1. 资产与 ref
- 留存 flow 是**只读资产**（宿主 flow 库优先，其次内置 `host flow assets`）；**不会自动安装/注入**。是否用、用哪份由你显式提交。
- `flow_tool library_list`：列出当前 deck 可用的库 flow（ref、id、描述、关键动作等）。
- `flow_tool library_read {"ref":"library:<deck>/<id>"}`：返回正文 `text`、是否缺卡的 `missing_cards`、`diff`/`diff_text`（缺卡与需删/换的步骤；flow 前序 select 检索得到的卡不算缺卡）。
- 提交用 `flow_file`：`"library:<deck>"`（内置卡组默认 flow）或 `"library:<deck>/<id>"`（库 flow）；提交后仍按普通 compile/dryrun/install 校验。

## 2. 三句分工（先选路，再写）
| 匹配程度 | 动作 | 要不要复制/改正文 |
| --- | --- | --- |
| **完全匹配**当前局面 | `flow_file:"library:<deck>/<id>"` 整份从头执行 | 不复制、不改 |
| 同一模板本局已打到中途，只想换续写起点 | 同一 `flow_file` + 顶层 `"resume":true` + `"entry":"<定位器>"` | 不复制、不改正文 |
| 缺卡或需要删/换 1-2 步 | 先 `library_read` 看 `diff`/`diff_text`；`flow_tool write` 带 `from_library` 复制到沙箱副本；最小改动后 compile/dryrun 提交副本 | 复制副本，只改缺的 1-2 步 |

**禁止从零重写已验证主干**；**不要改库里的模板**；**不要给库模板正文塞 resume**（模板带 resume 元数据会被拒 `resume_dynamic_only`；文本手写 resume 报 `text_resume_dynamic_only`）。

### 2.1 def 片段复用（2027-01-02，引用非复制）
- 库资产可含 `def` 子 flow（目录列 `def_names`）。在自己主 flow 里 `call lib:<deck>/<flow_id>/<def_name>` 嵌一个 phase 内片段——**源文件只含 call 一行，库文本原封不动**（最新 active，无 revision；deprecated 报 `lib_def_unavailable`）。
- 本局自己写的 def：`call local:<name>`（会话级注册表，编译成功即注册，跨文件整局可用）。
- 与整文件复用分工：整回合线 = `library:<deck>/<id>` 执行整个文件；片段 = `call lib:.../<def>`；要改编才 `from_library` 复制副本。主 flow 不可被 call。详见 `subflows-and-control.md`。

## 3. 工具调用形
```json
{"flow_tool":{"tool":"library_list"}}
```
```json
{"flow_tool":{"tool":"library_read","ref":"library:SkyStriker2026/t1"}}
```
```json
{"flow_tool":{"tool":"write","path":"t1-copy.flow","from_library":"library:SkyStriker2026/t1"}}
```
（`write` 省略 `content`；`from_library` 别名 `library_ref`/`copy`/`copy_from`。复制后返回 `copied_from` 与 `diff`。）

最终提交：
```json
{"flow_file":"t1-copy.flow"}
```
或完全匹配时：
```json
{"flow_file":"library:SkyStriker2026/t1"}
```
flow-required 终稿的 `choice` 可省略（由 flow 入口推导）；写了必须与入口一致。

## 4. 真实案例（r11 sky-20）
- 14:42:58 `flow_tool.library_read` → `library:SkyStriker2026/t1`，`missing_cards=["禁忌的圣冠","旋风"]`。
- 14:43:02 `flow_write` `from_library=library:SkyStriker2026/t1` → `t1-copy.flow` 成功（这是 `from_library` 副本路径首次真实走通）。
- 之后对副本做最小改动：删掉手里没有的 `禁忌的圣冠` / `旋风` 两步，保留已验证主干（交闪→检索连刀→零衣→燎里→回收交闪→盖牌→end），再 `flow_dryrun` → 提交副本。
- 没有 `library_submit` 事件（那不是直接 ref 安装）：`from_library` 是**副本路径**，按副本提交；复用指标见 r11 报告（记录缺口已列该单）。

## 5. 库模板正文示例（3.0，card_id 版；等价于 t1 的步骤结构）

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0  # 纯计划模板：不写 resume；卡引用用 card_id（从 observation 的 id 取）
activate 63166095                        # 闪刀起动-交闪
effect { select_card card_id=9726840 count=1 zone=deck }   # 检索 闪刀起动-连刀
summon 26077387                          # 闪刀姬-零衣
activate 26077387
effect {
  select_card card_id=63288573 count=1 zone=extra  # 闪刀姬-燎里
  select_card card_id=63166095 count=1 zone=grave  # 回收 闪刀起动-交闪
}
set_spell 98338152                       # 闪刀机-黑寡妇抓锚
set_spell 98829635                       # 禁忌的圣冠
set_spell 5318639                        # 旋风
end
```

### 5.1 副本小改（手里没有 禁忌的圣冠/旋风，删掉这两步）

<!-- dsl-example: {} -->
```flow
# ygo-flow-text/3.0  # t1 的副本：只删了缺卡的两步，其余主干不改
activate 63166095
effect { select_card card_id=9726840 count=1 zone=deck }
summon 26077387
activate 26077387
effect {
  select_card card_id=63288573 count=1 zone=extra
  select_card card_id=63166095 count=1 zone=grave
}
set_spell 98338152
end
```

只改 1-2 步后提交副本；不要顺手重写整个计划。

## 6. 选择器对不上时（动态 entry vs 副本）
- 前缀确实执行过、当前停在模板中间的某个 prompt：**先试动态 entry**（同一 ref + `resume:true` + `entry`）。entry 的标签形式必须与模板一致：模板用 `card_id` 写 `id:<n>`，模板写卡名就写卡名（见 resume 册）。
- 当前 prompt 是 `select_unselect_card`：由 `select_card` 步骤回答（一次性目标选择，运行时自动 toggle→finish）；entry 指到模板里那个 `select_card` 步骤（不是已执行过的上一动作），或先复制副本补上这一条再提交。
- 模板缺卡/某步在当前局面不适用：副本 + 最小改动；改完仍要 compile/dryrun（静态通过≠真实可执行）。
- 完全不匹配/主干被破坏：重新规划新 flow（或换一份库 flow），不要硬套 resume。

## 7. 常见坑
| 现象 | 修法 |
| --- | --- |
| 直接写了 `flow_file:"library:..."` 但没先确认是否缺卡 | 先 `library_read` 看 `missing_cards`/`diff`；缺卡走副本 |
| `from_library` 复制后把整份模板重写 | 只删/换缺卡对应的 1-2 步；保留已验证主干 |
| entry 写了卡名但模板是 `card_id` | 改 `id:<n>` 或用 `path:steps[i]` |
| flow 文件/库模板正文里写了 `resume` | 手写渠道已关闭（compile/install 拒）；库模板只存纯计划；续写用提交层 `resume:true`+`entry` |
| 把库 flow 的“完全匹配”误判为部分匹配并 `resume:true` 从第一步开始 | 完全匹配直接 ref 整份执行（`entry_at_flow_start` 会打回） |
| 副本编译通过就以为板上钉钉 | `compile` 在无快照时只是静态；提交后真实 dryrun/运行期仍可能 `step_no_legal_mapping`，用 `flow_tool dryrun` 验证 |
