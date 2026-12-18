# Spec-diff re-review: option-A archive + requirement moves + prompt-example-defaults (b24817a..be3355f)

**Verdict: CHANGES NEEDED** — one blocker, a left-behind stale sentence in the two
archived wide-search deltas (round-1 blocker 1's fix was not mirrored there), plus a
donor-change task row that still names the moved requirement as its own.

Reviewed rev `be3355f` "openspec: move two live requirements to the changes that
shipped them, archive four changes, add prompt-example-defaults backlog", branch
`minecraft-wt-deepseek`, base `b24817a`. Three commits in range:
`8fdb7bd` (wording fixes for round-1 blockers 1-3), `9a1de6d` (g2 inventory delta,
separate row 6f3ddea5), `be3355f` (the moves + four archives + new backlog change).
Diff `b24817a..be3355f` touches only `openspec/`; no code paths.

## (1) Round-1 blockers 1-3 — fixed in the live spec, NOT in the archived deltas (blocker)

The live `openspec/specs/bot-behaviors/spec.md` at `8fdb7bd` is right:
- `:26` drops the flat "Default starting radius is 256." (grep count 0).
- `:28` attributes 256 to `MineBehavior` and gives `WideSearchBehavior` its own
  ladder (`SHELL_RADII` 32 → 64 → 128 → 256 → 512 → 1024, default ceiling 512).
- `:30` ceiling is per-case: "the default 512, or the supplied radius itself when
  above 512, capped at `MAX_RADIUS` (1024)" — matches `WideSearchBehavior.shellSequence`.
- `:351` says the `MineBehavior` default starting radius of 256 starts at 256,
  ladder 64 → 1024 — the inverted reading is gone.

But `8fdb7bd` mirrored only the supplied-radius sentence into the two archived
deltas. Both `openspec/changes/archive/2026-12-18-wide-search-fixes/specs/bot-behaviors/spec.md:4`
and `.../2026-12-18-wide-search-radius/specs/bot-behaviors/spec.md:4` still read:

    Behaviors that search for blocks MUST use escalating search radii: 32 → 64 → 128 → 256 → 512 → 1024 blocks. Default starting radius is 256.

That is the exact sentence round-1 blocker 1 was raised against, and it sits in the
archived snapshot that a reader opens to see what the change said. It is now the
only place in the tree that still states the two-defaults contradiction. Fix: drop
" Default starting radius is 256." from both archived delta blocks, so each matches
the live requirement it became (the rest of each block already carries the fixed
per-behaviour paragraphs). Low risk, text only.

## (2) Moved requirements — the move itself is correct

- `Clarify or Refuse Instead of Inventing` (l3-spec-driven-planning): present exactly
  once in the live spec (`grep -c` = 1), 28,796 chars; byte-identical to the
  archived `clear-area-exec-time-rewrite` delta block (python compare True). Its
  35 scenarios came with it; the live requirement count in the file grew 0→1.
- `CONTAINER_PLACE honours its named position` (bot-behaviors): present exactly once
  in live (`:651`), 6,600 chars; byte-identical to the
  `archive/2026-12-18-store-in-chest-followups` delta's ADDED block. No other
  CONTAINER_PLACE requirement exists in the live spec.
- Donors stay valid: `bounded-interpretation-of-vague-orders` now has no `specs/`,
  `skip_specs: true`, `validate --strict` "is valid"; `container-store-targets-placed-chest`
  keeps its six other requirements, "is valid".
- Nothing removed from `openspec/specs` without a delta: the bot-behaviors live
  requirement name set grew 23 → 33 (`removed: []`); l3-spec-driven-planning only
  grew (verified by `git diff --stat` on the 2026-12-18 archive commit).
- The move is honest: the live spec now carries each behaviour under the change
  that shipped it (clear-area for the clarify rule; store-in-chest-followups for the
  named place), and the archived changes' tasks record the move.

## (3) prompt-example-defaults and the moved task 1.7

- `prompt-example-defaults` validates with `skip_specs: true`, 26-line proposal +
  15-line tasks, no delta, nothing ticked: "Backlog: not started; no code, no trial
  yet". True at this rev.
- Task 1.7 in both archived changes says it moved to `prompt-example-defaults`
  and stays unticked; its 1.8 notes the bounded requirement moved to clear-area's
  delta and that the change was archived 2026-12-18 after its predecessor.
- The claim "task 1.7 changes no spec'd requirement" holds: the prompt example's
  `"height": 4` is not spec'd; the default-3 path is the code rule already spec'd
  in `_rewrite_clear_area`'s requirement.

## (4) Donor task row left naming the moved requirement (minor, non-blocking)

`openspec/changes/container-store-targets-placed-chest/tasks.md:5.1` still reads
`bot-behaviors` ADDED "CONTAINER_PLACE honours its named position" — that
requirement was moved out of this change's delta in `be3355f` and is not in its
delta any more (it stays as task work for this change, per the lead's direction:
the behaviour is live and owned by the archived change, the remaining work
stays). Reword 5.1 to point at the archived requirement, so the donor task does not
claim a delta it no longer carries. Purely cosmetic for the validator.

## (5) Validation at be3355f

- `openspec validate --specs --strict`: 16 passed, 0 failed.
- `openspec validate --all --strict`: 38 passed, 7 failed = the same pre-existing
  baseline (store-all-ae2-bettercombat, v11-rl-planner-tuning, v4-bot-vault,
  v5-locate-recon, v6-tempad-waypoints, v7-player-in-the-network,
  v8-inventory-menu-directives).
- `bounded-interpretation-of-vague-orders`, `container-store-targets-placed-chest`,
  `prompt-example-defaults`: each "is valid" with `--strict`.

## Verified at the rev

- Workspace `/tmp/rev-be3355f` (detached at be3355f), removed after the review.
- Both `wide-search-*` archived delta blocks compared against the live block: the
  only difference in the MODIFIED header line is the stale "Default starting
  radius is 256." sentence (blocker, §1); the supplied-radius sentence matches.
- No test suite run: spec-only diff, `openspec` files only.
