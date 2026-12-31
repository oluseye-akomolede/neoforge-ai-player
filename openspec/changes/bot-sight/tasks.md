# Tasks: bot-sight

Spec-first change: the spec is reviewed before any code. The lead's row
qitem-20261231163901-2b7acac6 said: "write the OpenSpec change … spec-first,
reviewed before code … one reviewed unit: spec delta + failing-first tests +
fix". No code in this change until the lead's code GO.

## 1. Spec (this change)

- [x] 1.1 `design.md` — the design: presence mask + per-kind tally in the same coarse cube; sight walk; wire format; planner line; budgets; alternatives
- [x] 1.2 `specs/bot-behaviors/spec.md` — ADDED requirement "Bot Sight" (sight query, presence mask, kind confirm, rough count, top N, partial/truncated, planner line, fallback)
- [x] 1.3 `specs/api-http/spec.md` — ADDED "Bot Sight Route" (`POST /api/sight`); MODIFIED "Mod API Endpoint Categories" (add the route) and "Thread Safety" (same handler-await rule)
- [x] 1.4 `specs/l3-spec-driven-planning/spec.md` — ADDED "The world state carries bot sight" (supersedes the `near_blocks` line and the "not a dump of individual positions" clause for the per-kind nearest)
- [x] 1.5 Reviewer PASS on the change (spec only) — PASS at e5b25d2
- [x] 1.6 Lead code GO — lead 16:57Z: spec verified PASS at e5b25d2, go

## 2. Code (after the lead's code GO; not in this change)

- [x] 2.1 Mod: `CoarseCube` — add the `presence` 512-bit mask and the `kindCount` map in the existing `feedSection` palette loop; existing per-target masks unchanged; tests for presence + tally
- [x] 2.2 Mod: `SightQuery` — nearest-first shell walk (32 → 64 → 128, radius as a ceiling; ≤ 128 clamped) on presence masks; bounded fine read per occupied cell to confirm kinds; first confirmed position per kind is `nearest`; rough count = sum of `kindCount` over fully-read walked cubes; top N nearest-first; same partial-publish and handler-await rules as world query
- [x] 2.3 Mod: `POST /api/sight` handler + `SightJson` compact answer (≤ 8,192 B); 400 bad input; 200 partial before walk expiry; 503 only the world-query rule
- [x] 2.4 Agent: `api.sight` client; world-state `sight(r=64)=kind xcount @ (x, y, z) d=Nm` line in place of `near_blocks(r=8)`; kind budget (8 kinds, ≤ 600 B); on failure/timeout/unusable shape one `sight=unavailable` line, plan proceeds (the l3 delta: sight line MUST NOT be derived from `api.blocks`)
- [x] 2.5 Tests: failing-first — presence/tally build; sight finds grass/dirt/log nearest + count at 64/128; radius 64 → [32, 64] ceiling; `top` truncation; `partial` is explicit and a partial count is a lower bound; unloaded column never "absent"; no occupied cell confirmed → kind not listed; 400s; fallback line
- [ ] 2.6 Measure on test: sight latency and answer bytes at radius 64/128; per-tick build/tick cost stays under the shared 2 ms budget; the island question answerable in the line
- [ ] 2.7 Tick 2.1–2.6 after the reviewer PASS and the lead's measurement run
