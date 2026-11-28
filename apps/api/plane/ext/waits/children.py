# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The `children` wait: done once the item has blockers and every one of them is closed."""

from plane.db.models import IssueRelation

CLOSED = ("completed", "cancelled")
RELATION_FIELDS = ("blocked_by", "blocking")


class Children:
    name = "children"
    params = ()
    fields = frozenset({"state", *RELATION_FIELDS})

    def affected(self, row):
        """The items whose wait this row may finish."""
        if row.field == "state":  # a blocker moved: the items it blocks
            return list(
                IssueRelation.objects.filter(
                    related_issue_id=row.issue_id, relation_type="blocked_by", deleted_at__isnull=True
                ).values_list("issue_id", flat=True)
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
        if groups and all(group in CLOSED for group in groups):
            return "done", f"all {len(groups)} blocking items closed"
        return None


PLUGINS = {plugin.name: plugin for plugin in (Children(),)}
