# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Knowledge tables. The rules a write may not break are constraints, so every write path gets them."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual

from plane.db.models.base import BaseModel
from plane.ext.knowledge.addresses import KEY, NAME, SLUG, Address, clean_path
from plane.ext.knowledge.policy import PolicyError, check

MAX_STATEMENT = 400
NOT_BLANK = r"\S"


def refuse(condition, name, message):
    return models.CheckConstraint(condition=condition, name=name, violation_error_message=message)


class KnowledgeModel(BaseModel):
    """Checks its constraints on every save, so a refusal names its reason."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.clean()
        self.validate_constraints()
        super().save(*args, **kwargs)


class Group(KnowledgeModel):
    """Repos, or projects, that share one profile."""

    class Kind(models.TextChoices):
        REPO = "repo"
        PROJECT = "project"

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="squadron_groups")
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=Kind.choices)

    class Meta:
        db_table = "squadron_ext_knowledge_groups"
        ordering = ("name",)
        constraints = [
            # no deleted_at condition, here and below: a deleted name stays reserved, so old addresses never move
            models.UniqueConstraint(fields=["workspace", "name"], name="squadron_ext_kn_group_name"),
            refuse(Q(name__regex=rf"^{NAME}$"), "squadron_ext_kn_group_name_form", "not a valid group name"),
        ]


class GroupProject(models.Model):
    """A project's group; a repo's is Repo.group."""

    project = models.OneToOneField(
        "db.Project", on_delete=models.CASCADE, primary_key=True, related_name="squadron_group"
    )
    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="project_links")

    class Meta:
        db_table = "squadron_ext_knowledge_group_projects"

    def save(self, *args, **kwargs):
        if self.group.kind != Group.Kind.PROJECT or self.group.workspace_id != self.project.workspace_id:
            raise ValidationError("a project joins a project group of its own workspace")
        super().save(*args, **kwargs)


class Repo(KnowledgeModel):
    """What a `repo:<name>` label stands for, in every project it serves."""

    class Kind(models.TextChoices):
        CODE = "code"
        SYSTEM = "system"  # a cluster, a database, a cloud account

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="squadron_repos")
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=16, choices=Kind.choices, default=Kind.CODE)
    github = models.CharField(max_length=255, blank=True, default="")  # owner/name
    default_branch = models.CharField(max_length=255, blank=True, default="")
    owner_merges = models.BooleanField(default=False)
    group = models.ForeignKey(Group, on_delete=models.SET_NULL, null=True, blank=True, related_name="repos")
    projects = models.ManyToManyField(
        "db.Project", db_table="squadron_ext_knowledge_repo_projects", related_name="squadron_repos"
    )

    class Meta:
        db_table = "squadron_ext_knowledge_repos"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(fields=["workspace", "name"], name="squadron_ext_kn_repo_name"),
            refuse(Q(name__regex=rf"^{NAME}$"), "squadron_ext_kn_repo_name_form", "not a valid repo name"),
            refuse(
                ~Q(kind="code") | (Q(github__regex=NOT_BLANK) & Q(default_branch__regex=NOT_BLANK)),
                "squadron_ext_kn_repo_code",
                "a code repo needs its GitHub repo and default branch",
            ),
        ]

    @property
    def label(self):
        return f"repo:{self.name}"

    def clean(self):
        if self.group and (self.group.kind != Group.Kind.REPO or self.group.workspace_id != self.workspace_id):
            raise ValidationError("a repo joins a repo group of its own workspace")


class Feature(KnowledgeModel):
    """A lasting part of a product; features form a tree per project."""

    class Status(models.TextChoices):
        PLANNED = "planned"
        ALPHA = "alpha"
        BETA = "beta"
        LIVE = "live"
        DEPRECATED = "deprecated"
        REMOVED = "removed"

    project = models.ForeignKey("db.Project", on_delete=models.CASCADE, related_name="squadron_features")
    slug = models.CharField(max_length=255)
    name = models.CharField(max_length=255)
    parent = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="children")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PLANNED)

    class Meta:
        db_table = "squadron_ext_knowledge_features"
        ordering = ("name",)
        constraints = [
            models.UniqueConstraint(fields=["project", "slug"], name="squadron_ext_kn_feature_slug"),
            refuse(Q(slug__regex=rf"^{SLUG}$"), "squadron_ext_kn_feature_slug_form", "not a valid feature slug"),
        ]

    def clean(self):
        above, seen = self.parent, {self.pk}
        while above is not None:
            if above.pk in seen:
                raise ValidationError("a feature can't be under itself")
            if above.project_id != self.project_id:
                raise ValidationError("a feature's parent is in the same project")
            seen.add(above.pk)
            above = above.parent


class FeatureRepo(models.Model):
    """A repo that implements a feature, or one folder of it."""

    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, related_name="repo_links")
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="feature_links")
    folder = models.CharField(max_length=1024, blank=True, default="")  # blank for the whole repo

    class Meta:
        db_table = "squadron_ext_knowledge_feature_repos"
        ordering = ("repo__name", "folder")
        constraints = [
            models.UniqueConstraint(fields=["feature", "repo", "folder"], name="squadron_ext_kn_feature_repo")
        ]

    def save(self, *args, **kwargs):
        self.folder = clean_path(self.folder).rstrip("/") if self.folder else ""
        super().save(*args, **kwargs)


class FeatureChange(models.Model):
    """The `changes` relation: this work item changes this feature."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_changes")
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, related_name="changed_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_knowledge_feature_changes"
        constraints = [models.UniqueConstraint(fields=["issue", "feature"], name="squadron_ext_kn_feature_change")]


ANCHORS = ("project", "repo", "group", "feature", "issue")
# doc kind -> the anchors it may have, exactly one of them set; None is the workspace itself
ANCHORED = {
    "charter": (None,),
    "product": ("project",),
    "project_profile": ("project", "group"),
    "repo_profile": ("repo", "group"),
    "feature": ("feature",),
    "design": ("issue",),
    "spec": ("issue",),
    "reference": (None, *ANCHORS),
}


def anchor_rule():
    rule = Q()
    for kind, allowed in ANCHORED.items():
        either = Q()
        for chosen in allowed:
            either |= Q(**{f"{name}__isnull": name != chosen for name in ANCHORS})
        rule |= Q(kind=kind) & either
    return rule


class Doc(KnowledgeModel):
    """A doc of entries, anchored to the one thing it governs; the charter governs the workspace."""

    class Kind(models.TextChoices):
        CHARTER = "charter"
        PRODUCT = "product"
        PROJECT_PROFILE = "project_profile"  # a project's, or a project group's
        REPO_PROFILE = "repo_profile"  # a repo's, or a repo group's
        FEATURE = "feature"
        DESIGN = "design"
        SPEC = "spec"
        REFERENCE = "reference"

    class Via(models.TextChoices):
        """What set a doc's baseline."""

        APPROVAL = "approval"  # a step that agrees it
        START = "start"  # its item's first move into a started state
        IMPORT = "import"  # copying a started item's description into its spec

    # kind -> its statuses, the first one a new doc's
    STATUSES = {
        Kind.CHARTER: ("active",),
        Kind.PRODUCT: ("active",),
        Kind.PROJECT_PROFILE: ("active",),
        Kind.REPO_PROFILE: ("active",),
        Kind.FEATURE: ("active", "retired"),
        Kind.DESIGN: ("drafting", "approved", "building", "settled"),
        Kind.SPEC: ("draft", "approved", "closed"),
        Kind.REFERENCE: ("active", "retired"),
    }
    # active statements a doc should stay under; `budget` on a doc replaces its kind's
    BUDGETS = {Kind.CHARTER: 30, Kind.PROJECT_PROFILE: 40, Kind.REPO_PROFILE: 40, Kind.DESIGN: 25}
    SECTIONS = {
        Kind.CHARTER: ("Rules", "Sources"),
        Kind.PRODUCT: ("What it is", "Who it's for", "In and out", "Rules and decisions", "Sources"),
        Kind.PROJECT_PROFILE: ("Board rules", "Labels and states", "Sources"),
        Kind.REPO_PROFILE: (
            "Build and test",
            "Deploy",
            "Review notes",
            "Conventions",
            "Runbook",
            "Failure modes",
            "Sources",
        ),
        Kind.FEATURE: ("What it does", "Rules and decisions", "Limits and known gaps", "Failure modes", "Sources"),
        Kind.DESIGN: ("How it works", "Rules and decisions", "Open questions", "Sources"),
        Kind.SPEC: ("Goal", "Behaviour", "Must hold", "Out of scope", "Done"),
        Kind.REFERENCE: ("Content", "Sources"),
    }

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="squadron_docs")
    kind = models.CharField(max_length=32, choices=Kind.choices)
    project = models.ForeignKey(
        "db.Project", on_delete=models.CASCADE, null=True, blank=True, related_name="squadron_docs"
    )
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, null=True, blank=True, related_name="docs")
    group = models.ForeignKey(Group, on_delete=models.CASCADE, null=True, blank=True, related_name="docs")
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, null=True, blank=True, related_name="docs")
    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, null=True, blank=True, related_name="squadron_docs")
    slug = models.CharField(max_length=255, blank=True, default="")  # a reference's name; blank on other kinds
    summary = models.CharField(max_length=255, blank=True, default="")  # one line: when to read it
    status = models.CharField(max_length=16)
    baseline = models.ForeignKey(
        "squadron_ext.Revision", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    baselined_at = models.DateTimeField(null=True, blank=True)  # the time it speaks for, not its revision's
    baselined_via = models.CharField(max_length=16, choices=Via.choices, null=True, blank=True)  # null: not known
    # whose finish of an approving step set it; only on an approval
    baselined_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    budget = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        db_table = "squadron_ext_knowledge_docs"
        ordering = ("created_at", "id")
        constraints = [
            refuse(anchor_rule(), "squadron_ext_kn_doc_anchor", "this kind of doc can't be anchored there"),
            refuse(
                Q(kind="reference", slug__regex=rf"^{SLUG}$") | (~Q(kind="reference") & Q(slug="")),
                "squadron_ext_kn_doc_slug",
                "a reference needs a valid slug, and no other kind takes one",
            ),
            # one doc per address
            models.UniqueConstraint(
                fields=["workspace"], condition=Q(kind="charter"), name="squadron_ext_kn_doc_charter"
            ),
            models.UniqueConstraint(
                fields=["workspace", "slug"], condition=Q(kind="reference"), name="squadron_ext_kn_doc_reference"
            ),
            *(
                models.UniqueConstraint(
                    fields=["kind", name],
                    condition=~Q(kind="reference") & Q(**{f"{name}__isnull": False}),
                    name=f"squadron_ext_kn_doc_{name}",
                )
                for name in ANCHORS
            ),
        ]

    @property
    def soft_budget(self):
        return self.BUDGETS.get(self.kind) if self.budget is None else self.budget

    @property
    def anchor(self):
        """The anchor's field name, None for the workspace."""
        return next((name for name in ANCHORS if getattr(self, f"{name}_id")), None)

    @property
    def address(self):
        kind = self.Kind
        if self.kind == kind.CHARTER:
            return Address("charter")
        if self.kind == kind.REFERENCE:
            return Address("reference", name=self.slug)
        if self.kind in (kind.SPEC, kind.DESIGN):
            return Address(self.kind, project=self.issue.project.identifier, number=self.issue.sequence_id)
        if self.kind == kind.FEATURE:
            return Address("feature", project=self.feature.project.identifier, name=self.feature.slug)
        if self.group_id:
            return Address("group", name=self.group.name)
        if self.repo_id:
            return Address("repo", name=self.repo.name)
        return Address("product" if self.kind == kind.PRODUCT else "profile", project=self.project.identifier)

    def clean(self):
        if self.kind not in self.Kind.values:
            raise ValidationError({"kind": f"{self.kind!r} is not a doc kind"})
        self.status = self.status or self.STATUSES[self.kind][0]
        if self.status not in self.STATUSES[self.kind]:
            raise ValidationError({"status": f"a {self.kind} doc can't be {self.status!r}"})
        anchor = self.anchor
        if anchor is None:
            return
        target = getattr(self, anchor)
        home = target.project if anchor == "feature" else target
        if home.workspace_id != self.workspace_id:
            raise ValidationError("a doc is in its anchor's workspace")
        kinds = {self.Kind.REPO_PROFILE: Group.Kind.REPO, self.Kind.PROJECT_PROFILE: Group.Kind.PROJECT}
        if anchor == "group" and target.kind != kinds.get(self.kind, target.kind):
            raise ValidationError(f"a {self.kind} can't be anchored to a {target.kind} group")


class KeyCounter(models.Model):
    """The last number used per key prefix in a doc. Apart from Doc, so saving a stale doc can't turn it back."""

    doc = models.ForeignKey(Doc, on_delete=models.CASCADE, related_name="key_counters")
    prefix = models.CharField(max_length=8)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "squadron_ext_knowledge_key_counters"
        constraints = [models.UniqueConstraint(fields=["doc", "prefix"], name="squadron_ext_kn_counter")]

    @classmethod
    def take(cls, doc, prefix):
        """The next key; call it in the transaction that saves the entry."""
        cls.objects.get_or_create(doc=doc, prefix=prefix)
        row = cls.objects.filter(doc=doc, prefix=prefix)
        row.update(last=F("last") + 1)  # holds the row until the transaction ends
        return f"{prefix}{row.get().last}"


class Entry(KnowledgeModel):
    """One addressable statement, text block or source in a doc."""

    class Kind(models.TextChoices):
        GOAL = "goal"
        RULE = "rule"
        DECISION = "decision"
        MUST_HOLD = "must_hold"
        BEHAVIOUR = "behaviour"
        OUT_OF_SCOPE = "out_of_scope"
        DONE = "done"
        FACT = "fact"
        QUESTION = "question"
        INCIDENT = "incident"
        TEXT = "text"  # longer prose, the one kind with no length limit
        SOURCE = "source"

    class Status(models.TextChoices):
        ACTIVE = "active"
        SUPERSEDED = "superseded"
        RETIRED = "retired"

    PREFIXES = {
        Kind.GOAL: "G",
        Kind.RULE: "R",
        Kind.DECISION: "D",
        Kind.MUST_HOLD: "M",
        Kind.BEHAVIOUR: "B",
        Kind.OUT_OF_SCOPE: "O",
        Kind.DONE: "DN",
        Kind.FACT: "F",
        Kind.QUESTION: "Q",
        Kind.INCIDENT: "I",
        Kind.TEXT: "T",
        Kind.SOURCE: "S",
    }
    doc = models.ForeignKey(Doc, on_delete=models.CASCADE, related_name="entries")
    key = models.CharField(max_length=32, editable=False)  # given on create, from KeyCounter
    kind = models.CharField(max_length=16, choices=Kind.choices)
    section = models.CharField(max_length=64)  # one of Doc.SECTIONS for the doc's kind
    sort_order = models.FloatField(default=65535)
    body = models.TextField()
    reason = models.TextField(blank=True, default="")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    superseded_by = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # where it came from: the item, comment or step note, or an address or URL when it was read somewhere
    from_issue = models.ForeignKey("db.Issue", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    from_comment = models.ForeignKey(
        "db.IssueComment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    from_step = models.ForeignKey(
        "squadron_ext.WorkItemStep", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    from_source = models.CharField(max_length=2048, blank=True, default="")
    confirmed = models.BooleanField(default=False)
    last_confirmed_at = models.DateTimeField(null=True, blank=True)
    last_cited_at = models.DateTimeField(null=True, blank=True)
    floor = models.BooleanField(default=False)  # a charter rule nothing may override
    overrides = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # kind source only
    target = models.CharField(max_length=2048, blank=True, default="")  # a URL or a repo file's address
    readable = models.BooleanField(default=False)  # an agent's tools can open it
    required = models.BooleanField(default=False)
    public_docs = models.BooleanField(default=False)

    class Meta:
        db_table = "squadron_ext_knowledge_entries"
        ordering = ("sort_order", "created_at", "id")
        constraints = [
            models.UniqueConstraint(fields=["doc", "key"], name="squadron_ext_kn_entry_key"),
            refuse(Q(key__regex=rf"^{KEY}$"), "squadron_ext_kn_entry_key_form", "an entry's key comes from its doc"),
            refuse(Q(body__regex=NOT_BLANK), "squadron_ext_kn_entry_body", "an entry needs a body"),
            refuse(
                Q(kind="text") | Q(LessThanOrEqual(Length("body"), MAX_STATEMENT)),
                "squadron_ext_kn_entry_length",
                f"a statement is at most {MAX_STATEMENT} characters",
            ),
            refuse(
                ~Q(kind__in=["rule", "decision", "must_hold"]) | Q(reason__regex=NOT_BLANK),
                "squadron_ext_kn_entry_reason",
                "a rule, decision or must hold needs a reason",
            ),
            refuse(
                Q(kind="source", target__regex=NOT_BLANK)
                | (~Q(kind="source") & Q(target="", readable=False, required=False, public_docs=False)),
                "squadron_ext_kn_entry_source",
                "a source needs a target, and only a source takes one",
            ),
            refuse(Q(floor=False) | Q(kind="rule"), "squadron_ext_kn_entry_floor", "only a rule can be a floor"),
        ]

    @property
    def address(self):
        return f"{self.doc.address}#{self.key}"

    def clean(self):
        if self.kind not in self.Kind.values:
            raise ValidationError({"kind": f"{self.kind!r} is not an entry kind"})
        if self.status not in self.Status.values:
            raise ValidationError({"status": f"{self.status!r} is not an entry status"})
        if self.section not in Doc.SECTIONS[self.doc.kind]:
            raise ValidationError({"section": f"a {self.doc.kind} doc has no section {self.section!r}"})
        if self.floor and self.doc.kind != Doc.Kind.CHARTER:
            raise ValidationError({"floor": "only a charter rule can be a floor"})
        ruled = self.overrides
        if ruled is not None and self.status == self.Status.ACTIVE:
            charter = ruled.doc.kind == Doc.Kind.CHARTER and ruled.doc.workspace_id == self.doc.workspace_id
            if not charter or ruled.kind != self.Kind.RULE:
                raise ValidationError({"overrides": "an override names a rule of this workspace's charter"})
            if ruled.floor:
                raise ValidationError({"overrides": f"{ruled.address} is a floor rule, which nothing may override"})
            if not self.reason.strip():
                raise ValidationError({"overrides": "an override needs a reason"})

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding:
            self.clean()
            self.key = KeyCounter.take(self.doc, self.PREFIXES[self.kind])
        super().save(*args, **kwargs)


class EntryWatch(models.Model):
    """A repo path an entry depends on; a folder covers everything under it."""

    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name="watches")
    repo = models.ForeignKey(Repo, on_delete=models.CASCADE, related_name="watches")
    path = models.CharField(max_length=1024)  # no trailing slash

    class Meta:
        db_table = "squadron_ext_knowledge_entry_watches"
        ordering = ("repo__name", "path")
        constraints = [models.UniqueConstraint(fields=["entry", "repo", "path"], name="squadron_ext_kn_watch")]
        indexes = [models.Index(fields=["repo", "path"], name="squadron_ext_kn_watch_path")]

    def save(self, *args, **kwargs):
        self.path = clean_path(self.path).rstrip("/")
        super().save(*args, **kwargs)


class Revision(KnowledgeModel):
    """One change to one doc, or to the record behind it, with its reason. `doc` is empty while there is none."""

    class Status(models.TextChoices):
        PROPOSED = "proposed"
        APPLIED = "applied"
        REJECTED = "rejected"
        WITHDRAWN = "withdrawn"  # by its proposer
        REPLACED = "replaced"  # by a later proposal; it waits again if that one is rejected or withdrawn

    workspace = models.ForeignKey("db.Workspace", on_delete=models.CASCADE, related_name="squadron_revisions")
    doc = models.ForeignKey(Doc, on_delete=models.CASCADE, null=True, blank=True, related_name="revisions")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PROPOSED)
    level = models.PositiveSmallIntegerField(null=True, blank=True)  # 0 to 2
    reason = models.TextField()
    operations = models.JSONField(default=list)
    cause_comment = models.ForeignKey(
        "db.IssueComment", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    cause_step = models.ForeignKey(
        "squadron_ext.WorkItemStep", on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    note = models.TextField(blank=True, default="", db_default="")  # why it was rejected
    address = models.CharField(max_length=512, blank=True, default="", db_default="")  # the doc's, when proposed
    # who may read it while it has no doc: an item's readers, these projects' members, or the whole workspace
    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    projects = models.ManyToManyField(
        "db.Project", db_table="squadron_ext_knowledge_revision_projects", related_name="+"
    )
    workspace_wide = models.BooleanField(default=False, db_default=False)
    quote = models.TextField(blank=True, default="", db_default="")  # the cause's words
    challenge = models.JSONField(null=True, blank=True)  # {"why", "alternative", "improves"}
    challenged = models.ForeignKey(Entry, on_delete=models.SET_NULL, null=True, blank=True, related_name="challenges")
    channel = models.CharField(max_length=8, blank=True, default="", db_default="")
    api_token = models.ForeignKey("db.APIToken", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    client_session = models.CharField(max_length=255, blank=True, default="", db_default="")
    client_agent = models.CharField(max_length=255, blank=True, default="", db_default="")
    rules = models.JSONField(default=list, db_default=[])  # what set its level, from policy.RULES
    # the work item whose review decides it
    item = models.ForeignKey("db.Issue", on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    plan = models.JSONField(null=True, blank=True)  # {"comment", "quote"} or {"entry"}: where the owner approved it
    # the proposal this one is a later version of
    replaces = models.ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="successors")

    class Meta:
        db_table = "squadron_ext_knowledge_revisions"
        ordering = ("created_at", "id")
        indexes = [models.Index(fields=["workspace", "created_at"], name="squadron_ext_kn_rev_window")]
        constraints = [
            refuse(Q(reason__regex=NOT_BLANK), "squadron_ext_kn_revision_reason", "a revision needs a reason"),
            refuse(
                Q(level__isnull=True) | Q(level__lte=2), "squadron_ext_kn_revision_level", "a level is L0, L1 or L2"
            ),
        ]

    @property
    def waits_on(self):
        if self.status != self.Status.PROPOSED:
            return None
        return "review" if self.level == 1 else "owner"


class Citation(models.Model):
    """A comment or step note on a work item that names an entry's address."""

    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, related_name="citations")
    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_citations")
    comment = models.ForeignKey("db.IssueComment", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    step = models.ForeignKey(
        "squadron_ext.WorkItemStep", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_knowledge_citations"
        constraints = [
            refuse(
                Q(comment__isnull=False, step__isnull=True) | Q(comment__isnull=True, step__isnull=False),
                "squadron_ext_kn_citation_place",
                "a citation is in a comment or in a step note",
            ),
            models.UniqueConstraint(
                fields=["entry", "comment"], condition=Q(comment__isnull=False), name="squadron_ext_kn_cite_comment"
            ),
            models.UniqueConstraint(
                fields=["entry", "step"], condition=Q(step__isnull=False), name="squadron_ext_kn_cite_step"
            ),
        ]


class LocalMark(models.Model):
    """An owner's comment or step note that matters only to its item, so no doc needs it."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="squadron_local_marks")
    comment = models.OneToOneField(
        "db.IssueComment", on_delete=models.CASCADE, null=True, blank=True, related_name="squadron_local_mark"
    )
    step = models.OneToOneField(
        "squadron_ext.WorkItemStep", on_delete=models.CASCADE, null=True, blank=True, related_name="local_mark"
    )
    text = models.TextField()  # what it said when marked: other words need a new mark
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_knowledge_local_marks"
        ordering = ("created_at", "id")
        constraints = [
            refuse(
                Q(comment__isnull=False, step__isnull=True) | Q(comment__isnull=True, step__isnull=False),
                "squadron_ext_kn_local_mark_place",
                "a local mark is on a comment or on a step note",
            ),
        ]

    @property
    def stands(self):
        """False once what it marked says something else. Deleting a comment changes none of its words."""
        return (self.comment.comment_html if self.comment else self.step.note) == self.text


class KeptComment(models.Model):
    """An owner's comment that the nightly purge erased for good, with what it said until that is dealt with."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="+")
    comment = models.UUIDField(unique=True)  # the id it had
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    text = models.TextField()  # blank once dealt with
    words = models.CharField(max_length=64)  # a hash of the text, to know a step note that says the same
    said_at = models.DateTimeField()
    cleared = models.BooleanField(default=False)  # a revision had recorded it, or it was marked local
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_knowledge_kept_comments"


MARKED = ("feature", "entry", "activity", "kept")


def one_mark_rule():
    rule = Q()
    for chosen in MARKED:
        rule |= Q(**{f"{name}__isnull": name != chosen for name in MARKED}, step__isnull=chosen != "activity")
    return rule


class FoldbackMark(models.Model):
    """One thing on an item's foldback list that was dealt with, where nothing else could say so."""

    issue = models.ForeignKey("db.Issue", on_delete=models.CASCADE, related_name="+")
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    entry = models.ForeignKey(Entry, on_delete=models.CASCADE, null=True, blank=True, related_name="+")  # a source
    # a step note: the activity row that wrote it, and the step, which may be gone
    activity = models.ForeignKey("db.IssueActivity", on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    step = models.UUIDField(null=True, blank=True)
    kept = models.ForeignKey(KeptComment, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    url = models.CharField(max_length=2048, blank=True, default="")  # what deals with it; blank: nothing to change
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "squadron_ext_knowledge_foldback_marks"
        ordering = ("created_at", "id")
        constraints = [
            refuse(one_mark_rule(), "squadron_ext_kn_foldback_mark_one", "a foldback mark is on one thing"),
            models.UniqueConstraint(fields=["issue", "feature"], name="squadron_ext_kn_foldback_feature"),
            models.UniqueConstraint(fields=["issue", "entry"], name="squadron_ext_kn_foldback_entry"),
            models.UniqueConstraint(fields=["activity", "step"], name="squadron_ext_kn_foldback_note"),
            models.UniqueConstraint(fields=["kept"], name="squadron_ext_kn_foldback_kept"),
        ]


class LevelsPolicy(KnowledgeModel):
    """The workspace's one levels policy; no row means none is set."""

    workspace = models.OneToOneField("db.Workspace", on_delete=models.CASCADE, related_name="squadron_levels_policy")
    policy = models.JSONField(default=dict)

    class Meta:
        db_table = "squadron_ext_knowledge_levels_policies"

    def clean(self):
        try:
            check(self.policy)
        except PolicyError as exc:
            raise ValidationError(str(exc)) from None
