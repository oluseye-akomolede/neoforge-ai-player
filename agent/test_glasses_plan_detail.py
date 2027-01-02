"""Tests for the plan detail on the glasses status body (change
glasses-voice-command).

Written FIRST, against the spec delta
``openspec/changes/glasses-voice-command/specs/dashboard/spec.md``
(Requirement: Plan Detail On The Glasses Status Body, and the plan-block
parts of Glasses Status Body / Response Size Is Bounded). Against the
pre-change code every test in the PlanBlockTest class fails because
``build_payload`` emits no ``plan`` key at all.

Run bounded:
  (ulimit -v 4194304; nice -n 19 python3 -m unittest test_glasses_plan_detail -v)
"""

import json
import os
import sys
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# reuse the fastapi stub installed by the status suite
import test_glasses_status as _st  # noqa: E402
from dashboard import glasses  # noqa: E402
from dashboard.state import shared_state  # noqa: E402

_ts = _st._seed_bot
_clear_state = _st._clear_state
NOW = 5000.0


def _seed(name="Bot", **extra):
    return _ts(name, **extra)


def _ev(bot, type_, ts, **kw):
    d = {"bot": bot, "type": type_, "ts": ts}
    d.update(kw)
    shared_state.push_event(d)


def _payload(api=None):
    if api is None:
        api = _st._FakeApi()
    glasses._clock = lambda: NOW
    return glasses.build_payload(api, shared_state.snapshot(), NOW)


def _bot(out, name="Bot"):
    for b in out["bots"]:
        if b["name"] == name:
            return b
    raise AssertionError(f"bot {name} absent: {[b['name'] for b in out['bots']]}")


class _Base(unittest.TestCase):
    def setUp(self):
        _clear_state()
        shared_state._events.clear()
        glasses.reset_for_tests(_st._FakeApi())
        glasses._clock = lambda: NOW

    def tearDown(self):
        _clear_state()
        shared_state._events.clear()
        glasses.reset_for_tests()


# ── classic planner plan ─────────────────────────────────────────────────────
class PlanBlockTest(_Base):
    def test_classic_busy_bot_shows_step_progress_and_events(self):
        _seed("Bot", plan={"instruction": "Mine stone",
                           "steps": ["MINE stone", "RETURN home"],
                           "step_idx": 1})
        _ev("Bot", "plan_created", NOW - 30,
            instruction="Mine stone", steps=["MINE stone", "RETURN home"])
        _ev("Bot", "step_done", NOW - 10, completed="MINE stone",
            next="RETURN home", progress="1/2")
        out = _payload()
        b = _bot(out)
        self.assertIn("plan", b)
        p = b["plan"]
        self.assertEqual(p["step"], "RETURN home")
        self.assertEqual((p["done"], p["total"]), (1, 2))
        self.assertEqual(p["events"][0]["type"], "step_done")
        self.assertEqual(p["events"][0]["text"], "Step 1/2 done: MINE stone")
        self.assertEqual(p["events"][0]["ts"], NOW - 10)
        self.assertEqual(p["events"][1]["type"], "started")
        self.assertEqual(p["events"][1]["text"], "Plan: Mine stone (2 steps)")
        self.assertEqual(len(p["events"]), 2)

    def test_idle_bot_without_plan_events_has_no_plan_key(self):
        _seed("Bot", plan={"instruction": "", "steps": [], "step_idx": 0})
        out = _payload()
        b = _bot(out)
        self.assertEqual(b["state"], "idle")
        self.assertNotIn("plan", b)
        self.assertNotIn("plan", json.dumps(b))

    def test_plan_with_old_events_before_active_window_has_no_plan_key(self):
        _seed("Bot", plan={"instruction": "", "steps": [], "step_idx": 0})
        _ev("Bot", "plan_complete", NOW - glasses.PLAN_ACTIVE_S - 1)
        out = _payload()
        self.assertNotIn("plan", _bot(out))

    def test_finished_plan_lingers_briefly_then_disappears(self):
        _seed("Bot", plan={"instruction": "", "steps": [], "step_idx": 0})
        t_done = NOW - 60
        _ev("Bot", "plan_created", t_done - 20, instruction="Mine stone",
            steps=["a", "b"])
        _ev("Bot", "plan_complete", t_done, steps=2)
        out = _payload()
        p = _bot(out).get("plan")
        self.assertIsNotNone(p)
        self.assertEqual(p["events"][0]["type"], "finished")
        self.assertIn("complete", p["events"][0]["text"])
        # 901 s later it is gone
        glasses._clock = lambda: NOW + 841
        late = glasses.build_payload(_st._FakeApi(), shared_state.snapshot(),
                                     NOW + 841)
        self.assertNotIn("plan", _bot(late))

    def test_events_newest_first_and_capped_at_3(self):
        _seed("Bot", plan={"instruction": "Mine stone", "steps": ["a", "b", "c", "d"],
                           "step_idx": 3})
        for i in range(4):
            _ev("Bot", "step_done", NOW - 40 + i * 10, completed=f"s{i}",
                next=f"s{i+1}", progress=f"{i+1}/4")
        out = _payload()
        evs = _bot(out)["plan"]["events"]
        self.assertEqual(len(evs), 3)
        self.assertEqual([e["text"] for e in evs],
                         ["Step 4/4 done: s3", "Step 3/4 done: s2",
                          "Step 2/4 done: s1"])

    def test_events_never_leak_between_bots(self):
        _seed("A", plan={"instruction": "one", "steps": ["a"], "step_idx": 0})
        _seed("B", plan={"instruction": "two", "steps": ["b"], "step_idx": 0})
        _ev("A", "plan_created", NOW - 5, instruction="one", steps=["a"])
        _ev("B", "plan_created", NOW - 5, instruction="two", steps=["b"])
        out = _payload()
        self.assertEqual(_bot(out, "A")["plan"]["step"], "a")
        self.assertEqual(_bot(out, "B")["plan"]["step"], "b")
        self.assertTrue(all("one" in e["text"] for e in
                            _bot(out, "A")["plan"]["events"]))
        self.assertTrue(all("two" in e["text"] for e in
                            _bot(out, "B")["plan"]["events"]))

    def test_texts_capped_at_300_with_ellipsis_and_deterministic(self):
        long_step = " ".join(["word"] * 100)
        _seed("Bot", plan={"instruction": "x", "steps": [long_step, "b"],
                           "step_idx": 0})
        _ev("Bot", "plan_created", NOW - 5, instruction="y" * 500,
            steps=["a"])
        out = _payload()
        p = _bot(out)["plan"]
        self.assertLessEqual(len(p["step"]), 300)
        self.assertTrue(p["step"].endswith("…"))
        # word boundary: the cut lands after a whole word, so the char before
        # the ellipsis is the last letter of a word, never a mid-word letter
        self.assertEqual(p["step"][-2], "d")
        for e in p["events"]:
            self.assertLessEqual(len(e["text"]), 300)
            if len(e["text"]) > 0:
                self.assertTrue(e["text"].endswith("…") or len(e["text"]) < 300)
        # ellipsis counts inside the 300: the cut text is at most 300,
        # ending in "…" after a whole word (a word boundary can leave the
        # string shorter than 300)
        self.assertLessEqual(len(p["step"]), 300)
        self.assertEqual(p["step"][-1], "…")
        self.assertTrue(p["step"][:-1].endswith("d"))
        again = _payload()
        self.assertEqual(glasses_plan_json(out), glasses_plan_json(again))

    def test_unexpected_event_type_is_ignored_not_crashing(self):
        _seed("Bot", plan={"instruction": "x", "steps": ["a"], "step_idx": 0})
        _ev("Bot", "chat_reply", NOW - 5, text="hi")
        _ev("Bot", "command_sent", NOW - 4, source="glasses")
        out = _payload()
        self.assertIn("plan", _bot(out))
        self.assertEqual(_bot(out)["plan"]["events"], [])


def glasses_plan_json(out):
    return json.dumps([b.get("plan") for b in out["bots"]], sort_keys=True)


# ── L3 plan ──────────────────────────────────────────────────────────────────
class PlanBlockL3Test(_Base):
    def _l3_bot(self, name="Bot"):
        _seed(name, plan={"instruction": "Build a shelter", "steps": [],
                          "step_idx": 0})

    def test_l3_busy_bot_step_progress_events(self):
        self._l3_bot()
        _ev("Bot", "l3_plan_created", NOW - 30, task="Build a shelter",
            subtasks=[{"id": 1, "description": "Gather wood"},
                      {"id": 2, "description": "Craft planks"},
                      {"id": 3, "description": "Place walls"}])
        _ev("Bot", "l3_subtask_start", NOW - 25, subtask_id=1,
            description="Gather wood")
        _ev("Bot", "l3_subtask_done", NOW - 10, subtask_id=1, ok=True)
        _ev("Bot", "l3_subtask_start", NOW - 5, subtask_id=2,
            description="Craft planks")
        out = _payload()
        p = _bot(out)["plan"]
        self.assertEqual(p["step"], "Craft planks")
        self.assertEqual(p["done"], 1)
        self.assertEqual(p["total"], 3)
        evs = p["events"]
        self.assertEqual(evs[0]["type"], "step_done")
        self.assertEqual(evs[0]["text"], "Step 1 done")
        self.assertEqual(evs[1]["type"], "started")
        self.assertEqual(evs[1]["text"], "Plan: Build a shelter (3 steps)")

    def test_l3_failed_subtask_is_failed(self):
        self._l3_bot()
        _ev("Bot", "l3_plan_created", NOW - 30, task="Build a shelter",
            subtasks=[{"id": 1, "description": "Gather wood"}])
        _ev("Bot", "l3_subtask_done", NOW - 3, subtask_id=1, ok=False,
            error="no wood nearby")
        ev = _bot(_payload())["plan"]["events"][0]
        self.assertEqual(ev["type"], "failed")
        self.assertIn("Step 1 failed", ev["text"])
        self.assertIn("no wood nearby", ev["text"])

    def test_l3_plan_error_is_failed(self):
        self._l3_bot()
        _ev("Bot", "l3_plan_error", NOW - 2, error="planner timeout")
        ev = _bot(_payload())["plan"]["events"][0]
        self.assertEqual(ev["type"], "failed")
        self.assertIn("planner timeout", ev["text"])

    def test_l3_finalized_complete_is_finished(self):
        self._l3_bot()
        _ev("Bot", "l3_plan_created", NOW - 30, task="Build a shelter",
            subtasks=[{"id": 1, "description": "Gather wood"},
                      {"id": 2, "description": "Place walls"}])
        _ev("Bot", "l3_subtask_done", NOW - 20, subtask_id=1, ok=True)
        _ev("Bot", "l3_subtask_done", NOW - 10, subtask_id=2, ok=True)
        _ev("Bot", "l3_plan_finalized", NOW - 5, status="complete",
            subtask_count=2)
        out = _payload()
        p = _bot(out)["plan"]
        self.assertEqual(p["events"][0]["type"], "finished")
        self.assertIn("complete", p["events"][0]["text"])

    def test_l3_declined_is_failed(self):
        self._l3_bot()
        _ev("Bot", "l3_plan_declined", NOW - 2, kind="clarify",
            reason="too vague")
        ev = _bot(_payload())["plan"]["events"][0]
        self.assertEqual(ev["type"], "failed")
        self.assertIn("too vague", ev["text"])


# ── size bound with plan ─────────────────────────────────────────────────────
class PlanSizeBoundTest(_Base):
    def test_crowded_snapshot_with_max_plan_texts_under_new_bound(self):
        api = _st._FakeApi()
        api._players = [f"Player{i:02d}" for i in range(40)]
        glasses.reset_for_tests(api)
        worst = '"' * 300          # every char needs JSON escaping
        for i in range(5):
            name = f"Bot{i}"
            _seed(name,
                  entities=[{"type": "zombie", "name": "Z"}] * 50
                    + [{"type": "skeleton", "name": "S"}] * 6,
                  sees_blocks=[{"id": "minecraft:stone", "block": "s"}] * 120
                    + [{"id": f"minecraft:b{j}", "block": "b"} for j in range(80)],
                  glasses_inventory={"inventory": [
                      {"item": f"minecraft:item_{j:02d}", "count": 40 - j}
                      for j in range(40)], "inventory_ok": True,
                      "inventory_ts": 3000.0},
                  plan={"instruction": ("Dig " * 300)[:1000],
                        "steps": [worst], "step_idx": 0})
            _ev(name, "plan_created", NOW - 50, instruction=worst, steps=["a"])
            for k in range(3):
                _ev(name, "step_done", NOW - 40 + k, completed=worst,
                    next="", progress=f"{k}/3")
        glasses._clock = lambda: 3000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        body = json.dumps(out, separators=(",", ":")).encode("utf-8")
        self.assertLessEqual(len(body), 24576)
        self.assertEqual(glasses.PAYLOAD_MAX_BYTES, 24576)
        for b in out["bots"]:
            p = b["plan"]
            self.assertLessEqual(len(p["step"]), 300)
            self.assertLessEqual(len(p["events"]), 3)
            for e in p["events"]:
                self.assertLessEqual(len(e["text"]), 300)


class SamplesMatchContractTest(unittest.TestCase):
    """The status samples in the change dir agree with the spec and the code
    (review B2): no per-bot alerts, view_text is what _view_text yields, the
    plan block has exactly the four spec'd keys."""

    def _sample(self, name):
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "..", "openspec", "changes", "archive",
                            "2027-01-02-glasses-voice-command", "samples", name)
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def test_idle_sample_has_no_per_bot_alerts_and_no_plan(self):
        d = self._sample("status-idle.json")
        b = d["bots"][0]
        self.assertNotIn("alerts", b)
        self.assertNotIn("plan", b)
        self.assertIn("alerts", d)   # top-level alerts stays

    def test_samples_view_text_equals_the_specified_derivation(self):
        for name, players_line in (("status-idle.json", ""),
                                   ("status-busy-plan.json", "players: Alice")):
            d = self._sample(name)
            b = d["bots"][0]
            self.assertEqual(
                b["view_text"],
                glasses._view_text(b, d["status_line"], players_line))

    def test_busy_plan_block_has_exactly_the_spec_keys(self):
        b = self._sample("status-busy-plan.json")["bots"][0]
        self.assertEqual(set(b["plan"]), {"step", "done", "total", "events"})
        for e in b["plan"]["events"]:
            self.assertEqual(set(e), {"type", "text", "ts"})
            self.assertIn(e["type"], {"started", "step_done", "failed",
                                      "finished"})
            self.assertLessEqual(len(e["text"]), 300)


class PlanNoModCallTest(_Base):
    def test_plan_block_adds_no_mod_call(self):
        api = _st._FakeApi()
        glasses.reset_for_tests(api)
        _seed("Bot", plan={"instruction": "", "steps": [], "step_idx": 0})
        glasses._clock = lambda: 3000.0
        glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        first = sorted(api.calls)
        n_first = len(api.calls)
        _seed("Bot", plan={"instruction": "x", "steps": ["a"], "step_idx": 0})
        shared_state.push_event({"bot": "Bot", "type": "plan_created",
                                 "ts": 2999.0, "instruction": "x",
                                 "steps": ["a"]})
        glasses.reset_for_tests(api)
        glasses._clock = lambda: 3000.0
        out = glasses.build_payload(api, shared_state.snapshot(), 3000.0)
        self.assertIn("plan", out["bots"][0])
        # the same reads as a payload without a plan block (cache was reset
        # in between, so both builds read status+players exactly once)
        second = sorted(api.calls[n_first:])
        self.assertEqual(second, first)
        self.assertEqual(set(second), {"status", "players"})


if __name__ == "__main__":
    unittest.main()
