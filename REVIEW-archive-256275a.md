# REVIEW-archive-256275a — spec-diff review of the OpenSpec archive at 256275a

**Verdict: CHANGES NEEDED.**

Row `qitem-20261218165431-c190058f830df275`. Branch `minecraft-wt-deepseek`, base `b24817a`
(= the code reviewed PASS at `613821e`), tip `256275a`. Commits: `19884bb`
(archive wide-search-radius + wide-search-fixes), `256275a` (archive container-registry-ids).
Everything read at a detached worktree of `256275a` (`/tmp/rev-256275a`), removed after the review.

## Verdict summary

- The archive mechanics are clean: `git diff b24817a 256275a -- . ':!openspec'` is empty;
  `openspec/specs` is 104/0 (api-http) and 281/0 (bot-behaviors) — nothing removed;
  `openspec validate --specs --strict` is 16 passed, 0 failed (rc 0); `--all --strict` is
  41 passed, 7 failed (pre-existing no-delta baseline: store-all-ae2-bettercombat,
  v11-rl-planner-tuning, v4-bot-vault, v5-locate-recon, v6-tempad-waypoints,
  v7-player-in-the-network, v8-inventory-menu-directives).
- The three change dirs are fully moved to `openspec/changes/archive/2026-12-18-*` and none
  left in `openspec/changes/`. The archived `specs/` blocks are byte-identical to the live
  requirements they became (archive tree `256275a`). Code at `256275a` is the reviewed
  `b24817a` tree (`WideSearchBehavior.java` blob `b796b3f` both revs).
- **Blockers: three statements in the merged live `bot-behaviors` spec now contradict the
  spec'd behaviour or itself** (findings 1-3). None is a code fact to change — they are the
  text a reader of `openspec/specs/bot-behaviors/spec.md` is now told is the live product.
- One factual correction to the not-archived list (finding 4).
- The builder's asks on the row, answered:
  (1) nothing removed from `openspec/specs` without a delta — **holds**;
  (2) the Escalating Search reconciliation equals the final live behaviour — **does NOT
  hold as text**; the merged text contradicts itself (finding 1) and mis-states the
  supplied-radius ceiling (finding 2); the byte merge is right, the sentence is not;
  (3) the two post-archive tick notes are true — **holds** (`06ba968` REVIEW-9442401.md
  PASS exists, reviewed rev `9442401` exists; `613821e` REVIEW-code-b24817a.md PASS and
  `b24817a` exist; the wide-search-radius stale tasks 4.4/5.1 are left unticked, not
  falsely ticked);
  (4) the not-archived list matches the live spec dependency — **partly holds**:
  `clear-area-exec-time-rewrite` and the two clear-cluster changes are right, the
  `store-in-chest-followups` parenthetical is wrong (finding 4).

## Findings

### 1. Live `Escalating Search` (openspec/specs/bot-behaviors/spec.md:26-28) states two defaults for one field

Line 26 (the live heading sentence, kept from before the change):

> Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 →
> 512 → 1024 blocks. **Default starting radius is 256.**

Line 28 (the merged delta text, next paragraph):

> The default starting radius of 256 belongs to `MineBehavior` … For `WideSearchBehavior` the
> ladder is 32 → 64 → 128 → 256 → 512 → 1024 (`SHELL_RADII`) and its default ceiling is 512
> (`DEFAULT_RADIUS`).

Line 32 then says an omitted radius arrives as `extra.radius` "512" and the first shell is
512. So a reader is told the default starting radius is 256, that 256 belongs to
`MineBehavior`, and that a caller with no radius gets 512 first. This is the same
contradiction the spec round at `c2f4ba8` fixed in the delta (`REVIEW-spec-c2f4ba8.md` §1);
the archive merged the fix into a live paragraph whose first sentence still says it flatly.
The spec-round fix must be carried into line 26, e.g.: "Default starting radius is 256 for
`MineBehavior` (`SEARCH_RADII`); `WideSearchBehavior` starts at the caller-supplied radius
(default ceiling 512)."

### 2. The supplied-radius ceiling sentence contradicts the code and the scenario below it (spec.md:30 vs :62-66, :80-84)

Line 30:

> … thereafter MUST continue escalating through the ladder values strictly greater than it,
> **up to the default ceiling (512)**. … a supplied radius at or above `MAX_RADIUS` (1024)
> starts at `MAX_RADIUS` and has no ladder above it.

`WideSearchBehavior.shellSequence` at `b24817a` (`WideSearchBehavior.java:450-462`):

```java
int ceiling = Math.min(start >= DEFAULT_RADIUS ? start : DEFAULT_RADIUS, MAX_RADIUS);
```

so a supplied radius of 1024 is a single 1024 shell (the Javadoc's own example, `:444`), and
a supplied radius of 768 gives 768 then 1024. Under "up to the default ceiling (512)" a
supplied 768 would be clamped to the 512 ceiling, which the `at or above MAX_RADIUS` clause
in the same paragraph denies. The live scenario "A supplied radius above MAX_RADIUS is
clamped" (`:80-84`: extra.radius 4096 → first shell 1024, "no ladder above it, so the
search stops after that shell") agrees with the code, not with line 30. Reword line 30:
"… up to the ceiling — the default ceiling 512, or the supplied radius itself when it is
above 512, capped at `MAX_RADIUS` (1024)". The same sentence is in the archived
`wide-search-fixes` delta (`openspec/changes/archive/2026-12-18-wide-search-fixes/specs/bot-behaviors/spec.md:8`);
fix both copies, or the archive and live spec disagree.

### 3. `Wide Search Radius` (spec.md:351) says `MineBehavior` `SEARCH_RADII` is "64 → 1024" as its default, with no starting value

Line 351 ends: "The `MineBehavior` default starting radius of 256 (`SEARCH_RADII` 64 → 1024)
is unchanged by this change." Read alone that makes 64 the `MineBehavior` start; the start
is 256 and 64 is the first ladder value (`MineBehavior.SEARCH_RADII`). This is minor
compared with 1-2, but it is the same default sentence the review round asked to be
unambiguous: write "starts at 256; ladder `SEARCH_RADII` 64 → 1024".

### 4. Not-archived list: `store-in-chest-followups` is not blocked by a live requirement

The row says `store-in-chest-followups` "needs container-store-targets-placed-chest
requirement 'CONTAINER_PLACE honours its named position'". At `256275a` that requirement is
not in `openspec/specs` at all: `git grep -F 'CONTAINER_PLACE honours its named position'
256275a -- openspec/specs` returns nothing, and `openspec validate store-in-chest-followups`
prints `Archive would refuse this delta: bot-behaviors MODIFIED failed for header
"### Requirement: CONTAINER_PLACE honours its named position" - not found`. The requirement
exists only as an ADDED delta in the pending `container-store-targets-placed-chest`
(10/20 tasks ticked; its task 5.1 unticked) and as a MODIFIED delta in
`store-in-chest-followups`'s own proposal (`store-in-chest-followups/proposal.md:50-51`,
"the 3a requirement, still pending in `container-store-targets-placed-chest`").

So the not-archived list is right that both must wait, but the parent chain is the reverse
of what the row states: the *first* change to land "CONTAINER_PLACE honours its named
position" in a live spec is `container-store-targets-placed-chest` (ADDED); only after it
archives does `store-in-chest-followups`'s MODIFIED delta have a parent to modify. Say that
in the row's not-archived list (and in whatever is relayed to the lead) — do not relay
"store-in-chest-followups needs a live requirement" as if the requirement were live.

Note: `openspec validate --strict` for both pending changes passes (rc 0) — it does not
check a MODIFIED header against a pending change's ADDED header. This is exactly the
archive-time refusal the row will hit later, so the dependency must be written down now.

## Verified, no finding

- `git diff --numstat b24817a 256275a -- openspec/specs`: `104 0` api-http, `281 0`
  bot-behaviors (pure additions, nothing deleted).
- Archived deltas vs live: `openspec/changes/archive/2026-12-18-wide-search-fixes/specs/`
  and `-wide-search-radius/specs/` content equals the live requirement blocks at `256275a`
  (checked with `diff` of the blocks; only the `## ADDED` headers differ).
- `openspec validate --specs --strict` at `256275a`: 16 passed, 0 failed, rc 0.
- `openspec validate --all --strict`: 41 passed, 7 failed — the seven `✗ change/…` rows are
  the baseline no-delta ones listed above, none introduced by this archive.
- `openspec/specs/*/spec.md` requirement-name duplicates (TransmuteRegistry,
  EnchantmentRegistry, Coordinated Search, Verification) are pre-existing in files this
  archive does not touch (bot-xp-economy, bot-coordination, dashboard).
- Post-archive tick notes: `06ba968` on `origin/reviewer-bot-task-evals-11-30` is
  `REVIEW-9442401: PASS — container-registry-ids code…`, `9442401` exists; `613821e` is
  `REVIEW-code-b24817a: PASS — wide-search-fixes round 3`, `b24817a` exists. The
  wide-search-radius tasks 4.4 and 5.1 are still `[ ]` after the archive.
- The code half is unchanged between the reviewed rev and `256275a`:
  `WideSearchBehavior.java` blob `b796b3f…` at both `b24817a` and `256275a`.

## Not done / out of scope

- No code was run: the diff is openspec-only (`git diff b24817a 256275a -- . ':!openspec'`
  is empty), so no suite run applies. The earlier code PASS at `613821e` stands for
  `b24817a`; `256275a` adds only archive moves and the live-spec additions reviewed here.
- `/tmp/rev-256275a` was created for this review and removed at the end; `/tmp/rev-32cb2ed`
  predates this turn and was left alone.
