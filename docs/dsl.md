# ygo-flow/1 — language reference

> **2026-12-27 历史文档。** 本文描述 `ygo-flow/1` JSON 骨架的字段与语义；2027-01-01 起书写层为 `ygo-flow-text/3.0` 文本 DSL（见 [flow-text-3.0.md](flow-text-3.0.md) 与 [design-20270101.md](design-20270101.md)），当前 `ygo_flow/flow.py` 已同步新版校验/执行器。**注意：本文中的 `auto.select_*`/`flow.auto` 已随 `auto {}` 于 2027-01-01 移除（`text_auto_removed`），仅作历史记录；机械默认由执行层无条件处理。** 早期 JSON 字段语义多仍适用，但新增 `place`/`chain`/`phase`/`assert` 等请以 design 与 skill 为准。

`ygo-flow/1` is a small declarative plan language made of plain JSON data.  It
cannot execute arbitrary code.  A document describes a sequence of "primitive"
duel actions, plus `if` / `while` / `repeat` control flow and a few conditions.
A controller maps the next primitive to the legal offers of the current engine
decision; a static checker can reject many impossible plans before they run.

## Document shape

```json
{
  "schema": "ygo-flow/1",
  "id": "my-mainline",
  "deck": "MyDeck",
  "description": "optional free text",
  "when": {"turn_player": "you", "phase_in": ["Main1"]},
  "require": {"you_lp_gte": 1},
  "auto": {
    "select_card": {"count": "min", "names": ["Card A", "Card B"]},
    "select_option": {"index": 0},
    "select_effect_yn": {"yes": true},
    "select_position": {"position": "face_up_attack"}
  },
  "steps": [
    {"op": "summon", "card_id": 100001, "optional": true},
    {"op": "battle", "optional": true},
    {"op": "repeat", "times": 2, "steps": [
      {"op": "attack", "card": "any", "optional": true}]},
    {"op": "end_battle", "optional": true}
  ]
}
```

- `schema` must be exactly `"ygo-flow/1"`.
- `id` must match `^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$`.
- `deck` is a non-empty string; when a session deck is supplied it must match.
- `when` is the start gate (optional). `require` is a continuing precondition
  a controller may re-check before every step (optional).
- `auto` selects automatic answers for sub-decisions that are not primitive
  steps (optional; see below).
- `steps` must contain at least one primitive step.

## Primitive operations

| op | answers prompt | offer kind | extra selector fields |
| --- | --- | --- | --- |
| `summon` | `select_idle` | `summon` | `card`, `card_id`, `name_contains`, `text_contains` |
| `spsummon` | `select_idle` | `spsummon` | same |
| `activate` | `select_idle`, `select_battle` | `activate` | above + `desc_contains` |
| `set_monster` | `select_idle` | `mset` | card selectors |
| `set_spell` | `select_idle` | `sset` | card selectors |
| `reposition` | `select_idle` | `repos` | card selectors |
| `battle` | `select_idle` | `battle` | — |
| `attack` | `select_battle` | `attack` | `prefer` = `max_atk` (default) / `min_atk` / `first`, `direct_only` |
| `mp2` | `select_battle` | `mp2` | — |
| `end_battle` | `select_battle` | `end` | — |
| `end` | `select_idle` | `end` | — |
| `select_card` | `select_card` | (uses `card` offers) | `names`, `count`, `hint_name` |
| `effect_yes` / `effect_no` | `select_effect_yn` | — | — |
| `option` | `select_option` | — | `index` (non-negative int) |
| `position` | `select_position` | — | `position` string |

Any primitive may carry `optional: true` (skip instead of interrupting when it
has no legal mapping) and a step-level `when` (if false, an optional step is
skipped; a mandatory one interrupts).  `note` is free text.

Card selectors: `card_id` (int, looked up in `cards.cdb` and the deck), `card`
(name, or `"any"`), `name_contains` (list of substrings), `text_contains`
(substring of the offer label; for `activate`).  ``card_id`` and ``card`` must
agree when both are present.  `attack` chooses the highest ATK offer by default.

## Control flow

- `{"op": "if", "when": {...}, "then": [...], "else": [...]}` — `then` is
  required, `else` is optional.
- `{"op": "while", "when": {...}, "max_iters": N, "steps": [...]}` —
  `max_iters` is required and must be 1..20.
- `{"op": "repeat", "times": N, "steps": [...]}` — `times` must be 1..20.
- The whole document is limited to depth 8 and 120 primitive steps.
  Loop bodies are counted once for the static step limit.

## Conditions

13 state conditions, evaluated with tri-state semantics (True / False / None):

| condition | value |
| --- | --- |
| `turn_player` | `"you"` or `"opponent"` |
| `phase_in` | non-empty list of phase names (`"Main1"`, `"Battle"`, ...) |
| `you_field_empty`, `opponent_field_empty` | bool |
| `chain_empty` | bool |
| `you_lp_gte`, `you_lp_lte` | int |
| `opponent_lp_gte`, `opponent_lp_lte` | int |
| `you_hand_count_gte`, `you_hand_count_lte` | int |
| `opponent_monster_count_gte`, `opponent_monster_count_lte` | int |

A missing observation field gives None.  Runtime `check_when` treats anything
other than True as not satisfied (safe side).  `flow_check` distinguishes
False from None: None produces a warning rather than an error.

## `auto` sub-decisions

Between primitive steps a duel engine may ask a sub-decision (e.g. which card to
pick after an effect).  `auto` supplies a deterministic answer without consuming
a primitive step:

- `auto.select_card` — `{count: "min" | "max" | int, names: [..], hint_name}`;
  cards are picked in the order of `names` (falling back to offer order),
  clamped to the prompt's min/max.
- `auto.select_option` — `{index: int}`.
- `auto.select_effect_yn` — `{yes: bool}`.
- `auto.select_position` — `{position: "face_up_attack" | ...}`.

Unknown/extra keys in `auto` are write-time errors.  `select_chain` has no
primitive op in this DSL (chain responses belong to the response-policy / LLM
layer); a `select_chain` prompt is not answered by `auto`.

## Write-time validation (`validate_flow`)

`ygo_flow.flow.validate_flow(doc, deck=None, card_db=None, deck_ids=None)`
raises `FlowError` (with `.errors`) on the first batch of problems:

- schema / id / deck shape and deck match; unknown ops and unknown fields;
  depth, total step and loop limits; malformed conditions and `auto`;
- with `card_db`: the id must exist in `datas`/`texts`, and a `card` name must
  match the database; with `deck_ids`: every referenced card must be in the
  current deck;
- with `card_db`: card type must fit the operation — `summon` needs a
  normal-summonable monster (no Fusion/Ritual/Synchro/Xyz/Link), `spsummon` /
  `set_monster` / `attack` need a monster, `set_spell` needs a Spell/Trap,
  `activate` needs a card with a monster/spell/trap type.

It does NOT check targets, costs, current restrictions or whether an effect can
resolve — those are runtime questions.

## Runtime interpreter

`new_state(doc)` -> state; `peek(state, obs)` resolves control nodes and returns
the next primitive (or None); `advance(state)` advances one step.

At a decision call `try_execute(state, prompt, params, offers, obs)`.  It returns:

- `{"kind": "step", "choice": [...], "step": {...}, "detail": "..."}` — the next
  primitive matched a legal offer and the state advanced;
- `{"kind": "auto", "choice": [...], "auto": ...}` — an `auto` sub-decision was
  answered (the primitive stack is not advanced);
- `{"kind": "interrupt", "reason": ..., "step": ..., "detail": ...}` — reasons:
  `step_precondition_false`, `step_no_legal_mapping`, `prompt_mismatch`,
  `too_many_optional_skips`;
- `{"kind": "done"}` — the plan is exhausted.

`execute_step(step, prompt, params, offers, obs)` and `execute_auto(...)` are
the lower-level helpers.  Optional steps with no legal mapping are skipped;
mandatory steps interrupt.  A controller may attach a new validated flow when
the LLM answers an interrupt; that controller logic is outside this package.

## Static compiler (`analyze_flow`)

`ygo_flow.flow_check.analyze_flow(doc, obs, card_db=None)` returns
`{"ok": bool, "errors": [...], "warnings": [...]}`.  Each issue has `code`,
`message`, and (for step-bound issues) `step` (1-based pre-order primitive
ordinal, counting `if` branches and loop bodies in traversal order) and `path`
(e.g. `steps[1].then[0]`).  `format_issues(issues)` renders a one-line-per-issue
string with the step number and path.

It checks what follows from the declared structure and the current observation:
zone capacity (`monster_zone_full`, `spell_zone_full`), tribute cost
(`tribute_unpayable`), phase / prompt order (`phase_prompt_mismatch`), steps
after `end` (`flow_after_end`), `require` at write time
(`require_not_satisfied`), a second normal summon (`normal_summon_right_uncertain`),
a card not in hand (`dependency_not_in_hand`), and effects it cannot model
(`effect_not_modeled`).  It also warns when conditions are unknown or unmet now.

It never executes card effects: an `activate` step is the boundary where
resource reasoning becomes an assumption.  Warnings never reject a flow; only
`errors` make `ok` false.

## Non-goals

- No engine, no card database, no card scripts and no card text are included.
- No response-policy engine (the `select_chain` pass/ask/respond layer that
  YgoPlayer uses was deliberately removed; only the tri-state condition helper
  is kept in `conditions.py`).
- No LLM prompt/controller and no snapshot dry-run (separate repositories).
