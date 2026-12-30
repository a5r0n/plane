# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The context query: the rules that bind an item, a feature, a repo or a project, what else there is to read
about it, and a version that moves when either does."""

import hashlib
import json

from django.db.models import Q
from rest_framework import status
from rest_framework.response import Response

from plane.db.models import IssueRelation
from plane.ext.effects.core import CLOSED_GROUPS
from plane.ext.epics.scope import epic_scope
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError, parse
from plane.ext.knowledge.models import MAX_STATEMENT, Doc, Entry, Revision
from plane.ext.knowledge.operations import RevisionError
from plane.ext.knowledge.revisions import find_item
from plane.ext.knowledge.scope import ENDED, LARGE, Scope, Walk, address_of_feature, is_goal, name_of
from plane.ext.knowledge.sources import Sources
from plane.ext.knowledge.specs import address_of
from plane.ext.knowledge.views import KnowledgeBase, _error
from plane.ext.models import StepBlock
from plane.ext.session import Session

RELATED = 100  # blockers and siblings listed, together
STATED = {"Must hold", "Out of scope", "Done", "Open questions"}  # a text here is itself the statement: never cut


@epic_scope("all")
def context(reader, scope):
    """What `scope`, which holds only its start yet, has in context."""
    Walk(reader, [scope])
    data = {
        "start": _start(scope),
        "binding": _binding(reader, scope),
        "available": {
            "docs": [_doc(placed) for placed in scope.docs],
            "incidents": [
                {"address": entry.address, "body": entry.body, "reason": entry.reason}
                for entry in scope.entries()
                if entry.kind == Entry.Kind.INCIDENT
            ],
            "sources": Sources(reader, [scope]).of(scope),
            "related": _related(reader, scope),
            "pending": _pending(reader, scope),
        },
        "over_budget": _over_budget(scope),
        "stopped": scope.stopped,  # last: the lists above may add to it
    }
    answer = {"version": version(data), **data}  # of the full words, so a change past a cut moves it too
    answer["binding"] = [
        {key: value for key, value in row.items() if value not in ("", None, [])} for row in data["binding"]
    ]
    return _short(answer)


def _short(value):
    """`value` with every long text cut to its first line. Reading its address gives the rest."""
    if isinstance(value, list):
        return [_short(inner) for inner in value]
    if not isinstance(value, dict):
        return value
    value = {key: _short(inner) for key, inner in value.items()}
    body = value.get("body") if "address" in value else None
    if body and len(body) > MAX_STATEMENT and value.get("section") not in STATED:
        return {**value, "body": (body.strip().splitlines() or [body])[0][:MAX_STATEMENT], "cut": True}
    return value


def version(data):
    """A hash of all the query returns, whatever order its rows came in. Only the docs' order counts, since it
    says whose rule wins."""

    def steady(value):
        if isinstance(value, dict):
            return {key: steady(inner) for key, inner in value.items()}
        if isinstance(value, list):
            return sorted((steady(inner) for inner in value), key=_text)
        return value

    order = [doc["address"] for doc in data["available"]["docs"]]
    return hashlib.sha256(_text([order, steady(data)]).encode()).hexdigest()


def _text(value):
    return json.dumps(value, sort_keys=True, default=str)


def _start(scope):
    if scope.item is not None:
        name = name_of(scope.item)
    elif scope.feature is not None:
        name = address_of_feature(scope.feature)
    elif scope.repo is not None:
        name = scope.repo.label
    else:
        name = f"project:{scope.project.identifier}"
    return {"at": name, "project": scope.project.identifier if scope.project is not None else None}


def _doc(placed):
    doc = placed.doc
    return {
        "address": str(doc.address),
        "kind": doc.kind,
        "status": doc.status,
        "summary": doc.summary,
        "why": placed.why,
        "goal": _goal(placed.entries),
    }


def _goal(entries):
    return [{"address": entry.address, "body": entry.body} for entry in entries if is_goal(entry)]


def _binding(reader, scope):
    """The most specific doc's first. A charter rule that gives way has what overrides it beside it."""
    entries = [entry for placed in scope.docs for entry in placed.binding]
    over = {}
    for placed in scope.docs:
        for entry in placed.binding if placed.above else placed.entries:  # an override can be of any kind
            if entry.overrides_id:
                over.setdefault(entry.overrides_id, []).append(entry)
    challenges = {}
    pending = reader.revisions().filter(status=Revision.Status.PROPOSED, challenged__in=[e.pk for e in entries])
    for revision in pending:
        challenges.setdefault(revision.challenged_id, []).append(revision)
    ruled = {entry.pk: entry.address for entry in entries if entry.pk in over}
    return [
        {
            "address": entry.address,
            "kind": entry.kind,
            "section": entry.section,
            "body": entry.body,
            "reason": entry.reason,
            "confirmed": entry.confirmed,
            "overrides": ruled.get(entry.overrides_id),
            "overridden_by": [
                {"address": other.address, "body": other.body, "reason": other.reason}
                for other in over.get(entry.pk, [])
                if not entry.floor
            ],
            "challenges": [
                {"revision": revision.pk, **(revision.challenge or {})} for revision in challenges.get(entry.pk, [])
            ],
        }
        for entry in entries
    ]


def _related(reader, scope):
    """The open items that block this one or share its parent, by title and Goal."""
    item = scope.item
    if item is None:
        return []
    blocks = IssueRelation.objects.filter(issue=item, relation_type="blocked_by").values("related_issue")
    steps = StepBlock.objects.filter(issue=item, closed_at__isnull=True).values("related_issue")
    here = [item.pk, *(issue.pk for issue in scope.above)]
    near = reader.issues().exclude(pk__in=here).exclude(state__group__in=CLOSED_GROUPS)
    near = near.select_related("project").defer(*LARGE).order_by("project__identifier", "-sequence_id")
    blockers = list(near.filter(Q(pk__in=blocks) | Q(pk__in=steps))[: RELATED + 1])
    siblings = near.filter(parent_id=item.parent_id) if item.parent_id else near.none()
    siblings = list(siblings.exclude(pk__in=[issue.pk for issue in blockers])[: RELATED + 1])
    found = [(issue, f"blocks {name_of(item)}") for issue in blockers]
    found += [(issue, f"shares a parent with {name_of(item)}") for issue in siblings]
    if len(found) > RELATED:
        why = f"more than {RELATED} items block {name_of(item)} or share its parent"
        scope.stopped.append({"at": name_of(found[RELATED - 1][0]), "why": why})
    found = found[:RELATED]
    goals = {}
    entries = Entry.objects.filter(
        doc__kind=Doc.Kind.SPEC, doc__issue__in=[issue.pk for issue, _ in found], status=Entry.Status.ACTIVE
    ).exclude(doc__status__in=ENDED)
    for entry in entries.select_related("doc__issue__project"):
        goals.setdefault(entry.doc.issue_id, []).append(entry)
    return [
        {
            "address": address_of(issue).doc,
            "title": issue.name,
            "goal": _goal(goals.get(issue.pk, [])),
            "why": why,
        }
        for issue, why in found
    ]


def _pending(reader, scope):
    """Proposals against a doc in scope, also one that only an accept would create."""
    at = Q(doc__in=[*(placed.doc.pk for placed in scope.docs), *scope.empty]) | Q(
        doc__isnull=True, address__in=scope.unwritten
    )
    return [
        {
            "revision": revision.pk,
            "address": revision.address,
            "reason": revision.reason,
            "level": revision.level,
            "waits_on": revision.waits_on,
        }
        for revision in reader.revisions().filter(at, status=Revision.Status.PROPOSED)
    ]


def _over_budget(scope):
    found = []
    for placed in scope.docs:
        budget = placed.doc.soft_budget
        statements = sum(entry.kind not in (Entry.Kind.TEXT, Entry.Kind.SOURCE) for entry in placed.entries)
        if budget is not None and statements > budget:
            found.append({"address": str(placed.doc.address), "statements": statements, "budget": budget})
    return found


class NotFound(Exception):
    pass


def find_start(reader, params):
    """The scope a request asks for, holding only its start."""
    item, address, project = (params.get(name) for name in ("item", "address", "project"))
    if bool(item) == bool(address):
        raise AddressError("pass one of item, such as KEY-12, or address, a feature's, repo's or project's")
    if any("\x00" in text for text in (item, address, project) if text):
        raise AddressError("parameters can't hold a null character")
    if item:
        if project:
            raise AddressError("project goes with a repo's address")
        try:
            return Scope(item=find_item(reader, item))
        except RevisionError as exc:
            raise NotFound(str(exc)) from None
    at = parse(address)
    if at.form not in ("feature", "repo", "profile", "product") or at.key:
        raise AddressError(f"{address!r} is not a feature, repo or project: for a work item, pass item=KEY-12")
    if project and at.form != "repo":
        raise AddressError("project goes with a repo's address")
    if at.form == "repo":
        return _repo(reader, at, project)
    if at.form == "feature":
        found = reader.features().filter(project__identifier=at.project, slug=at.name)
        found = found.select_related("project").first()
        scope = found and Scope(feature=found)
    else:
        found = reader.visible_projects().filter(identifier=at.project).first()
        scope = found and Scope(project=found)
    if not scope:
        raise NotFound(f"nothing at {address!r} that you can read")
    return scope


def _repo(reader, at, project):
    repo = reader.repos().filter(name=at.name).select_related("group").first()
    if repo is None:
        raise NotFound(f"nothing at {str(at)!r} that you can read")
    serves = reader.visible_projects().filter(squadron_repos=repo)
    if project:
        named = serves.filter(identifier=project).first()
        if named is None:
            raise NotFound(f"{repo.label} serves no project {project!r} that you can read")
        return Scope(repo=repo, project=named)
    # counted over all it serves: reading only one of them doesn't make that the one meant
    return Scope(repo=repo, project=serves.first() if repo.projects.count() == 1 else None)


class ContextEndpoint(KnowledgeBase):
    """GET ?item=KEY-12, or ?address=<feature, repo or project> (a repo with &project=KEY when it serves several).
    &fields=version answers with the version alone."""

    def get(self, request, slug):
        fields = request.query_params.get("fields")
        if fields not in (None, "", "version"):
            return _error("fields takes only version")
        reader = Reader(request.user, slug)
        try:
            scope = find_start(reader, request.query_params)
        except AddressError as exc:
            return _error(str(exc))
        except NotFound as exc:
            return _error(str(exc), status.HTTP_404_NOT_FOUND)
        data = context(reader, scope)
        return Response({"version": data["version"]} if fields else data)


class SessionContextEndpoint(Session, ContextEndpoint):
    pass
