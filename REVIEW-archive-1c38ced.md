# REVIEW — archive g2-glasses-tailnet-feed at 1c38ced

Reviewed rev: `1c38ced` (parent `40b514d`, `c634453` = base) in detached worktree
`/tmp/rev-1c38ced`. Verdict: **PASS**.

Row: `qitem-20261219170350-aceb30fd7a227358`.

## Scope

`c634453..1c38ced` = two commits, openspec only:

- `40b514d` — `tasks.md` only: ticks 3.1 and 3.2 (+2/-2), text unchanged.
- `1c38ced` — the archive: three renames into
  `openspec/changes/archive/2026-12-19-g2-glasses-tailnet-feed/` plus an addition to
  `openspec/specs/dashboard/spec.md`.

`git diff --name-status c634453..1c38ced`:

| status | path |
|---|---|
| R100 | `changes/g2-glasses-tailnet-feed/proposal.md` → `changes/archive/2026-12-19-g2-glasses-tailnet-feed/proposal.md` |
| R100 | `changes/g2-glasses-tailnet-feed/specs/dashboard/spec.md` → archive |
| R091 | `changes/g2-glasses-tailnet-feed/tasks.md` → archive (two ticks) |
| M | `openspec/specs/dashboard/spec.md` |

No code, no manifests, no Deployment, nothing outside `openspec/`.

## Archive mechanics

- Source directory `openspec/changes/g2-glasses-tailnet-feed/` is gone; the archive
  entry holds `proposal.md`, `tasks.md`, `specs/dashboard/spec.md` and nothing else.
- Moved files are byte-identical to `40b514d` (sha256): `proposal.md`
  `3be51d0081796ebc`, delta `specs/dashboard/spec.md` `a4bb06485ff2bba5`,
  `tasks.md` `cd0a3bbe0ec24164`. The delta and proposal hashes are also those of the
  spec-PASSed rev `814839c` — nothing was edited in the move.
- All 7 task boxes in the archived `tasks.md` are `[x]`; none left open. 3.1's text is
  the lead-verification task and 3.2 the "archive when it ships (after the owner OKs)"
  task, both ticked in `40b514d`.
- Review refs quoted in the archived tasks resolve on the branch: `eaee372`
  (REVIEW-spec-814839c.md) and `1d85fd4` (REVIEW-manifest-aed35f5.md).

## Live spec addition

`openspec/specs/dashboard/spec.md`: 494 → 540 lines, +46/-0. Requirements 21 → 22,
scenarios 44 → 48, no duplicate heading. The 46 added lines are appended at the end
(after the G2 payload-bound requirements) as `### Requirement: Glasses Feed On The
Tailnet` with its 4 scenarios, and are byte-equal to the archived delta's requirement
block (checked `live.tail == archived_block`, ignoring the `## ADDED Requirements`
header). Nothing removed, nothing reworded.

Live pod-room check of the claim the archive rests on (3.1 ticked "lead verified live
on test+prod 17:05Z"): read at review time, both Services carry the annotations:
`minecraft/aibot-glasses` → `tailscale.com/expose: "true"`, `hostname: aibot-glasses`,
one port 5001, selector `{app: aibot-agent}`; `minecraft-test/aibot-glasses` →
`hostname: aibot-glasses-test`, same shape. So the archive is of a change that is in
fact live.

## Validation at the rev

- `openspec validate g2-glasses-tailnet-feed --strict` — "Unknown item
  'g2-glasses-tailnet-feed'": the change is archived (expected).
- `openspec validate --specs --strict` — 16 passed, 0 failed.
- `openspec validate --all --strict` — 37 passed, 7 failed (44 items): the same
  pre-existing 7-change baseline; 45 → 44 because one change moved into a spec.

## Verdict

PASS. Send the lead `1c38ced` to merge to main.
