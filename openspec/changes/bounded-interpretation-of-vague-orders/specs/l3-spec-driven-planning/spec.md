# Delta for l3-spec-driven-planning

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
