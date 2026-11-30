"""Task 3.2 — the gateway-bypass switches are asserted off, from the pod.

Two ways this can be wrong and still look right, so each gets a test:

  * reading the TEMPLATE instead of the running agent. The template is what we
    meant to run; `patch_pod` overwrites some of it. `USE_L3_PLAN_LAYER` sat at
    "true" in the template while the pod got "false" — a template read would
    have reported the opposite of the truth.
  * reading the env STRING instead of the parsed value. `config.py` accepts
    only ("true","1","yes"); a harness that grepped for "true" would accept a
    value the agent itself parses as false.
"""
from __future__ import annotations

import subprocess
import unittest
from unittest import mock

from testing import eval_world as EW


class _World:
    namespace = "minecraft-test"
    pod_name = "eval-x"
    bot_name = "Evaluator"


def _proc(out: str, rc: int = 0) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=out,
                                       stderr="")


class ScoringFlagsAreReadFromThePod(unittest.TestCase):
    def _read(self, payload: str, rc: int = 0):
        calls = []

        def fake(*a, **k):
            calls.append(k)
            return _proc(payload, rc)

        with mock.patch.object(EW, "_kubectl", fake):
            return EW.read_scoring_flags_in_pod(_World(), timeout_s=0), calls

    def test_it_imports_the_production_config_in_the_pod(self):
        """Mutant: read the env string instead of `import config` -> reddens.

        The assertion is about what the agent PARSED, so the probe must run the
        agent's own config module. A probe reading /proc/self/environ would
        answer a different question.
        """
        got, calls = self._read('{"L4_ENABLED": false, "SKILL_AUTHOR_ENABLED": false}')
        self.assertEqual(got, {"L4_ENABLED": False, "SKILL_AUTHOR_ENABLED": False})
        source = calls[0].get("input_text", "")
        self.assertIn("import config", source)
        self.assertIn("L4_ENABLED", source)
        self.assertIn("SKILL_AUTHOR_ENABLED", source)
        self.assertNotIn("environ", source,
                         "reading the env string is not reading the parsed value")

    def test_an_unreadable_config_yields_empty_not_false(self):
        """Mutant: return {flag: False} on failure -> reddens.

        A probe that could not read the config has established nothing. If it
        answered False, a broken pod would pass the gate that exists to catch a
        broken pod.
        """
        got, _ = self._read("", rc=1)
        self.assertEqual(got, {})


class AssertScoringFlags(unittest.TestCase):
    def _assert(self, payload, rc=0):
        with mock.patch.object(EW, "read_scoring_flags_in_pod",
                               lambda w, **k: (
                                   __import__("json").loads(payload) if payload else {})):
            return EW.assert_scoring_flags(_World())

    def test_both_off_passes(self):
        got = self._assert('{"L4_ENABLED": false, "SKILL_AUTHOR_ENABLED": false}')
        self.assertEqual(got, {"L4_ENABLED": False, "SKILL_AUTHOR_ENABLED": False})

    def test_either_on_raises(self):
        """Mutant: drop the `if on:` branch -> reddens.

        With SKILL_AUTHOR_ENABLED on, `skill_author.py:64` can reach DeepSeek
        outside the gateway and the trial would measure a model the report does
        not name.
        """
        for payload in ('{"L4_ENABLED": true, "SKILL_AUTHOR_ENABLED": false}',
                        '{"L4_ENABLED": false, "SKILL_AUTHOR_ENABLED": true}'):
            with self.assertRaises(RuntimeError) as cm:
                self._assert(payload)
            self.assertIn("gateway-bypass", str(cm.exception))

    def test_an_unreadable_pod_raises_rather_than_passing(self):
        """Mutant: treat {} as "both off" -> reddens.

        Reporting a green gate from a probe that returned nothing is exactly
        the "verification that never ran prints nothing" failure.
        """
        with self.assertRaises(RuntimeError) as cm:
            self._assert("")
        self.assertIn("could not read", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
