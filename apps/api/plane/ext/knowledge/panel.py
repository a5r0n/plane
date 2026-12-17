# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The item page's Spec panel: the item's spec, what changed since its baseline, what waits on a decision, and what
holds the item back."""

from django.db.models import Q
from rest_framework import status
from rest_framework.response import Response

from plane.ext.knowledge import identities, specs
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.browse import LISTED, decider
from plane.ext.knowledge.models import Doc, Revision
from plane.ext.knowledge.readiness import readiness
from plane.ext.knowledge.revision_views import RevisionBase, revision_data
from plane.ext.knowledge.views import _error, doc_data
from plane.ext.session import Session


class SpecPanelEndpoint(Session, RevisionBase):
    """GET the panel. It never creates a missing spec, so opening an item writes nothing."""

    http_method_names = ["get"]

    def get(self, request, slug, project_id, issue_id):
        reader, me = Reader(request.user, slug), str(request.user.id)
        found = reader.issues().filter(pk=issue_id, project_id=project_id, workspace__slug=slug)
        issue = found.select_related("project").first()
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        panel = {
            "address": specs.address_of(issue).doc,
            "owner": identities.is_owner(me),
            "doc": None,
            "baseline": None,
            "changes": [],
            "proposals": [],
            "readiness": None,
        }
        doc = reader.docs().filter(kind=Doc.Kind.SPEC, issue=issue).select_related("baseline").first()
        if doc is None:
            return Response(panel)
        rows = self.rows(reader)
        decides = decider(request.user, slug)
        proposals = revision_data(
            reader,
            rows.filter(
                Q(doc=doc) | Q(doc__isnull=True, address=panel["address"]), status=Revision.Status.PROPOSED
            ).order_by("-created_at", "id")[:LISTED],
        )
        for card in proposals:
            card["can_decide"] = decides(card)
        data = doc_data(reader, doc)
        panel.update(doc=data, baseline=baseline_of(doc, me), changes=changes(reader, rows, doc), proposals=proposals)
        if data["entries"] or proposals:  # an empty spec shows no panel, so its readiness isn't worked out
            panel["readiness"] = readiness(reader, [issue.pk]).get(issue.pk)
        return Response(panel)


def baseline_of(doc, me):
    if doc.baseline_id is None:
        return None
    by = doc.baselined_by_id
    return {
        "revision": doc.baseline_id,
        "at": doc.baselined_at,
        "via": doc.baselined_via,
        "by": by,
        "by_owner": bool(by) and identities.is_owner(by),
        "by_you": bool(by) and str(by) == me,
    }


def changes(reader, rows, doc):
    """The revisions applied after the baseline, oldest first. A baseline is the newest revision decided by its time,
    so anything decided later is a change, wherever its proposal falls."""
    if doc.baseline_id is None:
        return []
    applied = rows.filter(doc=doc, status=Revision.Status.APPLIED).exclude(pk=doc.baseline_id)
    if doc.baseline.decided_at is not None:
        applied = applied.filter(decided_at__gt=doc.baseline.decided_at)
    return revision_data(reader, applied.order_by("decided_at", "created_at")[:LISTED])
