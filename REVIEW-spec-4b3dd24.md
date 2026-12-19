# Review: world-query-coarse-to-fine spec re-review at 4b3dd24

Row: qitem-20261219174441-4f5ca2e70c30f98c
Previous: 586d786, review a66b766 (CHANGES NEEDED)

Verdict: CHANGES NEEDED — all three round-1 blockers are closed; the fix
reintroduced the "radius > 64 is tiled" rule in design.md §5 step 1, so
design.md now contradicts itself and the spec on radius > 64.

Worktree: /tmp/rev-4b3dd24. Diff 586d786..4b3dd24 touches only the four
files under openspec/changes/world-query-coarse-to-fine/ (design.md +86/-,
proposal.md, tasks.md, specs/bot-behaviors/spec.md); openspec-only.

Checks at 4b3dd24:
- openspec validate world-query-coarse-to-fine --strict: valid, rc 0
- openspec validate --specs --strict: 16 passed, 0 failed
- openspec validate --all --strict: 38 passed, 7 failed (45 items) — same baseline
- grep for "5 ms", "partial", "resume", "8 rings", "G2", "rejected (or",
  "disc", "tiled" across the change:

## Round-1 blockers — closed

- B1 (api-http contract): spec.md:16-21 now puts the route under the live
  api-http Thread Safety + Timeouts contract: server.execute(), bounded
  CompletableFuture.join(), expired bound returns the documented HTTP 503
  error body, "never a 200 with a partial body". The 5 ms slice /
  partial-resume wording is gone from the requirement and from design §6
  (design.md:124-133). The requirement is self-contained; no api-http delta
  is needed for the contract it claims to follow (the api-http Observation
  table is not edited — see note N4).
- B2 (per-chunk masks): design.md:23-34 now states per-cube sizes: an 8³
  cube is one 512-bit mask (64 B plain, 12-41 B zlib measured); a chunk is
  16×16×384 = 12 sections = 2×2×24 = 48 cubes of 8³ → 48 × 12-41 B zlib per
  target id (plain upper 48 × 64 = 3,072 B); coarse4 = 4×4×96 = 384 cubes of
  4³ × 8 B = 3,072 B. §5 and §10 use the same numbers (design.md:72-75,
  191-194). Arithmetic verified: 48 × 64 = 3,072; 384 × 8 = 3,072.
- B3 (tick arithmetic): proposal.md:39-43 now says cellsFor is a square,
  65 × 65 = 4,225 cells, 4,225 × 48 = 202,800 ≈ 0.2 million ticks, "disc"
  removed. Verified against WideSearchBehavior.java:174-184 at the rev
  (square loop minX..maxX / minZ..maxZ step 16 → 65 per side) and
  BLOCKS_PER_TICK = 2048 (:85): 16×16×384 = 98,304 / 2048 = 48 ticks per cell.

## Blockers — remaining

B4 (new; a round-1 minor reintroduced in the fix): design.md §5 step 1
(design.md:75-77) still says "for radii > 64 the ring is tiled in 64-block
squares." That contradicts
- spec.md:11-13: a ring radius of at most 64 blocks per call "(a larger
  radius is clamped to 64 and the answer reports `radius_clamped: true`)";
  spec.md:55-56 of the same requirement: "a radius above 64 is clamped to 64
  and the answer carries `radius_clamped: true`";
- design.md:52-55 (§3): "clamped to 64 blocks per axis ... the route reports
  `radius_clamped: true` when it clamped";
- design.md:112-116 (§6): "ring radius above 64 is clamped to 64";
- design.md:195-196 (§10): "Radius > 64 is clamped per call."
The builder's row says "radius > 64 -> clamped with radius_clamped: true
everywhere (no 'tiled')"; the grep shows one 'tiled' left. Fix: replace that
sentence with the clamp wording (the ring is the 64-block square around the
origin; a larger radius is the caller's escalation over shellSequence), and
check §5 step 5 "reuses the inner tiles" (design.md:93-94) is still the
intended wording after the change.

## Minors (non-blocking)

N1. design.md:4 (and proposal.md:32 "read at 61ef02a"): design.md's Base
    line still says "reviewer PASS at 4cf991d, errata 61ef02a" — the
    research PASS was at 49612a2 (review 2aeb80b), 4cf991d and 61ef02a are
    post-PASS errata; proposal.md:6-7 has it right. The design's stated base
    rev is therefore the errata commit, not the PASSed one.
N2. spec.md:36 (absent scenario) says the coarse map "alone is sent (12 B
    measured in every sampled 64³ cube)". The research doc says the same
    (research.md:221, :265, :312, :346), so this is consistent with the
    source, not a new error; but note 12 B is the zlib of 64 zero bytes
    (verified: zlib.compress(bytes(64), 6) = 12 B at the harness's level 6),
    i.e. the compressed empty bitmap, and it is the floor of the 12-41 B
    range, not a separate flat encoding.
N3. design.md:122 "A body over the bound is cut to the first 8 targets" and
    statement at 112-113 "at most 8 target ids per call (extra ids are
    rejected with 400)" — the truncation branch can only fire inside the
    8-target cap if a single hit exceeds the worst measured 1,587 B; fine
    as a guard. No change needed.
N4. design.md:140-145 says the route "is added to the Observation row of the
    Mod API Endpoint Categories table" and "No api-http requirement is
    modified by this change, so the change carries no api-http delta".
    Both cannot hold literally: editing that table is editing the
    `Mod API Endpoint Categories` requirement in
    openspec/specs/api-http/spec.md. Either add the table edit to an
    api-http delta in this change, or drop "is added to the Observation
    row" and say the route is registered under the existing contract and
    the table is updated when the code lands. At the rev the live table
    still reads "Observation | 8 | ... /surface_scan" (api-http/spec.md:30).
N5. design.md:113-116 "shellSequence ... yields at most 6 shells: 32, 64,
    128, 256, 512 and the supplied radius if it is not on the ladder —
    512 ceiling": the ladder at the rev also holds 1024 (SHELL_RADII
    :49) and shellSequence (at :450-463) uses a ceiling of the start radius
    when >= 512, so a start of 1024 yields 1024 alone and a start of 512
    yields the 512-ceiling sequence; the phrase "512 ceiling" holds only for
    start < 512. Fine as caller background, but name the actual rule.
N6. design.md:36-37 "the same size as §5 step 1" is self-consistent;
    design.md:43 "a 64³ cube's hit cells cost 368 B median (fine) for the
    pooled 9-hit cases" agrees with research.md:225-227 (fine 368 B pooled
    median). OK.
N7. spec.md:26-31 "a loaded chunk in that ring holds oak logs" — fine.

## Verified sound at the rev

- Research attribution: proposal.md:6-7 names 49612a2 PASS / 2aeb80b and the
  two errata (git log: 49612a2 → 4cf991d → 61ef02a); the numbers used
  (coarse 37 B + fine 368 B = 384 B pooled 9-hit median, worst single hit
  1,587 B, rle 10,066 median / 37,947 worst, coarse absent 12 B) match
  docs/world-query/research.md at the rev (:221-228, :265, :346).
- fuzzyMatch cite :464 (verified: the method is at :464, the `equals ||
  contains` line at :469 is inside it; shellSequence at :450-463, verified).
- cellsFor square, 65×65 = 4,225; 4,225 × 48 = 202,800 ticks.
- 48 cubes per chunk coarse8, 384 per chunk coarse4, 3,072 B plain upper
  bound both ways (48 × 64 = 3,072; 384 × 8 = 3,072).
- 16,384 B enforced by the route serializer with the 8-target hard limit;
  G2 dashboard bound cite removed from the requirement.
- "at most 8 targets (400 above)", "radius_clamped: true", "truncated:
  true", "at most 6 shells" (for start < 512) all in design §6 and tasks
  2.3/2.4.
- Spec is self-contained on the contract it claims (server.execute() +
  bounded join + 503 error body), matching api-http Thread Safety
  (api-http/spec.md:48-64) and Timeouts (:484-497).
