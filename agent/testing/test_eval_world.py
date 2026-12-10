"""Contracts for eval_world that do not need a cluster.

Each test names the mutant that must redden it.

KILLS:
  * re-wrapping w.test_db in TestWorld (create_eval_world's old body) ->
    test_created_db_name_is_single_prefixed
  * dropping the credential-free assertion -> test_patch_refuses_a_key
  * dropping the RFC 1123 sanitising of the object name ->
    test_an_underscored_name_still_creates_a_valid_pod
  * not mounting the eval bot's profile (the run-4 state: 5 image bots, no
    Evaluator, an order no bot would act on) ->
    test_evalworld_test_db_matches_what_create_uses
  * dropping stdin=DEVNULL from either kubectl wrapper (an inherited
    background stdin blocked the remote kubectl for 9 minutes) ->
    KubectlBindsStdinTest
"""
import json
import hashlib
import os
import pathlib
import subprocess
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import yaml  # noqa: E402

import world_checks as WC  # noqa: E402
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

    def test_an_underscored_name_still_creates_a_valid_pod(self):
        """A k8s object name may not contain '_' (RFC 1123 subdomain).

        MEASURED: task give_and_count ran create_eval_world("o2-give_and_count-t1")
        and the API server rejected the pod AFTER create_test_db had already
        made the database — an orphaned DB and no world. The DB stays an SQL
        identifier (bare, unquoted), so '_' must remain legal there; only the
        object name loses it.
        """
        import re
        tw = W.TestWorld(name="eval-o2-give_and_count-t1")
        rfc1123 = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
        for obj in (tw.pod_name,):
            self.assertRegex(obj, rfc1123,
                             f"{obj!r} is not a valid k8s object name")
        self.assertEqual(tw.test_db, "botmemory_test_eval_o2_give_and_count_t1",
                         "the db name must stay a legal bare SQL identifier")

    def test_evalworld_pod_name_is_rfc1123_too(self):
        """The same rule holds for EvalWorld — the class that names the pod.

        MEASURED: after fixing only TestWorld, the round-trip STILL failed with
        the identical API-server error, because `eval-{name}` is built by
        EvalWorld.__post_init__, not by TestWorld. A test that checked only the
        sibling class was green while the product path stayed broken.
        """
        import re
        ew = EW.EvalWorld(name="o2-give_and_count-t1", bot_name="Evaluator")
        rfc1123 = re.compile(r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
        self.assertRegex(ew.pod_name, rfc1123,
                         f"{ew.pod_name!r} is not a valid k8s object name")
        self.assertEqual(ew.test_db,
                         "botmemory_test_eval_o2_give_and_count_t1")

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
        applied = []

        def fake_create_db(tw):
            created.append(tw.test_db)

        def fake_dsn(tw):
            dsn_for.append(tw.test_db)
            return "postgresql://stub/db"

        def fake_run(cmd, input=None, **k):
            # The ConfigMap goes out through kubectl apply with a manifest on
            # stdin, and so does the pod. Capture both so the test can read
            # what was really applied, not a twin of it.
            applied.append(input)
            return type("R", (), {"returncode": 0, "stderr": "", "stdout": ""})()

        with mock.patch.object(W, "create_test_db", fake_create_db), \
             mock.patch.object(W, "_test_dsn", fake_dsn), \
             mock.patch.object(EW.subprocess, "run", fake_run):
            w = EW.create_eval_world("o2-unit", "EvalBot")

        self.assertEqual(len(created), 1, "create_test_db not called once")
        self.assertEqual(created[0], w.test_db,
                         "the db created is not the db w.test_db reports")
        self.assertFalse(created[0].startswith("botmemory_test_botmemory_test_"),
                         f"double prefix: {created[0]!r}")
        self.assertEqual(created, dsn_for, "PG_DSN points at a different db")

        # The eval bot must EXIST as a profile. Without this the agent boots
        # only the image's bots and nothing acts on the order — a run that
        # measures nothing and (before `passed` existed) could still print
        # OK. Assert on the manifests actually applied.
        self.assertEqual(len(applied), 2,
                         "expected a ConfigMap then the pod, got "
                         f"{len(applied)} apply call(s)")
        cm = yaml.safe_load(applied[0])
        self.assertEqual(cm["kind"], "ConfigMap")
        self.assertEqual(cm["metadata"]["name"], EW.EVAL_PROFILE_CM)
        profile_ids = [json.loads(txt)["name"]
                       for txt in cm["data"].values()]
        self.assertEqual(profile_ids, ["EvalBot"],
                         "the mounted profile set is not exactly the eval bot")
        self.assertEqual(json.loads(next(iter(cm["data"].values())))["model"],
                         EW.EVAL_MODEL)

        pod = yaml.safe_load(applied[1])
        agent = next(c for c in pod["spec"]["containers"]
                     if c["name"] == "agent")
        env = {e["name"]: e.get("value") for e in agent.get("env", [])}
        self.assertEqual(env.get("PROFILES_DIR"), "/opt/aibot-agent/eval-profiles",
                         "agent would read the image's bots, not the eval bot")
        mounts = {m["name"]: m["mountPath"]
                  for m in agent.get("volumeMounts", [])}
        self.assertEqual(mounts.get("eval-profiles"),
                         "/opt/aibot-agent/eval-profiles")
        vols = {v["name"]: v for v in pod["spec"]["volumes"]}
        self.assertIn("configMap", vols["eval-profiles"],
                      "mounting an emptyDir would leave PROFILES_DIR empty, "
                      "and the agent would start zero bots")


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


class FrontierArmPodTest(unittest.TestCase):
    """The frontier arm is an explicit per-trial opt-in, never a template edit.

    The property that matters most is the DEFAULT: an ordinary eval pod must
    keep the template's empty L3_FRONTIER_* values, so it behaves byte-for-byte
    as the local arm. A change that switched the arm on by default would spend
    the owner's money on every trial, and would do it silently.
    """

    def _agent_env(self, pod):
        return {e["name"]: e.get("value")
                for e in EW._find_container(pod, "agent").get("env", [])}

    def test_default_pod_leaves_the_frontier_arm_off(self):
        w = EW.EvalWorld(name="o2-frontier-default", bot_name="EvalBot")
        pod = EW.patch_pod(EW._load_template(), w)
        env = self._agent_env(pod)
        # Empty is what the template ships and what frontier_enabled() reads as
        # False. Asserting the KEY, not just falsiness: a pod that omitted the
        # var entirely would also be "off", but only by omission.
        self.assertEqual(env.get("L3_FRONTIER_MODEL"), "")
        self.assertEqual(env.get("L3_FRONTIER_URL"), "")

    def test_opting_in_sets_both_vars(self):
        w = EW.EvalWorld(name="o2-frontier-on", bot_name="EvalBot",
                         frontier_model="deepseek-flash",
                         frontier_url="https://api.deepseek.com/v1")
        pod = EW.patch_pod(EW._load_template(), w)
        env = self._agent_env(pod)
        self.assertEqual(env.get("L3_FRONTIER_MODEL"), "deepseek-flash")
        self.assertEqual(env.get("L3_FRONTIER_URL"), "https://api.deepseek.com/v1")

    def test_a_half_requested_arm_is_refused_not_half_applied(self):
        """frontier_enabled() needs BOTH vars. Setting one would leave the pod
        on the local arm while the trial's report claimed frontier — the exact
        mislabelling the arm verdict exists to prevent. Refuse instead.
        """
        for model, url in (("deepseek-flash", ""), ("", "https://x/v1")):
            w = EW.EvalWorld(name="o2-frontier-half", bot_name="EvalBot",
                             frontier_model=model, frontier_url=url)
            with self.assertRaises(Exception,
                                   msg=f"half arm not refused ({model!r},{url!r})"):
                EW.patch_pod(EW._load_template(), w)


class MeasureBootMemoryTest(unittest.TestCase):
    """measure_boot must report anon next to peak, or say why it could not.

    KILLS: dropping the memory.stat read from measure_boot ->
    test_anon_is_read_beside_peak. A peak-only report cannot tell "100% of the
    limit because of reclaimable page cache" from "100% of the limit in
    unreclaimable anon", and the 10Gi limit was raised on exactly that
    distinction.
    """

    def _run(self, stat_text, stat_rc=0, peak_text="8589991936",
             container_statuses=None):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        calls = []

        def fake_kubectl(*a, **k):
            calls.append(a)
            if "memory.peak" in " ".join(a):
                return types.SimpleNamespace(stdout=peak_text + "\n", returncode=0)
            return types.SimpleNamespace(stdout=stat_text, returncode=stat_rc)

        orig_wait, orig_json, orig_k = EW.wait_booted, EW._kubectl_json, EW._kubectl
        EW.wait_booted = lambda w, t: True
        status = {"conditions": [{"type": "Ready", "status": "True",
                                  "lastTransitionTime": "2026-11-30T20:10:00Z"}]}
        if container_statuses is not None:
            status["containerStatuses"] = container_statuses
        EW._kubectl_json = lambda *a, **k: {
            "metadata": {"creationTimestamp": "2026-11-30T20:00:00Z"},
            "status": status}
        EW._kubectl = fake_kubectl
        try:
            return EW.measure_boot(world), calls
        finally:
            EW.wait_booted, EW._kubectl_json, EW._kubectl = orig_wait, orig_json, orig_k

    def test_anon_is_read_beside_peak(self):
        res, calls = self._run("anon 7712345678\nfile 900000000\ninactive_file 2095000000\n")
        self.assertEqual(res["memory_peak_bytes"], 8589991936)
        self.assertEqual(res["memory_anon_bytes"], 7712345678)
        self.assertEqual(res["memory_inactive_file_bytes"], 2095000000)
        self.assertIn("memory.stat", res["memory_anon_source"])
        # The read must happen; a report built without it is the mutant.
        self.assertTrue(any("memory.stat" in " ".join(c) for c in calls))

    def test_an_unreadable_stat_says_so_instead_of_reading_zero(self):
        res, _ = self._run("", stat_rc=1)
        self.assertIsNone(res["memory_anon_bytes"])
        self.assertIn("unreadable", res["memory_anon_source"])
        # A missing number must never be recorded as a memory of 0 bytes.
        self.assertNotEqual(res["memory_anon_bytes"], 0)

    def test_the_live_agent_imageid_is_recorded_from_the_running_container(self):
        # What ran, not what was requested: the pin records the ask, the tag can
        # drift, and this field is what a trial is gated on.
        digest = ("docker-pullable://harbor.arcadia-ecs.local/aiplayermod/agent@"
                  "sha256:2ecef95bd774a2f6e08b71336ea5ebcb8634e7fc52b1d6626e9d6797a1f5dabe")
        res, _ = self._run("", container_statuses=[
            {"name": "mc-server", "ready": True, "imageID": "docker-pullable://x@sha256:11"},
            {"name": "agent", "ready": True, "imageID": digest}])
        self.assertEqual(res["agent_image"], digest)
        self.assertIn("imageID", res["agent_image_source"])

    def test_an_empty_imageid_is_unreadable_not_a_digest(self):
        # imageID is empty while the container is still being created. Recording
        # that as a value would let a trial report an image it never ran.
        res, _ = self._run("", container_statuses=[
            {"name": "agent", "ready": False, "imageID": ""}])
        self.assertIsNone(res["agent_image"])
        self.assertIn("unreadable", res["agent_image_source"])

    def test_an_imageid_on_a_not_ready_container_is_not_trusted(self):
        # The value is set at container creation, before Ready. The gate is on
        # readiness, matching "a live read of the running image".
        digest = "docker-pullable://x@sha256:9ecef95b"
        res, _ = self._run("", container_statuses=[
            {"name": "agent", "ready": False, "imageID": digest}])
        self.assertIsNone(res["agent_image"])
        self.assertIn("not ready", res["agent_image_source"])

    def test_a_missing_agent_container_names_the_ones_that_are_present(self):
        # A filtered miss prints nothing, which cannot be told from "absent".
        res, _ = self._run("", container_statuses=[
            {"name": "mc-server", "ready": True, "imageID": "docker-pullable://x@sha256:11"}])
        self.assertIsNone(res["agent_image"])
        self.assertIn("mc-server", res["agent_image_source"])
        self.assertIn("unreadable", res["agent_image_source"])


class ProfileReadinessTest(unittest.TestCase):
    """The profile read must wait for the file, not merely the pod.

    KILLS: reading the profile as soon as the pod is up (the t6 failure: the
    kubelet atomic-writer had not linked eval.json yet, load_profiles()
    returned [], and the trial reported model None as if the profile had not
    taken) -> test_waits_until_the_file_appears.
    """

    def _wait(self, outputs):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        seq = iter(outputs)
        calls = []

        def fake_kubectl(*a, **k):
            calls.append(a)
            try:
                out = next(seq)
            except StopIteration:
                out = ""
            return types.SimpleNamespace(stdout=out, returncode=0 if out else 1)

        orig_k, orig_s = EW._kubectl, EW.time.sleep
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: None
        try:
            return EW.read_profiles_in_pod(world, timeout_s=1, poll_s=0), calls
        finally:
            EW._kubectl, EW.time.sleep = orig_k, orig_s

    def test_waits_until_the_loader_resolves(self):
        # The stub returns one entry per poll; an empty read must NOT be
        # accepted as the answer, so a correct wait keeps polling.
        got, calls = self._wait(
            ["", '{"Evaluator": "qwen3.8:27b-q4_K_M"}'])
        self.assertEqual(got, {"Evaluator": "qwen3.8:27b-q4_K_M"},
                         "the wait must return the loader's map, not a bool")
        self.assertEqual(len(calls), 2)

    def test_never_resolving_is_empty_not_a_silent_success(self):
        got, _ = self._wait([""] * 50)
        self.assertEqual(got, {}, "an unresolved loader must read as {}")

    def test_it_reads_the_loader_not_the_file(self):
        """The whole point: the source run in the pod calls load_profiles().
        A version that `cat`s eval.json would not see the loader lag that
        produced model None on runs t6/t8/t9."""
        sources = []

        def fake_kubectl(*a, **k):
            sources.append(k.get("input_text") or "")
            return types.SimpleNamespace(
                stdout='{"Evaluator": "qwen3.8:27b-q4_K_M"}', returncode=0)

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            EW.read_profiles_in_pod(
                types.SimpleNamespace(namespace="ns", pod_name="pod"),
                timeout_s=1, poll_s=0)
        finally:
            EW._kubectl = orig
        joined = " ".join(sources)
        self.assertIn("load_profiles", joined)
        self.assertNotIn("cat /opt", joined)


class ReadBlockAtTest(unittest.TestCase):
    """read_block_at must return the block ID, and must not read a failure as air.

    api.block_at returns the mod's whole map {block, x, y, z}, and the handler
    answers 200 with {"error": ...} when the read throws. One in-pod wrapper
    that passed the map through produced a dict where the signature promises a
    string: `goto` and `place` staging crashed on .endswith inside the first
    real goto trial (t13). Nothing called this function under test, so it had
    shipped and been reviewed without ever running.

    KILLS:
      * returning the nested map (the t13 crash) -> test_returns_the_id_not_the_map
      * turning {"error": ...} into "" (an unknown spot reads as open air, and
        goto/place would stage into it) -> test_a_mod_error_raises_not_air
    """

    def _read(self, payload):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        sources = []

        def fake_kubectl(*a, **k):
            sources.append(k.get("input_text") or "")
            return types.SimpleNamespace(
                stdout=json.dumps(payload) + "\n", returncode=0, stderr="")

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            return EW.read_block_at(world, "Evaluator", 10, 64, -5), sources
        finally:
            EW._kubectl = orig

    def test_returns_the_id_not_the_map(self):
        # The stub answers what the IN-POD source actually prints for a real
        # reply: the id, already unwrapped. This pins the in-pod extraction by
        # asserting on the source, and the host unwrapping by asserting the type.
        got, sources = self._read({"block": "minecraft:oak_log"})
        self.assertEqual(got, "minecraft:oak_log")
        joined = " ".join(sources)
        self.assertIn("api.block_at", joined)
        # The source must pull the id out of the mod's map, not json.dumps the
        # map itself under a 'block' key (the t13 defect).
        self.assertIn("r.get('block')", joined)

    def test_a_mod_error_raises_not_air(self):
        with self.assertRaises(EW.WorldReadingError):
            self._read({"block": None, "error": "null level"})

    def test_a_missing_id_raises_not_empty_string(self):
        with self.assertRaises(EW.WorldReadingError):
            self._read({"block": None, "error": None})

    def test_nonzero_rc_raises(self):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        orig = EW._kubectl
        EW._kubectl = lambda *a, **k: types.SimpleNamespace(
            stdout="", returncode=1, stderr="pod not found")
        try:
            with self.assertRaises(EW.WorldReadingError):
                EW.read_block_at(world, "Evaluator", 0, 64, 0)
        finally:
            EW._kubectl = orig


class PodDeadlineTest(unittest.TestCase):
    """The pod must outlive a dead runner.

    KILLS:
      * dropping activeDeadlineSeconds from patch_pod ->
        test_patch_sets_a_deadline_on_the_pod
      * making the deadline a constant that ignores the run's timeouts ->
        test_deadline_grows_with_the_task_timeout
    """

    def _world(self, task_timeout_s=900):
        return EW.EvalWorld(name="o2-x-t1", bot_name="Evaluator",
                            task_timeout_s=task_timeout_s)

    def test_patch_sets_a_deadline_on_the_pod(self):
        w = self._world()
        pod = EW.patch_pod(EW._load_template(), w)
        self.assertEqual(pod["spec"].get("activeDeadlineSeconds"),
                         w.pod_deadline_s)
        # The value written is captured onto the world as the BAKED deadline,
        # so a report can quote what the API server enforces rather than a
        # property recomputed later (10-41Z review).
        self.assertEqual(pod["spec"]["activeDeadlineSeconds"],
                         w.pod_deadline_baked_s)
        # A deadline smaller than one boot would reap a healthy pod.
        self.assertGreater(pod["spec"]["activeDeadlineSeconds"],
                           EW.EVAL_BOOT_MARGIN_S)

    def test_the_baked_deadline_does_not_follow_a_later_field_change(self):
        # patch_pod captures the deadline at submit time. If task_timeout_s is
        # moved AFTER the pod was built (the old fix's shape), the pod keeps the
        # value it was created with and the baked record must still say so.
        w = self._world(900)
        pod = EW.patch_pod(EW._load_template(), w)
        baked = pod["spec"]["activeDeadlineSeconds"]
        w.task_timeout_s = 9000            # the running pod cannot see this
        self.assertEqual(w.pod_deadline_baked_s, baked)

    def test_submit_captures_the_value_at_submit_time(self):
        # The capture must happen AT SUBMIT, from the value the pod is actually
        # given -- not merely at world construction. Move task_timeout_s BEFORE
        # patch_pod and the baked record must follow the new value; a mutant
        # that only captures in __post_init__ (or drops the submit capture
        # entirely) leaves the baked record at the construction-time value and
        # reddens here.
        w = self._world(900)
        w.task_timeout_s = 2400            # changed before the pod is built
        pod = EW.patch_pod(EW._load_template(), w)
        self.assertEqual(w.pod_deadline_baked_s,
                         EW.EVAL_BOOT_MARGIN_S + 2 * 2400)
        self.assertEqual(pod["spec"]["activeDeadlineSeconds"],
                         w.pod_deadline_baked_s)

    def test_deadline_grows_with_the_task_timeout(self):
        short = self._world(600).pod_deadline_s
        long = self._world(2400).pod_deadline_s
        self.assertGreater(long, short)
        self.assertGreaterEqual(long - short, 2 * (2400 - 600) - 1)


class SweepTest(unittest.TestCase):
    """sweep_leftovers must reclaim eval leftovers and reach nothing else.

    KILLS:
      * dropping `-l test-world=true` from the pod listing (sweeping the whole
        namespace, which includes the live test server) ->
        test_sweep_lists_only_eval_pods
      * dropping the keep-name check -> test_sweep_keeps_the_named_pod
      * treating a failed listing as "nothing found" ->
        test_a_failed_listing_is_an_error_not_a_clean_sweep
    """

    def setUp(self):
        self.orig = EW._kubectl
        self.calls = []

    def tearDown(self):
        EW._kubectl = self.orig

    def _fake(self, pods="", dbs="botmemory\nbotmemory_test\n", rc_pods=0):
        def run(*args, **kw):
            self.calls.append(list(args))
            class P:
                returncode = 0
                stderr = ""
                stdout = ""
            p = P()
            a = list(args)
            if a[:2] == ["get", "pods"]:
                p.returncode, p.stdout = rc_pods, pods
            elif a[:2] == ["delete", "pod"]:
                p.stdout = "ok"
            elif "psql" in a and "SELECT datname" in (a[-1] or ""):
                p.stdout = dbs
            elif "psql" in a:
                p.stdout = "DROP DATABASE"
            return p
        EW._kubectl = run

    def test_sweep_lists_only_eval_pods(self):
        self._fake(pods="pod/eval-a\npod/eval-b\n")
        EW.sweep_leftovers()
        listing = [c for c in self.calls if c[:2] == ["get", "pods"]][0]
        self.assertIn("-l", listing)
        self.assertEqual(listing[listing.index("-l") + 1], EW.EVAL_LABEL_SELECTOR)

    def test_sweep_keeps_the_named_pod(self):
        self._fake(pods="pod/eval-keep\npod/eval-old\n")
        r = EW.sweep_leftovers(keep="eval-keep")
        self.assertEqual(r["pods_deleted"], ["eval-old"])
        self.assertNotIn("eval-keep", r["pods_deleted"])

    def test_sweep_drops_only_eval_databases(self):
        self._fake(pods="",
                   dbs="botmemory\nbotmemory_test\nbotmemory_test_eval_old\n")
        r = EW.sweep_leftovers()
        self.assertEqual(r["dbs_deleted"], ["botmemory_test_eval_old"])
        drops = [c for c in self.calls
                 if "psql" in c and "DROP DATABASE" in (c[-1] or "")]
        # The live and the shared test db must never be in a DROP.
        for call in drops:
            self.assertNotIn("botmemory_test_botmemory", call[-1])
            self.assertNotIn('"botmemory"', call[-1])
        self.assertEqual(len(drops), 1)

    def test_a_failed_listing_is_an_error_not_a_clean_sweep(self):
        self._fake(rc_pods=1)
        r = EW.sweep_leftovers()
        self.assertTrue(r["errors"])
        # And it must not go on to guess at database names.
        self.assertEqual([c for c in self.calls if "psql" in c], [])


class CapturePodLogsTest(unittest.TestCase):
    """The container tail must be on disk before teardown, and must say what
    it actually got.

    KILLS:
      * dropping `--tail` (an uncapped log fills the disk) ->
        test_it_tail_caps_each_container
      * writing a file for a container whose log RAISED (an empty file reads
        like a quiet run) -> test_a_container_with_no_log_is_reported_missing
      * reporting ok without a path/line count -> test_it_records_what_it_got
    """

    def setUp(self):
        self.orig = EW._kubectl
        self.orig_dir = EW.TRIAL_LOG_DIR
        self.tmp = pathlib.Path(self._tmpdir())
        EW.TRIAL_LOG_DIR = self.tmp
        self.calls = []

    def tearDown(self):
        EW._kubectl = self.orig
        EW.TRIAL_LOG_DIR = self.orig_dir

    def _tmpdir(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="evallogs-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d

    def _fake(self, behaviour=None):
        behaviour = behaviour or {}
        def run(*args, **kw):
            a = list(args)
            self.calls.append(a)
            class P:
                returncode = 0
                stderr = ""
                stdout = ""
            p = P()
            if a[:1] == ["logs"]:
                c = a[a.index("-c") + 1]
                if c in behaviour:
                    rc, out, err = behaviour[c]
                    p.returncode, p.stdout, p.stderr = rc, out, err
                else:
                    p.stdout = f"line1-{c}\nline2-{c}\n"
            return p
        return run

    class _W:
        namespace = "minecraft-test"
        pod_name = "eval-o2-x"

    def test_it_tail_caps_each_container(self):
        EW._kubectl = self._fake()
        EW.capture_pod_logs(self._W(), "run1")
        log_calls = [c for c in self.calls if c[:1] == ["logs"]]
        self.assertEqual(len(log_calls), 2)
        for c in log_calls:
            self.assertIn("--tail", c)
            self.assertEqual(c[c.index("--tail") + 1], str(EW.LOG_TAIL_LINES))

    def test_a_container_with_no_log_is_reported_missing(self):
        EW._kubectl = self._fake({"agent": (1, "", "container not started")})
        got = EW.capture_pod_logs(self._W(), "run2")
        self.assertFalse(got["agent"]["ok"])
        self.assertIn("not started", got["agent"]["reason"])
        # No empty file was written in its place.
        self.assertFalse((self.tmp / "run2" / "agent.log").exists())
        self.assertNotIn("path", got["agent"])

    def test_it_records_what_it_got(self):
        EW._kubectl = self._fake()
        got = EW.capture_pod_logs(self._W(), "run3")
        self.assertTrue(got["mc-server"]["ok"])
        self.assertEqual(got["mc-server"]["lines"], 2)
        self.assertTrue(pathlib.Path(got["mc-server"]["path"]).exists())
        self.assertFalse(got["mc-server"]["truncated"])

    def test_a_full_tail_is_marked_truncated(self):
        many = "\n".join(f"l{i}" for i in range(EW.LOG_TAIL_LINES))
        EW._kubectl = self._fake({"agent": (0, many, ""), "mc-server": (0, "x\n", "")})
        got = EW.capture_pod_logs(self._W(), "run4")
        self.assertTrue(got["agent"]["truncated"])


class ScriptSourcesTest(unittest.TestCase):
    """The bound scripts must be on disk before teardown, named by digest.

    (f). r16s3's script was planner-authored: the pod held no copy, its log
    dump was clipped, and the trial could not be explained afterwards. The
    capture must land the text locally, and must not let "no scripts" and
    "could not read" both read as an empty map.

    KILLS:
      * dropping the per-file delimiters (one concatenated blob, no names) ->
        test_each_script_lands_in_its_own_file_named_by_digest
      * reporting an unreadable dir as a clean empty capture ->
        test_a_failed_exec_is_reported_not_read_as_empty
      * treating an absent dir as an error -> test_no_dir_is_not_an_error
    """

    def setUp(self):
        self.orig = EW._kubectl
        self.orig_dir = EW.TRIAL_LOG_DIR
        self.tmp = pathlib.Path(self._tmpdir())
        EW.TRIAL_LOG_DIR = self.tmp
        self.calls = []

    def tearDown(self):
        EW._kubectl = self.orig
        EW.TRIAL_LOG_DIR = self.orig_dir

    def _tmpdir(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="evalscripts-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        return d

    def _fake(self, rc=0, out="", err=""):
        def run(*args, **kw):
            self.calls.append(list(args))
            class P:
                returncode = rc
                stdout = out
                stderr = err
            return P()
        return run

    class _W:
        namespace = "minecraft-test"
        pod_name = "eval-o2-x"

    def test_each_script_lands_in_its_own_file_named_by_digest(self):
        body_a = "const a = 1;\n"
        body_b = "const b = 2;\n"
        da = hashlib.sha256(body_a.encode()).hexdigest()[:16]
        db = hashlib.sha256(body_b.encode()).hexdigest()[:16]
        # Model the real shell exactly (verified with od -c): the header
        # carries the byte count, then the raw body, then "@@END\n".
        out = (f"@@FILE {da}.js {len(body_a.encode())}\n{body_a}@@END\n"
               f"@@FILE {db}.js {len(body_b.encode())}\n{body_b}@@END\n")
        EW._kubectl = self._fake(0, out, "")
        got = EW.capture_script_sources(self._W(), "run1")
        self.assertTrue(got["ok"])
        self.assertEqual(set(got["scripts"]), {da, db})
        for digest, text in ((da, body_a), (db, body_b)):
            p = pathlib.Path(got["scripts"][digest]["path"])
            self.assertTrue(p.exists(), f"{digest} must be on disk")
            self.assertEqual(p.read_text(), text,
                             "the captured text must be verbatim")
            self.assertEqual(got["scripts"][digest]["sha256_16"], digest,
                             "the file's content must hash to its own name")

    def test_a_failed_exec_is_reported_not_read_as_empty(self):
        # "could not read the pod" and "there were no scripts" are different
        # facts; an empty map for both is the failure this pins.
        EW._kubectl = self._fake(1, "", "exec: container not ready")
        got = EW.capture_script_sources(self._W(), "run2")
        self.assertFalse(got["ok"])
        self.assertIn("not ready", got["reason"])
        self.assertNotIn("scripts", got, "a failure must not carry an empty map")

    def test_no_dir_is_not_an_error(self):
        EW._kubectl = self._fake(0, "NO_DIR\n", "")
        got = EW.capture_script_sources(self._W(), "run3")
        self.assertTrue(got["ok"])
        self.assertEqual(got["scripts"], {})
        self.assertIn("no scripts directory", got["why"])


class AssertDbReachableTest(unittest.TestCase):
    """A trial on dead databases must fail as a harness error, not a bot miss.

    Every trial before 2026-11-30 ran with a password the DB had long rejected;
    the agent logged `password authentication failed`, carried on with no
    semantic memory and no terrain data, and the stall read as a planner/skill
    failure. assert_db_reachable turns that into a refusal to score.

    KILLS:
      * not raising on an auth-failure line -> test_an_auth_failure_raises
      * not raising on the agent's own 'unavailable' line -> test_an_unavailable_line_raises
      * accepting a log that never showed a connect (a dead DB can be silent)
        -> test_no_healthy_line_raises
    """

    def _run(self, text, rc=0):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")

        def fake_kubectl(*a, **k):
            return types.SimpleNamespace(stdout=text, returncode=rc, stderr="")

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            # wait_s=0: these tests hand a STATIC log and assert the refusal.
            # The bounded wait is a separate behaviour, pinned by
            # AssertDbReachableWaitTest, which drives a log that CHANGES.
            return EW.assert_db_reachable(world, wait_s=0)
        finally:
            EW._kubectl = orig

    _HEALTHY = ("[Evaluator] Semantic memory: 42 memories (7 cached)\n")

    def test_a_healthy_log_passes(self):
        got = self._run(self._HEALTHY)
        self.assertEqual(got["db_failures"], 0)
        self.assertEqual(got["healthy_lines"], 1)

    def test_an_auth_failure_raises(self):
        text = self._HEALTHY + (
            'connection to server at "pgvector..." failed: FATAL:  '
            'password authentication failed for user "eval_role"\n')
        with self.assertRaises(RuntimeError) as cm:
            self._run(text)
        self.assertIn("cannot reach its databases", str(cm.exception))

    def test_an_unavailable_line_raises(self):
        text = self._HEALTHY + "[Evaluator] Semantic memory unavailable: boom\n"
        with self.assertRaises(RuntimeError) as cm:
            self._run(text)
        self.assertIn("cannot reach its databases", str(cm.exception))

    def test_no_healthy_line_raises(self):
        # Nothing wrong is printed, but nothing proves a DB was reached either.
        with self.assertRaises(RuntimeError) as cm:
            self._run("[Evaluator] starting up\n")
        self.assertIn("never demonstrated", str(cm.exception))

    def test_an_unreadable_log_raises(self):
        with self.assertRaises(RuntimeError) as cm:
            self._run("", rc=1)
        self.assertIn("could not read the agent log", str(cm.exception))


class TestDsnCarriesNoSecretTest(unittest.TestCase):
    """The pod's PG_DSN must name no user and no password.

    This is the whole point of the eval-role change: the password lives only
    in the pod's env (PGPASSWORD via secretKeyRef) and the role name only in
    the secret. A DSN built here that carried either would put them in this
    process, in reports and in error messages again.
    """

    def _dsn(self):
        tw = W.TestWorld(name="eval-dsn")
        return W._test_dsn(tw)

    def test_dsn_has_no_password(self):
        dsn = self._dsn()
        self.assertNotIn("@", dsn.split("://", 1)[1],
                         f"DSN carries credentials: {dsn!r}")

    def test_dsn_names_no_user(self):
        dsn = self._dsn()
        host_part = dsn.split("://", 1)[1]
        self.assertTrue(host_part.startswith(W.PG_HOST),
                        f"DSN names a user before the host: {dsn!r}")

    def test_dsn_still_names_the_database(self):
        tw = W.TestWorld(name="eval-dsn")
        self.assertTrue(W._test_dsn(tw).endswith("/" + tw.test_db))


class CreateTestDbOwnerTest(unittest.TestCase):
    """OWNER follows PG_EVAL_OWNER, and is omitted when unset.

    A hardcoded owner that differs from the lead's grant produces databases
    the eval pod cannot log into; the failure then surfaces minutes later as
    an auth error inside the agent, far from the cause.
    """

    def _run(self, env):
        calls = []

        def fake_psql(sql, db=None):
            calls.append(sql)
            return types.SimpleNamespace(returncode=0, stderr="")

        tw = W.TestWorld(name="eval-owner")
        from unittest import mock as _mock
        with _mock.patch.object(W, "_psql", fake_psql), \
             _mock.patch.dict(os.environ, env, clear=False):
            if not env:
                os.environ.pop("PG_EVAL_OWNER", None)
            W.create_test_db(tw)
        return [c for c in calls if "CREATE DATABASE" in c][0]

    def test_owner_defaults_to_the_eval_role(self):
        # The eval role owns every eval database: that ownership is what gives
        # it CREATE on public for the tables the agent makes for itself.
        # Dropping this default would not fail at CREATE DATABASE — it would
        # fail minutes later in the agent as a permission error.
        create = self._run({})
        self.assertIn(f"OWNER {W.PG_EVAL_ROLE}", create)

    def test_owner_used_when_set(self):
        create = self._run({"PG_EVAL_OWNER": "some_eval_role"})
        self.assertIn("OWNER some_eval_role", create)


class ApiJsonBodyTest(unittest.TestCase):
    """The POST body must reach the server as JSON fields.

    Measured bug this pins: `_api_json` built `json=json.loads('"{\\"a\\":1}"')`,
    which evaluates to the STRING '{"a":1}'. `requests` then posted a string, no
    endpoint ever saw a field, and the inventory POST answered "restore requires
    items" while the teleport POST moved nothing. Every POST in the harness was
    inert and every readback said so to nobody.

    Drives the real generated source against a stub `requests`, so it fails for
    the sender's reason, not a copy of it.
    """

    def _sent(self, body):
        captured = {}

        class _Resp:
            text = '{"status":"ok"}'

        def _post(url, **kw):
            captured.update(kw)
            return _Resp()

        source = EW._render_api_source("/bot/B/inventory", body, "POST")
        mod = types.ModuleType("requests")
        mod.post = _post
        mod.get = lambda url, **kw: _Resp()
        saved = sys.modules.get("requests")
        sys.modules["requests"] = mod
        try:
            exec(compile(source, "<api>", "exec"), {"__name__": "__api__"})
        finally:
            if saved is None:
                sys.modules.pop("requests", None)
            else:
                sys.modules["requests"] = saved
        return captured

    def test_post_body_is_a_json_object(self):
        sent = self._sent({"items": []})
        raw = sent.get("data")
        self.assertIsNotNone(raw, "POST must send a body")
        # Bytes that parse to the caller's dict -- not a string of JSON.
        self.assertEqual(json.loads(raw), {"items": []})

    def test_fields_reach_the_server(self):
        sent = self._sent({"x": 1.0, "y": 2.0, "z": 3.0})
        parsed = json.loads(sent["data"])
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["y"], 2.0)

    def test_get_sends_no_body(self):
        captured = {}

        class _Resp:
            text = "{}"

        class _Mod:
            @staticmethod
            def get(url, **kw):
                captured.update(kw)
                return _Resp()

            @staticmethod
            def post(url, **kw):
                captured.update(kw)
                return _Resp()

        source = EW._render_api_source("/bot/B/status", None, "GET")
        saved = sys.modules.get("requests")
        sys.modules["requests"] = _Mod
        try:
            exec(compile(source, "<api>", "exec"), {"__name__": "__api__"})
        finally:
            if saved is None:
                sys.modules.pop("requests", None)
            else:
                sys.modules["requests"] = saved
        self.assertNotIn("data", captured)


class ResetArenaTest(unittest.TestCase):
    """reset_arena must pass when the teleport lands.

    Measured bug this pins: the position check read `bot_status`, whose cached
    map does not promise x/y/z at the top level, so a teleport that HAD landed
    read back (None,None,None) and the reset failed the trial as a harness
    error. The fix reads through `read_bot_position`, the tested reader every
    other caller uses.
    """

    def _reset(self, landed, bot_status_pos=None):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod",
                                      bot_name="B")
        calls = []

        def _api(w, path, body=None, method="GET"):
            calls.append((path, body, method))
            if path.endswith("/inventory") and method == "POST":
                return {"status": "inventory_restored"}
            if path.endswith("/inventory"):
                return {"inventory": []}
            if path.endswith("/teleport"):
                return {"status": "teleported"}
            return {}

        saved = (EW._api_json, EW.read_bot_position, EW.bot_status)
        EW._api_json = _api
        EW.read_bot_position = lambda *a, **k: landed
        if bot_status_pos is not None:
            EW.bot_status = lambda w: bot_status_pos
        try:
            return EW.reset_arena(world, x=1.0, y=64.0, z=2.0)
        finally:
            EW._api_json, EW.read_bot_position, EW.bot_status = saved

    def test_landed_teleport_passes_position_check(self):
        rep = self._reset({"x": 1.0, "y": 64.0, "z": 2.0, "dimension": "o"})
        self.assertTrue(rep.checks["bot_position"], rep.failures)
        self.assertTrue(rep.ok, rep.failures)

    def test_position_compared_against_the_live_reader(self):
        rep = self._reset({"x": 40.0, "y": 64.0, "z": 2.0, "dimension": "o"})
        self.assertFalse(rep.checks["bot_position"])

    def test_unreadable_position_fails_loudly(self):
        def _raise(*a, **k):
            raise EW.WorldReadingError("never reported")
        saved = EW.read_bot_position
        EW.read_bot_position = _raise
        try:
            rep = self._reset({"x": 0, "y": 0, "z": 0})
        finally:
            EW.read_bot_position = saved
        self.assertFalse(rep.checks["bot_position"])


class WaitForBotPositionTest(unittest.TestCase):
    """After a teleport, poll until the position LANDS, not until the first
    read returns (which races the server tick and returns the old position)."""

    def test_stale_reads_before_the_move_are_not_returned_as_final(self):
        # First reads return the untouched spawn; a later read returns the
        # target. The wait must return the TARGET, not the first non-null read.
        seq = [{"x": 0.0, "y": 118.0, "z": 0.0},
               {"x": 0.0, "y": 118.0, "z": 0.0},
               {"x": 15.0, "y": 118.0, "z": 0.0}]
        calls = {"n": 0}

        def staged(*a, **k):
            i = min(calls["n"], len(seq) - 1)
            calls["n"] += 1
            return seq[i]

        saved_pos, saved_sleep = EW.read_bot_position, EW.time.sleep
        EW.read_bot_position = staged
        EW.time.sleep = lambda *a: None
        try:
            got = EW.wait_for_bot_position(
                mock.MagicMock(), "Evaluator", 15.0, 118.0, 0.0,
                timeout_s=5, poll_s=0)
        finally:
            EW.read_bot_position, EW.time.sleep = saved_pos, saved_sleep
        self.assertEqual((got["x"], got["y"], got["z"]), (15.0, 118.0, 0.0),
                         "the wait returned a stale pre-move position")
        self.assertGreaterEqual(calls["n"], 3, "did not re-poll past stale reads")

    def test_a_bot_that_never_moves_returns_its_real_position_at_timeout(self):
        # If it truly never moves, the wait returns the last read (the spawn) so
        # the caller books the honest "wanted vs got" — it does not hang or lie.
        stalled = {"x": 0.0, "y": 118.0, "z": 0.0}
        saved_pos, saved_sleep = EW.read_bot_position, EW.time.sleep
        EW.read_bot_position = lambda *a, **k: dict(stalled)
        EW.time.sleep = lambda *a: None
        try:
            got = EW.wait_for_bot_position(
                mock.MagicMock(), "Evaluator", 15.0, 118.0, 0.0,
                timeout_s=0.01, poll_s=0)
        finally:
            EW.read_bot_position, EW.time.sleep = saved_pos, saved_sleep
        self.assertEqual((got["x"], got["y"], got["z"]), (0.0, 118.0, 0.0))


class PodLostPositionReadTest(unittest.TestCase):
    """A gone pod must not be polled as "the bot has not joined yet".

    r5q1 give_and_count (12-08): the pod vanished after 221s of boot; the
    position read polled NotFound for the full 180s (36 execs) and the trial
    was booked "ERROR (434s) verdict recovered from disk after teardown
    error". The cause was a lost pod, not a teardown, and 434s is 6-16x the
    26-72s the task takes.

    KILLS: remove the NotFound/GONE_GRACE_S branch from read_bot_position ->
    test_a_gone_pod_raises_promptly times out at the full join timeout
    (reddens on the elapsed assertion) and leaves `last` as the NotFound text.
    """

    def test_a_gone_pod_raises_promptly(self):
        world = mock.MagicMock()
        world.namespace, world.pod_name = "minecraft-test", "eval-r5q1-x"
        gone = mock.MagicMock(returncode=1, stdout="",
                              stderr='Error from server (NotFound): pods '
                                     '"eval-r5q1-x" not found')
        n = {"execs": 0}

        def fake_kubectl(*a, **k):
            n["execs"] += 1
            return gone

        saved = EW._kubectl, EW.time.sleep, EW.time.time
        clock = {"t": 1000.0}
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: clock.__setitem__("t", clock["t"] + s)
        EW.time.time = lambda: clock["t"]
        try:
            t0 = clock["t"]
            with self.assertRaises(EW.WorldReadingError) as cm:
                EW.read_bot_position(world, "Evaluator", timeout_s=180, poll_s=5)
            elapsed = clock["t"] - t0
        finally:
            EW._kubectl, EW.time.sleep, EW.time.time = saved
        self.assertLess(elapsed, 60,
                        f"polled a gone pod for {elapsed}s of the 180s timeout")
        self.assertIn("is gone (NotFound", str(cm.exception))
        self.assertEqual(n["execs"], 4,
                         f"{n['execs']} execs: grace is 15s at poll 5s = 4 reads")

    def test_a_transient_not_found_does_not_raise(self):
        # The caller's own sweep may recreate the pod; a single NotFound that
        # clears must be ridden out, not reported as a lost pod.
        world = mock.MagicMock()
        world.namespace, world.pod_name = "minecraft-test", "eval-r5q1-y"
        gone = mock.MagicMock(returncode=1, stdout="",
                              stderr='Error from server (NotFound): pods '
                                     '"eval-r5q1-y" not found')
        ok = mock.MagicMock(returncode=0, stdout=json.dumps(
            {"position": {"x": 1.0, "y": 118.0, "z": 2.0},
             "dimension": "minecraft:overworld"}), stderr="")
        seq = [gone, gone, ok]

        def fake_kubectl(*a, **k):
            return seq.pop(0) if seq else ok

        saved = EW._kubectl, EW.time.sleep
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: None
        try:
            got = EW.read_bot_position(world, "Evaluator", timeout_s=180, poll_s=5)
        finally:
            EW._kubectl, EW.time.sleep = saved
        self.assertEqual(got["dimension"], "minecraft:overworld")


class RconCommandsTest(unittest.TestCase):
    """rcon_commands must EMBED the client, not import it in-pod.

    A bare `import rcon_client` inside the agent container raised
    ModuleNotFoundError on the first live come_to_me trial (12-01): the client
    is not shipped in the image, and adding it would change the image under
    evaluation. The generated stdin script now carries rcon_client.py's own
    source, so the pod runs exactly the code the unit tests cover.

    KILLS:
      * reverting to `import rcon_client` (the live failure) ->
        test_the_script_embeds_the_client_not_an_import
    """

    def _capture(self, replies, cmds=None):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        sources = []
        cmds = cmds or ["execute if block 0 64 0 minecraft:air"]

        def fake_kubectl(*a, **k):
            sources.append(k.get("input_text") or "")
            return types.SimpleNamespace(
                stdout=json.dumps({"results": replies}) + "\n",
                returncode=0, stderr="")

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            out = EW.rcon_commands(world, cmds)
        finally:
            EW._kubectl = orig
        return out, sources

    def test_the_script_embeds_the_client_not_an_import(self):
        out, sources = self._capture(["Test passed"])
        self.assertIn("def connect", sources[0])
        self.assertIn("def command", sources[0])
        self.assertNotIn("import rcon_client", sources[0])

    def test_it_round_trips_results(self):
        out, _ = self._capture(
            ["Test passed", "second"], cmds=["c1", "c2"])
        self.assertEqual(out, ["Test passed", "second"])

    def test_the_embedded_client_compiles(self):
        _, sources = self._capture(["ok"])
        # The script as a whole must be valid Python before it reaches the pod.
        compile(sources[0], "<pod>", "exec")


class RconExecBudgetTest(unittest.TestCase):
    """The kubectl-exec deadline must exceed the in-pod RCON socket timeout.

    KILLS:
      * passing the socket timeout straight to the exec (the 12-01 bug: a
        healthy exec killed at 10 s before the login packet was written, read
        as TimeoutExpired / "server dead") -> test_exec_budget_exceeds_socket
      * letting TimeoutExpired escape instead of retrying then reporting
        RCON unavailable -> test_timeout_retries_then_raises
    """

    def _capture_timeout(self, cmds):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        seen = []

        def fake_kubectl(*a, **k):
            seen.append(k.get("timeout"))
            body = json.dumps({"results": ["r"] * len(cmds)})
            return types.SimpleNamespace(stdout=body, returncode=0)

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            EW.rcon_commands(world, cmds, timeout=10)
        finally:
            EW._kubectl = orig
        return seen[0]

    def test_exec_budget_exceeds_socket(self):
        budget = self._capture_timeout(["list"])
        self.assertEqual(budget, 10 + EW.RCON_EXEC_MARGIN_S)
        self.assertGreater(budget, 10)

    def test_exec_budget_scales_with_batch(self):
        # 12-01 smoke2: clear_area sends a 125-cell `execute if block` batch in
        # ONE exec. A budget sized for a single command (10 + margin) timed out
        # even though every read answered sub-second — it read as a dead RCON
        # handler. The budget must grow with the command count. Mutant: revert
        # to `timeout + margin` and this reddens because 40 < 125 * per-cmd.
        n = 125
        budget = self._capture_timeout(["execute if block 0 0 0 minecraft:air"] * n)
        self.assertGreaterEqual(budget, n * EW.RCON_PER_CMD_BUDGET_S)
        self.assertGreater(budget, 10 + EW.RCON_EXEC_MARGIN_S)

    def test_timeout_retries_then_raises(self):
        import subprocess
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        calls = []

        def fake_kubectl(*a, **k):
            calls.append(1)
            raise subprocess.TimeoutExpired("kubectl", k.get("timeout"))

        orig_k, orig_sleep = EW._kubectl, EW.time.sleep
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: None
        try:
            with self.assertRaises(EW.WorldReadingError):
                EW.rcon_commands(world, ["list"], timeout=10)
        finally:
            EW._kubectl, EW.time.sleep = orig_k, orig_sleep
        # It retried (more than one attempt) before giving up.
        self.assertGreater(len(calls), 1)


class EntityReadBudgetTest(unittest.TestCase):
    """Entity reads must use their own, larger socket budget (2026-12-01).

    The 12-01 come_to_me re-run connected, logged in, sent the tp, then timed
    out 10 s later on `data get entity Pos` and was reported as "no position
    ... (is it spawned?)" — a slow reply misread as a failed spawn. These
    tests pin that the entity calls ask for RCON_ENTITY_TIMEOUT_S and that a
    timeout reply is reported as a timeout, not as a missing entity.

    KILLS:
      * read_entity_pos using the 10 s default -> test_read_uses_entity_budget
      * move_entity's tp using the 10 s default -> test_tp_uses_entity_budget
      * a timeout reply reported as "not spawned" -> test_timeout_is_not_missing
    """

    def _drive(self, fn, *args):
        """Run the REAL read through a kubectl that records the exec deadline."""
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")
        seen = []

        def fake_kubectl(*a, **k):
            seen.append(k.get("timeout"))
            return types.SimpleNamespace(
                stdout='{"results": ["Evaluator has the following entity data: '
                       '[1.0d, 2.0d, 3.0d]"]}', returncode=0)

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            fn(world, *args)
        finally:
            EW._kubectl = orig
        return seen

    def test_read_uses_entity_budget(self):
        seen = self._drive(EW.read_entity_pos, "EvalStandin")
        self.assertEqual(seen[0], EW.RCON_ENTITY_TIMEOUT_S + EW.RCON_EXEC_MARGIN_S)
        self.assertGreater(EW.RCON_ENTITY_TIMEOUT_S, 10)

    def test_tp_uses_entity_budget(self):
        # move_entity's FIRST kubectl call is the tp; it must ask for the
        # entity budget, not the 10 s default.
        seen = self._drive(EW.move_entity, "EvalStandin", 1.0, 2.0, 3.0)
        self.assertEqual(seen[0], EW.RCON_ENTITY_TIMEOUT_S + EW.RCON_EXEC_MARGIN_S)

    def test_timeout_is_not_missing(self):
        world = types.SimpleNamespace(namespace="ns", pod_name="pod")

        def fake_kubectl(*a, **k):
            return types.SimpleNamespace(
                stdout='{"results": ["RCON_ERROR: TimeoutError: timed out"]}',
                returncode=0)

        orig = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            with self.assertRaises(EW.WorldReadingError) as ctx:
                EW.read_entity_pos(world, "EvalStandin")
        finally:
            EW._kubectl = orig
        msg = str(ctx.exception)
        self.assertIn("no reply", msg)
        self.assertNotIn("is it spawned", msg)


class KubectlBindsStdinTest(unittest.TestCase):
    """kubectl must never inherit the runner's stdin (2026-12-01).

    A background runner's stdin is a pipe that is never closed. With stdin
    inherited, the shim forwarded it over ssh and the REMOTE kubectl read it
    to EOF, so the very first call of the 10:10Z come_to_me trial
    (sweep_leftovers) blocked for 9 minutes with no pod and no output while
    the identical call took 1.4 s with stdin bound. A fix that only lengthens
    a timeout would hide it; the binding is the fix.

    KILLS:
      * dropping stdin=DEVNULL from eval_world._kubectl   -> test_it_binds_devnull
      * dropping stdin=DEVNULL from world._kubectl       -> test_world_binds_devnull
      * a DEVNULL binding that also drops exec -i's input -> test_input_mode_still_delivers
    """

    def _captured_run(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(args=cmd, returncode=0,
                                               stdout="ok", stderr="")

        return calls, fake_run

    def test_it_binds_devnull(self):
        calls, fake_run = self._captured_run()
        with mock.patch("subprocess.run", fake_run):
            EW._kubectl("get", "pods")
        _, kwargs = calls[0]
        self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL,
                      "eval_world._kubectl inherited stdin; a background "
                      "runner's open pipe blocks the remote kubectl")

    def test_world_binds_devnull(self):
        """The same bug is in world.py's wrapper, which create_test_db uses."""
        calls, fake_run = self._captured_run()
        with mock.patch("subprocess.run", fake_run):
            W._kubectl("get", "pods")
        _, kwargs = calls[0]
        self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL,
                      "world._kubectl inherited stdin; create_test_db runs on "
                      "it and blocked the same way")

    def test_psql_binds_devnull(self):
        """world._psql runs on every DB create; it must not inherit stdin."""
        calls, fake_run = self._captured_run()
        with mock.patch("subprocess.run", fake_run):
            W._psql("SELECT 1")
        _, kwargs = calls[0]
        self.assertIs(kwargs.get("stdin"), subprocess.DEVNULL)

    def test_input_mode_still_delivers(self):
        """Binding stdin must not cut off exec -i's script.

        The input_text path passes input=; with `input` and `stdin` both set,
        subprocess uses `input`. This asserts the script is still in the call
        so a later 'simplify' cannot turn the binding into a delivery break.
        """
        calls, fake_run = self._captured_run()
        with mock.patch("subprocess.run", fake_run):
            EW._kubectl("exec", "-i", "--", "python3", "-", input_text="print(1)")
        _, kwargs = calls[0]
        self.assertEqual(kwargs.get("input"), "print(1)")
        # And stdin MUST be None: subprocess.run raises "stdin and input
        # arguments may not both be used" when both are set. This killed the
        # 12-01 10:xxZ come_to_me v2 trial before any pod work. A fake_run
        # cannot raise it, so assert the argument shape here too.
        self.assertIsNone(kwargs.get("stdin"),
                          "input= and stdin= both set: subprocess.run will "
                          "raise ValueError before the command runs")

    def test_real_run_accepts_the_built_kwargs(self):
        """Drive the REAL subprocess.run so the both-set ValueError can surface.

        Fake-run tests assert call shapes but never execute subprocess.run's
        own validation. Here we call it for real with a trivial command that
        consumes the script on stdin, so a regression to unconditional
        stdin=DEVNULL raises the actual ValueError.
        """
        # subprocess.run validates stdin-vs-input BEFORE it spawns, so:
        #   - both set  -> ValueError (the bug)        <- must NOT happen
        #   - input only -> spawn attempt -> FileNotFoundError (kubectl absent)
        # Force an empty PATH so kubectl is definitely not found and the only
        # outcome past validation is FileNotFoundError.
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = ""
        try:
            EW._kubectl("exec", "-i", "--", "python3", "-", input_text="x")
        except FileNotFoundError:
            pass  # got past validation: correct
        except ValueError as e:
            self.fail(f"_kubectl built a stdin+input call: {e}")
        finally:
            os.environ["PATH"] = old_path


class AssertDbReachableWaitTest(unittest.TestCase):
    """#3: a slow-booting pod must not be misread as a dead database.

    KILLS:
      * reading the log ONCE (no wait) -> test_waits_for_a_late_semantic_line
        (this is the exact pre-fix code: mine_iron smoke5 printed its
        'Semantic memory:' line ~200s after pod-Ready, long after the one read)
      * treating a DB-failure line as 'keep waiting' -> test_a_failure_line_is_decisive_at_once
      * silently passing when the line never comes -> test_never_appearing_is_an_error_that_names_the_wait
    """

    def _world(self):
        return EW.EvalWorld(name="o2-wait", bot_name="EvalBot")

    def test_waits_for_a_late_semantic_line(self):
        calls = {"n": 0}

        def fake_kubectl(*a, **k):
            calls["n"] += 1
            # First two reads: still booting (no DB line). Third: connected.
            if calls["n"] < 3:
                return subprocess.CompletedProcess(a, 0, "[agent] Mod API not ready (attempt 39/90)\n", "")
            return subprocess.CompletedProcess(a, 0, "[Evaluator] Semantic memory: 0 memories (0 cached)\n", "")

        slept = []
        orig_k, orig_sleep = EW._kubectl, EW.time.sleep
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: slept.append(s)
        try:
            out = EW.assert_db_reachable(self._world(), wait_s=300, poll_s=5)
        finally:
            EW._kubectl, EW.time.sleep = orig_k, orig_sleep
        self.assertEqual(out["healthy_lines"], 1)
        self.assertGreaterEqual(out["waited_s"], 0.0)
        self.assertGreaterEqual(calls["n"], 3, "must re-read the log, not read once")

    def test_a_failure_line_is_decisive_at_once(self):
        calls = {"n": 0}

        def fake_kubectl(*a, **k):
            calls["n"] += 1
            return subprocess.CompletedProcess(
                a, 0, "[agent] password authentication failed for user \"aibot\"\n", "")

        orig_k, orig_sleep = EW._kubectl, EW.time.sleep
        EW._kubectl = fake_kubectl
        EW.time.sleep = lambda s: None
        try:
            with self.assertRaises(RuntimeError) as cm:
                EW.assert_db_reachable(self._world(), wait_s=300, poll_s=5)
        finally:
            EW._kubectl, EW.time.sleep = orig_k, orig_sleep
        self.assertIn("cannot reach its databases", str(cm.exception))
        self.assertEqual(calls["n"], 1, "a rejected password must not be waited on")

    def test_never_appearing_is_an_error_that_names_the_wait(self):
        def fake_kubectl(*a, **k):
            return subprocess.CompletedProcess(a, 0, "[agent] Mod API not ready (attempt 90/90)\n", "")

        # Drive the clock deterministically so the wait terminates fast.
        clock = {"t": 0.0}

        def fake_time():
            return clock["t"]

        def fake_sleep(s):
            clock["t"] += s

        orig_k, orig_sleep, orig_time = EW._kubectl, EW.time.sleep, EW.time.time
        EW._kubectl = fake_kubectl
        EW.time.sleep = fake_sleep
        EW.time.time = fake_time
        try:
            with self.assertRaises(RuntimeError) as cm:
                EW.assert_db_reachable(self._world(), wait_s=30, poll_s=5)
        finally:
            EW._kubectl, EW.time.sleep, EW.time.time = orig_k, orig_sleep, orig_time
        msg = str(cm.exception)
        self.assertIn("after waiting", msg)
        self.assertIn("cap 30s", msg)


class DestroyDeleteTimeoutTest(unittest.TestCase):
    """#2: the pod delete gets a bounded, longer timeout than the 30s default.

    KILLS: leaving destroy_eval_world on the _kubectl 30s default ->
    test_delete_passes_the_longer_timeout (clear_area smoke5 timed out at 30s
    over an ssh round-trip to the controlplane).
    """

    def test_delete_passes_the_longer_timeout(self):
        seen = []

        def fake_kubectl(*a, **k):
            seen.append({"args": a, "timeout": k.get("timeout")})
            return subprocess.CompletedProcess(a, 0, "", "")

        orig_k = EW._kubectl
        EW._kubectl = fake_kubectl
        try:
            with mock.patch.object(W, "drop_test_db", lambda *a, **k: None):
                EW.destroy_eval_world(EW.EvalWorld(name="o2-del", bot_name="EvalBot"))
        finally:
            EW._kubectl = orig_k
        # The POD delete is the first call; the configmap delete has no timeout.
        pod_delete = [c for c in seen if c["args"][:2] == ("delete", "pod")]
        self.assertEqual(len(pod_delete), 1, "expected exactly one pod delete")
        self.assertEqual(pod_delete[0]["timeout"], EW.POD_DELETE_TIMEOUT_S)
        self.assertGreater(EW.POD_DELETE_TIMEOUT_S, 30,
                           "the fix is pointless unless it exceeds the 30s default")


class InventoryCountsTest(unittest.TestCase):
    """The end-of-trial inventory read is evidence: same endpoint the criteria
    use, and an unreadable read must never look like an empty backpack."""

    def _run(self, reply):
        with mock.patch.object(EW, "_api_json", lambda *a, **k: reply):
            return EW.read_inventory_counts(types.SimpleNamespace(
                namespace="minecraft-test", pod_name="p", bot_name="B"))

    def test_counts_are_summed_per_item(self):
        got = self._run({"inventory": [
            {"item": "minecraft:cobblestone", "count": 10},
            {"item": "minecraft:cobblestone", "count": 6},
            {"item": "minecraft:stone", "count": 3},
        ]})
        self.assertEqual(got["minecraft:cobblestone"], 16)
        self.assertEqual(got["minecraft:stone"], 3)

    def test_no_inventory_list_is_a_reading_error(self):
        with self.assertRaises(EW.WorldReadingError):
            self._run({"_rc": 1, "_err": "exec failed"})

    def test_an_empty_inventory_reads_as_empty(self):
        self.assertEqual(self._run({"inventory": []}), {})


class ScopedChestReadTest(unittest.TestCase):
    """`read_chests_scoped` is the evidence-preserving variant of read_chests.

    Built for the 12-02 store_in_chest chase: the bot self-checked a chest at
    the anchor while the near-anchor scan found none, and the old scan RAISED,
    losing any partial evidence. This one must never raise; a failed scan
    comes back as `unreadable` (the runner books it as a harness fault), with
    the scope and every chest cell it saw.

    Mutants that must redden:
      * let the rcon_commands failure escape -> the failure test errors;
      * return `chests_found` as the items dict length -> the found-count test
        reddens (a found-but-unread chest would be invisible).
    """

    def _world(self):
        return types.SimpleNamespace(bot_name="Evaluator")

    def test_failure_is_recorded_not_raised(self):
        with mock.patch.object(EW, "rcon_commands",
                               side_effect=EW.WorldReadingError("RCON down")):
            out = EW.read_chests_scoped(self._world(), 0, 118, 0)
        self.assertIsNotNone(out["unreadable"])
        self.assertIn("RCON down", out["unreadable"])
        self.assertEqual(out["scope"]["centre"], [0, 118, 0])
        self.assertEqual(out["chests_found"], None)

    def test_a_chest_outside_the_old_band_is_found_by_the_wider_band(self):
        # A chest one block ABOVE the old y band (cy+2) is invisible to
        # read_chests (cy-1..cy+1) and must be found when the band is widened.
        cells_y = [114, 115, 116, 117, 118, 119, 120, 121]   # extra_half_height=1 -> 116..120
        target = (0, 119, 0)

        def fake_rcon(world, cmds, timeout=10):
            out = []
            for c in cmds:
                if c.startswith("execute if block"):
                    out.append("Test passed" if f"{target[0]} {target[1]} {target[2]}"
                               in c else "Test failed")
                else:
                    out.append("0, 119, 0 has the following block data: "
                               "[{count: 4, Slot: 0b, id: \"minecraft:stone\"}]")
            return out

        with mock.patch.object(EW, "rcon_commands", side_effect=fake_rcon):
            out = EW.read_chests_scoped(self._world(), 0, 118, 0,
                                        extra_half_height=1)
        self.assertEqual(out["chests_found"], 1)
        self.assertEqual(out["chest_cells"], [[0, 119, 0]])
        self.assertEqual(out["items_per_chest"], {(0, 119, 0): 4})
        self.assertIn(119, range(out["scope"]["y_range"][0],
                                 out["scope"]["y_range"][1] + 1))

    # --- unparsed reply retention (lead call, 21:33Z) ---------------------
    #
    # p3 of the 12-03 5x found a chest at (1,118,0) and stored 16 items, yet
    # the scan reported items_per_chest == {} with unreadable == None: the
    # raw Items reply was thrown away when parse_chest_items returned None,
    # so an unreadable chest and a genuinely empty one were indistinguishable
    # in the report. These tests pin the raw reply surviving for diagnosis.

    CELL = "3 118 0"

    def _reply_world(self, reply):
        """One chest, at CELL, answering `reply` to its Items read."""
        def fake_rcon(world, cmds, timeout=10):
            out = []
            for c in cmds:
                if c.startswith("execute if block"):
                    out.append("Test passed" if f"block {self.CELL} " in c
                               else "Test failed")
                else:
                    out.append(reply)
            return out
        return mock.patch.object(EW, "rcon_commands", side_effect=fake_rcon)

    def test_an_unparsed_reply_is_retained_for_diagnosis(self):
        reply = '3, 118, 0 has the following block data: something unexpected'
        with self._reply_world(reply):
            out = EW.read_chests_scoped(self._world(), 0, 118, 0)
        self.assertEqual(out["chests_found"], 1)
        # The cell is NOT in items_per_chest: unread must never look like zero.
        self.assertEqual(out["items_per_chest"], {})
        # ...and the raw reply IS retained, keyed by the cell.
        self.assertIn((3, 118, 0), out["unparsed"])
        self.assertEqual(out["unparsed"][(3, 118, 0)], reply)

    def test_the_retained_reply_is_capped_at_500_chars(self):
        reply = "x" * 1200
        with self._reply_world(reply):
            out = EW.read_chests_scoped(self._world(), 0, 118, 0)
        kept = out["unparsed"][(3, 118, 0)]
        self.assertEqual(len(kept), 500)
        self.assertTrue(reply.startswith(kept))

    def test_a_parsed_chest_populates_no_unparsed_entry(self):
        reply = ('3, 118, 0 has the following block data: '
                 '[{count: 16, Slot: 0b, id: "minecraft:cobblestone"}]')
        with self._reply_world(reply):
            out = EW.read_chests_scoped(self._world(), 0, 118, 0)
        self.assertEqual(out["unparsed"], {})
        self.assertEqual(out["items_per_chest"], {(3, 118, 0): 16})


class BootFailureCauseTest(unittest.TestCase):
    """A failed boot must carry its CAUSE into the trial record.

    KILLS (each named test reddens on these mutants):
      * dropping the `result["init_containers"] = ...` line from the
        not-booted branch -> test_boot_failure_records_the_init_container_cause
        (the whole point: "boot failed" alone cost a hand-forensics session to
        explain 19 rerun-2 trials, one of which was mod-sync OOMKilled at
        exit 137 against a 128Mi limit);
      * letting the probe raise -> test_an_unreadable_pod_never_raises. This
        runs on the failure path, where replacing "boot failed" with a harness
        error loses the very evidence being fetched;
      * reading `state` before `lastState` -> test_last_state_is_preferred:
        an OOMKilled init container that the kubelet is still retrying has its
        real termination under lastState, while `state` may be empty.
    """

    def _run(self, pod, logs="Error from server (BadRequest): previous terminated "
                             "container \"mod-sync\" not found\n", raise_json=False):
        world = types.SimpleNamespace(namespace="ns", pod_name="eval-t")
        calls = []
        orig_wait, orig_json, orig_k = EW.wait_booted, EW._kubectl_json, EW._kubectl

        EW.wait_booted = lambda w, t: False

        def fake_json(*a, **k):
            calls.append(a)
            if raise_json:
                raise RuntimeError("kubectl get pod: connection refused")
            return pod

        def fake_kubectl(*a, **k):
            calls.append(a)
            return types.SimpleNamespace(stdout=logs, returncode=0, stderr="")

        EW._kubectl_json, EW._kubectl = fake_json, fake_kubectl
        try:
            return EW.measure_boot(world), calls
        finally:
            EW.wait_booted, EW._kubectl_json, EW._kubectl = orig_wait, orig_json, orig_k

    POD_OOM = {
        "spec": {"initContainers": [{"name": "mod-sync",
                                     "resources": {"limits": {"memory": "128Mi"}}}]},
        "status": {"phase": "Pending", "initContainerStatuses": [{
            "name": "mod-sync",
            "state": {"running": {"startedAt": "2026-12-06T21:00:00Z"}},
            "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137}},
        }]},
    }

    def test_boot_failure_records_the_init_container_cause(self):
        res, _ = self._run(self.POD_OOM, logs="Syncing mods...\nKilled\n")
        self.assertNotIn("memory_peak_bytes", [k for k, v in res.items() if v])
        self.assertIsNone(res["memory_peak_bytes"])
        # measure_boot still reports no memory, so the caller books "boot failed"
        self.assertIn("did not reach all-containers-ready", res["boot_source"])
        causes = res["init_containers"]
        self.assertEqual(len(causes), 1)
        c = causes[0]
        self.assertEqual(c["name"], "mod-sync")
        self.assertEqual(c["reason"], "OOMKilled")
        self.assertEqual(c["exit_code"], 137)
        self.assertTrue(c["oom_killed"])
        # The limit the container was killed against is what makes 137 actionable
        self.assertEqual(c["limit_memory"], "128Mi")
        self.assertEqual(c["state"], "lastState.terminated")
        self.assertIn("Killed", c["last_log"])

    def test_last_state_is_preferred_when_both_carry_a_termination(self):
        # BOTH states carry a terminated block, and they differ. An init
        # container the kubelet is still retrying shows a fresh attempt under
        # `state` while the OOM that triggered the retry sits under
        # `lastState`. Reading `state` first would report the retry (exited 1,
        # no OOM) and lose the actual cause. A fixture with only ONE populated
        # state cannot tell the two orders apart - the ordering mutant
        # survived against exactly that, which is why this fixture has both.
        pod = json.loads(json.dumps(self.POD_OOM))
        pod["status"]["initContainerStatuses"][0]["state"] = {
            "terminated": {"reason": "Error", "exitCode": 1}}
        res, _ = self._run(pod)
        c = res["init_containers"][0]
        self.assertEqual(c["state"], "lastState.terminated")
        self.assertEqual(c["reason"], "OOMKilled")
        self.assertEqual(c["exit_code"], 137)
        self.assertTrue(c["oom_killed"])

    def test_an_empty_current_state_still_finds_last_state(self):
        # `state` carries no terminated block at all; a reader that only
        # looked at `state` would report no reason for a real OOM.
        res, _ = self._run(self.POD_OOM)
        self.assertEqual(res["init_containers"][0]["state"], "lastState.terminated")
        self.assertEqual(res["init_containers"][0]["reason"], "OOMKilled")

    def test_an_unreadable_pod_never_raises(self):
        res, _ = self._run(None, raise_json=True)
        self.assertIsNone(res["memory_peak_bytes"])
        self.assertEqual(res["init_containers"][0]["state"], "unreadable")
        self.assertIn("connection refused", res["init_containers"][0]["reason"])

    def test_a_deleted_pod_says_unreadable_not_empty(self):
        res, _ = self._run({"spec": {}, "status": {}})
        self.assertEqual(res["init_containers"][0]["state"], "unreadable")
        self.assertIn("already deleted", res["init_containers"][0]["reason"])

    def test_a_successful_boot_does_not_run_the_probe(self):
        # The forensics are for failures only; a healthy trial should not pay
        # an extra pod read or a --previous log call.
        world = types.SimpleNamespace(namespace="ns", pod_name="eval-ok")
        calls = []
        orig_wait, orig_json, orig_k = EW.wait_booted, EW._kubectl_json, EW._kubectl
        EW.wait_booted = lambda w, t: True
        EW._kubectl_json = lambda *a, **k: {
            "metadata": {"creationTimestamp": "2026-12-06T20:00:00Z"},
            "status": {"conditions": [{"type": "Ready", "status": "True",
                                       "lastTransitionTime": "2026-12-06T20:10:00Z"}]}}
        EW._kubectl = lambda *a, **k: (calls.append(a) or
                                       types.SimpleNamespace(stdout="1000\n",
                                                             returncode=0, stderr=""))
        try:
            res = EW.measure_boot(world)
        finally:
            EW.wait_booted, EW._kubectl_json, EW._kubectl = orig_wait, orig_json, orig_k
        self.assertNotIn("init_containers", res)


class SurviveNightWindowTest(unittest.TestCase):
    """The night window is derived from the bounds, never a literal.

    KILLS:
      * hardcoding 12000 instead of deriving it from DUSK_TICK/DAWN_TICK ->
        test_the_span_follows_the_bounds
      * clamping tps at 20 (a slower server then truncates the night) ->
        test_a_slower_server_gets_a_longer_window
      * dropping the margin so the window is exactly the night ->
        test_the_window_exceeds_the_night_itself
      * not validating tps -> test_a_nonpositive_tick_rate_is_refused
    """

    def test_the_span_follows_the_bounds(self):
        import world_checks as WC
        self.assertEqual(EW.night_span_ticks(),
                         24000 - WC.DUSK_TICK + WC.DAWN_TICK)
        # Do not assert the literal 12000: that is the value TODAY, and
        # asserting it is what lets a hardcoded constant pass.

    def test_the_window_exceeds_the_night_itself(self):
        night_s = EW.night_span_ticks() / EW.DEFAULT_TICKS_PER_SECOND
        self.assertGreater(EW.survive_night_wait_s(), night_s,
                           "the close wait must outlast the night, not equal it")

    def test_a_slower_server_gets_a_longer_window(self):
        # A 10 tps server needs twice the wall time for the same ticks. A
        # max(..., vanilla) clamp would hand it the vanilla window and cut the
        # night short.
        self.assertGreater(EW.survive_night_wait_s(10.0),
                           EW.survive_night_wait_s(20.0))
        self.assertEqual(EW.survive_night_wait_s(10.0),
                         EW.night_span_ticks() // 10 + EW.SURVIVE_NIGHT_MARGIN_S)

    def test_a_nonpositive_tick_rate_is_refused(self):
        for bad in (0, -1):
            with self.assertRaises(ValueError):
                EW.survive_night_wait_s(bad)


class DuskStartTest(unittest.TestCase):
    """Setting dusk is verified by readback; a miss is a SETUP fault.

    KILLS:
      * trusting the set without reading back -> test_a_silent_no_op_is_caught
      * raising a generic error so the caller books a survival failure ->
        test_the_failure_is_its_own_type
    """

    def _world(self):
        return types.SimpleNamespace(bot_name="b", pod_name="p")

    def test_a_silent_no_op_is_caught(self):
        # The set replies fine but the clock did not move: exactly the case
        # that made the task unpassable for months.
        import world_checks as WC
        with mock.patch.object(EW, "rcon_commands", return_value=[""]), \
             mock.patch.object(EW, "read_daytime", return_value=6000):
            with self.assertRaises(EW.DuskStartFailure) as ctx:
                EW.set_dusk(self._world())
        self.assertIn(str(WC.DUSK_TICK), str(ctx.exception))
        self.assertIn("6000", str(ctx.exception))

    def test_a_verified_dusk_returns_the_start_mark(self):
        import world_checks as WC
        with mock.patch.object(EW, "rcon_commands", return_value=[""]), \
             mock.patch.object(EW, "read_daytime", return_value=WC.DUSK_TICK):
            self.assertEqual(EW.set_dusk(self._world()), WC.DUSK_TICK)

    def test_the_failure_is_its_own_type(self):
        # Must not be a WorldReadingError: the caller books setup, not survival.
        self.assertFalse(issubclass(EW.DuskStartFailure, EW.WorldReadingError))

    def test_a_near_dusk_readback_is_accepted(self):
        # A live server ticks forward between the set and the read, so a strict
        # equality check would fail against the real world. Just inside the
        # band must pass; this is the case that made the fix hang in tests.
        import world_checks as WC
        tol = EW._DUSK_READBACK_TOLERANCE_TICKS
        for delta in (-tol, -1, 0, 1, tol):
            with mock.patch.object(EW, "rcon_commands", return_value=[""]), \
                 mock.patch.object(EW, "read_daytime",
                                   return_value=WC.DUSK_TICK + delta):
                # The start mark is the TRUE read-back, not the requested tick:
                # the caller records where the clock actually was.
                self.assertEqual(EW.set_dusk(self._world()), WC.DUSK_TICK + delta,
                                 f"delta {delta} is inside the band but was refused")

    def test_just_outside_the_band_is_refused(self):
        # The boundary must bite: a tolerance that swallows anything is the
        # same bug as no check at all. Kills `if False` and a too-wide band.
        import world_checks as WC
        tol = EW._DUSK_READBACK_TOLERANCE_TICKS
        for delta in (-(tol + 1), tol + 1):
            with mock.patch.object(EW, "rcon_commands", return_value=[""]), \
                 mock.patch.object(EW, "read_daytime",
                                   return_value=WC.DUSK_TICK + delta):
                with self.assertRaises(EW.DuskStartFailure,
                                       msg=f"delta {delta} is outside the band"):
                    EW.set_dusk(self._world())


class MeasureTickRateTest(unittest.TestCase):
    """The rate is measured, and a stopped clock is UNREAD, not a number.

    KILLS:
      * returning a fabricated 20 on a clock that never moves ->
        test_a_stopped_clock_is_unread
      * reading a wrap as a backwards clock -> test_a_wrap_mid_probe_counts
    """

    def test_a_stopped_clock_is_unread(self):
        with mock.patch.object(EW, "read_daytime", return_value=13000):
            with self.assertRaises(EW.WorldReadingError):
                EW.measure_tick_rate(types.SimpleNamespace(), probe_ticks=10,
                                     timeout_s=0.3)

    def test_a_stopped_clock_fails_fast_not_at_the_full_timeout(self):
        # A clock that never moves is a SETUP fault, not a slow server. Without
        # the fast-fail the probe burns the whole timeout_s (60 s in production)
        # before naming it, and every trial on a broken clock pays that.
        stopped = EW._STALLED_CLOCK_GRACE_S
        t0 = __import__("time").monotonic()
        with mock.patch.object(EW, "read_daytime", return_value=13000):
            with self.assertRaises(EW.WorldReadingError):
                # timeout_s far above the grace: only the fast-fail can end this
                # promptly, so a mutant that removes it stalls for 300 s.
                EW.measure_tick_rate(types.SimpleNamespace(), probe_ticks=10,
                                     timeout_s=300)
        self.assertLess(__import__("time").monotonic() - t0, stopped + 5,
                        "a stopped clock should be named within the grace window")

    def test_a_wrap_mid_probe_counts(self):
        # 23990 -> 40 is 50 ticks forward across the wrap, not 23950 back.
        seq = iter([23990, 23995, 40])
        with mock.patch.object(EW, "read_daytime", side_effect=lambda w: next(seq)):
            rate = EW.measure_tick_rate(types.SimpleNamespace(), probe_ticks=50)
        self.assertGreater(rate, 0)


class PerTaskDeadlineTest(unittest.TestCase):
    """survive_night gets a longer deadline; nothing else moves.

    The shared ceiling the code reads today is max(plan_timeout, close_timeout)
    = 900 (run_round_trip.py:317-318, :409), and EvalWorld's dataclass default
    is 1800 (eval_world.py:228). There is NO 618 s constant anywhere -- an
    earlier draft of the spec asserted one, taken from a COMMENT at
    plan_orchestrator.py:846 narrating a single observed timeout.

    KILLS:
      * raising the global default instead of a per-task value ->
        test_the_shared_default_is_unchanged
      * making "no other task changed" vacuous (assert only survive_night) ->
        test_the_shared_default_is_unchanged (it compares the default itself)
      * tying the window to a literal rather than the derived bound ->
        test_the_task_value_covers_the_derived_bound
    """

    def test_the_shared_default_is_unchanged(self):
        # Compare the DATACLASS DEFAULT, which is what every other task gets.
        # If someone raises it to buy survive_night room, this reddens -- that
        # is the property that was missing from the first draft.
        self.assertEqual(EW.EvalWorld.__dataclass_fields__[
            "task_timeout_s"].default, 1800)

    def test_the_other_tasks_keep_their_900_phase_defaults(self):
        # The "every other task unchanged" half must be pinned against the 900
        # the runner actually reads, not only the 1800 default. Read the two
        # argparse defaults straight from the source, so raising either to buy
        # survive_night room reddens here rather than slipping through.
        import re
        src = (pathlib.Path(__file__).parent / "run_round_trip.py").read_text()
        for flag in ("--plan-timeout", "--close-timeout"):
            m = re.search(
                rf'ap\.add_argument\("{re.escape(flag)}", type=int, default=(\d+)\)',
                src)
            self.assertIsNotNone(m, f"{flag} not found in run_round_trip.py")
            self.assertEqual(int(m.group(1)), 900,
                             f"{flag} default moved off 900")

    def test_the_task_value_covers_the_derived_bound(self):
        bound = EW.night_span_ticks() / EW.DEFAULT_TICKS_PER_SECOND \
            + EW.SURVIVE_NIGHT_MARGIN_S
        self.assertGreaterEqual(EW.SURVIVE_NIGHT_WAIT_S, bound)
        # And strictly exceeds the night itself.
        self.assertGreater(EW.SURVIVE_NIGHT_WAIT_S,
                           EW.night_span_ticks() / EW.DEFAULT_TICKS_PER_SECOND)

    # ── the pod deadline is sized at CREATION from a tps FLOOR ──────────────
    #
    # 10-41Z review: the earlier fix mutated world.task_timeout_s in
    # _run_against_world, AFTER create_eval_world had already submitted the pod
    # with activeDeadlineSeconds baked from the old value. The property moved;
    # the running pod did not. At 10 tps the pod kept 2400 while the report
    # claimed `pod_deadline_raised_to: 3600`. These tests pin the fix: the
    # deadline is sized BEFORE creation from a floor, and the report quotes the
    # value actually baked, never a recomputed property.

    def test_the_task_timeout_is_sized_at_creation_from_the_floor(self):
        # The value create_eval_world is handed must already cover the night at
        # the FLOOR rate, so activeDeadlineSeconds is big enough at submit time.
        task_timeout = EW.survive_night_task_timeout_s()
        night_at_floor = EW.survive_night_wait_s(EW.TICKS_PER_SECOND_FLOOR)
        # pod_deadline_s = EVAL_BOOT_MARGIN_S + 2 * task_timeout_s; the 2x
        # covers the night running in plan and again in close.
        self.assertGreaterEqual(task_timeout, 2 * night_at_floor)

    def test_a_slower_server_than_the_floor_cannot_be_outlived(self):
        # The floor is the slowest rate we accept; below it the window outgrows
        # the deadline, which is exactly the case the runner must fail loudly
        # rather than silently reap mid-night. Assert the floor is derived from
        # the bound, not a bare literal: night_span/floor + margin.
        floor = EW.TICKS_PER_SECOND_FLOOR
        self.assertGreater(floor, 0)
        night_at_floor = (EW.night_span_ticks() / floor
                          + EW.SURVIVE_NIGHT_MARGIN_S)
        self.assertAlmostEqual(
            EW.survive_night_wait_s(floor), round(night_at_floor), places=0)

    def test_the_report_records_the_baked_deadline_not_a_property(self):
        # A world whose task_timeout_s is changed AFTER creation must still
        # report the deadline captured at bake time -- the whole point of the
        # fix. pod_deadline_baked_s is the captured value; pod_deadline_s is
        # the live property and must NOT be what the report trusts.
        world = EW.EvalWorld("baked", task_timeout_s=900)
        self.assertEqual(world.pod_deadline_baked_s,
                         EW.EVAL_BOOT_MARGIN_S + 2 * 900)
        # Simulate the running pod's value being captured, then the field
        # moving (the bug's shape). The baked record must not follow.
        baked = world.pod_deadline_baked_s
        world.task_timeout_s = 5000
        self.assertEqual(world.pod_deadline_baked_s, baked)
        self.assertNotEqual(world.pod_deadline_s, baked)


class DawnTailTest(unittest.TestCase):
    """The survive_night dawn tail: grade in the window, not at sunrise.

    KILLS:
      * dropping the tail (grading at the close daytime, the r15s1 shape) ->
        test_a_close_before_dawn_is_watched_into_the_window
      * not stopping on a death in the tail ->
        test_a_death_in_the_tail_ends_it
      * polling past the deadline instead of grading as today ->
        test_the_deadline_ends_the_tail
      * treating a stepped-over window as a bot failure ->
        test_a_stepped_over_window_is_a_harness_error
      * not recording the close daytime and that it waited ->
        test_the_record_names_the_close_and_the_wait
    """

    def _drive(self, daytimes, *, health=20.0, deadline_after=10,
               close_daytime=None, samples_until_deadline=True,
               ticks_until_wrap=None, tps=None):
        """Run read_night_readings over a scripted clock + RCON.

        `daytimes` is the sequence of daytime values the harness will read;
        the first is the close-time read and the rest are tail samples.
        """
        EW.reset_rcon_for_test() if hasattr(EW, "reset_rcon_for_test") else None
        replies = list(daytimes)
        reads = []

        def fake_rcon(world, cmds):
            self.assertEqual(cmds, ["time query daytime"])
            reads.append(replies[0])
            v = replies.pop(0) if len(replies) > 1 else replies[0]
            return [str(reads[-1])]

        clock = [0.0]

        def fake_sleep(_s):
            clock[0] += 1.0

        printed = []

        with mock.patch.object(EW, "rcon_commands", fake_rcon), \
                mock.patch.object(EW, "bot_status",
                                  lambda w: {"health": health}), \
                mock.patch("builtins.print",
                           lambda *a, **k: printed.append(" ".join(map(str, a)))):
            out = EW.read_night_readings(
                object(), "Evaluator", 13024,
                tail_until=deadline_after,
                tail_ticks_until_wrap=ticks_until_wrap, tps=tps,
                tail_poll_s=1.0,
                clock=lambda: clock[0], sleep=fake_sleep)
        return out, reads, printed

    def test_a_close_before_dawn_is_watched_into_the_window(self):
        # Close at 23015 (the r15s1 shape), then the clock wraps and dawn
        # arrives at 400.
        out, reads, printed = self._drive([23015, 23255, 400])
        self.assertTrue(out["waited"], "the harness must wait past a sunrise close")
        self.assertEqual(out["close_daytime"], 23015,
                         "the bot's close daytime must be recorded, not overwritten")
        self.assertEqual(out["end_daytime"], 400,
                         "the end grade must be taken INSIDE [0, DAWN_TICK)")
        self.assertEqual(out["deaths"], 0)
        self.assertTrue(out["tail_samples"], "each tail sample must be recorded")
        self.assertTrue(any("tail sample" in p for p in printed),
                        "each tail sample's daytime must be logged")

    def test_a_timed_out_close_still_watches_to_the_wrap(self):
        # THE TIMEOUT ROUTE. A close that TIMES OUT returns at the close
        # deadline, which round_trip sizes to night_wait_s -- the same instant
        # `tail_until` names -- so an unanchored tail expires on its first
        # check and grades the pre-dawn daytime: the r15s1 misgrade by the
        # other door. Anchored to the wrap, it samples through to dawn.
        #
        # tps=1 makes the 985 ticks from 23015 to the wrap ~985 s of scripted
        # clock, far past the 10 s deadline_after, so only the wrap anchor can
        # keep the tail alive.
        # deadline_after=0 means the close deadline is ALREADY spent -- the
        # state a timed-out close leaves behind. With the clock one second per
        # poll, an unanchored tail breaks on its first check at clock 1 >= 0
        # and grades 23015. tps=0.001 puts the wrap 985/0.001 = 985000 s away,
        # so only the wrap anchor can carry the tail through the wrap to 400.
        out, _, _ = self._drive([23015, 24500, 26000, 400],
                                deadline_after=0,
                                ticks_until_wrap=985, tps=0.001)
        self.assertTrue(out["waited"])
        self.assertEqual(out["close_daytime"], 23015)
        self.assertTrue(EW._in_morning_window(out["end_daytime"]),
                        f"a timed-out close must still be graded in the window, "
                        f"got {out['end_daytime']}")
        self.assertGreater(out["tail_sample_count"], 0,
                           "a tail entered at a spent deadline must still sample")

    def test_the_deadline_ends_the_tail(self):
        # The clock never reaches the window before the deadline: this must
        # NOT loop forever and must NOT raise -- it grades as today, a fail.
        out, _, _ = self._drive([23015, 23100, 23200, 23300], deadline_after=3)
        self.assertTrue(out["waited"])
        self.assertNotEqual(out["end_daytime"], 0)
        self.assertFalse(
            EW._in_morning_window(out["end_daytime"]),
            "a deadline-expired tail keeps the un-windowed daytime so "
            "survive_night_ok fails it, exactly as today")

    def test_a_close_past_the_wrap_is_graded_at_once_not_at_the_next_dawn(self):
        # THE r16s3 SHAPE. The bot closed at daytime 6068 -- the middle of the
        # DAY, before that night had even begun. Waiting for the next morning
        # window means waiting a whole day, through a night the goal was never
        # about, and grading on the FOLLOWING dawn: a bot that never survived
        # anything could pass. Measured on r16s3: closed 6068, watched to 17098.
        #
        # So no tail is entered at all. The close is the grade.
        out, reads, printed = self._drive([6068, 14000, 400],
                                         deadline_after=10)
        self.assertFalse(
            out["waited"],
            "a close at midday must not enter a tail: the next dawn is a "
            "different day's, and grading on it lets a bot pass on a night "
            "it never spent")
        self.assertEqual(out["end_daytime"], 6068,
                         "the grade is the close itself, not a later sample")
        self.assertEqual(len(reads), 1,
                         f"no tail sample may be taken, got {reads}")
        self.assertEqual(out["tail_sample_count"], 0)

    def test_a_close_at_or_past_dusk_still_gets_the_tail(self):
        # The guard must not overshoot: a close AFTER dusk is this night
        # heading into the dawn the tail exists to watch. Without this, a
        # "never wait" guard would pass the r16s3 test and silently disable
        # the whole tail for everyone.
        out, _, _ = self._drive([23015, 23255, 400])
        self.assertTrue(out["waited"],
                        "a close at or past dusk is exactly what the tail is for")
        self.assertTrue(EW._in_morning_window(out["end_daytime"]))

    def test_the_dusk_boundary_itself_gets_the_tail_and_is_inclusive(self):
        # THE BOUNDARY, not a proxy for it. The test above closes at 23015,
        # which is nowhere near dusk, so changing the guard's >= to > survived
        # every test in this class (reviewer, 49c614c). Dusk is precisely where
        # a survive_night close becomes plausible -- the mod's isNightOf turns
        # true at 13000 (BotPlayer.isNightOf; WorldTimeTest.dawnIsNotNight pins
        # 23000 as NOT night). A close exactly AT DUSK is night, so it must get
        # the tail; one tick earlier is still day, so it must not.
        at_dusk, _, _ = self._drive([WC.DUSK_TICK, 23000, 400])
        self.assertTrue(
            at_dusk["waited"],
            f"a close exactly at dusk ({WC.DUSK_TICK}) is night and must "
            f"get the tail; the guard is inclusive")
        self.assertTrue(EW._in_morning_window(at_dusk["end_daytime"]))

        before_dusk, _, _ = self._drive([WC.DUSK_TICK - 1, 23000, 400])
        self.assertFalse(
            before_dusk["waited"],
            f"one tick before dusk ({WC.DUSK_TICK - 1}) is still day, so "
            f"the next dawn is another night's and no tail may be entered")
        self.assertEqual(before_dusk["end_daytime"], WC.DUSK_TICK - 1)

    def test_a_death_in_the_tail_ends_it(self):
        out, _, _ = self._drive([23015, 23100, 23200], health=0.0,
                                deadline_after=100)
        self.assertEqual(out["deaths"], 1, "a death in the tail is a death")
        self.assertEqual(out["end_daytime"], 23100,
                         "the tail must stop at the death, not past it")

    def test_a_stepped_over_window_is_a_harness_error(self):
        # 23900 -> 1500: the clock wrapped and moved PAST DAWN_TICK without a
        # sample landing in [0, DAWN_TICK). (23900 -> 500 would have landed
        # inside the window, which is a success, not a miss.)
        with self.assertRaises(EW.WorldReadingError) as cm:
            self._drive([23015, 23900, 1500], deadline_after=100)
        self.assertIn("stepped over", str(cm.exception))
        self.assertIn("harness error", str(cm.exception))

    def test_a_wrap_landing_inside_the_window_is_a_pass_not_a_miss(self):
        # The positive control for the test above: the same wrap, but the
        # sample lands at 500, inside [0, DAWN_TICK).
        out, _, _ = self._drive([23015, 23900, 500], deadline_after=100)
        self.assertTrue(out["waited"])
        self.assertEqual(out["end_daytime"], 500)
        self.assertTrue(EW._in_morning_window(out["end_daytime"]))

    def test_the_record_names_the_close_and_the_wait(self):
        out, _, _ = self._drive([23015, 400])
        self.assertEqual(out["close_daytime"], 23015)
        self.assertTrue(out["waited"])
        self.assertEqual(out["tail_samples"][0], 23015)
