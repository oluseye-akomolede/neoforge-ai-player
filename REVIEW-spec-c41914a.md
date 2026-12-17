# Spec review: wide-search-fixes at c41914a

**Verdict: CHANGES NEEDED** — on part (a) only. Parts (b) and (c) are sound and
I would PASS them as they are; the fixes for (a) also need the three consistency
points below carried into the same rewrite.

Reviewed rev `c41914a` "openspec: wide-search-fixes change — supplied radius is
a ceiling (escalate from the clamped first shell), budgeted per-tick scan,
cached poll, pool starvation", base `32cb2ed`, branch `minecraft-wt-deepseek`
(tip). Detached worktree `/tmp/rev-c41914a`. Spec-only commit: 4 files under
`openspec/changes/wide-search-fixes/` (proposal.md, tasks.md,
specs/bot-behaviors/spec.md, specs/api-http/spec.md). `openspec validate
wide-search-fixes --strict` → valid, rc 0.

## Blocker (a): the supplied radius is still a ceiling, not a starting radius

The lead's 10:22Z CHANGES NEEDED on the builder's seat and this review agree.

1. `specs/bot-behaviors/spec.md` MODIFIED `Escalating Search`, scenario
   **"A supplied radius below the first shell still escalates to the ceiling"**:
   THEN "...AND the search does NOT expand past 16 (the ceiling is reached
   after the first shell)". That is exactly the base behaviour the r18 trials
   show (`r18o2 agent.log:213-215, :328` — `extra.radius 16`, shell 1 radius
   16, 9 cells, no expansion). The change proposes to keep the r18 failure and
   only report it honestly. The owner/lead ask (queue rows `qitem-20261211002417-eb6833962b7efb91`
   and `qitem-20261217101118-0b959f7a`, quoted in this proposal): a supplied
   radius below the first shell is raised to the first shell — the expand
   ladder genuinely expands. The lead: the supplied radius is the **starting**
   radius: first shell = that radius, then escalate through the shells larger
   than it up to the default ceiling; scenario: radius 16, target at ~40
   blocks → shell 16, then 32, then 64 finds it.
2. The requirement sentence "A caller-supplied radius is a **ceiling**, not a
   floor: ... continue escalating through the shell list until the ceiling is
   reached" is self-contradictory for radius 16: the ceiling (16) is the first
   shell, so "the ceiling is reached after the first shell". Rewrite the
   requirement to the starting-radius rule ("when the supplied radius is
   below a ladder value the search starts there, and thereafter escalates
   through the ladder values above it to the default ceiling").
3. The sibling scenario **"A supplied radius above the first shell expands to
   the ceiling"** (radius 64 → 32, 64, stop, report 64) encodes the same
   ceiling reading. Under the starting-radius rule radius 64 is the starting
   shell and the ladder continues 64 → 128 → 256 → 512 (default ceiling);
   rewrite this scenario too, and the "No supplied radius keeps the default"
   scenario only needs its wording checked against the rewrite.
4. The pending unarchived change `openspec/changes/wide-search-radius/specs/bot-behaviors/spec.md`
   (line 4) MODIFIES the same `Escalating Search` requirement with the
   opposite text: "treat a caller-supplied radius as a maximum distance to
   search rather than as a starting shell ... MUST stop there rather than
   escalate past it". Two pending MODIFIED deltas on one requirement that say
   opposite things cannot be archived together; the proposal's "The two deltas
   are compatible; archive both together" is false, and its "Out of scope"
   bullet repeating it must change. The rewrite has to say which delta owns
   the starting-radius wording (update `wide-search-radius`'s delta to match,
   or let this change supersede it explicitly).

## Non-blocking findings I would fix in the same rewrite

- **Pool starvation is specified twice, with different scenarios and a
  mechanism that may not match the design.** bot-behaviors has ADDED "The HTTP
  server thread pool MUST NOT be starved by server-thread hops" (at least one
  pool thread remains available for cached routes; scenario "Cached routes
  stay answerable while a hop is blocked"); api-http has ADDED "Cached status
  routes MUST NOT wait for the server thread" plus scenario "The pool keeps a
  free thread for the cached routes" (GIVEN the four-thread pool ... at least
  one pool thread remains available). Both pin the *reserved pool thread*
  shape. The lead's non-blocking preference (and the simplest design) is that
  cached routes do not share the pool with server-thread hops at all — a
  separate executor or answering on the caller thread makes "one pool thread
  remains available" untrue/false as written. Pick one home (api-http is the
  natural one) and phrase the requirement by the observable outcome (a cached
  route is answered within its timeout while hops are blocked), not by a
  thread-count mechanism, or drop the second copy.
- **The per-tick budget is unnamed.** `Search scans MUST be budgeted per
  server tick` says "at most a fixed number of block reads per tick (a budget
  constant)" and the proposal says "a constant budget, e.g. 4096". A test
  cannot assert "at most the per-tick budget" without a number. Pin a default
  in the spec (or at least name the constant and its default in tasks 2.2 /
  the scenario) so the code review can tell whether the implementation honours
  it. The scenario also says "each tick reads at most the per-tick budget of
  blocks and returns"; say which read counter it is (block-state reads).
- **Two `## ADDED Requirements` blocks** in the bot-behaviors delta (line 33
  and line 56); merge into one block.
- **Proposal line cites** at `32cb2ed`: `HttpApiServer.java:60-61` is the
  constructor, the `newFixedThreadPool(4)` is `:78`; `WideSearchBehavior.java:384`
  is `currentShellRadius()`, `resolveMaxRadius` is `:482-498` (the proposal's
  own second cite `:498` is the clamp). `:70-76` and `BoundedWait.java:1-25`
  are the bounded-join / note lines. Tasks 2.4 still lists the old expectation
  "(shell 1 radius 16, 9 cells, no shell 2, reason 16), radius 64 (32 then
  64)" — update to the starting-radius expectations.

## Verified as claimed (no finding)

- r18 log cites: `r18o2 agent.log:213` (`WIDE_SEARCH ... 'radius': 16`), `:215`
  (scanning cell 1, shell 1, radius 16), `:328` (`cells_completed 8`, moving to
  cell 9/9); 0 "Expanding to shell" lines in all three r18 trials (0/0/0).
  `r18o5 agent.log:109` (`MINE`, radius 128), `:114,:118,:123` (`Poll error:
  ... Read timed out. (read timeout=5)`); 44 timeouts in r18o4, 41 in r18o5;
  `r18o4 :111` radius 64, `:133` radius 256. `r18o5 mc-server.log:424,482,1962`
  `Can't keep up!` 9952ms / 43122ms / 139469ms.
- Numbers: findBlock radius 128 = 298.5M iterations / 9.63M `getBlockState`;
  radius 256 = 4.41B / 68.95M; columnScan 65×65×~175 ≈ 0.74M; radius 16 =
  33×33 grid of 16-block cells → 3×3 = 9 cells. `MineBehavior.java` cites
  `:160-176` tickSearching, `:208-245` findBlock, `:248-272` columnScan.
- Base behaviour: `beginShell` clamps `min(SHELL_RADII[0] = 32, 16) = 16`;
  `tickExpanding` compares unclamped `prevRadius = SHELL_RADII[shellIndex - 1] = 32`
  against `nextRadius = min(64, 16) = 16` → `nextRadius <= prevRadius` → stop.
  `/brain` hops to the server thread at `HttpApiServer.java:1422-1425`
  (`BotManager.getServer().execute(...)` + `boundedJoin`); `joinTimeoutMs`
  field `:53`, constructor `:59-63`, `boundedJoin` `:71-72`.
- The MODIFIED `Escalating Search` delta carries the one live scenario
  "Search radius escalates on failure" (live spec `openspec/specs/bot-behaviors/spec.md:25-32`).

## Answer to the builder's question (budget constant)

Yes: name a default in the spec (e.g. a per-tick block-read budget constant
with its default value), and add a scenario that asserts a tick reads at most
that many blocks and that the resumed scan reads the same set as an unbudgeted
one. Without a number the code review and its mutation test have nothing to
hold the implementation to.

## What would change the verdict

Part (a) rewritten to the starting-radius rule with the matching scenario
(radius 16 → 16, 32, 64 finds a target at ~40; radius 64 → 64 → 128 → …), the
`wide-search-radius` overlap resolved in the proposal/Out of scope, plus the
non-blocking list above. Parts (b) and (c) need no change for PASS.
