# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Propose, accept and reject revisions: the only way knowledge changes. See FORK.md, Knowledge."""

import json

from django.db import transaction
from django.utils import timezone

from plane.db.models import IssueActivity, Project
from plane.ext.knowledge import causes, identities, operations
from plane.ext.knowledge.addresses import parse
from plane.ext.knowledge.models import Entry, Revision
from plane.ext.knowledge.operations import RevisionError
from plane.ext.provenance import from_request, record_provenance

FIELDS = ("address", "reason", "operations", "cause", "challenge")
CHALLENGE = ("rule", "why", "alternative", "improves")


class Conflict(Exception):
    """What the revision changes is no longer as it was."""


def doc_address(text):
    address = parse(text)
    if address.form == "file":
        raise RevisionError(f"{str(address)!r} is a file: change it in its repo")
    if address.key:
        raise RevisionError(f"{str(address)!r} is an entry: name its doc, {address.doc}, and the key in an operation")
    return address


def read_challenge(reader, data):
    """(the rule challenged, {"why", "alternative", "improves"})."""
    if data is None:
        return None, None
    if not isinstance(data, dict) or set(data) - set(CHALLENGE):
        raise RevisionError(f"a challenge takes {', '.join(CHALLENGE)}")
    missing = [name for name in CHALLENGE if not isinstance(data.get(name), str) or not data[name].strip()]
    if missing:
        raise RevisionError(f"a challenge must say its {', '.join(missing)}")
    address = parse(data["rule"])
    rule = reader.entry_at(address) if address.key else None
    if rule is None or rule.kind != Entry.Kind.RULE or rule.status != Entry.Status.ACTIVE:
        raise RevisionError(f"{data['rule']!r} is not an active rule you can read")
    return rule, {name: data[name].strip() for name in CHALLENGE[1:]}


def propose(request, reader, writer, workspace, body):
    """Store a revision, applied when it is the owner's word. `reader` is what the caller reads, `writer`
    what they may change."""
    if not isinstance(body, dict):
        raise RevisionError("send an object")
    unknown = sorted(set(body) - set(FIELDS))
    if unknown:
        raise RevisionError(f"a revision takes no {', '.join(unknown)}; it takes {', '.join(FIELDS)}")
    if not isinstance(body.get("reason"), str) or not body["reason"].strip():
        raise RevisionError("a revision needs a reason")
    if not writer.projects:
        raise RevisionError("only a member of a project may propose")
    address = doc_address(body.get("address"))
    rule, challenge = read_challenge(reader, body.get("challenge"))
    cause = causes.find(reader, body["cause"]) if body.get("cause") is not None else None
    by_owner = identities.is_owner(request.user.id)
    decider = request.user.id if by_owner else None

    with transaction.atomic():
        operations.lock(workspace.pk, address.doc)
        edit = operations.Edit(workspace.pk, address, writer, request.user.id, cause)
        doc = edit.doc
        trial = transaction.savepoint()
        done = edit.run(body.get("operations"))
        if cause and not by_owner:
            _came_from(cause, edit)
            if causes.is_owners_word(cause):
                decider = cause.writer()
        reached = edit.reached_before | edit.reach()
        revision = Revision(
            workspace=workspace,
            reason=body["reason"].strip(),
            address=address.doc,
            issue=edit.issue,
            workspace_wide=edit.workspace_wide,
            challenge=challenge,
            challenged=rule,
            cause_comment=cause.comment if cause else None,
            cause_step=cause.step if cause else None,
            quote=cause.quote if cause else "",
            **_proposer(request),
        )
        if decider is None:
            transaction.savepoint_rollback(trial)
            for op in done:
                op["result"].pop("touches", None)
                if op["op"] in ("edit", "supersede", "retire"):
                    op["result"]["touches"] = list(op["result"]["before"])
            revision.doc, revision.operations = doc, done
        else:
            transaction.savepoint_commit(trial)
            _applied(revision, edit, done, decider)
        revision.save(created_by_id=request.user.id)
        revision.projects.set(reached)
        if decider is not None:
            write_rows(request, revision, edit, reached)
    return revision


def _came_from(cause, edit):
    """Refuse a cause this change can't have come from. An agent's word for it isn't enough."""
    if not edit.governs(cause.issue):
        name = f"{cause.issue.project.identifier}-{cause.issue.sequence_id}"
        raise RevisionError(f"{edit.address.doc} doesn't govern {name}, so nothing said there can be its cause")
    if not cause.quote:
        raise RevisionError("a cause needs a quote: the words this change comes from")
    if cause.short_quote():
        raise RevisionError(f"quote at least {causes.MIN_WORDS} words of the cause, or all of it")
    if not cause.holds_quote():
        raise RevisionError("the cause doesn't hold those words: quote it exactly")


def _proposer(request):
    provenance = from_request(request) or {}
    return {
        "channel": provenance.get("channel") or "",
        "api_token_id": provenance.get("token"),
        "client_session": provenance.get("session") or "",
        "client_agent": provenance.get("agent") or "",
    }


def _applied(revision, edit, done, decider):
    revision.status = Revision.Status.APPLIED
    revision.doc, revision.operations = edit.doc, done
    revision.decided_by_id, revision.decided_at = decider, timezone.now()


def _pending(pk):
    """The revision, locked, so two decisions can't both land."""
    revision = Revision.objects.select_for_update(of=("self",)).get(pk=pk)
    if revision.status != Revision.Status.PROPOSED:
        raise Conflict(f"this revision is already {revision.status}")
    return revision


def accept(request, writer, pk):
    """Apply a proposed revision as it was proposed, or raise and leave it proposed."""
    with transaction.atomic():
        revision = _pending(pk)
        address = parse(revision.address)
        operations.lock(revision.workspace_id, address.doc)
        asked = [{key: value for key, value in op.items() if key != "result"} for op in revision.operations]
        try:
            edit = operations.Edit(revision.workspace_id, address, writer, revision.created_by_id, _cause_of(revision))
            done = edit.run(asked)
        except RevisionError as exc:
            raise Conflict(f"this can't be applied as it was proposed: {exc}") from None
        shown = [op["result"]["before"] for op in revision.operations]
        if [op["result"]["before"] for op in done] != shown:
            raise Conflict("what this revision changes has changed since it was proposed: propose it again")
        _applied(revision, edit, done, request.user.id)
        reached = edit.reached_before | edit.reach()
        revision.save()
        revision.projects.set(reached)
        write_rows(request, revision, edit, reached)
    return revision


def _cause_of(revision):
    comment, step = revision.cause_comment, revision.cause_step
    if comment is None and step is None:
        return None
    return causes.Cause((comment or step).issue, comment=comment, step=step, quote=revision.quote)


def reject(request, pk, note):
    if not isinstance(note, str) or not note.strip():
        raise RevisionError("a rejection needs a note")
    with transaction.atomic():
        revision = _pending(pk)
        revision.status, revision.note = Revision.Status.REJECTED, note.strip()
        revision.decided_by_id, revision.decided_at = request.user.id, timezone.now()
        revision.save()
    return revision


def write_rows(request, revision, edit, reached):
    """The feed's `knowledge` rows: on its item for a spec, else one with no item per project reached."""
    doc = revision.address
    keys = dict.fromkeys(key for op in revision.operations for key in op["result"].get("touches", ()))
    value = json.dumps({"revision": str(revision.pk), "address": doc, "entries": [f"{doc}#{key}" for key in keys]})
    now = timezone.now()
    if edit.address.form == "spec":
        places = [(edit.issue.project_id, edit.issue.pk)]
    else:
        alive = Project.objects.filter(pk__in=reached, archived_at__isnull=True)
        places = [(project_id, None) for project_id in alive.order_by("pk").values_list("pk", flat=True)]
    rows = [
        IssueActivity.objects.create(
            workspace_id=revision.workspace_id,
            project_id=project_id,
            issue_id=issue_id,
            actor_id=request.user.id,
            verb="updated",
            field="knowledge",
            new_value=value,
            new_identifier=revision.pk,
            comment=f"changed {doc}",
            epoch=int(now.timestamp()),
        )
        for project_id, issue_id in places
    ]
    record_provenance(rows, request)
