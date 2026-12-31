# Spec review: bot-sight at 0c0226e (re-review of cae95e7 CHANGES NEEDED)

**Verdict: CHANGES NEEDED** — B1 and B2 fixed; the B3 fix bypasses the delta.

**Reviewed rev:** `0c0226e` (`cae95e7..0c0226e`, 1 commit, 7 files, +76/−38)
**Prior review:** `REVIEW-spec-cae95e7.md` (CHANGES NEEDED: B1 body cap, B2 radius, B3 l3 ADDED-only)
**Validation:** `openspec validate bot-sight --strict` valid, rc 0, in a detached worktree at `0c0226e`

## Fixed

- **B1 — fixed.** Task 2.3 (`tasks.md:21`) now says `≤ 8,192 B`, matching the spec
  (`api-http:125,157`; `bot-behaviors:45,77`; `proposal:90`; `design:150,185`).
- **B2 — fixed.** `api-http` states the accepted range once: "the accepted range is
  **1..128** — 64 and 128 are the usual values; an integer above 128 is clamped to
  128 … below 1, a non-integer, or a missing radius is rejected 400"
  (`specs/api-http/spec.md:119-122`). The bot-behaviors scenario was split into
  "A valid radius is walked to its value" (128 → shells 32,64,128; 100 → 32,64,100
  no clamp), "A radius above 128 is clamped" (512), and "A bad radius or origin is
  rejected" (0 / missing / malformed). The two files now agree; no contradiction.
- **N1, N2, N4** of `REVIEW-spec-cae95e7.md` are addressed in the same edit:
  the radius scenario is split into valid/clamped/400 (N1); the design's
  early-stop sentence is gone and replaced by "every shell up to the radius is
  walked" (N2); the response example's `bytes` is now the object shape (N4).

## New blocker

- **B3 (still open, changed form) — the delta no longer carries the B3 fix; the
  live spec was edited in place.** `0c0226e` edits
  `openspec/specs/l3-spec-driven-planning/spec.md` directly (base spec, +21/−6)
  while adding no `MODIFIED Requirements` section to the delta: the l3 delta
  file is still `## ADDED Requirements` only, one requirement, no MODIFIED
  section (`openspec/changes/bot-sight/specs/l3-spec-driven-planning/spec.md:1`).
  - The delta text says "The amended clauses are restated in place in this
    change as `MODIFIED` requirements of the two base requirements they live in"
    (`specs/l3-spec-driven-planning/spec.md:34-40`), and the design/proposal say
    the same ("a MODIFIED restatement (whole) of `Clarify or Refuse Instead of
    Inventing` and of `Plan-Aware Planning Entry Points`", `design.md` /
    `proposal.md` additions in `0c0226e`). Those restatements do not exist in
    the change: there is no MODIFIED section, and the live requirement headings
    are unchanged (24 `### Requirement` before and after).
  - Editing `openspec/specs/` directly in the change commit bypasses the
    archive gate: `openspec archive bot-sight` would later apply the delta (the
    ADDED requirement) on top of a live spec that already says what the delta
    says it will restate, so the "amended" text exists twice — once as a direct
    edit now, once as the ADDED requirement — and never through a MODIFIED
    delta.
  - **Fix:** put the two modified base requirements in
    `openspec/changes/bot-sight/specs/l3-spec-driven-planning/spec.md` under
    `## MODIFIED Requirements` (whole `### Requirement:` blocks as openspec
    requires), revert the direct edit to `openspec/specs/l3-spec-driven-planning/spec.md`
    to its `cae95e7` text, and leave the ADDED requirement describing the sight
    line only. Either restate the requirements in the delta or keep the ADDED-only
    approach with the base scenario qualified in the delta; the current mid-way
    state has the live spec changed without a delta that says so.

## Non-blocking

- N1: the delta's text still points at MODIFIED requirements that do not exist
  until B3 is fixed; reword "restated in place in this change" to match wherever
  the text lands.
- N2: `design.md`'s response example gained `"bytes": {"plain": 312, "mask": 0}` —
  worth a word in the design on what `mask` counts so the implementer does not
  guess (N4's fix, one more field to describe).
- N3: the direct live-spec edit removed "at a small fixed radius" from the clause;
  the `cae95e7` text had it, the new text drops it while the changed sentence
  says the usual radius is 64 or 128 — consistent once B3 is done.

## Verified sound at 0c0226e (unchanged from the cae95e7 review)

- `POST /api/sight` contract: body cap 8,192 B, 200/400/503, partial behaviour,
  top 1..12, radius 1..128 clamp 128; the sight walk on the same nested-ring
  ladder (32-first) and the same bounded wait / handler-await rules.
- Presence bit and per-kind count from the same cube build; no second scan; no
  occupied cell confirmed → kind not listed; unloaded column never absent.
- The planner's `sight r=…` line replaces `near_blocks(r=8)`, kinds-only with one
  nearest position per kind, 8-kind / 600-byte budget, unconditional.
- `openspec validate bot-sight --strict` returns valid, rc 0.

## Recommendation

Fix B3 as above (MODIFIED section in the delta, revert the live-spec edit), then
hand the delta commit for re-review; code can start after that PASS.
