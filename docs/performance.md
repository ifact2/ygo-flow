# Performance evidence: where the LLM's thinking time goes

> **2026-12-27 快照文档 / Snapshot document.** 本文件记录 2026-12-27 的测量结果，数据来自上层业务集成的参考控制器（YgoPlayer）的事件日志（控制器、引擎与原始日志不随仓分发）。仅含技术性能统计（LLM 调用、耗时、token）与实验元数据。2027-01-01/02 设计见 [design-20270101.md](design-20270101.md)；本文中的 `auto.select_*` 等写法仅为当时历史事实（`auto {}` 已于 2027-01-01 移除，现行以 `docs/flow-text-3.0.md` 与 skills 为准）。

*Snapshot: 2026-12-27 23:32 +08:00. Scope: an upper-layer integrated reference
controller (YgoPlayer) and its coach-loop event logs. The controller, the duel
engine and the raw event logs are not included. References to `auto.select_*`
are historical (the `auto {}` block was removed on 2027-01-01).*

## In one screen

- In an 85-LLM-decision sample from four in-flight high-reasoning sessions
  (coach-loop round-04), **81 of 85 LLM calls (95.3%)** and **1,792.5 of
  1,841.0 s of LLM wall time (97.4%)** went to five closed-form prompt types:
  `select_chain`, `select_card`, `select_effect_yn`, `select_option` and
  `select_position`. Only 4 calls (4.7%) and 48.5 s (2.6% of the time) were
  open-ended `select_idle` decisions ("what should I do next?").
- `select_chain` alone is 64.7% of those calls and 69.2% of the LLM time.
- If every mechanical decision in the sample had a compiled flow answer, the
  sample would need **4 LLM calls instead of 85** and **48.5 s instead of
  1,841.0 s** of LLM time. This is an arithmetic **projection**, not a
  measurement (assumptions below).
- First adjacent-build before/after after the `select_chain` flow op: the
  first 90 decision events of round-04 -> round-05 are **62 -> 45 LLM calls
  (-27.4%)**, **1,304.0 -> 557.6 s of LLM time (-57.2%)**, **146,314 -> 65,297
  completion tokens (-55.4%)**. One four-session wave, in flight at the
  snapshot; round-05 was later aborted at 23:27:50. No finished games, no
  win-rate claim.
- Before the chain op, flow was already answering **21-26% of all decision
  events** without an LLM call in rounds 02, 03 and the 0.7.3.6 A/B. These
  are measured counts from a confounded comparison, not a treatment effect.

## Definitions and method

The unit of accounting is a **decision event**, not a turn or a game. Each
decision event in the reference controller is one JSON line with at least:

| field | meaning |
| --- | --- |
| `type` | `"decision"` |
| `prompt` | engine question type: `select_chain`, `select_idle`, `select_card`, `select_effect_yn`, `select_option`, `select_position`, `select_battle` |
| `source` | who answered: `llm`, `flow` (a flow step) or `flow_auto` (an `auto` block) |
| `elapsed_ms` | recorded wall time of an `llm` decision |
| `usage.completion_tokens` | model completion tokens (includes reasoning output) |
| `turn`, `phase`, `ts` | game position and UTC+8 time stamp |

"LLM call" = a decision with `source == "llm"`. "LLM wall time" = the sum of
`elapsed_ms` over those decisions. `flow` and `flow_auto` decisions contribute
no LLM call and no LLM time here. Token counts are completion tokens.

**Mechanical** means a closed question about the current offers: which chain
link to add, which cards to select, effect yes/no, which option index, which
battle position. **Open-ended** means `select_idle`: "what do I do now?".
Mechanical (in these tables) = every counted prompt except `select_idle`.

### S1 - round-04, first 85 LLM decisions

- Four sessions started 2026-12-27 23:07:28-23:07:29 +08:00: SkyStriker2026
  vs ChainBurn, build 0.7.9-coach-rc, reasoning effort `high`. The wave was
  stopped at 23:24 and restarted as round-05.
- Selection: all `decision` events from these four sessions (206 in total),
  sorted by `(ts, session, line order)`, filtered to `source == "llm"`, first
  85. The 85th is at 23:15:59 +08:00.
- Totals: 85 LLM decisions, 1,840,998 ms of `elapsed_ms`, 211,465 completion
  tokens and 1,630,834 prompt tokens.

### S1: the prompt mix (measured)

| prompt | what it asks | LLM calls | share | LLM time | share | completion tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `select_chain` | which chain link to add (or pass)? | 55 | 64.7% | 1,273.3 s | 69.2% | 146,552 |
| `select_card` | which card(s)? | 19 | 22.4% | 294.7 s | 16.0% | 35,093 |
| `select_option` | which numbered option? | 2 | 2.4% | 104.3 s | 5.7% | 10,996 |
| `select_effect_yn` | activate this effect: yes or no? | 3 | 3.5% | 90.7 s | 4.9% | 9,987 |
| `select_position` | which battle position? | 2 | 2.4% | 29.5 s | 1.6% | 3,165 |
| **Mechanical subtotal** | all of the above | **81** | **95.3%** | **1,792.5 s** | **97.4%** | **205,793** |
| `select_idle` | what should I do next? (open-ended) | 4 | 4.7% | 48.5 s | 2.6% | 5,672 |
| **Total** | | **85** | 100% | **1,841.0 s** | 100% | **211,465** |

The "action chain" (`select_card` + `select_effect_yn` + `select_option` +
`select_position`) is 26 calls (30.6%) and 519.2 s (28.2%). `select_chain`
alone takes more LLM time than all four action-chain prompts combined.

```text
LLM wall time by prompt, S1 (% of 1,841.0 s)
select_chain     69.2%  ███████████████████████████████████
select_card      16.0%  ████████
select_option     5.7%  ███
select_effect_yn  4.9%  ██
select_idle       2.6%  █
select_position   1.6%  █
```

### What a flow can answer

| prompt | this package (ygo-flow/1, snapshot 69b614e) | reference controller after the snapshot |
| --- | --- | --- |
| `select_chain` | no primitive; response policy / LLM layer | `activate` steps may answer chain offers (0.7.10-rc) |
| `select_card` | `auto.select_card` or a `select_card` step | same |
| `select_effect_yn` | `auto.select_effect_yn` or `effect_yes` / `effect_no` | same |
| `select_option` | `auto.select_option` or an `option` step | same |
| `select_position` | `auto.select_position` or a `position` step | same |
| `select_idle` | primitive steps: summon, activate, battle, attack, mp2, end, ... | same |

`auto` answers a sub-decision that is implied by the chosen line and does not
consume a primitive step. See [dsl.md](dsl.md) for the field-level contract.

## Projection: if the mechanical 97% were handled by flows

If all 81 mechanical LLM decisions in S1 were answered by validated flows
with no new LLM calls and no added latency, only the 4 `select_idle` calls
would remain:

| quantity | measured S1 | projected | change |
| --- | ---: | ---: | ---: |
| LLM calls | 85 | 4 | -95.3% (21.25x fewer) |
| LLM wall time | 1,841.0 s | 48.5 s | -97.4% (37.96x less) |
| completion tokens | 211,465 | 5,672 | -97.3% |

This is a ceiling computed from the measured split. It is **not** an observed
result. Its assumptions are:

1. every mechanical prompt has a correct, validated flow answer for the
   current offers (the runtime still checks every offer; an unmapped step
   interrupts);
2. flow dispatch, compile and check add no measurable latency;
3. no mechanical flow fails or falls back to an LLM call;
4. the four `select_idle` calls stay LLM decisions (in practice a flow can
   answer some of those too).

The measured after-snapshot below is much smaller than this ceiling: coverage
is partial, and a flow step that does not match a legal offer still goes to
the LLM.

## First before/after: `select_chain` enters the flow (preliminary)

After the Phase 0 snapshot the reference controller gained a `select_chain`
answer for `activate` steps (private main-repository controller changes,
commit e223d0b). This was the only application-code change between builds
0.7.9-coach-rc and 0.7.10-rc, plus the version bump (dea6fcb): if the flow's
next step maps to a current chain offer, the flow answers it deterministically;
otherwise the window still goes to the normal single-step LLM.

The two builds ran the same plan (plan04: parallel 4, SkyStriker2026 vs
ChainBurn, reasoning effort `high`; 0.7.9 from 23:07:28, 0.7.10 from
23:24:32). We compare the **first 90 decision events** (all sources) of each
run - a prefix both had fully recorded at the snapshot, so later game-state
mix does not dominate.

| metric | before (0.7.9) | after (0.7.10) | change |
| --- | ---: | ---: | ---: |
| decisions in slice | 90 | 90 | matched |
| LLM decisions | 62 | 45 | -17 (-27.4%) |
| LLM wall time | 1,304.0 s | 557.6 s | -746.3 s (-57.2%) |
| completion tokens | 146,314 | 65,297 | -81,017 (-55.4%) |
| `flow` decisions | 16 | 15 | -1 |
| `flow_auto` decisions | 12 | 30 | +18 |
| `select_chain` answered by flow | 0 | 2 | first live matches |

The direct new path is visible but small in this slice: 2 of 43
`select_chain` decisions were answered by flow. Most of the fall in LLM calls
is in the action chain - `select_card` 14 -> 2, `select_effect_yn` 3 -> 0,
`select_option` 2 -> 1 - which the flow's `auto` blocks answered (12 -> 30
`flow_auto` decisions). That is consistent with the new `select_chain` step
letting a flow stay on its planned line through a window that previously cost
an LLM call. This slice cannot separate that mechanism from wave-to-wave
variance.

Caveats: one four-session wave, in flight at the snapshot, no finished games,
no win rate, not randomized, and a 90-decision prefix (not a turn-matched
panel). The wave's first-to-90th decision wall time was 362.0 s before and
166.0 s after (2.18x faster for the same number of decisions; a throughput
observation, not a per-game clock). Mean LLM time per observed
`(session, turn)` cell was 217.3 s -> 111.5 s (six vs five cells; descriptive
only).

Follow-up: round-05 was aborted at 23:27:50 at the user's request (four
sessions, 50 LLM calls, no results). The 90-decision prefix used here ends at
23:27:20, before the abort. After the abort 0.7.11 added `auto.select_chain`
templates and round-06 began, outside the measurement in this document.

## Flow reuse before the chain op (measured counts)

| round / build | games | all decisions | LLM | flow | flow_auto | flow share of decisions | flow starts / completed / interrupted | record |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| round-02, 0.7.3.4-strategy | 36 | 2,771 | 2,016 | 365 | 348 | 25.7% | 126 / 115 / 23 | 5-31 (13.9%) |
| round-03, 0.7.5-coach-rc (early stop) | 28 | 2,349 | 1,803 | 255 | 291 | 23.2% | 75 / 73 / 0 | 0-28 |
| 0.7.3.6 A/B, ChainBurn only | 5 | 506 | 399 | 56 | 51 | 21.1% | 17 / 14 / 0 | 1-4 (20%) |
| round-04, partial (4 sessions) | n/a | 206 | 157 | 28 | 21 | 23.8% | 5 starts, 4 completed | no result |

- round-02: 43 of 92 `flow_continue` offers were applied. round-03: 62 of
  the 75 flow starts came from the pre-written flow library, 73 completed and
  0 interrupted; continuation offers fell to 0/57 after a wording change (see
  below).
- These rounds changed many things at once (build, prompt size, knowledge,
  prompt wording). Do not read the 21-26% as a causal lift: the win rate moved
  the other way. They show flow coverage was already substantial before the
  `select_chain` op.

## Sensitivity checks and other samples

- **The share is not a constant.** Using all 206 decisions of the same
  round-04 wave (157 LLM decisions, last at 23:23:59) gives 149/157 = 94.9%
  mechanical calls and 3,163.7/3,526.8 s = 89.7% of elapsed time
  (completion tokens 374,655/420,090 = 89.2%). The 85-decision sample is an
  early snapshot, not a full-round average.
- **An earlier internal summary quoted 79.5% of calls / 97.8% of time.**
  Those two aggregates do not reproduce from the same 85-decision slice. The
  per-prompt rows do: from raw `elapsed_ms` the shares are 95.3% of calls /
  97.4% of wall time (completion tokens 97.3%); `select_chain` is
  1,273.3/1,841.0 = 69.2% of time, not 69.6%. This document uses the
  recomputed values. (The raw counts and per-prompt millisecond sums match the
  earlier report; only its summary percentages were arithmetic slips.)
- **A separate max-reasoning capture** (8 sessions, 64 LLM decisions, recorded
  in an earlier internal report, not re-derived here): `select_chain`
  51/64 = 80% of calls and 2,868.5/3,684 s = 77.9% of elapsed time, 372,739
  completion tokens, 56.2 s mean per call. Same direction, different sample.
- **Round telemetry** (whole games, from `results.jsonl`; not a controlled
  latency comparison because prompt size, knowledge and wording also
  changed): round-02 averaged 93.2 s per game over 6.3 turns (14.7 s/turn)
  and 56.0 LLM decisions per game; round-03 112.1 s over 6.1 turns
  (18.5 s/turn), 64.4 LLM decisions; the 0.7.3.6 A/B 143.4 s over 6.0 turns
  (23.9 s/turn), 79.8 LLM decisions. The only adjacent-build same-plan
  latency comparison we have is the 90-decision slice above.

## What is NOT measured yet

- No completed round-05 result: it was aborted at 23:27:50 and has no results
  (no win rate, no full-round LLM count or time, no full-round
  `elapsed_seconds`/turns). The before/after above is a prefix snapshot taken
  while the wave was running.
- No randomized or turn-matched experiment. Four sessions, one wave, one
  matched prefix; the after-side difference in `flow_auto` coverage may also
  reflect which game positions the prefix happened to include.
- The public Phase 0 skeleton (commit 69b614e) has no `select_chain` op and
  cannot reproduce any of these numbers by itself: only the DSL, checker,
  conditions and prompt assets are here. The controller, duel engine and raw
  event logs are private.
- Compile/check cost and the cost of authoring flows are not in the numbers.
- No claim about playing strength. The extraction-time real-duel evaluation
  was 0-4; later coach-loop rounds were 5-31 (13.9%), 0-28, and 6.0 A/B 1-4
  (20%). Those outcomes changed for reasons outside this measurement.

## Sources and reproduction

All raw data behind this document comes from the private YgoPlayer evaluation
workspace (per-decision event logs and round records, read on 2026-12-27 at
23:32 +08:00). The controller, the duel engine and the raw event logs are not
redistributed here. The numbers in this document are recomputed from the
`decision` events (`prompt`, `source`, `elapsed_ms`, `usage.completion_tokens`),
not from a summary table.

Recomputation (python; the event logs are private, so this is a recipe rather
than a runnable script in this repository):

```python
import collections, glob, json

def decisions(pattern):
    out = []
    for f in sorted(glob.glob(pattern)):
        for line in open(f, encoding='utf-8'):
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get('type') == 'decision':
                out.append(e)
    out.sort(key=lambda e: e['ts'])  # stable: ts, session, line order
    return out

r04 = decisions('.../s-20261227-2307*.events.jsonl')
r05 = decisions('.../s-20261227-2324*.events.jsonl')

s1 = [e for e in r04 if e['source'] == 'llm'][:85]
by = collections.defaultdict(lambda: [0, 0, 0])
for e in s1:
    b = by[e['prompt']]
    b[0] += 1
    b[1] += e['elapsed_ms']
    b[2] += e['usage']['completion_tokens']
print(dict(by))  # select_chain -> [55, 1273282, 146552]

for label, rr in (('before', r04[:90]), ('after', r05[:90])):
    print(label, collections.Counter((e['prompt'], e['source']) for e in rr))
```

`docs/performance-data.json` holds the same derived aggregates in
machine-readable form.
