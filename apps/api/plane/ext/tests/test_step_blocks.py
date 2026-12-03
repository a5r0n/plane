# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import json
import os
from types import SimpleNamespace
from unittest import mock

import pytest
from django.db import connection
from django.utils import timezone
from rest_framework import status

from rest_framework.test import APIClient

from plane.db.models import IssueActivity, IssueAssignee, IssueRelation, ProjectMember, State, User, WorkspaceMember
from plane.db.models.api import APIToken
from plane.ext import blocks
from plane.ext.effects import config as effects_config
from plane.ext.models import BlockHold, StepBlock, WorkItemStep
from plane.ext.provenance import record_provenance
from plane.ext.tests.conftest import make_issue, make_project


@pytest.fixture
def project(db, workspace, create_user):
    project = make_project(workspace, create_user, "Blocks", "BK")
    for name, group in (("In Progress", "started"), ("Blocked", "started"), ("On Hold", "backlog")):
        State.objects.create(name=name, project=project, workspace=workspace, group=group)
    State.objects.create(name="Done", project=project, workspace=workspace, group="completed")
    State.objects.create(name="Cancelled", project=project, workspace=workspace, group="cancelled")
    return project


def state(project, name):
    return State.objects.get(project=project, name=name)


@pytest.fixture(autouse=True)
def quiet():
    with (
        mock.patch("plane.ext.steps.webhook_activity.delay"),
        mock.patch("plane.ext.relations.issue_activity.delay"),
        mock.patch("plane.api.views.issue.issue_activity.delay"),
        mock.patch("plane.app.views.issue.relation.issue_activity.delay"),
    ):
        yield


@pytest.fixture
def client(clients):
    return clients.api_key


@pytest.fixture
def session(clients):
    return clients.session


def base(issue):
    return f"/api/v1/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/work-items/{issue.id}/"


def session_base(issue):
    return f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.id}/"


def set_path(client, issue, titles, actor=None):
    steps = [{"title": t, **({"actor": str(actor.id)} if actor else {})} for t in titles]
    response = client.post(base(issue) + "steps/set-path/", {"steps": steps}, format="json")
    assert response.status_code == status.HTTP_200_OK, response.content
    return {s.title: s for s in WorkItemStep.objects.filter(issue=issue)}


def path_ids(issue):
    return [str(s.id) for s in WorkItemStep.objects.filter(issue=issue).order_by(*WorkItemStep.ORDER)]


def link(client, waiter, target, step=None, related_step=None, relation_type="blocked_by"):
    """POST from the waiter (blocked_by) or the target (blocking)."""
    body = {"relation_type": relation_type, "issues": [str(target.id if relation_type == "blocked_by" else waiter.id)]}
    if step is not None:
        body["step"] = str(step.id)
    if related_step is not None:
        body["related_step"] = str(related_step.id)
    caller = waiter if relation_type == "blocked_by" else target
    return client.post(base(caller) + "relations/", body, format="json")


def unlink(client, caller, other, **ends):
    body = {"related_issue": str(other.id), **{k: str(v.id) for k, v in ends.items()}}
    return client.post(base(caller) + "relations/remove/", body, format="json")


def finish(client, issue, step, outcome="done"):
    response = client.patch(base(issue) + f"steps/{step.id}/", {"status": outcome}, format="json")
    assert response.status_code == status.HTTP_200_OK, response.content


def activity(issue, field, new_value=None, actor=None, new_identifier=None, verb="updated"):
    """A row as the activity task writes it, with no provenance: a person's change."""
    row = IssueActivity.objects.create(
        issue=issue,
        project=issue.project,
        workspace=issue.workspace,
        field=field,
        verb=verb,
        new_value=new_value,
        new_identifier=new_identifier,
        actor=actor,
        epoch=int(timezone.now().timestamp()),
    )
    record_provenance([row])


def move(issue, name, actor=None):
    """A person sets the item's state."""
    issue.state = state(issue.project, name)
    issue.save()
    activity(issue, "state", name, actor, new_identifier=issue.state_id)


def reload(issue):
    issue.refresh_from_db()
    return issue


def ends(entry):
    return (entry["step"] and entry["step"]["title"], entry["related_step"] and entry["related_step"]["title"])


@pytest.fixture
def pair(client, project, create_user):
    a = make_issue(project, "A", state=state(project, "Todo"))
    b = make_issue(project, "B", state=state(project, "Todo"))
    a_steps = set_path(client, a, ["a1", "a2", "a3"], create_user)
    b_steps = set_path(client, b, ["b1", "b2", "b3"], create_user)
    return SimpleNamespace(a=a, b=b, **a_steps, **b_steps)


# storage, create and list


@pytest.mark.contract
@pytest.mark.django_db
class TestCreateAndList:
    def test_blocked_by_with_steps_is_a_step_block(self, client, pair):
        response = link(client, pair.a, pair.b, pair.a2, pair.b1)

        assert response.status_code == status.HTTP_201_CREATED, response.content
        row = response.json()[0]
        assert row["id"] == str(pair.b.id)
        assert (row["step"]["title"], row["related_step"]["title"], row["open"]) == ("a2", "b1", True)
        block = StepBlock.objects.get()
        assert (block.issue, block.step, block.related_issue, block.related_step) == (pair.a, pair.a2, pair.b, pair.b1)
        assert not IssueRelation.objects.exists()

    def test_lists_show_the_ends_on_both_items(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)

        waiter = client.get(base(pair.a) + "relations/").json()
        target = client.get(base(pair.b) + "relations/").json()

        assert [(e["issue_id"], ends(e), e["open"]) for e in waiter["blocked_by"]] == [
            (str(pair.b.id), ("a2", "b1"), True)
        ]
        assert [(e["issue_id"], ends(e), e["open"]) for e in target["blocking"]] == [
            (str(pair.a.id), ("a2", "b1"), True)
        ]
        assert waiter["blocking"] == [] and target["blocked_by"] == []

    def test_blocking_takes_the_waiters_step_as_step(self, client, pair):
        response = link(client, pair.a, pair.b, pair.a3, pair.b2, relation_type="blocking")

        assert response.status_code == status.HTTP_201_CREATED, response.content
        block = StepBlock.objects.get()
        assert (block.issue, block.step, block.related_issue, block.related_step) == (pair.a, pair.a3, pair.b, pair.b2)
        row = response.json()[0]
        assert row["id"] == str(pair.a.id) and ends(row) == ("a3", "b2")

    def test_one_end_may_be_the_whole_item(self, client, pair):
        assert link(client, pair.a, pair.b, step=pair.a2).status_code == status.HTTP_201_CREATED
        assert link(client, pair.a, pair.b, related_step=pair.b3).status_code == status.HTTP_201_CREATED

        listed = client.get(base(pair.a) + "relations/").json()["blocked_by"]
        assert sorted((ends(e) for e in listed), key=str) == sorted([("a2", None), (None, "b3")], key=str)

    def test_several_step_blocks_join_one_pair_beside_the_whole_item_block(self, client, pair):
        assert link(client, pair.a, pair.b).status_code == status.HTTP_201_CREATED
        assert link(client, pair.a, pair.b).status_code == status.HTTP_201_CREATED  # still one row
        assert link(client, pair.a, pair.b, pair.a2, pair.b1).status_code == status.HTTP_201_CREATED
        assert link(client, pair.a, pair.b, pair.a3, pair.b2).status_code == status.HTTP_201_CREATED
        assert link(client, pair.a, pair.b, pair.a3, pair.b2).status_code == status.HTTP_201_CREATED  # no copy

        assert IssueRelation.objects.count() == 1
        assert StepBlock.objects.count() == 2
        listed = client.get(base(pair.a) + "relations/").json()["blocked_by"]
        assert sorted((ends(e) for e in listed), key=str) == sorted([(None, None), ("a2", "b1"), ("a3", "b2")], key=str)

    def test_whole_item_entries_carry_null_ends_and_open(self, client, pair, project):
        IssueRelation.objects.create(
            issue=pair.a, related_issue=pair.b, relation_type="relates_to", project=project, workspace=project.workspace
        )
        listed = client.get(base(pair.a) + "relations/").json()
        assert "step" not in listed["relates_to"][0]  # only blocks carry ends

        IssueRelation.objects.all().delete()
        link(client, pair.a, pair.b)
        entry = client.get(base(pair.a) + "relations/").json()["blocked_by"][0]
        assert (entry["step"], entry["related_step"], entry["open"]) == (None, None, True)

    def test_step_block_beside_another_relation_type(self, client, pair, project):
        IssueRelation.objects.create(
            issue=pair.a, related_issue=pair.b, relation_type="relates_to", project=project, workspace=project.workspace
        )
        assert link(client, pair.a, pair.b, pair.a2, pair.b1).status_code == status.HTTP_201_CREATED
        assert StepBlock.objects.count() == 1

    @pytest.mark.parametrize("which", ["step", "related_step"])
    def test_a_step_of_the_other_item_is_refused(self, client, pair, which):
        wrong = {"step": pair.b1, "related_step": pair.a1}[which]
        response = link(client, pair.a, pair.b, **{which: wrong})
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert which in response.json()["error"]
        assert not StepBlock.objects.exists()

    def test_an_unknown_step_is_refused(self, client, pair):
        body = {"relation_type": "blocked_by", "issues": [str(pair.b.id)], "step": "not-an-id"}
        assert client.post(base(pair.a) + "relations/", body, format="json").status_code == 400
        body["step"] = "00000000-0000-4000-8000-000000000000"
        assert client.post(base(pair.a) + "relations/", body, format="json").status_code == 400

    def test_steps_need_a_block_type_and_one_item(self, client, pair, project):
        c = make_issue(project, "C")
        body = {"relation_type": "relates_to", "issues": [str(pair.b.id)], "step": str(pair.a1.id)}
        assert client.post(base(pair.a) + "relations/", body, format="json").status_code == 400
        body = {"relation_type": "blocked_by", "issues": [str(pair.b.id), str(c.id)], "step": str(pair.a1.id)}
        assert client.post(base(pair.a) + "relations/", body, format="json").status_code == 400
        assert not StepBlock.objects.exists() and not IssueRelation.objects.exists()

    @pytest.mark.parametrize("done", ["done", "skipped"])
    def test_a_waiting_step_already_finished_is_refused(self, client, pair, done):
        finish(client, pair.a, pair.a1, done)
        response = link(client, pair.a, pair.b, pair.a1, pair.b1)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "a1" in response.json()["error"]

    def test_a_failed_waiting_step_may_wait(self, client, pair):
        client.patch(base(pair.a) + f"steps/{pair.a1.id}/", {"status": "failed", "note": "x"}, format="json")
        assert link(client, pair.a, pair.b, pair.a1, pair.b1).status_code == status.HTTP_201_CREATED

    def test_adding_records_activity_on_both_items(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        mine = IssueActivity.objects.get(issue=pair.a, field="blocked_by")
        theirs = IssueActivity.objects.get(issue=pair.b, field="blocking")
        assert "a2" in mine.comment and "b1" in mine.comment
        assert mine.new_value == f"BK-{pair.b.sequence_id}"
        assert theirs.new_value == f"BK-{pair.a.sequence_id}"


@pytest.fixture
def stranger(client, workspace, create_user):
    """An item with a path in a second project of the same workspace."""
    other = make_project(workspace, create_user, "Elsewhere", "EW")
    issue = make_issue(other, "X")
    steps = set_path(client, issue, ["x1", "x2"], create_user)
    return SimpleNamespace(issue=issue, **steps)


@pytest.mark.contract
@pytest.mark.django_db
class TestSameProjectOnly:
    @pytest.mark.parametrize("relation_type", ["blocked_by", "blocking"])
    @pytest.mark.parametrize("ends", ["both", "step", "related_step"])
    def test_a_step_block_across_projects_is_refused(self, client, pair, stranger, relation_type, ends):
        # blocked_by: A's a2 waits on X's x1, posted from A; blocking: X's x1 waits on A's a2, posted from A
        if relation_type == "blocked_by":
            waiter, target, step, related_step = pair.a, stranger.issue, pair.a2, stranger.x1
        else:
            waiter, target, step, related_step = stranger.issue, pair.a, stranger.x1, pair.a2
        response = link(
            client,
            waiter,
            target,
            step=step if ends != "related_step" else None,
            related_step=related_step if ends != "step" else None,
            relation_type=relation_type,
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert "own project" in response.json()["error"]
        assert not StepBlock.objects.exists()
        assert not IssueRelation.objects.exists()
        assert not IssueActivity.objects.filter(field__in=["blocked_by", "blocking"]).exists()

    def test_the_session_api_refuses_it_too(self, session, pair, stranger):
        body = {"relation_type": "blocked_by", "issues": [str(stranger.issue.id)], "step": str(pair.a2.id)}
        response = session.post(session_base(pair.a) + "issue-relation/", body, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert "own project" in response.json()["error"]
        assert not StepBlock.objects.exists()

    @pytest.mark.parametrize("relation_type", ["blocked_by", "blocking", "relates_to"])
    def test_whole_item_relations_across_projects_still_save(self, client, pair, stranger, relation_type):
        body = {"relation_type": relation_type, "issues": [str(stranger.issue.id)]}
        response = client.post(base(pair.a) + "relations/", body, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert IssueRelation.objects.count() == 1
        assert not StepBlock.objects.exists()

    def test_a_same_project_step_block_still_saves(self, client, pair, stranger):
        assert link(client, pair.a, pair.b, pair.a2, pair.b1).status_code == status.HTTP_201_CREATED
        assert StepBlock.objects.count() == 1

    def test_an_old_cross_project_step_block_can_still_be_removed(self, client, pair, stranger, project):
        StepBlock.objects.create(
            issue=pair.a,
            step=pair.a2,
            related_issue=stranger.issue,
            related_step=stranger.x1,
            project=project,
            workspace=project.workspace,
        )
        response = unlink(client, pair.a, stranger.issue, step=pair.a2, related_step=stranger.x1)
        assert response.status_code == status.HTTP_204_NO_CONTENT, response.content
        assert not StepBlock.objects.exists()


# removal


@pytest.mark.contract
@pytest.mark.django_db
class TestRemove:
    def test_the_ends_pick_one_block(self, client, pair):
        link(client, pair.a, pair.b)
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        link(client, pair.a, pair.b, pair.a3, pair.b2)

        response = unlink(client, pair.b, pair.a, step=pair.a2, related_step=pair.b1)  # from either side

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert [(s.step, s.related_step) for s in StepBlock.objects.all()] == [(pair.a3, pair.b2)]
        assert IssueRelation.objects.count() == 1
        assert IssueActivity.objects.filter(issue=pair.a, field="blocked_by", verb="deleted").exists()
        assert IssueActivity.objects.filter(issue=pair.b, field="blocking", verb="deleted").exists()

    def test_without_ends_removes_only_the_whole_item_block(self, client, pair):
        link(client, pair.a, pair.b)
        link(client, pair.a, pair.b, pair.a2, pair.b1)

        assert unlink(client, pair.a, pair.b).status_code == status.HTTP_204_NO_CONTENT
        assert not IssueRelation.objects.exists()
        assert StepBlock.objects.count() == 1
        assert unlink(client, pair.a, pair.b).status_code == status.HTTP_404_NOT_FOUND

    def test_one_end_alone_picks_the_block_whose_other_end_is_whole(self, client, pair):
        link(client, pair.a, pair.b, step=pair.a2)
        link(client, pair.a, pair.b, pair.a2, pair.b1)

        assert unlink(client, pair.a, pair.b, step=pair.a2).status_code == status.HTTP_204_NO_CONTENT
        assert [(s.step, s.related_step) for s in StepBlock.objects.all()] == [(pair.a2, pair.b1)]

    def test_no_such_block_is_not_found(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        assert unlink(client, pair.a, pair.b, step=pair.a3, related_step=pair.b1).status_code == 404
        body = {"related_issue": str(pair.b.id), "step": "nope"}
        assert client.post(base(pair.a) + "relations/remove/", body, format="json").status_code == 400
        assert StepBlock.objects.count() == 1


# open and closed


@pytest.mark.contract
@pytest.mark.django_db
class TestOpen:
    def listed(self, client, issue):
        return [(ends(e), e["open"]) for e in client.get(base(issue) + "relations/").json()["blocked_by"]]

    @pytest.mark.parametrize("outcome", ["done", "skipped"])
    def test_a_target_step_finishing_closes_it_for_good(self, client, pair, outcome):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        finish(client, pair.b, pair.b1, outcome)

        block = StepBlock.objects.get()
        assert block.closed_at is not None
        assert self.listed(client, pair.a) == [(("a2", "b1"), False)]
        assert IssueActivity.objects.filter(issue=pair.a, field="blocked_by", comment__contains="closed").exists()

        finish(client, pair.b, pair.b1, "pending")
        assert self.listed(client, pair.a) == [(("a2", "b1"), False)]  # latched

    def test_failed_does_not_close_it(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        client.patch(base(pair.b) + f"steps/{pair.b1.id}/", {"status": "failed", "note": "x"}, format="json")
        assert self.listed(client, pair.a) == [(("a2", "b1"), True)]

    @pytest.mark.parametrize("closed", ["Done", "Cancelled"])
    def test_a_closed_target_item_closes_step_blocks(self, client, pair, closed):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        link(client, pair.a, pair.b, step=pair.a3)
        move(pair.b, closed)
        assert {e: o for e, o in self.listed(client, pair.a)} == {("a2", "b1"): False, ("a3", None): False}

    def test_a_whole_item_block_is_open_while_its_target_is(self, client, pair):
        link(client, pair.a, pair.b)
        move(pair.b, "Done")
        assert self.listed(client, pair.a) == [((None, None), False)]
        move(pair.b, "In Progress")
        assert self.listed(client, pair.a) == [((None, None), True)]  # not latched

    def test_a_block_on_a_target_already_done_closes_at_once(self, client, pair):
        finish(client, pair.b, pair.b1)
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        assert StepBlock.objects.get().closed_at is not None

    def test_a_wait_finishing_the_target_step_closes_it(self, client, pair, project):
        c = make_issue(project, "C")
        set_path(client, c, ["c1"])
        client.patch(base(pair.b) + f"steps/{pair.b1.id}/", {"detail": "wait: children"}, format="json")
        link(client, pair.a, pair.b, pair.a2, pair.b2)  # b2 isn't current
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        link(client, pair.b, c)
        move(c, "Done")
        assert WorkItemStep.objects.get(pk=pair.b1.pk).status == "done"
        assert {e: o for e, o in self.listed(client, pair.a)} == {("a2", "b2"): True, ("a2", "b1"): False}


# loops


@pytest.mark.contract
@pytest.mark.django_db
class TestLoops:
    def test_two_items_waiting_on_each_others_earlier_steps_is_no_loop(self, client, pair):
        assert link(client, pair.a, pair.b, pair.a2, pair.b1).status_code == status.HTTP_201_CREATED
        assert link(client, pair.b, pair.a, pair.b2, pair.a1).status_code == status.HTTP_201_CREATED

    def test_a_loop_of_step_blocks_is_refused_naming_it(self, client, pair):
        link(client, pair.a, pair.b, pair.a1, pair.b2)
        response = link(client, pair.b, pair.a, pair.b1, pair.a2)

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        error = response.json()["error"]
        assert "loop" in error
        for name in ("a1", "a2", "b1", "b2", f"BK-{pair.a.sequence_id}", f"BK-{pair.b.sequence_id}"):
            assert name in error
        assert StepBlock.objects.count() == 1

    def test_a_whole_waiter_is_its_first_step(self, client, pair):
        link(client, pair.a, pair.b)  # a1 waits on b3
        assert link(client, pair.b, pair.a, pair.b1, pair.a1).status_code == status.HTTP_400_BAD_REQUEST

    def test_a_whole_target_is_its_last_step(self, client, pair):
        link(client, pair.a, pair.b, step=pair.a2)  # a2 waits on b3
        assert link(client, pair.b, pair.a, pair.b3, pair.a1).status_code == status.HTTP_201_CREATED
        assert link(client, pair.b, pair.a, pair.b1, pair.a3).status_code == status.HTTP_400_BAD_REQUEST

    def test_a_whole_item_loop_is_refused(self, client, pair):
        link(client, pair.a, pair.b)
        response = link(client, pair.b, pair.a)
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "loop" in response.json()["error"]
        assert IssueRelation.objects.count() == 1

    def test_an_item_with_no_path_is_one_node(self, client, project, pair):
        c = make_issue(project, "C")
        link(client, pair.a, c, step=pair.a2)  # a2 waits on c
        response = link(client, c, pair.a, related_step=pair.a1)  # c waits on a1
        assert response.status_code == status.HTTP_201_CREATED
        response = link(client, c, pair.a, related_step=pair.a3)  # c waits on a3, which waits on a2
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_waiting_on_its_own_later_step_is_a_loop(self, client, pair):
        assert link(client, pair.a, pair.a, pair.a1, pair.a3).status_code == status.HTTP_400_BAD_REQUEST

    def test_reorder_making_a_loop_is_refused(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b2)
        link(client, pair.b, pair.a, pair.b1, pair.a1)
        before = path_ids(pair.a)
        order = [str(pair.a2.id), str(pair.a1.id), str(pair.a3.id)]

        response = client.post(base(pair.a) + "steps/reorder/", {"step_ids": order}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert "loop" in response.json()["error"]
        assert path_ids(pair.a) == before

    def test_set_path_making_a_loop_is_refused(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b2)
        link(client, pair.b, pair.a, pair.b1, pair.a1)
        steps = [{"id": str(s.id), "title": s.title} for s in (pair.a2, pair.a1, pair.a3)]

        response = client.post(base(pair.a) + "steps/set-path/", {"steps": steps}, format="json")

        assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
        assert "loop" in response.json()["error"]
        assert [s.title for s in WorkItemStep.objects.filter(issue=pair.a).order_by(*WorkItemStep.ORDER)] == [
            "a1",
            "a2",
            "a3",
        ]

    def test_an_old_whole_item_loop_does_not_stop_path_writes(self, client, pair, project):
        for x, y in ((pair.a, pair.b), (pair.b, pair.a)):  # written before loops were refused
            IssueRelation.objects.create(
                issue=x, related_issue=y, relation_type="blocked_by", project=project, workspace=project.workspace
            )
        order = [str(pair.a2.id), str(pair.a1.id), str(pair.a3.id)]
        assert client.post(base(pair.a) + "steps/reorder/", {"step_ids": order}, format="json").status_code == 200
        assert client.post(base(pair.a) + "steps/", {"title": "a4"}, format="json").status_code == 201

    @pytest.mark.parametrize("closed", ["Done", "Cancelled"])
    def test_a_whole_block_on_a_closed_item_is_no_loop(self, client, pair, closed):
        link(client, pair.a, pair.b)
        move(pair.b, closed)
        assert link(client, pair.b, pair.a, pair.b1, pair.a1).status_code == status.HTTP_201_CREATED

    @pytest.mark.parametrize("write", ["step block", "whole block", "reorder"])
    def test_a_loop_check_holds_the_workspace_lock_until_commit(self, client, pair, write):
        if write == "step block":
            response = link(client, pair.a, pair.b, pair.a2, pair.b1)
        elif write == "whole block":
            response = link(client, pair.a, pair.b)
        else:
            order = [str(pair.a2.id), str(pair.a1.id), str(pair.a3.id)]
            response = client.post(base(pair.a) + "steps/reorder/", {"step_ids": order}, format="json")
        assert response.status_code < 300, response.content
        with connection.cursor() as cursor:  # the test's transaction is still open, as a request's is
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = %s"
                " AND objid::int = hashtext(%s) AND pid = pg_backend_pid()",
                [blocks.LOOP_LOCK, str(pair.a.workspace_id)],
            )
            assert cursor.fetchone()[0] == 1


# deleting steps that end blocks


@pytest.mark.contract
@pytest.mark.django_db
class TestDeleteSteps:
    @pytest.mark.parametrize("side", ["waiter", "target"])
    def test_a_step_ending_an_open_block_is_kept(self, client, pair, side):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        issue, step = (pair.a, pair.a2) if side == "waiter" else (pair.b, pair.b1)

        response = client.delete(base(issue) + f"steps/{step.id}/")

        assert response.status_code == status.HTTP_409_CONFLICT
        assert f"BK-{pair.b.sequence_id}" in response.json()["error"]
        assert WorkItemStep.objects.filter(pk=step.pk).exists()

    def test_set_path_leaving_it_out_is_refused(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        steps = [{"id": str(s.id), "title": s.title} for s in (pair.b2, pair.b3)]

        response = client.post(base(pair.b) + "steps/set-path/", {"steps": steps}, format="json")

        assert response.status_code == status.HTTP_409_CONFLICT
        assert WorkItemStep.objects.filter(issue=pair.b).count() == 3

    def test_a_step_ending_only_closed_blocks_takes_them_along(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        finish(client, pair.b, pair.b1)

        response = client.delete(base(pair.b) + f"steps/{pair.b1.id}/")

        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert not StepBlock.objects.exists()
        assert IssueActivity.objects.filter(issue=pair.a, field="blocked_by", verb="deleted").exists()

    def test_set_path_leaving_out_a_closed_block_end_takes_it_along(self, client, pair):
        link(client, pair.a, pair.b, pair.a2, pair.b1)
        finish(client, pair.b, pair.b1)
        steps = [{"id": str(s.id), "title": s.title} for s in (pair.b2, pair.b3)]

        assert client.post(base(pair.b) + "steps/set-path/", {"steps": steps}, format="json").status_code == 200
        assert not StepBlock.objects.exists()


# step reads


@pytest.mark.contract
@pytest.mark.django_db
def test_step_reads_carry_blocked_by_and_blocks(client, pair):
    link(client, pair.a, pair.b, pair.a2, pair.b1)
    link(client, pair.a, pair.b, step=pair.a3)
    finish(client, pair.b, pair.b2)  # b1 still open, so nothing closes

    a_steps = {s["title"]: s for s in client.get(base(pair.a) + "steps/").json()}
    b_steps = {s["title"]: s for s in client.get(base(pair.b) + "steps/").json()}

    target = {"id": str(pair.b.id), "identifier": f"BK-{pair.b.sequence_id}", "name": "B"}
    waiter = {"id": str(pair.a.id), "identifier": f"BK-{pair.a.sequence_id}", "name": "A"}
    assert a_steps["a1"]["blocked_by"] == [] and a_steps["a1"]["blocks"] == []
    assert a_steps["a2"]["blocked_by"] == [
        {"item": target, "step": {"id": str(pair.b1.id), "title": "b1"}, "open": True}
    ]
    assert a_steps["a3"]["blocked_by"] == [{"item": target, "step": None, "open": True}]
    assert b_steps["b1"]["blocks"] == [{"item": waiter, "step": {"id": str(pair.a2.id), "title": "a2"}, "open": True}]
    assert b_steps["b2"]["blocks"] == []
    one = client.get(base(pair.a) + f"steps/{pair.a2.id}/").json()
    assert one["blocked_by"][0]["step"]["title"] == "b1"


# state


@pytest.fixture
def started(client, pair, project, create_user):
    """A In Progress, at a1."""
    move(pair.a, "In Progress")
    IssueAssignee.objects.all().delete()
    return pair


def assignees(issue):
    return list(IssueAssignee.objects.filter(issue=issue).values_list("assignee_id", flat=True))


@pytest.mark.contract
@pytest.mark.django_db
class TestState:
    def test_a_block_on_the_current_step_sets_blocked_then_its_close_lifts_it(self, client, started, create_user):
        p = started
        link(client, p.a, p.b, p.a1, p.b1)

        assert reload(p.a).state.name == "Blocked"
        hold = BlockHold.objects.get(issue=p.a)
        assert hold.block == StepBlock.objects.get()
        assert IssueActivity.objects.filter(issue=p.a, field="blocked_by", comment__contains="Blocked").exists()

        finish(client, p.b, p.b1)

        assert reload(p.a).state.name == "In Progress"
        assert assignees(p.a) == [create_user.id]
        assert not BlockHold.objects.exists()

    def test_a_held_step_becoming_current_sets_blocked(self, client, started):
        p = started
        link(client, p.a, p.b, p.a2, p.b1)
        assert reload(p.a).state.name == "In Progress"
        finish(client, p.a, p.a1)
        assert reload(p.a).state.name == "Blocked"

    def test_a_whole_waiter_block_holds_any_current_step(self, client, started):
        p = started
        link(client, p.a, p.b, related_step=p.b2)
        assert reload(p.a).state.name == "Blocked"

    def test_entering_in_progress_while_held_sets_blocked(self, client, pair):
        link(client, pair.a, pair.b, pair.a1, pair.b1)
        assert reload(pair.a).state.name == "Todo"
        move(pair.a, "In Progress")
        assert reload(pair.a).state.name == "Blocked"

    def test_whole_item_blocked_by_changes_no_state(self, client, started):
        p = started
        link(client, p.a, p.b)
        assert reload(p.a).state.name == "In Progress"
        assert not BlockHold.objects.exists()

    def test_removing_the_block_lifts_it(self, client, started):
        p = started
        link(client, p.a, p.b, p.a1, p.b1)
        unlink(client, p.a, p.b, step=p.a1, related_step=p.b1)
        assert reload(p.a).state.name == "In Progress"

    def test_it_stays_blocked_while_another_block_holds(self, client, started, project):
        p = started
        c = make_issue(project, "C")
        link(client, p.a, p.b, p.a1, p.b1)
        link(client, p.a, c, step=p.a1)
        finish(client, p.b, p.b1)
        assert reload(p.a).state.name == "Blocked"
        move(c, "Done")
        assert reload(p.a).state.name == "In Progress"

    def test_a_blocked_state_plane_did_not_set_is_left_alone(self, client, pair):
        link(client, pair.a, pair.b, pair.a1, pair.b1)
        move(pair.a, "Blocked")  # a person's
        finish(client, pair.b, pair.b1)
        assert reload(pair.a).state.name == "Blocked"

    def test_a_persons_state_change_drops_the_marker(self, client, started):
        p = started
        link(client, p.a, p.b, p.a1, p.b1)
        move(p.a, "On Hold")
        assert not BlockHold.objects.exists()
        move(p.a, "Blocked")
        finish(client, p.b, p.b1)
        assert reload(p.a).state.name == "Blocked"

    def test_plane_s_own_state_rows_keep_the_marker(self, client, started):
        p = started
        link(client, p.a, p.b, p.a1, p.b1)
        row = IssueActivity.objects.create(
            issue=p.a, project=p.a.project, workspace=p.a.workspace, field="state", verb="updated", new_value="Blocked"
        )
        with mock.patch("plane.ext.provenance.task_provenance", return_value={"channel": "api", "agent": blocks.AGENT}):
            record_provenance([row])
        assert BlockHold.objects.filter(issue=p.a).exists()

    def test_a_project_without_the_states_still_closes_blocks(self, client, started, project):
        p = started
        State.objects.filter(project=project, name="Blocked").delete()
        link(client, p.a, p.b, p.a1, p.b1)
        assert reload(p.a).state.name == "In Progress"
        finish(client, p.b, p.b1)
        assert StepBlock.objects.get().closed_at is not None

    def test_the_state_names_come_from_config(self, client, started, project, tmp_path, monkeypatch):
        p = started
        State.objects.create(name="Waiting", project=project, workspace=project.workspace, group="started")
        extra = tmp_path / "effects.json"
        extra.write_text(json.dumps({"blocks": {"blocked": "Waiting", "unblocked": "In Progress"}}))
        monkeypatch.setenv(effects_config.ENV, str(extra))
        link(client, p.a, p.b, p.a1, p.b1)
        assert reload(p.a).state.name == "Waiting"


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    [{"blocked": 1, "unblocked": "x"}, {"blocked": "x"}, {"blocked": "x", "unblocked": "y", "other": "z"}, "Blocked"],
)
def test_a_bad_blocks_config_is_refused(tmp_path, monkeypatch, value):
    extra = tmp_path / "bad.json"
    extra.write_text(json.dumps({"blocks": value}))
    os.utime(extra, ns=(0, 10**9))
    with pytest.raises(effects_config.ConfigError, match="blocks"):
        effects_config._check(json.loads(extra.read_text()), str(extra))


@pytest.mark.unit
def test_the_default_blocks_config():
    assert effects_config.settings()["blocks"] == {"blocked": "Blocked", "unblocked": "In Progress"}


# wait: children


@pytest.mark.contract
@pytest.mark.django_db
def test_wait_children_counts_step_blocks(client, pair, project):
    w = make_issue(project, "W")
    set_path(client, w, ["children"])
    client.patch(
        base(w) + f"steps/{WorkItemStep.objects.get(issue=w).id}/", {"detail": "wait: children"}, format="json"
    )
    link(client, w, pair.a, related_step=pair.a2)
    link(client, w, pair.b)
    move(pair.b, "Done")
    assert WorkItemStep.objects.get(issue=w).status == "pending"
    finish(client, pair.a, pair.a1)
    finish(client, pair.a, pair.a2)
    assert WorkItemStep.objects.get(issue=w).status == "done"


# the web app's routes


@pytest.mark.contract
@pytest.mark.django_db
class TestSession:
    def test_create_list_and_remove_with_ends(self, session, pair):
        body = {
            "relation_type": "blocked_by",
            "issues": [str(pair.b.id)],
            "step": str(pair.a2.id),
            "related_step": str(pair.b1.id),
        }
        response = session.post(session_base(pair.a) + "issue-relation/", body, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.content
        assert StepBlock.objects.count() == 1

        listed = session.get(session_base(pair.b) + "issue-relation/").json()["blocking"]
        assert [(e["id"], ends(e), e["open"]) for e in listed] == [(str(pair.a.id), ("a2", "b1"), True)]

        body = {"related_issue": str(pair.b.id), "step": str(pair.a2.id), "related_step": str(pair.b1.id)}
        response = session.post(session_base(pair.a) + "remove-relation/", body, format="json")
        assert response.status_code == status.HTTP_204_NO_CONTENT
        assert not StepBlock.objects.exists()

    def test_whole_item_rows_carry_open(self, session, client, pair):
        link(client, pair.a, pair.b)
        entry = session.get(session_base(pair.a) + "issue-relation/").json()["blocked_by"][0]
        assert (entry["id"], entry["step"], entry["related_step"], entry["open"]) == (str(pair.b.id), None, None, True)

    def test_a_loop_is_refused(self, session, client, pair):
        link(client, pair.a, pair.b)
        body = {"relation_type": "blocked_by", "issues": [str(pair.a.id)]}
        response = session.post(session_base(pair.b) + "issue-relation/", body, format="json")
        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert "loop" in response.json()["error"]

    def test_other_types_still_work(self, session, pair):
        body = {"relation_type": "relates_to", "issues": [str(pair.b.id)]}
        assert session.post(session_base(pair.a) + "issue-relation/", body, format="json").status_code == 201
        assert (
            session.post(
                session_base(pair.a) + "remove-relation/", {"related_issue": str(pair.b.id)}, format="json"
            ).status_code
            == status.HTTP_204_NO_CONTENT
        )
        assert not IssueRelation.objects.exists()


@pytest.mark.contract
@pytest.mark.django_db
class TestLateRows:
    def test_an_earlier_state_row_landing_late_keeps_the_hold(self, client, started):
        """A step effect's In Progress row lands after Plane set Blocked in the same write."""
        p = started
        link(client, p.a, p.b, p.a2, p.b1)
        finish(client, p.a, p.a1)
        assert reload(p.a).state.name == "Blocked"

        activity(p.a, "state", "In Progress", new_identifier=state(p.a.project, "In Progress").id)

        assert BlockHold.objects.filter(issue=p.a).exists()
        finish(client, p.b, p.b1)
        assert reload(p.a).state.name == "In Progress"

    def test_deleting_the_target_lifts_its_waiters(self, client, started):
        p = started
        link(client, p.a, p.b, p.a1, p.b1)
        assert reload(p.a).state.name == "Blocked"

        p.b.delete()
        StepBlock.objects.filter(related_issue=p.b).delete()  # the cascade may run first
        activity(p.b, "issue", verb="deleted")

        assert reload(p.a).state.name == "In Progress"
        assert StepBlock.all_objects.get().closed_at is not None


@pytest.mark.contract
@pytest.mark.django_db
def test_a_persons_block_rows_carry_their_request(client, pair):
    link(client, pair.a, pair.b, pair.a2, pair.b1)
    row = IssueActivity.objects.get(issue=pair.a, field="blocked_by", verb="updated")
    assert row.squadron_provenance.channel == "api"
    assert row.squadron_provenance.api_token_id is not None
    assert row.squadron_provenance.client_agent != blocks.AGENT


@pytest.mark.contract
@pytest.mark.django_db
class TestGuest:
    @pytest.fixture
    def guest(self, project):
        user = User.objects.create(email="guest@example.com", username="guest")
        WorkspaceMember.objects.create(workspace=project.workspace, member=user, role=5)
        ProjectMember.objects.create(project=project, member=user, role=5, is_active=True)
        token = APIToken.objects.create(user=user, label="guest", token="token-guest").token
        v1, app = APIClient(), APIClient()
        v1.credentials(HTTP_X_API_KEY=token)
        app.force_authenticate(user=user)
        return SimpleNamespace(v1=v1, app=app)

    def test_a_guest_cannot_add_or_remove_step_blocks(self, client, pair, guest):
        body = {"relation_type": "blocked_by", "issues": [str(pair.b.id)], "step": str(pair.a2.id)}
        assert guest.v1.post(base(pair.a) + "relations/", body, format="json").status_code == 403
        assert guest.app.post(session_base(pair.a) + "issue-relation/", body, format="json").status_code == 403

        link(client, pair.a, pair.b, pair.a2)
        gone = {"related_issue": str(pair.b.id), "step": str(pair.a2.id)}
        assert guest.v1.post(base(pair.a) + "relations/remove/", gone, format="json").status_code == 403
        assert guest.app.post(session_base(pair.a) + "remove-relation/", gone, format="json").status_code == 403
        assert StepBlock.objects.count() == 1


@pytest.mark.contract
@pytest.mark.django_db
def test_a_finish_whose_effect_starts_the_item_still_holds_it(
    client, pair, create_user, django_capture_on_commit_callbacks
):
    """An owner step's `on done: state=In Progress` runs, then the hold; the effect's row landing later keeps it."""
    from celery.signals import before_task_publish

    from plane.bgtasks.issue_activities_task import issue_activity

    detail = "on done: state=In Progress assign=next"
    client.patch(base(pair.a) + f"steps/{pair.a1.id}/", {"detail": detail}, format="json")
    link(client, pair.a, pair.b, pair.a2, pair.b1)

    with django_capture_on_commit_callbacks() as callbacks:
        finish(client, pair.a, pair.a1)
    assert reload(pair.a).state.name == "Blocked"
    assert BlockHold.objects.filter(issue=pair.a).exists()

    def publish(*args, kwargs=None, headers=None, **options):
        headers = dict(headers or {})
        before_task_publish.send(sender=issue_activity.name, headers=headers, body=None)
        with mock.patch("plane.bgtasks.issue_activities_task.notifications.delay"):
            issue_activity.apply(kwargs=kwargs, headers=headers)

    with mock.patch.object(issue_activity, "apply_async", side_effect=publish):
        for callback in callbacks:
            callback()
    assert IssueActivity.objects.filter(issue=pair.a, field="state").count() >= 2  # the effect's and Plane's rows
    assert reload(pair.a).state.name == "Blocked"
    assert BlockHold.objects.filter(issue=pair.a).exists()

    finish(client, pair.b, pair.b1)
    assert reload(pair.a).state.name == "In Progress"
    assert assignees(pair.a) == [create_user.id]
