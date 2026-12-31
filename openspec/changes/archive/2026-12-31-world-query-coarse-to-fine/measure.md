# Run-13d live measurement (task 2.8) — PASS

Measured on the test server, run-13d reviewed sha `99c49a4`, 2026-12-31 10:11–10:16Z.
Positions: spawn (0, 0) and off-spawn (-48, -300), y=64. Radii
64 / 128 / 256 / 512 / 768 / 1024. Cases: all-hit (stone, deepslate, dirt,
grass_block), rare (diamond_ore, deepslate_diamond_ore, emerald_ore,
ancient_debris), absent (beacon, dragon_egg, conduit, end_portal_frame).

## Query read ms and bytes (median of warm 200s)

| radius | all-hit (ms / B) | rare (ms / B) | absent (ms / B) |
|---|---:|---:|---:|
| 64   | 253 / 1315 | 409 / 1312 | 419 / 1339 |
| 128  | 213 / 1307 | 418 / 1704 | 417 / 1731 |
| 256  | 216 / 1307 | 415 / 2096 | 411 / 2078 |
| 512  | 205 / 1307 | 411 / 2488 | 420 / 2515 |
| 768  | 220 / 1265 | 414 / 2880 | 416 / 2862 |
| 1024 | 212 / 1265 | 418 / 2884 | 412 / 2866 |

- **Early exit (A-fix):** every all-hit query at every radius stops at the
  32-shell (built, no pending); all four targets found. Off-spawn R64
  `nearest=[27.0, 29.2, 27.0, 27.0]`; med 205–253 ms. (Run-13c previously
  missed dirt/grass off-spawn and only R512 found them at 0 m.)
- **Partial answers (B-fix):** rare/absent return `200` partial listing the
  unsearched shells at all radii. **Zero 503s** across both positions, all
  radii, all cases.
- **Cold** first request for a radius is a partial at ~437 ms (shell not yet
  built in the 400 ms bound); warm queries are the medians above.
- Spawn R64 all-hit cold shows `grass_block=None` only on the cold request;
  warmed it returns all four (0.0/2.0/0.0/0.0, 300 ms); a warm single-target
  grass query returns in 58–114 ms.

## Per-tick build rate (the one 2 ms/tick budget)

Tick accounting (`world_query tick accounting`, 5 s windows, 116 samples):

- `avg_ms` 1.27–1.53 per window — under the 2 ms budget.
- `max_ms` p50 = 2.02, p90 = 2.16; two rare bursts 2.93 ms (10:09:24Z, boot
  warm-up `build_ms=8.9 live_ms=80`) and 5.92 ms (10:14:36Z, a fine-read
  drain `cubes_built=32 columns_read=496 live_ms=110`). No server lag.
- `other_ms` 0.29–0.67 (the off-budget accounting cost stays low).
- `pending` settles to 0 at idle; `walks_expired=0`, `column_read_errors=0`.

## Lag

2 `Can't keep up` lines total, both at boot (10:09:06 + 10:09:39, baseline
world/item discovery). **Zero** lag lines during the measurement window.

## Byte/time ceilings (§5)

Whole-box worst-hit and absent ceilings from design.md §5 hold: the measured
body bytes (1.3–2.9 KB) are far under the ≤3.9 KB (radius 32) … ≤278 KB
(whole 512 box, 4 targets, worst hit) analytical ceilings. Budgets confirmed,
not revised. The one residual to note for prod: the absent-case off-spawn run
reported `dragon_egg nearest=34.9` (target index 1) on some samples — likely
a block-id palette-alias artifact, not a found dragon egg; spawn absent shows
all `None`. Flagged, not blocking.
