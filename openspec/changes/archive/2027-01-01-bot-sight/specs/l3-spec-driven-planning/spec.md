## ADDED Requirements

### Requirement: The planner's world state carries bot sight (supersedes the sampled terrain summary)

The `Clarify or Refuse Instead of Inventing` requirement's clause "The world
state carries a local terrain summary, unconditionally" requires a summary of
the blocks around the bot drawn from a bounded read, "a summary (what kinds
of block, in what quantity) rather than a dump of individual positions". That
clause came from a sampled list (the mod's cached 11³ `nearby_blocks` scan,
2 entries per kind) which could name a neighbourhood but not its extent: the
island trial showed the planner could not tell how big the island is. The
owner's sight decision (12-31 16:36Z) gives the planner a broad, structured
view instead.

The world-state summary given to the planner SHALL therefore carry **bot
sight** — the structured sight answer described by the `Bot Sight`
requirement (bot-behaviors): per block kind around the bot out to the sight
radius (64/128 blocks; the accepted range is 1..128, stated in the
`api-http` Bot Sight Route requirement), its **nearest position and
distance** and a **rough count**, up to **8 kinds**, each shown as
`kind xcount @ (x, y, z) d=Nm`, capped at **600 bytes**. This sight line
replaces the sampled `near_blocks(r=8)=...` line in the planner's world
state (built from `api.blocks`); the sight line is built from the structured
`POST /api/sight` answer and MUST NOT be derived from `api.blocks`.

The sight summary is a structured per-kind digest, not a per-block dump: one
nearest position per kind is given, never a list of block positions. For
bot sight the clause "a summary (what kinds of block, in what quantity)
rather than a dump of individual positions" and the terrain-summary log
rule's "MUST NOT include individual block positions" are amended so that the
per-kind nearest position **is** included (one position per kind), as the
owner's sight asks.

The amended clauses are restated in this same change's `MODIFIED Requirements`
section: `Clarify or Refuse Instead of Inventing` (its "world state carries a
local terrain summary" clause and the "plan call is given a local terrain
summary" scenario, plus the "terrain summary is logged once per plan call"
clause inside it) is restated whole with only those wordings changed, so the
live spec no longer states "not individual block positions" beside this
requirement. The rest of that requirement is unchanged.

Everything else in the terrain-summary clause is unchanged: the sight line is
present in every planning call, whether or not the order names a place; the
read MUST NOT be keyed on, matched against, or conditioned by the order text;
the read MUST NOT block or fail the plan — on failure, timeout, or an
unusable answer the world state carries one line recording sight as
unavailable and the plan proceeds; and the terrain-summary log line reports
the sight as given to the planner (now including its per-kind nearest
positions) once per planning call.

#### Scenario: The plan call is given bot sight instead of near_blocks
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it carries the sight line for the bot's surroundings (up to 8 kinds,
  each `kind xcount @ (x, y, z) d=Nm`, at most 600 bytes) built from the
  structured sight answer
- AND it does not carry the `near_blocks(r=8)` line

#### Scenario: The sight line gives one nearest position per kind, not a dump
- GIVEN a sight answer with kinds each carrying a nearest position and a
  rough count
- WHEN the world state is assembled
- THEN each reported kind carries at most one nearest position, never a list
  of block positions

#### Scenario: The sight read is unconditional and cannot fail a plan
- GIVEN any order wording
- WHEN the planning call is made
- THEN the sight read is issued without matching the order text
- AND if it fails, times out, or returns an unusable shape the world state
  carries one line recording sight as unavailable and the plan proceeds

#### Scenario: A plan call logs the sight it used
- GIVEN a planning call where the sight was available
- WHEN the call is made
- THEN one information line reports the sight as given to the planner
- AND the sight sent to the planner is unchanged by the logging

## MODIFIED Requirements

### Requirement: Clarify or Refuse Instead of Inventing

The planning step MAY return a clarification or refusal instead of a plan. When it
does, the bot SHALL say the reason in server chat and MUST NOT dispatch any
subtask, and the plan SHALL be recorded as failed with the decline preserved.

The planning prompt MUST state that declining is required rather than substituting
a different, doable-sounding task; a plausible substitution is not an acceptable
plan.

#### An order with a determinate subject is acted on, not questioned

A task is **answerable** when its subject is determinate — there is a kind of
thing to act on — even if it states no bound or names a place the bot cannot
delineate. For an answerable task the bot MUST choose a finite, sensible reading,
plan it, and state in chat which reading and bound it chose, so the player can
correct it. Clarifying is a refusal to act, and on an answerable task it is the
wrong answer.

This applies in particular when the bound is a **place** named in terms the bot
cannot delineate ("our current island", "this area", "around here"). Such a place
MUST be read as a bounded neighbourhood of the bot's own position, and the radius
chosen MUST be stated to the player. The world state the planner is given carries
the bot's position, so such a reading is always available.

The prompt MUST state this rule in general terms. It MUST NOT name any specific
order, eval task, or task-suite text: the rule has to hold for a player in
production saying the same kind of thing.

A task that names nothing determinate to act on ("make it better", "go get some
stuff") is NOT answerable and MUST still be clarified. An impossible task MUST
still be refused. Bounded interpretation is for a determinate subject with a
bound the bot had to choose, never a licence to invent a subject.

#### Scenario: Vague request is questioned
- **WHEN** a player says "Tiller, go get some stuff"
- **THEN** the bot asks what and how much, in chat
- **AND** no subtask is executed
- **AND** the plan is failed, carrying the decline kind `clarify` and the reason

#### Scenario: Impossible request is refused
- **WHEN** a player asks for something the world does not permit
- **THEN** the bot declines in chat with a short reason
- **AND** no subtask is executed
- **AND** the decline kind `refuse` is preserved on the plan record

#### Scenario: Declining does not require a substituted plan
- **GIVEN** the planning call can answer with a clarify or refuse object
- **WHEN** it does
- **THEN** the plan layer accepts that answer without validation against the plan
  schema, because it is not a plan

#### Scenario: An order bounded by an undelineable place is acted on (2026-12-09, o1)
- GIVEN an order whose subject is determinate and which names where to work by a
  place the bot cannot delineate ("our current island")
- AND the world state gives the bot's position
- WHEN the plan is made
- THEN the bot does NOT clarify
- AND it plans work within a bounded neighbourhood of its own position, with the
  radius stated
- AND it says in chat what it took the order to mean

#### Scenario: An order whose subject is not determinate is still clarified
- GIVEN an order naming no determinate thing to act on
- WHEN the plan is made
- THEN the bot clarifies rather than picking a subject
- AND the bounded reading rule does not apply

#### Scenario: The rule does not name the eval task
- GIVEN the rendered plan prompt
- WHEN its text is checked
- THEN it contains no eval task name, no task-suite order text, and no reference
  to a specific order
- AND the rule is stated in general words that hold for a production player

#### A place clause MUST NOT gate on the action being "bounded" (2026-12-10, o1 r7)

The 12-04 instruction to act on a place-bounded order was implemented in `ecf8422`
(`agent/l3_planner.py`, prompt lines added after the "named PLACE" sentence). It
still measured `asked_to_clarify` 4 of 4 r7o trials: r7o1:66, r7o2:64, r7o3:66,
r7o4:68 of `/tmp/eval-trial-logs/r7o*/agent.log` each read
`planning declined (clarify)`.

The cause is a wording contradiction, not a model failure. The rendering at
`agent/l3_planner.py:712-713` reads "A named PLACE you cannot find on a map is
answerable the same way **when the action it carries is bounded**." The order's
action is "mine **all** the blocks", which reads as unbounded in quantity, so the
model takes the precondition as unmet and clarifies — even though a prior clause
(`:701-708`) plainly says an ask with a determinate referent and no stated bound
is answerable. The subject rule and the action-boundedness precondition disagree,
and the model followed the stricter one.

Determinacy is a property of the SUBJECT (there is a kind of thing to act on),
never of the action's extent. An action that names a determinate subject but an
unbounded extent ("mine all the blocks") is exactly the case the rule exists for:
the extent is the bot's to choose, bounded by the reading it states.

#### Scenario: An order with a determinate subject and an unbounded extent is acted on
- GIVEN an order whose subject is determinate ("the blocks") but whose extent is
  unbounded ("all")
- AND the place is named in terms the bot cannot delineate ("our current island")
- WHEN the plan is made
- THEN the bot does NOT clarify
- AND it plans work over a finite neighbourhood it chooses and states
- AND no clause of the rendered prompt makes the reading conditional on the
  order's action already being bounded

#### Scenario: The rendered place clause states no action-boundedness precondition
- GIVEN the rendered plan prompt
- WHEN the place-bounded instruction is checked
- THEN it does not condition the reading on the action being bounded
- AND an unbounded-extent verb over a determinate subject is treated as
  answerable, its extent chosen by the bot and stated in chat

#### The world state carries a local terrain summary, unconditionally

The clause above asserted that the bot's position alone makes a bounded reading
"always available". A recorded trial shows that premise is insufficient. At
`agent.log:66` in that trial's log the planner declined on the grounds that it
had no account of the place's extent, and the state it was given carried its
position and one container sighting (`:64`) but **no terrain** around it: the
prompt was assembled from a world-state string holding `pos`, `dim`, `hp`,
holdings, inventory and known locations, and nothing about what was nearby. The
rule told the model to scope the place to the area around the bot; the input gave
it no area to scope.

The world-state summary given to the planner MUST therefore carry a summary of
the terrain immediately around the bot — not the bot's position alone — so that a
reading of "the area around me" has something to refer to. The summary MUST be
drawn from a BOUNDED read already available to the agent, taken under a bounded
wait, and MUST be a summary (what kinds of block, in what quantity) rather than a
dump of individual positions. For bot sight (the `Bot Sight` requirement,
bot-behaviors; the `The planner's world state carries bot sight (supersedes
the sampled terrain summary)` requirement) the read is the structured
`POST /api/sight` answer: the usual radius is 64 or 128 blocks (accepted range
1..128), and the summary carries, per kind, its rough count and its one
nearest position (distance and coordinates) — never a list of block positions.

This summary MUST be present in every planning call, whether or not the order
names a place, so that its presence does not depend on the order's wording. The
read MUST NOT be keyed on, matched against, or conditioned by the order text.

The read MUST NOT block or fail the plan. If it fails, times out, or returns
nothing usable, the plan proceeds without the summary and one line records that
the summary was unavailable.

#### Scenario: The plan call is given a local terrain summary
- GIVEN a planning call for any order
- WHEN the world-state summary is assembled
- THEN it includes a summary of the blocks around the bot drawn from the bot
  sight read
- AND the summary reports kinds and quantities, and one nearest position per
  kind (the bot sight line), not a dump of individual block positions

#### Scenario: A place-bounded order no longer rests on position alone
- GIVEN an order whose subject is determinate, bounded by a place the bot cannot
  delineate
- AND the world-state summary includes the local terrain summary
- WHEN the plan is made
- THEN the model is not asked to scope the place from its position alone

#### Scenario: A failed terrain read does not fail the plan
- GIVEN the local terrain read fails, times out, or returns nothing usable
- WHEN the plan is made
- THEN the plan proceeds without the terrain summary
- AND one line records that the summary was unavailable
- AND no subtask is skipped and the plan is not failed on account of the read

#### A clarification asks one thing

When a clarification is genuinely required, it MUST ask about the single
ambiguity that blocks the action, in one short question. It MUST NOT bundle a
second, independently answerable choice into the same decline: a decline that
asks for several things at once is harder to answer and is not the one thing
that blocked the plan.

This constrains the SHAPE of a clarification, not when one is allowed. The
answerable/indeterminate boundary above is unchanged: an indeterminate subject
still clarifies, and an impossible task still refuses.

#### Scenario: A legitimate clarification asks one question
- GIVEN an order that genuinely cannot be acted on until one thing is settled
- WHEN the bot declines to clarify
- THEN it asks one short question about that one thing
- AND it does not join a second independent choice into the same question

#### Scenario: The single-question rule does not widen clarify
- GIVEN an order with a determinate subject and a place the bot cannot delineate
- WHEN the plan is made
- THEN the answerable-order rule still applies and the bot does not clarify
- AND the single-question rule changes nothing about when clarifying is permitted

#### A clarify that names a safe default is promoted to a plan (2026-12-10, o1 M1s)

The answerable-order rule above is stated in the prompt and is still not followed.
In ten trials on `c3b286c` the planner clarified on the place-bounded order 0 of 5
(trials `r17o1`..`r17o5`, `/tmp/eval-trial-logs/r17o*/`). In three of those five the
model NAMED a safe, bounded reading of its own accord and asked anyway: `r17o1` said
"I can clear a ~16x16 patch around my feet and inventory it", `r17o2` gave a 16x16x5
volume, `r17o3` "a 16x16 area around my position". The prompt already instructs
exactly that behaviour at `agent/l3_planner.py:712` ("offer a concrete candidate
reading rather than an open question") and the model produces the reading, in prose,
and then declines. Adding more prompt text has been tried and measured; the prompt
route is used up.

The missing thing is not the instruction but the CHANNEL. A reading offered in the
reason string cannot be acted on, because the only consumer of a decline is the
failed-plan path. The planner's clarify output SHALL therefore carry an optional,
structured **default reading**: a safe, finite reading of the order that the bot is
willing to act on.

- The clarify object MAY carry `default_reading`, an object with exactly two string
  fields: `what` (the reading, in general words — "a small area of ground around the
  bot") and `bound` (the finite extent, stated in blocks or ticks). Both MUST be
  non-empty for the field to count as present. A `default_reading` with a missing,
  empty, or non-string field is NOT present and MUST be treated as absent.
- The rule is general and MUST NOT be keyed on, matched against, or conditioned by
  the order text. The planner fills the field whenever a safe, finite reading exists
  and leaves it out when none does. No mechanism in the product may parse, match,
  regex, or otherwise inspect the decline's `reason` to find a reading: the model
  writes the reading into the field, and the product reads that field.
- A `refuse` MUST NOT be promoted. Impossible or self-contradictory orders are not
  answerable, and a refusal that happens to carry a `default_reading` MUST still
  fail the plan unchanged.
- A clarify that carries no `default_reading` MUST still ask the player, unchanged.
  Asking when the bot cannot find a safe reading is correct behaviour and this
  requirement does not narrow it.

At the single seam where a decline is handled (`agent/l3_planner.py` raises, the
orchestrator catches), the bot SHALL, when the decline is a clarify AND a
`default_reading` is present, re-call the planner ONCE with that reading supplied as
a stated premise of the order, and run the resulting plan if the planner returns
subtasks. It SHALL state in chat which reading it chose, so the player can correct
it. If the re-call declines again, or returns no subtasks, the bot SHALL fall back to
the existing failed-plan path with the original decline unchanged. The promotion is
ONE additional call: a decline that survives it does not trigger another.

The premise is supplied through the planner's existing world-state channel, as the
existing geometry-retry does, so that neither the promotion nor the exec path needs a
new call signature and the promotion cannot itself be keyed on order text.

The chat say above is player-visible, not a log line. The bot SHALL call the chat
primitive so the chosen reading and its bound reach the player; a line written only
to `agent.log` does not satisfy it, because the player the requirement exists for
never sees the log.

#### A promoted reading that removes blocks becomes a volume clear (2026-12-11, r18)

`M1s` gave the planner a channel for its reading, and the model fills it. In `r18`
(promotion fired 5 of 5, image `556f7b52`) the promoted plans then failed at the
NEXT step: the reading was a bounded area, and the planner emitted a single-block
`MINE acacia_log count 1` for it (`r18o4`, `agent.log` ~`:105`; the grade needs 16).
The area primitive already exists — `BUILD target 'clear'` carrying a volume, verified
over the whole box at `agent/plan_orchestrator.py:2110-2139` and rewritten by
`_apply_order_volume` (`:2073`) — but nothing connected a promoted *area* reading to it.

- The `default_reading` object MUST carry `bound_kind`, a string drawn from a small
  closed set of generic values: `clear_area`, `build_here`, `gather`, `go_to`,
  `other`. The set is generic on purpose — each value describes a kind of work in
  words that hold for any order, and none names a task, a suite order, or a
  specific piece of world. The prompt's schema example MUST show the field as
  required with these values, so a planner that follows the example cannot omit it.
- A reply whose `default_reading` has no `bound_kind`, or a value outside the closed
  set, MUST be treated as `other` with the raw value preserved in the reply, and
  MUST take today's promote path exactly as it is. Treating an unrecognised value
  as `other` rather than as an error keeps a model that invents a value from losing
  the whole promotion, which would cost the player the order over a taxonomy slip.
- Only `clear_area` selects the volume clear. A promoted reading that does not say
  it is removing blocks MUST NOT become a clear (a promoted "build here" reading is
  not an excavation).
- The field is enforced by the PROMPT, not by decoding. The planner call reaches
  `ollama-l3`'s native `/api/chat` with `format: "json"`, which constrains the reply
  to be a JSON object and nothing more; the pinned model (`qwen3.8:27b-q4_K_M`,
  read from the `llm-gateway` deployment) offers no schema-constrained decoding over
  that endpoint, and the OpenAI-shaped `response_format` path is the frontier arm,
  which is disabled in this eval. So the closed set is a prompt contract the code
  validates after the fact, and this requirement does NOT claim decode-time
  enforcement. If a schema path is added later, the enum belongs there too, and
  this paragraph MUST change in the same rev.
- When `bound_kind` is `clear_area`, the reading also MAY carry `size` and `height`
  integers: the horizontal extent and vertical extent of the volume to clear, in
  blocks. These are the model's numbers and the product MUST clamp them to fixed
  caps — `size <= 16`, `height <= 8` — taking the smaller of the model's number and
  the cap. The model can only shrink the volume; it can never enlarge it past the cap.
  A non-positive or unreadable `size` means no synthesis. When the reading names
  an area (a usable `size`) and its `height` is absent, unreadable, non-positive,
  or 1, the synthesised clear MUST use a default upward height,
  `CLEAR_AREA_DEFAULT_HEIGHT = 3`; an explicit `height` of 2 or more is honoured
  unchanged (clamped to the cap as above). A `height` of 1 is a one-layer box
  anchored at the feet cell, which clears only the air the bot stands in, so it
  counts as no depth. The caps and the feet-cell, upward-only anchor are
  unchanged.
- The volume MUST be anchored at the bot's own position read at exec time (when the
  rewrite runs in `_step`, not at promotion), with the box's lowest layer being the
  bot's FEET cell (the first air cell it stands in),
  extending UPWARD only. The block the bot stands on and every cell below it MUST NOT
  be in the volume, so a clear can never remove the ground from under a standing bot
  (on a floating island that is the difference between mining and falling). This
  matches how the clear is graded: `_derive_build_criteria` verifies
  `range(y, y+height)`, upward from `y`, and never reads below it.
- When the bot's position cannot be read at exec time, the exec-time rewrite SHALL NOT
  synthesise a clear and the directives SHALL take today's path unchanged. A box
  anchored on a guessed origin is worse than no box.
- The synthesis reuses the existing clear emission and its whole-volume verification;
  it MUST NOT introduce a second clear implementation, and it MUST NOT regex, match,
  or inspect the reading's `bound` string. The extent comes from the integer fields,
  never from parsing prose.
- The rewrite MUST be applied where the supplied directives exist: in `_step`, on
  the directive list `l3_planner.call_exec` has just produced for the subtask,
  before the directive is repaired and grounded, using the reading the promotion
  stored on the plan (`plan.meta["promoted_from_clarify"]`). It MUST NOT run at
  promotion time, when the plan's subtasks carry no directives yet (`directives`
  is assigned only after the exec call). The rewrite's semantics are unchanged:
  each `MINE`/`DIG`/`EXCAVATE` directive in the list is replaced, in place, by a
  `BUILD clear` anchored at the bot's feet cell at exec time; a list with no such
  directive is left unchanged and logs that the reading had no directive to
  rewrite. A promoted plan whose reading is not `clear_area`, or whose position
  is unreadable, takes today's path unchanged.
- When the ORDER itself names a volume (`_apply_order_volume`,
  `agent/plan_orchestrator.py:2073`), that volume's origin and extents take
  precedence over a synthesised box for a directive whose size and height match it:
  the order stated the box, so the order's coordinates win over the bot's feet. The
  two passes run in one directive pipeline inside `_step`: the clear-area rewrite
  runs on the directive list `l3_planner.call_exec` has just produced (before
  `_repair_directive` and `_apply_order_volume`), and `_apply_order_volume` runs on
  those directives before dispatch. So a synthesised box whose size and height
  match an order-named volume is re-origined onto the order's coordinates; a
  synthesised box that does not match keeps the feet-cell origin. A reader must
  not have to derive which wins from the call order alone: the order's coordinates
  win on a match, the feet-cell origin otherwise.

#### Scenario: A clarify carrying a default reading is planned and run (r17o1-shaped)
- GIVEN an order bounded by a place the bot cannot delineate
- AND the planner answers with a clarify whose `default_reading` is present
- WHEN the decline is handled
- THEN the planner is re-called once with that reading as a stated premise
- AND if subtasks are returned they are run
- AND the bot says in chat which reading it chose
- AND the plan is not failed on account of the original decline

#### Scenario: A clarify with no default reading still asks
- GIVEN the planner answers with a clarify carrying no `default_reading` (r17o5-shaped)
- WHEN the decline is handled
- THEN the bot asks the player and executes no subtask
- AND the plan is recorded as failed with the decline preserved
- AND no promotion is attempted

#### Scenario: A refuse is not promoted
- GIVEN the planner answers with a `refuse` that carries a `default_reading`
- WHEN the decline is handled
- THEN the plan is recorded as failed with kind `refuse` preserved
- AND no re-call is made and no subtask is executed

#### Scenario: A malformed default reading is treated as absent
- GIVEN the planner answers with a clarify whose `default_reading` has a missing,
  empty, or non-string `what` or `bound`
- WHEN the decline is handled
- THEN the field is treated as absent
- AND the bot asks the player as it would with no default reading

#### Scenario: A promotion that declines again does not loop
- GIVEN a clarify carrying a present `default_reading`
- AND the re-call declines again
- WHEN the decline is handled
- THEN the existing failed-plan path is taken with the original decline
- AND no further re-call is made

#### Scenario: A promoted area reading becomes a volume clear (r18o4-shaped)
- GIVEN a clarify carrying a `default_reading` with `bound_kind` `clear_area`, `size`
  16 and `height` 4
- AND the bot is standing at a readable position
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN the dispatched directive is a clear over a 16x4 volume anchored at the
  bot's feet cell at exec time
- AND the plan is not a single-block `MINE`
- AND every cell of the volume is verified clear, as any other clear is

#### Scenario: The synthesized volume never includes the block the bot stands on
- GIVEN `clear_area` with any `size` and `height` at any bot position
- WHEN the volume is synthesized
- THEN no cell at or below the bot's feet cell's y-1 is in the volume
- AND the ground the bot stands on cannot be removed by its own clear

#### Scenario: A reading with no depth gets the default upward height
- GIVEN a `clear_area` reading with a usable `size` and a `height` that is absent,
  unreadable, zero or negative
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is `CLEAR_AREA_DEFAULT_HEIGHT` (3)
- AND the box still starts at the bot's feet cell and extends upward only

#### Scenario: A one-layer reading gets the default upward height
- GIVEN a `clear_area` reading with `height` 1
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is `CLEAR_AREA_DEFAULT_HEIGHT` (3), not 1

#### Scenario: An explicit depth of two or more is honoured
- GIVEN a `clear_area` reading with `height` 4
- WHEN the subtask's directives are produced at exec time
- THEN the synthesised clear's height is 4 (clamped only by the cap of 8)

#### Scenario: The rewrite runs on the directives the runner's plan actually carries
- GIVEN a plan the runner's promotion produces: its subtasks carry no directives
  yet, and the reading is stored on the plan
- AND the exec call returns a `MINE` directive for the subtask
- WHEN `_step` runs that subtask
- THEN the directive dispatched is the synthesised `BUILD clear`
- AND its box starts at the bot's feet cell at exec time and its height is the
  reading's height or the default
- AND at promotion time the subtasks carried no directive and no rewrite ran there;
  the rewrite ran in `_step` over the directive the exec call returned

#### Scenario: A directive the planner produced on a promoted plan is materialised, not rewritten, when no reading applies
- GIVEN a plan promoted without a `clear_area` reading
- AND the exec call returns a `MINE` directive
- WHEN `_step` runs that subtask
- THEN the dispatched directive is the runner's materialised form of that `MINE`
- AND no clear is synthesised

#### Scenario: The model's extent is clamped, never enlarged
- GIVEN `clear_area` with `size` 64 and `height` 40
- WHEN the volume is synthesized
- THEN the volume is at most 16 wide and 8 tall
- AND no value larger than the cap reaches a directive

#### Scenario: A reading that does not say clear_area is not synthesized
- GIVEN a `default_reading` with `bound_kind` of a recognised value other than
  `clear_area` (`build_here`, `gather`, `go_to`, or `other`)
- WHEN the plan is promoted and the subtask's directives are produced at exec time
- THEN no clear is synthesized and today's promote path is taken unchanged

#### Scenario: The prompt asks for bound_kind as a required field
- GIVEN the rendered plan prompt
- WHEN its default-reading schema example is read
- THEN it shows `bound_kind` alongside `what` and `bound` as a key the reply carries
- AND it lists the closed set `clear_area`, `build_here`, `gather`, `go_to`, `other`
- AND no task name, suite order text, or eval-specific wording appears in it

#### Scenario: A planner that omits bound_kind still keeps its promotion
- GIVEN a planner reply whose `default_reading` carries `what` and `bound` but no
  `bound_kind`
- WHEN the field is normalised
- THEN the reading is kept with `bound_kind` set to `other`
- AND one log line is written naming the raw value it actually saw
- AND the promotion proceeds on today's promote path

#### Scenario: An invented bound_kind degrades to other
- GIVEN a `default_reading` with `bound_kind` of a value outside the closed set
- WHEN the field is normalised
- THEN the value `other` is used for all behaviour
- AND the raw value survives into the normalised reading so the log line can name it
- AND no clear is synthesized from it

#### Scenario: An unreadable bot position does not synthesize a clear
- GIVEN `clear_area` with a valid extent
- AND the bot's position cannot be read
- WHEN the subtask's directives are produced at exec time
- THEN no clear is synthesized and today's promote path is taken unchanged

#### Scenario: The promotion does not name the eval task
- GIVEN the rendered plan prompt and the promotion code
- WHEN they are checked
- THEN neither contains an eval task name, task-suite order text, or a reference to
  a specific order
- AND the default-reading instruction is stated in general words

#### The terrain summary is logged once per plan call

The terrain summary requirement above makes the summary present in every planning
call, but nothing records whether it was present or what it held: the `r17o*` logs
carry no line naming it, so its effect had to be inferred from the prompt's token
count. Each planning call SHALL therefore emit ONE information line reporting the
local terrain summary, so that a later trial can show from the log alone whether the
summary reached the planner.

The line MUST report the summary as given to the planner (or that it was
unavailable), MUST be at information level, MUST NOT include individual block
positions from the read other than the bot sight line's one nearest position
per kind (`The planner's world state carries bot sight (supersedes the sampled
terrain summary)` requirement), and MUST NOT change the summary's content. It is a record,
not a second consumer: it MUST NOT alter the plan, and its failure MUST NOT fail the
plan.

#### Scenario: A plan call logs the terrain summary it used
- GIVEN a planning call where the local terrain summary was available
- WHEN the call is made
- THEN exactly one information line reports that summary
- AND the summary sent to the planner is unchanged by the logging

#### Scenario: A plan call logs that the summary was unavailable
- GIVEN a planning call where the terrain read failed, timed out, or returned nothing
- WHEN the call is made
- THEN one line records that the terrain summary was unavailable
- AND the plan proceeds unchanged

#### An ask that offers no default is unfixed by design

Two of the five `r17o*` clarifies named no bounded reading and asked an open question
(`r17o4`, `r17o5`). This change does not fix them and MUST NOT try to: with no safe
reading offered by the planner, asking is the honest answer, and the product has no
basis for inventing a bound the model would not stand behind. Making a bot act anyway
would reintroduce the invented-plan failure that the clarify exit exists to prevent
(Tiller's "go get some stuff" becoming a fabricated loot-village plan).

The behaviour is therefore specified, not merely left: an ask carrying no
`default_reading` asks the player, and that is correct. The next trial run SHALL
measure how many asks land in this class, so the residual is known rather than
assumed.

#### Scenario: An ask with no default is measured, not suppressed
- GIVEN a trial run of the place-bounded order
- WHEN the plans are made
- THEN asks carrying a `default_reading` are promoted to plans
- AND asks carrying none still ask the player
- AND the run reports both counts separately
