"""L2 orchestration for spec-driven planning.

The single public entrypoint is `execute_task(bot_name, model, task, dispatch_fn,
world_state_fn)`. It runs Phase 1 (plan) then loops Phase 2 (exec) per subtask
until the plan completes, fails, or is paused (returns).

This module is intentionally decoupled from agent.py — agent.py decides WHEN
to call execute_task and provides:
  - dispatch_fn(directive_dict) → result_text (executes a directive via L1)
  - world_state_fn() → world_state_summary string

This keeps the orchestration pure: no global state, no threads, no api module
dependencies.
"""
from __future__ import annotations

import datetime
import json
import logging
import math
import re
import os
import time
from typing import Any, Callable

import requests

import api
import l3_planner
import plan_memory
import plan_store
import skill_matcher
import telemetry
import trajectory_log
from action_binding import BINDABLE_KINDS
from criteria_eval import evaluate as evaluate_criteria
# ONE copy of the block->drop mapping, shared with the criterion check so the
# pre-provision guard and a gather criterion can never disagree.
from criteria_eval import _drop_for_block, _bare_id
from plan_schema import Plan, PlanValidationError, Subtask

# Optional L2 translation layer (spec: l2-mcp-translation-layer). When set,
# directive normalization is delegated to the shared l2-mcp service; any
# failure falls back to the in-process copy below. Fail-open by design.
_L2_MCP_URL = os.getenv("L2_MCP_URL", "").rstrip("/")

log = logging.getLogger("aibot.orchestrator")

MAX_ATTEMPTS = 3
MAX_REPLANS_PER_SUBTASK = 2
MAX_SPEC_REFINES = 3
# Spec: A failed named place is not re-issued unchanged. After at most this
# many failed attempts at the SAME named position, stop and fail the subtask
# naming the position and the reason.
MAX_PLACE_REPLAN_ATTEMPTS = 2

# The two reasons a named CONTAINER_PLACE is refused for cause. A position
# refused for either stays refused; a repeat is a wasted attempt.
_PLACE_UNPLACEABLE = ("position is not air", "out of reach")


def _named_place_key(d: dict[str, Any]) -> tuple[int, int, int] | None:
    """(x, y, z) of a CONTAINER_PLACE that carries coordinates, else None.

    All three or none, matching the store path: a partial set is not a named
    place and is left to the fallback (front/above/feet) unchanged."""
    if str(d.get("kind", "")).upper() != "CONTAINER_PLACE":
        return None
    xs, ys, zs = d.get("x"), d.get("y"), d.get("z")
    if xs is None or ys is None or zs is None:
        return None
    try:
        return (int(float(xs)), int(float(ys)), int(float(zs)))
    except (TypeError, ValueError):
        return None


def _place_failure_reason(last_result: str) -> str | None:
    """The reason text when `last_result` is a named place failing for cause.

    `agent.py` returns `FAILED CONTAINER_PLACE cannot place container at X, Y,
    Z: <reason>` (3a wrapper text). Returns the `<reason>` when it is one of
    the two unplaceable reasons, else None. Unplaceable is what the cap is for;
    other place failures (no reach unrelated, interrupted) keep their path."""
    text = str(last_result or "")
    if "CONTAINER_PLACE" not in text or "FAILED" not in text.upper():
        return None
    low = text.lower()
    for why in _PLACE_UNPLACEABLE:
        if why in low:
            return why
    return None


def _place_key_str(key: tuple[int, int, int]) -> str:
    return f"{key[0]},{key[1]},{key[2]}"


def _failed_place_attempts(plan: Plan, key: tuple[int, int, int]) -> int:
    """How many attempts this plan has already made at this named position."""
    counts = plan.meta.get("failed_named_places") or {}
    return int(counts.get(_place_key_str(key), 0))


def _record_failed_place(plan: Plan, key: tuple[int, int, int]) -> int:
    counts = plan.meta.setdefault("failed_named_places", {})
    counts[_place_key_str(key)] = int(counts.get(_place_key_str(key), 0)) + 1
    return counts[_place_key_str(key)]


# Directive kinds that move the bot. A named place at a refused position is a
# legitimate retry when the step first MOVES the bot (spec: "move the bot so
# the position is within reach and retry").
_MOVE_KINDS = frozenset({"GOTO", "TELEPORT", "MOVE_TO", "FOLLOW"})


def _block_reissued_named_place(plan: Plan, subtask: Subtask,
                                directives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enforce the spec's guard on a re-issued named place.

    A CONTAINER_PLACE at a position already known to fail (unplaceable) is not
    re-dispatched unchanged: the directive is dropped, and a log line says so.
    A retry that first MOVES the bot (a GOTO/TELEPORT earlier in the same step)
    is allowed — that is how the spec's out-of-reach scenario is fixed. The cap
    is enforced by the caller: when the count at that position has reached
    MAX_PLACE_REPLAN_ATTEMPTS the subtask fails naming position and reason.
    Returns the directives left to dispatch."""
    kept: list[dict[str, Any]] = []
    moved = False
    for d in directives:
        kind = str(d.get("kind", "")).upper()
        if kind in _MOVE_KINDS:
            moved = True
        key = _named_place_key(d)
        if key is None:
            kept.append(d)
            continue
        prior = _failed_place_attempts(plan, key)
        if prior > 0 and not moved:
            why = (plan.meta.get("failed_named_place_reason") or {}).get(
                _place_key_str(key), "unplaceable")
            log.info("[%s] subtask %d: not re-sending CONTAINER_PLACE at %s "
                     "(failed %d time(s) already: %s)", plan.bot, subtask.id,
                     _place_key_str(key), prior, why)
            continue
        if prior > 0 and moved:
            log.info("[%s] subtask %d: re-trying CONTAINER_PLACE at %s after a "
                     "move (failed %d time(s) before)", plan.bot, subtask.id,
                     _place_key_str(key), prior)
        kept.append(d)
    return kept


def _plan_placed_position(plan: Plan, subtask: Subtask) -> tuple[int, int, int] | None:
    """The position a companion CONTAINER_PLACE in this plan placed, if any.

    Scans the plan's subtasks (completed ones and the current one) for a
    CONTAINER_PLACE that carries coordinates. The most recent such placement is
    the plan's container: r3a5 placed in subtask 1, stored (coordless) in
    subtask 2. Returns None when the plan has no coordinate-bearing place.
    """
    found: tuple[int, int, int] | None = None
    for st in plan.subtasks:
        for d in (st.directives or []):
            if not isinstance(d, dict):
                continue
            key = _named_place_key(d)
            if key is not None:
                found = key
    # also the directives of the step currently being dispatched are the caller's
    # list, not yet stored in subtask.directives at this point; callers pass
    # them in via _attach_plan_placed_pos, which overrides with the live list.
    return found


def _attach_plan_placed_pos(plan: Plan, subtask: Subtask,
                            directives: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Spec: A coordinate-free store binds to the container the plan placed.

    A CONTAINER_STORE that carries no x/y/z gets the position a companion
    CONTAINER_PLACE in the same plan placed, in the directive's `extra` as
    `placed_at: "x y z"` (Java ContainerStoreBehavior reads it). A store that
    carries its own x/y/z is untouched (the 3a path takes precedence). No
    plan-placed position means no `placed_at`: Java falls back to nearest.
    """
    # The latest named place in this step's own directives counts too (a place
    # and a coordless store can share one step).
    placed: tuple[int, int, int] | None = _plan_placed_position(plan, subtask)
    for d in directives:
        if isinstance(d, dict):
            k = _named_place_key(d)
            if k is not None:
                placed = k
    if placed is None:
        return directives
    placed_str = f"{placed[0]} {placed[1]} {placed[2]}"
    out: list[dict[str, Any]] = []
    for d in directives:
        if (isinstance(d, dict)
                and str(d.get("kind", "")).upper() == "CONTAINER_STORE"
                and d.get("x") is None and d.get("y") is None and d.get("z") is None):
            d = dict(d)
            extra = dict(d.get("extra") or {})
            extra["placed_at"] = placed_str
            d["extra"] = extra
        out.append(d)
    return out


def _cap_reached_named_place(plan: Plan, subtask: Subtask,
                             directives: list[dict[str, Any]]) -> str | None:
    """If any named place in `directives` is at a position that has reached the
    cap, return the failure text naming position and reason, else None."""
    for d in directives:
        key = _named_place_key(d)
        if key is None:
            continue
        prior = _failed_place_attempts(plan, key)
        if prior >= MAX_PLACE_REPLAN_ATTEMPTS:
            reason = (plan.meta.get("failed_named_place_reason") or {}).get(
                _place_key_str(key), "position is not air")
            return (f"CONTAINER_PLACE at {_place_key_str(key)} failed {prior} "
                    f"times in a row: {reason} — subtask failed without "
                    f"retrying that position")
    return None

# Verbs that mean a step wants the bot to SAY something, so an IDLE-only step
# carrying one is announced in chat instead of silently closing (see
# _say_if_announce and the "Subtask Lifecycle State Machine" spec).
_ANNOUNCE_VERB = re.compile(r"\b(announce|report|tell|say|inform|notify)\b",
                            re.IGNORECASE)

DispatchFn = Callable[[dict[str, Any]], str]
WorldStateFn = Callable[[], str]
OnPlanCreated = Callable[[Plan], None]
OnSubtaskStart = Callable[[Plan, Subtask], None]
OnSubtaskDone = Callable[[Plan, Subtask, bool], None]
OnFinalized = Callable[[Plan], None]


def _plan_from_skill(bot_name: str, task: str) -> Plan | None:
    """Deterministic plan-time skill match (Phase 0.5).

    When the task phrase unmistakably maps to a seed skill, build a
    single-subtask plan whose pre-baked directive is that SKILL — zero L3 calls,
    no decompose→collapse round-trip. A miss returns None and the caller falls
    through to L3 exactly as before.
    """
    directive = skill_matcher.match(task)
    if directive is None:
        return None
    skill_id = str(directive.get("target", ""))
    extra = directive.get("extra") if isinstance(directive.get("extra"), dict) else {}
    criteria = _skill_criteria(skill_id, extra)
    subtask = Subtask(
        id=1,
        description=task,
        criteria=criteria,
        status="pending",
        directives=[directive],
    )
    plan = Plan(
        task=task,
        bot=bot_name,
        created_at=datetime.datetime.utcnow().isoformat(),
        status="executing",
        subtasks=[subtask],
        current_subtask_id=1,
    )
    log.info("[%s] skill-match plan (%s, 0 LLM planning calls)", bot_name, skill_id)
    return plan



_RATE_RE = re.compile(r"\b(?:at|to)\s+(\d{1,3})\s*%")
_RATE_FRAC_RE = re.compile(r"\b(?:at|to)\s+0?\.(\d{1,3})\b")
_OUTPUT_RE = re.compile(r"\boutput\s+(?:rate\s+)?(?:of\s+|to\s+|at\s+)?(\d[\d,]{0,12})")


def _manage_fusion_intercept(bot_name: str, task: str) -> "Plan | None":
    """Live-tune a running fusion (the L3→L1 realtime knob path the user asked
    for): natural phrases that adjust a fused unit map straight to the mod's
    /manage_fusion action — no directive, no re-issue. Returns a completed Plan
    on a hit, else None so the task plans normally. Only fires when the unit is
    actually fused."""
    t = re.sub(r"\s+", " ", str(task or "").strip().lower())
    if not t or "fus" in t and re.search(r"\bunfuse\b", t):
        return None
    # Must look like a tuning verb aimed at a reactor/generator/output/burn/rate.
    if not re.search(r"\b(?:run|set|dial|turn|throttle|hold|tune|ramp|drop|raise|lower|"
                     r"output|scram|emergency|safe|unsafe|divert|stop\s+diverting)\b", t):
        return None
    if not re.search(r"\b(?:reactor|burn|rate|field|output|matrix|store|storage|fusion|"
                     r"model|train|training|infer|inference|chamber|sim)\b", t):
        return None
    try:
        if not (api.fusion_status(bot_name) or {}).get("fused"):
            return None
    except Exception:
        return None

    knobs: dict[str, Any] = {}
    summary_bits: list[str] = []
    m = _RATE_RE.search(t)
    if m:
        knobs["rate"] = max(0.0, min(1.0, int(m.group(1)) / 100.0))
        summary_bits.append(f"rate {int(m.group(1))}%")
    else:
        mf = _RATE_FRAC_RE.search(t)
        if mf:
            frac = float("0." + mf.group(1))
            knobs["rate"] = max(0.0, min(1.0, frac))
            summary_bits.append(f"rate {int(frac*100)}%")
    if re.search(r"\b(?:scram|emergency\s+stop|shut\s+down|shutdown)\b", t):
        knobs["rate"] = 0.0
        knobs["safe_mode"] = True
        summary_bits.append("SCRAM")
    if re.search(r"\bsafe\s*mode\s*(?:on|enabled?)?\b", t) and "off" not in t:
        knobs["safe_mode"] = True; summary_bits.append("safe on")
    if re.search(r"\b(?:unsafe|safe\s*mode\s*off|override\s+safety)\b", t):
        knobs["safe_mode"] = False; summary_bits.append("safe OFF")
    mo = _OUTPUT_RE.search(t)
    if mo:
        knobs["output_rate"] = int(mo.group(1).replace(",", ""))
        knobs["mode"] = "output"
        summary_bits.append(f"output {mo.group(1)} FE/s")
    if re.search(r"\bstop\s+diverting\b", t):
        knobs["divert"] = False; summary_bits.append("divert off")
    elif re.search(r"\b(?:start\s+diverting|divert\s+on)\b", t):
        knobs["divert"] = True; summary_bits.append("divert on")
    if re.search(r"\b(?:train|training)\b", t) and "chamber" not in t.replace("sim chamber",""):
        knobs["sim_mode"] = "training"; summary_bits.append("training mode")
    elif re.search(r"\b(?:infer|inference|produce\s+loot|make\s+loot|farm\s+loot)\b", t):
        knobs["sim_mode"] = "inference"; summary_bits.append("inference mode")
    if re.search(r"\bauto[-\s]?matrix\s*(?:on|enabled?)?\b", t) and "off" not in t:
        knobs["auto_matrix"] = True; summary_bits.append("auto-matrix on")
    elif re.search(r"\b(?:auto[-\s]?matrix\s*off|stop\s+making\s+matrices)\b", t):
        knobs["auto_matrix"] = False; summary_bits.append("auto-matrix off")

    if not knobs:
        return None
    try:
        api.manage_fusion(bot_name, **knobs)
    except Exception as e:
        log.warning("[%s] manage_fusion live-tune failed: %s", bot_name, e)
        return None
    summary = "fusion tuned: " + ", ".join(summary_bits)
    log.info("[%s] %s (0 LLM planning calls)", bot_name, summary)
    plan = Plan(
        task=task, bot=bot_name,
        created_at=datetime.datetime.utcnow().isoformat(),
        status="complete",
        subtasks=[Subtask(id=1, description=task, criteria=summary,
                          status="complete", directives=[])],
        current_subtask_id=1,
    )
    return plan


def _skill_criteria(skill_id: str, extra: dict[str, Any]) -> str:
    """A deterministic completion criterion for a matched skill.

    Material-output skills are grounded in the skill's real terminal item
    (same source _ground_skill_criteria uses at exec, so it will not rewrite
    this). Skills with no material output (goto_and_scan, resupply_network)
    fall back to the skill's own COMPLETED/FAILED dispatch signal.
    """
    count = str(extra.get("count") or "1")
    try:
        out = (api.skill_output(skill_id, **{k: str(v) for k, v in extra.items()}) or {}).get("output")
    except Exception:
        out = None
    if out and ":" in str(out):
        return f"inventory has {count} {out}"
    return "skill completes successfully"


def execute_task(
    bot_name: str,
    model: str,
    task: str,
    dispatch_fn: DispatchFn,
    world_state_fn: WorldStateFn | None = None,
    on_plan_created: OnPlanCreated | None = None,
    on_subtask_start: OnSubtaskStart | None = None,
    on_subtask_done: OnSubtaskDone | None = None,
    on_finalized: OnFinalized | None = None,
    on_script: Callable[[Plan, str], bool] | None = None,
    cancel_event=None,
) -> Plan:
    """
    Run a full task end-to-end: plan → exec subtasks → return Plan.

    Returns the final Plan with status set to complete, failed, or cancelled.
    The plan file is also archived on disk.

    The four optional callbacks let the caller surface progress to chat,
    dashboard, or anywhere else without coupling the orchestrator to UI.

    `cancel_event` is an optional threading.Event. It is checked between
    subtasks and between attempts; when set, the plan is finalized as
    "cancelled" and execution stops. This is the only way a "stop" issued on
    another thread can abort a running plan.
    """
    world_state_fn = world_state_fn or (lambda: "")
    noop = lambda *_a, **_kw: None
    on_plan_created = on_plan_created or noop
    on_subtask_start = on_subtask_start or noop
    on_subtask_done = on_subtask_done or noop
    on_finalized = on_finalized or noop

    # Fetch the live dimension list so L3 prompts use exact registered ids.
    # Cached for the rest of this task — dims rarely change mid-task.
    dim_list = _safe_get_dimensions()

    # Phase 0: plan-template memory — replay a proven SKILL-only plan for a
    # near-identical past task (exact normalized match, count substituted).
    # This is the only "0 LLM call" planning path: the deterministic
    # fast-planner shim is retired (v14), so every fresh task flows through L3
    # and raw-directive plans are never replayed.
    plan = _manage_fusion_intercept(bot_name, task)
    if plan is not None:
        plan_store.write(plan)
        plan_store.archive(plan)
        on_finalized(plan)
        return plan
    plan = plan_memory.lookup(bot_name, task)
    if plan is not None:
        log.info("[%s] plan-memory reuse (0 LLM planning calls)", bot_name)
    if plan is None:
        # Phase 0.5: deterministic skill match — a skill-covered task becomes a
        # single SKILL directive, skipping the L3 decompose→collapse round-trip.
        plan = _plan_from_skill(bot_name, task)
    if plan is None:
        # Phase 1: L3 plan — with one retry if criteria geometry is provably
        # impossible (finding D1: PLAN-time criteria pointed below the world
        # floor / into unbuilt space and pinned execution to unpassable checks).
        try:
            plan = l3_planner.call_plan(model, bot_name, task, world_state_fn(), dimensions=dim_list)
            violations = _validate_criteria_geometry(plan)
            if violations:
                log.info("[%s] plan criteria geometry invalid, re-planning once: %s",
                         bot_name, "; ".join(violations)[:200])
                feedback = (world_state_fn() + "\n\nPREVIOUS PLAN REJECTED — invalid criteria "
                            "coordinates: " + "; ".join(violations) +
                            ". Criteria block coordinates MUST be inside the world and "
                            "within the volume your subtasks will actually build.")
                retry = l3_planner.call_plan(model, bot_name, task, feedback, dimensions=dim_list)
                retry_violations = _validate_criteria_geometry(retry)
                if not retry_violations:
                    plan = retry
                elif len(retry_violations) < len(violations):
                    log.info("[%s] retry plan still has %d geometry issue(s) — using it anyway",
                             bot_name, len(retry_violations))
                    plan = retry
        except l3_planner.PlanClarification as e:
            # L3 declined to plan (too vague / impossible / contradictory).
            # Speak the reason to the player instead of inventing steps.
            log.warning("[%s] planning declined (%s): %s", bot_name, e.kind, e.reason)
            # PROMOTE A NAMED DEFAULT (o1 M1s). When the model declines but states
            # a safe finite reading in the STRUCTURED field, that reading is the
            # answer the player would have given: act on it once instead of
            # stopping to ask. Trial evidence: r17o1 named "a ~16x16 patch around
            # my feet" and still asked; the reading was in prose, so nothing could
            # act on it. Only a clarify promotes -- a refuse is not answerable --
            # and only a reading the model actually filled in (see
            # _clean_default_reading), never one parsed back out of `reason`.
            if e.kind == "clarify" and e.default_reading:
                promoted = _promote_default_reading(
                    model, bot_name, task, e, world_state_fn, dim_list)
                if promoted is not None:
                    plan = promoted
            if plan is None:
                plan = Plan(
                    task=task, bot=bot_name,
                    created_at=datetime.datetime.utcnow().isoformat(),
                    status="failed",
                    subtasks=[],
                    current_subtask_id=0,
                    meta={"declined": e.kind, "reason": e.reason},
                )
                plan_store.write(plan)
                plan_store.archive(plan)
                trajectory_log.log_plan_close(
                    bot=bot_name, plan_ref=plan.created_at, status=plan.status,
                    task=task, subtasks_total=0, subtasks_complete=0,
                )
                on_finalized(plan)
                return plan
            log.info("[%s] promoted the default reading to a plan: %s (bound: %s)",
                     bot_name, e.default_reading["what"], e.default_reading["bound"])
            # The spec requires the chosen reading to be stated to the PLAYER, not
            # only logged: log lines are invisible to the person the requirement
            # exists for. Said once, at the moment the choice is made, so they can
            # correct it. A chat failure must not undo a good plan.
            try:
                api.chat(bot_name, "I wasn't sure what you meant, so I'm going with: "
                         + e.default_reading["what"] + " (up to "
                         + e.default_reading["bound"] + "). Tell me if you meant "
                         "something else.")
            except Exception as say_err:  # noqa: BLE001
                log.warning("[%s] could not say the promoted reading in chat: %s",
                            bot_name, say_err)
            plan.meta["promoted_from_clarify"] = dict(e.default_reading)
            plan.meta["decline_reason"] = e.reason
        except (PlanValidationError, l3_planner.TruncatedAnswer) as e:
            # A truncated plan is a failed call, not a malformed plan: the
            # model was cut off before it finished. It is caught HERE because
            # it is not a ValueError, so without this clause it left the
            # planning thread as an unhandled exception and the goal died with
            # only a traceback instead of the failure plan every other
            # planning error produces.
            log.warning("[%s] planning failed: %s", bot_name, e)
            # Synthetic failure plan so the caller has something to log
            plan = Plan(
                task=task, bot=bot_name,
                created_at=datetime.datetime.utcnow().isoformat(),
                status="failed",
                subtasks=[],
                current_subtask_id=0,
            )
            plan_store.write(plan)
            plan_store.archive(plan)
            trajectory_log.log_plan_close(
                bot=bot_name, plan_ref=plan.created_at, status=plan.status,
                task=task, subtasks_total=0, subtasks_complete=0,
            )
            on_finalized(plan)
            return plan

    # Baseline combat stats so "killed N enemies" criteria can be checked as
    # a delta instead of a lifetime total (war-test finding #1).
    try:
        st = api.status(bot_name)
        if isinstance(st, dict) and isinstance(st.get("mob_kills"), int) and st["mob_kills"] >= 0:
            plan.meta["kills_at_start"] = st["mob_kills"]
    except Exception as e:
        log.debug("[%s] kills baseline unavailable: %s", bot_name, e)

    plan_store.write(plan)
    log.info("[%s] plan written with %d subtasks", bot_name, len(plan.subtasks))
    telemetry.push(bot_name, "plan",
                   f"plan: {len(plan.subtasks)} subtasks for '{task[:80]}'")
    try:
        on_plan_created(plan)
    except Exception:
        log.exception("[%s] on_plan_created hook raised", bot_name)

    # Exactly One Driver Per Goal: when the planner answered with a script, the
    # script drives the goal and the orchestrator must NOT also execute the
    # reply's steps. Both would issue directives at the same bot at once.
    #
    # This is deliberately checked AFTER on_plan_created so the plan is still
    # announced and recorded; the step list is a description of the goal, not
    # the thing that runs it. If on_script takes the goal and returns True the
    # plan is closed here as handed over, and phase 2 never runs.
    planner_script = getattr(plan, "script", None)
    if planner_script:
        if on_script is None:
            # No way to hand over: fall back to executing the steps, so the
            # goal is still driven by exactly one thing.
            log.info("[%s] plan carries a script but no on_script hook; "
                     "executing the step list instead", bot_name)
        else:
            try:
                handed = on_script(plan, planner_script)
            except Exception:
                log.exception("[%s] on_script hook raised", bot_name)
                handed = False
            if handed:
                log.info("[%s] goal handed to the planner's script; "
                         "not executing the step list", bot_name)
                # NOT "complete": the subtasks are still pending because they
                # never ran. "complete" would mean every step succeeded and
                # would skip the honest-finalize guard below (:410-421) via
                # this early return -- and skill_author.py:140 keys on
                # status=="complete" to widen its success set. "handed_over"
                # says what actually happened.
                #
                # A BIND IS NOT COMPLETION (spec, "A bound script keeps
                # running until it reports done"). The bind proves the script
                # started; it says nothing about whether the goal is met. A
                # script that waits for dawn reports `done: false` every tick
                # until it can check the condition, and closing the goal here
                # was the r8s1 failure: one tick, then handed_over, then the
                # goal gone and the script unbound (agent.py:1395) before its
                # wait could end. The plan stays "executing" -- deliberately
                # not a terminal status -- so the goal outlives the bind and
                # the script is re-ticked on every pass until it reports
                # done:true (the only close) or the runner gives up on the
                # task (run_round_trip's task_timeout_s). Nothing in THIS
                # process bounds a plan left executing; a bot that dies
                # post-bind leaves the plan executing on disk until the
                # runner stops the pod.
                plan.status = "executing"
                plan.meta["handed_to_script"] = True
                telemetry.push(bot_name, "script",
                               f"handed to planner script for '{task[:80]}'")
                plan_store.write(plan)
                # NOT archived and NOT on_finalized: both mean "this goal is
                # over". The script's own done:true path closes the goal and
                # reports it (agent.py:_close_result_goal), which is the one
                # place that knows the wait finished. Finalizing here would
                # announce FAILED for a goal that is still running, and the
                # archive would make the open plan unreadable to the re-tick.
                return plan
            log.info("[%s] goal not handed to its script; executing the step "
                     "list", bot_name)

    # Script-refused -> step-plan fallback (lead 12-10, f82d8ac1). When the
    # planner answered `wants_script: true` but no usable script came back (the
    # runner bind was refused, e.g. RUNNER_TOKEN unset -- see
    # agent/script_tick.py:1319-1320), the plan arrives with `plan.script` SET
    # (l3_planner:1008 sets it; a refused bind does not clear it) but NO
    # subtasks. A goal that CAN be planned as steps must not simply die, so
    # before the failure branches below, re-plan ONCE with the script surface
    # withheld (`offered_override=False`), which makes the model answer with
    # steps instead of asking for a script again.
    #
    # This MUST run before the `planner_script and not plan.subtasks` failure
    # below: that branch returns for exactly the plans this targets (a refused
    # bind leaves plan.script truthy). Sitting after it, the fallback was
    # unreachable from the real path (reviewer 06197fd). A genuine clarify/refuse
    # never reaches here: those set `declined` in meta and returned a failed plan
    # earlier.
    if not plan.subtasks and not plan.meta.get("declined"):
        try:
            step_plan = l3_planner.call_plan(
                model, bot_name, task, world_state_fn(),
                dimensions=dim_list, offered_override=False)
            if step_plan.subtasks:
                log.info("[%s] script-refused fallback: re-planned with the "
                         "script surface withheld, %d step(s) to run",
                         bot_name, len(step_plan.subtasks))
                step_plan.meta["script_refused_fallback"] = True
                telemetry.push(bot_name, "plan",
                               f"script-refused fallback: {len(step_plan.subtasks)} steps")
                plan = step_plan
                plan_store.write(plan)
            else:
                log.info("[%s] script-refused fallback produced no steps either",
                         bot_name)
        except (l3_planner.PlanValidationError, l3_planner.TruncatedAnswer,
                l3_planner.PlanClarification) as e:
            # The fallback is best-effort: if the re-plan declines or fails, fall
            # through to the honest failure below rather than masking it.
            log.warning("[%s] script-refused fallback re-plan did not produce a "
                        "step plan: %s", bot_name, e)

    # A refused (or unavailable) script whose reply carried NO steps has
    # nothing left to drive the goal. Falling through to phase 2 would find
    # `current_subtask() is None` on its first pass and mark the plan
    # COMPLETE -- the player is told nothing and the goal looks done. Prod
    # Mystic, 2026-11-22 12:55-13:00Z, did exactly this: the bind was refused
    # for a dry-tick timeout, the reply had no steps, and the log read
    # "goal not handed to its script; executing the step list" followed by
    # "plan finalized: complete".
    #
    # Reached only if the fallback above did not produce steps. A goal that
    # could not start the thing it was planned for has FAILED. The refusal
    # reason is carried on the plan so the caller can tell the player; the
    # orchestrator stays decoupled from chat.
    if planner_script and not plan.subtasks:
        plan.status = "failed"
        plan.meta["script_bind_refused"] = True
        plan.meta["script_bind_refused_reason"] = (
            "the planner wrote a script for this goal but it could not be "
            "started, and the plan had no steps to fall back on")
        log.warning("[%s] script bind refused with no steps to run; failing "
                    "the goal rather than reporting it complete", bot_name)
        plan_store.write(plan)
        plan_store.archive(plan)
        telemetry.push(bot_name, "fail",
                       f"plan finalized: {plan.status} (script bind refused, "
                       f"no steps)")
        try:
            on_finalized(plan)
        except Exception:
            log.exception("[%s] on_finalized hook raised", bot_name)
        trajectory_log.log_plan_close(
            bot=bot_name, plan_ref=plan.created_at, status=plan.status,
            task=task, subtasks_total=0, subtasks_complete=0,
        )
        return plan

    # A plan with NO subtasks and NO script has nothing to drive the goal at
    # all. The guard above catches "a script was written but would not start";
    # this catches "nothing was produced" -- the planner replied
    # `wants_script: true` with no steps and the script call came back empty,
    # unoffered, or never happened. Falling through would reach
    # `current_subtask() is None` on the first pass and mark the plan COMPLETE:
    # the player is told nothing and the goal looks done. Observed live
    # 2026-12-09 (survive_night r5q1/r5q2/r5q3/r5q5): "plan written with 0
    # subtasks" then "plan finalized: complete" 24 eval-minutes later, having
    # done nothing. A goal with no work behind it has FAILED, not completed.
    if not plan.subtasks:
        plan.status = "failed"
        plan.meta["empty_plan"] = True
        plan.meta["empty_plan_reason"] = (
            "the planner produced no subtasks and no usable script, so the "
            "plan had nothing to run; an empty plan is not a completed goal")
        log.warning("[%s] plan has no subtasks and no script; failing the goal "
                    "rather than reporting it complete", bot_name)
        plan_store.write(plan)
        plan_store.archive(plan)
        telemetry.push(bot_name, "fail",
                       "plan finalized: failed (empty plan, nothing to run)")
        try:
            on_finalized(plan)
        except Exception:
            log.exception("[%s] on_finalized hook raised", bot_name)
        trajectory_log.log_plan_close(
            bot=bot_name, plan_ref=plan.created_at, status=plan.status,
            task=task, subtasks_total=0, subtasks_complete=0,
        )
        return plan

    # Phase 2: drive subtasks
    last_subtask_id = -1
    while plan.status == "executing":
        if cancel_event is not None and cancel_event.is_set():
            log.info("[%s] plan cancelled between subtasks", bot_name)
            plan.status = "cancelled"
            break
        subtask = plan.current_subtask()
        if subtask is None or plan.all_complete():
            plan.status = "complete"
            break
        # Fire "subtask started" hook on transitions only
        if subtask.id != last_subtask_id:
            try:
                on_subtask_start(plan, subtask)
            except Exception:
                log.exception("[%s] on_subtask_start hook raised", bot_name)
            last_subtask_id = subtask.id
            telemetry.push(bot_name, "subtask",
                           f"subtask {subtask.id}/{len(plan.subtasks)}: "
                           f"{subtask.description[:100]} | needs: {subtask.criteria[:80]}")
        prev_status = subtask.status
        if not _step(plan, subtask, model, dispatch_fn, world_state_fn, dim_list,
                     cancel_event=cancel_event):
            # _step returns False when the plan must abort. Most abort paths set
            # plan.status themselves, but do not rely on it: if a subtask is
            # left non-complete the honest-finalize block below catches it, and
            # an executor that only returned False must still stop the loop.
            if plan.status == "executing":
                plan.status = "failed"
            break
        # Fire "subtask done" hook when this subtask reached terminal state
        if subtask.status in ("complete", "failed") and prev_status not in ("complete", "failed"):
            try:
                on_subtask_done(plan, subtask, subtask.status == "complete")
            except Exception:
                log.exception("[%s] on_subtask_done hook raised", bot_name)

    # Honest finalize (fix: never report false success). The loop exits
    # "complete" when current_subtask() runs off the end, which also happens
    # when a subtask was abandoned mid-failure — Scout's moon plan finalized
    # complete with steps 3-4 unsucceeded. Any subtask left in a non-complete
    # terminal state makes the WHOLE plan failed, regardless of how the loop
    # exited.
    if plan.status == "complete":
        unfinished = [s for s in plan.subtasks if s.status != "complete"]
        if unfinished:
            ids = ", ".join(str(s.id) for s in unfinished)
            log.warning("[%s] plan had unfinished subtasks (%s) at finalize — marking failed",
                        bot_name, ids)
            plan.status = "failed"
            plan.meta["unfinished_subtasks"] = ids

    plan_store.write(plan)
    plan_store.archive(plan)
    trajectory_log.log_plan_close(
        bot=plan.bot, plan_ref=plan.created_at, status=plan.status,
        task=plan.task,
        subtasks_total=len(plan.subtasks),
        subtasks_complete=sum(1 for s in plan.subtasks if s.status == "complete"),
    )
    telemetry.push(bot_name, "done" if plan.status == "complete" else "fail",
                   f"plan finalized: {plan.status}")
    if plan.status == "complete":
        try:
            plan_memory.record(plan)
        except Exception:
            log.exception("[%s] plan-memory record failed (non-fatal)", bot_name)
    log.info("[%s] plan finalized: %s", bot_name, plan.status)
    try:
        on_finalized(plan)
    except Exception:
        log.exception("[%s] on_finalized hook raised", bot_name)
    return plan


def _safe_get_dimensions() -> list[str]:
    """Best-effort fetch of registered dimension ids from the mod API.
    Falls back to the default trio if the API isn't reachable."""
    try:
        resp = api.dimensions()
        dims = resp.get("dimensions") or []
        # Normalize: accept either list of strings or list of {id, ...} dicts
        cleaned: list[str] = []
        for d in dims:
            if isinstance(d, str):
                cleaned.append(d)
            elif isinstance(d, dict):
                v = d.get("id") or d.get("name")
                if v:
                    cleaned.append(v)
        if cleaned:
            return cleaned
    except Exception as e:
        log.debug("dimension fetch failed: %s", e)
    return list(l3_planner._DEFAULT_DIMENSIONS)


def _is_spec_rejection(result_text: str) -> bool:
    """True if a SKILL dispatch failed because the mod REJECTED its inline spec
    (a validator problem L3 can fix), as opposed to a runtime failure of an
    already-registered skill (nothing to fix here)."""
    if not isinstance(result_text, str):
        return False
    return ("spec unparsable" in result_text
            or "spec rejected" in result_text
            or " rejected:" in result_text)


def _dispatch_skill_with_refine(d: dict[str, Any], dispatch_fn: DispatchFn,
                                model: str, bot_name: str,
                                cancel_event=None) -> str:
    """Dispatch a SKILL directive carrying an inline spec. On a validator
    rejection, feed the joined error back to L3 (refine_skill) to fix the spec
    and re-dispatch, up to MAX_SPEC_REFINES times. Falls back to the raw result
    when the spec can't be extracted or L3 gives up — never worse than the
    existing single-shot path.

    `cancel_event`: the refine call is a seconds-long L3 round trip, so a "stop"
    can land *inside* it — after _step's own checks have passed. Re-check before
    every dispatch here too (entry and each re-dispatch) so no directive is sent
    post-cancel; the caller sees the last result and finalises the plan."""
    if cancel_event is not None and cancel_event.is_set():
        log.info("[%s] skill dispatch skipped — cancel set before send", bot_name)
        return ""
    result = dispatch_fn(d)
    for _ in range(MAX_SPEC_REFINES):
        if not _is_spec_rejection(result):
            return result
        extra = d.get("extra")
        spec = extra.get("spec") if isinstance(extra, dict) else None
        if not isinstance(spec, str):
            # No inline spec string to fix (shouldn't happen for a proposal).
            return result
        error = result.replace("FAILED SKILL", "", 1).strip() or result
        fixed = l3_planner.refine_skill(model, bot_name, spec, error)
        if fixed is None:
            log.info("[%s] L3 could not fix rejected skill spec; keeping raw result",
                     bot_name)
            return result
        new_d = {"kind": "SKILL",
                 "target": d.get("target") or "proposed",
                 "extra": {"spec": fixed, "register": True}}
        # Re-normalize through _repair_directive so the mod's string contract
        # (spec → JSON string, register → "true") is re-applied to the fix.
        d = _repair_directive(new_d, bot_name, None)
        # A "stop" may have landed during the L3 refine_skill call above (seconds
        # long). Do not send the corrected SKILL after the cancel.
        if cancel_event is not None and cancel_event.is_set():
            log.info("[%s] skill spec refined but cancel set — not re-dispatching", bot_name)
            return result
        log.info("[%s] skill spec refine — retrying: %s", bot_name, error[:100])
        result = dispatch_fn(d)
    return result


# Result strings that mean the directive never ran. Each is emitted BEFORE the
# mod's L1 runner touches the directive, so none of them is a start:
#
#   directive_never_started   mod never saw it     (agent.py:2244 -> dispatch)
#   dispatch_error            the mod call raised  (agent.py:1065)
#   bad_directive             directive unparseable (agent.py:934)
#   no question given         ASK_PLAYER refused   (agent.py:959)
#   DISPATCH_ERROR            dispatch_fn raised   (plan_orchestrator.py:665)
#
# Every OTHER failure (directive_timeout, reset, interrupted_by_chat,
# superseded) means the directive started and then failed, which is a start.
_NEVER_STARTED = (
    "directive_never_started",
    "dispatch_error",
    "bad_directive",
    "no question given",
    "DISPATCH_ERROR",
)


def _dispatch_started(result: Any) -> bool:
    """Did the directive this dispatch result describes actually reach the mod?

    Reads what `dispatch_fn` already returns (a result string, see DispatchFn)
    rather than changing agent.py's contract. A result is a start unless it is
    empty or carries one of the `_NEVER_STARTED` markers, all of which are
    emitted before the directive ran. A `COMPLETED` prefix is a start by
    definition.
    """
    text = str(result or "")
    if not text:
        # No result at all: no evidence of a start.
        return False
    for marker in _NEVER_STARTED:
        if marker in text:
            return False
    # The directive reached the mod and then went wrong (directive_timeout,
    # reset, interrupted_by_chat, superseded) or completed. Either way it ran.
    return True


def _say_if_announce(bot_name: str, subtask: Subtask) -> bool:
    """If the subtask asks the bot to say something, say it in chat.

    Returns True when a message was sent. The verb set is deliberately narrow
    (announce / report / tell) and matched on word boundaries so "Announce
    completion in chat." or "tell me when you have it" qualify but a step that
    merely contains those letters does not. The message is derived from the
    subtask's own text, since that is what the planner asked the bot to say; the
    call goes through the existing chat path so it reaches players exactly as
    any other chat does. A failure to chat must not fail the step — the work is
    already done and the step is being closed — so it is logged and swallowed.
    """
    text = str(getattr(subtask, "description", "") or "")
    if not _ANNOUNCE_VERB.search(text):
        return False
    try:
        import api as _api
        _api.chat(bot_name, text.strip())
        return True
    except Exception as e:  # a chat miss must not reopen a closed step
        log.warning("[%s] announce chat failed for subtask %d: %s",
                    bot_name, subtask.id, e)
        return False


def _earlier_subtasks_complete(plan: Plan, subtask: Subtask) -> bool:
    """True when there IS earlier work and all of it has already evaluated True.

    The trailing-step rule may only close a step that has nothing left to do
    because the plan's real work is behind it. Two conditions, both required:

      - there is at least one earlier subtask (a first step is not "trailing");
      - every one of them is complete.

    Without the first condition a one-step plan would vacuously satisfy "all
    earlier subtasks complete", and an unknown-kind or never-started FIRST step
    — which is the plan's actual work — would be closed instead of failing
    honestly.
    """
    earlier = [s for s in plan.subtasks if s.id < subtask.id]
    return bool(earlier) and all(s.status == "complete" for s in earlier)


def _has_no_work_of_its_own(directives: list[dict[str, Any]]) -> bool:
    """True when a subtask's directives contain no work of their own.

    "Work of its own" is the question this predicate answers, and it is NOT
    "did anything start". A trailing MINE that never started is still work the
    plan asked for; closing it as complete would be a false success (2026-12
    lead review of 7ff54e2). The step may only close without doing anything
    when there was never anything for it to do:

      - L3 returned no directives at all for the step (nothing to dispatch);
      - its directives are all IDLE (IdleBehavior.tick always returns RUNNING,
        so an IDLE directive is "stand by" and never finishes);
      - its directives are all outside both vocabularies — a kind that is
        neither bindable nor dispatchable (e.g. CHAT), so the dispatch layer
        refuses it by construction. Observed 2026-12 smelt_iron r4q2.

    A directive that STARTED and then failed (MINE timing out, a CHANNEL that
    ran) is work: it is not covered here, and the caller keeps its honest
    attempts/replan path. Shapes 2 and 3 are checked before dispatch; the
    never-started variant of a real-work directive is checked after dispatch
    in `_step`, and it fails rather than closes.
    """
    if not directives:
        return True
    kinds = [str(d.get("kind", "")).upper() for d in directives if isinstance(d, dict)]
    if not kinds:
        return False
    return all(k in _NON_WORK_KINDS for k in kinds)


# Kinds that ask the bot to do nothing: "stand by" and "say something". Neither
# can make progress, so a step made only of them is a trailing announce, not
# work. Everything else (MINE, BUILD, GOTO, CHANNEL, SKILL, ...) is work.
_NON_WORK_KINDS = frozenset({"IDLE", "CHAT"})


def _close_trailing_step(plan: Plan, subtask: Subtask, why: str, *, write) -> bool:
    """Close a step that has no work of its own; announce if the text asks.

    Returns the `said` flag. Used by every pre- and post-dispatch shape of the
    trailing-step rule so the close behaves identically: announce through the
    existing chat path, mark complete, advance, persist.
    """
    said = _say_if_announce(plan.bot, subtask)
    log.info("[%s] subtask %d has no work of its own (%s): completing at once%s",
             plan.bot, subtask.id, why, " (announced)" if said else "")
    telemetry.push(plan.bot, "trailing_step_complete",
                   f"[{why}] subtask {subtask.id} closed without work")
    subtask.status = "complete"
    subtask.error = None
    plan.advance()
    write(plan)
    return said


def _step(plan: Plan, subtask: Subtask, model: str,
          dispatch_fn: DispatchFn, world_state_fn: WorldStateFn,
          dim_list: list[str] | None = None, cancel_event=None) -> bool:
    """Drive one subtask through one attempt. Returns False if the plan must abort."""
    # Cancel check between attempts: a "stop" that lands while the previous
    # attempt was failing should abort here rather than burn another L3 call.
    if cancel_event is not None and cancel_event.is_set():
        log.info("[%s] subtask %d cancelled before attempt", plan.bot, subtask.id)
        plan.status = "cancelled"
        return False
    # Replay path: a subtask that arrived with pre-baked directives (plan-memory
    # SKILL-only replay) on its first attempt skips the L3 exec call entirely.
    # Retries (attempts > 0) fall through to L3 so failures get intelligent
    # handling.
    if subtask.directives and subtask.attempts == 0 and not subtask.error:
        directives = list(subtask.directives)
        exec_call_id = None
        log.info("[%s] subtask %d dispatching pre-baked directives (0 LLM calls)",
                 plan.bot, subtask.id)
    else:
        # Phase 2 exec
        exec_call_id = None
        try:
            directives, exec_call_id = l3_planner.call_exec(
                model=model, plan=plan, subtask=subtask,
                world_state_summary=world_state_fn(),
                previous_error=subtask.error,
                dimensions=dim_list,
            )
        except Exception as e:
            log.warning("[%s] subtask %d exec failed: %s", plan.bot, subtask.id, e)
            subtask.attempts += 1
            subtask.error = f"exec_call_failed: {e}"
            plan_store.write(plan)
            if subtask.attempts >= MAX_ATTEMPTS:
                if not _replan(plan, subtask, model):
                    plan.status = "failed"
                    return False
            return True

    # Clear-area rewrite (spec: "A promoted reading that removes blocks becomes
    # a volume clear"). Runs HERE, on the directive list call_exec just produced,
    # because that is where directives exist: at promotion time the subtasks
    # carry none. Before _repair_directive / _apply_order_volume, so a
    # synthesised box matching an order-named volume is re-origined onto the
    # order's coordinates by the later pass. The reading was stored on the plan
    # by the promotion (:504); a plan not promoted from a clear_area reading
    # takes today's path unchanged.
    _promoted_reading = plan.meta.get("promoted_from_clarify")
    if isinstance(_promoted_reading, dict):
        directives, _clear_rewrites = _rewrite_clear_area(
            directives, plan.bot, _promoted_reading)
    # Spec: "A clear for a promoted clear_area reading is marked to collect its
    # drops". Right after the rewrite, so a synthesised clear is marked too,
    # and before the directive pipeline; re-asserted after the pipeline below
    # so a normaliser that drops unknown extras cannot lose the mark.
    directives = _mark_clear_collect(directives, plan.bot, _promoted_reading)

    # Validate / repair directives BEFORE dispatch (TELEPORT especially).
    # l2-mcp's flags are collected, not just logged: an `unknown_kind:<KIND>`
    # flag must stop the dispatch below, so the repair pass cannot swallow it.
    flags: list[str] = []
    directives = [_repair_directive(d, plan.bot, dim_list, flags=flags)
                  for d in directives]

    # Prepend CHANNEL directives for any material shortfall (BUILD needs
    # and inventory criteria alike).
    directives = _provision_materials(plan.bot, directives, subtask.criteria or "")

    # Snap a clear/BUILD directive onto the box the order literally names, so the
    # cleared volume AND its verification cover what was asked (12-07 near-miss:
    # the model read the box centre as the min corner and missed the bottom layers).
    directives = _apply_order_volume(directives, _order_volume_from_text(plan.task),
                                     plan.bot)
    # Re-assert the drop-collect mark after the pipeline (spec: the mark
    # survives `_repair_directive` and `_apply_order_volume`; idempotent).
    directives = _mark_clear_collect(directives, plan.bot, _promoted_reading)

    # Read the bot's own dimension once for this attempt (agent._bot_position
    # reads it the same way; this is the L2-usable form). "" when unreadable —
    # every guard below then stays out of the way rather than guessing.
    current_dim = _current_dimension(plan.bot)

    # Spec: Directive Normalization — a plan MUST NOT gain cross-dimension
    # travel the order did not ask for (2026-12 build_hut r4q1/r4q5: an
    # unrequested TELEPORT to the Nether for quartz, never returned from).
    directives, dropped_travel = _drop_unrequested_travel(
        directives, plan.task, current_dim)
    if dropped_travel:
        dests = sorted({str((d.get("extra") or {}).get("dimension"))
                        for d in dropped_travel})
        log.warning("[%s] subtask %d: dropped %d unrequested cross-dimension "
                    "TELEPORT(s) to %s (order names no other dimension; bot is "
                    "in %s)", plan.bot, subtask.id, len(dropped_travel),
                    ",".join(dests), current_dim or "?")
        telemetry.push(plan.bot, "unrequested_travel_dropped",
                       f"[{','.join(dests)}] subtask {subtask.id}")

    # Record the dimension coordinate-dependent directives were grounded in.
    _record_grounding(directives, current_dim)

    # Ground block-at criteria in the actual BUILD orders (finding D1):
    # deterministic derivation, not an LLM rewrite, so the anti-laundering
    # guarantee is untouched.
    derived = _derive_build_criteria(subtask, directives)
    if derived and derived != subtask.criteria:
        log.info("[%s] criteria grounded from BUILD directives: %r -> %r",
                 plan.bot, subtask.criteria, derived)
        subtask.criteria = derived

    # Ground an inventory criterion in the SKILL's actual output (v13): a
    # skill-covered subtask completes with what the skill holds, not the input
    # L3 hallucinated. Runs after build grounding (mutually exclusive kinds).
    grounded = _ground_skill_criteria(subtask, directives)
    if grounded and grounded != subtask.criteria:
        log.info("[%s] criteria grounded from SKILL output: %r -> %r",
                 plan.bot, subtask.criteria, grounded)
        subtask.criteria = grounded

    # Cancel check AFTER the L3 exec call. The check at the top of _step only
    # guards the *start* of an attempt; a "stop" that lands while call_exec is
    # in flight (seconds-long LLM call) is set after that check but before any
    # directive exists. Without this, the directives call_exec just returned —
    # plus any _provision_materials prepended — are dispatched post-cancel and
    # the plan runs on (P7 in-game failure, 2026-09-30).
    if cancel_event is not None and cancel_event.is_set():
        log.info("[%s] subtask %d cancelled after exec call, before dispatch",
                 plan.bot, subtask.id)
        plan.status = "cancelled"
        return False

    subtask.status = "executing"
    subtask.directives = list(directives)
    plan_store.write(plan)

    # An IDLE-only step completes at once (spec: "Subtask Lifecycle State
    # Machine"). The mod's IdleBehavior.tick always returns RUNNING — an IDLE
    # directive is "stand by" and NEVER finishes by design — so dispatching one
    # holds the plan open until DIRECTIVE_MAX_SECONDS (900 s). A planner emits
    # such a step whenever the task asks the bot to SAY something ("mine 16
    # stone and tell me when you have it" -> step 2 "Announce completion in
    # chat." -> IDLE {}), which burned every such trial to the ~618 s timeout.
    # Skip the dispatch; if the step is a say-something step, say it now via the
    # existing chat path. This is deterministic in L2 and leaves the planner
    # prompt untouched (local and frontier models must see the same prompt).
    if directives and all(str(d.get("kind", "")).upper() == "IDLE"
                          for d in directives):
        said = _say_if_announce(plan.bot, subtask)
        log.info("[%s] subtask %d is IDLE-only: completing at once%s",
                 plan.bot, subtask.id, " (announced)" if said else "")
        telemetry.push(plan.bot, "idle_step_complete",
                       f"[idle_only] subtask {subtask.id} closed without dispatch")
        subtask.status = "complete"
        subtask.error = None
        plan.advance()
        plan_store.write(plan)
        return True

    # A trailing IDLE on a step that also owns real work is the same hazard in
    # a mixed shape: [CHANNEL, IDLE] slips past the IDLE-only guard above
    # because not ALL directives are IDLE, the IDLE is dispatched, and
    # IdleBehavior never returns by design — so the step sits until the 900 s
    # directive timeout and the plan is killed mid-dispatch with no criteria
    # evaluated (2026-12 mine_stone r5q1/r5q5). Strip TRAILING IDLE only: the
    # work directives still dispatch and the step is still evaluated, so a
    # CHANNEL that fails or never starts fails the step honestly. An IDLE in
    # the middle is left alone -- it is not what held these trials open, and
    # dropping it would change when the remaining work is ordered after it.
    if directives and not all(str(d.get("kind", "")).upper() == "IDLE"
                              for d in directives):
        stripped = list(directives)
        while stripped and str(stripped[-1].get("kind", "")).upper() == "IDLE":
            stripped.pop()
        if len(stripped) != len(directives):
            log.info("[%s] subtask %d: dropping %d trailing IDLE directive(s) "
                     "after the step's real work",
                     plan.bot, subtask.id, len(directives) - len(stripped))
            telemetry.push(plan.bot, "trailing_idle_stripped",
                           f"[subtask {subtask.id}] "
                           f"{len(directives) - len(stripped)} trailing IDLE")
            directives = stripped

    # A step with no directives to dispatch has no work of its own. When the
    # plan's earlier work is already done, close it now rather than let the
    # criteria fall through to a result-text verdict on an empty result and
    # loop attempt -> replan until the trial deadline (2026-12 smelt_iron).
    if (not directives and _earlier_subtasks_complete(plan, subtask)):
        _close_trailing_step(plan, subtask, "no directives", write=plan_store.write)
        return True

    # A kind outside the known vocabulary is not dispatched (spec: Directive
    # Normalization). The vocabulary is BINDABLE_KINDS — the single source of
    # truth, pinned against l3_planner._VALID_DIRECTIVE_KINDS by
    # test_action_binding. This runs AFTER alias resolution, so EQUIP is
    # already EQUIP_ALL here and still dispatches. A kind only the mod would
    # reject is worse than a wasted L3 call: the mod never starts it, and the
    # criterion for a bot that did nothing can read true ("holdings 0/0").
    # SKILL is exempt although it is in neither list: the planner emits it
    # itself (_collapse_to_skill l3_planner.py:951, _synthesize_skill :238),
    # the prompt tells L3 to prefer it, and _step handles it after dispatch.
    # It dispatches via api.set_directive(b, "SKILL", ...) at agent.py:4129.
    # This exemption is NOT added to the planner's raw-kind vocabulary - SKILL
    # is a dispatch-time shape, not a kind the planner may name freely.
    unknown = [str(d.get("kind", "")).upper() for d in directives
               if isinstance(d, dict)
               and str(d.get("kind", "")).upper() not in BINDABLE_KINDS
               and str(d.get("kind", "")).upper() != "SKILL"]
    # A kind l2-mcp flagged is refused even though l2-mcp is fail-open: its
    # fail-open rule covers being UNREACHABLE, never a directive it flagged.
    unknown += [str(f).split(":", 1)[1].upper() for f in flags
                if str(f).startswith("unknown_kind:")
                and str(f).split(":", 1)[1].upper() not in BINDABLE_KINDS
                and str(f).split(":", 1)[1].upper() != "SKILL"]
    if unknown:
        bad = unknown[0]
        log.warning("[%s] subtask %d not dispatched, unknown kind %s (kinds=%r)",
                    plan.bot, subtask.id, bad, [d.get("kind") for d in directives])
        # A trailing say-step the planner emitted as CHAT is in neither kind
        # vocabulary, so it would be refused, retried and replanned until the
        # trial deadline (2026-12 smelt_iron r4q2: "Tell the player the ingots
        # are ready" as CHAT, x3). When NOTHING in the step is dispatchable and
        # the plan's earlier work is done, the step has no work of its own:
        # close it (and say what it asked) rather than loop. If the step also
        # holds a dispatchable directive, it still has work — fall through to
        # the honest failure below.
        dispatchable = [d for d in directives if isinstance(d, dict)
                        and str(d.get("kind", "")).upper() not in unknown]
        if not dispatchable and _earlier_subtasks_complete(plan, subtask):
            _close_trailing_step(plan, subtask, f"unknown_kind:{bad}",
                                 write=plan_store.write)
            return True
        telemetry.push(plan.bot, "dispatch_never_started",
                       f"[unknown_kind] {bad}")
        subtask.attempts += 1
        subtask.error = f"unknown_kind:{bad}"
        plan_store.write(plan)
        if subtask.attempts >= MAX_ATTEMPTS:
            if not _replan(plan, subtask, model):
                plan.status = "failed"
                return False
        return True

    # Spec: Location-Grounded Steps Stay in Their Dimension. A step whose
    # coordinates were grounded in one dimension cannot be dispatched or judged
    # in another: the same coordinates are different cells. This is a guard,
    # not a heuristic — it holds even when the planner rule above failed,
    # because that rule is prompt-level and the model can ignore it. Not
    # dispatched, failed honestly with both dimensions named (no looping).
    mismatch = _dimension_mismatch(directives, current_dim)
    if mismatch:
        log.warning("[%s] subtask %d not dispatched: %s",
                    plan.bot, subtask.id, mismatch)
        telemetry.push(plan.bot, "dimension_mismatch", f"[not dispatched] {mismatch}")
        subtask.attempts += 1
        subtask.error = mismatch
        plan_store.write(plan)
        if subtask.attempts >= MAX_ATTEMPTS:
            if not _replan(plan, subtask, model):
                plan.status = "failed"
                return False
        return True

    # Spec: A failed named place is not re-issued unchanged. Two checks run
    # before any directive is dispatched:
    #   (1) a CONTAINER_PLACE at a position that has already failed for cause
    #       is NOT re-sent — it is dropped and the step fails honestly with the
    #       place's own reason (so the planner learns "position is not air"),
    #       never silently re-issuing the same directive;
    #   (2) once a position has failed MAX_PLACE_REPLAN_ATTEMPTS times, the
    #       subtask stops: it fails naming the position and the reason and
    #       spends no further attempt on it.
    cap_fail = _cap_reached_named_place(plan, subtask, directives)
    if cap_fail:
        log.warning("[%s] subtask %d: %s", plan.bot, subtask.id, cap_fail)
        telemetry.push(plan.bot, "named_place_capped", cap_fail)
        subtask.status = "failed"
        subtask.attempts = MAX_ATTEMPTS
        subtask.error = cap_fail
        plan_store.write(plan)
        return False
    blocked = _block_reissued_named_place(plan, subtask, directives)
    if len(blocked) != len(directives):
        _reasons = plan.meta.get("failed_named_place_reason") or {}
        _blocked_names = [
            f"{_place_key_str(k)} ({_reasons.get(_place_key_str(k), 'unplaceable')})"
            for d in directives
            if (k := _named_place_key(d)) is not None
            and not any(b is d for b in blocked)
        ]
        # Name each refused position and its recorded reason via subtask.error
        # so the next L3 call sees why its re-issue was refused.
        subtask.error = (
            "CONTAINER_PLACE not re-sent, already failed: "
            + ", ".join(_blocked_names)
            + " — move the bot so the position is within reach and retry, or "
              "pick a different position")
        log.info("[%s] subtask %d: %s", plan.bot, subtask.id, subtask.error)
        if not blocked:
            # Nothing was left to dispatch: the step had only the refused place.
            # Spend the attempt so the bounded retry loop (MAX_ATTEMPTS) and the
            # cap (MAX_PLACE_REPLAN_ATTEMPTS) still terminate it.
            subtask.attempts += 1
            plan_store.write(plan)
            if subtask.attempts >= MAX_ATTEMPTS:
                subtask.status = "failed"
                return False
            subtask.status = "pending"
            plan_store.write(plan)
            return True
        # Some directives survive (e.g. the GOTO the planner added): dispatch
        # them, with the refused place dropped.
        directives = blocked

    # Spec: A coordinate-free store binds to the container the plan placed.
    # Attach the plan-placed position (extra.placed_at) for any coordless
    # CONTAINER_STORE so Java prefers it; a store carrying x/y/z is untouched.
    directives = _attach_plan_placed_pos(plan, subtask, directives)

    # Dispatch each directive via L1. A SKILL proposal carrying an inline spec
    # goes through the validate→refine loop so a mod-side validator rejection
    # is fed back to L3 and the spec is corrected in place before retrying.
    last_result = ""
    dispatched = 0
    started = 0
    for d in directives:
        # Re-check before EVERY dispatch: a stop can land while an earlier
        # directive in this same loop is executing (the mod-side L1 runner
        # polls for chat and cancels its directive, but the orchestrator would
        # otherwise go on to send the next one). This is the second P7 seam.
        if cancel_event is not None and cancel_event.is_set():
            log.info("[%s] subtask %d cancelled mid-dispatch, stopping before %s",
                     plan.bot, subtask.id, d.get("kind"))
            plan.status = "cancelled"
            return False
        try:
            if (str(d.get("kind", "")).upper() == "SKILL"
                    and isinstance(d.get("extra"), dict)
                    and d["extra"].get("spec") is not None):
                last_result = _dispatch_skill_with_refine(
                    d, dispatch_fn, model, plan.bot, cancel_event=cancel_event)
            else:
                last_result = dispatch_fn(d)
        except Exception as e:
            last_result = f"DISPATCH_ERROR: {e}"
            log.warning("[%s] dispatch failed for %s: %s", plan.bot, d.get("kind"), e)
        # Spec: A failed named place is not re-issued unchanged. When THIS
        # directive is a named CONTAINER_PLACE and its result is the wrapper's
        # refusal naming position and reason, record the attempt so a re-issue
        # of the same position is caught before the next dispatch.
        _pkey = _named_place_key(d)
        if _pkey is not None:
            _why = _place_failure_reason(last_result)
            if _why:
                _rec = _record_failed_place(plan, _pkey)
                plan.meta.setdefault("failed_named_place_reason", {})[
                    _place_key_str(_pkey)] = _why
                log.info("[%s] subtask %d: CONTAINER_PLACE at %s failed for cause "
                         "(%s) — attempt %d/%d", plan.bot, subtask.id,
                         _place_key_str(_pkey), _why, _rec,
                         MAX_PLACE_REPLAN_ATTEMPTS)
        dispatched += 1
        if _dispatch_started(last_result):
            started += 1
        # A stop can land while this dispatch (incl. an in-flight SKILL refine
        # call) is running. Abort now rather than evaluate criteria on a result
        # produced after the cancel — this is the third P7 seam.
        if cancel_event is not None and cancel_event.is_set():
            log.info("[%s] subtask %d cancelled after dispatch of %s",
                     plan.bot, subtask.id, d.get("kind"))
            plan.status = "cancelled"
            return False

    # A subtask passes only if at least one of its directives actually started
    # (spec: Directive Normalization). Evaluating criteria on a bot that did
    # nothing is how the 11-13 plan closed "complete" on "holdings 0/0" — a
    # criterion that is true precisely because nothing happened. An attempt
    # with no directives keeps its old behaviour.
    if dispatched and not started:
        reason = last_result if last_result else "dispatch did not start"
        log.warning("[%s] subtask %d: no directive started (%s)",
                    plan.bot, subtask.id, reason)
        # Every directive in this step reached the dispatch layer but none
        # started. When the plan's earlier work is done, the step has no work
        # of its own: close it instead of retrying three times toward a
        # replan (2026-12 smelt_iron r4q5/r3q3 — the dispatch returned a
        # FAILED string, the result-text strategy read it as failure, x3).
        # When earlier work is NOT done, this is a genuine failure and keeps
        # its honest attempts/replan path.
        #
        # "Earlier steps are done" is NOT "this step has nothing to do": a
        # trailing MINE that failed to start is work the plan asked for, and
        # closing it would be a false success (2026-12 lead review of
        # 7ff54e2). So the close needs one more reason, and there are two:
        #
        #   - the step's directives were never work (`_has_no_work_of_its_own`:
        #     empty, all IDLE, or all outside both vocabularies like CHAT);
        #   - the step's own criteria already evaluate True, so the work it
        #     asked for is observably done despite nothing starting.
        #
        # Anything else fails honestly and fast — the attempts/replan path
        # below, which is bounded by MAX_ATTEMPTS.
        if _earlier_subtasks_complete(plan, subtask):
            no_work = _has_no_work_of_its_own(directives)
            met = False if no_work else evaluate_criteria(
                bot_name=plan.bot, subtask=subtask,
                last_result_text=last_result, model=model, plan=plan,
            )[0]
            if no_work or met:
                why = (f"dispatch_never_started:{reason[:60]}" if no_work
                       else f"own_criteria_met:{reason[:60]}")
                _close_trailing_step(plan, subtask, why, write=plan_store.write)
                return True
        telemetry.push(plan.bot, "dispatch_never_started",
                       f"[criteria_skipped] {reason}")
        subtask.attempts += 1
        subtask.error = reason
        plan_store.write(plan)
        if subtask.attempts >= MAX_ATTEMPTS:
            if not _replan(plan, subtask, model):
                plan.status = "failed"
                return False
        return True

    # Evaluate criteria. A coordinate-grounded step whose bot has left that
    # dimension between dispatch and evaluation is not judged at all: the
    # probe would read another dimension's cell (spec: Location-Grounded Steps
    # Stay in Their Dimension). The dimension is re-read here because the bot
    # can travel during the step.
    after_dim = _current_dimension(plan.bot)
    eval_dim = after_dim or current_dim
    mismatch_after = _dimension_mismatch(directives, eval_dim)
    if mismatch_after:
        satisfied, strategy, reason = False, "dimension_mismatch", mismatch_after
    else:
        satisfied, strategy, reason = evaluate_criteria(
            bot_name=plan.bot,
            subtask=subtask,
            last_result_text=last_result,
            model=model,
            plan=plan,
        )
    log.info("[%s] subtask %d criteria: %s (%s) — %s",
             plan.bot, subtask.id, satisfied, strategy, reason)
    # The exact reason string the evaluator produced — the line that has
    # explained every campaign failure this project, now visible in-game.
    telemetry.push(plan.bot, "criteria" if satisfied else "criteria_fail",
                   f"[{strategy}] {reason}")

    # v11 R1: correlate this deterministic outcome to the exec call that
    # produced the directives (plan-memory replay subtasks had no L3 call).
    if exec_call_id:
        trajectory_log.log_outcome(
            call_id=exec_call_id, bot=plan.bot, phase="exec",
            plan_ref=plan.created_at, subtask_id=subtask.id,
            satisfied=satisfied, strategy=strategy, reason=reason,
        )

    if satisfied:
        subtask.status = "complete"
        subtask.error = None
        plan.advance()
        plan_store.write(plan)
        return True

    # Failed this attempt
    subtask.status = "failed"
    subtask.attempts += 1
    subtask.error = reason
    plan_store.write(plan)
    if subtask.attempts < MAX_ATTEMPTS:
        # retry
        subtask.status = "pending"
        plan_store.write(plan)
        return True

    # L4 trigger: attempts exhausted. The system used to replan blindly;
    # now the failure is shown to the player first. A free-text ruling
    # becomes guidance in the replan prompt (it rides subtask.error into
    # the next EXEC call). Timeout falls back to the blind replan.
    import escalation
    ruling = escalation.ask(
        plan.bot, "attempts_exhausted",
        f"Subtask {subtask.id} failed {MAX_ATTEMPTS}x: "
        f"{subtask.description[:80]} — last error: {str(reason)[:80]}",
        options=["replan", "skip subtask", "abort plan"], timeout=90)
    if ruling.get("answered"):
        choice = str(ruling.get("text", "")).strip()
        if choice == "abort plan":
            plan.status = "failed"
            plan_store.write(plan)
            return False
        if choice == "skip subtask":
            subtask.status = "complete"
            subtask.error = "skipped by player ruling"
            plan.advance()
            plan_store.write(plan)
            return True
        if choice and choice != "replan":
            # The overlay may send a JSON envelope: the player EDITED the
            # failing directive field-by-field. The edit becomes explicit
            # replan guidance — "use exactly this directive".
            import json as _json
            try:
                env = _json.loads(choice)
                parts = []
                if isinstance(env, dict):
                    if env.get("directive"):
                        parts.append("player corrected the directive to: "
                                     + _json.dumps(env["directive"]))
                    if env.get("note"):
                        parts.append(str(env["note"]))
                if parts:
                    choice = " | ".join(parts)
            except (ValueError, TypeError):
                pass
            subtask.error = f"{reason} | player guidance: {choice}"
    return _replan(plan, subtask, model)


# Loose aliases the LLM might emit that map to canonical dim ids.
_DIM_ALIASES = {
    "nether": "minecraft:the_nether",
    "the nether": "minecraft:the_nether",
    "the_nether": "minecraft:the_nether",
    "end": "minecraft:the_end",
    "the end": "minecraft:the_end",
    "the_end": "minecraft:the_end",
    "overworld": "minecraft:overworld",
    "minecraft:nether": "minecraft:the_nether",
    "minecraft:end": "minecraft:the_end",
}


# Renamed/wrong mob ids the LLM emits from stale training data.
from criteria_eval import _BLOCK_PATTERN, _CLAUSE_SPLIT, _INVENTORY_PATTERN  # shared criterion grammar
from criteria_eval import is_unbreakable  # unbreakable-cell rule (R2)


def _probe_block(bot_name: str, x: int, y: int, z: int) -> str | None:
    """Block id at (x,y,z), or None if unavailable (fail-open)."""
    try:
        got = api.block_at(bot_name, x, y, z)
        return got.get("block") if isinstance(got, dict) else None
    except Exception:
        return None


def _promote_default_reading(model, bot_name, task, decline, world_state_fn, dim_list):
    """Re-call the planner ONCE with the decline's default reading as a premise.

    Returns the resulting Plan when the re-call yields a runnable plan, else None
    so the caller takes today's failed-plan path. `decline` is the
    PlanClarification whose `default_reading` was already validated present.

    The premise goes through the world-state channel, as the geometry retry does,
    so promotion needs no new call signature and cannot itself be keyed on the
    order text. One call only: a decline that survives promotion does not
    escalate or loop.
    """
    reading = decline.default_reading
    try:
        base_state = world_state_fn() or ""
    except Exception as e:  # noqa: BLE001
        # Promotion must never be worse than asking: a failing world-state read
        # falls back to today's failed-plan path rather than escaping.
        log.warning("[%s] promoted reading could not read world state: %s", bot_name, e)
        return None
    premise = (
        base_state
        + "\n\nSTATED PREMISE — the player has not answered, but you named this "
        "reading yourself and it is safe to act on it. Treat the order as meaning: "
        + reading["what"] + ". Work over a finite extent of " + reading["bound"]
        + ". Do not ask again and do not clarify this point: return the plan you "
        "would execute for that reading, and say in the first subtask which "
        "reading and bound you took."
    )
    try:
        promoted = l3_planner.call_plan(model, bot_name, task, premise,
                                        dimensions=dim_list)
    except l3_planner.PlanClarification as e:
        log.info("[%s] promoted reading still declined (%s); asking instead",
                 bot_name, e.kind)
        return None
    except (l3_planner.PlanValidationError, l3_planner.TruncatedAnswer) as e:
        log.warning("[%s] promoted reading produced no valid plan: %s", bot_name, e)
        return None
    if promoted is None or not promoted.subtasks:
        log.info("[%s] promoted reading returned no subtasks; asking instead", bot_name)
        return None
    # The clear_area rewrite does NOT run here. At promotion time the plan's
    # subtasks carry no directives yet (`directives` is assigned only after the
    # exec call in _step), so a rewrite here is structurally dead. It runs in
    # _step over the directive list call_exec produced, from the reading stored
    # on plan.meta["promoted_from_clarify"].
    return promoted


# Fixed caps for a promoted clear volume. The model's own numbers may only SHRINK
# these; no reading can ask for a bigger dig than this.
CLEAR_AREA_MAX_SIZE = 16
CLEAR_AREA_MAX_HEIGHT = 8
# Upward height used when a clear_area reading names an area (a usable size) but
# no depth: height absent, unreadable, non-positive, or 1. A one-layer box
# anchored at the feet cell clears only the air the bot stands in (r20), so 1
# counts as no depth. An explicit height of 2+ is honoured (clamped to the cap).
CLEAR_AREA_DEFAULT_HEIGHT = 3
# Downward extent for a mining clear (spec: "A mining clear reaches below the
# feet as well as above them"): layers below the feet cell, a NEW key
# `extra.depth_below` (extra.depth is the z-extent and keeps that meaning).
# Default 3 when the reading names none (absent, unreadable, non-positive, 1);
# capped at CLEAR_AREA_MAX_DEPTH like height is capped by CLEAR_AREA_MAX_HEIGHT.
CLEAR_AREA_MAX_DEPTH = 8
CLEAR_AREA_DEFAULT_DEPTH = 3

_UNSET_FEET = object()


def _clear_area_depth(reading):
    """Downward extent (layers below the feet) for a clear_area reading.

    Clamped to CLEAR_AREA_MAX_DEPTH, default CLEAR_AREA_DEFAULT_DEPTH when the
    reading names no usable depth (absent, unreadable, non-positive, or 1 --
    a one-layer downward box removes only the block the bot stands on).
    """
    depth = _clamp_extent((reading or {}).get("depth_below"), CLEAR_AREA_MAX_DEPTH)
    if depth is None or depth == 1:
        depth = CLEAR_AREA_DEFAULT_DEPTH
    return depth


def _bot_feet_cell(bot_name):
    """The bot's feet cell — the first air cell it stands in — or None.

    `position` is a float triple; the feet cell is the block containing it, since
    `range(y, y+height)` (the clear grader) counts from the cell the bot occupies.
    Returns (x, y, z) ints or None when the position cannot be read. None is not
    an error: the caller simply does not synthesise.
    """
    try:
        pos = api.status(bot_name).get("position")
    except Exception:  # noqa: BLE001
        return None
    # The mod serves this as {"x","y","z"} (BotPlayer.formatPos). Accept a
    # 3-sequence too, so a caller or a test that passes either shape works.
    if isinstance(pos, dict):
        try:
            vals = [pos["x"], pos["y"], pos["z"]]
        except KeyError:
            return None
    elif isinstance(pos, (list, tuple)) and len(pos) == 3:
        vals = list(pos)
    else:
        return None
    try:
        fx, fy, fz = (int(math.floor(float(v))) for v in vals)
    except (TypeError, ValueError):
        return None
    return fx, fy, fz


def _clamp_extent(value, cap):
    """The smaller of the model's number and the cap; None when unusable."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    return min(n, cap)


def _clear_area_extents(reading, bot_name):
    """(size, height) for a clear_area reading, or None when nothing synthesises.

    size is the clamped horizontal extent; None when the reading is not
    clear_area or names no usable size. height is the clamped explicit height,
    or CLEAR_AREA_DEFAULT_HEIGHT when the reading names no depth (height absent,
    unreadable, non-positive, or 1 -- a one-layer box at the feet clears only
    air). Logs the reason for every 0 path, as the rewrite always has.
    """
    if not isinstance(reading, dict):
        return None
    if reading.get("bound_kind") != "clear_area":
        # The closed set is enforced by the prompt, not by decoding, so this is
        # where the measurement for whether the field is ever emitted lives.
        # Log the RAW value the model sent, not the normalised one: "other" is
        # what an unrecognised or invented value becomes, and a line saying only
        # "other" would hide exactly the misfire worth seeing.
        log.info("[%s] promoted reading bound_kind=%r; not a clear_area, so no "
                 "clear synthesised", bot_name, reading.get("raw_bound_kind"))
        return None
    size = _clamp_extent(reading.get("size"), CLEAR_AREA_MAX_SIZE)
    if size is None:
        log.info("[%s] clear_area reading has no usable extent; not synthesising",
                 bot_name)
        return None
    height = _clamp_extent(reading.get("height"), CLEAR_AREA_MAX_HEIGHT)
    if height is None or height == 1:
        height = CLEAR_AREA_DEFAULT_HEIGHT
    return size, height


def _rewrite_clear_area(directives, bot_name, reading, feet=_UNSET_FEET):
    """Rewrite the single-block digs in ONE directive list into a volume clear.

    Returns (new_list, rewritten_count); the caller's list is not mutated. Only
    for a reading whose `bound_kind` is `clear_area` with a usable size.
    Anchored at the bot's feet cell read NOW (the rewrite runs in _step, at exec
    time, over the directives call_exec just produced), extending UPWARD only:
    the block the bot stands on and everything below stay outside the volume.
    """
    ext = _clear_area_extents(reading, bot_name)
    if ext is None:
        return directives, 0
    size, height = ext
    if feet is _UNSET_FEET:
        feet = _bot_feet_cell(bot_name)
    if feet is None:
        log.info("[%s] clear_area reading, but bot position unreadable; not "
                 "synthesising", bot_name)
        return directives, 0
    fx, fy, fz = feet
    depth_below = _clear_area_depth(reading)
    # One model (spec): the directive origin is the box MINIMUM -- y0 is
    # depth_below layers BELOW the feet cell -- and extra.height is the box's
    # own full height: the reading's upward `height` plus depth_below layers
    # below it (feet .. feet + height - 1 upward, unchanged). The mod sweeps
    # extra.height layers from the origin. extra.depth stays the z-extent.
    x0, y0, z0 = fx - size // 2, fy - depth_below, fz - size // 2
    box_height = height + depth_below
    out = []
    rewritten = 0
    for d in (directives or []):
        if not isinstance(d, dict):
            out.append(d)
            continue
        kind = str(d.get("kind", "")).upper()
        if kind in ("MINE", "DIG", "EXCAVATE"):
            # Replace the single-block dig with the volume clear the reading
            # described. No regex: the extent is the clamped integer fields.
            ex = d.get("extra") if isinstance(d.get("extra"), dict) else {}
            ex = dict(ex)
            # extra.feet_y carries the bot's real feet y explicitly (spec: the
            # teleport y is never derived from origin.y + depth_below -- once
            # an order box has moved the origin that sum is not the feet cell).
            ex.update({"size": size, "height": box_height, "depth": size,
                       "depth_below": depth_below, "feet_y": fy})
            nd = dict(d)
            nd.update({"kind": "BUILD", "target": "clear",
                       "x": x0, "y": y0, "z": z0, "extra": ex})
            out.append(nd)
            rewritten += 1
        else:
            out.append(d)
    if rewritten:
        log.info("[%s] promoted clear_area synthesised a %dx%d clear at (%d,%d,%d), "
                 "depth_below %d (feet y %d), %d directive(s) rewritten",
                 bot_name, size, size, x0, y0, z0, depth_below, fy, rewritten)
    else:
        # clear_area arrived with a usable extent and a readable position but the
        # list had no single-block dig to rewrite. That is a quiet zero and worth
        # a line: it looks identical to "never fired" in a log that only greps
        # for 'synthesised'.
        log.info("[%s] clear_area reading (raw bound_kind=%r) had no MINE/DIG/"
                 "EXCAVATE directive to rewrite; nothing synthesised", bot_name,
                 reading.get("raw_bound_kind"))
    return out, rewritten


def _mark_clear_collect(directives, bot_name, reading):
    """Mark every BUILD clear on a promoted clear_area plan to collect drops.

    Spec: "A clear for a promoted clear_area reading is marked as a mining
    clear". The discriminator is the promoted reading (`bound_kind` ==
    "clear_area"), never the order text. The markers are `extra.collect =
    "drops"`, `extra.clear_scope = "terrain"` and `extra.depth_below`, all
    strings because the mod's directive extra is Map<String,String>.
    `extra.depth_below` is kept when the directive already carries a usable
    one (the synthesised clear set it from the reading; an order-volume snap
    re-derived it); otherwise it is set from the reading (clamped, default
    CLEAR_AREA_DEFAULT_DEPTH). `extra.feet_y` is the bot's real feet y, read
    here when the directive does not already carry one -- it is the only
    source of a teleport y and is never derived from origin + depth_below.
    `extra.depth` (the z-extent) is never touched.
    Returns a new list; the caller's list is not mutated.
    """
    if not (isinstance(reading, dict)
            and str(reading.get("bound_kind", "")).strip().lower() == "clear_area"):
        return directives
    reading_depth = _clear_area_depth(reading)
    feet = _bot_feet_cell(bot_name) if bot_name else None
    out = []
    marked = 0
    for d in (directives or []):
        if not isinstance(d, dict):
            out.append(d)
            continue
        if (str(d.get("kind", "")).upper() == "BUILD"
                and str(d.get("target", "")).strip().lower() == "clear"):
            nd = dict(d)
            ex = d.get("extra") if isinstance(d.get("extra"), dict) else {}
            ex = dict(ex)
            ex["collect"] = "drops"
            ex["clear_scope"] = "terrain"
            existing = _clamp_extent(ex.get("depth_below"), CLEAR_AREA_MAX_DEPTH)
            if existing is None:
                existing = reading_depth
            ex["depth_below"] = existing
            if "feet_y" not in ex and feet is not None:
                ex["feet_y"] = feet[1]
            nd["extra"] = ex
            out.append(nd)
            marked += 1
        else:
            out.append(d)
    if marked:
        log.info("[%s] clear on a promoted clear_area plan: marked %d BUILD "
                 "clear directive(s) as a mining clear (collect=drops, "
                 "clear_scope=terrain, depth_below)", bot_name, marked)
    return out


def _apply_clear_area(plan, bot_name, reading):
    """Plan-level wrapper: apply the clear-area rewrite to each subtask's list.

    Kept for callers/tests that hold a plan; `_step` uses `_rewrite_clear_area`
    on the directive list it is about to dispatch. Returns the count of
    rewritten directives.
    """
    rewritten = 0
    for st in plan.subtasks:
        out, changed = _rewrite_clear_area(st.directives or [], bot_name, reading)
        # Assign per-subtask, so a subtask that had nothing to rewrite keeps its
        # own directive list untouched.
        if changed:
            st.directives = out
            rewritten += changed
    return rewritten


def _validate_criteria_geometry(plan: Plan) -> list[str]:
    """Find block-at criteria that target provably impossible coordinates —
    positions outside the generated world (void_air). Returns violations."""
    out: list[str] = []
    for st in plan.subtasks:
        for clause in _CLAUSE_SPLIT.split(st.criteria or ""):
            m = _BLOCK_PATTERN.search(clause)
            if not m:
                continue
            bx, by, bz = int(m.group(1)), int(m.group(2)), int(m.group(3))
            block = _probe_block(plan.bot, bx, by, bz)
            if block == "minecraft:void_air":
                out.append(f"subtask {st.id} targets ({bx},{by},{bz}) which is outside the world")
    return out


# Items whose only natural source is an Overworld ore — unobtainable by mining
# in the Nether/End. Gold is deliberately absent (nether gold ore drops it).
_OVERWORLD_ONLY_ITEMS = {
    "minecraft:diamond", "minecraft:diamond_ore", "minecraft:deepslate_diamond_ore",
    "minecraft:emerald", "minecraft:emerald_ore", "minecraft:deepslate_emerald_ore",
    "minecraft:coal", "minecraft:coal_ore", "minecraft:deepslate_coal_ore",
    "minecraft:iron_ingot", "minecraft:iron_ore", "minecraft:deepslate_iron_ore",
    "minecraft:copper_ingot", "minecraft:copper_ore", "minecraft:deepslate_copper_ore",
    "minecraft:lapis_lazuli", "minecraft:lapis_ore", "minecraft:deepslate_lapis_ore",
    "minecraft:redstone", "minecraft:redstone_ore", "minecraft:deepslate_redstone_ore",
}


def _current_dimension(bot_name: str) -> str:
    try:
        return api.status(bot_name).get("dimension", "")
    except Exception:
        return ""


# Kinds whose meaning depends on block coordinates. "Lava at (10,40,10)" is a
# different cell in the overworld and the Nether, so a step of one of these
# kinds grounded in one dimension cannot be judged in another (2026-12:
# build_hut's clear at (0,118,0) was grounded in the Nether, where y=124 is the
# roof, then evaluated in the overworld, and looped on "wanted air").
_COORDINATE_KINDS = {"BUILD", "CLEAR", "DIG", "EXCAVATE", "MINE", "GOTO"}
# Of those, the kinds that are also meaningful bare (search locally).
_SEARCHABLE_KINDS = frozenset({"MINE", "GOTO"})

_GROUNDED_DIM_KEY = "_grounded_dim"


def _has_coordinates(d: dict[str, Any]) -> bool:
    return any(d.get(k) is not None for k in ("x", "y", "z")) or any(
        d.get(k) is not None for k in ("x1", "y1", "z1"))


def _is_coordinate_directive(d: Any) -> bool:
    """True when this one directive's outcome depends on block coordinates.

    BUILD/CLEAR/DIG/EXCAVATE always do. MINE and GOTO only when they were
    issued at coordinates (a bare MINE searches locally and is fine anywhere).
    Anything else (STORE_ALL, COMBAT, SEND_ITEM, CHAT, ...) means the same
    thing in every dimension, so a dimension change must never refuse it:
    an order that legitimately travels would otherwise burn its later steps
    to MAX_ATTEMPTS (reviewer finding 1, dea6bda).
    """
    if not isinstance(d, dict):
        return False
    kind = str(d.get("kind", "")).upper()
    if kind not in _COORDINATE_KINDS:
        return False
    # MINE and GOTO can also be issued bare (search locally), which is
    # dimension-independent; the other kinds only make sense at coordinates.
    return kind not in _SEARCHABLE_KINDS or _has_coordinates(d)


def _is_coordinate_step(directives: list[dict[str, Any]]) -> bool:
    """True when any directive's outcome depends on block coordinates."""
    return any(_is_coordinate_directive(d) for d in directives)


def _record_grounding(directives: list[dict[str, Any]], dim: str) -> None:
    """Stamp the bot's dimension on each coordinate-carrying directive.

    Recorded at derivation time (first sight of the directives), never
    rewritten: the point of the record is what dimension the model's
    coordinates were grounded in. Persisted inside the directive so it
    survives a restart with the plan.
    """
    if not dim:
        return
    for d in directives:
        if (_is_coordinate_directive(d)
                and d.get(_GROUNDED_DIM_KEY) is None):
            d[_GROUNDED_DIM_KEY] = dim


def _dimension_mismatch(directives: list[dict[str, Any]], current: str) -> str | None:
    """Return a reason when a grounded step is being run in another dimension."""
    if not current:
        return None
    for d in directives:
        if not _is_coordinate_directive(d):
            continue
        grounded = d.get(_GROUNDED_DIM_KEY)
        if grounded and grounded != current:
            return (f"dimension_mismatch: step grounded in {grounded} but the bot "
                    f"is in {current}")
    return None


def _drop_unrequested_travel(directives: list[dict[str, Any]], task: str,
                             current: str) -> tuple[list[dict[str, Any]],
                                                    list[dict[str, Any]]]:
    """Drop TELEPORTs to a dimension the order never named (spec: Directive
    Normalization, "A plan MUST NOT gain cross-dimension travel that the order
    did not ask for").

    Returns (kept, dropped). A TELEPORT asks for another dimension when its
    extra.dimension differs from the bot's own; the order asked for that
    dimension only if the order text names it. Rewriting the destination into a
    same-dimension teleport is deliberately NOT done: that would look like
    compliance while moving somewhere the model never asked for.
    """
    kept, dropped = [], []
    task_text = (task or "").lower()
    for d in directives:
        if not isinstance(d, dict) or str(d.get("kind", "")).upper() != "TELEPORT":
            kept.append(d)
            continue
        dest = str((d.get("extra") or {}).get("dimension") or "").strip()
        if not dest or not current or dest == current:
            kept.append(d)
            continue
        # "the nether", "nether", "end", "the end" all name the destination.
        # Tokens of two letters or more, so ordinary words ("to", "in") cannot
        # name a dimension by accident.
        name = dest.split(":", 1)[-1].replace("_", " ")
        tokens = [t for t in name.split() if len(t) >= 2
                  and t not in ("the", "minecraft")]
        named = dest.lower() in task_text or any(
            re.search(rf"\b{re.escape(t)}\b", task_text) for t in tokens)
        if named:
            kept.append(d)
        else:
            dropped.append(d)
    return kept, dropped


def _criterion_impossible(bot_name: str, criteria: str) -> str | None:
    """Reason string if a criterion is provably impossible, else None.

    Three evidence classes: a block-at clause targeting a void position
    (outside the generated world), a block-at clause demanding `air` at a cell
    that is unbreakable (nothing can make it air), or an inventory clause
    demanding an Overworld-only item while the bot stands in the Nether/End
    (diamond-in-the-Nether loops).
    """
    for clause in _CLAUSE_SPLIT.split(criteria or ""):
        m = _BLOCK_PATTERN.search(clause)
        if m:
            bx, by, bz = int(m.group(1)), int(m.group(2)), int(m.group(3))
            want = m.group(4).lower()
            if ":" not in want:
                want = f"minecraft:{want}"
            got = _probe_block(bot_name, bx, by, bz)
            if got == "minecraft:void_air":
                return f"({bx},{by},{bz}) is outside the world"
            # Air demanded at a cell no bot can break (2026-12 build_hut: a
            # clear grounded in the Nether whose top layer met the y=124
            # bedrock roof). This is in-world and unbreakable, which the
            # void_air probe alone never caught, so the D2 gate could not fire
            # and the plan retried to the deadline.
            if want == "minecraft:air" and got and is_unbreakable(got):
                return f"({bx},{by},{bz}) is {got} and cannot be made air"
        m = _INVENTORY_PATTERN.search(clause)
        if m:
            item_id = m.group(2)
            if ":" not in item_id:
                item_id = f"minecraft:{item_id}"
            if item_id in _OVERWORLD_ONLY_ITEMS:
                dim = _current_dimension(bot_name)
                if dim and dim != "minecraft:overworld":
                    return f"{item_id} is Overworld-only, but bot is in {dim}"
    return None


def _blueprint_block_count(target: str, extra: dict) -> int:
    """Approximate blocks a blueprint consumes (for material pre-provisioning)."""
    size = int(extra.get("size", extra.get("length", extra.get("width", 0)) or 0) or 0)
    height = int(extra.get("height", 0) or 0)
    t = target.lower()
    if t == "wall":
        return max(size, 9) * max(height, 3)
    if t == "tower":
        h = height or size or 8
        return max(h, 3) * 8 + 9
    if t == "platform":
        return max(size, 7) ** 2
    if t == "shelter":
        return 96
    if t == "farm":
        return 49
    return 0  # clear and unknowns consume nothing


def _gather_targets(directives: list[dict]) -> set[str]:
    """Item ids this subtask is itself meant to PRODUCE by gathering.

    These must never be pre-provisioned: channelling a gather's own output
    makes the subtask's inventory criterion pass on conjured stock instead of
    on work. Returns fully-qualified ids ("minecraft:stone").

    The MINE/FARM target is a *block* name, so it is mapped to the item it
    drops: a MINE of `stone` produces `cobblestone`. The mapping is a hand-kept
    copy of MineBehavior.resolveDrop, pinned by ParityTest.
    """
    out: set[str] = set()
    for d in directives:
        kind = str(d.get("kind", "")).upper()
        if kind not in ("MINE", "FARM"):
            continue
        target = str(d.get("target", "")).strip()
        if not target:
            continue
        # Guard BOTH ids: the target as written, and the item it actually
        # yields. mine_stone's criterion counts cobblestone (stone's drop),
        # so guarding only "stone" would leave the channel in place.
        for candidate in (target, _drop_for_block(target)):
            if ":" not in candidate:
                candidate = "minecraft:" + candidate
            out.add(candidate)
    return out


def _provision_materials(bot_name: str, directives: list[dict],
                         criteria: str = "") -> list[dict]:
    """Deterministic dependency resolution (round-5 finding: L3 issues quartz
    BUILD orders with empty hands, or hallucinates acquisition recipes like
    smelting netherrack into quartz). Sum each BUILD's material need, check
    inventory, and prepend a CHANNEL for any shortfall — search-then-channel
    enforced by L2, not hoped for from L3."""
    # A SKILL directive covers the whole subtask end-to-end and its leaves own
    # acquisition (SmeltBehavior conjures inputs via XP, etc.). Provisioning a
    # skill-covered subtask just channels a bogus item the skill would have
    # produced itself — skip it.
    if any(str(d.get("kind", "")).upper() == "SKILL" for d in directives):
        return directives
    # Provisioning gives a CONSUMER material it cannot make. It must never
    # pre-fill a PRODUCER: if any directive in this subtask is itself a gather
    # (MINE/FARM), channelling that gather's own target hands the subtask its
    # answer and the gather criterion then passes on conjured stock. Live case
    # (mine_stone, 14x5 smoke): "MINE stone 16" was preceded by
    # "CHANNEL stone 16", the bot held 16 stone it never mined, and the MINE
    # then broke its own stone_bricks wall for zero drops.
    gathered = _gather_targets(directives)
    needs: dict[str, int] = {}
    for d in directives:
        if str(d.get("kind", "")).upper() != "BUILD":
            continue
        target = str(d.get("target", "")).lower()
        extra = d.get("extra") if isinstance(d.get("extra"), dict) else {}
        n = _blueprint_block_count(target, extra)
        if n <= 0:
            continue
        material = str(extra.get("material", "")).strip()
        if not material:
            continue
        if ":" not in material:
            material = "minecraft:" + material
        needs[material] = needs.get(material, 0) + n
    # Inventory criteria are material requirements too (round-6 finding 26:
    # "collect 64 quartz_block" subtasks carry no BUILD directive, so the
    # BUILD-keyed provisioning never fired and Forge/Mystic starved).
    from criteria_eval import _INVENTORY_PATTERN
    for clause in _CLAUSE_SPLIT.split(criteria or ""):
        m = _INVENTORY_PATTERN.search(clause)
        if not m:
            continue
        need, item = int(m.group(1)), m.group(2)
        if ":" not in item:
            item = "minecraft:" + item
        from criteria_eval import ITEM_SYNONYMS
        item = ITEM_SYNONYMS.get(item, item)
        needs[item] = max(needs.get(item, 0), need)
    if not needs:
        return directives
    try:
        # Effective holdings (carried + vault) — provisioning must not
        # re-channel material the bot already owns in its vault.
        inv = api.effective_inventory(bot_name) or {}
        owned: dict[str, int] = {}
        for row in inv.get("inventory", []):
            owned[row.get("item", "")] = owned.get(row.get("item", ""), 0) + int(row.get("count", 0))
    except Exception:
        return directives  # can't check — don't guess
    prepend = []
    for material, needed in needs.items():
        if material in gathered:
            # This subtask gathers it. Channelling here would satisfy the
            # gather criterion with stock the bot never collected.
            log.info("[%s] material pre-provision: skipping %s — this subtask "
                     "gathers it", bot_name, material)
            continue
        short = needed - owned.get(material, 0)
        if short > 0:
            log.info("[%s] material pre-provision: %d more %s needed — channeling in chunks",
                     bot_name, short, material)
            # Chunked: one 240-block channel is ~12 minutes of uninterruptible
            # ritual (round-8 finding: killed Mystic's plan through attempt
            # timeouts). 64-block chunks complete in ~1 min each and partial
            # progress survives a failed attempt.
            while short > 0:
                chunk = min(short, 64)
                prepend.append({"kind": "CHANNEL", "target": material, "count": chunk})
                short -= chunk
    return prepend + directives


# Order text names a box corner-to-corner: "from (-2,116,-2) to (2,120,2)".
# The L3 planner summarises it into a BUILD directive whose x/y/z it may read
# as the box CENTRE rather than the min corner (measured 12-07 rerun: clear_area
# emitted x:0,y:118,z:0 size:5 height:5 for the box (-2,116,-2)-(2,120,2), so the
# mod cleared y 118..122 and 29 of 125 blocks at the bottom two layers stood).
# Re-derive the min corner + extent from the corners the order literally names,
# deterministically, so the directive and its verification agree regardless of
# what the model emitted.
#
# Coordinates may be written as integers or decimals: the eval harness reads
# the surface as a float (read_surface_y returns float(yy + 1)) and fills the
# order via str(), so a live order is 'from (-2, 116.0, -2) to (2, 120.0, 2)'.
# An integer-only pattern silently fails to match those, leaving the snap a
# no-op in every real trial. Accept both, then floor to the block cell.
_ORDER_NUM = r"-?\d+(?:\.\d+)?"
_ORDER_CORNERS_RE = re.compile(
    r"from\s*\(?\s*(" + _ORDER_NUM + r")\s*,\s*(" + _ORDER_NUM + r")\s*,\s*("
    + _ORDER_NUM + r")\s*\)?"
    r"\s*to\s*\(?\s*(" + _ORDER_NUM + r")\s*,\s*(" + _ORDER_NUM + r")\s*,\s*("
    + _ORDER_NUM + r")\s*\)?",
    re.IGNORECASE)


def _order_volume_from_text(task: str) -> dict[str, int] | None:
    """Min corner + extent named by an order like 'from (x0,y0,z0) to (x1,y1,z1)'.

    Coordinates may be decimals ('116.0'); they floor to the block cell.

    Flooring a genuinely fractional corner (e.g. -2.5 -> -3) widens the box by
    up to one cell per axis. That is correct only while the order's corners are
    whole block cells written with a '.0', which is how the eval producer stamps
    them (int anchor +/- int radius, rendered via str). A truly fractional corner
    would need rounding, not flooring; no producer emits one today.
    """
    m = _ORDER_CORNERS_RE.search(task or "")
    if not m:
        return None
    ax, ay, az, bx, by, bz = (math.floor(float(g)) for g in m.groups())
    x0, x1 = min(ax, bx), max(ax, bx)
    y0, y1 = min(ay, by), max(ay, by)
    z0, z1 = min(az, bz), max(az, bz)
    return {"x": x0, "y": y0, "z": z0,
            "size": x1 - x0 + 1, "height": y1 - y0 + 1, "depth": z1 - z0 + 1}


def _apply_order_volume(directives: list[dict], order_volume: dict[str, int] | None,
                        bot_name: str | None = None) -> list[dict]:
    """Snap a clear/BUILD directive's origin to the order's true min corner when
    its extent matches the box the order named. The model reads 'from A to B' and
    may emit either a min corner or a centre; with a matching extent the origin is
    unambiguously the named min corner. A directive naming a different box is left
    untouched so an unrelated build is never dragged onto this order's coords."""
    if not order_volume:
        return directives
    out = []
    for d in directives:
        if not isinstance(d, dict):
            out.append(d)
            continue
        kind = str(d.get("kind", "")).upper()
        target = str(d.get("target", "")).lower()
        extra = d.get("extra") if isinstance(d.get("extra"), dict) else {}
        if kind == "BUILD" and target in ("clear", "excavate", "dig"):
            try:
                size = int(extra.get("size", d.get("size", 0)) or 0)
                height = int(extra.get("height", d.get("height", size)) or size)
                depth_below = int(extra.get("depth_below", 0) or 0)
            except (TypeError, ValueError):
                size = height = depth_below = 0
            if depth_below < 0:
                depth_below = 0
            # extra.height is the box's own full height (a mining clear's
            # upward height + depth_below at synthesis, the order box's height
            # after a snap); a plain clear has depth_below 0 so this is the
            # old height comparison.
            if (size == order_volume["size"]
                    and height == order_volume["height"]):
                nd = dict(d)
                nd["x"], nd["y"], nd["z"] = (order_volume["x"], order_volume["y"],
                                             order_volume["z"])
                ex = dict(extra)
                ex["size"], ex["depth"], ex["height"] = (order_volume["size"],
                                                         order_volume["depth"],
                                                         order_volume["height"])
                # Spec: a mining clear snapped to an order box keeps that box
                # as-is -- the mod's surface search does NOT run on it. The
                # marker is written on every snap so the mod can tell a
                # snapped order box from a synthesised mining clear (whose
                # box the surface anchor computes).
                ex["order_box"] = "1"
                if "depth_below" in extra and "collect" in extra:
                    # Snap of a mining clear: the order's box wins AS-IS --
                    # the swept box is exactly the order's y0..y1, its own
                    # height, never reduced and never extended, whatever the
                    # clamp did to depth_below. depth_below is re-derived as
                    # a hint only (`clamp(feet_y - order_y0, 0, max)`); the
                    # teleport y comes from extra.feet_y, never from origin.y
                    # + depth_below.
                    feet_y = extra.get("feet_y")
                    if feet_y is None:
                        feet = _bot_feet_cell(bot_name) if bot_name else None
                        feet_y = feet[1] if feet is not None else None
                    if feet_y is not None:
                        try:
                            ex["depth_below"] = max(0, min(
                                int(feet_y) - order_volume["y"],
                                CLEAR_AREA_MAX_DEPTH))
                        except (TypeError, ValueError):
                            pass
                    else:
                        # No feet y: depth_below is only a hint (never a
                        # teleport anchor), leave the existing one.
                        ex["depth_below"] = max(0, min(
                            int(ex.get("depth_below", 0) or 0),
                            CLEAR_AREA_MAX_DEPTH))
                nd["extra"] = ex
                out.append(nd)
                continue
        out.append(d)
    return out


def _derive_build_criteria(subtask: Subtask, directives: list[dict]) -> str | None:
    """Ground a block-at criterion in the ACTUAL build orders (finding D1):
    PLAN-time criteria imagine coordinates; the emitted BUILD directives are
    the truth about where material will be placed. Every blueprint places its
    origin block, so 'block at (origin) is (material)' is exact."""
    if not _BLOCK_PATTERN.search(subtask.criteria or ""):
        return None
    # keyed by coordinate: overlapping builds (tower on wall corner) would
    # otherwise demand two different blocks at one position — last build wins
    clauses: dict[tuple, str] = {}
    for d in directives:
        if str(d.get("kind", "")).upper() != "BUILD":
            continue
        x, y, z = int(d.get("x", 0) or 0), int(d.get("y", 0) or 0), int(d.get("z", 0) or 0)
        if x == 0 and y == 0 and z == 0:
            continue  # build-at-bot: origin unknown at dispatch time
        extra = d.get("extra") if isinstance(d.get("extra"), dict) else {}
        if str(d.get("target", "")).lower() in ("clear", "excavate", "dig"):
            # Excavation is verified over the WHOLE volume it asked to clear,
            # not one block at the pocket's centre. A single air sample let a
            # clear report complete while its bottom layers stood (measured on
            # the 12-07 rerun: 29 blocks of 125 remained and the plan still
            # finalized complete). Every cell of the box becomes an air clause;
            # settlement fails on the first non-air cell and names it.
            size = int(extra.get("size", 23) or 23)
            height = int(extra.get("height", size) or size)
            # Spec: "The criterion is the mod-reported count over the swept
            # cells, not the bounding box." A clear with clear_scope=terrain
            # (a mining clear) is judged on the count the mod reports in the
            # clear directive's result: the natural-terrain blocks left in
            # its own per-column sweeps (S(x,z) - depth_below + 1 ..
            # S(x,z) + height_up). The agent cannot know S(x,z), so it never
            # re-derives a box: a bounding-box "no natural terrain" clause
            # would stay False forever on a stray cell, and a feet-anchored
            # box (y 115..121) is not the surface sweep the mod swept. One
            # clause: the mod-reported count is zero.
            if str(extra.get("clear_scope", "")).strip().lower() == "terrain":
                clauses[("terrain_left",)] = "terrain_left == 0"
                continue
            for bx in range(x, x + max(size, 0)):
                for bz in range(z, z + max(size, 0)):
                    for by in range(y, y + max(height, 0)):
                        clauses[(bx, by, bz)] = f"block at ({bx},{by},{bz}) is minecraft:air"
            continue
        material = str(extra.get("material", "minecraft:cobblestone"))
        if ":" not in material:
            material = "minecraft:" + material
        clauses[(x, y, z)] = f"block at ({x},{y},{z}) is {material}"
    return " AND ".join(clauses.values()) if clauses else None


# ── Skill-output grounding (v13) ───────────────────────────────────────────
# A skill-covered subtask completes with the item the skill ends up *holding*,
# not the input L3 hallucinated into the criterion ("inventory has 8
# minecraft:iron_ore_blocks" when mine_and_smelt actually yields
# minecraft:iron_ingot). The mod resolves the output from the skill's node
# tree against its own smelt/drop tables; the agent only checks which criterion
# items are real. Deterministic both halves — no LLM judgment.

_real_item_cache: dict[str, bool] = {}


def _is_real_item(item_id: str) -> bool:
    """True if the mod's item registry contains item_id (exact). Fail-open:
    a registry error returns True (assume real) so grounding can never rewrite
    a criterion onto the wrong item on a transient blip."""
    if item_id in _real_item_cache:
        return _real_item_cache[item_id]
    real = True
    try:
        resp = api.server_items(query=item_id)
        real = item_id in (resp or {}).get("items", [])
    except Exception:
        real = True
    _real_item_cache[item_id] = real
    return real


def _ground_skill_criteria(subtask: Subtask, directives: list[dict]) -> str | None:
    """Rewrite a hallucinated inventory criterion to the SKILL's real output.

    Returns the rewritten criteria string when at least one clause changed, else
    None. Mirrors `_derive_build_criteria`: a deterministic grounding, not an
    LLM rewrite, so the anti-laundering guarantee is untouched."""
    skill_d = next(
        (d for d in directives if str(d.get("kind", "")).upper() == "SKILL"),
        None,
    )
    if skill_d is None:
        return None
    skill_id = str(skill_d.get("target", "")).strip()
    extra = skill_d.get("extra") if isinstance(skill_d.get("extra"), dict) else {}
    if not skill_id:
        return None
    try:
        resp = api.skill_output(skill_id, **{k: str(v) for k, v in extra.items()})
    except Exception as e:
        log.debug("skill output resolve failed (%s): %s", skill_id, e)
        return None
    output = (resp or {}).get("output")
    if not output:
        return None

    from criteria_eval import _INVENTORY_PATTERN, ITEM_SYNONYMS

    rewritten: list[str] = []
    changed = False
    for clause in _CLAUSE_SPLIT.split(subtask.criteria or ""):
        m = _INVENTORY_PATTERN.search(clause)
        if not m:
            rewritten.append(clause)
            continue
        need, item = int(m.group(1)), m.group(2)
        if ":" not in item:
            item = "minecraft:" + item
        item = ITEM_SYNONYMS.get(item, item)
        # A gun skill yields exactly ONE gun. L3 routinely fuses the ammo count
        # onto the gun clause ("inventory has 200 tacz:modern_kinetic_gun"),
        # which can never be satisfied — Axiom channeled SEVEN P90s chasing it.
        # Pin the gun clause to 1 and express the rounds as their own clause.
        if skill_id.startswith("channel_gun"):
            gun_clause = f"inventory has 1 {output}"
            if need != 1 or item != output:
                changed = True
            rewritten.append(gun_clause)
            try:
                ammo = int(str(extra.get("ammo", "0")).strip() or 0)
            except ValueError:
                ammo = 0
            if ammo > 0 and output.startswith("tacz:"):
                rewritten.append(f"inventory has {ammo} tacz:ammo")
                changed = True
            continue
        if item == output or _is_real_item(item):
            rewritten.append(clause)
            continue
        rewritten.append(f"inventory has {need} {output}")
        changed = True
    return " AND ".join(rewritten) if changed else None


# L3-invented BUILD shapes → the mod's real blueprints
_BUILD_SHAPE_ALIASES = {
    "pillar": "tower",
    "watchtower": "tower",
    "gate": "wall",
    "door": "wall",
    "cube": "shelter",
    "keep": "shelter",
    "house": "shelter",
    "fortress": "shelter",
    "excavate": "clear",
    "dig": "clear",
}

_MOB_SYNONYMS = {
    "minecraft:pig_zombie": "minecraft:zombified_piglin",
    "minecraft:zombie_pigman": "minecraft:zombified_piglin",
    "pig_zombie": "minecraft:zombified_piglin",
    "zombie_pigman": "minecraft:zombified_piglin",
    "minecraft:wither_boss": "minecraft:wither",
    "minecraft:snowman": "minecraft:snow_golem",
    "minecraft:villager_golem": "minecraft:iron_golem",
}


def _repair_directive(d: dict[str, Any], bot_name: str, dim_list: list[str] | None,
                      flags: list[str] | None = None) -> dict[str, Any]:
    """Patch common L3 directive mistakes before dispatch. Idempotent.

    Delegates to l2-mcp when L2_MCP_URL is set (authoritative vocabulary
    tables live there); the local logic below is the fail-open bypass."""
    if not isinstance(d, dict):
        return d

    if _L2_MCP_URL:
        try:
            r = requests.post(
                f"{_L2_MCP_URL}/render/normalize_directive",
                json={"directive": d, "dimensions": dim_list},
                timeout=1.5,
            )
            r.raise_for_status()
            rendered = r.json().get("rendered", {})
            nd = rendered.get("directive")
            if isinstance(nd, dict) and nd.get("kind"):
                l2_flags = rendered.get("flags") or []
                if l2_flags:
                    log.info("[%s] l2-mcp flags on %s: %s", bot_name, nd.get("kind"), l2_flags)
                if flags is not None:
                    flags.extend(str(f) for f in l2_flags)
                # L4 seam: l2-mcp DETECTS ambiguity and used to guess anyway
                # — detection without a recipient. The player is the
                # recipient now: candidates go to the inbox, and the ruling
                # replaces the guess. Timeout falls back to the old guess.
                if any(str(f).startswith("ambiguous_item") for f in l2_flags):
                    candidates = ((nd.get("extra") or {}).get("item_candidates")
                                  or [])[:6]
                    if candidates:
                        import escalation
                        ruling = escalation.ask(
                            bot_name, "ambiguous_item",
                            f"'{nd.get('target')}' is ambiguous for {nd.get('kind')}"
                            f" — which did you mean?",
                            options=list(candidates), timeout=90)
                        if ruling.get("answered") \
                                and ruling.get("action") in ("choose", "answer") \
                                and ruling.get("text"):
                            nd["target"] = ruling["text"]
                            log.info("[%s] L4 resolved ambiguity -> %s",
                                     bot_name, nd["target"])
                return nd
        except Exception as e:
            log.debug("l2-mcp normalize bypass (%s)", e)
    kind = str(d.get("kind", "")).upper()
    d["kind"] = kind
    if kind == "EQUIP":
        d["kind"] = "EQUIP_ALL"

    if kind == "SKILL":
        # L3 proposes a new skill with an inline spec. The mod's extra map is
        # Map<String,String> (SkillBehavior.resolveSpec reads `spec` as a JSON
        # string), so normalize an ergonomic nested-object spec + boolean
        # register down to the string contract. A pre-serialized spec passes
        # through unchanged.
        #
        # The prompt invites a BARE node tree ({"type":"sequence","children":…
        # }); SkillSpec.parse requires the full contract {"id", "nodes": {tree}}.
        # Wrap the bare form so the mod accepts it, using the directive's
        # target as the skill id (a spec-provided id wins when present).
        extra = d.get("extra")
        if isinstance(extra, dict):
            spec = extra.get("spec")
            if isinstance(spec, dict):
                if "nodes" not in spec:
                    spec_id = str(spec.get("id") or d.get("target") or "proposed")
                    spec = {"id": spec_id,
                            "nodes": {k: v for k, v in spec.items() if k != "id"}}
                    log.info("[%s] wrapped proposed skill spec -> %s",
                             bot_name, spec_id)
                extra["spec"] = json.dumps(spec)
            if "register" in extra and not isinstance(extra["register"], str):
                extra["register"] = "true" if extra["register"] else "false"

    if kind == "COMBAT":
        tgt = str(d.get("target", "")).strip().lower()
        if tgt in _MOB_SYNONYMS:
            log.info("[%s] mob synonym: %s -> %s", bot_name, tgt, _MOB_SYNONYMS[tgt])
            d["target"] = _MOB_SYNONYMS[tgt]

    if kind == "BUILD":
        # The mod reads the blueprint from `target`; L3 tends to put it in
        # extra.shape (finding B1). Move it over and map invented shapes.
        extra = d.get("extra") if isinstance(d.get("extra"), dict) else {}
        if not d.get("target") and extra.get("shape"):
            d["target"] = str(extra["shape"]).lower()
        if d.get("target"):
            d["target"] = _BUILD_SHAPE_ALIASES.get(
                str(d["target"]).lower(), str(d["target"]).lower())

    if kind == "TELEPORT":
        extra = d.get("extra")
        if not isinstance(extra, dict):
            extra = {}
            d["extra"] = extra
        # Coerce dimension to a known id
        dim = extra.get("dimension") or d.get("dimension")
        if dim:
            key = str(dim).strip().lower()
            canonical = _DIM_ALIASES.get(key, dim)
            if dim_list and canonical not in dim_list:
                # Try matching by suffix (e.g. LLM wrote "the_nether" we have "minecraft:the_nether")
                suffix = canonical.rsplit(":", 1)[-1]
                match = next((d2 for d2 in dim_list if d2.endswith(":" + suffix) or d2 == suffix), None)
                if match:
                    canonical = match
            extra["dimension"] = canonical
        # Reject 0,0,0 with no dimension change — coerce y to surface height
        x = int(d.get("x", 0) or 0)
        y = int(d.get("y", 0) or 0)
        z = int(d.get("z", 0) or 0)
        if x == 0 and z == 0 and y == 0:
            # Safer default: spawn-ish coords above surface
            d["y"] = 70
            log.info("[%s] TELEPORT had 0,0,0 — coerced y to 70", bot_name)
    return d


def _replan(plan: Plan, failed_subtask: Subtask, model: str) -> bool:
    """Try to replan a failed subtask. Returns False if the plan must abort."""
    if failed_subtask.replans >= MAX_REPLANS_PER_SUBTASK:
        log.warning("[%s] subtask %d exhausted replans (%d), failing plan",
                    plan.bot, failed_subtask.id, failed_subtask.replans)
        plan.status = "failed"
        return False
    telemetry.push(plan.bot, "replan",
                   f"replanning subtask {failed_subtask.id} "
                   f"(attempt {failed_subtask.replans + 1}): {str(failed_subtask.error)[:100]}")
    try:
        new_subtask = l3_planner.call_replan(model, plan, failed_subtask)
    except PlanValidationError as e:
        log.warning("[%s] replan refused: %s", plan.bot, e)
        plan.status = "failed"
        return False
    except l3_planner.TruncatedAnswer as e:
        # A replan reply cut off at the token cap is a failed CALL, not a
        # reason to tear down the evaluator (2026-12 build_hut r4q1: "crashed:
        # call_replan hit the token limit ... done_reason=length,
        # eval_count=384"). Contain it here so the subtask spends a replan
        # budget and the plan ends honestly and fast instead of stalling to
        # the trial deadline. _REPLAN_NUM_PREDICT is raised so this is rare,
        # not so it is impossible.
        log.warning("[%s] replan truncated (done at the token cap): %s",
                    plan.bot, e)
        telemetry.push(plan.bot, "replan_truncated",
                       f"subtask {failed_subtask.id}: {str(e)[:120]}")
        plan.status = "failed"
        return False
    new_subtask.replans = failed_subtask.replans + 1
    # A replan may change the approach, never the goalposts: L3 rewrote kill
    # criteria into verifier-dodging synonyms in war-test round 2. Carry the
    # original criterion through verbatim — with ONE evidence-gated exception
    # (finding D2): if the original criterion is PROVABLY impossible (targets
    # a position outside the generated world) and the replacement is not,
    # accept the replacement. Scout burned a whole plan on "air at y=-43".
    if (failed_subtask.criteria or "").strip():
        proposed = (new_subtask.criteria or "").strip()
        if proposed and proposed != failed_subtask.criteria.strip():
            impossible = _criterion_impossible(plan.bot, failed_subtask.criteria)
            if impossible and not _criterion_impossible(plan.bot, proposed):
                # L4 trigger: the evidence gate says the original criterion is
                # provably impossible — but moving a goalpost is the player's
                # call to veto. Timeout accepts (old behavior); only an
                # explicit "keep original" blocks the replacement.
                import escalation
                ruling = escalation.ask(
                    plan.bot, "impossible_criteria",
                    f"Criterion provably impossible ({impossible}): "
                    f"'{failed_subtask.criteria[:70]}' — replace with '{proposed[:70]}'?",
                    options=["accept replacement", "keep original"], timeout=90)
                if ruling.get("answered") and ruling.get("text") == "keep original":
                    log.info("[%s] L4 vetoed criteria replacement — keeping original", plan.bot)
                    new_subtask.criteria = failed_subtask.criteria
                else:
                    log.info("[%s] replan criteria replacement ACCEPTED — original impossible: %s (%r -> %r)",
                             plan.bot, impossible, failed_subtask.criteria, proposed)
            else:
                log.info("[%s] replan tried to rewrite criteria (%r -> %r) — keeping original",
                         plan.bot, failed_subtask.criteria, new_subtask.criteria)
                new_subtask.criteria = failed_subtask.criteria
        else:
            new_subtask.criteria = failed_subtask.criteria
    for i, s in enumerate(plan.subtasks):
        if s.id == failed_subtask.id:
            plan.subtasks[i] = new_subtask
            break
    plan_store.write(plan)
    log.info("[%s] replanned subtask %d (replans=%d)",
             plan.bot, failed_subtask.id, new_subtask.replans)
    return True
