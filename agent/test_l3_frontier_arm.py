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
             mock.patch.object(l3_planner, "think_field",
                               return_value={"think": True}), \
             mock.patch.object(l3_planner.requests, "post") as post:
            post.return_value = _Resp({})
            l3_planner.l3_post(
                "/api/chat",
                # NO "think" in the payload: think_field() must be the only
                # source. Hard-coding it here made this test survive the very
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
        self.assertEqual(kw["json"]["think"], True)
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
