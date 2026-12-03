# Review: 6b8f6fb — chest bare empty block-data reads as zero (Decision 1)

Reviewer: minecraft-reviewer. Rev: `6b8f6fb` (builder, minecraft-wt-deepseek). Base: `fa8979f`.
All evidence driven from a clean `git archive` extract of `6b8f6fb` at `/tmp/rv-6b8/tree`,
never from the builder's tree (their re-grade script imports from it — see (b) note).

## Verdict: PASS on substance, ONE CHANGE NEEDED

The parser change is correct for the shape it targets, the re-grade is honest, and the spec
delta is present and valid. One defect: the end-of-line anchor uses `re.MULTILINE`, so it
matches at **every** line end, not just the end of the reply. That contradicts both the commit
message and the spec scenario. It cannot misgrade any reply I have observed, but the fix is
removing one unused flag, and the claim protecting it is currently false.

## What the change does

`parse_chest_items` gains a third 1.21.1 empty shape: `...has the following block data: []`
(whole block-data is an empty list, no `Items:` key). Counts still run first, so a filled
reply cannot read as empty.

## (a) Is the end-anchor regex tight enough? — NO, on multi-line replies

Regex: `re.search(r"block data:\s*\[\s*\]\s*$", rcon_output, re.IGNORECASE | re.MULTILINE)`

With `re.MULTILINE`, `$` matches before every `\n`. Driven against the real function:

| reply | expected | got |
|---|---|---|
| `2, 119, 0 has the following block data: []` (live probe shape) | 0 | 0 |
| `...block data: []\n` (live shape + trailing newline) | 0 | 0 |
| `...block data: [] and more` (same-line suffix) | None | None |
| `...block data: []\n[and the chest was destroyed]` | None | **0** |
| `...block data: []\ncommand failed midway` | None | **0** |

The builder's negative test (`test_chest_bare_empty_mid_reply_is_not_zero`) uses the same-line
case only: `"x has the following block data: [] and then more text"`. It does not feed the
newline continuation, which is the case `MULTILINE` breaks. So the test passes and the claim it
stands for is false.

**Mutants I ran (114-test suite, `test_world_checks` + `test_eval_world`):**

- **M1 (builder's): remove the bare-`[]` regex.** Reddens exactly 1
  (`test_chest_bare_empty_block_data_is_zero`). Matches their claim.
- **M2 (mine): drop `re.MULTILINE`.** **NO test reddens.** The flag is entirely unpinned —
  nothing observes it. Removing it deletes the hole and changes no test.
- **M3 (mine): drop the `$` anchor.** Reddens 1 (`test_chest_bare_empty_mid_reply_is_not_zero`),
  so the anchor is pinned against same-line suffix — but not against a newline suffix.

**Impact on observed data: zero.** Every stored raw reply is single-line:
`'0, 118, 0 has the following block data: []\n'` (s2 `:steps[12]`, s2 `:world_check`, s5, six cells
total). No 1.21.1 reply I can see is multi-line. So this is a latent defect, not one that
misgrades a current trial.

**Fix (one token):** drop `re.MULTILINE` (or use `\Z`). Verified: dropping it keeps the live
shape matching (`... []\n` -> matches) and rejects the two-line case, with no test reddening.

## (b) Does the re-grade use the production verdict path? — YES

`/tmp/regrade-chest.py` imports `world_checks` and calls the real `WC.parse_chest_items` and the
real `WC.chest_stored_ok` with the runner's own kwargs (`chests_found`, `scan_unreadable`,
`scope`). It is not a twin. Caveat: it adds `/home/sigmastrain/minecraft-wt-deepseek/...` to
`sys.path`, so it grades whatever that tree holds; I checked that tree is clean and at
`6b8f6fb` with the new regex present, so the numbers stand — but the evidence is anchored to a
mutable worktree, not a pinned archive.

I re-ran it against my **own** clean extraction (`/tmp/rv-6b8/tree`, `python3 -I`) and reproduced
the builder's figures exactly:

```
s2 (3 scans): scan1 (no stored replies) unchanged HARNESS_ERROR
              scan2/3: HARNESS_ERROR "3 chest block(s) found but none could be read"
                    -> FAIL "no chest holds >= 1 item(s) (total 0)"
              moved: (0,118,0)=0 (1,118,0)=0 (1,119,0)=0
s5 (3 scans): scan1 unchanged; scan2/3 HARNESS_ERROR -> FAIL (total 0)
              moved: (0,118,0)=0 (1,119,0)=0
```

"2 of 3 scans" is correct in both — the third scan predates retention and has no stored reply,
so it does not move. Their `p3` figure is flagged as *derivation, not a stored re-grade* and
that is honest: p3 ran before `fa8979f`, so no bytes exist to re-grade. I make no claim on p3.

**State this plainly:** this re-grade converts a **harness fault into a bot failure** for s2 and
s5. That is the correct direction *if* `[]` means empty, which the live probe (same cell, filled
control 16) supports. But it is a verdict change, not a neutral parse widening: s2/s5 move from
unscored to failed.

## (c) Does the spec scenario cover it? — YES, and it is valid

`openspec validate bot-task-evals --type change` -> `Change 'bot-task-evals' is valid`, rc=0, at
the rev. The new scenario names all three empty shapes, states the bare-`[]` must be the entire
block-data value, and keeps genuinely-unreadable replies booked as UNREAD. Requirement text is
right. **Note:** the scenario's clause "a reply that merely contains `block data: []` followed by
further text is not read as zero" is the same claim the MULTILINE hole breaks — so the spec is
correct as written and the *code* fails it on the newline case. Fixing the regex aligns them;
this is not a spec edit.

## Suites

- `testing.test_world_checks` + `testing.test_eval_world`: `Ran 114 tests ... OK` (baseline).
  Matches the builder's 114/114.

## Required change

1. Drop `re.MULTILINE` from the new regex (or anchor with `\Z`), and add a negative test that
   feeds `"...block data: []\n<any non-count text>"`. One line of code, one test; no test
   currently constrains the flag either way.

Everything else — the shape, the counts-first ordering, the re-grade path, the spec delta —
passes.
