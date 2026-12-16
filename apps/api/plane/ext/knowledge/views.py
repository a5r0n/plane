# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Knowledge reads: a doc or an entry by its address, entries by their text, and entries watching a path."""

from django.db.models import Q
from rest_framework import status
from rest_framework.response import Response

from plane.api.views.base import BaseAPIView
from plane.app.permissions import WorkspaceEntityPermission
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError, covering, parse
from plane.ext.knowledge.models import Doc, Entry, EntryWatch, FeatureRepo, LevelsPolicy
from plane.ext.knowledge.policy import PolicyError, check
from plane.ext.session import Session

ENTRY_QUERIES = ("address", "search", "watches")


def _error(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"error": message}, status=code)


def entry_data(reader, entries):
    """Entries as the API shows them. What an entry points at is left out when the reader can't open it."""
    entries = list(entries)
    linked = {pk for e in entries for pk in (e.superseded_by_id, e.overrides_id) if pk}
    addresses = {e.pk: e.address for e in reader.entries().filter(pk__in=linked)} if linked else {}
    origins = {e.from_issue_id for e in entries} | {e.from_comment.issue_id for e in entries if e.from_comment}
    origins |= {e.from_step.issue_id for e in entries if e.from_step}
    items = {
        issue.pk: f"{issue.project.identifier}-{issue.sequence_id}"
        for issue in reader.issues().filter(pk__in=origins - {None}).select_related("project")
    }
    watches = {}
    for watch in EntryWatch.objects.filter(entry__in=entries, repo__in=reader.repos()).select_related("repo"):
        watches.setdefault(watch.entry_id, []).append(f"repo:{watch.repo.name}:{watch.path}")

    def came_from(entry):
        comment, step = entry.from_comment, entry.from_step
        issue_id = (comment and comment.issue_id) or (step and step.issue_id) or entry.from_issue_id
        seen = issue_id in items
        return {
            "item": items.get(issue_id),
            "comment": comment.pk if comment and seen else None,
            "step": step.pk if step and seen else None,
            "source": entry.from_source,
        }

    def row(entry):
        data = {
            "id": entry.pk,
            "address": entry.address,
            "key": entry.key,
            "kind": entry.kind,
            "section": entry.section,
            "body": entry.body,
            "reason": entry.reason,
            "status": entry.status,
            "superseded_by": addresses.get(entry.superseded_by_id),
            "confirmed": entry.confirmed,
            "last_confirmed_at": entry.last_confirmed_at,
            "last_cited_at": entry.last_cited_at,
            "from": came_from(entry),
            "floor": entry.floor,
            "overrides": addresses.get(entry.overrides_id),
            "watches": watches.get(entry.pk, []),
            "created_at": entry.created_at,
            "updated_at": entry.updated_at,
        }
        if entry.kind == Entry.Kind.SOURCE:
            data["source"] = {
                "target": entry.target,
                "readable": entry.readable,
                "required": entry.required,
                "public_docs": entry.public_docs,
            }
        return data

    return [row(entry) for entry in entries]


def anchor_data(reader, doc):
    """What the doc is anchored to, naming only the projects, repos and features the reader can see."""
    if doc.anchor is None:
        return {"type": "workspace"}
    target = getattr(doc, doc.anchor)
    data = {"type": doc.anchor, "id": target.pk}
    if doc.anchor == "issue":
        return {**data, "name": target.name, "identifier": f"{target.project.identifier}-{target.sequence_id}"}
    data["name"] = target.name
    if doc.anchor == "project":
        data["identifier"] = target.identifier
    elif doc.anchor == "repo":
        group = reader.groups().filter(pk=target.group_id).first()
        data.update(
            kind=target.kind,
            github=target.github,
            default_branch=target.default_branch,
            owner_merges=target.owner_merges,
            label=target.label,
            group=group.name if group else None,
            projects=_identifiers(reader.visible_projects().filter(squadron_repos=target)),
        )
    elif doc.anchor == "group":
        data.update(
            kind=target.kind,
            repos=list(reader.repos().filter(group=target).values_list("name", flat=True)),
            projects=_identifiers(reader.visible_projects().filter(squadron_group__group=target)),
        )
    elif doc.anchor == "feature":
        parent = reader.features().filter(pk=target.parent_id).first()
        links = FeatureRepo.objects.filter(feature=target, repo__in=reader.repos()).select_related("repo")
        data.update(
            slug=target.slug,
            status=target.status,
            project=target.project.identifier,
            parent=parent.slug if parent else None,
            repos=[{"repo": link.repo.name, "folder": link.folder} for link in links],
        )
    return data


def _identifiers(projects):
    return list(projects.order_by("identifier").values_list("identifier", flat=True))


def doc_data(reader, doc):
    return docs_data(reader, [doc])[0]


def docs_data(reader, docs):
    """Docs as the API shows them, with their active entries."""
    docs, entries = list(docs), {}
    active = list(reader.entries().filter(doc__in=docs, status=Entry.Status.ACTIVE))
    for entry, data in zip(active, entry_data(reader, active), strict=True):
        entries.setdefault(entry.doc_id, []).append(data)
    return [_doc_row(reader, doc, entries.get(doc.pk, [])) for doc in docs]


def _doc_row(reader, doc, entries):
    return {
        "id": doc.pk,
        "address": str(doc.address),
        "kind": doc.kind,
        "anchor": anchor_data(reader, doc),
        "summary": doc.summary,
        "status": doc.status,
        "baseline": doc.baseline_id,
        "baselined_at": doc.baselined_at,
        "budget": doc.soft_budget,
        "sections": Doc.SECTIONS[doc.kind],
        "entries": entries,
        "created_at": doc.created_at,
        "updated_at": doc.updated_at,
    }


class KnowledgeBase(BaseAPIView):
    permission_classes = [WorkspaceEntityPermission]
    http_method_names = ["get"]

    def address(self, entry=None, text=None):
        """The address asked for; AddressError unless it names an entry (`entry`), a doc (not `entry`) or either."""
        address = parse(self.request.query_params["address"] if text is None else text)
        if address.form == "file":
            raise AddressError(f"{str(address)!r} is a file: read it in the repo")
        if address.form == "levels":
            raise AddressError("'levels' is the levels policy: read it from levels/")
        if entry and not address.key:
            raise AddressError(f"{str(address)!r} is a doc: name one entry, such as {address.doc}#R1")
        if address.key and entry is False:
            raise AddressError(f"{str(address)!r} is an entry: read it from entries/")
        return address


class DocEndpoint(KnowledgeBase):
    """GET ?address=<doc>: the doc with its active entries."""

    def get(self, request, slug):
        if not request.query_params.get("address"):
            return _error("address is required")
        try:
            address = self.address(entry=False)
        except AddressError as exc:
            return _error(str(exc))
        reader = Reader(request.user, slug)
        doc = reader.doc_at(address)
        if doc is None:
            return _error("Doc not found", status.HTTP_404_NOT_FOUND)
        return Response(doc_data(reader, doc))


class EntryEndpoint(KnowledgeBase):
    """GET one of ?address=<entry>, ?search=<text> or ?watches=repo:<name>:<path> (repeatable)."""

    def get(self, request, slug):
        asked = [name for name in ENTRY_QUERIES if request.query_params.get(name)]
        if len(asked) != 1:
            return _error(f"pass one of {', '.join(ENTRY_QUERIES)}")
        reader = Reader(request.user, slug)
        try:
            if asked == ["address"]:
                return self.one(reader)
            found = self.matching(reader) if asked == ["search"] else self.watching(reader)
        except AddressError as exc:
            return _error(str(exc))
        return self.paginate(
            request=request,
            queryset=found.filter(status=Entry.Status.ACTIVE)
            .exclude(doc__kind=Doc.Kind.SPEC, doc__status="closed")  # it ended with its item
            .order_by("-created_at", "id"),
            on_results=lambda entries: entry_data(reader, entries),
            default_per_page=100,
            max_per_page=100,
        )

    def one(self, reader):
        entry = reader.entry_at(self.address(entry=True))
        if entry is None:
            return _error("Entry not found", status.HTTP_404_NOT_FOUND)
        return Response(entry_data(reader, [entry])[0])

    def matching(self, reader):
        text = self.request.query_params["search"]
        if "\x00" in text:
            raise AddressError("search can't hold a null character")
        return reader.entries().filter(Q(body__icontains=text) | Q(reason__icontains=text))

    def watching(self, reader):
        wanted = Q()
        for text in self.request.query_params.getlist("watches"):
            address = parse(text)
            if address.form != "file" or address.heading:
                raise AddressError(f"{text!r} is not a repo path, such as repo:api:src/app.py")
            wanted |= Q(repo__name=address.name, path__in=covering(address.path))
        return reader.entries().filter(
            pk__in=EntryWatch.objects.filter(wanted, repo__in=reader.repos()).values("entry")
        )


class LevelsEndpoint(KnowledgeBase):
    """GET the workspace's levels policy; 404 when there is none, 503 when it can't be trusted."""

    def get(self, request, slug):
        row = LevelsPolicy.objects.filter(workspace__slug=slug).first()
        if row is None:
            return _error("No levels policy is set", status.HTTP_404_NOT_FOUND)
        try:
            return Response({"policy": check(row.policy), "updated_at": row.updated_at})
        except PolicyError as exc:
            return _error(f"The levels policy can't be read: {exc}", status.HTTP_503_SERVICE_UNAVAILABLE)


# the web app's session twins


class SessionLevelsEndpoint(Session, LevelsEndpoint):
    pass


class SessionDocEndpoint(Session, DocEndpoint):
    pass


class SessionEntryEndpoint(Session, EntryEndpoint):
    pass
