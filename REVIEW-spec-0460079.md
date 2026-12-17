# Spec review: wide-search-fixes at 0460079 (re-review)

**Verdict: PASS** on the spec delta (with the non-blocking note in §2 to fix
during the code round).

Reviewed rev `0460079` "spec(wide-search-fixes): attribute the 256 default to
MineBehavior; state what a caller gets (omitted radius -> extra.radius 512 ->
single 512 shell); non-positive fallback is implementation-only; cite/task
nits", on top of `c2f4ba8`, base `32cb2ed`, branch `minecraft-wt-deepseek`
(tip). Detached worktree `/tmp/rev-0460079`. Spec-only commit: 4 files under
`openspec/changes/wide-search-fixes/` and `openspec/changes/wide-search-radius/`.
`openspec validate wide-search-fixes --strict` rc 0 and
`wide-search-radius --strict` rc 0.

## What changed since c2f4ba8 (the two remaining points, both fixed)

1. **Default attribution.** The modified `Escalating Search` now keeps the
   live sentence "Default starting radius is 256" and adds: "The default
   starting radius of 256 belongs to `MineBehavior` (`SEARCH_RADII` 64 → 1024,
   unchanged by this change). For `WideSearchBehavior` the ladder is 32 → 64 →
   128 → 256 → 512 → 1024 (`SHELL_RADII`) and its default ceiling is 512
   (`DEFAULT_RADIUS`)." The contradictory "With no supplied radius ... starts
   at 32" sentence is gone from the requirement body. Matches the code at
   `32cb2ed` (`MineBehavior.SEARCH_RADII = {64, 128, 256, 512, 1024}`;
   `WideSearchBehavior.SHELL_RADII = {32, 64, 128, 256, 512, 1024}`,
   `DEFAULT_RADIUS = 512`).
2. **What a caller gets.** New paragraph and scenario "An omitted radius from
   the `wide_search` tool is a single 512 shell" (tool sends `extra.radius`
   "512", which wins over the top-level 256 default → first shell 512 →
   ceiling 512 ends the search, failure reports 512). The non-positive/absent
   fallback is now a separate scenario marked "a direct caller; no shipped
   surface sends this" and an implementation note, not the requirement's
   default. Both deltas carry identical wording; `wide-search-radius`'s ADDED
   `Wide Search Radius` requirement's "keep today's starting radius and
   escalation unchanged" sentence is rewritten to match.
3. Nits fixed: l3_planner cites `:1355` block / `:1360-1367` MAXIMUM text;
   duplicate Tests line removed; task 2.3 no longer assumes a brain snapshot
   ("read first whether a per-tick brain snapshot exists — status uses
   getCachedStatus() at HttpApiServer.java:386, /brain hops at :1422-1425");
   task 2.4 notes `wide_search` has no docstring today; task 2.5 test list
   updated.

## Carried forward from the c2f4ba8 review (unchanged, all verified then)

- Starting-radius rule: radius 16 → 16 (3×3 = 9 cells, 33×33), then 32, then
  64 finds a target at ~40 blocks; radius 64 → 64 → 128 → 256 → 512, failure
  reports 512; MAX_RADIUS 1024 scenario; terminates test on swept radii;
  failure reports the radius actually searched.
- `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` (default 4096 block-state reads)
  named in requirement, scenario and task 2.2; resumed-scan parity scenario.
- Pool starvation one home (api-http `Cached status routes MUST NOT wait for
  the server thread`), outcome-phrased, four-blocked-hop and timeout scenarios.
- r18 log cites/counts and the numeric estimates from the c41914a review
  (unchanged by this commit).

## 2. Non-blocking: the 512 ceiling is described as "default"

The paragraph says "thereafter MUST continue escalating through the ladder
values strictly greater than it, up to the default ceiling (512)" and "radius
16 → 16, 32, 64, … 512". At `32cb2ed`, `resolveMaxRadius` only clamps to
`[1, MAX_RADIUS]` (1024) — `DEFAULT_RADIUS` 512 is the *fallback value*, not a
cap. `WideSearchBehavior` at `32cb2ed` computes every shell as
`min(SHELL_RADII[i], maxRadius)`, so with `maxRadius` 16 it still never
expands (the thing this change fixes); the intended code round will make the
ladder continue to `MAX_RADIUS` (1024) for a supplied radius, and the review
of that code will read the delta's "up to the default ceiling (512)" against
it. The scenario "Failure reports the radius actually searched" says "the
ladder above 64 is exhausted (128 → 256 → 512)" / "does NOT state ... 1024",
which assumes a 512 ceiling. Either the code round caps supplied-radius
escalation at 512 (then the code must enforce it — a ceiling, not just a
default) or the wording should say "up to `DEFAULT_RADIUS` 512 for the
no-supplied-radius fallback, `MAX_RADIUS` 1024 for a supplied radius". Not a
blocker for the spec; settle it when the code lands so the delta and the
implementation agree.

The `wide-search-radius` delta's `AreaLootBehavior.java:77` cite is still
unverified (not checked in either review); check it in the code round.

## What this PASS means

The spec delta is ready for the lead's code GO: items (a), (b) and (c) are
specified, the supersession of `wide-search-radius` is explicit (archive
`wide-search-radius` first, then `wide-search-fixes`), and both changes
validate strict.
