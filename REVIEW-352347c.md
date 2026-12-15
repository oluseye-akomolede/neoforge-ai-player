# Review: clear-area-exec-time-rewrite at 352347c (spec re-review)

**Verdict: PASS**

Re-review of the spec-only change at `352347c` on `minecraft-wt-deepseek`, scoring the
delta against the `REVIEW-6b9c297.md` CHANGES NEEDED. Delta vs `6b9c297`: one file,
`openspec/changes/clear-area-exec-time-rewrite/specs/l3-spec-driven-planning/spec.md`,
+28/-12. No code, no trial, no pod, no pin/bucket/image.

## Blockers from 6b9c297 — both closed

### B1 — anchor origin contradiction (CLOSED)

At `352347c` the requirement now carries one origin only: "read at exec time".

- Anchor bullet `spec.md:306-308`: "The volume MUST be anchored at the bot's own
  position read at exec time (when the rewrite runs in `_step`, not at promotion)".
- Unreadable-position bullet `:314-316`: "When the bot's position cannot be read at
  exec time, the exec-time rewrite SHALL NOT synthesise a clear and the directives
  SHALL take today's path unchanged."
- Premise paragraph `:251-253`: "neither the promotion nor the exec path needs a new
  call signature".
- Exec-time bullet `:321-329`: the rewrite "MUST be applied where the supplied
  directives exist: in `_step` ... It MUST NOT run at promotion time".
- Scenario `:416-423`: "at promotion time the subtasks carried no directive and no
  rewrite ran there; the rewrite ran in `_step` over the directive the exec call
  returned".

Residue sweep at the rev: `grep -n "read at promotion\|promotion SHALL NOT
synthesise\|marked \[changed by"` returns nothing; every remaining "promotion"
line is the negated statement ("not at promotion", "no rewrite ran there", "the
promotion is ONE additional call") or names the `plan.meta` key the promotion
stores. No sentence still asserts the old promotion-time anchor.

### B2 — header marker claim and stale cites (CLOSED)

- Header `:3-17` no longer claims `[changed by ...]` inline markers; it enumerates
  the changed sentences for diffing against the parent body.
- `_apply_order_volume` cite `:1811` -> `:2073`: `def _apply_order_volume` is at
  `agent/plan_orchestrator.py:2073` at the rev (read).
- whole-box verification cite `:1741-1755` -> `:2110-2139`: `_derive_build_criteria`
  at `:2110`; the air-clause loop is `:2127-2140` with `range(y, y+max(height,0))`
  at `:2138` (read).
- The `:1687` cite for `_apply_order_volume` is gone; the old-cite grep over the
  whole change directory (`:1811`, `:1741`, `:1755`, `:1687`) returns nothing.

## Restatement integrity

Mechanical diff of the parent `bounded-interpretation-of-vague-orders` requirement
body (`:5-$`, 451 lines) against the rev body (`:18-$`): the only differences are the
intended edits (header block, anchor/unreadable bullets, new exec-time bullet,
order-volume precedence paragraph, the new scenarios, and the scenario wording that
moved to exec time). Nothing pre-existing was dropped. The live spec carries
"Clarify or Refuse Instead of Inventing" at `openspec/specs/l3-spec-driven-planning/spec.md:518`
without the clear-area sections, so the MODIFIED restatement is against a pending
requirement as before (INFO: archive `bounded-interpretation-of-vague-orders` first).

## Checks

- `openspec validate clear-area-exec-time-rewrite --strict` at the rev: valid, rc=0.
- Diff `6b9c297..352347c`: 1 file, +28/-12, all under the change directory.
- `git log --oneline -3 352347c`: `352347c` -> `6b9c297` -> `6e162bc` (parent is the
  reviewed rev, as the row says).

## Non-blocking (for the implementation rev)

- "the directive is repaired and grounded" / "before `_repair_directive` and
  `_apply_order_volume`" names call order in `_step`; the code does not exist yet
  (task 2 unchecked), so this is a spec-side ordering constraint to honour when
  `_step` is written, not a defect today.
- The header's changed-sentence list is a summary; the authoritative diff is the
  parent-vs-restatement diff above (checked, no loss).

## Not established

No code, no trial, no test run: this is a spec-only rev and nothing in it can be
executed. The clear-area rewrite and the default height remain unimplemented
(task 2 unchecked in `tasks.md`).
