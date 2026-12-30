# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Revision routes: propose, list, read and decide. See FORK.md, Knowledge."""

import json
from datetime import timezone as dt_timezone

from django.db import IntegrityError
from django.db.models import Q
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.response import Response

from plane.db.models import Workspace
from plane.ext.knowledge import identities, levels, revisions
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.addresses import AddressError, parse
from plane.ext.knowledge.models import Revision
from plane.ext.knowledge.operations import RevisionError
from plane.ext.knowledge.views import KnowledgeBase, _error
from plane.ext.session import Session


class Names:
    """Leaves out of stored operations the projects, repos, features and entries a reader can't open."""

    def __init__(self, reader):
        self.reader = reader
        self.known = {}

    def sees(self, kind, name):
        if (kind, name) not in self.known:
            self.known[kind, name] = self._look(kind, name)
        return self.known[kind, name]

    def _look(self, kind, name):
        if kind == "project":
            return self.reader.visible_projects().filter(identifier=name).exists()
        if kind in ("repo", "group"):
            found = self.reader.repos() if kind == "repo" else self.reader.groups()
            return found.filter(name=name).exists()
        try:
            address = parse(name)
        except AddressError:
            return False
        if kind == "watch":
            return self.sees("repo", address.name)
        if kind == "entry":
            return bool(address.key and self.reader.entry_at(address))
        features = self.reader.features().filter(project__identifier=address.project, slug=address.name)
        return address.form == "feature" and features.exists()

    def operation(self, op):
        out = self.fields(op["op"], {key: value for key, value in op.items() if key != "result"})
        before = op["result"]["before"]
        if before and op["op"] in ("edit", "supersede", "retire"):
            before = {key: self.fields(op["op"], state) for key, state in before.items()}
        elif before:
            before = self.fields(op["op"], before)
        return {**out, "before": before, "touches": op["result"].get("touches", [])}

    def fields(self, name, values):
        lists = {
            "repo": {key: "project" for key in ("add_projects", "remove_projects", "projects")},
            "changes": {key: "feature" for key in ("add", "remove", "changes")},
        }.get(name, {"watches": "watch"})
        one = {"group": "group", "overrides": "entry"}
        out = {}
        for key, value in values.items():
            if key in lists:
                value = [item for item in value if self.sees(lists[key], item)]
            elif name == "feature" and key in ("add_repos", "remove_repos", "repos"):
                value = [item for item in value if self.sees("repo", item["repo"])]
            elif key in one and value is not None and not self.sees(one[key], value):
                value = None
            elif name == "doc" and key == "anchor":
                ((kind, target),) = value.items()
                if kind != "item" and not self.sees(kind, target):
                    value = None
            out[key] = value
        return out


def revision_data(reader, rows):
    rows = list(rows)
    names = Names(reader)
    causes = {row.cause_comment or row.cause_step for row in rows} - {None}
    wanted = {cause.issue_id for cause in causes} | {row.item_id for row in rows} - {None}
    items = {
        issue.pk: f"{issue.project.identifier}-{issue.sequence_id}"
        for issue in reader.issues().filter(pk__in=wanted).select_related("project")
    }

    replaced = [row.pk for row in rows if row.status == Revision.Status.REPLACED]
    gone = (Revision.Status.REJECTED, Revision.Status.WITHDRAWN)
    later = Revision.objects.filter(replaces__in=replaced).exclude(status__in=gone) if replaced else ()
    replaced_by = {row.replaces_id: row.pk for row in later}

    def cause_of(row):
        said = row.cause_comment or row.cause_step
        if said is None or said.issue_id not in items:
            return None
        return {
            "item": items[said.issue_id],
            "comment": row.cause_comment_id,
            "step": row.cause_step_id,
            "quote": row.quote,
        }

    def challenge_of(row):
        if row.challenge is None:
            return None
        rule = row.challenged.address if row.challenged else None
        return {"rule": rule if rule and names.sees("entry", rule) else None, **row.challenge}

    def plan_of(row):
        """Its words are a comment's, so only for those who read the item it's on."""
        if row.plan is None or row.item_id not in items:
            return None
        if "entry" in row.plan:
            return row.plan if names.sees("entry", row.plan["entry"]) else None
        return row.plan if reader.comments().filter(pk=row.plan["comment"]).exists() else None

    return [
        {
            "id": row.pk,
            "address": row.address,
            "status": row.status,
            "level": row.level,
            "rules": row.rules,
            "waits_on": row.waits_on,
            "item": items.get(row.item_id),
            "plan": plan_of(row),
            "reason": row.reason,
            "operations": [names.operation(op) for op in row.operations],
            "challenge": challenge_of(row),
            "replaces": row.replaces_id,
            "replaced_by": replaced_by.get(row.pk),
            "cause": cause_of(row),
            "proposed_by": row.created_by_id,
            "provenance": {
                "channel": row.channel or None,
                "session": row.client_session or None,
                "agent": row.client_agent or None,
            },
            "decided_by": row.decided_by_id,
            "decided_at": row.decided_at,
            "note": row.note,
            "created_at": row.created_at,
        }
        for row in rows
    ]


def moment(params, name):
    raw = params.get(name)
    if not raw:
        return None
    try:
        found = parse_datetime(raw.replace(" ", "+"))  # an unencoded '+' arrives as a space
    except ValueError:
        found = None
    if found is None:
        raise RevisionError(f"{name} must be an ISO 8601 datetime")
    return found if found.tzinfo else found.replace(tzinfo=dt_timezone.utc)


class RevisionBase(KnowledgeBase):
    http_method_names = ["get", "post"]

    def rows(self, reader):
        return reader.revisions().select_related("cause_comment", "cause_step", "challenged__doc")

    def answer(self, request, slug, act, code=status.HTTP_200_OK):
        """Run `act` and answer with the revision it returns, or with why it refused."""
        if "\\u0000" in json.dumps(request.data, default=str):
            return _error("text can't hold a null character")
        try:
            revision = act()
        except (RevisionError, AddressError) as exc:
            return _error(str(exc))
        except revisions.Conflict as exc:
            return _error(str(exc), status.HTTP_409_CONFLICT)
        except revisions.Denied as exc:
            return _error(str(exc), status.HTTP_403_FORBIDDEN)
        except IntegrityError:
            return _error("something else changed this at the same time: try again", status.HTTP_409_CONFLICT)
        reader = Reader(request.user, slug)  # what they read may have just changed
        return Response(revision_data(reader, [revision])[0], status=code)


class RevisionEndpoint(RevisionBase):
    """POST proposes. GET lists, newest first: ?address=, ?since=&until=, ?status=, ?item=KEY-1,
    ?challenge=true|false."""

    def get(self, request, slug):
        params, reader = request.query_params, Reader(request.user, slug)
        found = self.rows(reader)
        try:
            if any("\x00" in value for _, values in params.lists() for value in values):
                raise RevisionError("parameters can't hold a null character")
            since, until = moment(params, "since"), moment(params, "until")
            if since or until:
                found = found.filter(_within("created_at", since, until) | _within("decided_at", since, until))
            if wanted := params.get("status"):
                if wanted not in Revision.Status.values:
                    raise RevisionError(f"status is one of {', '.join(Revision.Status.values)}")
                found = found.filter(status=wanted)
            if marked := params.get("challenge"):
                if marked not in ("true", "false"):
                    raise RevisionError("challenge is true or false")
                found = found.filter(challenge__isnull=marked == "false")
            if params.get("item"):
                found = found.filter(item=revisions.find_item(reader, params["item"]))
            if params.get("address"):
                found = self.history(reader, found, parse(params["address"]))
        except (RevisionError, AddressError) as exc:
            return _error(str(exc))
        if found is None:
            return _error("Nothing found at that address", status.HTTP_404_NOT_FOUND)
        return self.paginate(
            request=request,
            queryset=found.order_by("-created_at", "id"),
            on_results=lambda rows: revision_data(reader, rows),
            default_per_page=100,
            max_per_page=100,
        )

    def history(self, reader, found, address):
        """The revisions of a doc or an entry; None when the caller reads neither it nor a proposal for it."""
        if address.form == "file":
            raise AddressError(f"{str(address)!r} is a file: its history is in its repo")
        doc = reader.doc_at(address)
        at = Q(address=address.doc, doc__isnull=True) | (Q(doc=doc) if doc else Q())
        if address.key:
            if reader.entry_at(address) is None:
                return None
            return found.filter(at, operations__contains=[{"result": {"touches": [address.key]}}])
        if doc is None and not reader.revisions().filter(at).exists():
            return None
        return found.filter(at)

    def post(self, request, slug):
        reader, writer = Reader(request.user, slug), Reader(request.user, slug, writing=True)
        workspace = Workspace.objects.get(slug=slug)
        return self.answer(
            request,
            slug,
            lambda: revisions.propose(request, reader, writer, workspace, request.data),
            status.HTTP_201_CREATED,
        )


def _within(field, since, until):
    found = Q(**{f"{field}__isnull": False})
    if since:
        found &= Q(**{f"{field}__gte": since})
    if until:
        found &= Q(**{f"{field}__lt": until})
    return found


class RevisionDetailEndpoint(RevisionBase):
    http_method_names = ["get"]

    def get(self, request, slug, pk):
        reader = Reader(request.user, slug)
        revision = self.rows(reader).filter(pk=pk).first()
        if revision is None:
            return _error("Revision not found", status.HTTP_404_NOT_FOUND)
        return Response(revision_data(reader, [revision])[0])


class DecideEndpoint(RevisionBase):
    """POST {"decision": "accept"} or {"decision": "reject", "note": ...}: an owner, or at L1 a reviewer. An accept may
    add "leave_out": [operation indexes] and a "note": those go back to the proposer, rejected; the rest apply.
    {"decision": "withdraw"}, with or without a "note": its proposer, and nobody else."""

    http_method_names = ["post"]

    def post(self, request, slug, pk):
        if not Reader(request.user, slug).revisions().filter(pk=pk).exists():
            return _error("Revision not found", status.HTTP_404_NOT_FOUND)
        body = request.data if isinstance(request.data, dict) else {}
        decision = body.get("decision")
        if decision == "withdraw":
            return self.answer(request, slug, lambda: revisions.withdraw(request, pk, body.get("note")))
        try:
            owner = str(request.user.id) in identities.owners()
        except identities.IdentityError as exc:
            return _error(f"nothing can be decided: {exc}", status.HTTP_503_SERVICE_UNAVAILABLE)
        workspace = Workspace.objects.get(slug=slug)
        if not owner and str(request.user.id) not in levels.reviewers(levels.load(workspace.pk)):
            text = "only an owner account decides a revision; its proposer may withdraw it"
            return _error(text, status.HTTP_403_FORBIDDEN)
        if decision not in ("accept", "reject"):
            return _error("decision is accept, reject or withdraw")
        if decision == "reject":
            return self.answer(request, slug, lambda: revisions.reject(request, pk, body.get("note"), owner))
        writer = Reader(request.user, slug, writing=True)
        leave_out, note = body.get("leave_out"), body.get("note")
        return self.answer(request, slug, lambda: revisions.accept(request, writer, pk, owner, leave_out, note))


# the web app's session twins


class SessionRevisionEndpoint(Session, RevisionEndpoint):
    pass


class SessionRevisionDetailEndpoint(Session, RevisionDetailEndpoint):
    pass


class SessionDecideEndpoint(Session, DecideEndpoint):
    pass
