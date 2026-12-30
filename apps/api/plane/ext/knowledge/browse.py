# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The web app's knowledge pages: a project's docs, one page per address, and the inbox."""

import uuid
from urllib.parse import quote

from django.db.models import Q
from rest_framework import status
from rest_framework.response import Response

from plane.db.models import Issue
from plane.ext.effects.core import CLOSED_GROUPS
from plane.ext.epics.scope import epic_scope
from plane.ext.knowledge import identities, levels
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError, parse
from plane.ext.knowledge.models import Doc, FeatureChange, LevelsPolicy, Revision
from plane.ext.knowledge.revision_views import RevisionBase, revision_data
from plane.ext.knowledge.scope import name_of
from plane.ext.knowledge.standing import Standing
from plane.ext.knowledge.views import KnowledgeBase, LevelsEndpoint, _error, doc_data, entry_data
from plane.ext.session import Session

LISTED = 100  # cards per inbox list, and open items per feature


def waiting_on(reader, who):
    """Proposed revisions that wait on "owner" or "review", as Revision.waits_on says."""
    found = reader.revisions().filter(status=Revision.Status.PROPOSED)
    return found.filter(level=1) if who == "review" else found.filter(Q(level__isnull=True) | ~Q(level=1))


GROUPS = ("status", "retire", "read")  # how much reading a proposal takes, least first


def _only_status(op):
    return set(op) - {"op", "result"} == {"status"}


def group_of(operations):
    """`status` when it only moves statuses, `retire` when it only retires entries, else `read`."""
    if operations and all(op["op"] in ("doc", "feature") and _only_status(op) for op in operations):
        return "status"
    if operations and all(op["op"] == "retire" for op in operations):
        return "retire"
    return "read"


def counted(found):
    """How many of these revisions fall in each group."""
    counts = dict.fromkeys(GROUPS, 0)
    for operations in found.values_list("operations", flat=True):
        counts[group_of(operations)] += 1
    return counts


def decider(user, slug):
    """(a proposal as revision_data shows it) -> whether this user may decide it."""
    me = str(user.id)
    owner = identities.is_owner(me)
    policy = LevelsPolicy.objects.filter(workspace__slug=slug).first()
    # with no readable identity config nobody decides, so nobody is offered to
    reviewer = identities.readable() and bool(policy) and me in levels.reviewers(levels.load(policy.workspace_id))
    return lambda card: owner or (card["waits_on"] == "review" and reviewer and str(card["proposed_by"]) != me)


def cards(reader, rows, decides):
    """Waiting proposals as the web app shows them: whether this user may decide each, and what keeps it from an
    accept."""
    rows, marks = list(rows), Standing(reader)
    shown = revision_data(reader, rows)
    for card, revision in zip(shown, rows, strict=True):
        card.update(can_decide=decides(card), group=group_of(revision.operations), **marks.of(revision))
    return shown


def title_of(doc):
    if doc.anchor is None or doc.kind == Doc.Kind.REFERENCE:
        return doc.slug or "Charter"
    target = getattr(doc, doc.anchor)
    return f"{name_of(target)} {target.name}" if doc.anchor == "issue" else target.name


def row(doc):
    return {
        "address": str(doc.address),
        "kind": doc.kind,
        "title": title_of(doc),
        "summary": doc.summary,
        "status": doc.status,
    }


class IndexEndpoint(Session, KnowledgeBase):
    """GET ?project=<id>: the project's product doc, features and docs, and how much waits in the inbox."""

    def get(self, request, slug):
        reader = Reader(request.user, slug)
        try:
            pk = uuid.UUID(request.query_params.get("project", ""))
        except ValueError:
            return _error("project must be a project's id")
        project = reader.visible_projects().filter(pk=pk, workspace__slug=slug).first()
        if project is None:
            return _error("Project not found", status.HTTP_404_NOT_FOUND)
        repos = reader.repos().filter(projects=project)
        groups = reader.groups().filter(Q(repos__in=repos) | Q(project_links__project=project))
        here = (
            Q(project=project)
            | Q(repo__in=repos.values("pk"))
            | Q(group__in=groups.values("pk"))
            | Q(feature__project=project)
            | Q(issue__project=project)
        )
        nowhere = Q(project=None, repo=None, group=None, feature=None, issue=None)
        kind, docs = Doc.Kind, {}
        for doc in (
            reader.docs().filter(here | nowhere).exclude(kind=kind.SPEC).exclude(status__in=("settled", "retired"))
        ):
            docs.setdefault(doc.kind, []).append(doc)
        product = next(iter(docs.get(kind.PRODUCT, [])), None)
        summaries = {doc.feature_id: doc.summary for doc in docs.get(kind.FEATURE, [])}
        features = reader.features().filter(project=project).exclude(status="removed").select_related("parent")
        return Response(
            {
                "owner": identities.is_owner(request.user.id),
                "waiting": {
                    **{who: waiting_on(reader, who).count() for who in ("owner", "review")},
                    "groups": counted(waiting_on(reader, "owner")),
                },
                "product": product and doc_data(reader, product),
                "features": [
                    {
                        "address": f"feature:{project.identifier}/{feature.slug}",
                        "slug": feature.slug,
                        "name": feature.name,
                        "status": feature.status,
                        "parent": feature.parent.slug if feature.parent else None,
                        "summary": summaries.get(feature.pk, ""),
                    }
                    for feature in features
                ],
                "docs": [
                    row(doc)
                    for one in (
                        kind.CHARTER,
                        kind.PROJECT_PROFILE,
                        kind.REPO_PROFILE,
                        kind.DESIGN,
                        kind.REFERENCE,
                    )
                    for doc in docs.get(one, [])
                ],
            }
        )


class PageEndpoint(Session, KnowledgeBase):
    """GET ?address=<any address>: what its page shows. `entry` is the one named, whatever its status."""

    def get(self, request, slug):
        try:
            address = parse(request.query_params.get("address"))
        except AddressError as exc:
            return _error(str(exc))
        reader = Reader(request.user, slug)
        page = {"address": str(address), "owner": identities.is_owner(request.user.id)}
        if address.form == "levels":
            answer = LevelsEndpoint.get(self, request, slug)
            return Response({**page, "levels": answer.data}) if answer.status_code == 200 else answer
        if address.form == "file":
            repo = reader.repos().filter(name=address.name).first()
            if repo is None:
                return _error("Repo not found", status.HTTP_404_NOT_FOUND)
            return Response({**page, "file": {"repo": repo.name, "path": address.path, "url": file_url(repo, address)}})
        doc = reader.doc_at(address)
        if doc is None:
            feature = feature_at(reader, address)
            if feature is None:
                return _error("Doc not found", status.HTTP_404_NOT_FOUND)
            return Response(
                {**page, "doc": unwritten(address, feature), "entry": None, "items": open_items(reader, feature)}
            )
        entry = reader.entry_at(address) if address.key else None
        return Response(
            {
                **page,
                "doc": {**doc_data(reader, doc), "title": title_of(doc)},
                "entry": entry_data(reader, [entry])[0] if entry else None,
                "items": open_items(reader, doc.feature) if doc.kind == Doc.Kind.FEATURE else None,
            }
        )


def feature_at(reader, address):
    if address.form != "feature":
        return None
    return reader.features().filter(project__identifier=address.project, slug=address.name).first()


def unwritten(address, feature):
    """What a page shows as the doc of a feature that has none yet."""
    return {
        "address": address.doc,
        "kind": Doc.Kind.FEATURE,
        "title": feature.name,
        "summary": "",
        "status": "active",
        "sections": [],
        "entries": [],
    }


def file_url(repo, address):
    if not repo.github:
        return None
    view = "tree" if address.path.endswith("/") else "blob"
    anchor = f"#{quote(address.heading)}" if address.heading else ""
    return f"https://github.com/{repo.github}/{view}/{quote(repo.default_branch)}/{quote(address.path)}{anchor}"


@epic_scope("all")
def open_items(reader, feature):
    """The open work items that change a feature, newest first."""
    changing = FeatureChange.objects.filter(feature=feature).values("issue")
    found = (
        Issue.issue_objects.filter(pk__in=reader.issues().filter(pk__in=changing).values("pk"))
        .exclude(state__group__in=CLOSED_GROUPS)
        .select_related("project", "state")
        .order_by("-created_at")
    )
    return [
        {"item": name_of(issue), "name": issue.name, "state": issue.state.name if issue.state else None}
        for issue in found[:LISTED]
    ]


class InboxEndpoint(Session, RevisionBase):
    """GET: the proposals that wait on the owner, then those that wait on a review, newest first."""

    http_method_names = ["get"]

    def get(self, request, slug):
        reader, decides = Reader(request.user, slug), decider(request.user, slug)

        def listed(who):
            found = self.rows(reader).filter(pk__in=waiting_on(reader, who).values("pk"))
            shown = cards(reader, found.order_by("-created_at", "id")[:LISTED], decides)
            return {"total": found.count(), "results": shown, "groups": counted(found)}

        return Response({"owner": listed("owner"), "review": listed("review")})
