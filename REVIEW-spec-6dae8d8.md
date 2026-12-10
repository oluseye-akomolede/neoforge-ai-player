# Spec review — o1 + survive_night deltas at 6dae8d8

Scope: spec text only, as the row states. Two delta files, no code:

    openspec/changes/bounded-interpretation-of-vague-orders/specs/l3-spec-driven-planning/spec.md
    openspec/changes/survive-night-reachable/specs/bot-task-evals/spec.md

Row: `qitem-20261210041206-a5766a31443438f7`.

**Verdict: PASS.**

---

## Validation

Run in `~/minecraft-wt-deepseek/neoforge-ai-player`, the worktree holding the rev:

| command | result |
|---|---|
| `openspec validate bounded-interpretation-of-vague-orders --strict` | valid |
| `openspec validate survive-night-reachable --strict` | valid |

## Delta headers — no silent drops

`l3-spec-driven-planning` delta is `## MODIFIED Requirements`. Every scenario
live at `90edb7b` is still present at `6dae8d8` (6 carried), and two are added:

    + An order with a determinate subject and an unbounded extent is acted on
    + The rendered place clause states no action-boundedness precondition

Nothing removed, nothing renamed to hide a drop.

`bot-task-evals` delta is `## ADDED Requirements` throughout: two new
requirements, four new scenarios, and the existing zero-subtask requirement is
referenced but not altered.

---

## o1 — the diagnosis is right, and I verified it rather than reading it

The delta's central claim is a wording contradiction in the rendered prompt. I
checked both halves at `90edb7b`:

- `agent/l3_planner.py:701-708` does say an ask with a determinate referent and
  no stated bound is answerable, and names exactly this shape: *"chop down all
  the trees around here ... are answerable: pick a finite, sensible reading"*.
- `agent/l3_planner.py:712-713` does read *"A named PLACE you cannot find on a
  map is answerable the same way **when the action it carries is bounded**."*

Both quotes are verbatim from the file, not paraphrased.

**The measured evidence is real.** All four logs exist and carry exactly the
line cites the delta gives:

| log | cited | actual `grep -n 'planning declined (clarify)'` |
|---|---|---|
| r7o1 | :66 | 66 |
| r7o2 | :64 | 64 |
| r7o3 | :66 | 66 |
| r7o4 | :68 | 68 |

And the model's own words name the mechanism the delta claims. r7o4:68:

> `planning declined (clarify): 'our current island' is unbound — ... and`
> `'mine all blocks' has no stated bound (radius, height, or which blocks).`

That is the action-extent precondition being read as unmet, in the model's own
output. The spec is not speculating about why the trials failed; it is quoting
the failure.

**The rule the delta states is the correct one.** Determinacy belongs to the
subject. An action with a determinate subject and an unbounded extent is the
case the existing rule already covers (`"all the trees around here"`), and the
place clause's precondition was reading the same question a second way. Stating
it once, as a property of the subject, removes the contradiction rather than
papering over it.

## survive_night — the root cause is confirmed at the code

The delta says the eval pod offers script mode but carries no runner token. I
traced that through the actual pod construction:

- `agent/testing/pod-template.yaml:204-205` sets `SCRIPT_RUNNER_URL`.
- `agent/testing/eval_world.py:500-507` appends `SCRIPT_BOTS` = the bot name.
- `agent/testing/pod-template.yaml` contains **zero** occurrences of
  `RUNNER_TOKEN`.
- `agent/planner.py` `script_mode` returns `offered=True` only when the bot is
  named **and** a runner URL is set — both hold, so the pod genuinely offers a
  surface it cannot execute.

So the diagnosis is exact: `offered=True` with no token, and the runner refuses
at the bind. All five trial logs carry the matching lines:

- `dry tick failed (no runner token configured (RUNNER_TOKEN unset) ...); not binding the written script`
- `script bind refused with no steps to run; failing the goal rather than reporting it complete`

5 of 5, both lines.

**The three things the row asks me to confirm:**

1. *The secret is bound by reference only.* Confirmed. The production
   deployment (`deploy/agent-deployment.prod-step4.yaml:76-79`) binds
   `RUNNER_TOKEN` via `secretKeyRef` to `agent-script-runner-token` / `minecraft`
   with no `value:` field. `agent/config.py:20-22` documents that the value is
   never logged. The delta copies no value into spec, repo or report, and the
   eval template already uses `secretKeyRef` seven times, so the recommended
   option fits the existing pattern rather than inventing one.

2. *The startup assertion offered-implies-token.* Confirmed as a requirement in
   the delta, and it is the right shape: the mismatch reddens the pod at boot
   rather than becoming five `bad_plan` trials. The code already has the
   machinery to tell the two misconfigurations apart (`script_tick.py:1319-1320`
   distinguishes no-runner from no-token by its own message), so the assertion
   has a real predicate behind it, not a stub.

3. *The fallback does not let a genuinely empty plan close complete.* Confirmed
   against the existing guards in `plan_orchestrator.py`, which both fail rather
   than complete: `:407-427` (`script bind refused` → failed) and `:440-460`
   (`empty_plan` → failed). The delta's fallback re-asks for a step plan; if
   that second plan is also empty it lands in the same `empty_plan` guard and
   fails. The requirement text says exactly that, and the scenario
   *"A fallback with no work still fails honestly"* pins it.

## Line cites

Every code cite in both deltas resolves at `90edb7b`:

| cite | resolves to |
|---|---|
| `l3_planner.py:701-708` | the determinate-referent-is-answerable clause |
| `l3_planner.py:712-713` | the place clause with the bounded precondition |
| `planner.py:271` | `def script_mode(...)` |
| `script_tick.py:881` | `no runner token configured (RUNNER_TOKEN unset)` |
| `l3_planner.py:863` | `bot_name, dimensions=dim_lines, offered=offered` (the arg into `render_plan_prompt`) |
| `config.py:22` | `RUNNER_TOKEN = os.getenv("RUNNER_TOKEN", "")` |
| `deploy/...prod-step4.yaml:76` | the `secretKeyRef` block |

One note, not a defect: `script_tick.py:881` is the *wording* function; the
branch that decides is at `:1319-1320`. A spec citing the sentence rather than
the condition is normal and fine — I record it only so a later reader does not
mistake 881 for the decision point.

I also checked the cites the deltas make that are less central, and two needed
correcting in *my* first draft rather than in the delta: `config.py:22` is the
`RUNNER_TOKEN` binding (I had it right), and `l3_planner.py:863` is the
`offered=offered` argument, not the `script_mode` call, which is at `:861`. The
delta cites 863 for "passes `offered` into `render_plan_prompt`", which is
exactly what 863 is.

## Scope discipline

The row says "no code in this change; review the spec text only", and that is
true of the commit: two spec files, `git diff --name-status 90edb7b 6dae8d8`
shows no code paths. I checked the code anyway because both deltas make
factual claims about it, and a spec review that validates syntax without
checking the referents is not a review.

## Carried forward

Neither delta is implemented yet — both are requirements the builder will
implement against. Nothing here claims the trials now pass; the o1 clarify gate
and the script fallback still need code and a live trial. That is the builder's
next step, and task 3b.3 remains open on the survive_night change.
