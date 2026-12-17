# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The effects a step's outcome may run: state, assign, comment and baseline."""

import logging
import uuid
from html import escape

from django.utils import timezone

log = logging.getLogger("plane.ext.effects")

WAIT_SOURCE = "squadron:wait"  # external_source of a comment holding a wait's note


class EffectError(ValueError):
    pass


def find_state(project_id, name):
    from plane.db.models import State

    states = State.objects.filter(project_id=project_id)
    return states.filter(name=name).first() or states.filter(name__iexact=name).first()


def find_member(project_id, value):
    """The user id of an active project member or admin named by id or display name, else None."""
    from plane.db.models import ProjectMember

    members = ProjectMember.objects.filter(
        project_id=project_id,
        is_active=True,
        member__is_active=True,
        role__gte=15,  # guests can't be assigned
    )
    try:
        found = members.filter(member_id=uuid.UUID(value))
    except ValueError:
        found = members.filter(member__display_name=value)
    return found.values_list("member_id", flat=True).first()


class State:
    name = "state"
    takes_value = True
    outcomes = ("done", "failed")

    def check(self, value, project_id):
        if find_state(project_id, value) is None:
            raise EffectError(f"state={value}: no such state in this project")

    def apply(self, ctx, value):
        state = find_state(ctx.issue.project_id, value)
        if state is None:
            log.warning("effect state=%s skipped on %s: no such state", value, ctx.issue.id)
            return
        if ctx.issue.state_id == state.id:
            return
        current = {"state_id": str(ctx.issue.state_id) if ctx.issue.state_id else None}
        ctx.issue.state = state
        ctx.issue.updated_by_id = ctx.actor_id
        ctx.issue.save(disable_auto_set_user=True)
        ctx.publish_issue({"state_id": str(state.id)}, current)


class Assign:
    name = "assign"
    takes_value = True
    outcomes = ("done", "failed")
    RELATIVE = {"next": 1, "previous": -1}

    def check(self, value, project_id):
        if value not in self.RELATIVE and find_member(project_id, value) is None:
            raise EffectError(f"assign={value}: not next, previous or a member of this project")

    def target(self, ctx, value):
        if value not in self.RELATIVE:
            return find_member(ctx.issue.project_id, value)
        ids = [step.id for step in ctx.path]
        if ctx.step.id not in ids:
            return None
        delta = self.RELATIVE[value]
        index = ids.index(ctx.step.id) + delta
        while 0 <= index < len(ctx.path) and ctx.path[index].status == "skipped":  # skipped steps won't act
            index += delta
        actor_id = ctx.path[index].actor_id if 0 <= index < len(ctx.path) else None
        return find_member(ctx.issue.project_id, str(actor_id)) if actor_id else None  # project members only

    def apply(self, ctx, value):
        from plane.db.models import IssueAssignee

        user_id = self.target(ctx, value)
        if user_id is None:
            log.info("effect assign=%s skipped on %s: nobody to assign", value, ctx.issue.id)
            return
        current = [
            str(i) for i in IssueAssignee.objects.filter(issue_id=ctx.issue.id).values_list("assignee_id", flat=True)
        ]
        if current == [str(user_id)]:
            return
        IssueAssignee.objects.filter(issue_id=ctx.issue.id).delete()  # replaces, as an upstream assignee_ids write
        IssueAssignee.objects.bulk_create(
            [
                IssueAssignee(
                    assignee_id=user_id,
                    issue_id=ctx.issue.id,
                    project_id=ctx.issue.project_id,
                    workspace_id=ctx.issue.workspace_id,
                    created_by_id=ctx.actor_id,
                    updated_by_id=ctx.actor_id,
                )
            ],
            ignore_conflicts=True,
        )
        type(ctx.issue).all_objects.filter(pk=ctx.issue.id).update(updated_at=timezone.now())
        ctx.publish_issue({"assignee_ids": [str(user_id)]}, {"assignee_ids": current})


class Comment:
    name = "comment"
    takes_value = False
    outcomes = ("done", "failed")

    def check(self, value, project_id):
        return None

    def apply(self, ctx, value):
        from plane.app.serializers import IssueCommentSerializer
        from plane.db.models import IssueComment

        text = (ctx.note or "").strip()  # only a note the finishing write set
        if not text:
            return
        comment = IssueComment(
            issue_id=ctx.issue.id,
            project_id=ctx.issue.project_id,
            workspace_id=ctx.issue.workspace_id,
            actor_id=ctx.actor_id,
            comment_html="".join(f"<p>{escape(line)}</p>" for line in text.splitlines() if line.strip()),
            created_by_id=ctx.actor_id,
            updated_by_id=ctx.actor_id,
            # the actor of a wait's comment is the step's last writer, who didn't write these words
            external_source=WAIT_SOURCE if ctx.provenance["agent"].startswith("effect:wait:") else None,
        )
        comment.save(disable_auto_set_user=True)
        ctx.publish_comment(IssueCommentSerializer(comment).data, comment.id)


class Baseline:
    """Record what the item's spec says now as what was agreed; with `=design`, its design too."""

    name = "baseline"
    takes_value = None
    outcomes = ("done",)  # a rejection agrees to nothing

    def check(self, value, project_id):
        if value not in (None, "design"):
            raise EffectError(f"baseline={value}: only baseline or baseline=design")

    def apply(self, ctx, value):
        from plane.ext.knowledge.baselines import agree  # it imports the effects

        self.check(value, ctx.issue.project_id)
        agree(ctx, design=value == "design")


PLUGINS = {plugin.name: plugin for plugin in (State(), Assign(), Comment(), Baseline())}
