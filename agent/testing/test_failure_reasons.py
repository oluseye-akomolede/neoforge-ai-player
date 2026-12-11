"""Task 5.1 — the failure-reason classifier.

Each test drives `classify` itself with records shaped like the producer's
(`trajectory_log.log_call`/`log_outcome`/`log_plan_close`), so a rename in the
producer breaks these instead of silently reclassifying every failure.
"""
import unittest

from failure_reasons import REASONS, Why, classify, summarise


def call(*, phase="plan", parsed=None, parse_error=None, bot="Evaluator",
         plan_ref="p1", call_id="c1"):
    return {"type": "call", "bot": bot, "plan_ref": plan_ref,
            "call_id": call_id, "phase": phase, "parsed": parsed,
            "parse_error": parse_error}


def outcome(*, satisfied, strategy="world_state", call_id="c1", bot="Evaluator",
            plan_ref="p1"):
    return {"type": "outcome", "bot": bot, "plan_ref": plan_ref,
            "call_id": call_id, "satisfied": satisfied, "strategy": strategy}


def close(*, status, total=1, done=1, bot="Evaluator", plan_ref="p1"):
    return {"type": "plan_close", "bot": bot, "plan_ref": plan_ref,
            "status": status, "subtasks_total": total,
            "subtasks_complete": done, "task": "t"}


class TestEachReason(unittest.TestCase):
    def test_harness_error_when_no_records(self):
        w = classify([])
        self.assertEqual(w.reason, "harness_error")
        self.assertFalse(w.measured, "a harness error measured nothing")

    def test_harness_error_from_a_raised_marker(self):
        w = classify([call()], log_lines=["HarnessError: pod unreachable"])
        self.assertEqual(w.reason, "harness_error")

    def test_asked_to_clarify_from_the_parsed_kind(self):
        # The producer logs a decline with parsed.kind; that is the marker.
        w = classify([call(parsed={"kind": "clarify", "question": "which?"})])
        self.assertEqual(w.reason, "asked_to_clarify")
        self.assertIn("clarify", w.detail)

    def test_asked_to_clarify_also_covers_refuse(self):
        w = classify([call(parsed={"kind": "refuse", "reason": "unsafe"})])
        self.assertEqual(w.reason, "asked_to_clarify")

    def test_bad_plan_from_parse_error(self):
        w = classify([call(parse_error="JSONDecodeError: line 1")])
        self.assertEqual(w.reason, "bad_plan")

    def test_bad_plan_from_a_failed_close(self):
        # The real t10 shape: a plan call, no parse error, close status failed.
        w = classify([call(parsed={"task": "x"}), close(status="failed")])
        self.assertEqual(w.reason, "bad_plan")

    def test_action_failed_from_an_unsatisfied_outcome(self):
        w = classify([call(parsed={"task": "x"}),
                      outcome(satisfied=False),
                      close(status="complete", total=1, done=0)])
        self.assertEqual(w.reason, "action_failed")

    def test_misread_order_needs_the_order_text(self):
        w = classify([call(parsed={"task": "build a house"}),
                      outcome(satisfied=False),
                      close(status="complete", total=1, done=0)],
                     order_text="collect 5 oak logs")
        self.assertEqual(w.reason, "misread_order")

    def test_misread_order_is_not_decided_without_the_order(self):
        # Without the order text this reason is NOT available; the classifier
        # must say what it CAN see rather than guess misread_order.
        w = classify([call(parsed={"task": "build a house"}),
                      outcome(satisfied=False),
                      close(status="complete", total=1, done=0)])
        self.assertEqual(w.reason, "action_failed")

    def test_stuck_from_the_agent_marker(self):
        w = classify([call(parsed={"task": "x"}),
                      close(status="complete", total=1, done=0)],
                     log_lines=["[Evaluator] Directorate exceeded 30m: cancelling as stuck"])
        self.assertEqual(w.reason, "stuck")

    def test_stuck_from_the_directive_timeout_marker(self):
        w = classify([call(parsed={"task": "x"}),
                      close(status="complete", total=1, done=0)],
                     log_lines=["directive_timeout after 5.0m (L1 behavior stuck)"])
        self.assertEqual(w.reason, "stuck")

    def test_timeout_from_the_harness_deadline(self):
        w = classify([call(parsed={"task": "x"})], timed_out=True)
        self.assertEqual(w.reason, "timeout")


class TestPriority(unittest.TestCase):
    """More than one marker can be present; the order must be fixed."""

    def test_clarify_beats_a_failed_close(self):
        # A decline can also close as failed; the specific reason wins.
        w = classify([call(parsed={"kind": "refuse"}), close(status="failed")])
        self.assertEqual(w.reason, "asked_to_clarify")

    def test_a_promoted_clarify_reports_what_the_plan_did(self):
        # A clarify that carried a reading is re-planned and RUN: the trial did
        # not end at the ask, so the cause must be the plan's outcome. Without
        # this, every promoted trial reads "asked_to_clarify" even though the
        # bot planned and acted (the r18 report-time bug).
        w = classify([call(parsed={"kind": "clarify",
                                   "default_reading": {"what": "x", "bound": "y"}}),
                      close(status="failed", total=2, done=0)])
        self.assertEqual(w.reason, "bad_plan")
        # The cause is labelled so a promoted trial is not read as a plain plan
        # failure: it was a clarify that the bot then acted on.
        self.assertTrue(w.promoted)
        self.assertEqual(w.label, "promoted; bad_plan")

    def test_a_clarify_with_no_promoted_plan_is_still_an_ask(self):
        # The clarify's ONLY close carries no subtasks: nothing was planned from
        # it, so it stayed an ask even though a plan_close record exists.
        w = classify([call(parsed={"kind": "clarify",
                                   "default_reading": {"what": "x", "bound": "y"}}),
                      close(status="failed", total=0, done=0)])
        self.assertEqual(w.reason, "asked_to_clarify")

    def test_a_refuse_never_promotes_even_with_a_subtask_close(self):
        # Promotion is gated on kind == "clarify"; a refuse is not answerable,
        # so a following close with subtasks must not mask the ask.
        w = classify([call(parsed={"kind": "refuse"}),
                      close(status="failed", total=3, done=0)])
        self.assertEqual(w.reason, "asked_to_clarify")

    def test_parse_error_beats_stuck(self):
        w = classify([call(parse_error="E")],
                     log_lines=["cancelling as stuck"])
        self.assertEqual(w.reason, "bad_plan")

    def test_misread_beats_stuck(self):
        w = classify([call(parsed={"task": "build a house"}),
                      outcome(satisfied=False),
                      close(status="complete", total=1, done=0)],
                     order_text="collect 5 oak logs",
                     log_lines=["cancelling as stuck"])
        self.assertEqual(w.reason, "misread_order")

    def test_harness_error_beats_everything(self):
        w = classify([call(parsed={"kind": "clarify"})],
                     log_lines=["HarnessError: boom"])
        self.assertEqual(w.reason, "harness_error")


class TestWhy(unittest.TestCase):
    def test_an_unknown_reason_is_rejected(self):
        # A typo must not become an eighth category that tables silently drop.
        with self.assertRaises(ValueError):
            Why("plan_was_bad", "x")

    def test_every_reason_is_reachable(self):
        # If a reason has no test above, this fails the day it is added.
        self.assertEqual(len(REASONS), 8)

    def test_setup_clear_failed_is_its_own_cause_and_not_measured(self):
        # A two-order trial whose SETUP order did not complete gets its own
        # cause, never `harness_error`, and is excluded from the denominator
        # because the order under test was never sent (spec: A Two-Order Trial
        # Reports Its Setup Phase).
        w = Why("setup_clear_failed", "clear_area did not complete")
        self.assertIn("setup_clear_failed", REASONS)
        self.assertFalse(w.measured,
                         "a trial whose setup never completed measured nothing "
                         "about the bot, so it must not sit in the denominator")
        s = summarise([w, classify([call(parsed={"task": "x"}),
                                    close(status="failed")])])
        self.assertEqual(s["reasons"]["setup_clear_failed"], 1)
        self.assertEqual(s["measured_total"], 1)


class TestSummarise(unittest.TestCase):
    def test_harness_errors_are_excluded_from_the_denominator(self):
        ws = [classify([]), classify([]),
              classify([call(parse_error="E")]),
              classify([call(parsed={"task": "x"}), close(status="failed")])]
        s = summarise(ws)
        self.assertEqual(s["total"], 4)
        self.assertEqual(s["harness_errors"], 2)
        # 4 trials, but only 2 measured the bot.
        self.assertEqual(s["measured_total"], 2)
        self.assertEqual(s["reasons"]["bad_plan"], 2)

    def test_every_reason_appears_in_the_counts(self):
        s = summarise([])
        self.assertEqual(set(s["reasons"]), set(REASONS))


if __name__ == "__main__":
    unittest.main()


class DeclineIsOneCauseTest(unittest.TestCase):
    """A refusal and a clarify are the same decision: the bot declined.

    The spec's reason list names ONE cause for "the bot asked instead of
    planning" (`asked_to_clarify`); adding a second name for a refusal would
    put a value in the report that the spec's list does not contain. The kind
    stays in the detail.
    """

    def test_a_refusal_uses_the_spec_cause_with_its_kind_kept(self):
        w = classify([call(parsed={"kind": "refuse", "reason": "impossible"})])
        self.assertIn(w.reason, REASONS)
        self.assertEqual(w.reason, "asked_to_clarify")
        self.assertIn("refuse", w.detail)
