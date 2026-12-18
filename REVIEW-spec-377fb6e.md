# Spec re-review — g2-glasses-status-endpoint round 3 at 377fb6e

- **Rev:** `377fb6e` (parent `4335f6d`), branch `minecraft-wt-deepseek`
- **Row:** `qitem-20261218181144-a1af63f2d80230e4`
- **Verdict: CHANGES NEEDED** — the two round-2 field-list blockers are fixed; one
  new contradiction in the same requirement blocks.
- **Scope:** one file, `openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md`
  (+25 / -16). `openspec validate g2-glasses-status-endpoint --strict` rc 0 (valid);
  `openspec validate --all --strict` 38 passed / 7 failed (45 items), the same baseline.
  All line numbers below are in that delta file at `377fb6e`.

## Round-2 blockers — closed

1. `bots[]` now names `inventory_ok` and `inventory_ts` (lines 46-50) and says where
   they come from (`shared_state.snapshot()["bots"][name]`), with `null` before the
   first success.
2. Top-level `inventory_ok` is the aggregate of the per-bot flags (lines 58-60,
   99-101) and is named in the MUST-return list.
3. `age_s` takes the older read (lines 52-57, 95-99) and the no-bots case is stated
   (inventory read time = server read time). Task 2.6 wording (tasks.md 36-48) now
   matches. The proposal cost row (line 31) says the carried stock comes from the
   pushed snapshot with no endpoint read; the provenance row (line 90) names the
   three pushed fields.

## Blocker — "never an empty placeholder" against the pushed triple (lines 90-91 vs 84-88, 145-148)

Line 90: the endpoint "never publishes an empty placeholder". Lines 84-88: when
the tick's read fails it "publishes the last good list". Line 147: on a failed
read the tick "pushes the last good list with `inventory_ok` false". Line 85-86:
"those two values are pushed together and in order".

There is no fallback between lines 84-88: the tick's very first observe pass
after a restart (or a bot connect) has no last good list, so the failure branch
has nothing to push. The sentence at 87-88 only covers "before the tick's first
successful read" without a failure. One of two must be stated, not both:

- (a) the tick keeps the last good stripped list across a restart (name the store
  and the key) — then 87-88's "`[]` is the only value there is" is false and the
  "before any read has succeeded" scenario (lines 153-154, `inventory` is `[]`)
  is unreachable; or
- (b) the last good list is in-memory only — then a failed read with no prior
  success pushes `[]`, and line 90's "never publishes an empty placeholder" has
  no exception. Write the fallback into 84-88: the failed-read branch pushes
  `last_good or []` with `inventory_ok` false, and "never an empty placeholder"
  means `[]` only before any success.

Also, lines 85-86 say the tick's push is atomic (the flag never lands with the old
list); the dashboard snapshot carries no such ordering guarantee to the
endpoint. Either name the mechanism (one immutable snapshot dict swapped in one
assignment) or drop the atomicity claim and state what one response may show.

## Non-blocking — the clock that `age_s` subtracts from is not named in the requirement

The `age_s` definition (lines 52-57, 95-98) says "this call's `time.time()`" minus
a read time. The tick's `inventory_ts` is a clock reading from the tick, and the
glance read time is the endpoint's own read. The response-age rule from round 1
(never publish `[]`; age counts from a read the endpoint did not make) holds only
if both read times are on one clock. Say so: one epoch seconds clock
(`time.time()` in the same process) for `inventory_ts` and the endpoint's own read
times, so the subtraction is valid across the observe thread and the request.

## Not checked / out of scope

- Code at this rev: none changed; the change is spec text only. The implementation
  (phase 1 code) is a later round against the delta after PASS.
- The row `qitem-20261218181144-a1af63f2d80230e4` is the one closed with this
  verdict; row `67bbc002`'s block is the builder's to clear.
