# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The CI verdict for one PR head, from its hidden `checks` rows."""

from plane.ext.github.events import FAILED

SETTLE = 30  # seconds after the last completion before a verdict is written
PASSED, FAILED_VERDICT, DIDNT_RUN = "passed", "failed", "didn't run"
PENDING = "pending"


def _attempt(data):
    return data.get("attempt") or 1


def _collect(checks):
    runs, jobs, statuses = {}, {}, {}
    for _, data in checks:
        kind = data.get("kind")
        if kind == "run":
            run_id, attempt = data.get("id"), _attempt(data)
            current = runs.get(run_id)
            # a newer attempt replaces the run; within one attempt, completed wins whatever the order
            if (
                current is None
                or attempt > _attempt(current)
                or (attempt == _attempt(current) and data.get("status") == "completed")
            ):
                runs[run_id] = data
        elif kind == "job":
            jobs[data.get("id")] = data
        elif kind == "status":
            context = data.get("context")
            if context not in statuses or (data.get("at") or "") >= (statuses[context].get("at") or ""):
                statuses[context] = data
    return runs, jobs, statuses


def _newest_runs(runs):
    """Only the newest run of each workflow and trigger counts; returns the kept runs and the dropped run ids."""
    newest = {}
    for run_id, run in runs.items():
        key = (run.get("workflow_id") or run.get("name"), run.get("event"))
        if key not in newest or (run_id or 0) > (newest[key] or 0):
            newest[key] = run_id
    kept = set(newest.values())
    return {i: r for i, r in runs.items() if i in kept}, {i for i in runs if i not in kept}


def tally(checks):
    """checks: [(created_at, data)] oldest first.

    Returns None (no CI), (PENDING, None, None, None) or (verdict, failed names, the red conclusions,
    the number of passed checks). Both count checks (a job within its run, a status by context), at each
    run's latest attempt.
    """
    runs, jobs, statuses = _collect(checks)
    if not runs and not jobs and not statuses:
        return None
    runs, dropped = _newest_runs(runs)
    jobs = {i: j for i, j in jobs.items() if j.get("run_id") not in dropped}
    # a run's latest attempt, which jobs may show before the run's own events do
    latest = {}
    for job in jobs.values():
        latest[job.get("run_id")] = max(latest.get(job.get("run_id"), 0), _attempt(job))
    for run_id, run in runs.items():
        latest[run_id] = max(latest.get(run_id, 0), _attempt(run))
    # GitHub sends no `requested` for a re-run, so a newer attempt seen through its jobs is still running
    if any(run.get("status") != "completed" or _attempt(run) < latest[run_id] for run_id, run in runs.items()):
        return (PENDING, None, None, None)
    if any(status.get("state") == "pending" for status in statuses.values()):
        return (PENDING, None, None, None)

    # keyed by check, not name: jobs named alike in different workflows are different checks
    failed, reds, passed = {}, set(), set()
    for job in jobs.values():
        if _attempt(job) != latest[job.get("run_id")]:
            continue
        if job.get("conclusion") in FAILED:
            failed[("job", job.get("run_id"), job.get("name"))] = job.get("name")
            reds.add(job.get("conclusion"))
        elif job.get("conclusion") == "success":
            passed.add(("job", job.get("run_id"), job.get("name")))
    for run_id, run in runs.items():
        if run.get("conclusion") in FAILED:
            reds.add(run.get("conclusion"))
            named = any(
                j.get("run_id") == run_id and j.get("conclusion") in FAILED and _attempt(j) == latest[run_id]
                for j in jobs.values()
            )
            if not named:
                failed[("run", run_id)] = run.get("name")
        elif run.get("conclusion") == "success" and not any(
            j.get("run_id") == run_id and j.get("conclusion") == "success" and _attempt(j) == latest[run_id]
            for j in jobs.values()
        ):
            passed.add(("run", run_id))  # a green run counts once, through its jobs when it has some
    for context, status in statuses.items():
        if status.get("state") in FAILED:
            failed[("status", context)] = context
            reds.add(status.get("state"))
        elif status.get("state") == "success":
            passed.add(("status", context))
    passed = len(passed - failed.keys())
    failed = sorted(failed.values())
    if failed:
        return (FAILED_VERDICT, failed, reds, passed)
    return (PASSED, [], reds, passed) if passed else (DIDNT_RUN, [], reds, 0)


def line(result, failed):
    if result == FAILED_VERDICT:
        return "CI failed: " + ", ".join(dict.fromkeys(failed))
    return f"CI {result}"
