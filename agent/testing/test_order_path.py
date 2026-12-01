"""Contracts for order_path that do not need a cluster.

Each test names the mutant that must redden it.

KILLS:
  * reverting assert_no_oom_kill to the default container (i.e. reading the
    `agent` cgroup) -> test_oom_check_reads_the_container_that_holds_memory
  * treating `oom` (attempts) as success while `oom_kill` is non-zero, or
    vice versa -> test_oom_kill_raises / test_oom_raises
  * dropping the limit mismatch check -> test_wrong_limit_raises
"""
import pathlib
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import order_path as OP  # noqa: E402


class _World:
    namespace = "minecraft-test"
    pod_name = "eval-unittest"


CLEAN = (
    "memory.events=low 0 high 0 max 7 oom 0 oom_kill 0 oom_group_kill 0 \n"
    "memory.max=10737418240 \n"
    "memory.peak=8589991936 \n"
)


def _run_with_output(stdout: str, returncode: int = 0):
    """Stub subprocess.run so the helper sees this pod output, and record argv."""
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    return fake_run, calls


class OomCheckContainerTest(unittest.TestCase):
    def test_oom_check_reads_the_container_that_holds_memory(self):
        """The eval pod's memory pressure is in mc-server, not agent.

        MEASURED: agent held 66 MB anon against a 512Mi cap while mc-server sat
        at 100% of its limit. A guard that reads `agent` reports oom_kill 0 no
        matter how often the JVM was killed, so it can never fail — the exact
        shape of a check that proves nothing.
        """
        fake, calls = _run_with_output(CLEAN)
        with mock.patch.object(subprocess, "run", fake):
            OP.assert_no_oom_kill(_World())
        self.assertEqual(len(calls), 1, "expected exactly one kubectl exec")
        argv = calls[0]
        self.assertIn("-c", argv)
        container = argv[argv.index("-c") + 1]
        self.assertEqual(
            container, "mc-server",
            "assert_no_oom_kill must read the mc-server cgroup; reading "
            f"{container!r} cannot observe the JVM's OOM kills")

    def test_container_is_nameable_for_the_other_cgroup(self):
        """The fix must not hard-code mc-server in a way that hides agent OOMs."""
        fake, calls = _run_with_output(CLEAN)
        with mock.patch.object(subprocess, "run", fake):
            OP.assert_no_oom_kill(_World(), container="agent")
        argv = calls[0]
        self.assertEqual(argv[argv.index("-c") + 1], "agent")


class OomVerdictTest(unittest.TestCase):
    def _events(self, **over):
        fields = {"low": 0, "high": 0, "max": 7, "oom": 0, "oom_kill": 0,
                  "oom_group_kill": 0}
        fields.update(over)
        line = " ".join(f"{k} {v}" for k, v in fields.items())
        return (f"memory.events={line} \n"
                "memory.max=10737418240 \n"
                "memory.peak=100 \n")

    def test_clean_pod_returns_counters(self):
        fake, _ = _run_with_output(self._events())
        with mock.patch.object(subprocess, "run", fake):
            got = OP.assert_no_oom_kill(_World())
        self.assertEqual(got["oom_kill"], 0)
        self.assertEqual(got["memory.max"], "10737418240")

    def test_oom_kill_raises(self):
        fake, _ = _run_with_output(self._events(oom_kill=2))
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(OP.HarnessError) as ctx:
                OP.assert_no_oom_kill(_World())
        self.assertIn("oom_kill=2", str(ctx.exception))

    def test_oom_raises_even_without_a_kill(self):
        """`oom` counts attempts; an attempt still voids the trial's meaning."""
        fake, _ = _run_with_output(self._events(oom=1))
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(OP.HarnessError) as ctx:
                OP.assert_no_oom_kill(_World())
        self.assertIn("oom=1", str(ctx.exception))

    def test_wrong_limit_raises(self):
        fake, _ = _run_with_output(CLEAN)
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(OP.HarnessError) as ctx:
                OP.assert_no_oom_kill(_World(), limit_bytes=8 * 1024**3)
        self.assertIn("expected", str(ctx.exception))

    def test_unreadable_cgroup_is_a_harness_error(self):
        fake, _ = _run_with_output("", returncode=1)
        with mock.patch.object(subprocess, "run", fake):
            with self.assertRaises(OP.HarnessError):
                OP.assert_no_oom_kill(_World())


if __name__ == "__main__":
    unittest.main()


class ExecBindsStdinTest(unittest.TestCase):
    """A no-input exec must not inherit the runner's stdin (2026-12-01).

    The submit path runs in every trial. With stdin inherited, a background
    runner's never-closed pipe reaches the remote kubectl over ssh and the
    call blocks at EOF, which is how the 10:10Z come_to_me trial sat for 9
    minutes before sweep_leftovers even returned.

    KILLS: dropping stdin=DEVNULL from order_path._exec_in_pod -> reddens.
    """

    def test_no_input_exec_binds_devnull(self):
        seen = []

        def fake_run(argv, **kwargs):
            seen.append(kwargs)
            return subprocess.CompletedProcess(argv, 0, "ok", "")

        with mock.patch("subprocess.run", fake_run):
            OP._exec_in_pod(_World(), "echo ok")
        self.assertIs(seen[0].get("stdin"), subprocess.DEVNULL,
                      "order_path._exec_in_pod inherited stdin")

    def test_script_delivery_still_sends_its_source(self):
        seen = []

        def fake_run(argv, **kwargs):
            seen.append(kwargs)
            return subprocess.CompletedProcess(argv, 0, "ok", "")

        with mock.patch("subprocess.run", fake_run):
            OP._run_python_in_pod(_World(), "print(1)")
        self.assertEqual(seen[0].get("input"), "print(1)")
