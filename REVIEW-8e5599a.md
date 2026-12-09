# Review — trailing-IDLE strip (d709bb1) + quartz line (62e2df7) — tip 8e5599a

**Verdict: PASS on substance.** Both items verified at the bytes; both revs are
ancestors of the tip (checked with `git merge-base --is-ancestor`), so they ship
in one image as the row requires. `openspec validate slow-task-stalls-close-honestly
--strict` valid, rc=0.

Tree: `~/minecraft-wt-deepseek/neoforge-ai-player` (holds the revs).

## ITEM 1 — d709bb1: strip a trailing IDLE after real work

### The fix
`plan_orchestrator.py:871` adds a mixed-step strip immediately after the
IDLE-only guard. Order is right: the all-IDLE guard (`:848`) returns before the
strip, and the strip's own `not all(... ` condition excludes all-IDLE anyway, so
the new code can only ever see a mixed step. Trailing IDLEs are popped; the
work directives still dispatch; the step is still evaluated.

### Spec vs code
The delta adds three scenarios. (a) [CHANNEL, IDLE] closes when work completed —
met. (c) IDLE-only unchanged — met, untouched by an early return above. A
mid-list IDLE is not dropped — met, the strip only pops from the tail.

Scenario (b) is worded "THEN the trailing-IDLE rule does not apply", which read
literally asks for a *conditional* rule. The code strips unconditionally and
detects failure afterwards. **The observable the scenario actually demands still
holds** — the step fails on the work's error, is not completed, and must not
close on an IDLE that was never dispatched — and test 9b asserts exactly that.
So this is loose spec wording, not a code/spec divergence. Worth tightening the
scenario text when the change archives; not a blocker.

### My mutants (real rcs, scratch /tmp/rr-idle)

| Mutant | Change | rc | Result |
|---|---|---|---|
| never strip | guard at `:871` `-> if False and ...` | 1 | `FAILED (4 check(s))` |
| strip any IDLE anywhere | tail `while/pop` replaced by a filter over all directives | 1 | `FAILED (1 check(s))` — and it reddens **9e**, the mid-list check: `dispatched=['MINE','CHANNEL']` |
| compute but not apply | `directives = stripped` `-> pass` | 1 | `FAILED (4 check(s))` |
| control | clean | 0 | `ALL PASS` (dispatch), `OK` (stall 18) |

All three reproduce the builder's stated counts, and each reddens the checks it
should. The anywhere-strip mutant reddening *only* 9e is the right narrowness:
it proves 9e is what pins "trailing only".

### The recorded equivalent-mutant — overstated
The row says bypassing the IDLE-only guard "leaves an all-IDLE step closing
through the existing no-directives path with the same observable outcome, so no
test separates them." **That is true only for the no-announce variant, and
overstates as written.** The all-IDLE guard also fires the announce
(`_say_if_announce`), and the announce is observable: several existing tests
assert `chat == [...]` and redden when the guard is bypassed (I measured 10
check failures on a broad bypass, including "the bot said the announcement —
chat=[]"). The paths are distinguishable wherever the step has announce text —
which is precisely the case the original 900 s stall came from.

Substance is unaffected: the shipped behaviour is correct for all three spec
scenarios, and the guard path is the one that runs. The correction is to the
*coverage note*, which should say the equivalence holds only for a no-announce
all-IDLE step, not that no test separates the two paths.

## ITEM 2 — 62e2df7: quartz is the counter-example

Removes quartz from the "ordinary materials gathered in the current dimension"
list (now stone, wood, iron) and names nether quartz as the thing that DOES
justify a cross-dimension trip. Correct on the world facts — nether quartz
exists only in the Nether — and consistent with the same file's existing lore
(`l3_planner.py:640-643`: build quartz from `minecraft:quartz_block`, acquire by
mining nether quartz ore). Under the dimension guard reviewed earlier, the old
text would have had a *correct* quartz TELEPORT dropped. Fixed.

## Not re-run here

No live-server run; this was verified in-process against the real `_step` and
the real predicate. The mod-side dispatch is unchanged.

## Bottom line

Both items are sound and ship together at 8e5599a. One coverage note in the row
overstates an equivalent mutant (see above) — correct it when recording, it does
not change the verdict. One spec sentence should be tightened at archive time.
