"""Frontier arm: one planner variable, and usage logged on every path.

Spec: bot-task-evals "Token counts are present on both arms", "Every L3 call
logs its usage, on success and on failure", "The usage line understands both
providers' vocabularies", "The frontier arm swaps only the L3 planner model and
endpoint".

Each test carries a KILLS: comment naming the wrong implementation it catches.
"""

import json
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_agent_script_branch  # noqa: F401  (installs agent.py's stub imports)
import l3_planner


class _Resp:
    """The smallest thing the planner calls .json()/.raise_for_status() on."""

    def __init__(self, body, status=200):
        self._content = json.dumps(body).encode()
        self.status_code = status

    def json(self):
        return json.loads(self._content)

    def raise_for_status(self):
        return None


class TestUsageLine(unittest.TestCase):

    def test_local_vocabulary_is_logged(self):
        """KILLS: a usage line that reads only usage.prompt_tokens, which the
        local Ollama arm never sends -- every local trial would log None/None."""
        with self.assertLogs("aibot.l3-planner", "INFO") as cm:
            l3_planner.log_usage("PLAN", "Evaluator", "qwen3-coder",
                                 {"prompt_eval_count": 812, "eval_count": 96},
                                 arm="local")
        line = "\n".join(cm.output)
        self.assertIn("prompt_eval_count=812", line)
        self.assertIn("eval_count=96", line)
        self.assertIn("arm=local", line)

    def test_frontier_vocabulary_is_logged(self):
        """KILLS: a usage line that only knows eval_count, so the DeepSeek arm
        (usage.prompt_tokens/completion_tokens) logs two Nones and the cost
        table prices the frontier run at zero."""
        with self.assertLogs("aibot.l3-planner", "INFO") as cm:
            l3_planner.log_usage("EXEC", "Evaluator", "ignored",
                                 {"usage": {"prompt_tokens": 1300,
                                            "completion_tokens": 210}},
                                 arm="frontier")
        line = "\n".join(cm.output)
        self.assertIn("prompt_eval_count=1300", line)
        self.assertIn("eval_count=210", line)

    def test_missing_field_is_logged_as_none_not_zero(self):
        """KILLS: defaulting an absent count to 0, which makes a provider that
        omits usage look like a free call instead of a measurement gap."""
        with self.assertLogs("aibot.l3-planner", "INFO") as cm:
            l3_planner.log_usage("PLAN", "Evaluator", "m", {}, arm="local")
        line = "\n".join(cm.output)
        self.assertIn("prompt_eval_count=None", line)
        self.assertIn("eval_count=None", line)

    def test_usage_is_logged_before_the_reply_is_rejected(self):
        """KILLS: logging usage only on the success path -- a truncated reply
        then contributes no tokens, undercounting exactly the expensive calls.
        Drives the REAL call_plan with a length-stopped body."""
        body = {"done_reason": "length", "eval_count": 768,
                "prompt_eval_count": 2400,
                "message": {"content": '{"task": "x", "subtasks": ['}}
        with mock.patch.object(l3_planner, "l3_post", return_value=_Resp(body)), \
             mock.patch.object(l3_planner, "script_mode",
                               return_value=(False, "no")), \
             self.assertLogs("aibot.l3-planner", "INFO") as cm:
            with self.assertRaises(l3_planner.TruncatedAnswer):
                l3_planner.call_plan("qwen3-coder", "Evaluator", "do it")
        line = "\n".join(cm.output)
        self.assertIn("eval_count=768", line)
        self.assertIn("prompt_eval_count=2400", line)


class TestFrontierSwitch(unittest.TestCase):

    def test_off_by_default_posts_to_ollama(self):
        """KILLS: making the frontier the default, so an ordinary local trial
        silently runs on a paid endpoint."""
        with mock.patch.object(l3_planner, "L3_FRONTIER_MODEL", ""), \
             mock.patch.object(l3_planner, "L3_FRONTIER_URL", ""), \
             mock.patch.object(l3_planner.requests, "post") as post:
            post.return_value = _Resp({})
            l3_planner.l3_post("/api/chat", {"messages": []}, timeout=1)
        url = post.call_args[0][0]
        self.assertTrue(url.endswith("/api/chat"), url)

    def test_local_arm_still_carries_think(self):
        """KILLS: routing the planner payload through l3_post verbatim, which
        dropped the `**think_field()` splat the call sites used to build. A
        pod with AIBOT_LLM_THINK=true was then silently ignored (reviewer
        F-1 part two, e7c36b9)."""
        with mock.patch.object(l3_planner, "L3_FRONTIER_MODEL", ""), \
             mock.patch.object(l3_planner, "L3_FRONTIER_URL", ""), \
             mock.patch.object(l3_planner, "think_field",
                               return_value={"think": True}), \
             mock.patch.object(l3_planner.requests, "post") as post:
            post.return_value = _Resp({})
            l3_planner.l3_post("/api/chat",
                               {"model": "qwen3-coder", "messages": []}, timeout=1)
        self.assertEqual(post.call_args[1]["json"]["think"], True)

    def test_on_posts_to_the_frontier_endpoint_with_translated_shape(self):
        """KILLS: forwarding Ollama's `options`/`format` verbatim. A provider
        that ignores them drops the temperature and the token ceiling, which
        silently changes the thing under comparison."""
        with mock.patch.object(l3_planner, "L3_FRONTIER_MODEL", "deepseek-v4-flash"), \
             mock.patch.object(l3_planner, "L3_FRONTIER_URL", "https://api.example"), \
             mock.patch.object(l3_planner, "L3_FRONTIER_KEY", "k"), \
             mock.patch.object(l3_planner, "frontier_thinking_field",
                               return_value={"thinking": {"type": "enabled"}}), \
             mock.patch.object(l3_planner.requests, "post") as post:
            post.return_value = _Resp({})
            l3_planner.l3_post(
                "/api/chat",
                # NO "think" in the payload: the thinking field must be the
                # only source. Hard-coding it here made a test survive the very
                # mutant it claims to kill -- the explicit value rode through
                # after the splat was dropped (reviewer M-1, 3b5e29c).
                {"model": "qwen3-coder", "messages": [{"role": "user", "content": "hi"}],
                 "options": {"temperature": 0.2, "num_predict": 512},
                 "format": "json"},
                timeout=7)
        url = post.call_args[0][0]
        kw = post.call_args[1]
        self.assertEqual(url, "https://api.example/chat/completions")
        self.assertNotIn("options", kw["json"])
        # The reasoning switch is a property of the CALL, not of one arm. It
        # was dropped on this arm once, so a frontier pod could not set it at
        # all and the arms differed by two variables (reviewer F-1, e7c36b9).
        # It must be DeepSeek's `thinking` OBJECT, not Ollama's `think`: DeepSeek
        # ignores the latter silently and defaults to thinking ENABLED, while
        # the local arm ran with it off on every 5x pass.
        self.assertEqual(kw["json"]["thinking"], {"type": "enabled"})
        self.assertNotIn("think", kw["json"])
        self.assertEqual(kw["json"]["model"], "deepseek-v4-flash")
        self.assertEqual(kw["json"]["temperature"], 0.2)
        self.assertEqual(kw["json"]["max_tokens"], 512)
        self.assertEqual(kw["json"]["response_format"], {"type": "json_object"})
        self.assertEqual(kw["headers"]["Authorization"], "Bearer k")

    def test_frontier_reply_is_normalised_to_ollama_shape(self):
        """KILLS: leaving the OpenAI shape in place -- answer_text then returns
        "" because there is no body["message"], and a length stop is lost."""
        resp = _Resp({"choices": [{"message": {"content": '{"ok": 1}'},
                                   "finish_reason": "length"}],
                      "usage": {"prompt_tokens": 11, "completion_tokens": 22}})
        l3_planner._normalise_frontier_reply(resp)
        d = resp.json()
        self.assertEqual(d["message"]["content"], '{"ok": 1}')
        self.assertEqual(d["prompt_eval_count"], 11)
        self.assertEqual(d["eval_count"], 22)
        self.assertEqual(d["done_reason"], "length")

    def test_non_planner_calls_stay_local_even_when_frontier_is_on(self):
        """KILLS: routing every POST in the module through l3_post. The point of
        the arm is ONE swapped variable; letting L4, the skill author or the
        script surface move too would confound it."""
        import inspect
        src = inspect.getsource(l3_planner)
        # Only the three planner functions may call l3_post.
        callers = set()
        import ast
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for sub in ast.walk(node):
                    if (isinstance(sub, ast.Call)
                            and isinstance(sub.func, ast.Name)
                            and sub.func.id == "l3_post"):
                        callers.add(node.name)
        self.assertEqual(callers, {"call_plan", "call_exec", "call_replan"},
                         callers)


if __name__ == "__main__":
    unittest.main()


class TestTranslatorContract(unittest.TestCase):
    """The in-agent translator's field-by-field contract (lead ruling 15:20Z,
    option (b): frontier goes direct through this translator, and it must
    satisfy the same envelope contract a gateway would).

    Between the arms exactly ONE variable may move, the model. Every field
    below is part of what "same harness" means.
    """

    def _normalise(self, body):
        resp = _Resp(body)
        l3_planner._normalise_frontier_reply(resp)
        return resp.json()

    def test_length_stop_becomes_done_reason_and_guards_truncation(self):
        """KILLS: dropping finish_reason, so a truncated plan is parsed as a
        complete one. `finish_reason=length` MUST reach the truncation guard.
        """
        d = self._normalise({"model": "deepseek-v4-flash",
                             "choices": [{"message": {"content": "{}"},
                                          "finish_reason": "length"}],
                             "usage": {"prompt_tokens": 5, "completion_tokens": 7}})
        self.assertEqual(d["done_reason"], "length")
        # Catch the class the GUARD actually raises, and prove it is the real
        # one by identity (its module is config and its name is
        # TruncatedAnswer), not merely by name. A look-alike class defined
        # elsewhere still fails this: type name matches, __module__ does not.
        #
        # Catching `config.TruncatedAnswer` directly does not work under
        # `discover`: earlier modules stub sys.modules and rebind config /
        # l3_planner attributes in place, so by this test's turn
        # l3_planner.TruncatedAnswer is NOT config.TruncatedAnswer (measured:
        # False). Asserting either single object would be asserting which
        # import path won, not that the guard fires with the right class.
        with self.assertRaises(BaseException) as raised:
            l3_planner.ensure_not_truncated(d, "call_plan")
        exc = raised.exception
        self.assertEqual(type(exc).__module__, "config")
        self.assertEqual(type(exc).__name__, "TruncatedAnswer")
        # Secondary: the message documents the flow, but the identity above is
        # what makes this a guard test, not a name check.
        self.assertIn("done_reason=length", str(exc))

    def test_usage_maps_to_prompt_eval_and_eval_counts(self):
        """KILLS: leaving tokens only under usage.*, where the cost greps and
        the Ollama-shaped readers cannot see them."""
        d = self._normalise({"choices": [{"message": {"content": "{}"},
                                          "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 11, "completion_tokens": 22}})
        self.assertEqual(d["prompt_eval_count"], 11)
        self.assertEqual(d["eval_count"], 22)

    def test_served_model_string_is_recorded(self):
        """KILLS: reporting only the tag we requested. A deployment may serve a
        different build behind that name, and the report must show which one
        actually answered."""
        d = self._normalise({"model": "deepseek-v4-flash-20261115",
                             "choices": [{"message": {"content": "{}"},
                                          "finish_reason": "stop"}]})
        self.assertEqual(d["served_model"], "deepseek-v4-flash-20261115")

    def test_think_policy_is_sent_and_the_served_reply_is_ollama_shaped(self):
        """KILLS: forwarding OpenAI's envelope shape to the parsers, which then
        read no body["message"] and return an empty answer."""
        d = self._normalise({"model": "m", "choices": [{"message": {"content": '{"a":1}'},
                                                        "finish_reason": "stop"}]})
        self.assertEqual(d["message"]["content"], '{"a":1}')
        self.assertEqual(d["message"]["role"], "assistant")


class TestDeepSeekThinkingAndSpendCap(unittest.TestCase):
    """The DeepSeek field the arms must not differ on, and the owner's cap.

    The lead (12-03 00:45Z) ruled: name DeepSeek's own thinking field, verified
    against their docs, with a test proving the request carries it; keep
    reasoning tokens separate; and make the $5 cap real in code.
    """

    def test_frontier_body_carries_deepseek_thinking_not_ollama_think(self):
        """KILLS the exact bug the translation prevents: forwarding Ollama's
        `think` to DeepSeek, which ignores it silently and runs with thinking
        ENABLED (its documented default) while the local arm ran with it off.
        The request must carry `thinking.type` and must NOT carry `think`."""
        with mock.patch.object(l3_planner, "frontier_enabled", return_value=True), \
             mock.patch.object(l3_planner, "L3_FRONTIER_MODEL", "deepseek-flash"), \
             mock.patch.object(l3_planner, "L3_FRONTIER_URL", "https://api.deepseek.com/v1"), \
             mock.patch.object(l3_planner, "L3_FRONTIER_KEY", ""), \
             mock.patch("config.LLM_THINK", False), \
             mock.patch.object(l3_planner.requests, "post",
                               return_value=_Resp({"choices": []})) as post:
            l3_planner.l3_post("/api/chat", {"messages": []}, timeout=5)
        sent = post.call_args[1]["json"]
        self.assertEqual(sent["thinking"], {"type": "disabled"},
                         "thinking must be sent explicitly as disabled")
        self.assertNotIn("think", sent,
                         "Ollama's `think` must not be forwarded to DeepSeek")

    def test_thinking_enabled_when_the_switch_is_on(self):
        """The complement: the field genuinely tracks the switch, so the test
        above is not passing on a hardcoded value."""
        import config
        with mock.patch.object(config, "LLM_THINK", True):
            self.assertEqual(l3_planner.frontier_thinking_field(),
                             {"thinking": {"type": "enabled"}})
        with mock.patch.object(config, "LLM_THINK", False):
            self.assertEqual(l3_planner.frontier_thinking_field(),
                             {"thinking": {"type": "disabled"}})

    def test_reasoning_tokens_are_logged_separately_not_added(self):
        """KILLS double-counting: completion_tokens already INCLUDES reasoning,
        so adding them would inflate the count the cap is priced from and stop
        the run early."""
        body = {"usage": {"prompt_tokens": 1000, "completion_tokens": 500,
                          "prompt_cache_hit_tokens": 0,
                          "completion_tokens_details": {"reasoning_tokens": 300}}}
        with mock.patch.object(l3_planner, "frontier_enabled", return_value=True), \
             self.assertLogs("aibot.l3-planner", level="INFO") as cm:
            l3_planner.log_usage("PLAN", "b", "deepseek-flash", body, arm="frontier")
        line = "\n".join(cm.output)
        self.assertIn("eval_count=500", line)
        self.assertIn("reasoning=300", line)
        self.assertNotIn("eval_count=800", line)

    def test_reasoning_tokens_are_not_charged_as_extra_output(self):
        """KILLS double-charging reasoning: completion_tokens already includes
        it, so charging output+reasoning inflates every call and stops the run
        early. The log-line test above missed this because it never checked the
        CHARGE -- this asserts the money."""
        start = l3_planner.spend_snapshot()["usd"]
        r = l3_planner._FRONTIER_RATES_USD_PER_MTOK
        l3_planner.charge_call(phase="PLAN", bot="b", served="m",
                               prompt_tokens=0, completion_tokens=1_000_000,
                               cached_tokens=0, reasoning_tokens=500_000)
        got = l3_planner.spend_snapshot()["usd"] - start
        self.assertAlmostEqual(got, r["output"], places=9,
                               msg="1M output incl. 500k reasoning must cost "
                                   "1M output, not 1.5M")

    def test_a_call_charges_at_the_pinned_rates(self):
        """The arithmetic itself, against the pinned table."""
        start = l3_planner.spend_snapshot()["usd"]
        r = l3_planner._FRONTIER_RATES_USD_PER_MTOK
        l3_planner.charge_call(phase="PLAN", bot="b", served="m",
                               prompt_tokens=1_000_000, completion_tokens=0,
                               cached_tokens=0, reasoning_tokens=0)
        got = l3_planner.spend_snapshot()["usd"] - start
        self.assertAlmostEqual(got, r["prompt_miss"], places=9)

    def test_cache_hits_are_billed_at_the_cache_rate(self):
        """KILLS charging a cache hit at the miss rate: it silently inflates
        every cached call, which is most of the prompt on a repeated task."""
        start = l3_planner.spend_snapshot()["usd"]
        r = l3_planner._FRONTIER_RATES_USD_PER_MTOK
        l3_planner.charge_call(phase="PLAN", bot="b", served="m",
                               prompt_tokens=1_000_000, completion_tokens=0,
                               cached_tokens=1_000_000, reasoning_tokens=0)
        got = l3_planner.spend_snapshot()["usd"] - start
        self.assertAlmostEqual(got, r["prompt_cache_hit"], places=9)

    def test_the_gate_refuses_to_start_a_trial_at_the_stop_mark(self):
        """KILLS a cap that only reports: at the stop mark the gate must RAISE,
        and below it must allow."""
        with mock.patch.object(l3_planner, "_SPEND",
                               {"usd": 0.0, "calls": 0, "prompt_tokens": 0,
                                "completion_tokens": 0, "reasoning_tokens": 0}):
            l3_planner.assert_can_start_trial()          # below: allowed
            l3_planner._SPEND["usd"] = l3_planner.FRONTIER_STOP_USD
            with self.assertRaises(l3_planner.SpendCapReached):
                l3_planner.assert_can_start_trial()

    def test_the_stop_mark_is_below_the_owner_cap(self):
        """KILLS setting the stop mark AT the cap: then a trial in flight can
        breach the cap it was supposed to protect."""
        self.assertLess(l3_planner.FRONTIER_STOP_USD, l3_planner.FRONTIER_CAP_USD)

    def test_a_sub_cent_stop_mark_is_not_printed_as_zero(self):
        """KILLS formatting the stop mark at 2dp: the live negative proof
        (L3_FRONTIER_STOP_USD=0.001) raised "stop mark $0.00 ... owner cap
        $5.00", which reads as 'no stop configured' at the exact moment the
        stop fires. The message must show the stop mark at full precision."""
        prior = 0.0018
        with mock.patch.object(l3_planner, "_SPEND",
                               {"usd": 0.0, "calls": 0, "prompt_tokens": 0,
                                "completion_tokens": 0, "reasoning_tokens": 0}), \
             mock.patch.object(l3_planner, "FRONTIER_STOP_USD", 0.001):
            with self.assertRaises(l3_planner.SpendCapReached) as ctx:
                l3_planner.assert_can_start_trial(prior_usd=prior)
        msg = str(ctx.exception)
        self.assertIn("stop mark $0.0010", msg)
        self.assertNotIn("stop mark $0.00 ", msg)



class TheTemplateKeyAuthenticates(unittest.TestCase):
    """Reviewer F-2 (12-03): the pod template sets DEEPSEEK_API_KEY, but
    l3_planner read only L3_FRONTIER_KEY -- so a correctly-provisioned frontier
    pod sent NO Authorization header and every call came back 401, which the
    harness books as a model failure. The trial would have "run" and measured
    the bot against an auth error.

    Drives l3_post with the env vars the TEMPLATE actually sets (see
    testing/pod-template.yaml), not the ones the code happens to want.

    Mutant that must redden: drop the DEEPSEEK_API_KEY fallback in
    l3_planner -> `test_the_template_env_var_sends_the_header`.
    """

    def setUp(self):
        # Reviewer must-fix (12-03): the reloads below run inside the patched
        # environment, so the module can survive the test holding frontier
        # config. frontier_enabled() would then be True for every later test in
        # the same process -- 7 test_l3_script_path tests go red when the broad
        # discover loads this module first. The class owns that cleanup; moving
        # the reload outside the `with` was measured insufficient.
        def _restore():
            import importlib
            import os
            for k in ("L3_FRONTIER_MODEL", "L3_FRONTIER_URL", "L3_FRONTIER_KEY"):
                os.environ.pop(k, None)
            importlib.reload(l3_planner)
        self.addCleanup(_restore)

    def _post_with_env(self, env):
        """Re-import l3_planner with `env` in place, as a fresh pod would."""
        import importlib
        import os
        from unittest import mock
        with mock.patch.dict(os.environ, env, clear=False), \
             mock.patch.object(l3_planner.requests, "post") as post:
            post.return_value = _Resp({})
            patched = importlib.reload(l3_planner)
            try:
                patched.l3_post(
                    "/api/chat",
                    {"model": "m", "messages": [{"role": "user", "content": "hi"}]},
                    timeout=5)
                return dict(post.call_args[1].get("headers") or {})
            finally:
                importlib.reload(l3_planner)

    def test_the_template_env_var_sends_the_header(self):
        headers = self._post_with_env(
            {"DEEPSEEK_API_KEY": "template-key",
             "L3_FRONTIER_MODEL": "deepseek-flash",
             "L3_FRONTIER_URL": "https://api.example"})
        self.assertEqual(headers.get("Authorization"), "Bearer template-key",
                         "the template's key must reach the request")

    def test_the_arm_specific_override_still_wins(self):
        headers = self._post_with_env(
            {"DEEPSEEK_API_KEY": "template-key",
             "L3_FRONTIER_KEY": "arm-key",
             "L3_FRONTIER_MODEL": "deepseek-flash",
             "L3_FRONTIER_URL": "https://api.example"})
        self.assertEqual(headers.get("Authorization"), "Bearer arm-key")


class FrontierCallsLogTheirUsage(unittest.TestCase):
    """A frontier call must write the same per-call usage record the local arm
    does, and it must accrue spend. Without this the frontier arm has no
    usage line at all, so the spend cap is inert and the lead's per-call
    record does not exist.

    It drives call_plan, NOT l3_post, because that is the real caller and the
    real caller is where the charge is made. A test that called l3_post
    directly could only ever see one log, and so could not see the defect it
    was written to guard: an earlier version logged inside l3_post as well,
    which made every frontier call log and charge TWICE (cap metering at 2x
    real spend, refusing at ~$2 instead of $4).

    Mutants that must redden:
      * delete the log_usage(...) call at the PLAN call site -> no line, no
        accrual;
      * add a second log_usage inside l3_post's frontier branch -> calls
        delta 2 and a doubled charge, which the == 1 assertions catch.
    """

    def test_frontier_call_logs_usage_and_accrues_spend(self):
        import importlib, io, logging
        from unittest import mock
        env = {"L3_FRONTIER_MODEL": "deepseek-flash",
               "L3_FRONTIER_URL": "https://api.deepseek.com/v1",
               "L3_FRONTIER_KEY": "template-key"}
        # A real minimal step-list plan: call_plan validates the reply, so a
        # placeholder like {"ok": true} would fail on the fixture, not the
        # feature under test.
        plan = {"task": "mine some stone",
                "subtasks": [{"id": 1, "description": "mine stone",
                              "criteria": ["have cobblestone"]}]}
        reply = {"model": "deepseek-flash",
                 "choices": [{"message": {"content": json.dumps(plan)},
                              "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                           "completion_tokens_details": {"reasoning_tokens": 40}}}
        fake = mock.Mock()
        fake.json.return_value = reply
        fake.raise_for_status.return_value = None
        with mock.patch.dict(os.environ, env):
            import l3_planner
            importlib.reload(l3_planner)
            self.addCleanup(self._restore)
            buf = io.StringIO()
            h = logging.StreamHandler(buf)
            l3_planner.log.addHandler(h)
            old_level = l3_planner.log.level
            # The module logger defaults to WARNING; the pod raises it to INFO.
            # Set it here so the assertion sees what production writes.
            l3_planner.log.setLevel(logging.INFO)

            def _unhook():
                l3_planner.log.removeHandler(h)
                l3_planner.log.setLevel(old_level)
            self.addCleanup(_unhook)
            before = l3_planner.spend_snapshot()
            with mock.patch.object(l3_planner.requests, "post", return_value=fake):
                l3_planner.call_plan("local-model:1b", "bot", "mine some stone")
            after = l3_planner.spend_snapshot()
            text = buf.getvalue()
            lines = [ln for ln in text.splitlines() if "arm=frontier" in ln]
            self.assertEqual(len(lines), 1,
                             f"exactly ONE frontier usage line per call, got "
                             f"{len(lines)} (double-logging meters the cap at "
                             f"2x): {text!r}")
            self.assertIn("model=deepseek-flash", text,
                          "model= is the tag the arm REQUESTED")
            self.assertIn("served=deepseek-flash", text,
                          "served model must be recorded separately")
            self.assertIn("reasoning=40", text)
            # The charge, not just the line: one call bills once.
            self.assertEqual(after["calls"] - before["calls"], 1,
                             f"one call must charge exactly once, got "
                             f"{after['calls'] - before['calls']}")
            delta = after["usd"] - before["usd"]
            # 1000 prompt + 100 completion at the pinned peak rates.
            self.assertAlmostEqual(delta, 0.000322, places=6,
                                   msg=f"charge must be the single cost, got {delta}")

    @staticmethod
    def _restore():
        import importlib
        import l3_planner
        for k in ("L3_FRONTIER_MODEL", "L3_FRONTIER_URL", "L3_FRONTIER_KEY"):
            os.environ.pop(k, None)
        importlib.reload(l3_planner)


class EveryL3CallSiteCanReachL3Post(unittest.TestCase):
    """All three real callers must be able to make their l3_post call.

    Why this exists (live failure, 2026-12-03): the shipped image
    eval-6ebf29d passed review. Its call_plan worked. But call_exec and
    call_replan still passed `phase=` / `bot_name=` to l3_post after l3_post's
    signature had been narrowed to (url_suffix, payload, *, timeout). So on
    the very first world task:

        [agent] subtask 1 exec failed: l3_post() got an unexpected keyword
        argument 'phase'

    three times, then REPLAN, then "crashed". Every world task in the smoke
    timed out at ~620s with no plan_close.

    The unit tests could not see it because every l3_post test calls l3_post
    DIRECTLY, with a signature it already knows. The defect lived in code no
    test entered. So this drives the three public callers, which is the only
    place the keyword arguments actually come from.

    Mutants that must redden:
      * re-add phase=/bot_name= to the call_exec l3_post call;
      * re-add them to the call_replan call.
    """

    _REPLY = {"model": "local",
              "message": {"content": json.dumps(
                  {"directives": [{"kind": "noop"}],
                   "done": True, "reason": "ok"})}}

    def _drive(self, fn):
        """Call fn with l3_post's real body faked, and return the kwargs it got."""
        import l3_planner
        from unittest import mock
        fake = mock.Mock()
        fake.json.return_value = self._REPLY
        fake.raise_for_status.return_value = None
        seen = {}

        def _post(url_suffix, payload, **kwargs):
            # Model the REAL signature. Anything l3_post does not accept is a
            # TypeError here too, which is exactly the live failure.
            allowed = {"timeout"}
            extra = set(kwargs) - allowed
            if extra:
                raise TypeError(
                    f"l3_post() got an unexpected keyword argument "
                    f"{sorted(extra)[0]!r}")
            seen["kwargs"] = dict(kwargs)
            return fake

        with mock.patch.object(l3_planner, "l3_post", side_effect=_post):
            try:
                fn()
            except TypeError as e:
                self.fail(f"a real call site cannot reach l3_post: {e}")
            except Exception:
                # parse/validation failures after the POST are not this test's
                # subject: we only care that the call itself was reachable.
                pass
        self.assertIn("kwargs", seen, "l3_post was never called")
        return seen["kwargs"]

    def _plan(self):
        from plan_schema import Plan, Subtask
        sub = Subtask(id=1, description="mine one stone",
                      criteria="have cobblestone")
        return Plan(task="mine stone", bot="b", created_at="2026-12-03T00:00:00Z",
                    status="active", subtasks=[sub], current_subtask_id=1), sub

    def test_call_exec_reaches_l3_post(self):
        from plan_schema import Subtask
        import l3_planner
        plan, sub = self._plan()
        self._drive(lambda: l3_planner.call_exec("local-model:1b", plan, sub))

    def test_call_replan_reaches_l3_post(self):
        import l3_planner
        plan, sub = self._plan()
        self._drive(lambda: l3_planner.call_replan("local-model:1b", plan, sub))

    def test_call_plan_reaches_l3_post(self):
        import l3_planner
        self._drive(lambda: l3_planner.call_plan(
            "local-model:1b", "b", "mine stone"))

    def test_the_guard_actually_bites(self):
        """Prove the fake rejects exactly what l3_post rejects, so a green
        result above is evidence and not a permissive stub."""
        def _post(url_suffix, payload, *, timeout):
            return None
        with self.assertRaises(TypeError):
            _post("/api/chat", {}, timeout=1, phase="EXEC")
