# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Work item steps: CRUD, set-path and reorder on the v1 API and for the web app, steps in an item read,
and a step summary on list rows. See FORK.md, Steps."""

import json
import uuid

from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.api.views.issue import IssueDetailAPIEndpoint, WorkspaceIssueAPIEndpoint
from plane.app.permissions import ProjectEntityPermission
from plane.bgtasks.webhook_task import webhook_activity
from plane.db.models import Issue, IssueActivity, Workspace, WorkspaceMember
from plane.ext import blocks
from plane.ext.effects import core as effects
from plane.ext.epics.routes import CYCLE, MODULE, P, W
from plane.ext.knowledge import citations
from plane.ext.knowledge.item_reads import KnowledgeFieldsMixin
from plane.ext.models import ActivityProvenance, WorkItemStep
from plane.ext.provenance import AGENT_HEADER, current_origin, from_request, record_provenance
from plane.ext.properties import CustomFieldsMixin
from plane.ext.rows import issue_rows
from plane.ext.session import Session
from plane.ext.waits import core as waits
from plane.utils.host import base_host

STEP_FIELDS = ("steps", "current_step")
GAP = 1000.0  # sort_order spacing


class StepSerializer(serializers.ModelSerializer):
    actor = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = WorkItemStep
        fields = (
            "id",
            "issue",
            "title",
            "detail",
            "actor",
            "status",
            "note",
            "sort_order",
            "not_before",
            "result",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
        )
        read_only_fields = (
            "id",
            "issue",
            "sort_order",
            "result",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
        )


class StepReadSerializer(StepSerializer):
    """A step as callers read it: with its buttons and outcome effects, the defaults applied."""

    actions = serializers.SerializerMethodField()
    effects = serializers.SerializerMethodField()

    class Meta(StepSerializer.Meta):
        fields = StepSerializer.Meta.fields + ("actions", "effects")

    def get_actions(self, step):
        return effects.actions_of(step.detail, step.actor_id)

    def get_effects(self, step):
        return effects.effects_of(step.detail, step.actor_id)


class StepInputSerializer(serializers.ModelSerializer):
    """What a caller may write; the actor must be an active member of the item's workspace."""

    actor = serializers.UUIDField(allow_null=True, required=False)

    class Meta:
        model = WorkItemStep
        fields = ("title", "detail", "actor", "status", "note", "not_before")

    def validate_actor(self, value):
        if value is None:
            return None
        workspace_id = self.context["workspace_id"]
        if not WorkspaceMember.objects.filter(workspace_id=workspace_id, member_id=value, is_active=True).exists():
            raise serializers.ValidationError("actor must be an active member of the workspace")
        return value

    def validate_detail(self, value):
        if value == self.context.get("detail"):  # a resent detail stays as it was, even an old prose "wait:" line
            return value
        try:
            waits.validate(value)
            effects.validate(value, self.context.get("project_id"))
        except (waits.WaitError, effects.EffectError) as exc:
            raise serializers.ValidationError(str(exc)) from None
        return value


def ordered(issue_id):
    return WorkItemStep.objects.filter(issue_id=issue_id).order_by(*WorkItemStep.ORDER)


def plain(data):
    """Serializer output as JSON-native values, for activity rows and celery."""
    return json.loads(json.dumps(data, cls=DjangoJSONEncoder))


def step_data(step):
    return plain(StepSerializer(step).data)


def path_data(issue_id):
    return plain(StepSerializer(ordered(issue_id), many=True).data)


def step_read(step):
    return blocks.attach([plain(StepReadSerializer(step).data)])[0]


def path_read(issue_id):
    return blocks.attach(plain(StepReadSerializer(ordered(issue_id), many=True).data))


def same_path(old, new):
    """False when the path's steps, order or content changed; save() alone moves updated_at."""
    stamp = ("updated_at", "updated_by", "sort_order")

    def strip(steps):
        return [{key: value for key, value in step.items() if key not in stamp} for step in steps]

    return strip(old) == strip(new)


def current_of(steps):
    """The first pending or failed step: a failed step holds the path until it's retried or skipped."""
    return next((step for step in steps if step["status"] in WorkItemStep.OPEN), None)


def steps_for(issue_ids):
    """issue id -> {"steps": [...], "current_step": step or None}."""
    by_issue = {str(issue_id): [] for issue_id in issue_ids}
    rows = WorkItemStep.objects.filter(issue_id__in=list(issue_ids)).order_by("issue_id", *WorkItemStep.ORDER)
    for row in blocks.attach(plain(StepReadSerializer(rows, many=True).data)):
        by_issue[str(row["issue"])].append(row)
    return {key: {"steps": steps, "current_step": current_of(steps)} for key, steps in by_issue.items()}


# session list routes the web app draws lists and boards from; their rows get step_summary
STEP_ROWS = frozenset(
    {
        P + "issues/",
        P + "issues-detail/",
        P + "v2/issues/",
        W + "issues/",
        W + "user-issues/<uuid:user_id>/",
        CYCLE + "cycle-issues/",
        MODULE + "issues/",
    }
)


def step_summaries(issue_ids):
    """issue id -> {"done", "total", "current"} for items with steps; done counts skipped steps too."""
    out = {}
    rows = (
        WorkItemStep.objects.filter(issue_id__in=list(issue_ids))
        .order_by("issue_id", *WorkItemStep.ORDER)
        .values("issue_id", "id", "title", "actor_id", "status", "not_before")
    )
    for row in rows:
        summary = out.setdefault(str(row["issue_id"]), {"done": 0, "total": 0, "current": None})
        summary["total"] += 1
        if row["status"] not in WorkItemStep.OPEN:
            summary["done"] += 1
        elif summary["current"] is None:
            summary["current"] = plain(
                {key: row[key] for key in ("id", "title", "status", "not_before")} | {"actor": row["actor_id"]}
            )
    return out


def mark_steps(response):
    """Add step_summary (or None) to every work item row; one query per response. Runs before render."""
    if getattr(response, "status_code", 500) not in (200, 201) or not hasattr(response, "data"):
        return response
    rows = issue_rows(response.data)
    if rows:
        found = step_summaries({str(row["id"]) for row in rows})
        for row in rows:
            row["step_summary"] = found.get(str(row["id"]))
    return response


def apply_fields(step, data):
    if data.get("status", step.status) != step.status:
        step.result = None  # it belongs to the finish it came from
        step.finished_at = None if data["status"] == WorkItemStep.Status.PENDING else timezone.now()
    for field, value in data.items():
        if field == "actor":
            step.actor_id = value
        else:
            setattr(step, field, value)


def renumber(steps):
    for index, step in enumerate(steps):
        step.sort_order = (index + 1) * GAP
    WorkItemStep.objects.bulk_update(steps, ["sort_order"])


def _row(issue, actor_id, verb, comment, old_value, new_value, step_id):
    now = timezone.now()
    activity = IssueActivity.objects.create(
        issue_id=issue.id,
        project_id=issue.project_id,
        workspace_id=issue.workspace_id,
        actor_id=actor_id,
        verb=verb,
        field="step",
        old_value=None if old_value is None else json.dumps(old_value),
        new_value=None if new_value is None else json.dumps(new_value),
        comment=comment,
        old_identifier=step_id if verb != "created" else None,
        new_identifier=step_id if verb != "deleted" else None,
        epoch=int(now.timestamp()),
    )
    return activity, now


def _after(issue, actor_id, verb, old_value, new_value, step_id, slug, origin, now):
    # a queryset update: never touches state, assignees or anything else on the item
    Issue.all_objects.filter(pk=issue.id).update(updated_at=now)
    transaction.on_commit(
        lambda: webhook_activity.delay(
            event="issue",
            verb="updated",
            field="step",
            old_value=old_value,
            new_value=new_value,
            actor_id=str(actor_id) if actor_id else None,
            slug=slug,
            current_site=origin,
            event_id=str(issue.id),
            old_identifier=step_id if verb != "created" else None,
            new_identifier=step_id if verb != "deleted" else None,
        )
    )


def run_effects(issue, old_value, new_value, actor_id, cause, origin, sent=None):
    """The effects of every step this write finished, in path order. `sent` is a single-step write's
    note, as sent; otherwise a note counts as written only when this write changed it."""
    for step_id, outcome in effects.finishes(old_value, new_value):
        note = sent if sent is not None else effects.written_note(old_value, new_value, step_id)
        effects.run(issue.id, step_id, outcome, actor_id, cause, origin, note=note)


def record(request, issue, verb, comment, old_value, new_value, step_id=None, cause=None, sent=None, agent=None):
    """One activity row and an updated_at bump in this transaction; the issue webhook after commit.
    `agent` replaces the request's agent on the stored row (a pressed button's label)."""
    activity, now = _row(issue, request.user.id, verb, comment, old_value, new_value, step_id)
    slug, origin = request.parser_context["kwargs"]["slug"], base_host(request=request, is_app=True)
    _after(issue, request.user.id, verb, old_value, new_value, step_id, slug, origin, now)
    provenance = from_request(request) or {}
    cause = cause or request.headers.get(AGENT_HEADER) or provenance.get("channel") or "app"
    run_effects(issue, old_value, new_value, request.user.id, cause, provenance, sent)  # before the waits it starts
    record_provenance([activity], request, agent)  # last: a wait it finishes writes after this row


def write_step(issue, step, data, actor_id, agent):
    """Update a step without a request (Plane finishing a wait): the same row, bump and webhook as a PATCH."""
    sender = actor_id or step.updated_by_id or step.created_by_id  # the webhook needs a user; GitHub rows have none
    old = step_data(step)
    apply_fields(step, data)
    if actor_id:
        step.updated_by_id = actor_id
    step.save(disable_auto_set_user=True)  # no request user here; keep the step's writers
    new = step_data(step)
    changed = [key for key in StepInputSerializer.Meta.fields if old.get(key) != new.get(key)]
    if not changed:
        return
    step_id = str(step.id)
    comment = f"updated step {step.title!r}: {', '.join(changed)}"
    activity, now = _row(issue, actor_id, "updated", comment, old, new, step_id)
    ActivityProvenance.objects.create(
        activity=activity, channel=ActivityProvenance.Channel.API, client_agent=agent[:255]
    )
    slug = Workspace.objects.values_list("slug", flat=True).get(pk=issue.workspace_id)
    _after(issue, sender, "updated", old, new, step_id, slug, base_host(request=None, is_app=True), now)
    run_effects(issue, old, new, actor_id, agent, current_origin())
    blocks.on_activity([activity])
    citations.on_activity([activity])  # not confirming: whoever ended a wait approved nothing


def _mismatch(issue, steps, old):
    """Why a step this write moved to done can't be, from the commit in its note; None when it can."""
    before = {step["id"]: step["status"] for step in old}
    done = {str(step.id) for step in steps if step.status == "done" and before.get(str(step.id)) != "done"}
    return waits.head_mismatch(issue.id, done) if done else None


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"error": message}, status=code)


def _refuse(message, code=status.HTTP_400_BAD_REQUEST):
    """Undo this request's writes and answer with an error."""
    transaction.set_rollback(True)
    return _error(message, code)


class StepBase(BaseAPIView):
    permission_classes = [ProjectEntityPermission]

    def get_issue(self, slug, project_id, issue_id, lock=False):
        queryset = Issue.objects.filter(pk=issue_id, project_id=project_id, workspace__slug=slug)
        if lock:  # one step write at a time per item, so orders and activity rows don't interleave
            queryset = queryset.select_for_update(of=("self",))  # not the joined workspace row
        return queryset.first()

    def input(self, issue, data, partial=False, detail=None):
        context = {"workspace_id": issue.workspace_id, "project_id": issue.project_id, "detail": detail}
        serializer = StepInputSerializer(data=data, partial=partial, context=context)
        serializer.is_valid(raise_exception=True)
        return dict(serializer.validated_data)


class StepListCreateEndpoint(StepBase):
    def get(self, request, slug, project_id, issue_id):
        if self.get_issue(slug, project_id, issue_id) is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        return Response(path_read(issue_id))

    @transaction.atomic
    def post(self, request, slug, project_id, issue_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        data = self.input(issue, request.data)
        steps = list(ordered(issue_id))
        position = request.data.get("position", len(steps))
        if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position <= len(steps):
            return _error(f"position must be a whole number from 0 to {len(steps)}")
        step = WorkItemStep(issue=issue, project_id=issue.project_id, workspace_id=issue.workspace_id)
        apply_fields(step, data)
        step.save()
        steps.insert(position, step)
        renumber(steps)
        loop = blocks.path_loop(issue.id)
        if loop:
            return _refuse(loop)
        mismatch = _mismatch(issue, [step], [])
        if mismatch:
            return _refuse(mismatch, status.HTTP_409_CONFLICT)
        step.refresh_from_db()
        new = step_data(step)
        record(request, issue, "created", f"added step {step.title!r}", None, new, step_id=str(step.id))
        step.refresh_from_db()  # a wait may have finished it
        return Response(step_read(step), status=status.HTTP_201_CREATED)


def press(step, body):
    """A button press {"action", "note"} as the step write it stands for, and its cause."""
    label = body.get("action")
    if step.status != "pending":
        raise serializers.ValidationError({"action": [f"this step is already {step.status}"]})
    found = next((a for a in effects.actions_of(step.detail, step.actor_id) if a["label"] == label), None)
    if found is None:
        raise serializers.ValidationError({"action": [f"no button {label!r} on this step"]})
    note = body.get("note") or ""
    if found["note"] and not str(note).strip():
        raise serializers.ValidationError({"note": [f"{label!r} needs a note"]})
    data = {"status": found["outcome"]}
    if note:
        data["note"] = note
    return data, f"button:{label}"


class StepDetailEndpoint(StepBase):
    def get_step(self, issue_id, step_id):
        return WorkItemStep.objects.filter(pk=step_id, issue_id=issue_id).first()

    def get(self, request, slug, project_id, issue_id, step_id):
        step = self.get_issue(slug, project_id, issue_id) and self.get_step(issue_id, step_id)
        if not step:
            return _error("Step not found", status.HTTP_404_NOT_FOUND)
        return Response(step_read(step))

    @transaction.atomic
    def patch(self, request, slug, project_id, issue_id, step_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        step = issue and self.get_step(issue_id, step_id)
        if not step:
            return _error("Step not found", status.HTTP_404_NOT_FOUND)
        body, cause = request.data, None
        if "action" in body:
            try:
                body, cause = press(step, body)
            except serializers.ValidationError as exc:
                return Response(exc.detail, status=status.HTTP_400_BAD_REQUEST)
        data = self.input(issue, body, partial=True, detail=step.detail)
        old = step_data(step)
        apply_fields(step, data)
        step.save()
        mismatch = _mismatch(issue, [step], [old])
        if mismatch:
            return _refuse(mismatch, status.HTTP_409_CONFLICT)
        new = step_data(step)
        changed = [key for key in StepInputSerializer.Meta.fields if old.get(key) != new.get(key)]
        if changed:
            comment = f"updated step {step.title!r}: {', '.join(changed)}"
            sent = (data.get("note") or "") if "note" in data else None
            record(
                request, issue, "updated", comment, old, new, step_id=str(step.id), cause=cause, sent=sent, agent=cause
            )
            step.refresh_from_db()  # a wait may have finished it
        return Response(step_read(step))

    @transaction.atomic
    def delete(self, request, slug, project_id, issue_id, step_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        step = issue and self.get_step(issue_id, step_id)
        if not step:
            return _error("Step not found", status.HTTP_404_NOT_FOUND)
        held = blocks.open_ends([step.id])
        if held:
            return _error(held, status.HTTP_409_CONFLICT)
        blocks.drop_closed([step.id], request)
        old = step_data(step)
        step.delete(soft=False)  # history lives in the activity row
        record(request, issue, "deleted", f"removed step {step.title!r}", old, None, step_id=old["id"])
        return Response(status=status.HTTP_204_NO_CONTENT)


def _step_ids(values, name):
    if not isinstance(values, list):
        raise ValueError(f"{name} must be a list")
    out = []
    for value in values:
        try:
            out.append(str(uuid.UUID(str(value))))
        except ValueError:
            raise ValueError(f"{value!r} in {name} is not a step id") from None
    if len(set(out)) != len(out):
        raise ValueError(f"{name} names a step twice")
    return out


class StepSetPathEndpoint(StepBase):
    """POST {"steps": [...]}: the whole path in order. An entry with an id updates that step, one
    without creates a step, and steps left out are deleted."""

    @transaction.atomic
    def post(self, request, slug, project_id, issue_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        entries = request.data.get("steps")
        if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
            return _error("steps must be a list of step objects")
        existing = {str(step.id): step for step in ordered(issue_id)}
        try:
            named = _step_ids([entry["id"] for entry in entries if entry.get("id") is not None], "steps")
        except ValueError as exc:
            return _error(str(exc))
        unknown = [step_id for step_id in named if step_id not in existing]
        if unknown:
            return _error(f"not steps of this work item: {', '.join(unknown)}")

        # validate every entry before writing any
        plans = []
        for index, entry in enumerate(entries):
            fields = {key: value for key, value in entry.items() if key != "id"}
            known = existing.get(str(uuid.UUID(str(entry["id"])))) if entry.get("id") is not None else None
            context = {
                "workspace_id": issue.workspace_id,
                "project_id": issue.project_id,
                "detail": known.detail if known else None,
            }
            serializer = StepInputSerializer(data=fields, partial=known is not None, context=context)
            if not serializer.is_valid():
                return Response({"steps": {str(index): serializer.errors}}, status=status.HTTP_400_BAD_REQUEST)
            plans.append((entry.get("id"), dict(serializer.validated_data)))
        dropped = [step_id for step_id in existing if step_id not in named]
        held = blocks.open_ends(dropped)
        if held:
            return _error(held, status.HTTP_409_CONFLICT)
        blocks.drop_closed(dropped, request)

        old = path_data(issue_id)
        steps = []
        for step_id, data in plans:
            step = (
                existing[str(uuid.UUID(str(step_id)))]
                if step_id
                else WorkItemStep(issue=issue, project_id=issue.project_id, workspace_id=issue.workspace_id)
            )
            apply_fields(step, data)
            step.save()
            steps.append(step)
        kept = {str(step.id) for step in steps}
        for step_id, step in existing.items():
            if step_id not in kept:
                step.delete(soft=False)  # history lives in the activity row
        renumber(steps)
        loop = blocks.path_loop(issue.id)
        if loop:
            return _refuse(loop)
        mismatch = _mismatch(issue, steps, old)
        if mismatch:
            return _refuse(mismatch, status.HTTP_409_CONFLICT)
        new = path_data(issue_id)
        if not same_path(old, new):
            record(request, issue, "updated", f"set the path ({len(new)} steps)", old, new)
        return Response(path_read(issue_id))  # a wait may have finished a step


class StepReorderEndpoint(StepBase):
    """POST {"step_ids": [...]}: every step of the item, in the new order."""

    @transaction.atomic
    def post(self, request, slug, project_id, issue_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        try:
            step_ids = _step_ids(request.data.get("step_ids"), "step_ids")
        except ValueError as exc:
            return _error(str(exc))
        existing = {str(step.id): step for step in ordered(issue_id)}
        if set(step_ids) != set(existing):
            return _error("step_ids must name every step of this work item exactly once")
        old = path_data(issue_id)
        renumber([existing[step_id] for step_id in step_ids])
        loop = blocks.path_loop(issue.id)
        if loop:
            return _refuse(loop)
        new = path_data(issue_id)
        if [s["id"] for s in old] != [s["id"] for s in new]:
            record(request, issue, "updated", "reordered the path", old, new)
        return Response(path_read(issue_id))  # a wait may have finished a step


class StepFieldsMixin:
    """An item read with fields=steps,current_step: those keys are ours, the rest go to upstream."""

    def get(self, request, *args, **kwargs):
        asked = [field for field in request.GET.get("fields", "").split(",") if field]
        wanted = [field for field in asked if field in STEP_FIELDS]
        if not wanted:
            return super().get(request, *args, **kwargs)
        rest = [field for field in asked if field not in STEP_FIELDS]
        query = request._request.GET.copy()
        query["fields"] = ",".join(rest or ["id"])
        if "id" not in rest:
            query["fields"] += ",id" if rest else ""
        request._request.GET = query
        response = super().get(request, *args, **kwargs)
        if response.status_code == status.HTTP_200_OK and isinstance(response.data, dict):
            found = steps_for([response.data["id"]])[str(response.data["id"])]
            for field in wanted:
                response.data[field] = found[field]
            if "id" not in rest and rest:
                response.data.pop("id", None)
        return response


class SessionStepListCreateEndpoint(Session, StepListCreateEndpoint):
    pass


class SessionStepDetailEndpoint(Session, StepDetailEndpoint):
    pass


class SessionStepSetPathEndpoint(Session, StepSetPathEndpoint):
    pass


class SessionStepReorderEndpoint(Session, StepReorderEndpoint):
    pass


class WorkItemDetailAPIEndpoint(KnowledgeFieldsMixin, CustomFieldsMixin, StepFieldsMixin, IssueDetailAPIEndpoint):
    pass


class WorkItemByIdentifierAPIEndpoint(
    KnowledgeFieldsMixin, CustomFieldsMixin, StepFieldsMixin, WorkspaceIssueAPIEndpoint
):
    pass
