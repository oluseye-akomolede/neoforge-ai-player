# Review: d9fe867 — store-in-chest-followups round 2 spec re-review

Verdict: **PASS**

Re-review of `d9fe867` against my CHANGES NEEDED on `0067095` (`33849b2`).
Scope: `openspec/changes/store-in-chest-followups/{proposal.md,tasks.md,specs/bot-behaviors/spec.md}`
only — three files, no code, no `pod-template.yaml`. `openspec validate store-in-chest-followups --strict`
rc=0, "Change 'store-in-chest-followups' is valid".

## Blockers from 0067095 — both closed

**B1 — the new requirement contradicted a pending requirement, delta didn't say so. CLOSED.**
The round-2 delta is no longer an ADDED requirement beside the 3a one. It is a
`## MODIFIED Requirements` section whose header is exactly
`### Requirement: CONTAINER_PLACE honours its named position` — the name of the still-pending
3a requirement in `openspec/changes/container-store-targets-placed-chest/specs/bot-behaviors/spec.md:5`.
The not-air clause also carries the explicit supersede sentence at
`store-in-chest-followups/specs/bot-behaviors/spec.md:89-90`: "This clause supersedes the
out-of-reach half of the earlier 'not air, or out of reach -> fail' rule." Both remedies I asked
for are present. The MODIFIED body is a full replacement of the 3a requirement; I diffed it
sentence by sentence against the 3a body and the only clause dropped is the one the supersede
sentence names (the out-of-reach half of the not-placeable rule). The 3a fallback prohibition
(`:115`), the all-or-none clause, the no-coordinates clause and the setBlock-evidence clause all
survive in the rewrite. Scenario count grew 5 -> 8 (the three walk/no-path/in-reach scenarios are
added).

**B2 — "the behaviour's existing budget" had no referent. CLOSED.**
The text now names the budget as a new `MAX_WALK_TICKS` constant on `ContainerPlaceBehavior`,
sized like `GotoBehavior.MAX_TICKS = 600` (`GotoBehavior.java:37`), and says outright that
`ContainerPlaceBehavior` has no overall tick budget today (only `CHANNEL_TICKS = 5` at `:26`) and
that the siblings differ (`BrewBehavior.MAX_WAIT_TICKS = 500` at `:63`, agent
`DIRECTIVE_MAX_SECONDS = 900` at `agent.py:3049`). No "existing budget" wording remains anywhere
in the change (grep for it returns nothing). The spec lines it cites resolve at this rev:
`ContainerPlaceBehavior.java:26` CHANNEL_TICKS, `:28` MAX_PLACE_REACH, `:54` the inReach
comparison, `:172` the out-of-reach failure; `GotoBehavior.java:37`; `BrewBehavior.java:63`;
`agent.py:3049`.

## Non-blocking items from 0067095 — resolved or accepted

- "~28 blocks" -> now "36.3 blocks from `1,118,0` by straight line (dx 27.6, dy 15, dz 18.2)"
  (proposal.md:45), matching the end_state `28.6,133.0,18.2`.
- `MAX_PLACE_REACH = 5.0` cited at `:28`, comparison at `:54` (proposal.md:42-43).
- `pod-template.yaml` no longer rides in this rev (diff is three openspec files).
- `GotoBehavior` has no `moveToward` helper — text now says so and names the inline
  `player.move(MoverType.SELF, ...)` + `GoToAction.shouldJump` (verified: moveToward appears in
  Brew/Craft/WideSearch, not GotoBehavior).
- "fails without walking in circles" -> replaced with the observable "stops after the path
  attempt reports no path (no repeated move steps after that)".

## Evaluator INFO is expected, not a defect

`openspec validate` prints an INFO: "Archive would refuse this delta: bot-behaviors MODIFIED
failed for header … not found". That is because the requirement is named in the still-unarchived
3a change, not yet in the live `openspec/specs/bot-behaviors/spec.md`. The same INFO is printed
for `clear-volume-and-remembered-area-targeting` (which MODIFIES a requirement living in the
unarchived `worked-area-memory` change) and that change validates valid. Archive order fixes it
once 3a archives; it is not specific to this rev and `validate --strict` is rc=0.

## NOT ESTABLISHED

No trial, jar or image on `d9fe867`; this is a spec-only re-review with no code change. The walk
behaviour (`MAX_WALK_TICKS`, the lazy loop by the "equivalent non-empty iteration" wording) is
unimplemented and unmeasured — it is task 4.2 in `tasks.md`.
