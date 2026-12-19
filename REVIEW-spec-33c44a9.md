# Spec re-review 2: world-query-coarse-to-fine at 33c44a9

- Row: qitem-20261219174602-dec4e3d0872e0f3a
- Rev reviewed: `33c44a9` (parent `4b3dd24`; prior review `1a354ee` on `4b3dd24`)
- Diff: `4b3dd24..33c44a9` = 1 file, `openspec/changes/world-query-coarse-to-fine/design.md` (+19/-14). No code, no live spec.

## Verdict: PASS

The round-2 blocker is closed, the minors are done, nothing regressed.

**Blocker closed — tiling gone, clamp wording everywhere:**
- `design.md:75-79` (§5 step 1): "clamped to a 64-block square around the origin: a radius above 64 is answered over that 64-block square and the response reports `radius_clamped: true`; the larger radius is the caller's escalation over `shellSequence` (§5 step 5)". Matches the requirement (`spec.md:11-13`, `:55-56`) and the rest of the file (`:52-55`, `:113-116`, `:200`).
- §5 step 5 (`design.md:95-96`): "reuses the inner 64-block squares (the cubes already built and verified, §6 LRU)".
- `grep -rn 'tile' openspec/changes/world-query-coarse-to-fine/` → 0 hits across the whole change.

**Minors done:**
- `design.md:4` Base line: PASS at `49612a2` (review `2aeb80b`), post-PASS errata `4cf991d` and `61ef02a`.
- Contract with api-http (`design.md:142-152`): "is added to the Observation row" dropped; no api-http requirement modified, no api-http delta; the Mod API Endpoint Categories table is updated in the code change that adds the route as an api-http delta at that time. Verified: live `openspec/specs/api-http/spec.md:30` still reads the 8-endpoint Observation row, and this change carries no api-http delta.
- Shell count (`design.md:117-121`): at most 6 shells only when start < 512 (32, 64, 128, 256, 512, plus a supplied non-ladder start — 512 ceiling); start ≥ 512 is one shell at that radius clamped to 1024 (start 1024 yields 1024 alone). Matches `WideSearchBehavior.java:49` (SHELL_RADII up to 1024) and `:450-463` (`shellSequence`: start >= 512 → ceiling = start).
- "Spec naming" bullet (`design.md:139-141`): no 5 ms slice reference; bound stated as independent of the dashboard bound.
- `spec.md:36` "12 B measured" left as is; it is the floor of the 12–41 B range (zlib of 64 zero bytes at level 6 = 12 B, measured in the prior review).

**Checks at 33c44a9:**
- `openspec validate world-query-coarse-to-fine --strict` → "Change 'world-query-coarse-to-fine' is valid" rc 0.
- `openspec validate --specs --strict` → 16 passed, 0 failed.
- `openspec validate --all --strict` → 38 passed, 7 failed (45 items), the same baseline as 4b3dd24.

**Non-blocking, for the lead (not a delta defect):**
- "8 target ids per call" in the requirement matches 16,384 B at the measured worst hit (8 × 1,587 = 12,696 + coarse + envelope). Spec text as passed (round 1 carried "16 target ids" → "at most 16 target ids" in the first draft; the rev at 4b3dd24 already reads 8 on both sides).
