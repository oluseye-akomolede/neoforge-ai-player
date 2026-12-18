# REVIEW — g2-glasses-status-endpoint spec re-review round 4 at b913254

- Row: `qitem-20261218181255-0a35c43480867413`
- Rev: `b913254` (parent `377fb6e`), detached worktree `/tmp/rev-b913254`
- Scope: one file, `openspec/changes/g2-glasses-status-endpoint/specs/dashboard/spec.md` (+23/-15). No code, no live spec.
- **Verdict: CHANGES NEEDED** (one contradiction in the delta's own scenario; the round-3 blocker is otherwise closed).

## Round-3 blocker — closed

- `:84-90` — the failure branch now reads "pushes its last good list ... or `[]` when no read has succeeded yet (in memory only: the tick keeps no last good list across a process restart), with `inventory_ok` `false` and `inventory_ts` unchanged (`null` before the first success)". The missing fallback is closed by option (b); the tick keeps no list across a restart, which the sentence states.
- `:94-95` — "The endpoint ... never publishes an empty placeholder (a `[]` it shows is the tick's `[]` with `inventory_ok` false)": the exception is named. Consistent with `:161-162` (`[]`, `inventory_ok` false, `age_s` null before any success).
- `:87-93` — the triple is one immutable dict built per push and swapped into the bot's snapshot entry in one assignment, never mutated in place; the ordering claim now names a mechanism.
- `:102-106` — both read times are `time.time()` epoch seconds taken in the same process (the observe tick and the glasses listener run in one Python process), and before any tick success the older read time is the glance read time. Non-blocking clock point from round 3 closed.

## Blocker — the failure scenario still requires the opposite of the new rule

At `b913254`, `specs/dashboard/spec.md:153-162`, `#### Scenario: Inventory failure is not an empty list`:

```
- WHEN the observe tick's inventory read for a bot fails
- THEN the tick pushes the last good list with inventory_ok false, and
  the endpoint serves that list, never []
- AND the endpoint's age_s keeps counting from the last successful read ...
- AND the failure is not cached as a value ...
- AND before any read has succeeded, inventory is [], inventory_ok
  is false and age_s is null
```

The first bullet is unconditional (no "if a last good list exists" qualifier
appears anywhere) and says
"never `[]`". The last bullet of the same scenario says that before any read
has succeeded an inventory read failure yields `inventory` `[]`. Under the
tick's in-memory rule (`:84-87`: no last good list across a restart) a failed
first read is exactly that case. The scenario's name ("... is not an empty
list") and its unconditional "never `[]`" still state the round-3 rule that
`:84-95` replaced.

Fix: scope the THEN to a bot that has a last good list ("when the tick has a
last good list, it pushes that list with `inventory_ok` false and the endpoint
serves it"), and leave the `[]` case to the existing last bullet (or make the
scenario's name match "failure keeps the last good list, or `[]` before any
success"). "(the tick pushes ...)" in the first bullet also names the tick
acting on failure; the endpoint's own `/api/glasses/status` call then serves
the pushed value — scope that too.

No other place in the delta repeats the old rule: a grep for `never` in the
delta finds only `:107-108` (per-call read, not a value) and `:265-269`
(no `effective_inventory`), both correct.

## Validation at b913254

- `openspec validate g2-glasses-status-endpoint --strict` → valid (rc 0)
- `openspec validate --all --strict` → 38 passed / 7 failed (45 items), same baseline as round 3
- `git diff --stat 377fb6e..b913254` → 1 file changed, 23 insertions(+), 15 deletions(-)

## Not re-checked this round

Round-2/3 fixes (bots[] field list `:44-50`, aggregate `:58-60`, `age_s` `:52-57`,
task 2.6, proposal rows) were checked at `377fb6e` and are byte-identical here
(not touched by `377fb6e..b913254` except within the ranges listed above).

## Housekeeping

`/tmp/rev-b913254` removed at the end of the turn. Queue empty after this row.
