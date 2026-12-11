"""Task 5.1 — classify each failed trial's reason from recorded markers.

The spec (Trial Metrics and Failure Reasons) says a failed trial records
EXACTLY ONE reason from:

    misread_order, asked_to_clarify, bad_plan, action_failed,
    stuck, timeout, harness_error

and that a `harness_error` trial is excluded from success rates and counted
separately.

WHY THIS IS NOT AN LLM CALL
---------------------------
A model asked "why did this fail" invents plausible reasons and varies between
runs. The same log must yield the same reason every time, and it must be
checkable by a reader who has only the log. So every reason below is a
membership test over fields the producer already wrote.

PRIORITY IS THE WHOLE DESIGN
----------------------------
More than one marker can be present in one failure (a plan that closed
`failed` AND had an unsatisfied outcome). The order is fixed and documented so
the reason is deterministic. It runs most-specific first:

    harness_error   the harness could not measure the trial at all
    asked_to_clarify the bot asked a question instead of planning
    bad_plan        no usable plan was produced (parse error / failed close)
    misread_order   a plan was produced but for something else
    stuck           the bot exceeded the time budget for one directive
    timeout         the trial's own deadline expired
    action_failed   a plan ran and its own criterion was not met

`misread_order` is the one reason no trajectory field alone can establish: the
log records the plan's task text, not the order text it was derived from. So it
is decided by comparing the plan's recorded task against the order the harness
submitted — a caller that does not pass the order cannot get this reason, and
this module says so rather than guessing it.
"""
from __future__ import annotations

from dataclasses import dataclass

# The seven reasons, in the spec's order. Kept as a tuple so a test can assert
# the classifier can never emit anything outside it.
REASONS = (
    "misread_order",
    "asked_to_clarify",
    "bad_plan",
    "action_failed",
    "stuck",
    "timeout",
    "harness_error",
    # A two-order trial (o3) whose SETUP order did not complete. Its own cause,
    # not `harness_error`: the harness worked, but the precondition the order
    # under test presupposes was never established, so grading that order would
    # measure the bot on something it was never given. Kept distinct so the
    # table shows a setup fault rather than an o3 behaviour failure.
    "setup_clear_failed",
)

# Reasons that mean the trial measured nothing about the bot. The spec requires
# these be excluded from success rates and counted separately; the flag lives
# next to the reason so a caller cannot forget which ones those are.
_NOT_MEASURED = frozenset({"harness_error", "setup_clear_failed"})


@dataclass(frozen=True)
class Why:
    reason: str
    detail: str
    # True when a clarify was promoted into the plan that then failed. It does
    # not change WHICH of the seven reasons applies -- a promoted trial still
    # failed as bad_plan/action_failed/etc. -- but it renders as the label
    # "promoted; <reason>" so a promoted trial is never read as a plain ask.
    promoted: bool = False

    def __post_init__(self):
        # A typo in a reason string would otherwise silently become an eighth
        # category that every downstream table ignores.
        if self.reason not in REASONS:
            raise ValueError(f"reason {self.reason!r} is not one of {REASONS}")

    @property
    def label(self) -> str:
        """The cause as shown in reports: 'promoted; <reason>' after a promote."""
        return f"promoted; {self.reason}" if self.promoted else self.reason

    @property
    def measured(self) -> bool:
        """False when the trial measured the harness, not the bot."""
        return self.reason not in _NOT_MEASURED


def _plan_tasks(records: list[dict]) -> list[str]:
    """The task text on each plan log_call, normalised for comparison."""
    got = []
    for r in records:
        if r.get("type") != "call" or r.get("phase") != "plan":
            continue
        parsed = r.get("parsed")
        if isinstance(parsed, dict):
            t = parsed.get("task")
            if isinstance(t, str) and t.strip():
                got.append(t.strip().lower())
    return got


def _declined(records: list[dict]) -> str | None:
    """'clarify'/'refuse' if L3 declined, from the recorded parsed payload.

    `l3_planner.py:637` logs the raw payload for a decline with `parsed` holding
    `kind`, so the marker is in the trajectory and not only in a log line.
    """
    for r in records:
        if r.get("type") != "call":
            continue
        parsed = r.get("parsed")
        if isinstance(parsed, dict) and parsed.get("kind") in ("clarify", "refuse"):
            return parsed["kind"]
    return None


def _promoted(records: list[dict]) -> bool:
    """True if a clarify was promoted into a plan that then ran.

    Only a CLARIFY can promote -- a refuse is not answerable, so it always ends
    at the ask (plan_orchestrator gates promotion on kind == "clarify"). And the
    promote re-planned the clarify's stated reading and ran THAT plan, so a
    subtask-carrying close follows it. Both halves are required: a refuse with
    any close stays an ask, and a bare clarify whose own failed close is the
    only close (subtasks_total 0) did not act either.
    """
    kinds = [r.get("parsed", {}).get("kind")
             for r in records
             if r.get("type") == "call" and isinstance(r.get("parsed"), dict)]
    if "clarify" not in kinds:
        return False
    return any(r.get("type") == "plan_close"
               and int(r.get("subtasks_total") or 0) > 0
               for r in records)


def _close_status(records: list[dict]) -> str | None:
    closes = [r for r in records if r.get("type") == "plan_close"]
    if not closes:
        return None
    # Same rule as metrics: the LAST close wins if a ref closed more than once.
    return str(closes[-1].get("status") or "").lower() or None


def _has_parse_error(records: list[dict]) -> bool:
    return any(r.get("type") == "call" and r.get("parse_error") for r in records)


def _outcomes(records: list[dict]) -> list[dict]:
    return [r for r in records if r.get("type") == "outcome"]


def classify(records: list[dict], *, order_text: str | None = None,
             log_lines: list[str] | None = None,
             timed_out: bool = False) -> Why:
    """Return the ONE reason this trial failed, plus the marker that decided it.

    `records` are trajectory records for one trial; `log_lines` are the agent's
    own log lines for the same window (used only for the `stuck` marker, which
    the agent prints rather than writing to the trajectory); `order_text` is
    what the harness submitted, needed only to detect `misread_order`.
    """
    lines = log_lines or []

    # 1. harness_error — the harness itself could not measure. Checked first
    #    because every other verdict rests on the harness having worked.
    if any("OrderRejected" in ln or "HarnessError" in ln for ln in lines):
        return Why("harness_error", "the harness raised before it could score")
    if not records:
        return Why("harness_error",
                   "no trajectory records for this trial: nothing was measured")

    # 2. asked_to_clarify — the bot chose to ask rather than plan.
    #
    # Unless a promote followed: a clarify that carried a default_reading is
    # re-planned as that reading and RUN (plan.meta["promoted_from_clarify"] is
    # set on the plan that resulted). In that case the trial did not end at the
    # ask -- the bot planned and acted -- so the cause must say what the plan
    # then did, not "asked_to_clarify". Only a decline with no promoted plan
    # behind it is still an ask.
    kind = _declined(records)
    promoted = bool(kind) and _promoted(records)
    if kind and not promoted:
        # The source spec lists one cause for "the bot asked instead of
        # planning"; a REFUSAL is the same decision (the bot declined the
        # order) and takes the same cause, with its kind kept in the detail.
        return Why("asked_to_clarify", f"L3 returned kind={kind!r}")

    # Everything below is the plan's own outcome. When a promote was involved,
    # the outcome stays one of the seven reasons (so tallies keep working) but
    # the detail LEADS with "promoted; " so a promoted trial is never read as a
    # plain ask or plain plan failure: the decision that produced the plan
    # changes what the failure means to the reader.
    why = _classify_plan(records, lines, timed_out, order_text)
    if promoted:
        return Why(why.reason, f"promoted the clarify's reading; {why.detail}",
                   promoted=True)
    return why


def _classify_plan(records, lines, timed_out, order_text) -> Why:
    """The plan's own outcome, once it is settled that this was not a bare ask."""

    # 3. bad_plan — a plan was attempted and produced nothing usable.
    status = _close_status(records)
    if _has_parse_error(records):
        return Why("bad_plan", "an L3 plan call recorded a parse_error")
    if status == "failed":
        return Why("bad_plan", "the plan closed with status='failed'")

    # 4. misread_order — a plan exists, but for a different task.
    if order_text is not None:
        plans = _plan_tasks(records)
        want = order_text.strip().lower()
        if plans and all(want not in p and p not in want for p in plans):
            return Why("misread_order",
                       f"the plan's task {plans[0]!r} does not match the order "
                       f"{want!r}")

    # 5. stuck — the agent itself cancelled a directive as stuck.
    for ln in lines:
        if "cancelling as stuck" in ln or "(L1 behavior stuck)" in ln:
            return Why("stuck", ln.strip()[:200])

    # 6. timeout — the harness's own deadline expired.
    if timed_out:
        return Why("timeout", "the trial's deadline expired before a close")

    # 7. action_failed — a plan ran and its criterion was not met.
    outs = _outcomes(records)
    unmet = [o for o in outs if not o.get("satisfied")]
    if unmet:
        first = unmet[0]
        return Why("action_failed",
                   f"{len(unmet)} unsatisfied outcome(s); first strategy="
                   f"{first.get('strategy')!r}")

    # A close that is not 'failed' but has subtasks outstanding is still an
    # action failure: the bot stopped without meeting its own criterion.
    return Why("action_failed",
               f"plan closed status={status!r} with no satisfied outcome")


def summarise(reasons: list[Why]) -> dict:
    """Counts per reason, plus the harness_error exclusion the spec requires."""
    counts = {r: 0 for r in REASONS}
    for w in reasons:
        counts[w.reason] += 1
    measured = [w for w in reasons if w.measured]
    return {
        "reasons": counts,
        "total": len(reasons),
        "harness_errors": counts["harness_error"],
        # A success rate must be computed over THIS denominator, not over
        # `total`: a harness error measured nothing about the bot.
        "measured_total": len(measured),
    }
