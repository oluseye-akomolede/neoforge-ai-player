# Spec review: world-query-coarse-to-fine run 6 delta at 97a10c7 — CHANGES NEEDED

Reviewer: minecraft-reviewer. Row `qitem-20261223120334-8f6227bfe1593683`
(run 6 spec delta `97a10c7`, parent `c9b5427`; lead row
`qitem-20261223120036-86b3e197b6a8d73b`).

Read at `97a10c7` (detached worktree `/tmp/rev-97a10c7`, `git diff 97a10c7^ 97a10c7`):
openspec-only, no Java touched. Diffstat: `design.md` +45 (528 -> 573
lines, new §12b), `specs/bot-behaviors/spec.md` 226 lines changed (401
lines now), `tasks.md` +9 (new section 6, all `[ ]`). `specs/api-http/spec.md`
is unchanged by this rev. `openspec validate world-query-coarse-to-fine
--strict` -> "Change 'world-query-coarse-to-fine' is valid", rc 0;
`--all --strict` -> 38 passed, 7 failed of 45 (baseline, same as at
`da4f891`). Both run in `/home/sigmastrain/minecraft-wt-deepseek/neoforge-ai-player`,
the worktree that holds `97a10c7` (clean, HEAD `97a10c7`).

What the delta is: run 6 measured that `c9b5427` still waits on the server
thread (up to 400 ms route, 50 ms direct). The lead's call (design §12b) is
that the server thread never waits on a query. The direction is right and the
delta states the target property clearly. It has blockers below because the
document, read at this rev, contradicts itself and the code on three points,
and one new invariant has no place to come from.

## Blockers

### B1 — the delta reintroduces the tick-hook fine-read pump that `da4f891` removed (B2 at `70544b8`)

The new requirement says: "a walk needing a live block-state read (`hasChunk`
/ `getBlockState`) posts a small server-thread task; the server thread drains
those tasks in the tick under **one shared per-tick budget** (all queries
together, ≤ 2 ms/tick) ... a fine read the per-tick budget did not reach stays
queued for the next tick" (`spec.md:288-296`, same in the N-concurrent
scenario `spec.md:345-349`, task 6.3 `tasks.md:50`, design §12b
`design.md:534-539`).

That is the shape rejected at `70544b8` and fixed at `da4f891`
(`REVIEW-spec-da4f891.md`, "B2 — deferred fine read left to a later tick
hook — FIXED"): the caller's own server-thread task pumped the fine reads
inside its wait, and the spec said "the continuation is never left to a later
tick hook". This delta removes that sentence and puts the continuation back
on a tick hook.

The consequence is written into the same text and is not acceptable as
stated: a fine read "the per-tick budget did not reach stays queued for the
next tick, and the walk stays in-progress (never a cut-off) until it is
answered or the HTTP cap expires" (`spec.md:293-296`). A tick is 50 ms; the
handler cap is 400 ms (8 ticks); the shared budget is 2 ms per tick. A walk
whose fine read is not reached by tick 8 cannot answer inside the cap, and the
route then returns 503 — the sentence both promises the walk stays
in-progress and that the cap expires. If the handler thread waits 400 ms on a
walk that is parked waiting for a tick hook, the fix has moved the wait off
the server thread but kept every in-progress query as a 503.

Not in dispute: the property "server thread does not wait on a query" is
correct. The delta must say how a walk's fine read gets done inside the
400 ms cap without the server thread waiting. One of:
- the HTTP handler thread performs the fine read itself (it is not the tick
  thread; `ServerLevel.getBlockState`/`hasChunk` are not thread-safe off the
  tick, which is the reason the read cannot be on the worker — design
  §11 "What the walk is", `design.md:391-399`), or
- keep the caller's own task pumping inside the route's server-thread turn
  *only* the fine reads (bounded, not the walk), which is what `da4f891` had;
  that is a server-thread wait and contradicts "never waits", so the two
  statements must be reconciled explicitly, or
- the fine reads do not need `ServerLevel` at all (e.g. read from the built
  coarse masks + saved data on the worker) — not established by this delta and
  not claimed anywhere in it.

Pick one and write it; the current text asserts the tick hook AND the 400 ms
cap AND "never a cut-off" together, and they cannot all hold.

### B2 — §11 is left stating the opposite of the new requirement, in the same file

The spec now says the server thread never waits (`spec.md:275-281`,
`273-322`) and the HTTP handler waits (`spec.md:281-287`). The design file at
this rev still states, in the present tense:

- `design.md:453-457`: "the route's `server.execute` task ... waits for the
  walk's answer up to its bound (route: the 400 ms cap; direct path:
  `DIRECT_BOUND_MS` 50 ms), pumping deferred fine reads in that wait."
- `design.md:482-493` (Accounting): "`query_ms` in the 5 s line is the
  server-thread **wait** time on the walk ... `query` is now the server-thread
  wait slice inside the tick ... the design target ... `query_ms` under ~10 %
  of the tick (the wait only when a walk is slow)".
- `design.md:495-503` (Cost / budget): "The route still answers within the
  400 ms cap (it waits up to the cap, pumping deferred fine reads in its own
  server task; the wait is what `query_ms` now measures) and the direct path
  within its 50 ms bound."
- `design.md:517-518` (Risks): "a walk cut off while a fine read is deferred
  cancels the pending read with the walk ... the caller's task owns the pump
  for the life of its walk."

§12b is appended after §11 and says the opposite ("the server thread never
joins it", "`query_ms` is that drained fine-read work only"). A reader
following §11 or the Accounting and Cost / budget bullets implements the
behaviour run 6 rejected. §11 is the section the tasks cite ("design §11",
task 5.1 `tasks.md:39`, still ticked). Mark §11 superseded or rewrite its
Accounting / Cost / Risks bullets to the run 6 model.

Same conflict inside the spec: the "Limits are enforced" scenario was edited
in this rev to "the call does not answer within the configured timeout" /
"an expired wait (on the HTTP handler thread)" (`spec.md:98-100`), which is
consistent with `spec.md:48-50` and `:124-125` — fine — but the unchanged
design text it cites (`design.md:453-457`) still names the server-thread
wait as the thing that expires. The direct-path scenario (`spec.md:264-271`)
now says the call returns at once and the answer is read on a later tick;
that is consistent, but `design.md:454` and `design.md:495-503` still promise
a 50 ms direct bound on the server thread.

### B3 — `api-http` delta not updated for the new Thread Safety / Timeouts claim

The bot-behaviors text now says the route's `server.execute()` task only
issues the query and "the HTTP handler thread awaits the walk's result up to
the 400 ms cap" (`spec.md:47-50`), and "the cap is HTTP-thread wall time, not
server-thread time" (`spec.md:284-286`). `specs/api-http/spec.md:21-23` (unchanged
by this rev) still classifies `POST /api/world_query` under "the existing
Thread Safety / Timeouts contract (a `server.execute()` hop with a bounded
join; expiry is the documented 503)" — the bounded join is the server-thread
wait the run 6 call removes. The delta edits the consumer wording without the
contract it cites. Either update the api-http delta's sentence or stop citing
that contract in a form that now reads false.

### B4 — the "absent / never-generated answers none from the index" invariant has no mechanism in the design

New requirement bullet (`spec.md:302-305`): "wherever the index says no
candidate cube lies in the extent, the answer is `none` ... and a
finished-empty extent (a cube that is finished and marked never-generated) is
`none` too" — plus scenario `spec.md:359-363`, tasks 6.1/6.5.

Read at `97a10c7`: the store has no index that answers "no candidate cube
lies in the extent" in the walk, and nothing marks a cube "marked
never-generated". What exists: a finished cube whose `unknown columns` are
zero is a built-but-empty cube and answers `nearest: null` the same as any
absent cube (the existing scenario `spec.md:64-67`, "Target absent from the
ring"); the never-generated count is a per-shell `never_generated` field
(`spec.md:194-196, 233-240`). Design §12b says the bullet in one line
(`design.md:543-545`) and gives no code path, no store field, and no
distinction between "absent over built cubes" and "never generated". The
delta is a spec delta and does not have to implement it, but a new MUST
invariant needs a design statement of what the index is and where
"never-generated" is marked — otherwise the builder cannot implement it and
the reviewer cannot check it. Also: the scenario name "Absent and
never-generated targets answer none from the index" is the only place the
word "index" is used for the walk (elsewhere "index" in this change dir is
the `/api/world_query/index` route); name the thing or drop the word.

## Grounding checks (so the next delta is not re-litigated)

- `requeueUnknownCubes` at `97a10c7` (`WorldQueryStore.java:621-654`) is NOT
  bounded per tick today: it iterates every landed column x 6 vertical cubes
  and calls `holdsLanded` (up to 16 columns compared) for each, with no budget
  check (`holdsLandedCalls` is a counter only, `:659`). The "1,010 cubes,
  measured 2.2 s" rebuild is therefore a real unbounded tick-hook cost and the
  run 6 requirement to slice it per tick is well-founded. The delta should say
  which call site the slice lives at (`tickUnguarded` `WorldQueryService.java:1020`
  calls it before the store check) and where the resume cursor lives.
- The two 503 reasons (`cut_off` / `in_progress`) are kept in the new
  requirement (`spec.md:318-322`). With the fine read moved off the caller's
  server task (B1), say what still produces `in_progress` at the cap on the
  HTTP handler thread: the worker's own reply timing, or the card of fine
  reads parked behind the tick hook. As written, `in_progress` is the only
  thing a parked walk can ever produce, which makes the reason field a
  constant for every walk that hits a fine read.
- `query_ms` accounting: `WorldQueryService.recordTickAccounting` (`:1042`)
  adds `drainNs`, `buildNs`, `liveNs` and the walk wait separately; the new
  accounting bullet (`spec.md:323-327`) says `query_ms` is "only the
  server-thread time actually spent on query work (the fine-read tasks)". With
  B1's tick-hook drain, that time belongs to the tick hook, not to a call
  path; the bullets in §11 Accounting and §12b Accounting must be the single
  statement of what the phase measures.
- The unchanged scenario "The 400 ms cap is enforced" (`spec.md:159-167`)
  still reads "a call that ends sooner with no answer is not reported as a
  400 ms timeout" — it is consistent with the handler-thread wait only if the
  handler is what times the cap. Keep it, and align the "Limits are enforced"
  wording (B2).
- `openspec validate` is green in both forms; this is a content finding, not
  a structural one.

## Verdict

**CHANGES NEEDED** for the delta at `97a10c7`. The direction (the server
thread never waits on a query; the handler thread owns the 400 ms cap; the
direct path returns at once; drain/rebuild is sliced per tick) is right and
the validation passes, but the delta as written cannot be implemented as one
coherent behaviour: B1 puts fine reads back on a tick hook while promising
the walk stays in-progress to a 400 ms handler cap; B2 leaves §11 and the
"Limits are enforced" scenario stating the opposite; B3 cites the api-http
contract without changing it; B4 adds a MUST invariant with no mechanism.
Fix those four in a revised delta and it should pass.
