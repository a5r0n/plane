# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The item page's Features panel: the features an item changes. An epic's also has those the items below it change."""

from rest_framework import status
from rest_framework.response import Response

from plane.ext.effects.core import CLOSED_GROUPS
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.models import Doc, FeatureChange
from plane.ext.knowledge.scope import address_of_feature, name_of
from plane.ext.knowledge.views import KnowledgeBase, _error
from plane.ext.session import Session


class FeaturesPanelEndpoint(Session, KnowledgeBase):
    """GET the panel, with only the features and items this reader can open."""

    http_method_names = ["get"]

    def get(self, request, slug, project_id, issue_id):
        reader = Reader(request.user, slug)
        found = reader.issues().filter(pk=issue_id, project_id=project_id, workspace__slug=slug)
        issue = found.select_related("project", "state", "type").first()
        if issue is None:
            return _error("Work item not found", status.HTTP_404_NOT_FOUND)
        epic = bool(issue.type and issue.type.is_epic)
        under = below(reader, issue) if epic else []
        items = {one.pk: one for one in (issue, *under)}
        links = list(FeatureChange.objects.filter(issue__in=items).values_list("issue_id", "feature_id"))
        changing = {}
        for item_id, feature_id in links:
            changing.setdefault(feature_id, []).append(items[item_id])
        features = list(reader.features().filter(pk__in=changing).select_related("project"))
        docs = Doc.objects.filter(kind=Doc.Kind.FEATURE, feature__in=features)
        summaries = dict(docs.values_list("feature_id", "summary"))
        features.sort(key=lambda one: (-len(changing[one.pk]), one.name.lower()))
        naming = {item_id for item_id, _ in links}
        return Response(
            {
                "epic": epic,
                "features": [
                    {
                        "address": address_of_feature(feature),
                        "name": feature.name,
                        "status": feature.status,
                        "summary": summaries.get(feature.pk, ""),
                        "items": [row(one) for one in changing[feature.pk]] if epic else [],
                    }
                    for feature in features
                ],
                "without": [
                    row(one)
                    for one in under
                    if one.pk not in naming and not (one.state and one.state.group in CLOSED_GROUPS)
                ],
            }
        )


def row(issue):
    return {"item": name_of(issue), "name": issue.name, "state": issue.state.name if issue.state else None}


def below(reader, epic):
    """Every item below an epic, level by level, but not the cancelled ones, drafts or intake. The walk goes on below
    those, and ends without a word at an item the reader can't read."""
    seen, level, found = {epic.pk}, [epic.pk], []
    while level:
        rows = list(
            reader.issues()
            .filter(parent__in=level)
            .exclude(pk__in=seen)
            .select_related("project", "state")
            .order_by("project__identifier", "sequence_id")
        )
        level = [one.pk for one in rows]
        seen.update(level)
        found += rows
    return [one for one in found if not one.is_draft and not (one.state and one.state.group in ("cancelled", "triage"))]
