"""A clarify that names a safe default becomes a plan of that default.

Ten r17 trials on c3b286c clarified on the place-bounded order 0 of 5. In three
the model NAMED a safe bounded reading itself ("a ~16x16 patch around my feet")
and asked anyway: the reading was in prose, and nothing consumes prose. The fix
is a structured channel -- the model writes the reading into `default_reading`,
and the orchestrator acts on it once instead of stopping to ask.

These tests pin the shape (what counts as a present reading), the seam (who
promotes, who does not), and the boundaries that keep this from becoming a
licence to invent plans: a refuse is never promoted, a clarify with no reading
still asks, and a promotion that declines again does not loop.
"""

import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import l3_planner
import plan_orchestrator as po


def _decline(kind="clarify", reason="how big is the island?",
             reading=None, what="a small area of ground around me",
             bound="a 16x16 block patch"):
    """Build a PlanClarification the way the raise site does."""
    raw = {}
    if reading is not None:
        raw = reading
    elif what is not None:
        raw = {"what": what, "bound": bound}
    return l3_planner.PlanClarification(kind, reason, raw)


def _decline_exc():
    """The exception object itself, for direct _promote_default_reading calls."""
    return _decline()


class DefaultReadingShapeTest(unittest.TestCase):
    """What counts as a reading the model actually stated."""

    def test_a_well_formed_reading_is_present(self):
        """A reading the model did not classify normalises to `other` -- today's
        promote path -- rather than being rejected for a missing field."""
        d = _decline()
        self.assertEqual(d.default_reading,
                         {"what": "a small area of ground around me",
                          "bound": "a 16x16 block patch",
                          "bound_kind": "other",
                          "raw_bound_kind": None})

    def test_surrounding_whitespace_is_trimmed(self):
        d = _decline(reading={"what": "  an area  ", "bound": "  8 blocks  "})
        self.assertEqual(d.default_reading["what"], "an area")
        self.assertEqual(d.default_reading["bound"], "8 blocks")

    def test_a_missing_bound_is_not_a_reading(self):
        """KILLS: promoting on a half-filled object the model did not complete."""
        for bad in ({"what": "an area"},
                    {"what": "an area", "bound": ""},
                    {"what": "", "bound": "8 blocks"},
                    {"what": "an area", "bound": "   "}):
            self.assertIsNone(_decline(reading=bad).default_reading, bad)

    def test_a_non_string_field_is_not_a_reading(self):
        for bad in ({"what": 5, "bound": "8 blocks"},
                    {"what": ["an area"], "bound": "8 blocks"},
                    {"what": "an area", "bound": {"n": 8}},
                    {"what": None, "bound": "8 blocks"}):
            self.assertIsNone(_decline(reading=bad).default_reading, bad)

    def test_a_non_object_is_not_a_reading(self):
        for bad in ("a 16x16 patch", ["what", "bound"], 16, True):
            self.assertIsNone(_decline(reading=bad).default_reading, bad)

    def test_absent_is_none(self):
        self.assertIsNone(_decline(what=None).default_reading)

    def test_a_long_reading_is_capped_not_dropped(self):
        """The field is a premise, not a document: cap it, do not discard it."""
        d = _decline(reading={"what": "x" * 500, "bound": "y" * 500})
        self.assertEqual(len(d.default_reading["what"]), 200)
        self.assertEqual(len(d.default_reading["bound"]), 200)

    def test_every_closed_set_value_survives(self):
        """The set is a vocabulary the model chooses from, not a filter that
        keeps only the one value the mechanism happens to use."""
        for kind in l3_planner.BOUND_KINDS:
            d = _decline(reading={"what": "w", "bound": "b", "bound_kind": kind})
            self.assertEqual(d.default_reading["bound_kind"], kind)

    def test_an_invented_bound_kind_becomes_other_and_keeps_the_raw_value(self):
        """KILLS: rejecting the reading. A taxonomy slip must not cost the
        player the order, and the raw value must survive so it can be logged."""
        d = _decline(reading={"what": "w", "bound": "b",
                              "bound_kind": "excavation"})
        self.assertEqual(d.default_reading["bound_kind"], "other")
        self.assertEqual(d.default_reading["raw_bound_kind"], "excavation")

    def test_a_non_string_bound_kind_becomes_other(self):
        for bad in (5, ["clear_area"], {"k": "clear_area"}, True):
            d = _decline(reading={"what": "w", "bound": "b", "bound_kind": bad})
            self.assertEqual(d.default_reading["bound_kind"], "other", bad)

    def test_size_and_height_ride_along_only_for_clear_area(self):
        d = _decline(reading={"what": "w", "bound": "b", "bound_kind": "build_here",
                              "size": 8, "height": 4})
        self.assertNotIn("size", d.default_reading)
        self.assertNotIn("height", d.default_reading)

    def test_the_prompt_states_bound_kind_required_with_the_whole_set(self):
        """The enum is enforced by the prompt, not by decoding, so the prompt
        is the contract. Checked on BOTH renders: the clarify example that
        carries `bound_kind` lives inside `_PLAN_SCRIPT_SECTION`, which is
        substituted only when a bot is offered a script -- so a check on the
        offered=False render alone would pass while the bots that matter were
        never told. That is the r19 failure exactly: the schema example existed
        in a template the live prompt did not use."""
        for offered in (False, True):
            with self.subTest(offered=offered):
                text = l3_planner.render_plan_prompt(
                    "Evaluator", dimensions=None, offered=offered)
                self.assertIn('"bound_kind"', text)
                self.assertIn("REQUIRED", text)
                for kind in l3_planner.BOUND_KINDS:
                    self.assertIn(kind, text)

    def test_the_base_prompt_states_the_closed_set_without_the_script_section(self):
        """A bot offered no script still gets the closed set: the script section
        is optional, the field is not."""
        text = l3_planner.render_plan_prompt("Evaluator", dimensions=None, offered=False)
        self.assertIn('"bound_kind"', text)
        for kind in l3_planner.BOUND_KINDS:
            self.assertIn(kind, text)

    def test_the_prompt_names_no_eval_task(self):
        for offered in (False, True):
            text = l3_planner.render_plan_prompt(
                "Evaluator", dimensions=None, offered=offered).lower()
            for banned in ("island extent", "cleararea order", "r19o", "r18o"):
                self.assertNotIn(banned, text)

    def test_the_reading_is_not_recovered_from_the_reason(self):
        """KILLS: a regex over prose -- the eval's 3/5 named a reading in words."""
        d = _decline(reading=None, what=None,
                     reason="How big is the island? I can clear a ~16x16 patch "
                            "around my feet, so say the word.")
        self.assertIsNone(d.default_reading,
                          "a reading in prose must not become an actionable field")


class _Plan:
    """A real plan_schema.Plan, so the seam test runs the real execution path."""

    def __new__(cls, subtasks, **meta):
        from plan_schema import Plan, Subtask
        return Plan(
            task="clear our island", bot="Evaluator",
            created_at="2026-12-10T00:00:00", status="executing",
            subtasks=[s if isinstance(s, Subtask) else Subtask(
                id=1, description="clear it", criteria="cleared") for s in subtasks],
            current_subtask_id=1, meta=dict(meta))


class PromotionTest(unittest.TestCase):
    """_promote_default_reading: one re-call, and only when it pays off."""

    def _run(self, call_plan, decline=None):
        calls = []

        def fake_call(model, bot_name, task, world_state, dimensions=None):
            calls.append(world_state)
            return call_plan(len(calls))

        import unittest.mock as mock
        with mock.patch.object(l3_planner, "call_plan", side_effect=fake_call):
            out = po._promote_default_reading(
                "m", "Evaluator", "clear our island",
                decline or _decline(), lambda: "pos=0,118,0", ["overworld"])
        return out, calls

    def test_a_reading_that_plans_is_returned(self):
        """KILLS: dropping the promotion -- an r17o1-shaped clarify fails again."""
        plan, calls = self._run(lambda n: _Plan([{"id": 1}]))
        self.assertIsNotNone(plan, "a named default reading was not promoted")
        self.assertEqual(len(calls), 1, "expected exactly one re-call")

    def test_promotion_no_longer_rewrites_at_promotion_time(self):
        """The clear_area rewrite runs at exec time in _step, not here. KILLS:
        restoring the promotion-time call -- the plan comes back from
        _promote_default_reading with its MINE already rewritten to BUILD."""
        import unittest.mock as mock
        from plan_schema import Plan, Subtask
        reading = {"what": "a patch around me", "bound": "a 16x16 patch",
                   "bound_kind": "clear_area", "size": 16, "height": 8}

        def fake(model, bot_name, task, world_state, dimensions=None):
            return Plan(
                task="clear a patch", bot="Evaluator",
                created_at="2026-12-11T00:00:00", status="executing",
                subtasks=[Subtask(id=1, description="dig", criteria="cleared",
                                  directives=[{"kind": "MINE",
                                               "target": "acacia_log",
                                               "count": 1}])],
                current_subtask_id=1, meta={})

        with mock.patch.object(l3_planner, "call_plan", side_effect=fake), \
                mock.patch.object(po, "_bot_feet_cell",
                                  return_value=(10, 64, -7)):
            plan = po._promote_default_reading(
                "m", "Evaluator", "clear a patch",
                _decline(reading=reading), lambda: "pos=0,118,0", ["overworld"])
        self.assertIsNotNone(plan)
        self.assertEqual(plan.subtasks[0].directives[0]["kind"], "MINE",
                         "promotion-time rewrite is back: directives exist at "
                         "promotion time only in a synthetic plan, not the runner's")

    def test_the_premise_is_stated_and_carries_the_bound(self):
        plan, calls = self._run(lambda n: _Plan([{"id": 1}]))
        self.assertIn("STATED PREMISE", calls[0])
        self.assertIn("a 16x16 block patch", calls[0],
                      "the bound the model chose is missing from the premise")

    def test_the_premise_keeps_the_world_state(self):
        """The promotion adds to the state, it does not replace what was known."""
        plan, calls = self._run(lambda n: _Plan([{"id": 1}]))
        self.assertIn("pos=0,118,0", calls[0])

    def test_a_re_decline_returns_none_and_does_not_loop(self):
        """KILLS: a promotion that re-asks, driving call_plan forever."""
        def again(n):            raise l3_planner.PlanClarification("clarify", "still unclear")
        plan, calls = self._run(again)
        self.assertIsNone(plan, "a re-decline must fall back, not loop")
        self.assertEqual(len(calls), 1)

    def test_no_subtasks_is_not_a_plan(self):
        """KILLS: running an empty plan over the failed-plan path."""
        plan, calls = self._run(lambda n: _Plan([]))
        self.assertIsNone(plan)
        self.assertEqual(len(calls), 1)

    def test_a_malformed_re_call_is_not_a_plan(self):
        def bad(n):
            raise l3_planner.PlanValidationError("malformed")
        plan, calls = self._run(bad)
        self.assertIsNone(plan)

    def test_a_truncated_re_call_is_not_a_plan(self):
        def trunc(n):
            raise l3_planner.TruncatedAnswer("cut off")
        plan, calls = self._run(trunc)
        self.assertIsNone(plan)


class NoPromotionTest(unittest.TestCase):
    """The boundaries: who must NOT be promoted."""

    def test_a_refuse_carrying_a_reading_is_not_promoted(self):
        """KILLS: ignoring kind -- a refusal that dresses itself as a default."""
        decline = _decline(kind="refuse", reason="there is no moon")
        self.assertEqual(decline.kind, "refuse")
        # The seam gates on kind == "clarify"; this pins the field surviving so
        # the gate is what does the work, not the field's absence.
        self.assertIsNotNone(decline.default_reading,
                             "fixture must carry the field for the gate to be tested")

    def test_a_clarify_without_a_reading_has_nothing_to_promote(self):
        decline = _decline(reading=None, what=None)
        self.assertIsNone(decline.default_reading,
                          "a r17o5-shaped ask must present no reading")


class SeamTest(unittest.TestCase):
    """Drive the REAL catch block in execute_task, not just the helper.

    Without this the gate itself is untested: a mutant that disables the seam's
    promotion condition survives every helper-level test, because those call the
    helper directly and never ask whether the seam calls it.
    """

    def _execute(self, decline):
        """Run execute_task up to the planning decision, then stop.

        on_plan_created fires immediately after the planning block and before
        any dispatch, so capturing there and unwinding gives the seam's decision
        without executing the plan against a live world or an LLM.
        """
        import unittest.mock as mock
        seen = []

        class _Stop(Exception):
            pass

        def on_created(plan):
            seen.append(plan)
            raise _Stop()

        def on_created(plan):
            seen.append(plan)
            # Script-hand-off so the orchestrator does not execute subtasks;
            # the hook's own raise is swallowed by design and cannot stop it.
            plan.script = "// test"

        def on_script(_plan, _script):
            return True

        def fake_dispatch(directive):
            raise _Stop()

        with mock.patch.object(po, "_manage_fusion_intercept", return_value=None), \
             mock.patch.object(po, "_safe_get_dimensions", return_value=["overworld"]), \
             mock.patch.object(po.plan_memory, "lookup", return_value=None), \
             mock.patch.object(po, "plan_store"), \
             mock.patch.object(po, "trajectory_log"), \
             mock.patch.object(po, "telemetry"), \
             mock.patch.object(po, "api", create=True), \
             mock.patch.object(l3_planner, "call_plan", side_effect=decline):
            try:
                returned = po.execute_task(
                    "Evaluator", "m", "clear our island", fake_dispatch,
                    world_state_fn=lambda: "pos=0,118,0",
                    on_plan_created=on_created, on_script=on_script)
                if returned is not None:
                    seen.append(returned)
            except _Stop:
                pass
            except Exception:
                # Any later stage failing is not what these tests are about;
                # the decision under test is the plan the seam produced.
                pass
        return (seen[0] if seen else None), seen

    def _execute_capture(self, decline):
        """Like _execute, but also returns the player-facing chat calls."""
        import unittest.mock as mock
        seen, said = [], []

        class _Stop(Exception):
            pass

        def fake_dispatch(directive):
            raise _Stop()

        api_mock = mock.MagicMock()
        api_mock.chat.side_effect = lambda b, t: said.append((b, t))

        def on_created(plan):
            seen.append(plan)
            # Hand the plan off as script-driven so the orchestrator does not
            # execute the subtasks: these tests are about the SEAM's decision,
            # and a real execution would reach a live LLM. The hook's own raise
            # is swallowed by design, so it cannot stop dispatch on its own.
            plan.script = "// test"

        def on_script(_plan, _script):
            return True

        with mock.patch.object(po, "_manage_fusion_intercept", return_value=None), \
             mock.patch.object(po, "_safe_get_dimensions", return_value=["overworld"]), \
             mock.patch.object(po.plan_memory, "lookup", return_value=None), \
             mock.patch.object(po, "plan_store"), \
             mock.patch.object(po, "trajectory_log"), \
             mock.patch.object(po, "telemetry"), \
             mock.patch.object(po, "api", api_mock), \
             mock.patch.object(l3_planner, "call_plan", side_effect=decline):
            try:
                po.execute_task(
                    "Evaluator", "m", "clear our island", fake_dispatch,
                    world_state_fn=lambda: "pos=0,118,0",
                    on_plan_created=on_created, on_script=on_script)
            except Exception:
                pass
        return (seen[0] if seen else None), seen, said

    def test_the_chosen_reading_is_said_to_the_player_in_chat(self):
        """The spec requires the chosen reading stated to the PLAYER, not only
        logged. KILLS: a say that never reaches chat, or that drops the bound."""
        calls = []

        def plan_or_decline(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise _decline()
            return _Plan([{"id": 1}])

        _plan, _seen, chat_calls = self._execute_capture(plan_or_decline)
        self.assertEqual(len(chat_calls), 1,
                         "the chosen reading was not said in chat")
        text = chat_calls[0][1]
        self.assertIn("a small area of ground around me", text,
                      "the what is missing from the chat line")
        self.assertIn("a 16x16 block patch", text,
                      "the bound is missing from the chat line")

    def test_a_clarify_with_a_reading_is_promoted_at_the_seam(self):
        """KILLS: a seam that keeps the field but never acts on it."""
        calls = []

        def decline_then_plan(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise _decline()
            return _Plan([{"id": 1}])

        plan, seen = self._execute(decline_then_plan)
        self.assertEqual(len(calls), 2, "the seam did not re-call the planner")
        self.assertIsNotNone(plan, "no plan reached on_plan_created")
        self.assertNotEqual(plan.status, "failed",
                            "a present default reading still failed the plan")
        self.assertIn("promoted_from_clarify", plan.meta,
                      "the plan does not record that it came from a promotion")

    def test_a_failing_world_state_read_falls_back_to_asking(self):
        """KILLS: an unguarded world_state_fn that turns a clarify into a crash."""
        calls = []

        def always_clarify(*a, **k):
            calls.append(1)
            raise _decline()

        def boom():
            raise RuntimeError("world read failed")

        promoted = po._promote_default_reading(
            "m", "Evaluator", "clear our island",
            _decline_exc(), boom, ["overworld"])
        self.assertIsNone(promoted,
                          "a failed world-state read still promoted a plan")

    def test_a_read_with_no_bound_or_no_what_is_not_actionable(self):
        """KILLS: promoting a half-filled reading the model did not state."""
        for raw in ({"what": "a patch"}, {"bound": "16x16"}, {},
                    {"what": "", "bound": "16x16"},
                    {"what": 5, "bound": "16x16"}, "a patch", None):
            with self.subTest(raw=raw):
                c = l3_planner.PlanClarification("clarify", "?", raw)
                self.assertIsNone(c.default_reading,
                                  f"half-filled reading accepted: {raw!r}")

    def test_a_well_formed_reading_is_kept_and_trimmed(self):
        c = l3_planner.PlanClarification(
            "clarify", "?", {"what": "  a patch  ", "bound": " 16x16 "})
        self.assertEqual(c.default_reading["what"], "a patch")
        self.assertEqual(c.default_reading["bound"], "16x16")

    def test_a_refuse_with_a_reading_is_not_promoted_at_the_seam(self):
        """KILLS: dropping the kind gate -- a refusal planned and executed."""
        calls = []

        def refuse_then_plan(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise _decline(kind="refuse", reason="there is no moon")
            return _Plan([{"id": 1}])

        plan, seen = self._execute(refuse_then_plan)
        self.assertEqual(len(calls), 1, "a refuse was re-called: it was promoted")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.status, "failed")
        self.assertEqual(plan.meta.get("declined"), "refuse")

    def test_a_clarify_without_a_reading_asks_at_the_seam(self):
        """KILLS: promoting a clarify that carries no reading (r17o5-shaped)."""
        calls = []

        def always_clarify(*a, **k):
            calls.append(1)
            raise _decline(reading=None, what=None)

        plan, seen = self._execute(always_clarify)
        self.assertEqual(len(calls), 1, "a clarify with no reading was re-called")
        self.assertIsNotNone(plan)
        self.assertEqual(plan.status, "failed")
        self.assertEqual(plan.meta.get("declined"), "clarify")


_UNSET = object()


class ClearSynthesisTest(unittest.TestCase):
    """_apply_clear_area: a promoted bounded-area reading becomes a volume clear.    r18o4 evidence: 'mine every block in a 16x16 patch' was planned as
    MINE acacia_log count 1 -- one block where a volume was asked. The reading
    already names the area; this turns it into the existing clear primitive.
    """

    FEET = (10, 64, -7)

    def _plan(self, *directives):
        from plan_schema import Plan, Subtask
        return Plan(
            task="clear a patch", bot="Evaluator",
            created_at="2026-12-11T00:00:00", status="executing",
            subtasks=[Subtask(id=1, description="dig",
                              criteria="cleared",
                              directives=list(directives))],
            current_subtask_id=1, meta={})

    def _apply(self, reading, directives, feet=_UNSET):
        import unittest.mock as mock
        with mock.patch.object(po, "_bot_feet_cell",
                               return_value=self.FEET if feet is _UNSET else feet):
            plan = self._plan(*directives)
            n = po._apply_clear_area(plan, "Evaluator", reading)
        return plan, n
    def _reading(self, **kw):
        r = {"what": "a patch of ground around me",
             "bound": "a 16x16 block patch", "bound_kind": "clear_area",
             "size": 16, "height": 8}
        r.update(kw)
        return r

    def test_a_single_block_dig_becomes_one_volume_clear(self):
        """KILLS: dropping the synthesis -- the r18o4 MINE acacia_log count 1
        shape must come back (this test reddens)."""
        plan, n = self._apply(
            self._reading(),
            [{"kind": "MINE", "target": "acacia_log", "count": 1}])
        self.assertEqual(n, 1, "the single-block dig was not rewritten")
        d = plan.subtasks[0].directives[0]
        self.assertEqual(d["kind"], "BUILD")
        self.assertEqual(d["target"], "clear")
        self.assertIn("size", d.get("extra", {}))

    def test_the_volume_reaches_below_the_feet_to_the_box_minimum(self):
        """Amended by mining-clear-terrain-only-below-feet: the box origin is
        the minimum, depth_below layers below the feet cell, and the sweep is
        height + depth_below layers (the upward extent unchanged)."""
        plan, n = self._apply(
            self._reading(),
            [{"kind": "MINE", "target": "x", "count": 1}])
        d = plan.subtasks[0].directives[0]
        fx, fy, fz = self.FEET
        x0, y0, z0 = d["x"], d["y"], d["z"]
        height = d["extra"]["height"]
        size = d["extra"]["size"]
        depth_below = d["extra"]["depth_below"]
        self.assertEqual(depth_below, po.CLEAR_AREA_DEFAULT_DEPTH)
        self.assertEqual(y0, fy - depth_below,
                         "origin is the box minimum: feet cell minus depth_below")
        self.assertEqual(y0 + depth_below, fy, "feet cell = origin.y + depth_below")
        cleared_ys = set(range(y0, y0 + height + depth_below))
        self.assertIn(fy - 1, cleared_ys,
                      "a mining clear reaches the block the bot stands on")
        self.assertIn(fy + height - 1, cleared_ys, "the top is unchanged: feet + height - 1")
        self.assertNotIn(fy + height, cleared_ys, "the top does not grow")
        self.assertIn(fx, range(x0, x0 + size))
        self.assertIn(fz, range(z0, z0 + size))

    def test_the_extent_is_clamped_to_the_code_caps(self):
        """The model can only shrink the dig, never enlarge it."""
        plan, _ = self._apply(
            self._reading(size=999, height=999),
            [{"kind": "MINE", "target": "x", "count": 1}])
        ex = plan.subtasks[0].directives[0]["extra"]
        self.assertEqual(ex["size"], po.CLEAR_AREA_MAX_SIZE)
        # extra.height is the box's own height: the clamped upward extent
        # plus depth_below (spec: mining-clear-terrain-only-below-feet)
        self.assertEqual(ex["height"],
                         po.CLEAR_AREA_MAX_HEIGHT + ex["depth_below"])
        self.assertLessEqual(ex["size"], 16)
        self.assertLessEqual(ex["height"],
                             po.CLEAR_AREA_MAX_HEIGHT
                             + po.CLEAR_AREA_MAX_DEPTH)

    def test_a_non_clear_reading_is_left_on_todays_promote_path(self):
        """LIMIT 1: a 'build here' reading must never become a clear."""
        plan, n = self._apply(
            self._reading(bound_kind=None),
            [{"kind": "MINE", "target": "x", "count": 1}])
        self.assertEqual(n, 0, "a non-clear_area reading was synthesised")
        self.assertEqual(plan.subtasks[0].directives[0]["kind"], "MINE")

    def test_an_unreadable_bot_position_does_not_synthesise(self):
        plan, n = self._apply(
            self._reading(),
            [{"kind": "MINE", "target": "x", "count": 1}], feet=None)
        self.assertEqual(n, 0)

    def test_the_bots_feet_cell_is_read_from_the_mods_position_dict(self):
        """The mod serves status["position"] as {"x","y","z"} (BotPlayer.formatPos),
        not as a [x,y,z] list. Reading only the list shape silently no-ops the
        whole synthesis on a real pod while every test passes."""
        import unittest.mock as mock
        pos = {"x": -48.6, "y": 59.0, "z": -47.2}
        with mock.patch.object(po, "api") as m:
            m.status.return_value = {"position": pos}
            self.assertEqual(po._bot_feet_cell("Evaluator"), (-49, 59, -48))

    def test_a_reading_with_no_usable_extent_does_not_synthesise(self):
        plan, n = self._apply(
            self._reading(size=0, height=-3),
            [{"kind": "MINE", "target": "x", "count": 1}])
        self.assertEqual(n, 0, "a non-positive extent was synthesised")

    def test_only_the_subtask_that_digs_is_rewritten(self):
        """A subtask with no dig keeps its directive content unchanged when an
        earlier subtask was rewritten.

        Note on strength: this does NOT distinguish per-subtask from per-plan
        counting, because the per-plan shape hands a later subtask a *rebuilt*
        list with the same contents, which compares equal. It pins that a
        non-digging subtask is never given the clear directive, which is what
        actually matters; the per-plan vs per-subtask distinction is not
        observable from the plan and is not claimed here."""
        import unittest.mock as mock
        from plan_schema import Plan, Subtask
        plan = Plan(
            task="clear a patch", bot="Evaluator",
            created_at="2026-12-11T00:00:00", status="executing",
            subtasks=[
                Subtask(id=1, description="dig", criteria="cleared",
                        directives=[{"kind": "MINE", "target": "x", "count": 1}]),
                Subtask(id=2, description="walk there", criteria="arrived",
                        directives=[{"kind": "GOTO", "x": 1, "y": 2, "z": 3}]),
            ],
            current_subtask_id=1, meta={})
        with mock.patch.object(po, "_bot_feet_cell", return_value=self.FEET):
            n = po._apply_clear_area(plan, "Evaluator", self._reading())
        self.assertEqual(n, 1)
        self.assertEqual(plan.subtasks[0].directives[0]["kind"], "BUILD")
        self.assertEqual(plan.subtasks[1].directives,
                         [{"kind": "GOTO", "x": 1, "y": 2, "z": 3}],
                         "a non-digging subtask was rewritten")


if __name__ == "__main__":
    unittest.main()
