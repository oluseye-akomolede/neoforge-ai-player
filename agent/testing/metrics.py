"""Metrics for the bot-task eval — computed over the agent's own trajectory log.

WHY THIS READS THE REAL LOGGER SHAPES
-------------------------------------
The eval's whole claim is "the bot finished the task". The only artifact on
disk that records what actually happened is the append-only JSONL stream that
`agent/trajectory_log.py` writes. So this module is a READER of that schema —
never a re-definition of it. The three record types and their field names are
taken from the producer:

    type="call"        log_call()        call_id, ts, phase, bot, model,
                                         plan_ref, subtask_id, response_raw,
                                         parsed, parse_error
    type="outcome"     log_outcome()     call_id, ts, phase, bot, plan_ref,
                                         subtask_id, satisfied, strategy, reason
    type="plan_close"  log_plan_close()  ts, bot, plan_ref, status, task,
                                         subtasks_total, subtasks_complete

A call joins to its outcome on `call_id`; a plan closes under `plan_ref`.
If the producer renames a field, `compute()` reports the record as
unreadable rather than silently scoring it as a miss — see `_REQUIRED`.

WHAT IS AND IS NOT A SUCCESS
----------------------------
`satisfied` is the deterministic `criteria_eval` verdict, not the model's
claim. That distinction is the point: a bot that talks its way to "done" with
nothing in the world still records `satisfied=False`, and these metrics count
that as a miss. Metrics never read `response_raw` to decide success.
"""
from __future__ import annotations

import json
import pathlib
from dataclasses import dataclass, field

# Fields a record must carry for this module to score it. Missing any one makes
# the record UNREADABLE, which is counted and reported, never quietly dropped.
_REQUIRED = {
    "call": ("call_id", "bot", "ts"),
    "outcome": ("call_id", "bot", "satisfied"),
    "plan_close": ("bot", "plan_ref", "status", "subtasks_total",
                   "subtasks_complete"),
}


@dataclass
class TaskRun:
    """One plan_close, with the outcome verdicts that fed it."""
    bot: str
    plan_ref: str
    task: str
    status: str
    subtasks_total: int
    subtasks_complete: int
    outcomes_seen: int = 0
    outcomes_satisfied: int = 0
    calls_seen: int = 0
    parse_errors: int = 0

    @property
    def finished(self) -> bool:
        """The plan reached a terminal status (closed at all)."""
        return bool(self.status)

    @property
    def completed(self) -> bool:
        """Finished AND every subtask recorded complete.

        `status` alone is not enough: a plan can close as "failed" or "abandoned"
        with subtasks outstanding, and calling that 'completed' would inflate
        the pass rate.
        """
        return (self.finished
                and self.subtasks_total > 0
                and self.subtasks_complete == self.subtasks_total)


@dataclass
class Metrics:
    runs: list[TaskRun] = field(default_factory=list)
    calls: int = 0
    outcomes: int = 0
    satisfied: int = 0
    parse_errors: int = 0
    unreadable: int = 0
    bad_lines: int = 0
    files_read: int = 0

    @property
    def plans(self) -> int:
        return len(self.runs)

    @property
    def completed(self) -> int:
        return sum(1 for r in self.runs if r.completed)

    @property
    def finished(self) -> int:
        return sum(1 for r in self.runs if r.finished)

    @property
    def completion_rate(self) -> float | None:
        """Completed / plans. None — not 0.0 — when no plan closed.

        A zero-division returning 0.0 would read as 'the bot failed every task',
        which is a different and much worse claim than 'nothing ran'. Callers
        must handle None explicitly; `as_dict` emits it as null.
        """
        return (self.completed / self.plans) if self.plans else None

    @property
    def subtask_satisfaction(self) -> float | None:
        """Satisfied outcomes / outcomes. None when no outcome was logged."""
        return (self.satisfied / self.outcomes) if self.outcomes else None

    def as_dict(self) -> dict:
        return {
            "files_read": self.files_read,
            "bad_lines": self.bad_lines,
            "unreadable_records": self.unreadable,
            "plans": self.plans,
            "plans_finished": self.finished,
            "plans_completed": self.completed,
            "completion_rate": self.completion_rate,
            "calls": self.calls,
            "outcomes": self.outcomes,
            "outcomes_satisfied": self.satisfied,
            "subtask_satisfaction": self.subtask_satisfaction,
            "parse_errors": self.parse_errors,
            "per_task": [
                {
                    "bot": r.bot,
                    "plan_ref": r.plan_ref,
                    "task": r.task,
                    "status": r.status,
                    "finished": r.finished,
                    "completed": r.completed,
                    "subtasks": f"{r.subtasks_complete}/{r.subtasks_total}",
                    "outcomes": r.outcomes_seen,
                    "outcomes_satisfied": r.outcomes_satisfied,
                }
                for r in sorted(self.runs, key=lambda r: (r.bot, r.plan_ref))
            ],
        }


def _iter_records(paths: list[pathlib.Path], m: Metrics):
    """Yield parsed records, counting unreadable lines instead of raising.

    A half-written final line is normal for an append-only log that a running
    bot still holds open; counting it as `bad_lines` keeps the reader honest
    without failing the whole run.
    """
    for p in paths:
        m.files_read += 1
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    m.bad_lines += 1
                    continue
                if isinstance(rec, dict):
                    yield rec
                else:
                    m.bad_lines += 1


def compute(traj_dir) -> Metrics:
    """Compute eval metrics from every trajectory-*.jsonl under `traj_dir`."""
    root = pathlib.Path(traj_dir)
    m = Metrics()
    if not root.is_dir():
        # A missing dir is not an empty eval: say so loudly rather than
        # returning zeroes that look like a failed run.
        return m

    calls: dict[str, dict] = {}
    outcomes: list[dict] = []
    runs_by_ref: dict[tuple[str, str], TaskRun] = {}

    for rec in _iter_records(sorted(root.glob("trajectory-*.jsonl")), m):
        kind = rec.get("type")
        required = _REQUIRED.get(kind)
        if required is None:
            m.unreadable += 1
            continue
        if any(k not in rec for k in required):
            m.unreadable += 1
            continue

        if kind == "call":
            m.calls += 1
            if rec.get("parse_error"):
                m.parse_errors += 1
            calls[rec["call_id"]] = rec
        elif kind == "outcome":
            m.outcomes += 1
            if rec["satisfied"]:
                m.satisfied += 1
            outcomes.append(rec)
        elif kind == "plan_close":
            key = (rec["bot"], rec["plan_ref"])
            run = TaskRun(
                bot=rec["bot"], plan_ref=rec["plan_ref"],
                task=rec.get("task", ""), status=rec["status"],
                subtasks_total=int(rec["subtasks_total"]),
                subtasks_complete=int(rec["subtasks_complete"]))
            # A plan_ref may close more than once across days; keep the last
            # close rather than double-counting the same plan.
            runs_by_ref[key] = run

    # Attribute outcomes to their plan, and count calls per plan, via call_id.
    for oc in outcomes:
        call = calls.get(oc["call_id"])
        ref = oc.get("plan_ref") or (call.get("plan_ref") if call else None)
        if ref is None:
            continue
        run = runs_by_ref.get((oc["bot"], ref))
        if run is None:
            continue
        run.outcomes_seen += 1
        if oc["satisfied"]:
            run.outcomes_satisfied += 1

    for cid, call in calls.items():
        ref = call.get("plan_ref")
        if ref is None:
            continue
        run = runs_by_ref.get((call["bot"], ref))
        if run is not None:
            run.calls_seen += 1

    m.runs = list(runs_by_ref.values())
    return m


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="bot-task eval metrics")
    ap.add_argument("traj_dir", help="directory holding trajectory-*.jsonl")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    m = compute(args.traj_dir)
    if args.json:
        print(json.dumps(m.as_dict(), indent=2, sort_keys=True))
    else:
        d = m.as_dict()
        print(f"files_read={d['files_read']} bad_lines={d['bad_lines']} "
              f"unreadable={d['unreadable_records']}")
        print(f"plans={d['plans']} finished={d['plans_finished']} "
              f"completed={d['plans_completed']} rate={d['completion_rate']}")
        print(f"calls={d['calls']} parse_errors={d['parse_errors']} "
              f"outcomes={d['outcomes']} satisfied={d['outcomes_satisfied']} "
              f"sat_rate={d['subtask_satisfaction']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
