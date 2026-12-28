# Review: world-query-coarse-to-fine run 12 spec delta, round 3

## Verdict

**PASS** at `a9552fe` — the run-12 spec delta for `world-query-coarse-to-fine`
is ready for the builder to start code work (tasks 11.1 onward).

One non-blocking wording note (N1) remains; nothing blocks.

## Commit

- Reviewed rev: `a9552fe569a79d6ff9ad7ccc3dcc1d62303fa696` (`minecraft-wt-deepseek`, origin/minecraft-wt-deepseek = a9552fe).
- Delta over the round-2 rev `8897608`: 1 commit, 1 file, +4/−2 —
  `openspec/changes/world-query-coarse-to-fine/specs/bot-behaviors/spec.md` only.
- Whole run-12 delta: `2782328..a9552fe` — `design.md`, `specs/bot-behaviors/spec.md`, `tasks.md`.
- Round-2 verdict: `REVIEW-spec-8897608.md` (commit `13f6a4c`) — CHANGES NEEDED on S1.

## Verified sound at a9552fe

- **S1 fixed.** `spec.md:765-768` now reads "Each phase SHALL receive what
  the previous phases left of the shared budget — except the build slice,
  which when cubes are queued receives its reserved 0.75 ms slice as stated
  below — and a phase that starts with no budget left SHALL NOT run". The
  clause and the reservation sentence (`:768-774`) agree: the drain is
  limited to `TICK_BUDGET_MS − BUILD_RESERVE_MS` (0.75 ms) when cubes are
  queued, the unused part of the slice returns to the drain, and with nothing
  queued the drain keeps the whole budget. The scenario (`:782-793`) states
  the same rule. The stale clause does not survive elsewhere: the only other
  "what is left" matches are the amended scenario (`:787`) and design
  `:1133` (about the fine task cursor, not the budget split).
- **`openspec validate world-query-coarse-to-fine --strict`**: valid,
  rc 0, run in a detached worktree at `a9552fe`.
- **Rest of the delta unchanged** from the round-2 review, where it was
  checked: the run-11 "one 1024-cell task per shell" text and scenario are
  amended to nearest-first small batches capped at `MAX_BATCH_POSITIONS =
  4096` with early exit (requirement, scenario, run-8 requirement and
  scenario); the run-12 requirements (nearest-first order with early exit at
  strict reach, read-capped tasks, build slice reserved, first build warmed
  up, `warmup_ms` in the accounting line) read as stated; the supersede
  pointers sit in design §12d.2, §12f.2, R-12f.4 and tasks 10.1/10.5; the
  `xs.length` wording nit is taken.
- **Line cites** used in the round-2 review still resolve at `a9552fe`
  (`spec.md:764-774` requirement, `:782-793` scenario).

## Evidence at a9552fe

- `git diff 8897608..a9552fe` — the +4/−2 above.
- `openspec validate world-query-coarse-to-fine --strict` in
  `/tmp/rev-a9552fe-spec` (detached at `a9552fe`) — "valid", rc 0.
- Grep of the change file and `design.md` at `a9552fe` for the old wording —
  the two matches above.

## Non-blocking notes

- **N1 (wording).** `spec.md:764-768` now packs the general rule, the
  build-slice exception and the no-budget clause into one sentence; a reader
  can still parse "each phase receives what the previous phases left — except
  the build slice". It is unambiguous when read with `:768-774`, so this is
  a style note only. No change required.
- **N2 / N3 (from round 2, unchanged).** The tick phase order including the
  second fine-drain slice is stated only in design §12g.3 and task 11.5; the
  starvation-warning wording says `pending > 0` where the design says
  "pending > 0 at the last tick". Both are acceptable for the builder to
  implement against.

## Recommendation

PASS. The builder can start code work on tasks 11.1 onward. Send the reviewed
sha `a9552fe` to the lead for the run-12 code round.
