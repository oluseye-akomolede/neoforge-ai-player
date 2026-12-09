#!/usr/bin/env python3
"""Tests for openspec change dispatch-must-start (row B defects 1 + 2).

Defect 1: on TEST 11-13 a plan dispatched kind SEARCH_AND_STORE, which is not a
directive kind. The mod never started it and the orchestrator dispatched anyway.

Defect 2: the same plan closed 'complete' because its criterion was
"holdings 0/0" — true of a bot that did nothing. Criteria were evaluated
whatever dispatch returned.

Real `_step`; only the L3 call and the dispatch boundary are controlled. Each
test asserts the property the spec names, and the negative case is written so
it FAILS against the old code (see the mutation note on each test).

Loaded by path so it runs without psycopg2/uvicorn, like test_action_binding.

Run: (ulimit -v 4194304; cd agent && nice -n 19 python3 test_dispatch_must_start.py)
"""
from __future__ import annotations

import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import plan_orchestrator
import l3_planner
from plan_orchestrator import _dispatch_started
from plan_schema import Plan, Subtask

failures = 0


def check(label: str, cond: bool, detail: str = ""):
    global failures
    if cond:
        print(f"  PASS  {label}")
    else:
        failures += 1
        print(f"  FAIL  {label}" + (f" — {detail}" if detail else ""))


def _plan(criteria="", n=1):
    return Plan(
        task="store the ore", bot="scout",
        created_at="2026-11-13T00:00:00", status="executing",
        subtasks=[Subtask(id=i + 1, description=f"s{i+1}", criteria=criteria)
                  for i in range(n)],
        current_subtask_id=1,
    )


def _run_step(plan, directives, dispatch, criteria="", l2_flags=None):
    """Drive one real _step. Returns (cont, dispatched_kinds, subtask, ev).

    l2_flags: when set, `_L2_MCP_URL` is pointed at a mock and every repair
    call returns a rendered directive carrying these flags — so the flags are
    collected by _step's OWN repair pass, which is the path under test.
    """
    dispatched = []

    def fake_exec(**kw):
        return ([dict(d) for d in directives], "call-1")

    def fake_dispatch(d):
        dispatched.append(str(d.get("kind", "")).upper())
        return dispatch(d)

    sub = plan.subtasks[0]
    sub.criteria = criteria or sub.criteria
    patches = [
        mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec),
        mock.patch.object(plan_orchestrator.plan_store, "write"),
        mock.patch.object(plan_orchestrator.telemetry, "push"),
        mock.patch.object(plan_orchestrator, "evaluate_criteria",
                         return_value=(False, "mock", "not satisfied")),
    ]
    if l2_flags is not None:
        resp = mock.Mock(
            raise_for_status=mock.Mock(),
            json=mock.Mock(side_effect=lambda: {
                "rendered": {"directive": {"kind": "MINE", "target": "iron_ore"},
                             "flags": list(l2_flags)}}))
        patches += [
            mock.patch.object(plan_orchestrator, "_L2_MCP_URL", "http://l2"),
            mock.patch.object(plan_orchestrator.requests, "post", return_value=resp),
        ]
    ev = None
    for i, p in enumerate(patches):
        m = p.start()
        if i == 3:
            ev = m
    try:
        cont = plan_orchestrator._step(
            plan, sub, "m", fake_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    finally:
        for p in reversed(patches):
            p.stop()
    return cont, dispatched, sub, ev


# ── 1. Unknown kinds are not dispatched ─────────────────────────────────────

def test_invented_kind_is_not_dispatched():
    """The 11-13 shape: SEARCH_AND_STORE is not a known kind.

    Fails on the old code: it dispatched it (dispatched == ['SEARCH_AND_STORE'])
    and the attempt went on to evaluate criteria.
    """
    print("1a. invented kind is not dispatched (TEST 2026-11-13)")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "SEARCH_AND_STORE"}], lambda d: "COMPLETED SEARCH_AND_STORE {}")

    check("no directive reached the mod", dispatched == [], f"dispatched={dispatched}")
    check("attempt failed with unknown_kind:<KIND>",
          sub.error == "unknown_kind:SEARCH_AND_STORE", f"error={sub.error!r}")
    check("criteria were not evaluated", ev.call_count == 0, f"calls={ev.call_count}")
    check("attempt was consumed", sub.attempts == 1, f"attempts={sub.attempts}")
    check("plan not failed outright on attempt 1", cont is True, f"cont={cont}")


def test_skill_is_not_refused_by_the_gate():
    """SKILL is emitted by the planner itself (_collapse_to_skill, :951).

    It is in neither BINDABLE_KINDS nor l3_planner's raw-kind vocabulary, so
    the unknown-kind gate must exempt it explicitly. Fails on the unexempted
    gate: every collapsed subtask would fail unknown_kind:SKILL.
    """
    print("1d. a collapsed SKILL subtask still dispatches")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "SKILL", "extra": {"spec": "gather wood"}}],
        lambda d: "COMPLETED SKILL {}")

    check("SKILL reached the dispatch path", dispatched == ["SKILL"],
          f"dispatched={dispatched}")
    check("SKILL not failed as unknown_kind",
          "unknown_kind" not in (sub.error or ""), f"error={sub.error!r}")
    check("criteria were evaluated for a started SKILL", ev.call_count == 1,
          f"calls={ev.call_count}")


def test_skill_with_spec_reaches_refine():
    """An exempted SKILL must reach its own dispatch path, not just pass the gate.

    _step routes a SKILL carrying an inline spec through
    _dispatch_skill_with_refine (:664) rather than plain dispatch_fn. Passing
    the gate is not enough: the directive has to land there.
    """
    print("1f. SKILL with a spec reaches _dispatch_skill_with_refine")
    plan = _plan()
    seen = []

    def fake_refine(d, dispatch_fn, model, bot, cancel_event=None):
        seen.append((d.get("kind"), (d.get("extra") or {}).get("spec")))
        return "COMPLETED SKILL {}"

    with mock.patch.object(plan_orchestrator, "_dispatch_skill_with_refine",
                           side_effect=fake_refine):
        _run_step(plan, [{"kind": "SKILL", "extra": {"spec": "gather wood"}}],
                  lambda d: "COMPLETED SKILL {}")

    check("SKILL was routed to refine, not plain dispatch",
          seen == [("SKILL", "gather wood")], f"seen={seen}")


def test_skill_synthesis_is_still_refused():
    """The exemption is for SKILL only, not a general hole.

    Guards against over-reach in the other direction: SKILL passing must not
    let an invented kind through alongside it.
    """
    print("1e. SKILL exemption does not admit other kinds")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "SKILL", "extra": {"spec": "x"}},
               {"kind": "SEARCH_AND_STORE"}],
        lambda d: "COMPLETED {}")

    check("mix refused on the unknown kind", dispatched == [],
          f"dispatched={dispatched}")
    check("mix failed naming SEARCH_AND_STORE",
          sub.error == "unknown_kind:SEARCH_AND_STORE", f"error={sub.error!r}")


def test_alias_still_dispatches():
    """EQUIP -> EQUIP_ALL is alias resolution, not an unknown kind.

    Guards the fix against over-reach: a kind that becomes known through the
    alias table MUST still dispatch. Fails if BINDABLE_KINDS is consulted
    before alias resolution.
    """
    print("1b. EQUIP alias still dispatches")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "EQUIP"}], lambda d: "COMPLETED EQUIP_ALL armor")

    check("EQUIP dispatched as EQUIP_ALL", dispatched == ["EQUIP_ALL"], f"dispatched={dispatched}")
    check("no unknown_kind error", not (sub.error or "").startswith("unknown_kind"),
          f"error={sub.error!r}")


def test_known_kind_dispatches():
    print("1c. a known mod kind dispatches unchanged")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "MINE", "target": "iron_ore"}], lambda d: "COMPLETED MINE {}",
        criteria="")

    check("MINE dispatched", dispatched == ["MINE"], f"dispatched={dispatched}")


def test_l2mcp_flag_is_honoured():
    """l2-mcp flagged unknown_kind; it is reachable, so fail-open does NOT apply.

    Fails on the old code: the flag was logged and discarded, and the directive
    dispatched.
    """
    print("1d. l2-mcp unknown_kind flag is honoured")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "MINE", "target": "iron_ore"}],
        lambda d: "COMPLETED MINE {}",
        l2_flags=["unknown_kind:TELEPORT_TO_NEAREST_VILLAGE"])

    check("flagged directive was not dispatched", dispatched == [], f"dispatched={dispatched}")
    check("failed with the flagged kind",
          sub.error == "unknown_kind:TELEPORT_TO_NEAREST_VILLAGE", f"error={sub.error!r}")


# ── 2. A subtask passes only if its dispatch started ────────────────────────

def test_never_started_cannot_satisfy_a_true_criterion():
    """The exact 11-13 completion: criterion true, nothing started.

    Fails on the old code: evaluate_criteria ran, saw holdings 0/0, and marked
    the subtask satisfied.
    """
    print("2a. never-started dispatch cannot satisfy 'holdings 0/0'")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "STORE_ALL"}],
        lambda d: "FAILED STORE_ALL directive_never_started",
        criteria="holdings 0/0 of minecraft:items")

    check("the directive WAS sent (so this is a start problem, not a kind one)",
          dispatched == ["STORE_ALL"], f"dispatched={dispatched}")
    check("criteria were not consulted", ev.call_count == 0, f"calls={ev.call_count}")
    check("subtask is not complete", sub.status != "complete", f"status={sub.status}")
    check("attempt failed with the dispatch reason",
          "directive_never_started" in (sub.error or ""), f"error={sub.error!r}")
    check("plan is not complete", plan.status != "complete", f"status={plan.status}")


def test_one_started_directive_still_evaluates_criteria():
    """The spec's second scenario: start beats a sibling's failure."""
    print("2b. one directive started -> criteria still evaluated")
    plan = _plan()
    results = iter(["FAILED MINE directive_never_started",
                    "COMPLETED GOTO {}"])
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "MINE", "target": "iron_ore"}, {"kind": "GOTO"}],
        lambda d: next(results), criteria="")

    check("both directives dispatched", len(dispatched) == 2, f"dispatched={dispatched}")
    check("criteria WERE evaluated", ev.call_count == 1, f"calls={ev.call_count}")
    check("no never-started failure recorded",
          "directive_never_started" not in (sub.error or ""), f"error={sub.error!r}")


def test_zero_directive_attempt_is_unchanged():
    """An empty attempt has nothing to start; behaviour must not change."""
    print("2c. zero-directive attempt unchanged")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(plan, [], lambda d: "", criteria="")

    check("nothing dispatched", dispatched == [], f"dispatched={dispatched}")
    check("criteria still evaluated", ev.call_count == 1, f"calls={ev.call_count}")


def test_started_but_failed_still_evaluates():
    """A directive that started and failed is a start: criteria decide."""
    print("2d. started-then-failed directive is not 'never started'")
    plan = _plan()
    cont, dispatched, sub, ev = _run_step(
        plan, [{"kind": "MINE", "target": "iron_ore"}],
        lambda d: "FAILED MINE directive_timeout after 5m", criteria="")

    check("criteria evaluated", ev.call_count == 1, f"calls={ev.call_count}")


def test_every_not_started_shape_is_refused():
    """One check per not-started shape named by the spec and task 2.1.

    The first gate only recognised `directive_never_started`. But agent.py
    returns three more strings BEFORE anything runs:

        agent.py:1065  f"FAILED dispatch_error {e}"     mod call raised
        agent.py:934   f"FAILED bad_directive {...}"    directive unparseable
        agent.py:959    "FAILED ASK_PLAYER no question given"
        plan_orchestrator.py:665  f"DISPATCH_ERROR: {e}"  dispatch_fn raised

    Each is a directive handed to nothing that came back. Under the old gate
    every one counted as a start, criteria were evaluated, and "holdings 0/0"
    could still mark the subtask complete - the 11-13 shape through another
    door. The last check pins the other side: a timeout DID start.
    """
    print("2e. every not-started shape is refused; a timeout is still a start")
    shapes = [
        ("FAILED STORE_ALL directive_never_started", False, "never appeared on mod"),
        ("FAILED STORE_ALL dispatch_error Connection refused", False, "mod call raised"),
        ("FAILED ASK_PLAYER bad_directive {'kind': 'ASK_PLAYER'}", False, "unparseable"),
        ("FAILED ASK_PLAYER no question given", False, "refused pre-dispatch"),
        ("DISPATCH_ERROR: Connection refused", False, "dispatch_fn raised"),
        ("FAILED MINE directive_timeout after 5m", True, "ran then failed"),
        ("COMPLETED GOTO {}", True, "ran"),
    ]
    for text, should_start, why in shapes:
        got = _dispatch_started(text)
        check(f"{'started' if should_start else 'NOT started'}: {why}",
              got is should_start, f"{text!r} -> {got}")

    # And end to end: a raised mod call must not let criteria pass the attempt.
    plan = _plan()
    _, dispatched, sub, ev = _run_step(
        plan, [{"kind": "STORE_ALL"}],
        lambda d: "FAILED STORE_ALL dispatch_error Connection refused",
        criteria="holdings 0/0 of minecraft:items")
    check("dispatch_error directive WAS sent", dispatched == ["STORE_ALL"],
          f"dispatched={dispatched}")
    check("dispatch_error: criteria not consulted", ev.call_count == 0,
          f"calls={ev.call_count}")
    check("dispatch_error: subtask not complete", sub.status != "complete",
          f"status={sub.status}")

    # And the genuine raise: a dispatch_fn that throws, so plan_orchestrator.py:663-665
    # (the except that builds DISPATCH_ERROR) is actually executed. The case above
    # only classifies a pre-formed string and would survive that except being gutted.
    def _boom(d):
        raise ConnectionRefusedError("Connection refused")

    _, dispatched, sub, ev = _run_step(
        _plan(), [{"kind": "STORE_ALL"}], _boom,
        criteria="holdings 0/0 of minecraft:items")
    check("raise: directive WAS sent", dispatched == ["STORE_ALL"],
          f"dispatched={dispatched}")
    check("raise: criteria not consulted", ev.call_count == 0,
          f"calls={ev.call_count}")
    check("raise: subtask not complete", sub.status != "complete",
          f"status={sub.status}")
    check("raise: error names DISPATCH_ERROR", "DISPATCH_ERROR" in (sub.error or ""),
          f"error={sub.error!r}")


def test_skill_exemption_is_exact_equality_not_prefix():
    """A name that merely STARTS WITH "SKILL" must not ride the exemption.

    This is the shape a prefix-match regression takes, and a bare invented kind
    (SEARCH_AND_STORE) cannot tell the two apart -- it is refused either way.
    1e therefore passes a prefix hole; this test does not. Verified against a
    real startswith('SKILL') mutant: 0 of the checks below survive it.

    SKILLETY is the second near-miss on that edge: a name that begins with
    SKILL but not with SKILL followed by a separator, so an exemption written
    as `startswith("SKILL_")` would still miss it.

    XSKILL / EVIL_SKILL pin the OTHER edge. Without them the test pins the left
    edge only, and an exemption written as `endswith("SKILL")` or
    `"SKILL" in kind` stays green while XSKILL dispatches and criteria are
    evaluated -- the same 11-13 shape from the far end of the string. Together
    the two families are what makes this a test of equality: no single-sided
    match satisfies both.
    """
    print("1g. SKILL exemption is exact equality, not prefix/suffix/substring")
    for name in ("SKILL_X", "SKILLETY", "XSKILL", "EVIL_SKILL"):
        # Directive side.
        _, dispatched, sub, ev = _run_step(
            _plan(), [{"kind": name}], lambda d: "COMPLETED %s {}" % name,
            criteria="holdings 0/0 of minecraft:items")
        check("%s: not dispatched" % name, dispatched == [],
              f"dispatched={dispatched}")
        check("%s: refused as unknown_kind" % name,
              (sub.error or "").startswith("unknown_kind:"), f"error={sub.error!r}")
        check("%s: criteria not consulted" % name, ev.call_count == 0,
              f"calls={ev.call_count}")

        # Flag side: the directive itself is a valid MINE, so only the flagged
        # near-miss kind can trigger the refusal.
        _, dispatched, sub, ev = _run_step(
            _plan(), [{"kind": "MINE", "target": "iron_ore"}],
            lambda d: "COMPLETED MINE {}",
            criteria="holdings 0/0 of minecraft:items",
            l2_flags=["unknown_kind:%s" % name])
        check("%s flagged: not dispatched" % name, dispatched == [],
              f"dispatched={dispatched}")
        check("%s flagged: refused as unknown_kind" % name,
              (sub.error or "").startswith("unknown_kind:"), f"error={sub.error!r}")


def _run_idle_step(description, n=2, current=2):
    """Drive one real _step for an IDLE-only subtask.

    `current` selects which subtask is under test (so a 2-subtask plan can put
    the announce step at 2). Returns (cont, dispatched, sub, chat_calls, ev).
    api.chat is mocked (the real chat path's leaf) so the test asserts _step
    CALLS it, without a network.
    """
    plan = Plan(
        task="mine 16 stone and tell me when you have it", bot="scout",
        created_at="2026-12-01T00:00:00", status="executing",
        subtasks=[
            Subtask(id=1, description="Mine 16 stone blocks.", criteria="x",
                    status="complete"),
            Subtask(id=2, description=description, criteria="inventory has 16"),
        ][:n],
        current_subtask_id=current,
    )
    dispatched = []
    chat_calls = []

    def fake_exec(**kw):
        return ([{"kind": "IDLE"}], "call-1")

    def fake_dispatch(d):
        dispatched.append(str(d.get("kind", "")).upper())
        return f"COMPLETED {d.get('kind')}"

    def fake_chat(bot, msg):
        chat_calls.append((bot, msg))

    sub = plan.subtasks[current - 1]
    patches = [
        mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec),
        mock.patch.object(plan_orchestrator.plan_store, "write"),
        mock.patch.object(plan_orchestrator.telemetry, "push"),
        mock.patch.object(plan_orchestrator, "evaluate_criteria",
                         return_value=(False, "mock", "not satisfied")),
        mock.patch.object(plan_orchestrator.api, "chat", side_effect=fake_chat),
    ]
    ev = None
    for i, p in enumerate(patches):
        m = p.start()
        if i == 3:
            ev = m
    try:
        cont = plan_orchestrator._step(
            plan, sub, "m", fake_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    finally:
        for p in reversed(patches):
            p.stop()
    return cont, dispatched, sub, chat_calls, ev


def test_idle_only_step_completes_without_dispatch():
    """An IDLE-only step completes at once; the IDLE is never dispatched.

    Fails on the OLD code: it dispatched IDLE to the mod, which IdleBehavior
    never finishes, so the step blocked to the directive timeout. Here the
    dispatch list must be empty and the subtask complete.
    """
    print("4a. an IDLE-only step completes without dispatching")
    cont, dispatched, sub, chat, ev = _run_idle_step(
        "Report the result in chat.")

    check("IDLE was NOT dispatched to the mod", dispatched == [],
          f"dispatched={dispatched}")
    check("subtask completed at once", sub.status == "complete",
          f"status={sub.status}")
    check("criteria were not evaluated (nothing to measure)", ev.call_count == 0,
          f"calls={ev.call_count}")
    check("plan continues", cont is True, f"cont={cont}")


def test_idle_only_announce_step_says_it_in_chat():
    """An IDLE step whose text says announce/report/tell is announced.

    Fails on the OLD code, which dispatched IDLE and never spoke, so the
    'tell me when you have it' order was never actually answered.
    """
    print("4b. an IDLE announce step says it in the existing chat path")
    cont, dispatched, sub, chat, ev = _run_idle_step(
        "Announce completion in chat.")

    check("the bot said the announcement", len(chat) == 1, f"chat={chat}")
    check("chat used the bot's name", chat and chat[0][0] == "scout",
          f"chat={chat}")
    check("the announcement carries the step's text",
          chat and "Announce completion" in chat[0][1], f"chat={chat}")
    check("still no IDLE dispatch", dispatched == [], f"dispatched={dispatched}")


def test_idle_only_non_announce_step_says_nothing():
    """An IDLE step that does NOT ask to say anything closes silently.

    Guards the verb gate: a stray word must not turn every IDLE step into chat
    spam. This is the negative half of the announce rule.
    """
    print("4c. an IDLE step with no announce verb says nothing")
    cont, dispatched, sub, chat, ev = _run_idle_step(
        "Wait here quietly.")

    check("no chat was sent", chat == [], f"chat={chat}")
    check("subtask still completed at once", sub.status == "complete",
          f"status={sub.status}")
    check("no IDLE dispatch", dispatched == [], f"dispatched={dispatched}")


# ── 5. A trailing stand-by step closes once the plan's work is done ─────────
# 2026-12 smelt_iron: subtask 1 held 3/3 ingots (True), then a trailing
# subtask 2 looped to the trial deadline in two shapes — a CHAT say-step the
# gate refused, and a dispatch that returned a FAILED string without starting.
# The rule must close the trailing step, and must NOT close real work.

def _run_trailing_step(trailing_directives, trailing_dispatch,
                       earlier_status="complete", n=2, criteria_met=False):
    """Drive one real _step for subtask 2 of a 2-subtask plan.

    Subtask 1's status is `earlier_status` (the plan's real work). Returns
    (cont, dispatched, sub, chat_calls, ev, earlier_status_after).
    """
    plan = Plan(
        task="smelt 3 iron and tell me when it is ready", bot="scout",
        created_at="2026-12-08T00:00:00", status="executing",
        subtasks=[
            Subtask(id=1, description="Smelt 3 iron ingots.", criteria="holdings 3/3",
                    status=earlier_status),
            Subtask(id=2, description="Tell the player the ingots are ready.",
                    criteria="the player has been told"),
        ][:n],
        current_subtask_id=n,
    )
    dispatched = []
    chat_calls = []

    def fake_exec(**kw):
        return ([dict(d) for d in trailing_directives], "call-2")

    def fake_dispatch(d):
        dispatched.append(str(d.get("kind", "")).upper())
        return trailing_dispatch(d)

    def fake_chat(bot, msg):
        chat_calls.append((bot, msg))

    sub = plan.subtasks[n - 1]
    patches = [
        mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec),
        mock.patch.object(plan_orchestrator.plan_store, "write"),
        mock.patch.object(plan_orchestrator.telemetry, "push"),
        mock.patch.object(plan_orchestrator, "evaluate_criteria",
                         return_value=(criteria_met, "world_state",
                                       "holdings 16/16" if criteria_met
                                       else "last directive result contained failure token")),
        mock.patch.object(plan_orchestrator.api, "chat", side_effect=fake_chat),
    ]
    ev = None
    for i, p in enumerate(patches):
        m = p.start()
        if i == 3:
            ev = m
    try:
        cont = plan_orchestrator._step(
            plan, sub, "m", fake_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    finally:
        for p in reversed(patches):
            p.stop()
    return cont, dispatched, sub, chat_calls, ev, plan.subtasks[0].status


def test_trailing_unknown_kind_closes_when_work_is_done():
    """A1: a CHAT say-step closes instead of looping to the deadline.

    Fails on the OLD code (smelt_iron r4q2): CHAT is in neither kind
    vocabulary, so the gate refused it, bumped attempts and replanned, x3.
    Here subtask 2 must complete and the plan must continue.
    """
    print("5a. a trailing unknown-kind say-step closes when earlier work is done")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [{"kind": "CHAT", "target": "the ingots are ready"}], lambda d: "COMPLETED")

    check("no CHAT dispatched", dispatched == [], f"dispatched={dispatched}")
    check("subtask 2 completed at once", sub.status == "complete",
          f"status={sub.status}")
    check("no failure recorded", not (sub.error or "").startswith("unknown_kind"),
          f"error={sub.error!r}")
    check("no attempt burned", sub.attempts == 0, f"attempts={sub.attempts}")
    check("criteria were not consulted", ev.call_count == 0, f"calls={ev.call_count}")
    check("the say-step was announced", len(chat) == 1, f"chat={chat}")
    check("plan continues", cont is True, f"cont={cont}")


def test_trailing_unknown_kind_does_not_close_unmet_work():
    """The control: unknown kind on the WORK step still fails honestly.

    With subtask 1 not complete, the trailing-step rule must not fire: the
    unknown kind keeps its attempt-and-retry behaviour, so `attempts` climbs
    and the step does not complete.
    """
    print("5b. an unknown kind on unmet work is NOT closed")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [{"kind": "CHAT", "target": "x"}], lambda d: "COMPLETED",
        earlier_status="pending")

    check("no CHAT dispatched", dispatched == [], f"dispatched={dispatched}")
    check("subtask did NOT complete", sub.status != "complete",
          f"status={sub.status}")
    check("an attempt was counted", sub.attempts == 1, f"attempts={sub.attempts}")
    check("the failure is named honestly",
          (sub.error or "").startswith("unknown_kind"), f"error={sub.error!r}")


def test_trailing_work_that_never_started_does_not_close():
    """A2, the lead's mutant: real work that never started is NOT a success.

    'Earlier steps are done' is not 'this step has nothing to do'. A trailing
    MINE that failed to start is work the plan asked for; closing it as
    complete would make the grader lie (2026-12 lead review of 7ff54e2). It
    must fail honestly — attempts climb, the step does not complete.
    """
    print("5c. a trailing MINE that never started is NOT closed as complete")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [{"kind": "MINE", "target": "stone", "count": 16}],
        lambda d: "FAILED dispatch_error: mod not reachable")

    check("the directive was attempted", dispatched == ["MINE"],
          f"dispatched={dispatched}")
    check("subtask did NOT complete", sub.status != "complete",
          f"status={sub.status}")
    check("an attempt was counted", sub.attempts == 1, f"attempts={sub.attempts}")
    check("the failure is named", "dispatch_error" in (sub.error or ""),
          f"error={sub.error!r}")


def test_trailing_work_that_never_started_closes_when_its_own_criteria_hold():
    """The second close reason: the step's own criteria already evaluate True.

    A trailing step may also close if what it asked for is observably done.
    Here the dispatch never started, but the step's criteria pass, so there is
    nothing left to do and the step closes instead of failing.
    """
    print("5c3. a never-started work step closes when its own criteria are met")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [{"kind": "MINE", "target": "stone", "count": 16}],
        lambda d: "FAILED dispatch_error: mod not reachable",
        criteria_met=True)

    check("the directive was attempted", dispatched == ["MINE"],
          f"dispatched={dispatched}")
    check("subtask 2 completed", sub.status == "complete", f"status={sub.status}")
    check("criteria WERE consulted", ev.call_count == 1, f"calls={ev.call_count}")
    check("no attempt burned", sub.attempts == 0, f"attempts={sub.attempts}")


def test_trailing_dispatch_failure_does_not_close_unmet_work():
    """The control: a never-started dispatch on the WORK step still fails."""
    print("5d. a never-started dispatch on unmet work is NOT closed")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [{"kind": "SKILL", "target": "mine_and_smelt"}],
        lambda d: "FAILED dispatch_error: mod not reachable",
        earlier_status="pending")

    check("subtask did NOT complete", sub.status != "complete",
          f"status={sub.status}")
    check("an attempt was counted", sub.attempts == 1, f"attempts={sub.attempts}")
    check("the failure is named", "dispatch_error" in (sub.error or ""),
          f"error={sub.error!r}")


def test_no_directives_trailing_step_closes_when_work_is_done():
    """A trailing step L3 returned nothing for closes when work is done."""
    print("5e. a trailing step with no directives closes when earlier work is done")
    cont, dispatched, sub, chat, ev, earlier = _run_trailing_step(
        [], lambda d: "COMPLETED")

    check("nothing dispatched", dispatched == [], f"dispatched={dispatched}")
    check("subtask 2 completed", sub.status == "complete", f"status={sub.status}")
    check("criteria not consulted", ev.call_count == 0, f"calls={ev.call_count}")


def test_a_real_work_step_still_evaluates_after_a_closed_trailer():
    """The close must not swallow a later real step: subtask 1 work still runs."""
    print("5f. a real first step still dispatches and evaluates")
    plan = Plan(
        task="smelt 3 iron and tell me when it is ready", bot="scout",
        created_at="2026-12-08T00:00:00", status="executing",
        subtasks=[
            Subtask(id=1, description="Smelt 3 iron ingots.", criteria="holdings 3/3"),
            Subtask(id=2, description="Tell the player the ingots are ready.",
                    criteria="told"),
        ],
        current_subtask_id=1,
    )
    dispatched = []

    def fake_exec(**kw):
        return ([{"kind": "SKILL", "target": "mine_and_smelt"}], "call-1")

    def fake_dispatch(d):
        dispatched.append(str(d.get("kind", "")).upper())
        return "COMPLETED SKILL {}"

    sub = plan.subtasks[0]
    patches = [
        mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec),
        mock.patch.object(plan_orchestrator.plan_store, "write"),
        mock.patch.object(plan_orchestrator.telemetry, "push"),
        mock.patch.object(plan_orchestrator, "evaluate_criteria",
                         return_value=(True, "world_state", "holdings 3/3")),
        mock.patch.object(plan_orchestrator.api, "chat"),
    ]
    for p in patches:
        p.start()
    try:
        cont = plan_orchestrator._step(
            plan, sub, "m", fake_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    finally:
        for p in reversed(patches):
            p.stop()

    check("the work dispatched", dispatched == ["SKILL"], f"dispatched={dispatched}")
    check("subtask 1 completed on its criteria, not by closing",
          sub.status == "complete", f"status={sub.status}")
    check("plan continues", cont is True, f"cont={cont}")

# ── 8. Unrequested dimension travel (spec forbid-unrequested-dimension-travel)

MAIN = "minecraft:overworld"
NETHER = "minecraft:the_nether"


def _run_step_in_dim(plan, directives, dispatch, dim, criteria=""):
    """_run_step with the bot's dimension pinned, so the guard path is real.

    evaluate_criteria is NOT mocked here: the criteria-side guard is part of
    what is under test.
    """
    with mock.patch.object(plan_orchestrator, "_current_dimension",
                           return_value=dim), \
         mock.patch.object(l3_planner, "call_exec",
                           side_effect=lambda **kw: ([dict(d) for d in directives], "c")), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria",
                           return_value=(True, "mock", "would pass if allowed")):
        dispatched = []
        sub = plan.subtasks[0]
        if criteria:
            sub.criteria = criteria
        cont = plan_orchestrator._step(
            plan, sub, "m", lambda d: (dispatched.append(str(d.get("kind","")).upper())
                                       or dispatch(d)),
            lambda: "world", dim_list=[], cancel_event=None)
    return cont, dispatched, sub


def test_unrequested_nether_teleport_never_dispatches():
    """2026-12 build_hut: a TELEPORT to the Nether on a hut order must not run.
    KILLS: dispatching every TELEPORT before the fix.
    """
    print("\n8a. an unrequested cross-dimension TELEPORT is not dispatched")
    plan = _plan(criteria="hut built", n=1)
    tele = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
            "extra": {"dimension": NETHER}}
    mine = {"kind": "MINE", "target": "minecraft:quartz", "count": 10}
    cont, dispatched, sub = _run_step_in_dim(
        plan, [tele, mine], lambda d: f"FAILED {d.get('kind')}", MAIN)
    check("no TELEPORT was dispatched", "TELEPORT" not in dispatched,
          f"dispatched={dispatched}")
    check("the rest of the step still dispatched", "MINE" in dispatched,
          f"dispatched={dispatched}")
    check("plan continues", cont is True, f"cont={cont}")


def test_requested_nether_teleport_still_dispatches():
    """The rule is unrequested travel, not travel. KILLS: dropping all TELEPORTs."""
    print("\n8b. a TELEPORT the order asks for still dispatches")
    plan = _plan(criteria="in the nether", n=1)
    plan.task = "go to the nether and mine glowstone"
    tele = {"kind": "TELEPORT", "x": 0, "y": 70, "z": 0,
            "extra": {"dimension": NETHER}}
    cont, dispatched, sub = _run_step_in_dim(plan, [tele],
                                             lambda d: "COMPLETED TELEPORT", MAIN)
    check("the TELEPORT was dispatched", "TELEPORT" in dispatched,
          f"dispatched={dispatched}")


def test_nether_grounded_step_is_not_dispatched_in_overworld():
    """The pre-dispatch guard. KILLS: dispatching a foreign-grounded step
    (the 618 s loop). evaluate_criteria is patched to raise, so a test that
    let dispatch happen cannot pass by failing later on the criteria side.
    """
    print("\n8c. a Nether-grounded step is refused in the overworld")
    plan = _plan(criteria="block at (0,124,0) is minecraft:air", n=1)
    plan.task = "Build a 5x5 hut"
    plan.dim = None
    build = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             "extra": {"operation": "clear"},
             plan_orchestrator._GROUNDED_DIM_KEY: NETHER}
    dispatched = []
    with mock.patch.object(plan_orchestrator, "_current_dimension",
                           return_value=MAIN), \
         mock.patch.object(l3_planner, "call_exec",
                           side_effect=lambda **kw: ([dict(build)], "c")), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria",
                           side_effect=AssertionError("criteria consulted")):
        sub = plan.subtasks[0]
        po = plan_orchestrator
        orig = po._dimension_mismatch
        cont = po._step(plan, sub, "m",
                        lambda d: dispatched.append(d.get("kind")) or "COMPLETED",
                        lambda: "world", dim_list=[], cancel_event=None)
    check("no directive was dispatched", dispatched == [], f"dispatched={dispatched}")
    check("the failure names both dimensions",
          sub.error is not None and NETHER in sub.error and MAIN in sub.error,
          f"error={sub.error}")
    check("the attempt was recorded, not swallowed", sub.attempts == 1,
          f"attempts={sub.attempts}")


def test_grounding_is_recorded_and_never_rewritten():
    """The record is what the guards compare against: it must be written on the
    directive that is dispatched, and a later pass must not overwrite it.
    KILLS: recording nothing (both guards then silently never fire).
    """
    print("\n8f. the grounded dimension is recorded on the dispatched directive")
    seen = []
    plan = _plan(criteria="block at (0,120,0) is minecraft:air", n=1)
    build = {"kind": "BUILD", "x": 0, "y": 118, "z": 0}
    with mock.patch.object(plan_orchestrator, "_current_dimension",
                           return_value=MAIN), \
         mock.patch.object(l3_planner, "call_exec",
                           side_effect=lambda **kw: ([dict(build)], "c")), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria",
                           return_value=(False, "m", "x")):
        sub = plan.subtasks[0]
        plan_orchestrator._step(
            plan, sub, "m",
            lambda d: (seen.append(dict(d)) or "COMPLETED BUILD"),
            lambda: "world", dim_list=[], cancel_event=None)
    check("one BUILD was dispatched", len(seen) == 1, f"seen={seen}")
    check("its grounding record is the bot's dimension",
          bool(seen) and seen[0].get(plan_orchestrator._GROUNDED_DIM_KEY) == MAIN,
          f"seen={seen}")
    # A second pass must not rewrite an existing record.
    d = {plan_orchestrator._GROUNDED_DIM_KEY: NETHER}
    plan_orchestrator._record_grounding([d], MAIN)
    check("an existing record is not rewritten", d[plan_orchestrator._GROUNDED_DIM_KEY] == NETHER,
          f"d={d}")


def test_same_dimension_grounded_step_dispatches():
    """KILLS: the guard firing on every grounded step."""
    print("\n8d. a same-dimension grounded step dispatches as before")
    plan = _plan(criteria="block at (0,120,0) is minecraft:air", n=1)
    build = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: MAIN}
    cont, dispatched, sub = _run_step_in_dim(
        plan, [build], lambda d: "COMPLETED BUILD", MAIN)
    check("the BUILD was dispatched", "BUILD" in dispatched,
          f"dispatched={dispatched}")


def test_criteria_not_evaluated_after_travel_out_of_dimension():
    """The post-dispatch guard. Dispatch happens in the grounded dimension, then
    the bot travels during the step; criteria must NOT be judged there.
    The FIRST dimension read is pinned to overworld and the SECOND to the
    Nether: that is the ordering the code has (grounding at :784, eval at :1036).
    KILLS: evaluating criteria in a dimension the coordinates do not describe.
    """
    print("\n8e. criteria are not judged after the bot left the grounded dimension")
    plan = _plan(criteria="block at (0,124,0) is minecraft:air", n=1)
    plan.task = "Build a 5x5 hut"
    build = {"kind": "BUILD", "x": 0, "y": 118, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: MAIN}
    reads = []
    def dims(bot):
        reads.append(dbot := bot)
        return MAIN if len(reads) == 1 else NETHER
    dispatched = []
    with mock.patch.object(plan_orchestrator, "_current_dimension",
                           side_effect=dims), \
         mock.patch.object(l3_planner, "call_exec",
                           side_effect=lambda **kw: ([dict(build)], "c")), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria",
                           side_effect=AssertionError("criteria consulted")) as ev:
        sub = plan.subtasks[0]
        try:
            cont = plan_orchestrator._step(
                plan, sub, "m",
                lambda d: dispatched.append(d.get("kind")) or "COMPLETED",
                lambda: "world", dim_list=[], cancel_event=None)
        except AssertionError as e:
            check("criteria were not consulted after the bot travelled", False, str(e))
            return
    check("the step WAS dispatched in its own dimension", dispatched == ["BUILD"],
          f"dispatched={dispatched} reads={len(reads)}")
    check("the dimension was read twice (before dispatch, before eval)",
          len(reads) == 2, f"reads={len(reads)}")
    check("evaluate_criteria was not called", not ev.called,
          f"called={ev.call_count}")
    check("the step failed on the dimension",
          sub.error is not None and "dimension_mismatch" in sub.error,
          f"error={sub.error}")
    check("plan continues", cont is True, f"cont={cont}")


def test_after_a_named_dimension_trip_non_coordinate_steps_still_run():
    """Reviewer finding 1 at dea6bda: the guard was broader than the spec.
    An order that NAMES the nether keeps its TELEPORT (correct), but every
    later non-coordinate step was then refused across the dimension change,
    consuming an attempt each time until the plan burned out. That is the path
    this change exists to allow.
    KILLS: _dimension_mismatch refusing a non-coordinate directive.
    """
    print("\n8g. after a NAMED trip, non-coordinate steps are not refused")
    plan = _plan(criteria="ore is stored", n=1)
    plan.task = "go to the nether and store the ore in a chest"
    store = {"kind": "STORE_ALL", "extra": {"container": "chest"}}
    # NOT pre-stamped: the record is produced by the real _step, which is the
    # behaviour under test. A pre-stamped fixture would agree with either code.
    dispatched_seen = []

    def _dispatch(d):
        dispatched_seen.append(dict(d))
        return "COMPLETED STORE_ALL"

    with mock.patch.object(plan_orchestrator, "_current_dimension",
                           return_value=NETHER), \
         mock.patch.object(l3_planner, "call_exec",
                           side_effect=lambda **kw: ([dict(store)], "c")), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria",
                           return_value=(True, "m", "done")):
        sub = plan.subtasks[0]
        cont = plan_orchestrator._step(
            plan, sub, "m", _dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    dispatched = [str(d.get("kind", "")).upper() for d in dispatched_seen]
    check("the STORE_ALL was not stamped with a grounding dimension",
          not any(plan_orchestrator._GROUNDED_DIM_KEY in d
                  for d in dispatched_seen), f"seen={dispatched_seen}")
    check("_is_coordinate_directive(STORE_ALL) is False",
          not plan_orchestrator._is_coordinate_directive(store), "")
    check("the STORE_ALL was dispatched", dispatched == ["STORE_ALL"],
          f"dispatched={dispatched}")
    check("it was not refused on the dimension", sub.error is None,
          f"error={sub.error}")
    check("no attempt was consumed by a refusal", sub.attempts == 0,
          f"attempts={sub.attempts}")


def test_a_stale_stamp_on_a_non_coordinate_step_does_not_refuse_it():
    """Reviewer finding 1's second half: the record is never rewritten, so a
    plan persisted BEFORE this fix can carry a stale stamp on a non-coordinate
    step. The guard must ignore it, not refuse and consume an attempt.
    KILLS: _dimension_mismatch checking every directive.
    """
    print("\n8i. a stale grounding stamp on a non-coordinate step is ignored")
    plan = _plan(criteria="ore is stored", n=1)
    plan.task = "go to the nether and store the ore in a chest"
    store = {"kind": "STORE_ALL", "extra": {"container": "chest"},
             plan_orchestrator._GROUNDED_DIM_KEY: NETHER}
    cont, dispatched, sub = _run_step_in_dim(
        plan, [store], lambda d: "COMPLETED STORE_ALL", MAIN)
    check("the STORE_ALL was dispatched in the overworld",
          dispatched == ["STORE_ALL"], f"dispatched={dispatched}")
    check("the stale stamp caused no refusal", sub.error is None,
          f"error={sub.error}")
    check("no attempt was consumed", sub.attempts == 0, f"attempts={sub.attempts}")
    # And a coordinate step with the same stale stamp IS still refused.
    coord = {"kind": "BUILD", "x": 0, "y": 70, "z": 0,
             plan_orchestrator._GROUNDED_DIM_KEY: NETHER}
    plan2 = _plan(criteria="hut", n=1)
    _c, disp2, sub2 = _run_step_in_dim(plan2, [coord], lambda d: "COMPLETED", MAIN)
    check("a coordinate step with a stale stamp is still refused",
          disp2 == [] and sub2.error and "dimension_mismatch" in sub2.error,
          f"dispatched={disp2} error={sub2.error}")


def test_coordinate_steps_are_still_refused_across_dimensions():
    """The narrowing must not be a loosening: coordinate steps stay guarded.
    KILLS: gating on the wrong predicate.
    """
    print("\n8h. coordinate steps stay guarded across dimensions")
    for d, want in (
        ({"kind": "BUILD", "x": 0, "y": 70, "z": 0}, True),
        ({"kind": "CLEAR", "x1": 0, "y1": 70, "z1": 0}, True),
        ({"kind": "MINE", "target": "iron_ore"}, False),
        ({"kind": "MINE", "target": "iron_ore", "x": 1}, True),
        ({"kind": "GOTO", "x": 1, "y": 70, "z": 1}, True),
        ({"kind": "GOTO", "target": "home"}, False),
        ({"kind": "COMBAT", "target": "zombie"}, False),
        ({"kind": "SEND_ITEM", "target": "chat"}, False),
        ({"kind": "CHAT", "text": "hi"}, False),
    ):
        got = plan_orchestrator._is_coordinate_directive(d)
        check(f"{d.get('kind')} {sorted(set(d) & {'x','x1','target'})} -> {want}",
              got is want, f"got={got}")


# ── 9. A trailing IDLE after real work (2026-12-09 mine_stone r5q1/r5q5) ────

def _run_mixed_step(directives, dispatch_results, criteria_true):
    """Drive one real _step whose L3 reply mixes work and IDLE."""
    dispatched = []
    results = list(dispatch_results)

    def fake_exec(**kw):
        return ([dict(d) for d in directives], "call-1")

    def fake_dispatch(d):
        dispatched.append(str(d.get("kind", "")).upper())
        return results.pop(0) if results else "OK"

    plan = _plan(n=2)
    sub = plan.subtasks[1]          # subtask 2, as in the real trials
    plan.current_subtask_id = 2
    sub.status = "pending"
    ev = mock.Mock(return_value=(criteria_true, "world_state",
                                 "16/16" if criteria_true else "not satisfied"))
    with mock.patch.object(l3_planner, "call_exec", side_effect=fake_exec), \
         mock.patch.object(plan_orchestrator.plan_store, "write"), \
         mock.patch.object(plan_orchestrator.telemetry, "push"), \
         mock.patch.object(plan_orchestrator, "evaluate_criteria", ev):
        cont = plan_orchestrator._step(
            plan, sub, "m", fake_dispatch, lambda: "world", dim_list=[],
            cancel_event=None)
    return cont, dispatched, sub, ev


def test_trailing_idle_after_completed_work_closes():
    """[CHANNEL, IDLE]: the IDLE is never dispatched; the step is judged.

    The r5q1/r5q5 shape. Fails on the old code: it dispatched IDLE to the mod,
    IdleBehavior never returned, and the plan died at the 618 s deadline with
    criteria never evaluated.
    """
    print("9a. a trailing IDLE after completed work is not dispatched")
    cont, dispatched, sub, ev = _run_mixed_step(
        [{"kind": "CHANNEL", "target": "minecraft:stone", "count": 16},
         {"kind": "IDLE"}],
        ["Directive sent: CHANNEL -> accepted (id=2)\nCOMPLETED "
         "{'items_channeled': 16}"],
        criteria_true=True)

    check("IDLE was NOT dispatched to the mod", "IDLE" not in dispatched,
          f"dispatched={dispatched}")
    check("the CHANNEL still dispatched", dispatched == ["CHANNEL"],
          f"dispatched={dispatched}")
    check("the step's criteria were evaluated", ev.call_count == 1,
          f"calls={ev.call_count}")
    check("subtask completed once its criteria held", sub.status == "complete",
          f"status={sub.status}")
    check("plan continues", cont is True, f"cont={cont}")


def test_trailing_idle_does_not_rescue_failed_work():
    """[MINE(fail), IDLE]: the step fails on the MINE, not on the IDLE."""
    print("9b. a trailing IDLE does not close a failed work directive")
    cont, dispatched, sub, ev = _run_mixed_step(
        [{"kind": "MINE", "target": "minecraft:stone", "count": 16},
         {"kind": "IDLE"}],
        ["DISPATCH_ERROR: mod refused"],
        criteria_true=False)

    check("IDLE was NOT dispatched", "IDLE" not in dispatched,
          f"dispatched={dispatched}")
    check("the step did not complete", sub.status != "complete",
          f"status={sub.status}")
    check("it failed honestly on the work", sub.error is not None,
          f"error={sub.error}")


def test_trailing_idle_does_not_rescue_work_that_never_started():
    """[MINE(never started), IDLE]: no false success from the trailing IDLE."""
    print("9c. a trailing IDLE does not close work that never started")
    cont, dispatched, sub, ev = _run_mixed_step(
        [{"kind": "MINE", "target": "minecraft:stone", "count": 16},
         {"kind": "IDLE"}],
        [""],
        criteria_true=False)

    check("IDLE was NOT dispatched", "IDLE" not in dispatched,
          f"dispatched={dispatched}")
    check("the step did not complete", sub.status != "complete",
          f"status={sub.status}")


def test_mid_list_idle_is_not_dropped():
    """[MINE, IDLE, CHANNEL]: only the TRAILING IDLE is stripped.

    Without this, "strip IDLE" and "strip TRAILING IDLE" are the same code to
    the suite, and a change that drops an ordered mid-list IDLE would pass.
    """
    print("9e. a mid-list IDLE is left in the order")
    cont, dispatched, sub, ev = _run_mixed_step(
        [{"kind": "MINE", "target": "minecraft:stone", "count": 16},
         {"kind": "IDLE"},
         {"kind": "CHANNEL", "target": "minecraft:stone", "count": 16}],
        ["OK", "", "OK"],
        criteria_true=True)

    check("the trailing IDLE only is removed", dispatched == ["MINE", "IDLE", "CHANNEL"],
          f"dispatched={dispatched}")


def test_idle_only_is_unchanged():
    """[IDLE] alone still closes through the IDLE-only path (scenario c)."""
    print("9d. an IDLE-only step is unchanged")
    cont, dispatched, sub, ev = _run_mixed_step(
        [{"kind": "IDLE", "text": "done"}], [], criteria_true=True)

    check("IDLE was NOT dispatched", dispatched == [], f"dispatched={dispatched}")
    check("subtask completed", sub.status == "complete", f"status={sub.status}")


def main():
    for fn in (test_invented_kind_is_not_dispatched,
               test_skill_exemption_is_exact_equality_not_prefix,
               test_skill_is_not_refused_by_the_gate,
               test_skill_with_spec_reaches_refine,
               test_skill_synthesis_is_still_refused,
               test_alias_still_dispatches,
               test_known_kind_dispatches,
               test_l2mcp_flag_is_honoured,
               test_never_started_cannot_satisfy_a_true_criterion,
               test_one_started_directive_still_evaluates_criteria,
               test_zero_directive_attempt_is_unchanged,
               test_started_but_failed_still_evaluates,
               test_every_not_started_shape_is_refused,
               test_idle_only_step_completes_without_dispatch,
               test_idle_only_announce_step_says_it_in_chat,
               test_idle_only_non_announce_step_says_nothing,
               test_trailing_unknown_kind_closes_when_work_is_done,
               test_trailing_unknown_kind_does_not_close_unmet_work,
               test_trailing_work_that_never_started_does_not_close,
               test_trailing_work_that_never_started_closes_when_its_own_criteria_hold,
               test_trailing_dispatch_failure_does_not_close_unmet_work,
               test_no_directives_trailing_step_closes_when_work_is_done,
               test_a_real_work_step_still_evaluates_after_a_closed_trailer,
               test_unrequested_nether_teleport_never_dispatches,
               test_requested_nether_teleport_still_dispatches,
               test_grounding_is_recorded_and_never_rewritten,
               test_nether_grounded_step_is_not_dispatched_in_overworld,
               test_same_dimension_grounded_step_dispatches,
               test_criteria_not_evaluated_after_travel_out_of_dimension,
               test_after_a_named_dimension_trip_non_coordinate_steps_still_run,
               test_a_stale_stamp_on_a_non_coordinate_step_does_not_refuse_it,
               test_coordinate_steps_are_still_refused_across_dimensions,
               test_trailing_idle_after_completed_work_closes,
               test_trailing_idle_does_not_rescue_failed_work,
               test_trailing_idle_does_not_rescue_work_that_never_started,
               test_mid_list_idle_is_not_dropped,
               test_idle_only_is_unchanged):
        fn()
    print()
    if failures:
        print(f"FAILED ({failures} check(s))")
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
