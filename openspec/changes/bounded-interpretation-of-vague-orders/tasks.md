# Tasks

## 1. Spec first
- [x] 1.1 Proposal + delta: `l3-spec-driven-planning` MODIFIED "Clarify or Refuse Instead of Inventing" (bounded interpretation of an undelineable place; all live scenarios carried).
- [x] 1.2 `openspec validate bounded-interpretation-of-vague-orders --strict` passes.

> 2026-12-18: the delta (`Clarify or Refuse Instead of Inventing`) moved into
> `clear-area-exec-time-rewrite`'s delta and archived with it (live on prod
> b24817a). This change is now `skip_specs: true` and stays open for the tasks
> below.

## 2. Prompt rule
- [ ] 2.1 In the plan prompt (`l3_planner.py`), extend the answerable-order rule: a place the bot cannot delineate is read as a bounded neighbourhood of its own position, with the radius stated to the player. General wording only.
- [ ] 2.2 Confirm by grep that the rendered prompt contains no eval task name, no `task_suite.py` order text, and no `island`. Record the command and its output in the tick.
- [ ] 2.3 Keep the boundaries: indeterminate subject still clarifies, impossible still refuses.

## 3. Tests
- [ ] 3.1 A prompt test asserts the rendered plan prompt carries the place-bounded rule and none of the forbidden strings.
- [ ] 3.2 A planner test drives an order naming an undelineable place with a determinate subject and asserts no clarify; a mutant that removes the new rule reddens it.
- [ ] 3.3 A control test asserts a genuinely indeterminate order still clarifies, so the new rule did not become a blanket no-clarify.

## 4. Close out
- [ ] 4.1 Run the affected suites locally, bounded (`nice -n 19`, `ulimit -v 4194304`), and record the counts.
- [ ] 4.2 Reviewer PASS against this spec.
- [ ] 4.3 Note on row `qitem-20261209045052-f82d8ac1ae898038`.

## 5. M1s: promote a structured default reading (2026-12-10, lead pick M1 structured)
- [ ] 5.1 Delta: the clarify object gains an optional `default_reading: {what, bound}`; the seam promotes it once; refuse and no-default clarifies unchanged; terrain summary logged once per call; the no-default class documented as unfixed by design.
- [ ] 5.2 Prompt: the clarify example shows filling `default_reading` when a safe finite reading exists and leaving it out when none does. General wording only; no order text.
- [ ] 5.3 `PlanClarification` carries `default_reading` (validated: both non-empty strings, else absent).
- [ ] 5.4 Orchestrator: at the decline seam, clarify + present reading -> one re-call with the reading as the stated premise; subtasks run and the choice is said in chat; else today's failed-plan path unchanged.
- [ ] 5.5 No mechanism parses/matches the reason text to recover a reading.
- [ ] 5.6 One info log line per plan call reporting the local terrain summary (or that it was unavailable).
- [ ] 5.7 Mutants: (a) drop the promotion -> an r17o1-shaped clarify with a default reading fails again; (b) ignore the field -> red; (c) a refuse carrying the field must still fail; (d) a clarify without the field must still ask.
- [ ] 5.8 Affected suites locally, bounded; record counts. Reviewer PASS.

## 6. R19: synthesise a promoted area reading into a volume clear (2026-12-11)
- [x] 6.1 Delta: a `default_reading` may carry `bound_kind`; only `clear_area` becomes a volume clear; caps `size<=16`, `height<=8` in code; anchored at the bot's feet cell, upward only; no regex on the bound text.
- [x] 6.2 `_apply_clear_area` rewrites single-block digs into one `BUILD target clear` at the clamped extent, reusing the existing whole-volume verification.
- [x] 6.3 Tests: the r18o4 shaped promotion, the feet-anchored upward-only volume, the clamp, the non-clear reading, the unreadable position, and the mod's real `{x,y,z}` position shape.
- [x] 6.4 Mutant: drop the synthesis -> the r18o4 single-block `MINE` shape returns.
- [x] 6.5 Trial r19 o1 x5 on `eval-ddcb07c` (`b658ea01`): 2/5. `bound_kind` emitted 0/5, `synthesised` 0/5. The chat say fired 1,1,1,1,2 times. Reported on the row.

## 7. R20: make `bound_kind` a required closed set (2026-12-11, lead ruling (a))
- [x] 7.1 Delta: `bound_kind` is REQUIRED on a filled `default_reading`, from the closed set `clear_area`, `build_here`, `gather`, `go_to`, `other`; missing or unknown normalises to `other` with the raw value kept and one log line naming it; the spec states the set is enforced by the PROMPT, not by decoding, and says why.
- [x] 7.2 Fix the live prompt: the clarify example in `_PLAN_SYSTEM_PROMPT` gains `bound_kind` and the closed set. **This is the r19 root cause** — the schema example r19 relied on lived in `_PLAN_SCRIPT_SECTION`, which is substituted ONLY when a bot is offered a script, so the eval bots that mattered were never told the field existed.
- [x] 7.3 `BOUND_KINDS` is the single definition; `_clean_default_reading` normalises to `other` rather than rejecting, and always carries `raw_bound_kind` so the log can name what the model actually said.
- [x] 7.4 `_apply_clear_area` logs the raw value on the non-clear path and logs a distinct line when `clear_area` found no dig to rewrite, so a quiet zero cannot read as "never fired".
- [x] 7.5 Tests: every closed-set value survives; an invented value becomes `other` and keeps the raw; a non-string kind becomes `other`; size/height ride only with `clear_area`; both prompt renders carry the field and the whole set; no eval wording in either render.
- [x] 7.6 Mutants, both verified applied before being read: (a) drop the closed set and the REQUIRED paragraph from the prompt -> the two prompt tests redden; (b) drop the enum in the normaliser -> the closed-set test and the end-to-end promotion test redden, i.e. the clear never fires.
- [x] 7.7 N3 sentence in the same rev: `_apply_order_volume` precedence over a synthesised box, and why the two passes do not overlap (`:1341` promotion time vs `:893` dispatch).
- [ ] 7.8 o1 x5 on the lead's next build, same report fields. This is o1's LAST mechanism round.
