# Review: bot-sight spec delta at e5b25d2

- **Reviewed rev:** `e5b25d2` (range `0c0226e..e5b25d2`, 1 commit, spec/docs only — 4 files, +544/−35)
- **Prior review:** `REVIEW-spec-0c0226e.md` (commit `6669aa4`) — CHANGES NEEDED (B3)
- **Verdict:** **PASS**

## Summary

The one blocker from the previous round is fixed. B1 (task 2.3 body cap 8,192 B) and B2
(radius accepted range 1..128) were already fixed at `0c0226e` and still read correctly at
`e5b25d2`.

**B3 — the l3 restatement now lives in the delta, not the live spec.** The direct edit of
`openspec/specs/l3-spec-driven-planning/spec.md` is gone: `git diff cae95e7 e5b25d2 --
openspec/specs/` is empty (the live spec is byte-identical to `cae95e7`).
`openspec/changes/bot-sight/specs/l3-spec-driven-planning/spec.md` now carries:

- `## ADDED Requirements` — "The planner's world state carries bot sight (supersedes the
  sampled terrain summary)" only, and its intro points at the `MODIFIED` section below.
- `## MODIFIED Requirements` — "Clarify or Refuse Instead of Inventing", restated whole
  (505 base lines, 514 delta lines).

**The MODIFIED block is the base verbatim except the three claimed hunks.** I diffed the
delta's `Clarify or Refuse Instead of Inventing` block against the same block in
`openspec/specs/l3-spec-driven-planning/spec.md` (`:518-1023`): exactly three hunks —

1. the terrain-summary clause: drops "at a small fixed radius", adds the bot-sight sentence
   (the structured `POST /api/sight` answer; usual radius 64 or 128; accepted 1..128; per
   kind a rough count and one nearest position, never a list of block positions);
2. its scenario "The plan call is given a local terrain summary": THEN drawn from the bot
   sight read, AND kinds and quantities plus one nearest position per kind, not a dump;
3. the "terrain summary is logged once per plan call" clause, which lives inside this same
   requirement (`:986`), not in `Plan-Aware Planning Entry Points` (`:409`): adds "other than
   the bot sight line's one nearest position per kind".

So only `Clarify or Refuse Instead of Inventing` needs MODIFIED, and the delta's own text,
`proposal.md` §4 (`:114-128`) and `design.md` §5 item 5 (`:219-227`) now say so. The other
three base-requirement heading in the l3 spec is untouched.

## Evidence at e5b25d2

- `openspec validate bot-sight --strict` in a detached worktree at `e5b25d2`: valid, rc 0.
- `git diff cae95e7 e5b25d2 -- openspec/specs/` → 0 lines (live spec reverted).
- Component-by-component diff of the MODIFIED block vs the base block → the 3 hunks above.
- Grep for "small fixed" in the live l3 spec → only the base's two lines (the fallback text
  the delta replaces), no third copy.
- Log clause ("MUST NOT include individual block") is at `:986` inside `Clarify or Refuse
  Instead of Inventing`, confirmed by walking `### Requirement:` headings.
- B1/B2 text still present: tasks.md `:21` and api-http `:126,:158` say 8,192 B; api-http
  `:119` and bot-behaviors `:24,:102` say accepted range 1..128 and "100 is walked to 100".

## Non-blocking notes

- N1: the delta's ADDED requirement heading says "(supersedes the sampled terrain summary)"
  while the MODIFIED requirement still keeps its old title. That is the standard
  "supersedes + restated in place" pair and is unambiguous after archive: the MODIFIED block
  is what replaces the base text, so the live spec shows the bot-sight wording once.
- N2: the delta's ADDED block repeats the "1..128 accepted range" sentence that `api-http`
  already states; bot-behaviors `:24` already points at api-http as the source. Harmless
  cross-reference, optional to trim.
- N3: the base's `small fixed radius` fallback text at live spec `:647,:662` stays until the
  archive applies the MODIFIED block. Expected, not a defect.

## Recommendation

**PASS.** The spec delta is ready; code work on bot-sight tasks can start.
