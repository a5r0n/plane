# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The `children` wait: done once the item has blocks and every one of them is closed."""

from plane.db.models import IssueRelation

CLOSED = ("completed", "cancelled")
RELATION_FIELDS = ("blocked_by", "blocking")


class Children:
    name = "children"
    params = ()
    fields = frozenset({"state", "issue", *RELATION_FIELDS})

    def affected(self, row):
        """The items whose wait this row may finish."""
        if row.field == "issue" and row.verb != "deleted":
            return []
        if row.field in ("state", "issue"):  # a blocker moved or was deleted: the items it blocked
            return list(
                IssueRelation.all_objects.filter(related_issue_id=row.issue_id, relation_type="blocked_by")
                .values_list("issue_id", flat=True)
                .distinct()
            )
        return [row.issue_id]  # a relation row lands on both items

    def decide(self, issue_id, params):
        """("done", note), or None while a blocker is open or there is none yet."""
        groups = list(
            IssueRelation.objects.filter(
                issue_id=issue_id,
                relation_type="blocked_by",
                deleted_at__isnull=True,
                related_issue__deleted_at__isnull=True,
            ).values_list("related_issue__state__group", flat=True)
        )
        from plane.ext.models import StepBlock  # imported once the apps are loaded

        steps = [
            at is not None for at in StepBlock.objects.filter(issue_id=issue_id).values_list("closed_at", flat=True)
        ]
        closed = [group in CLOSED for group in groups] + steps
        if closed and all(closed):
            return "done", f"all {len(closed)} {'blocks' if steps else 'blocking items'} closed"
        return None


PLUGINS = {plugin.name: plugin for plugin in (Children(),)}
