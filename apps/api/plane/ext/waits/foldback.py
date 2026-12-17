# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The `foldback` wait: done once the item has nothing left to fold back."""

from django.db import transaction
from django.db.models import OuterRef, Subquery

from plane.utils.exception_logger import log_exception


class Foldback:
    name = "foldback"
    params = ()
    fields = frozenset({"comment", "state", "labels", "issue", "implemented_by", "implements"})

    def affected(self, row):
        recheck(row.workspace_id, row.actor_id)
        return []

    def decide(self, issue_id, params):
        """("done", note), or None while something is left."""
        from plane.ext.knowledge.foldback import is_empty  # it imports the effects, which import the waits

        return ("done", "nothing left to fold back") if is_empty(issue_id) else None


def recheck(workspace_id, actor_id=None):
    """After a write that may empty a list: look again at every item in the workspace that waits on its own.
    Once it's committed, as the write may hold locks that a step write on one of those items waits for."""
    from plane.ext.provenance import current_origin

    origin = current_origin()
    transaction.on_commit(lambda: _look(workspace_id, actor_id, origin), robust=True)


def _look(workspace_id, actor_id, origin):
    from plane.ext.knowledge.foldback import all_empty
    from plane.ext.models import WorkItemStep
    from plane.ext.provenance import ORIGIN
    from plane.ext.waits.core import evaluate

    first = WorkItemStep.objects.filter(issue=OuterRef("issue"), status__in=WorkItemStep.OPEN)
    waiting = WorkItemStep.objects.filter(
        workspace_id=workspace_id,
        status=WorkItemStep.Status.PENDING,
        detail__iregex=r"wait:[ \t]*foldback",
        pk=Subquery(first.order_by(*WorkItemStep.ORDER).values("pk")[:1]),  # only the current step can finish
    )
    ready = all_empty(set(waiting.values_list("issue_id", flat=True)))  # before any of them is locked
    token = ORIGIN.set(origin)  # so the effects it runs count as hops of that write
    try:
        for issue_id in ready:
            try:
                with transaction.atomic():
                    evaluate(issue_id, actor_id)
            except Exception as e:
                log_exception(e)
    finally:
        ORIGIN.reset(token)
