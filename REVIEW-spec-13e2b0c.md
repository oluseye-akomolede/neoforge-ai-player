# Spec review: world-query-coarse-to-fine run 6 delta at 13e2b0c — CHANGES NEEDED

Reviewer: minecraft-reviewer. Row `qitem-20261223123202-21845b37fa1408b0`
(re-review of the run 6 spec delta `13e2b0c`, parent `97a10c7`; fixes for the
CHANGES NEEDED in `REVIEW-spec-97a10c7.md`, commit `0259973`).

Read at `13e2b0c` (detached worktree at the rev, clean; the rev is the tip of
`minecraft-wt-deepseek`, the worktree that holds the change directory). Diff
`97a10c7..13e2b0c` (`git diff --stat`): openspec-only — `design.md` 19 lines
changed, `specs/api-http/spec.md` 7, `specs/bot-behaviors/spec.md` 79,
`tasks.md` 4 (73 insertions, 36 deletions). No Java touched.
`openspec validate world-query-coarse-to-fine --strict` -> "Change
'world-query-coarse-to-fine' is valid", rc 0; `--all --strict` -> 38 passed,
7 failed of 45 (baseline, same as at `da4f891`). Both run in
`/home/sigmastrain/minecraft-wt-deepseek/neoforge-ai-player` (clean, HEAD
`13e2b0c`).

Of the four blockers from `97a10c7`, the §11 header (B2), the api-http
wording (B3) and the absent/never-generated rewrite (B4) were acted on; each
leaves a residual below, and B1 is still open: the fine-read mechanism is
not coherent with itself, with the server-thread requirement, or with the
api-http contract it now cites.

## Blockers

### B1 — fine reads stay on the tick hook with a per-tick budget, and the same sentence carries its own contradiction

The round-2 text for a fine read (`spec.md:288-301`) now reads:

> a walk needing a live block-state read (`hasChunk` / `getBlockState`) posts
> a small server-thread task (the read and the resume of the worker with its
> answer) and yields. The tick hook drains those tasks in the tick under one
> shared per-tick budget (all queries together, ≤ 2 ms/tick) ... a task the
> budget did not reach stays queued for the next tick and the walk stays
> in-progress (never a cut-off, never `none`). Server-level reads are only
> ever done on the server thread, never on the HTTP handler thread or the
> worker. If the route's 400 ms handler-thread cap expires before the queued
> task is answered the route answers the documented 503 with `"reason":
> "in_progress"` ... a walk the cap ended for another reason (the worker was
> still walking, no fine read pending) is `"reason": "cut_off"`.

This is the mechanism `da4f891` removed and `70544b8` rejected: the caller's
own server task pumped the fine reads inside its wait and the spec said the
continuation was never left to a later tick hook. The round-2 wording adds
two things on top of the tick hook — the 503 at the cap once the cap expires
while a fine read is queued, and "never on the HTTP handler thread" — and the
three claims do not fit together:

- A walk waiting on a fine read "stays in-progress (never a cut-off, never
  `none`)" (`spec.md:294-295`), yet the same paragraph says the same wait
  produces the documented 503 with `"reason": "in_progress"` when the 400 ms
  handler cap expires before the queued task is answered
  (`spec.md:297-300`). Both cannot be the outcome of one wait: either the
  walk stays in-progress past the cap (then the route never answers 503 for
  it) or the cap ends it with a 503 (then it was not "never a cut-off" —
  `spec.md:340-343` calls that same case a cut-off at expiry). With a 50 ms
  tick and a 2 ms shared budget, a fine read not reached by tick 8 cannot
  answer inside the cap; the `97a10c7` text said "stays in-progress (never a
  cut-off) until it is answered or the HTTP cap expires", which is this same
  collision.
- The shared budget is **across all queries** (`spec.md:293`), so a busy
  tick starves a queued fine read; the spec says such a walk "stays
  in-progress", but the route answers 503 at the cap, i.e. the route treats
  it as cut off at the handler thread.
- The delta forbids the two places a fine read could run inside the cap so
  the route answers 200 rather than 503: the HTTP handler thread
  (`spec.md:296-297`) and the worker (`spec.md:296`), and the server tick
  thread must not wait (`spec.md:275-277`). Nothing left can resume the
  worker before the cap except the tick hook, which is the budgeted drain
  the "stays queued" clause defers to the next tick.
- The `api-http` delta (updated this round, `specs/api-http/spec.md:21-27`)
  now under the Thread Safety / Timeouts contract states the handler awaits
  up to the 400 ms cap and expiry is the documented 503. The live Timeouts
  requirement (`openspec/specs/api-http/spec.md:484-520`) says the bound is
  "the single configured value in one place, not a per-handler literal"
  (`:486-489`; scenario "The bound is one configured value", `:516-520`).
  The delta names "the 400 ms cap" as a handler-thread value; either it is
  that ONE configured value or the delta breaks the live requirement it
  claims to sit under. Say which, and use the same name in both places.

Pick one mechanism and write it once, in every place it appears:
- the HTTP handler thread does the fine read itself (drop "never on the HTTP
  handler thread"), with the thread-safety bounds from §11 "What the walk
  is"; or
- keep the tick hook and make the contract explicit: a walk whose fine read
  the per-tick budget did not reach by the handler cap answers 503
  `in_progress` (never "stays in-progress" past its caller's cap), and the
  N-concurrent scenario's "no walk is cut off by the budget (a walk is only
  cut off by its own caller's cap)" (`spec.md:369-371`) says the same thing;
  or
- the caller's server task issues the fine read only (not the walk) and
  waits for it — which is a server-thread wait and must be stated as the one
  exception to "never waits", with its bound.

Also affected by whatever is chosen, and to be edited in the same rev:
- `spec.md:305-307` (direct path): "the direct call's result is consumed only
  after a later tick's fine-read drain has resumed the walk" — the direct
  path has no handler cap, so a fine read the budget never reaches leaves the
  direct call pending forever; say what ends it (the scan fallback already
  does — name it as the outcome, not "the next drain").
- `spec.md:364-371` (N concurrent): "no walk is cut off by the budget (a walk
  is only cut off by its own caller's cap)" — for the route the caller's cap
  IS what cuts it off, so the sentence is true only if the fine-read queue
  is guaranteed to drain inside 8 ticks, which a shared 2 ms budget does not
  guarantee.
- `tasks.md` 6.3 (`tasks.md:50`): still "a fine read not reached stays queued
  and the walk stays in-progress" — no mention of the cap outcome.
- `design.md:543-548` (§12b "Fine reads hop to the server thread as small
  tasks under one shared per-tick budget" and "resumed on the next tick if
  not reached"): the same shape; §12b's "Consequences" (`design.md:566-570`)
  says a route call "answers when the walk's result arrives (≤ 400 ms handler
  cap) or 503 at the cap" without saying which reason applies to a queued
  fine read.

### B2 — §11 superseded header added, but §11's in-force text and §6's contract line are not marked

The header change is done (`design.md:372` "— SUPERSEDED by §12b", note
`:374-380`). What the note does NOT cover, still in the present tense in the
same file and still read as the current contract:

- `design.md:196` (§6, Wire format): "A new **synchronous** route on the mod
  HTTP API" — §12b makes the route's server task issue-and-return with the
  HTTP thread awaiting; the word synchronous still describes the old route.
- `design.md:173-176` (§5, per-call time budget): "≤ 50 ms on the server
  thread reads the built coarse masks only ... and the api-http bound (400 ms
  hard cap → 503) applies to that read" — the server-thread read budget §12b
  removed (the walk and its reads are off the server thread now); the
  `:183` "exceed the 400 ms cap" sentence is the same model. §6 `:245`
  "the whole extent is answered within one server-thread task inside the
  50 ms budget" likewise.
- `design.md:252-256` (§6, Contract with api-http): "obeys the live Thread
  Safety and Timeouts requirements unchanged (server-thread task, **bounded
  join**, 503 on expiry). No api-http requirement is modified by this change,
  so the change carries **no api-http delta**." Both clauses are now false:
  this rev adds an api-http delta (`specs/api-http/spec.md`), and the
  "bounded join" is the server-thread join run 6 removed.
- `design.md:488-503` (§11 Accounting / Cost) and `:514-527` (§11 Risks):
  "the server-thread **wait** time on the walk", "the route still answers
  within the 400 ms cap (it waits up to the cap, pumping deferred fine reads
  in its own server task; the wait is what `query_ms` now measures) and the
  direct path within its 50 ms bound", "performed on the server thread in
  the caller's own task", "the caller's task owns the pump for the life of
  its walk", "the caller's bound still ends the wait". The superseded note
  names "the synchronous server-thread wait and the caller's-task fine-read
  pump" (`design.md:375-376`), which covers `:453-465` and `:491-501`; the
  bullets at `:504-512` and `:514-527` restate the same model and are not
  named. A reader who reads §11 to its end — as the tasks do ("design §11",
  task 5.1 `tasks.md:39`) — implements the run-6-rejected wait.

Either delete §11's Accounting/Cost/Risks bullets or rewrite them to the
§12b model, and fix the §6 lines (`:196`, `:247-254`).

### B3 — `api-http` delta updated, but it now conflicts with the live Timeouts requirement it cites

Done: `specs/api-http/spec.md:21-27` the old "bounded join" sentence is
replaced by the handler-thread await and the 503 reasons. Still open, from
the same edit as B1:

- The live `openspec/specs/api-http/spec.md:48-49` Thread Safety requirement
  says: "Observation endpoints that read world state MUST be wrapped in
  `server.execute()` + `CompletableFuture.join()` to run on the main server
  thread." The run 6 route does NOT join the server task; the handler awaits
  the walk's future, and the server task returns at once. The delta says the
  endpoints sit "under the existing Thread Safety / Timeouts contract" and
  "expiry is the documented 503" — it neither modifies that sentence nor
  stops citing the requirement its route no longer obeys. Either add the
  api-http MODIFIED delta for the world_query route (the join clause is not
  true of it any more), or say in the delta that the requirement's
  server-thread wrap applies to the issue task and that the await is on the
  walk future, not on the server thread — with the live requirement left
  standing as is it reads false for this route.
- The 400 ms value: `specs/api-http/spec.md:24-25` and `:27` name it per
  endpoint ("the route's 400 ms cap", "the 400 ms cap"), which is the
  per-handler literal the live Timeouts requirement forbids
  (`openspec/specs/api-http/spec.md:486-489`, scenario `:516-520`). Name the
  single configured value and say the 400 ms figure is it (or make the
  delta change the requirement).

### B4 — absent / never-generated rewritten, but one sentence contradicts the two lines above it

Fixed in substance: the requirement (`spec.md:308-318`) no longer says
"from the index"; it now says the answer comes from the walk over the
published mask snapshot and the per-cube never-generated flags. Checked at
`13e2b0c`: `CoarseCube.markNeverGenerated` (`CoarseCube.java:167`),
`noneLoaded()` (`:203`), `neverGeneratedCount()` (`:254`) exist;
`WorldQueryService.java:784,903` call `markNeverGenerated`; `CoarseQuery`
`:282-287` reads `noneLoaded()` / `neverGeneratedCount()`. The scenario was
renamed ("Absent and never-generated targets settle as none",
`spec.md:381-387`); the old "Absent answers 200..." scenario (`spec.md:256-262`)
still exists with the same content, so the two now overlap: not a blocker,
name which one is the delta's and retire or fold the other.

The contradiction to fix: the requirement says a finished-empty cube "does
not hold the shell pending ... and contributes no hit" (`spec.md:314-318`),
then the scenario's THEN line says "the answer is `nearest: null` (none),
never a cut-off, pending or an unloaded column" (`spec.md:385-387`) for a
cube whose columns are "finished-and-empty". A cube that is not pending and
yields no hit is not pending by the requirement — the scenario's "never ...
pending" reads as a promise the cube is not pending, which is fine, but the
WHEN clause ("a cube's columns are finished-and-empty and marked
never-generated", `:384`) does not say the cube is built; an unbuilt cube
with never-generated columns is pending by the requirement above it. The
older scenario at `:256-262` already states the precondition ("every cube of
that extent has settled (built, never-generated columns counted as
empty)"). Put the same precondition in the new scenario's WHEN, or drop the
duplicate scenario.

## Verified at 13e2b0c (not in dispute)

- Diff scope: openspec-only (4 files, `design.md`, both spec deltas,
  `tasks.md`); no Java, no unrelated paths.
- `spec.md:321-331` (requeueUnknownCubes slice cursor claim): `requeueUnknownCubes`
  at `WorldQueryStore.java:621-645` drains `landed` by `source.drainLanded()`
  and sets `e.staleUnknown = true` only at `:637`; the only other
  `staleUnknown` write is reset `:672`. The idempotence claim holds: a
  resumed slice sees `staleUnknown` already true at `:634` and skips.
- `design.md:553-556` (§12b absent wording) matches the spec; the
  "never-generated" prose agrees with `WorldQueryGhostLoadTest` at the rev
  (never-generated columns counted per shell, `:1035-1066`, and the cube
  settled rather than pending, `:411-460`, `:1035-1056`).
- `specs/api-http/spec.md` delta: the old "bounded join" sentence is gone;
  only the two points in B3 remain.
- The `tasks.md` 6.1/6.5 text was updated to the new wording; 6.2 and 6.6
  are consistent.
- `openspec validate` results as in the header.

## Verdict

**CHANGES NEEDED.** B2's header is in and B4's substance is right; B1 is the
blocker that matters — the fine-read mechanism is still the budgeted tick
hook with a 503 `in_progress` outcome at the cap, and the document states
"stays in-progress", "never on the HTTP handler thread", and "expiry is the
503" for one and the same wait. Pick one mechanism (handler-thread read,
tick hook with an explicit 503 outcome, or a bounded caller-task read as the
stated exception) and make §6, §11's Accounting/Cost/Risks, §12b, the
scenarios, and the two spec deltas say the same thing; name the single
configured bound instead of the per-route 400 ms value; and fix the §6
"no api-http delta" / "bounded join" lines.
