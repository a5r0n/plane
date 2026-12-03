# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Work item relations: remove on the v1 API, and step ends on blocked_by/blocking for v1 and the web app."""

import json
import uuid

from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from plane.api.middleware.api_authentication import APIKeyAuthentication
from plane.api.rate_limit import ApiKeyRateThrottle
from plane.api.views.issue import IssueRelationListCreateAPIEndpoint
from plane.app.serializers import IssueRelationSerializer, RelatedIssueSerializer
from plane.app.views.issue.relation import IssueRelationViewSet
from plane.bgtasks.issue_activities_task import issue_activity
from plane.db.models import Issue, IssueRelation
from plane.ext import blocks
from plane.ext.models import StepBlock, WorkItemStep
from plane.utils.host import base_host
from plane.utils.issue_relation_mapper import get_inverse_relation

ENDS = ("step", "related_step")


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"error": message}, status=code)


def _has_ends(data):
    return any(data.get(end) not in (None, "") for end in ENDS)


def _uuid(value, name):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        raise ValueError(f"{name} must be a step id") from None


def _step(issue, value, name):
    """The step of `issue` named by `value`, None for no value; ValueError when it isn't one of its steps."""
    if value in (None, ""):
        return None
    step = WorkItemStep.objects.filter(pk=_uuid(value, name), issue_id=issue.id).first()
    if step is None:
        raise ValueError(f"{name} must be a step of {blocks.identifier(issue)}")
    return step


def _get_issue(slug, project_id, issue_id):
    return (
        Issue.issue_objects.select_related("project", "state")
        .filter(pk=issue_id, project_id=project_id, workspace__slug=slug)
        .first()
    )


def _whole_loop(issue_id, relation_type, others):
    """An error when a whole-item block between `issue_id` and any of `others` would close a loop."""
    if relation_type not in blocks.BLOCK_TYPES:
        return None
    this = Issue.issue_objects.filter(pk=issue_id).first()
    if this is None:
        return None
    for other in Issue.issue_objects.filter(pk__in=[o for o in others if _is_uuid(o)]):
        waiter, target = (this, other) if relation_type == "blocked_by" else (other, this)
        loop = blocks.find_loop(waiter, None, target, None)
        if loop:
            return loop
    return None


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _block_row(block, reverse):
    """A created block as upstream's create returns relations, with its ends and open."""
    block.relation_type = "blocking" if reverse else "blocked_by"
    data = (RelatedIssueSerializer if reverse else IssueRelationSerializer)(block).data
    return {**data, **_ends(block)}


def _ends(block):
    return {
        "step": blocks.step_ref(block.step),
        "related_step": blocks.step_ref(block.related_step),
        "open": block.closed_at is None,
    }


class StepEndsMixin:
    """create and remove with `step` (the waiter's) and `related_step` (the target's) on a block."""

    def create_with_ends(self, request, slug, project_id, issue_id):
        relation_type, others = request.data.get("relation_type"), request.data.get("issues")
        if relation_type not in blocks.BLOCK_TYPES:
            return _error("step and related_step need relation_type blocked_by or blocking")
        if not isinstance(others, list) or len(others) != 1 or not _is_uuid(others[0]):
            return _error("step and related_step need exactly one work item in issues")
        this = _get_issue(slug, project_id, issue_id)
        if this is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        other = (
            Issue.issue_objects.select_related("project", "state").filter(pk=others[0], workspace__slug=slug).first()
        )
        if other is None:
            return _error("No such work item in issues")
        if other.project_id != this.project_id:
            return _error(
                f"A step can only wait on a work item in its own project: "
                f"{blocks.identifier(this)} and {blocks.identifier(other)} are in different projects"
            )
        reverse = relation_type == "blocking"
        waiter, target = (other, this) if reverse else (this, other)
        try:
            step = _step(waiter, request.data.get("step"), "step")
            related_step = _step(target, request.data.get("related_step"), "related_step")
        except ValueError as exc:
            return _error(str(exc))
        if step is not None and step.status in blocks.FINISHED:
            return _error(f"step {step.title} is already {step.status}, so it can't wait")
        with transaction.atomic():
            loop = blocks.find_loop(waiter, step, target, related_step)
            if loop:
                return _error(loop)
            block, created = self._get_or_create(waiter, step, target, related_step, request.user)
            if created:
                block = blocks.with_ends(StepBlock.objects.filter(pk=block.pk)).get()
                blocks.log_pair(block, request, "updated", "added a block")
                block.related_issue = Issue.all_objects.select_related("state", "project").get(pk=target.id)
                if blocks.satisfied(block):
                    blocks.close(block, request.user.id)
                blocks.sync(waiter.id, request.user.id, self._origin(request))
            block = blocks.with_ends(StepBlock.objects.filter(pk=block.pk)).get()
        return Response([_block_row(block, reverse)], status=status.HTTP_201_CREATED)

    def _get_or_create(self, waiter, step, target, related_step, user):
        ends = {"issue": waiter, "step": step, "related_issue": target, "related_step": related_step}
        try:
            with transaction.atomic():
                return StepBlock.objects.get_or_create(
                    **ends,
                    defaults={"project_id": waiter.project_id, "workspace_id": waiter.workspace_id, "created_by": user},
                )
        except IntegrityError:  # a concurrent create of the same block
            return StepBlock.objects.get(**ends), False

    def remove_with_ends(self, request, slug, project_id, issue_id):
        try:
            other = uuid.UUID(str(request.data.get("related_issue")))
        except ValueError:
            return _error("related_issue must be a work item id")
        ends = {}
        try:
            for end in ENDS:
                value = request.data.get(end)
                ends[f"{end}_id"] = None if value in (None, "") else _uuid(value, end)
        except ValueError as exc:
            return _error(str(exc))
        if _get_issue(slug, project_id, issue_id) is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        filters = {key if value is not None else f"{key[:-3]}__isnull": value or True for key, value in ends.items()}
        with transaction.atomic():
            block = (
                blocks.with_ends(
                    StepBlock.objects.filter(
                        Q(issue_id=issue_id, related_issue_id=other) | Q(issue_id=other, related_issue_id=issue_id),
                        workspace__slug=slug,
                        **filters,
                    )
                )
                .select_for_update(of=("self",))
                .first()
            )
            if block is None:
                return _error("No block between these work items with those steps", status.HTTP_404_NOT_FOUND)
            blocks.log_pair(block, request, "deleted", "removed a block")
            waiter = block.issue_id
            block.delete(soft=False)
            blocks.sync(waiter, request.user.id, self._origin(request))
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _origin(self, request):
        from plane.ext.provenance import from_request

        return from_request(request) or {}


def _whole_open(issue_ids):
    """issue id -> True while that item is open, for whole-item blocks."""
    return {
        str(i.id): not blocks.target_closed(i)
        for i in Issue.all_objects.select_related("state").filter(pk__in=list(issue_ids))
    }


def _step_entries(issue_id):
    """(blocked_by, blocking) step blocks of this item as (other item, block) pairs."""
    found = blocks.with_ends(StepBlock.objects.filter(Q(issue_id=issue_id) | Q(related_issue_id=issue_id))).order_by(
        "created_at", "id"
    )
    blocked_by = [(b.related_issue, b) for b in found if str(b.issue_id) == str(issue_id)]
    blocking = [(b.issue, b) for b in found if str(b.related_issue_id) == str(issue_id)]
    return blocked_by, blocking


class WorkItemRelationListCreateEndpoint(StepEndsMixin, IssueRelationListCreateAPIEndpoint):
    """Upstream's v1 relations list and create, with step ends and `open` on blocks."""

    use_read_replica = False  # reads what a write in this request may just have made

    def get(self, request, slug, project_id, issue_id):
        response = super().get(request, slug, project_id, issue_id)
        if response.status_code != status.HTTP_200_OK:
            return response
        data = response.data
        open_by_id = _whole_open({entry["issue_id"] for entry in data["blocked_by"]} | {str(issue_id)})
        for entry in data["blocked_by"]:
            entry.update(step=None, related_step=None, open=open_by_id.get(entry["issue_id"], False))
        for entry in data["blocking"]:
            entry.update(step=None, related_step=None, open=open_by_id.get(str(issue_id), False))
        blocked_by, blocking = _step_entries(issue_id)
        for key, pairs in (("blocked_by", blocked_by), ("blocking", blocking)):
            data[key] += [
                {"project_id": str(other.project_id), "issue_id": str(other.id), **_ends(block)}
                for other, block in pairs
            ]
        return response

    def post(self, request, slug, project_id, issue_id):
        if _has_ends(request.data):
            return self.create_with_ends(request, slug, project_id, issue_id)
        with transaction.atomic():
            loop = _whole_loop(issue_id, request.data.get("relation_type"), request.data.get("issues") or [])
            if loop:
                return _error(loop)
            return super().post(request, slug, project_id, issue_id)


class WorkItemRelationRemoveEndpoint(StepEndsMixin, IssueRelationViewSet):
    authentication_classes = [APIKeyAuthentication]

    def get_throttles(self):
        return [ApiKeyRateThrottle()]

    def remove_relation(self, request, slug, project_id, issue_id):
        related_issue = request.data.get("related_issue")
        if not related_issue:
            return _error("related_issue is required", status.HTTP_400_BAD_REQUEST)
        try:
            related_issue = uuid.UUID(str(related_issue))
        except ValueError:
            return _error("related_issue must be a work item id", status.HTTP_400_BAD_REQUEST)
        if _has_ends(request.data):
            return self.remove_with_ends(request, slug, project_id, issue_id)
        if not Issue.objects.filter(pk=issue_id, project_id=project_id, workspace__slug=slug).exists():
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)

        # a pair holds one row, so deleting it removes the relation from both items
        relation = IssueRelation.objects.filter(
            Q(issue_id=issue_id, related_issue_id=related_issue) | Q(issue_id=related_issue, related_issue_id=issue_id),
            workspace__slug=slug,
        ).first()
        if relation is None:
            return _error("No relation between these work items", status.HTTP_404_NOT_FOUND)

        # the activity names the type as seen from this item; the web app sends it, API callers needn't
        relation_type = (
            relation.relation_type
            if str(relation.issue_id) == str(issue_id)
            else get_inverse_relation(relation.relation_type)
        )
        current_instance = json.dumps(IssueRelationSerializer(relation).data, cls=DjangoJSONEncoder)
        relation.delete()
        issue_activity.delay(
            type="issue_relation.activity.deleted",
            requested_data=json.dumps(
                {"related_issue": str(related_issue), "relation_type": relation_type}, cls=DjangoJSONEncoder
            ),
            actor_id=str(request.user.id),
            issue_id=str(issue_id),
            project_id=str(project_id),
            current_instance=current_instance,
            epoch=int(timezone.now().timestamp()),
            notification=True,
            origin=base_host(request=request, is_app=True),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


ISSUE_FIELDS = (
    "id",
    "name",
    "state_id",
    "sort_order",
    "priority",
    "sequence_id",
    "project_id",
    "created_at",
    "updated_at",
    "created_by",
    "updated_by",
)


class SessionRelationViewSet(StepEndsMixin, IssueRelationViewSet):
    """The web app's relations, with step ends and `open` on blocks."""

    def list(self, request, slug, project_id, issue_id):
        response = super().list(request, slug, project_id, issue_id)
        if response.status_code != status.HTTP_200_OK:
            return response
        data = response.data
        for key in blocks.BLOCK_TYPES:
            data[key] = [dict(row) for row in data[key]]
        open_by_id = _whole_open({str(row["id"]) for row in data["blocked_by"]} | {str(issue_id)})
        for row in data["blocked_by"]:
            row.update(step=None, related_step=None, open=open_by_id.get(str(row["id"]), False))
        for row in data["blocking"]:
            row.update(step=None, related_step=None, open=open_by_id.get(str(issue_id), False))
        blocked_by, blocking = _step_entries(issue_id)
        others = {other.id for other, _ in blocked_by + blocking}
        rows = {row["id"]: row for row in Issue.issue_objects.filter(pk__in=others).values(*ISSUE_FIELDS)}
        labels, assignees = self._ids(others)
        for key, pairs in (("blocked_by", blocked_by), ("blocking", blocking)):
            for other, block in pairs:
                if other.id in rows:
                    data[key].append(
                        {
                            **rows[other.id],
                            "label_ids": labels.get(other.id, []),
                            "assignee_ids": assignees.get(other.id, []),
                            "relation_type": key,
                            **_ends(block),
                        }
                    )
        return response

    def _ids(self, issue_ids):
        from plane.db.models import IssueAssignee, IssueLabel

        labels, assignees = {}, {}
        for issue, label in IssueLabel.objects.filter(issue_id__in=issue_ids).values_list("issue_id", "label_id"):
            labels.setdefault(issue, []).append(label)
        for issue, user in IssueAssignee.objects.filter(issue_id__in=issue_ids).values_list("issue_id", "assignee_id"):
            assignees.setdefault(issue, []).append(user)
        return labels, assignees

    def create(self, request, slug, project_id, issue_id):
        if _has_ends(request.data):
            return self.create_with_ends(request, slug, project_id, issue_id)
        with transaction.atomic():
            loop = _whole_loop(issue_id, request.data.get("relation_type"), request.data.get("issues") or [])
            if loop:
                return _error(loop)
            return super().create(request, slug, project_id, issue_id)

    def remove_relation(self, request, slug, project_id, issue_id):
        if _has_ends(request.data):
            return self.remove_with_ends(request, slug, project_id, issue_id)
        return super().remove_relation(request, slug, project_id, issue_id)
