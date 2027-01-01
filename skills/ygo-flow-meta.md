<!-- SPDX-License-Identifier: MIT -->
〔技能索引 · 渐进披露 L1〕以下只是索引（技能清单 / 一句话用途 / 何时加载）；完整正文不在稳定前缀里，需要时加载。

- 按需加载：在回答 JSON 里给 "load_skill": "<技能 id>"，控制器会在下一次决策调用注入该技能正文（不改变稳定 system 前缀）。
- 自动注入：出现【流程计划中断】或【流程续写机会】时，带 load_when=flow_authoring 的技能正文会随本轮 user message 注入。
- 局中实时写 flow：收到上面两种提示时，允许且应当在同一个 JSON 里给 choice 并附完整 "flow": {…完整 ygo-flow/1 文档…}，可附 "expectation": "一句话预期"（只用于日志/评估，不强制执行）。flow 写时校验失败会带校验错误有限次重试；仍失败则放弃该 flow、回退普通单步 LLM/WindBot 决策，不会死循环。
- 普通单步决策只带本索引（不含正文）；没有这两个提示时只给 choice 即可（也可先 load_skill 请求正文学习，但正式写 flow 请在下一个【流程计划中断】/【流程续写机会】触发点给出）。
- 何时应加载哪个技能：见下面每行（load_when 事件 / 关键词）。

可用技能（由 app/skills/manifest.json 注册表生成）：

