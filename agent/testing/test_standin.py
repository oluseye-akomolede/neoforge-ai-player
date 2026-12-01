"""Tests for the come_to_me stand-in helpers.

These run WITHOUT a pod: each helper's leaves (`_api_json`, `rcon_commands`,
`read_entity_pos`) are stubbed, so what is tested is the helper's own decision
— that a refused spawn, a `tp` that did not land, and an unreadable entity each
raise instead of grading the wrong place. Live coverage comes from a real
`come_to_me` trial; this covers the failure branches that trial would not hit.

A helper that graded 0,0,0 on a failed spawn would pass a bot that never moved
— the exact "instrument that reads null must not reach a verdict" trap.
"""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import eval_world as EW  # noqa: E402
from eval_world import WorldReadingError  # noqa: E402


class _World:
    """Opaque stand-in for an EvalWorld; the leaves are stubbed anyway."""


def _patched(**kw):
    """Temporarily replace EW attributes; returns a restore callback."""
    saved = {k: getattr(EW, k) for k in kw}
    for k, v in kw.items():
        setattr(EW, k, v)
    def restore():
        for k, v in saved.items():
            setattr(EW, k, v)
    return restore


class TestSpawnStandin(unittest.TestCase):
    def test_accepts_the_production_reply(self):
        restore = _patched(_api_json=lambda *a, **k: {"status": "spawned",
                                                      "name": "EvalStandin"})
        try:
            out = EW.spawn_standin(_World(), "EvalStandin")
        finally:
            restore()
        self.assertEqual(out["status"], "spawned")

    def test_a_refused_spawn_raises_rather_than_returning(self):
        restore = _patched(_api_json=lambda *a, **k: {"status": "refused",
                                                      "reason": "no room"})
        try:
            with self.assertRaises(WorldReadingError):
                EW.spawn_standin(_World(), "EvalStandin")
        finally:
            restore()


class TestMoveEntity(unittest.TestCase):
    def test_a_landed_tp_returns_the_position(self):
        seen = {}

        def cap(w, c, **k):
            seen["timeout"] = k.get("timeout")
            return ["ok"]

        restore = _patched(
            rcon_commands=cap,
            read_entity_pos=lambda w, n: {"x": 3.0, "y": 64.0, "z": 3.0})
        try:
            after = EW.move_entity(_World(), "EvalStandin", 3, 64, 3)
        finally:
            restore()
        self.assertEqual((after["x"], after["z"]), (3.0, 3.0))
        # The tp must ask for the entity budget, not the 10 s default.
        self.assertEqual(seen["timeout"], EW.RCON_ENTITY_TIMEOUT_S)

    def test_a_tp_that_did_not_land_raises(self):
        # The entity stays where it was: a refused `tp` must not be graded as
        # if the stand-in moved.
        restore = _patched(
            rcon_commands=lambda w, c, **k: ["Unknown entity"],
            read_entity_pos=lambda w, n: {"x": 0.0, "y": 64.0, "z": 0.0})
        try:
            with self.assertRaises(WorldReadingError):
                EW.move_entity(_World(), "EvalStandin", 3, 64, 3)
        finally:
            restore()


class TestReadEntityPos(unittest.TestCase):
    def test_an_unparseable_reply_raises(self):
        restore = _patched(
            rcon_commands=lambda w, c, **k: ["No entity was found"])
        try:
            with self.assertRaises(WorldReadingError):
                EW.read_entity_pos(_World(), "Missing")
        finally:
            restore()

    def test_a_parsed_reply_returns_coordinates(self):
        restore = _patched(
            rcon_commands=lambda w, c, **k: [
                "EvalStandin has the following entity data: [3.0d, 64.0d, 3.0d]"])
        try:
            pos = EW.read_entity_pos(_World(), "EvalStandin")
        finally:
            restore()
        self.assertEqual((pos["x"], pos["y"], pos["z"]), (3.0, 64.0, 3.0))


if __name__ == "__main__":
    unittest.main()
