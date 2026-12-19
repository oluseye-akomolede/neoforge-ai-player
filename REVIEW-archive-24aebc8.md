# REVIEW — archive of g2-glasses-status-endpoint at 24aebc8

Verdict: **PASS** (archive spec-diff review).
Row: qitem-20261219065700-0748aaab1d62a9a5.
Reviewed at detached worktree `/tmp/rev-24aebc8` (detached HEAD 24aebc8).

## What the rev does

`976060a..24aebc8` is two commits on `minecraft-wt-deepseek`:

- `905fcd1` docs(g2): tick task 6.5 in `openspec/changes/g2-glasses-status-endpoint/tasks.md`
  (the `[ ]` → `[x]` box plus the PASS pointers to `REVIEW-spec-cee42a2.md` and
  `REVIEW-code-976060a.md`). Nothing else in the change dir.
- `24aebc8` chore(g2): move `openspec/changes/g2-glasses-status-endpoint/` to
  `openspec/changes/archive/2026-12-19-g2-glasses-status-endpoint/` and add the 7
  requirements to `openspec/specs/dashboard/spec.md`.

`git diff --name-status 976060a..24aebc8`:
`R100 proposal.md`, `R100 specs/dashboard/spec.md`, `R095 tasks.md`, `M openspec/specs/dashboard/spec.md`.
No code, agent, or deploy file changed: `git diff --stat 976060a..24aebc8 -- agent deploy dashboard`
is empty; the only files touched are the 4 openspec paths.

## Archive mechanics

- **Live spec is additive only.** `git diff 976060a..24aebc8 -- openspec/specs/dashboard/spec.md`
  is 326 `+` lines and 0 `-` lines. Requirement headings: 14 at 976060a → 21 at 24aebc8;
  `comm -23` (old names missing now) = 0, `comm -13` (new names) = 7:
  Glasses Listener Isolation, Glasses Status Body, View Text Answers First,
  Mod Unreachable Is A State, Not An Error, Always Under One Second,
  Live Reads Are Cached And Reuse Observe Data, Response Size Is Bounded.
  The new block sits after `Bot Detail` (line 170), the last pre-existing requirement.
- **Archived delta is verbatim in the live spec.** Every `### Requirement:` and
  `#### Scenario:` block of `openspec/changes/archive/2026-12-19-g2-glasses-status-endpoint/specs/dashboard/spec.md`
  (7 requirements, 27 scenarios: 27/27 scenario lines found verbatim in the live file, and the
  live tail from `### Requirement: Glasses Listener Isolation` to end of file is 7
  requirements / 27 scenarios) is an exact substring of `openspec/specs/dashboard/spec.md`.
  No wording changed on the way over.
- **Archived files are the reviewed ones.**
  - `proposal.md` sha256 prefix `bedd4d063e360050` pre-archive (`976060a`) == archived.
  - `specs/dashboard/spec.md` sha256 prefix `5a84d27b58204fab` pre-archive == archived
    (same file passed at `cee42a2` / `95e516f`).
  - `tasks.md` differs only by the `905fcd1` 6.5 tick (diff of pre-archive blob at 976060a vs
    archived: lines 123-128, the `[x]` box and the reviewer PASS pointers). Expected.
- **Pre-archive dir gone.** `openspec/changes/g2-glasses-status-endpoint` does not exist at
  24aebc8; `openspec/changes/archive/2026-12-19-g2-glasses-status-endpoint/` holds proposal,
  specs/dashboard/spec.md, tasks.md.
- **Remaining ticks.** All boxes in the archived tasks are `[x]` (`grep '^- \[ \]'` = 0).

## Validation at 24aebc8

- `openspec validate --specs --strict`: `Totals: 16 passed, 0 failed (16 items)`.
- `openspec validate --all --strict`: `Totals: 37 passed, 7 failed (44 items)`. The 7 are the
  pre-existing baseline changes (store-all-ae2-bettercombat, v11-rl-planner-tuning, v4-bot-vault,
  v5-locate-recon, v6-tempad-waypoints, v7-player-in-the-network, v8-inventory-menu-directives);
  `grep -ci g2-glasses` on the output = 0. The builder's "44 items" concern is just the
  count moving from 45 (38/7) to 44 (37/7) because the archived change is no longer a pending
  item; the 7 failures are the same set.

## Spec spot-checks against the code already reviewed

- `Response Size Is Bounded` at line 457/485 still says `16,384 bytes for 5 bots`, compact JSON;
  matches `REVIEW-code-976060a.md` (crowded body 9,151 bytes, caps 5/5/5/16/200).
- The no-placeholder sentence at line 267 still carries the `[]` exception (`the tick's [] with
  inventory_ok false`), the same fix passed at `95e516f`.
- `Live Reads Are Cached And Reuse Observe Data` still carries the pushed-triple ownership
  and the in-memory last-good list (lines 251-275).
- Archived delta spec unchanged from the one PASSed at `cee42a2` (hash above), so the
  round-2/`95e516f` findings remain closed.

## Not in this archive

Phase 2 (chest read-back, known-chests memory, map PNG) is separate per the proposal header;
the archived proposal keeps that line. Not checked here beyond existence.

## Conclusion

PASS for 24aebc8. Send the lead 24aebc8 to merge to main; row
qitem-g2-payload-bound-1812a is unblocked.
