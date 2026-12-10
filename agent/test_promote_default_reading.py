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
        d = _decline()
        self.assertEqual(d.default_reading,
                         {"what": "a small area of ground around me",
                          "bound": "a 16x16 block patch"})

    def test_surrounding_whitespace_is_trimmed(self):
        d = _decline(reading={"what": "  an area  ", "bound": "  8 blocks  "})
        self.assertEqual(d.default_reading, {"what": "an area", "bound": "8 blocks"})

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
        def again(n):
            raise l3_planner.PlanClarification("clarify", "still unclear")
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
                    on_plan_created=on_created)
                if returned is not None:
                    seen.append(returned)
            except _Stop:
                pass
            except Exception:
                # Any later stage failing is not what these tests are about;
                # the decision under test is the plan the seam produced.
                pass
        return (seen[0] if seen else None), seen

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
        self.assertEqual(c.default_reading,
                         {"what": "a patch", "bound": "16x16"})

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


if __name__ == "__main__":
    unittest.main()
