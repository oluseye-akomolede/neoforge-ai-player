## ADDED Requirements

### Requirement: A Clear Covers the Volume the Order Named

When an order asks the bot to clear, dig or excavate a volume named as two
opposite corners ("from (x0,y0,z0) to (x1,y1,z1)"), the clear directive the bot
dispatches MUST cover that whole volume on every axis. The bot already
translates corner-to-corner orders into the mod's min-corner + extent contract
(`_normalise_build_volume`); this requirement extends that guarantee to the
corner form so no axis is left starting from the box's centre or high corner
instead of its low corner.

SCOPE (deliberately narrow): a volume named ONLY by a size ("a 5x5x5 box at the
pit") has no origin the bot can derive unambiguously, so it is NOT covered by
this requirement. The eval orders that produced the measured defect all carry
corners; size-only orders remain the planner's responsibility and are not
snapped here. A size token that accompanies corners is decoration: the corners
are authoritative.

When the asked extents exceed what one clear can bound, the bot MUST reach the
volume by the bounds it can cover, and the completion verdict MUST say so
honestly (partial and how many blocks remain) rather than claim a full clear.

#### Scenario: A corner-to-corner box clears the whole box
- GIVEN the order "dig out every block in the 5x5x5 area from (-2,116,-2) to (2,120,2)"
- WHEN the bot dispatches the clear
- THEN the cleared volume covers x[-2,2], y[116,120], z[-2,2] inclusive
- AND no coordinate is left starting from the box's centre

#### Scenario: The bottom layers are not left behind
- GIVEN the same 5x5x5 box, whose lowest layer is y=116
- WHEN the clear finishes
- THEN every block in y=116..117 is air too, not only the layers above the centre
- AND the bot does not report the clear complete while 29 blocks at the bottom remain

#### Scenario: Decimal-formatted corners are parsed, because the o3 prereq emits them
- GIVEN the o3 (return_to_box) path sends a prerequisite clear before the graded
  order, and that prereq box is built at `run_round_trip.py:825` from
  `cy = EW.read_surface_y(...)` (which returns a float) and rendered at
  `:843` by `prereq_order.format(**box)`, so the order reads e.g.
  "from (-2, 116.0, -2) to (2, 120.0, 2)"
- WHEN the bot derives the volume from that order
- THEN it parses the decimals and floors them to the same box x[-2,2], y[116,120],
  z[-2,2] as the integer form
- AND decimals are therefore a LIVE input on the o3 prereq path, not merely a
  tolerated one; the clear_area order itself (`run_round_trip.py:713`) renders
  integers, so both forms must be accepted
- AND an integer-only corner pattern that cannot match "116.0," MUST NOT be used,
  because it would leave the o3 prereq's volume underived and the clear
  unverified
- NOTE a genuinely fractional corner (not a whole-valued float) is floored,
  which widens the box by up to one cell; the producers here anchor on an
  integer spawn column plus an integer radius/height, so the float is always
  whole-valued and the floor is exact

### Requirement: A Clear Completes Only Over the Whole Volume

A clear's completion criterion MUST be a statement about the asked volume as a
whole, not about a single sampled block. A single mid-block being air MUST NOT
finalize a clear complete. When the whole volume is checked and some blocks
remain, the criterion MUST be reported not-satisfied with the number remaining,
so that "29 non-air blocks in the volume" is a failure the plan cannot finalize
as complete.

#### Scenario: One air block does not complete a clear
- GIVEN a clear whose volume still holds 29 non-air blocks
- WHEN L2 evaluates the clear's criterion
- THEN the criterion is not satisfied
- AND the plan is not finalized complete

#### Scenario: An honest partial is reported
- GIVEN a clear that removed some but not all of the asked volume
- WHEN the clear finishes
- THEN the verdict names how many blocks remain and where the first one is
- AND the plan does not finalize the clear as complete

## MODIFIED Requirements

### Requirement: A Known Worked Area Is Reached, Not Clarified

When an order refers to prior work ("the area you cleared", "where you mined")
and a matching worked area has been recorded in the current process, the
planning step MUST be able to bind that order to the recorded coordinates and
plan travel to them. It MUST NOT clarify for coordinates it has been given. The
recorded coordinates MUST be the centre of the box that was worked (min corner
plus extent), so the GOTO targets a point inside the box rather than its high
corner. (The measured defect: a clear whose origin was misplaced left the
remembered point at the far corner (2,120,2), and the bot walked to that corner
and stopped outside the box at x=3.4.)

Arrival at a remembered area is judged by the mod's own proximity signal, as for
any GOTO; this change fixes the target coordinate, not the arrival test. A hard
"position inside the box" arrival veto is left to a follow-up change.

#### Scenario: A follow-up order after a clear plans a GOTO
- GIVEN a clear completed at (10, 70, 10) earlier in the same process
- WHEN the order "go back to the area you cleared" is planned
- THEN the plan contains a GOTO to (10, 70, 10)
- AND the bot does not ask the player for a location

#### Scenario: Returning to the remembered box targets its inside
- GIVEN the bot remembers a cleared box x[-2,2] y[116,120] z[-2,2]
- WHEN the order is "go to the area that you cleared"
- THEN the remembered point is the box centre (0,118,0), inside the box
- AND the GOTO target is that inside point, not a corner


#### Scenario: A corrected clear records a point inside the box
- GIVEN a clear order "from (-2,116,-2) to (2,120,2)"
- WHEN the corrected directive completes
- THEN the recorded worked area's box is the true cuboid, and its stored point
  lies inside it (not at the far corner the old centre formula produced)

