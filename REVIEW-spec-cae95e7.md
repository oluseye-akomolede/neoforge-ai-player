# Review: bot-sight OpenSpec change at cae95e7 (spec-first, no code)

- **Rev:** `cae95e70e5e9c3c602514b7edc18451cbef81a89` (`spec(bot-sight): spec-first OpenSpec change — sight read on the world-query cubes (owner chose 1)`), parent `731ad18`.
- **Scope:** `openspec/changes/bot-sight/{proposal,design,tasks}.md` and three spec deltas (`api-http`, `bot-behaviors`, `l3-spec-driven-planning`), 6 files / +769. No code.
- **Verdict:** **CHANGES NEEDED** — two contradictions inside the change itself, plus one gap where the delta says it amends a live requirement without modifying it.

## Blockers

### B1. Body cap: the spec says 8,192 B, task 2.3 says 16,384 B
- `specs/api-http/spec.md:125,157` and `specs/bot-behaviors/spec.md:45,77`, plus `proposal.md:90`, `design.md:150,185`: **at most 8,192 bytes**.
- `tasks.md:21` (task 2.3): `SightJson compact answer (≤ 16,384 B)` — that is `WorldQueryJson.MAX_BODY = 16_384` (`WorldQueryJson.java:21`), copied from the world_query route.
- A builder following task 2.3 would build to 16 KB and be red against every spec scenario.
- **Fix:** make task 2.3 say 8,192 B (the spec is the source of truth), or change all four spec places consistently. Pick one number.

### B2. Radius: api-http says "64 or 128", bot-behaviors says "100 is walked to 100"
- `specs/api-http/spec.md:119-121`: `radius` "(integer, **64 or 128**; a value above 128 is clamped to 128 with `radius_clamped: true`; below 1 or missing is rejected 400)". As written, 100 is neither 64/128, above 128, nor below 1 — the request's answer is undefined.
- `specs/bot-behaviors/spec.md:99-102` (scenario "Radius bounds and bad input"): "a sight call names radius 128, or 100, or 512, or 0 … 100 is walked to 100". The design §3.2 (line 78-81) says the radius is a ceiling with the ladder `32 → 64 → 128`, and `radius_clamped` only above 128.
- If 100 is valid and walked to 100 (a non-ladder ceiling, like `world_query`'s run-13d ladder that appends an off-ladder radius), api-http's request line must say so: "any integer 1..128; a value above 128 is clamped to 128". The "64 or 128" is a usual-value note, not the accepted range.
- If only 64/128 are accepted, bot-behaviors' 100 case must be removed or turned into a 400.
- **Fix:** state the accepted radius range once, in api-http, and make the bot-behaviors scenario match it.

### B3. The l3 delta says it amends a live requirement it does not MODIFY, and the base scenario it contradicts stays live
- The delta file is `## ADDED Requirements` only (`specs/l3-spec-driven-planning/spec.md:1`). Its text (`:5-40`) says the base clause "MUST be a summary (what kinds of block, in what quantity) rather than a dump of individual positions" and the terrain-summary log rule's "MUST NOT include individual block positions" "are amended so that the per-kind nearest position is included".
- The live requirement is `Clarify or Refuse Instead of Inventing` (`openspec/specs/l3-spec-driven-planning/spec.md:518-1023`), with the clause at `:644-649` and the scenario at `:659-663`: "**the summary reports kinds and quantities, not individual block positions**". The delta does not modify that requirement, so after archive the live spec still has that scenario and the new ADDED requirement says the opposite.
- `proposal.md:120-125` and `design.md:214-218` say this is deliberate: the enclosing requirement is ~500 lines and a MODIFIED delta "must restate it whole". That is a real openspec cost, but the result is two live requirements that contradict on whether a position is reported — the same class of conflict that was B1 in run-12 spec round 1.
- `openspec validate bot-sight --strict` returns valid (rc 0): the validator cannot see this; the archive result is a spec with a stale "not individual block positions" scenario beside the new "per-kind nearest is included" one.
- **Fix (one of):**
  1. Change the base scenario `:659-663` wording (a MODIFIED restatement of the enclosing requirement, whole), or
  2. Split the amendment: MODIFY only if the requirement can be split, or
  3. If the lead accepts the ADDED-only approach, the base scenario at `:663` must be qualified in place (the delta's own wording must say "except for the per-kind nearest position of bot sight"), and the reviewer/lead note it as a known live-spec contradiction that the archive leaves behind.
- Per the culture rule "the reviewer checks the diff against the spec's requirements and scenarios, and rejects any change that removes spec'd behaviour without a spec delta that says so": here the change adds a requirement that **contradicts** a live scenario without a MODIFIED delta for it. That is the rejection.

## Verified sound at cae95e7

- **Handler contract reuse.** The MODIFIED `Mod API Endpoint Categories` (`api-http:21-29`) and `Thread Safety` (`:56`) put `/api/sight` under the same off-thread issue + bounded handler await; the wording matches the live world_query contract (400 ms walk bound `WORLD_QUERY_CAP_MS`, 50 ms `WALK_OUTCOME_GRACE_MS` grace, partial read before expiry — `HttpApiServer.java` / `WorldQueryService.java` at `731ad18`). The "single configured api-http timeout value (no per-route literal)" phrasing is the existing live wording.
- **Presence layer + per-kind tally on the same cube build** is consistent with the live `feedSection` palette walk (`CoarseQuery`/cube build at `731ad18`): the palette entry list is already in hand there; a 512-bit `any` layer and a `kind → count` map per cube do not need a second pass. The "not a second index / no rebuild / no new scan" constraint is met by the design.
- **Sight walk shape** mirrors the run-13d ladder (32-first, radius as a ceiling, off-thread, shared per-tick budget, publish partial at the bound, 503 only when nothing answerable); "pending/unbuilt/unloaded is unknown, not absent" matches the live world_query `ring.unloaded` rule.
- **Answer shape** (`kinds` ≤ 12, nearest-first, ties by kind id, `partial`, `radius_clamped`, `ring.unloaded`, `ms`/`bytes`) matches the live `WorldQueryJson` answer shape for the shared fields.
- **Planner line** (≤ 8 kinds, `kind xcount @ (x,y,z) d=Nm`, ≤ 600 bytes, unconditional, unavailable-line fallback, never fails a plan) matches the live l3 terrain-summary contract for presence/unconditional/fallback, with the nearest position addition called out.
- **`openspec validate bot-sight --strict`**: valid, rc 0 (run in the detached worktree at `cae95e7`).

## Non-blocking notes

- **N1.** `specs/bot-behaviors/spec.md:99-102`: the scenario mixes a valid radius (100) with a clamped one (512) and a rejected one (0) plus a malformed origin in one scenario — after B2 is fixed, split the valid/clamped and 400 cases.
- **N2.** `design.md:79-82` says "A new shell is only entered while the kinds found so far are fewer than its target count, so a small radius stops early" — that early-stop rule is in the design but no requirement/text states it; a builder could not tell whether it is normative. Either state it in the Bot Sight requirement or drop it from the design.
- **N3.** `design.md:57-58`: "a palette entry the mod cannot resolve is treated as present (unknown, not absent)" — good, but no scenario exercises it; the implementation must not read "unresolved" as air.
- **N4.** The response example (`design.md:128-139`) lists `ms` and `bytes` in the same shape as `world_query`; the live `bytes` is an object `{plain, mask, ...}` (`WorldQueryJson.java:37-38`), not a number. The example shows `"bytes": 312` — fix the example or say "same shape as world_query".
- **N5.** `specs/api-http/spec.md:113-116` says sight is answered "under the same handler contract as `POST /api/world_query`"; the Thread Safety MODIFIED text uses the same words. Fine, but the route's own `server.execute()` task issuing the walk is stated only in the Thread Safety paragraph, not in the `Bot Sight Route` requirement — acceptable, since the contract is defined once.

## Evidence at cae95e7

- `git show --stat cae95e7`: 6 files, +769 (`design.md` 232, `proposal.md` 145, `tasks.md` 25, three spec deltas 182/117/68).
- `grep -n "8,192\|16,384" openspec/changes/bot-sight/...`: the 8,192 places at api-http:125,157; bot-behaviors:45,77; design:150,185; proposal:90; the 16,384 at tasks.md:21 only (and the live `WorldQueryJson.MAX_BODY = 16_384`).
- `openspec validate bot-sight --strict` in `/tmp/rev-cae95e7-spec`: `Change 'bot-sight' is valid`, rc 0.
- Base spec read at `cae95e7`: `openspec/specs/l3-spec-driven-planning/spec.md:518` (`Clarify or Refuse Instead of Inventing`), `:644-649` (terrain-summary clause), `:659-663` (scenario "kinds and quantities, not individual block positions"); the delta's only header is `## ADDED Requirements` (line 1).
- Code read at `731ad18`: `WorldQueryJson.MAX_TARGETS = 8` (`:19`), `MAX_BODY = 16_384` (`:21`), `ring.unloaded` (`:117-121`).

## Recommendation

Fix B1 (one body cap: 8,192 B, in tasks.md too), B2 (one radius rule across api-http and bot-behaviors), and decide B3 (MODIFIED restatement of the l3 terrain-summary requirement, or an in-place qualification of the base scenario) — the rest of the change is sound and can go to the lead's code GO once those are closed. Re-review the delta commit after the fixes; no code review is possible until then (spec-first).
