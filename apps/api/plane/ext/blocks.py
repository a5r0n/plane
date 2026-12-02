# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Step-level blocked_by: when a block closes, the loop check, holding an item Blocked while its
current step waits, and the step reads. See FORK.md, Step blocks."""

from collections import deque

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from plane.db.models import Issue, IssueActivity, IssueRelation
from plane.ext.effects import config
from plane.ext.effects.core import CLOSED_GROUPS, Context
from plane.ext.effects.plugins import Assign, State, find_state
from plane.ext.models import ActivityProvenance, BlockHold, StepBlock, WorkItemStep
from plane.ext.provenance import current_origin, record_provenance
from plane.ext.waits import core as waits
from plane.utils.exception_logger import log_exception

AGENT = "effect:blocks"
FINISHED = ("done", "skipped")  # a target step in these closes its blocks; failed doesn't
BLOCK_TYPES = ("blocked_by", "blocking")


def identifier(issue):
    return f"{issue.project.identifier}-{issue.sequence_id}"


def label(issue, step=None):
    return f"{identifier(issue)} {step.title}" if step is not None else identifier(issue)


def item_ref(issue):
    return {"id": str(issue.id), "identifier": identifier(issue), "name": issue.name}


def step_ref(step):
    return None if step is None else {"id": str(step.id), "title": step.title}


def target_closed(issue):
    return issue.deleted_at is not None or (issue.state is not None and issue.state.group in CLOSED_GROUPS)


def satisfied(block):
    """True once the target end is finished: its step done or skipped, or the target item closed or deleted."""
    if target_closed(block.related_issue):
        return True
    return block.related_step is not None and block.related_step.status in FINISHED


def with_ends(queryset):
    return queryset.select_related(
        "issue__project", "issue__state", "step", "related_issue__project", "related_issue__state", "related_step"
    )


def describe(block):
    return f"{label(block.issue, block.step)} waits on {label(block.related_issue, block.related_step)}"


# activity


def log(issue, actor_id, field, verb, comment, other=None, request=None):
    """An activity row on `issue`, stored as the request's or else as Plane's; then the waits react to it."""
    value = identifier(other) if other is not None else None
    row = IssueActivity.objects.create(
        issue_id=issue.id,
        project_id=issue.project_id,
        workspace_id=issue.workspace_id,
        actor_id=actor_id,
        verb=verb,
        field=field,
        old_value=value if verb == "deleted" else None,
        new_value=value if verb != "deleted" else None,
        old_identifier=other.id if other is not None and verb == "deleted" else None,
        new_identifier=other.id if other is not None and verb != "deleted" else None,
        comment=comment,
        epoch=int(timezone.now().timestamp()),
    )
    if request is not None:
        record_provenance([row], request)
    else:
        ActivityProvenance.objects.create(activity=row, channel=ActivityProvenance.Channel.API, client_agent=AGENT)
        waits.on_activity([row])
    return row


def log_pair(block, request, verb, why):
    """A person's change on both items, each seeing it from its own side."""
    text = f"{why}: {describe(block)}"
    log(block.issue, request.user.id, "blocked_by", verb, text, block.related_issue, request)
    log(block.related_issue, request.user.id, "blocking", verb, text, block.issue, request)


def close(block, actor_id):
    block.closed_at = timezone.now()
    block.save(update_fields=["closed_at", "updated_at"])
    end = "closed" if target_closed(block.related_issue) else block.related_step.status
    log(
        block.issue,
        actor_id,
        "blocked_by",
        "updated",
        f"block closed: {label(block.related_issue, block.related_step)} is {end}",
        block.related_issue,
    )


def close_satisfied(issue_id, actor_id, deleted=False):
    """Close the open blocks on `issue_id` whose target end is finished; the waiters they held."""
    waiters = []
    manager = (
        StepBlock.all_objects if deleted else StepBlock.objects
    )  # deleting an item may soft-delete its blocks first
    for block in with_ends(manager.filter(related_issue_id=issue_id, closed_at__isnull=True)):
        block.related_issue = Issue.all_objects.select_related("state", "project").get(pk=block.related_issue_id)
        if satisfied(block):
            close(block, actor_id)
            waiters.append(block.issue_id)
    return waiters


# holding an item Blocked


def current_step(issue_id):
    return (
        WorkItemStep.objects.filter(issue_id=issue_id, status__in=WorkItemStep.OPEN)
        .order_by(*WorkItemStep.ORDER)
        .first()
    )


def holding(issue_id):
    """(the first open block holding the item's current step or the whole item, that step)."""
    current = current_step(issue_id)
    ends = Q(step__isnull=True) | (Q(step=current) if current else Q(pk__in=[]))
    block = with_ends(StepBlock.objects.filter(ends, issue_id=issue_id, closed_at__isnull=True)).order_by(
        "created_at", "id"
    )
    return block.first(), current


def _context(issue, step, actor_id, origin):
    origin = origin or {}
    provenance = {
        "channel": origin.get("channel") or "api",
        "token": origin.get("token"),
        "session": origin.get("session") or "",
        "agent": AGENT,
        "hop": int(origin.get("hop") or 0) + 1,
    }
    return Context(issue, step, actor_id or issue.updated_by_id or issue.created_by_id, provenance)


def sync(issue_id, actor_id=None, origin=None):
    """Blocked while an open block holds the current step of an In Progress item; back to In Progress,
    assigned to that step's actor, once nothing holds it, but only from a Blocked that Plane set."""
    try:
        with transaction.atomic():  # a savepoint: never fails the caller's write
            _sync(issue_id, actor_id, origin if origin is not None else current_origin())
    except Exception as e:
        log_exception(e)


def _sync(issue_id, actor_id, origin):
    names = config.settings().get("blocks") or {}
    issue = Issue.objects.select_related("state", "project").filter(pk=issue_id).first()
    if issue is None or issue.state_id is None:
        return
    blocked = find_state(issue.project_id, names.get("blocked", ""))
    unblocked = find_state(issue.project_id, names.get("unblocked", ""))
    if blocked is None or unblocked is None:
        return
    block, current = holding(issue_id)
    if block is not None and issue.state_id == unblocked.id:
        State().apply(_context(issue, current, actor_id, origin), blocked.name)
        BlockHold.objects.update_or_create(issue_id=issue.id, defaults={"block": block})
        log(issue, actor_id, "blocked_by", "updated", f"set {blocked.name}: {describe(block)}", block.related_issue)
    elif block is None and issue.state_id == blocked.id and BlockHold.objects.filter(issue_id=issue.id).exists():
        ctx = _context(issue, current, actor_id, origin)
        State().apply(ctx, unblocked.name)
        if current is not None and current.actor_id:
            Assign().apply(ctx, str(current.actor_id))
        BlockHold.objects.filter(issue_id=issue.id).delete()
        log(issue, actor_id, "blocked_by", "updated", f"set {unblocked.name}: no open block holds it")


def on_activity(rows):
    """React to rows as they're recorded: a step or state change may close blocks and move their waiters."""
    try:
        with transaction.atomic():
            _react(rows)
    except Exception as e:
        log_exception(e)


def stale(row):
    """True when the item has left the state this row set: it landed after a later change."""
    if row.new_identifier is None:
        return False
    return not Issue.all_objects.filter(pk=row.issue_id, state_id=row.new_identifier).exists()


def _react(rows):
    origin = current_origin() or {}
    for row in rows:
        deleted = row.field == "issue" and row.verb == "deleted"
        if row.field not in ("step", "state") and not deleted:
            continue
        if row.field == "state" and origin.get("agent") != AGENT and not stale(row):
            BlockHold.objects.filter(issue_id=row.issue_id).delete()  # a state Plane didn't set ends its hold
        waiters = close_satisfied(row.issue_id, row.actor_id, deleted)
        if not deleted:
            sync(row.issue_id, row.actor_id, origin)
        for waiter in dict.fromkeys(waiters):
            sync(waiter, row.actor_id, origin)


# loops: a step waits on the step before it and on its block targets


class Graph:
    """Nodes are (item id, step id); an item with no path is (item id, None). A whole waiter end is
    the item's first step, a whole target end its last."""

    def __init__(self, extra=()):
        self.paths = {}
        self.extra = list(extra)

    def path(self, issue_id):
        if issue_id not in self.paths:
            self.paths[issue_id] = list(
                WorkItemStep.objects.filter(issue_id=issue_id)
                .order_by(*WorkItemStep.ORDER)
                .values_list("id", flat=True)
            )
        return self.paths[issue_id]

    def end(self, issue_id, step_id, last):
        if step_id is not None:
            return (issue_id, step_id)
        steps = self.path(issue_id)
        return (issue_id, (steps[-1] if last else steps[0]) if steps else None)

    def edges(self, node):
        issue_id, step_id = node
        steps = self.path(issue_id)
        out = []
        if step_id is not None and step_id in steps and steps.index(step_id) > 0:
            out.append((issue_id, steps[steps.index(step_id) - 1]))
        first = not steps or steps[0] == step_id
        ends = (Q(step_id=step_id) if step_id is not None else Q(pk__in=[])) | (
            Q(step__isnull=True) if first else Q(pk__in=[])
        )
        for related_issue, related_step in StepBlock.objects.filter(
            ends, issue_id=issue_id, closed_at__isnull=True
        ).values_list("related_issue_id", "related_step_id"):
            out.append(self.end(related_issue, related_step, last=True))
        if first:
            for related_issue in (
                IssueRelation.objects.filter(
                    issue_id=issue_id, relation_type="blocked_by", related_issue__deleted_at__isnull=True
                )
                .exclude(related_issue__state__group__in=CLOSED_GROUPS)  # a closed target holds nothing
                .values_list("related_issue_id", flat=True)
            ):
                out.append(self.end(related_issue, None, last=True))
        out += [target for waiter, target in self.extra if waiter == node]
        return out

    def route(self, start, goal):
        """The nodes from start to goal, following waits, or None."""
        before = {start: None}
        queue = deque([start])
        while queue:
            node = queue.popleft()
            if node == goal:
                found = []
                while node is not None:
                    found.append(node)
                    node = before[node]
                return found[::-1]
            for nxt in self.edges(node):
                if nxt not in before:
                    before[nxt] = node
                    queue.append(nxt)
        return None


def _loop_text(nodes):
    issues = {
        i.id: i for i in Issue.all_objects.select_related("project").filter(pk__in={issue_id for issue_id, _ in nodes})
    }
    steps = {s.id: s for s in WorkItemStep.objects.filter(pk__in={step_id for _, step_id in nodes if step_id})}
    names = [label(issues[issue_id], steps.get(step_id)) for issue_id, step_id in nodes]
    return "this would make a loop, each waiting on the next: " + " → ".join(names)


LOOP_LOCK = 25701  # advisory lock namespace for loop checks


def lock_loops(workspace_id):
    """Until commit, make other loop checks in this workspace wait, so two writes can't each miss the other."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s, hashtext(%s))", [LOOP_LOCK, str(workspace_id)])


def find_loop(waiter, step, target, related_step):
    """An error naming the loop a new block would close, or None. Ends are items and steps (or None).
    Call it inside the transaction that writes the block."""
    lock_loops(waiter.workspace_id)
    graph = Graph()
    head = graph.end(waiter.id, step.id if step else None, last=False)
    tail = graph.end(target.id, related_step.id if related_step else None, last=True)
    route = graph.route(tail, head)
    return None if route is None else _loop_text([head, *route])


def path_loop(issue_id):
    """After a path write on `issue_id`: an error naming a loop through one of its step blocks, or None."""
    lock_loops(Issue.all_objects.filter(pk=issue_id).values_list("workspace_id", flat=True).first())
    graph = Graph()
    for block in StepBlock.objects.filter(
        Q(issue_id=issue_id) | Q(related_issue_id=issue_id), closed_at__isnull=True
    ).order_by("created_at", "id"):
        head = graph.end(block.issue_id, block.step_id, last=False)
        tail = graph.end(block.related_issue_id, block.related_step_id, last=True)
        route = graph.route(tail, head)
        if route is not None:
            return _loop_text([head, *route])
    return None


# deleting steps


def ending(step_ids):
    return with_ends(StepBlock.objects.filter(Q(step_id__in=step_ids) | Q(related_step_id__in=step_ids)))


def open_ends(step_ids):
    """An error naming the open blocks these steps end, or None."""
    found = list(ending(step_ids).filter(closed_at__isnull=True).order_by("created_at", "id"))
    if not found:
        return None
    return "these steps end open blocks; remove the blocks first: " + "; ".join(describe(b) for b in found)


def drop_closed(step_ids, request):
    """Delete the closed blocks these steps end, logged on both items."""
    for block in ending(step_ids).filter(closed_at__isnull=False):
        log_pair(block, request, "deleted", "removed a closed block with its step")
        block.delete(soft=False)


# reads


def attach(rows):
    """Add blocked_by (what each step waits on) and blocks (what waits on it) to step rows, in place."""
    by_id = {}
    for row in rows:
        row["blocked_by"], row["blocks"] = [], []
        by_id[str(row["id"])] = row
    if not by_id:
        return rows
    for block in ending(list(by_id)).order_by("created_at", "id"):
        is_open = block.closed_at is None
        if str(block.step_id) in by_id:
            by_id[str(block.step_id)]["blocked_by"].append(
                {"item": item_ref(block.related_issue), "step": step_ref(block.related_step), "open": is_open}
            )
        if str(block.related_step_id) in by_id:
            by_id[str(block.related_step_id)]["blocks"].append(
                {"item": item_ref(block.issue), "step": step_ref(block.step), "open": is_open}
            )
    return rows
