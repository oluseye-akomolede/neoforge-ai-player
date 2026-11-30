"""Contracts for eval_world that do not need a cluster.

Each test names the mutant that must redden it.

KILLS:
  * re-wrapping w.test_db in TestWorld (create_eval_world's old body) ->
    test_created_db_name_is_single_prefixed
  * dropping the credential-free assertion -> test_patch_refuses_a_key
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import eval_world as EW  # noqa: E402
import world as W  # noqa: E402


class DbNameTest(unittest.TestCase):
    def test_created_db_name_is_single_prefixed(self):
        """The db the harness creates is the one w.test_db reports.

        create_eval_world used to pass w.test_db back into TestWorld, whose
        __post_init__ prepends botmemory_test_ again. That created
        botmemory_test_botmemory_test_eval_<name> while w.test_db said
        botmemory_test_eval_<name>; create and drop agreed only because both
        sides double-wrapped.
        """
        run = "o2-unit"
        tw = W.TestWorld(name=f"eval-{run}")
        # world.TestWorld.__post_init__ replaces '-' with '_'.
        self.assertEqual(tw.test_db, "botmemory_test_eval_o2_unit")
        self.assertFalse(
            tw.test_db.startswith("botmemory_test_botmemory_test_"),
            f"double prefix in {tw.test_db!r}",
        )

    def test_evalworld_test_db_matches_what_create_uses(self):
        """Drive create_eval_world itself and read the db it really creates.

        Comparing two locally-built TestWorld objects would stay green under a
        mutant that changed create_eval_world's body — the objects are built
        outside it. So stub the three world.* helpers create_eval_world calls
        and assert on what it passed them.
        """
        from unittest import mock

        created = []
        dsn_for = []

        def fake_create_db(tw):
            created.append(tw.test_db)

        def fake_dsn(tw):
            dsn_for.append(tw.test_db)
            return "postgresql://stub/db"

        with mock.patch.object(W, "create_test_db", fake_create_db), \
             mock.patch.object(W, "_test_dsn", fake_dsn), \
             mock.patch.object(EW.subprocess, "run", lambda *a, **k: type(
                 "R", (), {"returncode": 0, "stderr": "", "stdout": ""})()):
            w = EW.create_eval_world("o2-unit", "EvalBot")

        self.assertEqual(len(created), 1, "create_test_db not called once")
        self.assertEqual(created[0], w.test_db,
                         "the db created is not the db w.test_db reports")
        self.assertFalse(created[0].startswith("botmemory_test_botmemory_test_"),
                         f"double prefix: {created[0]!r}")
        self.assertEqual(created, dsn_for, "PG_DSN points at a different db")


class CredentialFreeTest(unittest.TestCase):
    def test_patch_refuses_a_key(self):
        """patch_pod MUST refuse a template that carries a credential.

        Calling _assert_credential_free directly would stay green if the call
        were removed from patch_pod, so drive patch_pod itself: a key already
        present in the template must make patch_pod raise.
        """
        w = EW.EvalWorld(name="o2-unit", bot_name="EvalBot")
        pod = EW._load_template()
        EW.patch_pod(pod, w)  # the clean template passes

        # Each key belongs to a specific container: the SERVER must not declare
        # AIPLAYER_API_KEY at all; the AGENT's MOD_API_KEY must be empty.
        cases = [("mc-server", "AIPLAYER_API_KEY"), ("agent", "MOD_API_KEY")]
        for cname, key in cases:
            pod = EW._load_template()
            EW._find_container(pod, cname)["env"].append(
                {"name": key, "value": "placeholder"})
            with self.assertRaises(Exception, msg=f"{key} on {cname} not refused"):
                EW.patch_pod(pod, w)


if __name__ == "__main__":
    unittest.main()
