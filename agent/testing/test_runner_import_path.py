"""The runner must import its modules independently of the caller's cwd.

WHY THIS EXISTS (2026-12-03 5x). The live driver does exactly:

    cd agent/testing && python3 run_smoke_table.py

`run_smoke_table.py` puts *testing/* on sys.path, not its parent *agent/*. But
`run_round_trip.py` imports `l3_planner`, which lives in *agent/*. With a bare
`import l3_planner` that resolves ONLY when the process happens to start from
the repo root -- i.e. when the operator's worktree, not the image, is the thing
on the path.

That is how the shipped image and the running host code came to disagree: the
image carried a local import that the live cwd could not satisfy, so
`clear_area` and `build_hut` died in teardown after the pod was already up.
Every unit test passed, because unit tests run from the repo root.

This test runs the import in a cwd that is NOT the repo root, with a sys.path
that mirrors the live driver (testing/ present, agent/ absent), and requires
`run_round_trip` to import cleanly anyway.

Mutant that must redden: replace the _AGENT_DIR block with a bare
`import l3_planner` -> ModuleNotFoundError.
"""
import pathlib
import subprocess
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
AGENT_DIR = HERE.parent
REPO_ROOT = AGENT_DIR.parent


class RunnerImportsIndependentOfCwd(unittest.TestCase):
    def test_import_from_testing_dir_without_agent_on_path(self):
        # Run in a fresh interpreter from a cwd that is neither the repo root nor
        # anything containing `agent/` as a script dir. PYTHONPATH is cleared so
        # the only entries are what the test adds -- exactly the live shape.
        #
        # We import `run_round_trip` directly. The driver executes
        # `run_smoke_table.py`, which is a SCRIPT (top-level code that runs the
        # table), so importing it here would start a trial rather than test an
        # import. `run_round_trip` is the module whose bare `import l3_planner`
        # broke, and the script pulls it in via this same sys.path shape, so
        # reproducing the import is what covers the live failure.
        code = (
            "import sys, pathlib\n"
            f"sys.path[:] = [{str(HERE)!r}] + [p for p in sys.path "
            "if p not in ('', '.')]\n"
            f"assert {str(AGENT_DIR)!r} not in sys.path, 'agent/ leaked in'\n"
            "import run_round_trip\n"
            "print('OK', run_round_trip.__file__)\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(HERE),              # the live driver's cwd
            capture_output=True, text=True, timeout=120,
            env={"PATH": "/usr/bin:/bin", "PYTHONPATH": ""},
        )
        self.assertEqual(
            proc.returncode, 0,
            "run_round_trip failed to import from agent/testing/ with agent/ "
            "off sys.path -- this is the live 5x driver's exact import shape:\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr[-3000:]}",
        )
        self.assertIn("OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
