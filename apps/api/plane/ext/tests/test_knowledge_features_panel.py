# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The item page's Features panel, and that an epic's context stays without its sub-items' features."""

import pytest
from rest_framework.test import APIClient

from plane.db.models import State
from plane.ext.knowledge.models import Feature, FeatureChange
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.test_knowledge_context import client_of, docs, get, key, write
from plane.ext.tests.test_knowledge_reads import member

pytestmark = pytest.mark.django_db

__all__ = ["client_of"]  # fixture


def panel(user, issue, code=200):
    client = APIClient()
    client.force_authenticate(user=user)
    url = f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.pk}/features-panel/"
    response = client.get(url)
    assert response.status_code == code, response.content
    return response.json()


@pytest.fixture
def feature(project):
    def make(slug, on=project, **fields):
        return Feature.objects.create(project=on, slug=slug, name=slug.title(), **fields)

    return make


def state(project, name, group):
    return State.objects.create(name=name, project=project, workspace=project.workspace, group=group)


def changes(issue, *features):
    for one in features:
        FeatureChange.objects.create(issue=issue, feature=one)


def counts(shown):
    return [(row["name"], [item["name"] for item in row["items"]]) for row in shown["features"]]


def test_an_item_lists_only_its_own_features(workspace, project, create_user, normal, feature):
    exports = feature("exports", status="live")
    write(workspace, "feature", summary="How a report leaves.", feature=exports)
    changes(normal, exports)
    changes(make_issue(project, "Child", parent=normal), feature("sharing"))
    assert panel(create_user, normal) == {
        "epic": False,
        "features": [
            {
                "address": "feature:EP/exports",
                "name": "Exports",
                "status": "live",
                "summary": "How a report leaves.",
                "items": [],
            }
        ],
        "without": [],
    }


def test_an_item_that_names_none_has_none(create_user, normal, epic):
    for issue in (normal, epic):
        assert panel(create_user, issue)["features"] == []


def test_an_epic_counts_every_item_below_it_and_itself(project, create_user, epic, feature):
    exports, sharing, alerts = feature("exports"), feature("sharing"), feature("alerts")
    done, dropped = state(project, "Shipped", "completed"), state(project, "Dropped", "cancelled")
    child = make_issue(project, "Child", parent=epic)
    deep = make_issue(project, "Deep", parent=child, state=done)
    cancelled = make_issue(project, "Cancelled", parent=epic, state=dropped)
    under_cancelled = make_issue(project, "Under it", parent=cancelled)
    make_issue(project, "Draft", parent=epic, is_draft=True)
    make_issue(project, "Closed and bare", parent=epic, state=done)
    make_issue(project, "Bare", parent=deep)
    changes(epic, sharing)
    changes(child, exports, sharing)
    changes(deep, sharing)
    changes(cancelled, exports, alerts)
    changes(under_cancelled, exports)
    changes(make_issue(project, "Elsewhere"), exports)
    shown = panel(create_user, epic)
    assert counts(shown) == [("Sharing", ["Epic one", "Child", "Deep"]), ("Exports", ["Child", "Under it"])]
    assert shown["features"][0]["items"][2] == {"item": key(deep), "name": "Deep", "state": "Shipped"}
    assert [row["name"] for row in shown["without"]] == ["Bare"]


def test_a_loop_of_parents_ends(project, create_user, epic, feature):
    child = make_issue(project, "Child", parent=epic)
    type(epic).objects.filter(pk=epic.pk).update(parent=child)
    changes(child, feature("exports"))
    assert counts(panel(create_user, epic)) == [("Exports", ["Child"])]


def test_only_what_the_reader_can_open(workspace, project, other_project, create_user, epic, feature):
    exports, theirs = feature("exports"), feature("theirs", on=other_project)
    child = make_issue(project, "Child", parent=epic)
    hidden = make_issue(other_project, "Hidden", parent=epic)
    make_issue(other_project, "Hidden and bare", parent=epic)
    changes(child, exports, theirs)
    changes(hidden, exports, theirs)
    everything = panel(create_user, epic)
    assert counts(everything) == [("Exports", ["Child", "Hidden"]), ("Theirs", ["Child", "Hidden"])]
    assert [row["name"] for row in everything["without"]] == ["Hidden and bare"]
    shown = panel(member(workspace, "one", [project]), epic)
    assert counts(shown) == [("Exports", ["Child"])] and shown["without"] == []
    panel(member(workspace, "outsider", [other_project]), epic, 404)


def test_a_limited_guest_sees_no_others_items(workspace, project, epic, feature):
    project.guest_view_all_features = False
    project.save()
    guest = member(workspace, "guest", [project], role=5)
    child = make_issue(project, "Child", parent=epic)
    make_issue(project, "Bare", parent=epic)
    changes(child, feature("exports"))
    panel(guest, epic, 404)
    type(epic).objects.filter(pk=epic.pk).update(created_by=guest)
    assert panel(guest, epic) == {"epic": True, "features": [], "without": []}


def test_an_epics_context_has_nothing_of_a_feature_only_its_sub_item_changes(
    client_of,  # noqa: F811
    workspace,
    project,
    create_user,
    epic,
    feature,
):
    child = make_issue(project, "Child", parent=epic)
    for slug, issue in (("own", epic), ("below", child)):
        one = feature(slug)
        changes(issue, one)
        write(workspace, "feature", f"The rule of {slug}.", feature=one)
    client = client_of(create_user)
    of_child = get(client, workspace, item=key(child)).content.decode()
    assert "The rule of below." in of_child  # there is something to leave out
    response = get(client, workspace, item=key(epic))
    assert "The rule of own." in response.content.decode() and "feature:EP/own" in docs(response.json())
    assert "below" not in response.content.decode()
