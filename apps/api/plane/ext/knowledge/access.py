# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What a caller may read: a doc goes to the people who can read what it's anchored to."""

from django.db.models import Q

from plane.db.models import Issue, IssueComment, Project, ProjectMember
from plane.db.models.project import ROLE
from plane.ext.knowledge import specs
from plane.ext.knowledge.models import ANCHORS, Doc, Entry, Feature, Group, Repo, Revision

TARGETS = ("project", "repo", "group", "feature__project", "issue__project")  # what an address is made of


class Reader:
    """One caller in one workspace, who must already be an active member of it."""

    def __init__(self, user, slug, writing=False):
        """`writing` leaves out the projects where the caller is a guest."""
        self.user, self.slug = user, slug
        rows = ProjectMember.objects.filter(
            member=user, is_active=True, workspace__slug=slug, project__deleted_at__isnull=True
        ).values_list("project_id", "role", "project__guest_view_all_features")
        self.projects, self.own_items_only = [], []
        for project_id, role, guests_see_all in rows:
            if writing and role == ROLE.GUEST.value:
                continue
            limited = role == ROLE.GUEST.value and not guests_see_all
            (self.own_items_only if limited else self.projects).append(project_id)

    def visible_projects(self):
        return Project.objects.filter(pk__in=self.projects)

    def issues(self):
        # not issue_objects: archiving an item mustn't break the addresses that cite it
        return Issue.objects.filter(
            Q(project_id__in=self.projects) | Q(project_id__in=self.own_items_only, created_by=self.user)
        )

    def comments(self):
        return IssueComment.objects.filter(issue__in=self.issues().values("pk"))

    def repos(self):
        return Repo.objects.filter(
            workspace__slug=self.slug,
            pk__in=Repo.projects.through.objects.filter(project__in=self.projects).values("repo"),
        )

    def groups(self):
        return Group.objects.filter(
            Q(pk__in=self.repos().values("group")) | Q(project_links__project__in=self.projects),
            workspace__slug=self.slug,
        ).distinct()

    def features(self):
        return Feature.objects.filter(project_id__in=self.projects)

    def docs(self):
        workspace_wide = Q(**{f"{name}__isnull": True for name in ANCHORS})
        return (
            Doc.objects.filter(workspace__slug=self.slug)
            .filter(
                workspace_wide
                | Q(project_id__in=self.projects)
                | Q(repo__in=self.repos().values("pk"))
                | Q(group__in=self.groups().values("pk"))
                | Q(feature__in=self.features().values("pk"))
                | Q(issue__in=self.issues().values("pk"))
            )
            .select_related(*TARGETS)
        )

    def entries(self):
        return Entry.objects.filter(doc__in=self.docs().values("pk")).select_related(
            "from_comment", "from_step", *(f"doc__{name}" for name in TARGETS)
        )

    def revisions(self):
        """Revisions of the docs they read, and those with no doc (yet) whose target they read."""
        return Revision.objects.filter(
            Q(doc__in=self.docs().values("pk"))
            | Q(doc__isnull=True)
            & (
                Q(workspace_wide=True)
                | Q(issue__in=self.issues().values("pk"))
                | Q(
                    issue__isnull=True,
                    pk__in=Revision.projects.through.objects.filter(project__in=self.projects).values("revision"),
                )
            ),
            workspace__slug=self.slug,
        )

    def doc_at(self, address):
        """The readable doc at a parsed address, or None, whether it's missing or not theirs. Every item has a
        spec, so one that's missing is created."""
        if address.form == "levels":  # the policy, which is not a doc
            return None
        where = {
            "charter": lambda: {"kind": "charter"},
            "reference": lambda: {"kind": "reference", "slug": address.name},
            "spec": lambda: {"kind": "spec", **self._issue(address)},
            "design": lambda: {"kind": "design", **self._issue(address)},
            "feature": lambda: {
                "kind": "feature",
                "feature__project__identifier": address.project,
                "feature__slug": address.name,
            },
            "repo": lambda: {"kind": "repo_profile", "repo__name": address.name},
            "group": lambda: {"kind__in": ["repo_profile", "project_profile"], "group__name": address.name},
            "profile": lambda: {"kind": "project_profile", "project__identifier": address.project},
            "product": lambda: {"kind": "product", "project__identifier": address.project},
        }[address.form]()
        found = self.docs().filter(**where).first()
        if found is None and address.form == "spec":
            at = {"project__identifier": address.project, "sequence_id": address.number}
            item = self.issues().filter(**at).values_list("pk", flat=True).first()
            found = item and self.specs([item]).first()
        return found

    @staticmethod
    def _issue(address):
        return {"issue__project__identifier": address.project, "issue__sequence_id": address.number}

    def specs(self, issue_ids):
        """The specs of those of these items the caller reads, created where missing."""
        issues = self.issues().filter(pk__in=issue_ids)
        specs.ensure(issues.select_related("state"))
        return self.docs().filter(kind=Doc.Kind.SPEC, issue__in=issues.values("pk"))

    def entries_at(self, addresses):
        """The readable entries at these entry addresses, whatever their status."""
        docs = {}
        for address in addresses:
            docs.setdefault(address.doc, []).append(address)
        found = []
        for group in docs.values():
            doc = self.doc_at(group[0])
            if doc:
                found += Entry.objects.filter(doc=doc, key__in=[address.key for address in group])
        return found

    def entry_at(self, address):
        doc = self.doc_at(address)
        return doc and self.entries().filter(doc=doc, key=address.key).first()
