# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Step templates: named step lists a project keeps, and applying one into a work item's path as ordinary
steps. See FORK.md, Step templates."""

import uuid

from django.db import transaction
from rest_framework import serializers, status
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.app.permissions import ProjectEntityPermission
from plane.db.models import Project
from plane.ext import blocks
from plane.ext.effects.config import settings as effect_settings
from plane.ext.models import StepTemplate, WorkItemStep
from plane.ext.session import Session
from plane.ext.steps import (
    StepBase,
    StepInputSerializer,
    _error,
    apply_fields,
    ordered,
    path_data,
    path_read,
    record,
    renumber,
)

STEP_KEYS = ("title", "detail", "actor")


def check_steps(value, workspace_id, project_id):
    """A template's steps as stored: each checked like a new step, with a role name allowed as its actor."""
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise serializers.ValidationError("steps must be a list of step objects")
    if not value:
        raise serializers.ValidationError("a template needs at least one step")
    context = {"workspace_id": workspace_id, "project_id": project_id, "detail": None}
    out, errors = [], {}
    for index, entry in enumerate(value):
        extra = set(entry) - set(STEP_KEYS)
        if extra:
            errors[str(index)] = {key: ["a template step takes only title, detail and actor"] for key in sorted(extra)}
            continue
        actor = entry.get("actor")
        role = actor if actor in StepTemplate.ROLES else None
        fields = {key: entry[key] for key in STEP_KEYS if key in entry and not (key == "actor" and role)}
        serializer = StepInputSerializer(data=fields, context=context)
        if not serializer.is_valid():
            errors[str(index)] = serializer.errors
            continue
        data = serializer.validated_data
        out.append(
            {
                "title": data["title"],
                "detail": data.get("detail", ""),
                "actor": role or (str(data["actor"]) if data.get("actor") else None),
            }
        )
    if errors:
        raise serializers.ValidationError(errors)
    return out


class TemplateSerializer(serializers.ModelSerializer):
    class Meta:
        model = StepTemplate
        fields = ("id", "name", "description", "steps", "created_at", "updated_at", "created_by", "updated_by")
        read_only_fields = ("id", "created_at", "updated_at", "created_by", "updated_by")

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("name can't be blank")
        taken = StepTemplate.objects.filter(project_id=self.context["project_id"], name=value)
        if self.instance is not None:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            raise serializers.ValidationError(f"a template named {value!r} already exists in this project")
        return value

    def validate_steps(self, value):
        return check_steps(value, self.context["workspace_id"], self.context["project_id"])


def role_actors(project):
    """role -> member id: owner is the project lead, pilot and wingman come from the step-effects config."""
    found = {"owner": str(project.project_lead_id) if project.project_lead_id else None}
    found.update(effect_settings().get("roles", {}))
    return found


def resolved(template, project):
    """The template's steps with role actors swapped for member ids; ValueError naming any role that isn't set."""
    roles = role_actors(project)
    missing = sorted(
        {s["actor"] for s in template.steps if s.get("actor") in StepTemplate.ROLES and not roles.get(s["actor"])}
    )
    if missing:
        where = {"owner": "the project has no lead"}
        reasons = [f"{role} ({where.get(role, 'not set in the step-effects config roles')})" for role in missing]
        raise ValueError(f"can't resolve role {', '.join(reasons)}")
    return [
        {
            key: (roles[s["actor"]] if key == "actor" and s.get("actor") in StepTemplate.ROLES else s.get(key))
            for key in STEP_KEYS
        }
        for s in template.steps
    ]


class TemplateBase(BaseAPIView):
    permission_classes = [ProjectEntityPermission]

    def get_project(self, slug, project_id):
        return Project.objects.filter(pk=project_id, workspace__slug=slug).first()

    def get_template(self, slug, project_id, template_id):
        return StepTemplate.objects.filter(pk=template_id, project_id=project_id, workspace__slug=slug).first()

    def context(self, project):
        return {"workspace_id": project.workspace_id, "project_id": project.id}


class TemplateListCreateEndpoint(TemplateBase):
    def get(self, request, slug, project_id):
        templates = StepTemplate.objects.filter(project_id=project_id, workspace__slug=slug)
        return Response(TemplateSerializer(templates, many=True).data)

    @transaction.atomic
    def post(self, request, slug, project_id):
        project = self.get_project(slug, project_id)
        if project is None:
            return _error("Project not found", status.HTTP_404_NOT_FOUND)
        serializer = TemplateSerializer(data=request.data, context=self.context(project))
        serializer.is_valid(raise_exception=True)
        template = serializer.save(project=project, workspace_id=project.workspace_id)
        return Response(TemplateSerializer(template).data, status=status.HTTP_201_CREATED)


class TemplateDetailEndpoint(TemplateBase):
    def get(self, request, slug, project_id, template_id):
        template = self.get_template(slug, project_id, template_id)
        if template is None:
            return _error("Template not found", status.HTTP_404_NOT_FOUND)
        return Response(TemplateSerializer(template).data)

    @transaction.atomic
    def patch(self, request, slug, project_id, template_id):
        template = self.get_template(slug, project_id, template_id)
        if template is None:
            return _error("Template not found", status.HTTP_404_NOT_FOUND)
        serializer = TemplateSerializer(
            template, data=request.data, partial=True, context=self.context(template.project)
        )
        serializer.is_valid(raise_exception=True)
        return Response(TemplateSerializer(serializer.save()).data)

    @transaction.atomic
    def delete(self, request, slug, project_id, template_id):
        template = self.get_template(slug, project_id, template_id)
        if template is None:
            return _error("Template not found", status.HTTP_404_NOT_FOUND)
        template.delete(soft=False)  # applied steps never point back, so nothing else holds it
        return Response(status=status.HTTP_204_NO_CONTENT)


class StepApplyTemplateEndpoint(StepBase):
    """POST {"template": id, "position"?}: copy the template's steps into the path as pending steps."""

    @transaction.atomic
    def post(self, request, slug, project_id, issue_id):
        issue = self.get_issue(slug, project_id, issue_id, lock=True)
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        try:
            template_id = uuid.UUID(str(request.data.get("template")))
        except ValueError:
            return _error("template must be a template id")
        template = StepTemplate.objects.filter(pk=template_id, project_id=issue.project_id).first()
        if template is None:
            return _error("Template not found", status.HTTP_404_NOT_FOUND)
        steps = list(ordered(issue_id))
        position = request.data.get("position", len(steps))
        if isinstance(position, bool) or not isinstance(position, int) or not 0 <= position <= len(steps):
            return _error(f"position must be a whole number from 0 to {len(steps)}")
        try:
            entries = resolved(template, issue.project)
        except ValueError as exc:
            return _error(str(exc))

        # checked again here: a state may have been renamed or a member left since the template was written
        context = {"workspace_id": issue.workspace_id, "project_id": issue.project_id, "detail": None}
        plans = []
        for index, entry in enumerate(entries):
            data = {key: value for key, value in entry.items() if value is not None}
            serializer = StepInputSerializer(data=data, context=context)
            if not serializer.is_valid():
                return Response({"steps": {str(index): serializer.errors}}, status=status.HTTP_400_BAD_REQUEST)
            plans.append(dict(serializer.validated_data))

        old = path_data(issue_id)
        added = []
        for data in plans:
            step = WorkItemStep(issue=issue, project_id=issue.project_id, workspace_id=issue.workspace_id)
            apply_fields(step, data)
            step.save()
            added.append(step)
        steps[position:position] = added
        renumber(steps)
        loop = blocks.path_loop(issue.id)
        if loop:
            transaction.set_rollback(True)
            return _error(loop)
        new = path_data(issue_id)
        record(request, issue, "updated", f"applied template '{template.name}' ({len(added)} steps)", old, new)
        return Response(path_read(issue_id))  # a wait may have finished a step


# the web app's session twins


class SessionTemplateListCreateEndpoint(Session, TemplateListCreateEndpoint):
    pass


class SessionTemplateDetailEndpoint(Session, TemplateDetailEndpoint):
    pass


class SessionStepApplyTemplateEndpoint(Session, StepApplyTemplateEndpoint):
    pass
