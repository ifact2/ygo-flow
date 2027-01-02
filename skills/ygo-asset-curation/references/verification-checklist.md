<!-- SPDX-License-Identifier: MIT -->
# 验证清单（分册）

读本册的时机：每次要把 flow/经验资产持久化（promote/replace/asset_actions）之前；按顺序执行并记录结果到 `why` 或报告，不要凭记忆断言“已验证”。

## 1. flow：编译与真实引擎验证
在 work 沙箱/候选上（对局中可用 flow_tool；离线脚本在宿主项目根目录运行 python）：
1. `flow_tool compile {path}`（或 CLI 等价路径）→ `ok=true`、`errors=[]`；静态检查不替代真实引擎。
2. 真实引擎 `flow_tool dryrun`/compile 自动 dryrun：`simulation.level=core`、`card_effects_verified=true`、`engine_ok=true`、`all_steps_executed=true`；无 `resolution_incomplete`/`prompt_mismatch`/`step_no_legal_mapping`/`assert_failed`。
3. 含 `spsummon` 宏：`macro_verified=true`、`macro_expansion.verified=true`、`chosen` 指向合理变体、无 `ambiguous/unresolved`；`.macro` 旁文件存在且 source sha 匹配。
4. 逐行动：每个 activate/summon/spsummon 都推进到结算完成（回 select_idle/select_battle/duel_end），或合法未知截断（pending_resolution/continuation_required=true，且无 incomplete 行动）。
5. phase/opp phase 锚：dryrun trace 的 phase_anchor 与当前 obs.phase/turn_player 一致；不命中会中断。
6. 通过标准：`compile_flow_file` 的 `ok=true` 且真实 dryrun 结果 ok；只有静态 preview（`spsummon_static_preview`/`needs_engine`/`simulation.level=static`）不能算验证通过。

## 2. flow meta 校验
- 单条/少量：新 flow 必须头注释合法；review/promote 会重跑 `flow.validate_flow_meta(..., strict=True)`。
- 批量：`python scripts/validate_asset_meta.py --state-dir <revision_dir> [--builtin ygo_flow/flows] [--require-meta]`，看 `ASSET_META_OK`；`--require-meta` 只对“所有 active flow 都应有 meta”的轮次用（历史 untagged 先补或接受 soft）。
- 补存量：`python scripts/backfill_flow_metadata.py --state-dir <revision_dir> --report`（只读 → `--write` → 再 `--check`）；不覆盖已有 meta、不写 deprecated。
- 宏/卡名相关：确定 `@cards` 的卡号/卡名在 cards.cdb 精确可解析；卡名歧义要改卡号。

## 3. 策略脚本：加载 + 行为 + 输出
1. 加载：META 齐全、id=文件名、axis=目录、prompts/when 类型合法；`evaluate(ctx)` 可导入、返回结构（matched_pattern/suggested_choice/confidence）合法；不适用返回 no-match。
2. AST 沙箱/导入：只允许白名单导入；共享库用 `from _shared import ...`；deferred 脚本不要求 evaluate，但需 reason/destination/handling。
3. 行为：对适用/边界/不适用三类场况各跑一次，`suggested_choice` 的 offer 确实存在于当前 offers；不绕过 `宿主策略层.validate_choice`；不得返回非法 choice。
4. 输出字段：review 的 `experience_candidates` 只用允许字段（id/axis/kind/claim/prompt/when/action/why_new；可选 role/cards/auto宿主策略层/base_confidence），不手填统计/confidence/status。
5. 测试：在集成宿主自己的测试套件里跑策略脚本与 review 生成用例；公开仓库包含的是 DSL/编译器/库门面的合成 fixture 测试。改宿主 loader/输出契约时跑宿主全量 discover。

## 4. 资产动作自检
- 新 flow id 不在库 → `promote_from_work`；已在库 → `replace`（同 id）。文本 flow id=文件名；work 文件必须 `.flow`。
- 新 promote/replace 必须有合法 `@intent/@cards/@kind/@requires`；goal FAIL 的 practice case 默认不 promote（要 `goal_override` + `@requires` 写约束）。
- 重复/被证伪资产用 `asset_actions.deprecate`（reason 1..300，replaced_by 只能是 active 同类 id）；不删除文件、不手填统计。
- `why` 说明重复/证伪/合并对象；不要只写“测试通过”。

## 5. 测试与环境命令（仓库内已验证入口）
- 全量离线回归：在宿主项目根目录运行 `python -m unittest discover -s tests`（耗时随宿主而定；无 LLM/网络）。
- flow 技能样例：`python scripts/validate_examples.py`（仓库根）。
- 资产/复盘相关：`tests/test_asset_lifecycle_20270101.py`、`test_asset_filter_injection_20270101.py`、`test_flow_meta_review_20270101.py`、`test_asset_migration_20270101.py`、`test_p6_review_prompt_20270101.py`。
- 本 skill 自身：`python D:\Projects\shared-skills\skill-creator\scripts\validate_skill.py skills/ygo-asset-curation`（校验 frontmatter/围栏/引用文件）。
- 不发起真实 LLM/实机对局来“验证资产”；用离线单测与本地引擎 dryrun（上述命令）。

## 6. 通过标准（全部满足才持久化）
- flow：compile ok + 真实 dryrun ok（core、无错误/无未结算）+ 宏 verified（如有）+ meta 合法。
- 经验：加载/行为/字段校验通过 + 相关离线测试通过（或明确标 deferred 并给原因）。
- 动作：id/action/字段白名单与当前库一致；重复资产已合并/废弃；why 与 reason 写清证据。