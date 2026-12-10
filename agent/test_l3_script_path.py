"""a2: the planner's script output reaches the real L3 goal path.

These are the wire-level and orchestrator-level tests for the spec delta
"ai-written-scripts" requirements added in a2:

  - "The Script Output Reaches The L3 Goal Path"
  - "The Planner Writes A Script For Repeating Or Conditional Goals"
  - "Exactly One Driver Per Goal"
  - "Binding A Script Is Atomic Against The Bot's Tick"

Each test carries a KILLS: comment naming the wrong implementation it catches.
A test whose KILLS comment cannot be discharged by a concrete mutant is a test
that is not testing what it claims.
"""

import ast
import json
import os
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Importing the sibling module installs the stub modules agent.py needs at
# module scope (psycopg2, fastapi, ...). Reusing it rather than copying the
# stub list keeps the two in step if agent.py's imports change.
import test_agent_script_branch  # noqa: F401
import l3_planner


# ── the strip helper ───────────────────────────────────────────────────────

class TestScriptBlockExtraction(unittest.TestCase):
    """`l3_planner.extract_script_block` reads the reply of the SECOND,
    non-JSON planner call and returns the script alone.

    The script is fetched in its own call, never in the plan call. That is what
    keeps `format: json` on the plan (the common step-list path is unchanged)
    and what makes a malformed script cost the script and nothing else: the
    plan from the first call is already parsed before this runs. The earlier
    single-call design failed the 2026-11-20 15:57Z trial for exactly the
    reason this avoids.
    """

    def test_a_fenced_block_is_extracted(self):
        """KILLS: a helper that returns the whole reply (fence included), which
        would be bound as JavaScript and fail the dry tick."""
        import l3_planner
        script = "while (true) { api.do('feed'); }"
        got = l3_planner.extract_script_block("```js\n" + script + "\n```")

        self.assertEqual(got, script)

    def test_a_multiline_quoted_tabbed_script_round_trips(self):
        """KILLS: a fence regex that does not span newlines (no DOTALL) or that
        stops at the first inner quote/brace, truncating the script it binds.

        This is the 15:57Z script's shape: multi-line, a tab, both quote kinds,
        an apostrophe and braces. It arrived inside a JSON string then and
        broke the plan; here it arrives in its own reply and must round-trip
        byte-identically."""
        import l3_planner
        script = (
            "function tick(ctx) {\n"
            "\tconst say = \"it's full\";   // tab, quotes, apostrophe\n"
            "\tapi.do({ skill: 'STORE_ALL' });\n"
            "\tif (ctx.ticks > 10) { api.say(say); }\n"
            "}"
        )
        got = l3_planner.extract_script_block(
            "```js\n" + script + "\n```")

        self.assertEqual(got, script,
                         "the script did not round-trip byte-identically")

    def test_a_javascript_fence_tag_is_accepted(self):
        """KILLS: a regex that only accepts ```js and returns None for
        ```javascript, silently treating a script the model wrote as absent."""
        import l3_planner
        got = l3_planner.extract_script_block(
            "```javascript\napi.do('x');\n```")

        self.assertEqual(got, "api.do('x');")

    def test_no_block_means_no_script(self):
        """KILLS: a helper that returns prose as if it were a script, which
        would then be bound and fail the dry tick for a goal that never asked
        for one."""
        import l3_planner
        self.assertIsNone(l3_planner.extract_script_block("I cannot write that."))
        self.assertIsNone(l3_planner.extract_script_block(""))

    def test_a_present_but_empty_block_is_not_a_script(self):
        """KILLS: a helper that returns '' for an empty block, which is
        truthy-checked downstream as 'the planner wrote one' and then fails the
        dry tick for no reason."""
        import l3_planner
        self.assertIsNone(l3_planner.extract_script_block("```js\n   \n```"))

    def test_prose_around_the_block_is_ignored(self):
        """KILLS: a helper that requires the reply to be exactly one fence,
        which would discard a usable script when the model adds a courtesy
        sentence. The prompt asks for a bare block; a model that adds one
        anyway should not lose the script."""
        import l3_planner
        got = l3_planner.extract_script_block(
            "Here is your script:\n```js\napi.do('x');\n```\nEnjoy.")

        self.assertEqual(got, "api.do('x');")

class TestCallPlanTwoCalls(unittest.TestCase):
    """The plan call keeps JSON mode and its reply shape, gaining one optional
    `wants_script` boolean. A second, non-JSON call fetches the script only when
    that flag is true. A step-list goal therefore sees the same mode, prompt and
    reply shape as before, and its record is unchanged apart from the flag."""

    def _reply(self, content):
        """`content` is a dict (JSON-encoded) or the exact reply text."""
        body = content if isinstance(content, str) else json.dumps(content)
        resp = mock.Mock()
        resp.raise_for_status = mock.Mock()
        resp.json = mock.Mock(return_value={"message": {"content": body}})
        return resp

    def _drive(self, plan_reply, script_reply=None):
        """Run call_plan with a faked transport, recording every call."""
        import l3_planner
        calls = []
        replies = [self._reply(plan_reply)]
        if script_reply is not None:
            replies.append(self._reply(script_reply))

        def fake_post(url, json=None, timeout=None, **kw):
            calls.append(json)
            return replies[len(calls) - 1]

        logged = []

        def fake_log_call(**kw):
            logged.append(kw)
            return "call-%d" % len(logged)

        # This class is about the two-call shape, so the bot must actually be
        # offered scripts: call_plan now declines the fetch for a bot outside
        # SCRIPT_BOTS even when wants_script is set, because a prompt is not a
        # contract. The gate itself is covered in test_script_mode_gate.
        env = {"SCRIPT_BOTS": "Scout", "SCRIPT_RUNNER_URL": "http://runner.test"}
        with mock.patch.object(l3_planner.requests, "post", side_effect=fake_post), \
             mock.patch.object(l3_planner.trajectory_log, "log_call",
                               side_effect=fake_log_call), \
             mock.patch.dict(os.environ, env):
            plan = l3_planner.call_plan("m", "Scout", "keep the furnace fed")
        return plan, calls, logged

    PLAN = {"task": "keep the furnace fed",
            "subtasks": [{"id": 1, "description": "feed", "criteria": "fed"}]}

    def test_a_step_list_goal_makes_exactly_one_call(self):
        """KILLS: making the script call unconditionally, or on any falsy-flag
        check that also fires when the field is merely absent. The delta says a
        wants_script=false reply makes exactly one call, and the common
        step-list path must not pay for the rare scripted one."""
        plan, calls, _ = self._drive(dict(self.PLAN))

        self.assertEqual(len(calls), 1,
                         "a step-list goal made %d planner calls; the delta "
                         "requires exactly one" % len(calls))

    def test_the_plan_call_stays_in_json_mode(self):
        """KILLS: dropping format:json for every plan to make room for a
        script, which is the design that failed the 2026-11-20 trial: it put
        the common path at risk to serve the rare one."""
        _, calls, _ = self._drive(dict(self.PLAN))

        self.assertEqual(calls[0].get("format"), "json",
                         "the plan call lost JSON mode")

    def test_wants_script_true_triggers_a_second_non_json_call(self):
        """KILLS: ignoring wants_script, so a scripted goal never fetches its
        script and the feature is inert."""
        plan, calls, _ = self._drive(
            dict(self.PLAN, wants_script=True),
            "```js\napi.do('feed');\n```")

        self.assertEqual(len(calls), 2, "wants_script did not trigger a call")
        self.assertNotIn("format", calls[1],
                         "the script call used JSON mode; the reply is a fenced "
                         "JS block, not a JSON document")
        self.assertEqual(getattr(plan, "script", None), "api.do('feed');")

    def test_the_script_never_reaches_the_plan_record(self):
        """KILLS: attaching the script before logging, or logging the raw text
        before it is extracted — either puts the script in response_raw, the
        field build_dpo_dataset.py:89-93 trains on verbatim."""
        _, _, logged = self._drive(
            dict(self.PLAN, wants_script=True),
            "```js\napi.do('feed');\n```")

        plan_record = logged[0]
        self.assertNotIn("api.do", plan_record["response_raw"],
                         "the script reached response_raw — the field DPO trains on")
        self.assertNotIn("api.do", json.dumps(plan_record["parsed"] or {}),
                         "the script reached the parsed object")

    def test_an_unusable_script_reply_costs_only_the_script(self):
        """KILLS: raising or failing the goal when the script call returns
        prose or nothing. The plan is already parsed; a bad script means the
        goal runs its steps, which is the pre-a2 behaviour."""
        plan, calls, _ = self._drive(
            dict(self.PLAN, wants_script=True), "I cannot write that.")

        self.assertEqual(len(calls), 2)
        self.assertIsNone(getattr(plan, "script", None))
        self.assertEqual(len(plan.subtasks), 1,
                         "the plan did not survive an unusable script reply")

    def test_a_truncated_script_call_costs_only_the_script(self):
        """KILLS: letting TruncatedAnswer (or a non-JSON body) escape call_script.

        answer_text raises TruncatedAnswer when the model hits its budget with
        an empty answer. Propagating that would fail the whole goal for a
        script problem — but the plan from the first call is already parsed, so
        a truncated script must mean 'no script', not 'no goal'."""
        import l3_planner
        calls = []
        plan_resp = self._reply(dict(self.PLAN, wants_script=True))
        trunc_resp = mock.Mock()
        trunc_resp.raise_for_status = mock.Mock()
        trunc_resp.json = mock.Mock(
            return_value={"message": {"content": ""},
                          "done_reason": "length"})

        def fake_post(url, json=None, timeout=None, **kw):
            calls.append(json)
            return plan_resp if len(calls) == 1 else trunc_resp

        with mock.patch.object(l3_planner.requests, "post", side_effect=fake_post), \
             mock.patch.object(l3_planner.trajectory_log, "log_call",
                               return_value="c"), \
             mock.patch.dict(os.environ, {"SCRIPT_BOTS": "Scout",
                                          "SCRIPT_RUNNER_URL": "http://runner.test"}):
            plan = l3_planner.call_plan("m", "Scout", "keep the furnace fed")

        self.assertEqual(len(calls), 2, "the script call was not made")
        self.assertIsNone(getattr(plan, "script", None))
        self.assertEqual(len(plan.subtasks), 1,
                         "a truncated script reply took the plan down with it")

    def test_a_step_list_record_is_unchanged_apart_from_the_flag(self):
        """KILLS: altering the logged response_raw or parsed for a script-free
        reply — the delta's 'sees exactly what it sees now'."""
        _, _, logged = self._drive(dict(self.PLAN))

        self.assertEqual(logged[0]["response_raw"], json.dumps(self.PLAN),
                         "a script-free reply's logged text was altered")


# ── the prompt rule ────────────────────────────────────────────────────────

class TestThePlanPromptStatesWhenToScript(unittest.TestCase):
    """The delta requires the prompt to say the same thing as the spec, not
    leave the choice to preference."""

    def test_the_prompt_names_repeating_goals_as_scripts(self):
        """KILLS: a prompt that describes the script field's syntax but never
        says when to use it — the planner then has a capability and no rule."""
        import l3_planner
        prompt = l3_planner._PLAN_SCRIPT_SECTION.lower()
        self.assertIn("keep the furnace fed", prompt,
                      "the prompt does not give the repeating-goal example")
        self.assertIn("repeating", prompt)
        self.assertIn("one-shot", prompt)

    def test_the_prompt_forbids_scripts_for_one_shot_goals(self):
        """KILLS: a prompt that lists only script cases, so the planner
        scripts 'craft 8 iron ingots'."""
        import l3_planner
        prompt = l3_planner._PLAN_SCRIPT_SECTION.lower()
        # The one-shot examples the lead named must appear as step-list cases.
        self.assertIn("go to", prompt)
        self.assertIn("craft", prompt)

    def test_the_prompt_plans_an_unbounded_ask_instead_of_clarifying(self):
        """KILLS: the old clause, which said clarify 'when the task is too
        vague to act on' and gave only no-referent examples. Measured on the
        12-04 frontier 14x5: o1 clarified 5/5 asking 'which coordinates should
        I mine out' of an order that already said 'our current island'."""
        import l3_planner
        prompt = l3_planner._PLAN_SYSTEM_PROMPT.lower()
        prompt = " ".join(prompt.split())
        self.assertIn("determinate referent", prompt,
                      "the prompt does not draw the referent/no-referent line "
                      "that decides plan-vs-clarify")
        # The rule's SHAPE must be stated in generic terms. It must NOT name
        # the eval orders themselves -- test_no_prompt_quotes_a_task_suite_order
        # _or_its_output enforces that, and this test must not re-introduce it.
        self.assertIn("no stated bound", prompt,
                      "the prompt does not name the under-specified shape "
                      "(a referent with no bound) that still gets a plan")
        self.assertIn("plan it", prompt)
        self.assertIn("finite", prompt)

    def test_the_prompt_asks_for_the_reading_in_its_own_field(self):
        """KILLS: losing the default_reading instruction from the prompt.

        The promotion seam is inert without it: the orchestrator reads
        e.default_reading, and if the prompt stops telling the model to fill
        that field, promotion still passes every other test and never fires in
        production -- a silent failure that reads exactly like the r17 symptom
        the feature exists to cure (the model names a reading in prose and the
        bot asks anyway).

        Pins the INSTRUCTION, not the seam (test_promote_default_reading covers
        the seam). Two things must survive any reword: the field is offered in
        the output schema, and a clarify that can name a reading is told to put
        it in that field rather than only in its reason string."""
        import l3_planner
        prompt = " ".join(l3_planner._PLAN_SYSTEM_PROMPT.lower().split())
        self.assertIn("default_reading", prompt,
                      "the prompt no longer offers default_reading in the "
                      "clarify schema; the promotion seam would ship inert")
        self.assertIn("rather than only in your", prompt,
                      "the prompt no longer tells the model to put the reading "
                      "in the field rather than only in the reason text, so a "
                      "named default stays a question")

    def test_the_place_clause_is_not_gated_on_a_bounded_action(self):
        """KILLS: ecf8422's wording, which made the place reading answerable
        only 'when the action it carries is bounded'. That gate contradicts the
        subject-determinacy rule above it and re-opened the o1 clarify: a named
        place with a determinate referent, offline in an order carrying 'all',
        was read as unbounded and clarified 4/4 (r7o). Determinacy is a property
        of the SUBJECT (a place holding the bot), never of the action's extent;
        'all of X around here' is a finite extent the bot picks."""
        import l3_planner
        prompt = " ".join(l3_planner._PLAN_SYSTEM_PROMPT.lower().split())
        # The old precondition, whitespace-normalised so a line-wrapped mutant
        # cannot survive on a raw-substring accident.
        self.assertNotIn("when the action it carries is bounded", prompt,
                         "the place clause still gates on a bounded action; "
                         "that is the ecf8422 defect that re-opened o1")
        # The rule that replaces it: an 'all' quantity is a finite extent the
        # bot chooses, not an unbounded one it must ask about.
        self.assertIn("finite extent you pick", prompt,
                      "the prompt no longer says an 'all' quantity is a finite "
                      "extent the bot picks")
        self.assertIn("even when it says", prompt)

    def test_the_prompt_keeps_the_no_referent_ask_a_clarify(self):
        """KILLS: over-tightening. 'go get some stuff' MUT still clarify --
        the narrowing must not turn a genuinely unanswerable ask into a
        fabricated plan."""
        import l3_planner
        prompt = l3_planner._PLAN_SYSTEM_PROMPT.lower()
        self.assertIn("go get some stuff", prompt)
        self.assertIn("only when the task", prompt,
                      "the clarify clause is no longer restricted; an "
                      "unrestricted reading re-opens the o1 over-application")
        # The old over-broad phrase must be gone, or the model reads the
        # narrower rule as a restatement of it. Normalise whitespace: the
        # clause is line-wrapped in source, so a raw substring test would pass
        # on the mutant by accident.
        self.assertNotIn("when the task is too vague to act on",
                         " ".join(prompt.split()))

    def test_no_prompt_quotes_a_task_suite_order_or_its_output(self):
        """KILLS: dc6e37a, which taught to the test. The plan prompt quoted
        'mine all of the blocks on our current island' and 'survive one night'
        verbatim -- two eval orders -- and 'I have no record of an area I
        cleared', which is o3's exact recorded output. A model shown the string
        it must answer measures recognition, not the rule.

        Derived from the suite, not a copy of it: every order_text in
        task_suite.py, and every 6+ word run of one, is forbidden in ANY L3
        system prompt. A prompt may restate the SHAPE of such an order; it may
        not hand the model the string."""
        import l3_planner
        from testing import task_suite

        # Enumerate by PATTERN, not a hand-kept list: the lead said "any L3
        # system prompt", and a list would silently miss a new one -- the same
        # enumeration-can't-out-generalize failure this suite already hit.
        prompts = {
            name: " ".join(getattr(l3_planner, name).lower().split())
            for name in dir(l3_planner)
            if name.endswith("_PROMPT") and name.isupper()
            and isinstance(getattr(l3_planner, name), str)
        }
        self.assertGreaterEqual(len(prompts), 5,
                                f"only {sorted(prompts)} found; the prompt "
                                f"naming pattern is wrong")

        orders = []
        for task in task_suite.TASKS:
            text = getattr(task, "order_text", None)
            if text:
                orders.append((getattr(task, "name", "?"), text))
        self.assertGreaterEqual(len(orders), 10,
                                "the suite yielded no orders to check against")

        leaks = []
        for name, order in orders:
            word_runs = self._runs_of_6_plus_words(order)
            for prompt_name, prompt in prompts.items():
                for run in word_runs:
                    if run in prompt:
                        leaks.append(f"{prompt_name} quotes {name}: {run!r}")
        self.assertEqual([], leaks,
                         "a prompt may state the SHAPE of an eval order, "
                         "never the string (or a 6+ word run of it):\n  "
                         + "\n  ".join(leaks))

    @staticmethod
    def _runs_of_6_plus_words(text, n=6):
        """Contiguous n-word runs of `text`, whitespace-normalised and lower."""
        words = " ".join(text.lower().split()).split(" ")
        if len(words) < n:
            return [" ".join(words)] if words else []
        return [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)]

    def test_the_prompt_forbids_asserting_a_fact_outside_the_state(self):
        """KILLS: o3's clarify reason. L3 reads no work history, so
        'I have no record of an area I cleared' (measured 5/5) is a fact about
        the world drawn from a gap in the bot's own memory."""
        import l3_planner
        prompt = l3_planner._PLAN_SYSTEM_PROMPT.lower()
        prompt = " ".join(prompt.split())
        self.assertIn("never claim a fact you were not given", prompt)
        # States the SHAPE (do not assert the absence of an unviewed fact),
        # not o3's recorded sentence. The verbatim form is forbidden by
        # test_no_prompt_quotes_a_task_suite_order_or_its_output.
        self.assertIn("do not assert the absence", prompt,
                      "the prompt does not forbid the false-absence shape "
                      "o3 produced")

    def test_the_prompt_formats_without_a_missing_key(self):
        """KILLS: adding prose with a bare {brace} to a .format() template,
        which raises KeyError on every planner call."""
        import l3_planner
        out = l3_planner._PLAN_SYSTEM_PROMPT.format(
            bot_name="Scout", persona="generalist", dimensions="",
            skills="", script_section="", snapshot_schema=l3_planner._SNAPSHOT_SCHEMA)
        self.assertIn("Scout", out)


# ── the planner is given the snapshot schema ───────────────────────────────

class TestThePlannerIsGivenTheSnapshotSchema(unittest.TestCase):
    """Row c05ac362: scripts invented world time. The planner wrote
    "it's getting dark -- overworld time is 0 (night)" in daylight because it
    had no clock and was never told what the snapshot carries. This asserts the
    RENDERED prompt, through production's renderer -- a test that re-encoded
    the format would pass while the prompt shipped a literal placeholder.
    """

    def _offered(self):
        import l3_planner
        return l3_planner.render_plan_prompt("Scout", offered=True)

    def _not_offered(self):
        import l3_planner
        return l3_planner.render_plan_prompt("Scout", offered=False)

    def test_the_schema_reaches_the_prompt(self):
        out = self._offered()
        self.assertIn("s.state.health", out)
        self.assertIn("s.state.world.day_time", out)
        self.assertIn("s.state.world.is_night", out)

    def test_the_placeholder_never_survives(self):
        """KILLS: passing the section through un-substituted, which shipped
        the literal text {snapshot_schema} to the model (caught by rendering
        it once, not by reading the code twice)."""
        for out in (self._offered(), self._script()):
            self.assertNotIn("{snapshot_schema}", out)

    def test_the_fields_the_old_prompt_invented_are_not_offered(self):
        """KILLS: restoring the fictional s.self / s.bots schema. The words may
        appear in prose that says they do NOT exist -- that sentence is the fix
        -- so assert on the schema lines, not on a bare substring."""
        for out in (self._offered(), self._not_offered()):
            self.assertNotIn("s.self,", out)
            self.assertNotIn("s.self =", out)
            self.assertNotIn("s.bots,", out)

    def test_a_non_offered_bot_is_not_taught_the_schema(self):
        out = self._not_offered()
        self.assertNotIn("s.state.health", out)
        self.assertNotIn("exactly what it carries", out)

    def test_the_prompt_forbids_estimating_an_absent_fact(self):
        out = self._offered()
        self.assertIn("MUST NOT estimate", out)

    def _script(self):
        import l3_planner
        return l3_planner._SCRIPT_SYSTEM_PROMPT.format(
            bot_name="Scout", persona="generalist", skills="",
            script_surface=l3_planner._SCRIPT_SURFACE,
            snapshot_schema=l3_planner._SNAPSHOT_SCHEMA)


# ── exactly one driver ─────────────────────────────────────────────────────

class TestExactlyOneDriver(unittest.TestCase):
    """When call_plan's reply carries a script, the orchestrator must not also
    execute that reply's steps. Both issuing directives at one bot is the
    double-dispatch the requirement exists to prevent."""

    def _run(self, script_present, on_script_returns=True):
        import plan_orchestrator
        from plan_schema import Plan, Subtask

        steps_dispatched = []
        calls = []

        plan = Plan(
            task="keep the furnace fed", bot="Scout",
            created_at="2026-11-20T00:00:00",
            status="executing",
            subtasks=[Subtask(id=1, description="feed it", criteria="fed")],
            current_subtask_id=1,
        )
        if script_present:
            plan.script = "api.do('feed');"

        def fake_call_plan(*a, **kw):
            return plan

        def dispatch(directive):
            # Phase 2 executes through this. Any call means the step list ran.
            steps_dispatched.append(directive)
            return "COMPLETED"

        def on_script(p, source):
            calls.append(source)
            return on_script_returns

        with mock.patch.object(plan_orchestrator.l3_planner, "call_plan",
                               side_effect=fake_call_plan), \
             mock.patch.object(plan_orchestrator.l3_planner, "call_exec",
                               side_effect=lambda *a, **kw: (
                                   [{"kind": "MINE",
                                     "target": "minecraft:oak_log", "count": 1}],
                                   None)), \
             mock.patch.object(plan_orchestrator.l3_planner, "call_replan",
                               side_effect=lambda *a, **kw: Subtask(
                                   id=99, description="retry", criteria="fed")), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.plan_store, "archive") as archive, \
             mock.patch.object(plan_orchestrator.trajectory_log, "log_plan_close"):
            result = plan_orchestrator.execute_task(
                bot_name="Scout", model="m", task="keep the furnace fed",
                dispatch_fn=dispatch,
                world_state_fn=lambda: "",
                on_script=on_script,
            )
        self.archive = archive
        return result, steps_dispatched, calls

    def test_a_script_reply_does_not_execute_the_steps(self):
        """KILLS: running phase 2 regardless of the script, so the script's
        ticks and L3 EXEC both drive the bot."""
        result, dispatched, calls = self._run(script_present=True)
        self.assertEqual(len(calls), 1, "on_script was not called")
        self.assertEqual(calls[0], "api.do('feed');")
        self.assertEqual(dispatched, [],
                         "the step list executed even though the script took "
                         "the goal — two drivers on one bot")
        # NOT "complete": no subtask ran, so claiming success would be a false
        # win and would skip the honest-finalize guard.
        # NOT "handed_over" either (r8s1): the bind proves the script STARTED,
        # not that the goal is met. A waiting script reports done:false every
        # tick, so the plan stays open until the script itself closes the goal.
        self.assertEqual(result.status, "executing",
                         "a bind must not close the plan: the script has not "
                         "reported done, and closing here unbinds the script "
                         "before its wait can end (r8s1: one tick, then eight "
                         "'Standing by' to the deadline)")
        self.assertTrue(result.meta.get("handed_to_script"),
                        "the goal did not record the handover")
        self.assertFalse(self.archive.called,
                         "a plan whose script has only STARTED was archived: "
                         "archive means the goal is over, and this goal is "
                         "still waiting on its script (r8s1)")

    def test_a_script_free_reply_still_executes_its_steps(self):
        """KILLS: skipping phase 2 whenever the plan object exists, or
        treating an absent script as a handover."""
        result, dispatched, calls = self._run(script_present=False)
        self.assertEqual(calls, [], "on_script ran for a script-free reply")
        self.assertTrue(dispatched, "the step list did not execute")
        self.assertFalse(result.meta.get("handed_to_script"))

    def test_a_refused_script_falls_back_to_a_step_plan(self):
        """KILLS: the raw failure path. When the planner answered
        `wants_script: true` but the bind was refused (RUNNER_TOKEN unset ->
        script_tick.py:1319-1320) and the plan carries no subtasks, the goal
        must be re-planned ONCE with the script surface withheld and driven by
        its steps -- not failed as an empty plan. Observed live: survive_night
        5/5 bad_plan, script bind refused with no steps to run."""
        import plan_orchestrator
        from plan_schema import Plan, Subtask

        empty = Plan(
            task="survive the night", bot="Scout",
            created_at="2026-12-10T00:00:00",
            status="executing",
            subtasks=[],               # the planner wanted a script, got none
            current_subtask_id=0,
        )
        # Model the REAL refused bind: l3_planner sets plan.script when the
        # script call built one (l3_planner:1008) and a refused bind does not
        # clear it, so planner_script is truthy and the old early-return at
        # plan_orchestrator "planner_script and not plan.subtasks" fired for
        # exactly this plan. Without this attribute the test models a plan that
        # never asked for a script -- a branch that cannot reach the bug
        # (reviewer 06197fd).
        empty.script = "while (true) { behave(); }"
        stepped = Plan(
            task="survive the night", bot="Scout",
            created_at="2026-12-10T00:00:01",
            status="executing",
            subtasks=[Subtask(id=1, description="build a shelter",
                              criteria="a roof over the bot")],
            current_subtask_id=1,
        )
        seen = {"calls": 0, "overrides": []}

        def fake_call_plan(*a, **kw):
            seen["calls"] += 1
            seen["overrides"].append(kw.get("offered_override"))
            # First plan: wants a script, no steps. Fallback re-plan (offered
            # withheld): a real step plan.
            if kw.get("offered_override") is False:
                return stepped
            return empty

        dispatched = []

        def dispatch(directive):
            dispatched.append(directive)
            return "COMPLETED"

        with mock.patch.object(plan_orchestrator.l3_planner, "call_plan",
                               side_effect=fake_call_plan), \
             mock.patch.object(plan_orchestrator.l3_planner, "call_exec",
                               side_effect=lambda *a, **kw: (
                                   [{"kind": "MINE",
                                     "target": "minecraft:oak_log", "count": 1}],
                                   None)), \
             mock.patch.object(plan_orchestrator.l3_planner, "call_replan",
                               side_effect=lambda *a, **kw: Subtask(
                                   id=99, description="retry", criteria="ok")), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.plan_store, "archive"), \
             mock.patch.object(plan_orchestrator.trajectory_log,
                               "log_plan_close"):
            result = plan_orchestrator.execute_task(
                bot_name="Scout", model="m", task="survive the night",
                dispatch_fn=dispatch,
                world_state_fn=lambda: "",
            )

        self.assertEqual(seen["calls"], 2,
                         "the fallback did not re-plan exactly once")
        self.assertIn(False, seen["overrides"],
                      "the fallback re-plan did not withhold the script "
                      "surface (offered_override=False)")
        self.assertNotEqual(result.status, "failed",
                            "a script-refused plan with no steps was failed "
                            "instead of re-planned to steps")
        self.assertTrue(result.meta.get("script_refused_fallback"),
                        "the fallback re-plan was not recorded on the plan")
        self.assertTrue(dispatched,
                        "the fallback step plan was not executed")

    def test_a_refused_handover_still_executes_the_steps(self):
        """KILLS: returning early on a failed bind (e.g. a hand-written
        binding won, or the dry tick failed), leaving the goal undriven by
        anything."""
        result, dispatched, calls = self._run(script_present=True,
                                              on_script_returns=False)
        self.assertEqual(len(calls), 1, "the bind was never attempted")
        self.assertTrue(dispatched,
                        "the bind was refused but the steps did not run: the "
                        "goal has no driver at all")


class TestARefusedBindWithNoStepsFailsTheGoal(unittest.TestCase):
    """Prod Mystic 2026-11-22 12:55-13:00Z: the bind was refused for a
    dry-tick timeout, the script reply carried no steps, and the goal
    finalized "complete" -- the player was told nothing and the goal looked
    done. Nothing ran, so "complete" is the one status it cannot be."""

    def _run(self, on_script_returns=False, script_present=True):
        import plan_orchestrator
        from plan_schema import Plan

        steps_dispatched = []
        plan = Plan(
            task="tell me when it gets dark", bot="Scout",
            created_at="2026-11-22T00:00:00",
            status="executing",
            # The shape of a script plan: no steps at all.
            subtasks=[], current_subtask_id=1,
        )
        if script_present:
            plan.script = "api.result('dawn');"

        def dispatch(directive):
            steps_dispatched.append(directive)
            return "COMPLETED"

        with mock.patch.object(plan_orchestrator.l3_planner, "call_plan",
                               side_effect=lambda *a, **kw: plan), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.plan_store, "archive") as archive, \
             mock.patch.object(plan_orchestrator.trajectory_log,
                               "log_plan_close") as log_close:
            result = plan_orchestrator.execute_task(
                bot_name="Scout", model="m", task="tell me when it gets dark",
                dispatch_fn=dispatch,
                world_state_fn=lambda: "",
                on_script=lambda p, s: on_script_returns,
            )
        self.archive = archive
        self.log_close = log_close
        return result, steps_dispatched

    def test_a_refused_bind_with_no_steps_fails_not_completes(self):
        """KILLS: falling through to phase 2 with zero subtasks, where the
        loop's first `current_subtask() is None` marks the plan complete."""
        result, dispatched = self._run(on_script_returns=False)
        self.assertEqual(dispatched, [], "nothing should have been dispatched")
        self.assertEqual(result.status, "failed",
                         "a goal whose script could not start and which had no "
                         "steps to run was reported as %r" % (result.status,))
        self.assertNotEqual(result.status, "complete",
                            "the false success that started the bug")
        self.assertTrue(result.meta.get("script_bind_refused"),
                        "the refusal was not recorded on the plan")
        self.assertIn("could not be started",
                      result.meta.get("script_bind_refused_reason", ""),
                      "the reason does not say the script could not start")

    def test_the_failed_goal_is_archived_and_closed(self):
        """A failure still has to be written and archived. The early-return
        path must not skip the bookkeeping the normal finalize does."""
        self._run(on_script_returns=False)
        self.assertTrue(self.archive.called,
                        "the failed-bind plan was never archived")


# ── the real on_script closure ─────────────────────────────────────────────

class TestTheRealOnScriptClosureReleasesTheHold(unittest.TestCase):
    """The tests above stub `on_script`, which is the production closure that
    actually contains the bind-and-release logic. A stub cannot fail the way
    the real function fails, so these drive the real closure from agent.py
    with a real goal_id.

    The hold is taken at agent.py:683 BEFORE the planner thread starts. If a
    refused bind leaves it set, the orchestrator runs the plan's steps while
    _run_script_tick (:2947) sees the hold and returns SCRIPT_HELD -- the goal
    is driven by steps and its script is blocked at the same time.
    """

    def _run_real_closure(self, bind_returns):
        """Call the real on_script closure with a real hold installed."""
        import agent as agent_mod
        import plan_orchestrator
        from plan_schema import Plan, Subtask

        a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        a.name = "Scout"
        a.model = "m"
        a.profile = {}
        a._lock = threading.Lock()
        a._planner_script = None
        a._script_tick = None
        a._script_loaded = False
        a._script_hold = None
        a._script_hold_seq = 0
        # A BotRunner built through __new__ skips __init__, and __init__ is
        # where the say-dedupe guard is created. Without it the delivery loop
        # raises AttributeError, _run_script_tick swallows it as "tick error,
        # using planner", and the test passes on a path it never reached.
        a._script_say_guard = agent_mod.ScriptSayGuard()
        a._bind_planner_script = mock.Mock(return_value=bind_returns)

        goal_id = a._new_goal_id("Steve", "keep the furnace fed")

        plan = Plan(
            task="keep the furnace fed", bot="Scout",
            created_at="2026-11-20T00:00:00", status="executing",
            subtasks=[Subtask(id=1, description="feed it", criteria="fed")],
            current_subtask_id=1,
        )
        plan.script = "api.do('feed');"
        # Capture the closure agent.py builds by running its real orchestrator
        # branch with execute_task patched to hand us the kwargs. Everything
        # before that call is the production path; only the call itself is
        # stubbed, so the closure under test is the real one.
        captured = {}

        class _Captured(Exception):
            pass

        def fake_execute(**kwargs):
            # Capture and stop: returning normally lets _run_orchestrator run
            # its own failure/release paths, which would clear the hold before
            # the closure under test ever runs and make this a vacuous test.
            captured.update(kwargs)
            raise _Captured()

        # agent.py imports plan_orchestrator inside _run_orchestrator, so
        # patch the module object itself rather than an attribute of agent.
        with mock.patch.object(plan_orchestrator, "execute_task",
                               side_effect=fake_execute):
            try:
                a._run_orchestrator("keep the furnace fed", "Steve",
                                    goal_id=goal_id)
            except _Captured:
                pass

        self.assertIn("on_script", captured,
                      "the orchestrator branch never passed on_script")
        on_script = captured["on_script"]

        # Install the hold NOW, after capture. _run_orchestrator's own
        # `except Exception` calls _end_script_hold on the way out (it treats
        # any crash as terminal, which is correct in production), so a hold
        # taken before the call would already be gone and the test would
        # assert on a state the closure never saw.
        a._begin_script_hold(goal_id, "keep the furnace fed")
        self.assertIsNotNone(a._script_hold, "fixture: the hold was not set")

        # Drive the REAL closure with the real plan.
        handed = on_script(plan, "api.do('feed');")
        return handed, a, goal_id

    def test_a_refused_bind_keeps_the_pre_existing_script_held(self):
        """KILLS: releasing the hold on a refused bind (the 2a79329 version).

        A refused bind means the bot already has a script -- the hand-written
        binding, which is why the bind was refused. Releasing the hold would
        let that script resume and issue directives while the planner's steps
        also drive the bot: two drivers, which "Exactly One Driver Per Goal"
        forbids. The hold is M3-1g: a chat goal beats a running script.
        """
        handed, a, goal_id = self._run_real_closure(bind_returns=False)

        self.assertFalse(handed, "a refused bind must report not-handled")
        self.assertIsNotNone(
            a._script_hold,
            "a refused bind released the hold: the pre-existing hand-written "
            "script resumes and issues directives while the planner's steps "
            "also run -- two drivers on one bot")
        self.assertEqual(a._script_hold["goal_id"], goal_id,
                         "the hold does not name the goal that took it")

    def test_a_successful_bind_releases_the_hold_and_hands_over(self):
        """KILLS: binding without releasing, so the goal's own script is held
        by the goal that asked for it and never ticks."""
        handed, a, goal_id = self._run_real_closure(bind_returns=True)

        self.assertTrue(handed, "a successful bind must report handled")
        self.assertIsNone(a._script_hold,
                          "a successful bind left the goal hold set")


# ── the refused bind, end to end with a real hand-written binding ──────────

class TestRefusedBindAgainstARealHandWrittenBinding(unittest.TestCase):
    """The lead's scenario (15:43Z), driven through real code at every layer.

    Nothing here is stubbed on the path under test:

      - bindings.json and the script file are real files in a tmp dir, and
        SCRIPTS_DIR points at them, so _bind_planner_script refuses the
        planner's script through its OWN hand-written check rather than a
        Mock's return value.
      - _run_script_tick is the real method, so SCRIPT_HELD is the real
        identity object produced by the real hold check.
      - The resume after the goal ends uses the real terminal path
        (_end_script_hold) and then the real _run_script_tick again.

    M3-1g: a chat goal beats a running script. The hold must block the
    hand-written script while the planner's steps run, and the script must
    come back when the goal ends.
    """

    def setUp(self):
        import tempfile
        import agent as agent_mod
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = self._tmp.name
        # A tiny, real script. `api.do` is the only call; it never runs,
        # because the hold returns before the tick is taken.
        script_path = os.path.join(d, "scout.js")
        with open(script_path, "w", encoding="utf-8") as f:
            f.write("api.do('noop');\n")
        with open(os.path.join(d, "bindings.json"), "w", encoding="utf-8") as f:
            json.dump({"Scout": "scout.js"}, f)

        self._old_env = os.environ.get("SCRIPTS_DIR")
        os.environ["SCRIPTS_DIR"] = d
        self.addCleanup(self._restore_env)

        a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        a.name = "Scout"
        a.model = "m"
        a.profile = {}
        a._lock = threading.Lock()
        a._planner_script = None
        a._script_tick = None
        a._script_loaded = False
        a._script_hold = None
        a._script_hold_seq = 0
        # A BotRunner built through __new__ skips __init__, and __init__ is
        # where the say-dedupe guard is created. Without it the delivery loop
        # raises AttributeError, _run_script_tick swallows it as "tick error,
        # using planner", and the test passes on a path it never reached.
        a._script_say_guard = agent_mod.ScriptSayGuard()
        # Real ScriptTick construction talks to the runner over HTTP; the
        # binding decision and the hold check both happen before any tick, so
        # this is only reached if the hold fails to block.
        a._get_script_tick = mock.Mock(
            return_value=mock.Mock(tick=mock.Mock(return_value=(True, [], [], ""))))
        self.a = a
        self.script_path = script_path

    def _capture_real_closure(self, goal_id):
        """Return the real on_script closure from _run_orchestrator.

        Only execute_task is stubbed; everything that builds the closure is
        the production path.
        """
        import plan_orchestrator
        captured = {}

        class _Captured(Exception):
            pass

        def fake_execute(**kw):
            captured.update(kw)
            raise _Captured()

        with mock.patch.object(plan_orchestrator, "execute_task",
                               side_effect=fake_execute):
            try:
                self.a._run_orchestrator("keep the furnace fed", "Steve",
                                         goal_id=goal_id)
            except _Captured:
                pass
        assert "on_script" in captured, "the orchestrator passed no on_script"
        # _run_orchestrator's except-path releases the hold on the way out, so
        # the hold is re-taken here to represent the state the closure sees.
        self.a._begin_script_hold(goal_id, "keep the furnace fed")
        return captured["on_script"]

    def _restore_env(self):
        if self._old_env is None:
            os.environ.pop("SCRIPTS_DIR", None)
        else:
            os.environ["SCRIPTS_DIR"] = self._old_env

    def test_a_hand_written_binding_is_refused_and_held_then_resumes(self):
        """The lead's three checkpoints, in order, all through real code.

        KILLS: releasing the hold on a refused bind (the 2a79329 version). If
        the hold is released there, checkpoint 2 (SCRIPT_HELD while the goal
        runs) returns a normal tick instead and the script issues directives
        while the planner's steps also drive the bot.
        """
        import agent as agent_mod
        a = self.a

        # Checkpoint 0: the real refusal. _bind_planner_script reads the real
        # bindings.json, sees Scout bound, and refuses on its own check.
        self.assertTrue(a._bound_script_path(),
                        "fixture: the hand-written binding was not found")
        self.assertFalse(a._bind_planner_script("api.do('planner');"),
                         "the planner's script was bound over a hand-written "
                         "binding; the hand-written check did not run")

        # The goal arrives and takes the hold (agent.py:683 in production).
        goal_id = a._new_goal_id("Steve", "keep the furnace fed")
        a._begin_script_hold(goal_id, "keep the furnace fed")

        # The orchestrator calls the REAL on_script closure with the planner's
        # script. The closure is where the refused-bind decision lives, so the
        # mutant that releases on refusal only dies if this runs.
        on_script = self._capture_real_closure(goal_id)
        handed = on_script(mock.Mock(), "api.do('planner');")
        self.assertFalse(handed, "the closure claimed the goal was handed over "
                                 "despite the hand-written binding")

        # Checkpoint 2: while the goal runs, the real tick refuses to dispatch
        # the hand-written script.
        result = a._run_script_tick()
        self.assertIs(result, agent_mod.SCRIPT_HELD,
                      "the hand-written script was not held while the goal ran: "
                      f"got {result!r}, so it dispatches alongside the steps")

        # _get_script_tick is a Mock (a real ScriptTick needs WASM, which does
        # not run under this VM's ulimit -v cap -- the lead accepted that
        # boundary at 15:44Z). Assert on its tick() as well as on `called`, so
        # the Mock cannot pass this test vacuously: while the goal holds, the
        # script must not have been ticked at all.
        self.assertFalse(a._get_script_tick.return_value.tick.called,
                         "the hand-written script's tick() ran while the goal "
                         "held the hold: it dispatched alongside the steps")

        # Checkpoint 3: the goal ends via the real terminal path, and the SAME
        # hand-written script runs again.
        self.assertTrue(a._end_script_hold(goal_id),
                        "the terminal path did not release the hold")
        a._script_loaded = False
        result_after = a._run_script_tick()
        self.assertIsNot(result_after, agent_mod.SCRIPT_HELD,
                         "the hand-written script is still held after the goal "
                         "ended: it never resumes")
        self.assertTrue(a._get_script_tick.called,
                        "the resume never reached tick construction")
        # Resuming means exactly one tick() after the release -- not zero (the
        # Mock's return value passed through untouched) and not several (extra
        # ticks from a rebuild loop).
        self.assertEqual(a._get_script_tick.return_value.tick.call_count, 1,
                         "after the goal ended the hand-written script did not "
                         f"tick exactly once: "
                         f"{a._get_script_tick.return_value.tick.call_count}")
        self.assertIsNone(a._script_hold,
                          "the hold outlived the goal: it was never released")

    def test_a_refused_bind_with_no_steps_speaks_to_the_player(self):
        """KILLS: failing the goal silently. The orchestrator marks it failed,
        and if nobody says anything the player still sees a bot that went
        quiet for a goal it was never told about."""
        import agent as agent_mod
        from plan_schema import Plan
        goal_id = self.a._new_goal_id("Steve", "tell me when it gets dark")
        self.a._begin_script_hold(goal_id, "tell me when it gets dark")
        on_script = self._capture_real_closure(goal_id)
        plan = Plan(task="tell me when it gets dark", bot="Scout",
                    created_at="2026-11-22T00:00:00", status="executing",
                    subtasks=[], current_subtask_id=1)
        with mock.patch.object(agent_mod.api, "system_chat") as chat:
            handed = on_script(plan, "api.result('dawn');")
        self.assertFalse(handed, "fixture: the bind should have been refused")
        self.assertTrue(chat.called,
                        "the bind was refused with no steps to run and the "
                        "player was told nothing")
        text = " ".join(str(c) for c in chat.call_args[0])
        self.assertIn("couldn't start", text.lower(),
                      f"the chat line does not say the script could not start: {text!r}")

    def test_a_refused_bind_with_steps_stays_quiet(self):
        """The other direction: when the plan HAS steps, they run and speak
        for themselves. A "couldn't start the script" line there would be a
        false alarm -- the goal is still being driven."""
        import agent as agent_mod
        from plan_schema import Plan, Subtask
        goal_id = self.a._new_goal_id("Steve", "keep the furnace fed")
        self.a._begin_script_hold(goal_id, "keep the furnace fed")
        on_script = self._capture_real_closure(goal_id)
        plan = Plan(task="keep the furnace fed", bot="Scout",
                    created_at="2026-11-22T00:00:00", status="executing",
                    subtasks=[Subtask(id=1, description="feed it",
                                      criteria="fed")],
                    current_subtask_id=1)
        with mock.patch.object(agent_mod.api, "system_chat") as chat:
            handed = on_script(plan, "api.do('feed');")
        self.assertFalse(handed, "fixture: the bind should have been refused")
        self.assertFalse(chat.called,
                         "the player was told the script could not start even "
                         "though the step list still runs the goal")


# ── atomic bind ────────────────────────────────────────────────────────────
class TestBindIsAtomicAgainstTheTick(unittest.TestCase):
    """_bind_planner_script swaps three fields _get_script_tick reads. The swap
    must be invisible half-done to a concurrent tick."""

    def _agent(self):
        agent_mod = _agent_module()
        a = agent_mod.BotRunner.__new__(agent_mod.BotRunner)
        a.name = "Scout"
        a.profile = {}
        a._lock = __import__("threading").Lock()
        a._planner_script = None
        a._script_tick = "OLD-TICK"
        a._script_loaded = True
        a._dry_tick = mock.Mock(return_value=True)
        a._bound_script_path = mock.Mock(return_value="")
        return a

    def test_the_tick_cannot_observe_a_half_applied_bind(self):
        """KILLS: assigning the three fields outside the lock, so a tick
        between them sees the new source with the old cached ScriptTick."""
        a = self._agent()
        seen = []

        real_lock = a._lock

        class SpyLock:
            """Records what a reader would see at the moment the lock is taken
            and released, i.e. every interleaving point of the swap."""
            def __enter__(self):
                real_lock.acquire()
                return self

            def __exit__(self, *exc):
                real_lock.release()
                return False

        a._lock = SpyLock()
        # _get_script_tick consults the latch first. With the bind atomic, a
        # tick entering after the bind rebuilds from the NEW source; it must
        # never return the old cached tick beside the new source.
        a._bind_planner_script("while(true){}")

        self.assertEqual(a._planner_script, "while(true){}")
        self.assertIsNone(a._script_tick,
                          "the latch/source pair was left inconsistent")
        self.assertFalse(a._script_loaded)

    def test_the_bind_holds_the_lock_while_swapping(self):
        """KILLS: a bind that takes no lock at all. Deleting the `with
        self._lock` block leaves this test green ONLY if the swap is also
        indivisible by other means, so it pins the guarantee, not the syntax.
        """
        a = self._agent()
        held = []
        real = threading.Lock()

        class Probe:
            # threading.Lock is a factory function, not a class, so it cannot
            # be subclassed. Wrap a real lock instead: the lock semantics are
            # genuine and the observation is honest.
            def __enter__(self):
                held.append(True)
                real.acquire()
                return self

            def __exit__(self, *exc):
                real.release()
                return False

        a._lock = Probe()
        a._bind_planner_script("while(true){}")
        self.assertTrue(held, "the bind swapped state without holding the lock")

    def test_the_tick_reads_its_three_fields_as_one_observation(self):
        """The guarantee the code actually offers, tested at the point it can
        fail: between the three field reads, not during the build.

        KILLS: reading `_script_loaded`, `_planner_script` and `_script_tick`
        without a lock, so a bind lands between them. The bind swaps all three
        together under `self._lock`; a reader holding it must see either the
        pre-bind triple or the post-bind triple, never a mixture.

        Note the lock is released BEFORE ScriptTick is constructed -- by
        design, since the build reads a file and instantiates WASM, and holding
        the lock across that would stall the tick loop. So a bind landing
        during the build is legal and is not what this tests. Two earlier
        versions of this test asserted exactly that, and no mutant could fail
        them because the behaviour they pinned was never promised.
        """
        a = self._agent()
        a._script_tick = "OLD-TICK"
        a._script_loaded = True
        a._planner_script = "// old\n[];"

        # The observation to make: with the latch SET, the tick must return the
        # cached tick for the current source without consulting the raw fields
        # separately. Interpose on the lock: the moment the reader releases it,
        # a bind lands, then we check what the reader returned.
        real_lock = a._lock
        fired = []

        class InterleavingLock:
            def __enter__(self):
                real_lock.acquire()
                return self

            def __exit__(self, *exc):
                real_lock.release()
                if not fired:
                    fired.append(True)
                    # A bind arriving right after the read section: it must
                    # clear the latch so the NEXT tick rebuilds, and must not
                    # be able to produce a tick built from a mix.
                    a._script_loaded = False
                    a._script_tick = None
                    a._planner_script = "// new\n[];"
                return False

        a._lock = InterleavingLock()
        got = a._get_script_tick()

        self.assertEqual(got, "OLD-TICK",
                         "a cached tick was not returned for the source the "
                         "latch was set against")
        # After the bind, the next read rebuilds from the new source.
        a._lock = real_lock
        a._bound_script_path = mock.Mock(return_value="")
        fake_mod = types.ModuleType("script_tick")
        built = []

        class FakeTick:
            def __init__(self, api, name, source):
                self.source = source
                built.append(source)

        fake_mod.ScriptTick = FakeTick
        with mock.patch.dict(sys.modules, {"script_tick": fake_mod}):
            nxt = a._get_script_tick()
        self.assertEqual(built, ["// new\n[];"],
                         "the tick after the bind was not rebuilt from the "
                         "source the bind installed")


class TestTheRawReplyPreview(unittest.TestCase):
    """The lead asked for raw-reply previews because two trial failures were
    unactionable from the message alone. These pin the properties that make a
    preview safe to log: bounded, single-line, and model output only."""

    def test_a_multiline_reply_becomes_one_log_line(self):
        """KILLS: logging the raw text, which splits one failure across many
        lines and hides the rest of the log around it."""
        import l3_planner
        p = l3_planner.preview_reply("line one\nline two\r\nline three")
        self.assertNotIn("\n", p)
        self.assertNotIn("\r", p)
        self.assertIn("line one", p)
        self.assertIn("line three", p)

    def test_the_preview_round_trips_to_the_same_bytes(self):
        """KILLS: escaping that is lossy, so the next reader cannot tell an
        escaped tab from a literal backslash-t in the model's actual output."""
        import l3_planner
        original = 'a\tb\\tc\n\n```js\napi.say("hi");\n```'
        p = l3_planner.preview_reply(original)
        self.assertNotIn("\n", p)
        self.assertEqual(ast.literal_eval(p), original,
                         "the preview does not decode back to the reply")

    def test_the_preview_is_bounded_and_says_how_much_it_dropped(self):
        """KILLS: an unbounded preview, which puts many KiB of JavaScript in
        the log the reader is trying to scan."""
        import l3_planner
        raw = "x" * (l3_planner._PREVIEW_CHARS + 250)
        p = l3_planner.preview_reply(raw)
        self.assertLess(len(p), len(raw),
                        "the preview is not shorter than the reply")
        self.assertIn("+250 chars", p,
                      "the preview does not say how much it dropped")

    def test_a_short_reply_is_not_truncated(self):
        """KILLS: always appending a dropped-count, which implies a truncation
        that did not happen."""
        import l3_planner
        p = l3_planner.preview_reply("```js\nreturn 1;\n```")
        self.assertNotIn("chars]", p)
        self.assertEqual(ast.literal_eval(p), "```js\nreturn 1;\n```")

    def test_an_empty_reply_is_distinguishable_from_no_reply(self):
        """KILLS: rendering both as an empty preview, so "the model returned
        nothing" and "there was no response object" read the same."""
        import l3_planner
        self.assertEqual(l3_planner.preview_reply(None), "<no reply>")
        self.assertEqual(l3_planner.preview_reply(""), "''")


class TestTheFenceFormsThatActuallyFailed(unittest.TestCase):
    """Extraction was rejecting replies that carried a real script (2026-11-20
    18:57Z trial: 1054 chars, opening '```js\\n// Auto-eat when HP drops below
    half', done_reason NOT length, and still "returned no block").

    These pin what the extractor accepts and what it rejects, over the fence
    shapes a model actually emits, so "no block" always has one named cause
    rather than being a catch-all. The head-only preview could not distinguish
    them: all of them look the same in the first 600 chars.
    """

    BODY = 'api.do({ skill: "eat", args: {} });'

    def test_a_properly_closed_block_is_accepted(self):
        """KILLS: making the regex stricter than the form the prompt asks for."""
        got = l3_planner.extract_script_block(
            "```js\n%s\n```" % self.BODY)
        self.assertEqual(got, self.BODY)

    def test_a_closing_fence_with_no_newline_before_it_is_accepted(self):
        """KILLS: requiring \\n before the closing fence, which rejects a block
        the model closed correctly."""
        got = l3_planner.extract_script_block(
            "```js\n%s```" % self.BODY)
        self.assertEqual(got, self.BODY)

    def test_a_missing_closing_fence_is_rejected(self):
        """The form that matches the 18:57Z shape: opens correctly, runs to the
        end, never closes. KILLS: accepting an unterminated block, which would
        bind a program cut short mid-statement."""
        self.assertIsNone(l3_planner.extract_script_block(
            "```js\n%s\n" % self.BODY))

    def test_a_fence_with_no_newline_after_the_tag_is_rejected(self):
        """KILLS: loosening the tag rule to accept '```js <code>' on one line,
        which would swallow the first statement into the language tag."""
        self.assertIsNone(l3_planner.extract_script_block(
            "```js %s\n```" % self.BODY))

    def test_trailing_prose_after_the_fence_still_yields_the_script(self):
        """KILLS: anchoring to the end of the reply, which drops a good script
        because the model added a sentence after it."""
        got = l3_planner.extract_script_block(
            "```js\n%s\n```\n\nThis script eats when health is low." % self.BODY)
        self.assertEqual(got, self.BODY)

    def test_an_empty_block_is_no_script(self):
        """KILLS: returning '' for an empty block, which binds a script that
        does nothing instead of running the plan's steps."""
        self.assertIsNone(l3_planner.extract_script_block("```js\n\n```"))


class TestTheNoBlockWarningSaysWhy(unittest.TestCase):
    """Ask 1 from the 19:02Z handoff: the warning must log done_reason,
    eval_count, len(content), and the LAST chars as well as the head. Without
    the tail every candidate cause looks identical."""

    def _run_capture(self, reply, body_extra=None):
        body = {"message": {"content": reply}}
        if body_extra:
            body.update(body_extra)
        resp = mock.MagicMock()
        resp.json.return_value = body
        resp.raise_for_status.return_value = None
        with mock.patch.object(l3_planner.requests, "post", return_value=resp), \
             mock.patch.object(l3_planner, "ollama_lock", mock.MagicMock()):
            with self.assertLogs(l3_planner.log.name, level="WARNING") as cm:
                got = l3_planner.call_script("Scout", "do a thing", None,
                                             model="qwen3.8:27b")
        return got, "\n".join(cm.output)

    def test_the_warning_names_the_missing_closing_fence(self):
        """KILLS: a warning that only says "no block", which is what made the
        18:57Z failure unactionable."""
        got, log = self._run_capture("```js\nreturn 1;\n")
        self.assertIsNone(got)
        self.assertIn("missing-closing-fence", log)

    def test_the_warning_reports_the_backend_accounting(self):
        """KILLS: dropping done_reason/eval_count from the warning, which is
        how a token-limit cut would be mistaken for a model that gave up."""
        _, log = self._run_capture(
            "```js\nreturn 1;\n", {"done_reason": "stop", "eval_count": 311})
        self.assertIn("done_reason='stop'", log)
        self.assertIn("eval_count=311", log)

    def test_the_warning_includes_the_tail_not_only_the_head(self):
        """KILLS: logging only the head preview. A 1054-char reply whose head
        looks perfect is exactly the case that needs its last 200 chars: that
        is where a missing fence is visible."""
        long = "```js\n" + ("// filler line\n" * 60) + "return 1;\n"
        _, log = self._run_capture(long)
        self.assertIn("tail:", log)
        tail = l3_planner.tail_reply(long)
        self.assertIn(repr(long[-200:]), tail,
                      "the tail does not show the literal end of the reply")
        # The distinguishing content is at the END, so a head-only preview
        # cannot contain it.
        self.assertNotIn(repr(long[-200:]), l3_planner.preview_reply(long))

    def test_an_unclosed_fence_at_the_very_end_shows_in_the_tail(self):
        """KILLS: a tail that elides the end (e.g. shows from the top)."""
        long = "```js\n" + ("x" * 300) + "\nBROKEN_END"
        tail = l3_planner.tail_reply(long)
        self.assertIn("BROKEN_END", tail)


class TestTheExtractorAndTheDiagnosisShareOneRule(unittest.TestCase):
    """G-4 (lead 19:32Z): the diagnosis and the extraction had two different
    ideas of what closes a js block. They mostly agreed, which is why the drift
    went unnoticed -- so these are the inputs where they actually disagree, not
    restatements of the cases that always worked.

    The extractor's old rule was a lazy regex ending at the first ``` anywhere,
    so a script containing a backtick was cut at that backtick and the prefix
    was handed back as the whole program.
    """

    def test_a_backtick_inside_the_script_does_not_end_the_block(self):
        """The regression the shared walk fixes. KILLS: the old lazy regex,
        which returns 'const s = '' -- a truncated program that still binds."""
        text = "```js\nconst s = '```';\nreturn [];\n```\n"
        got = l3_planner.extract_script_block(text)
        self.assertEqual(got, "const s = '```';\nreturn [];")

    def test_a_closing_fence_followed_by_prose_still_yields_the_script(self):
        """M-2 (reviewer on da97977). The reviewer diffed the old regex against
        the da97977 walk and measured this shape going from 'return 1;' to
        None: a model that writes a good block and then explains itself used to
        be taken, and my walk threw the whole program away over a sentence.
        KILLS: requiring the closing fence to end its line, which is the
        regression da97977 introduced."""
        text = "```js\nreturn 1;\n``` that's the script\n"
        got = l3_planner.extract_script_block(text)
        self.assertEqual(got, "return 1;")
        d = l3_planner.fence_diagnosis(text)
        self.assertNotIn("missing-closing-fence", d, d)

    def test_a_template_literal_survives_extraction(self):
        """The same defect in the form a planner actually writes."""
        text = "```js\napi.say(`hello ${bot}`);\nreturn [];\n```\n"
        self.assertIn("return [];", l3_planner.extract_script_block(text))

    def test_crlf_closing_fence_is_not_part_of_the_script(self):
        """The old regex left a stray \\r on the last line."""
        got = l3_planner.extract_script_block("```js\r\ncode();\r\n```\r\n")
        self.assertEqual(got, "code();")

    def test_what_the_diagnosis_counts_is_what_extraction_does(self):
        """The claim in one assertion: whenever the census says a js block
        closed, extraction returns one; whenever it says none closed and one
        opened, extraction returns nothing. This is the coupling G-4 asks for
        -- the warning can no longer name a cause extraction did not act on.
        """
        cases = [
            "```js\na\n```\n",
            "```python\nx\n```\n```js\nb\n```\n",
            "```python\nx\n```\n```python\ny\n```\n```js\nb\n",
            "```\n```\n```js\nb\n",
            "```js\nb\n",
            "```js\na\n```\n```js\nb\n",
            "no fences at all",
        ]
        for text in cases:
            with self.subTest(text=text):
                opens, closes, _open_at_end = l3_planner._fence_census(text)
                got = l3_planner.extract_script_block(text)
                # Extraction returns a script exactly when at least one js
                # block completed. A later block left open does not undo an
                # earlier one that closed -- the earlier one is a real script
                # and the warning is only reached when nothing came back.
                if closes >= 1:
                    self.assertIsNotNone(got, text)
                else:
                    self.assertIsNone(got, text)
                    # ...and the census must agree there is nothing to bind.
                    self.assertTrue(opens == 0 or _open_at_end or closes < opens,
                                    f"census says a block completed but "
                                    f"extraction found none: {text}")


class TestALengthStopNeverBinds(unittest.TestCase):
    """G-3 (reviewer finding, lead 19:31Z): answer_text raises TruncatedAnswer
    only when the content is EMPTY. A length-stopped reply that already holds a
    partial fence therefore goes to extract_script_block, and if the cut lands
    after a closing fence it binds half a program that parses perfectly.

    The rule is that done_reason=length means no-script, decided before
    extraction -- on the reply's own report of why it stopped, never on what
    survived the cut. What survived is exactly the thing that cannot be
    trusted.
    """

    # The fence CLOSES, then the model keeps writing and is cut. Extraction
    # alone would hand this back as a complete script.
    TRUNCATED_AFTER_A_CLOSED_FENCE = (
        "```js\napi.do({ skill: \"eat\", args: {} });\n```\n"
        "const also = api.get_snapshot();\n// and then it was cut here mid-"
    )

    # Cut INSIDE the block: the fence never closes.
    TRUNCATED_MID_BLOCK = (
        "```js\napi.do({ skill: \"eat\", args: {} });\n"
        "const snap = api.get_sn"
    )

    def _drive(self, content, done_reason, eval_count=6144):
        import l3_planner
        resp = mock.Mock()
        resp.raise_for_status = mock.Mock()
        resp.json = mock.Mock(return_value={
            "message": {"content": content},
            "done_reason": done_reason,
            "eval_count": eval_count,
        })
        with mock.patch.object(l3_planner.requests, "post", return_value=resp), \
             mock.patch.object(l3_planner, "ollama_lock", mock.MagicMock()):
            return l3_planner.call_script("Scout", "eat when hurt", None,
                                          model="qwen3.8:27b")

    def test_a_length_stop_yields_no_script_even_though_a_block_closed(self):
        """The whole point of G-3. KILLS: the '' mutant -- deciding on empty
        content, which lets this reply through because it is not empty."""
        self.assertIsNone(self._drive(self.TRUNCATED_AFTER_A_CLOSED_FENCE,
                                      "length"))

    def test_the_block_that_closed_is_one_extraction_would_have_returned(self):
        """The premise, asserted rather than assumed: without the length check
        this reply really does yield a script. If extraction rejected it, the
        test above would pass for the wrong reason and prove nothing."""
        import l3_planner
        self.assertIsNotNone(
            l3_planner.extract_script_block(self.TRUNCATED_AFTER_A_CLOSED_FENCE))

    def test_a_length_stop_cut_mid_block_yields_no_script(self):
        """KILLS: relying on the unclosed fence to reject truncation. It does
        here, but only by luck of where the cut landed."""
        self.assertIsNone(self._drive(self.TRUNCATED_MID_BLOCK, "length"))

    def test_a_stop_reason_of_stop_still_binds(self):
        """The guard must key on LENGTH, not on 'any done_reason'. KILLS:
        treating every reply as truncated, which would disable scripts."""
        got = self._drive(self.TRUNCATED_AFTER_A_CLOSED_FENCE, "stop")
        self.assertIsNotNone(got)
        self.assertIn("api.do", got)

    def test_a_reply_with_no_done_reason_still_binds(self):
        """This gateway omitted done_reason entirely before the passthrough
        fix (row f0a805d6). An absent field must read as 'not truncated', not
        as 'truncated' -- otherwise every script stops working on a gateway
        that predates the fix."""
        got = self._drive(self.TRUNCATED_AFTER_A_CLOSED_FENCE, None)
        self.assertIsNotNone(got)


class TestTheScriptCallsTokenBudget(unittest.TestCase):
    """The 19:10Z trial: the SCRIPT call stopped at exactly eval_count=1024
    with done_reason=length and thinking OFF, so the budget was all content and
    the script was simply longer than it. The unclosed fence then read as "no
    block", which looked like a model problem and was a budget problem.

    These pin the budget to the SCRIPT call alone. Raising it everywhere would
    slow every call to serve one; raising it nowhere leaves the script unable to
    finish.
    """

    def _script_body(self):
        return {
            "url": None, "json": None, "timeout": None,
        }

    def _drive(self):
        import l3_planner
        seen = []

        def fake_post(url, json=None, timeout=None, **kw):
            seen.append({"url": url, "body": json, "timeout": timeout})
            resp = mock.Mock()
            resp.raise_for_status = mock.Mock()
            resp.json = mock.Mock(
                return_value={"message": {"content": "```js\nreturn [];\n```"}})
            return resp

        with mock.patch.object(l3_planner.requests, "post", side_effect=fake_post), \
             mock.patch.object(l3_planner, "ollama_lock", mock.MagicMock()):
            got = l3_planner.call_script("Scout", "run away from zombies",
                                         None, model="qwen3.8:27b")
        return got, seen

    def test_the_script_call_asks_for_more_than_the_plan_budget(self):
        """KILLS: leaving num_predict at the plan's 1024, the value the trial
        hit exactly. A budget at or below the observed ceiling cannot fit the
        answer that overflowed it."""
        got, seen = self._drive()
        self.assertIsNotNone(got)
        budget = seen[0]["body"]["options"]["num_predict"]
        self.assertGreater(budget, 1024,
                           "the script call's budget stayed at the plan's 1024")
        self.assertEqual(budget, l3_planner._SCRIPT_NUM_PREDICT)

    def test_the_script_call_keeps_its_other_options(self):
        """KILLS: changing the budget while dropping JSON-off, the model, the
        stream flag or the timeout, any of which changes behaviour the trial
        relied on."""
        _, seen = self._drive()
        body = seen[0]["body"]
        self.assertNotIn("format", body,
                         "the script call must NOT be in JSON mode")
        self.assertEqual(body["model"], "qwen3.8:27b")
        self.assertIs(body["stream"], False)
        self.assertEqual(body["options"]["temperature"], 0.2)
        self.assertEqual(seen[0]["timeout"], l3_planner._OLLAMA_TIMEOUT)

    def test_the_budget_change_is_the_script_calls_alone(self):
        """The script budget must not leak into the plan call.

        This test used to pin the plan call at 1024. That was true when only
        the script call was too small; the 2026-11-20 21:52Z trial then showed
        the PLAN call hitting the same limit on one-shot goals, and the plan
        call got its own budget on its own evidence. The invariant that
        survives is that the two are separately chosen: the plan call reads
        _PLAN_NUM_PREDICT from the wire, never _SCRIPT_NUM_PREDICT.

        KILLS: sharing one constant between the two calls, or copying the
        script value into the plan request."""
        import l3_planner
        plan_calls = []

        def fake_post(url, json=None, timeout=None, **kw):
            plan_calls.append(json)

            class R:
                def raise_for_status(self_):
                    return None

                def json(self_):
                    return {"message": {"content": json_out}}
            return R()

        json_out = '{"task": "t", "subtasks": [{"id": 1, "description": "d", "criteria": "c"}]}'
        with mock.patch.object(l3_planner.requests, "post", side_effect=fake_post), \
             mock.patch.object(l3_planner.trajectory_log, "log_call",
                               return_value="c-1"):
            l3_planner.call_plan("m", "Scout", "keep the furnace fed")
        self.assertEqual(plan_calls[0]["options"]["num_predict"],
                         l3_planner._PLAN_NUM_PREDICT,
                         "the plan call is not using its own budget")
        self.assertNotEqual(l3_planner._PLAN_NUM_PREDICT,
                            l3_planner._SCRIPT_NUM_PREDICT,
                            "the two calls share one budget; they are chosen "
                            "on separate evidence and must stay separable")


class TestTheFenceCountIgnoresOtherLanguages(unittest.TestCase):
    """Reviewer N-1 on 938fae6f: the diagnosis counted closes as
    `count("```") - opens`, which counts every NON-js opening fence as a
    closing fence. A reply containing a python block and a js block therefore
    reported 'opened 1, closed 3' -- more closes than exist, and enough to
    hide a genuinely missing js close.

    Both numbers are asserted, not just the wording: a report that names the
    wrong counts sends the next reader to the wrong fix.
    """

    PY_THEN_JS = (
        "Here is how I would do it in python:\n"
        "```python\n"
        "print('hi')\n"
        "```\n"
        "and the script:\n"
        "```js\n"
        "return [];\n"
        "```\n"
    )

    def test_a_python_block_is_not_counted_as_a_js_open(self):
        """KILLS: counting any fenced block as a js open, which would report
        opened 2 for one js block."""
        d = l3_planner.fence_diagnosis(self.PY_THEN_JS)
        self.assertIn("opened 1", d, d)

    def test_a_python_block_is_not_counted_as_a_close(self):
        """The N-1 defect itself. There is exactly one js close here, and the
        python block's closer must not be added to it. KILLS: counting any
        bare fence as a close, which gives 'closed 2' and 'closed 3'."""
        d = l3_planner.fence_diagnosis(self.PY_THEN_JS)
        self.assertIn("closed 1", d, d)
        self.assertNotIn("closed 2", d, d)
        self.assertNotIn("closed 3", d, d)

    def test_the_no_js_branch_still_fires_for_python_only(self):
        """KILLS: letting a python block satisfy the js-open check."""
        d = l3_planner.fence_diagnosis("```python\nprint('x')\n```\n")
        self.assertIn("no-js-fence", d)

    # The reviewer's four rows, verbatim from lead 19:18Z, with the js-close
    # count each must report. Named row N so a later reader can match them
    # against the review rather than guess which case is which.
    ROW_1 = (
        "```python\nprint('x')\n```\n"
        "```js\nreturn [];\n```\n"
    )                                                       # python + js, both closed
    ROW_2 = (
        "```python\nprint('a')\n```\n"
        "```python\nprint('b')\n```\n"
        "```js\nreturn [];\n"
    )                                                       # python + python + UNCLOSED js
    ROW_3 = (
        "```\n"
        "some bare fence with no language\n"
        "```\n"
        "```js\nreturn [];\n"
    )                                                       # bare fence + UNCLOSED js
    ROW_4 = (
        "```python\nprint('x')\n```\n"
        "```js\nreturn [];\n"
    )                                                       # python + UNCLOSED js

    def test_reviewer_row_1_python_plus_closed_js_is_one_close(self):
        """Row 1: python + js, both closed -> 1 js close. KILLS: counting the
        python closer as a js close (2), or the subtraction (3)."""
        d = l3_planner.fence_diagnosis(self.ROW_1)
        self.assertIn("opened 1", d, d)
        self.assertIn("closed 1", d, d)
        self.assertIsNotNone(l3_planner.extract_script_block(self.ROW_1))

    def test_reviewer_row_2_two_python_plus_unclosed_js_is_zero_closes(self):
        """Row 2: python + python + UNCLOSED js -> 0. This is the reported
        case: it used to read 'opened 1, closed 2'. KILLS: counting either
        python closer, which makes closes exceed opens and takes the
        block-unusable branch instead of reporting the missing close."""
        d = l3_planner.fence_diagnosis(self.ROW_2)
        self.assertIn("missing-closing-fence", d, d)
        self.assertIn("opened 1", d, d)
        self.assertIn("closed 0", d, d)

    def test_reviewer_row_3_bare_fence_plus_unclosed_js_is_zero_closes(self):
        """Row 3: bare fence + UNCLOSED js -> 0. KILLS: counting a bare fence
        as a close regardless of whether a js block is open, which reports 1
        close and hides the missing one."""
        d = l3_planner.fence_diagnosis(self.ROW_3)
        self.assertIn("missing-closing-fence", d, d)
        self.assertIn("opened 1", d, d)
        self.assertIn("closed 0", d, d)

    def test_reviewer_row_4_python_plus_unclosed_js_is_zero_closes(self):
        """Row 4: python + UNCLOSED js -> 0. KILLS: counting the python
        closer, which makes the counts equal and hides the missing close."""
        d = l3_planner.fence_diagnosis(self.ROW_4)
        self.assertIn("missing-closing-fence", d, d)
        self.assertIn("opened 1", d, d)
        self.assertIn("closed 0", d, d)
        self.assertIsNone(l3_planner.extract_script_block(self.ROW_4))

    def test_a_second_js_fence_while_one_is_open_is_not_a_close(self):
        """Not a reviewer row -- mine. A tagged fence while a js block is open
        must not count as a closer. KILLS: treating any tagged fence as a
        closer, which would report closed 1 and call the block usable."""
        text = (
            "```js\nreturn [];\n"
            "```js\nreturn [1];\n"
        )
        d = l3_planner.fence_diagnosis(text)
        self.assertIn("missing-closing-fence", d, d)
        self.assertIn("closed 0", d, d)


def _agent_module():
    import importlib
    return importlib.import_module("agent")


class TestANamedPlaceIsReadAsHereNotClarified(unittest.TestCase):
    """o1 (2026-12-04 frontier, 5/5 clarify). The order names a place the bot
    cannot find on a map, and carries a verb it can do locally. The rule
    already covered a MATERIAL referent with no bound ("all the trees around
    here"); it said nothing about a PLACE name, so the model read an unbounded
    place as an unbound referent and refused to act.

    KILLS: dropping the place clause, which restores the 5/5 clarify; and
    widening it so far that a place the server does not have stops being
    refused."""

    def _prompt(self):
        import l3_planner
        return " ".join(l3_planner._PLAN_SYSTEM_PROMPT.lower().split())

    def test_the_prompt_reads_an_unfindable_place_as_around_the_bot(self):
        p = self._prompt()
        self.assertIn("named place", p,
                      "the prompt does not name the place case at all")
        self.assertIn("around the bot", p,
                      "the prompt does not say what to read the place as")
        self.assertIn("radius", p, "no finite bound is offered")

    def test_the_place_reading_must_be_stated_out_loud(self):
        p = self._prompt()
        self.assertIn("which place", p,
                      "the reading the bot chose must be announced, so the "
                      "player can correct it")

    def test_the_prompt_does_not_quote_an_eval_order_to_teach_the_case(self):
        """The clause must describe the SHAPE, not hand over the order text.
        This is the dc6e37a failure; the general guard derives from the suite,
        and this one keeps the new clause from creeping back toward it."""
        p = self._prompt()
        self.assertNotIn("island", p,
                         "the new clause quotes an eval order")

    def test_an_absent_place_is_still_refused_not_invented(self):
        p = self._prompt()
        self.assertIn("does not have", p,
                      "the refuse case for a place the server lacks was lost "
                      "when the place clause was added")

    def test_the_clarify_question_is_capped_at_one_thing(self):
        """o1 (r8o1, 2026-12-10): the place clause was in the prompt and the
        bot STILL clarified, bundling extent and depth into one ask. The prompt
        said 'one short question' but modelled a two-part one in its worked
        example, and invited a second thing ('say what the state DOES show').

        KILLS: dropping the one-thing cap, which restores the r8o1 bundle."""
        p = self._prompt()
        self.assertIn("one thing", p,
                      "the prompt no longer caps the clarify at a single "
                      "ambiguity; a multi-part ask is answerable again by "
                      "refusing it")
        self.assertIn("do not bundle", p,
                      "the explicit no-bundle instruction was lost")

    def test_the_clarify_example_does_not_model_a_bundled_question(self):
        """KILLS: the worked example 'which stuff, and how much' -- a two-part
        question taught by example, which outweighs the one-line rule above it.
        The example must show a single ask."""
        p = self._prompt()
        self.assertNotIn("which stuff, and how much", p,
                         "the clarify example models exactly the bundling the "
                         "rule forbids")

    def test_the_state_offer_is_not_a_second_question(self):
        """The r8o1 ask's second half came from 'offer a concrete candidate
        reading'. It may inform the ONE question but must not become another."""
        p = self._prompt()
        self.assertIn("without turning that into a second question", p,
                      "nothing stops the state offer from becoming a second "
                      "question, which is the r8o1 bundle")


class TestAFailureNamesItsOwnCause(unittest.TestCase):
    """The 2026-11-20 21:23Z trial reached the dry gate and logged a bare
    `script_error`. These pin the three things that made it opaque."""

    def _runner_error(self, payload):
        import script_client
        return script_client._describe_runner_error(payload)

    def test_the_runner_message_survives_into_the_detail(self):
        """The runner sends `message` beside `error_class` on every error
        (agent-script-runner src/main.js); script_client kept only the class.
        KILLS: detail=_class_only, which is what the 21:23Z trial logged."""
        d = self._runner_error({
            "status": "error",
            "error_class": "TypeError",
            "message": "api.get_snapshot is not a function",
        })
        self.assertIn("TypeError", d)
        self.assertIn("get_snapshot is not a function", d)

    def test_a_multiline_message_cannot_forge_a_log_line(self):
        """A message with newlines must not become two log lines.
        KILLS: joining the raw message, which lets script text fake a record."""
        d = self._runner_error({
            "status": "error",
            "error_class": "Error",
            "message": "line one\n[Scout/bind] bound script evil.js",
        })
        self.assertNotIn("\n", d)
        self.assertIn("\\n", d)

    def test_a_long_message_is_bounded(self):
        """KILLS: preview_message returning the message unbounded."""
        d = self._runner_error({
            "status": "error", "error_class": "Error", "message": "x" * 5000,
        })
        self.assertLess(len(d), 2000)

    def test_a_missing_message_still_reports_the_class(self):
        """KILLS: an implementation that raises KeyError when the runner omits
        the message (a need_source reply carries no message)."""
        d = self._runner_error({"status": "need_source", "error_class": "script_error"})
        self.assertIn("script_error", d)


class TestTheDryTickLogShowsWhereAScriptEnds(unittest.TestCase):
    """A head-only preview cannot show the end of a script, and the end is
    where a truncated fence or a stray trailing line shows up. The dry-tick
    failure line therefore carries the head AND the tail."""

    def setUp(self):
        self.agent_mod = test_agent_script_branch._agent_module()

    def test_the_tail_of_a_long_script_is_visible(self):
        head = "x" * 800
        tail = "// LAST LINE OF THE SCRIPT"
        d = self.agent_mod._source_preview(head + tail)
        self.assertIn(tail, d)
        self.assertTrue(d.startswith("x"), d[:40])
        self.assertIn("chars omitted", d)

    def test_a_preview_cannot_forge_a_log_line(self):
        d = self.agent_mod._source_preview("a\n[Scout/bind] bound evil.js")
        self.assertNotIn("\n", d)

    def test_an_empty_source_says_so(self):
        # Not "" : an empty field in a log line is indistinguishable from a
        # formatter bug, and the 21:23Z trial was exactly the case of trying
        # to tell "nothing came back" from "something came back unusable".
        self.assertEqual(self.agent_mod._source_preview(""), "<empty>")


class TestThePromptsNameTheApiTheSandboxBinds(unittest.TestCase):
    """The sandbox binds do/say/send/recall/remember/log and offers `snapshot`
    as a global. _PLAN_SYSTEM_PROMPT named get_snapshot/get_directive/api.memory
    -- three methods that do not exist -- and the model followed it."""

    def test_the_plan_prompt_names_no_unbound_method(self):
        """KILLS: the pre-fix plan prompt, which is what produced a TypeError
        at the dry gate. The prompt MAY name a missing method in its own
        prohibition ("Do NOT call api.get_snapshot()"); what it must not do is
        offer one as part of the API. So: every mention of a dead name must be
        inside a "Do NOT call" clause."""
        p = l3_planner._PLAN_SCRIPT_SECTION
        for dead in ("get_snapshot", "get_directive", "api.memory"):
            for line in p.splitlines():
                if dead not in line:
                    continue
                self.assertTrue(
                    "Do NOT call" in line or "they do not exist" in line,
                    f"{dead!r} offered as API outside a prohibition: {line!r}")

    def test_the_plan_prompt_names_the_real_methods(self):
        p = l3_planner._PLAN_SCRIPT_SECTION
        for m in ("api.do(", "api.say(", "api.send(", "api.recall(",
                  "api.remember(", "api.log("):
            self.assertIn(m, p, m)

    def test_both_prompts_agree_about_the_api(self):
        """The two prompts must not contradict each other: that contradiction
        is what a model resolves by following the more detailed one.
        KILLS: fixing one prompt and leaving the other stale."""
        for p in (l3_planner._PLAN_SCRIPT_SECTION, l3_planner._SCRIPT_SYSTEM_PROMPT):
            self.assertNotIn("get_snapshot()", p.replace(
                "Do NOT call api.get_snapshot()", ""))
            self.assertIn("snapshot", p)

    def test_both_prompts_show_the_memory_round_trip(self):
        """api.recall() returns the STRING api.remember stored, so a field read
        off it directly is `undefined`.

        r14s1 (image bfc94cf1, 2026-12-10) failed for 385 consecutive ticks at
        `unknown phase: undefined`: the script did
        `const state = api.recall() || {phase: ...}` and read `state.phase`.
        recall() had returned the JSON text, so `.phase` was a string property.
        Memory round-tripped perfectly; the prompt never showed the parse.

        KILLS: a prompt that says "string" but shows no JSON.parse -- which is
        exactly what both prompts said before this change, and what allowed a
        planner to write object access over a string without contradiction."""
        # The API block lives in SCRIPT_SURFACE, which the L3 prompt splices in
        # as {script_surface}. Assert on the surface itself here; the rendered
        # case is the next test.
        for name, p in (("planner SCRIPT_SURFACE", l3_planner._SCRIPT_SURFACE),
                        ("_PLAN_SCRIPT_SECTION", l3_planner._PLAN_SCRIPT_SECTION)):
            self.assertIn("JSON.parse", p, f"{name} shows no parse of recall()")
            self.assertIn("api.remember(JSON.stringify(", p,
                          f"{name} shows no stringify on the way back in")
            # The stored value must still be written as a string, so the return
            # type of recall() is unchanged for consumers that already parse.
            self.assertNotIn("api.remember(mem)", p,
                             f"{name} stores a raw object instead of a string")

    def test_the_rendered_l3_prompt_carries_the_round_trip(self):
        """Through the real renderer, not the raw template: SCRIPT_SURFACE is
        spliced in as a value, so a test on the constant alone would not prove
        the model receives it (the doubled-brace lesson, 2026-11-21).

        Script mode defaults OFF, so the surface is correctly withheld unless a
        bot is named AND a runner is configured; both are set here."""
        with mock.patch.dict(os.environ, {"SCRIPT_BOTS": "Scout",
                                          "SCRIPT_RUNNER_URL": "http://runner"}):
            rendered = l3_planner.render_script_system_prompt("Scout", "scout")
        self.assertIn("JSON.parse", rendered)
        self.assertIn("api.remember(JSON.stringify(", rendered)

    def test_the_surface_is_withheld_when_script_mode_is_off(self):
        """The gate must still win: a bot not offered scripts is not told how
        to use them. KILLS: splicing the surface in unconditionally to make the
        round-trip test above pass."""
        with mock.patch.dict(os.environ, {"SCRIPT_BOTS": "",
                                          "SCRIPT_RUNNER_URL": ""}):
            rendered = l3_planner.render_script_system_prompt("Scout", "scout")
        self.assertNotIn("JSON.parse", rendered)

    def test_both_prompts_still_format(self):
        """Both are str.format templates; a stray brace is a KeyError at
        format time, which is how this change first broke 18 tests.
        KILLS: adding an unescaped brace to either prompt."""
        l3_planner._PLAN_SYSTEM_PROMPT.format(
            bot_name="Scout", persona="scout", dimensions="", skills="X",
            script_section=l3_planner._PLAN_SCRIPT_SECTION,
            snapshot_schema=l3_planner._SNAPSHOT_SCHEMA)
        l3_planner._SCRIPT_SYSTEM_PROMPT.format(
            bot_name="Scout", persona="scout", skills="X",
            script_surface=l3_planner._SCRIPT_SURFACE,
            snapshot_schema=l3_planner._SNAPSHOT_SCHEMA)


class TestTheL3ScriptPromptShowsLookAndResult(unittest.TestCase):
    """Gap 2 (row 58ee29a7): the live path is USE_L3_PLAN_LAYER=on, where a
    script comes from call_script/_SCRIPT_SYSTEM_PROMPT. That prompt said the
    old six calls were 'the whole surface', so look() and api.result() were
    invisible exactly where bots write scripts. Seen live 19:21Z on 566f64f9.
    """

    def _rendered(self):
        # Production's own renderer, the one call_script uses. My first version
        # re-encoded the render here, and so rendered through the very defect
        # reviewer F-1 found: both prompts read "{{ok, seq}}" while every test
        # passed.
        # Opted in through the environment, the way a deployment does: the
        # script switch defaults to OFF, so a test about the script prompt
        # must see what a script-enabled bot is shown, not what one that was
        # never offered scripts sees (that is test_script_mode_gate.py's job).
        with mock.patch.dict(os.environ, {"SCRIPT_BOTS": "Scout",
                                     "SCRIPT_RUNNER_URL": "http://runner"}):
            return l3_planner.render_script_system_prompt("Scout", "scout", "- x")

    def test_the_l3_script_prompt_has_no_doubled_braces(self):
        """KILLS: the regression where the shared surface kept its escaped
        {{ }} after leaving the .format template, so the model read
        "Returns {{ok, seq}} or a rejection." Seven artefacts."""
        p = self._rendered()
        self.assertNotIn("{{", p)
        self.assertNotIn("}}", p)
        self.assertIn("Returns `{ok, seq}` or a rejection", p)
        self.assertIn("`{ok: true, ageMs}`", p)

    def test_both_prompts_carry_the_say_guidance_without_new_braces(self):
        """Change: script-say-dedupe, task 3.2. The dedupe makes a repeated
        line harmless at runtime, but the planner should not write a script
        that re-reads the same status every tick in the first place.

        Braces are COUNTED, not eyeballed: the fd5416b regression shipped
        because a human read "looks right" as a measurement.
        """
        import l3_planner
        import planner

        # Whitespace is normalised before matching: the sentence wraps across a
        # source line break, and asserting the wrapped form would pin the
        # prose's line lengths rather than its meaning.
        def _norm(t):
            return " ".join(t.split())

        guidance = "only when something changed since the last tick"
        for name, rendered in (
                ("l3", self._rendered()),
                ("planner", planner.render_planner_prompt(
                    bot_name="Forge", enabled_bots="Forge",
                    runner_url="http://runner"))):
            with self.subTest(prompt=name):
                flat = _norm(rendered)
                self.assertIn(guidance, flat,
                              f"the {name} prompt never tells the planner "
                              f"when to speak")
                # Reviewer F-1 on 2aabfc5: the guard keys on exact content, so
                # this line must NOT promise that content dedupe catches a
                # status report that changes every tick -- it does not. The
                # line has to say the dedupe is a backstop on repeats.
                self.assertIn("a repeat is wasted, not harmful", flat,
                              f"{name}: the guidance must state what the "
                              f"dedupe actually does, not imply it catches "
                              f"changing status")
                self.assertEqual(rendered.count("{{"), 0,
                                 f"{name}: doubled open braces in rendered output")
                self.assertEqual(rendered.count("}}"), 0,
                                 f"{name}: doubled close braces in rendered output")

    def test_the_l3_script_prompt_names_look_and_result(self):
        """KILLS: the pre-fix prompt ('this is the whole surface' + six calls).
        Each name is asserted, and api.result is asserted on the CHARGED side
        of the budget line, so moving it to 'free' reds this too."""
        p = self._rendered()
        for name in ("look.blocks(", "look.entities(", "look.age(",
                     "look.inventory(", "api.result("):
            self.assertIn(name, p, name)

    def test_the_l3_script_prompt_says_bare_and_namespaced_kinds_both_work(self):
        """KILLS: a prompt that leaves a script guessing which id form the game
        sends. The game emits 'minecraft:iron_ore' (BotPlayer builds it from
        BuiltInRegistries.BLOCK.getKey(...).toString()) but the lookup accepts
        either form, and the prompt has to say so."""
        p = self._rendered()
        self.assertIn("'iron_ore'", p, "the prompt names the bare form")
        self.assertIn("'minecraft:iron_ore'", p, "the prompt names the namespaced form")
        self.assertIn("leading `minecraft:`", p,
                      "the prompt says the namespace is what is ignored")

    def test_the_l3_script_prompt_tells_the_script_to_check_for_its_tool(self):
        """KILLS: the prompt that never tells a script it can see its own
        inventory. The 2026-11-21 sheep script had no way to notice it held no
        shears, and idled."""
        p = self._rendered()
        self.assertIn("look.inventory()", p)
        # The WHOLE guidance sentence, not its fragments: asserting "shearing
        # needs" alone stayed green when the instruction was replaced by
        # "Consider what the bot carries" -- the words were present but not the
        # instruction under test.
        self.assertIn(
            "Check `look.inventory()` before a task that needs a tool: shearing "
            "needs\n  shears, mining needs a pickaxe.", p,
            "the prompt tells the script to check for its tool, not merely "
            "mentions shears somewhere")
        self.assertIn("If the tool is missing, say so or fetch it.", p,
                      "the prompt says what to do when the tool is absent")
        self.assertIn("cannot change the inventory", p,
                      "the prompt says the lookup is read-only")

    def test_the_l3_script_prompt_states_the_same_facts_as_planner(self):
        """The two prompts share one string, so these facts cannot drift; this
        pins that the shared string is actually spliced in, not bypassed."""
        p = self._rendered()
        for fact in ("blocks within 5", "entities within 16",
                     "not-searched-that-far", "already in hand",
                     "report a value to the planner",
                     "LAST call in a tick wins", "cut at 2 KiB",
                     "top-level return value is discarded"):
            self.assertIn(fact, p, fact)

    def test_look_and_result_are_free_and_charged_respectively(self):
        """The budget line is split at 'each count' and each call asserted on
        its own side: look free, api.result one of the 8 host calls.
        KILLS: swapping either to the other side."""
        p = self._rendered()
        charged, _, free = p.partition("each count")
        self.assertTrue(free, "budget line missing")
        # The whole sentence before 'each count', so dropping a name from the
        # list reds this even though the name still appears in its own bullet.
        self.assertIn("`api.do`, `api.say`, `api.send`,\n  `api.remember`, "
                      "`api.log` and `api.result` each count", p)
        self.assertIn("`look` are free", free)
        self.assertNotIn("api.result", free.split("Rate limits")[0])

    def test_the_l3_prompt_does_not_claim_a_return_value_reports(self):
        """worker.js at bdaeeb7 discards a script's top-level return value
        (32b592a made that deliberate). A prompt that says 'return an array of
        actions' tells the model to report through a channel that is dropped.
        KILLS: restoring the old 'Return an array of actions' line."""
        p = self._rendered()
        self.assertNotIn("Return an array of actions (or []", p)
        self.assertIn("return value\nis discarded", p)


class TestTheClassifyCallHasRoomToAnswer(unittest.TestCase):
    """classify_message must emit ~19 chars of JSON, but a model can spend
    tokens before it, and `format: json` constrains shape, not length. On
    2026-11-20 21:23Z it hit eval_count=24 with done_reason=length."""

    def test_the_classify_budget_clears_the_observed_ceiling(self):
        """KILLS: reverting to 24, the value that truncated the trial."""
        self.assertGreater(l3_planner._CLASSIFY_NUM_PREDICT, 24)

    def test_the_classify_call_sends_that_budget(self):
        """The constant is useless if the call site keeps its own literal.
        KILLS: leaving num_predict: 24 in classify_message."""
        sent = {}

        class _Resp:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": '{"kind": "chat"}'}, "done_reason": "stop"}

        class _Lock:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_post, real_lock = l3_planner.requests.post, l3_planner.ollama_lock
        l3_planner.requests.post = lambda url, json=None, timeout=None: (
            sent.update(json), _Resp())[1]
        l3_planner.ollama_lock = _Lock()
        try:
            l3_planner.classify_message("m", "Scout", "hello")
        finally:
            l3_planner.requests.post, l3_planner.ollama_lock = real_post, real_lock
        self.assertEqual(sent["options"]["num_predict"],
                         l3_planner._CLASSIFY_NUM_PREDICT)

    def test_the_classify_budget_is_not_the_script_budget(self):
        """Three different calls, three different jobs: classify answers ~19
        chars, the script needs thousands.
        KILLS: pointing classify at _SCRIPT_NUM_PREDICT."""
        self.assertNotEqual(l3_planner._CLASSIFY_NUM_PREDICT,
                            l3_planner._SCRIPT_NUM_PREDICT)


class TestThePlanCallHasRoomToThink(unittest.TestCase):
    """On 2026-11-20 one-shot goals planned on a model that emits a thinking
    block even under think=false. At num_predict=1024, 4 of 6 measured calls
    hit done_reason=length, two with no content at all; the thinking block
    swung from 2093 to 8482 chars. The plan budget is for thinking we cannot
    see, and a length stop must never be parsed as a plan."""

    def test_the_plan_budget_clears_the_observed_ceiling(self):
        """KILLS: reverting to 1024, the value that cut off 4 of 6 calls, or to
        any value at or below the largest eval_count measured (2396)."""
        self.assertGreater(l3_planner._PLAN_NUM_PREDICT, 2396)

    def test_the_plan_call_sends_that_budget(self):
        """KILLS: leaving a literal num_predict in call_plan's request."""
        sent = {}

        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": json.dumps({
                    "task": "t", "subtasks": [
                        {"id": 1, "description": "d", "criteria": "c"}]})},
                    "done_reason": "stop"}

        class _Lock:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_post, real_lock = l3_planner.requests.post, l3_planner.ollama_lock
        l3_planner.requests.post = lambda url, json=None, timeout=None: (
            sent.update(json), _Resp())[1]
        l3_planner.ollama_lock = _Lock()
        try:
            l3_planner.call_plan("m", "Scout", "t")
        finally:
            l3_planner.requests.post, l3_planner.ollama_lock = real_post, real_lock
        self.assertEqual(sent["options"]["num_predict"],
                         l3_planner._PLAN_NUM_PREDICT)

    def _drive_partial(self, content, done_reason="length"):
        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": content},
                        "done_reason": done_reason, "eval_count": 1024}

        class _Lock:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_post, real_lock = l3_planner.requests.post, l3_planner.ollama_lock
        l3_planner.requests.post = lambda url, json=None, timeout=None: _Resp()
        l3_planner.ollama_lock = _Lock()
        try:
            l3_planner.call_plan("m", "Scout", "t")
        finally:
            l3_planner.requests.post, l3_planner.ollama_lock = real_post, real_lock

    def test_a_partial_plan_cut_by_the_limit_is_not_parsed(self):
        """The 21:52Z trial shape: 92 chars of valid plan prefix. Without the
        done_reason guard json.loads reports 'not JSON (line 3 column 16)' and
        sends the reader to the prompt. KILLS: removing the length check ahead
        of parsing."""
        try:
            self._drive_partial('{"task": "mine oak logs", "subtasks": [\n'
                                '  {"id": 1, "descrip')
        except l3_planner.TruncatedAnswer as e:
            self.assertIn("length", str(e))
        except l3_planner.PlanValidationError as e:
            self.fail("a truncated plan was reported as malformed JSON: %s" % e)
        else:
            self.fail("a plan cut by the token limit was accepted")

    def test_an_empty_plan_cut_by_the_limit_is_truncated_not_validation(self):
        """A behavioural pin, not a mutant-killer: an empty reply is caught by
        answer_text's own empty guard, so this passes with or without
        call_plan's done_reason check. It stays to pin the ERROR TYPE the
        orchestrator sees, which is what routes it to the failure plan."""
        with self.assertRaises(l3_planner.TruncatedAnswer):
            self._drive_partial("")

    def test_a_complete_plan_that_merely_says_length_is_still_refused(self):
        """A length stop means unusable whatever it contains — the same rule as
        the script call. KILLS: whitelisting a well-formed body even when the
        response says the model was cut off."""
        full = json.dumps({"task": "t", "subtasks": [
            {"id": 1, "description": "d", "criteria": "c"}]})
        with self.assertRaises(l3_planner.TruncatedAnswer):
            self._drive_partial(full, done_reason="length")

    def test_a_normal_plan_is_unaffected(self):
        """KILLS: a guard keyed on content length or shape rather than
        done_reason, which would refuse ordinary complete plans."""
        class _Resp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"message": {"content": json.dumps({
                    "task": "t", "subtasks": [
                        {"id": 1, "description": "d", "criteria": "c"}]})},
                    "done_reason": "stop", "eval_count": 100}

        class _Lock:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        real_post, real_lock = l3_planner.requests.post, l3_planner.ollama_lock
        l3_planner.requests.post = lambda url, json=None, timeout=None: _Resp()
        l3_planner.ollama_lock = _Lock()
        try:
            out = l3_planner.call_plan("m", "Scout", "t")
        finally:
            l3_planner.requests.post, l3_planner.ollama_lock = real_post, real_lock
        self.assertEqual(out.task, "t")


class TestATruncatedPlanBecomesAFailurePlan(unittest.TestCase):
    """TruncatedAnswer is a RuntimeError, not a ValueError. Before
    plan_orchestrator caught it, a plan cut off by the token limit escaped the
    planning thread as an unhandled exception and the goal died with only a
    traceback -- no failure plan, nothing for the caller to log."""

    def _run(self, exc):
        import plan_orchestrator

        def boom(*a, **kw):
            raise exc

        with mock.patch.object(plan_orchestrator.l3_planner, "call_plan",
                               side_effect=boom), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.plan_store, "archive"), \
             mock.patch.object(plan_orchestrator.trajectory_log, "log_plan_close"):
            return plan_orchestrator.execute_task(
                bot_name="Scout", model="m", task="keep the furnace fed",
                dispatch_fn=lambda d: "COMPLETED",
                world_state_fn=lambda: "",
            )

    def test_a_truncated_plan_yields_a_failed_plan_not_an_exception(self):
        """KILLS: catching only PlanValidationError, which lets the
        RuntimeError out of execute_task."""
        plan = self._run(l3_planner.TruncatedAnswer("cut off (done_reason=length)"))
        self.assertEqual(plan.status, "failed")
        self.assertEqual(plan.subtasks, [])
        self.assertEqual(plan.task, "keep the furnace fed")


class TestAnEmptyPlanWithNoScriptFailsTheGoal(unittest.TestCase):
    """2026-12-09, survive_night r5q1/r5q2/r5q3/r5q5: the planner replied
    `wants_script: true` with no steps and the script call came back empty, so
    the plan reached phase 2 with zero subtasks. `current_subtask()` was None
    on the first pass and the plan finalized COMPLETE -- 24 eval-minutes of
    doing nothing reported as a finished goal. An empty plan is a failure."""

    def _run(self, subtasks, script=None, on_script_returns=False):
        import plan_orchestrator
        from plan_schema import Plan

        plan = Plan(
            task="survive the night", bot="Scout",
            created_at="2026-12-09T00:00:00",
            status="executing", subtasks=subtasks,
            current_subtask_id=0,
        )
        if script is not None:
            plan.script = script
        dispatched = []

        with mock.patch.object(plan_orchestrator.l3_planner, "call_plan",
                               side_effect=lambda *a, **kw: plan), \
             mock.patch.object(plan_orchestrator.l3_planner, "call_exec",
                               side_effect=lambda *a, **kw: ([], None)), \
             mock.patch.object(plan_orchestrator.plan_store, "write"), \
             mock.patch.object(plan_orchestrator.plan_store, "archive"), \
             mock.patch.object(plan_orchestrator.trajectory_log,
                               "log_plan_close"):
            result = plan_orchestrator.execute_task(
                bot_name="Scout", model="m", task="survive the night",
                dispatch_fn=lambda d: dispatched.append(d) or "COMPLETED",
                world_state_fn=lambda: "",
                on_script=lambda p, s: on_script_returns,
            )
        return result, dispatched

    def test_a_plan_with_no_subtasks_and_no_script_fails(self):
        """KILLS: letting an empty plan fall into phase 2, where it finalizes
        'complete' having done nothing (the r5q1/r5q5 shape)."""
        result, dispatched = self._run([])
        self.assertEqual(dispatched, [], "an empty plan dispatched something")
        self.assertEqual(result.status, "failed",
                         "an empty plan must not finalize complete")
        self.assertTrue(result.meta.get("empty_plan"))

    def test_the_failure_is_recorded_with_a_reason(self):
        """KILLS: failing the plan silently, so a reader cannot tell an empty
        plan from a cancelled one."""
        result, _ = self._run([])
        self.assertIn("no subtasks", result.meta.get("empty_plan_reason", ""))

    def test_a_bound_script_plan_stays_open_not_failed_by_the_empty_plan_guard(self):
        """KILLS: overcorrecting -- failing every zero-subtask plan, including
        one whose script actually took the goal. The bind returns 'executing'
        before the guard is reached."""
        result, dispatched = self._run([], script="api.do('wait');",
                                       on_script_returns=True)
        self.assertEqual(result.status, "executing",
                         "a script that took the goal must not be failed, and "
                         "must not be closed before it reports done")
        self.assertFalse(result.meta.get("empty_plan"))

    def test_a_refused_script_with_no_steps_fails_naming_the_bind(self):
        """A refused bind with zero steps has nothing to run either, but it is
        the BIND failure (the guard above), not the empty-plan guard, so the
        two reasons stay distinguishable."""
        result, _ = self._run([], script="api.do('wait');",
                              on_script_returns=False)
        self.assertEqual(result.status, "failed")
        self.assertTrue(result.meta.get("script_bind_refused"),
                        "a refused bind must be reported as a bind failure")
        self.assertFalse(result.meta.get("empty_plan"),
                         "a refused bind is not an empty plan")


if __name__ == "__main__":
    unittest.main()
