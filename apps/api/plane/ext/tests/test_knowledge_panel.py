# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The item page's Spec panel, and what a baseline records about what set it."""

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from plane.db.models import Issue
from plane.ext.knowledge.importing import import_spec
from plane.ext.knowledge.models import Doc, Entry
from plane.ext.tests.test_knowledge_baselines import SPEC, item, states
from plane.ext.tests.test_knowledge_context import key
from plane.ext.tests.test_knowledge_reads import member
from plane.ext.tests.test_knowledge_revisions import ADD, no_tasks, ok, path, team
from plane.ext.tests.test_knowledge_specs import move, revise, spec

pytestmark = pytest.mark.django_db

__all__ = ["item", "no_tasks", "path", "states", "team"]  # fixtures

MUST = {"op": "add", "kind": "must_hold", "section": "Must hold", "body": "Always.", "reason": "It matters."}


def panel(user, issue, code=200):
    client = APIClient()
    client.force_authenticate(user=user)
    url = f"/api/workspaces/{issue.workspace.slug}/projects/{issue.project_id}/issues/{issue.pk}/spec-panel/"
    response = client.get(url)
    assert response.status_code == code, response.content
    return response.json()


def change(issue):
    """An agent's change to the spec's Must hold, which waits once the spec has a baseline."""
    return {"op": "supersede", "keys": [Entry.objects.get(doc=spec(issue), kind="must_hold").key], "body": "Mostly."}


def approve(team, path, caller):
    path.change(caller, path.step(caller, "Approve plan", detail=SPEC), status="done")


# what it shows


def test_an_item_with_no_spec_shows_none_and_creates_none(team, normal):
    Doc.objects.filter(issue=normal).delete()
    shown = panel(team.owner.user, normal)
    assert (shown["doc"], shown["baseline"], shown["changes"], shown["proposals"]) == (None, None, [], [])
    assert shown["address"] == f"{key(normal)}/spec" and shown["owner"] is True
    assert not Doc.objects.filter(issue=normal).exists()


def test_an_empty_spec_has_no_readiness(team, item):
    shown = panel(team.owner.user, item)
    assert shown["doc"]["entries"] == [] and shown["readiness"] is None


def test_a_spec_with_entries_has_its_readiness(team, item):
    ok(team.agent.propose(f"{key(item)}/spec", MUST), "applied")
    shown = panel(team.agent.user, item)
    assert [entry["body"] for entry in shown["doc"]["entries"]] == ["Always."]
    assert {row["code"] for row in shown["readiness"]["reasons"]} >= {"no_goal", "no_done"}
    assert shown["owner"] is False


def test_only_who_reads_the_item_sees_it(team, item, workspace, other_project):
    outsider = member(workspace, "outsider", [other_project])
    panel(outsider, item, 404)


# what set the baseline


def test_the_owners_approval_is_theirs(team, item, path):
    revise(item, timezone.now())
    approve(team, path, team.owner)
    for caller, yours in ((team.owner, True), (team.agent, False)):
        baseline = panel(caller.user, item)["baseline"]
        assert (baseline["via"], baseline["by"], baseline["by_owner"]) == ("approval", str(team.owner.user.id), True)
        assert baseline["by_you"] is yours


def test_an_agents_finish_of_an_approval_is_not_the_owners(team, item, path):
    revise(item, timezone.now())
    approve(team, path, team.agent)
    baseline = panel(team.agent.user, item)["baseline"]
    assert (baseline["via"], baseline["by"], baseline["by_owner"]) == ("approval", str(team.agent.user.id), False)
    assert baseline["by_you"] is True


def test_an_agent_recording_the_owners_approval_records_the_owner(team, item, path):
    """The owner approved in a comment, and an agent finished the owner's step to record it."""
    revise(item, timezone.now())
    path.change(team.agent, path.step(team.owner, "Approve plan", detail=SPEC), status="done")
    baseline = panel(team.owner.user, item)["baseline"]
    assert (baseline["via"], baseline["by"], baseline["by_owner"]) == ("approval", str(team.owner.user.id), True)
    assert baseline["by_you"] is True


def test_the_start_sets_it_with_nobody_behind_it(team, item, states):
    revise(item, timezone.now() - timedelta(minutes=1))
    move(item, states["doing"], timezone.now(), old=states["todo"])
    baseline = panel(team.owner.user, item)["baseline"]
    assert (baseline["via"], baseline["by"], baseline["by_owner"], baseline["by_you"]) == ("start", None, False, False)


def test_an_import_says_so(team, item, states):
    Issue.objects.filter(pk=item.pk).update(
        state=states["doing"], description_html="<h2>Goal</h2><p>Fast.</p><h2>Done</h2><p>It is.</p>"
    )
    item.refresh_from_db()
    assert import_spec(item, team.owner.user).baselined
    assert panel(team.owner.user, item)["baseline"]["via"] == "import"


def test_a_later_approval_replaces_who_set_it(team, item, path, states):
    revise(item, timezone.now() - timedelta(minutes=1))
    move(item, states["doing"], timezone.now() - timedelta(seconds=30), old=states["todo"])
    approve(team, path, team.owner)
    assert panel(team.owner.user, item)["baseline"]["via"] == "approval"


def test_a_baseline_with_no_time_still_shows(team, item, path):
    revise(item, timezone.now())
    approve(team, path, team.owner)
    Doc.objects.filter(pk=spec(item).pk).update(baselined_at=None)
    shown = panel(team.owner.user, item)
    assert shown["baseline"]["at"] is None and shown["baseline"]["revision"] == str(spec(item).baseline_id)


# what changed since, and what waits


def test_changes_are_what_was_applied_after_the_baseline(team, item, path):
    address = f"{key(item)}/spec"
    ok(team.agent.propose(address, MUST), "applied")
    step = path.step(team.owner, "Approve plan", detail=SPEC)
    path.change(team.owner, step, status="done")
    early = ok(team.agent.propose(address, change(item)))  # waits: the spec has a baseline
    ok(team.owner.propose(address, {**ADD, "section": "Goal", "kind": "goal", "body": "Fast."}), "applied")
    # approved again: the baseline is now the goal, made after the proposal that still waits
    path.change(team.owner, step, status="pending")
    path.change(team.owner, step, status="done")
    assert panel(team.owner.user, item)["changes"] == []
    later = ok(team.owner.propose(address, {**ADD, "section": "Done", "kind": "done", "body": "It is."}), "applied")
    team.owner.accept(early["id"])
    shown = panel(team.owner.user, item)
    assert [change["id"] for change in shown["changes"]] == [later["id"], early["id"]]
    assert shown["changes"][1]["reason"] == "Because." and shown["proposals"] == []


def test_without_a_baseline_nothing_counts_as_a_change(team, item):
    ok(team.agent.propose(f"{key(item)}/spec", MUST), "applied")
    shown = panel(team.owner.user, item)
    assert (shown["baseline"], shown["changes"]) == (None, [])


def test_proposals_say_who_may_decide(team, item, path):
    address = f"{key(item)}/spec"
    ok(team.agent.propose(address, MUST), "applied")
    approve(team, path, team.owner)
    waiting = ok(team.agent.propose(address, change(item)))
    for caller, may in ((team.owner, True), (team.agent, False)):
        (card,) = panel(caller.user, item)["proposals"]
        assert (card["id"], card["can_decide"]) == (waiting["id"], may)
    team.owner.accept(waiting["id"])
    assert panel(team.owner.user, item)["proposals"] == []
