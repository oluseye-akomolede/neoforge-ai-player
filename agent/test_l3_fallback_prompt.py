"""The L3 fallback grader must render its prompt for ANY criterion, and a
grading crash must not be scored as a task failure.

THE BUG THIS PINS.  `_FALLBACK_PROMPT` holds a literal JSON example,
`{"satisfied": true|false, "reason": "<short>"}`, and `_strategy_l3_fallback`
passes that string through `str.format()`. `.format()` reads `{"satisfied": ...}`
as a *field name* -- the literal `"satisfied"` with quotes -- so it raises
`KeyError: '"satisfied"'` before the LLM is ever called. The call sits OUTSIDE
the try/except that guards the HTTP request, so the KeyError escapes and the
whole grading step dies. Every task that fell through to the fallback strategy
(build_hut in the smoke5 run) was graded by a crash, not a verdict. Measured
live: `KeyError: '"satisfied"'` at criteria_eval.py:279.

The test drives the real `_strategy_l3_fallback`, not a copy of its formatting:
a test that re-ran `.format()` on the template itself would have passed even
while the product path crashed.
"""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import criteria_eval  # noqa: E402
from plan_schema import Subtask  # noqa: E402


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _subtask(criteria: str, description: str = "do the thing") -> Subtask:
    return Subtask(id=1, description=description, criteria=criteria)


class TestL3FallbackPromptRenders(unittest.TestCase):
    """Drive the real fallback strategy with a stubbed HTTP layer."""

    def _run(self, criteria, last_result="some evidence"):
        sent = {}

        def fake_post(url, json=None, timeout=None, **kw):
            sent["body"] = json
            return _FakeResp({"message": {"content": '{"satisfied": true, "reason": "ok"}'}})

        with mock.patch.object(criteria_eval.requests, "post", side_effect=fake_post):
            out = criteria_eval._strategy_l3_fallback(
                "qwen-test", "bot", _subtask(criteria), last_result)
        return out, sent

    def test_renders_without_raising(self):
        """The pre-fix code raises KeyError here; the fix returns a verdict."""
        out, sent = self._run("inventory has at least 16 minecraft:cobblestone")
        self.assertIsNotNone(out)
        self.assertTrue(out[0])  # stubbed model said satisfied=true

    def test_prompt_carries_the_three_values(self):
        criteria = "build a hut of stone_blocks"
        last = "placed 96 quartz blocks"
        _, sent = self._run(criteria, last)
        prompt = sent["body"]["messages"][0]["content"]
        self.assertIn(criteria, prompt)
        self.assertIn("do the thing", prompt)
        self.assertIn(last, prompt)

    def test_json_example_braces_survive_as_text(self):
        """The rendered prompt still contains the literal JSON example, not a
        KeyError and not a value substituted for it."""
        _, sent = self._run("block at (0,118,0) is minecraft:quartz_block")
        prompt = sent["body"]["messages"][0]["content"]
        self.assertIn('{"satisfied": true|false', prompt)

    def test_a_criterion_resembling_the_example_does_not_crash(self):
        """A criterion containing braces or a JSON-ish fragment must not break
        formatting (the criterion is a *value*, never interpreted)."""
        out, sent = self._run('inventory has {"x": 1} and block at (1,2,3) is air')
        self.assertIsNotNone(out)
        self.assertIn('{"x": 1}', sent["body"]["messages"][0]["content"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
