# Skill authoring that moves thinking into verified flows

> **2026-12-27 快照文档 / Snapshot document.** 本文是 2026-12-27 的技能编写方法；其中 DSL 细节（`optional` 跳过、没有 `select_chain` 原语等）属于旧骨架。2027-01-01 设计已改为 3.0 文本 DSL、显式 `chain`/`chain_pass`、取消 `optional` 跳过（见 [flow-text-3.0.md](flow-text-3.0.md)）。方法本身（先测量 → 写契约 → 校验循环）仍然适用。

*Version 0.1, 2026-12-27. This is the reusable method distilled from the
private YgoPlayer coach-loop (ten workspace skills as of that
date) and from the measurements in [performance.md](performance.md). The
flow-specific prompt contract is shipped in
[../skills/ygo-flow-authoring.md](../skills/ygo-flow-authoring.md).*

A skill should not be a request to try harder. It should name a measured
bottleneck, prescribe an artifact that can be checked, and say what the agent
does when the check fails. Here the bottleneck was closed-form micro-decisions
eating the LLM budget; the artifact is a validated ygo-flow plan; the residual
question goes back to the LLM.

## 0. The evidence in one screen

- In an 85-LLM-decision sample, **95.3% of calls and 97.4% of LLM wall time**
  were spent on five prompt types that ask a closed question about the current
  offers (`select_chain`, `select_card`, `select_effect_yn`, `select_option`,
  `select_position`). Only 4 calls / 2.6% of the time were open-ended
  `select_idle` decisions.
- A flow is one JSON plan executed against the engine's offers; `auto` blocks
  answer the sub-decisions implied by the plan. If the mechanical 97% were
  covered, 85 calls / 1,841.0 s would project to 4 calls / 48.5 s (a
  projection, not a measurement).
- First before/after after adding the `select_chain` op: matched first 90
  decisions, 62 -> 45 LLM calls (-27.4%), 1,304.0 -> 557.6 s (-57.2%).
  Preliminary: one four-session wave, no finished games.
- The method below is how the skills were written; the numbers are why each
  step exists. Measure first, then write.

## 1. Measure before writing anything

Start with a per-decision audit, not with a prompt.

1. **Emit one event per decision** with the question type (`prompt`), who
   answered (`source`: `llm` / `flow` / `flow_auto` / `policy`), `elapsed_ms`,
   `usage.completion_tokens`, the chosen answer and the state (`turn`, `phase`,
   `ts`). In the reference controller these are `type: "decision"` lines in
   per-session event log (private; not included in this repository; it may
   also carry `reasoning`, up to ~20,000 chars, and `think`).
2. **Aggregate by prompt twice** - share of calls and share of wall time. A
   prompt can be 30% of calls and 5% of the time, or the reverse. Also sum
   completion tokens per prompt to find outliers.
3. **Check where the time goes**: plot `elapsed_ms` against
   `usage.completion_tokens`. About 140-160 tokens/s on this model means the
   time is generation, not network or retry. If elapsed is much larger than
   completion/rate, look for retries, timeouts and queueing.
4. **Read the reasoning traces**, not only the counters: repeated n-grams and
   flipping between the same candidates (looping), contradiction between
   premises, a missed arithmetic check, non-convergence, an abnormally long
   completion (>12k tokens suspicious, >20k read it).

*Source skill: `ygo-thinking-diagnosis` - capture `reasoning_content`;
tok/s; n-gram repeat; diagnosis lenses.*

The first audit should produce a table like the one in
[performance.md](performance.md): most time in a few mechanical prompt types,
a small open-ended residue. If that is not true, a flow DSL is not the
answer.

## 2. Split mechanical from strategic - and skill from experience

Ask the same two questions of every decision and every claim.

**Mechanical or strategic?** Can the correct answer be determined from the
current observation plus a rule, compile or arithmetic check? Then it can be a
flow step or an `auto` block. If it needs judgement about an uncertain board
or opponent, it stays with the LLM. The cut is per instance, not per prompt
name: a `select_chain` window with a pre-written line is mechanical; the same
prompt with no matching line is a real decision and falls back to the LLM.

**Skill or experience?** (from `ygo-knowledge-classification`)

1. Is the right answer uniquely fixed by card data, official rules, a compiler
   or arithmetic? -> **skill**: a hard rule or tool contract, applied after
   checking its precondition.
2. Is it "usually / prefer / better" under a condition (board, role, resource,
   opponent deck)? -> **experience**.
3. Could flipping the board flip the conclusion? -> **experience**: write the
   premise and the exception.
4. Is it a strategy ordering supported by sample evidence? -> **experience**:
   add confidence, evidence, source and status.

Experience entries use `{id, claim, kind, premise, confidence, evidence,
exceptions, rederive, source, status}`. Load them only when the current
observation/prompt matches the premise; tell the model to verify the premise
and re-derive when it does not hold. Do not turn a statistical heuristic into
a hard rule. Do not dump both kinds into the permanent prompt: in round-03
prompt tokens per call went 9,387 -> 18,487 (1.97x) after piling on seeds and
profiles.

*Source skills: `ygo-knowledge-classification`, `ygo-handtrap-play` (domain
rules checked against the card DB), `ygo-review-analysis` (question lenses are
not yet validated rules).*

## 3. Put a contract in the skill - and enforce it in code

A flow skill must contain the exact contract, not encouragement. The shipped
`skills/ygo-flow-authoring.md` is ~184 lines: the schema, every primitive and
its fields, conditions, how `auto` works, error codes with examples, the
fallbacks.

- **One JSON document** answers a whole line: `schema: "ygo-flow/1"`, `deck`,
  `id`, optional `when` / `require`, optional `auto`, and `steps`. Primitive
  steps are `summon`, `spsummon`, `activate`, `set_monster`, `set_spell`,
  `reposition`, `battle`, `attack`, `mp2`, `end_battle`, `end`, `select_card`,
  `effect_yes` / `effect_no`, `option`, `position`; `if` / `while` / `repeat`
  give control flow. Limits: depth 8, 120 primitive steps, loop bounds 20.
- **Conditions have three values** (True / False / None). Unknown fails
  closed at runtime. `when` is the start gate; `require` may be re-checked
  before every step. `optional: true` on every step you are not sure about.
- **`auto`** answers a sub-decision implied by the plan without spending a
  primitive step: `select_card` (count, names, hint_name), `select_option`
  (index), `select_effect_yn` (yes), `select_position` (position).
- **Scope matters.** In this public snapshot a flow answers `select_idle`,
  `select_battle`, `select_card`, `select_effect_yn`, `select_option` and
  `select_position`; `select_chain` is deliberately not in the DSL (see
  [dsl.md](dsl.md)). The private reference controller later made `activate`
  also match chain offers. Say which build your skill is for.
- The checker is deliberately conservative: it checks structure and resource
  arithmetic, not card text. A warning is not a proof. The engine's offer is
  the ground truth at runtime.

*Source: `skills/ygo-flow-authoring.md`, `docs/dsl.md`; lesson from
`ygo-flow-authoring`.*

## 4. Run a write -> compile -> fix loop

The agent must be able to see exactly what was wrong and fix that.

1. The controller validates a proposed flow with `flow.validate_flow`
   (schema, ids, types, limits) and `flow_check.analyze_flow` (resource and
   phase reasoning from the current observation). Only a plan that passes is
   installed.
2. Rejections carry a **1-based primitive step ordinal and a JSON path**
   (e.g. `step: 4`, `path: "steps[3]"`) and a code such as
   `monster_zone_full`, `tribute_unpayable`, `phase_prompt_mismatch` or
   `flow_after_end`. The skill says: fix the reported step, or mark it
   `optional`; do not rewrite a long plan; if not confident, submit only a
   legal `choice` this turn.
3. Allow a bounded retry with the structured errors appended (the reference
   used one retry; a write/compile tool design caps at 6 rounds / 50 s). If it
   still fails, abandon the flow and continue with a single-step LLM choice.
   Never retry forever and never install an unvalidated plan.
4. At runtime `try_execute` maps the next step to the legal offers.
   `optional` steps skip when no offer maps; a mandatory step interrupts
   (`step_no_legal_mapping`, `prompt_mismatch`, `step_precondition_false`,
   `require_changed`). The LLM is called then, with the flow context, and may
   keep, replace or abandon the plan.

**Flow is guidance, not a cage.** The round-03 regression is the cautionary
tale: after a wording change said an authored `end` would not execute,
`flow_continue` offers applied fell 43/92 -> 0/57, LLM decisions per game rose
56.0 -> 64.4 and the round went 0-28. The fix was not to delete `end` from the
DSL. It was to block only the unproductive early `end` at runtime and restore
the invitation to continue/adapt (A/B applied 0 -> 3).

Two cheap recovery patterns observed: one invalid-choice retry with the error
and current offer ids recovered 25/25 in round-03 and 11/11 in the A/B; a
rejected replan that was corrected after validation feedback counts as a
success of the loop, not a failure.

## 5. Promote to a precondition-guarded library - and keep the escape hatch

Reuse is the point: do not make the model re-derive the same line every duel.

- A library entry has `id`, `file`, `sha256`, `status: validated`, `source`,
  `priority`. Hash the document with sorted keys. In YgoPlayer it lives in
  the revision's `decks/<Deck>/flows/index.json` plus `flows/<id>.json`.
- Preconditions are conditions: `when` for entry, `require` for the few
  conditions that must hold throughout (e.g. a grave-spell count). Guard the
  critical dependency; do not require the whole board, or the line never
  matches.
- Promote only after validation and play evidence. A candidate from solitaire
  stays `candidate_unverified` until it earns promotion.
- Keep the LLM's continuation/revision path. Round-02 applied 43/92
  `flow_continue` offers; round-03's over-correction was exactly the loss of
  that path. A library is a default, not an exclusive policy.
- Track coverage without fudging: decisions by source, flow starts, completed,
  interrupted, abandoned, continuation offers/applied. Measured examples:
  round-03 75 starts (62 library + 13 deck-default), 73 completed, 0
  interrupted, 23.2% of 2,349 decisions non-LLM; round-02 25.7% non-LLM with
  126 starts / 115 completed / 23 interrupted.

*Source: `ygo-flow-authoring`; flow metrics from the private coach-loop rounds.*

## 6. Wrap the skill in a curriculum and outcome discipline

- **Solitaire before the real trial** (`ygo-solitaire-training`): make the
  target final board countable (number of effective negates + zones /
  terminal / grave resources); write the base line, then resilience variants
  for each way it can be interrupted; raise interference in steps (empty
  board -> unaffected wall -> 1 negate -> 2 -> negate+destroy -> 3). Do not
  move an expansion deck to real games before the base line is met. The
  deterministic check is arithmetic, not engine legality - know its boundary.
- **Win rate is the judge** (`ygo-baseline-coaching`): each round reports
  main and generalization W-L, cost, top-3 leaks, puzzles and flow/fallback
  metrics. A metric looking better is not success: the round-03 early-`end`
  leak was fixed while the record went 0-28. Change one thing at a time; two
  rounds without improvement means stop and write the argument. Check for
  false wins (e.g. an idle-disconnect win) before counting it.
- **Time is a resource** (`ygo-deliberation-budget`): the engine's per-turn
  time limit is cumulative; a 200 s decision can exhaust a 240 s turn. Record
  completion tokens and timeouts; `none` reasoning averaged ~49 completion
  tokens per call, `max` ~4-6k with a 24.7k outlier. Tune reasoning effort
  and timeouts together. A time-limit change is not a strategy result.
- **Review with questions** (`ygo-review-analysis`): card-deck constraint,
  wasted resources, self-block, threat response, opponent engine dependency,
  serving the win condition. A lens is not a validated rule; do not promote a
  single-game insight to a hard rule.
- **One profile per deck** (`ygo-deck-onboarding`): engine, wincon,
  dependencies, choke_points, extenders, resilience, play, disrupt, defend.
  The same schema yields how to play, how to break it, how to defend it; the
  opponent archetype uses the same shape.

## 7. A template for a skill file

```markdown
---
name: verb-object
description: what it does; when to use it
---

# Name
Version: ... | Source: ... | Validated: measured / partial / not yet

## When to use (and when not)
## Procedure (numbered; each step executable)
## Contract (schemas, fields, error codes, one complete example)
## Failure handling (rejected, uncertain, interrupted -> what next)
## Evidence (what was measured, with sample size; what is assumed)
## Anti-patterns
## Boundaries (not implemented, not covered)
```

Checklist before shipping a skill:

- [ ] The trigger tells the model when to use it - and when not to.
- [ ] The procedure names an artifact it can check (schema / compiler / test).
- [ ] Exact field names, error codes and one minimal complete example are in
      the text, not implied.
- [ ] Failure and fallback are explicit; no infinite retry; no silent accept.
- [ ] Numbers say what is measured and what is a projection or assumption.
- [ ] It is loaded on demand, not kept in the permanent prompt.
- [ ] It names its version, source and validation state.

## 8. Anti-patterns

- A prose rule where a validator could enforce the same thing.
- Fixing "all `end`" instead of "the unproductive early `end`"; removing
  the continuation invitation, not just the leak.
- Dumping every seed and profile into the system prompt (cost 1.97x).
- Calling a better internal counter a win-rate result.
- Changing build, prompt and knowledge at once; an un-attributable round.
- Promoting a one-game observation to a hard rule; turning experience into a
  skill.
- Testing only the happy path: a flow that compiles can still fail to match
  an offer; the interrupt path is part of the design.
- A library so constrained by `when`/`require` that it never fires, or with no
  precondition so it fires when the board is wrong.
- A skill with no boundary section.

## 9. The YgoPlayer skills this comes from

| skill | what it encodes | reusable lesson |
| --- | --- | --- |
| `ygo-flow-authoring` | flow library contract, over-correction lesson, write/compile design | give the exact field contract, and let compile errors drive the fix |
| `ygo-thinking-diagnosis` | reasoning capture; elapsed vs completion; n-gram loop detection | measure the bottleneck before prescribing |
| `ygo-deliberation-budget` | per-turn time limit; reasoning levels; timeout and stall settings | treat time as a budgeted resource |
| `ygo-solitaire-training` | countable target board; base line -> resilience; graded interference | curriculum before the real trial |
| `ygo-baseline-coaching` | round matrix; win rate is the judge; leak Top-3; false wins | isolate one change; outcome is the judge |
| `ygo-review-analysis` | six review lenses; observation -> validated claim | review by questions, not by rule recital |
| `ygo-knowledge-classification` | skill vs experience; premise-gated injection | do not turn statistics into hard rules |
| `ygo-deck-onboarding` | one profile schema: engine, wincon, dependencies, ... | share one representation for play/counter/defence |
| `ygo-handtrap-play` | card-rule DB, bait ordering, timing | keep domain rules concise and check them against the card DB |
| `ygo-network-reconnect` | recreate -> missing network member -> reconnect | ops skills too: symptom, cause, fix, verify |

These live in the private YgoPlayer workspace's skill tree.
The flow-authoring prompt is also shipped here as
[skills/ygo-flow-authoring.md](../skills/ygo-flow-authoring.md) and was not
translated; it is a prompt asset, not library code.

## 10. Files this guide draws on

- the private YgoPlayer workspace's skill files (ten skills, 2026-12-27);
- the private YgoPlayer coach-loop records (raw logs are not redistributed);
- [performance.md](performance.md) for the numbers and their caveats.
