# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""What an approval records, and the ways it can fail to: the `baseline` effect, readiness and a design's status."""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from django.utils import timezone

from plane.db.models import Issue, State
from plane.ext.knowledge import specs
from plane.ext.knowledge.access import Reader
from plane.ext.knowledge.baselines import agree
from plane.ext.knowledge.importing import import_spec
from plane.ext.knowledge.models import Doc, Entry
from plane.ext.knowledge.readiness import readiness
from plane.ext.models import WorkItemStep
from plane.ext.tests.conftest import make_issue
from plane.ext.tests.test_knowledge_context import key, relate, write
from plane.ext.tests.test_knowledge_revisions import no_tasks, ok, path, say, team
from plane.ext.tests.test_knowledge_specs import move, revise, spec, tell, worker

pytestmark = pytest.mark.django_db

__all__ = ["no_tasks", "path", "say", "team", "worker"]  # fixtures

SPEC, DESIGN = "on done: baseline", "on done: baseline=design"
QUESTION = {"op": "add", "kind": "question", "section": "Open questions", "body": "Which one?"}


@pytest.fixture
def states(project):
    groups = {"todo": "unstarted", "doing": "started", "done": "completed", "hold": "backlog"}
    return {
        name: State.objects.create(
            name="On Hold" if name == "hold" else f"S {name}", project=project, workspace=project.workspace, group=group
        )
        for name, group in groups.items()
    }


@pytest.fixture
def item(normal, states):
    """One that never started, with a design of its own."""
    Issue.objects.filter(pk=normal.pk).update(state=states["todo"])
    normal.refresh_from_db()
    specs.ensure([normal])
    write(normal.workspace, "design", issue=normal, status="drafting")
    return normal


def design(issue):
    return Doc.objects.get(kind="design", issue=issue)


def missing(caller, issue):
    """The addresses readiness calls not baselined."""
    found = readiness(Reader(caller.user, caller.slug), [issue.pk])[issue.pk]
    rows = [(row["code"], row["address"]) for row in found["reasons"]]
    assert len(rows) == len(set(rows))
    return [address for code, address in rows if code == "not_baselined"]


def recorded(issue):
    doc = spec(issue)
    return doc.baseline_id, doc.baselined_at, doc.baselined_via, doc.baselined_by_id


def text(caller, issue):
    found = readiness(Reader(caller.user, caller.slug), [issue.pk])[issue.pk]
    return " ".join(row["text"] for row in found["reasons"] if row["code"] == "not_baselined")


def again(path, caller, step):
    path.change(caller, step, status="pending")
    path.change(caller, step, status="done")


# what it records


@pytest.mark.parametrize("actor, finisher", [("owner", "owner"), ("owner", "agent"), ("agent", "owner")])
def test_baseline_records_the_specs_current_revision(team, item, path, actor, finisher):
    said = revise(item, timezone.now())
    path.change(getattr(team, finisher), path.step(getattr(team, actor), detail=SPEC), status="done")
    doc = spec(item)
    assert doc.baseline == said and doc.baselined_at >= WorkItemStep.objects.get().finished_at
    assert (doc.baselined_via, doc.baselined_by_id) == ("approval", team.owner.user.id)
    assert (design(item).baseline, design(item).status) == (None, "drafting")
    assert missing(team.agent, item) == []


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize("detail, docs", [(SPEC, 1), (DESIGN, 2)])
def test_an_agents_own_approval_records_nothing(team, item, path, states, started, detail, docs):
    revise(item, timezone.now() - timedelta(minutes=1))
    if started:
        move(item, states["doing"], timezone.now() - timedelta(seconds=30), old=states["todo"])
    before = recorded(item)
    assert (before[0] is not None) is started
    revise(item, timezone.now())  # the agent's own later change
    path.change(team.agent, path.step(team.agent, "Approve plan", detail=detail), status="done")
    assert recorded(item) == before
    assert (design(item).status, design(item).baseline) == ("drafting", None)
    assert missing(team.agent, item) == [None, f"{key(item)}/design"][:docs]
    assert "with the owner as its actor" in text(team.agent, item)


def test_baseline_design_records_both(team, item, path):
    said = revise(item, timezone.now())
    ok(team.agent.propose(f"{key(item)}/design", QUESTION), "applied")
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    doc = design(item)
    assert spec(item).baseline == said
    assert (doc.baseline.address, doc.baseline.status, doc.status) == (f"{key(item)}/design", "applied", "approved")
    assert missing(team.agent, item) == []


def test_a_failed_outcome_records_nothing(team, item, path):
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="failed", note="No.")
    assert spec(item).baseline is None and design(item).baseline is None
    assert missing(team.agent, item) == []


@pytest.mark.parametrize("line", ["baseline state=S doing", "state=S doing baseline"])
def test_beside_a_start_the_approval_stands(team, item, path, states, line):
    said = revise(item, timezone.now() - timedelta(minutes=1))
    path.change(team.owner, path.step(team.owner, "Approve plan", detail=f"on done: {line}"), status="done")
    at = spec(item).baselined_at
    item.refresh_from_db()
    assert item.state == states["doing"]
    move(item, states["doing"], at, old=states["todo"])  # its row, handled by the worker
    assert (spec(item).baseline, spec(item).baselined_at) == (said, at)
    assert missing(team.agent, item) == []


def test_an_agents_later_change_waits(team, item, path):
    add = {"op": "add", "kind": "must_hold", "section": "Must hold", "body": "Always.", "reason": "It matters."}
    ok(team.agent.propose(f"{key(item)}/spec", add), "applied")
    path.change(team.owner, path.step(team.owner, "Approve plan", detail=SPEC), status="done")
    entry = Entry.objects.get(doc=spec(item), kind="must_hold")
    change = {"op": "supersede", "keys": [entry.key], "body": "Sometimes."}
    ok(team.agent.propose(f"{key(item)}/spec", change))
    entry.refresh_from_db()
    assert (entry.body, entry.status) == ("Always.", "active")


# every way it goes missing


def test_on_hold_it_is_missing_until_it_is_approved_again(team, item, path, states):
    Issue.objects.filter(pk=item.pk).update(state=states["hold"])
    step = path.step(team.owner, "Approve plan", detail=DESIGN)
    path.change(team.owner, step, status="done")
    assert missing(team.agent, item) == [None, f"{key(item)}/design"]
    Issue.objects.filter(pk=item.pk).update(state=states["todo"])
    assert len(missing(team.agent, item)) == 2
    again(path, team.owner, step)
    assert missing(team.agent, item) == []


def test_a_press_on_hold_is_missing_too(team, item, path, states):
    Issue.objects.filter(pk=item.pk).update(state=states["hold"])
    step = path.step(team.owner, "Approve plan", detail=f"actions: Approve=done\n{SPEC}")
    path.change(team.owner, step, action="Approve")
    assert missing(team.agent, item) == [None]


def test_closed_then_reopened(team, item, path, states):
    Issue.objects.filter(pk=item.pk).update(state=states["done"])
    path.change(team.owner, path.step(team.owner, "Approve plan", detail=SPEC), status="done")
    Issue.objects.filter(pk=item.pk).update(state=states["todo"])
    assert missing(team.agent, item) == [None]


def test_a_failing_effect(team, item, path):
    with mock.patch("plane.ext.knowledge.specs.baseline", side_effect=RuntimeError("broken")):
        path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    assert WorkItemStep.objects.get().status == "done"
    assert design(item).status == "drafting"
    assert missing(team.agent, item) == [None, f"{key(item)}/design"]


def test_the_hop_limit(team, item, path):
    team.configure(max_hops=0)
    path.change(team.owner, path.step(team.owner, detail=SPEC), status="done")
    assert missing(team.agent, item) == [None]


@pytest.mark.parametrize(
    "title, detail, docs",
    [
        ("Approve plan", "", 1),
        (" approve PLAN ", "on done: state=S doing", 1),
        ("Design session", "", 2),
        ("Talk it over", "Live.\n kind: design \n", 2),
        ("Build", "", 0),
    ],
)
def test_a_step_without_the_effect(team, item, path, title, detail, docs):
    path.change(team.owner, path.step(team.owner, title, detail=detail), status="done")
    assert missing(team.agent, item) == [None, f"{key(item)}/design"][:docs]


@pytest.mark.parametrize("whole", [False, True])
def test_a_step_added_already_done(team, item, whole):
    kind = "work-items" if team.route == "v1" else "issues"
    root = f"{team.agent.root}workspaces/{team.agent.slug}/projects/{item.project_id}/{kind}/{item.pk}/steps/"
    body = {"title": "Approve plan", "detail": SPEC, "status": "done"}
    url, body = (f"{root}set-path/", {"steps": [body]}) if whole else (root, body)
    response = team.agent.client.post(url, body, format="json")
    assert response.status_code in (200, 201), response.content
    assert WorkItemStep.objects.get().finished_at is not None
    assert spec(item).baseline is None and missing(team.agent, item) == [None]  # adding a step runs no effect


def test_a_step_finished_before_times_were_kept_does_not_count(team, item, path):
    path.step(team.owner, "Approve plan", status="done")
    assert missing(team.agent, item) == []


@pytest.mark.parametrize("detail, at", [(SPEC, 0), (DESIGN, 1)])
def test_a_missed_approval_after_one_that_was_recorded(team, item, path, states, detail, at):
    path.change(team.owner, path.step(team.owner, "Approve plan", detail=detail), status="done")
    assert missing(team.agent, item) == []
    Issue.objects.filter(pk=item.pk).update(state=states["hold"])
    second = path.step(team.owner, "Approve again", detail=detail)
    path.change(team.owner, second, status="done")
    Issue.objects.filter(pk=item.pk).update(state=states["todo"])
    assert missing(team.agent, item)[at:] == [[None, f"{key(item)}/design"][at]]
    again(path, team.owner, second)
    assert missing(team.agent, item) == []


def test_a_started_item_with_both_reasons_gets_one_row(team, item, path, states):
    path.change(team.owner, path.step(team.owner, "Approve plan"), status="done")
    Issue.objects.filter(pk=item.pk).update(state=states["doing"])
    assert spec(item).baseline is None
    assert missing(team.agent, item) == [None]
    assert "Approve plan" in text(team.agent, item)


def test_a_design_that_does_not_exist(team, normal, path):
    specs.ensure([normal])
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    assert missing(team.agent, normal) == [f"{key(normal)}/design"]
    assert "doesn't exist yet" in text(team.agent, normal)


# who approves a design


def not_approved(team, item, spec_too=True):
    """`spec_too`: the spec has no approval either."""
    assert (spec(item).baseline is None) is spec_too
    assert (design(item).status, design(item).baseline) == ("drafting", None)
    assert missing(team.agent, item) == [None, f"{key(item)}/design"][0 if spec_too else 1 :]
    assert "press Approve on it themselves" in text(team.agent, item)


def test_an_agent_cannot_approve_a_design(team, item, path):
    step = path.step(team.owner, "Design session", detail=DESIGN)
    path.change(team.agent, step, status="done", note="The owner said yes.")
    not_approved(team, item, spec_too=False)
    again(path, team.owner, step)
    assert design(item).status == "approved" and missing(team.agent, item) == []


def test_nor_can_a_wait_the_owner_sets_off(team, item, path, project, states):
    blocker = make_issue(project, "Blocker", state=states["done"])
    relate(item, blocker, "blocked_by")
    step = path.step(team.agent, "Children", detail=f"wait: children\n{DESIGN}")
    tell(item, timezone.now(), field="blocked_by", actor_id=team.owner.user.id)
    step.refresh_from_db()
    assert (step.status, step.updated_by_id) == ("done", team.owner.user.id)
    not_approved(team, item)


def test_nor_can_a_merge_the_owner_makes(team, item, path):
    step = path.step(team.owner, "Design session", detail=f"ends: merged pr=7\n{DESIGN}")
    merged = {
        "pr": "https://github.com/acme/api/pull/7",
        "base": "main",
        "default_branch": "main",
        "merge_sha": "a" * 40,
    }
    owner = team.owner.user.id
    tell(item, timezone.now(), verb="merged", field="github", actor_id=owner, new_value=json.dumps(merged))
    step.refresh_from_db()
    assert (step.status, step.updated_by_id) == ("done", owner)
    not_approved(team, item)


def test_nor_anyone_while_the_owners_are_unknown(team, item, path):
    team.configure(owners=[])
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    not_approved(team, item)


def test_nor_while_the_config_cannot_be_read(team, item, path):
    step = path.step(team.owner, detail=DESIGN)
    team.configure("{")
    path.change(team.owner, step, status="done")
    team.configure()
    assert design(item).status == "drafting"
    assert f"{key(item)}/design" in missing(team.agent, item)


# an approval and the first start


def approve_then_start(path, caller, item, states, detail):
    path.change(caller, path.step(caller, "Approve plan", detail=detail), status="done")
    said = spec(item).baseline
    later = revise(item, timezone.now())
    move(item, states["doing"], timezone.now() + timedelta(minutes=5))
    return said, later


def test_the_first_start_keeps_an_approvals_baseline(team, item, path, states):
    said, _ = approve_then_start(path, team.owner, item, states, SPEC)
    assert said is not None and spec(item).baseline == said


def test_the_first_start_does_not_hide_a_missed_one(team, item, path, states):
    """It still protects the spec from an agent's free edits."""
    _, later = approve_then_start(path, team.owner, item, states, "")
    assert (spec(item).baseline, spec(item).baselined_at) == (later, None)
    assert missing(team.agent, item) == [None]
    Entry.objects.filter(doc=spec(item)).update(kind="must_hold", section="Must hold", reason="x")
    change = {"op": "supersede", "keys": [Entry.objects.get(doc=spec(item)).key], "body": "Shuts."}
    ok(team.agent.propose(f"{key(item)}/spec", change))


# a rejection


@pytest.mark.parametrize("line", ["baseline", "comment baseline=design"])
def test_a_rejection_cannot_name_it(team, item, line):
    kind = "work-items" if team.route == "v1" else "issues"
    url = f"{team.agent.root}workspaces/{team.agent.slug}/projects/{item.project_id}/{kind}/{item.pk}/steps/"
    body = {"title": "Approve plan", "detail": f"on failed: {line}"}
    response = team.agent.client.post(url, body, format="json")
    assert response.status_code == 400 and "on failed: takes no baseline" in str(response.json())


def test_a_rejection_records_nothing_even_when_its_line_says_so(team, item, path):
    """A line stored without the check."""
    step = path.step(team.owner, "Approve plan", detail="on failed: baseline=design")
    path.change(team.owner, step, status="failed", note="Not this way.")
    step.refresh_from_db()
    agree(SimpleNamespace(issue=item, step=step, actor_id=team.owner.user.id, provenance={"agent": "effect:x"}), True)
    assert spec(item).baseline is None
    assert (design(item).status, design(item).baseline) == ("drafting", None)


# the import


def test_importing_a_spec_does_not_hide_a_missed_approval(team, item, path, states):
    path.change(team.owner, path.step(team.owner, "Approve plan"), status="done")
    Issue.objects.filter(pk=item.pk).update(
        state=states["doing"], description_html="<h2>Goal</h2><p>Fast.</p><h2>Done</h2><p>It is.</p>"
    )
    item.refresh_from_db()
    assert missing(team.agent, item) == [None]
    report = import_spec(item, team.owner.user)
    assert report.baselined, report
    assert spec(item).baseline.reason == "Copied from the item's description."
    assert spec(item).baselined_at is None and missing(team.agent, item) == [None]


# a design being built


@pytest.fixture
def builder(item, project, states):
    made = make_issue(project, "Build it", state=states["todo"])
    relate(item, made, "implemented_by")
    return made


def test_an_approved_design_is_building_once_an_implementer_starts(team, item, builder, path, states):
    move(builder, states["todo"], timezone.now())
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    assert design(item).status == "approved"
    assert design(item).baseline.address == f"{key(item)}/design"  # an opening one, as nobody had revised it
    move(builder, states["doing"], timezone.now())
    assert design(item).status == "building"
    again(path, team.owner, WorkItemStep.objects.get())
    assert design(item).status == "building"


def test_a_drafting_design_waits_for_its_approval(team, item, builder, path, states):
    move(builder, states["doing"], timezone.now())
    assert design(item).status == "drafting"
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    assert design(item).status == "building"


def test_a_started_item_linked_later(team, item, path, project, states):
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    made = make_issue(project, "Build it", state=states["doing"])
    relate(item, made, "implemented_by")
    tell(made, timezone.now(), field="implements", new_identifier=item.pk)
    assert design(item).status == "building"


def test_a_started_item_linked_over_the_api(team, item, path, project, states, worker):
    path.change(team.owner, path.step(team.owner, detail=DESIGN), status="done")
    made = make_issue(project, "Build it", state=states["doing"])
    kind = "work-items" if team.route == "v1" else "issues"
    tail = "relations" if team.route == "v1" else "issue-relation"
    url = f"{team.agent.root}workspaces/{team.agent.slug}/projects/{project.id}/{kind}/{item.pk}/{tail}/"
    response = team.agent.client.post(url, {"relation_type": "implemented_by", "issues": [str(made.pk)]}, format="json")
    assert response.status_code == 201, response.content
    assert design(item).status == "building"


def test_a_settled_design_stays_settled(team, item, builder, path, states):
    step = path.step(team.owner, detail=DESIGN)
    path.change(team.owner, step, status="done")
    move(builder, states["doing"], timezone.now())
    pk = ok(team.agent.propose(f"{key(item)}/design", {"op": "doc", "status": "settled"}))["id"]
    assert design(item).status == "building"
    team.owner.accept(pk)
    settled = design(item)
    assert settled.status == "settled"
    again(path, team.owner, step)
    assert (design(item).status, design(item).baselined_at) == ("settled", settled.baselined_at)
    assert missing(team.agent, item) == []
