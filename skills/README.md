<!-- SPDX-License-Identifier: MIT -->
# ygo-agent 技能（局内知识资产）

这里是决斗 agent 自己使用的**技能包**，不是 DSH 工作区 skill。现行语法权威是 `ygo-flow-dsl`；`ygo-flow-authoring` 保留方法论/历史并带有指向新册的指针。

- `ygo-flow-meta.md`：稳定 Meta 索引，常驻在决策系统提示末尾（所有决策调用都带，短且不随请求变化）。
- `ygo-flow-dsl/SKILL.md`：flow 3.0 文本 DSL 主册；`references/` 六册（语法、动作/连锁、控制流、resume/entry、资产复用、排错）按需由 LLM 通过 `load_skill` 请求。
- `ygo-flow-authoring.md`、`ygo-rules-reasoning.md`：方法论/历史与规则推理；完整正文只在需要写/续写 flow 的调用、或 LLM 通过 `load_skill` 主动请求时注入。
- `ygo-asset-curation/`：复盘专用资产整理方法论主册 + 四册 references（flow 整理、经验脚本整理、meta 补写、验证清单）；`scope=review`，只在复盘时按需 `load_skill`，不进对局决策提示。

`skills/manifest.json` 声明各册 id、文件与加载条件；实现细节（如何加载、何时注入）属于私有控制器的 prompt 拼装层，不在本仓库。

不要在文档里记录真实 token 或 key。
