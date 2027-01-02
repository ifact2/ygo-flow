<!-- SPDX-License-Identifier: MIT -->
# ygo-hal/1 - backend adapter contract (v1, finalized)

> **Status**: finalized contract specification, v1 (2027-01-02). This document is the public, self-contained normative text of the HAL contract. It is backend-agnostic and transport-agnostic: any party can implement a backend adapter against it. The same repository ships a reference normalization *skeleton* (`ygo_flow/hal/`, standalone, **not wired into the compiler or runtime**) and a synthetic-only golden suite with offline tests.

> **Normative words**: MUST / MUST NOT / SHOULD are used in their usual RFC 2119 sense.

## 1. Purpose and scope

`ygo-flow/1` (the canonical flow IR) is a declarative, engine-independent plan: ops, conditions, control flow, phase anchors, assertions. A thin **HAL (backend adapter contract)** formalizes what used to be implicit in every adapter: how offers are structured, how an author-facing effect ordinal reaches an engine effect id, how engine state is handed around, what a backend can do, how parity is proven, how adapters are called, and how engine prompts normalize onto canonical decision points.

This specification covers seven elements:

| # | Element | Schema(s) | Section |
| --- | --- | --- | --- |
| 1 | Structured offers | `ygo-hal-offer/1` | §3 |
| 2 | Per-backend effect-identifier dialects | `ygo-card-effect-numbers/2` | §4 |
| 3 | Opaque state handles + snapshot modes | `ygo-hal-state/1` | §5 |
| 4 | Capability descriptor + conformance | `ygo-hal-capabilities/1` | §6 |
| 5 | Golden conformance suites | `ygo-hal-golden/1` | §7 |
| 6 | Transport-agnostic adapter interface | - | §8 |
| 7 | Prompt normalization layer | `ygo-hal-prompt/1` | §9 |

### 1.1 Frozen v1 decisions

These decisions are settled for v1 and are normative for the whole document:

- **Structured offers are flat and additive**: top-level `name` / `card_id` / `effect{}` / `zone` / `sequence` / `controller` / `position` next to the legacy `card` object; the pre-existing offer fields keep their old meaning. During the dual-publish period the legacy envelope is byte-for-byte unchanged. (§3)
- **Names follow the capability survey**: snapshot modes are `live_heap` / `clone` / `replay_seed` / `none`; conformance levels are `C0` / `C1` / `C2`. (§5, §6)
- **Golden suites are synthetic-only in public first**; real-card cases are bring-your-own-data (BYO) and clearly marked. Tier A is mandatory only for lineage backends at C2; C0 only needs Tier B (synthetic). (§7)
- **Effect dialect ids are allocated by the contract maintainers**: `<engine-family>-<lineage>`; v1 allocates `ocgcore-fluoro` (reference), `ocgcore-ignis` (reserved), `rust-port` (reserved). A backend MUST NOT self-declare a dialect id. (§4)
- **Canonical prompt names are frozen**: the 21 existing names listed in §9.1 are not renamed in v1. (§9)
- **The `/2` envelope is additive and dual-accepted**; `/1` stays accepted for the whole 1.x line. (§10)
- **`select_sum` remains an independent canonical prompt**; it is never folded into `select_card`. (§9)
- **v1 requires only the `batch-dryrun` profile**; the `interactive` profile is reserved for a later version with a live consumer. (§8)

### 1.2 Non-goals for v1

- No new bytecode IL and no new plan representation: canonical `ygo-flow/1` is unchanged.
- No engine implementation, no card database, no Lua scripts, no card text and no generated card contracts in this repository (all BYO / upstream-licensed data).
- No runtime wiring of the reference skeleton in this batch: nothing in `ygo_flow` imports `ygo_flow.hal`.

## 2. Layers, versions and invariants

| Layer | Content | Ownership |
| --- | --- | --- |
| L1 front-end | flow-text -> canonical compile/validate/execution mapping, effect resolution from card contracts, orchestration | this repository |
| HAL contract | this document, versioned envelopes/schemas, reference normalization skeleton, golden runner | this repository (MIT) |
| L2 backend adapter | engine binding, message decoding, prompt normalization, structured offers, choice encoding, state handle codec | per backend; license self-chosen |
| L3 host | session/strategy/policy/prompt authoring/training/review, HTTP arm's-length consumption of a backend | integrating host |

### 2.1 Schema family

| Identifier | Meaning |
| --- | --- |
| `ygo-hal/1` | contract family version (this document) |
| `ygo-hal-offer/1` | structured offer object |
| `ygo-hal-prompt/1` | normalized canonical prompt view |
| `ygo-hal-capabilities/1` | backend capability descriptor |
| `ygo-hal-state/1` | opaque state handle |
| `ygo-hal-golden/1` | golden suite manifest |
| `ygo-card-effect-numbers/2` | per-dialect effect-ordinal mapping (additive over `/1`) |

Contract-family version, envelope version (`/1`, `/2`), message-set version and canonical flow schema version evolve independently. A HAL/1 contract covers multiple envelope versions.

### 2.2 Invariants

- **I1 - canonical/sha immutability**: a canonical `ygo-flow/1` document and its sha256 MUST never carry transport decoration. Decoration only changes a transport copy (for example `effect_engine_id` / `effect_trigger` / `effect_engine_ids` / `effect_dialect`).
- **I2 - fail closed**: missing contracts, conflicting or unmapped ordinals, unknown prompts, missing or mismatched pins, and missing structured fields MUST produce a structured error (or `unsupported_prompt`) - never a guess, never offer order, never a label parse.
- **I3 - the engine is the feasibility authority**; front-end errors carry 1-based source line information and adapters preserve error codes and paths while propagating them.
- **I4 - degradation never pretends to be core**: `simulation.level` is honest (`core` / `degraded` / `static`); a state handle that lacks pins is rejected, or explicitly marked unverified, and never counts as verified evidence.
- **I5 - transport does not change semantics**: the same golden case produces the same normalized result on HTTP, JSON-lines, FFI or any other binding.
- **I6 - dual publishing does not break `/1`**: the legacy response is byte-for-byte unchanged (pinned by Tier A); `/2` is purely additive.
- **I7 - labels are display-only**: a contract consumer MUST NOT parse `label` to obtain matchable semantics.
- **I8 - adapters do not answer canonical decision points on their own**, except for structurally determined `forced_unique` settlement (a unique option, or a yes/no prompt with no `no` offer) whose basis is the structured offers.
- **I9 - data is BYO**: card databases, scripts, card text and generated contracts are not bundled with this repository.

## 3. Structured offers (`ygo-hal-offer/1`)

**Principle: every matchable semantic lives in structured fields; `label` is pure display and is never parsed.**

```json
{
  "schema": "ygo-hal-offer/1",
  "id": "chain:0",
  "kind": "chain",
  "card_id": 10000001,
  "name": "Example Card A",
  "effect": {
    "engine_id": 160000002,
    "dialect": "ocgcore-fluoro",
    "ordinal": 2,
    "forced": true,
    "text": "display-only effect text segment (optional)"
  },
  "zone": "monster",
  "sequence": 0,
  "controller": "you",
  "position": "face_up_attack",
  "card": {"known": true, "id": 10000001, "name": "Example Card A", "seq": 0,
           "controller": "you", "position": "", "location": 4,
           "types": ["monster"], "atk": 2500, "def": 2000, "level": 8},
  "label": "chain 1: Example Card A [atk 2500, def 2000, seq 0] desc=160000002 [forced] effect text approx: ...",
  "desc": 160000002
}
```

### 3.1 Field rules

| Field | Rule |
| --- | --- |
| `schema` | MUST be `ygo-hal-offer/1`. |
| `id` | Opaque string, backend-defined, stable within one prompt. The front-end only echoes it back (`choice = [id, ...]`) and MUST NOT parse its internal structure. A backend may encode its response index inside it. |
| `kind` | One of the frozen canonical kinds: `summon` `spsummon` `repos` `mset` `sset` `activate` `attack` `battle` `mp2` `end` `card` `chain` `yes` `no` `option` `position` `place` `unselect` `finish` `cancel` `number` `attribute` `race`. New kinds require a contract version bump. |
| `card_id` | Passcode (integer) or `null` for a hidden/unknown card. |
| `name` | Canonical card name from the card database. Unknown card: `card_id = null`, `name = "unknown"`. **`name` is the matching authority**; it is never extracted from `label`. |
| `effect` | Required for effect-bearing offers (`chain`, `activate`, effect yes/no params): `engine_id` = backend-native effect identifier (for the ocgcore/fluoro lineage an integer description number; for other backends an opaque string), `dialect` = allocated dialect id (§4), `ordinal` = optional 1-based card-text effect number, `forced` = boolean (MUST be present on `chain` offers), `text` = optional display-only effect text segment that MUST NOT be used for matching. |
| `zone` | Canonical zone name: `deck` `hand` `monster` `spell` `grave` `banished` `extra` `field` `field_zone` `pendulum`. Backend location bit values stay in `card.location` as dialect data. |
| `sequence` | Integer slot index inside the zone. |
| `controller` | `you` or `opponent`. |
| `position` | Canonical position name: `face_up_attack` `face_down_attack` `face_up_defense` `face_down_defense`. Absent when not meaningful. |
| `card` | The legacy card object is kept unchanged for compatibility; its `name` / `id` MUST agree with the top-level fields when both are present. |
| `label` | Display only (`/1` compatibility). A consumer that parses it is in violation of this contract; migration is covered by §3.3. |
| `desc` | `/1` compatibility alias of `effect.engine_id`; present when `engine_id` is an integer. |
| `direct_attack` | On `attack` offers only: boolean marker replacing any `direct` wording in a label. Defaults to `false` when the adapter does not supply it. |

### 3.2 Parameters and mask normalization

- Each canonical prompt's `params` field set is frozen as the existing field-level contract (`min`, `max`, `cancelable`, `finishable`, `selected`, `any_forced`, `count`, `option_ids`, `numbers`, `available`, `desc`, `card`, ...). Adapters pass them through unchanged.
- **Bit-mask parameters MUST also carry a structured value list.** For `announce_attrib` the normalized view adds `attributes` (reference bit names: `earth`, `water`, `fire`, `wind`, `light`, `dark`, `divine` for bits 0..6) next to `available`. For `announce_race` it adds `races` next to `available` (bits not covered by a dialect name table are reported as bit indices). Consumers MUST NOT decode masks themselves.
- Missing structured fields stay absent rather than being guessed. The reference normalizer fails closed when a chain offer has no structured `effect.forced` flag or no `effect.engine_id`.

### 3.3 Consumer migration (structured replacement for label parsing)

| Legacy behavior | Structured replacement |
| --- | --- |
| parse the chain label for the card name | `offer.name` (fallback `offer.card.name`) |
| parse `atk N` from the label | `offer.card.atk` (0 when unknown) |
| `desc_contains` substring over the label | match `str(effect.engine_id)` or `effect.text` (explicit match surface; a `desc=<n>` prefix is no longer implicit) |
| `direct_only` / a direct-attack label marker | `offer.direct_attack is True` |
| effect ordinal matching by label text | `offer.effect.engine_id == decorated effect id` (§4.4) |
| name matching with a legacy label fallback | `offer.name` only; unknown stays `"unknown"` |

The reference skeleton exposes these accessors (`offer_name`, `offer_atk`, `desc_contains_matches`, `direct_only_matches`, ...). During a migration window an existing implementation may keep its legacy label path; that path is grandfathered, not permanently legal.

## 4. Effect-identifier dialects (`ygo-card-effect-numbers/2`)

Layering: an author writes `effect=N` where N is the 1-based card-text effect ordinal (the printed numbering). The engine-facing effect identifier is **per-backend dialect data**: for the ocgcore/fluoro lineage it is a description number (`card_id * 16 + offset` at the reference implementation); other engines use their own identifier scheme (for example compiled function ids).

### 4.1 Dialect registry (maintainer-allocated)

- `dialect-id = <engine-family>-<lineage>`.
- Dialect ids are **allocated by the contract maintainers** of this repository; a backend MUST NOT self-declare an id. Requests for a new id are made by updating this registry and the mapping data.
- v1 allocations: `ocgcore-fluoro` (reference data, shipped with the lineage adapter), `ocgcore-ignis` (reserved; no data in this repository), `rust-port` (reserved; no data in this repository).
- The reference skeleton validates the id against the registry and returns `effect_dialect_unknown` for anything else.

### 4.2 Card contract extension (additive over `/1`)

The existing block `ygo-card-effect-numbers/1` has `numbers{"<N>": {desc, desc_offset, desc_expr, mode, forced, lua_effect, ...}}`, `conflicts[]`, `unmapped[]` for a single dialect. `/2` adds a per-dialect map:

```json
{
  "schema": "ygo-card-effect-numbers/2",
  "default_dialect": "ocgcore-fluoro",
  "dialects": {
    "ocgcore-fluoro": {"source": "set_description_offset",
      "numbers": {"2": {"engine_id": 160000002, "mode": "trigger_optional",
                    "forced": false, "lua_effect": "e2", "desc_offset": 2}}},
    "ocgcore-ignis": {"source": "ignis_effect_table",
      "numbers": {"2": {"engine_id": "ignis-evt-42", "mode": "trigger_optional"}}},
    "rust-port": {"source": "compiled_fn",
      "numbers": {"2": {"engine_id": "fn_effect_2", "mode": "activation"}}}
  },
  "numbers": {"2": {"desc": 160000002, "mode": "trigger_optional"}},
  "conflicts": [],
  "unmapped": []
}
```

- `numbers` at the top level is the `/1` compatibility alias for `default_dialect`.
- Each dialect entry uses `engine_id` (integer or opaque string); a legacy `desc` key is accepted as a fallback inside a dialect entry. A `/1` block is treated as the single dialect `ocgcore-fluoro`.
- `conflicts[]` / `unmapped[]` may be global or per dialect block; both are honoured.
- Data is BYO: the public repository ships an extractor and a read-only loader, never generated contract data.

### 4.3 Resolver contract

`resolve_effect(effect_numbers, ordinal, dialect) -> {ok, engine_id, mode, trigger, forced, lua_effect, number, all_numbers, all_engine_ids, reason, message}`

- Input: an `effect_numbers` block or a full card-contract object; `ordinal` is the 1-based card-text number; `dialect` is an allocated dialect id.
- Success: `ok=true`, `engine_id`, `mode`, `trigger` (`true` for `trigger_optional` / `trigger_forced`), `forced` (boolean or null), `lua_effect`, all mapped ordinals (`all_numbers`) and all engine ids of that dialect (`all_engine_ids`).
- Failure reasons (stable codes): `effect_dialect_unknown`, `effect_dialect_missing`, `effect_number_contract_missing`, `effect_number_contract_stale`, `effect_selector_invalid`, `effect_number_conflict`, `effect_number_missing`, `effect_desc_unresolved`.
- **Fail closed**: a `/2` contract with no data for the requested dialect returns `effect_dialect_missing`; it MUST NOT fall back to the default dialect. Conflicts and unmapped ordinals are errors; offer order is never guessed.
- An explicit editor `desc_contains="<number>"` / `index=N` remains an expert engine selector bound to a dialect; it is not portable across dialects. `effect=N` is the portable main path.

### 4.4 Transport decoration

Decoration only modifies a transport copy of the canonical flow (I1). For a `chain` step with an ordinal selector the adapter receives:

- `effect_engine_id` (the resolved `engine_id`) and `effect_dialect`;
- `effect_trigger` (boolean) and `effect_engine_ids` (all engine ids, legacy name: `effect_descs`);
- compatibility aliases `effect_desc` / `effect_descs` only when the ids are integers;
- or `effect_unresolved=<reason>` on failure, which MUST stay unmatchable in the backend (no first-offer fallback).

The backend matches a chain offer when `offer.effect.engine_id` equals the decorated id; effect yes/no windows compare `params.desc` against `effect_engine_id` / `effect_engine_ids` / trigger, as in the field-level dry-run contract.

## 5. Opaque state handles (`ygo-hal-state/1`) and snapshot modes

The front-end treats backend state as an opaque handle. It never parses the payload.

```json
{
  "schema": "ygo-hal-state/1",
  "backend_id": "ocgcore-l2",
  "snapshot_mode": "live_heap",
  "payload_b64": "<opaque bytes; for live_heap the same encoding as the legacy snapshot>",
  "pending_b64": "<pending prompt bytes; REQUIRED for live_heap>",
  "context": {"view_player": 0, "phase": "Main1", "turn_player": 0, "turn": 3},
  "pins": {
    "engine_build": "<engine build / commit id>",
    "snapshot_format": 1,
    "message_set": "ocgcore-fluoro@reference",
    "scripts": "<script-set version / hash>",
    "cdb": "<card-database version / hash>"
  },
  "sha256": "<hex digest of the payload bytes>",
  "bytes": 3,
  "taken_at": "2027-01-02T00:00:00Z"
}
```

### 5.1 Snapshot modes

| Mode | Recovery mechanism | Cost / fidelity | Required pins | Pending-snapshot semantics |
| --- | --- | --- | --- | --- |
| `live_heap` | whole engine-memory image restore | O(memory size); byte-exact for the same build | `engine_build`, `snapshot_format` (= 1), `message_set`; `scripts` / `cdb` strongly recommended | complete; `pending_b64` MUST be present |
| `clone` | native cheap clone (for example copy-on-write), serializable across processes when a cross-process handle is used | O(1) .. O(changes); same build | `engine_build`, `message_set`; `scripts` / `cdb` recommended | complete when a serializable clone is supported |
| `replay_seed` | deterministic replay of seed + initial decks + answer log | O(log length); fidelity bounded by script versions | `message_set`, `scripts`, `cdb`, `seed` | reduced: mid-duel restore means replay; optimistic injections must be re-evaluated after replay |
| `none` | no mid-duel restore; only a fresh start from a seed | - | - | not supported: compile degrades to `static`; there is no restorable handle |

### 5.2 Rules

- **Negotiation**: a backend declares the modes it supports; the host requests modes. If the intersection is empty, the host gets an explicit degradation (`simulation.level = degraded` when the backend has some other usable mode, otherwise `static`). A missing mode is never reported as `core`.
- **Pins are checked fail-closed**: a handle missing a required pin or carrying a mismatched pin is rejected (`state_pin_missing`, `state_pin_mismatch`). For `replay_seed`, a caller may explicitly allow an unverified restore; it then reports `verified=false` (with a `state_pin_unverified` warning) and MUST NOT treat it as verified evidence.
- **Context lives in the handle**: the handle MUST expose the canonical `context` fields `view_player`, `phase`, `turn_player`, `turn`; room-level turn/phase information is not part of a `live_heap` memory image.
- **Pending is separate**: for `live_heap` the pending prompt is not inside the memory image and MUST be carried in `pending_b64`; it is a player-view sanitized payload.
- **Integrity**: `sha256` and `bytes` cover the payload; a mismatch is `state_sha_mismatch`.
- **Legacy mapping**: the legacy fields `snapshot_b64` + `pending_message_b64` + `duel_context` are exactly a `live_heap` handle (`payload_b64`, `pending_b64`, `context`). This is how the `/2` envelope stays additive.
- **Same build**: the engine build on both sides of a `live_heap` / `clone` flow MUST be identical; this is expressed as the `engine_build` pin and checked in both directions.
- **`none` has no handle**: constructing or verifying a handle with `snapshot_mode: none` fails with `state_mode_none_unsupported`.

## 6. Capabilities (`ygo-hal-capabilities/1`) and conformance

```json
{
  "schema": "ygo-hal-capabilities/1",
  "backend_id": "ocgcore-l2",
  "backend_version": "0.1.0",
  "hal_versions": ["ygo-hal/1"],
  "profiles": ["batch-dryrun"],
  "message_set": {"family": "ocgcore-fluoro", "version": "reference"},
  "prompts": ["select_idle", "select_chain", "select_card"],
  "ops": ["summon", "activate", "chain", "select_card", "effect_yes", "end"],
  "snapshot_modes": ["live_heap"],
  "effect_dialects": ["ocgcore-fluoro"],
  "features": {"chain_owners": true, "forced_chain": true, "optimistic_unknown": true,
               "assert": true, "phase_anchor": true, "expanded_prompts": true},
  "limits": {"max_decisions": 200, "max_step_executions": 4000, "max_processes": 200,
             "snapshot_bytes_max": 67108864, "request_timeout_s": 5},
  "unsupported_prompt_policy": "interrupt"
}
```

### 6.1 Descriptor rules

- `prompts` is a non-empty subset of the 21 frozen canonical prompts (§9.1); `ops` is a non-empty subset of the canonical op vocabulary (`summon` `spsummon` `activate` `chain` `chain_pass` `select_card` `effect_yes` `effect_no` `option` `position` `place` `attack` `battle` `mp2` `end_battle` `end` `set_monster` `set_spell` `reposition` `announce` `assert` `phase` `scope` `opponent`).
- `snapshot_modes` is a non-empty subset of `live_heap` / `clone` / `replay_seed` / `none`.
- `effect_dialects` is a non-empty list of maintainer-allocated dialect ids (§4.1).
- `profiles` is a non-empty subset of `batch-dryrun` / `interactive`.
- `message_set.family` + `version` identify the prompt face; they MUST also appear in state-handle pins.
- `features` is an object of booleans; `limits` an object of non-negative integers; both are open-ended.
- `unsupported_prompt_policy` has exactly one legal v1 value: `interrupt`.
- **Handshake**: one standard entry per transport (`GET /capabilities` over HTTP; a `hello` / `isready` exchange over JSON-lines; `capabilities()` over FFI; a read-only tool over MCP). Hosts cache by backend build; any capability change is a new `backend_version`.
- **Host consumption**: negotiate the HAL version, pre-check required prompts/features at compile time (a missing one is a line-numbered error/warning before the engine runs), pick the effect dialect, intersect the snapshot modes.
- **`unsupported_prompt`**: when the backend meets a prompt it does not model it MUST emit a structured interrupt `{code: "unsupported_prompt", prompt, message}` - never silently skip or answer for the host. The host maps this to its simulation level (`core` / `degraded` / `static`) and to its existing interrupt/replan path. The policy value is frozen to `interrupt` in v1.
- **Limits are safety caps**: host orchestration budgets and backend limits both apply, whichever is smaller.

### 6.2 Conformance levels

| Level | Requirements | Use |
| --- | --- | --- |
| **C0** (minimal) | valid capabilities; `batch-dryrun`; structured offers; at least one effect dialect; at least one snapshot mode; `unsupported_prompt` interrupt; **Tier B synthetic golden cases pass** | consumable by L1 compile/dry-run orchestration |
| **C1** | C0 + `interactive` profile + more than one usable snapshot mode | live duel / environment integration |
| **C2** | C1 + Tier A pass (**lineage backends only**) + BYO real-card golden + explicit complete `known_failures` list | fidelity proof and differential research |

- **Tier A is mandatory only for lineage (ocgcore-family) backends at C2**; C0 requires only Tier B. A non-lineage backend is never required to provide Tier A.
- **v1 targets C0**: because `interactive` is reserved, C1/C2 are forward-compatible levels defined now and achievable later.
- The reference skeleton implements a deterministic `assess_conformance(capabilities, report)` on the evidence shape (`tier_b_synthetic`, `tier_a_lineage`, `byo_real_card_golden`, `known_failures`).

## 7. Golden conformance suites (`ygo-hal-golden/1`)

Two tiers:

- **Tier A - engine byte level (lineage backends)**: identical seed, decks and answer script produce byte-identical raw message and query streams. This is the fidelity proof for a backend against its own lineage. It does not apply to non-ocgcore backends.
- **Tier B - HAL contract level (cross backend)**: identical canonical flow, normalized position and answer script produce the same structured verdict (`ok`), error codes, resolution, per-decision structured offers and choices. A documented prompt-sequence divergence (for example one canonical `select_sum` backed by N engine prompts) MUST be normalized to the same canonical decision point before comparing. The comparison is semantic equivalence of decisions, not byte equality of engine messages.

```json
{
  "schema": "ygo-hal-golden/1",
  "suite_id": "ygo-hal-synthetic-reference",
  "version": 1,
  "cases": [
    {
      "id": "syn-b-001", "tier": "B", "provenance": "synthetic",
      "scenario": {"seed": 101, "decks": ["SyntheticDeckA", "SyntheticDeckB"]},
      "state": {"snapshot_mode": "clone", "pins": {"engine_build": "synthetic-build-1"}},
      "flow": {"schema": "ygo-flow/1", "id": "syn-flow-1", "deck": "SyntheticDeckA", "steps": []},
      "answer_script": ["chain:0"],
      "expect": {"verdict": "ok", "errors": [],
                 "decisions": [{"prompt": "select_chain",
                               "offers": [{"id": "chain:0", "kind": "chain",
                                           "card_id": 10000001, "name": "Example Card A"}],
                               "choice": ["chain:0"]}]},
      "tags": ["synthetic", "tier-b"]
    }
  ]
}
```

### 7.1 Case fields

- `id`, `tier` (`A` / `B`), `provenance` (`synthetic` default, or `byo`).
- `scenario`: seed, decks, flags; `state`: a state handle recipe or a handle; `flow`: canonical `ygo-flow/1` (Tier B); `answer_script`: deterministic answers (greedy/scripted).
- `expect`: Tier A: `verdict`, `raw_messages_hex[]`, `queries_hex[]`; Tier B: `verdict`, `errors[]`, `resolution`, `decisions[]` (each: `prompt`, optional `params`, `offers[]`, `choice[]`). Expected values are compared as a subset (extra keys in actual objects are allowed; list lengths must match).
- `known_failure`: optional `{reason, effect, tracked}` for a documented engine difference. Known failures are reported with status `known_failure` and do not fail the suite; if a known failure unexpectedly matches, it is flagged `unexpected_pass`. They are never silently ignored.

### 7.2 Fixture policy

- **Public suites are synthetic-only first** (invented cards/ids/bytes/builds). Real-card cases are BYO: the user supplies a card database and scripts, and the case is marked `provenance: "byo"`.
- Private instance cases (real snapshots, hidden-information seats) are not part of public suites.
- The reference runner is offline and engine-free: `run_case(case)` is provided by the backend under test, which returns raw byte streams (Tier A) or already-normalized decisions (Tier B). A suite result has `ok` (= no failed non-xfail cases), `passed`, `failed`, `known_failure`, `unexpected_pass`.
- `golden_report(suite, summary)` produces the conformance evidence buckets: `tier_b_synthetic`, `tier_a_lineage`, `byo_real_card_golden`, `known_failures`.

## 8. Transport-agnostic adapter interface

All transports lower onto the same canonical operations. The canonical operation set:

- **Profile `batch-dryrun` (required in v1)**: `capabilities() -> descriptor`; `dryrun(state_handle, flow, context, options) -> result`. One request performs restore -> step-by-step execution -> verdict, which matches compile/probe/default-candidate orchestration (one snapshot, many requests). This is the abstraction of the existing dry-run HTTP endpoint.
- **Profile `interactive` (reserved; not part of v1)**: `open(scenario) | restore(handle) -> session`; `pending() -> PromptView`; `respond(choice_ids) -> events`; `observe() -> canonical obs`; `snapshot() -> state_handle`; `close()`. It is defined here so that a live backend can adopt it later; v1 conformance (C0) does not require it and this repository ships no interactive implementation.

| Transport | Binding | Notes |
| --- | --- | --- |
| HTTP JSON | `POST /dryrun`, `GET /capabilities`, token header | current reference transport |
| child-process JSON-lines | one JSON request/response per line on stdin/stdout, `hello` handshake | language-agnostic sidecar |
| FFI (in-process) | the same schemas as function calls (ctypes / pybind11 / napi) | lowest latency |
| MCP | read/operate tools mapped onto canonical operations | reserved binding; no tools are standardized by this repository |

**Responsibility split**: the backend adapter owns the engine binding, message decoding, prompt normalization (§9), structured offers (§3), choice encoding and state-handle codec (§5). The front-end owns canonical plan semantics, effect resolution from contract data (§4), and orchestration. The host owns sessions, strategy, prompt authoring and review. **Transport MUST NOT change semantics**: the same golden case produces the same normalized result on any transport.

## 9. Prompt normalization layer

### 9.1 Frozen canonical prompt vocabulary (21 names)

| Canonical prompt | Meaning (engine-independent) |
| --- | --- |
| `select_idle` | main-phase action choice (summon/spsummon/repos/mset/sset/activate/battle/end) |
| `select_battle` | battle-phase action choice (activate/attack/mp2/end) |
| `select_card` | choose card(s) from candidates (`min` / `max` / `cancelable`) |
| `select_chain` | chain window: activate a chain offer or pass (`any_forced`; chain offers carry `effect{}`) |
| `select_effect_yn` | optional effect activation yes/no (`desc`, `card`) |
| `select_option` | choose one option from `option_ids` |
| `select_position` | choose a position for a card |
| `select_place` | choose placement slot(s) (`count` / `player` / `flag`) |
| `select_disfield` | legacy place-selection surface; **wire alias of `select_place`** (same decision) |
| `select_sum` | choose cards subject to a sum constraint; an **independent** decision, never folded into `select_card` |
| `select_tribute` | choose tribute card(s) (`min` / `max` / `cancelable`) |
| `select_unselect_card` | toggle selections with finish/cancel (`min` / `max` / `finishable` / `cancelable` / `selected`) |
| `select_counter` | choose counters to place or remove |
| `announce_card` | declare a card |
| `announce_number` | declare a number from `numbers` (`count`) |
| `announce_attrib` | declare attribute(s); `available` mask + `attributes` list |
| `announce_race` | declare race(s); `available` mask + `races` list |
| `announce_level` | declare a level |
| `sort_card` | order card(s) |
| `select_yesno` | yes/no confirmation (`desc`; offers `yes` / `no`) |
| `rock_paper_scissors` | first-turn decision |

- These 21 names are **frozen for v1**. `select_disfield` is the same decision as `select_place`: a normalizer maps it onto `select_place`; it stays in the vocabulary only so wire data that still uses it remains valid.
- **`select_sum` is independent** (sum-constraint decisions are semantically distinct) and is not merged into `select_card` with extra params.

### 9.2 Normalized prompt view (`ygo-hal-prompt/1`)

```json
{
  "schema": "ygo-hal-prompt/1",
  "ok": true,
  "prompt": "select_chain",
  "params": {"any_forced": true},
  "offers": [{"schema": "ygo-hal-offer/1", "id": "chain:0", "kind": "chain",
              "card_id": 10000001, "name": "Example Card A",
              "effect": {"engine_id": 160000002, "dialect": "ocgcore-fluoro",
                         "ordinal": 2, "forced": true}}],
  "source_messages": ["<engine message name>"],
  "message_set": {"family": "ocgcore-fluoro", "version": "reference"}
}
```

A view that cannot be produced is a structured error record: `{schema: ygo-hal-prompt/1, ok: false, code, prompt, message, source_messages, message_set}` with `code` = `unsupported_prompt` (unmapped message, or a sequence that is not semantically equivalent) or `prompt_sequence_incomplete` (a started sequence ended without completing a canonical decision). An unmapped message is named `unknown:<engine message name>`.

### 9.3 Per-backend dialect table (data, versioned, public format)

A dialect table maps: `engine_message -> canonical prompt`, the params mapping, the offer mapping and a sequence state machine. It is keyed by `message_set.family` + `version`; when the message set evolves the table gets a new version and capabilities are updated.

- The **reference table** for `ocgcore-fluoro` maps its 21 engine message names onto 20 canonical decisions (place selection has two message names, both mapped to `select_place`) and supplies the location-bit -> canonical zone table and the mask-list expansion for attributes/races.
- A backend with a different message set supplies its own table; it is data, not code in this repository.
- Engine location bit values (for example `1=deck, 2=hand, 4=monster, 8=spell, 16=grave, 32=banished, 64=extra, 256=field_zone, 512=pendulum`, with `12` = monster|spell as `field`) are dialect data used to fill canonical `zone`; they are never part of the canonical schema.

### 9.4 1:N sequence state machine

One canonical decision may correspond to N engine prompts. The adapter owns a state machine that normalizes the engine sequence into one canonical PromptView:

1. **1:N sequences**: a rule declares `(engine message names, canonical prompt, semantic-equivalence predicate, combine function)`. Prompts are buffered until the sequence completes; the emitted view carries the combined params/offers and `source_messages`.
2. **Semantic equivalence is preserved**: a sequence is mapped only when the decision is equivalent. If the predicate fails, the whole sequence becomes `unsupported_prompt`; different decisions are never silently merged or dropped.
3. **`select_sum` stays independent**: a sequence backed by an unselect-style prompt loop maps to `select_sum` only when the sum constraint makes it the same decision; otherwise it becomes `unsupported_prompt`.
4. **Unknown messages** map to `unknown:<name>` and the `unsupported_prompt` path; nothing is guessed.
5. **Version pin**: the table is bound to `message_set.family` + `version`, and that pair appears in the capabilities descriptor and in state-handle pins.
6. **Validation**: Tier B golden runs the same canonical flow on backends with different dialect tables; after normalization the structured verdict, offers and choices must be identical (documented divergences live in `known_failures`).

### 9.5 Forced and unique structure

Engine behavior details behind mechanical defaults (for example a `select_effect_yn` with only `yes`, or a single option) are part of canonical decision semantics. The dialect table MUST expose forced/unique structure truthfully (through offers and params) so that mechanical-default logic behaves the same across backends. A backend MUST NOT answer a canonical decision point on its own, except for structurally determined `forced_unique` settlement whose basis is the structured offers.

## 10. Envelope versioning (`/1` -> `/2`)

- **`/1` is the frozen baseline**: existing request/result fields and behavior are the reference behavior of HAL/1. A backend MUST accept `/1` requests for the whole 1.x line, unchanged.
- **`/2` is entirely additive**:
  1. a request may carry `state` (a `ygo-hal-state/1` handle) instead of `snapshot_b64` / `pending_message_b64` / `duel_context`; when both are present `state` wins and the `/1` fields stay for compatibility;
  2. a request may carry `capabilities_ref` (`backend_id` + `version`, cached from the handshake);
  3. flow decoration gains `effect_engine_id` / `effect_dialect` / `effect_engine_ids` (`effect_desc` / `effect_descs` remain aliases);
  4. result trace / prompt views carry structured offers (`ygo-hal-offer/1` fields; `label` / `desc` are still dual-published);
  5. a result may carry `backend` (`backend_id` / `version` / `message_set`) and `state` (the final handle, for continuation).
- **Negotiation**: the requested schema version plus the intersection of `capabilities.hal_versions`; a `/1` client MUST NOT receive a breaking change; `/2` fields are optional for `/1` clients.
- **Breaking changes** only in `/3`, with a migration tool and a dual-accept period; fields are never silently removed.
- **Degradation is unchanged**: missing snapshot, unavailable engine or timeout yields a warning / `degraded` / `static` and is never accepted as a compile accept/reject proof.

## 11. Conformance, third-party delivery and licensing

A third-party backend delivers: (1) an adapter implementing the canonical operation set over any transport; (2) its prompt dialect table and effect-dialect data (or an extractor extension); (3) state-handle codec including pins; (4) a capability descriptor; (5) golden runner results (synthetic Tier B cases pass, `known_failures` explicit); (6) provenance and license statements.

- **Clean-room**: implement from this public specification and the public schemas. The specification and the reference normalization skeleton are original MIT-licensed work; no third-party copyleft source is required or assumed.
- **Licensing**: this specification, the dry-run field contract, the reference skeleton and the golden runner are MIT. A backend chooses its own license. Card data and scripts remain BYO and keep their upstream licenses; this repository redistributes none of them.

## 12. Reference skeleton in this repository (`ygo_flow/hal/`)

The package is pure standard-library Python, imports nothing from the rest of `ygo_flow`, and is **not imported or wired by the compiler/runtime**. It exists to make the contract executable offline and to give backend authors a reference for normalization.

| Module | Role |
| --- | --- |
| `ygo_flow/hal/vocabulary.py` | frozen names and schema ids (21 prompts, 23 kinds, zones, positions, ops, snapshot modes, profiles, conformance levels, required pins) |
| `ygo_flow/hal/offers.py` | `normalize_offer` / `normalize_offers`, structured accessors (`offer_name`, `offer_atk`, `desc_contains_matches`, `direct_only_matches`, effect accessors), `validate_offer` |
| `ygo_flow/hal/prompts.py` | `PromptDialectTable`, `SequenceRule`, `PromptNormalizer` (1:N state machine), `reference_ocgcore_fluoro_table()`, mask expansion |
| `ygo_flow/hal/dialects.py` | maintainer-allocated dialect registry, `resolve_effect` for `/1` + `/2`, `decorate_flow` (transport copy only), `canonical_sha256` |
| `ygo_flow/hal/capabilities.py` | descriptor builder/validator, `negotiate`, `assess_conformance` (C0/C1/C2) |
| `ygo_flow/hal/state.py` | `make_state_handle`, `verify_state_handle` (pins, integrity, context, pending), legacy `/1` field mapping |
| `ygo_flow/hal/golden.py` | suite loader/validator, Tier A/B comparison, `run_golden_suite`, `golden_report` |

```python
from ygo_flow import hal

table = hal.reference_ocgcore_fluoro_table()
normalizer = hal.PromptNormalizer(table)
views = normalizer.feed({
    "message": "YGOProMsgSelectChain",
    "params": {"any_forced": True},
    "offers": [{"id": "chain:0", "kind": "chain", "label": "display only",
                "card": {"known": True, "id": 10000001, "name": "Example Card A",
                         "seq": 0, "controller": "you", "location": 4},
                "card_id": 10000001, "desc": 160000002,
                "facts": {"forced": True, "position": "face_up_attack", "ordinal": 2}}],
})
assert views[0]["prompt"] == "select_chain"
assert views[0]["offers"][0]["effect"]["engine_id"] == 160000002
```

- Offline tests: `tests/test_hal_offers_prompts_20270102.py`, `tests/test_hal_dialects_caps_state_20270102.py`, `tests/test_hal_golden_20270102.py`.
- Synthetic golden fixture: `tests/hal_fixtures/synthetic_golden.json` (Tier A byte streams, Tier B decisions, an explicit `known_failure`).
- Run from the repository root: `python -m unittest discover -s tests -q` (no network, no engine, no card data).

## 13. v1 decision record

| # | Decision | Result in this specification |
| --- | --- | --- |
| H1 | offer shape | flat additive top-level structured fields next to the legacy `card` object (§3) |
| H2 | capability level names | snapshot modes `live_heap` / `clone` / `replay_seed` / `none`; conformance `C0` / `C1` / `C2` (§5, §6) |
| H3 | golden scope | synthetic-only public first; real-card BYO later; Tier A only for lineage backends at C2, C0 Tier B only (§7) |
| H4 | dialect registry | maintainer-allocated `<engine-family>-<lineage>` ids: `ocgcore-fluoro` / `ocgcore-ignis` / `rust-port` (§4) |
| H5 | canonical prompt names | the 21 frozen names of §9.1, not renamed in v1 (§9) |
| H6 | envelope timing | additive `/2`, dual-accepted; `/1` stays accepted in 1.x (§10) |
| H7 | `select_sum` | remains an independent canonical prompt (§9) |
| H8 | interactive profile | v1 requires only `batch-dryrun`; `interactive` is reserved (§8) |

## 14. Related public documents

- [`docs/integration-contract.md`](../integration-contract.md) - how a host drives dry-run and optional default candidates over duck-typed objects/HTTP.
- [`docs/card-contracts.md`](../card-contracts.md) - card-contract structure and the BYO boundary.
- [`docs/card-contract-extractor.md`](../card-contract-extractor.md) - static extractor for effect ordinals (`effect_numbers`).
- [`docs/flow-text-3.0.md`](../flow-text-3.0.md) - `ygo-flow-text/3.0` summary and canonical flow semantics.
- [`docs/subflows-and-control.md`](../subflows-and-control.md) - sub-flows and `try` / `any` control flow.
