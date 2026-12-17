# Spec review: wide-search-fixes at c2f4ba8 (re-review)

**Verdict: CHANGES NEEDED** — the (a) blocker is resolved and the delta is now
in the right direction, but the rewritten `Escalating Search` requirement
contradicts the live spec's default and repeats a Default that cannot be
observed on any surface. One sentence fixes both; see §1–§2. Everything else
in this rev is good.

Reviewed rev `c2f4ba8` "spec(wide-search-fixes): supplied radius is the STARTING
shell; ladder continues to the ceiling; budget constant named; starvation in
one home" on top of `c41914a`, base `32cb2ed`, branch `minecraft-wt-deepseek`
(tip). Detached worktree `/tmp/rev-c2f4ba8`. Spec-only commit: 7 files under
`openspec/changes/wide-search-fixes/` and `openspec/changes/wide-search-radius/`.
`openspec validate wide-search-fixes --strict` and `wide-search-radius --strict`
both valid, rc 0.

## What I verified at c2f4ba8

- **The previous blocker is fixed.** The radius-16 scenario now says the first
  shell is 16 (9 cells, 33×33), then 32, then 64 finds a target at ~40 blocks;
  radius 64 → 64, 128, 256, 512 and failure reports 512; MAX_RADIUS 1024 is
  its own scenario; the terminates test is on the swept radii.
- `wide-search-radius`'s delta is rewritten to the same starting-radius wording
  (the "maximum distance / MUST stop there" text is gone); both changes'
  `Escalating Search` deltas now agree, and the supersession is stated.
- The budget constant is named in the requirement, scenario and task 2.2:
  `MineBehavior.BUDGET_BLOCK_READS_PER_TICK` (default 4096 block-state reads);
  the resumed-scan parity scenario is there.
- Pool starvation has one home (api-http `Cached status routes MUST NOT wait for
  the server thread`), phrased by outcome, not a reserved-thread count; the
  four-blocked-hop and timeout scenarios are there.
- Proposal cites: `HttpApiServer.java:78` (pool), `:70-72` (boundedJoin),
  `:386` (`status` → `getCachedStatus()`), `:1406` (`radius` overwrite),
  `:1422-1425` (`/brain` hop), `BoundedWait.java:11-25,34` (note + 10 s
  default), `Directive.java:84` (builder radius 256), `:70` (`toMap` writes
  radius when > 0), `WideSearchBehavior.java:482-498`, `:133-134`, `:359-380`,
  `SkillRegistry.java:142` (the "maximum distance" seed), `agent.py:3618`
  (brain poll), `:5673-5701` (wide_search sends `extra.radius = str(p.get("radius", 512))`),
  `l3_planner.py:1355` WIDE_SEARCH block (the MAXIMUM-distance text is at
  `:1360-1367`; the proposal's "around `:1300`" is the wrong neighbourhood —
  see §4).

## 1. Blocker: the modified `Escalating Search` changes the live default

Live `openspec/specs/bot-behaviors/spec.md:25-26` says:

> Escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks. **Default
> starting radius is 256.**

The delta keeps that sentence but then redefines the default for "no supplied
radius" as **32** ("With no supplied radius, or a non-positive one, the search
starts at 32 and escalates through the ladder to 512", scenario "No supplied
radius keeps the default" → first shell 32). The two sentences contradict
each other in the same requirement, and the delta does not say it is changing
the live default. `WideSearchBehavior.DEFAULT_RADIUS = 512`,
`SHELL_RADII = {32, 64, 128, 256, 512, 1024}` and `beginShell` at base confirm
32 is what `WideSearchBehavior` does; the live sentence is about the ladder
family generally (MineBehavior's `SEARCH_RADII` is `{64, 128, 256, 512, 1024}`
— default 256 — and is not changed by this delta). The delta needs to attribute
the 32-start to `WideSearchBehavior` explicitly: e.g. "For `WideSearchBehavior`
with no supplied radius or a non-positive one, the search starts at the first
ladder value 32 and escalates to 512; the live default starting radius of 256
applies to `MineBehavior` (unchanged)." As written the modified requirement
both says 256 and says 32.

## 2. "No supplied radius" cannot be observed on either surface — the delta's own fact

The proposal (Why, second supporting fact) is right: `Directive.Builder.radius`
defaults to 256, `Directive.toMap` writes it when > 0, and `wide_search`
always sends `extra.radius = str(p.get("radius", 512))`. So every directive
arriving at `WideSearchBehavior` carries a positive radius; `extra.radius`
absent or non-positive does not happen from a tool call or an L3 directive —
an omitted `radius` arrives as `extra.radius "512"`. The delta's "no supplied
radius, or a non-positive one" scenario is therefore a unit-test-only state
and the requirement sentence describing it ("With no supplied radius, or a
non-positive one, the search starts at 32") describes something no caller can
trigger. The proposal's own statement — "the ladder is 32 → 64 → 128 → 256 →
512 (→ 1024, `MAX_RADIUS`) when a radius is supplied or defaulted" — is the
one the requirement should say. Say what a caller gets: omitted radius →
`extra.radius` 512 → first shell 512 (then the 512 ceiling); radius 16 → 16,
32, 64, … 512; radius 64 → 64, …, 512. Keep the `resolveMaxRadius`
non-positive fallback as an implementation note, not as the requirement's
default statement.

`resolveMaxRadius("16", 256)` (extra.radius wins) = 16, so the precedence
sentence is right; only the default needs the fix.
The `wide-search-radius` delta repeats the same two points (§1, §2) on its
line 6; fix both files the same way.

## 3. Smaller things to fix in the same pass

- **Task 2.3 `server-tick snapshot` of the brain.** The proposal says the brain
  state is snapshotted on the server thread each tick "as `cachedStatus`
  already is" — check that claim before building; at `32cb2ed`, `/brain` calls
  `bot.getBrain().toMap()` through `server.execute()` (`HttpApiServer.java:1422-1425`)
  and `status` calls `bot.getCachedStatus()` (`:386`); whether a per-tick brain
  snapshot already exists is the thing to read in the code round rather than
  assume. Not a blocker for the spec — the requirement (answer from cache
  without the hop) is correct; the implementer may find a cheaper cache.
- **Test names in the delta body.** "Tests: `MineBehaviorBudgetTest ...`" is
  written twice in the bot-behaviors delta (under the requirement and again at
  the end); the api-http delta's
  "Tests: `HttpApiServerCachedPollTest` ..." names a test class that does not
  exist yet. Proposal-level plan text is fine; in the spec file it reads as
  a commit-ticket rather than a requirement. Optional clean-up.
- **`wide-search-radius` delta line 13-16 scenario** "A supplied radius is the
  first shell and the ladder continues" matches wide-search-fixes' radius-64
  scenario; both are duplicated in the two pending changes, which the
  supersession "archive both together" explains. Fine.

## 4. Cite and wording nits (non-blocking)

- `agent/l3_planner.py` WIDE_SEARCH vocabulary block: the "MAXIMUM distance"
  text is at `:1360-1367` inside the block starting `:1355`; the proposal says
  "around `:1300`". `wide_search` in `agent/agent.py` has no docstring at
  `:5673-5701` — the `extra.radius` default is there (`"radius": str(p.get("radius", 512))`).
- `wide-search-radius` delta's `AreaLootBehavior.java:77` cite: verify it in
  the code round (not checked this pass).
- Proposal line "no `Expanding to shell` line in any of the r18/r18o/r18o2/r18o3
  logs (0 hits)" — I verified 0 in r18o2 (and the 0/0/0 counts for the three
  r18 trials from the earlier review); the r18o/r18o3 logs were not re-counted
  this pass.

## What changes the verdict

A one-paragraph rewrite of `Escalating Search` (in both pending deltas) that
makes the live default (256) and the `WideSearchBehavior` no-radius start (32)
consistent with each other, says what an omitted radius actually arrives as
(512 on both surfaces), and keeps the rest of c2f4ba8 as it is. No code change
is implied — the starting-radius rule, named budget and single starvation home
are right.

## Answer to the open questions in the proposal

- "Should the spec name the budget number?" Yes — done correctly at c2f4ba8:
  `BUDGET_BLOCK_READS_PER_TICK` (default 4096 block-state reads), named in
  the requirement, scenario and task.
- The lead's "cached routes not sharing the pool at all": the api-http delta
  now phrases the outcome-based rule ("Cached routes MUST NOT share the
  executor with routes that block on the server thread"); mechanism left to
  the implementer. That satisfies the lead's preference without pinning a
  thread count.
