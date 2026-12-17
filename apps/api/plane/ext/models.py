# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Fork tables (label squadron_ext); see FORK.md, Migrations."""

import uuid

from django.conf import settings
from django.db import models

from plane.db.models import ProjectBaseModel
from plane.ext.knowledge import models as knowledge  # noqa: F401  registers its tables


class WorkItemStep(ProjectBaseModel):
    """One step in a work item's path; the current step is the first pending or failed one."""

    class Status(models.TextChoices):
        PENDING = "pending"
        DONE = "done"
        FAILED = "failed"
        SKIPPED = "skipped"

    # statuses that hold the path at this step
    OPEN = (Status.PENDING, Status.FAILED)

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_steps")
    title = models.CharField(max_length=255)
    detail = models.TextField(blank=True, default="")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="squadron_steps"
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    note = models.TextField(blank=True, default="")
    sort_order = models.FloatField(default=0)
    not_before = models.DateTimeField(null=True, blank=True)
    # what Plane found when it finished a wait, e.g. {"head": <sha>}, else null; callers only read it
    result = models.JSONField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)  # when it got its status; null while pending

    ORDER = ("sort_order", "created_at", "id")

    class Meta:
        db_table = "squadron_ext_work_item_steps"
        ordering = ("sort_order", "created_at", "id")
        indexes = [models.Index(fields=["issue", "sort_order"], name="squadron_ext_step_issue_order")]


class StepTemplate(ProjectBaseModel):
    """A named, ordered list of steps a work item's path can copy; applying never links back."""

    # role names a template step's actor may hold instead of a member id
    ROLES = ("owner", "pilot", "wingman")

    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    steps = models.JSONField(default=list)  # [{"title", "detail", "actor"}], actor a member id, a role or null

    class Meta:
        db_table = "squadron_ext_step_templates"
        ordering = ("name", "created_at")
        constraints = [models.UniqueConstraint(fields=["project", "name"], name="squadron_ext_template_project_name")]


class CustomProperty(ProjectBaseModel):
    """A typed property defined on a project; values live in CustomValue (see FORK.md, Custom properties)."""

    class Type(models.TextChoices):
        TEXT = "text"
        NUMBER = "number"
        BOOLEAN = "boolean"
        DATE = "date"
        DATETIME = "datetime"
        CHOICE = "choice"
        MEMBER = "member"
        URL = "url"

    ROLES = ((20, "Admin"), (15, "Member"), (5, "Guest"))

    name = models.CharField(max_length=255)
    key = models.CharField(max_length=64)
    type = models.CharField(max_length=16, choices=Type.choices)
    description = models.TextField(blank=True, default="")
    options = models.JSONField(default=list, blank=True)
    multiple = models.BooleanField(default=False)
    visible = models.BooleanField(default=True)
    write_role = models.PositiveSmallIntegerField(choices=ROLES, default=15)
    sort_order = models.FloatField(default=65535)

    class Meta:
        db_table = "squadron_ext_custom_properties"
        ordering = ("sort_order", "created_at")
        # no deleted_at condition: a deleted property's key stays reserved
        constraints = [models.UniqueConstraint(fields=["project", "key"], name="squadron_ext_property_project_key")]


class CustomValue(ProjectBaseModel):
    """One value of a property on a work item; a multi-value property has one row per value."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_values")
    property = models.ForeignKey(CustomProperty, on_delete=models.CASCADE, related_name="values")
    value_text = models.TextField(null=True, blank=True)
    value_number = models.DecimalField(max_digits=30, decimal_places=10, null=True, blank=True)
    value_bool = models.BooleanField(null=True, blank=True)
    value_date = models.DateField(null=True, blank=True)
    value_datetime = models.DateTimeField(null=True, blank=True)
    value_member = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    position = models.PositiveSmallIntegerField(default=0)  # order within a multi-value list

    class Meta:
        db_table = "squadron_ext_custom_values"
        ordering = ("position",)
        indexes = [models.Index(fields=["property", "issue"], name="squadron_ext_value_prop_issue")]


class ActivityProvenance(models.Model):
    """How one activity was made: channel, API token and client headers (see FORK.md, Activity API)."""

    class Channel(models.TextChoices):
        API = "api"
        APP = "app"

    activity = models.OneToOneField(
        "db.IssueActivity", on_delete=models.CASCADE, primary_key=True, related_name="squadron_provenance"
    )
    channel = models.CharField(max_length=8, choices=Channel.choices)
    api_token = models.ForeignKey("db.APIToken", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    client_session = models.CharField(max_length=255, blank=True, default="")
    client_agent = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        db_table = "squadron_ext_activity_provenance"


class PushSubscription(models.Model):
    """One browser's Web Push subscription; the endpoint is unique, so a device belongs to one user."""

    id = models.UUIDField(default=uuid.uuid4, primary_key=True, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="squadron_push_subscriptions"
    )
    endpoint = models.CharField(max_length=2048, unique=True)
    p256dh = models.CharField(max_length=255)
    auth = models.CharField(max_length=255)
    user_agent = models.CharField(max_length=512, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    last_success_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "squadron_ext_push_subscriptions"


class PushSettings(models.Model):
    """Which push kinds a user wants; no row means all on."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, primary_key=True, related_name="squadron_push_settings"
    )
    needs_you = models.BooleanField(default=True)
    finished = models.BooleanField(default=True)
    lead_finished = models.BooleanField(default=True)  # Finished pushes received only as project lead

    class Meta:
        db_table = "squadron_ext_push_settings"


class StepBlock(ProjectBaseModel):
    """A blocked_by with at least one step end: `issue` (or its `step`) waits on `related_issue` (or its
    `related_step`). Whole-item blocks stay in issue_relations. `closed_at` latches."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_step_blocks")
    step = models.ForeignKey(WorkItemStep, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    related_issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_step_blocking")
    related_step = models.ForeignKey(WorkItemStep, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "squadron_ext_step_blocks"
        ordering = ("created_at", "id")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(step__isnull=False) | models.Q(related_step__isnull=False),
                name="squadron_ext_step_block_has_step",
            ),
            # one block per pair of ends; a null end is the whole item
            models.UniqueConstraint(
                fields=["issue", "step", "related_issue", "related_step"],
                condition=models.Q(step__isnull=False, related_step__isnull=False),
                name="squadron_ext_step_block_both",
            ),
            models.UniqueConstraint(
                fields=["issue", "related_issue", "related_step"],
                condition=models.Q(step__isnull=True),
                name="squadron_ext_step_block_target",
            ),
            models.UniqueConstraint(
                fields=["issue", "step", "related_issue"],
                condition=models.Q(related_step__isnull=True),
                name="squadron_ext_step_block_waiter",
            ),
        ]
        indexes = [models.Index(fields=["related_issue"], name="squadron_ext_block_related_idx")]


class BlockHold(models.Model):
    """Plane set this item Blocked for `block`; any state change Plane didn't make drops it."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    issue = models.OneToOneField("db.Issue", on_delete=models.CASCADE, related_name="squadron_block_hold")
    block = models.ForeignKey(StepBlock, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_block_holds"
