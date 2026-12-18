# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Whether an item is ready to work on, and what holds it. It covers what the reader may read, and no more."""

from rest_framework import status
from rest_framework.response import Response

from plane.ext.epics.scope import epic_scope
from plane.ext.knowledge import identities
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.baselines import missed
from plane.ext.knowledge.models import Doc
from plane.ext.knowledge.scope import is_done, is_goal, is_must_hold, is_question, name_of, walk_items
from plane.ext.knowledge.sources import Sources
from plane.ext.knowledge.specs import STARTED
from plane.ext.knowledge.views import KnowledgeBase, _error
from plane.ext.session import Session

CLEARS = "remove the link, put what it says in Plane, or list its host in the charter as readable"


def row(code, text, address=None):
    """Within an item, code and address together name one reason."""
    return {"code": code, "text": text, "address": address}


@epic_scope("all")  # an item list hides epics, and the walk goes through them
def readiness(reader, pks):
    """{item id: its readiness} for those of these items the reader can read."""
    scopes = walk_items(reader, pks)
    sources = Sources(reader, scopes)
    unrecorded = missed([scope.item.pk for scope in scopes])
    return {scope.item.pk: _judge(scope, sources.of(scope), unrecorded.get(scope.item.pk, {})) for scope in scopes}


def _judge(scope, sources, unrecorded):
    reasons = [*_spec(scope), *_repo(scope), *_sources(sources), *_questions(scope), *_baseline(scope, unrecorded)]
    warnings = []
    if not scope.changes:
        warnings.append(row("no_changes", "The spec names no feature this item changes."))
    return {"ok": not reasons, "reasons": reasons, "warnings": warnings}


def _spec(scope):
    entries = scope.spec.entries if scope.spec else []
    if not any(is_goal(entry) for entry in entries):
        yield row("no_goal", "The spec has no Goal.")
    if not any(is_done(entry) for entry in entries):
        yield row("no_done", "The spec has no Done.")
    for entry in entries:
        if is_must_hold(entry) and not entry.reason.strip():
            yield row("must_hold_no_reason", f"{entry.address} is a Must hold with no reason.", entry.address)


def _repo(scope):
    if scope.has_repo:
        return
    if scope.labels:
        named = ", ".join(scope.labels)
        project = scope.item.project.identifier
        yield row("no_repo", f"No Repo record that serves {project} stands behind {named}.")
    else:
        yield row("no_repo", "The item has no repo: label.")


def _sources(sources):
    for source in sources:
        if source["readable"] or not source["required"]:
            continue
        target, address = source["target"], source["address"]
        if address:
            text = f"Agents can't open {target}, which {address} requires."
        else:
            text = f"Agents can't open the link {target}: {CLEARS}."
        yield row("unreadable_source", text, address or target)


def _questions(scope):
    for placed in scope.docs:
        if placed.doc.kind != Doc.Kind.DESIGN:
            continue
        for entry in placed.entries:
            if is_question(entry):
                yield row("open_question", f"{entry.address} is still open: {entry.body}", entry.address)


def _baseline(scope, unrecorded):
    """One row for the spec, whatever it lacks, and one for the design. However an approval's baseline went missing,
    the step is done and the doc says nothing newer."""
    name, state = name_of(scope.item), scope.item.state
    if Doc.Kind.SPEC in unrecorded:
        step, _ = unrecorded[Doc.Kind.SPEC]
        owned = identities.is_owner(step.actor_id)
        fix = "with" if owned else "with the owner as its actor and"
        again = "have it approved again" if owned else "have the owner approve it: nobody else's approval records one"
        yield row(
            "not_baselined",
            f"{step.title!r} is done, but it recorded no baseline of {name}'s spec. Set it back to pending {fix} "
            f"baseline on its `on done:` line, and {again}.",
        )
    elif state is not None and state.group == STARTED and (scope.spec is None or not scope.spec.doc.baseline_id):
        yield row("not_baselined", f"{name} has started, and its spec has no baseline.")
    if Doc.Kind.DESIGN in unrecorded:
        step, doc = unrecorded[Doc.Kind.DESIGN]
        address = f"{name}/design"
        missing = "" if doc else f" {address} doesn't exist yet, so write it first."
        yield row(
            "not_baselined",
            f"{step.title!r} is done, but it recorded no baseline of {address}.{missing} Set it back to pending with "
            "baseline=design on its `on done:` line. The owner then has to press Approve on it themselves: nobody "
            "else's finish approves a design.",
            address,
        )


class SessionReadinessEndpoint(Session, KnowledgeBase):
    """GET the web app's twin of `fields=readiness`."""

    def get(self, request, slug, project_id, issue_id):
        reader = Reader(request.user, slug)
        if not reader.issues().filter(pk=issue_id, project_id=project_id, workspace__slug=slug).exists():
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        return Response(readiness(reader, [issue_id])[issue_id])
